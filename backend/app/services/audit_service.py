# -*- coding: utf-8 -*-
"""置信度审核服务（CF-03 审核工作流 / G1~G4 / DT-06 任务状态联动）。"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import (
    AuditOperation,
    ErrorCode,
    LogResult,
    ReviewStatus,
    TaskStatus,
    TriggerType,
)
from app.core.errors import ConflictError, NotFoundError
from app.core.tenant import apply_tenant_filter
from app.models import AiResult, AuditLog, DetectionTask
from app.services import detection_task_service as task_service
from app.services.form_generation_service import new_uuid, result_to_detail
from app.services.llm_log_service import log_tenant_id
from app.utils.logging import get_logger, log_calls
from app.utils.pagination import paginate
from app.utils.trace import get_trace_id, new_trace_id

logger = get_logger(__name__)


@log_calls
async def list_audits(
    session: AsyncSession,
    *,
    status: Optional[str] = None,
    review_strategy: Optional[str] = None,
    confidence_min: Optional[float] = None,
    confidence_max: Optional[float] = None,
    generation_type: Optional[str] = None,
    task_id: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[AiResult], int]:
    """审核任务分页列表（G1，数据源即 ``ai_results``，``{audit_id}`` = ``result_id``）。

    MT-B1 S1：租户过滤（跨租户审核对象不可见；auth-off 直通行为不变）。
    """
    stmt = apply_tenant_filter(select(AiResult), AiResult).order_by(AiResult.created_at.desc())
    if status:
        stmt = stmt.where(AiResult.review_status == status)
    if review_strategy:
        stmt = stmt.where(AiResult.review_strategy == review_strategy)
    if confidence_min is not None:
        stmt = stmt.where(AiResult.confidence_score >= confidence_min)
    if confidence_max is not None:
        stmt = stmt.where(AiResult.confidence_score <= confidence_max)
    if generation_type:
        stmt = stmt.where(AiResult.generation_type == generation_type)
    if task_id:
        stmt = stmt.where(AiResult.task_id == task_id)
    return await paginate(session, stmt, page, page_size)


@log_calls
async def get_audit(session: AsyncSession, audit_id: str) -> AiResult:
    """审核详情数据（G2），``audit_id`` 即 ``ai_results.result_id``。

    MT-B1 S1：租户过滤——跨租户 id 猜测直连与不存在同文案 404，不泄露存在性；
    G3 submit_review 经本出口取数，跨租户写 reviewer_id/review_status 被统一拦截。
    """
    stmt = apply_tenant_filter(
        select(AiResult).where(AiResult.result_id == audit_id), AiResult,
    )
    result = (await session.execute(stmt)).scalar_one_or_none()
    if result is None:
        raise NotFoundError(f"审核对象不存在：{audit_id}", code=ErrorCode.NOT_FOUND)
    return result


@log_calls
async def audit_detail(session: AsyncSession, audit_id: str) -> dict[str, Any]:
    """G2 响应：审核对象 + 置信度明细 + 模板 Schema（供审核人对照）。"""
    result = await get_audit(session, audit_id)
    template_schema: Optional[dict[str, Any]] = None
    if result.template_id:
        from app.services.form_generation_service import get_template

        try:
            template = await get_template(session, result.template_id, include_inactive=True)
            template_schema = template.schema_json
        except NotFoundError:
            template_schema = None
    return result_to_detail(result, template_schema)


@log_calls
async def submit_review(
    session: AsyncSession,
    *,
    audit_id: str,
    approved: bool,
    comment: Optional[str] = None,
    corrected_data: Optional[dict[str, Any]] = None,
    operator_id: Optional[str] = None,
    trigger_type: str = TriggerType.MANUAL.value,
) -> dict[str, Any]:
    """提交人工审核结论（G3）：写 ai_results + audit_logs，并联动任务状态（DT-06）。

    人工修正数据（``corrected_data``）回流至 ``confidence_details``，供 CF-04/CF-05 使用。
    """
    result = await get_audit(session, audit_id)
    if result.review_status in (ReviewStatus.APPROVED.value, ReviewStatus.REJECTED.value):
        raise ConflictError(f"审核对象已终审：{result.review_status}")

    started = datetime.now(timezone.utc)
    before_content = result.content
    result.reviewer_id = operator_id
    result.review_comment = comment
    result.reviewed_at = started
    result.review_status = ReviewStatus.APPROVED.value if approved else ReviewStatus.REJECTED.value
    if corrected_data:
        result.content = corrected_data
        details = dict(result.confidence_details or {})
        details["human_corrected"] = True
        details["human_corrected_from"] = before_content
        details["human_corrected_at"] = started.isoformat(timespec="seconds")
        result.confidence_details = details

    log_row = AuditLog(
        audit_id=new_uuid(),
        tenant_id=log_tenant_id(),  # MT-B2 R3：人工审核留痕随租户（K4 等值过滤可命中）
        result_id=result.result_id,
        form_id=result.template_id,
        bill_no=await _bill_no(session, result.task_id),
        operation=AuditOperation.APPROVE.value if approved else AuditOperation.REJECT.value,
        trigger_type=trigger_type,
        operator_id=operator_id or "anonymous",
        retry_count=0,
        result=LogResult.SUCCESS.value,
        error_message=None if approved else (comment or "审核驳回")[:1000],
        duration_ms=int((datetime.now(timezone.utc) - started).total_seconds() * 1000),
        trace_id=get_trace_id() or new_trace_id(),
    )
    session.add(log_row)

    if result.task_id:
        await _transition_task(session, result.task_id, approved)
    await session.flush()
    logger.info(
        "audit_reviewed | audit_id=%s | approved=%s | reviewer=%s | strategy=%s",
        audit_id, approved, operator_id, result.review_strategy,
    )
    return {
        "audit_id": result.result_id,
        "review_status": result.review_status,
        "reviewer_id": result.reviewer_id,
        "reviewed_at": result.reviewed_at,
        "audit_log_id": log_row.audit_id,
    }


async def _bill_no(session: AsyncSession, task_id: Optional[str]) -> Optional[str]:
    if not task_id:
        return None
    task = (
        await session.execute(select(DetectionTask.task_no).where(DetectionTask.task_id == task_id))
    ).scalar_one_or_none()
    return task


async def _transition_task(session: AsyncSession, task_id: str, approved: bool) -> None:
    """审核结论联动任务状态：filled → reviewed → approved/rejected。"""
    try:
        task = await task_service.get_task(session, task_id)
    except NotFoundError:
        return
    if task.task_status == TaskStatus.FILLED.value:
        task.task_status = TaskStatus.REVIEWED.value
        await session.flush()
    if task.task_status == TaskStatus.REVIEWED.value:
        task.task_status = TaskStatus.APPROVED.value if approved else TaskStatus.REJECTED.value
        await session.flush()
        logger.info("task_status_by_review | task_id=%s | status=%s", task_id, task.task_status)


@log_calls
async def audit_stats(session: AsyncSession) -> dict[str, Any]:
    """G4 置信度分布统计（G10：SQL 端 GROUP BY / CASE WHEN 聚合，避免全表扫描）。

    MT-B1 S1：统计范围收敛到当前租户（auth-off 直通时不过滤，行为不变）。
    """
    score = AiResult.confidence_score
    bucket = case(
        (score >= 0.95, "0.95-1.0"),
        (score >= 0.85, "0.85-0.94"),
        else_="0.0-0.84",
    )

    bucket_rows = (await session.execute(
        apply_tenant_filter(
            select(bucket.label("bucket"), func.count()).select_from(AiResult), AiResult,
        ).group_by(bucket)
    )).all()
    strategy_rows = (await session.execute(
        apply_tenant_filter(
            select(AiResult.review_strategy, func.count()).select_from(AiResult), AiResult,
        ).group_by(AiResult.review_strategy)
    )).all()
    status_rows = (await session.execute(
        apply_tenant_filter(
            select(AiResult.review_status, func.count()).select_from(AiResult), AiResult,
        ).group_by(AiResult.review_status)
    )).all()
    avg_row = (await session.execute(
        apply_tenant_filter(
            select(func.coalesce(func.avg(score), 0.0), func.count()).select_from(AiResult), AiResult,
        )
    )).one()

    buckets = {"0.0-0.84": 0, "0.85-0.94": 0, "0.95-1.0": 0}
    for bucket_label, count in bucket_rows:
        buckets[bucket_label] = int(count)

    by_strategy = {"auto_approve": 0, "sampling_review": 0, "manual_review": 0}
    for strategy, count in strategy_rows:
        by_strategy[strategy] = int(count)

    by_status = {"pending": 0, "auto_approved": 0, "approved": 0, "rejected": 0}
    for status, count in status_rows:
        by_status[status] = int(count)

    total = int(avg_row[1] or 0)
    distribution = [{"bucket": key, "count": value} for key, value in buckets.items()]
    stats = {
        "distribution": distribution,
        "by_strategy": by_strategy,
        "by_status": by_status,
        "avg_confidence": round(float(avg_row[0] or 0.0), 4),
        "pending_total": by_status.get(ReviewStatus.PENDING.value, 0),
        "total": total,
    }
    logger.debug("audit_stats_computed | total=%d | pending=%d", stats["total"], stats["pending_total"])
    return stats


@log_calls
async def count_pending(session: AsyncSession) -> int:
    """待审核总数（/metrics 的 ``audit_pending_total``）。"""
    total = (
        await session.execute(
            select(func.count()).select_from(AiResult).where(AiResult.review_status == ReviewStatus.PENDING.value)
        )
    ).scalar_one()
    return int(total)
