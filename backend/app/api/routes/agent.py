# -*- coding: utf-8 -*-
"""Agent 对话填报接口（C1~C8，AG-01~08）。

C1 为 SSE 流式接口，帧规范（契约 §2.1）::

    event: session  data: {"session_id":"...", "trace_id":"..."}
    event: thinking data: {"step_seq":0, "step_phase":"intent_recognition", ...}
    event: message  data: {"delta":"..."}
    event: result   data: {"result_id":"...", "filled_data":{...}, ...}
    event: error    data: {"code":50002, "message":"LLM 不可用"}
    event: done     data: {"session_id":"...", "trace_id":"...", "duration_ms":4820}

MT-B1 隔离改造（ADR-9）：会话/AI 结果的列表与按 id 查询统一经
``_get_conversation_scoped`` / ``_get_result_scoped`` 租户过滤（跨租户 id 猜测
直连统一 404，与既有归属校验同文案）；创建经 ``tenant_values`` 落 tenant_id；
AUTH_ENABLED=false 整体直通（行为不变）。其余模块批次 2 跟进。
"""

from __future__ import annotations

import asyncio
import io
import json
import os
from urllib.parse import quote
from datetime import datetime, timezone
from zipfile import ZIP_DEFLATED, ZipFile
from typing import Any, AsyncIterator, Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from app.agents.graph import AgentGraph, new_agent_state, resolve_checkpoint_resume
from app.agents.harness import HARNESS, HarnessContext
from app.api.deps import CurrentUser, DbSession, PageParams
from app.config import get_settings
from app.constants import ErrorCode, ReviewStatus
from app.core.errors import (
    BadRequestError,
    BatchLimitExceededError,
    ConflictError,
    ExportUnavailableError,
    NotFoundError,
    ValidationFailedError,
)
from app.core import object_storage
from app.core.pdf_renderer import render_html_to_pdf
from app.core.tenant import apply_tenant_filter, require_menu, tenant_values
from app.models import AiResult, Conversation, RawMaterial, Template, ThinkingRecord
from app.schemas.agent import (
    AgentChatRequest,
    AiResultBatchDownloadPayload,
    RefillRequest,
    SessionSubmitRequest,
)
from app.services import detection_task_service as task_service
from app.services import form_generation_service as fg_service
from app.services import prompt_service
from app.utils.logging import get_logger
from app.utils.pagination import build_page_data, paginate
from app.utils.trace import get_trace_id, new_trace_id

logger = get_logger(__name__)

# MT-02 功能包门控：对话填报与 C7/C8/C10 结果详情/下载同属「智能填报」功能域，
# 统一挂 require_menu("/agent/chat")（门控先于 chat 预流校验执行；auth-off 直通、
# 平台身份不受限）。注意 C2~C6 会话管理端点同组受门控。
router = APIRouter(
    prefix="/api/agent", tags=["agent"],
    dependencies=[Depends(require_menu("/agent/chat"))],
)
# 契约要求 C7/C8 挂载在 /api/ai-results 前缀下（DEFECT-003），故单独声明路由组
ai_results_router = APIRouter(
    prefix="/api/ai-results", tags=["ai-results"],
    dependencies=[Depends(require_menu("/agent/chat"))],
)

#: SSE 后台任务强引用集合（G5：防止任务被 GC 中途回收；断连时主动取消）
_ACTIVE_STREAM_TASKS: set[asyncio.Task] = set()

#: C3 会话详情结果恢复总行数上限（消息引用行 + 同 trace 兄弟行合计；超限标注 results_truncated）
_MAX_RESULT_ROWS = 300


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _filled_norm(value: Any, placeholder: Any) -> Any:
    """填充值归一（None/空串/占位符统一为 None，便于 diff 与合并判空）。"""
    if value is None or value == "":
        return None
    if placeholder is not None and value == placeholder:
        return None
    return value


def diff_filled_data(old: Any, new: Any) -> tuple[list[str], dict[str, dict]]:
    """对比两次填充内容，识别人工编辑痕迹。

    Returns:
        (变更字段 key 清单, 表格编辑摘要 {section_key: {cells, rows_added, rows_removed}})。
        行索引用于审计展示，不做 refill 保护键（追加行后索引会漂移）。
    """
    old_content = old if isinstance(old, dict) else {}
    new_content = new if isinstance(new, dict) else {}
    placeholder = new_content.get("placeholder")

    def _field_map(content: dict) -> dict:
        fields: dict = {}
        for section in content.get("sections") or []:
            if isinstance(section, dict):
                fields.update(section.get("fields") or {})
        return fields

    old_fields, new_fields = _field_map(old_content), _field_map(new_content)
    edited_fields = [
        key for key in new_fields
        if _filled_norm(new_fields.get(key), placeholder) != _filled_norm(old_fields.get(key), placeholder)
    ]

    def _table_map(content: dict) -> dict:
        return {
            section.get("key"): (section.get("table") or {})
            for section in content.get("sections") or []
            if isinstance(section, dict) and section.get("key") and section.get("table")
        }

    old_tables, new_tables = _table_map(old_content), _table_map(new_content)
    edited_tables: dict[str, dict] = {}
    for section_key, new_table in new_tables.items():
        old_table = old_tables.get(section_key) or {}
        old_rows = list(old_table.get("rows") or [])
        new_rows = list(new_table.get("rows") or [])
        cells: dict[str, list[str]] = {}
        for idx in range(min(len(old_rows), len(new_rows))):
            old_row, new_row = old_rows[idx] or {}, new_rows[idx] or {}
            changed = sorted(
                col for col in set(old_row) | set(new_row)
                if _filled_norm(new_row.get(col), placeholder) != _filled_norm(old_row.get(col), placeholder)
            )
            if changed:
                cells[str(idx)] = changed
        rows_added = max(len(new_rows) - len(old_rows), 0)
        rows_removed = (
            [str(idx) for idx in range(len(old_rows) - 1, len(new_rows) - 1, -1)]
            if len(old_rows) > len(new_rows) else []
        )
        if cells or rows_added or rows_removed:
            edited_tables[section_key] = {"cells": cells, "rows_added": rows_added, "rows_removed": rows_removed}
    return edited_fields, edited_tables


def _conversation_summary(row: Conversation) -> dict:
    messages = row.messages or []
    preview = ""
    for message in reversed(messages):
        if message.get("role") == "user":
            preview = str(message.get("content", ""))[:80]
            break
    return {
        "session_id": row.session_id,
        "title": row.title or preview or "新会话",
        "template_id": row.template_id,
        "task_id": row.task_id,
        "thinking_enabled": row.thinking_enabled,
        "status": row.status,
        "last_message_preview": preview,
        "message_count": len(messages),
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


# ---------------------------------------------------------------- C2~C4 会话管理
@router.get("/sessions", summary="C2 会话分页列表")
async def list_sessions(
    session: DbSession,
    page: PageParams,
    user: CurrentUser,
    user_id: Optional[str] = Query(default=None, description="按用户过滤"),
    status: Optional[str] = Query(default=None, description="会话状态"),
    keyword: Optional[str] = Query(default=None, description="标题模糊匹配"),
) -> dict:
    """会话分页列表（AG-01，交互参照 Open WebUI 会话列表）。MT-B1：租户过滤。"""
    stmt = apply_tenant_filter(select(Conversation), Conversation).order_by(Conversation.updated_at.desc())
    target_user = user_id or (user if get_settings().auth_enabled else None)
    if target_user:
        stmt = stmt.where(Conversation.user_id == target_user)
    if status:
        stmt = stmt.where(Conversation.status == status)
    if keyword:
        stmt = stmt.where(Conversation.title.contains(keyword, autoescape=True))  # B6：转义通配符
    rows, total = await paginate(session, stmt, page[0], page[1])
    return {"code": 0, "message": "success",
            "data": build_page_data([_conversation_summary(r) for r in rows], page[0], page[1], total)}


@router.get("/sessions/{session_id}", summary="C3 会话详情 + 历史消息")
async def get_session(session_id: str, session: DbSession, user: CurrentUser) -> dict:
    """会话详情（含历史消息、上下文与锁定提示词版本）。

    C3 增强（恢复历史填报结果）：``role == "assistant"`` 且带 ``result_id`` 的消息附带
    ``result`` 对象（键与 C7 详情一致但不含 template_schema）；同一 ``trace_id`` 下
    存在多条结果（多模板批量填报）时附带 ``results`` 数组（G4：兄弟项**不含
    filled_data**，前端按 result_id 懒拉 C7 详情）；结果总行数超上限时 data 顶层
    标注 ``results_truncated=true``（G3，未超限不输出该键）。新键均为可选，向后兼容。

    归属校验（G2）：``AUTH_ENABLED=true`` 时校验 ``Conversation.user_id`` 与当前用户
    一致，不匹配按「会话不存在」返回 404（不泄露存在性）；鉴权关闭时行为不变。
    """
    row = await _get_conversation_scoped(session, session_id)
    if row is None:
        raise NotFoundError(f"会话不存在：{session_id}")
    _ensure_session_owner(row, user, session_id)
    context = row.context or {}
    messages, results_truncated = await _messages_with_results(session, session_id, row.messages or [])
    data = {
        **_conversation_summary(row),
        "messages": messages,
        "context": context,
        "prompt_version_ids": context.get("prompt_version_ids", {}),
    }
    if results_truncated:
        data["results_truncated"] = True
    return {
        "code": 0,
        "message": "success",
        "data": data,
    }


async def _get_conversation_scoped(session: DbSession, session_id: str) -> Optional[Conversation]:
    """按 session_id 取会话（MT-B1：租户过滤；跨租户 id 直连返回 None → 上层 404）。"""
    stmt = apply_tenant_filter(
        select(Conversation).where(Conversation.session_id == session_id), Conversation,
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def _get_result_scoped(session: DbSession, result_id: str) -> Optional[AiResult]:
    """按 result_id 取 AI 结果（MT-B1：租户过滤；跨租户 id 直连返回 None → 上层 404）。"""
    stmt = apply_tenant_filter(
        select(AiResult).where(AiResult.result_id == result_id), AiResult,
    )
    return (await session.execute(stmt)).scalar_one_or_none()


def _ensure_session_owner(row: Conversation, user: str, session_id: str) -> None:
    """G2 会话归属校验：鉴权开启时 ``user_id`` 不匹配按不存在处理。

    与 ``list_sessions`` 同口径（``AUTH_ENABLED`` 开关），不匹配抛 404 且错误文案与
    「会话不存在」一致，避免向越权调用方泄露会话存在性；鉴权关闭（当前开发态）不校验。
    """
    if get_settings().auth_enabled and row.user_id != user:
        logger.warning("session_ownership_denied | session=%s | owner=%s | requester=%s",
                       session_id, row.user_id, user)
        raise NotFoundError(f"会话不存在：{session_id}")


async def _ensure_result_session_owner(db: DbSession, row: AiResult, user: str, result_id: str) -> None:
    """S2 结果归属校验：AI 结果经由其 ``session_id`` 对应会话做归属判定（C9/C7 收口）。

    裁定（复验 S2）：
    - ``result.session_id`` 为空的存量结果**保持可访问**（历史数据无归属信息，
      收紧会直接导致历史结果不可用，避免存量数据不可读）；
    - ``session_id`` 有值但会话行已不存在（异常残留数据）：放行并 WARNING（归属
      无从判定，按「会话不存在」拒绝反而会让属主也无法访问自己的结果）；
    - 会话存在且鉴权开启 → 与 C3 同口径校验 ``Conversation.user_id``，不匹配 404
      （「AI 结果不存在」，同样不泄露存在性）；鉴权关闭时全部放行（行为不变）。
    """
    if not get_settings().auth_enabled or not row.session_id:
        return
    conversation = (
        await db.execute(select(Conversation).where(Conversation.session_id == row.session_id))
    ).scalar_one_or_none()
    if conversation is None:
        logger.warning(
            "result_session_row_missing | result_id=%s | session=%s", result_id, row.session_id,
        )
        return
    if conversation.user_id != user:
        logger.warning(
            "result_ownership_denied | result_id=%s | session=%s | owner=%s | requester=%s",
            result_id, row.session_id, conversation.user_id, user,
        )
        raise NotFoundError(f"AI 结果不存在：{result_id}")


def _result_sort_key(row: AiResult) -> tuple[float, int]:
    """结果行稳定排序键（created_at 升序，id 兜底同刻并发行；空值排最前）。"""
    return (row.created_at.timestamp() if row.created_at else float("-inf"), row.id)


async def _messages_with_results(
    db: DbSession, session_id: str, messages: list
) -> tuple[list, bool]:  # noqa: ANN001 - 消息为 JSONB 半结构化数据
    """为 assistant 消息附加 result/results（消息引用驱动，禁止 N+1）。

    查询策略（G3，共 ≤3 条 SQL）：
    1. 收集消息中引用的 ``result_id`` 清单 → ``in_`` 查询（窗口由消息数天然约束，
       硬上限 300 行）；不再固定 ``limit(100)`` 导致窗口外消息静默缺失结果；
    2. 按去重后的 ``trace_id`` 集合补查同会话同 trace 的兄弟行（一次 ``in_`` 查询，
       限额为剩余预算），保证多模板批量会话的 ``results`` 数组完整；
    3. 涉及模板主键 ``in_`` 查询。

    兄弟行与引用行合并去重后按 (created_at, id) 升序分组。总行数**超过** 300 上限
    时返回 ``results_truncated=True``（调用方在 data 顶层标注该键，未超限不输出）。

    Returns:
        (enriched_messages, results_truncated)。
    """
    referenced_ids = list(dict.fromkeys(
        str(message["result_id"]) for message in messages
        if isinstance(message, dict) and message.get("role") == "assistant" and message.get("result_id")
    ))
    if not referenced_ids:
        return messages, False

    referenced_rows = (
        await db.execute(
            select(AiResult)
            .where(AiResult.session_id == session_id, AiResult.result_id.in_(referenced_ids))
            .order_by(AiResult.created_at.asc(), AiResult.id.asc())
            .limit(_MAX_RESULT_ROWS + 1)  # 多取 1 行用于精确判定「真超限」
        )
    ).scalars().all()
    if not referenced_rows:
        return messages, False
    truncated = len(referenced_rows) > _MAX_RESULT_ROWS
    referenced_rows = referenced_rows[:_MAX_RESULT_ROWS]

    rows: list[AiResult] = list(referenced_rows)
    trace_ids = {row.trace_id for row in referenced_rows if row.trace_id}
    if trace_ids and not truncated:
        budget = _MAX_RESULT_ROWS - len(rows)
        sibling_rows = (
            await db.execute(
                select(AiResult)
                .where(
                    AiResult.session_id == session_id,
                    AiResult.trace_id.in_(trace_ids),
                    # 排除已取回的引用行，避免预算被重复行挤占
                    AiResult.result_id.not_in([row.result_id for row in rows]),
                )
                .order_by(AiResult.created_at.asc(), AiResult.id.asc())
                .limit(budget + 1)
            )
        ).scalars().all()
        if len(sibling_rows) > budget:
            truncated = True
            sibling_rows = sibling_rows[:budget]
        rows.extend(sibling_rows)

    template_ids = {row.template_id for row in rows if row.template_id}
    templates: dict[str, Template] = {}
    if template_ids:
        template_rows = (
            await db.execute(select(Template).where(Template.template_id.in_(template_ids)))
        ).scalars().all()
        templates = {row.template_id: row for row in template_rows}

    by_id = {row.result_id: row for row in rows}
    by_trace: dict[str, list[AiResult]] = {}
    for row in sorted(rows, key=_result_sort_key):
        if row.trace_id:
            by_trace.setdefault(row.trace_id, []).append(row)

    enriched: list = []
    for message in messages:
        if not (
            isinstance(message, dict)
            and message.get("role") == "assistant"
            and message.get("result_id")
        ):
            enriched.append(message)
            continue
        item = dict(message)
        target = by_id.get(str(message["result_id"]))
        if target is not None:
            # 消息级 result 保持全量（含 filled_data，首模板即时渲染）
            item["result"] = fg_service.result_to_brief(target, templates.get(target.template_id))
            siblings = by_trace.get(target.trace_id or "", [])
            if target.trace_id and len(siblings) > 1:
                # G4：results[] 兄弟项省略 filled_data（卡片字段保留），前端懒拉 C7
                item["results"] = [
                    fg_service.result_to_brief(
                        row, templates.get(row.template_id), include_filled=False,
                    )
                    for row in siblings
                ]
        enriched.append(item)
    logger.debug(
        "session_messages_enriched | session=%s | results=%d | traces=%d | truncated=%s",
        session_id, len(rows), len(by_trace), truncated,
    )
    return enriched, truncated


@router.delete("/sessions/{session_id}", summary="C4 删除会话")
async def delete_session(session_id: str, session: DbSession, user: CurrentUser) -> dict:
    """删除会话（级联删除思考记录与提示词加载记录，并解锁已加载提示词）。

    归属校验同 C3（G2）：鉴权开启时仅会话属主可删除，不匹配按 404 处理。
    """
    row = await _get_conversation_scoped(session, session_id)
    if row is None:
        raise NotFoundError(f"会话不存在：{session_id}")
    _ensure_session_owner(row, user, session_id)
    await prompt_service.release_session_loads(session, session_id)
    await session.delete(row)
    await session.commit()
    return {"code": 0, "message": "success", "data": {"session_id": session_id, "deleted": True}}


# ---------------------------------------------------------------- C1 对话（SSE）
@router.post("/chat", summary="C1 Agent 对话（SSE 流式）")
async def agent_chat(payload: AgentChatRequest, session: DbSession, user: CurrentUser) -> StreamingResponse:
    """Agent 对话填报（表单/报告/AI 生成），SSE 流式返回。

    参数与批量限制在进入流之前完成校验（同步错误以 JSON 返回，见契约 C1）。
    """
    settings = get_settings()
    template_ids = HARNESS.validate_template_batch(
        ([payload.template_id] if payload.template_id else []) + list(payload.template_ids or [])
    )
    material_ids = HARNESS.validate_material_ids(payload.files)
    # 已选模板或已挂资料时允许空文本（前端「上传资料后直接填报」场景）
    message = HARNESS.validate_message(payload.message, allow_empty=bool(template_ids or material_ids))
    if payload.llm_provider and payload.llm_provider not in settings.llm_provider_specs:
        raise BadRequestError(
            f"不支持的 LLM 供应商：{payload.llm_provider}（可选：{' / '.join(settings.llm_provider_specs)}）",
            code=ErrorCode.BAD_REQUEST,
        )
    if payload.task_id:
        # MT-B1 S4：任务归属校验（跨租户 task_id 预流统一 404，杜绝 analysis/
        # knowledge 分支消费外租户任务数据；get_task 已含租户过滤）
        await task_service.get_task(session, payload.task_id)
    if template_ids or material_ids:
        # MT-B1 S2：模板/资料引用预流校验（与图内 harness 加载完全同口径——
        # 内置共享 + 本租户模板可读、资料严格等值；他租户引用统一 404 且在
        # 进流前以 JSON 显式暴露，而非流内 40401 降级为空结果）
        probe_ctx = HarnessContext(session=session, session_id=payload.session_id or "", user_id=user)
        await HARNESS.load_templates(probe_ctx, template_ids)
        await HARNESS.load_materials(probe_ctx, material_ids)
    trace_id = get_trace_id() or new_trace_id()
    thinking_enabled = settings.thinking_mode_default if payload.thinking is None else bool(payload.thinking)

    conversation: Optional[Conversation] = None
    resume_checkpoint: dict = {}
    if payload.session_id:
        conversation = await _get_conversation_scoped(session, payload.session_id)
        if conversation is None:
            raise NotFoundError(f"会话不存在：{payload.session_id}")
        # S2 归属校验收口：续聊他人会话与 C3/C4 同口径 404（新建会话分支无需校验）
        _ensure_session_owner(conversation, user, payload.session_id)
        context = dict(conversation.context or {})
        if template_ids:
            conversation.template_id = template_ids[0]
            context["template_ids"] = template_ids
            conversation.context = context
        if payload.task_id:
            conversation.task_id = payload.task_id
        # DEFECT-011：上一轮运行被中断时，从检查点节点接续（正常收尾会清除检查点）。
        # 架构符合度审计 A2+A6：接续不再无条件放行——①恢复节点白名单（仅无上游
        # 中间 state 依赖的入口侧节点，白名单外回落入口重跑并 INFO 留痕）；
        # ②冲突检测（续跑请求显式携带 template_ids/material_ids 且与检查点记录
        # 冲突时丢弃检查点从入口重跑，WARNING 留痕——参数变更=新任务）；
        # ③检查点最小状态负载（template_ids/material_ids）一致性校验。
        saved = dict(context.get("checkpoint") or {})
        cp_checkpoint, cp_action, cp_reason = resolve_checkpoint_resume(
            saved,
            request_template_ids=list(template_ids) or None,
            request_material_ids=list(material_ids) or None,
            session_template_ids=(
                [str(tid) for tid in (context.get("template_ids") or [])]
                or ([conversation.template_id] if conversation.template_id else [])
                or None
            ),
        )
        if cp_action == "resume":
            resume_checkpoint = cp_checkpoint
            # 真实接续（A2）：续跑请求未显式携带模板时沿用会话留存模板清单
            #（一致性已由 resolve_checkpoint_resume 校验），保证 template_parsing
            # 接续时能重新加载模板产物，下游链路完整
            if not template_ids:
                template_ids = [str(tid) for tid in (context.get("template_ids") or [])]
                if template_ids:
                    conversation.template_id = template_ids[0]
                    logger.debug(
                        "checkpoint_resume_templates_restored | session=%s | templates=%s",
                        payload.session_id, ",".join(template_ids),
                    )
            logger.info(
                "checkpoint_resume | session=%s | node=%s",
                payload.session_id, cp_checkpoint.get("node"),
            )
        elif cp_action == "fallback":
            logger.info(
                "checkpoint_resume_fallback | session=%s | node=%s | reason=%s",
                payload.session_id, saved.get("node"), cp_reason,
            )
        elif cp_action == "conflict":
            logger.warning(
                "checkpoint_discarded_conflict | session=%s | node=%s | reason=%s",
                payload.session_id, saved.get("node"), cp_reason,
            )
    else:
        conversation = Conversation(
            session_id=new_trace_id(),
            user_id=user,
            title=message[:60],
            template_id=template_ids[0] if template_ids else None,
            task_id=payload.task_id,
            messages=[],
            context={"template_ids": template_ids, "material_ids": material_ids},
            thinking_enabled=thinking_enabled,
            **tenant_values(Conversation),  # MT-B1：新会话归属当前租户
        )
        session.add(conversation)
        await session.flush()
        # 提示词会话绑定（H7 语义落地）：新会话自动锁定全部存在 active 版本的提示词
        # 最新版本（幂等；异常仅 WARNING 不阻断对话；随下方既有 commit 一起提交）
        await prompt_service.ensure_session_prompt_loads(session, conversation.session_id)

    session_id = conversation.session_id
    logger.info(
        "agent_chat_start | session=%s | templates=%s | files=%d | thinking=%s | provider=%s | trace=%s",
        session_id,
        ",".join(template_ids) if template_ids else "-",
        len(material_ids),
        thinking_enabled,
        payload.llm_provider or "default",
        trace_id,
    )
    messages = list(conversation.messages or [])
    messages.append({"role": "user", "content": message, "files": material_ids, "created_at": _now()})
    conversation.messages = messages
    conversation.thinking_enabled = thinking_enabled
    await session.flush()
    # G5：图执行改用后台自建会话，需先提交会话/消息，保证后台会话可见
    await session.commit()

    state = new_agent_state(
        session_id=session_id,
        user_id=user,
        task_id=payload.task_id or conversation.task_id,
        template_id=template_ids[0] if template_ids else None,
        template_ids=template_ids,
        thinking_enabled=thinking_enabled,
        messages=messages,
        user_text=message,
        uploaded_files=material_ids,
        llm_provider_selected=payload.llm_provider,
        overrides=dict((payload.context or {}).get("overrides") or {}),
        checkpoint=resume_checkpoint,
    )

    queue: asyncio.Queue = asyncio.Queue()

    async def emitter(event: str, data: dict) -> None:
        await queue.put((event, data))

    async def _run_graph() -> None:
        # G5：后台任务自建会话（请求级会话随请求结束关闭，后台任务不得复用）
        from app.db import get_session_factory

        factory = get_session_factory()
        try:
            async with factory() as owned_session:
                ctx = HarnessContext(
                    session=owned_session,
                    session_id=session_id,
                    user_id=user,
                    task_id=state.get("task_id"),
                    trace_id=trace_id,
                    enable_thinking=thinking_enabled,
                    source_overrides=state.get("overrides") or {},
                )
                # S1 生产接线：报告管线开启时注册 report_generation 节点（条件边把
                # report 意图路由到报告生成 Worker）；关闭时图结构与历史完全一致
                graph = AgentGraph(with_report_node=get_settings().report_pipeline_enabled)
                await graph.run(state, ctx, emitter=emitter)
                await owned_session.commit()
        except asyncio.CancelledError:
            logger.warning("agent_chat_cancelled | session=%s", session_id)
            raise
        except Exception as exc:  # noqa: BLE001 - 图执行异常转为 error 帧
            logger.exception("agent_chat_failed | session=%s", session_id)
            await queue.put(("error", {"code": int(ErrorCode.INTERNAL_ERROR), "message": str(exc)[:300]}))
        finally:
            await queue.put(None)

    task = asyncio.create_task(_run_graph())
    _ACTIVE_STREAM_TASKS.add(task)

    async def event_stream() -> AsyncIterator[bytes]:
        disconnected = False
        try:
            yield _sse("session", {"session_id": session_id, "trace_id": trace_id})
            while True:
                item = await queue.get()
                if item is None:
                    break
                event, data = item
                yield _sse(event, data)
            await task  # 传播图执行异常（已转换为 error 帧）
        except asyncio.CancelledError:
            disconnected = True
            raise
        finally:
            _ACTIVE_STREAM_TASKS.discard(task)
            if disconnected and not task.done():
                task.cancel()
                logger.warning("agent_stream_disconnected | session=%s | cancelled=true", session_id)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            "X-Trace-Id": trace_id,
        },
    )


def _sse(event: str, data: dict) -> bytes:
    """编码 SSE 帧（``event:`` + ``data:``，JSON 序列化，中文不转义）。"""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n".encode("utf-8")


# ---------------------------------------------------------------- C5 提交填报
@router.post("/sessions/{session_id}/submit", summary="C5 提交填报结果（确认）")
async def submit_session(
    session_id: str, payload: SessionSubmitRequest, session: DbSession, user: CurrentUser
) -> dict:
    """确认提交填报结果：校验 Schema 一致性后落库并进入审核（AG-08）。

    归属校验（S2 收口）：鉴权开启时仅会话属主可提交，不匹配按 404 处理（同 C3 口径）。
    """
    conversation = await _get_conversation_scoped(session, session_id)
    if conversation is None:
        raise NotFoundError(f"会话不存在：{session_id}")
    _ensure_session_owner(conversation, user, session_id)
    if not payload.confirm:
        raise BadRequestError("confirm 必须为 true 才会提交", code=ErrorCode.BAD_REQUEST)

    result = await _get_result_scoped(session, payload.result_id)
    if result is None:
        raise NotFoundError(f"AI 结果不存在：{payload.result_id}")

    schema_validation: dict = {"schema_ok": True, "errors": [], "warnings": []}
    template_schema: Optional[dict] = None
    if result.template_id:
        template = await fg_service.get_template(session, result.template_id, include_inactive=True)
        template_schema = template.schema_json
        schema_validation = HARNESS.enforce_schema_conformance(template_schema, payload.filled_data)

    # 人工编辑留痕：服务端 diff 旧/新 content（补充填报合并时据此保护人工修改不被覆盖）
    edited_fields, edited_tables = diff_filled_data(result.content, payload.filled_data)
    old_details = dict(result.confidence_details or {})
    result.content = payload.filled_data
    if template_schema:
        # C5 优化：对含人工编辑的最终内容重算置信度与审核策略
        # （人工编辑计 manual/1.0，G4 必填缺失仍封顶 0.84；review_status 维持进入审核语义不变）
        score, details, strategy = fg_service.recompute_confidence_for_content(
            template_schema, payload.filled_data, old_details, edited_fields, schema_validation,
        )
        result.confidence_score = score
        result.review_strategy = strategy
    else:
        details = dict(old_details)
    details["submitted"] = True
    details["schema_validation"] = schema_validation
    if edited_fields:
        details["manual_edited_fields"] = list(
            dict.fromkeys((details.get("manual_edited_fields") or []) + edited_fields)
        )
    if edited_tables:
        details["manual_edited_tables"] = {**(details.get("manual_edited_tables") or {}), **edited_tables}
    result.confidence_details = details
    await session.commit()
    logger.info(
        "session_result_submitted | session=%s | result_id=%s | edited_fields=%d | edited_tables=%d | "
        "confidence=%s | strategy=%s",
        session_id, result.result_id, len(edited_fields), len(edited_tables),
        result.confidence_score, result.review_strategy,
    )
    return {
        "code": 0,
        "message": "success",
        "data": {
            "result_id": result.result_id,
            "review_strategy": result.review_strategy,
            "review_status": result.review_status,
            "confidence_score": result.confidence_score,
            "task_status": await _task_status(session, result.task_id),
            "manual_edited_fields": details.get("manual_edited_fields") or [],
            "fill_stats": fg_service.compute_fill_stats(result.content, details, template_schema),
        },
    }


async def _task_status(session, task_id: Optional[str]) -> Optional[str]:  # noqa: ANN001
    if not task_id:
        return None
    try:
        return (await task_service.get_task(session, task_id)).task_status
    except NotFoundError:
        return None


# ---------------------------------------------------------------- C6 思考记录
@router.get("/sessions/{session_id}/thinking", summary="C6 会话思考过程记录")
async def session_thinking(
    session_id: str,
    session: DbSession,
    user: CurrentUser,
    result_id: Optional[str] = Query(default=None),
    trace_id: Optional[str] = Query(default=None),
) -> dict:
    """该会话思考过程记录（AG-04，按 step_seq 升序）。

    归属校验（S2 收口）：会话不存在 → 404（与 C3 一致，此前对不存在会话返回空列表
    存在枚举面）；鉴权开启时仅会话属主可读取，不匹配同样 404。
    """
    conversation = await _get_conversation_scoped(session, session_id)
    if conversation is None:
        raise NotFoundError(f"会话不存在：{session_id}")
    _ensure_session_owner(conversation, user, session_id)
    stmt = (
        select(ThinkingRecord)
        .where(ThinkingRecord.session_id == session_id)
        .order_by(ThinkingRecord.step_seq.asc(), ThinkingRecord.id.asc())
    )
    if result_id:
        stmt = stmt.where(ThinkingRecord.result_id == result_id)
    if trace_id:
        stmt = stmt.where(ThinkingRecord.trace_id == trace_id)
    rows = (await session.execute(stmt)).scalars().all()
    items = [
        {
            "record_id": row.record_id,
            "step_seq": row.step_seq,
            "step_phase": row.step_phase,
            "step_content": row.step_content,
            "detail": row.detail,
            "status": row.status,
            "duration_ms": row.duration_ms,
            "created_at": row.created_at,
            # 工具级留痕增量字段（节点级步骤为 None，前端按需展示）
            "agent": (row.metadata_ or {}).get("agent") or (row.metadata_ or {}).get("agent_type"),
            "tool": (row.metadata_ or {}).get("tool"),
        }
        for row in rows
    ]
    # DEFECT-016：契约 §1.3 要求完整分页结构（items/page/page_size/total/total_pages）
    return {"code": 0, "message": "success",
            "data": build_page_data(items, 1, len(items) or 1, len(items))}


# ---------------------------------------------------------------- C7/C8/C9 AI 结果（/api/ai-results）
@ai_results_router.get("", summary="C11 AI 结果分页列表（检测任务详情「已填报表单」）")
async def list_ai_results(
    session: DbSession,
    page: PageParams,
    user: CurrentUser,
    task_id: Optional[str] = Query(default=None, description="按检测任务过滤"),
    generation_type: Optional[str] = Query(default=None, description="按生成类型过滤"),
) -> dict:
    """按任务列出已填报表单/结果（tenant 隔离；轻量概要，不含 filled_data/template_schema）。

    template_name 批量查 templates 表补充（防 N+1），模板行缺失回退
    confidence_details 内冗余（与 result_to_brief 同口径）。
    """
    stmt = apply_tenant_filter(select(AiResult), AiResult).order_by(AiResult.created_at.desc())
    if task_id:
        stmt = stmt.where(AiResult.task_id == task_id)
    if generation_type:
        stmt = stmt.where(AiResult.generation_type == generation_type)
    rows, total = await paginate(session, stmt, page[0], page[1])
    template_ids = {row.template_id for row in rows if row.template_id}
    template_names: dict[str, str] = {}
    if template_ids:
        trows = await session.execute(
            select(Template.template_id, Template.name).where(Template.template_id.in_(template_ids))
        )
        template_names = dict(trows.all())
    items = []
    for row in rows:
        details = row.confidence_details or {}
        items.append({
            "result_id": row.result_id,
            "task_id": row.task_id,
            "session_id": row.session_id,
            "template_id": row.template_id,
            "template_name": template_names.get(row.template_id) or details.get("template_name"),
            "generation_type": row.generation_type,
            "confidence_score": row.confidence_score,
            "review_strategy": row.review_strategy,
            "review_status": row.review_status,
            "trace_id": row.trace_id,
            "created_at": row.created_at,
        })
    return {"code": 0, "message": "success", "data": build_page_data(items, page[0], page[1], total)}


@ai_results_router.get("/{result_id}", summary="C7 AI 结果详情")
async def get_ai_result(result_id: str, session: DbSession, user: CurrentUser) -> dict:
    """AI 结果详情（表单预览数据 + 置信度 + fill_stats + template_schema，AG-07）。

    归属校验（S2 收口）：``result.session_id`` 有值时按其会话归属判定（鉴权开启时
    不属主 404）；``session_id`` 为空的存量结果保持可访问（历史数据裁定，见
    ``_ensure_result_session_owner``）。C8 下载端点本轮不动（前端原始链接 href
    匿名可用为既有依赖，待裁定项）。
    """
    result = await _get_result_scoped(session, result_id)
    if result is None:
        raise NotFoundError(f"AI 结果不存在：{result_id}")
    await _ensure_result_session_owner(session, result, user, result_id)
    template_schema: Optional[dict] = None
    if result.template_id:
        try:
            template = await fg_service.get_template(session, result.template_id, include_inactive=True)
            template_schema = template.schema_json
        except NotFoundError:
            # 模板已软删/停用：降级为无 schema（前端回退 JSON 视图），不阻断详情
            logger.warning(
                "ai_result_template_missing | result_id=%s | template_id=%s", result_id, result.template_id
            )
    data = fg_service.result_to_detail(result, template_schema)
    data["fill_stats"] = fg_service.compute_fill_stats(result.content, result.confidence_details, template_schema)
    return {"code": 0, "message": "success", "data": data}


@ai_results_router.post("/{result_id}/refill", summary="C9 补充资料补充填报（保守合并写回）")
async def refill_ai_result(
    result_id: str, payload: RefillRequest, session: DbSession, user: CurrentUser
) -> dict:
    """补充填报：用补充资料重新抽取，人工编辑与已填字段不覆盖，表格仅追加非占位新行。

    合并后重算置信度与审核路由；材料须与结果同会话/任务（42201），单次 ≤10（40001）。
    归属校验（S2 收口）：结果经 ``session_id`` 会话归属判定，不属主 404（同 C3 口径）。
    """
    from app.services import material_service

    result = await _get_result_scoped(session, result_id)
    if result is None:
        raise NotFoundError(f"AI 结果不存在：{result_id}")
    await _ensure_result_session_owner(session, result, user, result_id)
    if not result.template_id:
        raise ValidationFailedError("该结果未关联模板，无法补充填报")
    if result.review_status in (ReviewStatus.APPROVED.value, ReviewStatus.REJECTED.value):
        raise ConflictError("结果已终审（通过/驳回），不可补充填报")
    template = await fg_service.get_template(session, result.template_id, include_inactive=True)

    material_ids = list(dict.fromkeys(payload.material_ids))
    if len(material_ids) > 10:
        raise BatchLimitExceededError(
            f"单次补充填报材料数超过限制（≤10），实际 {len(material_ids)}",
            data={"limit": 10, "actual": len(material_ids), "message": "补充填报单次最多 10 个材料"},
        )
    for material_id in material_ids:
        material = await material_service.get_material(session, material_id, with_splits=False)
        # 归属校验：会话或任务一致（均为 None 不算匹配）
        same_session = bool(material.session_id) and material.session_id == result.session_id
        same_task = (
            bool(material.task_id) and bool(result.task_id) and material.task_id == result.task_id
        )
        if not (same_session or same_task):
            raise ValidationFailedError(
                f"材料 {material_id} 与该结果不属于同一会话/任务，不可用于补充填报"
            )

    # 会话已有材料一并纳入抽取范围（合并是保守的：旧材料只能回填空字段，不会覆盖既有值）
    session_material_ids: list[str] = []
    if result.session_id:
        rows = await session.execute(
            select(RawMaterial.material_id).where(RawMaterial.session_id == result.session_id)
        )
        session_material_ids = [
            mid for (mid,) in rows.all() if mid and mid not in material_ids
        ]
    all_material_ids = material_ids + session_material_ids
    texts, missing = await material_service.load_material_texts(session, all_material_ids)
    for material_id in missing:
        # 未解析材料即时解析（对齐 form_filler 即时补解析模式；40901 并发抢占容忍跳过）
        try:
            parsed = await material_service.parse_material(session, material_id)
        except ConflictError:
            logger.warning("refill_parse_claim_conflict | material_id=%s", material_id)
            continue
        if parsed.parsed_content:
            texts.append(parsed.parsed_content)
        # G1：向量嵌入在 commit 后执行——此处提交仅含解析状态写入（幂等状态机，
        # 与 C9 既有「即时补解析」持久化语义一致），随后调度后台嵌入（失败仅 WARNING）
        try:
            await session.commit()
            material_service.schedule_vector_embed(material_id)
        except Exception as exc:  # noqa: BLE001 - 提交/调度失败不阻断补充填报主链路
            logger.warning(
                "refill_vector_embed_schedule_failed | material_id=%s | error=%s",
                material_id, exc,
            )
    additional_text = (payload.additional_text or "").strip()
    if not texts and not additional_text:
        raise ValidationFailedError("补充资料均无可用文本（未解析或解析为空），请先完成资料解析")

    # C9 优化：资料 split_results 结构化片段（key_value/table）优先进入结构化抽取路径
    fragments: dict = {}
    if all_material_ids:
        fragments = await material_service.load_material_fragments(session, all_material_ids)
    # 补充文本中显式「覆盖/修改 XXX」语义 → 唯一可覆盖非空旧值的通道（其余仍仅填空）
    force_overrides = fg_service.parse_override_intents(additional_text, template.schema_json)

    summary = await fg_service.refill_result(
        session,
        result=result,
        template=template,
        material_texts=texts,
        material_ids=material_ids,
        overrides=payload.overrides,
        operator_id=user,
        additional_text=additional_text,
        force_overrides=force_overrides,
        key_values=list(fragments.get("key_values") or []),
        table_fragments=list(fragments.get("tables") or []),
        table_key_candidates=list(fragments.get("table_key_candidates") or []),
    )
    await session.commit()
    data = fg_service.result_to_detail(result, template.schema_json)
    data["fill_stats"] = fg_service.compute_fill_stats(result.content, result.confidence_details, template.schema_json)
    data["refill_summary"] = summary
    logger.info(
        "result_refill_done | result_id=%s | filled=%d | appended_rows=%s | trace_id=%s",
        result_id, len(summary["filled_fields"]), summary["appended_rows"], get_trace_id(),
    )
    return {"code": 0, "message": "success", "data": data}


def _sanitize_download_name(value: str) -> str:
    """净化下载文件名：剔除 Windows 非法字符与控制字符、去首尾空白与多余点号。

    空结果由调用方回退（result_id），本函数只做字符级清洗，不做日志与落库。
    """
    illegal = '\\/:*?"<>|'
    cleaned = "".join(
        char for char in str(value or "")
        if char not in illegal and ord(char) > 31 and ord(char) != 127
    )
    return cleaned.strip().strip(".")


async def _render_ai_result_export(
    session: DbSession,
    result: AiResult,
    template_row: Optional[Template],
    fmt: str,
) -> tuple[dict, str, str]:
    """按 ``fmt`` 渲染单个 AI 结果到 ``report_dir``（C8 单结果下载与 C10 批量 zip 共用）。

    Args:
        session: 数据库会话（xlsx_original 分支预载会话/任务材料用）。
        result: AI 结果行（``content`` 为填充数据源）。
        template_row: 关联模板行（已删/未关联时为 ``None``，各分支按原逻辑回退）。
        fmt: 目标格式（pdf / docx / xlsx / xlsx_original），合法性由调用方校验。

    Returns:
        ``(rendered, media_type, effective_fmt)``；``fmt="xlsx"/"pdf"`` 且模板为
        xlsx_placeholder + source_xlsx 时分别升级为 ``xlsx_original``/``pdf_original``
        （后者渲染后回写 ``fmt="pdf"``，调用方按 pdf 落文件名）。

    Raises:
        业务异常直接上抛（缺失依赖 50302、原表缺失 404 等），失败策略由调用方决定。
    """
    # 国标附录 C 模板（render_mode=xlsx_placeholder）的 Excel 导出统一走原格式渲染：
    # 「字段|内容」平铺无法满足「表头/字段布局与模板一致」的导出要求
    schema_meta = (template_row.schema_json if template_row else None) or {}
    original_eligible = (
        schema_meta.get("render_mode") == "xlsx_placeholder" and bool(schema_meta.get("source_xlsx"))
    )
    if fmt == "xlsx" and original_eligible:
        fmt = "xlsx_original"
    # 国标原表模板的 PDF 导出同样遵循原表布局：按占位符回写原格式工作簿后
    # 整表转 PDF（与原格式 Excel 同一渲染源，仅产物格式不同）
    if fmt == "pdf" and original_eligible:
        fmt = "pdf_original"

    settings = get_settings()
    if fmt in ("xlsx_original", "pdf_original"):
        from app.core.xlsx_template_renderer import render_filled_xlsx

        if not result.template_id:
            raise BadRequestError(
                "该结果未关联模板，无法按原格式输出", code=ErrorCode.VALIDATION_FAILED,
            )
        # 模板行复用入口处的一次查询（查询不到时 schema 为空 → 与原逻辑同样抛 40001）
        schema = schema_meta
        source_name = schema.get("source_xlsx")
        if schema.get("render_mode") != "xlsx_placeholder" or not source_name:
            raise BadRequestError(
                "该模板不支持原格式 Excel 输出（缺少 source_xlsx / render_mode）",
                code=ErrorCode.VALIDATION_FAILED,
            )
        template_path = os.path.join(settings.data_dir, "331-excel-models", source_name)
        template_path = object_storage.ensure_local(template_path)  # minio 模式：本地缺失自动回源
        if not os.path.isfile(template_path):
            raise NotFoundError(f"原表模板文件缺失：{source_name}")
        # 预载会话/任务可见材料（image 字段经 material_id 解析文件嵌入）
        material_rows = (
            await session.execute(
                select(RawMaterial).where(
                    (RawMaterial.session_id == result.session_id)
                    | (RawMaterial.task_id == result.task_id),
                )
            )
        ).scalars().all()
        material_map = {
            row.material_id: (object_storage.ensure_local(row.file_path), row.filename)
            for row in material_rows if row.file_path
        }
        output_path = os.path.join(settings.report_dir, f"{result.result_id}.xlsx")
        rendered = await asyncio.to_thread(
            render_filled_xlsx,
            schema=schema,
            filled_data=result.content or {},
            template_path=template_path,
            output_path=output_path,
            resolve_material=lambda material_id: material_map.get(material_id),
        )
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if fmt == "pdf_original":
            # 原格式工作簿整表转 PDF（WeasyPrint/浏览器渲染链），对外仍按 pdf 语义返回
            from app.core.xlsx_pdf_renderer import render_xlsx_to_pdf

            pdf_path = os.path.join(settings.report_dir, f"{result.result_id}.pdf")
            rendered = await asyncio.to_thread(
                render_xlsx_to_pdf,
                object_storage.ensure_local(output_path),
                pdf_path,
                str((result.content or {}).get("title") or "表单"),
            )
            output_path = pdf_path
            media_type = "application/pdf"
            fmt = "pdf"
    elif fmt in ("docx", "xlsx"):
        from app.core.export_renderer import render_report_to_docx, render_report_to_xlsx

        renderer = render_report_to_docx if fmt == "docx" else render_report_to_xlsx
        output_path = os.path.join(settings.report_dir, f"{result.result_id}.{fmt}")
        kwargs = dict(
            title=(result.content or {}).get("title") or "职业卫生表单",
            report_type=result.generation_type,
            task_no=None,
            client_name=None,
            filled_data=result.content or {},
            compliance={"checks": [], "passed": True},
            output_path=output_path,
        )
        # G9：同步渲染放入线程池，避免阻塞事件循环
        rendered = await asyncio.to_thread(renderer, **kwargs)
        media_type = (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            if fmt == "docx"
            else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
    else:
        from app.services.report_service import render_report_html

        html = render_report_html(
            title=(result.content or {}).get("title") or "职业卫生表单",
            report_type=result.generation_type,
            task_no=None,
            client_name=None,
            filled_data=result.content or {},
            compliance={"checks": [], "passed": True},
        )
        output_path = os.path.join(settings.report_dir, f"{result.result_id}.pdf")
        # G9：WeasyPrint 渲染为同步阻塞，放入线程池执行
        rendered = await asyncio.to_thread(render_html_to_pdf, html, output_path, "表单")
        media_type = "application/pdf"
    object_storage.replicate(output_path)  # minio 模式：渲染产物同步对象存储（失败仅告警）
    return rendered, media_type, fmt


@ai_results_router.get("/{result_id}/download", summary="C8 AI 结果文件下载（pdf/docx/xlsx，RO-02）")
async def download_ai_result(
    result_id: str,
    session: DbSession,
    format: str = Query(default="pdf", description="pdf / docx / xlsx / xlsx_original（国标模板的 pdf/xlsx 自动升级原格式渲染）"),
) -> StreamingResponse:
    """AI 结果文件下载（AG-07）。

    P1 扩展（契约 §3.2 C8）：``format`` 支持 ``docx``/``xlsx``，与 PDF 共用同一内容管线；
    渲染依赖缺失时返回 50302 并说明缺失依赖（不降级为 500）。
    ``xlsx_original``：以国标原表（含 [[N]] 占位符）为模板输出，保留原样式（GBZ 331 附录 C 调查表）。
    下载文件名优先级：模板表名 → ``content.title`` → ``result_id``；
    ``Content-Disposition`` 携带 ASCII 回退名（result_id.ext）与 RFC 5987 ``filename*``（模板表名）。
    归属校验：本端点暂未收紧（前端「原始链接」``<a href>`` 匿名可用为既有依赖，
    收紧需前端改 blob 拉取，待契约裁定）；批量打包端点（C10）已按 C7 严格口径实现。
    """
    fmt = (format or "pdf").strip().lower()
    if fmt not in ("pdf", "docx", "xlsx", "xlsx_original"):
        raise BadRequestError("format 取值非法（支持 pdf / docx / xlsx / xlsx_original）")
    result = await _get_result_scoped(session, result_id)
    if result is None:
        raise NotFoundError(f"AI 结果不存在：{result_id}")

    # 模板行一次查询三处复用（xlsx 升级判断 / xlsx_original 渲染 / 下载命名）；
    # 模板已删/未关联时为 None，各分支按原逻辑自然回退
    template_row = (
        await session.execute(
            select(Template).where(Template.template_id == result.template_id)
        )
    ).scalar_one_or_none() if result.template_id else None

    rendered, media_type, fmt = await _render_ai_result_export(session, result, template_row, fmt)

    download_ext = "xlsx" if fmt in ("xlsx", "xlsx_original") else fmt
    with open(object_storage.ensure_local(rendered["file_path"]), "rb") as handle:
        content = handle.read()
    # 下载文件名优先级：模板表名 → content.title → result_id（模板已删/未关联自然回退，
    # 净化后为空再兜底 result_id），用户保存的文件名与填报模板表名一致
    raw_name = (
        (template_row.name if template_row else None)
        or (result.content or {}).get("title")
        or result.result_id
    )
    safe_name = _sanitize_download_name(str(raw_name)) or result.result_id
    display_name = f"{safe_name}.{download_ext}"
    quoted_name = quote(display_name)
    logger.debug("download_filename_resolved | result_id=%s | name=%s | fmt=%s",
                 result_id, display_name, fmt)
    # HTTP header 仅接受 latin-1：中文名必须 RFC 5987 百分号编码，否则 Starlette 抛 500。
    # filename 为 ASCII 安全回退（result_id）；filename*（RFC 5987）承载模板表名，前端 parseFilename 优先解析
    return StreamingResponse(
        iter([content]),
        media_type=media_type,
        headers={
            "Content-Disposition": (
                f'attachment; filename="{result.result_id}.{download_ext}"; '
                f"filename*=UTF-8''{quoted_name}"
            ),
            "X-Original-Filename": quoted_name,
            "X-Renderer": rendered["renderer"],
            "X-Trace-Id": get_trace_id() or "",
        },
    )


@ai_results_router.post("/batch-download", summary="C10 批量打包下载 AI 结果（zip，混合格式）")
async def batch_download_ai_results(
    payload: AiResultBatchDownloadPayload,
    session: DbSession,
    user: CurrentUser,
) -> StreamingResponse:
    """多模板批量填报结果一键导出 zip（混合格式）。

    裁定：
    - 混合格式：``render_mode=xlsx_placeholder`` 且有 ``source_xlsx`` 的国标模板导出
      原格式 Excel（与 C8 的 xlsx 自动升级同口径），其余一律 PDF；
    - 归属校验按 C7 严格口径（``_ensure_result_session_owner``）；任一 result 不存在
      或越权 → 整体 404（界面只展示存在的结果，静默跳过会产出「看似完整实际缺页」的包）；
    - 部分渲染失败容忍（对齐 RO-04 批量报告先例）：zip 内附 ``_导出说明.txt`` 留痕；
      全部失败 → 50302；统计经 ``X-Export-Total/Succeeded/Failed`` 响应头承载。
    """
    logger.debug(
        "batch_download_start | count=%s | user=%s", len(payload.result_ids or []), user,
    )
    # 去重保序（同一结果重复提交按首次出现计），空白项剔除
    ids = list(dict.fromkeys(
        rid.strip() for rid in (payload.result_ids or []) if rid and rid.strip()
    ))
    if not ids:
        raise BadRequestError("result_ids 不能为空")
    limit = get_settings().max_templates_per_batch
    if len(ids) > limit:
        raise BatchLimitExceededError(
            f"单次打包结果数超过限制（≤{limit}）",
            data={"limit": limit, "actual": len(ids)},
        )

    # 逐个校验存在 + 归属（任一失败整体 404，不产出缺页压缩包）
    rows: list[AiResult] = []
    missing: list[str] = []
    for rid in ids:
        row = await _get_result_scoped(session, rid)
        if row is None:
            missing.append(rid)
            continue
        await _ensure_result_session_owner(session, row, user, rid)
        rows.append(row)
    if missing:
        raise NotFoundError(f"AI 结果不存在：{missing[0]}（共 {len(missing)} 个无效 ID）")

    # 逐个渲染（串行：单文件亚秒级，并行会让浏览器降级链并发拉起，收益极小）
    succeeded: list[tuple[str, str]] = []
    failed: list[dict[str, str]] = []
    for seq, row in enumerate(rows, 1):
        template_row = (
            await session.execute(
                select(Template).where(Template.template_id == row.template_id)
            )
        ).scalar_one_or_none() if row.template_id else None
        raw_name = (
            (template_row.name if template_row else None)
            or (row.content or {}).get("title")
            or row.result_id
        )
        try:
            # 混合格式判定在端点侧：占位符国标模板 → 原格式 Excel，其余 → PDF
            # （helper 内的自动升级仅在 fmt="xlsx" 时触发，批量不传 xlsx）
            schema_meta = (template_row.schema_json if template_row else None) or {}
            fmt = "xlsx_original" if (
                schema_meta.get("render_mode") == "xlsx_placeholder"
                and schema_meta.get("source_xlsx")
            ) else "pdf"
            rendered, _, effective_fmt = await _render_ai_result_export(
                session, row, template_row, fmt,
            )
            ext = "xlsx" if effective_fmt == "xlsx_original" else "pdf"
            safe_name = _sanitize_download_name(str(raw_name)) or row.result_id
            succeeded.append((f"{seq:02d}-{safe_name}.{ext}", rendered["file_path"]))
        except Exception as exc:  # noqa: BLE001 —— 部分失败容忍：单模板问题不阻断整包
            logger.error(
                "batch_download_render_failed | result_id=%s | name=%s | err=%s",
                row.result_id, raw_name, exc,
            )
            failed.append({
                "result_id": row.result_id,
                "name": str(raw_name),
                "reason": str(exc)[:200],
            })

    if not succeeded:
        raise ExportUnavailableError(
            "全部模板渲染失败，无法打包",
            data={"failed": failed},
        )

    # 内存打包（≤20 个文件，BytesIO 可控）；Python 3 zipfile 对非 ASCII 条目名自动置 UTF-8 标志位
    buffer = io.BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        for entry_name, file_path in succeeded:
            archive.write(object_storage.ensure_local(file_path), arcname=entry_name)
        if failed:
            lines = [
                "导出说明",
                f"导出时间：{datetime.now(timezone.utc).astimezone().strftime('%Y-%m-%d %H:%M:%S')}",
                f"成功 {len(succeeded)} 项，失败 {len(failed)} 项：",
                "",
            ]
            lines += [
                f"- {item['name']}（{item['result_id']}）：{item['reason']}"
                for item in failed
            ]
            archive.writestr("_导出说明.txt", "\n".join(lines))

    succeeded_count = len(succeeded)
    failed_count = len(failed)
    timestamp = datetime.now(timezone.utc).astimezone().strftime("%Y%m%d%H%M%S")
    zip_display = f"智能填报结果批量导出_{succeeded_count}份_{timestamp}.zip"
    logger.info(
        "batch_download_done | total=%s | succeeded=%s | failed=%s",
        len(rows), succeeded_count, failed_count,
    )
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="application/zip",
        headers={
            "Content-Disposition": (
                f'attachment; filename="ai-results-{succeeded_count}-{timestamp}.zip"; '
                f"filename*=UTF-8''{quote(zip_display)}"
            ),
            "X-Original-Filename": quote(zip_display),
            "X-Export-Total": str(len(rows)),
            "X-Export-Succeeded": str(succeeded_count),
            "X-Export-Failed": str(failed_count),
            "X-Trace-Id": get_trace_id() or "",
        },
    )
