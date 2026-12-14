# -*- coding: utf-8 -*-
"""语义坐标系 Agent（智能体架构对齐阶段 2 · 业务语义仓库运行时消费）。

非图节点 Worker：不注册独立节点（保持既有图拓扑与行为兼容），由
``form_filler`` 在 ``field_mapping`` / ``data_filling`` / ``field_refine`` 节点内
编排调用，思考链以 ``agent=semantic_coordinator`` 留痕：

- ``load_runtime``：加载 confirmed 语义坐标（字段规则别名 / 表单场景用途 / 领域术语）；
- ``resolve``：逐模板执行语义解析——
  * 资料键值经 ``match_terms`` 额外精确匹配白名单命中 → **直接填写**
    （structured 路径，置信 1.0，即「语义置信度 ≥0.95 直接填写」的确定性实现：
    只有精确/归一化命中计 1.0，不引入模糊向量匹配，减少概率性）；
  * 规则未命中字段（语义置信度低于 ``SEMANTIC_MATCH_DIRECT_THRESHOLD``，默认 0.95）
    → ``build_semantic_prompt_block`` 用「填写规则 + 场景用途 + 术语解析」扩充提示词，
    **发送大模型填报**（思考链 ``semantic_prompt`` 留痕）；
- ``extra_terms_for``：供 data_filling / field_refine 复用的白名单读取（state 透传）。

任何失败降级为「无语义坐标」（与开关关闭同路径），不阻断填报主链路。
"""

from __future__ import annotations

from typing import Any, Optional

from app.agents.harness import HarnessContext
from app.agents.state import AgentState
from app.agents.workers.base import BaseWorker
from app.config import get_settings
from app.constants import AgentRole, StepPhase
from app.core.template_engine import key_values_to_structured
from app.services import semantic_coordinate_service
from app.utils.logging import get_logger

logger = get_logger(__name__)


class SemanticCoordinatorWorker(BaseWorker):
    """语义坐标系 Agent：语义精确匹配直接填写 + 低置信字段提示词扩充后 LLM 填报。"""

    role = AgentRole.SEMANTIC_COORDINATOR.value
    node_map: dict[str, str] = {}  # 非图节点：由 form_filler 节点内编排调用

    async def load_runtime(self, state: AgentState, ctx: HarnessContext) -> Optional[dict[str, Any]]:
        """加载运行时语义坐标（开关关闭 / 无模板 / 加载失败返回 None）。

        一次加载当前请求全部模板的 confirmed 语义坐标，多模板共享同一次查询。
        """
        settings = get_settings()
        if not settings.semantic_coordinate_enabled:
            return None
        template_ids = [
            str(tid) for tid in (state.get("template_ids") or [])
            if tid
        ] or [
            str(tpl.get("template_id") or "")
            for tpl in (state.get("templates") or [])
            if isinstance(tpl, dict) and tpl.get("template_id")
        ]
        if not template_ids:
            return None
        try:
            return await semantic_coordinate_service.load_runtime_semantics(ctx.session, template_ids)
        except Exception as exc:  # noqa: BLE001 - 语义坐标加载失败不阻断填报主链路
            logger.warning("semantic_runtime_load_failed | session=%s | error=%s",
                           state.get("session_id"), exc)
            return None

    def extra_terms_for(self, state: AgentState, template_id: Optional[str]) -> dict[str, list[str]]:
        """读取指定模板的额外精确匹配别名（data_filling / field_refine 复用；零 DB 开销）。"""
        runtime = state.get("semantic_runtime") or {}
        return dict((runtime.get("extra_terms") or {}).get(str(template_id or "")) or {})

    async def resolve(
        self,
        state: AgentState,
        ctx: HarnessContext,
        *,
        template_id: Optional[str],
        items: list[Any],
    ) -> dict[str, Any]:
        """单模板语义解析（field_mapping 节点内调用；含思考链留痕）。

        Returns:
            ``{"prompt_block": str, "direct_hits": {field_key: value}, "hit_rule_ids": [...]}``。
            ``prompt_block`` 非空时由调用方注入 LLM 抽取上下文（低于阈值字段转 LLM 填报）。
        """
        runtime = state.get("semantic_runtime") or {}
        tid = str(template_id or "")
        extra_terms = dict((runtime.get("extra_terms") or {}).get(tid) or {})
        key_values = list(state.get("material_key_values") or [])
        key_values += list(state.get("material_table_key_candidates") or [])

        # 精确匹配直接填写：builtin 白名单 vs +语义坐标系别名 的差集（归因到语义坐标命中）
        schema = state.get("template_schema") if not tid else None
        if not schema:
            schema = next(
                (tpl.get("schema_json") or {} for tpl in (state.get("templates") or [])
                 if isinstance(tpl, dict) and str(tpl.get("template_id") or "") == tid),
                state.get("template_schema") or {},
            )
        base_structured = key_values_to_structured(schema, key_values) if key_values else {}
        extended = (
            key_values_to_structured(schema, key_values, extra_terms=extra_terms or None)
            if (key_values and extra_terms) else dict(base_structured)
        )
        direct_hits = {
            key: value
            for key, value in extended.items()
            if base_structured.get(key) in (None, "") and value not in (None, "")
        }
        rule_id_map = dict((runtime.get("rule_ids") or {}).get(tid) or {})
        hit_rule_ids = [rule_id_map[key] for key in direct_hits if key in rule_id_map]

        # 工具级留痕：语义匹配（输入配置规模 → 直接填写命中 / 转交 LLM 待抽规模）
        mapped = sum(1 for item in items if getattr(item, "value", None) not in (None, ""))
        pending = [
            {"key": str(getattr(item, "key", "")), "label": str(getattr(item, "label", ""))}
            for item in items if getattr(item, "value", None) in (None, "")
        ]
        await self.record_tool_step(
            state, ctx, phase=StepPhase.FIELD_MAPPING.value, agent=self.role,
            tool="semantic_match", content="语义坐标系匹配",
            input_data={
                "template": tid or "当前模板",
                "field_rules": len((runtime.get("rules") or {}).get(tid) or []),
                "terms": len(runtime.get("terms") or []),
                "extra_aliases": sum(len(v) for v in extra_terms.values()),
            },
            output_data={
                "direct_hits": len(direct_hits),
                "direct_keys": sorted(direct_hits)[:20],
                "llm_pending": len(pending),
                "threshold": get_settings().semantic_match_direct_threshold,
            },
        )

        # 提示词扩充：低于阈值（规则未命中）字段 → 填写规则/场景用途/术语解析注入
        prompt_block = ""
        settings = get_settings()
        if pending and settings.semantic_prompt_enrichment_enabled:
            try:
                prompt_block = semantic_coordinate_service.build_semantic_prompt_block(
                    runtime,
                    template_id=tid or None,
                    pending_fields=pending,
                    user_text=state.get("user_text") or "",
                    material_texts=state.get("material_texts") or [],
                )
            except Exception as exc:  # noqa: BLE001 - 提示词扩充失败不阻断
                logger.warning("semantic_prompt_block_failed | template=%s | error=%s", tid, exc)
        if prompt_block:
            await self.record_tool_step(
                state, ctx, phase=StepPhase.FIELD_MAPPING.value, agent=self.role,
                tool="semantic_prompt", content="语义提示词扩充",
                input_data={"pending_fields": len(pending)},
                output_data={"chars": len(prompt_block),
                             "rule_hits_recorded": len(hit_rule_ids)},
            )
        # 命中计数回写由调用方在 gather 收敛后统一执行（本方法可能运行于
        # asyncio.gather 并发段，禁止在此触碰共享 AsyncSession——G1 修复），
        # 返回 ``hit_rule_ids`` 供 ``record_hits`` 使用。

        return {"prompt_block": prompt_block, "direct_hits": direct_hits,
                "hit_rule_ids": hit_rule_ids}

    @staticmethod
    async def record_hits(ctx: HarnessContext, hit_rule_ids: list[str]) -> None:
        """直接填写命中计数回写（可观测语义坐标命中热度；gather 收敛后单次调用）。

        best-effort：失败只告警，不阻断填报主链路。
        """
        if not hit_rule_ids:
            return
        try:
            await semantic_coordinate_service.record_rule_hits(ctx.session, hit_rule_ids)
        except Exception:  # noqa: BLE001
            logger.debug("semantic_rule_hits_skip", exc_info=True)
