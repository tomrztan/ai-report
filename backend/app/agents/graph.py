# -*- coding: utf-8 -*-
"""Agent 状态图（需求文档 §9.1 / §9.2，LangGraph 状态机 + 检查点持久化）。

节点链（与契约 §2.1 SSE 事件顺序一致，v6.0 §9.2 推理链裁定：validation 先于 generation，
校验失败不产出预览）::

    intent_recognition → template_parsing
        ├─(有上传资料)→ file_parsing ─────────────┐
        ├─(无资料)────→ knowledge_retrieval ──────┤
        └──────────────────────────────────────→ field_mapping
        → data_filling → form_validation
        ├─(通过+补抽目标+开关开启+轮次未尽)→ field_refine ──→ data_filling（重抽闭环）
        ├─(通过)→ form_generation ─┬─(form)──→ confidence_evaluation → review_routing
        │                          └─(report)→ report_generation ──┘
        │            ├─ auto_approve / sampling_review → auto_approve ─┐
        │            └─ manual_review ─────────────→ manual_review ────┤
        └─(失败)→ error_handler（多 Agent 失败降级单 Agent 后接续）──────┤
                                                                → finalize → END

自校验-定向重抽循环（field_refine，QL-04 起默认开启 ``field_refine_enabled``）：校验结构一致
通过但仍有「必填缺失 / 类型非法 / 证据 unverified（QL-01 重抽候选）/ 修复后仍结构违规（QL-02）」
四类标量目标时，定向 LLM 补抽（只补目标字段、禁止编造，补抽值走 QL-01 证据链），
补到或轮次耗尽（``field_refine_max_rounds`` 硬上限）后回到既有生成路径。

实现说明：节点函数与边（含条件边）在 :class:`GraphSpec` 中显式声明；
执行器优先桥接到 LangGraph（``langgraph`` 可用时），否则使用内置顺序执行器，
两者共享同一套节点实现与检查点语义（检查点写入 ``conversations.context.checkpoint``，
失败恢复是**接续**而非回滚）。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.harness import HARNESS, HarnessContext
from app.agents.state import AgentState, new_state
from app.agents.workers import (
    AuditorWorker,
    FormFillerWorker,
    KnowledgeRetrieverWorker,
    ReportGeneratorWorker,
)
from app.agents.workers.base import (
    RUNTIME_EMITTER,
    is_knowledge_qa_fastpath,
    make_llm_reasoning_sink,
)
from app.core.llm_client import LLM_REASONING_SINK
from app.agents.workers.form_filler import refine_targets_pending
from app.agents.workers.team_leader import TeamLeaderWorker
from app.config import get_settings
from app.constants import ErrorCode, StepPhase
from app.core.errors import AppException
from app.models import Conversation
from app.utils.logging import get_logger, log_calls

logger = get_logger(__name__)

Emitter = Callable[[str, dict[str, Any]], Awaitable[None]]

#: 节点级致命错误码（出现时向前端下发 error 帧而非静默降级产出空结果，见契约 §2.1）
FATAL_WORKER_ERROR_CODES: tuple[int, ...] = (
    int(ErrorCode.LLM_UNAVAILABLE),          # 50002
    int(ErrorCode.MATERIAL_PARSE_FAILED),    # 50003
    int(ErrorCode.VECTOR_DB_UNAVAILABLE),    # 50301
    int(ErrorCode.INTERNAL_ERROR),           # 50001
)

# ---------------------------------------------------------------- 检查点接续策略（架构符合度审计 A2+A6）
#: 恢复节点白名单·入口侧节点：仅消费请求参数（user_text/messages/template_ids/
#: uploaded_files），不依赖任何上游节点写入的中间 state 产物，可从全新 state 直接接续。
#: - intent_recognition：入口节点（意图识别）；
#: - template_parsing：仅消费 template_ids（加载产物 templates/template_schema 由
#:   本节点写回 state，接续后下游齐备）。
CHECKPOINT_RESUME_ENTRY_NODES: frozenset[str] = frozenset({"intent_recognition", "template_parsing"})
#: 恢复节点白名单·仅限无模板会话（知识问答快速通道）：knowledge_retrieval 本身只消费
#: 请求参数，但其下游 field_mapping 依赖 template_parsing 产出的 state["templates"]——
#: 有模板的表单链路从该节点接续会丢失模板产物，必须回落入口重跑；无模板（QA 快速
#: 通道）时下游 form_generation 不依赖模板产物，允许接续。
CHECKPOINT_RESUME_QA_ONLY_NODES: frozenset[str] = frozenset({"knowledge_retrieval"})


def resolve_checkpoint_resume(
    saved: dict[str, Any],
    *,
    request_template_ids: Optional[list[str]] = None,
    request_material_ids: Optional[list[str]] = None,
    session_template_ids: Optional[list[str]] = None,
) -> tuple[dict[str, Any], str, str]:
    """判定续跑请求能否从会话遗留检查点接续（架构符合度审计 A2+A6 修复）。

    判定规则（按序）：

    1. 无检查点或已到收尾节点（``_finalize``）→ ``none``（现状语义：正常收尾已清点）；
    2. **冲突检测**：续跑请求显式携带 template_ids/material_ids 且与检查点记录不一致
       → ``conflict``（丢弃检查点从入口重跑——「显式提供放弃检查点」语义：参数变更=新任务）；
    3. **一致性校验**（A2 最小状态负载）：检查点携带 template_ids 且与本次会话生效
       模板（请求显式值优先，否则会话上下文留存值）不一致 → ``fallback``（上下文漂移）；
    4. **恢复节点白名单**（A6）：仅无上游中间 state 依赖的入口侧节点允许接续；
       ``field_mapping`` 及之后的节点依赖 template_outputs/filled_data 等中间产物，
       checkpoint 未携带这些负载，接续等于凭空续跑 → ``fallback`` 回落入口重跑。

    Args:
        saved: 会话遗留检查点（``conversations.context.checkpoint``）。
        request_template_ids: 本次请求显式携带的模板 ID 清单（未携带为 ``None``）。
        request_material_ids: 本次请求显式携带的资料 ID 清单（未携带为 ``None``）。
        session_template_ids: 本次会话生效模板清单（请求显式值优先，否则会话上下文
            留存值；无法判定时传 ``None`` 跳过一致性校验）。

    Returns:
        ``(生效检查点, 处置动作, 原因说明)``；动作 ∈ {none, resume, fallback, conflict}。
        非 resume 动作时检查点为空 dict（从入口节点重跑）。
    """
    node = saved.get("node")
    if not node or node == "_finalize":
        return {}, "none", "no_pending_checkpoint"
    # 检查点记录的模板/资料清单（兼容旧版仅存 template_id 单值的检查点结构）
    cp_template_ids = [
        tid for tid in (
            saved.get("template_ids")
            or ([saved.get("template_id")] if saved.get("template_id") else [])
        ) if tid
    ]
    cp_material_ids = [mid for mid in (saved.get("material_ids") or []) if mid]
    # 2) 冲突检测：显式提供参数即声明新任务（集合语义比较，顺序无关）
    if request_template_ids and cp_template_ids and sorted(request_template_ids) != sorted(cp_template_ids):
        return {}, "conflict", "template_ids_mismatch"
    if request_material_ids and cp_material_ids and sorted(request_material_ids) != sorted(cp_material_ids):
        return {}, "conflict", "material_ids_mismatch"
    # 3) 一致性校验：会话当前生效模板与检查点记录漂移 → 回落入口重跑
    if cp_template_ids and session_template_ids is not None:
        if sorted(session_template_ids) != sorted(cp_template_ids):
            return {}, "fallback", "session_template_drift"
    # 4) 恢复节点白名单：入口侧节点直接放行；knowledge_retrieval 仅无模板且本次
    #    未显式挂资料时安全（否则下游 field_mapping 依赖 template_parsing 模板产物）
    if node in CHECKPOINT_RESUME_ENTRY_NODES:
        return saved, "resume", "whitelisted_entry_node"
    if node in CHECKPOINT_RESUME_QA_ONLY_NODES and not cp_template_ids and not request_material_ids:
        return saved, "resume", "whitelisted_qa_node"
    return {}, "fallback", "node_depends_on_intermediate_state"


@dataclass
class GraphSpec:
    """状态图规格：节点 + 边 + 条件边（可映射到 LangGraph 或内置执行器）。"""

    entry: str
    nodes: dict[str, Callable[[AgentState, HarnessContext], Awaitable[dict[str, Any]]]]
    edges: dict[str, str] = field(default_factory=dict)
    conditional_edges: dict[str, Callable[[AgentState], str]] = field(default_factory=dict)
    end_nodes: set[str] = field(default_factory=set)

    def next_node(self, current: str, state: AgentState) -> Optional[str]:
        """解析当前节点的后继节点（条件边优先）。"""
        if current in self.conditional_edges:
            target = self.conditional_edges[current](state)
            return None if target in self.end_nodes or target == "END" else target
        return self.edges.get(current)


def build_graph(*, with_report_node: bool = False) -> GraphSpec:
    """构建 Agent 状态图（节点实现由各 Worker 提供，角色分离）。"""
    team_leader = TeamLeaderWorker()
    form_filler = FormFillerWorker()
    auditor = AuditorWorker()
    retriever = KnowledgeRetrieverWorker()
    reporter = ReportGeneratorWorker()

    nodes: dict[str, Callable[[AgentState, HarnessContext], Awaitable[dict[str, Any]]]] = {}
    nodes.update(team_leader.nodes())
    nodes.update(form_filler.nodes())
    nodes.update(retriever.nodes())
    if with_report_node:
        nodes.update(reporter.nodes())
    nodes.update(auditor.nodes())
    nodes["error_handler"] = _node_error_handler
    nodes["_finalize"] = _node_finalize

    def _after_intent_recognition(state: AgentState) -> str:
        # 知识问答快速通道（2026-10-24）：知识/技术问答且无模板无资料时跳过模板解析，
        # 直接进知识检索（知识库 + GraphRAG）重排后生成回答
        if is_knowledge_qa_fastpath(state):
            return "knowledge_retrieval"
        return "template_parsing"

    def _after_template_parsing(state: AgentState) -> str:
        if state.get("uploaded_files"):
            return "file_parsing"
        return "knowledge_retrieval"

    def _after_knowledge_retrieval(state: AgentState) -> str:
        # 快速通道：检索重排完成即生成回答，不进字段映射/填充/校验（表单管线空跑）
        if is_knowledge_qa_fastpath(state):
            return "form_generation"
        return "field_mapping"

    def _after_form_generation(state: AgentState) -> str:
        if (state.get("generation_type") or "form") == "report" and with_report_node:
            return "report_generation"
        return "confidence_evaluation"

    def _after_validation(state: AgentState) -> str:
        # v6.0 §9.2 裁定：校验先于生成——失败不产出预览，直接进错误处理
        #（结构不一致硬失败，field_refine 不介入）
        if state.get("compliance_status") != "pass":
            return "error_handler"
        # 自校验-定向重抽循环（QL-04 起默认开启）：开关开启 + 存在待补目标
        #（必填缺失/类型非法/unverified 候选/修复后仍违规，经 refine_targets_pending
        # 合并判定）+ 轮次未耗尽 → field_refine；其余保持既有路径进生成。
        # FILL_LOOP（2026-10-09 P0）：轮次上限提升到 fill_loop_max_rounds（触发源清单
        # 由 field_refine 节点内扩展，条件边只管轮次与开关）
        settings = get_settings()
        max_rounds = (
            int(settings.fill_loop_max_rounds)
            if settings.fill_loop_enabled
            else int(settings.field_refine_max_rounds)
        )
        if (
            settings.field_refine_enabled
            and int(state.get("refine_attempts") or 0) < max(max_rounds, 0)
            and refine_targets_pending(state)
        ):
            return "field_refine"
        return "form_generation"

    def _after_review_routing(state: AgentState) -> str:
        return "auto_approve" if state.get("review_strategy") == "auto_approve" else "manual_review"

    return GraphSpec(
        entry="intent_recognition",
        nodes=nodes,
        edges={
            "intent_recognition": "template_parsing",
            "file_parsing": "field_mapping",
            "knowledge_retrieval": "field_mapping",  # 默认边；快速通道经条件边直连 form_generation
            "field_mapping": "data_filling",
            "data_filling": "form_validation",
            # 自校验-定向重抽闭环：补抽到值后重走「填充 → 校验」（轮次硬上限由
            # 条件边 refine_attempts 判定保证，不会死循环）
            "field_refine": "data_filling",
            "report_generation": "confidence_evaluation",
            "confidence_evaluation": "review_routing",
            "auto_approve": "_finalize",
            "manual_review": "_finalize",
        },
        conditional_edges={
            "intent_recognition": _after_intent_recognition,
            "knowledge_retrieval": _after_knowledge_retrieval,
            "template_parsing": _after_template_parsing,
            "form_generation": _after_form_generation,
            "form_validation": _after_validation,
            "review_routing": _after_review_routing,
        },
        end_nodes={"_finalize", "END"},
    )


def to_langgraph(spec: GraphSpec, state_type: type) -> Any:
    """将 GraphSpec 桥接为 LangGraph StateGraph（langgraph 未安装时返回 ``None``）。

    路由语义与内置执行器（``AgentGraph.run`` 循环）对齐：每个节点挂**统一条件路由**，
    下一跳由包装节点（``AgentGraph._wrap_langgraph_node``）按内置循环同款逻辑计算
    （error → error_handler、``__next__`` 提示优先、否则按 spec 边/条件边解析），经
    ``state["_lg_next"]`` 标记传递，``END`` 收尾。

    说明：静态 ``add_edge`` 无法表达「任意节点失败 → error_handler 接续」与「多 Agent
    降级后 ``__next__`` 重定向」两类运行期路由——原实现硬加 ``error_handler → END``
    静态边会把降级接续路径截断为立即终止（违反「恢复是接续而非回滚」），已移除。
    节点必须经 ``_langgraph_wrapped_spec`` 包装后传入（裸节点不写路由标记会立即 END）。
    """
    try:
        from langgraph.graph import END, StateGraph
    except ImportError:
        logger.info("langgraph_not_installed | fallback_to_builtin_executor")
        return None
    workflow = StateGraph(state_type)
    for name, func in spec.nodes.items():
        workflow.add_node(name, func)
    workflow.set_entry_point(spec.entry)
    for name in spec.nodes:
        # 条件边必须覆盖全部可能的返回值（各路由返回节点名或 END），
        # 缺失映射在 langgraph 下会运行期报错（DEFECT-017）
        mapping: dict[str, Any] = {node: node for node in spec.nodes}
        mapping["END"] = END
        workflow.add_conditional_edges(name, _make_langgraph_router(), mapping)
    return workflow


def _make_langgraph_router() -> Callable[[Any], str]:
    """构造节点统一路由器：读取包装节点写入的下一跳标记（无标记 → END）。"""

    def _route(state: Any) -> str:
        return str((state or {}).get("_lg_next") or "END")

    return _route


# ---------------------------------------------------------------- 内置执行器
class AgentGraph:
    """Agent 图执行器：内置顺序执行 + 检查点持久化 + 事件下发 + 落库。"""

    def __init__(self, spec: Optional[GraphSpec] = None, *, with_report_node: bool = False) -> None:
        self.spec = spec or build_graph(with_report_node=with_report_node)

    @property
    def node_names(self) -> list[str]:
        """节点清单（测试与可观测使用）。"""
        return list(self.spec.nodes.keys())

    @log_calls
    async def run(
        self,
        state: AgentState,
        ctx: HarnessContext,
        *,
        emitter: Optional[Emitter] = None,
        start_node: Optional[str] = None,
    ) -> AgentState:
        """执行状态图。

        Args:
            state: 初始状态。
            ctx: Harness 上下文（含 DB 会话）。
            emitter: SSE 事件回调（session/thinking/message/result/error/done）。
            start_node: 起始节点（检查点恢复时指定，默认取 ``state["checkpoint"]["node"]``）。
        """
        token = RUNTIME_EMITTER.set(emitter)
        # 模型思考 sink（2026-12-04）：本轮图内所有 LLM 调用的 reasoning_content 经
        # llm_thinking 工具步骤透出（思考链 + SSE），与发射器同生命周期安装/复位
        reasoning_token = LLM_REASONING_SINK.set(make_llm_reasoning_sink(state, ctx))
        started = time.perf_counter()
        node_name = start_node or (state.get("checkpoint") or {}).get("node") or self.spec.entry
        try:
            # A3 LangGraph 桥接：开关开启且库可用时走原生执行器（相同节点实现/检查点/
            # 事件语义）；开关关闭或任何前置失败返回 None，内置循环保持逐字节现状。
            lg_app = self._prepare_langgraph_executor(node_name, ctx)
            if lg_app is not None:
                await self._execute_langgraph(lg_app, state)
                # 原生图已整体执行完毕：置空起始节点跳过内置循环，直接走公共收尾
                node_name = None
            while node_name and node_name not in ("END",):
                if node_name in self.spec.end_nodes and node_name != "_finalize":
                    break
                node_func = self.spec.nodes.get(node_name)
                if node_func is None:
                    logger.error("graph_node_missing | node=%s", node_name)
                    break
                await self._save_checkpoint(state, ctx, node_name)
                try:
                    partial = await node_func(state, ctx)
                except AppException as exc:
                    partial = {"error": exc.message, "error_code": int(exc.code)}
                except Exception as exc:  # noqa: BLE001 - 节点异常统一进入 error_handler
                    logger.exception("graph_node_exception | node=%s", node_name)
                    partial = {"error": str(exc)}
                state.update(partial)
                next_hint = partial.get("__next__")
                if partial.get("error") and node_name not in ("error_handler", "_node_error_handler"):
                    state.setdefault("worker_errors", []).append({
                        "node": node_name,
                        "error": str(partial["error"]),
                        "code": int(partial["error_code"]) if partial.get("error_code") else None,
                    })
                    node_name = "error_handler"
                    continue
                if node_name == "_finalize" and not next_hint:
                    break
                node_name = next_hint or self.spec.next_node(node_name, state)
            duration_ms = int((time.perf_counter() - started) * 1000)
            if state.get("result_id"):
                # 正常收尾：清除检查点，下一轮对话从入口节点重新开始（DEFECT-011）
                await self._clear_checkpoint(state, ctx)
            else:
                # 未产出结果（致命错误被 finalize 捕获或流程中断）→ 保留检查点供接续
                logger.warning(
                    "graph_run_without_result | session=%s | checkpoint_node=%s",
                    state.get("session_id"), (state.get("checkpoint") or {}).get("node"),
                )
            if emitter is not None:
                await emitter("done", {
                    "session_id": state.get("session_id"),
                    "trace_id": ctx.trace_id,
                    "duration_ms": duration_ms,
                })
            logger.info(
                "graph_run_finished | session=%s | duration_ms=%d | score=%s | strategy=%s",
                state.get("session_id"), duration_ms, state.get("confidence_score"), state.get("review_strategy"),
            )
            return state
        finally:
            RUNTIME_EMITTER.reset(token)
            LLM_REASONING_SINK.reset(reasoning_token)

    async def _save_checkpoint(self, state: AgentState, ctx: HarnessContext, node_name: str) -> None:
        """检查点持久化（每步执行前写入 ``conversations.context.checkpoint``，失败可接续）。

        A2 最小状态负载（架构符合度审计）：除节点指针外增存 ``template_ids`` /
        ``material_ids`` 轻量标量清单，供续跑请求做冲突检测与一致性校验
        （``resolve_checkpoint_resume``）；**不**携带 filled_data 级大负载
        （控制会话 JSONB 体积，架构未要求中间产物入检查点）。
        """
        state["checkpoint"] = {
            "node": node_name,
            "step_seq": len(state.get("thinking_steps") or []),
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "template_id": state.get("template_id"),
            "task_id": state.get("task_id"),
            "template_ids": list(state.get("template_ids") or []),
            "material_ids": list(state.get("uploaded_files") or []),
        }
        try:
            conversation = (
                await ctx.session.execute(
                    select(Conversation).where(Conversation.session_id == ctx.session_id)
                )
            ).scalar_one_or_none()
            if conversation is not None:
                context = dict(conversation.context or {})
                context["checkpoint"] = state["checkpoint"]
                conversation.context = context
                await ctx.session.flush()
        except Exception as exc:  # noqa: BLE001 - 检查点失败不阻断执行
            logger.warning("checkpoint_save_failed | session=%s | error=%s", ctx.session_id, exc)

    async def _clear_checkpoint(self, state: AgentState, ctx: HarnessContext) -> None:
        """图正常走完后清除检查点（下次对话从入口重新开始；仅失败中断时才续跑）。"""
        state["checkpoint"] = {}
        try:
            conversation = (
                await ctx.session.execute(
                    select(Conversation).where(Conversation.session_id == ctx.session_id)
                )
            ).scalar_one_or_none()
            if conversation is not None and (conversation.context or {}).get("checkpoint"):
                context = dict(conversation.context or {})
                context["checkpoint"] = {}
                conversation.context = context
                await ctx.session.flush()
        except Exception as exc:  # noqa: BLE001 - 清理失败不影响本轮结果
            logger.warning("checkpoint_clear_failed | session=%s | error=%s", ctx.session_id, exc)

    # ---------------------------------------------------------------- LangGraph 原生执行桥接（架构符合度审计 A3）
    def _prepare_langgraph_executor(self, node_name: Optional[str], ctx: HarnessContext) -> Optional[Any]:
        """构建 LangGraph 原生执行器（``LANGGRAPH_BRIDGE_ENABLED=true`` 时）。

        任何前置失败（开关关闭 / 检查点接续中途起步 / langgraph 库未安装 / 构建
        异常）均返回 ``None`` 回退内置执行器——回退发生在**执行开始之前**，无副作用，
        内置路径行为与开关关闭逐字节一致。

        Args:
            node_name: 本次执行起始节点（检查点接续时非入口节点不支持原生执行，
                回退内置——恢复白名单/冲突检测语义由入口侧统一承载）。
            ctx: Harness 上下文（包装节点经闭包捕获，承担检查点保存等职责）。

        Returns:
            编译后的 LangGraph 可执行图；``None`` 表示使用内置执行器。
        """
        settings = get_settings()
        if not bool(getattr(settings, "langgraph_bridge_enabled", False)):
            return None
        if node_name and node_name != self.spec.entry:
            logger.warning(
                "langgraph_checkpoint_resume_unsupported | node=%s | fallback=builtin", node_name,
            )
            return None
        workflow = to_langgraph(self._langgraph_wrapped_spec(ctx), AgentState)
        if workflow is None:
            logger.warning(
                "langgraph_unavailable_fallback_builtin | entry=%s", self.spec.entry,
            )
            return None
        try:
            return workflow.compile()
        except Exception as exc:  # noqa: BLE001 - 构建失败回退内置（尚未开始执行，无副作用）
            logger.warning("langgraph_compile_failed_fallback_builtin | error=%s", exc)
            return None

    async def _execute_langgraph(self, app: Any, state: AgentState) -> None:
        """以 LangGraph 原生语义执行整图（astream 收集节点更新并回写 state）。

        执行期异常**不回退内置重跑**（节点已有副作用，重跑会重复 LLM 调用/落库），
        直接上抛由调用方（路由层 ``_run_graph``）转为 error 帧，与内置执行器
        致命错误路径同语义。
        """
        final: dict[str, Any] = dict(state)
        async for chunk in app.astream(dict(final), config={"recursion_limit": 64}):
            for update in chunk.values():
                if isinstance(update, dict):
                    final.update(update)
        state.update(final)
        logger.info("langgraph_execution_done | state_keys=%d", len(final))

    def _langgraph_wrapped_spec(self, ctx: HarnessContext) -> GraphSpec:
        """为 LangGraph 原生执行包装节点规格（边/条件边结构与原 spec 完全一致）。

        把内置执行循环承担的职责下沉到节点内（检查点保存、异常捕获、worker_errors
        登记、下一跳路由标记计算），保证 LangGraph 路径与内置执行器语义一致
        （失败恢复是接续而非回滚，§1.2 原则 7）。
        """
        wrapped: dict[str, Callable[[AgentState, HarnessContext], Awaitable[dict[str, Any]]]] = {
            name: self._wrap_langgraph_node(self.spec, name, func, ctx)
            for name, func in self.spec.nodes.items()
        }
        return GraphSpec(
            entry=self.spec.entry,
            nodes=wrapped,
            edges=self.spec.edges,
            conditional_edges=self.spec.conditional_edges,
            end_nodes=self.spec.end_nodes,
        )

    def _wrap_langgraph_node(
        self, spec: GraphSpec, name: str, func: Callable[[AgentState, HarnessContext], Awaitable[dict[str, Any]]],
        ctx: HarnessContext,
    ) -> Callable[[AgentState], Awaitable[dict[str, Any]]]:
        """包装单个节点为 LangGraph 节点（LangGraph 节点签名仅收 state，ctx 闭包捕获）。

        - 执行前写检查点（与内置循环同语义，失败中断可接续）；
        - 异常捕获口径与内置循环一致（AppException → error partial；其余异常同）；
        - 返回**全量状态**：worker 存在原地写 state 的中间产物（不入返回值），
          必须整体同步到 LangGraph 通道，否则下游节点丢失上游产物；
        - 下一跳标记 ``_lg_next`` 按内置循环逻辑计算；``__next__`` 提示消费后即清除
          （内置语义：提示只对紧随的路由决策生效一次，防泄漏到后续节点）。
        """

        async def _node(node_state: AgentState) -> dict[str, Any]:
            await self._save_checkpoint(node_state, ctx, name)
            try:
                partial = await func(node_state, ctx)
            except AppException as exc:
                partial = {"error": exc.message, "error_code": int(exc.code)}
            except Exception as exc:  # noqa: BLE001 - 节点异常统一进入 error_handler
                logger.exception("graph_node_exception | node=%s", name)
                partial = {"error": str(exc)}
            node_state.update(partial)
            hint = partial.get("__next__")
            if partial.get("error") and name not in ("error_handler", "_node_error_handler"):
                node_state.setdefault("worker_errors", []).append({
                    "node": name,
                    "error": str(partial["error"]),
                    "code": int(partial["error_code"]) if partial.get("error_code") else None,
                })
                next_node: Optional[str] = "error_handler"
            elif name == "_finalize" and not hint:
                next_node = None
            else:
                next_node = hint or spec.next_node(name, node_state)
            node_state["_lg_next"] = next_node or "END"
            node_state.pop("__next__", None)
            return dict(node_state)

        return _node


# ---------------------------------------------------------------- 汇总节点
async def _node_finalize(state: AgentState, ctx: HarnessContext) -> dict[str, Any]:
    """落库节点：ai_results + thinking_records + 审核留痕 + 会话消息 + 任务状态推进，并下发 result 帧。

    存在致命节点错误（LLM/解析/向量库不可用）时不再落库，改为下发 error 帧（DEFECT-007）。
    多模板批量（AG-02）：逐模板独立落库 ``ai_results``，SSE 下发**单一聚合 result 帧**
    （顶层字段 = 首个结果，新增 ``results`` 数组携带各模板完整事件）——前端按帧替换语义
    天然兼容，单模板路径不加 ``results`` 键保持向后兼容。
    """
    from app.constants import GenerationType
    from app.services.form_generation_service import get_template, persist_state_result

    emitter = RUNTIME_EMITTER.get()
    fatal = _fatal_errors(state)
    if fatal and emitter is not None:
        await emitter("error", {
            "code": int(fatal[-1]["code"] or int(ErrorCode.INTERNAL_ERROR)),
            "message": str(fatal[-1].get("error") or "节点执行失败")[:300],
            "node": fatal[-1].get("node"),
            "session_id": state.get("session_id"),
            "trace_id": ctx.trace_id,
        })
        logger.error(
            "graph_run_failed | session=%s | node=%s | code=%s",
            state.get("session_id"), fatal[-1].get("node"), fatal[-1]["code"],
        )
        # 注意：不写 "error" 键，避免被 run 循环再次路由进 error_handler 造成重复收尾
        return {"result_id": None, "result_payload": None, "fatal": True}

    session_id = state.get("session_id")
    generation_type = state.get("generation_type") or GenerationType.FORM.value
    task_row = None
    if state.get("task_id"):
        from app.services.detection_task_service import get_task

        try:
            task_row = await get_task(ctx.session, state["task_id"])
        except AppException:
            task_row = None

    # ---- 多模板批量分支：逐模板独立落库 + 聚合 result 帧 ----
    outputs = [
        out for out in (state.get("template_outputs") or [])
        if isinstance(out, dict) and out.get("schema")
    ]
    if len(outputs) > 1 and generation_type == GenerationType.FORM.value:
        events: list[dict[str, Any]] = []
        for index, out in enumerate(outputs):
            template_row = None
            try:
                template_row = await get_template(ctx.session, str(out.get("template_id") or ""))
            except AppException:
                logger.warning(
                    "multi_finalize_template_missing | session=%s | template_id=%s",
                    session_id, out.get("template_id"),
                )
                continue
            payload = await persist_state_result(
                ctx.session,
                state=state,
                ctx=ctx,
                template_row=template_row,
                task_row=task_row,
                result_overrides={
                    "filled_data": out.get("filled_data"),
                    "empty_fields": out.get("empty_fields"),
                    "confidence_score": out.get("confidence_score"),
                    "confidence_details": out.get("confidence_details"),
                    "review_strategy": out.get("review_strategy"),
                    "review_status": out.get("review_status"),
                    # 填报来源统计（历史填报复用批次）：逐模板独立透传（None 被过滤）
                    "fill_sources": out.get("fill_sources"),
                },
                # 会话消息与思考记录仅首个模板写入（正文已为各模板合并预览，避免重复）
                append_message=(index == 0),
                include_thinking=(index == 0),
            )
            events.append(payload["event"])
        if events:
            aggregate = dict(events[0])
            aggregate["results"] = events
            if emitter is not None:
                await emitter("result", aggregate)
            logger.info(
                "multi_finalize_done | session=%s | results=%d", session_id, len(events),
            )
            await _record_memory_outcome(state, ctx)
            return {"result_id": events[0]["result_id"], "result_payload": aggregate}
        logger.error("multi_finalize_empty | session=%s", session_id)
        # 全部模板获取失败（异常兜底）→ 继续走单模板路径产出兜底结果

    template_row = None
    if state.get("template_id"):
        try:
            template_row = await get_template(ctx.session, state["template_id"])
        except AppException:
            template_row = None

    payload = await persist_state_result(
        ctx.session,
        state=state,
        ctx=ctx,
        template_row=template_row,
        task_row=task_row,
    )
    if emitter is not None:
        await emitter("result", payload["event"])
    await _record_memory_outcome(state, ctx)
    return {"result_id": payload["result_id"], "result_payload": payload["event"]}


def _fatal_errors(state: AgentState) -> list[dict[str, Any]]:
    """提取状态中的致命节点错误（DEFECT-007：LLM/解析/向量库不可用需显式暴露）。"""
    return [
        item for item in (state.get("worker_errors") or [])
        if int(item.get("code") or 0) in FATAL_WORKER_ERROR_CODES
    ]


async def _record_memory_outcome(state: AgentState, ctx: HarnessContext) -> None:
    """finalize 记忆写入（智能体架构对齐阶段 2 · 上下文记忆管理）。

    结果落库后写交互摘要 + 任务状态 + 「记住…」偏好捕获（memory_manager Agent）；
    ``MEMORY_CONTEXT_ENABLED=false`` 或写入失败时不影响结果下发（worker 内部兜底）。
    """
    try:
        from app.agents.workers.memory_manager import MemoryManagerWorker

        await MemoryManagerWorker().record_outcome(state, ctx)
    except Exception as exc:  # noqa: BLE001 - 记忆写入绝不阻断结果链路（双保险）
        logger.warning("finalize_memory_outcome_failed | session=%s | error=%s",
                       state.get("session_id"), exc)


async def _node_error_handler(state: AgentState, ctx: HarnessContext) -> dict[str, Any]:
    """错误处理节点（§8.2 原则 6/7：错误路径即主路径，恢复是接续而非回滚）。

    - 多 Agent 模式下首次失败 → 降级单 Agent，按规则式路径接续（不回滚已完成步骤）；
    - 已降级或无法恢复 → 记录错误并结束（返回 error 事件）。
    """
    from app.config import get_settings

    settings = get_settings()
    node = (state.get("checkpoint") or {}).get("node", "unknown")
    if state.get("agent_mode") == "multi" and settings.agent_multi_agent_enabled:
        from app.agents.workers.team_leader import TeamLeaderWorker

        state.update(TeamLeaderWorker.degrade_to_single_agent(state, f"node:{node} failed"))
        # 规则式接续：重新执行数据填充（不依赖 LLM），随后回到校验节点
        try:
            filler = FormFillerWorker()
            partial: dict[str, Any] = {}
            if state.get("template_schema"):
                partial.update(await filler._node_data_filling(state, ctx))
            partial["__next__"] = "form_validation"
            return partial
        except Exception as exc:  # noqa: BLE001 - 降级仍失败则终止
            logger.exception("single_agent_recovery_failed | session=%s", state.get("session_id"))
            return {"error": f"降级恢复失败：{exc}", "__next__": "_finalize"}
    # 已降级或无法恢复 → 显式收尾（finalize 统一下发 error/result 帧，避免流程静默中断）
    return {"__next__": "_finalize"}


def new_agent_state(**kwargs: Any) -> AgentState:
    """构造初始状态（供路由层使用）。"""
    settings = get_settings()
    kwargs.setdefault("thinking_enabled", settings.thinking_mode_default)
    return new_state(**kwargs)


def phase_label(phase: str) -> str:
    """思考阶段中文名（前端折叠态展示）。"""
    labels = {
        StepPhase.INTENT_RECOGNITION.value: "意图识别",
        StepPhase.TEMPLATE_MATCHING.value: "模板解析",
        StepPhase.KNOWLEDGE_RETRIEVAL.value: "资料与知识解析",
        StepPhase.FIELD_MAPPING.value: "字段映射",
        StepPhase.DATA_FILLING.value: "数据填充",
        StepPhase.VALIDATION.value: "校验",
        StepPhase.GENERATION.value: "生成",
    }
    return labels.get(phase, phase)
