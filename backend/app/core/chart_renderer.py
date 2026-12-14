# -*- coding: utf-8 -*-
"""服务端图表渲染（RO-03）：matplotlib Agg 后端静态图片，延迟导入 + 失败降级。

图表规范（强制约束，契约 P 分组 + v6.0 视觉规范）：

- 后端 ``matplotlib``（**Agg** 后端，无 GUI 依赖），``DPI=200``，尺寸适配 A4（宽约 6.5in）；
- 中文字体回退链 ``["Microsoft YaHei","SimHei","Noto Sans CJK SC","WenQuanYi Micro Hei"]``，
  ``axes.unicode_minus=False``（负号不乱码）；
- 固定类别色序 ``#2a78d6, #eb6834, #1baf7a, #eda100``；**>4 系列合并为「其他」**（均值聚合）；
- 超标柱使用 ``#d03b3b`` 且**必须**叠加「超标」文字标注；
- 限值参考线 ``#52514e`` 虚线并直标限值名；
- 网格 hairline ``#e1e0d9`` 置底（zorder 最低）、轴线 ``#c3c2b7``、轴标签 ``#898781``、
  标题/数值文字一律 ink 色（``#0b0b0b`` / ``#52514e``），**不得使用系列色**；
- **禁双 y 轴**；单系列不画图例，≥2 系列必须画图例；
- 选择性直标：仅标注极值/超标点，不逐点标数。

降级：matplotlib 未安装或渲染异常时抛出 :class:`ChartRenderError`，由上层把该图表
``generation_status='failed'`` 并记录原因，**不阻断报告生成**。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Optional

from app.config import get_settings
from app.utils.logging import get_logger

logger = get_logger(__name__)

#: 固定类别色序（超过 4 系列合并为「其他」）
SERIES_COLORS: tuple[str, ...] = ("#2a78d6", "#eb6834", "#1baf7a", "#eda100")
COLOR_EXCEED = "#d03b3b"      # 超标
COLOR_LIMIT_LINE = "#52514e"  # 限值参考线 / 次级文字（ink-2）
COLOR_GRID = "#e1e0d9"        # 网格 hairline
COLOR_AXIS = "#c3c2b7"        # 轴线
COLOR_AXIS_LABEL = "#898781"  # 轴标签
COLOR_TITLE = "#0b0b0b"       # 标题（ink）
COLOR_VALUE = "#52514e"       # 数值/标注文字（ink-2）
COLOR_OTHER_SERIES = "#a8a7a1"  # 「其他」合并系列
MAX_SERIES = 4

#: A4 版面适配：宽 6.5in（约 16.5cm），高按内容自适应（A4 可用高约 9in）
FIG_WIDTH_IN = 6.5
FIG_HEIGHT_IN = 3.8
DEFAULT_DPI = 200

#: 中文字体回退链（配置项 CHART_FONT_FAMILY 缺省时使用）
DEFAULT_FONT_CHAIN: tuple[str, ...] = (
    "Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "WenQuanYi Micro Hei",
)


class ChartRenderError(Exception):
    """图表渲染失败（依赖缺失或绘图异常）。"""


@dataclass
class ChartData:
    """归一化绘图数据（由 chart_service 从数据源解析后构造）。"""

    chart_type: str = "bar"
    title: str = ""
    categories: list[str] = field(default_factory=list)
    series: list[dict[str, Any]] = field(default_factory=list)  # {"name": str, "values": list[float|None]}
    limit_value: Optional[float] = None
    limit_label: Optional[str] = None
    x_values: Optional[list[float]] = None   # scatter 专用
    y_label: Optional[str] = None
    x_label: Optional[str] = None

    def validate(self) -> None:
        """数据源充分性校验（不足抛 42202 语义的异常，由上层转换错误码）。"""
        if self.chart_type == "scatter":
            if not self.x_values or not any(
                item.get("values") for item in self.series
            ):
                raise ChartRenderError("散点图需要 x/y 两列数值数据")
            return
        if not self.categories:
            raise ChartRenderError("数据源为空：缺少分类轴数据")
        if not self.series or not any(item.get("values") for item in self.series):
            raise ChartRenderError("数据源为空：缺少数值系列")
        for item in self.series:
            if len(item.get("values") or []) != len(self.categories):
                raise ChartRenderError(
                    f"系列「{item.get('name')}」数据长度（{len(item.get('values') or [])}）"
                    f"与分类数（{len(self.categories)}）不一致"
                )


def is_available() -> bool:
    """matplotlib 是否可用（延迟导入；不可用时图表功能降级）。"""
    try:
        import matplotlib  # noqa: F401
    except ImportError:
        return False
    return True


def _load_pyplot() -> Any:
    """延迟导入并配置 matplotlib（Agg + 中文字体 + 视觉规范 rcParams）。"""
    try:
        import matplotlib
    except ImportError as exc:
        raise ChartRenderError("matplotlib 未安装，图表渲染不可用（pip install matplotlib）") from exc

    matplotlib.use("Agg", force=True)
    import matplotlib.pyplot as plt

    settings = get_settings()
    fonts = settings.chart_font_list or list(DEFAULT_FONT_CHAIN)
    plt.rcParams["font.family"] = "sans-serif"
    plt.rcParams["font.sans-serif"] = fonts
    plt.rcParams["axes.unicode_minus"] = False
    # 视觉规范：隐藏默认灰边框、关闭顶部/右侧脊线，网格由本模块显式绘制
    plt.rcParams["axes.spines.top"] = False
    plt.rcParams["axes.spines.right"] = False
    plt.rcParams["svg.fonttype"] = "none"
    return plt


def _merge_series(series: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """系列数 >4 时合并为「其他」（按分类取均值），保证配色不超过固定类别色序。"""
    if len(series) <= MAX_SERIES:
        return series
    kept = list(series[:MAX_SERIES])
    rest = series[MAX_SERIES:]
    length = max(len(item.get("values") or []) for item in rest)
    merged: list[float] = []
    for index in range(length):
        bucket = [
            float(item["values"][index]) for item in rest
            if item.get("values") and len(item["values"]) > index
            and isinstance(item["values"][index], (int, float))
        ]
        merged.append(round(sum(bucket) / len(bucket), 4) if bucket else None)
    kept.append({"name": "其他", "values": merged})
    logger.info("chart_series_merged | kept=%d | merged=%d -> 其他", MAX_SERIES, len(rest))
    return kept


def _series_color(index: int, name: str) -> str:
    if name == "其他":
        return COLOR_OTHER_SERIES
    return SERIES_COLORS[index % len(SERIES_COLORS)]


def _style_axes(plt: Any, ax: Any, data: ChartData, title: str) -> None:
    """统一坐标轴 / 网格 / 标题样式（ink 色体系，网格置底）。"""
    ax.set_title(title or "", color=COLOR_TITLE, fontsize=12, pad=12, loc="left")
    ax.grid(True, axis="y", color=COLOR_GRID, linewidth=0.6, linestyle="-", zorder=0)
    ax.set_axisbelow(True)  # 网格置于数据层之下（hairline 置底）
    for spine in ("left", "bottom"):
        ax.spines[spine].set_color(COLOR_AXIS)
        ax.spines[spine].set_linewidth(0.8)
    ax.tick_params(colors=COLOR_AXIS_LABEL, labelsize=9, length=3)
    if data.x_label:
        ax.set_xlabel(data.x_label, color=COLOR_AXIS_LABEL, fontsize=9)
    if data.y_label:
        ax.set_ylabel(data.y_label, color=COLOR_AXIS_LABEL, fontsize=9)
    if data.categories and max(len(str(item)) for item in data.categories) > 6:
        plt.xticks(rotation=30, ha="right")
    elif data.categories and len(data.categories) > 6:
        plt.xticks(rotation=30, ha="right")


def _draw_limit_line(ax: Any, data: ChartData, x_max: float) -> None:
    """限值参考线：#52514e 虚线 + 直标限值名（不依赖图例）。"""
    if data.limit_value is None:
        return
    ax.axhline(
        float(data.limit_value), color=COLOR_LIMIT_LINE, linestyle=(0, (4, 3)),
        linewidth=1.1, zorder=2,
    )
    label = data.limit_label or "限值"
    ax.annotate(
        f"{label} {data.limit_value:g}",
        xy=(x_max, float(data.limit_value)), xytext=(-4, 4), textcoords="offset points",
        ha="right", va="bottom", fontsize=8.5, color=COLOR_LIMIT_LINE,
    )


def _annotate_exceed(plt: Any, ax: Any, categories: list[str], values: list[Any], limit: float) -> int:
    """超标柱标红 + 「超标」文字标注（必须，不规范降级视为渲染缺陷）。"""
    exceed_count = 0
    for index, value in enumerate(values):
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            continue
        if limit is not None and float(value) > float(limit):
            ax.patches[index].set_facecolor(COLOR_EXCEED)
            ax.annotate(
                "超标", xy=(ax.patches[index].get_x() + ax.patches[index].get_width() / 2,
                            float(value)),
                xytext=(0, 4), textcoords="offset points", ha="center", va="bottom",
                fontsize=8.5, color=COLOR_EXCEED, fontweight="bold",
            )
            exceed_count += 1
    return exceed_count


def _selective_labels(ax: Any, values: list[Any]) -> None:
    """选择性直标：仅最大值与最小值（不逐点标数）。"""
    numeric = [(index, float(v)) for index, v in enumerate(values)
               if isinstance(v, (int, float)) and not isinstance(v, bool)]
    if len(numeric) < 3:
        return
    for index, value in (max(numeric, key=lambda item: item[1]), min(numeric, key=lambda item: item[1])):
        ax.annotate(
            f"{value:g}", xy=(index, value), xytext=(0, 3), textcoords="offset points",
            ha="center", va="bottom", fontsize=8, color=COLOR_VALUE,
        )


def _legend_if_needed(ax: Any, handles: list[Any], labels: list[str]) -> None:
    """单系列不画图例；≥2 系列必须画图例（置外上方，避免遮挡数据）。"""
    if len(handles) >= 2:
        ax.legend(handles, labels, loc="lower center", bbox_to_anchor=(0.5, 1.0),
                  ncol=min(len(labels), 4), frameon=False, fontsize=8.5,
                  labelcolor=COLOR_VALUE)


def render_chart(data: ChartData, output_path: str) -> dict[str, Any]:
    """渲染图表为静态图片，返回 ``{image_path, image_width, image_height, image_format}``。

    Raises:
        ChartRenderError: matplotlib 不可用、数据形状不匹配或绘图异常。
    """
    if not is_available():
        raise ChartRenderError("matplotlib 未安装，图表渲染不可用")
    try:
        data.validate()
    except ChartRenderError:
        raise
    except Exception as exc:  # noqa: BLE001 - 数据校验异常统一转换为渲染错误
        raise ChartRenderError(f"图表数据校验失败：{exc}") from exc

    plt = _load_pyplot()
    chart_type = (getattr(data, "chart_type", "bar") or "bar").lower()
    series = _merge_series(data.series)
    try:
        fig, ax = plt.subplots(figsize=(FIG_WIDTH_IN, FIG_HEIGHT_IN), dpi=get_settings().chart_dpi)
        title = getattr(data, "title", "") or ""
        handles: list[Any] = []
        labels: list[str] = []

        if chart_type == "pie":
            _render_pie(plt, fig, data, series, title, output_path)
            return _result(output_path, fig, get_settings().chart_dpi)

        if chart_type == "bar":
            width = 0.8 / max(len(series), 1)
            for index, item in enumerate(series):
                positions = [i + index * width for i in range(len(data.categories))]
                container = ax.bar(positions, item["values"], width=width * 0.92,
                                   color=_series_color(index, item["name"]), zorder=3,
                                   label=item["name"])
                handles.append(container)
                labels.append(item["name"])
            ax.set_xticks([i + width * (len(series) - 1) / 2 for i in range(len(data.categories))])
            ax.set_xticklabels(data.categories)
            if len(series) == 1 and data.limit_value is not None:
                exceed = _annotate_exceed(plt, ax, data.categories, series[0]["values"], data.limit_value)
                logger.info("chart_exceed_marked | count=%d", exceed)
            if len(series) == 1:
                _selective_labels(ax, series[0]["values"])

        elif chart_type == "line":
            x = range(len(data.categories))
            for index, item in enumerate(series):
                line, = ax.plot(x, item["values"], color=_series_color(index, item["name"]),
                                linewidth=1.8, marker="o", markersize=4, zorder=3, label=item["name"])
                handles.append(line)
                labels.append(item["name"])
            ax.set_xticks(list(x))
            ax.set_xticklabels(data.categories)
            if len(series) == 1:
                _selective_labels(ax, series[0]["values"])

        elif chart_type == "scatter":
            for index, item in enumerate(series):
                points = ax.scatter(data.x_values or [], item["values"],
                                    color=_series_color(index, item["name"]), s=26, zorder=3,
                                    label=item["name"], alpha=0.9)
                handles.append(points)
                labels.append(item["name"])

        elif chart_type == "box":
            dataset = [[v for v in item["values"] if isinstance(v, (int, float))] for item in series]
            box = ax.boxplot(dataset, patch_artist=True,
                             medianprops={"color": COLOR_VALUE, "linewidth": 1.2},
                             boxprops={"linewidth": 0.8, "edgecolor": COLOR_AXIS},
                             whiskerprops={"color": COLOR_AXIS}, capprops={"color": COLOR_AXIS})
            for index, patch in enumerate(box["boxes"]):
                patch.set_facecolor(_series_color(index, series[index]["name"]))
                patch.set_alpha(0.75)
            ax.set_xticklabels([item["name"] for item in series])
            handles = list(box["boxes"])
            labels = [item["name"] for item in series]

        else:  # other → 按柱状图呈现（契约允许 other 由实现选择表达形式）
            container = ax.bar(range(len(data.categories)), series[0]["values"],
                               color=_series_color(0, series[0]["name"]), zorder=3,
                               label=series[0]["name"])
            handles, labels = [container], [series[0]["name"]]
            ax.set_xticks(range(len(data.categories)))
            ax.set_xticklabels(data.categories)

        _style_axes(plt, ax, data, title)
        x_max = (len(data.categories) - 1) if chart_type != "scatter" else max(data.x_values or [0])
        _draw_limit_line(ax, data, x_max)
        _legend_if_needed(ax, handles, labels)

        fig.tight_layout()
        os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
        fig.savefig(output_path, dpi=get_settings().chart_dpi, format=_format_of(output_path))
        plt.close(fig)
        logger.info("chart_rendered | path=%s | type=%s", output_path, chart_type)
        return _result(output_path, None, get_settings().chart_dpi)
    except ChartRenderError:
        raise
    except Exception as exc:  # noqa: BLE001 - 绘图异常统一降级为渲染失败（不阻断报告生成）
        logger.exception("chart_render_failed | type=%s | error=%s", chart_type, exc)
        raise ChartRenderError(f"图表渲染失败：{exc}") from exc


def _render_pie(plt: Any, fig: Any, data: ChartData, series: list[dict[str, Any]],
                title: str, output_path: str) -> None:
    """饼图：占比构成（最多 5 片：Top4 + 其他），直标名称与占比，无图例。"""
    ax = fig.add_subplot(111)
    values = [v if isinstance(v, (int, float)) else 0 for v in series[0]["values"]]
    pairs = sorted(zip(data.categories, values), key=lambda item: item[1], reverse=True)
    if len(pairs) > MAX_SERIES + 1:
        head = pairs[:MAX_SERIES]
        tail = pairs[MAX_SERIES:]
        pairs = head + [("其他", sum(item[1] for item in tail))]
    labels = [str(item[0]) for item in pairs]
    sizes = [float(item[1] or 0) for item in pairs]
    colors = [
        COLOR_OTHER_SERIES if label == "其他" else SERIES_COLORS[index % len(SERIES_COLORS)]
        for index, label in enumerate(labels)
    ]
    ax.pie(
        sizes, labels=labels, colors=colors, startangle=90, counterclock=False,
        autopct="%1.1f%%", pctdistance=0.72,
        textprops={"fontsize": 8.5, "color": COLOR_TITLE},
        wedgeprops={"linewidth": 1, "edgecolor": "#ffffff"},
    )
    ax.set_title(title or "", color=COLOR_TITLE, fontsize=12, pad=12)
    ax.axis("equal")
    fig.tight_layout()
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    fig.savefig(output_path, dpi=get_settings().chart_dpi, format=_format_of(output_path))
    plt.close(fig)


def _format_of(path: str) -> str:
    return os.path.splitext(path)[1].lstrip(".").lower() or "png"


def _result(path: str, fig: Any, dpi: int) -> dict[str, Any]:
    """读取产物尺寸（像素），供 ``report_charts.image_width/height`` 落库。"""
    width = height = None
    try:
        from PIL import Image  # 可选依赖：缺失时尺寸留空，不影响主链路

        with Image.open(path) as img:
            width, height = img.size
    except Exception:  # noqa: BLE001 - 尺寸读取失败不阻断
        width = height = None
    del fig
    return {
        "image_path": path,
        "image_format": _format_of(path),
        "image_width": width,
        "image_height": height,
        "dpi": dpi,
    }
