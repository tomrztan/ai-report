# -*- coding: utf-8 -*-
"""AI-05 多标准对比评价 / AI-06 异常数据分析（Agent 图 generation 节点扩展分支）。

与契约 §3.1 的对应关系：
- ``standard_compare``：限值**必须**取自 :mod:`app.services.standard_compare_service` 的查表结果
  （LLM 不得编造，限值数据作为上下文注入并要求引用），LLM 仅生成 ``llm_conclusion`` 与差异说明；
- ``data_analysis``：异常由 :mod:`app.services.data_analysis_service` 的统计规则识别，
  LLM 仅输出原因分析与处理建议；
- 两类结果均落 ``ai_results``（含置信度四维明细、三级路由、trace_id），
  思考过程走既有 Harness 推理链（``thinking_records`` / ``thinking`` 帧）。
"""

from __future__ import annotations

import re
from typing import Any, Optional

from app.agents.harness import HarnessContext
from app.agents.state import AgentState
from app.agents.workers.base import BaseWorker
from app.constants import StepPhase
from app.core.errors import LLMUnavailableError
from app.core.tenant import apply_tenant_filter
from app.utils.logging import get_logger

logger = get_logger(__name__)

#: 允许的标准体系别名（用户口径 → standard_limits 枚举）
SYSTEM_ALIASES: dict[str, str] = {
    "GBZ": "GBZ", "国标": "GBZ", "国内": "GBZ",
    "NIOSH": "NIOSH",
    "OSHA": "OSHA",
    "ACGIH": "ACGIH",
    "EN": "EN", "欧盟": "EN",
}

#: 用户文本中的标准体系识别
_SYSTEM_PATTERN = re.compile(r"(GBZ|NIOSH|OSHA|ACGIH|EN|国标|国内|欧盟)", re.IGNORECASE)

#: 物质识别：常见危害因素词表 + CAS 号
COMMON_SUBSTANCES: tuple[str, ...] = (
    "苯", "甲苯", "二甲苯", "一氧化碳", "硫化氢", "二氧化碳", "氨", "甲醛", "甲醇", "丙酮",
    "电焊烟尘", "砂轮磨尘", "矽尘", "煤尘", "水泥粉尘", "噪声", "高温", "手传振动",
    "三氯乙烯", "氯乙烯", "正己烷", "铅", "锰及其化合物", "臭氧", "氮氧化物",
)
_CAS_PATTERN = re.compile(r"\b\d{2,7}-\d{2}-\d\b")

#: 越限判定口径说明（供 LLM 上下文与展示）
VERDICT_LABEL = {"compliant": "符合", "exceed": "超标"}


def extract_substance(text: str) -> Optional[str]:
    """从用户文本中识别危害因素（优先 CAS 号，其次词表命中）。"""
    cas = _CAS_PATTERN.search(text or "")
    if cas:
        return cas.group(0)
    for substance in COMMON_SUBSTANCES:
        if substance in (text or ""):
            return substance
    return None


def extract_systems(text: str) -> Optional[list[str]]:
    """从用户文本中识别参与对比的标准体系（未识别返回 None，使用默认五体系）。"""
    found = [SYSTEM_ALIASES[item.upper()] for item in _SYSTEM_PATTERN.findall(text or "")]
    ordered = list(dict.fromkeys(found))
    return ordered or None


# ---------------------------------------------------------------- AI-05
async def build_standard_compare(
    worker: BaseWorker, state: AgentState, ctx: HarnessContext
) -> dict[str, Any]:
    """AI-05：查表对比 + LLM 评价结论（落 ai_results 附置信度）。"""
    from app.services import standard_compare_service
    from app.services.confidence_service import ConfidenceService

    text = str(state.get("user_text") or "")
    overrides = dict(state.get("overrides") or {})
    substance = str(overrides.get("substance") or extract_substance(text) or "").strip()
    systems = [str(item).upper() for item in (overrides.get("systems") or [])] or extract_systems(text)
    exposure_value = _optional_float(overrides.get("exposure_value"))
    exposure_unit = overrides.get("exposure_unit")

    # G4 延续：必填输入缺失不中断对话链路，产出引导性载荷并把置信度压到人工审核区间
    if not substance:
        return _guidance_payload(
            generation_type="standard_compare",
            hint="未能从消息中识别危害因素名称或 CAS 号，请补充（例如「按 GBZ 与 OSHA 对比苯的限值」）",
            missing_fields=["substance"],
            limits_available=await _count_active_limits(ctx),
        )

    # 推理链：知识检索（确定性查表）
    async def _lookup() -> dict[str, Any]:
        if not substance:
            raise ValueError("未识别到危害因素名称，请补充物质名或 CAS 号（如「按 GBZ 与 OSHA 对比苯的限值」）")
        return await standard_compare_service.compare_limits(
            ctx.session, substance=substance, systems=systems,
            exposure_value=exposure_value, exposure_unit=exposure_unit,
            task_id=state.get("task_id"),
        )

    lookup = await worker.tracked(
        state, ctx, phase=StepPhase.KNOWLEDGE_RETRIEVAL.value,
        content=f"查询多标准限值（{substance or '待识别'}）", func=_lookup,
    )
    if lookup.get("error"):
        return {"payload": {}, "message": str(lookup["error"]),
                "confidence_score": 0.0, "confidence_details": {"error": lookup["error"]}}

    # 推理链：字段映射语义（限值引用一致性检查）
    async def _mapping() -> dict[str, Any]:
        rows = lookup.get("rows") or []
        return {
            "limits_referenced": len(rows),
            "systems_covered": sorted({str(row.get("standard_system")) for row in rows}),
            "all_traced": all(row.get("standard_no") for row in rows),
        }

    mapping = await worker.tracked(
        state, ctx, phase=StepPhase.FIELD_MAPPING.value,
        content="限值引用与体系覆盖检查", func=_mapping, emit=False,
    )

    conclusion, llm_degraded = await _llm_conclusion(state, ctx, lookup)
    judgement = lookup.get("exposure_judgement") or []

    score, details = _standard_compare_confidence(
        ConfidenceService(), lookup, mapping, bool(state.get("overrides") or exposure_value is not None)
    )
    if llm_degraded:
        # G7：LLM 不可用降级为规则式结论时，置信度按 0.85 折扣并显式标注来源，勿伪装高置信
        score = round(score * 0.85, 4)
        details["confidence_score"] = score
        details["llm_degraded"] = True
        details["conclusion_source"] = "rule_based_fallback"

    payload = {
        "substance": lookup.get("substance"),
        "cas_no": lookup.get("cas_no"),
        "matched_by": lookup.get("matched_by"),
        "systems": mapping.get("systems_covered") or [],
        "limits": [
            {key: row.get(key) for key in ("standard_system", "limit_type", "limit_value",
                                           "limit_unit", "limit_text", "standard_no", "version")}
            for row in lookup.get("rows") or []
        ],
        "comparison": lookup.get("comparison") or [],
        "judgement": [
            {key: item.get(key) for key in ("standard_system", "limit_type", "ratio", "verdict")}
            for item in judgement
        ],
        "unit_conversion": lookup.get("unit_conversion"),
        "llm_conclusion": conclusion,
        "llm_provider": state.get("llm_provider") or "mock",
    }
    message = _standard_compare_message(payload)
    return {"message": message, "payload": payload, "confidence_score": score, "confidence_details": details}


def _standard_compare_message(payload: dict[str, Any]) -> str:
    """正文 Markdown（限值对照表 + 越限判定 + 结论）。"""
    lines = [f"**多标准对比评价：{payload.get('substance')}**", ""]
    lines.append("| 体系 | 限值类型 | 限值 | 标准 |")
    lines.append("| --- | --- | --- | --- |")
    for row in payload.get("limits") or []:
        value = row.get("limit_value")
        shown = f"{value} {row.get('limit_unit') or ''}".strip() if value is not None else (row.get("limit_text") or "—")
        lines.append(f"| {row.get('standard_system')} | {row.get('limit_type')} | {shown} | {row.get('standard_no')} |")
    if payload.get("judgement"):
        lines.append("")
        lines.append("**越限判定**")
        for item in payload["judgement"]:
            lines.append(
                f"- {item.get('standard_system')} {item.get('limit_type')}："
                f"接触比 {item.get('ratio')} → {VERDICT_LABEL.get(item.get('verdict'), item.get('verdict'))}"
            )
    lines.append("")
    lines.append(str(payload.get("llm_conclusion") or ""))
    return "\n".join(lines)


async def _llm_conclusion(
    state: AgentState, ctx: HarnessContext, lookup: dict[str, Any]
) -> tuple[str, bool]:
    """LLM 评价结论（限值仅引用查表结果；MockLLM / LLM 不可用时回退规则式结论）。

    Returns:
        ``(结论文本, 是否降级)``；降级时上层将置信度打折并标注来源（G7，与 AI-06 口径一致）。
    """
    rows = lookup.get("rows") or []
    table_text = "\n".join(
        f"- {row.get('standard_system')} {row.get('limit_type')}：{row.get('limit_value')}"
        f" {row.get('limit_unit') or ''}（{row.get('standard_no')}，备注：{row.get('limit_note') or '无'}）"
        for row in rows
    )
    judgement_text = "\n".join(
        f"- {item.get('standard_system')}：接触比 {item.get('ratio')} → {item.get('verdict')}"
        for item in lookup.get("exposure_judgement") or []
    )
    prompt = (
        f"危害因素：{lookup.get('substance')}（CAS：{lookup.get('cas_no') or '—'}）\n"
        f"查表所得限值（唯一数据来源，禁止引用之外数值）：\n{table_text}\n"
        + (f"实测接触判定：\n{judgement_text}\n" if judgement_text else "")
        + "\n请输出 200 字以内的多标准对比评价结论：说明各体系限值差异、最严格值建议、"
        "以及「皮/致敏」等标注对防护评价的影响。不得编造限值数值。"
    )
    try:
        # MT-B2（F821）：此前缺导入——NameError 被 except 吞掉致 LLM 分支恒降级
        from app.core.llm_client import get_llm_client

        response = await get_llm_client().chat(
            [{"role": "system", "content": "你是职业卫生限值评价专家，只能引用给定限值数据，禁止编造。"},
             {"role": "user", "content": prompt}],
            task="standard_compare",
            provider=state.get("llm_provider_selected"),
        )
        state["llm_provider"] = response.provider
        text = (response.text or "").strip()
        if text:
            return text[:1500], False
        logger.warning("standard_compare_llm_empty_response | fallback_to_rule")
    except LLMUnavailableError as exc:
        # G7：与 AI-06 同口径 —— 真实 KEY 短暂不可用时降级规则式结论，不让 AI-05 整体失败
        logger.warning("standard_compare_llm_unavailable_fallback | error=%s", exc)
    except Exception as exc:  # noqa: BLE001 - 结论生成失败回退规则式（不阻断主链路）
        logger.warning("standard_compare_llm_fallback | error=%s", exc)
    state["llm_provider"] = "rule_fallback"
    return _rule_based_compare_conclusion(lookup), True


def _rule_based_compare_conclusion(lookup: dict[str, Any]) -> str:
    """规则式对比结论（Mock / LLM 不可用时）。"""
    comparison = lookup.get("comparison") or []
    parts: list[str] = []
    for item in comparison[:3]:
        strict = (item.get("strictest") or {}).get("standard_system")
        loose = (item.get("loosest") or {}).get("standard_system")
        ratio = item.get("diff_ratio")
        note = item.get("diff_note") or ""
        if strict and loose and ratio and ratio != 1:
            parts.append(f"{item.get('dimension')} 维度 {loose} 宽于 {strict} 约 {ratio} 倍")
        elif note:
            parts.append(note)
    for note in (lookup.get("missing_systems") or []):
        parts.append(f"{note} 体系暂无该物质限值数据，评价时需说明依据缺失")
    verdict = "；".join(parts) or "各体系限值量级一致，建议以最严格值作为内控目标"
    return f"综合查表结果：{verdict}。建议以最严格限值作为工程控制与个体防护的评价依据。"


def _standard_compare_confidence(
    confidence: Any, lookup: dict[str, Any], mapping: dict[str, Any], has_exposure: bool
) -> tuple[float, dict[str, Any]]:
    """AI-05 置信度四维（data_completeness / limit_match / logic_consistency / source_traceability）。"""
    rows = lookup.get("rows") or []
    systems_covered = set(mapping.get("systems_covered") or [])
    requested = set(lookup.get("missing_systems") or []) | systems_covered
    limit_match = (len(systems_covered) / len(requested)) if requested else 0.6
    data_completeness = 0.9 if has_exposure else 0.78
    logic_consistency = 1.0 if lookup.get("comparison") else 0.7
    source_traceability = 1.0 if mapping.get("all_traced") else 0.8
    dimensions = {
        "data_completeness": round(data_completeness, 4),
        "limit_match": round(limit_match, 4),
        "logic_consistency": round(logic_consistency, 4),
        "source_traceability": round(source_traceability, 4),
    }
    score = round(sum(dimensions.values()) / len(dimensions), 4)
    details = {
        "confidence_score": score,
        "weights": {key: round(1 / len(dimensions), 4) for key in dimensions},
        "dimensions": dimensions,
        "limits_referenced": len(rows),
        "computed_at": _now_iso(),
    }
    return score, details


# ---------------------------------------------------------------- AI-06
async def build_data_analysis(
    worker: BaseWorker, state: AgentState, ctx: HarnessContext
) -> dict[str, Any]:
    """AI-06：统计规则识别异常 + LLM 原因分析与处理建议（落 ai_results 附置信度）。"""
    from app.services import data_analysis_service
    from app.services.confidence_service import ConfidenceService

    overrides = dict(state.get("overrides") or {})
    records, source_desc = await _collect_records(worker, state, ctx)

    # G4 延续：无可用数据不中断链路，产出引导性载荷并强制人工确认
    if not records:
        return _guidance_payload(
            generation_type="data_analysis",
            hint=f"未解析到检测/采样数据（来源：{source_desc or '无'}）。"
                 "请上传采样/检测原始记录，或在消息中提供采样点与检测结果。",
            missing_fields=["records"],
        )

    async def _rules() -> dict[str, Any]:
        if not records:
            raise ValueError(
                "未解析到检测/采样数据，请上传资料或在消息中提供采样点与检测结果"
            )
        limits = overrides.get("limits") or await _resolve_limits(ctx, records)
        analysis = data_analysis_service.analyze_records(records, limits=limits)
        cause, suggestions = data_analysis_service.rule_based_conclusion(analysis)
        return {"analysis": analysis, "cause": cause, "suggestions": suggestions, "limits": limits}

    rules = await worker.tracked(
        state, ctx, phase=StepPhase.DATA_FILLING.value,
        content=f"统计规则识别异常（{source_desc}）", func=_rules,
    )
    if rules.get("error"):
        return {"payload": {}, "message": str(rules["error"]),
                "confidence_score": 0.0, "confidence_details": {"error": rules["error"]}}

    analysis: data_analysis_service.AnalysisResult = rules["analysis"]
    cause_text, suggestions = rules["cause"], rules["suggestions"]

    # 推理链：validation（规则复核结论）
    async def _validate() -> dict[str, Any]:
        return {
            "rule_hits": analysis.rule_hits,
            "abnormal_ratio": analysis.abnormal_ratio,
            "checked_rules": 6,
        }

    await worker.tracked(state, ctx, phase=StepPhase.VALIDATION.value,
                         content="异常判定复核", func=_validate, emit=False)

    llm_cause = await _llm_cause_analysis(state, ctx, analysis, cause_text)
    payload = {
        "abnormalities": [item for item in (
            analysis.to_payload().get("abnormalities") or []
        )][:50],
        "cause_analysis": llm_cause,
        "suggestions": suggestions,
        "data_quality": analysis.to_payload().get("data_quality"),
        "data_source": source_desc,
        "limits_applied": rules.get("limits") or {},
    }
    score, details = _data_analysis_confidence(ConfidenceService(), analysis)
    message = _data_analysis_message(payload)
    return {"message": message, "payload": payload, "confidence_score": score, "confidence_details": details}


async def _collect_records(
    worker: BaseWorker, state: AgentState, ctx: HarnessContext
) -> tuple[list[dict[str, Any]], str]:
    """收集检测/采样数据：overrides 显式数据 → 任务 AI 结果表格行 → 资料文本键值对。"""
    from app.core.template_engine import extract_key_values
    from app.services.chart_service import rows_from_payload
    from sqlalchemy import select

    from app.models import AiResult

    overrides = dict(state.get("overrides") or {})
    explicit = overrides.get("records") or overrides.get("rows")
    if isinstance(explicit, list) and explicit:
        return [row for row in explicit if isinstance(row, dict)], "显式传入数据"

    rows: list[dict[str, Any]] = []
    if state.get("task_id"):
        results = (
            await ctx.session.execute(
                # MT-B1 S4：分析消费的 AI 结果按租户过滤（与 chat 入口 task_id 校验双保险，
                # 消除「外租户任务数据被本租户分析」的行为分裂；auth-off 直通不过滤）
                apply_tenant_filter(
                    select(AiResult).where(AiResult.task_id == state["task_id"]), AiResult,
                )
            )
        ).scalars().all()
        for result in results:
            rows.extend(rows_from_payload(result.content or {}))
    source = f"任务 AI 结果表格行（{len(rows)} 行）" if rows else ""

    if not rows and (state.get("material_texts") or []):
        merged: dict[str, dict[str, Any]] = {}
        for text in state.get("material_texts") or []:
            for item in extract_key_values(text or "")[:40]:
                merged.setdefault(str(item["key"]), {"metric_hint": item["key"], "value": item["value"]})
        rows = list(merged.values())
        source = f"资料解析键值对（{len(rows)} 项）"

    async def _audit() -> dict[str, Any]:
        return {"records": len(rows), "source": source}

    await worker.tracked(state, ctx, phase=StepPhase.KNOWLEDGE_RETRIEVAL.value,
                         content="收集检测/采样数据", func=_audit, emit=False)
    return rows, source or "无可用数据"


async def _llm_cause_analysis(
    state: AgentState, ctx: HarnessContext, analysis: Any, fallback_text: str
) -> str:
    """LLM 原因分析（MockLLM / 失败时使用规则式文本）。"""
    from app.core.llm_client import get_llm_client

    abnormal_text = "\n".join(
        f"- 记录{item.seq} {item.sample_point} {item.metric}={item.value}：{item.issue}"
        f"（{item.severity}）{item.detail or ''}"
        for item in analysis.abnormalities[:20]
    )
    prompt = (
        f"数据质量概览：{analysis.total_records} 条记录，{analysis.abnormal_count} 条异常"
        f"（{analysis.rule_hits}）。\n异常明细（规则引擎判定，不可改写判定结论）：\n{abnormal_text}\n"
        "请输出 200 字以内的原因分析与处理建议，按异常类型归因（仪器/采样/记录/工况）。"
    )
    try:
        response = await get_llm_client().chat(
            [{"role": "system", "content": "你是职业卫生检测数据质量分析专家，只解释规则判定结果，不改变判定。"},
             {"role": "user", "content": prompt}],
            task="data_analysis",
            provider=state.get("llm_provider_selected"),
        )
        state["llm_provider"] = response.provider
        text = (response.text or "").strip()
        return text[:1500] or fallback_text
    except Exception as exc:  # noqa: BLE001 - 降级为规则式结论
        logger.warning("data_analysis_llm_fallback | error=%s", exc)
        return fallback_text


def _data_analysis_message(payload: dict[str, Any]) -> str:
    """正文 Markdown（异常清单 + 原因 + 建议）。"""
    quality = payload.get("data_quality") or {}
    lines = [
        "**异常数据分析**",
        "",
        f"- 分析记录：{quality.get('total_records', 0)} 条，异常 {quality.get('abnormal_count', 0)} 条"
        f"（异常率 {float(quality.get('abnormal_ratio') or 0):.1%}）",
        "",
        "| 记录 | 采样点 | 指标 | 数值 | 问题 | 严重度 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for item in payload.get("abnormalities") or []:
        lines.append(
            f"| {item.get('seq')} | {item.get('sample_point')} | {item.get('metric')} | "
            f"{item.get('value')} | {item.get('issue')} | {item.get('severity')} |"
        )
    lines.extend(["", str(payload.get("cause_analysis") or ""), "", "**处理建议**"])
    lines.extend(f"- {item}" for item in payload.get("suggestions") or [])
    return "\n".join(lines)


def _data_analysis_confidence(confidence: Any, analysis: Any) -> tuple[float, dict[str, Any]]:
    """AI-06 置信度：数据完整性 + 规则覆盖 + 逻辑一致性 + 可追溯性。"""
    total = max(analysis.total_records, 1)
    dimensions = {
        "data_completeness": round(max(0.5, 1.0 - analysis.rule_hits.get("missing_value", 0) / total), 4),
        "limit_match": round(min(1.0, 0.7 + 0.3 * (1 if analysis.rule_hits.get("exceed_limit") else 0)), 4),
        "logic_consistency": round(
            max(0.5, 1.0 - analysis.rule_hits.get("stel_twa_conflict", 0) / total), 4
        ),
        "source_traceability": 1.0 if analysis.total_records else 0.5,
    }
    score = round(sum(dimensions.values()) / len(dimensions), 4)
    details = {
        "confidence_score": score,
        "weights": {key: round(1 / len(dimensions), 4) for key in dimensions},
        "dimensions": dimensions,
        "rule_hits": analysis.rule_hits,
        "computed_at": _now_iso(),
    }
    return score, details


def _optional_float(value: Any) -> Optional[float]:
    if value in (None, ""):
        return None
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


async def _resolve_limits(ctx: HarnessContext, records: list[dict[str, Any]]) -> dict[str, float]:
    """按记录中的危害因素名查 ``standard_limits``（TWA 优先，取 mg/m3 换算值）。

    限值数据仍只来自查表结果（与 AI-05 同一权威数据源），查不到的物质不参与超限判定。
    """
    from app.services import standard_compare_service

    factors: list[str] = []
    for row in records:
        if not isinstance(row, dict):
            continue
        for key, value in row.items():
            if key in ("hazard_factor", "substance", "factor", "factor_name") and value:
                name = str(value).strip()
                if name and name not in factors:
                    factors.append(name)
    limits: dict[str, float] = {}
    for name in factors[:20]:
        try:
            _, _, rows, _matched_by = await standard_compare_service.query_limits(ctx.session, substance=name)
        except Exception:  # noqa: BLE001 - 查不到限值时该物质不参与超限判定
            continue
        twa = next((row for row in rows if row.limit_type == "TWA" and row.limit_value is not None), None)
        chosen = twa or next((row for row in rows if row.limit_value is not None), None)
        if chosen is None:
            continue
        value, _, _ = standard_compare_service.to_base_unit(chosen, chosen.substance_name)
        if value is not None:
            limits[name] = float(value)
    if limits:
        logger.info("data_analysis_limits_resolved | factors=%s", list(limits))
    return limits


async def _count_active_limits(ctx: HarnessContext) -> int:
    """统计限值库启用行数（引导性载荷中提示可用数据量）。"""
    try:
        from sqlalchemy import func, select

        from app.models import StandardLimit

        total = (
            await ctx.session.execute(
                select(func.count()).select_from(StandardLimit).where(StandardLimit.is_active.is_(True))
            )
        ).scalar_one()
        return int(total)
    except Exception as exc:  # noqa: BLE001 - 统计失败不影响主链路
        logger.warning("count_active_limits_failed | error=%s", exc)
        return 0


def _guidance_payload(
    *, generation_type: str, hint: str, missing_fields: list[str], limits_available: Optional[int] = None
) -> dict[str, Any]:
    """输入不足时的引导性载荷（不产出空结果；置信度压入人工审核区间）。"""
    message = f"**{generation_type} 需要补充输入**\n\n{hint}"
    if limits_available is not None:
        message += f"\n\n当前限值库已内置 {limits_available} 条限值数据，可直接按物质名或 CAS 号查询。"
    payload = {
        "generation_type": generation_type,
        "missing_fields": missing_fields,
        "llm_conclusion": hint,
        "limits": [],
        "comparison": [],
        "abnormalities": [],
        "suggestions": ["补充必要输入后重新发起对话"],
    }
    return {
        "message": message,
        "payload": payload,
        "confidence_score": 0.4,  # <0.85 → 强制人工审核（G4 口径）
        "confidence_details": {
            "confidence_score": 0.4,
            "dimensions": {"data_completeness": 0.2, "limit_match": 0.4,
                           "logic_consistency": 0.6, "source_traceability": 0.4},
            "missing_fields": missing_fields,
            "guidance": True,
        },
    }


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="seconds")
