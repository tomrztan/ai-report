# -*- coding: utf-8 -*-
"""模板版本管理接口（O1~O4，RT-03 在线编辑 / RT-04 版本管理与回滚）。

MT-02 功能包门控：随 /templates 路由组挂 ``require_menu("/templates")``
（版本链属模板管理功能域；auth-off 直通、平台身份不受限）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import CurrentUser, DbSession, PageParams
from app.core.tenant import ensure_tenant_owned_row, require_menu
from app.services import form_generation_service as fg_service
from app.services import template_version_service as version_service
from app.schemas.p1 import TemplateRollbackRequest, TemplateVersionCompareRequest
from app.utils.logging import get_logger
from app.utils.pagination import build_page_data

logger = get_logger(__name__)

router = APIRouter(
    prefix="/api/templates", tags=["template-versions"],
    dependencies=[Depends(require_menu("/templates"))],  # MT-02 功能包门控
)


@router.get("/{template_id}/versions", summary="O1 模板版本历史列表（RT-04）")
async def list_template_versions(
    template_id: str, session: DbSession, page: PageParams
) -> dict:
    """版本历史（version 倒序；存量模板需先由 seeds 补建 v1 快照）。"""
    await fg_service.get_template(session, template_id, include_inactive=True)
    rows, total = await version_service.list_versions(session, template_id, page=page[0], page_size=page[1])
    items = [version_service.version_to_item(row) for row in rows]
    return {"code": 0, "message": "success", "data": build_page_data(items, page[0], page[1], total)}


@router.get("/{template_id}/versions/{version}", summary="O2 指定版本内容（含 schema_json）")
async def get_template_version(template_id: str, version: str, session: DbSession) -> dict:
    """取指定版本快照；``version=latest`` 取当前生效版本。"""
    await fg_service.get_template(session, template_id, include_inactive=True)
    row = await version_service.get_version(session, template_id, version)
    return {
        "code": 0,
        "message": "success",
        "data": version_service.version_to_item(row, include_schema=True),
    }


@router.post("/{template_id}/versions/compare", summary="O4 两版本 Schema 差异对比（RT-03/04）")
async def compare_template_versions(
    template_id: str, payload: TemplateVersionCompareRequest, session: DbSession
) -> dict:
    """按「字段名称/顺序/类型、表格列头、章节结构」三层对比（字段顺序变化计为 changed）。"""
    await fg_service.get_template(session, template_id, include_inactive=True)
    result = await version_service.compare_versions(
        session, template_id,
        source_version=payload.source_version, target_version=payload.target_version,
    )
    return {"code": 0, "message": "success", "data": result}


@router.post("/{template_id}/rollback", summary="O3 回滚到指定版本（以新版本写回，RT-04）")
async def rollback_template(
    template_id: str, payload: TemplateRollbackRequest, session: DbSession, user: CurrentUser
) -> dict:
    """回滚 = 把历史版本 schema 作为新版本写回（不删除任何历史版本）。

    MT-B1 B1：平台内置模板（tenant_id NULL）只读，租户身份回滚（写路径）返回 403。
    """
    template = await fg_service.get_template(session, template_id, include_inactive=True)
    ensure_tenant_owned_row(template, what="平台内置模板")
    version = await version_service.rollback_version(
        session, template,
        target_version=payload.version, changelog=payload.changelog, edited_by=user,
    )
    await session.commit()
    return {
        "code": 0,
        "message": "success",
        "data": {
            "template_id": template.template_id,
            "current_version": template.version,
            "rollback_from": payload.version,
            "version_id": version.version_id,
            "is_active": True,
        },
    }
