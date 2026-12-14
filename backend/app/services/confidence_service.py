# -*- coding: utf-8 -*-
"""置信度评估服务（CF-01 四维加权 + CF-02 三级路由）。

评分维度（v6.0 §6.9 / 角色定义 §4）：
- ``entity_recognition``  实体识别准确率：字段映射证据强度均值
- ``relation_extraction`` 关系抽取准确率：字段类型/枚举/日期等关系约束满足率
- ``logic_consistency``   逻辑推理一致性：跨字段逻辑校验与类型错误率
- ``data_completeness``   数据完整性：必填字段填充率（权重高于可选字段）

路由（强制约束）：score ≥ 0.95 → ``auto_approve``；0.85 ≤ score < 0.95 → ``sampling_review``；
score < 0.85 → ``manual_review``（不可自动通过）。
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Optional

from app.config import get_settings
from app.constants import ReviewStrategy
from app.core.template_engine import FieldMappingItem, TemplateEngine
from app.services.llm_extract_service import FIELD_CONFIDENCE_CAP, FIELD_CONFIDENCE_TYPE_BONUS
from app.utils.logging import get_logger, log_calls

logger = get_logger(__name__)

_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}")
# 跨字段逻辑规则：同一填充数据中需同时成立的关系（P0 内置规则集）
LOGIC_RULES: tuple[tuple[str, str, str], ...] = (
    ("sampling_date", "sample_handover_date", "date_order"),
    ("sampling_start_time", "sampling_end_time", "time_order"),
    ("report_no", "task_no", "coexist"),
    ("writer", "reviewer", "distinct"),
    ("reviewer", "approver", "distinct"),
)


class ConfidenceService:
    """置信度计算与分级路由。"""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._engine = TemplateEngine()

    # ---------------------------------------------------------------- 计算
    @log_calls
    def compute(
        self,
        schema: dict[str, Any],
        filled_data: dict[str, Any],
        mapping_items: Optional[list[FieldMappingItem]] = None,
        type_errors: Optional[list[dict[str, Any]]] = None,
        *,
        pending_fields: Optional[list[dict[str, Any]]] = None,
        arithmetic_violations: Optional[list[dict[str, Any]]] = None,
    ) -> tuple[float, dict[str, Any]]:
        """计算综合置信度，返回 (0~1 分值, confidence_details 明细)。

        Args:
            schema: 模板 Schema。
            filled_data: 填充结果（与 Schema 同构）。
            mapping_items: 字段映射明细（含各字段证据置信度）。
            type_errors: 填充阶段类型错误清单。
            pending_fields: 待补清单（QL-03，``[{key, label, reason}]``，抽取链路
                产出的空值原因分类；None/空时不写键，输出与现状逐字节一致）。
            arithmetic_violations: 算术一致性违规清单（阶段三批次③；
                None/空时不写键、不扣分，输出与现状逐字节一致）。
        """
        weights = {
            "entity_recognition": self._settings.confidence_weight_entity,
            "relation_extraction": self._settings.confidence_weight_relation,
            "logic_consistency": self._settings.confidence_weight_logic,
            "data_completeness": self._settings.confidence_weight_completeness,
        }
        fields = self._engine.flatten_fields(schema)
        values = self._engine.extract_field_values(filled_data)
        mapping = {item.key: item for item in (mapping_items or [])}
        type_errors = type_errors or []
        # 表格单元格（2026-10-24 修复）：此前四维只遍历标量字段，纯表格模板（如 GBZ 331
        # 附录 C 调查记录表）的单元格填写情况完全不参与评分——空表与满表恒等于 33.3%
        #（entity=0/completeness=0/logic=1，relation 无约束被权重重分配后 0.25/0.75）。
        # 现将单元格展开后并入 entity/relation/completeness 三维，置信度反映真实填写率。
        table_cells = self._collect_table_cells(schema, filled_data)
        # 字段级证据引文（QL-01）：verified/unverified 计数与重抽候选；仅存在带状态
        # 字段时写入 details（空态不添键，保证关闭态输出逐字节一致）
        evidence_verified_count = sum(
            1 for item in mapping.values() if item.evidence_state == "verified"
        )
        unverified_candidates = sorted(
            key for key, item in mapping.items() if item.evidence_state == "unverified"
        )

        entity_score, low_confidence = self._entity_dimension(fields, values, mapping, table_cells=table_cells)
        relation_score, relation_issues, relation_checks = self._relation_dimension(
            fields, values, table_cells=table_cells
        )
        logic_score, logic_issues = self._logic_dimension(
            values, type_errors, arithmetic_violations=arithmetic_violations
        )
        completeness_score, missing_fields, missing_table_cells = self._completeness_dimension(
            fields, values, table_cells=table_cells
        )

        scores = {
            "entity_recognition": round(entity_score, 4),
            "relation_extraction": round(relation_score, 4),
            "logic_consistency": round(logic_score, 4),
            "data_completeness": round(completeness_score, 4),
        }
        if relation_checks == 0:
            # 关系维度无证据（模板无可验约束，纯字符串字段）：不再使用 0.6 保守中值
            # 参与加权（恒值导致置信度区分度失真），改为把该维度权重按比例重分配给
            # 其余三个有证据维度；details 加标记键说明（只加键向后兼容）
            denom = sum(weights[k] for k in scores if k != "relation_extraction") or 1.0
            score = sum(
                scores[k] * weights[k] for k in scores if k != "relation_extraction"
            ) / denom
        else:
            weight_total = sum(weights.values()) or 1.0
            score = sum(scores[k] * weights[k] for k in scores) / weight_total
        score = round(min(max(score, 0.0), 1.0), 4)

        evidence_entries: list[dict[str, Any]] = []
        # QL-05：字段级分档分数记录（evidence_field_confidence 产出的档位 + 类型加分）。
        # 加分前提=cast_value 类型校验通过（type_errors 无该字段）；分数封顶 0.94，
        # **任何字段级分数（含加分后）不得 ≥0.95 进入自动通过带**。加分只落
        # evidence[].field_confidence 记录，不改综合分与 entity 维度均值（既有
        # 分数体系不漂移）。证据开关关闭时整段短路——evidence 条目零新增键，
        # 输出与现状逐字节一致。
        type_error_fields = {
            str(err.get("field")) for err in type_errors if err.get("field")
        }
        for key in sorted(mapping):
            item = mapping[key]
            if item.value in (None, ""):
                continue
            entry: dict[str, Any] = {
                "field": key,
                "source": item.source,
                "evidence": item.evidence,
                "confidence": item.confidence,
            }
            # 只加键不删键：无证据状态（""）不写入，关闭态输出与现状逐字节一致
            if item.evidence_state:
                entry["evidence_state"] = item.evidence_state
            if (
                self._settings.extract_evidence_enabled
                # LLM 链字段：带证据状态（llm_verified/llm_unverified）或无证据兜底
                #（source=llm，no_evidence 基线 0.85 同享加分与封顶口径）
                and (item.evidence_state or item.source == "llm")
                and key not in type_error_fields
            ):
                entry["field_confidence"] = round(
                    min(item.confidence + FIELD_CONFIDENCE_TYPE_BONUS, FIELD_CONFIDENCE_CAP), 4,
                )
            evidence_entries.append(entry)
        details: dict[str, Any] = {
            "confidence_score": score,
            "weights": weights,
            "dimensions": scores,
            "low_confidence_fields": low_confidence,
            "missing_fields": missing_fields,
            "relation_issues": relation_issues,
            "logic_issues": logic_issues,
            "type_error_count": len(type_errors),
            "evidence": evidence_entries,
            "computed_at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        }
        if evidence_verified_count or unverified_candidates:
            details["extract_evidence"] = {
                "verified_count": evidence_verified_count,
                "unverified_count": len(unverified_candidates),
                "reextract_candidates": unverified_candidates,
            }
        # 待补清单汇总（QL-03，显式可空协议）：抽取链路产出的空值原因分类，让
        # 「没填」可解释、可追问。非空才写键——既有消费方与关闭态输出不受影响
        # （只加键向后兼容，与 extract_evidence 块同口径）。
        if pending_fields:
            details["pending_fields"] = {
                "fields": list(pending_fields),
                "count": len(pending_fields),
            }
        if relation_checks == 0:
            details["relation_dimension"] = "no_checks_weights_redistributed"
        # 表格单元格统计（只加键向后兼容）：有表格时记录单元格总数与未填数，
        # 让「没填」在表格型模板上同样可解释（missing_fields 仍只列标量字段键）
        if table_cells:
            details["table_cells"] = {
                "total": len(table_cells),
                "missing": missing_table_cells,
            }
        logger.info(
            "confidence_computed | score=%s strategy=%s missing=%d",
            score, self.route(score), len(missing_fields),
        )
        return score, details

    @staticmethod
    def _collect_table_cells(
        schema: dict[str, Any], filled_data: dict[str, Any]
    ) -> list[tuple[dict[str, Any], Any]]:
        """展开填充结果的表格单元格为 ``(列定义, 值)`` 列表（供四维评分使用）。

        列定义优先取模板 Schema 的列（含 type/required 约束），缺失时回退填充结果
        自带的列头（人工编辑保留列头一致，两处等价）。
        """
        schema_tables = {
            section.get("key"): section.get("table")
            for section in schema.get("sections", []) or []
            if section.get("table")
        }
        cells: list[tuple[dict[str, Any], Any]] = []
        for section in filled_data.get("sections", []) or []:
            table = section.get("table")
            if not isinstance(table, dict):
                continue
            schema_table = schema_tables.get(section.get("key")) or table
            columns = {
                col.get("key"): col for col in (schema_table.get("columns") or []) if col.get("key")
            }
            for row in table.get("rows", []) or []:
                if not isinstance(row, dict):
                    continue
                for key, col in columns.items():
                    cells.append((col, row.get(key)))
        return cells

    @staticmethod
    def _entity_dimension(
        fields: list[dict[str, Any]],
        values: dict[str, Any],
        mapping: dict[str, FieldMappingItem],
        *,
        table_cells: Optional[list[tuple[dict[str, Any], Any]]] = None,
    ) -> tuple[float, list[dict[str, Any]]]:
        """实体识别维度：已映射字段证据置信度均值（无映射输入时按是否填充保守估计）。

        表格单元格同口径并入：有列级映射用映射置信度，无映射保守计 0.5。
        """
        scored: list[float] = []
        low_confidence: list[dict[str, Any]] = []
        for fld in fields:
            key = fld.get("key")
            value = values.get(key)
            if value in (None, ""):
                continue
            item = mapping.get(key)
            confidence = item.confidence if item and item.confidence > 0 else (0.6 if item else 0.5)
            scored.append(confidence)
            if confidence < 0.7:
                low_confidence.append(
                    {"field": key, "confidence": round(confidence, 4), "source": item.source if item else "none"}
                )
        for col, value in table_cells or []:
            if value in (None, ""):
                continue
            item = mapping.get(col.get("key"))
            confidence = item.confidence if item and item.confidence > 0 else (0.6 if item else 0.5)
            scored.append(confidence)
        return (sum(scored) / len(scored)) if scored else 0.0, low_confidence

    @staticmethod
    def _relation_dimension(
        fields: list[dict[str, Any]],
        values: dict[str, Any],
        *,
        table_cells: Optional[list[tuple[dict[str, Any], Any]]] = None,
    ) -> tuple[float, list[dict[str, Any]], int]:
        """关系抽取维度：类型约束（日期/数值/枚举）满足率。

        表格单元格按列定义的类型约束同口径并入检查集。

        Returns:
            ``(score, issues, checks_count)``——``checks_count=0`` 表示该模板无任何
            可验约束（纯字符串字段），维度无证据（调用方应重分配权重而非使用 0.6
            保守中值，避免置信度区分度失真）。
        """
        checks: list[tuple[bool, str]] = []
        cell_fields = [
            {**(col or {}), "key": f"table.{col.get('key')}", "_cell": value}
            for col, value in table_cells or []
        ]
        for fld in [*fields, *cell_fields]:
            key, ftype = fld.get("key"), fld.get("type") or "string"
            value = fld["_cell"] if "_cell" in fld else values.get(key)
            if value in (None, ""):
                continue
            if ftype == "date":
                ok = isinstance(value, str) and bool(_DATE_PATTERN.match(value))
                checks.append((ok, f"{key} 日期格式"))
                if not ok:
                    continue
            if ftype in ("number", "integer"):
                try:
                    float(value)
                    checks.append((True, f"{key} 数值类型"))
                except (TypeError, ValueError):
                    checks.append((False, f"{key} 数值类型"))
                continue
            if ftype == "enum":
                options = [str(opt) for opt in (fld.get("options") or [])]
                if options:
                    checks.append((str(value) in options, f"{key} 枚举取值"))
                continue
            if fld.get("max_length"):
                checks.append((len(str(value)) <= int(fld["max_length"]), f"{key} 长度约束"))
        if not checks:
            return 0.6, [], 0
        passed = sum(1 for ok, _ in checks if ok)
        issues = [{"rule": label} for ok, label in checks if not ok]
        return passed / len(checks), issues, len(checks)

    @staticmethod
    def _logic_dimension(
        values: dict[str, Any],
        type_errors: list[dict[str, Any]],
        *,
        arithmetic_violations: Optional[list[dict[str, Any]]] = None,
    ) -> tuple[float, list[dict[str, Any]]]:
        """逻辑一致性维度：内置跨字段规则 + 类型错误惩罚 + 算术违规扣分。

        算术违规（阶段三批次③）：有内置逻辑检查（total>0）时每条按一条**失败逻辑
        检查**计入分母（复用既有 satisfied/total 口径）；模板无内置规则且违规为
        唯一检查源（total==0）时走独立单调口径（审查 G3 裁定，防 1 条违规断崖
        归零与 20 条同分）：``logic = max(0.5, 1 - 0.05 × 违规条数)``（单调递减、
        0.5 地板、与条数成比例）。None/空清单时不写键、不扣分（关闭态逐字节一致）。
        """
        total, satisfied, issues = 0, 0, []
        for left, right, rule in LOGIC_RULES:
            lv, rv = values.get(left), values.get(right)
            if lv in (None, "") and rv in (None, ""):
                continue  # 双方均未填写时不参与评分
            total += 1
            if rule == "date_order":
                ok = ConfidenceService._compare_dates(lv, rv) >= 0
            elif rule == "time_order":
                ok = str(lv) <= str(rv)
            elif rule == "coexist":
                ok = bool(lv) and bool(rv)
            else:  # distinct
                ok = not (lv and rv and str(lv).strip() == str(rv).strip())
            if ok:
                satisfied += 1
            else:
                issues.append({"rule": rule, "fields": [left, right]})
        violation_count = len(arithmetic_violations or [])
        for item in arithmetic_violations or []:
            issues.append({"rule": "arithmetic_check", "field": str(item.get("field") or "")})
        if total > 0:
            # 既有口径：每条算术违规按一条失败逻辑检查计入分母（satisfied 不变）
            base = satisfied / (total + violation_count)
        elif violation_count:
            # G3 地板口径：无内置规则时违规为唯一检查源，单调递减有地板
            base = max(0.5, 1 - 0.05 * violation_count)
        else:
            base = 1.0
        penalty = min(0.1 * len(type_errors), 0.4)
        return max(base - penalty, 0.0), issues

    @staticmethod
    def _compare_dates(left: Any, right: Any) -> int:
        """比较两个日期字符串（无法解析时返回 0 视为不违规）。"""
        def parse(value: Any) -> Optional[datetime]:
            try:
                return datetime.strptime(str(value)[:10], "%Y-%m-%d")
            except (TypeError, ValueError):
                return None

        lv, rv = parse(left), parse(right)
        if lv is None or rv is None:
            return 0
        if lv < rv:
            return -1
        return 0 if lv == rv else 1

    @staticmethod
    def _completeness_dimension(
        fields: list[dict[str, Any]],
        values: dict[str, Any],
        *,
        table_cells: Optional[list[tuple[dict[str, Any], Any]]] = None,
    ) -> tuple[float, list[str], int]:
        """数据完整性维度：必填字段权重 3、可选字段权重 1 的填充率。

        表格单元格同口径并入（必填列权重 3、可选列 1）；返回值新增未填单元格数，
        ``missing`` 名单仍只列标量字段键（单元格缺口经 details["table_cells"] 呈现）。
        """
        total_weight, filled_weight = 0.0, 0.0
        missing: list[str] = []
        missing_cells = 0
        for fld in fields:
            key = fld.get("key")
            weight = 3.0 if fld.get("required") else 1.0
            total_weight += weight
            value = values.get(key)
            if value in (None, ""):
                missing.append(key)
            else:
                filled_weight += weight
        for col, value in table_cells or []:
            weight = 3.0 if col.get("required") else 1.0
            total_weight += weight
            if value in (None, ""):
                missing_cells += 1
            else:
                filled_weight += weight
        if total_weight == 0:
            return 0.0, missing, 0
        return filled_weight / total_weight, missing, missing_cells

    def compute_conversational(
        self,
        *,
        knowledge_hits: int = 0,
        has_summary: bool = False,
        has_items: bool = False,
        provider: Optional[str] = None,
    ) -> tuple[float, dict[str, Any]]:
        """非表单生成（知识问答 / 检测方案 / 项目推荐 / 采样方法 / 结果评价）的置信度。

        无模板 Schema 时四维按证据重估（避免空 Schema 退化值：
        entity=0/relation=0.6/logic=1/completeness=0 按默认权重恒等于 0.4）：
        - entity_recognition：标准知识库检索命中数（证据可追溯性）；
        - relation_extraction：0.6 保守中值（无结构化约束可验）；
        - logic_consistency：1.0（无跨字段规则可违反）；
        - data_completeness：答案结构完整性（summary / items）。
        Mock LLM（无 API Key 的规则兜底）整体降权，保持人工审核路由。
        """
        entity = min(0.9, 0.4 + 0.1 * max(knowledge_hits, 0))
        completeness = 0.8 if (has_summary and has_items) else (0.5 if has_summary else 0.2)
        scores = {
            "entity_recognition": round(entity, 4),
            "relation_extraction": 0.6,
            "logic_consistency": 1.0,
            "data_completeness": round(completeness, 4),
        }
        weights = {
            "entity_recognition": self._settings.confidence_weight_entity,
            "relation_extraction": self._settings.confidence_weight_relation,
            "logic_consistency": self._settings.confidence_weight_logic,
            "data_completeness": self._settings.confidence_weight_completeness,
        }
        weight_total = sum(weights.values()) or 1.0
        score = sum(scores[k] * weights[k] for k in scores) / weight_total
        mock_degraded = str(provider or "").strip().lower() == "mock"
        if mock_degraded:
            score *= 0.85
        score = round(min(max(score, 0.0), 1.0), 4)
        details: dict[str, Any] = {
            "confidence_score": score,
            "confidence_source": "conversational",
            "weights": weights,
            "dimensions": scores,
            "knowledge_hits": max(knowledge_hits, 0),
            "mock_degraded": mock_degraded,
            "missing_fields": [],
            "computed_at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        }
        logger.info(
            "confidence_conversational | score=%s | knowledge_hits=%d | mock=%s",
            score, max(knowledge_hits, 0), mock_degraded,
        )
        return score, details

    # ---------------------------------------------------------------- 路由
    @log_calls
    def route(self, score: float) -> str:
        """三级审核路由（边界值：0.95 含于 auto_approve，0.85 含于 sampling_review）。"""
        settings = self._settings
        if score >= settings.confidence_auto_approve_threshold:
            return ReviewStrategy.AUTO_APPROVE.value
        if score >= settings.confidence_sampling_threshold:
            return ReviewStrategy.SAMPLING_REVIEW.value
        return ReviewStrategy.MANUAL_REVIEW.value
