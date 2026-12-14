# -*- coding: utf-8 -*-
"""知识库标准管理接口（I1~I6，DR-01~04）与多标准对比（N1~N4，DR-05）。

MT-02 功能包门控：本路由组挂 ``require_menu("/standards")``（未分配「知识库」
功能包的租户一律 403；standards 元数据属共享只读白名单的**行级**写保护不变，
功能包门控是**入口级**前置，两层互不替代）。
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request, UploadFile
from pydantic import ValidationError
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.api.deps import CurrentUser, DbSession, PageParams, extract_upload_files
from app.config import get_settings
from app.constants import ErrorCode
from app.core.errors import BadRequestError
from app.core.tenant import require_menu
from app.models import Standard
from app.schemas.gov import StandardImportRequest
from app.schemas.p1 import StandardCompareRequest, StandardLimitImportRequest
from app.services import standard_compare_service, standard_service
from app.utils.logging import get_logger
from app.utils.pagination import build_page_data

logger = get_logger(__name__)

router = APIRouter(
    prefix="/api/standards", tags=["standards"],
    dependencies=[Depends(require_menu("/standards"))],  # MT-02 功能包门控
)


def _summary(row: Standard, has_update: Optional[bool] = None, new_version: Optional[str] = None) -> dict:
    data = {
        "standard_id": row.standard_id,
        "standard_no": row.standard_no,
        "name": row.name,
        "standard_system": row.standard_system,
        "category": row.category,
        "version": row.version,
        "status": row.status,
        "effective_date": row.effective_date,
    }
    if has_update is not None:
        data.update({"has_update": has_update, "new_version": new_version,
                     "last_checked_at": row.last_checked_at,
                     "last_checked_result": row.last_checked_result})
    return data


# ---------------------------------------------------------------- N1~N4 多标准对比（DR-05）
# 注意：以下路由必须位于 /{standard_id} 通配路由之前，否则会被通配路由抢先匹配
@router.post("/compare", summary="N1 多标准限值对比（DR-05，确定性查表）")
async def compare_standards(payload: StandardCompareRequest, session: DbSession) -> dict:
    """多标准限值对比：查 standard_limits → 单位换算 → 差异说明与越限判定。

    确定性查表，不调用 LLM、不落 ai_results（需要 LLM 评价结论时用 AI-05 对话链路）。
    """
    result = await standard_compare_service.compare_limits(
        session,
        substance=payload.substance,
        systems=payload.systems,
        scenario=payload.scenario,
        exposure_value=payload.exposure_value,
        exposure_unit=payload.exposure_unit,
        task_id=payload.task_id,
    )
    return {"code": 0, "message": "success", "data": result}


@router.get("/limits", summary="N2 限值参考数据分页查询（DR-05）")
async def list_limits(
    session: DbSession,
    page: PageParams,
    substance: Optional[str] = Query(default=None, description="危害因素名称（模糊）"),
    cas_no: Optional[str] = Query(default=None),
    standard_system: Optional[str] = Query(default=None),
    hazard_category: Optional[str] = Query(default=None),
    limit_type: Optional[str] = Query(default=None),
    standard_no: Optional[str] = Query(default=None),
    is_active: bool = Query(default=True),
) -> dict:
    """限值参考数据分页查询（限值库维护入口，DR-05）。"""
    rows, total = await standard_compare_service.list_limits(
        session, substance=substance, cas_no=cas_no, standard_system=standard_system,
        hazard_category=hazard_category, limit_type=limit_type, standard_no=standard_no,
        is_active=is_active, page=page[0], page_size=page[1],
    )
    items = [standard_compare_service.limit_to_item(row, include_meta=True) for row in rows]
    return {"code": 0, "message": "success", "data": build_page_data(items, page[0], page[1], total)}


@router.post("/limits", summary="N3 限值数据批量录入/导入（DR-05，≤100 条）")
async def import_limits(payload: StandardLimitImportRequest, session: DbSession, user: CurrentUser) -> dict:
    """限值数据 upsert 导入（幂等键：standard_system+standard_no+substance+limit_type+version）。"""
    result = await standard_compare_service.upsert_limits(
        session, items=[item.model_dump() for item in payload.items], created_by=user
    )
    await session.commit()
    return {"code": 0, "message": "success", "data": result}


@router.delete("/limits/{limit_id}", summary="N4 删除限值数据（软删，保留追溯）")
async def delete_limit(limit_id: str, session: DbSession) -> dict:
    """删除限值数据（is_active=false，历史保留可追溯）。"""
    result = await standard_compare_service.deactivate_limit(session, limit_id)
    await session.commit()
    return {"code": 0, "message": "success", "data": result}


def _decode_upload_text(raw: bytes) -> str:
    """标准原文文本解码（utf-8 优先，gbk 兜底，其余按 utf-8 忽略错误字节）。"""
    for encoding in ("utf-8", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore")


def _validation_error_data(exc: ValidationError) -> list[dict[str, str]]:
    """把 pydantic 校验错误映射为统一响应包 data 结构（与 RequestValidationError 一致）。"""
    return [
        {"field": ".".join(str(part) for part in item.get("loc", [])) or "body",
         "message": str(item.get("msg", "校验失败"))}
        for item in exc.errors()
    ]


async def _parse_import_request(request: Request) -> StandardImportRequest:
    """I1 请求解析：JSON 与 multipart 双形态（契约 I1：file? 可选标准原文）。

    multipart 时表单字段承载元数据；``file`` 上传的标准原文在未显式提供 content 时
    解码为文本内容（utf-8/gbk）。
    """
    content_type = request.headers.get("content-type", "")
    if not content_type.startswith("multipart/form-data"):
        try:
            return StandardImportRequest.model_validate(await request.json())
        except ValidationError as exc:
            raise BadRequestError("参数错误", data=_validation_error_data(exc))
        except Exception as exc:  # noqa: BLE001 - JSON 解析失败统一为参数错误
            raise BadRequestError(f"请求体解析失败：{exc}")

    form = await request.form()
    fields: dict[str, str] = {}
    upload: Optional[UploadFile] = None
    for key, value in form.multi_items():
        if isinstance(value, (UploadFile, StarletteUploadFile)):
            if key == "file":
                upload = value  # starlette.UploadFile 与 fastapi.UploadFile 读取接口一致
        else:
            fields[key] = value
    try:
        payload = StandardImportRequest(**fields)
    except ValidationError as exc:
        raise BadRequestError("参数错误", data=_validation_error_data(exc))
    if upload is not None and not (payload.content or "").strip():
        raw = await upload.read()
        payload = payload.model_copy(update={"content": _decode_upload_text(raw)})
    return payload


@router.post("", summary="I1 导入单个标准（DR-01）")
async def import_standard(request: Request, session: DbSession, user: CurrentUser) -> dict:
    """导入标准（DR-01）：元数据入库 + 异步向量化（未配置向量库时自动降级）。

    请求体支持 JSON 或 multipart（契约 I1：`file?` 可选标准原文，取文本作为 content）。
    """
    payload = await _parse_import_request(request)
    result = await standard_service.import_standard(
        session, standard_no=payload.standard_no, name=payload.name, content=payload.content,
        effective_date=payload.effective_date, standard_system=payload.standard_system,
        category=payload.category, created_by=user,
    )
    await session.commit()
    return {
        "code": 0,
        "message": "success",
        "data": {
            "standard_id": result["standard"].standard_id,
            "standard_no": result["standard"].standard_no,
            "version": result["standard"].version,
            "status": result["standard"].status,
            "vector_collection": result["vector_collection"],
            "warnings": result["warnings"],
        },
    }


@router.post("/import", summary="I2 批量导入标准文档（≤10 文件）")
async def import_files(
    request: Request,
    session: DbSession,
    user: CurrentUser,
) -> dict:
    """批量导入标准文档（LIM-01）。

    multipart 字段 ``files[]``（契约 I2 / 前端 FormData，兼容 ``files``），
    超过 ``MAX_UPLOAD_FILES_PER_BATCH`` 返回 40002。
    """
    files = await extract_upload_files(request)
    limit = get_settings().max_upload_files_per_batch
    if len(files) > limit:
        raise BadRequestError(
            f"单次导入文件数超过限制（≤{limit}），实际 {len(files)}",
            code=ErrorCode.BATCH_LIMIT_EXCEEDED,
            data={"limit": limit, "actual": len(files),
                  "message": "标准批量导入单次最多 10 个文件，请分批导入"},
        )
    if not files:
        raise BadRequestError("未接收到任何上传文件（字段名：files[]）", code=ErrorCode.BAD_REQUEST)
    payload = [(upload.filename or "unnamed", await upload.read()) for upload in files]
    result = await standard_service.import_files(session, files=payload, created_by=user)
    await session.commit()
    return {"code": 0, "message": "success", "data": result}


@router.get("", summary="I3 标准查询检索（DR-04）")
async def search_standards(
    session: DbSession,
    page: PageParams,
    standard_no: Optional[str] = Query(default=None),
    keyword: Optional[str] = Query(default=None, description="关键词（命中编号/名称/分类 + 向量语义检索）"),
    standard_system: Optional[str] = Query(default=None),
    category: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
) -> dict:
    """标准查询检索：SQL 条件 + 向量语义检索（DR-04）。"""
    rows, total, hits = await standard_service.search_standards(
        session, standard_no=standard_no, keyword=keyword, standard_system=standard_system,
        category=category, status=status, page=page[0], page_size=page[1],
    )
    data = build_page_data([_summary(r) for r in rows], page[0], page[1], total)
    data["semantic_hits"] = hits[:10]
    return {"code": 0, "message": "success", "data": data}


@router.get("/updates", summary="I6 标准更新追踪列表（DR-02）")
async def list_updates(session: DbSession) -> dict:
    """标准更新追踪列表（数据源为 SYNC_SCHEDULE 定时任务检查结果）。"""
    rows = await standard_service.list_updates(session)
    items = [
        _summary(
            row,
            has_update=standard_service.has_update(row),
            new_version=row.version if standard_service.has_update(row) else None,
        )
        for row in rows
    ]
    # DEFECT-016：契约 §1.3 完整分页结构
    return {"code": 0, "message": "success",
            "data": build_page_data(items, 1, len(items) or 1, len(items))}


@router.post("/updates/run", summary="I6-扩展 立即执行一次标准更新检查（DR-02）")
async def run_update_check(session: DbSession) -> dict:
    """立即执行一次标准更新检查（供外部调度器调用；P0 为显式降级检查）。"""
    results = await standard_service.check_updates(session)
    await session.commit()
    return {"code": 0, "message": "success", "data": {"items": results, "total": len(results)}}


@router.get("/{standard_id}", summary="I4 标准详情")
async def get_standard(standard_id: str, session: DbSession) -> dict:
    """标准详情（含正文与向量集合映射）。"""
    row = await standard_service.get_standard(session, standard_id)
    return {
        "code": 0,
        "message": "success",
        "data": {
            **_summary(row),
            "content": row.content,
            "source_type": row.source_type,
            "file_path": row.file_path,
            "vector_collection": row.vector_collection,
            "last_checked_at": row.last_checked_at,
            "last_checked_result": row.last_checked_result,
        },
    }


@router.get("/{standard_id}/versions", summary="I5 标准版本历史（DR-03）")
async def list_versions(standard_id: str, session: DbSession) -> dict:
    """同编号标准的全部版本（版本倒序，DR-03）。"""
    rows = await standard_service.list_versions(session, standard_id)
    items = [
        {
            "standard_id": row.standard_id,
            "standard_no": row.standard_no,
            "version": row.version,
            "status": row.status,
            "effective_date": row.effective_date,
            "created_at": row.created_at,
        }
        for row in rows
    ]
    # DEFECT-016：契约 §1.3 完整分页结构
    return {"code": 0, "message": "success",
            "data": build_page_data(items, 1, len(items) or 1, len(items))}
