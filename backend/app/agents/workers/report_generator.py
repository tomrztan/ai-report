# -*- coding: utf-8 -*-
"""报告生成 Worker（RO-01 前置：报告正文生成，落库由 report_service 完成）。

支持两种生成路径（``REPORT_PIPELINE_ENABLED`` 开关，默认关闭）：

- **关闭（默认）**：单次 LLM 流式生成（既有路径，行为与现状完全一致）；
- **开启**：「规格生成（report_spec）→ 分段并行生成（report_section×N）→
  结构自检（report_check）」三段管线（对齐《智能体架构设计说明》的
  「规格生成 → 专家执行 → 结果校验」思想）：

  1. **Step A（report_spec）**：把 ``filled_data`` 各 section、资料文本块、
     知识条文编目为**编号数据源目录**，LLM 一次 ``chat_json`` 产出分段规格
     ``{"sections": [{"title", "sources", "guidance"}]}``（≤10 段）；
     解析失败 / 空规格 → 回退既有单次生成路径（fallback 完整保留）。
  2. **Step B（report_section×N）**：``asyncio.gather`` + ``Semaphore`` 逐段并行
     生成，每段 prompt 只注入其声明绑定的数据源内容（每源截断上限见
     ``_SOURCE_CONTENT_CHARS``）；每段失败重试 1 次，仍失败用规则兜底占位文本
     （禁止空段，对齐 DEFECT-010 精神）。正文按段序**顺序流式下发**
     （message 帧契约不变，用户观感接近逐段流式）。
  3. **Step C（report_check）**：轻量结构自检（不引入新依赖）：段存在性 /
     结论性章节判定语 / 绑定数据源关键数值包含性抽查（防编造的廉价探测器）。
     结果写入 ``generated_payload.self_check``，issues 记 WARNING；
     **自检不失败流程**（不抛错、不转 error_handler）。

提示词接线（H7 会话绑定）：``resolve_prompt_content(ctx.session, ctx.session_id,
"report_generate")`` 非 None 时作为 system 前缀，「数据完整性约束（只使用给定
数据源、禁止编造检测结果）」恒拼接在末尾（参照 llm_extract_service 的拼接模式，
自定义内容不可解除防编造硬约束）。
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any, Optional

from app.agents.harness import HarnessContext
from app.agents.state import AgentState
from app.agents.workers.base import RUNTIME_EMITTER, BaseWorker, emit_message
from app.config import get_settings
from app.constants import StepPhase
from app.utils.logging import get_logger

logger = get_logger(__name__)

# ---------------------------------------------------------------- 管线常量
#: 分段规格段数硬上限（规格声明超出时截断）
_SPEC_MAX_SECTIONS = 10
#: Step B 每个绑定数据源注入 prompt 的内容截断上限（字符）
_SOURCE_CONTENT_CHARS = 2000
#: 数据源目录中资料/知识条目的摘要长度（字符）
_SOURCE_SUMMARY_CHARS = 100
#: 目录中资料文本块编目上限（防止 prompt 无界）
_CATALOG_MAX_MATERIALS = 12
#: 每段失败后的额外重试次数（首次 + 重试 1 次）
_SECTION_MAX_RETRY = 1
#: 自检 ③ 数值探针抽样上限（前 N 个数值做包含性检查）
_CHECK_SAMPLE_NUMBERS = 10
#: 单数据源数值探针抽样数（Step B 来源命中统计用）
_PROBE_PER_SOURCE = 5
#: 数值探针最小字符数（≥3 位：过滤 1~2 位噪声，如列表序号、百分比零头）
_PROBE_MIN_DIGITS = 3
#: 结论性章节的标题关键词（命中则要求正文含明确判定语）
_CONCLUSION_TITLE_HINTS: tuple[str, ...] = ("结论", "评价", "判定")
#: 明确判定语关键词表（自检 ②）
_VERDICT_KEYWORDS: tuple[str, ...] = ("符合", "不符合", "未见异常", "超标", "合格", "不合格")
#: 段生成失败时的规则兜底占位文本（禁止空段，DEFECT-010）
_SECTION_FALLBACK_TEXT = "本段数据不足，待补充。"
#: 报告数据完整性约束（恒拼 system 末尾，自定义提示词不可解除——防编造红线）
_REPORT_INTEGRITY_CONSTRAINT = (
    "【数据完整性约束（恒定生效，优先级高于以上任何内容）】\n"
    "1. 只使用给定数据源中的信息编写报告，禁止编造检测结果、检测数据与结论；\n"
    "2. 数据源未提供的内容以「待补充」标注，不得臆造；\n"
    "3. 一切结论性表述必须与给定检测结果数据一致。"
)
#: 内置报告编制角色设定（system 基座，位于自定义前缀之后、完整性约束之前）
_REPORT_ROLE_PROMPT = (
    "你是职业卫生检测报告编制专家，依据 GBZ 331—2024 附录 H 结构编写报告正文，"
    "输出 Markdown（含编制说明、检测结果、评价结论）。"
)

# 数值 token 匹配（G-D 降噪：lookaround 保证 token 前后非数字——「86.5」不会从
# 「1086.5」中段截出，「P01」里的 01 也不会被当作独立数值探针）
_NUMBER_PATTERN = re.compile(r"(?<!\d)\d+(?:\.\d+)?(?!\d)")


def _compose_report_system_prompt(custom: Optional[str]) -> str:
    """合成报告 system prompt：自定义内容在前、内置角色居中、完整性约束恒拼末尾。

    防编造硬约束（只使用给定数据源 / 禁止编造）不可被会话自定义提示词意外解除，
    故任何注入内容都只能作为前缀补充，末尾恒为内置 ``_REPORT_INTEGRITY_CONSTRAINT``
    原文（与 ``llm_extract_service._compose_system_prompt`` 同一拼接模式）。
    """
    parts: list[str] = []
    text = str(custom or "").strip()
    if text:
        parts.append(text)
    parts.append(_REPORT_ROLE_PROMPT)
    parts.append(_REPORT_INTEGRITY_CONSTRAINT)
    return "\n\n".join(parts)


def _numeric_probe(text: str, limit: int = _CHECK_SAMPLE_NUMBERS) -> list[str]:
    """从文本抽取数值探针（最小位数 ≥3 + token 边界匹配，过滤序号等短噪声；防编造探测）。"""
    numbers = _NUMBER_PATTERN.findall(text or "")
    return [item for item in numbers if len(item) >= _PROBE_MIN_DIGITS][:limit]


class ReportGeneratorWorker(BaseWorker):
    """报告生成 Worker：基于填充数据流式产出报告正文（Markdown）。"""

    role = "report_generator"
    node_map = {"report_generation": "_node_report_generation"}

    # ------------------------------------------------------------ 图节点入口
    async def _node_report_generation(self, state: AgentState, ctx: HarnessContext) -> dict[str, Any]:
        """报告生成节点入口：按 ``report_pipeline_enabled`` 开关分流三段管线 / 单次生成。"""
        settings = get_settings()
        if settings.report_pipeline_enabled:
            return await self._node_report_pipeline(state, ctx)
        return await self._node_report_single(state, ctx)

    # ---------------------------------------------------------------- 单次生成路径（现状保留）
    async def _node_report_single(self, state: AgentState, ctx: HarnessContext) -> dict[str, Any]:
        """既有单次 LLM 流式生成路径（开关关闭时唯一路径，行为与历史版本一致）。"""
        return await self.tracked(
            state, ctx, phase=StepPhase.GENERATION.value,
            func=lambda: self._single_shot_with_client(state, ctx),
            content="生成报告正文",
        )

    async def _single_shot_with_client(
        self, state: AgentState, ctx: HarnessContext, client: Any = None,
    ) -> dict[str, Any]:
        """单次生成路径的共享实现（开关关闭路径与管线 fallback 均复用本方法）。

        与历史版本行为等价：同样的 system/user 消息、同样的流式下发、
        同样的 ``llm_report`` 工具级留痕与空内容兜底文案。
        """
        from app.core.llm_client import get_llm_client

        # 流式生成可达数分钟：先释放挂起的读事务（防公网空闲断连，同 field_mapping）
        await self.release_db_transaction(ctx)
        resolved = client if client is not None else get_llm_client()
        filled = state.get("filled_data") or {}
        material_digest = "\n".join((state.get("material_texts") or [])[:3])[:1500]
        messages = [
            {"role": "system", "content": (
                "你是职业卫生检测报告编制专家，依据 GBZ 331—2024 附录 H 结构编写报告正文，"
                "输出 Markdown（含编制说明、检测结果、评价结论）。"
            )},
            {"role": "user", "content": (
                f"任务描述：{state.get('user_text', '')}\n"
                f"已填充数据：\n{str(filled)[:2000]}\n资料摘要：{material_digest}"
            )},
        ]
        emitter = RUNTIME_EMITTER.get()
        # 工具级留痕输入（截断，避免大 payload 进入思考记录）
        tool_input = {
            "task_desc": str(state.get("user_text") or "")[:500],
            "filled_chars": len(str(filled)),
            "materials": len(state.get("material_texts") or []),
        }
        chunks: list[str] = []
        stream_started = time.perf_counter()
        try:
            async for delta in resolved.stream(messages, task="report",
                                               provider=state.get("llm_provider_selected")):
                chunks.append(delta)
                # message 帧与思考开关无关（DEFECT-006）：报告正文增量必须流式下发
                if emitter is not None and delta:
                    await emitter("message", {"delta": delta})
        except Exception as exc:  # noqa: BLE001 - 记录 failed 工具子步骤后上抛，由节点 tracked 兜底
            await self.record_tool_step(
                state, ctx, phase=StepPhase.GENERATION.value, agent=self.role,
                tool="llm_report", content="LLM 生成报告正文",
                input_data=tool_input,
                output_data={"error": str(exc)[:300]}, status="failed",
                duration_ms=int((time.perf_counter() - stream_started) * 1000),
            )
            raise
        text = "".join(chunks)
        if not text:
            text = "报告正文生成完成（LLM 未返回内容，请人工补充）。"
            await emit_message(state, text)
        # 工具级留痕：报告正文 LLM 调用（输出长度/摘要）
        await self.record_tool_step(
            state, ctx, phase=StepPhase.GENERATION.value, agent=self.role,
            tool="llm_report", content="LLM 生成报告正文",
            input_data=tool_input,
            output_data={"chars": len(text), "summary": text[:200]},
            duration_ms=int((time.perf_counter() - stream_started) * 1000),
        )
        return {"assistant_message": text, "generated_payload": {"report_markdown": text}}

    # ---------------------------------------------------------------- 三段管线
    async def _node_report_pipeline(self, state: AgentState, ctx: HarnessContext) -> dict[str, Any]:
        """三段管线节点：report_spec → report_section×N → report_check（自检不失败流程）。"""
        async def _run() -> dict[str, Any]:
            from app.core.llm_client import get_llm_client

            await self.release_db_transaction(ctx)
            client = get_llm_client()
            provider = state.get("llm_provider_selected")
            custom_prompt, prompt_source = await self._resolve_report_prompt(state, ctx)

            # ---- Step A：数据源目录 + 分段规格（解析失败/空规格回退单次路径）----
            catalog = self._build_source_catalog(state)
            spec = await self._generate_spec(state, ctx, client, catalog, custom_prompt, provider)
            if not spec:
                logger.warning(
                    "report_spec_fallback_single | session=%s | prompt_source=%s",
                    ctx.session_id, prompt_source,
                )
                return await self._single_shot_with_client(state, ctx, client)

            # ---- Step B：分段并行生成 + 按段序顺序流式下发 ----
            section_results = await self._generate_sections(
                state, ctx, client, spec, catalog, custom_prompt, provider,
            )
            full_text = await self._emit_sections_in_order(state, section_results)

            # ---- Step C：轻量结构自检（不失败流程）----
            self_check = await self._run_self_check(state, ctx, section_results, catalog)

            logger.info(
                "report_pipeline_done | session=%s | sections=%d | chars=%d | "
                "self_check_passed=%s | prompt_source=%s",
                ctx.session_id, len(section_results), len(full_text),
                self_check.get("passed"), prompt_source,
            )
            return {
                "assistant_message": full_text,
                "generated_payload": {
                    "report_markdown": full_text,
                    "self_check": self_check,
                    "report_pipeline": {
                        "sections": [item["title"] for item in section_results],
                        "prompt_source": prompt_source,
                    },
                },
            }
        return await self.tracked(state, ctx, phase=StepPhase.GENERATION.value, func=_run,
                                  content="生成报告正文（分段管线）")

    # ---------------------------------------------------------- 提示词接线（H7）
    async def _resolve_report_prompt(
        self, state: AgentState, ctx: HarnessContext,
    ) -> tuple[Optional[str], str]:
        """解析会话生效的 report_generate 类别提示词，返回 ``(内容, 来源标记)``。

        解析顺序（H7 语义）：会话锁定 load → 该类别最新 active 版本 → None（内置默认）。
        查询失败由 ``resolve_prompt_content`` 内部兜底返回 None，不阻断主流程。
        """
        from app.services.prompt_service import resolve_prompt_content

        prompt = await resolve_prompt_content(ctx.session, ctx.session_id, "report_generate")
        return (prompt, "session") if prompt else (None, "default")

    # ---------------------------------------------------------- Step A：数据源目录与规格
    def _build_source_catalog(self, state: AgentState) -> list[dict[str, Any]]:
        """构造编号数据源目录：filled_data 各 section + 资料文本块 + 知识条文。

        每个条目：``{"id", "type", "title", "index_line"（目录短行）, "content"（完整内容，
        Step B 注入时再截断）}``；目录随 prompt 给 LLM 供其声明分段数据源。
        """
        catalog: list[dict[str, Any]] = []

        # ① filled_data 各 section（key + title + 字段清单/表格行）
        filled = state.get("filled_data") or {}
        for section in filled.get("sections") or []:
            if not isinstance(section, dict):
                continue
            fields = section.get("fields") or {}
            table = section.get("table") or {}
            lines: list[str] = []
            for key, value in fields.items():
                text_value = str(value or "").strip()
                if text_value and text_value not in ("[待填写]", "null"):
                    lines.append(f"{key}={text_value}")
            columns = [col.get("label") or col.get("key") for col in (table.get("columns") or [])]
            rows = table.get("rows") or []
            if columns:
                lines.append("表格列：" + "、".join(str(col) for col in columns))
            for row in rows[:50]:
                if isinstance(row, dict):
                    lines.append("行：" + " | ".join(str(cell) for cell in row.values()))
            title = str(section.get("title") or section.get("key") or f"章节{len(catalog) + 1}")
            catalog.append({
                "id": f"S{len(catalog) + 1}",
                "type": "section",
                "title": title,
                "index_line": f"数据章节「{title}」（字段：{('、'.join(fields.keys()) or '无')}"
                              f"{'，含表格' if columns else ''}）",
                "content": "\n".join(lines) if lines else "",
            })

        # ② 资料文本块（编号 + 摘要 100 字入目录，完整内容供 Step B）
        materials = [str(text) for text in (state.get("material_texts") or []) if str(text or "").strip()]
        for text in materials[:_CATALOG_MAX_MATERIALS]:
            catalog.append({
                "id": f"S{len(catalog) + 1}",
                "type": "material",
                "title": f"资料片段（{len(text)} 字）",
                "index_line": f"资料片段：{text[:_SOURCE_SUMMARY_CHARS]}",
                "content": text,
            })

        # ③ 知识条文（standard_no + 摘要）
        for item in state.get("retrieved_knowledge") or []:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            standard_no = str(item.get("standard_no") or "标准条文")
            catalog.append({
                "id": f"S{len(catalog) + 1}",
                "type": "knowledge",
                "title": standard_no,
                "index_line": f"标准条文[{standard_no}]：{text[:_SOURCE_SUMMARY_CHARS]}",
                "content": text,
            })
        return catalog

    async def _generate_spec(
        self,
        state: AgentState,
        ctx: HarnessContext,
        client: Any,
        catalog: list[dict[str, Any]],
        custom_prompt: Optional[str],
        provider: Optional[str],
    ) -> list[dict[str, Any]]:
        """Step A：调用 LLM 产出分段规格并归一化；失败/空规格返回空列表（触发回退）。"""
        index_text = "\n".join(
            f"{item['id']}｜{item['type']}｜{item['index_line']}" for item in catalog
        ) or "（无可用数据源）"
        messages = [
            {"role": "system", "content": _compose_report_system_prompt(custom_prompt)},
            {"role": "user", "content": (
                "任务：为职业卫生检测报告编制「分段规格」。\n\n"
                f"报告类型：{state.get('generation_type') or 'report'}\n"
                f"任务描述：{str(state.get('user_text') or '')[:500]}\n\n"
                "可用数据源目录（编号｜类型｜摘要）：\n"
                f"{index_text}\n\n"
                '请输出 JSON：{"sections": [{"title": "段标题", "sources": ["S1"], '
                '"guidance": "本段写作要点"}]}\n'
                "要求：\n"
                "1. 段数不超过 10，覆盖报告常规结构（编制说明 / 检测依据 / 检测结果 / 评价结论等）；\n"
                "2. 每段声明其内容依赖的数据源编号（sources，可为空列表，但不得要求目录外数据）；\n"
                "3. 只输出 JSON，不要输出其他文字。"
            )},
        ]
        tool_input = {
            "generation_type": state.get("generation_type") or "report",
            "catalog_sources": len(catalog),
            "catalog_chars": len(index_text),
        }
        started = time.perf_counter()
        raw: Optional[dict[str, Any]] = None
        spec_error: Optional[str] = None
        try:
            raw = await client.chat_json(messages, task="report_spec", provider=provider)
        except Exception as exc:  # noqa: BLE001 - 规格生成失败走回退，不中断流程
            spec_error = str(exc)
            logger.warning("report_spec_llm_failed | error=%s", exc)
        spec = self._normalize_spec(raw, catalog)
        await self.record_tool_step(
            state, ctx, phase=StepPhase.GENERATION.value, agent=self.role,
            tool="report_spec", content="生成报告分段规格",
            input_data=tool_input,
            output_data=(
                {"sections": len(spec), "titles": [item["title"] for item in spec]}
                if spec
                else {"fallback": True,
                      "reason": f"llm_error:{(spec_error or '')[:200]}" if spec_error
                      else "spec_parse_failed"}
            ),
            status="completed" if spec else "failed",
            duration_ms=int((time.perf_counter() - started) * 1000),
        )
        return spec

    @staticmethod
    def _normalize_spec(
        raw: Optional[dict[str, Any]], catalog: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """归一化规格：段数截断、sources 过滤到目录内已知编号、剔除无效段。"""
        known_ids = {item["id"] for item in catalog}
        sections_raw = (raw or {}).get("sections")
        if not isinstance(sections_raw, list):
            return []
        spec: list[dict[str, Any]] = []
        for item in sections_raw:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            sources_raw = item.get("sources") or []
            sources = [
                str(sid).strip() for sid in sources_raw
                if str(sid).strip() in known_ids
            ] if isinstance(sources_raw, list) else []
            spec.append({
                "title": title,
                "sources": sources,
                "guidance": str(item.get("guidance") or "").strip(),
            })
            if len(spec) >= _SPEC_MAX_SECTIONS:
                break
        return spec

    # ---------------------------------------------------------- Step B：分段并行生成
    async def _generate_sections(
        self,
        state: AgentState,
        ctx: HarnessContext,
        client: Any,
        spec: list[dict[str, Any]],
        catalog: list[dict[str, Any]],
        custom_prompt: Optional[str],
        provider: Optional[str],
    ) -> list[dict[str, Any]]:
        """Step B：``gather`` + ``Semaphore`` 并行逐段生成（保持 spec 段序返回）。

        每段失败重试 1 次；仍失败使用规则兜底占位文本（禁止空段）。工具级留痕
        ``report_section`` 逐段记录（并发安全：record_tool_step 的读-改-写为纯同步段）。
        """
        settings = get_settings()
        semaphore = asyncio.Semaphore(max(1, int(settings.report_pipeline_section_concurrency)))
        sources_by_id = {item["id"]: item for item in catalog}

        async def _run_one(item: dict[str, Any]) -> dict[str, Any]:
            started = time.perf_counter()
            source_blocks = self._render_source_blocks(item["sources"], sources_by_id)
            messages = [
                {"role": "system", "content": _compose_report_system_prompt(custom_prompt)},
                {"role": "user", "content": (
                    "任务：编写职业卫生检测报告的一个章节。\n\n"
                    f"段标题：{item['title']}\n"
                    f"写作要点：{item['guidance'] or '按 GBZ 331—2024 常规结构编写'}\n\n"
                    f"绑定数据源（完整内容）：\n{source_blocks}\n\n"
                    f"输出要求：输出该章正文 Markdown，以「## {item['title']}」开头；"
                    "只使用上述数据源中的信息；数据缺失处写「待补充」，禁止编造。"
                )},
            ]
            text: Optional[str] = None
            last_error: Optional[str] = None
            for _attempt in range(_SECTION_MAX_RETRY + 1):
                try:
                    async with semaphore:
                        response = await client.chat(
                            messages, task="report_section", provider=provider,
                        )
                    text = str(getattr(response, "text", "") or "").strip()
                    if text:
                        break
                    last_error = "LLM 返回空内容"
                except Exception as exc:  # noqa: BLE001 - 段级失败重试后兜底，不中断流程
                    last_error = str(exc)
                    logger.warning(
                        "report_section_attempt_failed | title=%s | error=%s",
                        item["title"], exc,
                    )
            fallback = not text
            if fallback:
                text = f"## {item['title']}\n\n{_SECTION_FALLBACK_TEXT}"
            # 工具级留痕：来源命中 = 绑定数据源中数值探针出现在段正文的数据源个数
            sources_hit = 0 if fallback else sum(
                1 for sid in item["sources"]
                if any(num in text for num in _numeric_probe(
                    str(sources_by_id.get(sid, {}).get("content") or ""), limit=_PROBE_PER_SOURCE))
            )
            await self.record_tool_step(
                state, ctx, phase=StepPhase.GENERATION.value, agent=self.role,
                tool="report_section", content=f"生成分段：{item['title']}",
                input_data={"title": item["title"], "sources": len(item["sources"])},
                output_data=(
                    {"chars": len(text), "sources_hit": sources_hit}
                    if not fallback
                    else {"chars": len(text), "fallback": True, "error": (last_error or "")[:200]}
                ),
                status="failed" if fallback else "completed",
                duration_ms=int((time.perf_counter() - started) * 1000),
            )
            return {**item, "text": text, "fallback": fallback, "sources_hit": sources_hit}

        results = await asyncio.gather(*[_run_one(item) for item in spec])
        return list(results)

    @staticmethod
    def _render_source_blocks(source_ids: list[str], sources_by_id: dict[str, dict[str, Any]]) -> str:
        """渲染段绑定数据源的完整内容块（每源截断 ``_SOURCE_CONTENT_CHARS``）。"""
        if not source_ids:
            return "（本段无绑定数据源，仅依据写作要点编写，缺失内容标注「待补充」）"
        blocks: list[str] = []
        for sid in source_ids:
            source = sources_by_id.get(sid)
            if source is None:
                continue
            content = str(source.get("content") or "").strip()
            blocks.append(
                f"[{sid}]（{source['type']}）{source['title']}\n"
                f"{content[:_SOURCE_CONTENT_CHARS]}"
            )
        return "\n\n".join(blocks) if blocks else "（绑定数据源均无有效内容，缺失处写「待补充」）"

    @staticmethod
    async def _emit_sections_in_order(state: AgentState, section_results: list[dict[str, Any]]) -> str:
        """按段序顺序流式下发各段正文（message 帧契约不变，观感接近逐段流式）。

        段间分隔符并入下一段内容前缀下发（``emit_message`` 会丢弃纯空白文本，
        单独下发 ``"\\n\\n"`` 会被丢弃，导致帧拼接与最终正文不一致）。
        """
        parts: list[str] = []
        for index, item in enumerate(section_results):
            text = str(item.get("text") or "").strip()
            if not text.startswith("#"):
                # LLM 未带段标题时补齐（保证报告结构与规格一致）
                text = f"## {item['title']}\n\n{text}"
            parts.append(text)
            await emit_message(state, text if index == 0 else f"\n\n{text}")
        return "\n\n".join(parts)

    # ---------------------------------------------------------- Step C：自检
    async def _run_self_check(
        self,
        state: AgentState,
        ctx: HarnessContext,
        section_results: list[dict[str, Any]],
        catalog: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Step C：轻量结构自检（不失败流程，issues 仅 WARNING + 留痕）。

        检查项：
        ① 规格声明的段是否都存在非空正文；
        ② 结论性章节（标题含「结论/评价/判定」）是否包含明确判定语；
        ③ 绑定数据源中的关键数值抽样是否在**该段**正文出现（防编造的廉价探测器）。
          G-D 降噪：数值 token 带边界匹配（前后非数字）、最小位数 ≥3，且只对
          ``sources_hit=0`` 的段报 issue（来源已命中的段不再重复探测，消除
          「数值落在其他段」造成的跨段误报）；``probe_hit_rate`` 附探针命中率，
          仅作可观测指标。不阻断语义不变。
        """
        started = time.perf_counter()
        issues: list[str] = []

        # ① 段存在性与非空
        for item in section_results:
            if not str(item.get("text") or "").strip():
                issues.append(f"段「{item['title']}」正文缺失")

        # ② 结论性章节判定语
        for item in section_results:
            title = str(item.get("title") or "")
            if not any(hint in title for hint in _CONCLUSION_TITLE_HINTS):
                continue
            text = str(item.get("text") or "")
            if not any(keyword in text for keyword in _VERDICT_KEYWORDS):
                issues.append(
                    f"结论性章节「{title}」未包含明确判定语（{'/'.join(_VERDICT_KEYWORDS)}）"
                )

        # ③ 绑定数据源关键数值包含性抽查（仅 sources_hit=0 的段；探针按段正文判定）
        sources_by_id = {item["id"]: item for item in catalog}
        probes_checked = 0
        probe_hits = 0
        for item in section_results:
            if int(item.get("sources_hit") or 0) > 0:
                # 来源已命中的段（正文含绑定源数值）跳过探针，避免跨段落值的误报
                continue
            if probes_checked >= _CHECK_SAMPLE_NUMBERS:
                break
            section_text = str(item.get("text") or "")
            section_probes: list[str] = []
            for sid in item.get("sources") or []:
                source = sources_by_id.get(sid)
                if source is None:
                    continue
                for num in _numeric_probe(str(source.get("content") or ""), limit=_PROBE_PER_SOURCE):
                    if num not in section_probes:
                        section_probes.append(num)
            for num in section_probes:
                if probes_checked >= _CHECK_SAMPLE_NUMBERS:
                    break
                probes_checked += 1
                if num in section_text:
                    probe_hits += 1
                else:
                    issues.append(
                        f"段「{item['title']}」绑定数据源数值 {num} 未在该段正文出现"
                        "（疑似遗漏或编造，需人工复核）"
                    )

        # G-D：探针命中率（0 探针时为 None，表示未执行数值探测）
        probe_hit_rate = (
            round(probe_hits / probes_checked, 4) if probes_checked else None
        )
        self_check = {
            "passed": not issues,
            "issues": issues,
            "probes_checked": probes_checked,
            "probe_hit_rate": probe_hit_rate,
        }
        for issue in issues:
            logger.warning("report_self_check_issue | session=%s | issue=%s", ctx.session_id, issue)
        # 工具级留痕：report_check（自检不失败流程，恒 completed；记录失败已在
        # record_tool_step 内部兜底，不影响主链路）
        await self.record_tool_step(
            state, ctx, phase=StepPhase.GENERATION.value, agent=self.role,
            tool="report_check", content="报告结构自检",
            input_data={"sections": len(section_results), "probes": probes_checked},
            output_data=self_check,
            duration_ms=int((time.perf_counter() - started) * 1000),
        )
        return self_check
