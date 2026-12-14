# -*- coding: utf-8 -*-
"""报告生成接口（E1~E7，RO-01/02/03/04/05/06/LIM-03）。合规检查（F1/Q 组）见 app.api.routes.compliance。

MT-02 功能包门控：本路由组挂 ``require_menu("/reports")``（未分配「报告管理」
功能包的租户一律 403；auth-off 直通、平台身份不受限，见 core/tenant.py）。
"""

from __future__ import annotations

import os
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse

from app.api.deps import CurrentUser, DbSession, PageParams
from app.config import get_settings
from app.constants import ErrorCode, FileFormat
from app.core.errors import BadRequestError, BatchLimitExceededError
from app.core import object_storage
from app.core.tenant import require_menu
from app.schemas.business import ReportBatchCreateRequest, ReportCreateRequest
from app.services import compliance_service
from app.services import report_service
from app.utils.logging import get_logger
from app.utils.pagination import build_page_data
from app.utils.trace import get_trace_id

logger = get_logger(__name__)

router = APIRouter(
    tags=["reports"],
    dependencies=[Depends(require_menu("/reports"))],  # MT-02 功能包门控
)

#: 各格式的下载 MIME 类型（RO-02）
_MEDIA_TYPES: dict[str, str] = {
    FileFormat.PDF.value: "application/pdf",
    FileFormat.DOCX.value: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    FileFormat.XLSX.value: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


@router.post("/api/reports", summary="E1 生成报告（pdf/docx/xlsx，RO-01/RO-02）")
async def create_report(payload: ReportCreateRequest, session: DbSession, user: CurrentUser) -> dict:
    """生成报告（RO-01/RO-02）：异步生成，前端轮询 E3。单次 1 份；批量生成请使用 E7 ``POST /api/reports/batch``。

    P1 扩展（契约 §3.2 E1）：``file_format`` 支持 docx/xlsx；可选 ``source_report_id``
    （既有报告换格式重渲染）、``chart_ids``（指定嵌入图表）。
    """
    # DEFECT-018：显式拒绝批量请求（LIM-03，max_reports_per_batch 语义落地；批量场景引导至 E7）
    batch_fields = [field for field in ("task_ids", "template_ids") if getattr(payload, field, None)]
    if batch_fields:
        settings = get_settings()
        raise BatchLimitExceededError(
            f"单次仅支持生成 1 份报告，批量请使用 POST /api/reports/batch（RO-04），请移除批量字段：{batch_fields}",
            data={"limit": 1, "max_reports_per_batch": settings.max_reports_per_batch,
                  "fields": batch_fields},
        )
    report = await report_service.create_report(
        session,
        task_id=payload.task_id,
        template_id=payload.template_id,
        report_type=payload.report_type,
        file_format=payload.file_format,
        result_id=payload.result_id,
        title=payload.title,
        generated_by=user,
        source_report_id=payload.source_report_id,
        chart_ids=payload.chart_ids,
    )
    # 先提交再调度后台生成任务，避免后台会话读不到未提交数据
    await session.commit()
    await report_service.schedule_generation(report.report_id)
    return {
        "code": 0,
        "message": "success",
        "data": {
            "report_id": report.report_id,
            "generation_status": report.generation_status,
            "file_format": report.file_format,
            "trace_id": report.trace_id,
        },
    }


@router.post("/api/reports/batch", summary="E7 批量生成报告（RO-04，每任务一份，≤10 份）")
async def create_reports_batch(payload: ReportBatchCreateRequest, session: DbSession, user: CurrentUser) -> dict:
    """批量生成报告（P2 RO-04 / LIM-03）：每任务一份（1~10 份），部分失败不中断其余份。

    - 超限拒绝：``len(task_ids)`` > ``max_reports_per_batch``（默认 10）返回 40002，data 携带 ``limit``；
    - 生成方式与 E1 完全一致：受理返回（``generation_status=pending``）→ 后台异步生成 → 前端轮询 E3；
    - 每份受理成功写 ``audit_logs``（operation=report_generate），``trace_id`` 整批共用且与各报告行一致；
    - 响应 data：``{total, succeeded, failed, items:[{task_id, success, report_id|error_code, message}]}``。
    """
    result = await report_service.create_reports_batch(
        session,
        task_ids=payload.task_ids,
        template_id=payload.template_id,
        report_type=payload.report_type,
        file_format=payload.file_format,
        generated_by=user,
    )
    # 先提交整批，再统一调度后台生成任务（与 E1 相同：避免后台会话读不到未提交数据）
    await session.commit()
    items: list[dict[str, Any]] = []
    succeeded = 0
    for item in result["items"]:
        report = item["report"]
        if item["success"] and report is not None:
            succeeded += 1
            items.append(
                {
                    "task_id": item["task_id"],
                    "success": True,
                    "report_id": report.report_id,
                    "generation_status": report.generation_status,
                    "file_format": report.file_format,
                    "message": item["message"],
                }
            )
        else:
            items.append(
                {
                    "task_id": item["task_id"],
                    "success": False,
                    "error_code": item["error_code"],
                    "message": item["message"],
                }
            )
    for report in result["created"]:
        await report_service.schedule_generation(report.report_id)
    return {
        "code": 0,
        "message": "success",
        "data": {
            "total": len(payload.task_ids),
            "succeeded": succeeded,
            "failed": len(payload.task_ids) - succeeded,
            "items": items,
        },
    }


@router.get("/api/reports", summary="E2 报告分页列表")
async def list_reports(
    session: DbSession,
    page: PageParams,
    task_id: Optional[str] = Query(default=None),
    report_type: Optional[str] = Query(default=None),
    generation_status: Optional[str] = Query(default=None),
) -> dict:
    """报告分页列表（RO-05）。"""
    rows, total = await report_service.list_reports(
        session, task_id=task_id, report_type=report_type,
        generation_status=generation_status, page=page[0], page_size=page[1],
    )
    items = [report_service.report_to_detail(session, row) for row in rows]
    return {"code": 0, "message": "success", "data": build_page_data(items, page[0], page[1], total)}


@router.get("/api/reports/{report_id}", summary="E3 报告详情 + 下载链接")
async def get_report(report_id: str, session: DbSession) -> dict:
    """报告详情（含合规检查摘要与下载链接，RO-05）。"""
    report = await report_service.get_report(session, report_id)
    compliance = None
    try:
        compliance = await compliance_service.run_checks(
            session, report_id=report_id, check_types=["content", "signature"]
        )
    except Exception as exc:  # noqa: BLE001 - 合规检查失败不阻断详情
        logger.warning("report_compliance_summary_failed | error=%s", exc)
    return {"code": 0, "message": "success", "data": report_service.report_to_detail(session, report, compliance)}


@router.post("/api/reports/{report_id}/regenerate", summary="E4 重新生成报告")
async def regenerate_report(report_id: str, session: DbSession) -> dict:
    """重新生成报告（version 递增，历史保留）。"""
    report = await report_service.regenerate_report(session, report_id)
    await session.commit()
    return {"code": 0, "message": "success", "data": report_service.report_to_detail(session, report)}


@router.delete("/api/reports/{report_id}", summary="E5 删除报告")
async def delete_report(report_id: str, session: DbSession) -> dict:
    """删除报告（含本地文件清理）。"""
    result = await report_service.delete_report(session, report_id)
    await session.commit()
    return {"code": 0, "message": "success", "data": result}


@router.get("/api/reports/{report_id}/download", summary="E6 报告文件流下载（pdf/docx/xlsx）")
async def download_report(report_id: str, session: DbSession) -> FileResponse:
    """报告文件流式下载（RO-06；按 file_format 返回对应 MIME 与扩展名）。"""
    report = await report_service.get_report(session, report_id)
    report.file_path = object_storage.ensure_local(report.file_path) if report.file_path else report.file_path
    if report.generation_status != "generated" or not report.file_path or not os.path.exists(report.file_path):
        raise BadRequestError(
            f"报告尚未生成完成（generation_status={report.generation_status}）",
            code=ErrorCode.CONFLICT,
        )
    file_format = (report.file_format or FileFormat.PDF.value).lower()
    return FileResponse(
        report.file_path,
        media_type=_MEDIA_TYPES.get(file_format, "application/octet-stream"),
        filename=f"{report.report_id}.{file_format}",
        headers={"X-Trace-Id": get_trace_id() or "", "X-File-Format": file_format},
    )
