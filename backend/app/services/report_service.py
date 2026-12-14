# -*- coding: utf-8 -*-
"""报告生成服务（RO-01 PDF / RO-02 docx/xlsx / RO-03 图表嵌入 / RO-04 批量 / RO-05 管理 / RO-06 下载）。

流程：创建 ``pending`` → 异步 ``generating`` → 模板引擎填充（或复用 source_report 内容）→
按 ``file_format`` 分派渲染（pdf: WeasyPrint/内置降级；docx: python-docx；xlsx: openpyxl）→
``generated``。三种格式共用同一内容管线（章节/字段/表格结构与模板 100% 一致）。

MT-B1 隔离改造（ADR-9）：列表/详情/删除统一经 ``apply_tenant_filter`` 租户过滤，
创建经 ``tenant_values`` 落 tenant_id；AUTH_ENABLED=false 整体直通（行为不变）。
其余模块批次 2 跟进。
"""

from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.constants import (
    AuditOperation,
    ErrorCode,
    FileFormat,
    GenerationStatus,
    LogResult,
    ReportType,
    TriggerType,
)
from app.core.errors import AppException, BadRequestError, BatchLimitExceededError, NotFoundError
from app.core import object_storage
from app.core.export_renderer import render_report_html
from app.core.pdf_renderer import render_html_to_pdf
from app.core.template_engine import TemplateEngine
from app.core.tenant import apply_tenant_filter, tenant_values
from app.models import AiResult, AuditLog, DetectionTask, Report, Template
from app.services.llm_log_service import log_tenant_id
from app.services import compliance_service, detection_task_service as task_service
from app.services.form_generation_service import get_template
from app.utils.logging import get_logger, log_calls
from app.utils.pagination import paginate
from app.utils.trace import get_trace_id, new_trace_id

logger = get_logger(__name__)

_ENGINE = TemplateEngine()

#: 后台生成任务强引用集合（S8：防止 asyncio.create_task 的任务被 GC 中途回收）
_BACKGROUND_TASKS: set[asyncio.Task] = set()

REPORT_TYPE_TO_TEMPLATE_CATEGORY: dict[str, str] = {
    ReportType.SAMPLING_PLAN.value: "sampling_plan",
    ReportType.SAMPLE_HANDOVER.value: "sample_handover",
    ReportType.SAMPLING_RECORD.value: "sampling_record",
    ReportType.LAB_RECORD.value: "lab_record",
    ReportType.DETECTION_REPORT.value: "report",
}


def new_uuid() -> str:
    return str(uuid.uuid4())


@log_calls
async def create_report(
    session: AsyncSession,
    *,
    task_id: str,
    template_id: Optional[str] = None,
    report_type: str,
    file_format: str = FileFormat.PDF.value,
    result_id: Optional[str] = None,
    title: Optional[str] = None,
    generated_by: Optional[str] = None,
    source_report_id: Optional[str] = None,
    chart_ids: Optional[list[str]] = None,
) -> Report:
    """创建报告任务（E1，RO-01/RO-02/RO-03：pdf / docx / xlsx；单次 1 份，批量见 :func:`create_reports_batch`）。

    P1 扩展（契约 §3.2 E1）：
    - ``file_format`` 支持 ``docx`` / ``xlsx``（与 PDF 共用内容管线）；
    - ``source_report_id``：以既有报告 content 重新渲染为另一格式；
    - ``chart_ids``：指定嵌入图表，缺省取该报告全部 ``generated`` 图表。
    """
    if file_format not in FileFormat.values():
        raise BadRequestError(f"file_format 取值非法：{file_format}（支持 {FileFormat.values()}）")
    if report_type not in ReportType.values():
        raise BadRequestError(f"report_type 取值非法：{report_type}")

    source_report: Optional[Report] = None
    if source_report_id:
        source_report = await get_report(session, source_report_id)
        template_id = template_id or source_report.template_id
        result_id = result_id or source_report.result_id
        task_id = task_id or source_report.task_id or ""
        if not task_id:
            raise BadRequestError("source_report_id 关联报告缺少任务信息，无法重建")
        title = title or source_report.title
    if not template_id and not result_id and not source_report_id:
        raise BadRequestError("template_id / result_id / source_report_id 至少提供其一")

    task = await task_service.get_task(session, task_id)
    if template_id:
        await get_template(session, template_id, include_inactive=True)
    if result_id:
        # MT-B1 S4：来源 AI 结果按租户校验（跨租户 result_id 直连统一 404）
        exists = (
            await session.execute(
                apply_tenant_filter(select(AiResult).where(AiResult.result_id == result_id), AiResult)
            )
        ).scalar_one_or_none()
        if exists is None:
            raise NotFoundError(f"来源 AI 结果不存在：{result_id}")

    report = Report(
        report_id=new_uuid(),
        task_id=task.task_id,
        template_id=template_id,
        result_id=result_id,
        report_type=report_type,
        title=title or f"{task.client_name}{_report_type_label(report_type)}",
        generation_status=GenerationStatus.PENDING.value,
        file_format=file_format,
        content={"source_report_id": source_report_id} if source_report_id else {},
        generated_by=generated_by,
        trace_id=get_trace_id() or new_trace_id(),
        **tenant_values(Report),  # MT-B1：租户上下文注入 tenant_id（随任务归属）
    )
    session.add(report)
    await session.flush()
    if chart_ids:
        content = dict(report.content or {})
        content["chart_ids"] = list(chart_ids)
        report.content = content
    logger.info("report_created | report_id=%s | type=%s | format=%s", report.report_id, report_type, file_format)
    return report


def _report_type_label(report_type: str) -> str:
    labels = {
        ReportType.DETECTION_REPORT.value: "检测报告",
        ReportType.SAMPLING_PLAN.value: "现场采样计划表",
        ReportType.SAMPLE_HANDOVER.value: "样品交接单",
        ReportType.SAMPLING_RECORD.value: "采样原始记录",
        ReportType.LAB_RECORD.value: "实验室原始记录",
    }
    return labels.get(report_type, "报告")


@log_calls
async def get_report(session: AsyncSession, report_id: str) -> Report:
    """获取报告记录，不存在抛 40401。

    MT-B1：租户过滤（跨租户 id 猜测直连统一 404，不泄露存在性）。
    """
    stmt = apply_tenant_filter(
        select(Report).where(Report.report_id == report_id), Report,
    )
    report = (await session.execute(stmt)).scalar_one_or_none()
    if report is None:
        raise NotFoundError(f"报告不存在：{report_id}", code=ErrorCode.NOT_FOUND)
    return report


@log_calls
async def list_reports(
    session: AsyncSession,
    *,
    task_id: Optional[str] = None,
    report_type: Optional[str] = None,
    generation_status: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[Report], int]:
    """报告分页列表（E2）。MT-B1：租户过滤。"""
    stmt = apply_tenant_filter(select(Report), Report).order_by(Report.created_at.desc())
    if task_id:
        stmt = stmt.where(Report.task_id == task_id)
    if report_type:
        stmt = stmt.where(Report.report_type == report_type)
    if generation_status:
        stmt = stmt.where(Report.generation_status == generation_status)
    return await paginate(session, stmt, page, page_size)


@log_calls
async def delete_report(session: AsyncSession, report_id: str) -> dict[str, Any]:
    """删除报告（E5，含本地文件清理）。"""
    report = await get_report(session, report_id)
    file_path = report.file_path
    await session.delete(report)
    await session.flush()
    if file_path and os.path.exists(file_path):
        try:
            os.remove(file_path)
        except OSError as exc:
            logger.warning("report_file_remove_failed | report_id=%s | error=%s", report_id, exc)
    return {"report_id": report_id, "deleted": True}


@log_calls
async def generate_report(session: AsyncSession, report_id: str) -> Report:
    """同步执行报告生成（E1 异步任务体内调用 / E4 重新生成），按 file_format 分派渲染。"""
    report = await get_report(session, report_id)
    report.generation_status = GenerationStatus.GENERATING.value
    await session.flush()
    try:
        content, html = await _build_report_content(session, report)
        settings = get_settings()
        file_format = (report.file_format or FileFormat.PDF.value).lower()
        if file_format == FileFormat.DOCX.value:
            from app.core.export_renderer import render_report_to_docx

            output_path = os.path.join(settings.report_dir, f"{report.report_id}.docx")
            # G9：python-docx 写盘为同步阻塞，放入线程池执行
            rendered = await asyncio.to_thread(
                render_report_to_docx,
                title=report.title or "职业卫生检测报告",
                report_type=report.report_type,
                task_no=content.get("task_no"),
                client_name=content.get("client_name"),
                filled_data=content.get("filled_data") or {},
                compliance=content.get("compliance") or {},
                output_path=output_path,
                chart_images=content.get("charts") or [],
            )
        elif file_format == FileFormat.XLSX.value:
            from app.core.export_renderer import render_report_to_xlsx

            output_path = os.path.join(settings.report_dir, f"{report.report_id}.xlsx")
            rendered = await asyncio.to_thread(
                render_report_to_xlsx,
                title=report.title or "职业卫生检测报告",
                report_type=report.report_type,
                task_no=content.get("task_no"),
                client_name=content.get("client_name"),
                filled_data=content.get("filled_data") or {},
                compliance=content.get("compliance") or {},
                output_path=output_path,
            )
        else:
            output_path = os.path.join(settings.report_dir, f"{report.report_id}.pdf")
            rendered = await asyncio.to_thread(
                render_html_to_pdf, html, output_path, report.title or "职业卫生检测报告"
            )
        object_storage.replicate(output_path)  # minio 模式：报告产物同步对象存储（失败仅告警）
        # 同任务同类型旧版本置为非最新
        if report.is_latest:
            for other in (
                await session.execute(
                    select(Report).where(
                        Report.task_id == report.task_id,
                        Report.report_type == report.report_type,
                        Report.report_id != report.report_id,
                    )
                )
            ).scalars().all():
                other.is_latest = False
        report.content = content
        report.file_path = rendered["file_path"]
        report.file_size = rendered["file_size"]
        report.generation_status = GenerationStatus.GENERATED.value
        report.generated_at = datetime.now(timezone.utc)
        # G7：version 自增只在 E4 regenerate 单点发生，此处不再叠加
        content["renderer"] = rendered["renderer"]
        logger.info(
            "report_generated | report_id=%s | format=%s | renderer=%s | size=%d",
            report.report_id, file_format, rendered["renderer"], rendered["file_size"],
        )
    except Exception as exc:  # noqa: BLE001 - 生成失败落库为 failed
        report.generation_status = GenerationStatus.FAILED.value
        report.content = {**(report.content or {}), "error_message": str(exc)[:1000]}
        logger.exception("report_generation_failed | report_id=%s", report_id)
    await session.flush()
    return report


@log_calls
async def schedule_generation(report_id: str) -> None:
    """后台异步生成（E1 立即返回，前端轮询 E3）。

    S8：模块级集合持有任务强引用，防止任务被 GC 中途回收。
    """
    from app.db import get_session_factory

    factory = get_session_factory()

    async def _run() -> None:
        try:
            async with factory() as owned_session:
                await generate_report(owned_session, report_id)
                await owned_session.commit()
        except asyncio.CancelledError:
            logger.warning("report_generation_task_cancelled | report_id=%s", report_id)
            raise
        except Exception as exc:  # noqa: BLE001 - 后台任务失败不能让事件循环带异常退出
            logger.exception("report_generation_task_failed | report_id=%s | error=%s", report_id, exc)
        finally:
            _BACKGROUND_TASKS.discard(asyncio.current_task())  # type: ignore[arg-type]

    task = asyncio.create_task(_run())
    _BACKGROUND_TASKS.add(task)


@log_calls
async def regenerate_report(session: AsyncSession, report_id: str) -> Report:
    """重新生成报告（E4）：version 递增，历史保留。"""
    report = await get_report(session, report_id)
    report.version = (report.version or 1) + 1
    report.content = {**(report.content or {}), "regenerated": True}
    await session.flush()
    return await generate_report(session, report.report_id)


async def _task_no_of(session: AsyncSession, task_id: Optional[str]) -> Optional[str]:
    """按 task_id 查业务编号 ``task_no``（audit_logs.bill_no 留痕用），不存在返回 None。"""
    if not task_id:
        return None
    return (
        await session.execute(select(DetectionTask.task_no).where(DetectionTask.task_id == task_id))
    ).scalar_one_or_none()


@log_calls
async def create_reports_batch(
    session: AsyncSession,
    *,
    task_ids: list[str],
    template_id: str,
    report_type: str = ReportType.DETECTION_REPORT.value,
    file_format: str = FileFormat.PDF.value,
    generated_by: Optional[str] = None,
) -> dict[str, Any]:
    """批量创建报告任务（E7，RO-04 / LIM-03：每任务一份，≤ ``max_reports_per_batch``，超限 40002）。

    - 逐份复用 :func:`create_report`（与 E1 完全同一内容管线、状态机与 trace_id 打点，不重写渲染）；
    - 部分失败容忍：单份失败（如任务不存在 40401）不中断其余份，失败明细随 ``items`` 返回；
    - 每份受理成功写一行 ``audit_logs``（operation=report_generate，trace_id 与报告行一致可联查）；
    - 提交与后台生成调度由路由层在整批落库后统一执行（与 E1「先提交再调度」一致）。

    重复 ``task_id`` 视为多份（同任务多报告为合法场景，见 E4 版本语义）。
    """
    settings = get_settings()
    limit = settings.max_reports_per_batch
    if len(task_ids) > limit:
        raise BatchLimitExceededError(
            f"单次批量生成报告数超过限制（≤{limit}），实际 {len(task_ids)}",
            data={"limit": limit, "actual": len(task_ids), "message": f"报告生成单次最多 {limit} 份"},
        )
    items: list[dict[str, Any]] = []
    created: list[Report] = []
    for task_id in task_ids:
        try:
            report = await create_report(
                session,
                task_id=task_id,
                template_id=template_id,
                report_type=report_type,
                file_format=file_format,
                generated_by=generated_by,
            )
            session.add(
                AuditLog(
                    audit_id=new_uuid(),
                    tenant_id=log_tenant_id(),  # MT-B2 R3 收口：批量报告受理留痕随租户（K4 等值过滤可命中）
                    result_id=None,  # 报告无 ai_results 来源（result_id 外键指向 ai_results），留空
                    form_id=None,
                    bill_no=await _task_no_of(session, report.task_id),
                    operation=AuditOperation.REPORT_GENERATE.value,
                    trigger_type=TriggerType.API.value,
                    operator_id=generated_by or "system",
                    retry_count=0,
                    result=LogResult.SUCCESS.value,
                    error_message=None,
                    trace_id=report.trace_id or get_trace_id() or new_trace_id(),
                )
            )
            await session.flush()
            created.append(report)
            items.append({"task_id": task_id, "success": True, "report": report, "message": "已受理，后台生成中"})
            logger.info("report_batch_item_created | task_id=%s | report_id=%s", task_id, report.report_id)
        except AppException as exc:
            # 单份失败不阻断整批（RO-04 部分成功语义）；create_report 的全部校验
            # 均发生在自身写库之前，失败不会污染会话中已创建的其他份（与 fill_batch 同模式）。
            items.append(
                {"task_id": task_id, "success": False, "report": None,
                 "error_code": int(exc.code), "message": exc.message}
            )
            logger.warning(
                "report_batch_item_failed | task_id=%s | code=%s | error=%s", task_id, exc.code, exc.message
            )
    logger.info(
        "report_batch_created | total=%d | ok=%d | failed=%d",
        len(task_ids), len(created), len(task_ids) - len(created),
    )
    return {"items": items, "created": created}


# ---------------------------------------------------------------- 内容与 HTML
async def _build_report_content(session: AsyncSession, report: Report) -> tuple[dict[str, Any], str]:
    """组装报告内容（优先复用来源 AI 结果 / source_report 内容），并渲染 HTML。

    RO-03：自动收集报告图表（``content['chart_ids']`` 指定或缺省取全部 generated 图表），
    PDF/DOCX 渲染时嵌入图片；数据源不足或渲染失败仅记录，不阻断报告生成。
    """
    task = (
        await session.execute(
            select(DetectionTask).where(DetectionTask.task_id == report.task_id)
        )
    ).scalar_one_or_none() if report.task_id else None
    template = (
        await get_template(session, report.template_id, include_inactive=True)
        if report.template_id else None
    )
    ai_result: Optional[AiResult] = None
    if report.result_id:
        ai_result = (
            await session.execute(select(AiResult).where(AiResult.result_id == report.result_id))
        ).scalar_one_or_none()

    filled_data: dict[str, Any] = {}
    source_report_content = (report.content or {}).get("source_report_id")
    if ai_result is not None:
        filled_data = ai_result.content or {}
    elif source_report_content:
        source = await get_report(session, str(source_report_content))
        filled_data = (source.content or {}).get("filled_data") or {}
    elif template is not None:
        source = {
            "fields": {
                "client_name": task.client_name if task else "",
                "industry_type": task.industry_type if task else "",
                "process_desc": task.process_desc if task else "",
                "detection_type": task.detection_type if task else "",
                "task_no": task.task_no if task else "",
            }
        }
        filled_data = _ENGINE.fill(
            template.schema_json, source, [], {}
        ).filled_data

    compliance = await compliance_service.run_checks(
        session, report_id=report.report_id, check_types=["content", "signature"]
    )
    chart_images = await _collect_chart_images(session, report)

    content = {
        "title": report.title,
        "report_type": report.report_type,
        "task_id": report.task_id,
        "task_no": task.task_no if task else None,
        "client_name": task.client_name if task else None,
        "template_id": report.template_id,
        "result_id": report.result_id,
        "filled_data": filled_data,
        "compliance": compliance,
        "charts": chart_images,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    return content, render_report_html(
        title=report.title or "职业卫生检测报告",
        report_type=report.report_type,
        task_no=task.task_no if task else None,
        client_name=task.client_name if task else None,
        filled_data=filled_data,
        compliance=compliance,
        chart_images=chart_images,
    )


async def _collect_chart_images(session: AsyncSession, report: Report) -> list[dict[str, Any]]:
    """收集待嵌入图表（generated 且文件存在）；失败图表记录原因不阻断。"""
    from app.constants import GenerationStatus as _GS
    from app.models import ReportChart as _ReportChart

    requested = list((report.content or {}).get("chart_ids") or [])
    stmt = select(_ReportChart).where(_ReportChart.report_id == report.report_id)
    rows = (await session.execute(stmt)).scalars().all()
    picked = [row for row in rows if (not requested or row.chart_id in requested)]
    images: list[dict[str, Any]] = []
    for row in sorted(picked, key=lambda item: item.chart_seq):
        if row.generation_status != _GS.GENERATED.value or not row.image_path:
            logger.warning(
                "report_chart_skipped | report_id=%s | chart_id=%s | status=%s",
                report.report_id, row.chart_id, row.generation_status,
            )
            continue
        if not os.path.exists(row.image_path):
            logger.warning("report_chart_file_missing | chart_id=%s", row.chart_id)
            continue
        images.append({"chart_id": row.chart_id, "title": row.title, "image_path": row.image_path})
    return images


def render_report_html(**kwargs: Any) -> str:
    """兼容转发：内容管线 HTML 渲染已收敛至 :mod:`app.core.export_renderer`（RO-02 起支持图表嵌入）。

    agent.py（C8）等历史调用点从本模块导入该名字，故保留转发入口；
    参数签名以 ``app.core.export_renderer.render_report_html`` 为准。
    """
    from app.core.export_renderer import render_report_html as _render

    return _render(**kwargs)


def report_to_detail(session: AsyncSession, report: Report, compliance: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """E3 响应结构（含合规摘要与下载链接）。"""
    content = report.content or {}
    return {
        "report_id": report.report_id,
        "task_id": report.task_id,
        "template_id": report.template_id,
        "result_id": report.result_id,
        "report_type": report.report_type,
        "title": report.title,
        "generation_status": report.generation_status,
        "file_format": report.file_format,
        "file_size": report.file_size,
        "version": report.version,
        "is_latest": report.is_latest,
        "download_url": f"/api/reports/{report.report_id}/download",
        "compliance": compliance or content.get("compliance"),
        "error_message": content.get("error_message"),
        "generated_at": report.generated_at,
        "trace_id": report.trace_id,
        "created_at": report.created_at,
    }
