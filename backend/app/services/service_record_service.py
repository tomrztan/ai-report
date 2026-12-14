# -*- coding: utf-8 -*-
"""技术服务记录归档服务（SP-03，表 ``service_records``）。

归档时限（契约 T13 / §4.4-4）：``archive_deadline = report_issued_at + ARCHIVE_WORKDAY_LIMIT``
（默认 20 个工作日，跳过周末与 ``HOLIDAYS`` 配置节假日）。

状态机：``pending_archiving → archived / overdue``；
``overdue`` 由定时任务每日扫描 + 查询即时计算双保险（T16 登记归档时若已过期限写入超期天数快照）。
资质阻断：机构资质 ``verify_status`` 非 ``verified`` 时登记归档返回 40903。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.constants import ArchiveStatus, ErrorCode, VerifyStatus
from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.tenant import apply_tenant_filter, tenant_values
from app.models import DetectionTask, OrgCredential, ServiceRecord
from app.services.form_generation_service import new_uuid
from app.utils.logging import get_logger, log_calls
from app.utils.pagination import paginate
from app.utils.trace import get_trace_id, new_trace_id
from app.utils.workday import add_workdays, overdue_days, parse_holidays

logger = get_logger(__name__)


def record_to_item(record: ServiceRecord, *, detail: bool = False) -> dict[str, Any]:
    """T14 items / T15 详情结构（``days_remaining`` 查询即时计算，负值表示已超期）。"""
    today = datetime.now(timezone.utc).date()
    days_remaining: Optional[int] = None
    if record.archive_deadline and record.archive_status != ArchiveStatus.ARCHIVED.value:
        days_remaining = (record.archive_deadline - today).days
    item: dict[str, Any] = {
        "record_id": record.record_id,
        "service_no": record.service_no,
        "task_id": record.task_id,
        "org_credential_id": record.org_credential_id,
        "service_type": record.service_type,
        "client_name": record.client_name,
        "service_date": record.service_date,
        "report_issued_at": record.report_issued_at,
        "archive_deadline": record.archive_deadline,
        "archive_status": effective_status(record, today),
        "days_remaining": days_remaining,
        "overdue_days": record.overdue_days,
        "archived_at": record.archived_at,
    }
    if detail:
        item.update({
            "archive_location": record.archive_location,
            "materials_count": record.materials_count,
            "remark": record.remark,
            "created_by": record.created_by,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
        })
    return item


def effective_status(record: ServiceRecord, today: Optional[date] = None) -> str:
    """即时归档状态：未归档且已过 archive_deadline → overdue（查询即时计算兜底）。"""
    if record.archive_status == ArchiveStatus.ARCHIVED.value:
        return ArchiveStatus.ARCHIVED.value
    reference = today or datetime.now(timezone.utc).date()
    if record.archive_deadline and record.archive_deadline < reference:
        return ArchiveStatus.OVERDUE.value
    return record.archive_status


def compute_archive_deadline(issued_at: Optional[datetime]) -> tuple[Optional[date], int]:
    """计算归档截止日（``issued_at`` + N 个工作日）；未签发返回 (None, N)。"""
    settings = get_settings()
    limit = int(settings.archive_workday_limit)
    if issued_at is None:
        return None, limit
    base = issued_at.date() if isinstance(issued_at, datetime) else issued_at
    return add_workdays(base, limit, holidays=parse_holidays()), limit


async def generate_service_no(session: AsyncSession) -> str:
    """生成服务编号：``FW + yyyyMMdd + 4 位流水``（同日自增，冲突重试）。"""
    today = datetime.now(timezone.utc).strftime("%Y%m%d")
    prefix = f"FW{today}"
    rows = (
        await session.execute(
            select(ServiceRecord.service_no).where(ServiceRecord.service_no.like(f"{prefix}%"))
        )
    ).scalars().all()
    sequence = 0
    used = set(rows)
    while True:
        sequence += 1
        candidate = f"{prefix}{sequence:04d}"
        if candidate not in used:
            return candidate


# ---------------------------------------------------------------- T13/T14/T15
@log_calls
async def create_record(
    session: AsyncSession, *, payload: dict[str, Any], created_by: Optional[str] = None
) -> ServiceRecord:
    """T13 登记技术服务记录（archive_deadline 由服务端按工作日计算）。"""
    service_type = payload.get("service_type") or "commission"
    if service_type not in ("commission", "periodic", "evaluation", "other"):
        raise BadRequestError(f"service_type 取值非法：{service_type}")
    client_name = str(payload.get("client_name") or "").strip()
    if not client_name:
        raise BadRequestError("client_name 必填")

    if payload.get("org_credential_id"):
        await _require_org(session, payload["org_credential_id"])
    task_id = payload.get("task_id")
    if task_id:
        task = (
            await session.execute(
                # MT-B1 S4：归档记录关联任务按租户校验（跨租户 task_id 直连统一 404）
                apply_tenant_filter(
                    select(DetectionTask).where(DetectionTask.task_id == task_id), DetectionTask,
                )
            )
        ).scalar_one_or_none()
        if task is None:
            raise NotFoundError(f"检测任务不存在：{task_id}", code=ErrorCode.NOT_FOUND)

    issued_at = _parse_dt(payload.get("report_issued_at"))
    deadline, workdays_limit = compute_archive_deadline(issued_at)
    service_no = payload.get("service_no") or await generate_service_no(session)
    record = ServiceRecord(
        record_id=new_uuid(),
        # MT-B2 B-03：写路径落租户归属（auth-off / 系统任务返回空 dict 行为不变）
        **tenant_values(ServiceRecord),
        service_no=service_no,
        task_id=task_id,
        org_credential_id=payload.get("org_credential_id"),
        service_type=service_type,
        client_name=client_name,
        service_date=_parse_date(payload.get("service_date")),
        report_issued_at=issued_at,
        archive_deadline=deadline,
        archive_status=ArchiveStatus.PENDING_ARCHIVING.value,
        archive_location=payload.get("archive_location"),
        materials_count=payload.get("materials_count"),
        remark=payload.get("remark"),
        created_by=created_by,
    )
    session.add(record)
    await session.flush()
    logger.info(
        "service_record_created | record_id=%s | service_no=%s | deadline=%s | workdays=%d",
        record.record_id, record.service_no, deadline, workdays_limit,
    )
    return record


@log_calls
async def get_record(session: AsyncSession, record_id: str) -> ServiceRecord:
    """T15 服务记录，不存在抛 40401。

    MT-B2 B-01：严格租户过滤（服务记录为租户私有数据，无平台共享行）；
    跨租户/不存在统一「服务记录不存在」404，不泄露存在性。
    """
    row = (
        await session.execute(
            apply_tenant_filter(
                select(ServiceRecord).where(ServiceRecord.record_id == record_id), ServiceRecord,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"服务记录不存在：{record_id}", code=ErrorCode.NOT_FOUND)
    return row


@log_calls
async def list_records(
    session: AsyncSession,
    *,
    task_id: Optional[str] = None,
    client_name: Optional[str] = None,
    service_type: Optional[str] = None,
    archive_status: Optional[str] = None,
    deadline_within_days: Optional[int] = None,
    overdue_only: bool = False,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[ServiceRecord], int]:
    """T14 服务记录分页列表（含归档时限预警 / 仅看超期过滤）。

    MT-B2 B-02：严格租户过滤（无平台共享行，跨租户记录不出现在列表）。
    """
    stmt = apply_tenant_filter(
        select(ServiceRecord).order_by(ServiceRecord.created_at.desc()), ServiceRecord,
    )
    if task_id:
        stmt = stmt.where(ServiceRecord.task_id == task_id)
    if client_name:
        stmt = stmt.where(ServiceRecord.client_name.contains(client_name, autoescape=True))
    if service_type:
        stmt = stmt.where(ServiceRecord.service_type == service_type)
    if archive_status:
        stmt = stmt.where(ServiceRecord.archive_status == archive_status)
    if overdue_only:
        # S3（契约 T14「定时任务 + 查询即时计算双保险」）：未跑定时任务时，已过期的
        # 记录仍可能停留在 pending_archiving，故此处用即时口径而非仅存量状态字段。
        today = datetime.now(timezone.utc).date()
        stmt = stmt.where(
            or_(
                ServiceRecord.archive_status == ArchiveStatus.OVERDUE.value,
                and_(
                    ServiceRecord.archive_status == ArchiveStatus.PENDING_ARCHIVING.value,
                    ServiceRecord.archive_deadline.is_not(None),
                    ServiceRecord.archive_deadline < today,
                ),
            )
        )
    if deadline_within_days is not None:
        limit = datetime.now(timezone.utc).date() + timedelta(days=int(deadline_within_days))
        stmt = stmt.where(ServiceRecord.archive_deadline.is_not(None)).where(
            ServiceRecord.archive_deadline <= limit
        )
    started = _parse_date(start_date)
    if started is not None:
        stmt = stmt.where(ServiceRecord.created_at >= started)
    ended = _parse_date(end_date)
    if ended is not None:
        stmt = stmt.where(ServiceRecord.created_at <= ended)
    rows, total = await paginate(session, stmt, page, page_size)
    logger.debug("service_records_listed | filters=%s | total=%d", bool(archive_status or overdue_only), total)
    return rows, total


# ---------------------------------------------------------------- T16/T17
@log_calls
async def update_record(
    session: AsyncSession, record_id: str, *, payload: dict[str, Any], operator: Optional[str] = None
) -> ServiceRecord:
    """T16 更新服务记录（含归档登记；资质非 verified 时返回 40903）。"""
    record = await get_record(session, record_id)
    for field in ("service_no", "task_id", "org_credential_id", "archive_location", "remark"):
        if payload.get(field) is not None:
            setattr(record, field, payload[field])
    if payload.get("service_type"):
        if payload["service_type"] not in ("commission", "periodic", "evaluation", "other"):
            raise BadRequestError(f"service_type 取值非法：{payload['service_type']}")
        record.service_type = payload["service_type"]
    if payload.get("client_name"):
        record.client_name = str(payload["client_name"]).strip()
    if payload.get("service_date"):
        record.service_date = _parse_date(payload["service_date"])
    if payload.get("materials_count") is not None:
        record.materials_count = int(payload["materials_count"])
    if payload.get("report_issued_at"):
        issued_at = _parse_dt(payload["report_issued_at"])
        record.report_issued_at = issued_at
        record.archive_deadline, _limit = compute_archive_deadline(issued_at)

    requested_status = payload.get("archive_status")
    # G4：资质阻断（40903）仅约束「本次发起 archived 流转」；已归档记录的普通字段
    # 修改（档案位置/备注等）不受阻断，避免超出契约「登记归档时阻断」的范围。
    initiating_archive = bool(
        requested_status == ArchiveStatus.ARCHIVED.value
        and record.archive_status != ArchiveStatus.ARCHIVED.value
    )
    if requested_status:
        _transition_archive_status(record, requested_status, archived_at=payload.get("archived_at"))

    if initiating_archive and record.org_credential_id:
        org = await _require_org(session, record.org_credential_id)
        if org.verify_status != VerifyStatus.VERIFIED.value:
            raise ConflictError(
                f"机构资质未通过核验（verify_status={org.verify_status}），不允许登记归档",
                code=ErrorCode.CREDENTIAL_VERIFY_FAILED,
                data={"credential_id": org.credential_id, "verify_status": org.verify_status},
            )
    del operator
    await session.flush()
    logger.info(
        "service_record_updated | record_id=%s | status=%s | deadline=%s",
        record.record_id, record.archive_status, record.archive_deadline,
    )
    return record


def _transition_archive_status(
    record: ServiceRecord, requested: str, *, archived_at: Optional[str] = None
) -> None:
    """归档状态流转（仅允许 pending_archiving→archived / overdue→archived；非法流转 40901）。"""
    current = record.archive_status
    if requested == current:
        return
    if requested == ArchiveStatus.ARCHIVED.value:
        record.archive_status = ArchiveStatus.ARCHIVED.value
        parsed = _parse_dt(archived_at) or datetime.now(timezone.utc)
        record.archived_at = parsed
        deadline = record.archive_deadline
        record.overdue_days = overdue_days(deadline, parsed.date())
        logger.info(
            "service_record_archived | record_id=%s | overdue_days=%s", record.record_id, record.overdue_days
        )
        return
    raise ConflictError(
        f"非法归档状态流转：{current} → {requested}（仅允许 pending_archiving → archived）",
        data={"record_id": record.record_id, "current": current, "requested": requested},
    )


@log_calls
async def delete_record(session: AsyncSession, record_id: str) -> dict[str, Any]:
    """T17 删除服务记录。"""
    record = await get_record(session, record_id)
    await session.delete(record)
    await session.flush()
    return {"record_id": record_id, "deleted": True}


# ---------------------------------------------------------------- 定时扫描
@log_calls
async def update_overdue_records(session: AsyncSession, *, today: Optional[date] = None) -> dict[str, Any]:
    """SP-03 逾期扫描（每日定时任务）：pending_archiving 且已过期限 → overdue。

    Returns:
        ``{scanned, marked, records:[{record_id, overdue_days}]}``
    """
    reference = today or datetime.now(timezone.utc).date()
    # MT-B2：请求上下文调用（非系统任务）时只扫本租户记录；
    # 调度器入口（app/core/scheduler.py）以 tenant_system_scope 声明跨租户豁免。
    rows = (
        await session.execute(
            apply_tenant_filter(
                select(ServiceRecord).where(
                    ServiceRecord.archive_status == ArchiveStatus.PENDING_ARCHIVING.value
                ),
                ServiceRecord,
            )
        )
    ).scalars().all()
    marked: list[dict[str, Any]] = []
    for row in rows:
        if row.archive_deadline and row.archive_deadline < reference:
            row.archive_status = ArchiveStatus.OVERDUE.value
            row.overdue_days = overdue_days(row.archive_deadline, reference)
            marked.append({"record_id": row.record_id, "overdue_days": row.overdue_days})
    await session.flush()
    logger.info("service_records_overdue_scan | scanned=%d | marked=%d", len(rows), len(marked))
    return {"scanned": len(rows), "marked": len(marked), "records": marked}


async def _require_org(session: AsyncSession, credential_id: str) -> OrgCredential:
    """机构资质存在性校验（40401 兜底；MT-B2：租户过滤，跨租户资质同文案 404）。"""
    org = (
        await session.execute(
            apply_tenant_filter(
                select(OrgCredential).where(OrgCredential.credential_id == credential_id),
                OrgCredential,
            )
        )
    ).scalar_one_or_none()
    if org is None:
        raise NotFoundError(f"机构资质不存在：{credential_id}", code=ErrorCode.NOT_FOUND)
    return org


def _parse_dt(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value)[:19])
    except ValueError:
        try:
            parsed = datetime.strptime(str(value)[:10], "%Y-%m-%d")
        except ValueError:
            return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def _parse_date(value: Any) -> Optional[date]:
    if not value:
        return None
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None
