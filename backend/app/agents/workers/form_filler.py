# -*- coding: utf-8 -*-
"""表单填报 Worker（AG-02/AG-05/AG-06 + AI-01~04 意图路由的生成执行）。

承担节点：``template_parsing`` / ``file_parsing`` / ``field_mapping`` /
``data_filling`` / ``form_generation`` / ``field_refine``（校验后定向补抽，
验证驱动闭环重抽，QL-04 起默认开启并扩展触发源：必填缺失 / 类型非法 +
QL-01 unverified 重抽候选 + QL-02 修复后仍违规字段；``field_refine_enabled``
可关闭，关闭时图路径与既有行为一致）。
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Awaitable, Callable, Optional

from app.agents.harness import HarnessContext
from app.agents.state import AgentState
from app.agents.workers.base import BaseWorker, emit_message
from app.agents.workers.semantic_coordinator import SemanticCoordinatorWorker
from app.config import get_settings
from app.constants import GenerationType, StepPhase
from app.core.errors import ConflictError, LLMUnavailableError, NotFoundError
from app.core.template_engine import TemplateEngine, key_values_to_structured
from app.services.llm_extract_service import (
    extract_missing_fields,
    llm_mapping_detail,
    schema_repair_reverted_keys,
    still_pending_fields,
)
from app.services.material_service import load_material_fragments, load_material_texts
from app.utils.logging import get_logger

logger = get_logger(__name__)

_ENGINE = TemplateEngine()

# 意图关键词（MockLLM / 降级模式下由规则识别；配置 LLM 后由 LLM 判定为主、规则兜底）
INTENT_KEYWORDS: dict[str, list[str]] = {
    GenerationType.STANDARD_COMPARE.value: (
        "多标准对比", "限值对比", "对比限值", "对比标准", "限值比较", "对比一下限值",
        "和 osha 对比", "与 osha 对比", "按 acgih", "acgih 和 osha", "各国限值",
    ),
    GenerationType.DATA_ANALYSIS.value: (
        "异常数据分析", "分析这批", "数据分析", "数据异常", "分析采样数据", "检测数据有没有异常",
        "超限分析", "离群",
    ),
    GenerationType.DETECTION_SCHEME.value: ("检测方案", "方案编制", "编制方案"),
    GenerationType.ITEM_RECOMMEND.value: ("推荐检测项目", "检测项目推荐", "应测项目", "推荐项目"),
    GenerationType.SAMPLING_METHOD.value: ("采样方法", "采样方式", "怎么采样", "采样标准"),
    GenerationType.RESULT_EVALUATION.value: ("结果评价", "结果判定", "是否超标", "符合性评价", "评价结论"),
    GenerationType.REPORT.value: ("生成报告", "编写报告", "检测报告", "出报告"),
    GenerationType.FORM.value: ("填表", "填写", "填报", "生成表单", "表单"),
    # 知识问答类（标准/方法咨询）：放在最后，避免遮蔽更具体的 AI-01~04 关键词
    GenerationType.OTHER.value: (
        "检测方法", "检测标准", "执行标准", "评价标准", "检测依据", "什么标准",
        "哪个标准", "如何检测", "怎么检测", "用什么方法",
    ),
}


class FormFillerWorker(BaseWorker):
    """表单填报 Worker：模板匹配 → 资料解析 → 字段映射 → 数据填充 → 生成。"""

    role = "form_filler"
    node_map = {
        "template_parsing": "_node_template_parsing",
        "file_parsing": "_node_file_parsing",
        "field_mapping": "_node_field_mapping",
        "data_filling": "_node_data_filling",
        "form_generation": "_node_form_generation",
        "field_refine": "_node_field_refine",
    }

    #: 语义坐标系 Agent（智能体架构对齐阶段 2）：非图节点，由本 Worker 各节点编排调用；
    #: 开关关闭 / 加载失败时其方法返回空值，链路与现状一致
    _semantic = SemanticCoordinatorWorker()

    # ---------------------------------------------------------------- 节点
    async def _node_template_parsing(self, state: AgentState, ctx: HarnessContext) -> dict[str, Any]:
        """解析模板 Schema（AG-05：字段/列头/章节结构加载）。

        工具级留痕：``load_templates`` 子步骤记录模板 ID 输入与加载产物（含失败留痕）。
        """
        async def _run() -> dict[str, Any]:
            template_ids = list(state.get("template_ids") or [])
            if template_ids:
                templates = await self.tracked_tool(
                    state, ctx, phase=StepPhase.TEMPLATE_MATCHING.value,
                    agent=self.role, tool="load_templates", content="加载模板",
                    input_data={"template_ids": template_ids},
                    func=lambda: self.harness.load_templates(ctx, template_ids),
                    output_mapper=lambda rows: [
                        {"template_id": row.template_id, "name": row.name} for row in rows
                    ],
                )
            else:
                templates = await self.harness.load_templates(ctx, template_ids)
            generation_type = state.get("generation_type") or GenerationType.FORM.value
            if not templates:
                if generation_type != GenerationType.FORM.value:
                    # AI-01~04 等非表单意图：无模板属正常场景，直接放行，
                    # 由 form_generation 节点基于资料/知识库生成内容（不得产出空结果，DEFECT-010）
                    logger.info("template_parsing_skipped | generation_type=%s", generation_type)
                    return {"templates": [], "template_schema": {}, "template_id": None,
                            "compliance_status": "parsing"}
                # 表单意图但未指定模板：降级为标准知识问答（OTHER），不得静默产出空回复
                logger.warning("form_without_template_degrade_qa | user_text=%s",
                               (state.get("user_text") or "")[:100])
                return {"templates": [], "template_schema": {}, "template_id": None,
                        "generation_type": GenerationType.OTHER.value,
                        "compliance_status": "parsing"}
            primary = templates[0]
            return {
                "templates": [
                    {"template_id": row.template_id, "name": row.name,
                     "standard_type": row.standard_type, "category": row.category,
                     "schema_json": row.schema_json}
                    for row in templates
                ],
                "template_schema": primary.schema_json,
                "template_id": primary.template_id,
                "compliance_status": "parsing",
            }
        return await self.tracked(
            state, ctx, phase=StepPhase.TEMPLATE_MATCHING.value,
            content=f"解析模板（{len(state.get('template_ids') or [])} 个）",
            func=_run,
        )

    async def _node_file_parsing(self, state: AgentState, ctx: HarnessContext) -> dict[str, Any]:
        """资料解析（DP-01~04 产物读取；未解析的资料即时解析，保证可填报）。

        智能填报优化：同时读取 split_results 结构化片段（key_value / table），
        供字段映射走 structured 规则路径与 LLM 表格分批抽取。
        """
        material_ids = state.get("uploaded_files") or []
        async def _run() -> dict[str, Any]:
            if not material_ids:
                return {"material_texts": [], "material_key_values": [], "material_tables": [],
                        "material_table_key_candidates": []}
            materials = await self.harness.load_materials(ctx, material_ids)
            texts, missing = await load_material_texts(ctx.session, material_ids)
            for material in materials:
                if material.material_id in missing:
                    from app.services.material_service import parse_material

                    # 传 material_id（签名要求），并容忍并发抢占冲突（S8：40901 时不阻断主链路）
                    try:
                        parsed = await parse_material(ctx.session, material.material_id)
                    except ConflictError:
                        logger.warning("file_parsing_claim_conflict | material_id=%s", material.material_id)
                        continue
                    if parsed.parsed_content:
                        texts.append(parsed.parsed_content)
                    # G1：向量嵌入在 commit 后执行——先释放（提交）当前读事务再调度，
                    # 后台任务以独立会话读取已提交 splits（失败仅 WARNING 不阻断填报）
                    try:
                        from app.services.material_service import schedule_vector_embed

                        await self.release_db_transaction(ctx)
                        schedule_vector_embed(material.material_id)
                    except Exception as exc:  # noqa: BLE001 - 事务释放失败不阻断解析主链路
                        logger.warning(
                            "file_parsing_vector_embed_schedule_failed | material_id=%s | error=%s",
                            material.material_id, exc,
                        )
            fragments = await load_material_fragments(ctx.session, material_ids)
            return {
                "material_texts": texts,
                "material_key_values": fragments["key_values"],
                "material_tables": fragments["tables"],
                "material_table_key_candidates": fragments.get("table_key_candidates") or [],
                "parsed_content": {
                    "materials": material_ids, "available": len(texts), "missing": missing,
                    "key_values": len(fragments["key_values"]), "tables": len(fragments["tables"]),
                    "table_key_candidates": len(fragments.get("table_key_candidates") or []),
                },
            }
        result = await self.tracked(
            state, ctx, phase=StepPhase.KNOWLEDGE_RETRIEVAL.value,
            content=f"解析资料（{len(material_ids)} 个）", func=_run, emit=bool(material_ids),
        )
        # 无资料时该节点静默跳过（不产生思考步骤噪音）
        return result

    async def _node_field_mapping(self, state: AgentState, ctx: HarnessContext) -> dict[str, Any]:
        """字段映射（NLP 匹配用户输入 → 模板字段；规则未命中字段由 LLM 结构化补抽）。

        多模板批量（AG-02）：``template_ids`` 传多个模板时逐模板独立映射，
        产出 ``template_outputs`` 列表，由后续节点按模板独立填充与落库。
        """
        async def _run() -> dict[str, Any]:
            # LLM 补抽可达数分钟：先结束挂起的读事务，防公网空闲断连致 invalid transaction
            await self.release_db_transaction(ctx)
            # 表单关联图谱规则：同会话上游表单已填字段跨表复用（存 state 供 _build_source 读取）
            try:
                related = await self._collect_related_form_fields(state, ctx)
                if related:
                    merged_related = dict(state.get("related_form_values") or {})
                    merged_related.update(related)
                    state["related_form_values"] = merged_related
            except Exception:  # noqa: BLE001 - 关联复用失败不影响主链路
                logger.warning("related_form_values_failed", exc_info=True)
            # 提示词会话绑定（H7 语义落地）：解析 form_fill 类别提示词（锁定 load →
            # 最新 active → 内置默认），存 state 供 LLM 补抽透传（单模板/多模板同源）
            fill_prompt, prompt_source = await self._resolve_fill_prompt(state, ctx)
            state["locked_prompt_fill"] = fill_prompt
            state["locked_prompt_fill_source"] = prompt_source
            # 语义坐标系（智能体架构对齐阶段 2）：一次加载本请求全部模板的 confirmed
            # 语义坐标（字段规则别名/表单场景用途/领域术语）；关闭或失败时为 None（现状路径）
            semantic_runtime = await self._semantic.load_runtime(state, ctx)
            if semantic_runtime is not None:
                state["semantic_runtime"] = semantic_runtime
            templates = [tpl for tpl in (state.get("templates") or []) if isinstance(tpl, dict)]
            # 历史填报记录复用（三级填报顺序第 2 级）：规则匹配之后、LLM 抽取之前。
            # 查询段在多模板 gather 之前统一执行（并发段内不触碰共享 AsyncSession——G1）；
            # 命中以模板 name 为键暂存，映射时按「预填层」并入（优先级：规则 > 历史 > LLM）。
            # 开关关闭 / 非表单意图时整段跳过——不查询、不留痕、不播报、skip_keys 不变。
            history_hits: dict[str, Any] = {}
            history_enterprise_hit = False
            history_queried = False
            if (
                get_settings().history_reuse_enabled
                and templates
                and (state.get("generation_type") or GenerationType.FORM.value)
                == GenerationType.FORM.value
            ):
                history_hits, history_enterprise_hit, history_queried = (
                    await self._load_history_hits(state, ctx, templates)
                )
            if self._is_multi_template(state, templates):
                return await self._map_fields_multi(
                    state, templates, ctx, history_hits=history_hits,
                    history_enterprise_hit=history_enterprise_hit,
                    history_queried=history_queried,
                )
            schema = state.get("template_schema") or {}
            source = self._build_source(
                state, extra_terms=self._semantic.extra_terms_for(state, state.get("template_id")),
            )
            texts = state.get("material_texts") or []
            items = _ENGINE.map_fields(schema, source, texts)
            mapped = sum(1 for item in items if item.value not in (None, ""))
            # 工具级留痕：规则映射子步骤（输入源规模 → 命中统计；含提示词来源标记）
            await self.record_tool_step(
                state, ctx, phase=StepPhase.FIELD_MAPPING.value, agent=self.role,
                tool="rule_map_fields", content="规则字段映射",
                input_data={"template": self._template_label(schema, state.get("template_id")),
                            "source_keys": len(source), "texts": len(texts),
                            "prompt_source": prompt_source},
                output_data={"mapped": mapped, "total": len(items)},
            )
            # 语义解析：match_terms 精确命中直接填写（置信 1.0）+ 低于阈值字段提示词扩充
            semantic_prompt_block = ""
            # 历史填报复用应用（单模板）：规则已命中的字段不被覆盖（_apply_history_to_items
            # 只填空值字段）；历史命中字段随即带值进入 _llm_extract 的 skip_keys
            primary_name = str((templates[0] or {}).get("name") or "") if templates else ""
            primary_hit = history_hits.get(primary_name)
            reused_keys: list[str] = []
            if primary_hit is not None:
                reused_keys = self._apply_history_to_items(items, schema, primary_hit)
                state["history_reuse"] = {
                    "history_result_id": primary_hit.history_result_id,
                    "history_filled_at": primary_hit.filled_at,
                    "template_name": primary_hit.template_name,
                    "reused": len(reused_keys),
                    "reused_keys": reused_keys,
                    # data_filling 消费：历史值并入 overrides（用户覆盖 > 规则 > 历史 > LLM）
                    "values": {key: primary_hit.values[key] for key in reused_keys},
                }
            if history_queried:
                # 开启态恒留痕（含未命中：output.reused_total=0，企业值命中与否入 input）
                await self._report_history_reuse(
                    state, ctx,
                    applications=[{
                        "template": primary_name, "hit": primary_hit, "reused": reused_keys,
                    }],
                    enterprise_hit=history_enterprise_hit,
                )
            if semantic_runtime is not None:
                resolved = await self._semantic.resolve(
                    state, ctx, template_id=state.get("template_id"), items=items,
                )
                semantic_prompt_block = str(resolved.get("prompt_block") or "")
                # 单模板路径：命中计数即时回写（多模板路径由 _map_fields_multi 收敛后统一回写）
                await self._semantic.record_hits(ctx, list(resolved.get("hit_rule_ids") or []))
            (llm_values, llm_tables, llm_evidence, llm_quotes, llm_pending,
             llm_candidates, llm_repair_keys, llm_field_confidence) = await self._llm_extract(
                state, schema, items,
                step_reporter=self._make_step_reporter(
                    state, ctx, content="LLM 补抽",
                    extra_input={"prompt_source": prompt_source},
                ),
                # 语义置信度低于阈值的字段：填写规则/场景用途/术语解析扩充后发送大模型填报
                semantic_context=semantic_prompt_block or None,
            )
            return {
                "field_mapping": [
                    {"key": item.key, "label": item.label, "value": item.value,
                     "confidence": item.confidence, "source": item.source, "evidence": item.evidence}
                    for item in items
                ],
                "mapping_summary": {"total": len(items), "mapped": mapped},
                "llm_values": llm_values,
                "llm_tables": llm_tables,
                # 字段级证据引文（QL-01）：状态/原文供 data_filling 回写映射明细（空 dict=现状）
                "llm_evidence": llm_evidence,
                "llm_quotes": llm_quotes,
                # 字段级置信度分档（QL-05）：data_filling 经 llm_mapping_detail 落明细
                "llm_field_confidence": llm_field_confidence,
                # 待补清单（QL-03）：空值原因分类，data_filling 按最终填充值过滤（空 list=现状）
                "llm_pending_fields": llm_pending,
                # 验证驱动闭环重抽（QL-04）扩展触发源：unverified 重抽候选 + 修复后仍违规字段
                "llm_reextract_candidates": llm_candidates,
                "llm_schema_repair_keys": llm_repair_keys,
                "semantic_prompt_block": semantic_prompt_block,
            }
        result = await self.tracked(state, ctx, phase=StepPhase.FIELD_MAPPING.value, func=_run,
                                    content="字段映射")
        if result.get("template_outputs") is not None:
            outputs = result.get("template_outputs") or []
            self._rewrite_last_step(state, f"批量映射 {len(outputs)} 个模板字段")
            return result
        summary = result.get("mapping_summary") or {}
        if result.get("field_mapping") is not None:
            mapped = int(summary.get("mapped") or 0)
            suffix = ""
            if not mapped:
                # 零命中自检：资料含结构化片段却 0 命中时显式留痕（防「静默全空」再次漏检）
                tables_n = len(state.get("material_tables") or [])
                candidates_n = len(state.get("material_table_key_candidates") or [])
                if tables_n or candidates_n:
                    logger.warning(
                        "field_mapping_zero_hit_with_structured_material | tables=%d | "
                        "table_key_candidates=%d | key_values=%d",
                        tables_n, candidates_n, len(state.get("material_key_values") or []),
                    )
                    suffix = "（资料含结构化片段但 0 命中，已注入 LLM 抽取上下文兜底）"
            # 覆写思考步骤摘要，便于折叠态展示（如「映射 8/12 字段」）
            self._rewrite_last_step(
                state,
                f"映射 {summary.get('mapped', 0)}/{summary.get('total', 0)} 字段" + suffix,
            )
        return result

    # ---------------------------------------------------------------- 多模板批量
    @staticmethod
    def _is_multi_template(state: AgentState, templates: list[dict[str, Any]]) -> bool:
        """多模板批量判定：表单意图 + 模板数 > 1（单模板/非表单意图走既有单模板链路）。"""
        generation_type = state.get("generation_type") or GenerationType.FORM.value
        return len(templates) > 1 and generation_type == GenerationType.FORM.value

    async def _map_fields_multi(
        self,
        state: AgentState,
        templates: list[dict[str, Any]],
        ctx: HarnessContext,
        *,
        history_hits: Optional[dict[str, Any]] = None,
        history_enterprise_hit: bool = False,
        history_queried: bool = False,
    ) -> dict[str, Any]:
        """逐模板独立字段映射（各自规则映射 + LLM 补抽），产出 ``template_outputs``。

        模板间相互独立，LLM 补抽并行执行（``_llm_extract`` 内部已兜底异常，
        gather 结果保持与 ``templates`` 同序）；逐模板记录 rule_map_fields 工具子步骤，
        LLM 补抽 reporter 以模板名区分。

        ``history_hits``：历史填报复用命中（field_mapping 入口在 gather 之前统一查询；
        并发段内仅做内存应用，不触碰共享 AsyncSession——G1）。
        """
        texts = state.get("material_texts") or []
        prompt_source = str(state.get("locked_prompt_fill_source") or "default")
        hits_by_name = history_hits or {}

        async def _map_one(tpl: dict[str, Any]) -> dict[str, Any]:
            schema = tpl.get("schema_json") or {}
            source = self._build_source(
                state, schema,
                extra_terms=self._semantic.extra_terms_for(state, tpl.get("template_id")),
            )
            label = str(tpl.get("name") or tpl.get("template_id") or "")
            items = _ENGINE.map_fields(schema, source, texts)
            # 历史填报复用应用（多模板，并发段内纯内存操作）：只填空值标量字段，
            # 规则已命中字段不被覆盖；历史命中字段随即进入 LLM 补抽 skip_keys
            history_meta: Optional[dict[str, Any]] = None
            hit = hits_by_name.get(str(tpl.get("name") or ""))
            if hit is not None:
                reused_keys = self._apply_history_to_items(items, schema, hit)
                history_meta = {
                    "history_result_id": hit.history_result_id,
                    "history_filled_at": hit.filled_at,
                    "template_name": hit.template_name,
                    "reused": len(reused_keys),
                    "reused_keys": reused_keys,
                    # _fill_multi 消费：历史值并入 overrides（用户覆盖 > 规则 > 历史 > LLM）
                    "values": {key: hit.values[key] for key in reused_keys},
                }
            mapped = sum(1 for item in items if item.value not in (None, ""))
            await self.record_tool_step(
                state, ctx, phase=StepPhase.FIELD_MAPPING.value, agent=self.role,
                tool="rule_map_fields", content=f"规则字段映射（{label}）",
                input_data={"template": label, "source_keys": len(source), "texts": len(texts),
                            "prompt_source": prompt_source},
                output_data={"mapped": mapped, "total": len(items)},
            )
            # 语义坐标系逐模板解析（思考链 semantic_match/semantic_prompt 以模板区分）；
            # 并发段内只取结果，命中计数由 gather 收敛后统一回写（G1）
            semantic_prompt_block = ""
            semantic_hit_rule_ids: list[str] = []
            if state.get("semantic_runtime"):
                resolved = await self._semantic.resolve(
                    state, ctx, template_id=tpl.get("template_id"), items=items,
                )
                semantic_prompt_block = str(resolved.get("prompt_block") or "")
                semantic_hit_rule_ids = list(resolved.get("hit_rule_ids") or [])
            (llm_values, llm_tables, llm_evidence, llm_quotes, llm_pending,
             llm_candidates, llm_repair_keys, llm_field_confidence) = await self._llm_extract(
                state, schema, items,
                step_reporter=self._make_step_reporter(
                    state, ctx, content=f"LLM 补抽（{label}）",
                    extra_input={"prompt_source": prompt_source},
                ),
                semantic_context=semantic_prompt_block or None,
            )
            result_out = {
                "template_id": tpl.get("template_id"),
                "name": tpl.get("name"),
                "schema": schema,
                "field_mapping": [
                    {"key": item.key, "label": item.label, "value": item.value,
                     "confidence": item.confidence, "source": item.source, "evidence": item.evidence}
                    for item in items
                ],
                "mapping_summary": {"total": len(items), "mapped": mapped},
                "llm_values": llm_values,
                "llm_tables": llm_tables,
                # 字段级证据引文（QL-01）：逐模板独立携带（空 dict=开关关闭/无证据现状）
                "llm_evidence": llm_evidence,
                "llm_quotes": llm_quotes,
                # 字段级置信度分档（QL-05）：逐模板独立携带，fill_multi 落明细
                "llm_field_confidence": llm_field_confidence,
                # 会话锁定提示词（G2/QL-04 遗留）：随 output 透传，field_refine 补抽同源注入
                "locked_prompt_fill": state.get("locked_prompt_fill"),
                # 待补清单（QL-03）：逐模板独立携带（空 list=开关关闭现状）
                "llm_pending_fields": llm_pending,
                # QL-04 扩展触发源：逐模板独立携带（空 list=无候选/无违规现状）
                "llm_reextract_candidates": llm_candidates,
                "llm_schema_repair_keys": llm_repair_keys,
                "semantic_prompt": semantic_prompt_block,
                "semantic_hit_rule_ids": semantic_hit_rule_ids,
            }
            # 历史复用留痕随 output 透传（data_filling 的 fill_sources 消费）；
            # 无命中不加键（开关关闭/未命中时 output 结构与现状一致）
            if history_meta is not None:
                result_out["history_reuse"] = history_meta
            return result_out

        outputs = await asyncio.gather(*[_map_one(tpl) for tpl in templates])
        outputs = list(outputs)
        # 历史填报复用播报与工具级留痕（gather 收敛后统一执行，含共享 state 写入——G1；
        # 开启态恒留痕，含未命中）
        if history_queried:
            applications = []
            for out in outputs:
                name = str(out.get("name") or "")
                meta = out.get("history_reuse") or {}
                applications.append({
                    "template": name,
                    "hit": hits_by_name.get(name),
                    "reused": list(meta.get("reused_keys") or []),
                })
            await self._report_history_reuse(
                state, ctx, applications, enterprise_hit=history_enterprise_hit,
            )
        # G1：命中计数回写在 gather 收敛后统一执行（_map_one 并发段内不触碰共享 AsyncSession）
        hit_rule_ids = [
            rule_id
            for out in outputs
            for rule_id in (out.get("semantic_hit_rule_ids") or [])
        ]
        await self._semantic.record_hits(ctx, hit_rule_ids)
        logger.info("field_mapping_multi | templates=%d", len(outputs))
        return {"template_outputs": outputs}

    async def _node_data_filling(self, state: AgentState, ctx: HarnessContext) -> dict[str, Any]:
        """数据填充（按 Schema 顺序，空字段保留占位，表格行数动态）。

        多模板批量：``template_outputs`` 存在多个模板时逐模板独立填充。
        """
        async def _run() -> dict[str, Any]:
            outputs = [out for out in (state.get("template_outputs") or []) if isinstance(out, dict)]
            if self._multi_outputs(state, outputs):
                return await self._fill_multi(state, outputs, ctx)
            schema = state.get("template_schema") or {}
            source = self._build_source(
                state, extra_terms=self._semantic.extra_terms_for(state, state.get("template_id")),
            )
            overrides = dict(state.get("overrides") or {})
            # 历史复用值并入 overrides（setdefault：用户覆盖 > 规则 > 历史 > LLM 优先级）
            history_meta = state.get("history_reuse") or {}
            history_values = dict(history_meta.get("values") or {})
            for key, value in history_values.items():
                overrides.setdefault(key, value)
            # LLM 补抽值并入 overrides（setdefault：用户显式覆盖优先）
            for key, value in (state.get("llm_values") or {}).items():
                overrides.setdefault(key, value)
            for key, rows in (state.get("llm_tables") or {}).items():
                overrides.setdefault(key, rows)
            fill = _ENGINE.fill(schema, source, state.get("material_texts") or [], overrides)
            details = fill.mapping_details
            llm_values = state.get("llm_values") or {}
            llm_evidence = state.get("llm_evidence") or {}
            llm_quotes = state.get("llm_quotes") or {}
            llm_field_confidence = state.get("llm_field_confidence") or {}
            if llm_values:
                # 就地回写 LLM 命中的映射条目，保持 per-field evidence 链完整（不产生重复键）；
                # 证据状态/原文（QL-01）开关关闭时为空 dict → None 入参 → 现状明细
                for entry in details:
                    if entry.get("key") in llm_values:
                        entry.update(llm_mapping_detail(
                            entry["key"], entry.get("label") or entry["key"], llm_values[entry["key"]],
                            evidence_state=llm_evidence.get(entry["key"]),
                            quote=llm_quotes.get(entry["key"]),
                            # 字段级分档分数（QL-05）：None（关闭态/无分档）回退既有常量
                            field_confidence=llm_field_confidence.get(entry["key"]),
                        ))
            if history_values:
                # 历史复用字段回写映射明细（fill 重建的明细不含历史来源语义）：
                # source=history / 置信度=配置值 / evidence 留痕历史 result_id 与时间
                history_conf = float(get_settings().history_reuse_field_confidence)
                history_evidence = (
                    f"history:{history_meta.get('history_result_id')}"
                    f"@{history_meta.get('history_filled_at')}"
                )
                for entry in details:
                    if entry.get("key") in history_values:
                        entry.update({
                            "value": history_values[entry["key"]],
                            "confidence": history_conf,
                            "source": "history",
                            "evidence": history_evidence,
                        })
            # 工具级留痕：Schema 填充子步骤（overrides/LLM 值规模 → 章节/空字段/表格行摘要）
            await self.record_tool_step(
                state, ctx, phase=StepPhase.DATA_FILLING.value, agent=self.role,
                tool="schema_fill", content="模板 Schema 填充",
                input_data={"overrides": len(overrides),
                            "llm_values": len(state.get("llm_values") or {}),
                            "llm_tables": len(state.get("llm_tables") or {})},
                output_data={"sections": len(fill.filled_data.get("sections") or []),
                             "empty_fields": len(fill.missing_fields),
                             "table_rows": self._table_rows_summary(fill.filled_data)},
            )
            # 待补清单（QL-03）：按最终填充值过滤（field_refine/规则/覆盖补上的字段移出）
            pending = still_pending_fields(state.get("llm_pending_fields"), fill.filled_data)
            result: dict[str, Any] = {
                "filled_data": fill.filled_data,
                "empty_fields": fill.missing_fields,
                "field_mapping": details,
                "pending_fields": pending,
            }
            # 填报来源统计（历史填报复用批次）：开关关闭时不产出（链路逐字节一致）
            if get_settings().history_reuse_enabled:
                result["fill_sources"] = build_fill_sources(
                    details, fill.missing_fields, state.get("history_reuse"))
            return result
        result = await self.tracked(state, ctx, phase=StepPhase.DATA_FILLING.value, func=_run,
                                    content="按模板 Schema 填充")
        if result.get("template_outputs") is not None:
            outputs = result.get("template_outputs") or []
            self._rewrite_last_step(state, f"批量填充 {len(outputs)} 个模板")
            return result
        self._rewrite_last_step(
            state, f"填充 {len(result.get('filled_data', {}).get('sections', []))} 个章节，"
                   f"{len(result.get('empty_fields') or [])} 个空字段待补充"
        )
        return result

    @staticmethod
    def _multi_outputs(state: AgentState, outputs: list[dict[str, Any]]) -> bool:
        """多模板产出判定（表单意图 + template_outputs 数量 > 1）。"""
        generation_type = state.get("generation_type") or GenerationType.FORM.value
        return len(outputs) > 1 and generation_type == GenerationType.FORM.value

    async def _fill_multi(
        self, state: AgentState, outputs: list[dict[str, Any]], ctx: HarnessContext
    ) -> dict[str, Any]:
        """逐模板独立填充：各自按 Schema 填充并回写 LLM 映射明细，空字段保留占位。

        逐模板记录 schema_fill 工具子步骤（模板名区分）。
        """
        texts = state.get("material_texts") or []
        for out in outputs:
            schema = out.get("schema") or {}
            source = self._build_source(
                state, schema,
                extra_terms=self._semantic.extra_terms_for(state, out.get("template_id")),
            )
            label = str(out.get("name") or out.get("template_id") or "")
            overrides = dict(state.get("overrides") or {})
            # 历史复用值并入 overrides（setdefault：用户覆盖 > 规则 > 历史 > LLM 优先级）
            history_meta = out.get("history_reuse") or {}
            history_values = dict(history_meta.get("values") or {})
            for key, value in history_values.items():
                overrides.setdefault(key, value)
            for key, value in (out.get("llm_values") or {}).items():
                overrides.setdefault(key, value)
            for key, rows in (out.get("llm_tables") or {}).items():
                overrides.setdefault(key, rows)
            fill = _ENGINE.fill(schema, source, texts, overrides)
            details = fill.mapping_details
            llm_values = out.get("llm_values") or {}
            llm_evidence = out.get("llm_evidence") or {}
            llm_quotes = out.get("llm_quotes") or {}
            llm_field_confidence = out.get("llm_field_confidence") or {}
            if llm_values:
                # 证据状态/原文（QL-01）开关关闭时为空 dict → None 入参 → 现状明细
                for entry in details:
                    if entry.get("key") in llm_values:
                        entry.update(llm_mapping_detail(
                            entry["key"], entry.get("label") or entry["key"], llm_values[entry["key"]],
                            evidence_state=llm_evidence.get(entry["key"]),
                            quote=llm_quotes.get(entry["key"]),
                            # 字段级分档分数（QL-05）：None（关闭态/无分档）回退既有常量
                            field_confidence=llm_field_confidence.get(entry["key"]),
                        ))
            if history_values:
                # 历史复用字段回写映射明细（同单模板路径口径）
                history_conf = float(get_settings().history_reuse_field_confidence)
                history_evidence = (
                    f"history:{history_meta.get('history_result_id')}"
                    f"@{history_meta.get('history_filled_at')}"
                )
                for entry in details:
                    if entry.get("key") in history_values:
                        entry.update({
                            "value": history_values[entry["key"]],
                            "confidence": history_conf,
                            "source": "history",
                            "evidence": history_evidence,
                        })
            out["filled_data"] = fill.filled_data
            out["empty_fields"] = fill.missing_fields
            out["field_mapping"] = details
            # 待补清单（QL-03）：逐模板按最终填充值过滤（置信度 pending_fields 块来源）
            out["pending_fields"] = still_pending_fields(
                out.get("llm_pending_fields"), fill.filled_data)
            # 填报来源统计（历史填报复用批次）：逐模板独立统计；开关关闭时不产出
            if get_settings().history_reuse_enabled:
                out["fill_sources"] = build_fill_sources(
                    details, fill.missing_fields, out.get("history_reuse"))
            await self.record_tool_step(
                state, ctx, phase=StepPhase.DATA_FILLING.value, agent=self.role,
                tool="schema_fill", content=f"模板 Schema 填充（{label}）",
                input_data={"overrides": len(overrides),
                            "llm_values": len(out.get("llm_values") or {}),
                            "llm_tables": len(out.get("llm_tables") or {})},
                output_data={"sections": len(fill.filled_data.get("sections") or []),
                             "empty_fields": len(fill.missing_fields),
                             "table_rows": self._table_rows_summary(fill.filled_data)},
            )
        logger.info("data_filling_multi | templates=%d", len(outputs))
        return {"template_outputs": outputs}

    @staticmethod
    def _table_rows_summary(filled_data: dict[str, Any]) -> dict[str, int]:
        """填充结果的表格行数摘要（``{section_key: 行数}``，用于工具步骤留痕）。"""
        return {
            str(section.get("key")): len((section.get("table") or {}).get("rows") or [])
            for section in (filled_data or {}).get("sections") or []
            if isinstance(section, dict) and section.get("table")
        }

    async def _node_field_refine(self, state: AgentState, ctx: HarnessContext) -> dict[str, Any]:
        """校验后定向补抽（验证驱动闭环重抽，QL-04 扩展触发源）。

        触发条件由图条件边（``graph._after_validation``）判定：校验结构一致通过、
        但 ``collect_refine_targets`` 存在目标、且轮次未达 ``field_refine_max_rounds``。
        目标来源（QL-04 起合并四类，保序去重、仅限标量字段）：

        1. 必填缺失（``missing_required_fields``）；
        2. 类型非法（``validation.errors`` cast 失败字段）；
        3. QL-01 unverified 重抽候选（``llm_reextract_candidates``：证据校验疑编造、
           值已填但可信度低——定向重抽换更可靠取值）；
        4. QL-02 修复后仍违规（``llm_schema_repair_keys``：值因类型违规被丢弃、
           修复调用未纠正）。

        节点职责：

        1. 确定补抽目标（四类合并）；
        2. 无目标 / 无资料上下文 → 不调用 LLM，直接放行；
        3. 调用 ``extract_missing_fields`` 定向抽取（skip_keys 反转只抽目标字段，
           并剥离表格 section 避免重复抽表格行）；补抽值走完整 QL-01 证据校验链，
           证据状态/引文/分档分数随值并入 ``llm_evidence``/``llm_quotes``/
           ``llm_field_confidence``（QL-05 分档经 data_filling 的
           ``llm_mapping_detail`` 生效）；会话锁定提示词同源注入（G2）；
        4. 抽到值并入 ``llm_values``（多模板逐 output），由 data_filling 重走填充——
           overrides.setdefault 语义天然不覆盖用户显式覆盖值，**不直接改 filled_data**；
        5. 轮次计数 ``refine_attempts`` += 1，并**记账推进**两个触发源清单：
           补到的字段移出候选/修复清单；补后仍 unverified 的字段保留重抽资格
           （轮次硬上限兜底，不会死循环）；
        6. 思考链留痕：节点级 tracked（phase=VALIDATION）+ 工具级 field_refine 子步骤
          （LLM 失败记 failed 子步骤，异常吞掉只 WARNING，不阻断）。

        Returns:
            抽到 ≥1 个值 → ``__next__="data_filling"``（重填充 → 重新校验闭环）；
            其余（无目标 / 无上下文 / 0 命中 / LLM 失败）→ ``__next__="form_generation"``
            直接放行（G4 置信度封顶照旧兜底）。
        """
        settings = get_settings()
        fill_loop = bool(settings.fill_loop_enabled)
        attempt = int(state.get("refine_attempts") or 0) + 1
        max_rounds = max(
            int(settings.fill_loop_max_rounds if fill_loop else settings.field_refine_max_rounds), 1)

        async def _run() -> dict[str, Any]:
            outputs = [out for out in (state.get("template_outputs") or []) if isinstance(out, dict)]
            is_multi = len(outputs) > 1 and (state.get("generation_type") or "form") == "form"

            def _plan_one(schema: dict[str, Any], out: Optional[dict[str, Any]]) -> tuple[list[str], list[str]]:
                """单模板补抽计划：标量目标（既有四类 + FILL_LOOP 低置信）与稀疏表格 section。"""
                scalar = collect_refine_targets(
                    schema,
                    (out or state).get("validation") if out else state.get("validation"),
                    (out or state).get("llm_reextract_candidates") if out else state.get("llm_reextract_candidates"),
                    (out or state).get("llm_schema_repair_keys") if out else state.get("llm_schema_repair_keys"),
                )
                if not fill_loop:
                    return scalar, []
                low_conf = collect_low_confidence_targets(
                    schema,
                    (out or state).get("llm_field_confidence") if out else state.get("llm_field_confidence"),
                    float(settings.fill_loop_low_confidence),
                )
                scalar = list(dict.fromkeys([*scalar, *low_conf]))
                table_sections = collect_sparse_table_sections(
                    schema,
                    (out or state).get("llm_tables") if out else state.get("llm_tables"),
                    state.get("material_tables") or [],
                )
                return scalar, table_sections

            if is_multi:
                plan = [(_out, *_plan_one(_out.get("schema") or {}, _out)) for _out in outputs]
            else:
                plan = [(None, *_plan_one(state.get("template_schema") or {}, None))]
            target_keys = [key for _, targets, _tables in plan for key in targets]
            table_keys_all = [key for _, _targets, tables in plan for key in tables]
            targets_total = len(target_keys) + len(table_keys_all)
            tool_input = {
                "targets": targets_total, "target_keys": target_keys,
                "table_sections": table_keys_all, "attempt": attempt,
                "fill_loop": fill_loop,
            }

            # FILL_LOOP 每轮待补清单播报（用户决策 2026-10-09）：缺填/低置信/稀疏表格
            # 逐项列出（中文标签 + 类别），引导用户针对性补充资料后继续收敛。
            if fill_loop and (target_keys or table_keys_all):
                labels_by_out = [
                    _field_label_map((out or state).get("schema") if out else (state.get("template_schema") or {}))
                    for out, _t, _tb in plan
                ]
                lines: list[str] = [f"【第 {attempt}/{max_rounds} 轮补抽】本轮针对以下字段定向补抽："]
                for index, (out, targets, tables) in enumerate(plan):
                    labels = labels_by_out[index] if index < len(labels_by_out) else {}
                    tpl_name = ""
                    if out:
                        tpl_name = str(out.get("template_name") or out.get("template_id") or "")
                    elif is_multi:
                        tpl_name = f"模板{index + 1}"
                    prefix = f"· {tpl_name}：" if tpl_name else ""
                    missing_labels = [labels.get(key, key) for key in targets]
                    if missing_labels:
                        lines.append(f"{prefix}缺填/低置信字段：{'、'.join(missing_labels)}")
                    if tables:
                        table_names = [labels.get(f"{key}.", key) or key for key in tables]
                        lines.append(f"{prefix}待恢复表格：{'、'.join(tables)}（资料中疑似存在对应记录）")
                lines.append("以上字段如资料中确有信息，请补充上传对应资料，系统将在后续轮次自动补填。")
                try:
                    await emit_message(state, "\n".join(lines))
                except Exception:  # noqa: BLE001 - 播报失败不阻断补抽
                    logger.warning("fill_loop_emit_failed | attempt=%s", attempt)

            # 无目标：直接放行（正常不会发生——条件边已判存在目标；防御性兜底）
            if not targets_total:
                await self.record_tool_step(
                    state, ctx, phase=StepPhase.VALIDATION.value, agent=self.role,
                    tool="field_refine", content=f"定向补抽（第 {attempt}/{max_rounds} 轮）",
                    input_data=tool_input, output_data={"refined": 0, "refined_keys": []},
                )
                return {"refine_attempts": attempt, "__next__": "form_generation"}

            # 无资料上下文：LLM 无从取证（禁止编造）→ 不调用 LLM 直接放行
            if not self._has_material_context(state):
                logger.info("field_refine_skipped_no_context | targets=%d", targets_total)
                await self.record_tool_step(
                    state, ctx, phase=StepPhase.VALIDATION.value, agent=self.role,
                    tool="field_refine", content=f"定向补抽（第 {attempt}/{max_rounds} 轮）",
                    input_data=tool_input,
                    output_data={"refined": 0, "refined_keys": [], "reason": "无资料上下文，不调用 LLM"},
                )
                return {"refine_attempts": attempt, "__next__": "form_generation"}

            # 定向 LLM 抽取可达分钟级：先释放挂起读事务（同 field_mapping 的既有模式）
            await self.release_db_transaction(ctx)
            refined_total: dict[str, Any] = {}
            refined_states: dict[str, str] = {}
            refined_quotes: dict[str, str] = {}
            refined_conf: dict[str, float] = {}
            refined_tables: dict[str, Any] = {}
            try:
                if is_multi:
                    for index, (out, targets, table_sections) in enumerate(plan):
                        if not targets and not table_sections:
                            continue
                        if targets:
                            values, states, quotes, conf, tables_out = await self._refine_extract(
                                state, ctx, out.get("schema") or {}, targets,
                                semantic_context=str(out.get("semantic_prompt") or "") or None,
                                # G2：补抽与首轮抽取共用会话锁定提示词（per-output 落库值）
                                system_prompt=str(out.get("locked_prompt_fill") or "") or None,
                            )
                            if values:
                                # 就地并入该模板的 llm_values（data_filling 重跑时经
                                # overrides.setdefault 生效，不覆盖用户显式覆盖值）；
                                # 补抽值走完整 QL-01 校验链，证据状态/引文/分档分数随值并入
                                out["llm_values"] = {**(out.get("llm_values") or {}), **values}
                                if states:
                                    out["llm_evidence"] = {**(out.get("llm_evidence") or {}), **states}
                                if quotes:
                                    out["llm_quotes"] = {**(out.get("llm_quotes") or {}), **quotes}
                                if conf:
                                    out["llm_field_confidence"] = {
                                        **(out.get("llm_field_confidence") or {}), **conf}
                                refined_total.update(values)
                                refined_states.update(states)
                                refined_quotes.update(quotes)
                                refined_conf.update(conf)
                                # 记账推进触发源清单（补到的移出；补后仍 unverified 的保留资格）
                                candidates, repair_keys = _advance_refine_tracking(
                                    list(out.get("llm_reextract_candidates") or []),
                                    list(out.get("llm_schema_repair_keys") or []),
                                    values, states,
                                )
                                out["llm_reextract_candidates"] = candidates
                                out["llm_schema_repair_keys"] = repair_keys
                            if tables_out:
                                out["llm_tables"] = {**(out.get("llm_tables") or {}), **tables_out}
                                refined_tables.update(tables_out)
                        if table_sections:
                            # FILL_LOOP 表格恢复：跳过全部标量字段，仅重抽目标表格 section
                            _t_values, _t_states, _t_quotes, _t_conf, t_tables = await self._refine_extract(
                                state, ctx, out.get("schema") or {}, [],
                                semantic_context=str(out.get("semantic_prompt") or "") or None,
                                system_prompt=str(out.get("locked_prompt_fill") or "") or None,
                                table_section_keys=set(table_sections),
                            )
                            if t_tables:
                                out["llm_tables"] = {**(out.get("llm_tables") or {}), **t_tables}
                                refined_tables.update(t_tables)
                else:
                    targets0, tables0 = plan[0][1], plan[0][2]
                    if targets0:
                        values, states, quotes, conf, tables_out = await self._refine_extract(
                            state, ctx, state.get("template_schema") or {}, targets0,
                            semantic_context=str(state.get("semantic_prompt_block") or "") or None,
                            # G2：补抽与首轮抽取共用会话锁定提示词（单模板 state 直读）
                            system_prompt=state.get("locked_prompt_fill") or None,
                        )
                        refined_total.update(values)
                        refined_states.update(states)
                        refined_quotes.update(quotes)
                        refined_conf.update(conf)
                        if tables_out:
                            refined_tables.update(tables_out)
                    if tables0:
                        _t_values, _t_states, _t_quotes, _t_conf, t_tables = await self._refine_extract(
                            state, ctx, state.get("template_schema") or {}, [],
                            semantic_context=str(state.get("semantic_prompt_block") or "") or None,
                            system_prompt=state.get("locked_prompt_fill") or None,
                            table_section_keys=set(tables0),
                        )
                        if t_tables:
                            refined_tables.update(t_tables)
            except Exception as exc:  # noqa: BLE001 - LLM 失败不阻断主流程，直接放行
                logger.warning(
                    "field_refine_llm_failed | attempt=%d | targets=%d | error=%s",
                    attempt, targets_total, exc,
                )
                await self.record_tool_step(
                    state, ctx, phase=StepPhase.VALIDATION.value, agent=self.role,
                    tool="field_refine", content=f"定向补抽（第 {attempt}/{max_rounds} 轮）",
                    input_data=tool_input, output_data={"error": str(exc)[:300]}, status="failed",
                )
                return {"refine_attempts": attempt, "__next__": "form_generation"}

            # 工具级留痕：定向补抽结果（目标数 → 命中数与命中 key 清单）
            await self.record_tool_step(
                state, ctx, phase=StepPhase.VALIDATION.value, agent=self.role,
                tool="field_refine", content=f"定向补抽（第 {attempt}/{max_rounds} 轮）",
                input_data=tool_input,
                output_data={
                    "refined": len(refined_total), "refined_keys": sorted(refined_total),
                    "tables_recovered": sorted(refined_tables),
                },
            )
            if not refined_total and not refined_tables:
                # 0 命中：直接放行，省一轮无意义填充+校验（G4 封顶照旧兜底）；
                # FILL_LOOP：收敛前最后一次播报剩余缺口（引导用户补充资料）
                if fill_loop:
                    try:
                        remain_lines = ["【补抽收敛】本轮无新增命中，剩余待补字段见结果中的待补清单；"
                                        "如资料中确有相关信息，请补充上传资料后重新填报。"]
                        await emit_message(state, "\n".join(remain_lines))
                    except Exception:  # noqa: BLE001 - 播报失败不阻断
                        logger.warning("fill_loop_emit_failed_final | attempt=%s", attempt)
                return {"refine_attempts": attempt, "__next__": "form_generation"}

            logger.info(
                "field_refine_hit | attempt=%d | targets=%d | refined=%d | keys=%s | tables=%s",
                attempt, targets_total, len(refined_total), sorted(refined_total), sorted(refined_tables),
            )
            if is_multi:
                return {
                    "refine_attempts": attempt, "template_outputs": outputs,
                    "__next__": "data_filling",
                }
            # 单模板：合并值/证据链并在 partial state 中记账推进触发源清单
            candidates, repair_keys = _advance_refine_tracking(
                list(state.get("llm_reextract_candidates") or []),
                list(state.get("llm_schema_repair_keys") or []),
                refined_total, refined_states,
            )
            return {
                "refine_attempts": attempt,
                "llm_values": {**(state.get("llm_values") or {}), **refined_total},
                "llm_evidence": {**(state.get("llm_evidence") or {}), **refined_states},
                "llm_quotes": {**(state.get("llm_quotes") or {}), **refined_quotes},
                # 补抽分档分数随值并入（QL-05；新值覆盖旧档，data_filling 重算时生效）
                "llm_field_confidence": {
                    **(state.get("llm_field_confidence") or {}), **refined_conf},
                "llm_reextract_candidates": candidates,
                "llm_schema_repair_keys": repair_keys,
                # FILL_LOOP 表格恢复：重抽行并入（同 section 整表替换语义）
                **({"llm_tables": {**(state.get("llm_tables") or {}), **refined_tables}}
                   if refined_tables else {}),
                "__next__": "data_filling",
            }

        return await self.tracked(
            state, ctx, phase=StepPhase.VALIDATION.value, func=_run,
            content=f"校验后定向补抽（第 {attempt}/{max_rounds} 轮）",
        )

    @staticmethod
    def _has_material_context(state: AgentState) -> bool:
        """是否存在可供补抽取证的资料上下文（全空且无关联表单值时 LLM 无从取值）。

        ``user_text``（用户文字描述）同样具备取证价值——首轮 field_mapping 的 LLM
        抽取本就以它为输入源，补抽守卫不应比首轮更严（2026-10-09 修正：纯文字描述
        会话此前被误拦，8 目标直接跳过）。
        """
        return bool(
            state.get("user_text")
            or state.get("material_texts")
            or state.get("material_key_values")
            or state.get("material_tables")
            or state.get("material_table_key_candidates")
            or state.get("related_form_values")
        )

    async def _refine_extract(
        self,
        state: AgentState,
        ctx: HarnessContext,
        schema: dict[str, Any],
        targets: list[str],
        semantic_context: Optional[str] = None,
        system_prompt: Optional[str] = None,
        table_section_keys: Optional[set[str]] = None,
    ) -> tuple[dict[str, Any], dict[str, str], dict[str, str], dict[str, float], dict[str, Any]]:
        """定向抽取目标标量字段（skip_keys 反转 + 剥离表格 section）。

        构造剥离表格的 Schema 副本（保留全部标量字段），以
        ``skip_keys = 全部标量字段 key − 目标 key`` 反转实现只抽目标字段；表格 section
        剥离后服务端表格清单恒为空 → 不会触发表格行分批抽取（目标仅限标量字段）；
        资料表格片段仍作为「资料表格片段」上下文注入标量抽取（标量字段值常藏在
        资料表格，如 C.1 基本信息表）。系统提示词自带「找不到输出 null 禁止编造」约束。
        补抽值走完整 QL-01 证据校验链（QL-04：证据状态随值并入，分档分数经
        data_filling 的 ``llm_mapping_detail`` 生效，替代旧版「补抽值一律 0.85」口径）。

        Args:
            state: Agent 全局状态（提供资料上下文与 provider）。
            ctx: Harness 上下文（思考链留痕）。
            schema: 模板完整 Schema。
            targets: 待补抽的标量字段 key 清单。
            semantic_context: 语义坐标系扩充块（单模板取 state 透传块，多模板取该
                模板 output 的块；None 行为不变）。
            system_prompt: 会话锁定提示词（G2/QL-04 遗留补齐：与 field_mapping 的
                LLM 补抽同源注入——单模板传 ``state.locked_prompt_fill``，多模板传
                per-output 落库值；None 用服务内置默认，行为与补齐前一致）。

        Returns:
            ``(values, evidence_states, evidence_quotes, field_confidence)``：抽到的
            ``{字段key: 值}``（仅含目标字段，cast 失败/null 值已被服务端丢弃）、字段级
            证据状态/原文摘录（QL-01；开关关闭时为空 dict）与字段级分档分数（QL-05；
            开关关闭时为空 dict）。
        """
        target_set = {str(key) for key in targets}
        scalar_keys = scalar_field_keys(schema)
        table_keys = {str(key) for key in (table_section_keys or set())}
        # 表格 section 处理：默认全部剥离（不触发表格行抽取，FILL_LOOP 之前的红线）；
        # FILL_LOOP 表格恢复目标（table_section_keys 非空）→ 对应 section 原样保留
        #（连同 table 列定义），由 extract_missing_fields 触发该表行级重抽。
        refine_sections = []
        for section in (schema.get("sections") or []):
            section_key = str(section.get("key") or "")
            if section.get("table"):
                if section_key in table_keys:
                    refine_sections.append(dict(section))
                continue
            if section.get("fields"):
                refine_sections.append(
                    {key: section.get(key) for key in ("key", "title", "order", "fields")})
        refine_schema = {**schema, "sections": refine_sections}
        extraction = await extract_missing_fields(
            schema=refine_schema,
            skip_keys=scalar_keys - target_set,
            user_text=state.get("user_text") or "",
            material_texts=state.get("material_texts") or [],
            key_values=state.get("material_key_values") or [],
            table_fragments=state.get("material_tables") or [],
            provider=state.get("llm_provider_selected"),
            step_reporter=self._make_step_reporter(
                state, ctx, content="定向补抽 LLM 调用", phase=StepPhase.VALIDATION.value,
            ),
            semantic_context=semantic_context,
            # H7 提示词会话绑定（G2）：补抽与首轮抽取共用会话生效提示词
            system_prompt=system_prompt or None,
        )
        return (extraction.get("values") or {},
                extraction.get("evidence_states") or {},
                extraction.get("evidence_quotes") or {},
                extraction.get("field_confidence") or {},
                extraction.get("tables") or {})

    async def _node_form_generation(self, state: AgentState, ctx: HarnessContext) -> dict[str, Any]:
        """生成阶段：表单类产出 Markdown 预览 + 非表单类产出结构化结果（AI-01~04、AI-05/06）。

        多模板批量：逐模板渲染预览并拼接为一条正文；``template_outputs`` 保持
        各模板独立产出，由 finalize 节点各自落库为 ``ai_results``。
        """
        async def _run() -> dict[str, Any]:
            generation_type = state.get("generation_type") or GenerationType.FORM.value
            # S1 报告管线透传（开关开启 + report 意图）：正文由 report_generation 节点
            # 唯一产出（条件边 _after_form_generation 在 with_report_node=True 时已把
            # report 路由到报告生成 Worker），本节点不再走分析式 JSON 生成（省一次
            # LLM 调用）、不先行下发 message 帧。开关关闭时 report 意图保持现状走
            # _generate_analysis，行为逐字节不变。
            if (
                generation_type == GenerationType.REPORT.value
                and get_settings().report_pipeline_enabled
            ):
                logger.info(
                    "form_generation_passthrough_report | session=%s | reason=report_pipeline_enabled",
                    state.get("session_id"),
                )
                # 思考过程可观测：透传分支留痕（工具级子步骤）
                await self.record_tool_step(
                    state, ctx, phase=StepPhase.GENERATION.value, agent=self.role,
                    tool="render_preview", content="报告意图透传至报告生成节点",
                    input_data={"generation_type": generation_type},
                    output_data={"passthrough": True, "reason": "report_pipeline_enabled"},
                )
                return {"generation_type": generation_type, "assistant_message": "",
                        "generated_payload": {}}
            # AI-05/06 与 AI-01~04 分支含 LLM 调用：先释放挂起读事务（同 field_mapping）
            await self.release_db_transaction(ctx)
            outputs = [out for out in (state.get("template_outputs") or []) if isinstance(out, dict)]
            if generation_type == GenerationType.FORM.value and self._multi_outputs(state, outputs):
                parts: list[str] = []
                for index, out in enumerate(outputs, start=1):
                    label = str(out.get("name") or out.get("template_id") or "")
                    # 编号行已带表名：预览内不再重复文档标题/同名章节标题（表名只出现一次）
                    preview = self._render_preview_data(
                        out.get("filled_data") or {}, out.get("empty_fields") or [],
                        include_title=False,
                        schema=out.get("schema") or {},
                    )
                    parts.append(f"**{index}. {label}**\n\n{preview}")
                    # 工具级留痕：逐模板预览渲染（输出字符数/章节数）
                    await self.record_tool_step(
                        state, ctx, phase=StepPhase.GENERATION.value, agent=self.role,
                        tool="render_preview", content=f"渲染表单预览（{label}）",
                        input_data={"template": label},
                        output_data={"chars": len(preview),
                                     "sections": len((out.get("filled_data") or {}).get("sections") or [])},
                    )
                message = f"已完成 {len(outputs)} 个模板的批量填报：\n\n" + "\n\n---\n\n".join(parts)
                await emit_message(state, message)
                first = outputs[0]
                logger.info("form_generation_multi | templates=%d", len(outputs))
                return {
                    "assistant_message": message,
                    "generated_payload": {"filled_data": first.get("filled_data") or {}},
                    "filled_data": first.get("filled_data") or {},
                    "empty_fields": first.get("empty_fields") or [],
                    "generation_type": generation_type,
                }
            if generation_type == GenerationType.FORM.value:
                message = self._render_form_preview(state)
                payload = {"filled_data": state.get("filled_data") or {}}
                # 工具级留痕：单模板预览渲染
                await self.record_tool_step(
                    state, ctx, phase=StepPhase.GENERATION.value, agent=self.role,
                    tool="render_preview", content="渲染表单预览",
                    input_data={"template": self._template_label(
                        state.get("template_schema") or {}, state.get("template_id"),
                    )},
                    output_data={"chars": len(message),
                                 "sections": len((state.get("filled_data") or {}).get("sections") or [])},
                )
            elif generation_type in _ANALYSIS_GENERATION_TYPES:
                # AI-05 / AI-06：置信度由分析模块计算，payload 保持纯业务载荷（不混入置信度键）
                built = await _build_analysis(state, ctx, generation_type)
                state["analysis_confidence"] = {
                    "score": built.get("confidence_score"),
                    "details": built.get("confidence_details"),
                }
                payload = dict(built.get("payload") or {})
                message = str(built.get("message") or "")
            else:
                payload = await self._generate_analysis(state, ctx, generation_type)
                message = payload.pop("message", "")
            # 正文统一以 message 帧增量下发（契约 §2.1：message 帧与思考开关无关，DEFECT-006）
            await emit_message(state, message)
            return {"assistant_message": message, "generated_payload": payload,
                    "generation_type": generation_type}
        return await self.tracked(state, ctx, phase=StepPhase.GENERATION.value, func=_run,
                                  content="生成结果")

    # ---------------------------------------------------------------- 工具
    async def _collect_related_form_fields(self, state: AgentState, ctx: HarnessContext) -> dict[str, Any]:
        """跨表数据复用（GBZ 331 表单关联图谱规则）：同会话内上游表单已填字段。

        例：填报 D.1 采样计划时，用人单位/任务编号等可从已填报的 C.1 结果带入；
        关联关系来自 form_graph_service（图谱常量，Neo4j 不可达时内存图等价查询）。
        """
        from sqlalchemy import select

        from app.models import AiResult, Template
        from app.services import form_graph_service, semantic_coordinate_service

        schemas = [tpl.get("schema_json") or {} for tpl in (state.get("templates") or [])]
        form_nos = {
            str((schema or {}).get("template_no") or "").upper().replace("GBZ331", "").lstrip("-")
            for schema in schemas
        }
        upstream: set[str] = set()
        # 语义坐标系自定义关系合并受主开关控制（关闭时与现状一致，零额外查询——G2）
        semantic_enabled = get_settings().semantic_coordinate_enabled
        for form_no in form_nos:
            if not semantic_enabled:
                upstream.update(form_graph_service.upstream_form_nos(form_no))
                continue
            # 内置 GBZ 331 常量 + 语义坐标系 confirmed 自定义关系合并（失败回退内置常量）
            try:
                upstream.update(await semantic_coordinate_service.upstream_form_nos_with_custom(
                    ctx.session, form_no,
                ))
            except Exception:  # noqa: BLE001 - 自定义关系查询失败不影响既有内置图谱
                upstream.update(form_graph_service.upstream_form_nos(form_no))
        if not upstream:
            return {}

        # 上游 form_no → 模板 id（schema_json.template_no 形如 GBZ331-C1）
        # MT-B2（R1）：跨表复用候选模板接租户语义过滤——只认平台内置共享模板
        # （tenant_id NULL，GBZ 331 种子）+ 本租户自定义模板（include_shared=True），
        # 他租户模板的已填结果不得进入本租户填报上下文。
        from app.core.tenant import apply_tenant_filter

        wanted_nos = {f"GBZ331-{no.replace('.', '')}" for no in upstream}
        template_rows = (
            await ctx.session.execute(
                apply_tenant_filter(select(Template), Template, include_shared=True)
            )
        ).scalars().all()
        upstream_template_ids = set()
        for row in template_rows:
            schema = row.schema_json
            if isinstance(schema, str):
                try:
                    schema = json.loads(schema)
                except ValueError:
                    continue
            if str((schema or {}).get("template_no") or "") in wanted_nos:
                upstream_template_ids.add(row.template_id)
        if not upstream_template_ids:
            return {}

        rows = (await ctx.session.execute(
            select(AiResult).where(
                AiResult.session_id == state.get("session_id"),
                AiResult.template_id.in_(upstream_template_ids),
                AiResult.generation_type == "form",
            ).order_by(AiResult.created_at.desc()).limit(20)
        )).scalars().all()

        values: dict[str, Any] = {}
        for row in rows:
            sections = (row.content or {}).get("sections") or []
            for section in sections:
                if not isinstance(section, dict):
                    continue
                for key, value in (section.get("fields") or {}).items():
                    if key not in values and value not in (None, ""):
                        values[key] = value
        if values:
            logger.info("related_form_values_collected | keys=%d | upstream=%s",
                        len(values), sorted(upstream))
        return values

    # ---------------------------------------------------------------- 历史填报记录复用（三级填报顺序第 2 级）
    async def _load_history_hits(
        self, state: AgentState, ctx: HarnessContext, templates: list[dict[str, Any]],
    ) -> tuple[dict[str, Any], bool, bool]:
        """查询本批次各模板的历史填报复用命中（规则匹配之后、LLM 抽取之前调用一次）。

        - 企业标识值从各模板规则命中输入源（``_build_source``）确定性抽取；
        - 查询统一在本方法内完成（多模板 gather 之前），命中按模板 name 返回；
        - 查询失败仅 WARNING 降级为空命中（不阻断主链路，同语义坐标系先例）。

        Returns:
            ``(hits_by_name, enterprise_hit, queried)``：``hits_by_name`` 为
            ``{模板名: HistoryHit}``；``enterprise_hit`` 表示是否抽取到企业标识值；
            ``queried`` 表示是否实际执行了查询（供「开启态恒留痕」判定——企业值
            缺失等跳过场景不记 history_reuse 步骤）。
        """
        from app.core.tenant import current_tenant_id
        from app.services.history_reuse_service import (
            collect_enterprise_values,
            find_reusable_history,
        )

        settings = get_settings()
        sources = [
            self._build_source(
                state, tpl.get("schema_json") or {},
                extra_terms=self._semantic.extra_terms_for(state, tpl.get("template_id")),
            )
            for tpl in templates
        ]
        enterprise_values = collect_enterprise_values(sources)
        names = sorted({str(tpl.get("name") or "") for tpl in templates if tpl.get("name")})
        if not enterprise_values or not names:
            logger.info(
                "history_reuse_skipped | reason=%s | templates=%d",
                "no_enterprise_values" if not enterprise_values else "no_template_names",
                len(templates),
            )
            return {}, bool(enterprise_values), False
        # 租户隔离（ADR-9）：auth-on 下按当前租户过滤；auth-off 整体直通口径不过滤
        tenant_id = current_tenant_id() if settings.auth_enabled else None
        try:
            hits = await find_reusable_history(
                ctx.session,
                template_names=names,
                enterprise_values=enterprise_values,
                exclude_session_id=state.get("session_id"),
                tenant_id=tenant_id,
                limit=int(settings.history_reuse_max_records),
            )
        except Exception:  # noqa: BLE001 - 历史复用为质量增强层，失败降级不阻断填报
            logger.warning("history_reuse_query_failed", exc_info=True)
            return {}, True, True
        return hits, True, True

    @staticmethod
    def _apply_history_to_items(
        items: list[Any], schema: dict[str, Any], hit: Any,
    ) -> list[str]:
        """把历史命中值应用到映射条目（预填层；纯内存）。

        红线：只填**空值标量字段**——规则已命中的字段绝不被历史值覆盖；表格列不在
        ``items``（map_fields 仅展开 ``sections[].fields``），天然不参与复用。
        字段来源标记 ``source='history'``、置信度=``HISTORY_REUSE_FIELD_CONFIDENCE``
        （默认 0.9，抽样审核带）；``evidence`` 留痕历史 result_id 与填写时间，
        ``evidence_state`` 保持空串（非 LLM 证据链，不进 QL-01 verified 判定）。

        Returns:
            实际复用的字段 key 清单。
        """
        conf = float(get_settings().history_reuse_field_confidence)
        scalar = scalar_field_keys(schema)
        reused: list[str] = []
        for item in items:
            if item.value not in (None, ""):
                continue  # 规则/覆盖已命中的字段不被历史值覆盖
            if item.key not in scalar or item.key not in hit.values:
                continue
            value = hit.values[item.key]
            if value in (None, ""):
                continue
            item.value = value
            item.source = "history"
            item.confidence = conf
            item.evidence = f"history:{hit.history_result_id}@{hit.filled_at}"
            reused.append(item.key)
        return reused

    async def _report_history_reuse(
        self,
        state: AgentState,
        ctx: HarnessContext,
        applications: list[dict[str, Any]],
        *,
        enterprise_hit: bool,
    ) -> None:
        """历史填报复用的思考链留痕与对话播报（仅在开关开启时调用）。

        - 工具步骤 ``history_reuse``（agent=form_filler）：input 含模板清单与企业值
          命中与否，output 含逐模板复用字段数与 history_result_id；
        - 播报：仅对实际复用（reused > 0）的模板下发一条 message 帧（无命中不播报）；
          播报失败只 WARNING，不阻断主链路（对齐 FILL_LOOP 播报先例）。
        """
        per_template: dict[str, Any] = {}
        lines: list[str] = []
        for app in applications:
            hit = app.get("hit")
            if hit is None:
                continue
            reused = list(app.get("reused") or [])
            per_template[str(app.get("template") or "")] = {
                "reused": len(reused),
                "reused_keys": reused,
                "history_result_id": hit.history_result_id,
                "history_filled_at": hit.filled_at,
            }
            if reused:
                filled_at = str(hit.filled_at or "")[:19].replace("T", " ")
                lines.append(
                    f"【历史填报复用】{app.get('template')}：复用同企业历史填报 "
                    f"{len(reused)} 个字段（来源：{filled_at} 的同名表单记录）"
                )
        await self.record_tool_step(
            state, ctx, phase=StepPhase.FIELD_MAPPING.value, agent=self.role,
            tool="history_reuse", content="历史填报复用",
            input_data={
                "templates": [str(app.get("template") or "") for app in applications],
                "enterprise_hit": enterprise_hit,
            },
            output_data={
                "reused_total": sum(v["reused"] for v in per_template.values()),
                "per_template": per_template,
            },
        )
        if lines:
            try:
                await emit_message(state, "\n".join(lines))
            except Exception:  # noqa: BLE001 - 播报失败不阻断主链路
                logger.warning("history_reuse_emit_failed")

    @staticmethod
    async def _llm_extract(
        state: AgentState,
        schema: dict[str, Any],
        items: list[Any],
        step_reporter: Optional[Callable[[dict[str, Any]], Awaitable[None]]] = None,
        semantic_context: Optional[str] = None,
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, str], dict[str, str],
               list[dict[str, Any]], list[str], list[str], dict[str, float]]:
        """规则未命中字段/表格行的 LLM 结构化补抽（Mock 模式自动降级为空结果）。

        Args:
            step_reporter: 可选异步回调（入参 dict 含 tool/input/output/status/duration_ms），
                用于工具级子步骤留痕（llm_extract_scalar / llm_extract_table_batch 等）。
            semantic_context: 语义坐标系扩充块（低于阈值字段的填写规则/场景用途/术语
                解析；None 表示无语义坐标，行为与历史版本一致）。

        Returns:
            ``(llm_values, llm_tables, evidence_states, evidence_quotes, pending_fields,
            reextract_candidates, repair_keys, field_confidence)``：标量值字典、表格行
            字典、字段级证据状态/原文摘录（QL-01；开关关闭时为空 dict）、待补清单
            （QL-03 空值原因分类；开关关闭时为空 list）、unverified 重抽候选字段 key
            （QL-01，供 field_refine 扩展触发）、QL-02 修复后仍违规（reverted）的
            标量字段 key（QL-04 扩展触发源；开关关闭/无违规时为空 list）与字段级
            分档分数（QL-05 ``{key: score}``；开关关闭时为空 dict）。
        """
        if not schema:
            return {}, {}, {}, {}, [], [], [], {}
        mapped = {item.key for item in items if item.value not in (None, "")}
        has_tables = any(sec.get("table") for sec in schema.get("sections", []) or [])
        if len(mapped) == len(items) and not has_tables:
            return {}, {}, {}, {}, [], [], [], {}
        extraction = await extract_missing_fields(
            schema=schema, skip_keys=mapped,
            user_text=state.get("user_text") or "",
            material_texts=state.get("material_texts") or [],
            key_values=state.get("material_key_values") or [],
            table_fragments=state.get("material_tables") or [],
            provider=state.get("llm_provider_selected"),
            step_reporter=step_reporter,
            # H7 提示词会话绑定：字段映射阶段解析出的会话提示词（None 用内置默认）
            system_prompt=state.get("locked_prompt_fill") or None,
            # 语义坐标系（智能体架构对齐阶段 2）：填写规则/场景用途扩充注入
            semantic_context=semantic_context,
        )
        return (extraction.get("values") or {}, extraction.get("tables") or {},
                extraction.get("evidence_states") or {}, extraction.get("evidence_quotes") or {},
                extraction.get("pending_fields") or [],
                # QL-04 扩展触发源：unverified 重抽候选 + 修复后仍违规字段
                list(extraction.get("reextract_candidates") or []),
                schema_repair_reverted_keys(extraction.get("schema_repair")),
                # QL-05：字段级分档分数（confidence_service 施加类型加分后落明细）
                extraction.get("field_confidence") or {})

    async def _resolve_fill_prompt(
        self, state: AgentState, ctx: HarnessContext
    ) -> tuple[Optional[str], str]:
        """解析会话生效的 form_fill 类别提示词，返回 ``(内容, 来源标记)``。

        解析顺序（H7 语义落地）：会话锁定 load（手动 H7 / 新会话自动加载）→ 该类别
        最新 active 版本（存量会话兜底）→ 内置默认（内容 None、标记 default）。
        """
        from app.services.prompt_service import get_locked_prompt_content, resolve_prompt_content

        locked = await get_locked_prompt_content(ctx.session, ctx.session_id, "form_fill")
        if locked:
            return locked, "locked"
        prompt = await resolve_prompt_content(ctx.session, ctx.session_id, "form_fill")
        if prompt:
            return prompt, "latest"
        return None, "default"

    def _make_step_reporter(
        self,
        state: AgentState,
        ctx: HarnessContext,
        *,
        content: str,
        phase: str = StepPhase.FIELD_MAPPING.value,
        extra_input: Optional[dict[str, Any]] = None,
    ) -> Callable[[dict[str, Any]], Awaitable[None]]:
        """构造 LLM 补抽服务的工具步骤上报回调（dict 载荷 → record_tool_step）。

        Args:
            extra_input: 追加到每个子步骤 input 的公共字段（如 prompt_source 来源标记），
                不覆盖服务端上报的同名字段。

        并发安全：批次经 ``asyncio.gather`` 并行执行时，回调内部对
        ``state["thinking_steps"]`` 的读-写为同步代码段（事件循环内无真正并行写冲突），
        顺序 append 保证 step_seq 严格递增。
        """

        async def _reporter(payload: dict[str, Any]) -> None:
            input_data = dict(payload.get("input") or {})
            if extra_input:
                input_data = {**extra_input, **input_data}
            await self.record_tool_step(
                state, ctx, phase=phase, agent=self.role,
                tool=str(payload.get("tool") or "llm_extract"),
                content=str(payload.get("content") or content),
                input_data=input_data,
                output_data=payload.get("output"),
                status=str(payload.get("status") or "completed"),
                duration_ms=payload.get("duration_ms"),
            )

        return _reporter

    @staticmethod
    def _template_label(schema: dict[str, Any], fallback: Any = None) -> str:
        """模板展示名（Schema title → template_id 兜底），用于工具步骤留痕。"""
        return str(schema.get("title") or fallback or "")

    def _build_source(
        self,
        state: AgentState,
        schema: Optional[dict[str, Any]] = None,
        extra_terms: Optional[dict[str, list[str]]] = None,
    ) -> dict[str, Any]:
        """组装多源输入：结构化覆盖值 + 对话文本 + 资料键值片段 + 上一次抽取的字段值。

        智能填报优化：资料 key_value 拆分片段经 ``key_values_to_structured`` 精确映射后
        并入 ``fields``，命中 ``map_fields`` 的 structured 路径（置信 1.0）；表格行内
        label-value 候选一并参与精确匹配（白名单过滤，无命中即忽略，不进 LLM 上下文）。

        ``extra_terms``：语义坐标系维护的额外精确匹配别名（field_key → 别名清单，
        来自 state 透传的 ``semantic_runtime``；命中即确定性直接填写）。
        """
        source: dict[str, Any] = dict(state.get("overrides") or {})
        source["text"] = state.get("user_text") or ""
        fields: dict[str, Any] = {}
        parsed = state.get("parsed_content") or {}
        if isinstance(parsed.get("fields"), dict):
            fields.update(parsed["fields"])
        key_values = list(state.get("material_key_values") or [])
        key_values += list(state.get("material_table_key_candidates") or [])
        if key_values:
            resolved_schema = schema if schema is not None else (state.get("template_schema") or {})
            fields.update(key_values_to_structured(resolved_schema, key_values, extra_terms=extra_terms or None))
        # 表单关联图谱跨表复用：上游表单已填字段作为最低优先级兜底
        #（本地资料 key_values > 关联表单历史值；同名 key 不覆盖）
        for key, value in (state.get("related_form_values") or {}).items():
            fields.setdefault(key, value)
        if fields:
            source["fields"] = fields
        return source

    def _render_form_preview(self, state: AgentState) -> str:
        """渲染表单 Markdown 预览（与 Schema 章节顺序一致）。"""
        return self._render_preview_data(
            state.get("filled_data") or {}, state.get("empty_fields") or [],
            title=state.get("filled_data", {}).get("title"),
            schema=state.get("template_schema") or {},
        )

    @staticmethod
    def _render_preview_data(
        filled: dict[str, Any],
        empty_fields: list[str],
        *,
        title: Optional[str] = None,
        include_title: bool = True,
        schema: Optional[dict[str, Any]] = None,
    ) -> str:
        """按填充数据渲染 Markdown 预览（章节/字段/表格顺序与 Schema 一致，空字段保留占位展示）。

        ``include_title=False``：调用方已自带表名行（如多模板批量播报的编号行）时
        不再重复输出文档标题；章节标题与文档标题相同的也不再重复（2026-10-25
        用户需求：表名只保留播报里的第一个，其余去掉）。

        ``schema``：模板 Schema（2026-12-04 用户需求）——标量字段按 Schema 中文
        label 渲染为「字段 | 填写内容」两列表单格式（与表格类表单的 Markdown 表格
        观感一致），替代旧版 ``- key：value`` 裸英文键列表；label 缺失时回退字段 key。
        """
        label_map = _field_label_map(schema or {})
        doc_title = str(filled.get("title") or title or "表单")
        lines = [f"**{title or doc_title}**", ""] if include_title else []
        for section in filled.get("sections", []) or []:
            section_title = str(section.get("title") or section.get("key") or "")
            if section_title and section_title == doc_title:
                continue  # 章节标题与表名重复：跳过（表名已由编号行/标题行承载）
            fields = section.get("fields") or {}
            if fields:
                lines.append(f"### {section_title or section.get('key')}")
                lines.append("")
                lines.append("| 字段 | 填写内容 |")
                lines.append("| --- | --- |")
                for key, value in fields.items():
                    shown = "（待补充）" if value in (None, "") else str(value)
                    lines.append(f"| {label_map.get(str(key), str(key))} | {shown} |")
                lines.append("")
            table = section.get("table")
            if table:
                if not fields:
                    lines.append(f"### {section_title or section.get('key')}")
                headers = [col.get("label") or col.get("key") for col in table.get("columns", [])]
                lines.append("")
                lines.append("| " + " | ".join(headers) + " |")
                lines.append("|" + "---|" * len(headers))
                for row in table.get("rows", []):
                    cells = [
                        str(row.get(col.get("key")) or "—") for col in table.get("columns", [])
                    ]
                    lines.append("| " + " | ".join(cells) + " |")
            lines.append("")
        if empty_fields:
            lines.append(f"> 待补充字段：{'、'.join(empty_fields)}")
        return "\n".join(lines)

    async def _generate_analysis(self, state: AgentState, ctx: HarnessContext, generation_type: str) -> dict[str, Any]:
        """AI-01~04 非表单类生成：LLM（或 Mock）+ 规则模板，失败显式抛 50002（不产出空内容）。

        领域验收条款落地（2026-12-04 符合度审计修复，关闭态行为不变）：
        - AI-01 检测方案：prompt 注入 GBZ 331 章节骨架约束（sections 对象），播报按章节渲染；
        - AI-02 项目推荐：items 条目契约化 ``{item, basis, uncertain}``，播报对 uncertain 项
          显式加「（待确认）」后缀，规则兜底条目一律 uncertain=true + basis 留空；
        - AI-03 采样方法匹配：输出契约 ``matched/unmatched``，播报「因素 → 方法（条款）」/
          「⚠ 未匹配到采样方法」逐项渲染；规则兜底按识别到的危害因素逐项进 unmatched；
        - AI-04 结果评价：前置确定性限值查表（``standard_limits`` 唯一可引用依据）注入 prompt，
          查不到的因素要求标注「无限值数据，待人工评价」，思考链留 ``limit_lookup`` 工具步骤。

        结构化字段经 ``detail_items`` 键随 generated_payload 落 ``ai_results.content``
        （只加键，顶层 items/summary/conclusion/basis 契约不变）。
        """
        from app.core.llm_client import get_llm_client

        schema = state.get("template_schema") or {}
        material_digest = "\n".join((state.get("material_texts") or [])[:3])[:2000]
        knowledge_digest = "\n".join(
            f"[{item.get('standard_no') or '标准'}] {str(item.get('text') or '')[:160]}"
            for item in (state.get("retrieved_knowledge") or [])[:3]
        )
        # AI-04 前置确定性限值查表（R1）：判定依据唯一来自查表结果；查表失败降级为
        # 「无限值数据」提示，不阻断主链路（规则兜底与 50002 语义均保持不变）
        limit_basis: Optional[dict[str, Any]] = None
        if generation_type == GenerationType.RESULT_EVALUATION.value:
            limit_basis = await self._lookup_result_limits(state, ctx)
            await self.record_tool_step(
                state, ctx, phase=StepPhase.GENERATION.value, agent=self.role,
                tool="limit_lookup", content="结果评价限值查表",
                input_data={"factors": (limit_basis.get("factors") or [])[:10]},
                output_data={
                    "limits": len(limit_basis.get("limits") or []),
                    "no_limit_factors": limit_basis.get("no_limit_factors") or [],
                },
            )
        domain_prompt = _analysis_domain_prompt(generation_type, limit_basis)
        prompt = (
            f"任务类型：{generation_type}\n"
            f"用户描述：{state.get('user_text', '')[:1500]}\n"
            f"资料摘要：{material_digest}\n"
            f"标准依据摘要：{knowledge_digest}\n"
            + (f"\n{domain_prompt}\n" if domain_prompt else "")
            + "请依据 GBZ 331—2024 输出结构化 JSON（字段：summary, items, conclusion, basis）。"
        )
        client = get_llm_client()
        try:
            response = await client.chat(
                [{"role": "system", "content": "你是职业卫生检测领域专家，严格按 GBZ 331—2024 输出。"},
                 {"role": "user", "content": prompt}],
                json_mode=True, task="analysis",
                provider=state.get("llm_provider_selected"),
            )
        except Exception as exc:  # noqa: BLE001 - LLM 异常统一映射为 50002，前端可见（DEFECT-007）
            # 工具级留痕：LLM 分析调用失败同样记录 failed 子步骤（不掩盖原异常语义）
            logger.error("analysis_llm_failed | generation_type=%s | error=%s", generation_type, exc)
            await self.record_tool_step(
                state, ctx, phase=StepPhase.GENERATION.value, agent=self.role,
                tool="llm_analysis", content="LLM 生成分析",
                input_data={"prompt": prompt[:800]},
                output_data={"error": str(exc)[:300]}, status="failed",
            )
            if isinstance(exc, LLMUnavailableError):
                raise
            raise LLMUnavailableError(f"LLM 服务不可用，生成失败：{exc}") from exc
        data = client.parse_json(response.text)
        detail = _parse_analysis_detail(generation_type, data)
        # AI-04 限值依据为确定性查表产物（不依赖 LLM 返回），独立装配进 detail
        if generation_type == GenerationType.RESULT_EVALUATION.value and limit_basis is not None:
            detail = {
                "limits": limit_basis.get("limits") or [],
                "no_limit_factors": limit_basis.get("no_limit_factors") or [],
            }
        items = data.get("items") or []
        # AI-03：LLM 已返回 matched/unmatched 结构时由结构合成 items（防误入规则兜底）；
        # 旧格式（纯字符串 items、无 matched/unmatched）保持现状渲染路径
        if generation_type == GenerationType.SAMPLING_METHOD.value and detail:
            items = [
                (f"{entry['factor']} → {entry['method']}" if entry.get("method") else str(entry["factor"]))
                for entry in detail.get("matched") or []
            ] + [str(name) for name in detail.get("unmatched") or []]
        if not items:
            items, detail = _rule_based_fallback(state, generation_type, detail)
        if not items and not (data.get("summary") or "").strip():
            await self.record_tool_step(
                state, ctx, phase=StepPhase.GENERATION.value, agent=self.role,
                tool="llm_analysis", content="LLM 生成分析",
                input_data={"prompt": prompt[:800]},
                output_data={"error": "LLM 未返回有效生成内容"}, status="failed",
            )
            raise LLMUnavailableError("LLM 未返回有效生成内容，请稍后重试或补充资料")
        # 工具级留痕：LLM 分析调用成功（summary 截断 + 条目数）
        await self.record_tool_step(
            state, ctx, phase=StepPhase.GENERATION.value, agent=self.role,
            tool="llm_analysis", content="LLM 生成分析",
            input_data={"prompt": prompt[:800]},
            output_data={"summary": str(data.get("summary") or "")[:200], "items": len(items)},
        )
        default_summary = (
            "已基于标准知识库完成解答。"
            if generation_type == GenerationType.OTHER.value
            else "已按 GBZ 331—2024 完成生成。"
        )
        summary_text = str(data.get("summary") or default_summary)
        message = _render_analysis_message(generation_type, summary_text, items, detail)
        payload: dict[str, Any] = {
            "message": message,
            "generation_type": generation_type,
            "summary": summary_text,
            "items": items,
            "conclusion": data.get("conclusion"),
            "basis": data.get("basis") or "GBZ 331—2024《职业卫生技术服务工作规范》",
            "llm_provider": response.provider,
            "template_no": schema.get("template_no"),
        }
        # 结构化领域产物（只加键，顶层契约不变；随 generated_payload 落 ai_results.content）
        if detail:
            payload["detail_items"] = detail
        return payload

    async def _lookup_result_limits(self, state: AgentState, ctx: HarnessContext) -> dict[str, Any]:
        """AI-04 结果评价前置限值查表（R1 领域验收：限值可追溯，确定性零 LLM）。

        从用户描述与资料摘要确定性识别危害因素名 → 逐个查 ``standard_limits``
        （复用 ``standard_compare_service.query_limits`` 既有口径：中文名精确优先、
        模糊兜底、英文名/CAS 次之，且带共享白名单租户口径）。命中行组装为
        「限值数据源（唯一可引用依据）」注入 prompt；查不到的因素进 ``no_limit_factors``，
        要求 LLM 标注「无限值数据，待人工评价」不得编造。

        Returns:
            ``{"factors": [...], "limits": [{substance, limit_label, limit_display,
            standard_no, limit_type, limit_value, limit_unit}], "no_limit_factors": [...]}``
        """
        from app.services import standard_compare_service

        factors = _extract_analysis_factors(state)
        limits: list[dict[str, Any]] = []
        no_limit_factors: list[str] = []
        if factors:
            for name in factors[:_RESULT_EVALUATION_MAX_FACTORS]:
                try:
                    _sub, _cas, rows, _matched_by = await standard_compare_service.query_limits(
                        ctx.session, substance=name,
                    )
                except NotFoundError:
                    # 查无数据属正常业务分支：进「无限值数据」名单，不得让 LLM 编造
                    logger.info("result_evaluation_limit_miss | factor=%s", name)
                    no_limit_factors.append(name)
                    continue
                except Exception as exc:  # noqa: BLE001 - 单因素查表失败不影响其余因素
                    logger.warning("result_evaluation_limit_lookup_failed | factor=%s | error=%s", name, exc)
                    no_limit_factors.append(name)
                    continue
                # GBZ 体系优先、TWA 优先（评价主口径），每因素最多取 3 行防 prompt 膨胀
                ordered = sorted(
                    rows, key=lambda row: (row.standard_system != "GBZ", row.limit_type != "TWA"),
                )
                for row in ordered[:_RESULT_EVALUATION_MAX_ROWS_PER_FACTOR]:
                    display = str(row.limit_text or (
                        f"{row.limit_value} {row.limit_unit}" if row.limit_value is not None else ""
                    ))
                    limits.append({
                        "substance": row.substance_name,
                        "limit_label": _limit_type_label(row),
                        "limit_display": display,
                        "standard_no": row.standard_no,
                        "limit_type": row.limit_type,
                        "limit_value": row.limit_value,
                        "limit_unit": row.limit_unit,
                    })
            logger.info(
                "result_evaluation_limit_lookup | factors=%s | hits=%d | no_limit=%s",
                factors[:_RESULT_EVALUATION_MAX_FACTORS], len(limits), no_limit_factors,
            )
        else:
            logger.info("result_evaluation_limit_lookup_skipped | reason=no_factors_identified")
        # 查表读事务在 LLM 长调用前释放（防公网链路挂起读事务被掐断，同 field_mapping 先例）
        await self.release_db_transaction(ctx)
        return {"factors": factors, "limits": limits, "no_limit_factors": no_limit_factors}

    @staticmethod
    def _rewrite_last_step(state: AgentState, content: str) -> None:
        """更新最近一条思考步骤的摘要文案。"""
        steps = state.get("thinking_steps") or []
        if steps:
            steps[-1]["step_content"] = content[:500]
            state["thinking_steps"] = steps


def scalar_field_keys(schema: dict[str, Any]) -> set[str]:
    """Schema 全部标量字段 key（仅 ``sections[].fields``，不含表格列）。"""
    keys: set[str] = set()
    for section in (schema or {}).get("sections") or []:
        for fld in section.get("fields") or []:
            key = fld.get("key")
            if key:
                keys.add(str(key))
    return keys


def build_fill_sources(
    mapping_details: Optional[list[dict[str, Any]]],
    empty_fields: Optional[list[str]],
    history_meta: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """填报来源统计（``fill_sources``，零 LLM，纯确定性计数）。

    口径（按映射明细 ``source`` 分类）：
    - ``rule_matched``：规则侧命中（source ∈ structured | text | synonym | fuzzy）；
    - ``history``：历史填报复用命中（source='history'）；
    - ``llm``：LLM 链命中（source 以 llm 开头，含 llm_verified / llm_unverified）；
    - ``missing``：空字段数——与 ``empty_fields``（data_filling 产出的 Schema 顺序
      空字段清单，即 missing_fields 口径）对齐，覆盖必填与可选的未填字段。
    历史命中时附带 ``history_result_id`` / ``history_filled_at`` 溯源元信息。
    """
    rule = history = llm = 0
    for entry in mapping_details or []:
        src = str((entry or {}).get("source") or "")
        if src == "history":
            history += 1
        elif src.startswith("llm"):
            llm += 1
        elif src in ("structured", "text", "synonym", "fuzzy"):
            rule += 1
    stats: dict[str, Any] = {
        "rule_matched": rule,
        "history": history,
        "llm": llm,
        "missing": len(empty_fields or []),
    }
    if history_meta:
        if history_meta.get("history_result_id"):
            stats["history_result_id"] = history_meta["history_result_id"]
        if history_meta.get("history_filled_at"):
            stats["history_filled_at"] = history_meta["history_filled_at"]
    return stats


def collect_low_confidence_targets(
    schema: dict[str, Any],
    field_confidence: Optional[dict[str, Any]],
    threshold: float,
) -> list[str]:
    """低置信标量字段目标（FILL_LOOP 第五触发源，2026-10-09 P0）。

    ``field_confidence``（QL-05 分档分数）中分值 ``0 < conf < threshold``（默认 0.85，
    置信度分级审核的抽样线）的标量字段——已填但可信度不足，定向重抽换更可靠取值。
    排除 conf == 0（规则/结构侧缺置信记录，非「填了但不可信」）；仅限标量字段。
    """
    if not field_confidence:
        return []
    scalar = scalar_field_keys(schema)
    targets: list[str] = []
    for key, raw in (field_confidence or {}).items():
        key = str(key)
        if key not in scalar:
            continue
        try:
            conf = float(raw)
        except (TypeError, ValueError):
            continue
        if 0 < conf < threshold:
            targets.append(key)
    return targets


def collect_sparse_table_sections(
    schema: dict[str, Any],
    llm_tables: Optional[dict[str, Any]],
    material_tables: Optional[list[dict[str, Any]]],
) -> list[str]:
    """资料中存在证据但抽取为空的表格 section（FILL_LOOP 表格恢复目标）。

    判定（三者同时成立才恢复重抽，防止对真无资料的表格空转）：
    1. Schema 含表格定义（``sections[].table.columns``）；
    2. 首轮抽取结果中该 section 缺失或行数为 0；
    3. 资料表格片段存在且与该表列头有 ≥1 个交集（列名归一化子串判定）。
    """
    schema_tables: dict[str, list[str]] = {}
    for section in (schema or {}).get("sections") or []:
        table = section.get("table")
        if not table:
            continue
        columns = [str(col.get("label") or col.get("key") or "") for col in (table.get("columns") or []) if col.get("type") != "image"]
        if columns:
            schema_tables[str(section.get("key"))] = columns
    if not schema_tables or not material_tables:
        return []
    filled = llm_tables or {}

    def _norm(text: str) -> str:
        return "".join(ch for ch in str(text).strip() if ch.isalnum())

    sparse: list[str] = []
    for section_key, columns in schema_tables.items():
        rows = (filled.get(section_key) or {}).get("rows") if isinstance(filled.get(section_key), dict) else filled.get(section_key)
        if isinstance(rows, list) and rows:
            continue
        column_set = {_norm(col) for col in columns if _norm(col)}
        for frag in material_tables:
            headers = [_norm(h) for h in (frag.get("headers") or []) if _norm(h)]
            if column_set & set(headers):
                sparse.append(section_key)
                break
    return sparse


def _field_label_map(schema: dict[str, Any]) -> dict[str, str]:
    """字段 key → 中文标签映射（标量 + 表格列 ``sec.col``；待补清单播报用）。"""
    labels: dict[str, str] = {}
    for section in (schema or {}).get("sections") or []:
        sec_key = str(section.get("key") or "")
        table = section.get("table")
        if table:
            for col in (table.get("columns") or []):
                col_key = str(col.get("key") or "")
                if col_key:
                    labels[f"{sec_key}.{col_key}"] = str(col.get("label") or col_key)
            continue
        for fld in (section.get("fields") or []):
            key = str(fld.get("key") or "")
            if key:
                labels[key] = str(fld.get("label") or key)
    return labels


def collect_refine_targets(
    schema: dict[str, Any],
    validation: Optional[dict[str, Any]],
    reextract_candidates: Optional[list[str]] = None,
    repair_keys: Optional[list[str]] = None,
) -> list[str]:
    """单个模板的定向补抽目标（QL-04 扩展触发源，保序去重，仅限标量字段）。

    目标来源（按优先级合并）：

    1. 必填缺失：``validation.missing_required_fields`` 中属于标量字段的 key
       （表格列缺失形如 ``section_key.col_key``，天然被标量集合过滤）；
    2. 类型非法：``validation.errors`` 中 ``field`` 为裸标量字段 key 的条目
       （cast 失败；结构类错误 field 带前缀/点号，不会命中标量集合）；
    3. QL-01 unverified 重抽候选：``reextract_candidates``（证据校验疑编造字段，
       值已填但可信度低——不限于必填字段，定向重抽换更可靠取值）；
    4. QL-02 修复后仍违规：``repair_keys``（``schema_repair_reverted_keys`` 产出，
       值因类型违规被丢弃、修复调用未纠正）。

    3/4 类来源同样被标量集合过滤（维持「只补标量、不碰表格 section」红线）。
    """
    scalar = scalar_field_keys(schema)
    validation = validation or {}
    missing = [
        str(key) for key in (validation.get("missing_required_fields") or [])
        if str(key) in scalar
    ]
    type_invalid = [
        str(item.get("field")) for item in (validation.get("errors") or [])
        if item.get("field") in scalar
    ]
    unverified = [
        str(key) for key in (reextract_candidates or []) if str(key) in scalar
    ]
    repaired_violating = [str(key) for key in (repair_keys or []) if str(key) in scalar]
    # 保序去重（缺失 → 类型非法 → unverified → 修复后仍违规）
    return list(dict.fromkeys([*missing, *type_invalid, *unverified, *repaired_violating]))


def refine_targets_pending(state: AgentState) -> bool:
    """条件边判定：是否存在待定向补抽的标量字段（单模板或多模板任一 output）。

    供 ``graph._after_validation`` 条件边调用（纯同步函数）；开启开关前先经本函数
    判定存在目标，避免无意义路由。QL-04：单模板读 state 级触发源清单，多模板读
    各 output 携带的清单（``llm_reextract_candidates`` / ``llm_schema_repair_keys``）。
    """
    outputs = [out for out in (state.get("template_outputs") or []) if isinstance(out, dict)]
    if len(outputs) > 1 and (state.get("generation_type") or "form") == "form":
        return any(
            collect_refine_targets(
                out.get("schema") or {}, out.get("validation"),
                out.get("llm_reextract_candidates"), out.get("llm_schema_repair_keys"),
            )
            for out in outputs
        )
    return bool(collect_refine_targets(
        state.get("template_schema") or {}, state.get("validation"),
        state.get("llm_reextract_candidates"), state.get("llm_schema_repair_keys"),
    ))


def _advance_refine_tracking(
    old_candidates: list[str],
    old_repair_keys: list[str],
    refined_values: dict[str, Any],
    refined_states: dict[str, str],
) -> tuple[list[str], list[str]]:
    """补抽命中后推进两个 QL-04 触发源清单（闭环记账，纯函数）。

    - 补到值的字段移出 unverified 候选与修复违规清单（触发目标已消化）；
    - 补后证据仍为 unverified 的字段**保留重抽资格**（换值再试，轮次硬上限
      ``field_refine_max_rounds`` 兜底，不会死循环）；
    - 补后仍类型非法的字段无需记账：validation.errors 会在重校验时重新计入目标；
    - S1 边界口径：原 unverified 候选补抽后证据状态落 ``no_evidence``（值换到了
      证据更弱的档位）——**unverified 嫌疑解除（移出重抽候选）、但证据不升**
      （no_evidence 维持 0.85 基线，不抬分），WARNING 留痕供排查（详细设计 §2.3）。
    """
    refined_keys = {str(key) for key in refined_values}
    candidate_set = {str(key) for key in old_candidates}
    downgraded = sorted(
        key for key in refined_keys
        if key in candidate_set and refined_states.get(key) == "no_evidence"
    )
    if downgraded:
        logger.warning(
            "field_refine_former_unverified_now_no_evidence | keys=%s | "
            "口径=移出重抽候选（嫌疑解除），分数维持 no_evidence 0.85 基线不升档",
            downgraded,
        )
    candidates = [str(key) for key in old_candidates if str(key) not in refined_keys]
    candidates += sorted(
        str(key) for key, state_ in refined_states.items() if state_ == "unverified"
    )
    repair_keys = [str(key) for key in old_repair_keys if str(key) not in refined_keys]
    return list(dict.fromkeys(candidates)), repair_keys


def _rule_intent(text: str) -> str:
    """规则式意图识别（Mock 模式 / LLM 不可用时的确定性兜底）。

    优先命中关键词表；未命中时按「限值/对比 + 标准体系名」「异常 + 数据」两类启发式补充识别
    （覆盖用户口语化表达，如「按 GBZ 和 OSHA 对比苯的限值并评价」）。
    """
    import re as _re

    for generation_type, keywords in INTENT_KEYWORDS.items():
        if any(keyword in text for keyword in keywords):
            return generation_type
    system_hint = _re.compile(r"(GBZ|NIOSH|OSHA|ACGIH|EN|国标|欧盟)", _re.IGNORECASE)
    if ("限值" in text or "对比" in text) and system_hint.search(text or ""):
        return GenerationType.STANDARD_COMPARE.value
    if ("异常" in text or "离群" in text or "超限" in text) and any(
        token in text for token in ("数据", "采样", "检测", "记录")
    ):
        return GenerationType.DATA_ANALYSIS.value
    return GenerationType.FORM.value


def _generation_label(generation_type: str) -> str:
    labels = {
        GenerationType.DETECTION_SCHEME.value: "检测方案（AI-01）",
        GenerationType.ITEM_RECOMMEND.value: "检测项目推荐（AI-02）",
        GenerationType.SAMPLING_METHOD.value: "采样方法匹配（AI-03）",
        GenerationType.RESULT_EVALUATION.value: "结果评价（AI-04）",
        GenerationType.STANDARD_COMPARE.value: "多标准对比评价（AI-05）",
        GenerationType.DATA_ANALYSIS.value: "异常数据分析（AI-06）",
        GenerationType.OTHER.value: "标准知识问答",
    }
    return labels.get(generation_type, generation_type)


#: P1 新增生成类型（AI-05 / AI-06）：由 analysis 模块承载，置信度独立计算
_ANALYSIS_GENERATION_TYPES: tuple[str, ...] = (
    GenerationType.STANDARD_COMPARE.value,
    GenerationType.DATA_ANALYSIS.value,
)


async def _build_analysis(
    state: AgentState, ctx: HarnessContext, generation_type: str
) -> dict[str, Any]:
    """分派到 AI-05 / AI-06 分析模块（避免 form_filler 与新服务形成导入环）。"""
    from app.agents.workers.analysis import build_data_analysis, build_standard_compare

    worker = FormFillerWorker()
    if generation_type == GenerationType.STANDARD_COMPARE.value:
        return await build_standard_compare(worker, state, ctx)
    return await build_data_analysis(worker, state, ctx)


def _rule_based_items(state: AgentState, generation_type: str) -> list[str]:
    """Mock / LLM 未返回结构化结果时的规则式兜底清单。"""
    text = state.get("user_text", "")
    factors = [token for token in ("粉尘", "噪声", "苯", "甲苯", "二甲苯", "一氧化碳", "硫化氢", "高温")
               if token in text or any(token in item for item in (state.get("material_texts") or []))]
    if generation_type == GenerationType.OTHER.value:
        knowledge_items = [
            f"[{item.get('standard_no') or '标准'}] {str(item.get('text') or '')[:160]}"
            for item in (state.get("retrieved_knowledge") or [])[:5]
        ]
        return knowledge_items or [
            "未在标准知识库中检索到直接相关条文，建议补充标准号或危害因素名称后重试",
            "如需填报可先在「模板管理」选择模板，再按模板结构精准填充",
        ]
    if generation_type == GenerationType.SAMPLING_METHOD.value:
        return [
            f"{factor}：按 GBZ 159—2004 确定采样点位与时段，短时间/长时间采样结合" for factor in factors
        ] or ["按 GBZ 159—2004《工作场所空气中有害物质监测的采样规范》执行采样"]
    if generation_type == GenerationType.ITEM_RECOMMEND.value:
        return [f"建议检测项目：{factor}" for factor in factors] or ["建议按行业类别执行例行检测项目"]
    if generation_type == GenerationType.RESULT_EVALUATION.value:
        return [
            "对照 GBZ 2.1—2019 职业接触限值判定各项结果",
            "超限项目需说明原因并给出整改建议",
        ]
    return [
        "明确检测范围、检测项目与采样点位",
        "明确采样时段、频次与样品数量",
        "明确检测方法依据与质量控制要求",
    ]


# ---------------------------------------------------------------- AI-01~04 领域验收落地（2026-12-04 审计修复）

#: AI-04 结果评价：危害因素识别词表（与 seeds/standard_limits.py 内置限值物质对齐；
#: 确定性子串匹配零 LLM——识别只决定「查哪些因素的限值」，不直接产出判定）
_ANALYSIS_FACTOR_VOCAB: tuple[str, ...] = (
    # 化学毒物（GBZ 2.1 表 1 常见 + 内置限值库覆盖）
    "苯", "甲苯", "二甲苯", "一氧化碳", "二氧化碳", "硫化氢", "二氧化硫", "氨",
    "甲醛", "甲醇", "丙酮", "氯乙烯", "三氯乙烯", "臭氧", "氯化氢", "氢氧化钠",
    "环己酮", "乙酸乙酯", "醋酸乙酯", "正己烷", "二氯乙烷", "四氯化碳", "氯",
    "氰化氢", "硫酸", "氮氧化物", "乙醇",
    # 粉尘（GBZ 2.1 表 2）
    "矽尘", "煤尘", "水泥粉尘", "电焊烟尘", "砂轮磨尘", "木粉尘", "铝合金粉尘",
    "石膏粉尘", "石灰石粉尘", "滑石粉尘", "白云石粉尘", "其他粉尘", "粉尘",
    # 物理因素（GBZ 2.2）
    "噪声", "高温", "手传振动", "紫外辐射", "微波辐射",
)

#: AI-04 单次评价最多查表的因素数（防 prompt 膨胀与 DB 往返失控）
_RESULT_EVALUATION_MAX_FACTORS = 10

#: AI-04 每个因素最多注入的限值行数（GBZ 优先、TWA 优先）
_RESULT_EVALUATION_MAX_ROWS_PER_FACTOR = 3

#: 限值类型行业称谓前缀（与 standard_compare_service._limit_label 同口径）
_LIMIT_TYPE_PREFIX: dict[str, str] = {
    "GBZ": "PC-", "NIOSH": "REL-", "OSHA": "PEL-", "ACGIH": "TLV-", "EN": "OEL-",
}

#: AI-01 检测方案章节骨架（GBZ 331—2024 检测方案编制要求；docs 无更细章节名，按五节口径）
_DETECTION_SCHEME_SECTIONS: tuple[str, ...] = ("编制依据", "检测项目", "采样布点", "质量控制", "结果评价")


def _limit_type_label(row: Any) -> str:
    """限值类型的行业称谓（如 GBZ+TWA → PC-TWA），与 AI-05 查表展示口径一致。"""
    prefix = _LIMIT_TYPE_PREFIX.get(str(getattr(row, "standard_system", "") or ""), "")
    return f"{prefix}{getattr(row, 'limit_type', '')}"


def _extract_analysis_factors(state: AgentState) -> list[str]:
    """从用户描述与资料摘要确定性识别危害因素名（词表子串匹配，最长优先防「苯」⊂「甲苯」误配）。

    识别结果仅决定「查哪些因素的限值」，不直接产出判定结论；无命中返回空列表。
    """
    texts = [str(state.get("user_text") or "")]
    texts.extend(str(item) for item in (state.get("material_texts") or [])[:5])
    text = "\n".join(texts)
    if not text.strip():
        return []
    selected: list[tuple[int, str]] = []
    spans: list[tuple[int, int]] = []  # 已命中词的字符区间（按出现位置做重叠判定）
    for token in sorted(_ANALYSIS_FACTOR_VOCAB, key=len, reverse=True):
        start = text.find(token)
        while start >= 0:
            end = start + len(token)
            # 区间重叠判定（按出现位置而非词本身）：长词已命中时其区间内的子串
            # 出现不再识别（「甲苯」内的「苯」），但文中独立出现的「苯」仍会命中；
            # 反之短词先命中时其区间内的超集词出现同样跳过（防重复识别）
            if any(start < s_end and s_start < end for s_start, s_end in spans):
                start = text.find(token, start + 1)
                continue
            spans.append((start, end))
            selected.append((start, token))
            break
    selected.sort(key=lambda pair: pair[0])  # 按文中首次出现位置排序，输出顺序稳定
    return [token for _index, token in selected]


def _render_limit_basis_block(
    limits: list[dict[str, Any]], no_limit_factors: list[str],
) -> list[str]:
    """渲染「限值数据源（唯一可引用依据）」文本块（prompt 注入与播报共用同一口径）。

    零命中时也必须产出「本次未查到任何限值数据」小节——防止 LLM 在无限值依据时编造判定。
    """
    lines = ["限值数据源（唯一可引用依据）：", ""]
    if limits:
        lines.extend(
            f"- {row.get('substance')}：{row.get('limit_label')}={row.get('limit_display')}"
            f"（{row.get('standard_no')}）"
            for row in limits[:20]
        )
    else:
        lines.append("- 本次未查到任何限值数据")
    if no_limit_factors:
        lines.append("")
        lines.append("以下因素未查到限值数据，判定结论须标注「无限值数据，待人工评价」，不得编造：")
        lines.extend(f"- {name}" for name in no_limit_factors[:20])
    lines.append("")
    lines.append(
        "硬性约束：判定结论必须与上述限值数据一致，不得引用本节之外的任何限值；"
        "查不到限值的因素一律标注「无限值数据，待人工评价」。"
    )
    return lines


def _analysis_domain_prompt(
    generation_type: str, limit_basis: Optional[dict[str, Any]] = None,
) -> str:
    """按 generation_type 组装领域验收条款 prompt 约束（AI-01~04 各自真实落地）。

    非四类意图返回空串（prompt 与现状逐字节一致，OTHER/AI-05/06 不受影响）。
    """
    if generation_type == GenerationType.DETECTION_SCHEME.value:
        sections_hint = "、".join(_DETECTION_SCHEME_SECTIONS)
        return (
            "输出要求：在既有字段基础上增加 sections 对象（键为章节名，值为该章节正文文本或条目数组）。"
            f"章节骨架按 GBZ 331—2024 检测方案编制要求组织：{sections_hint}；"
            "资料或知识库无依据支撑的章节可省略，不得编造内容。"
        )
    if generation_type == GenerationType.ITEM_RECOMMEND.value:
        return (
            '输出要求：items 必须为条目对象数组，每项形如 {"item": 推荐检测项目名称, '
            '"basis": 推荐依据（标准条款号或行业惯例说明）, "uncertain": 布尔值}；'
            "无把握的项目 uncertain 置为 true，不得编造依据。"
        )
    if generation_type == GenerationType.SAMPLING_METHOD.value:
        return (
            "输出要求：在既有字段基础上增加 matched 与 unmatched 两个数组——matched 每项形如 "
            '{"factor": 危害因素名称, "method": 采样方法名称, "clause": 标准编号及条款号}，'
            "unmatched 为未能匹配到采样方法的危害因素名称数组；标准与条款必须真实，不得编造。"
        )
    if generation_type == GenerationType.RESULT_EVALUATION.value:
        lines = [
            "输出要求：各项判定必须给出「因素 + 检测结果 + 对照限值 + 判定结论」四要素；",
        ]
        lines.extend(_render_limit_basis_block(
            (limit_basis or {}).get("limits") or [],
            (limit_basis or {}).get("no_limit_factors") or [],
        ))
        return "\n".join(lines)
    return ""


def _parse_analysis_detail(generation_type: str, data: dict[str, Any]) -> Optional[dict[str, Any]]:
    """解析 LLM 返回中的领域结构化字段（AI-01 sections / AI-02 条目 / AI-03 matched/unmatched）。

    结构不符或缺章节时返回 None（宽容：有哪节渲染哪节，不硬失败；旧格式
    纯字符串 items 兼容为现状渲染路径，不炸不静默转换 dict）。
    """
    if generation_type == GenerationType.DETECTION_SCHEME.value:
        return _parse_scheme_sections(data)
    if generation_type == GenerationType.ITEM_RECOMMEND.value:
        entries: list[dict[str, Any]] = []
        for entry in data.get("items") or []:
            if not isinstance(entry, dict):
                continue  # 字符串条目按现状保留（顶层 items 不动，不做静默宽松转换）
            item_text = str(entry.get("item") or entry.get("name") or "").strip()
            if not item_text:
                continue
            entries.append({
                "item": item_text,
                "basis": str(entry.get("basis") or "").strip(),
                "uncertain": bool(entry.get("uncertain")),
            })
        return {"entries": entries} if entries else None
    if generation_type == GenerationType.SAMPLING_METHOD.value:
        matched = [
            normalized for normalized in
            (_norm_matched_entry(entry) for entry in data.get("matched") or [])
            if normalized is not None
        ]
        unmatched = [
            str(name).strip() for name in (data.get("unmatched") or [])
            if str(name).strip()
        ]
        if matched or unmatched:
            return {"matched": matched, "unmatched": unmatched}
        return None
    return None


def _norm_matched_entry(entry: Any) -> Optional[dict[str, Any]]:
    """归一化 matched 条目为 ``{factor, method, clause}``（非 dict 条目宽容为仅因素名）。"""
    if isinstance(entry, dict):
        factor = str(entry.get("factor") or entry.get("name") or "").strip()
        if not factor:
            return None
        return {
            "factor": factor,
            "method": str(entry.get("method") or "").strip(),
            "clause": str(entry.get("clause") or "").strip(),
        }
    if isinstance(entry, str) and entry.strip():
        return {"factor": entry.strip(), "method": "", "clause": ""}
    return None


def _parse_scheme_sections(data: dict[str, Any]) -> Optional[dict[str, Any]]:
    """解析检测方案 sections（dict{章节: 文本|条目数组} 或 list[{title, content}] 两种形态）。"""
    raw = data.get("sections")
    if isinstance(raw, dict):
        iterable: list[tuple[str, Any]] = [(str(key), value) for key, value in raw.items()]
    elif isinstance(raw, list):
        iterable = [
            (str(item.get("title") or item.get("name") or ""),
             item.get("content", item.get("items")))
            for item in raw if isinstance(item, dict)
        ]
    else:
        return None
    sections: list[dict[str, Any]] = []
    for title, content in iterable:
        title = title.strip()
        if not title:
            continue
        if isinstance(content, str):
            lines = [segment.strip() for segment in content.splitlines() if segment.strip()]
        elif isinstance(content, list):
            lines = [str(segment).strip() for segment in content if str(segment).strip()]
        else:
            lines = [str(content).strip()] if content not in (None, "") else []
        if lines:
            sections.append({"title": title, "lines": lines[:20]})
    return {"sections": sections} if sections else None


def _rule_based_fallback(
    state: AgentState, generation_type: str, detail: Optional[dict[str, Any]],
) -> tuple[list[str], Optional[dict[str, Any]]]:
    """规则兜底（Mock / LLM 未返回有效 items 时），按类型补齐领域结构 detail。

    - AI-02：条目一律 ``{item, basis: "", uncertain: True}``（无把握待确认，basis 留空）；
    - AI-03：按资料中识别到的危害因素逐项进 unmatched（不再整句泛引）；
    - 其余类型 detail 维持现状（AI-04 限值依据为确定性产物已在前装配，不受兜底影响）。
    """
    if generation_type == GenerationType.SAMPLING_METHOD.value:
        factors = _extract_analysis_factors(state)
        items = factors or ["未能从资料中识别具体危害因素"]
        return [str(item) for item in items], {"matched": [], "unmatched": [str(item) for item in items]}
    items = [str(item) for item in _rule_based_items(state, generation_type)]
    if generation_type == GenerationType.ITEM_RECOMMEND.value:
        detail = {
            "entries": [
                {"item": str(item), "basis": "", "uncertain": True}
                for item in items if str(item).strip()
            ]
        }
    return items, detail


def _render_analysis_message(
    generation_type: str, summary_text: str, items: list[Any],
    detail: Optional[dict[str, Any]],
) -> str:
    """按 generation_type 渲染播报正文（领域结构优先，解析失败回退现状 bullet 渲染）。"""
    lines = [f"**{_generation_label(generation_type)}**", "", summary_text, ""]
    rendered = False
    if generation_type == GenerationType.DETECTION_SCHEME.value and detail and detail.get("sections"):
        # 按章节小标题渲染（缺章节宽容：LLM 返回有哪节渲染哪节）
        for section in detail["sections"]:
            lines.append(f"### {section['title']}")
            lines.append("")
            lines.extend(f"- {line}" for line in section["lines"])
            lines.append("")
        rendered = True
    elif generation_type == GenerationType.ITEM_RECOMMEND.value and detail and detail.get("entries"):
        for entry in detail["entries"]:
            basis = str(entry.get("basis") or "").strip()
            suffix = "（待确认）" if entry.get("uncertain") else ""
            if basis:
                lines.append(f"- {entry['item']}（依据：{basis}）{suffix}")
            else:
                lines.append(f"- {entry['item']}{suffix}")
        # 混合形态（LLM 同时返回 dict 与 string 条目）下 string 条目仍按现状渲染
        lines.extend(
            f"- {item}" for item in items if isinstance(item, str) and str(item).strip()
        )
        rendered = True
    elif generation_type == GenerationType.SAMPLING_METHOD.value and detail and (
        detail.get("matched") or detail.get("unmatched")
    ):
        matched = detail.get("matched") or []
        unmatched = detail.get("unmatched") or []
        if matched:
            lines.append("**已匹配采样方法**")
            lines.append("")
            for entry in matched:
                if entry.get("method"):
                    clause = f"（{entry['clause']}）" if entry.get("clause") else ""
                    lines.append(f"- {entry['factor']} → {entry['method']}{clause}")
                else:
                    lines.append(f"- {entry['factor']}")
            lines.append("")
        if unmatched:
            lines.append("**未匹配（需人工确定）**")
            lines.append("")
            lines.extend(f"- ⚠ 未匹配到采样方法：{name}（需人工确定）" for name in unmatched)
            lines.append("")
        rendered = True
    if generation_type == GenerationType.RESULT_EVALUATION.value and detail is not None:
        # AI-04：限值数据源块（确定性查表产物）+ 条目 bullets 双渲染（rendered 不置位）
        lines.extend(_render_limit_basis_block(
            detail.get("limits") or [], detail.get("no_limit_factors") or [],
        ))
        lines.append("")
    if not rendered:
        lines.extend(
            f"- {item}" if isinstance(item, str) else f"- {json.dumps(item, ensure_ascii=False)}"
            for item in items[:20]
        )
    return "\n".join(lines)
