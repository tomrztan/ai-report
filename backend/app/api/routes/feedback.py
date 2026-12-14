# -*- coding: utf-8 -*-
"""审核反馈接口（S1~S5，CF-04）。

注意：本路由前缀为 ``/api/audits``，必须在 ``audits`` 路由**之前**注册，
否则 ``GET /api/audits/feedback`` 会被 ``GET /api/audits/{audit_id}`` 通配路由抢先匹配。

MT-02 功能包门控：审核反馈属置信度审核功能域，挂 ``require_menu("/audits")``。
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query

from app.api.deps import AdminGuard, CurrentUser, DbSession, PageParams
from app.core.tenant import require_menu
from app.schemas.p1 import FeedbackCreateRequest, FeedbackUpdateRequest
from app.services import feedback_service
from app.utils.logging import get_logger
from app.utils.pagination import build_page_data
from app.utils.trace import get_trace_id, new_trace_id

logger = get_logger(__name__)

router = APIRouter(
    prefix="/api/audits", tags=["audit-feedback"],
    dependencies=[Depends(require_menu("/audits"))],  # MT-02 功能包门控
)


@router.get("/feedback/stats", summary="S4 反馈统计分析（错误分布/趋势/Top 问题）")
async def feedback_stats(session: DbSession) -> dict:
    """反馈统计分析（规则式优化建议，可被 CF-05 优化任务引用）。"""
    return {"code": 0, "message": "success", "data": await feedback_service.feedback_stats(session)}


@router.get("/feedback", summary="S3 反馈分页列表（全局多维过滤）")
async def list_feedbacks(
    session: DbSession,
    page: PageParams,
    result_id: Optional[str] = Query(default=None),
    task_id: Optional[str] = Query(default=None),
    feedback_type: Optional[str] = Query(default=None),
    error_severity: Optional[str] = Query(default=None),
    error_tag: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    reviewer_id: Optional[str] = Query(default=None),
    start_date: Optional[str] = Query(default=None, description="YYYY-MM-DD"),
    end_date: Optional[str] = Query(default=None, description="YYYY-MM-DD"),
    trace_id: Optional[str] = Query(default=None),
    generation_type: Optional[str] = Query(default=None),
    template_id: Optional[str] = Query(default=None),
) -> dict:
    """反馈分页列表（含 generation_type / template_id 联查上下文）。"""
    rows, total = await feedback_service.list_feedbacks(
        session, result_id=result_id, task_id=task_id, feedback_type=feedback_type,
        error_severity=error_severity, error_tag=error_tag, status=status,
        reviewer_id=reviewer_id, start_date=start_date, end_date=end_date,
        trace_id=trace_id, generation_type=generation_type, template_id=template_id,
        page=page[0], page_size=page[1],
    )
    context = await feedback_service.build_result_context(session, rows)
    items = [
        feedback_service.feedback_to_item(row, context=context.get(row.result_id or "")) for row in rows
    ]
    return {"code": 0, "message": "success", "data": build_page_data(items, page[0], page[1], total)}


@router.put("/feedback/{feedback_id}", summary="S5 更新反馈（闭环 applied/dismissed）")
async def handle_feedback(
    feedback_id: str, payload: FeedbackUpdateRequest, session: DbSession, user: AdminGuard
) -> dict:
    """反馈闭环处理（管理端点：JWT 带 role claim 时要求 admin，缺失放行并记 WARNING）。"""
    row = await feedback_service.handle_feedback(
        session, feedback_id, status=payload.status,
        handled_note=payload.handled_note, handled_by=user,
    )
    await session.commit()
    return {
        "code": 0,
        "message": "success",
        "data": {
            "feedback_id": row.feedback_id,
            "status": row.status,
            "handled_by": row.handled_by,
            "handled_at": row.handled_at,
        },
    }


@router.get("/{audit_id}/feedback", summary="S2 单个 AI 结果的反馈列表")
async def list_feedbacks_by_result(
    audit_id: str, session: DbSession, page: PageParams
) -> dict:
    """某个 AI 结果（``{audit_id}`` = ``result_id``）收到的全部反馈。"""
    rows, total = await feedback_service.list_feedbacks_by_result(
        session, audit_id, page=page[0], page_size=page[1]
    )
    context = await feedback_service.build_result_context(session, rows)
    items = [
        feedback_service.feedback_to_item(row, detail=True, context=context.get(row.result_id or ""))
        for row in rows
    ]
    return {"code": 0, "message": "success", "data": build_page_data(items, page[0], page[1], total)}


@router.post("/{audit_id}/feedback", summary="S1 提交审核反馈（错误标注/修正值/优化建议）")
async def create_feedback(
    audit_id: str, payload: FeedbackCreateRequest, session: DbSession, user: CurrentUser
) -> dict:
    """提交反馈（open 状态）；``feedback_type=suggestion`` 时错误类字段可空。"""
    row = await feedback_service.create_feedback(
        session, audit_id,
        feedback_type=payload.feedback_type,
        error_field=payload.error_field,
        error_severity=payload.error_severity,
        original_value=payload.original_value,
        corrected_value=payload.corrected_value,
        error_tags=payload.error_tags,
        feedback_comment=payload.feedback_comment,
        optimization_suggestion=payload.optimization_suggestion,
        reviewer_id=user,
    )
    await session.commit()
    return {
        "code": 0,
        "message": "success",
        "data": {
            "feedback_id": row.feedback_id,
            "result_id": row.result_id,
            "feedback_type": row.feedback_type,
            "status": row.status,
            "reviewer_id": row.reviewer_id,
            "created_at": row.created_at,
            "trace_id": row.trace_id or get_trace_id() or new_trace_id(),
        },
    }
