# -*- coding: utf-8 -*-
"""TeamLeader Agent（任务拆解 / 意图识别 / Worker 路由 / 多 Agent 降级）。"""

from __future__ import annotations

import time
from typing import Any, Optional

from app.agents.harness import HarnessContext
from app.agents.state import AgentState
from app.agents.workers.base import BaseWorker
from app.agents.workers.memory_manager import MemoryManagerWorker
from app.constants import AgentRole, GenerationType, StepPhase
from app.core.llm_client import get_llm_client
from app.services.agent_team_service import (
    TeamRuntimeConfig,
    disabled_generation_types,
    load_team_runtime_config,
    narrow_generation_type,
    worker_provider_for,
)
from app.utils.logging import get_logger, log_calls

logger = get_logger(__name__)

from app.agents.workers.form_filler import INTENT_KEYWORDS, _rule_intent  # noqa: E402  - 复用规则式意图识别（含 AI-05/06 启发式）与关键词表（仲裁判定依据）


class TeamLeaderWorker(BaseWorker):
    """TeamLeader：意图识别与 Worker 路由（AgentTeams 分层架构 §10.2）。"""

    role = AgentRole.TEAM_LEADER.value
    node_map = {"intent_recognition": "_node_intent_recognition"}

    #: 上下文记忆管理 Agent（智能体架构对齐阶段 2）：非图节点，由意图识别节点编排调用；
    #: 开关关闭 / 加载失败时其方法返回 None，链路与现状一致
    _memory = MemoryManagerWorker()

    async def _node_intent_recognition(self, state: AgentState, ctx: HarnessContext) -> dict[str, Any]:
        """意图识别（LLM 优先，规则兜底；显式 template_id 时强制 form 意图）。

        工具级留痕：``route_rule``（显式模板短路）/ ``llm_intent``（LLM 识别命中）/
        ``intent_confirm``（LLM 与规则分歧时的二次确认仲裁，默认关闭）/
        ``rule_intent``（Mock 或 LLM 失败时规则兜底），step_phase 沿用父节点阶段。
        """
        async def _run() -> dict[str, Any]:
            text = state.get("user_text") or ""
            if state.get("template_ids"):
                intent, generation_type = "form_fill", GenerationType.FORM.value
                await self.record_tool_step(
                    state, ctx, phase=StepPhase.INTENT_RECOGNITION.value, agent=self.role,
                    tool="route_rule", content="意图路由",
                    input_data={"template_ids": state.get("template_ids")},
                    output_data={"generation_type": generation_type, "routed_worker": AgentRole.FORM_FILLER.value,
                                 "reason": "显式模板 → form_fill"},
                )
                return {
                    "intent": intent,
                    "generation_type": generation_type,
                    "routed_worker": AgentRole.FORM_FILLER.value,
                }
            # 上下文记忆管理（智能体架构对齐阶段 2）：observe 阶段加载跨会话记忆
            #（偏好/最近交互/任务状态）并产出意图规格四元组（关闭/失败返回 None）
            memory_observe = await self._memory.observe(state, ctx)
            # AgentTeams 团队配置运行时消费（架构审计 A4）：读取生效团队配置的
            # workers 启用状态与 provider 路由。开关关闭 / 配置缺失 / 解析失败 →
            # None，以下路由约束与现状逐字节一致（team_config_apply 步骤也不记录）
            team_cfg = await self._load_team_config(state, ctx)
            # 意图识别/仲裁 provider：用户显式指定（X-LLM-API-KEY 通道）优先，
            # 其次团队配置 leader_provider（消费点二；无配置回退现状）
            intent_provider = state.get("llm_provider_selected") or (
                team_cfg.leader_provider if team_cfg is not None else None
            )
            # 提示词会话绑定（H7 语义落地）：解析 intent 类别提示词（锁定 load →
            # 最新 active → 内置默认），非 None 时注入 LLM 意图识别的 system prompt
            from app.services.prompt_service import resolve_prompt_content

            intent_prompt = await resolve_prompt_content(ctx.session, ctx.session_id, "intent")
            # prompt_source 三态标注（B4）：会话提示词来源与记忆摘要分开标注，
            # 仅注入记忆摘要（无会话提示词）时不冒充 "session"
            prompt_source = "session" if intent_prompt else "default"
            if memory_observe is not None:
                # 记忆摘要并入意图识别 system prompt（仅作前缀，不改输出协议约束）
                intent_prompt = await self._memory.intent_system_prompt(state, ctx, intent_prompt)
            # LLM 意图候选集收窄（消费点一）：被禁用 worker 承载的意图不进候选提示词
            # 与放行校验。仅存在禁用项时传 allowed（无禁用项/开关关闭态调用形态与
            # 现状逐字节一致，既有打桩不受影响）
            intent_kwargs: dict[str, Any] = {}
            if team_cfg is not None:
                disabled = disabled_generation_types(team_cfg)
                if disabled:
                    intent_kwargs["allowed"] = [
                        item.value for item in GenerationType if item.value not in disabled
                    ]
            llm_type = await _llm_intent(
                text, provider=intent_provider, system_prompt=intent_prompt,
                **intent_kwargs,
            )
            if llm_type is not None:
                # LLM 意图识别命中：记录 llm_intent 子步骤（input 用户文本截断 500）
                await self.record_tool_step(
                    state, ctx, phase=StepPhase.INTENT_RECOGNITION.value, agent=self.role,
                    tool="llm_intent", content="LLM 意图识别",
                    input_data={"user_text": text[:500],
                                "prompt_source": prompt_source,
                                "memory_digest": bool(memory_observe and memory_observe.get("digest"))},
                    output_data={"generation_type": llm_type},
                )
                # 意图置信升级（智能体架构对齐阶段 1 第 2 项）：LLM 与关键词规则判定
                # 分歧时不直接采信单方，插入一次 LLM 二次确认仲裁。开关关闭 / Mock 模式
                # 时直接沿用 LLM 判定（与现状一致）；仲裁失败同样沿用 LLM 判定不阻断。
                rule_result = _rule_intent(text)
                if rule_result != llm_type:
                    llm_type = await self._maybe_confirm_intent(
                        state, ctx, text, llm_type=llm_type, rule_type=rule_result,
                        provider=intent_provider,
                    )
            else:
                # Mock / LLM 不可用：规则兜底识别同样留痕（可观测「为什么走了规则」）
                rule_type = _rule_intent(text)
                await self.record_tool_step(
                    state, ctx, phase=StepPhase.INTENT_RECOGNITION.value, agent=self.role,
                    tool="rule_intent", content="规则意图识别",
                    input_data={"user_text": text[:500]},
                    output_data={"generation_type": rule_type, "reason": "LLM 未命中（Mock/失败），走规则识别"},
                )
            generation_type = llm_type or _rule_intent(text)
            # 意图路由约束收口（消费点一）：LLM 判定 / 仲裁 / 规则识别的最终意图
            # 若承载 worker 被团队配置禁用，回退既有降级语义（默认 other=知识问答），
            # WARNING 留痕 + 思考链 team_config_apply 步骤记录降级明细
            if team_cfg is not None:
                generation_type, demoted_from = narrow_generation_type(team_cfg, generation_type)
                if demoted_from is not None:
                    logger.warning(
                        "team_config_intent_demoted | session=%s | from=%s | to=%s | "
                        "disabled_workers=%s",
                        state.get("session_id"), demoted_from, generation_type,
                        sorted(team_cfg.disabled_workers),
                    )
                    await self.record_tool_step(
                        state, ctx, phase=StepPhase.INTENT_RECOGNITION.value, agent=self.role,
                        tool="team_config_apply", content="团队配置意图回退",
                        input_data={"demoted_generation_type": demoted_from,
                                    "disabled_workers": sorted(team_cfg.disabled_workers)},
                        output_data={"fallback_to": generation_type,
                                     "reason": "该意图承载 Worker 已被团队配置禁用，"
                                               "回退知识问答（既有降级语义）"},
                    )
            intent = "form_fill" if generation_type == GenerationType.FORM.value else "ai_generate"
            routed = _route_worker(generation_type)
            logger.info("intent_recognized | session=%s | intent=%s | type=%s | worker=%s",
                        state.get("session_id"), intent, generation_type, routed)
            result: dict[str, Any] = {
                "intent": intent, "generation_type": generation_type, "routed_worker": routed,
            }
            # Worker 级 provider 路由（消费点二）：团队配置为该意图承载 worker 定义了
            # provider，且用户未显式指定（X-LLM-API-KEY 优先）时，经既有
            # llm_provider_selected state 通道下发（form_filler / report_generator
            # 的 LLM 调用消费方零改动即生效）
            if team_cfg is not None and not state.get("llm_provider_selected"):
                routed_provider = worker_provider_for(team_cfg, generation_type)
                if routed_provider:
                    result["llm_provider_selected"] = routed_provider
                    logger.info(
                        "team_config_provider_routed | session=%s | worker=%s | provider=%s",
                        state.get("session_id"), routed, routed_provider,
                    )
            # 记忆应用默认模板偏好（阶段 2）：form 意图未显式选模板时，把「无模板降级
            # 知识问答」转化为可用的精准填报（思考链 memory_apply_template 留痕）
            if generation_type == GenerationType.FORM.value:
                injected = await self._memory.apply_default_template(
                    state, ctx, generation_type=generation_type,
                )
                if injected:
                    result["template_ids"] = injected
            return result
        return await self.tracked(
            state, ctx, phase=StepPhase.INTENT_RECOGNITION.value, func=_run,
            content="识别用户意图", detail=(state.get("user_text") or "")[:200],
        )

    @log_calls
    def route_worker(self, generation_type: str) -> str:
        """按生成类型路由 Worker（多 Agent 协同）。"""
        return _route_worker(generation_type)

    async def _load_team_config(
        self, state: AgentState, ctx: HarnessContext
    ) -> Optional[TeamRuntimeConfig]:
        """读取生效团队配置（架构审计 A4 消费入口）。

        开关 ``AGENT_TEAM_CONFIG_ENABLED``（默认 false）关闭时直接返回 None——
        不查库、不留痕，意图路由行为与现状逐字节一致。配置存在且有可观测增量
        （禁用清单 / provider 路由）时记录 ``team_config_apply`` 思考链工具步骤
        （禁用清单 / 路由覆盖留痕）。读取/解析失败由服务层降级为 None（WARNING
        不阻断）。
        """
        from app.config import get_settings

        if not get_settings().agent_team_config_enabled:
            return None
        try:
            cfg = await load_team_runtime_config(ctx.session)
        except Exception as exc:  # noqa: BLE001 - 配置读取失败降级现状（WARNING 不阻断）
            logger.warning("team_config_load_failed | session=%s | error=%s",
                           ctx.session_id, exc)
            return None
        if cfg is None:
            return None
        if cfg.has_effect():
            await self.record_tool_step(
                state, ctx, phase=StepPhase.INTENT_RECOGNITION.value, agent=self.role,
                tool="team_config_apply", content="团队配置生效",
                input_data={"team_id": cfg.team_id, "team_name": cfg.team_name},
                output_data={
                    "disabled_workers": sorted(cfg.disabled_workers),
                    "disabled_generation_types": sorted(disabled_generation_types(cfg)),
                    "worker_provider": dict(sorted(cfg.worker_provider.items())),
                    "leader_provider": cfg.leader_provider,
                    "intent_fallback": cfg.intent_fallback,
                },
            )
        return cfg

    async def _maybe_confirm_intent(
        self,
        state: AgentState,
        ctx: HarnessContext,
        text: str,
        *,
        llm_type: str,
        rule_type: str,
        provider: Optional[str] = None,
    ) -> str:
        """意图分歧二次确认（intent_confirm，智能体架构对齐阶段 1 第 2 项）。

        LLM 意图与关键词规则意图（INTENT_KEYWORDS 判定）分歧时，做一次带候选判定
        依据的 LLM 仲裁，避免「表单填报被误判为知识问答 → 产出空结果」类事故。

        - 总 LLM 开销上限：本轮共 2 次（原意图识别 1 + 仲裁 1），无循环；
        - 仲裁返回两候选之一 → 采纳（LLM 候选记 adopted_from=confirmed，规则候选记
          adopted_from=rule）；
        - 返回非法值 / 异常 / 超时 → 维持现状语义（LLM 优先），思考链标注
          「二次确认未决，沿用 LLM 判定」，记 failed 子步骤但不阻断主链路。

        Args:
            provider: 仲裁 LLM 调用 provider（None 时沿用用户显式指定的
                ``llm_provider_selected``，与现状一致；团队配置 leader_provider
                由调用方合并后传入）。

        Returns:
            最终意图 generation_type（两候选之一）。
        """
        from app.config import get_settings

        settings = get_settings()
        # 开关默认关闭 / Mock 模式（无远程 LLM）：不触发仲裁，沿用 LLM 判定（现状语义）
        if not settings.intent_confirm_enabled or settings.use_mock_llm:
            return llm_type
        started = time.perf_counter()
        evidence = _rule_intent_evidence(text, rule_type)
        input_data = {
            "user_text": text[:200],
            "llm_candidate": llm_type,
            "rule_candidate": rule_type,
            "rule_evidence": evidence,
        }

        def _duration_ms() -> int:
            return int((time.perf_counter() - started) * 1000)

        system_prompt = (
            "你是意图识别分歧仲裁器。同一个用户输入被 LLM 意图识别与关键词规则识别"
            "判成了不同类别，请结合两侧判定依据，仅从给定的两个候选中裁决最终意图。"
            "仅输出 JSON：{\"generation_type\": \"<两候选之一>\", "
            "\"reason\": \"<不超过50字的裁决理由>\"}"
        )
        user_prompt = (
            f"用户输入：{text[:800]}\n\n"
            f"候选一（LLM 意图识别）：{llm_type}\n"
            f"候选二（关键词规则识别）：{rule_type}\n"
            f"候选二判定依据：{evidence}\n\n"
            "只能输出两候选之一的 generation_type，不得输出其他取值。"
        )
        try:
            # LLM 长调用前释放挂起的只读事务（防公网空闲断连，与既有长调用节点同口径）
            await self.release_db_transaction(ctx)
            data = await get_llm_client().chat_json(
                [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                task="intent",
                provider=provider if provider is not None else state.get("llm_provider_selected"),
            )
            value = str(data.get("generation_type", "")).strip().lower()
            reason = str(data.get("reason", "")).strip()[:50]
            if value in (llm_type, rule_type):
                adopted_from = "confirmed" if value == llm_type else "rule"
                await self.record_tool_step(
                    state, ctx, phase=StepPhase.INTENT_RECOGNITION.value, agent=self.role,
                    tool="intent_confirm", content="意图分歧二次确认",
                    input_data=input_data,
                    output_data={"final_type": value, "adopted_from": adopted_from,
                                 "reason": reason or "仲裁采纳"},
                    duration_ms=_duration_ms(),
                )
                logger.info(
                    "intent_confirmed | session=%s | llm=%s | rule=%s | final=%s | from=%s",
                    state.get("session_id"), llm_type, rule_type, value, adopted_from,
                )
                return value
            # 非法返回值：未决 → 沿用 LLM 判定（现状语义），failed 留痕但不阻断
            await self.record_tool_step(
                state, ctx, phase=StepPhase.INTENT_RECOGNITION.value, agent=self.role,
                tool="intent_confirm", content="意图分歧二次确认",
                input_data=input_data,
                output_data={"invalid_value": value[:50], "final_type": llm_type,
                             "adopted_from": "llm", "reason": "二次确认未决，沿用 LLM 判定"},
                status="failed", duration_ms=_duration_ms(),
            )
            logger.warning(
                "intent_confirm_invalid | session=%s | value=%s | fallback=llm(%s)",
                state.get("session_id"), value[:50], llm_type,
            )
            return llm_type
        except Exception as exc:  # noqa: BLE001 - 仲裁失败不阻断主链路，沿用 LLM 判定
            logger.warning("intent_confirm_failed | session=%s | error=%s",
                           state.get("session_id"), exc)
            await self.record_tool_step(
                state, ctx, phase=StepPhase.INTENT_RECOGNITION.value, agent=self.role,
                tool="intent_confirm", content="意图分歧二次确认",
                input_data=input_data,
                output_data={"error": str(exc)[:300], "final_type": llm_type,
                             "adopted_from": "llm", "reason": "二次确认未决，沿用 LLM 判定"},
                status="failed", duration_ms=_duration_ms(),
            )
            return llm_type

    @staticmethod
    def degrade_to_single_agent(state: AgentState, reason: str) -> dict[str, Any]:
        """多 Agent 协调失败降级单 Agent（AG-10）：记录原因，后续节点走规则式路径。"""
        errors = list(state.get("worker_errors") or [])
        errors.append({"node": "team_leader", "error": reason, "degraded": True})
        logger.warning("multi_agent_degraded | session=%s | reason=%s", state.get("session_id"), reason)
        return {"agent_mode": "single", "worker_errors": errors}


def _route_worker(generation_type: str) -> str:
    if generation_type in (GenerationType.REPORT.value,):
        return AgentRole.REPORT_GENERATOR.value
    if generation_type in (
        GenerationType.DETECTION_SCHEME.value,
        GenerationType.ITEM_RECOMMEND.value,
        GenerationType.SAMPLING_METHOD.value,
        GenerationType.RESULT_EVALUATION.value,
    ):
        return AgentRole.FORM_FILLER.value  # 方案/推荐/匹配/评价由填报 Worker 的生成节点承载
    return AgentRole.FORM_FILLER.value


async def _llm_intent(
    text: str,
    provider: Optional[str] = None,
    system_prompt: Optional[str] = None,
    allowed: Optional[list[str]] = None,
) -> Optional[str]:
    """LLM 意图识别（失败返回 None，走规则兜底）。

    Args:
        system_prompt: 会话生效的 intent 类别提示词（H7 提示词会话绑定；None 用内置
            默认）。自定义内容作为前缀注入，内置输出格式约束固定拼接在末尾，
            防止自定义提示词意外破坏「仅输出 JSON」协议。
        allowed: 意图候选集收窄（AgentTeams 团队配置消费点一，架构审计 A4）——
            被禁用 worker 承载的意图不进候选提示词与放行校验；None 时与现状完全
            一致（全候选）。
    """
    from app.config import get_settings

    if get_settings().use_mock_llm:
        return None
    if allowed:
        builtin = (
            "你是意图识别器。仅输出 JSON：{\"generation_type\": \""
            + "|".join(allowed)
            + "\"}（只能输出给定候选之一）"
        )
        allowed_values = list(allowed)
    else:
        builtin = (
            "你是意图识别器。仅输出 JSON：{\"generation_type\": \"form|report|detection_scheme|"
            "item_recommend|sampling_method|result_evaluation|other\"}"
        )
        allowed_values = [item.value for item in GenerationType]
    prompt = f"{str(system_prompt).strip()}\n\n{builtin}" if system_prompt and str(system_prompt).strip() else builtin
    try:
        client = get_llm_client()
        data = await client.chat_json(
            [
                {"role": "system", "content": prompt},
                {"role": "user", "content": text[:800]},
            ],
            task="intent",
            provider=provider,
        )
        value = str(data.get("generation_type", "")).strip().lower()
        return value if value in allowed_values else None
    except Exception as exc:  # noqa: BLE001 - 意图识别失败不影响主链路
        logger.warning("intent_llm_failed | error=%s", exc)
        return None


def _rule_intent_evidence(text: str, rule_type: str) -> str:
    """生成规则意图候选的判定依据（供仲裁提示词与 intent_confirm 思考链留痕）。

    与 ``_rule_intent`` 的判定逻辑对齐：优先展示命中的关键词（最多 5 个）；
    未命中关键词时说明命中的启发式；两者皆无则为默认表单填报兜底。
    """
    keywords = [k for k in INTENT_KEYWORDS.get(rule_type, ()) if k in text]
    if keywords:
        return f"命中关键词：{'、'.join(keywords[:5])}"
    if rule_type == GenerationType.STANDARD_COMPARE.value:
        return "命中启发式：限值/对比 + 标准体系名（GBZ/NIOSH/OSHA/ACGIH 等）"
    if rule_type == GenerationType.DATA_ANALYSIS.value:
        return "命中启发式：异常/离群/超限 + 数据类词"
    return "未命中关键词，默认按表单填报处理"
