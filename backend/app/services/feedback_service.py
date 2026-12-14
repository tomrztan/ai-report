# -*- coding: utf-8 -*-
"""审核反馈服务（CF-04，表 ``audit_feedbacks``）。

- 提交反馈（S1）：``{audit_id}`` = ``ai_results.result_id``；``corrected_data`` 可按字段
  自动拆分为多条 ``field_error`` 反馈（``original_value`` 取 ai_results.content 同路径值）；
- 多维筛选列表（S3）与统计分析（S4：错误分布/趋势/Top 问题/规则式优化建议）；
- 反馈闭环（S5）：open → applied / dismissed；
- trace_id 贯穿（契约：反馈不写 audit_logs，trace 由本表承担）。
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import String, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import (
    ErrorCode,
    FeedbackStatus,
    FeedbackType,
    Severity,
)
from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.tenant import apply_tenant_filter, tenant_values
from app.models import AiResult, AuditFeedback, Prompt
from app.services.form_generation_service import new_uuid
from app.utils.logging import get_logger, log_calls
from app.utils.pagination import paginate
from app.utils.trace import get_trace_id, new_trace_id

logger = get_logger(__name__)


def feedback_to_item(row: AuditFeedback, *, detail: bool = False,
                     context: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """S1/S2/S3 响应结构（``generation_type``/``template_id`` 来自 ai_results 联查上下文）。"""
    item: dict[str, Any] = {
        "feedback_id": row.feedback_id,
        "result_id": row.result_id,
        "task_id": row.task_id,
        "generation_type": (context or {}).get("generation_type"),
        "template_id": (context or {}).get("template_id"),
        "feedback_type": row.feedback_type,
        "error_field": row.error_field,
        "error_severity": row.error_severity,
        "error_tags": row.error_tags,
        "status": row.status,
        "reviewer_id": row.reviewer_id,
        "created_at": row.created_at,
    }
    if detail:
        item.update({
            "audit_log_id": row.audit_log_id,
            "original_value": row.original_value,
            "corrected_value": row.corrected_value,
            "feedback_comment": row.feedback_comment,
            "optimization_suggestion": row.optimization_suggestion,
            "handled_by": row.handled_by,
            "handled_at": row.handled_at,
            "trace_id": row.trace_id,
        })
    return item


async def build_result_context(
    session: AsyncSession, rows: list[AuditFeedback]
) -> dict[str, dict[str, Any]]:
    """批量取反馈对应 ai_results 的 generation_type / template_id（S3 联查上下文）。

    MT-B1 G2：租户过滤（外租户结果的上下文不参与本租户反馈列表展示）。
    """
    result_ids = list({row.result_id for row in rows if row.result_id})[:500]
    if not result_ids:
        return {}
    found = (
        await session.execute(
            apply_tenant_filter(select(AiResult).where(AiResult.result_id.in_(result_ids)), AiResult)
        )
    ).scalars().all()
    return {
        row.result_id: {"generation_type": row.generation_type, "template_id": row.template_id}
        for row in found
    }


async def _load_result(session: AsyncSession, audit_id: str) -> AiResult:
    """按 audit_id 取审核对象（MT-B1 G2：租户过滤，跨租户 id 直连统一 404）。"""
    result = (
        await session.execute(
            apply_tenant_filter(select(AiResult).where(AiResult.result_id == audit_id), AiResult)
        )
    ).scalar_one_or_none()
    if result is None:
        raise NotFoundError(f"审核对象不存在：{audit_id}", code=ErrorCode.NOT_FOUND)
    return result


def _value_at_path(payload: Any, path: str) -> Any:
    """按 ``a.b.0.c`` 形式路径从结果内容中取值。"""
    current = payload
    for part in str(path).split("."):
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list):
            try:
                current = current[int(part)]
            except (ValueError, IndexError):
                return None
        else:
            return None
        if current is None:
            return None
    return current


# ---------------------------------------------------------------- S1/S2
@log_calls
async def create_feedback(
    session: AsyncSession,
    audit_id: str,
    *,
    feedback_type: str,
    error_field: Optional[str] = None,
    error_severity: str = Severity.ERROR.value,
    original_value: Optional[Any] = None,
    corrected_value: Optional[Any] = None,
    error_tags: Optional[list[str]] = None,
    feedback_comment: Optional[str] = None,
    optimization_suggestion: Optional[str] = None,
    reviewer_id: Optional[str] = None,
) -> AuditFeedback:
    """S1 提交反馈（open 状态）；``suggestion`` 类型错误类字段可空。"""
    result = await _load_result(session, audit_id)
    row = AuditFeedback(
        feedback_id=new_uuid(),
        result_id=result.result_id,
        task_id=result.task_id,
        feedback_type=feedback_type,
        error_field=(error_field[:128] if error_field else None),
        error_severity=error_severity,
        original_value=original_value,
        corrected_value=corrected_value,
        error_tags=list(error_tags or []),
        feedback_comment=feedback_comment,
        optimization_suggestion=optimization_suggestion,
        status=FeedbackStatus.OPEN.value,
        reviewer_id=reviewer_id,
        trace_id=get_trace_id() or new_trace_id(),
        # MT-B2 S-03：反馈记录落租户归属（result 已归属校验，auth-off 空 dict 行为不变）
        **tenant_values(AuditFeedback),
    )
    session.add(row)
    await session.flush()
    logger.info(
        "feedback_created | feedback_id=%s | result_id=%s | type=%s",
        row.feedback_id, result.result_id, feedback_type,
    )
    return row


@log_calls
async def create_feedbacks_from_correction(
    session: AsyncSession, audit_id: str, *, corrected_data: dict[str, Any], reviewer_id: Optional[str] = None
) -> list[AuditFeedback]:
    """P0 G3 ``corrected_data`` 回流：按字段拆分为多条 ``field_error`` 反馈（CF-04 数据源）。"""
    result = await _load_result(session, audit_id)
    rows: list[AuditFeedback] = []
    for path, corrected in _flatten_corrections(corrected_data):
        if corrected is None:
            continue
        rows.append(AuditFeedback(
            feedback_id=new_uuid(),
            result_id=result.result_id,
            task_id=result.task_id,
            feedback_type=FeedbackType.FIELD_ERROR.value,
            error_field=path[:128],
            error_severity=Severity.ERROR.value,
            original_value=_value_at_path(result.content, path),
            corrected_value=corrected,
            error_tags=["human_correction"],
            status=FeedbackStatus.OPEN.value,
            reviewer_id=reviewer_id,
            trace_id=get_trace_id() or new_trace_id(),
            # MT-B2 S-03：同 create_feedback，落租户归属
            **tenant_values(AuditFeedback),
        ))
    if rows:
        session.add_all(rows)
        await session.flush()
        logger.info("feedback_from_correction | result_id=%s | count=%d", result.result_id, len(rows))
    return rows


def _flatten_corrections(data: Any, prefix: str = "", depth: int = 0) -> list[tuple[str, Any]]:
    """把修正数据展平为 ``路径 → 值`` 列表（嵌套 dict/list 逐层展开，深度防御 6 层）。"""
    rows: list[tuple[str, Any]] = []
    if depth > 6:
        return [(prefix, data)] if prefix else []
    if isinstance(data, dict):
        for key, value in data.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            if isinstance(value, (dict, list)):
                rows.extend(_flatten_corrections(value, path, depth + 1))
            else:
                rows.append((path, value))
    elif isinstance(data, list):
        for index, value in enumerate(data):
            path = f"{prefix}.{index}" if prefix else str(index)
            if isinstance(value, (dict, list)):
                rows.extend(_flatten_corrections(value, path, depth + 1))
            else:
                rows.append((path, value))
    elif prefix:
        rows.append((prefix, data))
    return rows


@log_calls
async def list_feedbacks_by_result(
    session: AsyncSession, audit_id: str, *, page: int = 1, page_size: int = 20
) -> tuple[list[AuditFeedback], int]:
    """S2 单个 AI 结果的反馈列表。"""
    await _load_result(session, audit_id)
    stmt = (
        # MT-B2 S-03：自表补租户过滤（result 已归属校验，此处为纵深防御）
        apply_tenant_filter(
            select(AuditFeedback)
            .where(AuditFeedback.result_id == audit_id)
            .order_by(AuditFeedback.created_at.desc()),
            AuditFeedback,
        )
    )
    return await paginate(session, stmt, page, page_size)


# ---------------------------------------------------------------- S3
@log_calls
async def list_feedbacks(
    session: AsyncSession,
    *,
    result_id: Optional[str] = None,
    task_id: Optional[str] = None,
    feedback_type: Optional[str] = None,
    error_severity: Optional[str] = None,
    error_tag: Optional[str] = None,
    status: Optional[str] = None,
    reviewer_id: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    trace_id: Optional[str] = None,
    generation_type: Optional[str] = None,
    template_id: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[AuditFeedback], int]:
    """S3 反馈分页列表（多维过滤；generation_type/template_id 通过 ai_results 联表过滤）。

    MT-B2 S-03：自表严格租户过滤（结果联查 MT-B1 已收口，此处补反馈自表条件，
    防跨租户 result_id/trace_id 碎片经联表条件外的路径漏出）。
    """
    stmt = apply_tenant_filter(
        select(AuditFeedback).order_by(AuditFeedback.created_at.desc()), AuditFeedback,
    )
    if result_id:
        stmt = stmt.where(AuditFeedback.result_id == result_id)
    if task_id:
        stmt = stmt.where(AuditFeedback.task_id == task_id)
    if feedback_type:
        stmt = stmt.where(AuditFeedback.feedback_type == feedback_type)
    if error_severity:
        stmt = stmt.where(AuditFeedback.error_severity == error_severity)
    if status:
        stmt = stmt.where(AuditFeedback.status == status)
    if reviewer_id:
        stmt = stmt.where(AuditFeedback.reviewer_id == reviewer_id)
    if trace_id:
        stmt = stmt.where(AuditFeedback.trace_id == trace_id)
    if error_tag:
        # JSON 数组成员匹配：统一 cast 为文本后做包含匹配（sqlite / PG 行为一致）
        stmt = stmt.where(cast(AuditFeedback.error_tags, String).contains(error_tag, autoescape=True))
    if generation_type or template_id:
        stmt = stmt.join(AiResult, AiResult.result_id == AuditFeedback.result_id).where(
            *(condition for condition in (
                AiResult.generation_type == generation_type if generation_type else None,
                AiResult.template_id == template_id if template_id else None,
            ) if condition is not None)
        )
    started = _parse_date(start_date)
    if started is not None:
        stmt = stmt.where(AuditFeedback.created_at >= started)
    ended = _parse_date(end_date)
    if ended is not None:
        stmt = stmt.where(AuditFeedback.created_at <= ended)
    return await paginate(session, stmt, page, page_size)


# ---------------------------------------------------------------- S5
@log_calls
async def handle_feedback(
    session: AsyncSession,
    feedback_id: str,
    *,
    status: str,
    handled_note: Optional[str] = None,
    handled_by: Optional[str] = None,
) -> AuditFeedback:
    """S5 反馈闭环（open → applied / dismissed；终态不可重复处理）。

    MT-B2 S-03：严格租户过滤，跨租户/不存在统一「反馈不存在」404。
    """
    row = (
        await session.execute(
            apply_tenant_filter(
                select(AuditFeedback).where(AuditFeedback.feedback_id == feedback_id),
                AuditFeedback,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"反馈不存在：{feedback_id}", code=ErrorCode.NOT_FOUND)
    if row.status != FeedbackStatus.OPEN.value:
        raise ConflictError(
            f"反馈已处理（status={row.status}），不可重复处理",
            data={"feedback_id": feedback_id, "status": row.status},
        )
    row.status = status
    row.handled_by = handled_by
    row.handled_at = datetime.now(timezone.utc)
    if handled_note:
        row.feedback_comment = f"{row.feedback_comment or ''}\n[处理意见] {handled_note}"[:2000]
    await session.flush()
    logger.info("feedback_handled | feedback_id=%s | status=%s | by=%s", feedback_id, status, handled_by)
    return row


# ---------------------------------------------------------------- S4 统计分析
#: 标签/趋势/模板维度需 JSON 与月份聚合（sqlite/PG 方言不同），扫描上限（G8：有界内存）
STATS_SCAN_LIMIT = 2000


@log_calls
async def feedback_stats(session: AsyncSession) -> dict[str, Any]:
    """S4 反馈统计：总数/状态分布/类型分布/严重度分布/模板 Top/标签 Top/月度趋势/优化建议。

    G8：计数与三个分布维度由 SQL ``GROUP BY`` 下推完成；标签/趋势/模板维度因涉及
    JSON 数组成员与跨方言月份函数，仅扫描最近 ``STATS_SCAN_LIMIT`` 条（有界内存），
    模板名一次批量查询（消除 N+1）。
    """
    type_rows = (
        await session.execute(
            # MT-B2 S-03：统计全部收敛到本租户反馈
            apply_tenant_filter(
                select(AuditFeedback.feedback_type, func.count()).group_by(AuditFeedback.feedback_type),
                AuditFeedback,
            )
        )
    ).all()
    severity_rows = (
        await session.execute(
            apply_tenant_filter(
                select(AuditFeedback.error_severity, func.count()).group_by(AuditFeedback.error_severity),
                AuditFeedback,
            )
        )
    ).all()
    status_rows = (
        await session.execute(
            apply_tenant_filter(
                select(AuditFeedback.status, func.count()).group_by(AuditFeedback.status),
                AuditFeedback,
            )
        )
    ).all()
    total = (
        await session.execute(
            apply_tenant_filter(
                select(func.count()).select_from(AuditFeedback), AuditFeedback,
            )
        )
    ).scalar_one()

    by_type = {str(key): int(count) for key, count in type_rows}
    by_severity = {str(key): int(count) for key, count in severity_rows}
    by_status = {str(key): int(count) for key, count in status_rows}

    rows = (
        await session.execute(
            apply_tenant_filter(
                select(AuditFeedback).order_by(AuditFeedback.created_at.desc()).limit(STATS_SCAN_LIMIT),
                AuditFeedback,
            )
        )
    ).scalars().all()

    tag_counter: Counter = Counter()
    field_by_template: dict[str, Counter] = defaultdict(Counter)
    trend_counter: Counter = Counter()
    template_counter: Counter = Counter()

    result_ids = list({row.result_id for row in rows if row.result_id})[:500]
    result_map: dict[str, AiResult] = {}
    if result_ids:
        found = (
            await session.execute(
                # MT-B1 G2：统计维度的结果联查收敛到本租户
                apply_tenant_filter(select(AiResult).where(AiResult.result_id.in_(result_ids)), AiResult)
            )
        ).scalars().all()
        result_map = {row.result_id: row for row in found}

    for row in rows:
        for tag in row.error_tags or []:
            tag_counter[str(tag)] += 1
        month = row.created_at.strftime("%Y-%m") if row.created_at else "unknown"
        trend_counter[month] += 1
        ai = result_map.get(row.result_id or "")
        template_key = (ai.template_id if ai else None) or "none"
        template_counter[template_key] += 1
        if row.error_field:
            field_by_template[template_key][row.error_field] += 1

    # G8：模板名一次批量查询（消除逐条 N+1）
    name_by_id: dict[str, str] = {}
    template_ids = [key for key in template_counter if key != "none"]
    if template_ids:
        from app.models import Template

        found = (
            await session.execute(
                # MT-B1 G2：模板名联查按混合归属过滤（平台 NULL 行 + 本租户行）
                apply_tenant_filter(
                    select(Template).where(Template.template_id.in_(template_ids)),
                    Template,
                    include_shared=True,
                )
            )
        ).scalars().all()
        name_by_id = {row.template_id: row.name for row in found}

    templates_payload: list[dict[str, Any]] = []
    for template_id, count in template_counter.most_common(10):
        templates_payload.append({
            "template_id": template_id,
            "name": name_by_id.get(template_id, template_id),
            "count": count,
            "top_error_field": (field_by_template[template_id].most_common(1) or [(None, 0)])[0][0],
        })

    by_type_full = {key: by_type.get(key, 0) for key in FeedbackType.values()}
    suggestions = await _build_suggestions(session, Counter(by_type_full), tag_counter, field_by_template)
    stats = {
        "total": int(total or 0),
        "open": by_status.get(FeedbackStatus.OPEN.value, 0),
        "applied": by_status.get(FeedbackStatus.APPLIED.value, 0),
        "dismissed": by_status.get(FeedbackStatus.DISMISSED.value, 0),
        "by_type": by_type_full,
        "by_severity": {
            Severity.ERROR.value: by_severity.get(Severity.ERROR.value, 0),
            Severity.WARNING.value: by_severity.get(Severity.WARNING.value, 0),
            Severity.INFO.value: by_severity.get(Severity.INFO.value, 0),
        },
        "by_template": templates_payload,
        "top_tags": [{"tag": tag, "count": count} for tag, count in tag_counter.most_common(10)],
        "trend": [
            {"month": month, "count": count}
            for month, count in sorted(trend_counter.items())
        ],
        "suggestions": suggestions,
        "scan_scope": {"limit": STATS_SCAN_LIMIT, "scanned": len(rows)},
    }
    logger.info("feedback_stats_computed | total=%s | open=%d", total, stats["open"])
    return stats


async def _build_suggestions(
    session: AsyncSession,
    by_type: Counter,
    tag_counter: Counter,
    field_by_template: dict[str, Counter],
) -> list[dict[str, Any]]:
    """规则式优化建议（优先级按错误量排序；可被 CF-05 任务引用）。"""
    suggestions: list[dict[str, Any]] = []
    priority = 1
    field_error_total = sum(by_type.get(key, 0) for key in
                            (FeedbackType.FIELD_ERROR.value, FeedbackType.DATA_ERROR.value))
    if field_error_total:
        top_field = _top_field_overall(field_by_template)
        suggestions.append({
            "priority": priority,
            "text": f"字段类错误共 {field_error_total} 条"
                    + (f"，集中于 {top_field}" if top_field else "")
                    + "；建议补充字段映射提示词示例与类型约束说明",
            "related_prompt_id": await _find_prompt_id(session, "form_fill"),
        })
        priority += 1
    if by_type.get(FeedbackType.KNOWLEDGE_ERROR.value, 0):
        suggestions.append({
            "priority": priority,
            "text": f"标准引用类错误 {by_type[FeedbackType.KNOWLEDGE_ERROR.value]} 条；"
                    "建议更新标准知识库版本并补充 GBZ 条文检索语料",
            "related_prompt_id": await _find_prompt_id(session, "knowledge_retrieval"),
        })
        priority += 1
    if by_type.get(FeedbackType.FORMAT_ERROR.value, 0):
        suggestions.append({
            "priority": priority,
            "text": f"模板一致性偏差 {by_type[FeedbackType.FORMAT_ERROR.value]} 条；"
                    "建议收紧模板结构硬校验（章节/字段顺序/表格列头）提示词",
            "related_prompt_id": await _find_prompt_id(session, "form_fill"),
        })
        priority += 1
    for tag, count in tag_counter.most_common(2):
        suggestions.append({
            "priority": priority,
            "text": f"高频错误标签「{tag}」出现 {count} 次；建议在提示词中增加该类错误的负例说明",
            "related_prompt_id": None,
        })
        priority += 1
    if not suggestions:
        suggestions.append({"priority": 1, "text": "暂无足量反馈数据，建议继续积累审核反馈后再分析",
                            "related_prompt_id": None})
    return suggestions


def _top_field_overall(field_by_template: dict[str, Counter]) -> Optional[str]:
    counter: Counter = Counter()
    for template_counter in field_by_template.values():
        counter.update(template_counter)
    return counter.most_common(1)[0][0] if counter else None


async def _find_prompt_id(session: AsyncSession, category: str) -> Optional[str]:
    row = (
        await session.execute(select(Prompt).where(Prompt.category == category).limit(1))
    ).scalar_one_or_none()
    return row.prompt_id if row is not None else None


def _parse_date(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value)[:19])
    except ValueError:
        try:
            return datetime.strptime(str(value)[:10], "%Y-%m-%d")
        except ValueError:
            return None
