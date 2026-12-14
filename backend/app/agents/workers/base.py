# -*- coding: utf-8 -*-
"""Worker 基类（角色分离 + 统一日志 / 异常处理 / 思考记录，需求文档 §8.3）。"""

from __future__ import annotations

import json
import time
import uuid
from abc import ABC
from contextvars import ContextVar
from typing import Any, Awaitable, Callable, Optional

from app.agents.harness import Harness, HarnessContext
from app.constants import StepPhase
from app.agents.state import AgentState
from app.core.metrics import registry
from app.utils.logging import get_logger
from app.utils.masking import mask_payload, mask_text

logger = get_logger(__name__)

# 节点函数签名：async def node(state, ctx) -> partial_state
NodeFunc = Callable[[AgentState, HarnessContext], Awaitable[dict[str, Any]]]

# 工具级子步骤留痕的截断口径（detail 整体 4000 字符，input/output 各自先截断）
_TOOL_FIELD_CHARS = 1800
_TOOL_DETAIL_CHARS = 4000
_TOOL_DEEP_CHARS = 300
_TOOL_MAX_ITEMS = 50


def _truncate_str(value: str, limit: int) -> str:
    """字符串截断（超限追加截断标记，便于排查）。"""
    return value if len(value) <= limit else value[:limit] + f"…（截断，共 {len(value)} 字符）"


def _deep_truncate(value: Any, limit: int = _TOOL_FIELD_CHARS) -> Any:
    """递归截断工具输入/输出负载：字符串按 limit 截断，容器限项数，未知类型 str 兜底。

    保证后续 ``json.dumps`` 产出的 detail 始终为合法 JSON（不做文本硬切，避免破坏结构）。
    """
    if value is None or isinstance(value, (int, float, bool)):
        return value
    if isinstance(value, str):
        return _truncate_str(value, limit)
    if isinstance(value, dict):
        return {
            _truncate_str(str(key), limit): _deep_truncate(item, limit)
            for key, item in list(value.items())[:_TOOL_MAX_ITEMS]
        }
    if isinstance(value, (list, tuple, set)):
        return [
            _deep_truncate(item, limit) for item in list(value)[:_TOOL_MAX_ITEMS]
        ]
    return _truncate_str(str(value), limit)


def is_knowledge_qa_fastpath(state: AgentState) -> bool:
    """知识/技术问答快速通道判定（2026-10-24，用户需求）。

    满足以下全部条件时，网关层短路表单填报管线（模板解析/字段映射/填充/校验不再
    空跑），知识检索（知识库 + GraphRAG 图谱扩展）重排后直接生成回答：
    - 开关 ``KNOWLEDGE_QA_FASTPATH_ENABLED`` 开启（默认开）；
    - 意图为知识问答类（``generation_type=other``，含无模板表单意图在模板解析节点的
      既有降级）；
    - 未选模板且无上传/挂载资料（有资料仍走表单填报管线，资料可支撑字段抽取）。

    知识库与知识图谱对所有用户开放调用与问答；租户级管控为后续演进，此处不挂门控。
    graph 条件边与知识检索节点（重排判定）共用本函数，避免口径分叉。
    """
    from app.config import get_settings
    from app.constants import GenerationType

    if not get_settings().knowledge_qa_fastpath_enabled:
        return False
    if state.get("templates") or state.get("uploaded_files"):
        return False
    return (state.get("generation_type") or "") == GenerationType.OTHER.value


def build_tool_detail(
    *,
    agent: str,
    tool: str,
    input_data: Any = None,
    output_data: Any = None,
    status: str = "completed",
    duration_ms: Optional[int] = None,
) -> str:
    """构造工具级子步骤 detail（JSON 字符串；先脱敏 → 再字段级截断 → 整体超限二次收紧）。

    R6 红线（G5 集中收口）：身份证号/手机号/银行卡号与敏感键名（password/token/
    api_key 等）在进入思考链前统一脱敏。**顺序必须是先脱敏后截断**——先截断会把
    号码切成两段导致正则漏掩（半截明文号码残留 detail）。
    """
    payload: dict[str, Any] = {
        "agent": agent,
        "tool": tool,
        "input": _deep_truncate(mask_payload(input_data)),
        "output": _deep_truncate(mask_payload(output_data)),
        "status": status,
    }
    if duration_ms is not None:
        payload["duration_ms"] = duration_ms
    text = json.dumps(payload, ensure_ascii=False, default=str)
    if len(text) > _TOOL_DETAIL_CHARS:
        # 二次收紧（项数多时逐字段截断仍可能超限）：降级为短摘要，保证 detail 始终是合法 JSON
        payload["input"] = _truncate_str(mask_text(str(input_data)), 200)
        payload["output"] = _truncate_str(mask_text(str(output_data)), 200)
        text = json.dumps(payload, ensure_ascii=False, default=str)
    return text[:_TOOL_DETAIL_CHARS]


class BaseWorker(ABC):
    """Agent Worker 基类：封装日志、指标、异常兜底与思考记录。"""

    #: Worker 角色标识（agent_teams.workers[].role）
    role: str = "base"
    #: 该 Worker 承担的状态图节点名 → 方法名
    node_map: dict[str, str] = {}

    def __init__(self) -> None:
        self.harness = Harness()  # Harness 实例（输入/工具/输出约束）

    @property
    def name(self) -> str:
        return self.__class__.__name__

    def nodes(self) -> dict[str, NodeFunc]:
        """导出节点函数（图构建期调用）。"""
        exported: dict[str, NodeFunc] = {}
        for node_name, method_name in self.node_map.items():
            exported[node_name] = getattr(self, method_name)
        return exported

    async def release_db_transaction(self, ctx: HarnessContext) -> None:
        """长耗时 LLM 调用前结束挂起的读事务（防公网空闲断连 → invalid transaction）。

        真机 PG 走公网链路，field_mapping / 报告生成等多批次 LLM 调用可达数分钟：
        事务挂起期间连接被网络设备掐断，后续同会话语句报
        ``Can't reconnect until invalid transaction is rolled back``。此前的操作
        均为只读读取，commit 无副作用；``expire_on_commit=False`` 保证已加载实例
        不失效；commit 后连接归还池，下次取用由引擎 ``pool_pre_ping`` 自动重建。
        commit 失败（连接已断等）时回滚重置会话状态，不阻断主流程。
        """
        try:
            if ctx.session.in_transaction():
                await ctx.session.commit()
                logger.debug("session_transaction_released_before_llm | session=%s", ctx.session_id)
        except Exception:  # noqa: BLE001 —— 连接已断等场景回滚重置，交由后续语句重连
            logger.warning("session_release_before_llm_failed | session=%s", ctx.session_id, exc_info=True)
            try:
                await ctx.session.rollback()
            except Exception:  # noqa: BLE001 —— 连接级失效时 rollback 也可能失败，交由引擎重建
                logger.warning("session_rollback_after_release_failed | session=%s", ctx.session_id)

    async def tracked(
        self,
        state: AgentState,
        ctx: HarnessContext,
        *,
        phase: str,
        content: str,
        func: Callable[[], Awaitable[dict[str, Any]]],
        detail: Optional[str] = None,
        emit: bool = True,
        agent: Optional[str] = None,
        tool: Optional[str] = None,
    ) -> dict[str, Any]:
        """执行节点并记录思考过程（running → completed/failed）、指标与异常兜底。

        Returns:
            节点产出（partial state）；异常时返回 ``{"error": ...}`` 且不抛出，
            由 ``form_validation`` 条件路由进入 ``error_handler``。
        """
        started = time.perf_counter()
        result: dict[str, Any] = {}
        status = "completed"
        try:
            result = await func()
        except Exception as exc:  # noqa: BLE001 - 错误路径即主路径（§8.2 原则 6）
            status = "failed"
            logger.exception("worker_node_failed | worker=%s | phase=%s", self.name, phase)
            # 保留业务错误码（AppException.code），供图收尾时映射契约错误码下发 error 帧（DEFECT-007）
            error_code = int(getattr(exc, "code", 0) or 0)
            result = {"error": str(exc), "error_code": error_code or None}
            try:
                # G6：失败路径埋点兜底——记录失败步骤的目标仍要尽量达成（失败步骤
                # 优先于无记录），但 emitter/落库异常不得吞掉原业务异常与错误码语义
                await self._record_thinking(
                    state, ctx, phase=phase, content=content,
                    status="failed", started=started,
                    detail=str(exc), emit=emit, agent=agent, tool=tool,
                )
            except Exception:  # noqa: BLE001 - 埋点失败仅告警不上抛（对齐 record_tool_step 模式）
                logger.warning("tracked_failure_record_failed | worker=%s | phase=%s",
                               self.name, phase, exc_info=True)
            registry.inc("agent_calls_total", {"agent_type": self.role, "status": "failed"})
            return result
        duration_ms = int((time.perf_counter() - started) * 1000)
        try:
            await self._record_thinking(
                state, ctx, phase=phase, content=content, status="completed",
                started=started, detail=detail, emit=emit, agent=agent, tool=tool,
            )
        except Exception:  # noqa: BLE001 - 成功路径埋点失败同样不吞业务结果
            logger.warning("tracked_success_record_failed | worker=%s | phase=%s",
                           self.name, phase, exc_info=True)
        registry.inc("agent_calls_total", {"agent_type": self.role, "status": "success"})
        logger.info("worker_node_done | worker=%s | phase=%s | duration_ms=%d", self.name, phase, duration_ms)
        return result

    async def tracked_tool(
        self,
        state: AgentState,
        ctx: HarnessContext,
        *,
        phase: str,
        agent: str,
        tool: str,
        content: str,
        func: Callable[[], Awaitable[Any]],
        input_data: Any = None,
        output_mapper: Optional[Callable[[Any], Any]] = None,
        emit: bool = True,
    ) -> Any:
        """包装一次工具/LLM 调用并记录工具级子步骤（执行后按结果记 completed/failed）。

        与 ``tracked`` 的区别：记录的是「每个工具的输入输出」子步骤（step_content 形如
        ``调用工具：{中文名} ({tool})``，detail 为含 input/output/status 的 JSON），
        step_phase 沿用父节点阶段；执行异常时记录 failed 子步骤后**原样上抛**，
        由节点级 ``tracked`` 捕获兜底。

        Args:
            output_mapper: 可选，把工具返回值投影为可序列化的输出摘要（如 ORM 行 → dict）。
        """
        started = time.perf_counter()
        try:
            output = await func()
        except Exception as exc:  # noqa: BLE001 - 记录 failed 子步骤后原样上抛（异常路径即主路径）
            duration_ms = int((time.perf_counter() - started) * 1000)
            logger.warning("tool_step_failed | agent=%s | tool=%s | duration_ms=%d | error=%s",
                           agent, tool, duration_ms, exc)
            await self.record_tool_step(
                state, ctx, phase=phase, agent=agent, tool=tool, content=content,
                input_data=input_data, output_data={"error": str(exc)[:500]},
                status="failed", duration_ms=duration_ms, emit=emit,
            )
            raise
        duration_ms = int((time.perf_counter() - started) * 1000)
        try:
            projected = output_mapper(output) if output_mapper is not None else output
        except Exception:  # noqa: BLE001 - 输出投影失败不影响主链路，降级记类型摘要
            projected = f"<{type(output).__name__}>"
            logger.warning("tool_step_output_projection_failed | tool=%s", tool, exc_info=True)
        await self.record_tool_step(
            state, ctx, phase=phase, agent=agent, tool=tool, content=content,
            input_data=input_data, output_data=projected,
            status="completed", duration_ms=duration_ms, emit=emit,
        )
        return output

    async def record_tool_step(
        self,
        state: AgentState,
        ctx: HarnessContext,
        *,
        phase: str,
        agent: str,
        tool: str,
        content: str,
        input_data: Any = None,
        output_data: Any = None,
        status: str = "completed",
        duration_ms: Optional[int] = None,
        emit: bool = True,
    ) -> None:
        """直接记录一条工具级子步骤（「先执行后才知道输出」等简单场景使用）。

        step_content 形如 ``调用工具：{中文名} ({tool})``；detail 为 JSON 字符串
        （含 agent/tool/input/output/status/duration_ms，先递归脱敏再截断——整体
        4000 字符，input/output 各自 ~1800 字符，G5/R6 红线在 build_tool_detail
        集中收口）。记录失败只告警，不影响主链路。
        """
        try:
            detail = build_tool_detail(
                agent=agent, tool=tool, input_data=input_data,
                output_data=output_data, status=status, duration_ms=duration_ms,
            )
            started = time.perf_counter()
            await self._record_thinking(
                state, ctx, phase=phase, content=f"调用工具：{content} ({tool})",
                status=status, started=started, detail=detail, emit=emit,
                agent=agent, tool=tool, duration_ms=duration_ms,
            )
            logger.debug("tool_step_recorded | agent=%s | tool=%s | status=%s", agent, tool, status)
        except Exception:  # noqa: BLE001 - 埋点失败不得影响主链路
            logger.warning("record_tool_step_failed | tool=%s", tool, exc_info=True)

    async def _record_thinking(
        self,
        state: AgentState,
        ctx: HarnessContext,
        *,
        phase: str,
        content: str,
        status: str,
        started: float,
        detail: Optional[str] = None,
        emit: bool = True,
        agent: Optional[str] = None,
        tool: Optional[str] = None,
        duration_ms: Optional[int] = None,
    ) -> None:
        """写思考记录（thinking_enabled=true 时）并推送 SSE thinking 帧。

        ``agent`` / ``tool`` 为工具级子步骤的增量可选字段（节点级步骤不传，保持既有帧
        结构不变）；``duration_ms`` 允许调用方直接给定（工具步骤执行前已单独计时）。

        G5 脱敏收口：所有节点级步骤的 ``content``（如 intent 阶段的 user_text 摘录）与
        ``detail``（含 llm_analysis 的 prompt 摘录、异常文本等）在此统一过
        ``mask_text``（身份证/手机号/银行卡号），**先脱敏后截断**，防止截断把号码
        切断导致漏掩；已掩码文本再次过正则幂等（无连续数字段可命中）。
        """
        from app.constants import StepPhase

        elapsed = duration_ms if duration_ms is not None else int((time.perf_counter() - started) * 1000)
        seq = len(state.get("thinking_steps") or [])
        phase_value = phase if phase in [item.value for item in StepPhase] else StepPhase.OTHER.value
        step = {
            "record_id": uuid.uuid4().hex,
            "step_seq": seq,
            "step_phase": phase_value,
            "step_content": mask_text(content)[:500],
            "detail": mask_text(detail or "")[:4000],
            "status": status,
            "duration_ms": elapsed,
        }
        if agent:
            step["agent"] = agent
        if tool:
            step["tool"] = tool
        # 读-改-写保持纯同步段（先落 state 再 await 发射）：
        # 并发批次工具步骤（asyncio.gather 上报）依赖此段无 await 保证顺序 append 不丢步
        steps = list(state.get("thinking_steps") or [])
        steps.append(step)
        # 通过 state 传递（LangGraph reducer 合并），由 graph 持久化
        state["thinking_steps"] = steps

        if emit and state.get("thinking_enabled"):
            emitter = RUNTIME_EMITTER.get()
            if emitter is not None:
                await emitter("thinking", step)
        # 推理链阶段顺序由图结构（build_graph 的边定义）保证；此处仅记录首阶段便于排障
        if len(steps) == 1:
            logger.debug("thinking_chain_started | phase=%s", phase_value)


#: SSE 事件发射器（运行时注入；Graph/Worker 通过 ContextVar 读取）
RUNTIME_EMITTER: ContextVar[Optional[Callable[[str, dict[str, Any]], Awaitable[None]]]] = ContextVar(
    "agent_runtime_emitter", default=None
)


#: LLM task 标识 → (思考链 phase, agent 角色, 中文标签)；未登记 task 归 OTHER 原样展示
_LLM_TASK_PHASE_MAP: dict[str, tuple[str, str, str]] = {
    "intent": (StepPhase.INTENT_RECOGNITION.value, "form_filler", "意图识别"),
    "field_mapping": (StepPhase.FIELD_MAPPING.value, "form_filler", "字段抽取"),
    "analysis": (StepPhase.GENERATION.value, "form_filler", "分析生成"),
    "report": (StepPhase.GENERATION.value, "report_generator", "报告生成"),
    "report_spec": (StepPhase.GENERATION.value, "report_generator", "报告规格生成"),
    "report_section": (StepPhase.GENERATION.value, "report_generator", "报告分段生成"),
    "audit": (StepPhase.OTHER.value, "auditor", "审校"),
    "data_analysis": (StepPhase.OTHER.value, "report_generator", "数据分析"),
    "query_rewrite": (StepPhase.KNOWLEDGE_RETRIEVAL.value, "knowledge_retriever", "查询改写"),
    "standard_compare": (StepPhase.OTHER.value, "form_filler", "标准对比"),
}


async def record_llm_reasoning_step(
    state: AgentState,
    ctx: HarnessContext,
    *,
    task: str,
    provider: str,
    model: str,
    reasoning: str,
    duration_ms: Optional[int] = None,
) -> None:
    """把 LLM 模型自身的思考文本记录为思考链步骤并推 SSE thinking 帧。

    2026-12-04 用户需求：页面前端思考过程要体现大模型的真实推理内容（deepseek/
    GLM 思考模式 ``reasoning_content``），而非只有「调用工具：X」级别的服务调用笼统
    步骤。由 ``LLM_REASONING_SINK``（llm_client ContextVar 钩子）在 agent 图运行
    期间触发；detail=思考原文（``_record_thinking`` 统一脱敏 + 4000 截断，前端按
    纯文本 ``<pre>`` 渲染）。无 worker 实例依赖（图运行时以 state/ctx 直调）。
    """
    from app.constants import StepPhase

    phase, agent, label = _LLM_TASK_PHASE_MAP.get(
        str(task or ""), (StepPhase.OTHER.value, "", str(task or "generic"))
    )
    recorder = BaseWorker()
    step_kwargs: dict[str, Any] = {"tool": "llm_thinking"}
    if agent:
        step_kwargs["agent"] = agent
    await recorder._record_thinking(  # noqa: SLF001 - 同包内复用既定收口
        state, ctx,
        phase=phase,
        content=f"模型思考（{label}）",
        status="completed",
        started=time.perf_counter(),
        detail=reasoning,
        emit=True,
        duration_ms=duration_ms,
        **step_kwargs,
    )
    logger.debug(
        "llm_reasoning_step_recorded | task=%s | provider=%s | chars=%d",
        task, provider, len(reasoning),
    )


def make_llm_reasoning_sink(
    state: AgentState, ctx: HarnessContext
) -> Callable[[dict[str, Any]], Awaitable[None]]:
    """构造模型思考 sink（``AgentGraph.run`` 运行期安装到 ``LLM_REASONING_SINK``）。

    闭包捕获本轮图的 state/ctx；LLM 客户端每次成功调用且有思考输出时触发，
    经 ``record_llm_reasoning_step`` 落思考链步骤 + SSE thinking 帧。
    """

    async def _sink(payload: dict[str, Any]) -> None:
        await record_llm_reasoning_step(
            state, ctx,
            task=str(payload.get("task") or ""),
            provider=str(payload.get("provider") or ""),
            model=str(payload.get("model") or ""),
            reasoning=str(payload.get("reasoning") or ""),
            duration_ms=payload.get("duration_ms"),
        )

    return _sink


async def emit_message(state: AgentState, message: str, *, chunk_size: int = 160) -> None:
    """把正文以 ``message`` 帧增量下发（SSE，契约 §2.1）。

    message 帧承载前端 Markdown 流式渲染的正文，**与思考过程开关无关**（DEFECT-006）：
    ``thinking`` 开关只控制 ``thinking`` 帧是否下发。
    """
    text = message or ""
    if not text.strip():
        return
    emitter = RUNTIME_EMITTER.get()
    if emitter is None:
        return
    for start in range(0, len(text), chunk_size):
        await emitter("message", {"delta": text[start:start + chunk_size]})
