# -*- coding: utf-8 -*-
"""报告图表接口（P1~P5，RO-03 图表自动生成）。

MT-02 功能包门控：图表属报告管理功能域，随 /reports 挂 ``require_menu("/reports")``。
"""

from __future__ import annotations

import os
from typing import Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse

from app.api.deps import CurrentUser, DbSession, PageParams
from app.core import object_storage
from app.core.tenant import require_menu
from app.services import chart_service, report_service
from app.schemas.p1 import ChartCreateRequest, ChartUpdateRequest
from app.utils.logging import get_logger
from app.utils.pagination import build_page_data
from app.utils.trace import get_trace_id

logger = get_logger(__name__)

router = APIRouter(
    prefix="/api/reports", tags=["report-charts"],
    dependencies=[Depends(require_menu("/reports"))],  # MT-02 功能包门控
)


@router.get("/{report_id}/charts", summary="P1 图表列表（RO-03）")
async def list_charts(
    report_id: str,
    session: DbSession,
    page: PageParams,
    chart_type: Optional[str] = Query(default=None),
    generation_status: Optional[str] = Query(default=None),
) -> dict:
    """报告图表分页列表（前端仅展示与触发，不做客户端渲染）。"""
    await report_service.get_report(session, report_id)
    rows, total = await chart_service.list_charts(
        session, report_id, chart_type=chart_type, generation_status=generation_status,
        page=page[0], page_size=page[1],
    )
    items = [chart_service.chart_to_item(row) for row in rows]
    return {"code": 0, "message": "success", "data": build_page_data(items, page[0], page[1], total)}


@router.post("/{report_id}/charts", summary="P2 生成图表（单图/批量/自动选型，≤10 张/报告）")
async def create_charts(
    report_id: str, payload: ChartCreateRequest, session: DbSession, user: CurrentUser
) -> dict:
    """生成图表：``items`` 显式配置 或 ``auto=true`` 按报告数据特征自动选型（各 ≤5 张）。

    单图失败不阻断（数据源不足返回 42202 并进入 failed 明细）；渲染依赖缺失时该图
    ``generation_status='failed'``，不影响报告本身。
    """
    report = await report_service.get_report(session, report_id)
    result = await chart_service.create_charts(
        session, report,
        items=[item.model_dump() for item in (payload.items or [])],
        auto=payload.auto, generated_by=user,
    )
    await session.commit()
    return {"code": 0, "message": "success", "data": result}


@router.get("/{report_id}/charts/{chart_id}/image", summary="P3 图表图片流下载")
async def download_chart_image(report_id: str, chart_id: str, session: DbSession) -> FileResponse:
    """图表静态图片（``Content-Type: image/png|svg``，``Content-Disposition: inline``）。"""
    chart = await chart_service.get_chart(session, report_id, chart_id)
    path = object_storage.ensure_local(chart_service.chart_image_response_path(chart))
    return FileResponse(
        path,
        media_type=chart_service.media_type_of(chart.image_format),
        filename=os.path.basename(path),
        content_disposition_type="inline",
        headers={"X-Trace-Id": get_trace_id() or ""},
    )


@router.put("/{report_id}/charts/{chart_id}", summary="P4 更新图表配置并重绘")
async def update_chart(
    report_id: str, chart_id: str, payload: ChartUpdateRequest, session: DbSession
) -> dict:
    """更新标题/配置/排序；配置变更默认立即重绘（生成中前端轮询 P1）。"""
    chart = await chart_service.update_chart(
        session, report_id, chart_id, payload=payload.model_dump(exclude_none=True)
    )
    await session.commit()
    return {"code": 0, "message": "success", "data": chart_service.chart_to_item(chart)}


@router.delete("/{report_id}/charts/{chart_id}", summary="P5 删除图表（含图片文件）")
async def delete_chart(report_id: str, chart_id: str, session: DbSession) -> dict:
    """删除图表记录与本地图片文件。"""
    result = await chart_service.delete_chart(session, report_id, chart_id)
    await session.commit()
    return {"code": 0, "message": "success", "data": result}
