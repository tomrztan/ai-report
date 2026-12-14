# -*- coding: utf-8 -*-
"""异常数据分析服务（AI-06，``generation_type=data_analysis``）。

流程（契约 §3.1）：输入检测/采样数据 → **统计规则识别异常** → LLM 原因分析与处理建议 →
落 ``ai_results`` 附置信度。规则引擎输出确定性结论，LLM 仅做原因解释与建议（不得改写判定）。

内置规则：
- ``exceed_limit``          检测结果超限值（GBZ 2.1 查表或显式传入）→ error
- ``stel_twa_conflict``     同点位同时段 STEL 与 TWA 逻辑矛盾（TWA > STEL）→ error
- ``duration_below_standard`` 采样时长低于 GBZ/T 300 最短采样时间（STEL 15 min）→ error
- ``missing_value``         必填指标缺失 → error
- ``zero_value``            检测值为 0（疑似仪器未启动/记录遗漏）→ warning
- ``outlier``               离群点（IQR × 1.5）→ warning
"""

from __future__ import annotations

import statistics
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable, Optional

from app.utils.logging import get_logger

logger = get_logger(__name__)

#: 采样时长最短要求（分钟，GBZ/T 300 系列：STEL 采样时间 15 min）
MIN_SAMPLING_DURATION_MIN = 15

#: 常见字段同义映射（检测/采样数据行的归一化键）
METRIC_KEYS: tuple[str, ...] = ("concentration", "result_value", "value", "c_twa", "c_stel", "result")
POINT_KEYS: tuple[str, ...] = ("sample_point", "point_no", "position", "sampling_point", "location")
FACTOR_KEYS: tuple[str, ...] = ("hazard_factor", "substance", "factor", "factor_name")
DURATION_KEYS: tuple[str, ...] = ("sampling_duration", "duration", "sample_time", "sampling_time")
TYPE_KEYS: tuple[str, ...] = ("limit_type", "metric_type", "value_type", "sample_type")

RULE_EXCEED = "exceed_limit"
RULE_CONFLICT = "stel_twa_conflict"
RULE_DURATION = "duration_below_standard"
RULE_MISSING = "missing_value"
RULE_ZERO = "zero_value"
RULE_OUTLIER = "outlier"


@dataclass
class Abnormality:
    """单条异常记录（契约 result 帧 abnormalities 元素）。"""

    seq: int
    sample_point: Optional[str]
    metric: str
    value: Any
    issue: str
    severity: str  # error / warning
    standard_ref: Optional[str] = None
    detail: Optional[str] = None


@dataclass
class AnalysisResult:
    """分析输出（abnormalities + 数据质量概览）。"""

    abnormalities: list[Abnormality] = field(default_factory=list)
    total_records: int = 0
    abnormal_count: int = 0
    rule_hits: dict[str, int] = field(default_factory=dict)

    @property
    def abnormal_ratio(self) -> float:
        return round(self.abnormal_count / self.total_records, 4) if self.total_records else 0.0

    def to_payload(self) -> dict[str, Any]:
        return {
            "abnormalities": [asdict(item) for item in self.abnormalities],
            "data_quality": {
                "total_records": self.total_records,
                "abnormal_count": self.abnormal_count,
                "abnormal_ratio": self.abnormal_ratio,
                "rule_hits": self.rule_hits,
            },
        }


def _pick(row: dict[str, Any], keys: Iterable[str]) -> Optional[str]:
    lowered = {str(key).lower(): key for key in row}
    for key in keys:
        if key in lowered:
            return lowered[key]
        for lowered_key, original in lowered.items():
            if key in lowered_key:
                return original
    return None


def _to_float(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _metric_name(row: dict[str, Any], metric_key: Optional[str], type_key: Optional[str]) -> str:
    """指标名：优先显式 limit_type（TWA/STEL），否则字段名。"""
    if type_key and str(row.get(type_key) or "").strip().upper() in ("TWA", "STEL", "C", "MAC"):
        return str(row[type_key]).strip().upper()
    return str(metric_key or "value")


def analyze_records(
    records: list[dict[str, Any]],
    *,
    limits: Optional[dict[str, float]] = None,
) -> AnalysisResult:
    """统计规则识别异常（确定性，无 LLM 依赖；``limits`` 为 危害因素 → 限值 映射）。"""
    result = AnalysisResult(total_records=len(records))
    limits = limits or {}
    duration_rows: list[tuple[int, dict[str, Any], float]] = []
    twa_values: dict[tuple[str, str], float] = {}
    stel_values: dict[tuple[str, str], float] = {}
    numeric_by_metric: dict[str, list[tuple[int, float]]] = {}

    for index, row in enumerate(records, start=1):
        if not isinstance(row, dict):
            continue
        point_key = _pick(row, POINT_KEYS)
        point = str(row.get(point_key)) if point_key and row.get(point_key) not in (None, "") else f"记录{index}"
        factor_key = _pick(row, FACTOR_KEYS)
        factor = str(row.get(factor_key)) if factor_key and row.get(factor_key) not in (None, "") else ""
        metric_key = _pick(row, METRIC_KEYS)
        type_key = _pick(row, TYPE_KEYS)
        metric = _metric_name(row, metric_key, type_key)
        raw_value = row.get(metric_key) if metric_key else None
        value = _to_float(raw_value)

        # 1) 必填指标缺失
        if metric_key is not None and raw_value in (None, ""):
            result.abnormalities.append(Abnormality(
                seq=index, sample_point=point, metric=metric, value=raw_value,
                issue=RULE_MISSING, severity="error",
                detail="必填指标缺失（记录不完整，需补测或补录）",
            ))
            continue
        if value is None:
            continue

        # 2) 零值
        if value == 0:
            result.abnormalities.append(Abnormality(
                seq=index, sample_point=point, metric=metric, value=value,
                issue=RULE_ZERO, severity="warning",
                detail="零值疑似仪器未启动或记录遗漏",
            ))

        # 3) 超限
        limit = limits.get(factor) if factor else None
        if limit is not None and value > limit:
            result.abnormalities.append(Abnormality(
                seq=index, sample_point=point, metric=metric, value=value,
                issue=RULE_EXCEED, severity="error",
                standard_ref="GBZ 2.1—2019 工作场所职业病危害因素职业接触限值",
                detail=f"{factor or point} 检测值 {value} 超过限值 {limit}（接触比 {round(value / limit, 2)}）",
            ))

        # 4) 采样时长
        duration_key = _pick(row, DURATION_KEYS)
        if duration_key:
            duration = _to_float(row.get(duration_key))
            if duration is not None and duration < MIN_SAMPLING_DURATION_MIN:
                result.abnormalities.append(Abnormality(
                    seq=index, sample_point=point, metric=str(duration_key),
                    value=duration, issue=RULE_DURATION, severity="error",
                    standard_ref="GBZ/T 300 表格 最短采样时间（15 min）",
                    detail=f"采样时长 {duration} min 低于最短要求，可能导致 TWA 低估",
                ))
            elif duration is not None:
                duration_rows.append((index, row, duration))

        # 5) STEL/TWA 逻辑矛盾采集
        identity = (point, factor)
        if metric == "TWA":
            twa_values[identity] = value
        elif metric == "STEL":
            stel_values[identity] = value

        numeric_by_metric.setdefault(metric, []).append((index, value))

    # STEL/TWA 矛盾
    for (point, factor), twa in twa_values.items():
        stel = stel_values.get((point, factor))
        if stel is not None and twa > stel:
            result.abnormalities.append(Abnormality(
                seq=0, sample_point=point, metric="TWA/STEL", value=twa,
                issue=RULE_CONFLICT, severity="error",
                standard_ref="GBZ 159—2004 / GBZ 2.1—2019 采样与限值逻辑",
                detail=f"{factor or point} TWA={twa} 高于 STEL={stel}，采样时段或记录存在逻辑矛盾",
            ))

    # 离群点（IQR × 1.5 + 中位数倍率双通道；样本 ≥4 才计算。
    # IQR 对小样本存在极值掩蔽效应——极值自身抬高 Q3，故补中位数倍率通道）
    for metric, samples in numeric_by_metric.items():
        if len(samples) < 4:
            continue
        values = [value for _index, value in samples]
        median_value = statistics.median(values)
        q1, q3 = _quartiles(values)
        iqr = q3 - q1
        if iqr <= 0:
            continue
        low, high = q1 - 1.5 * iqr, q3 + 1.5 * iqr
        for index, value in samples:
            by_iqr = value < low or value > high
            by_median_ratio = median_value > 0 and (value > 3 * median_value)
            if by_iqr or by_median_ratio:
                basis = "IQR 法" if by_iqr else "中位数倍率法"
                result.abnormalities.append(Abnormality(
                    seq=index, sample_point=f"记录{index}", metric=metric, value=value,
                    issue=RULE_OUTLIER, severity="warning",
                    detail=f"离群点（{basis}，合理区间 [{round(low, 3)}, {round(high, 3)}]）",
                ))

    for item in result.abnormalities:
        result.rule_hits[item.issue] = result.rule_hits.get(item.issue, 0) + 1
    result.abnormal_count = len(result.abnormalities)
    logger.info(
        "data_analysis_done | records=%d | abnormal=%d | rules=%s",
        result.total_records, result.abnormal_count, result.rule_hits,
    )
    return result


def _quartiles(values: list[float]) -> tuple[float, float]:
    """四分位数（线性插值法，statistics.quantiles 的 3.8+ 兼容实现）。"""
    ordered = sorted(values)
    if len(ordered) < 4:
        return ordered[0], ordered[-1]
    try:
        slices = statistics.quantiles(ordered, n=4)
        return slices[0], slices[2]
    except statistics.StatisticsError:  # noqa: PERF203 - 样本异常时回退极值
        return ordered[0], ordered[-1]


def rule_based_conclusion(result: AnalysisResult) -> tuple[str, list[str]]:
    """MockLLM / 降级模式下的规则式原因分析与处理建议。"""
    if not result.abnormalities:
        return "本轮检测/采样数据未发现异常，各项指标与采样过程记录符合要求。", [
            "保持现有采样与检测流程，按计划归档原始记录",
            "建议对下批次数据继续执行相同规则集复核",
        ]
    causes: list[str] = []
    suggestions: list[str] = []
    hits = result.rule_hits
    if hits.get(RULE_ZERO):
        causes.append("零值记录疑似仪器未启动、流量漂移或记录遗漏")
        suggestions.append("复核零值记录对应的采样原始记录与仪器自检/流量校准日志")
    if hits.get(RULE_DURATION):
        causes.append("采样时长低于 GBZ/T 300 最短采样时间，将导致时间加权平均浓度被低估")
        suggestions.append("对时长不足的点位按 GBZ/T 300 要求重新采样并记录起止时间")
    if hits.get(RULE_EXCEED):
        causes.append("存在超限结果，超出 GBZ 2.1—2019 职业接触限值要求")
        suggestions.append("对超限点位组织复测，并核查防护设施运行与个体防护用品佩戴情况")
    if hits.get(RULE_CONFLICT):
        causes.append("同点位 TWA 与 STEL 记录存在逻辑矛盾，可能为时段混填或单位混淆")
        suggestions.append("核对 TWA/STEL 的采样时段、单位与计算过程，必要时重新计算")
    if hits.get(RULE_OUTLIER):
        causes.append("存在统计学离群点，可能为偶发工况波动或记录误差")
        suggestions.append("核对离群点当日工况与生产负荷，确认后决定是否纳入评价")
    if hits.get(RULE_MISSING):
        causes.append("部分记录必填指标缺失，数据完整性不足")
        suggestions.append("补录缺失指标或安排补测，避免评价结论依据不足")
    suggestions.append("对超过 LOD 判定规则的样品做复测确认")
    return (
        f"共分析 {result.total_records} 条记录，发现 {result.abnormal_count} 条异常"
        f"（异常率 {result.abnormal_ratio:.1%}）：{'；'.join(causes)}。",
        suggestions,
    )
