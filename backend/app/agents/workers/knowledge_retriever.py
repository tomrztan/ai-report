# -*- coding: utf-8 -*-
"""知识检索 Worker（DR-04 标准检索 / RAG 上下文增强）。"""

from __future__ import annotations

from typing import Any, Optional

from app.agents.harness import HarnessContext
from app.agents.state import AgentState
from app.agents.workers.base import BaseWorker, is_knowledge_qa_fastpath
from app.config import get_settings
from app.constants import StepPhase
from app.utils.logging import get_logger

logger = get_logger(__name__)

#: 意图检索策略（阶段三批次②）：按 generation_type 产出检索参数组合（纯 dict
#: 策略表，不建新框架；路由只影响检索通道开关/数量，不改生成路由）。
#:
#: 收敛现状口径（2026-11 阶段三核实；审查 G1 裁定收口）：
#: - 标准 top_k 恒等 ``settings.vector_top_k`` 原值（默认 5 与现状相等；用户显式
#:   调小配置时尊重用户配置，不做 max(_, 5) 下限覆盖）；
#: - 资料片段召回现状 = ``MATERIAL_VECTOR_ENABLED`` 开启时全意图合并（top_k 同
#:   vector_top_k）；仅 report 意图关（报告走资料目录与既定三段管线，不靠向量召回）；
#: - GraphRAG 图扩展开关沿用 ``GRAPH_RAG_ENABLED`` 现状口径（全意图一致）；
#: - 开关 ``RETRIEVAL_STRATEGY_ENABLED=false`` 时整体回改动前现状：标准 top_k/
#:   资料通道/图扩展全部恒等配置原值，且节点不记录 retrieval_route 思考链步骤。


def retrieval_strategy(
    generation_type: Optional[str],
    *,
    vector_top_k: int,
    material_vector_enabled: bool,
    graph_rag_enabled: bool,
    strategy_enabled: bool = True,
) -> dict[str, Any]:
    """按意图产出检索参数组合（纯函数；思考链 ``retrieval_route`` 留痕消费）。

    Args:
        generation_type: 意图类型（None/未知按 form 现状口径处理）。
        vector_top_k: 配置基线（``settings.vector_top_k``，恒等原值不做下限覆盖）。
        material_vector_enabled: 资料片段向量召回全局开关。
        graph_rag_enabled: GraphRAG 图邻域扩展开关。
        strategy_enabled: 策略路由总开关（false = 回改动前现状，参数恒等配置）。

    Returns:
        ``{intent, standard_top_k, material_enabled, material_top_k, graph_expand}``。
    """
    intent = str(generation_type or "form")
    if not strategy_enabled:
        # 关闭态：全部通道参数恒等配置原值（与改动前现状逐字节一致）
        return {
            "intent": intent,
            "standard_top_k": vector_top_k,
            "material_enabled": material_vector_enabled,
            "material_top_k": vector_top_k,
            "graph_expand": graph_rag_enabled,
        }
    return {
        "intent": intent,
        "standard_top_k": vector_top_k,
        # report 意图关资料片段召回（报告条文走资料目录/cataLog 与标准知识，不靠向量召回）
        "material_enabled": material_vector_enabled and intent != "report",
        "material_top_k": vector_top_k,
        "graph_expand": graph_rag_enabled,
    }


def _rerank_hits(hits: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    """确定性重排（公共函数）：向量相似度（按最高分归一）× 0.7 + 查询词二元覆盖度 × 0.3。

    零依赖、零 LLM：对查询取去重字符二元组（bigram）统计每条条文文本的覆盖率，
    与归一化检索分线性加权后降序排序；返回新列表（不修改入参元素，仅加 rerank 键）。

    消费方（2026-11 资料向量化批次③统一收口）：
    - 知识问答快速通道（knowledge_qa_fastpath，既有行为）；
    - 资料片段向量召回开启时的主链路合并结果（``MATERIAL_VECTOR_ENABLED=true``，
      含标准知识主链路召回；开关关闭时主链路不重排 = 现状）。
    """
    bigrams = {query[i:i + 2] for i in range(max(len(query) - 1, 0))} - {"", " ", "  "}
    max_score = max((float(h.get("score") or 0.0) for h in hits), default=0.0) or 1.0

    def _rank(hit: dict[str, Any]) -> float:
        text = str(hit.get("text") or "")
        coverage = (
            sum(1 for bg in bigrams if bg in text) / len(bigrams) if bigrams else 0.0
        )
        similarity = float(hit.get("score") or 0.0) / max_score
        return 0.7 * similarity + 0.3 * coverage

    ranked = [dict(hit, rerank=round(_rank(hit), 4)) for hit in hits]
    ranked.sort(key=lambda h: float(h.get("rerank") or 0.0), reverse=True)
    return ranked


class KnowledgeRetrieverWorker(BaseWorker):
    """知识检索 Worker：标准知识库 RAG 检索（top-k 默认 5）。"""

    role = "knowledge_retriever"
    node_map = {"knowledge_retrieval": "_node_knowledge_retrieval"}

    async def _node_knowledge_retrieval(self, state: AgentState, ctx: HarnessContext) -> dict[str, Any]:
        """检索与用户描述相关的标准条文（降级安全：失败不阻断主链路）。

        工具级留痕：``knowledge_search`` 子步骤（关键词/top_k → 命中条文摘要）。
        """
        async def _run() -> dict[str, Any]:
            from app.services.standard_service import (
                load_related_standard_context,
                load_standard_context,
            )

            settings = get_settings()
            raw_query = (state.get("user_text") or "")[:200]
            # 意图检索策略路由（阶段三批次②）：思考链 retrieval_route 留痕（intent/参数）；
            # 开关关闭时不记录该步骤且参数恒等配置原值（审查 G1 关闭态裁定）
            strategy = retrieval_strategy(
                state.get("generation_type"),
                vector_top_k=settings.vector_top_k,
                material_vector_enabled=settings.material_vector_enabled,
                graph_rag_enabled=settings.graph_rag_enabled,
                strategy_enabled=settings.retrieval_strategy_enabled,
            )
            if settings.retrieval_strategy_enabled:
                await self.record_tool_step(
                    state, ctx, phase=StepPhase.KNOWLEDGE_RETRIEVAL.value, agent=self.role,
                    tool="retrieval_route", content="检索策略路由",
                    input_data={"generation_type": strategy["intent"]},
                    output_data=strategy,
                )
            # 检索查询改写/扩展（阶段三批次①）：确定性扩展默认开（语义术语命中 +
            # 单位归一）；LLM 改写默认关。两开关均关闭时查询与原文逐字节一致且不
            # 留 query_rewrite 思考链步骤（关闭态与现状逐字节一致）。
            from app.services.query_rewrite_service import rewrite_query

            rewrite = await rewrite_query(
                ctx.session, raw_query, provider=state.get("llm_provider_selected")
            )
            keyword = rewrite["expanded_query"]
            if rewrite["source"] != "disabled":
                await self.record_tool_step(
                    state, ctx, phase=StepPhase.KNOWLEDGE_RETRIEVAL.value, agent=self.role,
                    tool="query_rewrite", content="检索查询改写",
                    input_data={"query": raw_query},
                    output_data={"expanded_query": keyword[:200],
                                 "expansion_terms": rewrite["expansion_terms"],
                                 "source": rewrite["source"]},
                )
            hits = await load_standard_context(ctx.session, keyword, top_k=strategy["standard_top_k"])
            # GraphRAG 图邻域扩展（2026-10-10）：命中标准 → Neo4j REGULATES 邻域 →
            # 关联标准代表性条文并入上下文（降级安全：图不可达/无关联零扩展）
            expanded_docs: list[dict[str, Any]] = []
            if strategy["graph_expand"] and hits:
                try:
                    seed_nos = list(dict.fromkeys(
                        str(hit.get("standard_no") or "") for hit in hits if hit.get("standard_no")
                    ))
                    extra_hits, expanded_docs = await load_related_standard_context(
                        ctx.session, seed_standard_nos=seed_nos, keyword=keyword,
                        per_standard=2, max_docs=2,
                    )
                    if extra_hits:
                        hits = [*hits, *extra_hits]
                except Exception as exc:  # noqa: BLE001 - 图扩展失败不阻断检索主链路
                    logger.warning("knowledge_graph_expand_failed | error=%s", exc)
            # 工具级留痕：检索输入与命中条文摘要（text 截断 120）
            await self.record_tool_step(
                state, ctx, phase=StepPhase.KNOWLEDGE_RETRIEVAL.value, agent=self.role,
                tool="knowledge_search", content="标准知识检索",
                input_data={"keyword": keyword, "top_k": strategy["standard_top_k"],
                            "graph_rag": settings.graph_rag_enabled},
                output_data=[
                    {"standard_no": hit.get("standard_no"), "score": hit.get("score"),
                     "source": hit.get("source") or "vector",
                     "text": str(hit.get("text") or "")[:120]}
                    for hit in hits
                ],
            )
            # 资料片段向量召回（R-04 资料侧，2026-11 批次②）：租户过滤必传，命中
            # 片段含邻居上下文回捞（批次④）；失败/无召回仅 DEBUG，不阻断标准检索。
            # 填报主链路「显式挂载资料直查 DB」不变——此处是**增量**知识上下文。
            material_hits: list[dict[str, Any]] = []
            if strategy["material_enabled"]:
                try:
                    from app.services.material_vector_service import (
                        resolve_tenant_id,
                        search_material_fragments,
                    )

                    material_hits = await search_material_fragments(
                        ctx.session, keyword, tenant_id=resolve_tenant_id(),
                        top_k=strategy["material_top_k"],
                    )
                except Exception as exc:  # noqa: BLE001 - 资料召回失败降级为仅标准检索
                    logger.warning("material_vector_search_failed | error=%s", exc)
                if material_hits:
                    hits = [*material_hits, *hits]
                    await self.record_tool_step(
                        state, ctx, phase=StepPhase.KNOWLEDGE_RETRIEVAL.value, agent=self.role,
                        tool="material_vector_search", content="资料片段向量召回",
                        input_data={"query": keyword[:120], "top_k": strategy["material_top_k"],
                                    "tenant_filter": True},
                        output_data=[
                            {"material_id": hit.get("material_id"), "score": hit.get("score"),
                             "file_name": hit.get("file_name"),
                             "text": str(hit.get("text") or "")[:120]}
                            for hit in material_hits[:8]
                        ],
                    )
            if expanded_docs:
                await self.record_tool_step(
                    state, ctx, phase=StepPhase.KNOWLEDGE_RETRIEVAL.value, agent=self.role,
                    tool="graph_expand", content="GraphRAG 图邻域扩展",
                    input_data={"seed_standard_nos": list(dict.fromkeys(
                        str(h.get("standard_no") or "") for h in hits if h.get("standard_no")))},
                    output_data={"related_standards": expanded_docs},
                )
            # 确定性重排（2026-10-24 快速通道 + 2026-11 资料召回批次③统一收口）：
            # 向量相似度分（按命中最高分归一）与查询词覆盖度按 0.7/0.3 融合排序，让
            # 最相关条文/片段进入生成上下文头部。开关关闭且非快速通道时不重排（现状）。
            if (is_knowledge_qa_fastpath(state) or settings.material_vector_enabled) and hits:
                hits = _rerank_hits(hits, keyword)
                await self.record_tool_step(
                    state, ctx, phase=StepPhase.KNOWLEDGE_RETRIEVAL.value, agent=self.role,
                    tool="knowledge_rerank", content="知识条文重排",
                    input_data={"query": keyword[:120], "candidates": len(hits)},
                    output_data=[
                        {"standard_no": hit.get("standard_no"), "score": hit.get("score"),
                         "source": hit.get("source") or "vector",
                         "text": str(hit.get("text") or "")[:120]}
                        for hit in hits[:8]
                    ],
                )
            knowledge = [
                {"standard_no": hit.get("standard_no"), "score": hit.get("score"),
                 "text": hit.get("text"),
                 **({"source": "graph_expand", "via_forms": hit.get("via_forms") or []}
                    if hit.get("source") == "graph_expand" else {}),
                 **({"source": "material_fragment", "material_id": hit.get("material_id"),
                     "file_name": hit.get("file_name"), "chunk_index": hit.get("chunk_index")}
                    if hit.get("source") == "material_fragment" else {})}
                for hit in hits
            ]
            return {
                "parsed_content": {**(state.get("parsed_content") or {}), "knowledge": knowledge},
                "retrieved_knowledge": knowledge,
            }
        return await self.tracked(state, ctx, phase=StepPhase.KNOWLEDGE_RETRIEVAL.value, func=_run,
                                  content="检索标准知识库", emit=True)
