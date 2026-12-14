# -*- coding: utf-8 -*-
"""报告图表服务（RO-03，表 ``report_charts``）。

职责：
- 数据源解析：``ai_results`` 字段路径 / 检测数据集聚合（P2 ``chart_config.data_source``）；
- 自动选型（``auto=true``）：检测结果 vs 限值 → bar（≤5 张）；历史批次/多次测量 → line（≤5 张）；
- 渲染编排：调用 :mod:`app.core.chart_renderer`（Agg 静态图片），产物落 ``CHART_DIR``；
- 上限控制：单报告图表 ≤ ``MAX_CHARTS_PER_REPORT``（默认 10，超出 40002）；
- 降级：渲染失败置 ``generation_status='failed'`` 并记录原因，**不阻断报告生成**。
"""

from __future__ import annotations

import asyncio
import os
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.constants import ErrorCode, GenerationStatus
from app.core.chart_renderer import ChartData, ChartRenderError, render_chart
from app.core import object_storage
from app.core.errors import BadRequestError, BatchLimitExceededError, NotFoundError
from app.core.tenant import apply_tenant_filter
from app.models import AiResult, Report, ReportChart
from app.services import standard_compare_service
from app.services.form_generation_service import new_uuid
from app.utils.logging import get_logger, log_calls
from app.utils.pagination import paginate
from app.utils.trace import get_trace_id, new_trace_id

logger = get_logger(__name__)

#: auto 模式单类图表上限（bar / line 各 ≤5，契约 P2）
AUTO_CHARTS_PER_TYPE = 5

#: 数值型指标字段候选（自动选型时识别“浓度/结果”类列）
METRIC_KEY_CANDIDATES: tuple[str, ...] = (
    "concentration", "result_value", "value", "result", "c_value", "exposure_value", "measure_value",
)
#: 分类轴字段候选（采样点 / 危害因素 / 样品编号）
CATEGORY_KEY_CANDIDATES: tuple[str, ...] = (
    "sample_point", "point_no", "hazard_factor", "substance", "sample_no", "factor", "position",
)
#: 系列分组字段候选（检测类别 / 时间 / 批次）
SERIES_KEY_CANDIDATES: tuple[str, ...] = ("sample_date", "batch_no", "detection_type", "sample_type", "seq")


# ---------------------------------------------------------------- 数据源解析
def _dig(payload: Any, path: str) -> Any:
    """按点号路径取值（支持列表下标，如 ``sections.1.table.rows``）。"""
    if not path:
        return payload
    current = payload
    for part in str(path).split("."):
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list):
            try:
                current = current[int(part)]
            except (ValueError, IndexError):
                return None
        else:
            return None
        if current is None:
            return None
    return current


def rows_from_payload(payload: Any, field_path: Optional[str] = None) -> list[dict[str, Any]]:
    """从 ai_results 内容中提取表格行（``field_path`` 显式指定时优先）。"""
    if field_path:
        target = _dig(payload, field_path)
        if isinstance(target, list) and target and all(isinstance(item, dict) for item in target):
            return list(target)
    rows: list[dict[str, Any]] = []
    for section in (payload or {}).get("sections", []) or []:
        table = section.get("table") or {}
        for row in table.get("rows", []) or []:
            if isinstance(row, dict):
                # 行数据可能全为 null 占位（模板精准填报约束：空字段保留占位），过滤掉
                if any(value not in (None, "") for value in row.values()):
                    rows.append(row)
    return rows


def _pick_key(row: dict[str, Any], candidates: tuple[str, ...]) -> Optional[str]:
    keys = {str(key).lower(): key for key in row}
    for candidate in candidates:
        if candidate in keys:
            return keys[candidate]
        for key, original in keys.items():
            if candidate in key:
                return original
    return None


def _to_float(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


@log_calls
async def resolve_chart_data(
    session: AsyncSession, *, data_source: dict[str, Any], chart_config: dict[str, Any]
) -> ChartData:
    """按 ``data_source`` 解析绘图数据并构造 :class:`ChartData`（数据不足抛 42202）。"""
    kind = str((data_source or {}).get("kind") or "").strip().lower()
    if kind == "ai_results":
        result = (
            await session.execute(
                # MT-B1 S4：图表数据源 AI 结果按租户过滤（跨租户 result_id 统一 404）
                apply_tenant_filter(
                    select(AiResult).where(AiResult.result_id == data_source.get("result_id")), AiResult,
                )
            )
        ).scalar_one_or_none()
        if result is None:
            raise NotFoundError(f"图表数据源 AI 结果不存在：{data_source.get('result_id')}")
        rows = rows_from_payload(result.content or {}, data_source.get("field_path"))
    elif kind == "dataset":
        rows = await _rows_from_dataset(
            session,
            task_id=data_source.get("task_id"),
            metric=str(data_source.get("metric") or ""),
            group_by=str(data_source.get("group_by") or ""),
        )
    else:
        raise BadRequestError(
            f"data_source.kind 取值非法：{kind}（支持 ai_results / dataset）",
            code=ErrorCode.CHART_DATA_INVALID,
        )
    if not rows:
        raise BadRequestError("图表数据源不足：未解析到可用数据行", code=ErrorCode.CHART_DATA_INVALID)
    return _build_chart_data(rows, chart_config, kind=kind)


async def _rows_from_dataset(
    session: AsyncSession, *, task_id: Any, metric: str, group_by: str
) -> list[dict[str, Any]]:
    """从任务全部 AI 结果聚合数据行（dataset 数据源：``task_id + metric + group_by``）。"""
    if not task_id:
        raise BadRequestError("dataset 数据源必须提供 task_id", code=ErrorCode.CHART_DATA_INVALID)
    results = (
        await session.execute(
            # MT-B1 S4：dataset 聚合源按租户过滤
            apply_tenant_filter(
                select(AiResult).where(AiResult.task_id == task_id).order_by(AiResult.created_at.asc()),
                AiResult,
            )
        )
    ).scalars().all()
    rows: list[dict[str, Any]] = []
    for result in results:
        rows.extend(rows_from_payload(result.content or {}))
    if not rows:
        return []
    metric_key = metric or ""
    group_key = group_by or ""
    if not metric_key or not group_key:
        sample = rows[0]
        metric_key = metric_key or _pick_key(sample, METRIC_KEY_CANDIDATES) or ""
        group_key = group_key or _pick_key(sample, CATEGORY_KEY_CANDIDATES) or ""
    if not metric_key or not group_key:
        raise BadRequestError(
            "dataset 数据源需提供 metric 与 group_by（或数据行中可自动识别）",
            code=ErrorCode.CHART_DATA_INVALID,
        )
    aggregated: dict[str, list[float]] = {}
    for row in rows:
        category = row.get(group_key)
        value = _to_float(row.get(metric_key))
        if category in (None, "") or value is None:
            continue
        aggregated.setdefault(str(category), []).append(value)
    return [
        {group_key: key, metric_key: round(sum(values) / len(values), 4)}
        for key, values in aggregated.items()
    ]


def _build_chart_data(
    rows: list[dict[str, Any]], chart_config: dict[str, Any], *, kind: str
) -> ChartData:
    """把数据行映射为分类轴 + 数值系列（支持 series_field 多系列分组）。"""
    x_field = chart_config.get("x_field")
    y_field = chart_config.get("y_field")
    series_field = chart_config.get("series_field")

    sample = rows[0]
    x_key = x_field or _pick_key(sample, CATEGORY_KEY_CANDIDATES)
    y_key = y_field or _pick_key(sample, METRIC_KEY_CANDIDATES)
    if not x_key or not y_key:
        raise BadRequestError(
            "无法从数据行中识别分类轴/数值列，请在 chart_config 显式指定 x_field/y_field",
            code=ErrorCode.CHART_DATA_INVALID,
        )

    categories: list[str] = []
    for row in rows:
        label = str(row.get(x_key))
        if label not in categories:
            categories.append(label)

    series: list[dict[str, Any]] = []
    if series_field:
        groups: dict[str, dict[str, Optional[float]]] = {}
        for row in rows:
            group = str(row.get(series_field) or "默认系列")
            bucket = groups.setdefault(group, {})
            bucket[str(row.get(x_key))] = _to_float(row.get(y_key))
        for name, bucket in groups.items():
            series.append({"name": name, "values": [bucket.get(category) for category in categories]})
    else:
        series.append({
            "name": str(chart_config.get("series_name") or y_key),
            "values": [_to_float(row.get(y_key)) for row in rows],
        })

    data = ChartData(
        chart_type=str(chart_config.get("chart_type") or "bar"),
        title=str(chart_config.get("title") or ""),
        categories=categories,
        series=series,
        limit_value=_optional_float(chart_config.get("limit_value")),
        limit_label=chart_config.get("limit_label"),
        y_label=chart_config.get("y_label"),
        x_label=chart_config.get("x_label"),
    )
    if kind == "scatter":
        data.x_values = [_to_float(row.get(x_key)) for row in rows]
        data.categories = [str(row.get(x_key)) for row in rows]
    return data


def _optional_float(value: Any) -> Optional[float]:
    return _to_float(value)


# ---------------------------------------------------------------- 限值参考线解析
@log_calls
async def resolve_limit_for_chart(
    session: AsyncSession, *, hint: Optional[str], categories: list[str]
) -> tuple[Optional[float], Optional[str]]:
    """推断限值参考线：优先显式配置，其次按分类轴中的危害因素名查 ``standard_limits``。"""
    candidates = [hint] + list(categories)
    for name in candidates:
        if not name or len(str(name)) < 2:
            continue
        try:
            _, _, rows, _matched_by = await standard_compare_service.query_limits(session, substance=str(name))
        except Exception:  # noqa: BLE001 - 查不到限值时静默降级（不画参考线）
            continue
        twa = [row for row in rows if row.limit_type == "TWA" and row.limit_value is not None]
        chosen = twa[0] if twa else next((row for row in rows if row.limit_value is not None), None)
        if chosen is None:
            continue
        value, _, _ = standard_compare_service.to_base_unit(chosen, chosen.substance_name)
        if value is not None:
            return float(value), f"{chosen.standard_system} {chosen.limit_type}"
    return None, None


# ---------------------------------------------------------------- P1~P5
def chart_to_item(chart: ReportChart) -> dict[str, Any]:
    """P1 元素结构。"""
    return {
        "chart_id": chart.chart_id,
        "report_id": chart.report_id,
        "chart_type": chart.chart_type,
        "title": chart.title,
        "chart_seq": chart.chart_seq,
        "chart_config": chart.chart_config,
        "data_snapshot": chart.data_snapshot,
        "image_format": chart.image_format,
        "image_width": chart.image_width,
        "image_height": chart.image_height,
        "generation_status": chart.generation_status,
        "error_message": chart.error_message,
        "generated_at": chart.generated_at,
        "image_url": f"/api/reports/{chart.report_id}/charts/{chart.chart_id}/image",
    }


@log_calls
async def get_chart(session: AsyncSession, report_id: str, chart_id: str) -> ReportChart:
    """按 report_id + chart_id 取图表（40401 兜底）。

    MT-B1 G1：先经 :func:`report_service.get_report` 父级租户过滤——报告不可见
    即图表 404（report_charts 无 tenant_id 列，批次 2 落列前统一以父级收口，
    覆盖 P3 图片下载 / P4 更新 / P5 删除出口）。
    """
    from app.services import report_service

    await report_service.get_report(session, report_id)
    row = (
        await session.execute(
            select(ReportChart).where(
                ReportChart.report_id == report_id, ReportChart.chart_id == chart_id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"图表不存在：{chart_id}", code=ErrorCode.NOT_FOUND)
    return row


@log_calls
async def list_charts(
    session: AsyncSession,
    report_id: str,
    *,
    chart_type: Optional[str] = None,
    generation_status: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[ReportChart], int]:
    """P1 图表列表。

    MT-B2 S-03：与 get_chart 同口径——先经 :func:`report_service.get_report`
    父级租户过滤（report_charts 无 tenant_id 列，统一以父级报告收口），
    跨租户 report_id 的图表列表统一 404。
    """
    from app.services import report_service

    await report_service.get_report(session, report_id)
    stmt = (
        select(ReportChart)
        .where(ReportChart.report_id == report_id)
        .order_by(ReportChart.chart_seq.asc(), ReportChart.created_at.asc())
    )
    if chart_type:
        stmt = stmt.where(ReportChart.chart_type == chart_type)
    if generation_status:
        stmt = stmt.where(ReportChart.generation_status == generation_status)
    return await paginate(session, stmt, page, page_size)


async def count_charts(session: AsyncSession, report_id: str) -> int:
    """当前报告图表数量（上限校验用；G11：SQL 端 count，避免全量拉行）。"""
    from sqlalchemy import func

    total = (
        await session.execute(
            select(func.count()).select_from(ReportChart).where(ReportChart.report_id == report_id)
        )
    ).scalar_one()
    return int(total)


@log_calls
async def create_charts(
    session: AsyncSession,
    report: Report,
    *,
    items: Optional[list[dict[str, Any]]],
    auto: bool = False,
    generated_by: Optional[str] = None,
) -> dict[str, Any]:
    """P2 生成图表（items 批量 / auto 自动选型），单图失败不阻断（42202 进 failed 明细）。"""
    settings = get_settings()
    limit = settings.max_charts_per_report
    existing = await count_charts(session, report.report_id)

    if auto:
        specs = await build_auto_specs(session, report)
    else:
        specs = list(items or [])
    if len(specs) > limit:
        raise BatchLimitExceededError(
            f"单份报告图表数超过限制（≤{limit}），本次请求 {len(specs)} 张",
            data={"limit": limit, "actual": len(specs), "message": "单报告图表上限 10 张，请分批生成"},
        )
    if existing + len(specs) > limit:
        raise BatchLimitExceededError(
            f"单份报告图表数超过限制（≤{limit}）：已有 {existing} 张，本次再生成 {len(specs)} 张",
            data={"limit": limit, "existing": existing, "actual": len(specs)},
        )

    created: list[ReportChart] = []
    failed: list[dict[str, Any]] = []
    seq_base = await _next_seq(session, report.report_id)
    trace_id = get_trace_id() or new_trace_id()
    for index, spec in enumerate(specs):
        chart_type = str(spec.get("chart_type") or "bar")
        config = dict(spec.get("chart_config") or {})
        chart = ReportChart(
            chart_id=new_uuid(),
            report_id=report.report_id,
            task_id=report.task_id,
            chart_type=chart_type,
            title=spec.get("title") or f"图表 {seq_base + index + 1}",
            chart_seq=spec.get("chart_seq") if spec.get("chart_seq") is not None else seq_base + index,
            chart_config=config,
            generation_status=GenerationStatus.PENDING.value,
            generated_by=generated_by or "system",
            trace_id=trace_id,
        )
        session.add(chart)
        created.append(chart)
    await session.flush()

    # 逐张渲染（单图失败仅记录进 failed 明细，不阻断其余）
    for index, chart in enumerate(created):
        try:
            await _render_one(session, chart, raise_on_failure=True)
        except Exception as exc:  # noqa: BLE001 - 40401/42202/渲染异常统一进入 failed 明细
            code = int(getattr(exc, "code", ErrorCode.CHART_DATA_INVALID) or ErrorCode.CHART_DATA_INVALID)
            failed.append({"index": index, "chart_id": chart.chart_id, "code": code,
                           "message": str(getattr(exc, "message", exc))[:300]})
            logger.warning("chart_create_item_failed | chart_id=%s | code=%s | error=%s",
                           chart.chart_id, code, exc)
    await session.flush()
    logger.info(
        "charts_created | report_id=%s | requested=%d | ok=%d | failed=%d",
        report.report_id, len(specs), len(created) - len(failed), len(failed),
    )
    return {"items": [chart_to_item(chart) for chart in created], "failed": failed}


async def _next_seq(session: AsyncSession, report_id: str) -> int:
    charts = (
        await session.execute(
            select(ReportChart.chart_seq).where(ReportChart.report_id == report_id)
        )
    ).scalars().all()
    return (max(charts) + 1) if charts else 0


@log_calls
async def _render_one(session: AsyncSession, chart: ReportChart, *, raise_on_failure: bool = False) -> ReportChart:
    """执行单张图表渲染（含数据源解析 → 限值推断 → matplotlib 渲染 → 落库）。

    Args:
        raise_on_failure: True 时在记录失败状态后**重新抛出**业务异常（P2 批量生成
            需要把 40401/42202 写入 ``failed`` 明细）；False 时仅记录（P4 更新重绘需
            返回图表元素本身，不让单图失败变成接口错误）。
    """
    chart.generation_status = GenerationStatus.GENERATING.value
    await session.flush()
    config = dict(chart.chart_config or {})
    data_source = dict(config.get("data_source") or {})
    try:
        data = await resolve_chart_data(session, data_source=data_source, chart_config=config)
        data.chart_type = chart.chart_type
        data.title = chart.title or data.title
        if config.get("limit_value") is None and chart.chart_type in ("bar", "line"):
            limit_value, limit_label = await resolve_limit_for_chart(
                session, hint=config.get("limit_label"), categories=data.categories
            )
            if limit_value is not None:
                data.limit_value, data.limit_label = limit_value, limit_label
        settings = get_settings()
        output_path = os.path.join(
            settings.chart_dir, f"{chart.chart_id}.{config.get('image_format') or 'png'}"
        )
        rendered = await asyncio.to_thread(render_chart, data, output_path)
        object_storage.replicate(rendered["image_path"])  # minio 模式：图表产物同步对象存储
        snapshot = {
            "categories": data.categories,
            "series": data.series,
            "limit_value": data.limit_value,
            "limit_label": data.limit_label,
            "x_values": data.x_values,
        }
        chart.data_snapshot = snapshot
        chart.image_path = rendered["image_path"]
        chart.image_format = rendered["image_format"]
        chart.image_width = rendered["image_width"]
        chart.image_height = rendered["image_height"]
        chart.generation_status = GenerationStatus.GENERATED.value
        chart.error_message = None
        chart.generated_at = datetime.now(timezone.utc)
        logger.info("chart_render_ok | chart_id=%s | type=%s", chart.chart_id, chart.chart_type)
        return chart
    except ChartRenderError as exc:
        chart.generation_status = GenerationStatus.FAILED.value
        chart.error_message = str(exc)[:1000]
        logger.warning("chart_render_failed | chart_id=%s | error=%s", chart.chart_id, exc)
        if raise_on_failure:
            raise
        return chart
    except BadRequestError as exc:
        chart.generation_status = GenerationStatus.FAILED.value
        chart.error_message = f"{exc.message}（code={int(exc.code)}）"[:1000]
        logger.warning("chart_data_invalid | chart_id=%s | code=%s", chart.chart_id, exc.code)
        if raise_on_failure:
            raise
        return chart
    except NotFoundError as exc:
        # F4：数据源对象不存在（40401）同样落入 failed 状态，避免图表卡在 generating
        chart.generation_status = GenerationStatus.FAILED.value
        chart.error_message = f"{getattr(exc, 'message', str(exc))}（code=40401）"[:1000]
        logger.warning("chart_source_missing | chart_id=%s | error=%s", chart.chart_id, exc)
        if raise_on_failure:
            raise
        return chart


@log_calls
async def update_chart(
    session: AsyncSession, report_id: str, chart_id: str, *, payload: dict[str, Any]
) -> ReportChart:
    """P4 更新配置并按需重绘。"""
    chart = await get_chart(session, report_id, chart_id)
    if payload.get("title") is not None:
        chart.title = str(payload["title"])[:256]
    if payload.get("chart_seq") is not None:
        chart.chart_seq = int(payload["chart_seq"])
    regenerate = bool(payload.get("regenerate", True))
    if payload.get("chart_config") is not None:
        chart.chart_config = dict(payload["chart_config"])
        regenerate = True if payload.get("regenerate") is None else regenerate
    if regenerate:
        await _render_one(session, chart)
    await session.flush()
    return chart


@log_calls
async def delete_chart(session: AsyncSession, report_id: str, chart_id: str) -> dict[str, Any]:
    """P5 删除图表（含图片文件清理）。"""
    chart = await get_chart(session, report_id, chart_id)
    image_path = chart.image_path
    await session.delete(chart)
    await session.flush()
    if image_path and os.path.exists(image_path):
        try:
            os.remove(image_path)
        except OSError as exc:
            logger.warning("chart_image_remove_failed | chart_id=%s | error=%s", chart_id, exc)
    return {"chart_id": chart_id, "deleted": True}


@log_calls
async def build_auto_specs(session: AsyncSession, report: Report) -> list[dict[str, Any]]:
    """auto=true 自动选型：检测结果对比 → bar（≤5）；历史批次/多次测量 → line（≤5）。"""
    specs: list[dict[str, Any]] = []
    if not report.task_id and not report.result_id:
        return specs
    results = (
        await session.execute(
            # MT-B1 S4：auto 选型的数据源按租户过滤
            apply_tenant_filter(
                select(AiResult)
                .where(
                    (AiResult.task_id == report.task_id)
                    if report.task_id
                    else (AiResult.result_id == report.result_id)
                )
                .order_by(AiResult.created_at.asc()),
                AiResult,
            )
        )
    ).scalars().all()
    rows: list[dict[str, Any]] = []
    for result in results:
        rows.extend(rows_from_payload(result.content or {}))
    if not rows:
        return specs

    sample = rows[0]
    metric_key = _pick_key(sample, METRIC_KEY_CANDIDATES)
    category_key = _pick_key(sample, CATEGORY_KEY_CANDIDATES)
    series_key = _pick_key(sample, SERIES_KEY_CANDIDATES)
    if not metric_key or not category_key:
        return specs

    bar_source = {"kind": "dataset", "task_id": report.task_id} if report.task_id else {
        "kind": "ai_results", "result_id": report.result_id,
    }
    bar_config = {
        "data_source": bar_source,
        "x_field": category_key,
        "y_field": metric_key,
        "series_field": None,
        "y_label": "浓度（mg/m3）",
    }
    specs.append({
        "chart_type": "bar",
        "title": f"各{category_key}检测结果与限值对比",
        "chart_config": bar_config,
    })

    if series_key:
        grouped = {str(row.get(series_key)) for row in rows if row.get(series_key) not in (None, "")}
        if len(grouped) >= 2:
            specs.append({
                "chart_type": "line",
                "title": f"按{series_key}的结果趋势",
                "chart_config": {
                    "data_source": bar_source,
                    "x_field": category_key,
                    "y_field": metric_key,
                    "series_field": series_key,
                },
            })
    return specs[: AUTO_CHARTS_PER_TYPE * 2]


def chart_image_response_path(chart: ReportChart) -> str:
    """P3 图片路径（未生成/失败时由路由层抛 40401）。"""
    if chart.generation_status != GenerationStatus.GENERATED.value or not chart.image_path:
        raise NotFoundError("图表尚未生成或生成失败", code=ErrorCode.NOT_FOUND)
    if not os.path.exists(chart.image_path):
        raise NotFoundError("图表图片文件缺失", code=ErrorCode.NOT_FOUND)
    return chart.image_path


def media_type_of(image_format: str) -> str:
    """图片 MIME 类型。"""
    return {
        "png": "image/png",
        "svg": "image/svg+xml",
        "jpg": "image/jpeg",
    }.get((image_format or "png").lower(), "image/png")
