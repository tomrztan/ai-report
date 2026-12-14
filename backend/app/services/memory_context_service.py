# -*- coding: utf-8 -*-
"""上下文记忆管理服务（智能体架构对齐阶段 2 · 用户上下文记忆，MC-01~MC-06）。

职责（对应《智能体架构设计说明》第 4 层数据与知识层 · 用户上下文记忆）：
1. **observe 阶段上下文加载**（``load_memory_context``）：跨会话用户偏好（M1/M2 既有
   ``user_preferences`` 表）+ 最近交互摘要（``memory_interactions``）+ 当前任务状态
   （``memory_task_states``），全部确定性 DB 读取；
2. **意图规格四元组**（``build_intent_spec``）：observe 产出「意图提示 + 规格 + 提示词
   摘要 + 约束」四元组写入 ``AgentState.intent_spec``，丰富编排层输入（§2.1 Observe）；
3. **记忆写入**（finalize 节点）：交互摘要落 ``memory_interactions``、任务状态 upsert
   ``memory_task_states``、「记住…」偏好语句规则式提取（不调用 LLM，确定性）。

设计红线：全部读取为确定性查询，任何失败降级为空上下文（不阻断填报主链路）；
注入 LLM 的记忆摘要仅作前缀，不改写意图识别的输出协议约束。
"""

from __future__ import annotations

import re
import uuid
from typing import Any, Optional

from sqlalchemy import delete as sa_delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.core.tenant import apply_tenant_filter, tenant_values
from app.models import MemoryInteraction, MemoryTaskState
from app.services import preference_service
from app.utils.logging import get_logger, log_calls
from app.utils.pagination import build_page_data, normalize_page, paginate

logger = get_logger(__name__)

#: 「继续/接着上次」类续填表述（observe 恢复执行上下文的确定性触发词）
CONTINUE_PATTERNS: tuple[str, ...] = ("继续", "接着", "上次", "上一次", "还是用", "同样", "续填")

#: 「记住…」偏好语句提取（确定性正则，不调用 LLM）
#  句式一：记住/以后 记住 X[:：=]Y
_PREFORMED_KV_RE = re.compile(r"(?:记住|记一下|以后)[：:]?\s*(.{1,40}?)[:：=]\s*(.{1,200})")
#  句式二：我的 X 是 Y
_MY_FACT_RE = re.compile(r"我的\s*(.{1,20}?)\s*是\s*(.{1,200})")

#: 记忆注入 LLM 意图识别提示词的摘要上限（字符）
_DIGEST_MAX_CHARS = 600
#: observe 注入的最近交互条数（配置 memory_interaction_limit 的硬上限）
_MAX_INTERACTIONS = 10


def new_uuid() -> str:
    return str(uuid.uuid4())


def _task_state_brief(row: MemoryTaskState) -> dict[str, Any]:
    return {
        "state_id": row.state_id,
        "user_id": row.user_id,
        "scope": row.scope,
        "state_json": row.state_json or {},
        "updated_at": row.updated_at,
        "created_at": row.created_at,
    }


def _interaction_brief(row: MemoryInteraction) -> dict[str, Any]:
    return {
        "interaction_id": row.interaction_id,
        "user_id": row.user_id,
        "session_id": row.session_id,
        "summary": row.summary,
        "generation_type": row.generation_type,
        "template_ids": row.template_ids or [],
        "outcome": row.outcome,
        "trace_id": row.trace_id,
        "created_at": row.created_at,
    }


# ============================================================================
# observe 阶段：上下文加载与意图规格四元组
# ============================================================================
@log_calls
async def load_memory_context(
    session: AsyncSession,
    *,
    user_id: str,
    user_text: str = "",
    interaction_limit: Optional[int] = None,
) -> dict[str, Any]:
    """加载跨会话记忆上下文（observe 阶段；全部确定性 DB 读取）。

    Returns:
        ``{
            "preferences": {preferences_json, default_template_id},
            "interactions": [{summary, generation_type, template_ids, outcome, created_at}],  # 最近 N 条
            "task_state": {scope, state_json} | None,
            "is_continuation": bool,   # 用户输入命中「继续/接着上次」类表述
        }``；失败降级为空结构（不阻断主链路）。
    """
    settings_limit = interaction_limit
    if settings_limit is None:
        from app.config import get_settings

        settings_limit = get_settings().memory_interaction_limit
    limit = max(1, min(int(settings_limit or 5), _MAX_INTERACTIONS))

    prefs = await preference_service.get_preferences(session, user_id)
    # MT-B2：记忆按租户隔离（auth-off 直通；auth-on 严格本租户行）
    interaction_rows = (
        await session.execute(
            apply_tenant_filter(
                select(MemoryInteraction).where(MemoryInteraction.user_id == user_id),
                MemoryInteraction,
            )
            .order_by(MemoryInteraction.created_at.desc(), MemoryInteraction.id.desc())
            .limit(limit)
        )
    ).scalars().all()
    task_row = (
        await session.execute(
            apply_tenant_filter(
                select(MemoryTaskState).where(
                    MemoryTaskState.user_id == user_id, MemoryTaskState.scope == "chat"
                ),
                MemoryTaskState,
            ).limit(1)
        )
    ).scalar_one_or_none()

    text = str(user_text or "")
    return {
        "preferences": {
            "preferences_json": prefs.get("preferences_json") or {},
            "default_template_id": prefs.get("default_template_id"),
        },
        "interactions": [
            {
                "summary": row.summary,
                "generation_type": row.generation_type,
                "template_ids": row.template_ids or [],
                "outcome": row.outcome,
                "trace_id": row.trace_id,
                "created_at": row.created_at,
            }
            for row in interaction_rows
        ],
        "task_state": _task_state_brief(task_row) if task_row is not None else None,
        "is_continuation": any(pattern in text for pattern in CONTINUE_PATTERNS),
    }


def build_intent_spec(
    memory: Optional[dict[str, Any]],
    *,
    user_text: str = "",
) -> dict[str, Any]:
    """构造意图规格四元组（智能体架构对齐：intent + spec + prompt + constraints）。

    observe 阶段产出，写入 ``AgentState.intent_spec`` 供编排层与后续节点消费；
    全部字段来自确定性记忆读取，不含 LLM 推断。
    """
    memory = memory or {}
    preferences = memory.get("preferences") or {}
    facts = dict((preferences.get("preferences_json") or {}).get("facts") or {})
    task_state = (memory.get("task_state") or {}).get("state_json") or {}
    spec: dict[str, Any] = {
        "default_template_id": preferences.get("default_template_id"),
        "recent_templates": [
            tid
            for interaction in (memory.get("interactions") or [])
            for tid in (interaction.get("template_ids") or [])
        ][:5],
        "last_generation_type": task_state.get("last_generation_type"),
        "pending_fields": list(task_state.get("pending_fields") or [])[:20],
        "is_continuation": bool(memory.get("is_continuation")),
    }
    return {
        "intent_hint": {
            "is_continuation": spec["is_continuation"],
            "last_generation_type": spec["last_generation_type"],
        },
        "spec": spec,
        "prompt": {"memory_digest": memory_digest(memory)[:_DIGEST_MAX_CHARS],
                   "facts": dict(list(facts.items())[:10])},
        "constraints": ["找不到依据一律输出 null 禁止编造", "模板字段结构 100% 一致"],
    }


def memory_digest(memory: Optional[dict[str, Any]]) -> str:
    """记忆摘要文本（注入 LLM 意图识别 system prompt 的前缀；截断防膨胀）。

    无任何可用记忆时返回空串（调用方零改动——不往提示词注入空内容，
    保证零记忆用户的意图识别 system prompt 与现状一致）。
    """
    memory = memory or {}
    preferences = memory.get("preferences") or {}
    facts = dict((preferences.get("preferences_json") or {}).get("facts") or {})
    lines: list[str] = ["[用户上下文记忆]"]
    if preferences.get("default_template_id"):
        lines.append(f"- 用户默认模板：{preferences['default_template_id']}")
    if facts:
        shown = "；".join(f"{key}={value}" for key, value in list(facts.items())[:5])
        lines.append(f"- 用户偏好：{shown}")
    interactions = memory.get("interactions") or []
    if interactions:
        lines.append("- 最近交互：")
        for interaction in interactions[:3]:
            lines.append(f"  · {str(interaction.get('summary') or '')[:120]}")
    task_state = (memory.get("task_state") or {}).get("state_json") or {}
    if task_state.get("last_templates"):
        names = "、".join(
            str(item.get("name") or item.get("template_id") or "")
            for item in task_state["last_templates"][:3]
        )
        lines.append(f"- 进行中任务最近模板：{names}")
    if memory.get("is_continuation"):
        lines.append("- 用户输入含「继续/接着上次」类表述：优先延续上一任务上下文")
    if len(lines) <= 1:
        return ""
    return "\n".join(lines)[:_DIGEST_MAX_CHARS]


# ============================================================================
# 偏好语句提取（MC-06；确定性正则，不调用 LLM）
# ============================================================================
def _clean_fact_part(part: str) -> str:
    """偏好片段清洗：截断到首个句末标点（防止正则贪婪捕获跨句内容）。"""
    import re as _re

    return _re.split(r"[。；;\n]", str(part or ""), maxsplit=1)[0].strip().strip("，,、：:")


@log_calls
def extract_preference_facts(text: str) -> list[dict[str, str]]:
    """规则式提取「记住 X：Y / 我的 X 是 Y」偏好语句（确定性，零 LLM 开销）。"""
    source = str(text or "")
    extracted: list[dict[str, str]] = []
    seen: set[str] = set()
    for pattern in (_PREFORMED_KV_RE, _MY_FACT_RE):
        for match in pattern.finditer(source):
            key = _clean_fact_part(match.group(1))
            value = _clean_fact_part(match.group(2))
            if not key or not value or key in seen:
                continue
            seen.add(key)
            extracted.append({"key": key[:40], "value": value[:200]})
    return extracted


@log_calls
async def apply_preference_facts(
    session: AsyncSession, *, user_id: str, facts: list[dict[str, str]]
) -> dict[str, Any]:
    """把提取的偏好并入 ``user_preferences.preferences_json.facts``（M2 upsert 语义）。"""
    if not facts:
        return {"applied": 0}
    current = await preference_service.get_preferences(session, user_id)
    preferences_json = dict(current.get("preferences_json") or {})
    merged_facts = dict(preferences_json.get("facts") or {})
    for item in facts:
        merged_facts[str(item.get("key"))] = str(item.get("value"))
    preferences_json["facts"] = merged_facts
    await preference_service.upsert_preferences(session, user_id=user_id, preferences_json=preferences_json)
    logger.info("memory_preference_facts_applied | user_id=%s | facts=%d", user_id, len(facts))
    return {"applied": len(facts)}


# ============================================================================
# finalize：交互摘要与任务状态写入
# ============================================================================
def build_interaction_summary(
    *,
    generation_type: str,
    template_names: list[str],
    filled_count: int,
    empty_count: int,
    confidence_score: Optional[float],
) -> str:
    """确定性生成交互摘要（无 LLM）：意图 + 模板 + 命中/待补字段数 + 置信度。"""
    parts = [f"生成类型 {generation_type}"]
    if template_names:
        parts.append("模板 " + "、".join(template_names[:3]) + ("等" if len(template_names) > 3 else ""))
    parts.append(f"命中 {filled_count} 字段、待补 {empty_count} 字段")
    if confidence_score is not None:
        parts.append(f"置信度 {float(confidence_score):.2f}")
    return "；".join(parts)[:500]


@log_calls
async def record_interaction(
    session: AsyncSession,
    *,
    user_id: str,
    session_id: Optional[str],
    summary: str,
    generation_type: Optional[str],
    template_ids: list[str],
    outcome: str,
    trace_id: Optional[str],
) -> dict[str, Any]:
    """写入交互摘要（finalize 节点；outcome: success|failed；MT-B2：注入租户归属）。"""
    row = MemoryInteraction(
        **tenant_values(MemoryInteraction),
        interaction_id=new_uuid(),
        user_id=user_id,
        session_id=session_id,
        summary=str(summary or "")[:500],
        generation_type=generation_type,
        template_ids=[str(tid) for tid in (template_ids or [])][:20],
        outcome="success" if outcome == "success" else "failed",
        trace_id=trace_id,
    )
    session.add(row)
    await session.flush()
    logger.debug("memory_interaction_recorded | user_id=%s | outcome=%s", user_id, row.outcome)
    return _interaction_brief(row)


@log_calls
async def update_task_state(
    session: AsyncSession,
    *,
    user_id: str,
    scope: str = "chat",
    patch: dict[str, Any],
) -> dict[str, Any]:
    """upsert 当前任务状态（finalize 节点；user_id + scope 唯一，深合并顶层键）。

    MT-B2：查找限定本租户行；新建注入租户归属。
    """
    row = (
        await session.execute(
            apply_tenant_filter(
                select(MemoryTaskState).where(
                    MemoryTaskState.user_id == user_id, MemoryTaskState.scope == scope
                ),
                MemoryTaskState,
            ).limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        row = MemoryTaskState(
            **tenant_values(MemoryTaskState),
            state_id=new_uuid(), user_id=user_id, scope=scope, state_json=dict(patch),
        )
        session.add(row)
    else:
        merged = dict(row.state_json or {})
        merged.update(patch)
        row.state_json = merged
    await session.flush()
    await session.refresh(row)
    logger.debug("memory_task_state_updated | user_id=%s | scope=%s", user_id, scope)
    return _task_state_brief(row)


# ============================================================================
# 维护查询（MC-01~MC-05）
# ============================================================================
@log_calls
async def memory_overview(session: AsyncSession, *, user_id: str) -> dict[str, Any]:
    """记忆总览（MC-01）：observe 注入内容的同源视图（偏好 + 最近交互 + 任务状态）。"""
    context = await load_memory_context(session, user_id=user_id, interaction_limit=5)
    return {
        "preferences": context["preferences"],
        "interactions": context["interactions"],
        "task_state": context["task_state"],
    }


@log_calls
async def list_interactions(
    session: AsyncSession,
    *,
    user_id: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """分页查询交互摘要（MC-02；MT-B2：租户隔离）。"""
    stmt = apply_tenant_filter(select(MemoryInteraction), MemoryInteraction)
    if user_id:
        stmt = stmt.where(MemoryInteraction.user_id == user_id)
    stmt = stmt.order_by(MemoryInteraction.created_at.desc(), MemoryInteraction.id.desc())
    rows, total = await paginate(session, stmt, page=page, page_size=page_size)
    return build_page_data([_interaction_brief(row) for row in rows], *normalize_page(page, page_size), total)


@log_calls
async def delete_interaction(session: AsyncSession, interaction_id: str) -> dict[str, Any]:
    """删除交互摘要（MC-03；MT-B2：租户隔离，跨租户 id 直连 404）。"""
    row = (
        await session.execute(
            apply_tenant_filter(
                select(MemoryInteraction).where(MemoryInteraction.interaction_id == interaction_id),
                MemoryInteraction,
            ).limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"交互记录不存在：{interaction_id}")
    await session.delete(row)
    await session.flush()
    return {"interaction_id": interaction_id}


@log_calls
async def list_task_states(
    session: AsyncSession,
    *,
    user_id: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """分页查询任务状态（MC-04；MT-B2：租户隔离）。"""
    stmt = apply_tenant_filter(select(MemoryTaskState), MemoryTaskState)
    if user_id:
        stmt = stmt.where(MemoryTaskState.user_id == user_id)
    stmt = stmt.order_by(MemoryTaskState.updated_at.desc())
    rows, total = await paginate(session, stmt, page=page, page_size=page_size)
    return build_page_data([_task_state_brief(row) for row in rows], *normalize_page(page, page_size), total)


@log_calls
async def delete_task_state(session: AsyncSession, state_id: str) -> dict[str, Any]:
    """删除任务状态（MC-05；MT-B2：租户隔离，跨租户 id 直连 404）。"""
    row = (
        await session.execute(
            apply_tenant_filter(
                select(MemoryTaskState).where(MemoryTaskState.state_id == state_id),
                MemoryTaskState,
            ).limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"任务状态不存在：{state_id}")
    await session.delete(row)
    await session.flush()
    return {"state_id": state_id}


@log_calls
async def clear_user_memory(session: AsyncSession, *, user_id: str) -> dict[str, int]:
    """清空某用户的记忆（交互 + 任务状态；偏好走 M2 自行维护；MT-B2：租户隔离）。"""
    result_interactions = await session.execute(
        apply_tenant_filter(
            sa_delete(MemoryInteraction).where(MemoryInteraction.user_id == user_id),
            MemoryInteraction,
        )
    )
    result_states = await session.execute(
        apply_tenant_filter(
            sa_delete(MemoryTaskState).where(MemoryTaskState.user_id == user_id),
            MemoryTaskState,
        )
    )
    await session.flush()
    cleared = {
        "interactions": int(result_interactions.rowcount or 0),
        "task_states": int(result_states.rowcount or 0),
    }
    logger.info("memory_cleared | user_id=%s | %s", user_id, cleared)
    return cleared
