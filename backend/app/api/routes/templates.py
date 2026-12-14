# -*- coding: utf-8 -*-
"""模板管理接口（D1~D12，RT-01/02/05/06/07、FG-01~05、CR-01、LIM-02）。

MT-B1 隔离改造（MT-04 混合归属）：列表/详情/更新/删除统一租户过滤（平台内置
共享模板 tenant_id NULL 全租户可读）；创建经 ``tenant_values`` 落租户 ID；
AUTH_ENABLED=false 整体直通（行为不变）。

MT-02 功能包门控：本路由组挂 ``require_menu("/templates")``（未分配「模板管理」
功能包的租户一律 403；平台内置模板的可读性以功能包开通为前提，auth-off 直通、
平台身份不受限）。
"""

from __future__ import annotations

import asyncio
import os
import re
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession, PageParams
from app.config import get_settings
from app.constants import ErrorCode, StandardType
from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core import object_storage
from app.core.template_engine import TemplateEngine
from app.core.tenant import (
    apply_tenant_filter,
    ensure_tenant_owned_row,
    require_menu,
    tenant_values,
)
from app.models import AiResult, CustomRule, Report, Template
from app.schemas.business import (
    CustomRuleCreate,
    TemplateCreate,
    TemplateFillBatchRequest,
    TemplateFillRequest,
    TemplateUpdate,
)
from app.services import detection_task_service as task_service
from app.services import form_generation_service as fg_service
from app.services import material_service
from app.utils.logging import get_logger
from app.utils.pagination import build_page_data, paginate

logger = get_logger(__name__)

router = APIRouter(
    prefix="/api/templates", tags=["templates"],
    dependencies=[Depends(require_menu("/templates"))],  # MT-02 功能包门控
)

_ENGINE = TemplateEngine()

#: D6 模板导入单文件大小上限（MB，B2）
TEMPLATE_IMPORT_MAX_MB = 20

#: D6 导入允许的 standard_type 取值（缺省 custom，与历史行为一致）
_IMPORT_STANDARD_TYPES = (
    StandardType.GBZ331.value,
    StandardType.NATIONAL_SPECIAL.value,
    StandardType.CUSTOM.value,
)

#: 标准模板（gbz331/national_special）导入未显式指定分类时的推导规则：
# 标题/表号 → 分类，口径对齐内置模板（附录 C 调查记录表 / D 采样原始记录 / 附录 H 检测报告）
_STANDARD_CATEGORY_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"附录\s*H|检测评价报告", re.IGNORECASE), "检测报告"),
    (re.compile(r"表\s*D[.．]?\d+|附录\s*D", re.IGNORECASE), "采样原始记录"),
    (re.compile(r"表\s*C[.．]?\d+|附录\s*C", re.IGNORECASE), "调查记录表"),
)


def _derive_standard_category(schema: dict) -> str:
    """按解析出的 Schema 标题/表号推导标准模板分类；无法识别归 other。"""
    haystack = f"{schema.get('title') or ''} {schema.get('template_no') or ''}"
    for pattern, category in _STANDARD_CATEGORY_RULES:
        if pattern.search(haystack):
            return category
    return "other"


def _summary(row: Template) -> dict:
    return {
        "template_id": row.template_id,
        "name": row.name,
        "standard_type": row.standard_type,
        "category": row.category,
        "description": row.description,
        "version": row.version,
        "is_public": row.is_public,
        "is_active": row.is_active,
        "created_by": row.created_by,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def _ensure_template_writable(template: Template) -> None:
    """B1 平台内置模板（tenant_id NULL）写拦截：租户身份 403 只读，平台/直通放行。

    update_template / delete_template / 版本回滚（template_versions.py）等一切
    会改写模板行（含 create_version / sync_active_version 联动写）的入口统一调用。
    """
    ensure_tenant_owned_row(template, what="平台内置模板")


@router.get("", summary="D1 模板分页列表")
async def list_templates(
    session: DbSession,
    page: PageParams,
    standard_type: Optional[str] = Query(default=None),
    category: Optional[str] = Query(default=None),
    keyword: Optional[str] = Query(default=None, description="模板名称模糊匹配"),
    is_public: Optional[bool] = Query(default=None),
) -> dict:
    """模板分页列表（RT-01 内置标准模板、RT-06 模板 CRUD）。

    MT-B1：租户过滤（include_shared——平台内置共享模板全租户可见 + 本租户自定义模板）。
    """
    stmt = apply_tenant_filter(select(Template), Template, include_shared=True).where(
        Template.is_active.is_(True)
    ).order_by(Template.created_at.desc())
    if standard_type:
        stmt = stmt.where(Template.standard_type == standard_type)
    if category:
        stmt = stmt.where(Template.category == category)
    if is_public is not None:
        stmt = stmt.where(Template.is_public.is_(is_public))
    if keyword:
        stmt = stmt.where(Template.name.contains(keyword, autoescape=True))  # B6：转义 LIKE 通配符
    rows, total = await paginate(session, stmt, page[0], page[1])
    return {"code": 0, "message": "success", "data": build_page_data([_summary(r) for r in rows], page[0], page[1], total)}


@router.get("/{template_id}", summary="D2 模板详情 + Schema")
async def get_template(template_id: str, session: DbSession) -> dict:
    """模板详情（含 schema_json，RT-06）。"""
    template = await fg_service.get_template(session, template_id)
    return {"code": 0, "message": "success", "data": {**_summary(template), "schema_json": template.schema_json}}


@router.post("", summary="D3 创建自定义模板（P1 起自动写入首版快照）")
async def create_template(payload: TemplateCreate, session: DbSession, user: CurrentUser) -> dict:
    """创建模板；schema_json 完整性服务端强制校验，不完整返回 42201（RT-07）。

    P1 扩展（契约 §3.2 D3）：创建成功即写入 ``template_versions`` 首版快照
    （``change_type='create'``），后续编辑走版本链。
    """
    from app.services import template_version_service as version_service

    errors = _ENGINE.validate_schema(payload.schema_json)
    if errors:
        raise BadRequestError(
            "模板 Schema 不完整", code=ErrorCode.VALIDATION_FAILED, data={"errors": errors}
        )
    template = Template(
        template_id=fg_service.new_uuid(),
        name=payload.name,
        standard_type=payload.standard_type,
        category=payload.category,
        schema_json=payload.schema_json,
        description=payload.description,
        version=1,
        is_public=payload.is_public,
        is_active=True,
        created_by=user,
        **tenant_values(Template),  # MT-B1：自定义模板归属创建租户（内置种子为平台 NULL）
    )
    session.add(template)
    await session.flush()
    await version_service.create_version(
        session,
        template,
        change_type="create",
        schema_json=payload.schema_json,
        changelog="创建模板（首版）",
        edited_by=user,
    )
    await session.commit()
    logger.info("template_created | template_id=%s", template.template_id)
    return {"code": 0, "message": "success", "data": {**_summary(template), "schema_json": template.schema_json}}


@router.put("/{template_id}", summary="D4 更新模板（P1 支持结构化在线编辑与乐观锁）")
async def update_template(template_id: str, payload: TemplateUpdate, session: DbSession, user: CurrentUser) -> dict:
    """更新模板（RT-06 / RT-03）。

    P1 扩展（契约 §3.2 D4）：请求体新增可选 ``base_version``（乐观锁）——与
    ``templates.version`` 不一致返回 40901；schema 变更时自动写入 ``template_versions``
    （``change_type='edit'``，``base_version`` 记录编辑基准）。

    MT-B1 B1：平台内置模板（tenant_id NULL）只读，租户身份修改返回 403。
    """
    from app.services import template_version_service as version_service

    template = await fg_service.get_template(session, template_id)
    _ensure_template_writable(template)
    changes = payload.model_dump(exclude_none=True)
    # P1：base_version 乐观锁（并发编辑冲突检测，40901）
    base_version = changes.pop("base_version", None)
    if base_version is not None and int(base_version) != int(template.version or 0):
        raise ConflictError(
            f"模板版本冲突：当前版本 v{template.version}，请求基于 v{base_version}"
            "（另一编辑已保存，请刷新后重试）",
            data={"template_id": template_id, "current_version": template.version,
                  "base_version": base_version},
        )
    schema_changed = "schema_json" in changes
    if schema_changed:
        errors = _ENGINE.validate_schema(changes["schema_json"])
        if errors:
            raise BadRequestError(
                "模板 Schema 不完整", code=ErrorCode.VALIDATION_FAILED, data={"errors": errors}
            )
    for field in ("name", "category", "description", "is_public", "is_active", "standard_type"):
        if field in changes:
            setattr(template, field, changes[field])
    if schema_changed:
        await version_service.create_version(
            session,
            template,
            change_type="edit",
            schema_json=changes["schema_json"],
            changelog=changes.get("changelog") or "在线编辑保存",
            base_version=int(base_version) if base_version is not None else int(template.version or 1),
            edited_by=user,
        )
    # G13：单事务提交（版本行与 templates.version 指针同步落库，避免中途失败留下不一致窗口）
    await version_service.sync_active_version(session, template)
    await session.commit()
    # UPDATE 后 updated_at 由 DB 生成（onupdate=func.now()）并被标记过期；
    # 异步会话中直接读取会走同步懒加载（MissingGreenlet → 500），必须先 refresh
    await session.refresh(template)
    return {"code": 0, "message": "success", "data": {**_summary(template), "schema_json": template.schema_json}}


@router.delete("/{template_id}", summary="D5 删除模板（软删除）")
async def delete_template(template_id: str, session: DbSession) -> dict:
    """删除模板：被报告/AI 结果引用时返回 40901（保证历史结果可回溯，见 get_template 的 is_active 过滤）；
    否则软删除（is_active=false）。

    MT-B1 B1：平台内置模板（tenant_id NULL）只读，租户身份删除返回 403；
    G1：引用检查按租户过滤（他租户对模板的引用不阻断属主删除）。
    """
    template = await fg_service.get_template(session, template_id)
    _ensure_template_writable(template)
    referenced = (
        await session.execute(
            apply_tenant_filter(
                select(Report).where(Report.template_id == template_id).limit(1), Report,
            )
        )
    ).scalar_one_or_none()
    referenced_ai = (
        await session.execute(
            apply_tenant_filter(
                select(AiResult).where(AiResult.template_id == template_id).limit(1), AiResult,
            )
        )
    ).scalar_one_or_none()
    if referenced is not None or referenced_ai is not None:
        raise ConflictError(
            "模板已被报告或 AI 结果引用，为保证历史结果可回溯不允许删除",
            data={
                "template_id": template_id,
                "referenced_by_report": referenced is not None,
                "referenced_by_ai_result": referenced_ai is not None,
            },
        )
    template.is_active = False
    await session.commit()
    logger.info("template_deleted | template_id=%s | name=%s", template_id, template.name)
    return {"code": 0, "message": "success", "data": {"template_id": template_id, "deleted": True, "soft": True}}


@router.get("/form-graph/related/{form_no}", summary="G1 查询表单关联关系（GBZ 331 图谱，Neo4j 优先/内存降级）")
async def related_forms(form_no: str) -> dict:
    """按表单编号查询关联关系（上游依赖 + 下游引用），供填报准备引导与数据复用。"""
    from app.services import form_graph_service

    data = await form_graph_service.related_forms(form_no)
    return {"code": 0, "message": "success", "data": data}


@router.post("/form-graph/sync", summary="G2 同步表单关联关系到 Neo4j 图谱")
async def sync_form_graph() -> dict:
    """把 GBZ 331-2024 表单关联规则（内置常量）MERGE 写入 Neo4j；不可达时降级内存图。"""
    from app.services import form_graph_service

    result = await form_graph_service.sync_to_neo4j()
    message = "已同步 Neo4j" if result["backend"] == "neo4j" else "Neo4j 不可达，已使用内存图（关系规则照常可用）"
    return {"code": 0, "message": message, "data": result}


@router.get("/{template_id}/related", summary="G3 查询模板的关联表单（填报准备引导）")
async def related_templates(template_id: str, session: DbSession) -> dict:
    """按模板 schema 的 template_no（或名称反查表号）查询关联表单。"""
    from app.services import form_graph_service

    template = await fg_service.get_template(session, template_id)
    schema_no = str((template.schema_json or {}).get("template_no") or "").upper()
    # template_no 反查表号（如 "GBZ331-C11"/"CUSTOM-xxx" → "C.11"；自定义导入取最长命中）
    candidates = [key for key in form_graph_service.form_nos()
                  if re.search(rf"(^|[^0-9A-Z]){re.escape(key.replace('.', ''))}([^0-9]|$)|{re.escape(key)}", schema_no)]
    form_no = max(candidates, key=len) if candidates else ""
    data = await form_graph_service.related_forms(form_no) if form_no else {
        "form_no": "", "backend": "memory", "related": [],
    }
    return {"code": 0, "message": "success", "data": {**data, "template_id": template_id}}


@router.post("/import", summary="D6 上传 .docx / .xlsx 模板并解析为 Schema（RT-02，支持标注标准类型）")
async def import_template(
    session: DbSession,
    user: CurrentUser,
    file: UploadFile = File(...),
    standard_type: str = Form(default=StandardType.CUSTOM.value),
    category: Optional[str] = Form(default=None),
    is_public: Optional[bool] = Form(default=None),
) -> dict:
    """上传 .docx / .xlsx 模板，解析为 schema_json 并入库（RT-02）。

    约束（B2）：.docx（python-docx 不支持 .doc）与 .xlsx（openpyxl 不支持 .xls），
    旧版二进制格式需先另存为新格式；单文件 ≤ 20MB；流式读取限长，避免大文件整读入内存。

    可选表单字段（2026-09 扩展，向前兼容——不传时行为与历史一致）：
    - ``standard_type``：模板类型（gbz331 / national_special / custom，默认 custom）；
      前端在「GBZ 331 标准模板」等页签下上传时透传页签类型；
    - ``category``：分类；未指定时标准模板按标题/表号推导（附录 C→调查记录表 /
      D→采样原始记录 / 附录 H→检测报告），custom 恒为 other；
    - ``is_public``：是否公开；未指定时标准模板默认公开（对齐内置模板，可进对话
      模板选择器），custom 默认私有（历史行为）。
    """
    filename = file.filename or ""
    standard_type = (standard_type or StandardType.CUSTOM.value).strip().lower() or StandardType.CUSTOM.value
    if standard_type not in _IMPORT_STANDARD_TYPES:
        raise BadRequestError(
            "standard_type 取值非法（gbz331 / national_special / custom）", code=ErrorCode.BAD_REQUEST
        )
    category = (category or "").strip() or None
    is_standard = standard_type != StandardType.CUSTOM.value
    safe_name = os.path.basename(filename)
    suffix = os.path.splitext(safe_name)[1].lower()
    if suffix not in (".docx", ".xlsx"):
        raise BadRequestError(
            "仅支持 .docx / .xlsx 模板文件（.doc / .xls 为旧版二进制格式，请先用 Office 另存为 .docx / .xlsx）",
            code=ErrorCode.BAD_REQUEST,
        )
    settings = get_settings()
    max_bytes = TEMPLATE_IMPORT_MAX_MB * 1024 * 1024
    os.makedirs(settings.upload_dir, exist_ok=True)
    template_id = fg_service.new_uuid()
    file_path = os.path.join(settings.upload_dir, f"{template_id}_{safe_name}")
    size = 0
    try:
        with open(file_path, "wb") as handle:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise BadRequestError(
                        f"模板文件过大（≤{TEMPLATE_IMPORT_MAX_MB}MB）", code=ErrorCode.BAD_REQUEST
                    )
                handle.write(chunk)
    except OSError as exc:
        logger.error("template_import_write_failed | error=%s", exc)
        raise BadRequestError(f"模板文件保存失败：{exc}") from exc
    if size == 0:
        raise BadRequestError("模板文件内容为空")
    head = b""
    with open(file_path, "rb") as handle:
        head = handle.read(8)
    if not head.startswith(b"PK"):
        # .docx / .xlsx 本质是 ZIP 容器（PK\x03\x04），扩展名正确但内容不符时明确拒绝
        raise BadRequestError("文件内容不是有效的 .docx / .xlsx（ZIP）格式，请重新导出后上传")

    parser = _xlsx_to_schema if suffix == ".xlsx" else _docx_to_schema
    schema, warnings = parser(file_path, os.path.splitext(os.path.basename(filename))[0])
    # 原格式渲染支持：xlsx_placeholder 模板把原表（占位符规整为 [[N]]）落到
    # data_dir/331-excel-models/，C8 下载按 source_xlsx 寻址回写
    if suffix == ".xlsx" and schema.get("render_mode") == "xlsx_placeholder" and schema.get("source_xlsx"):
        try:
            from app.core.xlsx_schema_importer import normalize_placeholder_brackets

            models_dir = os.path.join(settings.data_dir, "331-excel-models")
            os.makedirs(models_dir, exist_ok=True)
            model_path = os.path.join(models_dir, schema["source_xlsx"])
            normalized = await asyncio.to_thread(normalize_placeholder_brackets, file_path, model_path)
            object_storage.replicate(model_path)  # minio 模式：原表模板同步对象存储
            if normalized:
                warnings.append(f"已将 {normalized} 个单括号占位符 [N] 规整为 [[N]]（原格式渲染要求）")
        except OSError as exc:
            logger.error("template_import_model_copy_failed | error=%s", exc)
            warnings.append(f"原表模板落盘失败，原格式导出将不可用：{exc}")
    # minio 正式存储口径：解析完成后上传（MINIO_KEEP_LOCAL_CACHE=false 时即清本地副本；
    # 模板原文件后续不再本地消费，下载/渲染按需经 ensure_local 回源）
    object_storage.replicate(file_path)
    errors = _ENGINE.validate_schema(schema)
    if errors:
        warnings.extend(f"{item['field']}: {item['message']}" for item in errors)
    resolved_category = category or (_derive_standard_category(schema) if is_standard else "other")
    resolved_public = is_public if is_public is not None else is_standard
    template = Template(
        template_id=template_id,
        name=os.path.splitext(os.path.basename(filename))[0],
        standard_type=standard_type,
        category=resolved_category,
        schema_json=schema,
        description="由标准模板文件解析导入" if is_standard else "由自定义模板文件解析生成",
        version=1,
        is_public=resolved_public,
        is_active=True,
        file_path=file_path,
        created_by=user,
    )
    session.add(template)
    await session.flush()
    from app.services import template_version_service as version_service

    await version_service.create_version(
        session, template, change_type="import", schema_json=schema,
        changelog=f"由 .{suffix.lstrip('.')} 模板解析导入", edited_by=user,
    )
    await session.commit()
    logger.info(
        "template_imported | template_id=%s | standard_type=%s | category=%s | warnings=%d",
        template_id, standard_type, resolved_category, len(warnings),
    )
    return {
        "code": 0,
        "message": "success",
        "data": {
            "template_id": template_id,
            "name": template.name,
            "standard_type": standard_type,
            "category": resolved_category,
            "schema_json": schema,
            "file_path": file_path,
            "parse_warnings": warnings,
        },
    }


def _xlsx_to_schema(file_path: str, name: str) -> tuple[dict, List[str]]:
    """解析 .xlsx 表单模板为 Schema（RT-02，双模式）。

    - **占位符模式**：识别 ``[[N]]``/``[N]`` 整格占位符 → 字段/表格列携带
      ``placeholder_id``（与原格式渲染对接），支持动态表格（两级表头拍平）、
      固定行表单（行头·列头组合 label）、标量键值三类布局（GBZ 331
      C.11/C.30/D.1 为典型样例）；
    - **启发式兜底**：无占位符的普通模板回退通用启发式（每工作表 → 章节；
      ≥3 非空格行为表格列头；1~2 非空格行为标量字段），保持既有导入能力。
    """
    from app.core.xlsx_schema_importer import build_schema_from_xlsx

    schema, warnings = build_schema_from_xlsx(file_path, name)
    has_placeholder = any(
        field_list.get("placeholder_id") or (field_list.get("table") or {}).get("columns")
        for field_list in schema.get("sections", [])
    )
    if has_placeholder:
        return schema, warnings
    return _legacy_heuristic_schema(file_path, name, warnings)


def _legacy_heuristic_schema(file_path: str, name: str, warnings: List[str]) -> tuple[dict, List[str]]:
    """无占位符模板的启发式解析（保留历史行为，作为占位符模式的兜底）。"""
    import hashlib

    template_no = f"CUSTOM-{int(hashlib.md5(name.encode('utf-8')).hexdigest(), 16) % 100000:05d}"
    try:
        import openpyxl
    except ImportError:
        warnings.append("openpyxl 未安装，已生成最小 Schema（仅标题），请安装依赖后重新导入")
        return ({
            "schema_version": "1.0",
            "template_no": template_no,
            "title": name,
            "placeholder": None,
            "sections": [],
        }, warnings)

    workbook = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
    sections: List[dict] = []
    order = 0
    for sheet in workbook.worksheets:
        sheet_title = str(sheet.title or "").strip() or f"工作表{order + 1}"
        fields: List[dict] = []
        tables: List[List[str]] = []
        current_header: Optional[List[str]] = None
        data_rows = 0
        for row in sheet.iter_rows(values_only=True):
            cells = [str(cell).strip() for cell in row if cell is not None and str(cell).strip()]
            if len(cells) >= 3:
                if current_header is None:
                    current_header = cells
                else:
                    data_rows += 1  # 表头后的示例数据行：仅计最小行数
                continue
            if current_header is not None:
                tables.append((current_header, data_rows))
                current_header, data_rows = None, 0
            label = cells[0].rstrip("：:").strip() if cells else ""
            if label and len(label) <= 30:
                fields.append({"key": f"field_{len(fields) + 1}", "label": label,
                               "type": "string", "required": False})
        if current_header is not None:
            tables.append((current_header, data_rows))
        if fields:
            order += 1
            sections.append({
                "key": f"sheet_{order}", "title": sheet_title, "order": order, "fields": fields,
            })
        for header, min_rows in tables:
            columns = [
                {"key": f"col_{index + 1}", "label": header_cell or f"列{index + 1}", "type": "string"}
                for index, header_cell in enumerate(header)
            ]
            order += 1
            sections.append({
                "key": f"table_{order}", "title": f"{sheet_title}-表格",
                "order": order,
                "table": {"columns": columns, "row_rule": {"dynamic": True, "min_rows": min_rows or 1}},
            })
        if not fields and not tables:
            warnings.append(f"工作表「{sheet_title}」未识别到字段或表格列头，已跳过")
    workbook.close()
    if not sections:
        warnings.append("未在工作簿中识别到字段或表格，生成空 Schema")
    return ({
        "schema_version": "1.0",
        "template_no": template_no,
        "title": name,
        "placeholder": None,
        "sections": sections,
    }, warnings)


def _docx_to_schema(file_path: str, name: str) -> tuple[dict, List[str]]:
    """解析 .docx 表格与段落为模板 Schema（RT-02）。

    解析策略：每个表格 → 一个表格章节（首行为列头）；连续非空段落 → 标量字段章节。
    """
    import hashlib

    template_no = f"CUSTOM-{int(hashlib.md5(name.encode('utf-8')).hexdigest(), 16) % 100000:05d}"
    warnings: List[str] = []
    try:
        import docx
    except ImportError:
        warnings.append("python-docx 未安装，已生成最小 Schema（仅标题），请安装依赖后重新导入")
        return ({
            "schema_version": "1.0",
            "template_no": template_no,
            "title": name,
            "placeholder": None,
            "sections": [],
        }, warnings)

    document = docx.Document(file_path)
    sections: List[dict] = []
    order = 0
    for table in document.tables:
        rows = [[cell.text.strip() for cell in row.cells] for row in table.rows]
        if not rows:
            continue
        headers = rows[0]
        columns = [
            {"key": f"col_{index + 1}", "label": header or f"列{index + 1}", "type": "string"}
            for index, header in enumerate(headers)
        ]
        order += 1
        sections.append({
            "key": f"table_{order}",
            "title": f"表格{order}",
            "order": order,
            "table": {"columns": columns, "row_rule": {"dynamic": True, "min_rows": len(rows) - 1 or 1}},
        })
    paragraphs = [p.text.strip() for p in document.paragraphs if p.text.strip()]
    fields = []
    for index, text in enumerate(paragraphs[:60]):
        clean = text.rstrip("：:").strip()
        if not clean or len(clean) > 30:
            continue
        fields.append({"key": f"field_{index + 1}", "label": clean, "type": "string", "required": False})
    if fields:
        order += 1
        sections.insert(0, {"key": "basic_info", "title": "基本信息", "order": 1, "fields": fields})
    if not sections:
        warnings.append("未在文档中识别到表格或字段，生成空 Schema")
    return ({
        "schema_version": "1.0",
        "template_no": template_no,
        "title": name,
        "placeholder": None,
        "sections": sections,
    }, warnings)


@router.post("/{template_id}/fill", summary="D7 模板精准填充（非对话方式）")
async def fill_template(template_id: str, payload: TemplateFillRequest, session: DbSession) -> dict:
    """按模板 Schema 精准填充（FG-01~04），结果落 ai_results 并返回 C7 结构。"""
    template = await fg_service.get_template(session, template_id)
    task = await task_service.get_task(session, payload.task_id)
    source_data = dict(payload.source_data or {})
    if payload.overrides:
        # S1：overrides 与 source_data["overrides"] 合并后透传（服务端从 source_data 提取）
        merged = dict(source_data.get("overrides") or {})
        merged.update(payload.overrides)
        source_data["overrides"] = merged
    texts, _missing = await material_service.load_material_texts(
        session, list(source_data.get("material_ids") or [])
    )
    result = await fg_service.fill_template(
        session, template=template, task=task, source_data=source_data,
        material_texts=texts,
    )
    await session.commit()
    return {"code": 0, "message": "success", "data": result}


@router.post("/fill-batch", summary="D8 一键批量填充全套表单（FG-05，≤20）")
async def fill_batch(payload: TemplateFillBatchRequest, session: DbSession) -> dict:
    """一键批量填充（FG-05 / LIM-02：超限 40002；部分失败不阻断其余）。"""
    task = await task_service.get_task(session, payload.task_id)
    texts, _missing = await material_service.load_material_texts(
        session, list(payload.source_data.get("material_ids") or [])
    )
    result = await fg_service.fill_batch(
        session, template_ids=payload.template_ids, task=task,
        source_data=payload.source_data, material_texts=texts,
    )
    await session.commit()
    return {"code": 0, "message": "success", "data": result}


# ---------------------------------------------------------------- D9~D12 自定义校验规则
def _rule_payload(rule: CustomRule) -> dict:
    return {
        "rule_id": rule.rule_id,
        "template_id": rule.template_id,
        "name": rule.name,
        "expression": rule.expression,
        "severity": rule.severity,
        "message": rule.message,
        "is_active": rule.is_active,
        "created_at": rule.created_at,
    }


@router.get("/{template_id}/rules", summary="D9 自定义校验规则列表")
async def list_rules(template_id: str, session: DbSession) -> dict:
    """模板自定义校验规则列表（CR-01，契约 §1.3 完整分页结构）。"""
    await fg_service.get_template(session, template_id)
    rows = (
        await session.execute(
            select(CustomRule).where(CustomRule.template_id == template_id).order_by(CustomRule.created_at.desc())
        )
    ).scalars().all()
    items = [_rule_payload(r) for r in rows]
    return {"code": 0, "message": "success",
            "data": build_page_data(items, 1, len(items) or 1, len(items))}


@router.post("/{template_id}/rules", summary="D10 新增自定义校验规则")
async def create_rule(template_id: str, payload: CustomRuleCreate, session: DbSession) -> dict:
    """新增模板校验规则（CR-01）。"""
    await fg_service.get_template(session, template_id)
    rule = CustomRule(
        rule_id=fg_service.new_uuid(),
        template_id=template_id,
        name=payload.name,
        expression=payload.expression,
        severity=payload.severity,
        message=payload.message,
        is_active=payload.is_active,
    )
    session.add(rule)
    await session.commit()
    return {"code": 0, "message": "success", "data": _rule_payload(rule)}


@router.put("/{template_id}/rules/{rule_id}", summary="D11 更新校验规则")
async def update_rule(template_id: str, rule_id: str, payload: CustomRuleCreate, session: DbSession) -> dict:
    """更新模板校验规则（CR-01）。"""
    rule = await _get_rule(session, template_id, rule_id)
    for field in ("name", "expression", "severity", "message", "is_active"):
        setattr(rule, field, getattr(payload, field))
    await session.commit()
    return {"code": 0, "message": "success", "data": _rule_payload(rule)}


@router.delete("/{template_id}/rules/{rule_id}", summary="D12 删除校验规则")
async def delete_rule(template_id: str, rule_id: str, session: DbSession) -> dict:
    """删除模板校验规则（CR-01）。"""
    rule = await _get_rule(session, template_id, rule_id)
    await session.delete(rule)
    await session.commit()
    return {"code": 0, "message": "success", "data": {"rule_id": rule_id, "deleted": True}}


async def _get_rule(session, template_id: str, rule_id: str) -> CustomRule:  # noqa: ANN001
    rule = (
        await session.execute(
            select(CustomRule).where(CustomRule.rule_id == rule_id, CustomRule.template_id == template_id)
        )
    ).scalar_one_or_none()
    if rule is None:
        raise NotFoundError(f"校验规则不存在：{rule_id}")
    return rule
