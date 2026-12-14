# -*- coding: utf-8 -*-
"""审核 Worker（CF-01 置信度 / CF-02 分级路由 / GC-01/02 合规前置检查）。"""

from __future__ import annotations

import copy
import json
import time
from typing import Any, Optional

from app.agents.harness import HarnessContext
from app.agents.state import AgentState
from app.agents.workers.base import BaseWorker
from app.constants import ReviewStatus, StepPhase
from app.core.llm_client import get_llm_client
from app.core.template_engine import FieldMappingItem, TemplateEngine
from app.services.confidence_service import ConfidenceService
from app.services.llm_extract_service import still_pending_fields
from app.utils.logging import get_logger

logger = get_logger(__name__)

_ENGINE = TemplateEngine()
_CONFIDENCE = ConfidenceService()

# G4：必填字段缺失时的置信度上限（低于 sampling 阈值 → 强制人工审核，不可自动通过）
_REQUIRED_MISSING_SCORE_CAP = 0.84

# 抽样带 LLM 审校（智能体架构对齐阶段 1 第 4 项）：置信度带边界 [0.85, 0.94)。
# 与分级审核策略对齐——成本只花在中置信带：≥0.95 自动通过不复核、<0.85 强制
# 人工审核不复核（0.94~0.95 间隙同样不复核，该带样本按既有抽样审核流程执行）。
_SAMPLE_AUDIT_LOW = 0.85
_SAMPLE_AUDIT_HIGH = 0.94
# 单次审校接受的问题条数硬上限（防 LLM 异常输出导致无界循环处理）
_SAMPLE_AUDIT_MAX_ISSUES = 50


class AuditorWorker(BaseWorker):
    """审核 Worker：Schema 校验 → 置信度评估 → 分级审核路由。"""

    role = "auditor"
    node_map = {
        "form_validation": "_node_form_validation",
        "confidence_evaluation": "_node_confidence_evaluation",
        "review_routing": "_node_review_routing",
        "auto_approve": "_node_auto_approve",
        "manual_review": "_node_manual_review",
    }

    async def _node_form_validation(self, state: AgentState, ctx: HarnessContext) -> dict[str, Any]:
        """校验填充结果与模板 Schema 是否 100% 同构（失败进入 error_handler）。

        说明：结构一致性（章节/字段/列头/键顺序）不满足 → 硬失败；
        必填字段缺失 → 不中断流程（表单允许分次补录），但由置信度惩罚并强制人工审核（G4）。
        多模板批量：逐模板独立校验，任一模板结构不一致即硬失败。

        算术一致性校验（阶段三批次③，``ARITHMETIC_CHECK_ENABLED=true`` 默认开）：
        结构校验**通过后**对 filled_data 表格行追加确定性算术校验（零 LLM，失败不
        阻断），结果挂 ``arithmetic_check`` 键（多模板逐模板挂 ``out["arithmetic_check"]``），
        供置信度节点扣分与 details 只加键透传；关闭时零执行、返回结构逐字节一致。
        """
        async def _run() -> dict[str, Any]:
            outputs = [out for out in (state.get("template_outputs") or []) if isinstance(out, dict)]
            if len(outputs) > 1 and (state.get("generation_type") or "form") == "form":
                try:
                    result = self._validate_multi(state, outputs)
                except ValueError as exc:
                    # 工具级留痕：多模板校验失败同样记录 failed 子步骤
                    await self.record_tool_step(
                        state, ctx, phase=StepPhase.VALIDATION.value, agent=self.role,
                        tool="schema_validate", content="Schema 一致性校验",
                        input_data=self._filled_scale(state.get("template_outputs") or []),
                        output_data={"schema_ok": False, "error": str(exc)[:300]}, status="failed",
                    )
                    raise
                await self.record_tool_step(
                    state, ctx, phase=StepPhase.VALIDATION.value, agent=self.role,
                    tool="schema_validate", content="Schema 一致性校验",
                    input_data=self._filled_scale(outputs),
                    output_data={
                        "schema_ok": (result.get("validation") or {}).get("schema_ok"),
                        "errors": (result.get("validation") or {}).get("errors") or [],
                        "warnings": (result.get("validation") or {}).get("warnings") or [],
                    },
                )
                # 算术一致性校验（逐模板独立；关闭态跳过——键不写入，结构逐字节一致）
                for out in [item for item in outputs if isinstance(item, dict) and item.get("schema")]:
                    block = await self._maybe_arithmetic_check(
                        state, ctx,
                        template_label=str(out.get("name") or out.get("template_id") or "模板"),
                        schema=out.get("schema") or {},
                        filled_data=out.get("filled_data") or {},
                    )
                    if block is not None:
                        out["arithmetic_check"] = block
                return result
            schema = state.get("template_schema") or {}
            filled = state.get("filled_data") or {}
            if schema:
                validation = _ENGINE.validate_fill(schema, filled)
                # 工具级留痕：校验输入规模 → schema_ok/errors/warnings（失败记 failed 子步骤）
                await self.record_tool_step(
                    state, ctx, phase=StepPhase.VALIDATION.value, agent=self.role,
                    tool="schema_validate", content="Schema 一致性校验",
                    input_data=self._filled_scale([{"filled_data": filled}]),
                    output_data={"schema_ok": validation["schema_ok"],
                                 "errors": validation["errors"], "warnings": validation["warnings"]},
                    status="completed" if validation["schema_ok"] else "failed",
                )
                if not validation["schema_ok"]:
                    state["compliance_status"] = "fail"
                    raise ValueError("填充结果与模板 Schema 不一致：" + "; ".join(
                        f"{item['field']}: {item['message']}" for item in validation["errors"][:5]
                    ))
                result: dict[str, Any] = {"validation": validation, "compliance_status": "pass"}
                # 算术一致性校验（关闭态跳过——键不写入，结构逐字节一致）
                block = await self._maybe_arithmetic_check(
                    state, ctx,
                    template_label=str(state.get("template_id") or "模板"),
                    schema=schema, filled_data=filled,
                )
                if block is not None:
                    result["arithmetic_check"] = block
                return result
            await self.record_tool_step(
                state, ctx, phase=StepPhase.VALIDATION.value, agent=self.role,
                tool="schema_validate", content="Schema 一致性校验",
                input_data=self._filled_scale([{"filled_data": filled}]),
                output_data={"schema_ok": True, "errors": [], "warnings": []},
            )
            return {"validation": {"schema_ok": True, "errors": [], "warnings": [],
                                   "missing_required_fields": []},
                    "compliance_status": "pass"}
        return await self.tracked(state, ctx, phase=StepPhase.VALIDATION.value, func=_run,
                                  content="模板 Schema 一致性校验")

    @staticmethod
    def _filled_scale(outputs: list[Any]) -> dict[str, int]:
        """校验输入规模摘要（sections/fields 计数；兼容单模板与 template_outputs 形态）。"""
        sections = fields = 0
        for out in outputs:
            filled = (out or {}).get("filled_data") if isinstance(out, dict) else None
            for section in (filled or {}).get("sections") or []:
                if not isinstance(section, dict):
                    continue
                sections += 1
                fields += len(section.get("fields") or {})
        return {"filled_sections": sections, "filled_fields": fields}

    @staticmethod
    def _validate_multi(
        state: AgentState, outputs: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """多模板逐个校验：结构一致性聚合判定（任一失败即失败），必填缺失聚合供 G4 封顶。"""
        errors_all: list[dict[str, Any]] = []
        warnings_all: list[dict[str, Any]] = []
        missing_all: list[str] = []
        for out in outputs:
            validation = _ENGINE.validate_fill(out.get("schema") or {}, out.get("filled_data") or {})
            out["validation"] = validation
            label = str(out.get("name") or out.get("template_id") or out.get("template_id"))
            errors_all.extend({**item, "template": label} for item in validation["errors"])
            warnings_all.extend({**item, "template": label} for item in validation["warnings"])
            missing_all.extend(validation.get("missing_required_fields") or [])
        aggregate = {
            "schema_ok": not errors_all,
            "errors": errors_all,
            "warnings": warnings_all,
            "missing_required_fields": missing_all,
        }
        if not aggregate["schema_ok"]:
            state["compliance_status"] = "fail"
            raise ValueError("填充结果与模板 Schema 不一致：" + "; ".join(
                f"[{item.get('template')}]{item['field']}: {item['message']}" for item in errors_all[:5]
            ))
        return {"validation": aggregate, "compliance_status": "pass", "template_outputs": outputs}

    async def _node_confidence_evaluation(self, state: AgentState, ctx: HarnessContext) -> dict[str, Any]:
        """置信度四维加权计算（CF-01）；必填缺失时分数封顶，强制人工审核（G4，Auditor 驳回）。

        P1 扩展（AI-05/AI-06）：无模板的分析类生成由分析模块按自身四维计算置信度
        （``state['analysis_confidence']``），本节点直接采纳，保证三级路由口径一致。
        """
        async def _run() -> dict[str, Any]:
            async def _compute() -> dict[str, Any]:
                outputs_inner = [out for out in (state.get("template_outputs") or [])
                                 if isinstance(out, dict)]
                if len(outputs_inner) > 1 and (state.get("generation_type") or "form") == "form":
                    return self._confidence_multi(state, outputs_inner)
                schema = state.get("template_schema") or {}
                precomputed = state.get("analysis_confidence") or {}
                if not schema and precomputed.get("score") is not None:
                    score = round(float(precomputed["score"]), 4)
                    details = dict(precomputed.get("details") or {})
                    details["confidence_score"] = score
                    details["confidence_source"] = "analysis_module"
                    logger.info(
                        "confidence_from_analysis | session=%s | score=%s",
                        state.get("session_id"), score,
                    )
                    return {"confidence_score": score, "confidence_details": details}
                if not schema:
                    # 非表单生成（知识问答 / 检测方案等）：按会话证据计算，
                    # 避免空 Schema 走表单公式退化出恒 0.4
                    payload = state.get("generated_payload") or {}
                    score, details = _CONFIDENCE.compute_conversational(
                        knowledge_hits=len(state.get("retrieved_knowledge") or []),
                        has_summary=bool(
                            (payload.get("summary") or state.get("assistant_message") or "").strip()
                        ),
                        has_items=bool(payload.get("items")),
                        provider=payload.get("llm_provider"),
                    )
                    return {"confidence_score": score, "confidence_details": details}
                from app.core.template_engine import FieldMappingItem

                mapping_items = [
                    FieldMappingItem(**{k: v for k, v in item.items()
                                        if k in ("key", "label", "value", "confidence", "source", "evidence", "evidence_state")})
                    for item in (state.get("field_mapping") or [])
                ]
                # 算术一致性校验结果（阶段三批次③）：violations 计入 logic 维扣分、
                # 校验块只加键并入 details（关闭/未执行时 state 无该键，逐字节一致）。
                # 仅存在违规时才携带 arithmetic_violations kwarg——无违规时调用形态
                # 与现状完全一致（对 compute 打桩的既有测试零影响）
                arithmetic_block = state.get("arithmetic_check") or {}
                arithmetic_extra: dict[str, Any] = {}
                if arithmetic_block.get("violations"):
                    arithmetic_extra["arithmetic_violations"] = list(arithmetic_block["violations"])
                score, details = _CONFIDENCE.compute(
                    schema, state.get("filled_data") or {}, mapping_items,
                    type_errors=(state.get("validation") or {}).get("errors", []),
                    # 待补清单（QL-03）：data_filling 过滤后的空值原因分类（空清单不写块）
                    pending_fields=state.get("pending_fields") or [],
                    **arithmetic_extra,
                )
                if arithmetic_block:
                    details["arithmetic_check"] = arithmetic_block
                # G4：必填字段缺失计入失败信号 —— 分数封顶到 manual_review 区间，杜绝缺必填自动通过
                missing_required = list(
                    (state.get("validation") or {}).get("missing_required_fields") or []
                )
                if missing_required:
                    details["missing_required_fields"] = missing_required
                    details["required_missing_penalty"] = True
                    score = round(min(score, _REQUIRED_MISSING_SCORE_CAP), 4)
                    details["confidence_score"] = score
                    logger.warning(
                        "confidence_capped_for_missing_required | session=%s | missing=%d | score=%s",
                        state.get("session_id"), len(missing_required), score,
                    )
                return {"confidence_score": score, "confidence_details": details}

            result = await _compute()
            details_out = dict(result.get("confidence_details") or {})
            # 工具级留痕：置信度评估（输出为四维分数 + 总分）
            await self.record_tool_step(
                state, ctx, phase=StepPhase.OTHER.value, agent=self.role,
                tool="confidence_eval", content="置信度评估",
                input_data={"templates": len(state.get("template_outputs") or []),
                            "mapping_items": len(state.get("field_mapping") or [])},
                output_data={"confidence_score": result.get("confidence_score"),
                             "dimensions": details_out.get("dimensions") or {}},
            )
            # 抽样带 LLM 审校（智能体架构对齐阶段 1 第 4 项）：带内 [0.85, 0.94) 结果
            # 复核修正后重算置信度；默认关闭时本调用直接原样返回（行为与现状一致）
            result = await self._maybe_sample_audit(state, ctx, result)
            return result
        return await self.tracked(state, ctx, phase=StepPhase.OTHER.value, func=_run,
                                  content="置信度评估（四维加权）", emit=True)

    def _confidence_multi(
        self, state: AgentState, outputs: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """多模板逐个计算置信度（各自 evidence 链与 G4 封顶），state 级取首个模板值兼容既有消费方。"""
        from app.core.template_engine import FieldMappingItem

        first_score = 0.0
        first_details: dict[str, Any] = {}
        for out in outputs:
            schema = out.get("schema") or {}
            validation = out.get("validation") or {}
            mapping_items = [
                FieldMappingItem(**{k: v for k, v in item.items()
                                    if k in ("key", "label", "value", "confidence", "source", "evidence", "evidence_state")})
                for item in (out.get("field_mapping") or [])
            ]
            score, details = _CONFIDENCE.compute(
                schema, out.get("filled_data") or {}, mapping_items,
                type_errors=list(validation.get("errors") or []),
                # 待补清单（QL-03）：逐模板独立携带（data_filling 已按最终值过滤）
                pending_fields=out.get("pending_fields") or [],
                **(  # 算术校验（阶段三批次③）：逐模板独立扣分（form_validation 已挂 out["arithmetic_check"]）
                    {"arithmetic_violations": list(out["arithmetic_check"]["violations"])}
                    if (out.get("arithmetic_check") or {}).get("violations") else {}
                ),
            )
            if out.get("arithmetic_check"):
                details["arithmetic_check"] = out["arithmetic_check"]
            missing_required = list(validation.get("missing_required_fields") or [])
            if missing_required:
                details["missing_required_fields"] = missing_required
                details["required_missing_penalty"] = True
                score = round(min(score, _REQUIRED_MISSING_SCORE_CAP), 4)
                details["confidence_score"] = score
            out["confidence_score"] = score
            out["confidence_details"] = details
            if not first_details:
                first_score, first_details = score, details
        logger.info("confidence_multi | templates=%d | first_score=%s", len(outputs), first_score)
        return {
            "confidence_score": first_score,
            "confidence_details": first_details,
            "template_outputs": outputs,
        }

    # ---------------------------------------------------------------- 算术一致性校验（阶段三批次③）
    async def _maybe_arithmetic_check(
        self,
        state: AgentState,
        ctx: HarnessContext,
        *,
        template_label: str,
        schema: dict[str, Any],
        filled_data: dict[str, Any],
    ) -> Optional[dict[str, Any]]:
        """对单模板执行算术一致性校验（``ARITHMETIC_CHECK_ENABLED=true`` 默认开）。

        服务调用失败仅 WARNING + failed 留痕后返回 None（不阻断校验主链路，对齐
        「检查失败不阻断生成」承诺）；返回 None 时调用方不写 ``arithmetic_check``
        键，置信度链路与关闭态逐字节一致。
        """
        from app.config import get_settings

        settings = get_settings()
        if not settings.arithmetic_check_enabled:
            return None
        started = time.perf_counter()
        input_data = {
            "template": template_label,
            "filled_sections": len(filled_data.get("sections") or []),
        }
        try:
            from app.services.arithmetic_check_service import check_filled_data

            block = check_filled_data(schema, filled_data)
        except Exception as exc:  # noqa: BLE001 - 校验服务失败不阻断生成主链路
            logger.warning(
                "arithmetic_check_failed | session=%s | template=%s | error=%s",
                state.get("session_id"), template_label, exc,
            )
            await self.record_tool_step(
                state, ctx, phase=StepPhase.VALIDATION.value, agent=self.role,
                tool="arithmetic_check", content="算术一致性校验",
                input_data=input_data,
                output_data={"error": str(exc)[:300]},
                status="failed",
                duration_ms=int((time.perf_counter() - started) * 1000),
            )
            return None
        await self.record_tool_step(
            state, ctx, phase=StepPhase.VALIDATION.value, agent=self.role,
            tool="arithmetic_check", content="算术一致性校验",
            input_data=input_data,
            output_data={
                "checks_total": block.get("checks_total"),
                "violations": len(block.get("violations") or []),
                "suspicious": len(block.get("suspicious") or []),
            },
            status="completed",
            duration_ms=int((time.perf_counter() - started) * 1000),
        )
        return block

    async def _maybe_sample_audit(
        self, state: AgentState, ctx: HarnessContext, result: dict[str, Any]
    ) -> dict[str, Any]:
        """置信度落在抽样审核带 [0.85, 0.94) 时执行一次审校者 LLM 复核（阶段 1 第 4 项）。

        与分级审核策略对齐：成本只花在中置信带——≥0.95 自动通过不复核、<0.85 强制
        人工审核不复核。多模板批量逐模板独立判断带内与否（各模板至多 1 次 LLM 调用）；
        单模板路径修正后把 ``filled_data`` / ``validation.missing_required_fields``
        一并并入返回的 partial state，``review_routing`` 读更新后的分数自动得到新策略。

        开关关闭 / Mock 模式 / 非 form 生成 / Schema 为空 / 分数带外时原样返回
        （行为与现状一致）。
        """
        from app.config import get_settings

        settings = get_settings()
        # 开关默认关闭 / Mock 模式（无远程 LLM）：不触发审校，结果原样返回（现状语义，
        # 与 intent_confirm 的 use_mock_llm 守卫口径一致——MockLLM 无法产出审校修正）
        if not settings.sample_audit_enabled or settings.use_mock_llm:
            return result
        if (state.get("generation_type") or "form") != "form":
            return result
        outputs = [out for out in (result.get("template_outputs") or []) if isinstance(out, dict)]
        if len(outputs) > 1:
            # ---- 多模板批量：逐模板独立判断带内（与 _confidence_multi 的逐模板口径一致）----
            for out in outputs:
                schema = out.get("schema") or {}
                score = self._as_score(out.get("confidence_score"))
                if not schema or not (_SAMPLE_AUDIT_LOW <= score < _SAMPLE_AUDIT_HIGH):
                    continue
                audit = await self._apply_sample_audit(
                    state, ctx,
                    template_label=str(out.get("name") or out.get("template_id") or "模板"),
                    schema=schema,
                    filled_data=copy.deepcopy(out.get("filled_data") or {}),
                    mapping_items=self._rebuild_mapping_items(out.get("field_mapping")),
                    score_before=score,
                    type_errors=list((out.get("validation") or {}).get("errors") or []),
                    pending_fields=out.get("pending_fields") or [],
                )
                if audit is None:
                    continue
                out["filled_data"] = audit["filled_data"]
                out["confidence_score"] = audit["score"]
                out["confidence_details"] = audit["details"]
                if isinstance(out.get("validation"), dict):
                    out["validation"]["missing_required_fields"] = audit["missing_required"]
                if out is outputs[0]:
                    # G-B：仅当被审校对象是首个模板时同步 state 级顶层值（与
                    # _confidence_multi「顶层=首模板」的兼容口径严格一致）；
                    # 首模板带外时顶层保持其原分，消除首模板值被覆盖的语义漂移
                    result["confidence_score"] = audit["score"]
                    result["confidence_details"] = audit["details"]
            return result
        # ---- 单模板路径 ----
        schema = state.get("template_schema") or {}
        score = self._as_score(result.get("confidence_score"))
        if not schema or not (_SAMPLE_AUDIT_LOW <= score < _SAMPLE_AUDIT_HIGH):
            return result
        audit = await self._apply_sample_audit(
            state, ctx,
            template_label=str(state.get("template_id") or "模板"),
            schema=schema,
            filled_data=copy.deepcopy(state.get("filled_data") or {}),
            mapping_items=self._rebuild_mapping_items(state.get("field_mapping")),
            score_before=score,
            type_errors=list((state.get("validation") or {}).get("errors") or []),
            pending_fields=state.get("pending_fields") or [],
        )
        if audit is None:
            return result
        result["filled_data"] = audit["filled_data"]
        result["confidence_score"] = audit["score"]
        result["confidence_details"] = audit["details"]
        validation_updated = dict(state.get("validation") or {})
        validation_updated["missing_required_fields"] = audit["missing_required"]
        result["validation"] = validation_updated
        return result

    async def _apply_sample_audit(
        self,
        state: AgentState,
        ctx: HarnessContext,
        *,
        template_label: str,
        schema: dict[str, Any],
        filled_data: dict[str, Any],
        mapping_items: list[FieldMappingItem],
        score_before: float,
        type_errors: list[dict[str, Any]],
        pending_fields: Optional[list[dict[str, Any]]] = None,
    ) -> Optional[dict[str, Any]]:
        """对单个模板执行抽样带审校（每模板至多 1 次 LLM 调用）。

        流程：构造字段清单 / 当前填充值 / 字段证据摘要 → 一次 ``chat_json`` 审校 →
        规则确认后修正（① field 存在于模板 Schema 标量字段；② suggestion 非空且异于
        现值；③ ``cast_value`` 类型校验通过——三者同时满足才改 ``filled_data``，
        表格行问题本轮一律跳过）→ 以修正后 filled_data 重算置信度，G4 必填缺失封顶
        逻辑重新应用（保持 ≤0.84 上限语义）。

        Returns:
            修正摘要 dict（filled_data / score / details / missing_required）；
            LLM 失败、解析失败或修正后重算异常时返回 None（原分数原数据不变，
            仅 WARNING + failed 留痕，对齐「审校不阻断置信度主链路」承诺）。
        """
        from app.services.prompt_service import resolve_prompt_content

        started = time.perf_counter()
        scalar_fields = _ENGINE.flatten_fields(schema)
        scalar_defs = {str(f.get("key")): f for f in scalar_fields if f.get("key")}

        async def _record_failed(output_data: dict[str, Any]) -> None:
            await self.record_tool_step(
                state, ctx, phase=StepPhase.OTHER.value, agent=self.role,
                tool="sample_audit", content="抽样带 LLM 审校",
                input_data={"template": template_label, "score_before": score_before},
                output_data=output_data, status="failed",
                duration_ms=int((time.perf_counter() - started) * 1000),
            )

        # ---- 一次审校 LLM 调用（失败跳过不改分）----
        try:
            await self.release_db_transaction(ctx)
            audit_prompt = await resolve_prompt_content(ctx.session, ctx.session_id, "audit")
            messages = self._build_sample_audit_messages(
                schema=schema, filled_data=filled_data,
                mapping_items=mapping_items, audit_prompt=audit_prompt,
            )
            data = await get_llm_client().chat_json(
                messages, task="audit", provider=state.get("llm_provider_selected"),
            )
        except Exception as exc:  # noqa: BLE001 - 审校失败不阻断置信度主链路
            logger.warning(
                "sample_audit_llm_failed | session=%s | template=%s | error=%s",
                state.get("session_id"), template_label, exc,
            )
            await _record_failed({"error": str(exc)[:300]})
            return None

        # ---- 解析 issues（结构非法视为解析失败，跳过不改分）----
        issues_raw = data.get("issues") if isinstance(data, dict) else None
        if not isinstance(issues_raw, list):
            logger.warning(
                "sample_audit_parse_failed | session=%s | template=%s | issues_type=%s",
                state.get("session_id"), template_label, type(issues_raw).__name__,
            )
            await _record_failed({"error": "审校输出缺少 issues 数组，跳过修正"})
            return None
        issues = [item for item in issues_raw if isinstance(item, dict)][:_SAMPLE_AUDIT_MAX_ISSUES]

        # ---- 规则确认后修正（防 LLM 乱改：存在性 + 非空异值 + 类型校验三重确认）----
        applied: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for item in issues:
            field_key = str(item.get("field") or "").strip()
            entry = {
                "field": field_key,
                "problem": str(item.get("problem") or "").strip()[:200],
            }
            field_def = scalar_defs.get(field_key)
            if field_def is None:
                skipped.append({**entry, "reason": "字段不存在或非标量字段（表格行本轮跳过）"})
                continue
            suggestion = item.get("suggestion")
            if suggestion is None or str(suggestion) == "":
                skipped.append({**entry, "reason": "建议修正值为空"})
                continue
            current = _scalar_value_of(filled_data, field_key)
            if suggestion == current:
                skipped.append({**entry, "reason": "建议值与现值相同"})
                continue
            normalized, cast_error = _ENGINE.cast_value(suggestion, field_def)
            if cast_error or normalized is None:
                skipped.append({**entry, "reason": f"类型校验未通过：{cast_error or '空值'}"})
                continue
            if not _write_scalar_value(filled_data, str(field_def.get("section_key")), field_key, normalized):
                skipped.append({**entry, "reason": "填充结果中未找到该字段（跳过写回）"})
                continue
            applied.append({**entry, "old": current, "new": normalized})

        # ---- 修正后重算置信度：G4 必填缺失封顶逻辑重新应用（语义不削弱）----
        # G-C：重算段整体包裹 try/except——重算异常（Schema 异常 / 置信度计算失败等）
        # 不得炸出置信度主链路，按「不阻断」承诺 WARNING + failed 留痕后返回 None
        # （调用方保持原分数原数据；修正发生在 deepcopy 副本上，原数据天然不受污染）
        try:
            fresh_missing = list(
                (_ENGINE.validate_fill(schema, filled_data).get("missing_required_fields")) or []
            )
            score_after, details_new = _CONFIDENCE.compute(
                schema, filled_data, mapping_items, type_errors=type_errors,
                # G1（QL-03 评审）：审校重算保留待补清单——按修正后内容过滤，人工/审校补上的字段自动移出
                pending_fields=still_pending_fields(pending_fields or [], filled_data),
            )
            if fresh_missing:
                details_new = dict(details_new)
                details_new["missing_required_fields"] = fresh_missing
                details_new["required_missing_penalty"] = True
                score_after = round(min(score_after, _REQUIRED_MISSING_SCORE_CAP), 4)
                details_new["confidence_score"] = score_after
                logger.warning(
                    "sample_audit_recompute_capped | session=%s | template=%s | missing=%d | score=%s",
                    state.get("session_id"), template_label, len(fresh_missing), score_after,
                )
        except Exception as exc:  # noqa: BLE001 - 重算失败不阻断置信度主链路
            logger.warning(
                "sample_audit_recompute_failed | session=%s | template=%s | error=%s",
                state.get("session_id"), template_label, exc,
            )
            await _record_failed({"error": f"修正后重算置信度失败：{str(exc)[:200]}"})
            return None
        details_new = dict(details_new)
        details_new["sample_audit"] = {
            "issues": len(issues),
            "applied": applied,
            "skipped": skipped,
            "score_before": score_before,
            "score_after": score_after,
        }
        await self.record_tool_step(
            state, ctx, phase=StepPhase.OTHER.value, agent=self.role,
            tool="sample_audit", content="抽样带 LLM 审校",
            input_data={"template": template_label, "score_before": score_before},
            output_data={"issues": len(issues), "applied": len(applied),
                         "skipped": len(skipped), "score_after": score_after},
            duration_ms=int((time.perf_counter() - started) * 1000),
        )
        logger.info(
            "sample_audit_done | session=%s | template=%s | issues=%d | applied=%d | "
            "skipped=%d | score %s -> %s",
            state.get("session_id"), template_label, len(issues), len(applied),
            len(skipped), score_before, score_after,
        )
        return {
            "filled_data": filled_data,
            "score": score_after,
            "details": details_new,
            "missing_required": fresh_missing,
        }

    @staticmethod
    def _rebuild_mapping_items(raw: Any) -> list[FieldMappingItem]:
        """从 state / 模板产出的 dict 清单重建 FieldMappingItem（与既有置信度计算同口径）。"""
        return [
            FieldMappingItem(**{k: v for k, v in item.items()
                                if k in ("key", "label", "value", "confidence", "source", "evidence", "evidence_state")})
            for item in (raw or []) if isinstance(item, dict)
        ]

    @staticmethod
    def _as_score(value: Any) -> float:
        """分数安全转换（非法值按 0 处理 → 落带外，不触发审校）。"""
        try:
            return float(value or 0.0)
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _confidence_tier(item: FieldMappingItem) -> str:
        """字段分档标签（QL-05 抽样审校标注；非 LLM 链字段返回空串不标注）。

        verified/unverified 直接取证据状态；无状态但 source=llm → no_evidence
        （0.85 基线档）；retained（沿用旧值）→ retained；其余规则命中不标注。
        """
        if item.evidence_state:
            return item.evidence_state
        if item.source == "llm":
            return "no_evidence"
        if item.source == "retained":
            return "retained"
        return ""

    @staticmethod
    def _build_sample_audit_messages(
        *,
        schema: dict[str, Any],
        filled_data: dict[str, Any],
        mapping_items: list[FieldMappingItem],
        audit_prompt: Optional[str],
    ) -> list[dict[str, str]]:
        """构造审校调用消息：system = 会话 audit 提示词前缀 + 固定约束缀尾。

        QL-05：证据开关开启时字段清单附分档标签（verified/unverified/no_evidence/
        retained），约束缀尾追加「unverified 字段优先复核」；开关关闭时提示词与
        现状逐字节一致（分档段整体短路）。
        """
        from app.config import get_settings

        constraint = (
            "你是职业卫生填报结果的审校员。对照模板字段清单、当前填充值与字段证据，"
            "只检查以下问题：值贴错字段、单位错位、表格行串行、明显不合规的值。"
            "仅输出 JSON：{\"issues\": [{\"field\": \"字段key\", \"problem\": "
            "\"问题描述\", \"suggestion\": \"建议修正值\"}]}；只提有把握的问题；"
            "不得虚构字段或值；无问题时输出 {\"issues\": []}。"
        )
        evidence_on = get_settings().extract_evidence_enabled
        if evidence_on:
            constraint += (
                "字段分档说明：verified=证据引文已比对命中资料原文；"
                "unverified=引文未命中（疑改写/编造），须优先复核；"
                "no_evidence=无证据 LLM 取值；retained=沿用旧值无新鲜证据。"
                "请优先复核 unverified 字段。"
            )
        system_prompt = (
            f"{str(audit_prompt).strip()}\n\n{constraint}"
            if audit_prompt and str(audit_prompt).strip() else constraint
        )
        # 字段清单（key/label/type/required，含表格列）；开启分档时附 QL-05 标签
        tier_map = (
            {item.key: AuditorWorker._confidence_tier(item) for item in mapping_items}
            if evidence_on else {}
        )
        field_lines = [
            f"- {f.get('key')} | {f.get('label')} | {f.get('type') or 'string'} | "
            f"{'必填' if f.get('required') else '选填'}"
            + (f" | 分档:{tier_map[str(f.get('key'))]}"
               if tier_map.get(str(f.get("key"))) else "")
            for f in _ENGINE.flatten_fields(schema)
        ]
        table_col_lines = [
            f"- [{table.get('section_key')}] {col.get('key')} | {col.get('label')} | "
            f"{col.get('type') or 'string'} | {'必填' if col.get('required') else '选填'}"
            for table in _ENGINE.flatten_tables(schema)
            for col in (table.get("columns") or [])
        ]
        # 当前填充值（标量值 + 表格行抽样前 10 行）
        values_map = _ENGINE.extract_field_values(filled_data)
        value_lines = [
            f"- {key} = {json.dumps(value, ensure_ascii=False, default=str)}"
            for key, value in list(values_map.items())[:80]
        ]
        table_row_lines = [
            json.dumps(row, ensure_ascii=False, default=str)
            for section in filled_data.get("sections") or []
            if isinstance(section, dict) and isinstance(section.get("table"), dict)
            for row in (section["table"].get("rows") or [])[:10]
        ]
        # 字段证据摘要（field_mapping 的 source/confidence）
        evidence_lines = [
            f"- {item.key}: source={item.source} confidence={item.confidence}"
            + (f" evidence={str(item.evidence)[:80]}" if item.evidence else "")
            for item in mapping_items[:80]
        ]
        user_parts = ["模板标量字段（key | label | type | 必填）：", *(field_lines or ["（无）"])]
        if table_col_lines:
            user_parts += ["表格列（[章节] key | label | type | 必填）：", *table_col_lines]
        user_parts += ["当前标量填充值：", *(value_lines or ["（无）"])]
        if table_row_lines:
            user_parts += ["表格行（前 10 行 JSON）：", *table_row_lines]
        user_parts += ["字段证据：", *(evidence_lines or ["（无映射证据）"])]
        user_parts.append("请审校以上填充值，仅输出约定格式的 JSON。")
        return [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": "\n".join(user_parts)},
        ]

    async def _node_review_routing(self, state: AgentState, ctx: HarnessContext) -> dict[str, Any]:
        """三级审核路由（CF-02）：≥0.95 auto / 0.85~0.94 sampling / <0.85 manual。

        多模板批量：逐模板独立路由，state 级取首个模板值兼容既有消费方。
        """
        async def _run() -> dict[str, Any]:
            async def _route() -> dict[str, Any]:
                outputs = [out for out in (state.get("template_outputs") or []) if isinstance(out, dict)]
                if len(outputs) > 1 and (state.get("generation_type") or "form") == "form":
                    first_strategy = ""
                    first_status = ReviewStatus.PENDING.value
                    for out in outputs:
                        strategy = _CONFIDENCE.route(float(out.get("confidence_score") or 0.0))
                        out["review_strategy"] = strategy
                        out["review_status"] = (
                            ReviewStatus.AUTO_APPROVED.value if strategy == "auto_approve"
                            else ReviewStatus.PENDING.value
                        )
                        if not first_strategy:
                            first_strategy = strategy
                            first_status = out["review_status"]
                    logger.info("review_routing_multi | templates=%d | first=%s", len(outputs), first_strategy)
                    return {
                        "review_strategy": first_strategy,
                        "review_status": first_status,
                        "template_outputs": outputs,
                    }
                strategy = _CONFIDENCE.route(float(state.get("confidence_score") or 0.0))
                return {"review_strategy": strategy, "review_status": (
                    ReviewStatus.AUTO_APPROVED.value if strategy == "auto_approve"
                    else ReviewStatus.PENDING.value
                )}

            result = await _route()
            # 工具级留痕：审核分级路由（输入分数 → 策略/状态）
            await self.record_tool_step(
                state, ctx, phase=StepPhase.OTHER.value, agent=self.role,
                tool="review_route", content="审核分级路由",
                input_data={"confidence_score": state.get("confidence_score")},
                output_data={"strategy": result.get("review_strategy"),
                             "review_status": result.get("review_status")},
            )
            return result
        return await self.tracked(state, ctx, phase=StepPhase.OTHER.value, func=_run,
                                  content="审核分级路由")

    async def _node_auto_approve(self, state: AgentState, ctx: HarnessContext) -> dict[str, Any]:
        """auto_approve / sampling_review 分支：标记状态（落库由 graph 汇总节点完成）。"""
        async def _run() -> dict[str, Any]:
            return {"review_status": ReviewStatus.AUTO_APPROVED.value
                    if state.get("review_strategy") == "auto_approve" else ReviewStatus.PENDING.value}
        return await self.tracked(state, ctx, phase=StepPhase.OTHER.value, func=_run,
                                  content="审核策略执行", emit=False)

    async def _node_manual_review(self, state: AgentState, ctx: HarnessContext) -> dict[str, Any]:
        """manual_review 分支：强制人工审核，不可自动通过。"""
        async def _run() -> dict[str, Any]:
            logger.info("manual_review_required | session=%s | score=%s",
                        state.get("session_id"), state.get("confidence_score"))
            return {"review_status": ReviewStatus.PENDING.value}
        return await self.tracked(state, ctx, phase=StepPhase.OTHER.value, func=_run,
                                  content="低置信度，转人工审核", emit=False)


def _scalar_value_of(filled_data: dict[str, Any], key: str) -> Any:
    """读取填充结果中的标量字段现值（未找到返回 None）。"""
    for section in filled_data.get("sections") or []:
        if not isinstance(section, dict):
            continue
        fields = section.get("fields")
        if isinstance(fields, dict) and key in fields:
            return fields[key]
    return None


def _write_scalar_value(filled_data: dict[str, Any], section_key: str, key: str, value: Any) -> bool:
    """把审校修正值写回填充结果的对应章节字段（写回成功返回 True）。

    只覆盖已存在的键（字段结构由 schema_validate 保证与模板同构），不新增/删除字段，
    满足「字段不可缺、不可增」的模板一致性红线。
    """
    for section in filled_data.get("sections") or []:
        if not isinstance(section, dict):
            continue
        fields = section.get("fields")
        if (
            isinstance(fields, dict)
            and key in fields
            and (not section_key or section.get("key") == section_key)
        ):
            fields[key] = value
            return True
    return False
