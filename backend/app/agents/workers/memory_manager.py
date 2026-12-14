# -*- coding: utf-8 -*-
"""上下文记忆管理 Agent（智能体架构对齐阶段 2 · 用户上下文记忆）。

非图节点 Worker：不注册独立节点（保持既有图拓扑与行为兼容），由编排链路调用，
思考链以 ``agent=memory_manager`` 留痕：

- ``observe``：意图识别节点开头加载跨会话记忆（偏好/最近交互/任务状态），产出
  「意图规格四元组」（intent + spec + prompt + constraints）写入
  ``AgentState.intent_spec``，并把记忆摘要并入 LLM 意图识别 system prompt
  （思考链 ``memory_observe`` 留痕）；
- ``apply_default_template``：form 意图未选模板时应用用户默认模板偏好
  （思考链 ``memory_apply_template`` 留痕；把既有「无模板降级知识问答」转化为
  可用的精准填报，提高填报完整率）；
- ``record_outcome``：finalize 节点写交互摘要 + 任务状态 + 「记住…」偏好语句
  规则式捕获（思考链 ``memory_record`` 留痕；失败不阻断）。

设计红线：记忆读取/写入全部为确定性 DB 操作；任何失败降级为「无记忆上下文」
（与开关关闭同路径），不阻断填报主链路。
"""

from __future__ import annotations

from typing import Any, Optional

from app.agents.harness import HarnessContext
from app.agents.state import AgentState
from app.agents.workers.base import BaseWorker
from app.config import get_settings
from app.constants import AgentRole, GenerationType, StepPhase
from app.services import memory_context_service
from app.utils.logging import get_logger

logger = get_logger(__name__)


class MemoryManagerWorker(BaseWorker):
    """上下文记忆管理 Agent：observe 丰富意图规格与执行上下文 + finalize 记忆落库。"""

    role = AgentRole.MEMORY_MANAGER.value
    node_map: dict[str, str] = {}  # 非图节点：由 team_leader / graph finalize 编排调用

    async def observe(self, state: AgentState, ctx: HarnessContext) -> Optional[dict[str, Any]]:
        """observe 阶段：加载记忆 + 构建意图规格四元组（开关关闭 / 失败返回 None）。

        Returns:
            ``{"memory": 上下文, "digest": LLM 提示词摘要, "spec": 四元组}``；
            同时把 ``memory_context`` / ``intent_spec`` 写入 state 供后续节点消费。
        """
        settings = get_settings()
        if not settings.memory_context_enabled:
            return None
        try:
            memory = await memory_context_service.load_memory_context(
                ctx.session, user_id=ctx.user_id, user_text=state.get("user_text") or "",
            )
        except Exception as exc:  # noqa: BLE001 - 记忆加载失败不阻断主链路
            logger.warning("memory_observe_failed | session=%s | error=%s",
                           state.get("session_id"), exc)
            return None
        spec = memory_context_service.build_intent_spec(memory, user_text=state.get("user_text") or "")
        digest = memory_context_service.memory_digest(memory)
        state["memory_context"] = memory
        state["intent_spec"] = spec
        await self.record_tool_step(
            state, ctx, phase=StepPhase.INTENT_RECOGNITION.value, agent=self.role,
            tool="memory_observe", content="记忆观察（上下文加载）",
            input_data={"user_id": ctx.user_id,
                        "is_continuation": memory.get("is_continuation")},
            output_data={
                "has_preferences": bool(memory.get("preferences")),
                "interactions": len(memory.get("interactions") or []),
                "has_task_state": memory.get("task_state") is not None,
                "intent_spec": spec,
            },
        )
        return {"memory": memory, "digest": digest, "spec": spec}

    async def intent_system_prompt(self, state: AgentState, ctx: HarnessContext, base_prompt: Optional[str]) -> Optional[str]:
        """把记忆摘要并入意图识别 system prompt（仅作前缀，不改输出协议约束）。"""
        memory = state.get("memory_context") or {}
        digest = memory_context_service.memory_digest(memory)
        if not digest.strip():
            return base_prompt
        parts = [part for part in (base_prompt, digest) if part and str(part).strip()]
        return "\n\n".join(parts) if parts else base_prompt

    async def apply_default_template(
        self, state: AgentState, ctx: HarnessContext, generation_type: Optional[str] = None
    ) -> Optional[list[str]]:
        """form 意图未选模板时应用默认模板偏好（返回注入的 template_ids 或 None）。

        Args:
            generation_type: 意图识别节点已解析的生成类型（节点内局部变量尚未合并进
                state，由调用方显式传入；缺省回退读 state）。
        """
        settings = get_settings()
        if not settings.memory_context_enabled:
            return None
        if state.get("template_ids"):
            return None
        resolved_type = generation_type or (state.get("generation_type") or "")
        if resolved_type != GenerationType.FORM.value:
            return None
        memory = state.get("memory_context") or {}
        default_template_id = str(
            ((memory.get("preferences") or {}).get("default_template_id")) or ""
        ).strip()
        if not default_template_id:
            return None
        state["template_ids"] = [default_template_id]
        await self.record_tool_step(
            state, ctx, phase=StepPhase.INTENT_RECOGNITION.value, agent=self.role,
            tool="memory_apply_template", content="应用默认模板偏好",
            input_data={"user_id": ctx.user_id},
            output_data={"template_ids": [default_template_id],
                         "reason": "form 意图未显式选模板，应用用户默认模板偏好"},
        )
        logger.info("memory_default_template_applied | session=%s | template=%s",
                    state.get("session_id"), default_template_id)
        return [default_template_id]

    async def record_outcome(self, state: AgentState, ctx: HarnessContext) -> None:
        """finalize 收尾记忆写入：交互摘要 + 任务状态 + 偏好语句捕获（失败不阻断）。"""
        settings = get_settings()
        if not settings.memory_context_enabled:
            return
        user_id = state.get("user_id") or ctx.user_id
        generation_type = state.get("generation_type") or GenerationType.FORM.value
        templates = [
            tpl for tpl in (state.get("templates") or []) if isinstance(tpl, dict)
        ]
        template_names = [str(tpl.get("name") or tpl.get("template_id") or "") for tpl in templates]
        template_ids = [str(tpl.get("template_id") or "") for tpl in templates]
        filled_data = state.get("filled_data") or {}
        empty_fields = list(state.get("empty_fields") or [])
        filled_count = sum(
            len(section.get("fields") or {})
            for section in (filled_data.get("sections") or []) if isinstance(section, dict)
        )
        # 多模板批量时 template_outputs 携带逐模板产出（取首个汇总，名称列全量）
        outputs = [
            out for out in (state.get("template_outputs") or [])
            if isinstance(out, dict) and out.get("schema")
        ]
        if len(outputs) > 1:
            first = outputs[0]
            empty_fields = list(first.get("empty_fields") or [])
            filled_count = sum(
                len(section.get("fields") or {})
                for section in ((first.get("filled_data") or {}).get("sections") or [])
                if isinstance(section, dict)
            )
        result_id = state.get("result_id")

        try:
            summary = memory_context_service.build_interaction_summary(
                generation_type=generation_type,
                template_names=template_names,
                filled_count=filled_count,
                empty_count=len(empty_fields),
                confidence_score=state.get("confidence_score") or None,
            )
            await memory_context_service.record_interaction(
                ctx.session,
                user_id=user_id,
                session_id=state.get("session_id") or None,
                summary=summary,
                generation_type=generation_type,
                template_ids=[tid for tid in template_ids if tid],
                outcome="success" if result_id else "failed",
                trace_id=ctx.trace_id or None,
            )
            scope = str(state.get("task_id") or "chat")
            await memory_context_service.update_task_state(
                ctx.session,
                user_id=user_id,
                scope=scope,
                patch={
                    "last_session_id": state.get("session_id"),
                    "last_generation_type": generation_type,
                    "last_templates": [
                        {"template_id": tid, "name": name}
                        for tid, name in zip([t for t in template_ids if t], template_names)
                    ],
                    "pending_fields": empty_fields[:20],
                },
            )
            # 「记住…」偏好语句规则式捕获（确定性正则，零 LLM 开销）
            facts = memory_context_service.extract_preference_facts(state.get("user_text") or "")
            if facts:
                await memory_context_service.apply_preference_facts(ctx.session, user_id=user_id, facts=facts)
            await ctx.session.flush()
            await self.record_tool_step(
                state, ctx, phase=StepPhase.OTHER.value, agent=self.role,
                tool="memory_record", content="记忆写入",
                input_data={"user_id": user_id, "scope": scope},
                output_data={"summary": summary[:160],
                             "preference_facts": len(facts),
                             "outcome": "success" if result_id else "failed"},
            )
        except Exception as exc:  # noqa: BLE001 - 记忆写入失败不阻断结果下发
            logger.warning("memory_record_failed | session=%s | error=%s",
                           state.get("session_id"), exc)
