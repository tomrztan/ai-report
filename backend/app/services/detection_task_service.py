# -*- coding: utf-8 -*-
"""检测任务服务（DT-01~06）。

MT-B1 隔离改造（ADR-9）：列表/详情/更新/删除统一经 ``apply_tenant_filter`` 租户过滤，
创建经 ``tenant_values`` 落 tenant_id；AUTH_ENABLED=false 整体直通（行为不变）。
其余模块批次 2 跟进。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import (
    TASK_STATUS_TRANSITIONS,
    AuditOperation,
    ErrorCode,
    LogResult,
    TaskStatus,
    TriggerType,
)
from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.tenant import apply_tenant_filter, tenant_values
from app.models import AiResult, AuditLog, DetectionTask, RawMaterial, Report, SplitResult
from app.services.llm_log_service import log_tenant_id
from app.utils.logging import get_logger, log_calls
from app.utils.trace import get_trace_id, new_trace_id

logger = get_logger(__name__)


def new_uuid() -> str:
    return str(uuid.uuid4())


async def _record_task_log(
    session: AsyncSession,
    *,
    operation: str,
    task_no: Optional[str],
    operator_id: Optional[str],
    result: str = LogResult.SUCCESS.value,
    error_message: Optional[str] = None,
) -> None:
    """任务操作留痕（DT-06 / K5）：任务创建、更新、删除均写 audit_logs（DEFECT-015）。"""
    session.add(
        AuditLog(
            audit_id=new_uuid(),
            tenant_id=log_tenant_id(),  # MT-B2 R3 收口：任务留痕随租户（K5 等值过滤可命中）
            result_id=None,
            form_id=None,
            bill_no=task_no,
            operation=operation,
            trigger_type=TriggerType.MANUAL.value,
            operator_id=operator_id or "system",
            retry_count=0,
            result=result,
            error_message=error_message[:1000] if error_message else None,
            trace_id=get_trace_id() or new_trace_id(),
        )
    )
    await session.flush()


@log_calls
async def create_task(
    session: AsyncSession,
    *,
    client_name: str,
    detection_type: str = "commission",
    industry_type: Optional[str] = None,
    process_desc: Optional[str] = None,
    creator_id: Optional[str] = None,
) -> DetectionTask:
    """创建检测任务并生成业务编号 ``task_no``（DT-01，格式 RW+YYYYMMDD+4 位流水）。"""
    task_no = await _generate_task_no(session)
    task = DetectionTask(
        task_id=new_uuid(),
        task_no=task_no,
        client_name=client_name,
        detection_type=detection_type,
        industry_type=industry_type,
        process_desc=process_desc,
        creator_id=creator_id,
        task_status=TaskStatus.PENDING.value,
        **tenant_values(DetectionTask),  # MT-B1：租户上下文注入 tenant_id（auth-off 直通为空）
    )
    session.add(task)
    await session.flush()
    await _record_task_log(
        session, operation=AuditOperation.TASK_CREATE.value, task_no=task.task_no, operator_id=creator_id
    )
    logger.info("detection_task_created | task_id=%s | task_no=%s", task.task_id, task.task_no)
    return task


async def _generate_task_no(session: AsyncSession) -> str:
    """生成任务业务编号：RW + 日期 + 当日序号（并发下以 task_no 唯一约束兜底重试）。"""
    today = datetime.utcnow().strftime("%Y%m%d")
    prefix = f"RW{today}"
    result = await session.execute(
        select(func.count()).select_from(DetectionTask).where(DetectionTask.task_no.like(f"{prefix}%"))
    )
    sequence = int(result.scalar_one()) + 1
    for _ in range(20):
        candidate = f"{prefix}{sequence:04d}"
        exists = await session.execute(
            select(DetectionTask.id).where(DetectionTask.task_no == candidate).limit(1)
        )
        if exists.scalar_one_or_none() is None:
            return candidate
        sequence += 1
    raise ConflictError("任务编号生成失败，请重试")


@log_calls
async def get_task(session: AsyncSession, task_id: str) -> DetectionTask:
    """按 task_id 获取任务，不存在时抛 40401。

    MT-B1：租户过滤（跨租户 id 猜测直连统一 404，不泄露存在性）。
    """
    stmt = apply_tenant_filter(
        select(DetectionTask).where(DetectionTask.task_id == task_id), DetectionTask,
    )
    task = (await session.execute(stmt)).scalar_one_or_none()
    if task is None:
        raise NotFoundError(f"检测任务不存在：{task_id}", code=ErrorCode.NOT_FOUND)
    return task


@log_calls
async def list_tasks(
    session: AsyncSession,
    *,
    status: Optional[str] = None,
    industry_type: Optional[str] = None,
    keyword: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[DetectionTask], int]:
    """任务分页列表（DT-02）。MT-B1：租户过滤（ADR-9 一次等值过滤）。"""
    stmt = apply_tenant_filter(select(DetectionTask), DetectionTask).order_by(DetectionTask.created_at.desc())
    if status:
        stmt = stmt.where(DetectionTask.task_status == status)
    if industry_type:
        stmt = stmt.where(DetectionTask.industry_type == industry_type)
    if keyword:
        stmt = stmt.where(DetectionTask.client_name.contains(keyword, autoescape=True))  # B6
    from app.utils.pagination import paginate

    return await paginate(session, stmt, page, page_size)


@log_calls
async def update_task(
    session: AsyncSession, task_id: str, changes: dict[str, Any], operator_id: Optional[str] = None
) -> DetectionTask:
    """更新任务基础信息；``task_status`` 仅允许合法流转，非法流转返回 40901（DT-06）。"""
    task = await get_task(session, task_id)
    new_status = changes.pop("task_status", None)
    for field, value in changes.items():
        if value is not None and hasattr(task, field):
            setattr(task, field, value)
    if new_status and new_status != task.task_status:
        allowed = TASK_STATUS_TRANSITIONS.get(task.task_status, set())
        if new_status not in allowed:
            raise ConflictError(
                f"不允许的状态流转：{task.task_status} → {new_status}",
                data={"current": task.task_status, "allowed": sorted(allowed)},
            )
        task.task_status = new_status
        logger.info("detection_task_status_changed | task_id=%s | to=%s", task_id, new_status)
    await session.flush()
    await _record_task_log(
        session,
        operation=AuditOperation.TASK_UPDATE.value,
        task_no=task.task_no,
        operator_id=operator_id,
        error_message=f"状态流转至 {task.task_status}" if new_status else None,
    )
    return task


@log_calls
async def delete_task(session: AsyncSession, task_id: str) -> dict[str, Any]:
    """删除任务（级联删除资料与拆分片段，保留 AI 结果与日志），并写任务操作留痕（DT-05/06）。"""
    task = await get_task(session, task_id)
    task_no = task.task_no  # 先取值：delete + flush 后实例属性将被过期，避免悬空访问
    materials = (
        await session.execute(select(func.count()).select_from(RawMaterial).where(RawMaterial.task_id == task_id))
    ).scalar_one()
    ai_results = (
        await session.execute(select(func.count()).select_from(AiResult).where(AiResult.task_id == task_id))
    ).scalar_one()
    reports = (
        await session.execute(select(func.count()).select_from(Report).where(Report.task_id == task_id))
    ).scalar_one()
    # DEFECT-013：真实统计拆分片段行数（此前用资料条数冒充）
    split_results = int(
        (
            await session.execute(
                select(func.count()).select_from(SplitResult).where(
                    SplitResult.material_id.in_(select(RawMaterial.material_id).where(RawMaterial.task_id == task_id))
                )
            )
        ).scalar_one()
    )
    for material in (
        await session.execute(select(RawMaterial).where(RawMaterial.task_id == task_id))
    ).scalars().all():
        await session.delete(material)  # split_results 由 ORM 级联删除
    ai_results_rows = (
        await session.execute(select(AiResult).where(AiResult.task_id == task_id))
    ).scalars().all()
    for row in ai_results_rows:
        row.task_id = None  # SET NULL：保留审核与追溯链
    for report in (await session.execute(select(Report).where(Report.task_id == task_id))).scalars().all():
        await session.delete(report)
    await session.delete(task)
    await session.flush()
    await _record_task_log(
        session, operation=AuditOperation.TASK_DELETE.value, task_no=task_no,
        operator_id=None, result=LogResult.SUCCESS.value,
        error_message=f"删除任务并级联资料 {int(materials)} 条 / 拆分片段 {split_results} 条",
    )
    logger.warning(
        "detection_task_deleted | task_id=%s | materials=%d | split_results=%d | ai_results_detached=%d | reports=%d",
        task_id, materials, split_results, len(ai_results_rows), reports,
    )
    return {
        "task_id": task_id,
        "deleted": True,
        "cascaded": {"materials": int(materials), "split_results": split_results},
        "detached": {"ai_results": len(ai_results_rows)},
    }


@log_calls
async def get_task_detail(session: AsyncSession, task_id: str) -> dict[str, Any]:
    """任务详情（含关联资料 / AI 结果 / 报告计数，DT-03）。"""
    task = await get_task(session, task_id)
    materials_count = int(
        (
            await session.execute(
                select(func.count()).select_from(RawMaterial).where(RawMaterial.task_id == task_id)
            )
        ).scalar_one()
    )
    ai_results_count = int(
        (
            await session.execute(select(func.count()).select_from(AiResult).where(AiResult.task_id == task_id))
        ).scalar_one()
    )
    reports_count = int(
        (
            await session.execute(select(func.count()).select_from(Report).where(Report.task_id == task_id))
        ).scalar_one()
    )
    return {
        "task": task,
        "materials_count": materials_count,
        "ai_results_count": ai_results_count,
        "reports_count": reports_count,
    }


@log_calls
async def transition_to_filled(session: AsyncSession, task_id: str) -> None:
    """填报完成后推进任务状态 pending → filled（Agent 链路内部调用）。"""
    try:
        task = await get_task(session, task_id)
    except NotFoundError:
        return
    if task.task_status == TaskStatus.PENDING.value:
        task.task_status = TaskStatus.FILLED.value
        await session.flush()
        logger.info("detection_task_filled | task_id=%s", task_id)


def raise_bad_request(message: str) -> None:
    """显式参数错误（供路由层使用）。"""
    raise BadRequestError(message)
