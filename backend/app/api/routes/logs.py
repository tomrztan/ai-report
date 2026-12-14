# -*- coding: utf-8 -*-
"""日志查询接口（K1~K5，SYS-03~07）与用户偏好（M1/M2，AG-09）。

MT-B2 require_menu 挂载清单：本文件 ``router``（/api/logs/*）挂
``require_menu("/logs")``（功能包未启用 403）；M1/M2 用户偏好为前端全局依赖，
拆分到 ``preferences_router`` 不受 /logs 菜单门控。
"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession, PageParams
from app.core.tenant import apply_tenant_filter, require_menu
from app.schemas.gov import PreferenceUpdateRequest
from app.services import log_service, preference_service
from app.utils.logging import get_logger
from app.utils.pagination import build_page_data, paginate

logger = get_logger(__name__)

router = APIRouter(tags=["logs"], dependencies=[Depends(require_menu("/logs"))])
preferences_router = APIRouter(tags=["preferences"])


# ---------------------------------------------------------------- K1/K2 Agent 调用日志
@router.get("/api/logs/agent", summary="K1 Agent 调用日志列表")
async def list_agent_logs(
    session: DbSession,
    page: PageParams,
    session_id: Optional[str] = Query(default=None),
    agent_type: Optional[str] = Query(default=None, description="worker 角色（form_filler 等）"),
    operation: Optional[str] = Query(default=None, description="步骤阶段 step_phase"),
    status: Optional[str] = Query(default=None),
    trace_id: Optional[str] = Query(default=None, description="全链路追踪 ID"),
    start_date: Optional[str] = Query(default=None, description="YYYY-MM-DD"),
    end_date: Optional[str] = Query(default=None, description="YYYY-MM-DD"),
) -> dict:
    """Agent 调用日志列表（SYS-03，数据源 thinking_records）。"""
    rows, total = await log_service.list_agent_logs(
        session, session_id=session_id, agent_type=agent_type, operation=operation, status=status,
        trace_id=trace_id, start_date=start_date, end_date=end_date, page=page[0], page_size=page[1],
    )
    return {"code": 0, "message": "success",
            "data": build_page_data([log_service.agent_log_summary(r) for r in rows], page[0], page[1], total)}


@router.get("/api/logs/agent/{log_id}", summary="K2 Agent 调用详情")
async def get_agent_log(log_id: str, session: DbSession) -> dict:
    """Agent 调用详情（原始请求/响应摘要，已脱敏）。"""
    return {"code": 0, "message": "success", "data": await log_service.get_agent_log(session, log_id)}


# ---------------------------------------------------------------- K3 LLM 调用日志
@router.get("/api/logs/llm", summary="K3 LLM API 调用日志列表")
async def list_llm_logs(
    session: DbSession,
    page: PageParams,
    model: Optional[str] = Query(default=None),
    endpoint: Optional[str] = Query(default=None),
    biz_success: Optional[bool] = Query(default=None),
    trace_id: Optional[str] = Query(default=None),
    error_code: Optional[str] = Query(default=None),
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
) -> dict:
    """LLM API 调用日志列表（SYS-04，列表不含 payload，详情才返回）。"""
    rows, total = await log_service.list_llm_logs(
        session, model=model, endpoint=endpoint, biz_success=biz_success, trace_id=trace_id,
        error_code=error_code, start_date=start_date, end_date=end_date, page=page[0], page_size=page[1],
    )
    return {"code": 0, "message": "success",
            "data": build_page_data([log_service.llm_log_summary(r) for r in rows], page[0], page[1], total)}


@router.get("/api/logs/llm/{log_id}", summary="K3-扩展 LLM 日志详情")
async def get_llm_log(log_id: str, session: DbSession) -> dict:
    """LLM 日志详情（请求已脱敏、响应已截断）。"""
    return {"code": 0, "message": "success", "data": await log_service.get_llm_log(session, log_id)}


# ---------------------------------------------------------------- K4 审核日志
@router.get("/api/logs/audit", summary="K4 审核日志列表")
async def list_audit_logs(
    session: DbSession,
    page: PageParams,
    audit_id: Optional[str] = Query(default=None),
    result_id: Optional[str] = Query(default=None),
    operator: Optional[str] = Query(default=None, description="操作人（operator_id）"),
    result: Optional[str] = Query(default=None, description="success/failed/pending"),
    operation: Optional[str] = Query(default=None),
    trace_id: Optional[str] = Query(default=None),
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
) -> dict:
    """审核日志列表（SYS-05）。"""
    rows, total = await log_service.list_audit_logs(
        session, audit_id=audit_id, result_id=result_id, operator=operator, result=result,
        operation=operation, trace_id=trace_id, start_date=start_date, end_date=end_date,
        page=page[0], page_size=page[1],
    )
    items = [
        {
            "audit_id": row.audit_id,
            "result_id": row.result_id,
            "form_id": row.form_id,
            "bill_no": row.bill_no,
            "operation": row.operation,
            "trigger_type": row.trigger_type,
            "operator_id": row.operator_id,
            "result": row.result,
            "error_message": row.error_message,
            "duration_ms": row.duration_ms,
            "trace_id": row.trace_id,
            "created_at": row.created_at,
        }
        for row in rows
    ]
    return {"code": 0, "message": "success", "data": build_page_data(items, page[0], page[1], total)}


# ---------------------------------------------------------------- K5 任务操作日志
@router.get("/api/logs/tasks", summary="K5 检测任务操作日志列表")
async def list_task_logs(
    session: DbSession,
    page: PageParams,
    task_id: Optional[str] = Query(default=None, description="任务 ID 或任务编号（→ bill_no）"),
    operation: Optional[str] = Query(default=None),
    operator: Optional[str] = Query(default=None),
    trace_id: Optional[str] = Query(default=None),
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
) -> dict:
    """检测任务操作日志列表（SYS-06）。"""
    rows, total = await log_service.list_task_logs(
        session, task_id=task_id, operation=operation, operator=operator, trace_id=trace_id,
        start_date=start_date, end_date=end_date, page=page[0], page_size=page[1],
    )
    items = [
        {
            "audit_id": row.audit_id,
            "bill_no": row.bill_no,
            "operation": row.operation,
            "trigger_type": row.trigger_type,
            "operator_id": row.operator_id,
            "result": row.result,
            "trace_id": row.trace_id,
            "created_at": row.created_at,
        }
        for row in rows
    ]
    return {"code": 0, "message": "success", "data": build_page_data(items, page[0], page[1], total)}


# ---------------------------------------------------------------- K6 思考记录独立查询
@router.get("/api/logs/thinking", summary="K6 思考记录独立查询列表（thinking_records）")
async def list_thinking_records(
    session: DbSession,
    page: PageParams,
    session_id: Optional[str] = Query(default=None),
    trace_id: Optional[str] = Query(default=None),
    phase: Optional[str] = Query(default=None, description="思考阶段 step_phase（intent_recognition 等）"),
    agent: Optional[str] = Query(default=None, description="Worker 角色（metadata.agent_type）"),
    tool: Optional[str] = Query(default=None, description="工具级子步骤标识（metadata.tool）"),
    status: Optional[str] = Query(default=None),
    start_date: Optional[str] = Query(default=None, description="YYYY-MM-DD"),
    end_date: Optional[str] = Query(default=None, description="YYYY-MM-DD"),
) -> dict:
    """思考记录独立查询（K6，数据源 thinking_records；租户过滤与 K1 同口径）。

    与 K1（/api/logs/agent）的差异：K6 面向**工具级思考链检索**（phase/agent/tool
    三维过滤），元素携带 detail JSON 摘要与 result_id；挂载与 K1 相同的
    ``require_menu("/logs")`` 门控与租户过滤（apply_tenant_filter：auth-off 直通、
    租户等值、平台看全量，见 log_service 模块 docstring 的 MT-B2 R3 最小语义）。
    """
    from app.models import ThinkingRecord
    from app.services.log_service import _agent_type_condition, _date_range, _apply_range

    stmt = apply_tenant_filter(
        select(ThinkingRecord), ThinkingRecord,
    ).order_by(ThinkingRecord.created_at.desc())
    if session_id:
        stmt = stmt.where(ThinkingRecord.session_id == session_id)
    if trace_id:
        stmt = stmt.where(ThinkingRecord.trace_id == trace_id)
    if phase:
        stmt = stmt.where(ThinkingRecord.step_phase == phase)
    if status:
        stmt = stmt.where(ThinkingRecord.status == status)
    if agent:
        # DEFECT-014 同款口径：metadata JSON 过滤前置到 SQL（分页 total 才准确）
        stmt = stmt.where(_agent_type_condition(session, agent))
    if tool:
        stmt = stmt.where(_metadata_field_condition(session, "tool", tool))
    start, end = _date_range(start_date, end_date)
    stmt = _apply_range(stmt, ThinkingRecord.created_at, start, end)
    rows, total = await paginate(session, stmt, page[0], page[1])
    items = [_thinking_record_item(row) for row in rows]
    return {"code": 0, "message": "success", "data": build_page_data(items, page[0], page[1], total)}


def _metadata_field_condition(session: DbSession, field: str, value: str):
    """metadata JSON 字段过滤条件（与 log_service._agent_type_condition 同构：sqlite
    用 json_extract，PG 用 jsonb ->>；方言探测失败回退 sqlite 语法）。"""
    from sqlalchemy import func

    from app.models import ThinkingRecord

    dialect = "sqlite"
    try:
        dialect = session.get_bind().dialect.name
    except Exception:  # noqa: BLE001 - 无法探测方言时回退 sqlite 语法
        logger.debug("thinking_metadata_dialect_probe_failed")
    if dialect == "postgresql":
        return func.jsonb_extract_path_text(ThinkingRecord.metadata_, field) == value
    return func.json_extract(ThinkingRecord.metadata_, f"$.{field}") == value


def _thinking_record_item(row: Any) -> dict:
    """K6 列表元素结构（K1 元素 + result_id/detail 摘要；detail 已截断防大载荷）。"""
    import json as _json

    metadata = row.metadata_ or {}
    # detail 为 Text 列（工具级子步骤 JSON 字符串：agent/tool/input/output/status）；
    # 解析失败降级为原文截断（不因脏数据阻断列表）
    detail: Any = None
    if row.detail:
        try:
            detail = _json.loads(row.detail)
            if isinstance(detail, dict):
                detail = {
                    key: (value[:400] if isinstance(value, str) else value)
                    for key, value in detail.items()
                }
        except ValueError:
            detail = str(row.detail)[:400]
    return {
        "record_id": row.record_id,
        "session_id": row.session_id,
        "result_id": row.result_id,
        "step_seq": row.step_seq,
        "phase": row.step_phase,
        "agent": metadata.get("agent_type", "unknown"),
        "tool": metadata.get("tool"),
        "content": row.step_content,
        "detail": detail,
        "status": row.status,
        "duration_ms": row.duration_ms,
        "trace_id": row.trace_id,
        "created_at": row.created_at,
    }


# ---------------------------------------------------------------- ID 候选建议（下拉模糊匹配）
async def _distinct_suggestions(
    session: DbSession, column: Any, keyword: Optional[str], limit: int
) -> list[str]:
    """去重 ID 候选清单（keyword 模糊 contains，autoescape 转义 %/_；按值排序取前 N）。

    MT-B2：候选来源模型经 ``column.class_`` 推断后接租户过滤（租户用户候选
    不含他租户 ID；平台上下文看全量）。
    """
    from sqlalchemy import distinct

    stmt = select(distinct(column)).order_by(column)
    model = getattr(column, "class_", None)
    if model is not None:
        stmt = apply_tenant_filter(stmt, model)
    if keyword:
        stmt = stmt.where(column.contains(keyword, autoescape=True))
    rows = (await session.execute(stmt.limit(max(1, min(int(limit), 50))))).scalars().all()
    return [str(row) for row in rows if row]


@router.get("/api/logs/traces", summary="ID-1 trace_id 候选建议（下拉模糊匹配，来源 llm_api_logs）")
async def suggest_traces(
    session: DbSession,
    keyword: Optional[str] = Query(default=None, max_length=64, description="trace_id 模糊匹配"),
    limit: int = Query(default=20, ge=1, le=50),
) -> dict:
    """全链路联查/日志筛选的 trace_id 下拉候选（去重、按值排序）。"""
    from app.models import LlmApiLog

    items = await _distinct_suggestions(session, LlmApiLog.trace_id, keyword, limit)
    return {"code": 0, "message": "success", "data": {"items": items}}


@router.get("/api/logs/sessions", summary="ID-2 session_id 候选建议（下拉模糊匹配，来源 thinking_records）")
async def suggest_sessions(
    session: DbSession,
    keyword: Optional[str] = Query(default=None, max_length=64, description="session_id 模糊匹配"),
    limit: int = Query(default=20, ge=1, le=50),
) -> dict:
    """Agent 调用日志（K1）筛选的 session_id 下拉候选。"""
    from app.models import ThinkingRecord

    items = await _distinct_suggestions(session, ThinkingRecord.session_id, keyword, limit)
    return {"code": 0, "message": "success", "data": {"items": items}}


@router.get("/api/logs/result-ids", summary="ID-3 result_id 候选建议（下拉模糊匹配，来源 ai_results）")
async def suggest_result_ids(
    session: DbSession,
    keyword: Optional[str] = Query(default=None, max_length=64, description="result_id/audit_id 模糊匹配"),
    limit: int = Query(default=20, ge=1, le=50),
) -> dict:
    """审核日志（K4）筛选的 audit_id/result_id 下拉候选（两者同值域，见对象标识裁定）。"""
    from app.models import AiResult

    items = await _distinct_suggestions(session, AiResult.result_id, keyword, limit)
    return {"code": 0, "message": "success", "data": {"items": items}}


@router.get("/api/logs/trace/{trace_id}", summary="K-扩展 trace_id 全链路联查（SYS-07）")
async def trace_overview(trace_id: str, session: DbSession) -> dict:
    """按 trace_id 汇总 ai_results / audit_logs / llm_api_logs / thinking_records。"""
    return {"code": 0, "message": "success", "data": await log_service.trace_overview(session, trace_id)}


# ---------------------------------------------------------------- M1/M2 用户偏好
@preferences_router.get("/api/preferences", summary="M1 获取当前用户偏好")
async def get_preferences(session: DbSession, user: CurrentUser) -> dict:
    """获取当前用户偏好（AG-09）。"""
    return {"code": 0, "message": "success", "data": await preference_service.get_preferences(session, user)}


@preferences_router.put("/api/preferences", summary="M2 更新偏好（upsert）")
async def update_preferences(payload: PreferenceUpdateRequest, session: DbSession, user: CurrentUser) -> dict:
    """更新用户偏好（AG-09 upsert）。"""
    user_id = payload.user_id or user
    result = await preference_service.upsert_preferences(
        session, user_id=user_id, preferences_json=payload.preferences_json,
        default_template_id=payload.default_template_id,
    )
    await session.commit()
    return {"code": 0, "message": "success", "data": result}
