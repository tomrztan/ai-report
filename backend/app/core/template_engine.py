# -*- coding: utf-8 -*-
"""模板精准填充引擎（RT-07 Schema 校验 / AG-05 精准填充 / FG-01~05）。

强制约束（v6.0）：
1. 填充结果与 ``schema_json`` 100% 一致 —— 章节结构、字段名称/顺序/类型、表格列头完全一致；
2. 空字段保留占位（``null`` 或模板定义的占位值），禁止删除/合并/跳过；
3. 表格行数按实际数据动态生成，行结构（列头与顺序）与模板一致；
4. 输出结构化 JSON，并附 ``missing_fields`` 与字段级映射置信度。

模板 Schema 约定（本项目唯一契约，seeds 与 docx 解析器共同遵守）::

    {
      "schema_version": "1.0",
      "template_no": "GBZ331-APPENDIX-B",
      "title": "现场采样计划表",
      "placeholder": None,
      "sections": [
        {"key": "basic_info", "title": "一、基本信息", "order": 1,
         "fields": [{"key": "client_name", "label": "用人单位名称",
                     "type": "string", "required": True, "max_length": 256}]},
        {"key": "sampling_points", "title": "二、采样点设置", "order": 2,
         "table": {"columns": [{"key": "point_no", "label": "采样点编号", "type": "string"}],
                   "row_rule": {"dynamic": True, "min_rows": 1}}}
      ]
    }
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from difflib import SequenceMatcher
from typing import Any, Iterable, Optional

from app.utils.logging import get_logger, log_calls

logger = get_logger(__name__)

SUPPORTED_FIELD_TYPES: tuple[str, ...] = ("string", "text", "number", "integer", "date", "boolean", "enum", "image")
DEFAULT_PLACEHOLDER: None = None

# 常见字段同义词（规则映射兜底；LLM 可用时优先使用 LLM 映射结果）
FIELD_SYNONYMS: dict[str, tuple[str, ...]] = {
    "client_name": ("用人单位", "委托单位", "企业名称", "受检单位", "单位名称"),
    "task_no": ("任务编号", "委托编号", "单据编号"),
    "report_no": ("报告编号", "报告书编号"),
    "industry_type": ("行业", "行业类别", "行业类型"),
    "process_desc": ("生产工艺", "工艺流程", "生产工序", "工艺描述"),
    "detection_type": ("检测类型", "检测类别"),
    "sampling_date": ("采样日期", "现场采样日期"),
    "sample_no": ("样品编号", "样品号"),
    "hazard_factor": ("危害因素", "职业病危害因素", "有害因素"),
    "detection_basis": ("检测依据", "检验依据", "评价依据"),
    "writer": ("编写人", "编制人", "记录人"),
    "reviewer": ("审核人", "校核人"),
    "approver": ("签发人", "批准人"),
    "sampler": ("采样人员", "采样人", "采样员"),
    "companion": ("陪同人员", "陪同人"),
    "sample_amount": ("采样流量", "采样体积", "样品量"),
    "instrument": ("仪器", "仪器名称", "设备名称"),
    "analysis_method": ("分析方法", "检验方法"),
    "result": ("检测结果", "结果", "浓度"),
    "conclusion": ("结论", "评价结论"),
    # 调查表常见标签（真实 docx 表格 label 与模板 label 存在措辞差异，精确匹配兜底）
    "legal_representative": ("法定代表人", "主要负责人", "法定代表人或主要负责人"),
    "contact_name": ("联系人", "职业卫生管理联系人", "管理人员"),
    "contact_email": ("邮箱", "电子邮箱"),
    "fax_no": ("传真号码", "传真号"),
    "registered_address": ("注册地址", "单位地址"),
    "employee_count": ("职工人数", "在册职工", "从业人员数"),
    "dispatch_worker_count": ("劳务派遣人员", "派遣人员数量"),
    "enterprise_scale": ("企业规模类型", "规模类型"),
    # 调查表常见表格列标签（2026-12-03 片段精选提速）：GBZ 331 C 系表格列 key 此前
    # 无同义词，片段相关性评分只按 label 原文子串命中，调查报告措辞（工种/车间/
    # 原辅材料/物质形态…）与模板 label（操作岗位/工作场所/物料名称/物理状态…）
    # 系统性错位 → 噪音片段与目标片段同分、精选失效（session e3310336 实证）。
    # 同步惠及 key_values_to_structured 白名单与导入器 label→key 推断
    "unit": ("单元",),
    "workshop": ("工作场所", "车间", "作业点", "工作地点"),
    "device_name": ("设备名称", "设备情况", "设备"),
    "model_spec": ("型号及规格", "型号规格", "规格型号"),
    "device_total": ("总数", "数量", "台数"),
    "device_running": ("运行台数", "运行数量"),
    "post": ("操作岗位", "岗位", "工种", "影响岗位"),
    "device_layout": ("设备布局", "布局位置", "布局"),
    "material_name": ("物料名称", "原辅材料", "原（辅）材料", "原料", "材料名称"),
    "main_components": ("主要成分", "成分"),
    "physical_state": ("物理状态", "物质形态", "形态"),
    "annual_output": ("年产量", "产量"),
    "packing_mode": ("包装方式", "包装形式", "包装"),
}


@dataclass
class FieldMappingItem:
    """单字段映射结果。"""

    key: str
    label: str
    value: Any = None
    confidence: float = 0.0
    source: str = "none"  # structured | text | synonym | fuzzy | llm | llm_verified | llm_unverified | history | none
    evidence: str = ""
    # 字段级证据引文状态（QL-01）：verified（quote 确定性校验命中资料原文）|
    # unverified（给了 quote 但不命中）| ""（无证据 / 非 LLM 来源；空值保证既有
    # 构造点与 confidence_details 输出逐字节不变）
    evidence_state: str = ""


@dataclass
class FillResult:
    """模板填充输出。"""

    filled_data: dict[str, Any]
    missing_fields: list[str] = field(default_factory=list)
    mapping_details: list[dict[str, Any]] = field(default_factory=list)
    type_errors: list[dict[str, Any]] = field(default_factory=list)
    schema_ok: bool = True


class TemplateEngine:
    """模板精准填充引擎（纯 Python 规则实现，可被 LLM 映射结果增强）。"""

    # ---------------------------------------------------------------- Schema
    @staticmethod
    def validate_schema(schema: dict[str, Any]) -> list[dict[str, str]]:
        """校验模板 Schema 完整性（RT-07），返回问题清单（空列表 = 通过）。"""
        errors: list[dict[str, str]] = []
        if not isinstance(schema, dict):
            return [{"field": "schema_json", "message": "Schema 必须为 JSON 对象"}]
        for key in ("template_no", "title", "sections"):
            if not schema.get(key):
                errors.append({"field": key, "message": f"缺少必填的 Schema 顶层属性 {key}"})
        sections = schema.get("sections") or []
        if not isinstance(sections, list) or not sections:
            errors.append({"field": "sections", "message": "sections 必须为非空数组"})
            return errors

        seen_sections: set[str] = set()
        for idx, section in enumerate(sections):
            path = f"sections[{idx}]"
            if not isinstance(section, dict):
                errors.append({"field": path, "message": "章节必须为对象"})
                continue
            section_key = section.get("key")
            if not section_key:
                errors.append({"field": f"{path}.key", "message": "章节缺少 key"})
            elif section_key in seen_sections:
                errors.append({"field": f"{path}.key", "message": f"章节 key 重复：{section_key}"})
            else:
                seen_sections.add(section_key)
            if not section.get("title"):
                errors.append({"field": f"{path}.title", "message": "章节缺少 title"})

            fields = section.get("fields") or []
            table = section.get("table") or {}
            if not fields and not table:
                errors.append({"field": f"{path}", "message": "章节必须包含 fields 或 table 定义"})
            for f_idx, fld in enumerate(fields):
                f_path = f"{path}.fields[{f_idx}]"
                if not fld.get("key"):
                    errors.append({"field": f"{f_path}.key", "message": "字段缺少 key"})
                if not fld.get("label"):
                    errors.append({"field": f"{f_path}.label", "message": "字段缺少 label"})
                ftype = fld.get("type") or "string"
                if ftype not in SUPPORTED_FIELD_TYPES:
                    errors.append({"field": f"{f_path}.type", "message": f"不支持的类型：{ftype}"})
                if ftype == "enum" and not fld.get("options"):
                    errors.append({"field": f"{f_path}.options", "message": "enum 字段必须提供 options"})

            if table:
                columns = table.get("columns") or []
                if not columns:
                    errors.append({"field": f"{path}.table.columns", "message": "表格缺少列头定义"})
                col_keys = [col.get("key") for col in columns]
                if len([k for k in col_keys if k]) != len(col_keys) or len(set(col_keys)) != len(col_keys):
                    errors.append({"field": f"{path}.table.columns", "message": "表格列 key 缺失或重复"})
                row_rule = table.get("row_rule") or {}
                if not row_rule:
                    errors.append({"field": f"{path}.table.row_rule", "message": "表格缺少行规则（dynamic/min_rows）"})
        return errors

    @staticmethod
    def flatten_fields(schema: dict[str, Any]) -> list[dict[str, Any]]:
        """按章节顺序展开所有标量字段（供映射与统计）。"""
        result: list[dict[str, Any]] = []
        for section in schema.get("sections", []) or []:
            for fld in section.get("fields", []) or []:
                item = dict(fld)
                item["section_key"] = section.get("key")
                result.append(item)
        return result

    @staticmethod
    def flatten_tables(schema: dict[str, Any]) -> list[dict[str, Any]]:
        """按章节顺序展开所有表格定义。"""
        result: list[dict[str, Any]] = []
        for section in schema.get("sections", []) or []:
            table = section.get("table")
            if table:
                result.append(
                    {
                        "section_key": section.get("key"),
                        "title": section.get("title"),
                        "columns": table.get("columns", []),
                        "row_rule": table.get("row_rule", {"dynamic": True, "min_rows": 1}),
                    }
                )
        return result

    # ---------------------------------------------------------------- 映射
    @log_calls
    def map_fields(
        self,
        schema: dict[str, Any],
        source_data: dict[str, Any],
        material_texts: Optional[list[str]] = None,
    ) -> list[FieldMappingItem]:
        """将多源数据映射到模板字段（规则式；置信度随证据强弱衰减）。

        Args:
            schema: 模板 Schema。
            source_data: 结构化键值（``{"fields": {...}}`` 或直接键值对）与表格数据。
            material_texts: 资料解析后的文本块（split_results.content_text）。

        Returns:
            字段映射明细列表（含每个字段的置信度与证据）。
        """
        fields = self.flatten_fields(schema)
        structured = dict(source_data.get("fields") or {})
        structured.update({k: v for k, v in source_data.items() if k != "fields" and not isinstance(v, dict)})
        texts = [t for t in (material_texts or []) if t]
        if source_data.get("text"):
            texts = [str(source_data["text"])] + texts

        items: list[FieldMappingItem] = []
        for fld in fields:
            key, label = fld.get("key", ""), fld.get("label", "")
            item = FieldMappingItem(key=key, label=label)
            # 1) 结构化键值精确命中
            if key in structured and structured[key] not in (None, ""):
                item.value, item.confidence, item.source = structured[key], 1.0, "structured"
                item.evidence = f"source_data.fields.{key}"
            else:
                hit = self._match_from_text(key, label, texts)
                item.value, item.confidence, item.source, item.evidence = hit
            # 类型归一化
            if item.value not in (None, ""):
                normalized, error = self.cast_value(item.value, fld)
                if error:
                    item.confidence = min(item.confidence, 0.5)
                else:
                    item.value = normalized
            items.append(item)
        logger.debug("map_fields done | fields=%d mapped=%d", len(items),
                     sum(1 for i in items if i.value not in (None, "")))
        return items

    def _match_from_text(self, key: str, label: str, texts: list[str]) -> tuple[Any, float, str, str]:
        """从自由文本中按「标签: 值」模式匹配字段值。"""
        candidates = [label] + list(FIELD_SYNONYMS.get(key, []))
        best: tuple[Any, float, str, str] = (None, 0.0, "none", "")
        for text in texts:
            for line in text.splitlines():
                line = line.strip()
                if not line:
                    continue
                normalized = line.replace("：", ":")
                if ":" not in normalized:
                    continue
                head, _, tail = normalized.partition(":")
                head_clean = head.strip().strip("*# ").strip()
                value = tail.strip().strip("*_ ").strip()
                if not value:
                    continue
                for cand in candidates:
                    if not cand:
                        continue
                    if head_clean == cand:
                        return value, 0.92, "text", line[:120]
                    ratio = SequenceMatcher(None, head_clean, cand).ratio()
                    if ratio >= 0.8 and ratio * 0.9 > best[1]:
                        best = (value, round(ratio * 0.9, 4), "fuzzy", line[:120])
        return best

    # ---------------------------------------------------------------- 类型
    @staticmethod
    def cast_value(value: Any, field_def: dict[str, Any]) -> tuple[Any, Optional[str]]:
        """按字段定义转换并校验类型；返回 (值, 错误信息)。"""
        ftype = field_def.get("type") or "string"
        try:
            if value is None or value == "":
                return None, None
            if ftype in ("string", "text"):
                text_value = str(value)
                max_length = field_def.get("max_length")
                if max_length and len(text_value) > int(max_length):
                    return text_value[: int(max_length)], f"超出最大长度 {max_length}"
                return text_value, None
            if ftype == "number":
                return float(value), None
            if ftype == "integer":
                return int(float(value)), None
            if ftype == "boolean":
                if isinstance(value, bool):
                    return value, None
                return str(value).strip().lower() in ("1", "true", "yes", "是", "有", "y"), None
            if ftype == "date":
                if isinstance(value, (datetime, date)):
                    return value.strftime("%Y-%m-%d"), None
                text_value = str(value).strip().replace("/", "-").replace(".", "-")
                datetime.strptime(text_value[:10], "%Y-%m-%d")
                return text_value[:10], None
            if ftype == "enum":
                options = [str(opt) for opt in (field_def.get("options") or [])]
                text_value = str(value)
                if options and text_value not in options:
                    matched = next((opt for opt in options if text_value in opt or opt in text_value), None)
                    if matched is None:
                        return None, f"取值 {text_value} 不在枚举范围内"
                    return matched, None
                return text_value, None
            if ftype == "image":
                # 值为材料 ID（RawMaterial.material_id），渲染器据此查文件路径嵌入图片
                return str(value), None
        except (ValueError, TypeError) as exc:
            return None, f"类型转换失败：{exc}"
        return value, None

    # ---------------------------------------------------------------- 填充
    @log_calls
    def fill(
        self,
        schema: dict[str, Any],
        source_data: dict[str, Any],
        material_texts: Optional[list[str]] = None,
        overrides: Optional[dict[str, Any]] = None,
    ) -> FillResult:
        """按 Schema 顺序精准填充，输出与 Schema 同构的数据结构。

        Args:
            schema: 模板 Schema。
            source_data: 多源输入（结构化键值 + 文本 + 表格数据）。
            material_texts: 资料文本块。
            overrides: 显式指定值（优先级最高，如人工修正）。

        Returns:
            ``FillResult``：filled_data 与 Schema 100% 同构；空字段保留占位。
        """
        placeholder = schema.get("placeholder", DEFAULT_PLACEHOLDER)
        overrides = overrides or {}
        mapping = {item.key: item for item in self.map_fields(schema, source_data, material_texts)}
        tables = {t["section_key"]: t for t in self.flatten_tables(schema)}

        sections_out: list[dict[str, Any]] = []
        missing_fields: list[str] = []
        type_errors: list[dict[str, Any]] = []

        for section in schema.get("sections", []) or []:
            section_key = section.get("key")
            fields_out: dict[str, Any] = {}
            if section.get("fields"):
                for fld in section.get("fields", []):
                    key = fld.get("key")
                    value: Any = placeholder
                    if key in overrides and overrides[key] not in (None, ""):
                        value = overrides[key]
                    elif key in mapping and mapping[key].value not in (None, ""):
                        value = mapping[key].value
                    # 类型校验/归一化
                    if value not in (None, ""):
                        # QL-03 S3：占位性空值字面（「无」「N/A」等）视同缺失——防止字面
                        # 值以 string 类型通过 cast 后被当作已填（G4 封顶旁路 / pending 漏检）；
                        # 字段声明 options 且含该字面时属合法枚举取值，豁免。仅限标量字段
                        #（表格单元格的「备注：无」属合法内容，不在此处理）。
                        options = [str(opt) for opt in (fld.get("options") or [])]
                        if is_lazy_literal(value) and (not options or str(value) not in options):
                            value = None
                        else:
                            normalized, error = self.cast_value(value, fld)
                            if error:
                                type_errors.append({"field": key, "message": error})
                            value = normalized
                    if value in (None, ""):
                        value = placeholder
                        missing_fields.append(key)
                    fields_out[key] = value

            table_out: Optional[dict[str, Any]] = None
            if section_key in tables:
                table_out = self._fill_table(tables[section_key], source_data, overrides, placeholder)

            sections_out.append(
                {
                    "key": section_key,
                    "title": section.get("title"),
                    "order": section.get("order"),
                    **({"fields": fields_out} if section.get("fields") else {}),
                    **({"table": table_out} if table_out is not None else {}),
                }
            )

        filled = {
            "template_no": schema.get("template_no"),
            "title": schema.get("title"),
            "schema_version": schema.get("schema_version", "1.0"),
            "sections": sections_out,
        }
        mapping_details = [
            {
                "key": item.key,
                "label": item.label,
                "value": item.value,
                "confidence": item.confidence,
                "source": item.source,
                "evidence": item.evidence,
            }
            for item in mapping.values()
        ]
        return FillResult(
            filled_data=filled,
            missing_fields=missing_fields,
            mapping_details=mapping_details,
            type_errors=type_errors,
            # 类型错误即视为本次填充未通过 Schema 约束（B4：不再恒为 True）
            schema_ok=not type_errors,
        )

    def _fill_table(
        self,
        table_def: dict[str, Any],
        source_data: dict[str, Any],
        overrides: dict[str, Any],
        placeholder: Any,
    ) -> dict[str, Any]:
        """填充表格：列头与模板一致，行数按实际数据动态生成。"""
        columns = table_def["columns"]
        section_key = table_def["section_key"]
        row_rule = table_def.get("row_rule") or {}
        min_rows = int(row_rule.get("min_rows", 1) or 1)

        raw_rows = self._extract_table_rows(source_data, section_key, overrides)
        rows_out: list[dict[str, Any]] = []
        for raw in raw_rows:
            row: dict[str, Any] = {}
            for col in columns:
                key = col.get("key")
                value = raw.get(key, placeholder) if isinstance(raw, dict) else placeholder
                if value not in (None, ""):
                    normalized, _ = self.cast_value(value, col)
                    value = normalized if normalized is not None else value
                else:
                    value = placeholder
                row[key] = value
            rows_out.append(row)
        if not rows_out:
            # 无数据时按 min_rows 生成占位行，保证列头与行结构完整（不删除、不跳过）
            for _ in range(max(min_rows, 0)):
                rows_out.append({col.get("key"): placeholder for col in columns})

        return {
            "columns": [dict(col) for col in columns],  # 列头 100% 与模板一致（含顺序）
            "rows": rows_out,
            "row_count": len(rows_out),
            "dynamic": bool(row_rule.get("dynamic", True)),
        }

    @staticmethod
    def _extract_table_rows(
        source_data: dict[str, Any], section_key: str, overrides: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """从多源输入中提取表格行数据。

        支持三种入参形态：``source_data["tables"][section_key]``、
        ``source_data[section_key]``（list）与 ``overrides[section_key]``。
        """
        candidates: Iterable[Any] = []
        tables = source_data.get("tables") or {}
        if section_key in overrides and isinstance(overrides[section_key], list):
            candidates = overrides[section_key]
        elif section_key in tables and isinstance(tables[section_key], list):
            candidates = tables[section_key]
        elif isinstance(source_data.get(section_key), list):
            candidates = source_data[section_key]
        return [row for row in candidates if isinstance(row, dict)]

    # ---------------------------------------------------------------- 校验
    @log_calls
    def validate_fill(
        self,
        schema: dict[str, Any],
        filled_data: dict[str, Any],
        *,
        strict_order: bool = True,
    ) -> dict[str, Any]:
        """校验填充结果与 Schema 是否 100% 同构（C5 提交、D7 填充后调用）。

        Args:
            schema: 模板 Schema。
            filled_data: 填充结果（与 Schema 同构）。
            strict_order: 字段键序是否作硬约束。生成链路的内存产物（D7/图内校验）
                保持严格；C5 提交链路传 False——``ai_results.content`` 为 JSONB 列，
                PostgreSQL 不保留对象键序，历史结果经库往返后键序必然重排，
                此时字段/行只校验「键集合一致」，顺序偏差降级为 warning。

        Returns:
            ``{"schema_ok": bool, "errors": [...], "warnings": [...]}``
        """
        errors: list[dict[str, str]] = []
        warnings: list[dict[str, str]] = []
        schema_sections = schema.get("sections", []) or []
        out_sections = filled_data.get("sections") or []

        if filled_data.get("template_no") != schema.get("template_no"):
            errors.append({"field": "template_no", "message": "填充结果 template_no 与模板不一致"})
        if len(out_sections) != len(schema_sections):
            errors.append(
                {"field": "sections", "message": f"章节数量不一致：期望 {len(schema_sections)}，实际 {len(out_sections)}"}
            )

        required_missing: list[str] = []
        for idx, schema_section in enumerate(schema_sections):
            if idx >= len(out_sections):
                break
            out_section = out_sections[idx]
            if out_section.get("key") != schema_section.get("key"):
                errors.append(
                    {"field": f"sections[{idx}].key", "message": "章节顺序或 key 与模板不一致"}
                )
                continue
            schema_fields = schema_section.get("fields") or []
            out_fields = out_section.get("fields") or {}
            if schema_fields and len(out_fields) != len(schema_fields):
                errors.append(
                    {"field": f"sections[{idx}].fields", "message": "字段数量与模板不一致（禁止删除/合并字段）"}
                )
            # G4：字段键顺序必须与模板完全一致（「字段顺序 100% 一致」不可通过改序绕过）。
            # 例外：C5 提交链路（strict_order=False）容忍 JSONB 往返造成的键序重排，
            # 只保留「键集合一致」硬约束，顺序偏差降级为 warning。
            if schema_fields and out_fields:
                expected_keys = [fld.get("key") for fld in schema_fields]
                actual_keys = list(out_fields.keys())
                if actual_keys != expected_keys and sorted(actual_keys) == sorted(expected_keys):
                    message = {"field": f"sections[{idx}].fields", "message": "字段顺序与模板不一致（禁止调整字段顺序）"}
                    if strict_order:
                        errors.append(message)
                    else:
                        warnings.append(message)
            for f_idx, fld in enumerate(schema_fields):
                key = fld.get("key")
                if key not in out_fields:
                    errors.append({"field": f"sections[{idx}].{key}", "message": "字段缺失（禁止删除/跳过）"})
                    continue
                value = out_fields[key]
                if value is None or value == "":
                    if fld.get("required"):
                        required_missing.append(key)
                    else:
                        warnings.append({"field": key, "message": "字段为空占位"})
                    continue
                normalized, error = self.cast_value(value, fld)
                if error:
                    errors.append({"field": key, "message": error})
                elif isinstance(value, str) and isinstance(normalized, str) and value != normalized:
                    warnings.append({"field": key, "message": f"取值已按类型归一化：{value} → {normalized}"})

            schema_table = schema_section.get("table")
            out_table = out_section.get("table")
            if schema_table:
                schema_keys = [col.get("key") for col in schema_table.get("columns", [])]
                if not out_table:
                    errors.append({"field": f"sections[{idx}].table", "message": "表格缺失"})
                else:
                    out_keys = [col.get("key") for col in out_table.get("columns", [])]
                    if out_keys != schema_keys:
                        errors.append(
                            {"field": f"sections[{idx}].table.columns", "message": "表格列头或列顺序与模板不一致"}
                        )
                    for r_idx, row in enumerate(out_table.get("rows", [])):
                        # 行内键序不作硬约束：JSONB 存储不保留对象键序，历史结果经库往返后
                        # 行 cell 键序必然重排；此处只校验「列键集合一致」（缺列/多列仍拒绝）
                        if set(row.keys()) != set(schema_keys):
                            errors.append(
                                {"field": f"sections[{idx}].table.rows[{r_idx}]", "message": "行结构与模板列头不一致"}
                            )
                        for col in schema_table.get("columns", []):
                            if row.get(col.get("key")) is None and col.get("required"):
                                required_missing.append(f"{schema_section.get('key')}.{col.get('key')}")
                    if len(out_table.get("rows", [])) < int(
                        (schema_table.get("row_rule") or {}).get("min_rows", 1)
                    ):
                        warnings.append(
                            {"field": f"sections[{idx}].table.rows", "message": "行数少于模板最小行数"}
                        )
            elif out_table is not None:
                errors.append({"field": f"sections[{idx}].table", "message": "模板无表格定义，禁止新增表格"})

        return {
            "schema_ok": not errors,
            "errors": errors,
            "warnings": warnings,
            "missing_required_fields": required_missing,
        }

    @staticmethod
    def extract_field_values(filled_data: dict[str, Any]) -> dict[str, Any]:
        """将填充结果扁平化为 ``{field_key: value}``（置信度计算、合规检查使用）。"""
        values: dict[str, Any] = {}
        for section in filled_data.get("sections", []) or []:
            for key, value in (section.get("fields") or {}).items():
                values[key] = value
            table = section.get("table")
            if table:
                for row in table.get("rows", []) or []:
                    for key, value in row.items():
                        values[key] = value if value is not None else values.get(key)
        return values


def extract_key_values(text: str) -> list[dict[str, Any]]:
    """从文本中提取「键: 值」对（DP-03 内容提取，产出 content_type=key_value 片段）。"""
    results: list[dict[str, Any]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        normalized = line.replace("：", ":")
        if ":" not in normalized:
            continue
        head, _, tail = normalized.partition(":")
        key, value = head.strip(), tail.strip()
        if key and value and len(key) <= 32:
            results.append({"key": key, "value": value})
    return results


def normalize_match_name(name: Any) -> str:
    """匹配名归一化：去全部空白（含换行/全角空格）+ 去括号后缀修饰。

    真实调查表标签常带修饰（「联系人邮箱（选填）」「法定代表人\\n（或主要负责人）」），
    归一化后仍做**精确**白名单匹配，不引入模糊误伤。
    """
    text = re.sub(r"\s+", "", str(name))
    for bracket in ("（", "("):
        idx = text.find(bracket)
        if idx > 0:
            return text[:idx]
    return text


_LOOSE_NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?")


def loose_number(value: Any) -> Optional[str]:
    """从混写值中提取首个数值文本（「15人」→"15"、"约 3.5 吨"→"3.5"）。

    integer/number 字段的表格值常见「数字+单位」混写，先提取数值再交
    ``cast_value`` 做类型收口；无数字时返回 None（保留原值走 cast 降级）。
    """
    match = _LOOSE_NUMBER_RE.search(str(value).replace("，", "").replace(",", ""))
    return match.group(0) if match else None


# ---------------------------------------------------------------- 显式可空协议（QL-03 S3）
#: 占位性空值字面（QL-04 批次 S3 收口）：值非空但语义为「无」——视为缺失而非已填。
#: 动机：string 类型字段填入「无」可经 ``cast_value`` 通过后被当作已填值，
#: 绕过 G4 必填缺失封顶并漏出待补清单（pending）。
NULL_LIKE_LITERALS: frozenset[str] = frozenset({
    "无", "没有", "暂无", "n/a", "na", "null", "none", "未知", "待定", "-", "——", "/",
})


def is_lazy_literal(value: Any) -> bool:
    """判定标量值是否为「占位性空值字面」（QL-03 S3：字面无值，视同缺失）。

    判定为**归一化后全等**（NFKC 折叠全角 → 折叠空白 → 小写），仅命中字面本身：
    「无尘车间」「王无双」等含「无」的真实文本不命中；非字符串恒 False
    （0 / False 等合法假值不受影响）。
    """
    if not isinstance(value, str):
        return False
    normalized = unicodedata.normalize("NFKC", value)
    normalized = " ".join(normalized.split()).lower()
    return normalized in NULL_LIKE_LITERALS


def key_values_to_structured(
    schema: dict[str, Any],
    key_values: list[dict[str, Any]],
    extra_terms: Optional[dict[str, list[str]]] = None,
) -> dict[str, Any]:
    """把资料 key_value 拆分片段映射为模板结构化键值（智能填报优化，AG-02/05）。

    片段 key 与字段 key / label / 同义词**精确匹配**（含 ``normalize_match_name``
    归一化重试：去空白、去括号后缀），命中后进入 ``map_fields`` 的 structured
    路径（置信 1.0、source=structured）；未命中片段被忽略，仍可经 LLM 补抽路径兜底。
    integer/number 字段的混写值（「15人」）先经 ``loose_number`` 提取数值。

    Args:
        extra_terms: 语义坐标系维护的**额外精确匹配别名**（field_key → 别名清单，
            来自 ``semantic_field_rules.match_terms`` confirmed 条目）。与内置
            FIELD_SYNONYMS 同一白名单语义：命中即确定性直接填写，不引入模糊匹配
            （减少概率性——语义置信度低于阈值的字段仍走 LLM 填报路径）。
    """
    lookup: dict[str, str] = {}
    field_types: dict[str, str] = {}
    extra_by_field = {
        str(field_key): [str(term) for term in (terms or []) if str(term).strip()]
        for field_key, terms in (extra_terms or {}).items()
    }
    for fld in TemplateEngine.flatten_fields(schema):
        key = str(fld.get("key") or "")
        field_types[key] = str(fld.get("type") or "string")
        # match_terms：导入器/模板声明的额外精确匹配别名（如固定行表单的行头锚点）
        candidates = (key, str(fld.get("label") or ""), *FIELD_SYNONYMS.get(key, ()),
                      *(str(term) for term in (fld.get("match_terms") or [])),
                      *extra_by_field.get(key, ()))
        for name in candidates:
            name = name.strip()
            if not name:
                continue
            lookup.setdefault(name, key)
            lookup.setdefault(normalize_match_name(name), key)
    structured: dict[str, Any] = {}
    for pair in key_values or []:
        if not isinstance(pair, dict):
            continue
        raw_key = str(pair.get("key") or "").strip()
        value = pair.get("value")
        if not raw_key or value in (None, ""):
            continue
        target = lookup.get(raw_key) or lookup.get(normalize_match_name(raw_key))
        if target is not None and target not in structured:
            if field_types.get(target) in ("integer", "number") and not isinstance(value, (int, float)):
                numeric = loose_number(value)
                if numeric is not None:
                    value = numeric
            structured[target] = value
    return structured


def detect_heading_level(line: str) -> int:
    """识别文本行标题层级（DP-02 智能拆分）。

    规则：Markdown ``#``；中文序号（一、/ 1.1 / 第X章）；全大写编号行。
    返回 0 表示非标题。
    """
    stripped = line.strip()
    if not stripped:
        return 0
    md = re.match(r"^(#{1,6})\s+\S", stripped)
    if md:
        return len(md.group(1))
    cn = re.match(r"^(第[一二三四五六七八九十百\d]+[章节条款]|附录[A-Z]?)\s*\S", stripped)
    if cn:
        return 2
    numbered = re.match(r"^(\d+(\.\d+){0,3})[\s、.]+\S", stripped)
    if numbered:
        return min(2 + numbered.group(1).count("."), 5)
    cn_plain = re.match(r"^[一二三四五六七八九十]{1,3}[、.]\s*\S", stripped)
    if cn_plain:
        return 3
    return 0
