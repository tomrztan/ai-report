# -*- coding: utf-8 -*-
"""Prometheus 指标（SYS-02）。

内存指标注册表（无 prometheus_client 依赖），``/metrics`` 输出标准文本格式。
P0 必备指标：
- ``agent_calls_total{agent_type,status}``
- ``llm_request_duration_seconds``（histogram 分位数）
- ``llm_calls_total{model,biz_success}``
- ``template_fill_success_ratio``
- ``ai_result_confidence_bucket``
- ``audit_pending_total``（实时查询，见 api/routes/ops.py）
"""

from __future__ import annotations

import time
from threading import Lock
from typing import Dict, Tuple

HISTOGRAM_BUCKETS: Tuple[float, ...] = (0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0)

# P0 必备指标族（即使尚无样本也必须暴露，便于监控告警规则配置）
DECLARED_FAMILIES: Tuple[Tuple[str, str], ...] = (
    ("agent_calls_total", "counter"),
    ("llm_calls_total", "counter"),
    ("llm_request_duration_seconds", "histogram"),
    ("template_fill_total", "counter"),
    ("ai_result_confidence_bucket", "counter"),
    ("http_requests_total", "counter"),
    ("login_failures_total", "counter"),  # MT-B2 G3 登录失败计数（login_rate_limit）
)


class MetricsRegistry:
    """线程安全的进程内指标注册表。"""

    def __init__(self) -> None:
        self._lock = Lock()
        self._counters: Dict[Tuple[str, Tuple[Tuple[str, str], ...]], float] = {}
        self._histograms: Dict[Tuple[str, Tuple[Tuple[str, str], ...]], Dict[str, float]] = {}
        self.started_at = time.time()

    # ---------------------------------------------------------------- 写入
    def inc(self, name: str, labels: Dict[str, str] | None = None, value: float = 1.0) -> None:
        """累加计数器。"""
        key = (name, _label_key(labels or {}))
        with self._lock:
            self._counters[key] = self._counters.get(key, 0.0) + value

    def observe(self, name: str, value: float, labels: Dict[str, str] | None = None) -> None:
        """记录 histogram 观测值（累计桶 + sum + count）。"""
        key = (name, _label_key(labels or {}))
        with self._lock:
            hist = self._histograms.setdefault(
                key, {"sum": 0.0, "count": 0.0, **{f"bucket_{bucket}": 0.0 for bucket in HISTOGRAM_BUCKETS}}
            )
            hist["sum"] += value
            hist["count"] += 1
            for bucket in HISTOGRAM_BUCKETS:
                if value <= bucket:
                    hist[f"bucket_{bucket}"] += 1

    # ---------------------------------------------------------------- 读取
    def render(self) -> str:
        """渲染 Prometheus 文本格式（exposition format）。"""
        lines: list[str] = []
        emitted_names: set[str] = set()

        with self._lock:
            counters = dict(self._counters)
            histograms = dict(self._histograms)

        # 声明的指标族优先输出（无样本时补 0，保证指标名恒定可见）
        used = {name for name, _ in counters} | {name for name, _ in histograms}
        for family, family_type in DECLARED_FAMILIES:
            if family not in used:
                lines.append(f"# TYPE {family} {family_type}")
                lines.append(f"{family} 0" if family_type == "counter" else
                             f"{family}_count 0\n{family}_sum 0")
        lines.append("")

        for (name, labels), value in sorted(counters.items()):
            if name not in emitted_names:
                lines.append(f"# TYPE {name} counter")
                emitted_names.add(name)
            lines.append(f"{name}{_render_labels(labels)} {value}")

        emitted_names.clear()
        for (name, labels), hist in sorted(histograms.items()):
            if name not in emitted_names:
                lines.append(f"# TYPE {name} histogram")
                emitted_names.add(name)
            for bucket in HISTOGRAM_BUCKETS:
                lines.append(
                    f"{name}_bucket{_render_labels(labels, {'le': str(bucket)})} {hist[f'bucket_{bucket}']}"
                )
            lines.append(f"{name}_bucket{_render_labels(labels, {'le': '+Inf'})} {hist['count']}")
            lines.append(f"{name}_sum{_render_labels(labels)} {hist['sum']}")
            lines.append(f"{name}_count{_render_labels(labels)} {hist['count']}")

        lines.append("# TYPE process_uptime_seconds gauge")
        lines.append(f"process_uptime_seconds {time.time() - self.started_at:.3f}")
        return "\n".join(lines) + "\n"

    # ---------------------------------------------------------------- 派生指标
    def counter_value(self, name: str, label_filter: Dict[str, str] | None = None) -> float:
        """读取计数器累计值（可选按标签过滤），用于派生 ratio。

        注意：``labels`` 的存储形态是 ``(k, v)`` 元组序列（见 ``_label_key``），
        过滤前必须先转 dict——此前直接调 ``labels.get`` 在任一样本存在时即抛
        ``AttributeError``（/metrics 500），属初始化即存在的潜在缺陷。
        """
        with self._lock:
            items = list(self._counters.items())
        total = 0.0
        for (counter_name, labels), value in items:
            if counter_name != name:
                continue
            labels_dict = dict(labels)
            if label_filter and not all(labels_dict.get(k) == v for k, v in label_filter.items()):
                continue
            total += value
        return total

    def snapshot_confidence_buckets(self, score: float) -> str:
        """置信度分桶标识（0.85-/0.85-0.94/0.95+）。"""
        if score >= 0.95:
            return "0.95-1.0"
        if score >= 0.85:
            return "0.85-0.94"
        return "0.0-0.84"

    def uptime_seconds(self) -> float:
        """进程运行时长。"""
        return time.time() - self.started_at


def _label_key(labels: Dict[str, str]) -> Tuple[Tuple[str, str], ...]:
    return tuple(sorted((str(k), str(v)) for k, v in labels.items()))


def _render_labels(labels: Tuple[Tuple[str, str], ...], extra: Dict[str, str] | None = None) -> str:
    merged = dict(labels)
    if extra:
        merged.update(extra)
    if not merged:
        return ""
    pairs = ",".join(f'{k}="{v}"' for k, v in sorted(merged.items()))
    return "{" + pairs + "}"


registry = MetricsRegistry()
