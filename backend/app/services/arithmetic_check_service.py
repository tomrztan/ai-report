# -*- coding: utf-8 -*-
"""检测结果算术一致性校验服务（阶段三批次③，确定性规则层，零 LLM）。

时机：``form_validation`` 结构校验通过后、``confidence_evaluation`` 前，对
``filled_data`` 的表格行执行（ AuditorWorker 接线；**失败不阻断生成**——服务
异常由调用方 WARNING 留痕后跳过，置信度主链路不受影响）。

规则（全部确定性零 LLM，**从宽启动**——解析失败/列 label 不确定/单位不明一律
跳过不判；上线后按误报率调参）：

- **R1 判定一致性**：表格行内同时存在可解析数值「结果/浓度」列与「判定/结论」列
  （label 语义匹配），且数值单元格文本可取到限值上下文（``≤/≦/<=/＜=/不超过``、
  ``≥/>=/不低于`` 与「数值（PC-TWA）」标注 + 数值）时，验证判定方向与数值比较
  结果一致；取不到限值则跳过不判。结果数值判定口径（审查 S1 裁定）：剔除限值
  子串并剥单位/空白/括号标点后，残留文本须**恰好解析出唯一数字**才判 R1，
  多数字（如引用标准号 GBZ 2.1-2019）/零数字（如「未检出」）一律从宽跳过。
  判定词方向（审查 B1 裁定）：负向关键词（超标/不符合等）前紧邻「未/不」前缀时
  归正向（「未超标」「不超标」= 正向），避免正负双命中恒跳过。
- **R2 显式算式复核**：单元格文本含字面算式（``a+b=c`` / ``a-b=c`` /
  ``a×b=c``）时复核算术正确性——**公式来自文本本身，不做任何公式猜测**；
  无显式算式不检查（宁缺毋滥）。容差为相对容差（审查 G2 裁定）：
  ``abs(实际-声称) > max(1e-6, 0.5% × max(|实际|, 1))`` 才判违规，避免舍入
  乘积（0.333×3=1）误报；全角运算符（＋－＝）不匹配 → 从宽跳过。
- **R3 单位量级抽查**：同行出现两个可识别浓度单位（mg/m³ 与 μg/m³ 类）数值，
  归一到 mg/m³ 后相差 >1000 倍时标 ``suspicious``——**仅标可疑不判违规**。

产出 ``details["arithmetic_check"]``（只加键）::

    {"enabled": true, "checks_total": n, "violations": [{field, row, rule, detail}],
     "suspicious": [...]}

``violations`` 计入置信度 logic 维既有扣分口径（每条按一条失败逻辑检查计入
分母）；``pending/still_pending`` 体系不碰。每模板 violations 上限 20。
"""

from __future__ import annotations

import re
from typing import Any, Optional

from app.utils.logging import get_logger

logger = get_logger(__name__)

#: 每模板 violations / suspicious 上限（误伤防线：异常数据不撑爆明细）
VIOLATION_LIMIT = 20

# ---- 列 label 语义匹配（R1）-------------------------------------------------
_VALUE_COLUMN_PATTERN = re.compile(r"结果|浓度|检测值")
_VERDICT_COLUMN_PATTERN = re.compile(r"判定|结论|评价")

# ---- 判定词方向（R1）：正值与负值（B1：负向词前「未/不」前缀归正向）----------
_POSITIVE_VERDICT_PATTERN = re.compile(r"合格|符合|达标|正常")
_NEGATIVE_VERDICT_PATTERN = re.compile(r"超标|不符合|不合格|超限|异常")

# ---- 限值上下文（R1）：数值单元格文本内的限值标注 ----------------------------
# 上限写法变体（B2/B5）：「≤0.5」「≦0.5」「<=0.5」「＜=0.5」「不超过 0.5」
# 「0.5（PC-TWA）」；数值后的单位尾随部分由限值子串剔除时一并消费（S1）
_UPPER_LIMIT_PATTERN = re.compile(
    r"(?:≤|≦|<=|＜=|不超过)\s*(\d+(?:\.\d+)?)\s*(?:mg|μg|ug|µg|ng)?(?:\s*/\s*m\s*[3³])?",
    re.IGNORECASE,
)
# 「数值（PC-TWA）」标注视为上限（限值写法变体矩阵，审查 S1）
_PC_TWA_LIMIT_PATTERN = re.compile(
    r"(\d+(?:\.\d+)?)\s*[（(]\s*PC[-\s]?TWA\s*[）)]", re.IGNORECASE
)
_LOWER_LIMIT_PATTERN = re.compile(
    r"(?:≥|≧|>=|不低于|不得低于)\s*(\d+(?:\.\d+)?)\s*(?:mg|μg|ug|µg|ng)?(?:\s*/\s*m\s*[3³])?",
    re.IGNORECASE,
)
_NUMBER_PATTERN = re.compile(r"-?\d+(?:\.\d+)?")
# 残留文本噪声（S1）：浓度/百分比单位与空白、括号标点（保留小数点与负号）
_RESIDUAL_UNIT_PATTERN = re.compile(
    r"(?:mg|μg|ug|µg|ng)\s*/\s*m\s*[3³]|ppm|ppb|db\s*[（(]\s*a\s*[）)]|%|(?:mg|kg|ml|l)\b",
    re.IGNORECASE,
)
# 注意：保留小数点（.）与负号（-），防拆散小数/负数（「0.3」不得拆为「0」「3」）
_RESIDUAL_NOISE_CHARS = " \t（）()【】[]{}、，。；：！？,;:!?\"'“”‘’"

# ---- 显式算式（R2）：仅当文本字面给出「数值 运算符 数值 = 数值」时复核 --------
_ARITHMETIC_PATTERN = re.compile(
    r"(-?\d+(?:\.\d+)?)\s*([+\-×x*X*])\s*(-?\d+(?:\.\d+)?)\s*=\s*(-?\d+(?:\.\d+)?)"
)

# ---- 浓度单位归一系数（R3）：换算到 mg/m3 ------------------------------------
_CONCENTRATION_UNIT_FACTORS: dict[str, float] = {
    "mg/m3": 1.0,
    "mg/m³": 1.0,
    "μg/m3": 0.001,
    "μg/m³": 0.001,
    "ug/m3": 0.001,
    "ug/m³": 0.001,
    "µg/m3": 0.001,
    "µg/m³": 0.001,
}
_CONCENTRATION_UNIT_PATTERN = re.compile(
    r"(mg|μg|ug|µg)\s*/\s*m\s*[3³]", re.IGNORECASE
)
#: R3 量级矛盾阈值（归一后比值上限；超出仅标 suspicious）
_SCALE_SUSPICIOUS_RATIO = 1000.0


def _parse_number(text: str) -> float | None:
    """从文本中解析首个数值（解析失败返回 None——从宽跳过）。"""
    match = _NUMBER_PATTERN.search(text or "")
    if match is None:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def _verdict_direction(verdict_text: str) -> Optional[str]:
    """解析判定词方向（审查 B1 裁定）：返回 "positive" / "negative" / None（不可解析）。

    负向关键词（超标/超限/异常）前紧邻「未/不」前缀时归正向——「未超标」「不超标」
    语义为未超出限值（正向）；「不符合」「不合格」的「不」是关键词本体组成部分
    （无否定前缀歧义）。「合格/符合/达标/正常」直接正向；正负皆无（如「待复检」）
    返回 None 从宽跳过。
    """
    neg = _NEGATIVE_VERDICT_PATTERN.search(verdict_text)
    if neg is not None:
        prefix = verdict_text[max(0, neg.start() - 1):neg.start()]
        # 负向词紧邻否定前缀 → 语义反转（未超标/不超标 = 正向）；
        # 「不符合/不合格」的「不」为关键词本体首字符（命中位 start=0，无前缀），负向
        if prefix in ("未", "不"):
            return "positive"
        return "negative"
    if _POSITIVE_VERDICT_PATTERN.search(verdict_text) is not None:
        return "positive"
    return None


def _residual_numbers(text: str) -> list[str]:
    """剔除限值子串后的残留文本中提取全部数字（审查 S1 裁定）。

    先剥浓度/百分比/分贝等单位与空白、括号标点（保留小数点与负号，防拆散小数），
    再 findall 全部数字；调用方要求 ``len == 1`` 才判 R1（多数字如引用标准号
    「GBZ 2.1-2019」、零数字如「未检出」一律从宽跳过，防把标准号/日期误当结果值）。
    """
    cleaned = _RESIDUAL_UNIT_PATTERN.sub(" ", text or "")
    cleaned = cleaned.translate(str.maketrans({c: " " for c in _RESIDUAL_NOISE_CHARS}))
    return _NUMBER_PATTERN.findall(cleaned)


def _cell_text(value: Any) -> str:
    """单元格值转文本（None/空安全）。"""
    if value is None:
        return ""
    return str(value)


def check_arithmetic_row(
    columns: list[dict[str, Any]], row: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    """对单条表格行执行 R1/R2/R3 校验（纯函数，零 I/O 零 LLM）。

    Args:
        columns: 表格列定义（key/label；优先模板 Schema 列，缺失回退填充列头）。
        row: 填充行（``{column_key: value}``）。

    Returns:
        ``(violations, suspicious, checks_total)``。
    """
    violations: list[dict[str, Any]] = []
    suspicious: list[dict[str, Any]] = []
    checks_total = 0
    row_tag = _row_tag(columns, row)

    # ---- R1 判定一致性（label 不确定/无数值/无限值一律跳过）----
    value_col = next(
        (c for c in columns
         if c.get("key") in row and _VALUE_COLUMN_PATTERN.search(str(c.get("label") or ""))),
        None,
    )
    verdict_col = next(
        (c for c in columns
         if c.get("key") in row and _VERDICT_COLUMN_PATTERN.search(str(c.get("label") or ""))
         and (value_col is None or c.get("key") != value_col.get("key"))),
        None,
    )
    if value_col is not None and verdict_col is not None:
        value_text = _cell_text(row.get(value_col.get("key")))
        verdict_text = _cell_text(row.get(verdict_col.get("key")))
        upper = _UPPER_LIMIT_PATTERN.search(value_text) or _PC_TWA_LIMIT_PATTERN.search(value_text)
        lower = _LOWER_LIMIT_PATTERN.search(value_text)
        limit: float | None = None
        is_upper: bool | None = None
        if upper is not None:
            limit, is_upper = float(upper.group(1)), True
        elif lower is not None:
            limit, is_upper = float(lower.group(1)), False
        # 结果数值判定（审查 S1 裁定）：剔除限值标注子串 → 剥单位/空白/括号标点 →
        # 残留文本须恰好解析出唯一数字才判 R1；多数字（引用标准号/日期）或零数字
        #（「未检出」）一律从宽跳过，防止把标准号误当结果值
        value_wo_limits = value_text
        for m in (upper, lower):
            if m is not None:
                value_wo_limits = value_wo_limits.replace(m.group(0), "")
        numbers = _residual_numbers(value_wo_limits)
        direction = _verdict_direction(verdict_text)
        if len(numbers) == 1 and direction is not None and limit is not None:
            numeric = float(numbers[0])
            checks_total += 1
            if is_upper:
                within = numeric <= limit
            else:
                within = numeric >= limit
            verdict_negative = direction == "negative"
            if within and verdict_negative:
                violations.append({
                    "field": row_tag,
                    "rule": "R1_verdict_consistency",
                    "detail": (
                        f"数值 {numeric} 未超限值 {limit}（{'上限' if is_upper else '下限'}），"
                        f"但判定为「{verdict_text[:20]}」"
                    ),
                })
            elif not within and not verdict_negative:
                violations.append({
                    "field": row_tag,
                    "rule": "R1_verdict_consistency",
                    "detail": (
                        f"数值 {numeric} 超过限值 {limit}（{'上限' if is_upper else '下限'}），"
                        f"但判定为「{verdict_text[:20]}」"
                    ),
                })
        # 判定词不可解析（如「待复检」）/残留多数字或零数字/无限值：从宽跳过不计检查数

    # ---- R2 显式算式复核（公式来自文本本身，无字面算式不检查）----
    for col in columns:
        key = col.get("key")
        if key not in row:
            continue
        text = _cell_text(row.get(key))
        for match in _ARITHMETIC_PATTERN.finditer(text):
            left, op, right, claimed = (float(match.group(1)), match.group(2),
                                        float(match.group(3)), float(match.group(4)))
            if op == "×" or op in ("x", "X", "*"):
                actual = left * right
            elif op == "-":
                actual = left - right
            else:
                actual = left + right
            checks_total += 1
            # 相对容差（审查 G2 裁定）：舍入乘积（0.333×3=1，实际 0.999）不误报；
            # 全角运算符（＋－＝）不匹配本正则 → 天然从宽跳过
            if abs(actual - claimed) > max(1e-6, 0.005 * max(abs(actual), 1.0)):
                violations.append({
                    "field": row_tag,
                    "rule": "R2_arithmetic",
                    "detail": f"算式复核不一致：文本「{match.group(0)}」实际应为 {round(actual, 6)}",
                })

    # ---- R3 单位量级抽查（仅标 suspicious 不判违规）----
    unit_values: list[tuple[float, float]] = []  # (归一后 mg/m3 数值, 原始数值)
    for col in columns:
        key = col.get("key")
        if key not in row:
            continue
        text = _cell_text(row.get(key))
        unit_match = _CONCENTRATION_UNIT_PATTERN.search(text)
        if unit_match is None:
            continue
        numeric = _parse_number(text)
        if numeric is None or numeric <= 0:
            continue
        unit = unit_match.group(0).replace(" ", "").lower().replace("³", "3")
        factor = _CONCENTRATION_UNIT_FACTORS.get(unit)
        if factor is None:
            continue
        unit_values.append((numeric * factor, numeric))
    for i in range(len(unit_values)):
        for j in range(i + 1, len(unit_values)):
            normalized_a, _ = unit_values[i]
            normalized_b, _ = unit_values[j]
            smaller, larger = sorted((normalized_a, normalized_b))
            if smaller <= 0:
                continue
            checks_total += 1
            if larger / smaller > _SCALE_SUSPICIOUS_RATIO:
                suspicious.append({
                    "field": row_tag,
                    "rule": "R3_unit_scale",
                    "detail": (
                        f"同行两个浓度值归一到 mg/m3 后相差约 {round(larger / smaller)} 倍"
                        "（>1000），单位或数值疑有误，仅标可疑"
                    ),
                })
    return violations, suspicious, checks_total


def _row_tag(columns: list[dict[str, Any]], row: dict[str, Any]) -> str:
    """行定位标签（判定列 key + 行内首个非空值，供 violations 定位）。"""
    key_hint = ""
    for col in columns:
        if _VERDICT_COLUMN_PATTERN.search(str(col.get("label") or "")) and col.get("key"):
            key_hint = str(col["key"])
            break
    return key_hint or (str(row.get("__row__")) if "__row__" in row else "table.row")


def check_filled_data(schema: dict[str, Any], filled_data: dict[str, Any]) -> dict[str, Any]:
    """对填充结果执行算术一致性校验（确定性规则层总入口）。

    Args:
        schema: 模板 Schema（取表格列定义的 key/label；缺失时回退填充列头，
            列 label 缺失则 R1/R2/R3 自动跳过——从宽不误伤）。
        filled_data: 填充结果（与 Schema 同构）。

    Returns:
        ``{"enabled": True, "checks_total": int, "violations": [...],
        "suspicious": [...]}``——violations/suspicious 超上限时截断（误伤防线）。
    """
    schema_tables = {
        section.get("key"): section.get("table")
        for section in schema.get("sections", []) or []
        if isinstance(section, dict) and section.get("table")
    }
    violations: list[dict[str, Any]] = []
    suspicious: list[dict[str, Any]] = []
    checks_total = 0
    for section in filled_data.get("sections", []) or []:
        if not isinstance(section, dict):
            continue
        table = section.get("table")
        if not isinstance(table, dict):
            continue
        schema_table = schema_tables.get(section.get("key")) or table
        columns = [
            {"key": col.get("key"), "label": col.get("label")}
            for col in (schema_table.get("columns") or [])
            if isinstance(col, dict) and col.get("key")
        ]
        section_key = str(section.get("key") or "")
        for row_index, row in enumerate(table.get("rows", []) or []):
            if not isinstance(row, dict):
                continue
            row_violations, row_suspicious, row_checks = check_arithmetic_row(columns, row)
            checks_total += row_checks
            for item in row_violations:
                item = dict(item)
                item["field"] = f"{section_key}.{item['field']}(第 {row_index + 1} 行)"
                if len(violations) < VIOLATION_LIMIT:
                    violations.append(item)
            for item in row_suspicious:
                item = dict(item)
                item["field"] = f"{section_key}.{item['field']}(第 {row_index + 1} 行)"
                if len(suspicious) < VIOLATION_LIMIT:
                    suspicious.append(item)
    logger.debug(
        "arithmetic_check_done | checks=%d | violations=%d | suspicious=%d",
        checks_total, len(violations), len(suspicious),
    )
    return {
        "enabled": True,
        "checks_total": checks_total,
        "violations": violations,
        "suspicious": suspicious,
    }
