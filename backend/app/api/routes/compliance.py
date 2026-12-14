# -*- coding: utf-8 -*-
"""合规检查接口（Q1~Q8，GC-01/02/03/04；Q1 为 P0 F1 的持久化扩展）。

MT-02 功能包门控：本路由组挂 ``require_menu("/compliance")``（未分配「合规检查」
功能包的租户一律 403；auth-off 直通、平台身份不受限，见 core/tenant.py）。
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query

from app.api.deps import CurrentUser, DbSession, PageParams
from app.core.tenant import require_menu
from app.schemas.p1 import (
    ArchiveChecklistItemCreate,
    ComplianceCheckRequestP1,
    ComplianceReportRequest,
)
from app.services import compliance_service
from app.utils.logging import get_logger
from app.utils.pagination import build_page_data

logger = get_logger(__name__)

router = APIRouter(
    prefix="/api/compliance", tags=["compliance"],
    dependencies=[Depends(require_menu("/compliance"))],  # MT-02 功能包门控
)


@router.post("/checks", summary="Q1 执行合规检查并持久化（content/signature/archive）")
async def run_checks(payload: ComplianceCheckRequestP1, session: DbSession, user: CurrentUser) -> dict:
    """执行检查并落库：content（5.2.8.4）/ signature（5.2.9）/ archive（5.2.10）。

    archive 类判定依据 ``archive_checklist_items``（清单无启用项返回 42203）；
    content/signature 语义与 P0 F1 完全一致，仅新增持久化与 ``check_id``。
    """
    result = await compliance_service.run_checks(
        session,
        report_id=payload.report_id,
        task_id=payload.task_id,
        check_types=payload.check_types,
        persist=True,
        checked_by=user,
    )
    await session.commit()
    return {"code": 0, "message": "success", "data": result}


@router.get("/checks", summary="Q2 检查记录分页列表")
async def list_checks(
    session: DbSession,
    page: PageParams,
    task_id: Optional[str] = Query(default=None),
    report_id: Optional[str] = Query(default=None),
    check_type: Optional[str] = Query(default=None),
    passed: Optional[bool] = Query(default=None),
    start_date: Optional[str] = Query(default=None, description="YYYY-MM-DD"),
    end_date: Optional[str] = Query(default=None, description="YYYY-MM-DD"),
    trace_id: Optional[str] = Query(default=None),
) -> dict:
    """合规检查记录分页（GC-01/02/03 历史留痕）。"""
    rows, total = await compliance_service.list_checks(
        session, task_id=task_id, report_id=report_id, check_type=check_type,
        passed=passed, start_date=start_date, end_date=end_date, trace_id=trace_id,
        page=page[0], page_size=page[1],
    )
    items = [compliance_service.check_to_item(row) for row in rows]
    return {"code": 0, "message": "success", "data": build_page_data(items, page[0], page[1], total)}


@router.get("/archive-checklist", summary="Q4 归档检查清单配置（GBZ 331—2024 5.2.10）")
async def get_archive_checklist(
    session: DbSession, is_active: bool = Query(default=True)
) -> dict:
    """清单配置（seeds 内置 12 项，机构可增删改；按 sort_no 升序）。"""
    rows = await compliance_service.list_checklist_items(session, is_active=is_active)
    items = [compliance_service.checklist_item_to_item(row) for row in rows]
    return {"code": 0, "message": "success", "data": build_page_data(items, 1, len(items) or 1, len(items))}


@router.post("/archive-checklist", summary="Q5 新增归档检查清单项")
async def create_archive_checklist(
    payload: ArchiveChecklistItemCreate, session: DbSession
) -> dict:
    """新增清单项（item_code 自动生成 ARC-XX，配置驱动不硬编码）。"""
    row = await compliance_service.create_checklist_item(session, payload=payload.model_dump())
    await session.commit()
    return {"code": 0, "message": "success", "data": compliance_service.checklist_item_to_item(row)}


@router.put("/archive-checklist/{item_id}", summary="Q6 更新归档检查清单项")
async def update_archive_checklist(
    item_id: str, payload: ArchiveChecklistItemCreate, session: DbSession
) -> dict:
    """更新清单项（名称/必填性/自动判定规则/启用）。"""
    row = await compliance_service.update_checklist_item(session, item_id, payload=payload.model_dump())
    await session.commit()
    return {"code": 0, "message": "success", "data": compliance_service.checklist_item_to_item(row)}


@router.delete("/archive-checklist/{item_id}", summary="Q7 删除归档检查清单项")
async def delete_archive_checklist(item_id: str, session: DbSession) -> dict:
    """删除清单项（已生成的检查记录不受影响）。"""
    result = await compliance_service.delete_checklist_item(session, item_id)
    await session.commit()
    return {"code": 0, "message": "success", "data": result}


@router.get("/checks/{check_id}", summary="Q3 检查记录详情（逐项结论）")
async def get_check(check_id: str, session: DbSession) -> dict:
    """检查记录详情（含逐项 present/evidence/remark 明细）。"""
    row = await compliance_service.get_check(session, check_id)
    return {"code": 0, "message": "success", "data": compliance_service.check_to_item(row)}


@router.post("/reports", summary="Q8 生成合规检查报告（GC-04）")
async def create_compliance_report(
    payload: ComplianceReportRequest, session: DbSession, user: CurrentUser
) -> dict:
    """汇总 content/signature/archive 检查结论生成合规报告（reports.report_type=compliance_report）。"""
    result = await compliance_service.create_compliance_report(
        session,
        task_id=payload.task_id,
        check_ids=payload.check_ids,
        report_title=payload.report_title,
        file_format=payload.file_format,
        generated_by=user,
    )
    await session.commit()
    return {"code": 0, "message": "success", "data": result}
