# -*- coding: utf-8 -*-
"""模板在线编辑与版本管理服务（RT-03 / RT-04，表 ``template_versions``）。

设计（契约 §4.4-3）：对齐 prompts/prompt_versions 成熟模式 ——
- **保存即建版本**：schema_json 快照不可变，历史全保留；
- **回滚以新版本写回**（change_type=rollback），不物理删除任何历史；
- **is_active 唯一**：同一模板仅一条生效，且其 version 必须等于 ``templates.version``
  （应用层强制，本模块 :func:`sync_active_version` 统一维护）；
- **乐观锁**：编辑请求携带 ``base_version``，与 ``templates.version`` 不一致返回 40901。
"""

from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import ErrorCode, TemplateChangeType
from app.core.errors import ConflictError, NotFoundError
from app.core.tenant import apply_tenant_filter
from app.models import Template, TemplateVersion
from app.utils.logging import get_logger, log_calls

logger = get_logger(__name__)


def new_uuid() -> str:
    import uuid

    return str(uuid.uuid4())


# ---------------------------------------------------------------- 版本写入
@log_calls
async def create_version(
    session: AsyncSession,
    template: Template,
    *,
    change_type: str,
    schema_json: dict[str, Any],
    name: Optional[str] = None,
    changelog: Optional[str] = None,
    base_version: Optional[int] = None,
    edited_by: Optional[str] = None,
) -> TemplateVersion:
    """为新 schema 写入下一版本并迁移 is_active（保存即建版本）。

    Note:
        调用方负责提交事务；本函数同时更新 ``templates.version`` / ``templates.schema_json``，
        保证「templates.version == active 版本号」的应用层约束。
    """
    if change_type not in TemplateChangeType.values():
        raise ConflictError(f"change_type 取值非法：{change_type}")

    current_version = int(template.version or 0)
    # 幂等保护：schema 未变化且当前版本已存在时不重复建版（避免 D4 无 schema 变更时刷版本号）
    active = await get_active_version(session, template.template_id)
    if (
        active is not None
        and active.schema_json == schema_json
        and active.name == (name or template.name)
        and change_type == TemplateChangeType.EDIT.value
    ):
        logger.debug("template_version_skip_noop | template_id=%s", template.template_id)
        return active

    if active is not None:
        active.is_active = False

    # 版本号取「历史最大版本 + 1」（首版为 1），避免新建模板（version=1）被跳号为 2
    # MT-B2 S-03：版本查询补 include_shared 过滤（版本行继承模板归属，口径一致）
    last_version = (
        await session.execute(
            apply_tenant_filter(
                select(TemplateVersion.version)
                .where(TemplateVersion.template_id == template.template_id)
                .order_by(TemplateVersion.version.desc())
                .limit(1),
                TemplateVersion, include_shared=True,
            )
        )
    ).scalar_one_or_none()
    next_version_no = (int(last_version) + 1) if last_version is not None else 1

    version = TemplateVersion(
        version_id=new_uuid(),
        template_id=template.template_id,
        version=next_version_no,
        name=name or template.name,
        schema_json=schema_json,
        change_type=change_type,
        changelog=(changelog or "")[:512] or None,
        base_version=base_version,
        is_active=True,
        edited_by=edited_by,
        # MT-B2 S-03：版本行**继承模板归属**（不用 tenant_values——seeds/runner 在
        # 应用启动期无租户上下文调用 ensure_initial_version，tenant_values 会抛
        # TenantContextError；平台模板版本行保持 NULL，随模板混合归属可读）
        tenant_id=template.tenant_id,
    )
    session.add(version)
    template.schema_json = schema_json
    template.version = version.version
    await session.flush()
    logger.info(
        "template_version_created | template_id=%s | version=%d | change_type=%s",
        template.template_id, version.version, change_type,
    )
    return version


@log_calls
async def ensure_initial_version(
    session: AsyncSession,
    template: Template,
    *,
    edited_by: Optional[str] = None,
    changelog: str = "P1 上线初始化基线版本",
) -> Optional[TemplateVersion]:
    """为存量模板补建 v1 快照（seeds 幂等调用：已有任何版本时跳过）。"""
    existing = (
        await session.execute(
            apply_tenant_filter(
                select(TemplateVersion)
                .where(TemplateVersion.template_id == template.template_id)
                .limit(1),
                TemplateVersion, include_shared=True,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        await sync_active_version(session, template)
        return None
    version = TemplateVersion(
        version_id=new_uuid(),
        template_id=template.template_id,
        version=1,
        name=template.name,
        schema_json=template.schema_json,
        change_type=TemplateChangeType.CREATE.value,
        changelog=changelog[:512],
        base_version=None,
        is_active=True,
        edited_by=edited_by or "seed",
        # MT-B2 S-03：同 create_version，版本行继承模板归属（启动期无租户上下文安全）
        tenant_id=template.tenant_id,
    )
    session.add(version)
    template.version = 1
    await session.flush()
    logger.info("template_initial_version_backfilled | template_id=%s", template.template_id)
    return version


@log_calls
async def sync_active_version(session: AsyncSession, template: Template) -> None:
    """应用层一致性保障：``templates.version`` 始终等于 active 版本号。

    修复存量数据（版本行存在但指针漂移）的不一致；无版本行时跳过。
    """
    active = await get_active_version(session, template.template_id)
    if active is None:
        return
    if active.version != int(template.version or 0):
        logger.warning(
            "template_version_pointer_drift | template_id=%s | pointer=%s | active=%s",
            template.template_id, template.version, active.version,
        )
        template.version = active.version
        template.schema_json = active.schema_json
        await session.flush()


# ---------------------------------------------------------------- 版本读取
@log_calls
async def get_active_version(session: AsyncSession, template_id: str) -> Optional[TemplateVersion]:
    """取当前生效版本（无则 None）。

    MT-B2 S-03：include_shared 过滤（平台模板版本行 NULL + 本租户版本行可见，
    其他租户私有模板版本不可见；路由层已先经模板归属校验，此处纵深防御）。
    """
    return (
        await session.execute(
            apply_tenant_filter(
                select(TemplateVersion)
                .where(TemplateVersion.template_id == template_id, TemplateVersion.is_active.is_(True))
                .order_by(TemplateVersion.version.desc())
                .limit(1),
                TemplateVersion, include_shared=True,
            )
        )
    ).scalar_one_or_none()


@log_calls
async def list_versions(
    session: AsyncSession, template_id: str, *, page: int = 1, page_size: int = 20
) -> tuple[list[TemplateVersion], int]:
    """O1 版本历史列表（version 倒序）。

    MT-B2 S-03：include_shared 过滤（同 get_active_version 口径）。
    """
    stmt = apply_tenant_filter(
        select(TemplateVersion)
        .where(TemplateVersion.template_id == template_id)
        .order_by(TemplateVersion.version.desc()),
        TemplateVersion, include_shared=True,
    )
    return await paginate_versions(session, stmt, page, page_size)


async def paginate_versions(
    session: AsyncSession, stmt: Any, page: int, page_size: int
) -> tuple[list[TemplateVersion], int]:
    """本模块内分页（避免依赖 utils.pagination 造成循环导入的统一入口）。"""
    from app.utils.pagination import paginate

    return await paginate(session, stmt, page, page_size)


@log_calls
async def get_version(
    session: AsyncSession, template_id: str, version: Any
) -> TemplateVersion:
    """O2 指定版本内容；``version='latest'`` 取当前生效版本。"""
    if str(version).lower() in ("latest", "active"):
        row = await get_active_version(session, template_id)
        if row is None:
            raise NotFoundError(
                f"模板暂无版本快照：{template_id}（请先执行 seeds/ 补建 v1）", code=ErrorCode.NOT_FOUND
            )
        return row
    try:
        version_no = int(version)
    except (TypeError, ValueError) as exc:
        raise NotFoundError(f"版本号非法：{version}", code=ErrorCode.NOT_FOUND) from exc
    row = (
        await session.execute(
            apply_tenant_filter(
                select(TemplateVersion).where(
                    TemplateVersion.template_id == template_id, TemplateVersion.version == version_no
                ),
                TemplateVersion, include_shared=True,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"模板版本不存在：{template_id} v{version_no}", code=ErrorCode.NOT_FOUND)
    return row


@log_calls
async def rollback_version(
    session: AsyncSession,
    template: Template,
    *,
    target_version: int,
    changelog: Optional[str] = None,
    edited_by: Optional[str] = None,
) -> TemplateVersion:
    """O3 回滚：把历史版本 schema 作为**新版本**写回（不删历史，is_active 迁移）。"""
    target = await get_version(session, template.template_id, target_version)
    if target.version == int(template.version or 0):
        raise ConflictError(
            f"目标版本 v{target.version} 即为当前版本，无需回滚",
            data={"template_id": template.template_id, "current_version": template.version},
        )
    # 契约 O3：changelog 自动补「rollback from vN」（用户提供说明时追加在后）
    source_version_no = int(template.version or 0)  # G12：先取原版本号，create_version 会改写指针
    marker = f"rollback from v{target.version}"
    resolved_changelog = f"{changelog}（{marker}）" if changelog else marker
    version = await create_version(
        session,
        template,
        change_type=TemplateChangeType.ROLLBACK.value,
        schema_json=target.schema_json,
        name=target.name,
        changelog=resolved_changelog,
        base_version=source_version_no,
        edited_by=edited_by,
    )
    logger.info(
        "template_version_rollback | template_id=%s | from=%d | rollback_to=%d | new_version=%d",
        template.template_id, source_version_no, target.version, version.version,
    )
    return version


# ---------------------------------------------------------------- 版本差异（O4）
def diff_schema(source: dict[str, Any], target: dict[str, Any]) -> dict[str, Any]:
    """按「字段名称/顺序/类型、表格列头、章节结构」三层对比模板 Schema（与精准填报同口径）。

    Note:
        字段顺序变化计为 changed（顺序是模板契约的一部分）。
    """
    added_fields: list[str] = []
    removed_fields: list[str] = []
    changed_fields: list[dict[str, Any]] = []
    table_changes: list[dict[str, Any]] = []
    section_changes: list[dict[str, Any]] = []

    src_sections = {item.get("key"): item for item in (source.get("sections") or []) if item.get("key")}
    tgt_sections = {item.get("key"): item for item in (target.get("sections") or []) if item.get("key")}
    src_order = [item.get("key") for item in (source.get("sections") or [])]
    tgt_order = [item.get("key") for item in (target.get("sections") or [])]

    for key in tgt_order:
        if key not in src_sections:
            section_changes.append({"path": f"sections[{key}]", "type": "added"})
    for key in src_order:
        if key not in tgt_sections:
            section_changes.append({"path": f"sections[{key}]", "type": "removed"})
    for key in tgt_order:
        src_item, tgt_item = src_sections.get(key), tgt_sections.get(key)
        if src_item is None or tgt_item is None:
            continue
        if (src_item.get("title") or "") != (tgt_item.get("title") or ""):
            section_changes.append({"path": f"sections[{key}].title", "type": "renamed"})

        src_fields = {fld.get("key"): fld for fld in (src_item.get("fields") or []) if fld.get("key")}
        tgt_fields = {fld.get("key"): fld for fld in (tgt_item.get("fields") or []) if fld.get("key")}
        src_field_order = [fld.get("key") for fld in (src_item.get("fields") or [])]
        tgt_field_order = [fld.get("key") for fld in (tgt_item.get("fields") or [])]

        for field_key in tgt_field_order:
            if field_key not in src_fields:
                added_fields.append(f"sections[{key}].{field_key}")
                continue
            changes = _field_changes(src_fields[field_key], tgt_fields[field_key])
            if src_field_order.index(field_key) != tgt_field_order.index(field_key):
                changes.append({"attribute": "order", "source": src_field_order.index(field_key),
                                "target": tgt_field_order.index(field_key)})
            for change in changes:
                changed_fields.append({
                    "path": f"sections[{key}].fields[{field_key}].{change['attribute']}",
                    "source": change.get("source"),
                    "target": change.get("target"),
                })
        for field_key in src_field_order:
            if field_key not in tgt_fields:
                removed_fields.append(f"sections[{key}].{field_key}")

        src_table, tgt_table = src_item.get("table"), tgt_item.get("table")
        if src_table or tgt_table:
            src_cols = [col.get("key") for col in ((src_table or {}).get("columns") or [])]
            tgt_cols = [col.get("key") for col in ((tgt_table or {}).get("columns") or [])]
            if src_cols != tgt_cols or _column_labels(src_table) != _column_labels(tgt_table):
                table_changes.append({
                    "table_path": f"sections[{key}].table",
                    "source_columns": src_cols,
                    "target_columns": tgt_cols,
                })

    counts = [
        (len(changed_fields), "字段"),
        (len(table_changes), "表格列头"),
        (len([item for item in section_changes]), "章节"),
    ]
    summary = "、".join(f"{count} 处{label}变更" for count, label in counts if count) or "无结构变更"
    return {
        "added_fields": added_fields,
        "removed_fields": removed_fields,
        "changed_fields": changed_fields,
        "table_changes": table_changes,
        "section_changes": section_changes,
        "summary": summary,
    }


def _column_labels(table: Optional[dict[str, Any]]) -> list[str]:
    if not table:
        return []
    return [str(col.get("label") or col.get("key") or "") for col in (table.get("columns") or [])]


def _field_changes(source: dict[str, Any], target: dict[str, Any]) -> list[dict[str, Any]]:
    """对比单字段的类型/标签/必填/长度/枚举差异。"""
    changes: list[dict[str, Any]] = []
    for attribute in ("type", "label", "required", "max_length", "options"):
        if source.get(attribute) != target.get(attribute):
            changes.append({"attribute": attribute, "source": source.get(attribute),
                            "target": target.get(attribute)})
    return changes


@log_calls
async def compare_versions(
    session: AsyncSession, template_id: str, *, source_version: str, target_version: str
) -> dict[str, Any]:
    """O4 两版本 Schema 差异对比（支持 ``latest`` 别名）。"""
    source_row = await get_version(session, template_id, source_version)
    target_row = await get_version(session, template_id, target_version)
    result = diff_schema(source_row.schema_json or {}, target_row.schema_json or {})
    logger.info(
        "template_version_compared | template_id=%s | %s→%s | %s",
        template_id, source_row.version, target_row.version, result["summary"],
    )
    return {
        "template_id": template_id,
        "source_version": source_row.version,
        "target_version": target_row.version,
        **result,
    }


def version_to_item(row: TemplateVersion, *, include_schema: bool = False) -> dict[str, Any]:
    """O1/O2 响应结构。"""
    item = {
        "version_id": row.version_id,
        "template_id": row.template_id,
        "version": row.version,
        "name": row.name,
        "change_type": row.change_type,
        "changelog": row.changelog,
        "base_version": row.base_version,
        "is_active": row.is_active,
        "edited_by": row.edited_by,
        "created_at": row.created_at,
    }
    if include_schema:
        item["schema_json"] = row.schema_json
    return item
