# -*- coding: utf-8 -*-
"""日志查询服务（SYS-03~07 / K1~K5，支持 trace_id 全链路联查）。

数据源映射（契约 §1.6 / §2.K）：
- ``/api/logs/agent``        → ``thinking_records``（Agent 执行轨迹，含 request/response 摘要）
- ``/api/logs/llm``          → ``llm_api_logs``（列表不含 payload，详情才返回）
- ``/api/logs/audit``        → ``audit_logs``（审核留痕）
- ``/api/logs/tasks``        → ``audit_logs``（``bill_no`` = 任务编号 task_no，见契约 K5）

MT-B2（R3）租户过滤最小语义：
- auth-off：整体直通，不过滤（既有行为逐字节不变）；
- auth-on 租户身份：仅见**本租户**日志（thinking_records / llm_api_logs / audit_logs
  按 tenant_id 严格等值；跨租户 log_id 直连同文案 404 不泄露存在性）；
- auth-on 平台身份：不过滤看全量（平台排障需跨租户视图；与 ADR-9「平台仅经
  /api/admin/* 显式跨租户」的差异在此**有意豁免**——日志为运维只读数据，
  收口为 403 会阻断平台排障，见架构设计说明书 ADR-9 豁免段）。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.core.tenant import apply_tenant_filter
from app.models import AiResult, AuditLog, DetectionTask, LlmApiLog, ThinkingRecord
from app.utils.logging import get_logger, log_calls
from app.utils.pagination import paginate

logger = get_logger(__name__)


def _date_range(start_date: Optional[str], end_date: Optional[str]) -> tuple[Optional[datetime], Optional[datetime]]:
    """解析日期区间（YYYY-MM-DD，闭区间）。"""
    def parse(value: Optional[str], end_of_day: bool = False) -> Optional[datetime]:
        if not value:
            return None
        try:
            parsed = datetime.strptime(str(value)[:10], "%Y-%m-%d")
        except ValueError:
            return None
        return parsed.replace(hour=23, minute=59, second=59, tzinfo=timezone.utc) if end_of_day else parsed

    return parse(start_date), parse(end_date, end_of_day=True)


def _apply_range(stmt: Select, column: Any, start: Optional[datetime], end: Optional[datetime]) -> Select:
    if start is not None:
        stmt = stmt.where(column >= start)
    if end is not None:
        stmt = stmt.where(column <= end)
    return stmt


# ---------------------------------------------------------------- K1/K2 Agent 调用日志
@log_calls
async def list_agent_logs(
    session: AsyncSession,
    *,
    session_id: Optional[str] = None,
    agent_type: Optional[str] = None,
    operation: Optional[str] = None,
    status: Optional[str] = None,
    trace_id: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[ThinkingRecord], int]:
    """Agent 调用日志列表（K1，数据源 thinking_records；MT-B2：租户隔离）。"""
    stmt = apply_tenant_filter(
        select(ThinkingRecord), ThinkingRecord,
    ).order_by(ThinkingRecord.created_at.desc())
    if session_id:
        stmt = stmt.where(ThinkingRecord.session_id == session_id)
    if trace_id:
        stmt = stmt.where(ThinkingRecord.trace_id == trace_id)
    if status:
        stmt = stmt.where(ThinkingRecord.status == status)
    if operation:
        stmt = stmt.where(ThinkingRecord.step_phase == operation)
    if agent_type:
        # DEFECT-014/G6：agent_type 存于 metadata JSON，过滤必须前置到 SQL（分页 total 才准确）
        stmt = stmt.where(_agent_type_condition(session, agent_type))
    start, end = _date_range(start_date, end_date)
    stmt = _apply_range(stmt, ThinkingRecord.created_at, start, end)
    return await paginate(session, stmt, page, page_size)


def _agent_type_condition(session: AsyncSession, agent_type: str):
    """构造跨方言的 JSON 字段过滤条件（sqlite 用 json_extract，PG 用 ->> 操作符）。"""
    dialect = "sqlite"
    try:
        dialect = session.get_bind().dialect.name
    except Exception:  # noqa: BLE001 - 无法探测方言时回退 sqlite 语法
        logger.debug("agent_type_dialect_probe_failed")
    if dialect == "postgresql":
        return func.jsonb_extract_path_text(ThinkingRecord.metadata_, "agent_type") == agent_type
    return func.json_extract(ThinkingRecord.metadata_, "$.agent_type") == agent_type


@log_calls
async def get_agent_log(session: AsyncSession, log_id: str) -> dict[str, Any]:
    """Agent 调用详情（K2，返回原始 request/response 摘要，已脱敏；MT-B2：租户隔离）。"""
    row = (
        await session.execute(
            apply_tenant_filter(
                select(ThinkingRecord).where(ThinkingRecord.record_id == log_id), ThinkingRecord,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"Agent 日志不存在：{log_id}")
    metadata = row.metadata_ or {}
    return {
        "log_id": row.record_id,
        "session_id": row.session_id,
        "agent_type": metadata.get("agent_type", "unknown"),
        "operation": row.step_phase,
        "status": row.status,
        "request_payload": metadata.get("request_payload"),
        "response_payload": metadata.get("response_payload"),
        "duration_ms": row.duration_ms,
        "error_message": metadata.get("error_message"),
        "trace_id": row.trace_id,
        "created_at": row.created_at,
    }


def agent_log_summary(row: ThinkingRecord) -> dict[str, Any]:
    """K1 列表元素结构。"""
    metadata = row.metadata_ or {}
    return {
        "log_id": row.record_id,
        "session_id": row.session_id,
        "agent_type": metadata.get("agent_type", "unknown"),
        "operation": row.step_phase,
        "step_seq": row.step_seq,
        "step_content": row.step_content,
        "status": row.status,
        "duration_ms": row.duration_ms,
        "trace_id": row.trace_id,
        "created_at": row.created_at,
    }


# ---------------------------------------------------------------- K3 LLM 调用日志
@log_calls
async def list_llm_logs(
    session: AsyncSession,
    *,
    model: Optional[str] = None,
    endpoint: Optional[str] = None,
    biz_success: Optional[bool] = None,
    trace_id: Optional[str] = None,
    error_code: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[LlmApiLog], int]:
    """LLM API 调用日志列表（K3，列表不含 payload；MT-B2：租户隔离）。"""
    stmt = apply_tenant_filter(
        select(LlmApiLog), LlmApiLog,
    ).order_by(LlmApiLog.created_at.desc())
    if model:
        stmt = stmt.where(LlmApiLog.model == model)
    if endpoint:
        stmt = stmt.where(LlmApiLog.endpoint.contains(endpoint, autoescape=True))  # B6：转义通配符
    if biz_success is not None:
        stmt = stmt.where(LlmApiLog.biz_success.is_(bool(biz_success)))
    if trace_id:
        stmt = stmt.where(LlmApiLog.trace_id == trace_id)
    if error_code:
        stmt = stmt.where(LlmApiLog.error_code == error_code)
    start, end = _date_range(start_date, end_date)
    stmt = _apply_range(stmt, LlmApiLog.created_at, start, end)
    return await paginate(session, stmt, page, page_size)


@log_calls
async def get_llm_log(session: AsyncSession, log_id: str) -> dict[str, Any]:
    """LLM 日志详情（含脱敏后的 request / 截断后的 response；MT-B2：租户隔离）。"""
    row = (
        await session.execute(
            apply_tenant_filter(
                select(LlmApiLog).where(LlmApiLog.log_id == log_id), LlmApiLog,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"LLM 日志不存在：{log_id}")
    return {
        "log_id": row.log_id,
        "trace_id": row.trace_id,
        "model": row.model,
        "endpoint": row.endpoint,
        "request_payload": row.request_payload,
        "response_payload": row.response_payload,
        "duration_ms": row.duration_ms,
        "token_usage": row.token_usage,
        "biz_success": row.biz_success,
        "error_code": row.error_code,
        "retry_seq": row.retry_seq,
        "client_ip": row.client_ip,
        "created_at": row.created_at,
    }


def llm_log_summary(row: LlmApiLog) -> dict[str, Any]:
    """K3 列表元素结构（不含 payload）。"""
    return {
        "log_id": row.log_id,
        "trace_id": row.trace_id,
        "model": row.model,
        "endpoint": row.endpoint,
        "duration_ms": row.duration_ms,
        "token_usage": row.token_usage,
        "biz_success": row.biz_success,
        "error_code": row.error_code,
        "retry_seq": row.retry_seq,
        "created_at": row.created_at,
    }


# ---------------------------------------------------------------- K4 审核日志
@log_calls
async def list_audit_logs(
    session: AsyncSession,
    *,
    audit_id: Optional[str] = None,
    result_id: Optional[str] = None,
    operator: Optional[str] = None,
    result: Optional[str] = None,
    operation: Optional[str] = None,
    trace_id: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[AuditLog], int]:
    """审核日志列表（K4；MT-B2：租户隔离）。"""
    stmt = apply_tenant_filter(
        select(AuditLog), AuditLog,
    ).order_by(AuditLog.created_at.desc())
    if audit_id:
        stmt = stmt.where(AuditLog.audit_id == audit_id)
    if result_id:
        stmt = stmt.where(AuditLog.result_id == result_id)
    if operator:
        stmt = stmt.where(AuditLog.operator_id == operator)
    if result:
        stmt = stmt.where(AuditLog.result == result)
    if operation:
        stmt = stmt.where(AuditLog.operation == operation)
    if trace_id:
        stmt = stmt.where(AuditLog.trace_id == trace_id)
    start, end = _date_range(start_date, end_date)
    stmt = _apply_range(stmt, AuditLog.created_at, start, end)
    return await paginate(session, stmt, page, page_size)


# ---------------------------------------------------------------- K5 任务操作日志
@log_calls
async def list_task_logs(
    session: AsyncSession,
    *,
    task_id: Optional[str] = None,
    operation: Optional[str] = None,
    operator: Optional[str] = None,
    trace_id: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[AuditLog], int]:
    """检测任务操作日志列表（K5）：``task_id`` → ``bill_no``（任务编号；MT-B2：租户隔离）。"""
    bill_no: Optional[str] = None
    if task_id:
        # 任务归属查找同样接租户过滤（跨租户 task_id 直连不泄露 task_no）
        task_no = (
            await session.execute(
                apply_tenant_filter(
                    select(DetectionTask.task_no).where(DetectionTask.task_id == task_id),
                    DetectionTask,
                )
            )
        ).scalar_one_or_none()
        if task_no is None:
            # 允许直接传 task_no
            exists = (
                await session.execute(
                    apply_tenant_filter(
                        select(DetectionTask.task_no).where(DetectionTask.task_no == task_id),
                        DetectionTask,
                    )
                )
            ).scalar_one_or_none()
            bill_no = exists or task_id
        else:
            bill_no = task_no
    stmt = apply_tenant_filter(
        select(AuditLog), AuditLog,
    ).order_by(AuditLog.created_at.desc())
    if bill_no:
        stmt = stmt.where(AuditLog.bill_no == bill_no)
    if operation:
        stmt = stmt.where(AuditLog.operation == operation)
    if operator:
        stmt = stmt.where(AuditLog.operator_id == operator)
    if trace_id:
        stmt = stmt.where(AuditLog.trace_id == trace_id)
    start, end = _date_range(start_date, end_date)
    stmt = _apply_range(stmt, AuditLog.created_at, start, end)
    return await paginate(session, stmt, page, page_size)


async def trace_overview(session: AsyncSession, trace_id: str) -> dict[str, Any]:
    """SYS-07：按 trace_id 汇总四类记录（G10：仅取 ID 列并 LIMIT；MT-B2：租户隔离）。"""
    ai_rows = (
        await session.execute(
            apply_tenant_filter(
                select(AiResult.result_id).where(AiResult.trace_id == trace_id), AiResult,
            ).limit(200)
        )
    ).scalars().all()
    audit_rows = (
        await session.execute(
            apply_tenant_filter(
                select(AuditLog.audit_id).where(AuditLog.trace_id == trace_id), AuditLog,
            ).limit(200)
        )
    ).scalars().all()
    llm_rows = (
        await session.execute(
            apply_tenant_filter(
                select(LlmApiLog.log_id).where(LlmApiLog.trace_id == trace_id), LlmApiLog,
            ).limit(200)
        )
    ).scalars().all()
    thinking_rows = (
        await session.execute(
            apply_tenant_filter(
                select(ThinkingRecord.record_id).where(ThinkingRecord.trace_id == trace_id),
                ThinkingRecord,
            ).limit(500)
        )
    ).scalars().all()
    return {
        "trace_id": trace_id,
        "ai_results": list(ai_rows),
        "audit_logs": list(audit_rows),
        "llm_api_logs": list(llm_rows),
        "thinking_records": list(thinking_rows),
    }
