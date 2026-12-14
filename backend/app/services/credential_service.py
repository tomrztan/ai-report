# -*- coding: utf-8 -*-
"""机构资质与人员资质服务（SP-01 / SP-02，表 ``org_credentials`` / ``personnel_credentials``）。

核验为**规则核验 + 人工确认**（契约 §4.4-5，不引入外部数据源）：
- ``qualification_valid`` 证书在有效期内（含到期预警窗口）；
- ``scope_covered`` 业务范围覆盖本次服务（与业务范围清单比对）；
- ``personnel_qualified`` 关键人员资质齐全（授权签字人/技术负责人等在有效期内）；
- ``no_record_suspension`` 无不良记录（P1 无外部数据源，规则式显式降级说明）。

质量红线：**身份证号仅存脱敏值**（``id_card_masked``），明文不落库、不入日志。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import (
    CertStatus,
    DEFAULT_EXPIRING_DAYS,
    ErrorCode,
    ORG_VERIFY_CHECK_ITEMS,
    PERSON_VERIFY_CHECK_ITEMS,
    PersonType,
    VerifyStatus,
)
from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.tenant import apply_tenant_filter, tenant_values
from app.models import OrgCredential, PersonnelCredential
from app.services.form_generation_service import new_uuid
from app.utils.logging import get_logger, log_calls
from app.utils.masking import mask_id_card as mask_id_card_value
from app.utils.masking import mask_text
from app.utils.pagination import paginate
from app.utils.trace import get_trace_id, new_trace_id

logger = get_logger(__name__)

#: 机构资质有效期预警窗口内仍视为有效但提示即将到期
def cert_status_effective(expiry_date: Optional[date], *, today: Optional[date] = None) -> str:
    """证书状态即时计算（valid → expiring / expired / invalid）。"""
    reference = today or datetime.now(timezone.utc).date()
    if expiry_date is None:
        return CertStatus.VALID.value
    if expiry_date < reference:
        return CertStatus.EXPIRED.value
    if (expiry_date - reference).days <= DEFAULT_EXPIRING_DAYS:
        return CertStatus.EXPIRING.value
    return CertStatus.VALID.value


def mask_id_card(id_card_no: Optional[str]) -> Optional[str]:
    """身份证号脱敏（F7/R5：统一委托 ``utils.masking`` 的仓库标准口径，不再本地实现）。

    空值/纯空白视为未提供，返回 None（不产出假掩码）。
    """
    text = (id_card_no or "").strip()
    if not text:
        return None
    masked = mask_id_card_value(text)
    return mask_text(masked) if masked != "***" else masked


# ---------------------------------------------------------------- 序列化
def org_to_summary(row: OrgCredential) -> dict[str, Any]:
    """T2 items 结构（``cert_status_effective`` 服务端即时计算）。"""
    return {
        "credential_id": row.credential_id,
        "org_name": row.org_name,
        "org_code": row.org_code,
        "qualification_no": row.qualification_no,
        "qualification_level": row.qualification_level,
        "expiry_date": row.expiry_date,
        "verify_status": row.verify_status,
        "cert_status_effective": cert_status_effective(row.expiry_date),
    }


def org_to_detail(row: OrgCredential, *, personnel_count: int = 0) -> dict[str, Any]:
    """T3 详情结构。"""
    return {
        **org_to_summary(row),
        "business_scope": row.business_scope,
        "issued_by": row.issued_by,
        "issue_date": row.issue_date,
        "legal_rep": row.legal_rep,
        "verified_at": row.verified_at,
        "verify_result": row.verify_result,
        "cert_file_path": row.cert_file_path,
        "remark": row.remark,
        "personnel_count": personnel_count,
        "created_by": row.created_by,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def person_to_summary(row: PersonnelCredential) -> dict[str, Any]:
    """T8 items 结构（身份证号只回脱敏值）。"""
    return {
        "person_id": row.person_id,
        "org_credential_id": row.org_credential_id,
        "person_name": row.person_name,
        "id_card_masked": row.id_card_masked,
        "person_type": row.person_type,
        "cert_no": row.cert_no,
        "cert_status_effective": cert_status_effective(row.expiry_date),
        "cert_status": row.cert_status,
        "expiry_date": row.expiry_date,
        "verify_status": row.verify_status,
    }


def person_to_detail(row: PersonnelCredential) -> dict[str, Any]:
    """T9 详情结构（响应中永远只有脱敏身份证号）。"""
    return {
        **person_to_summary(row),
        "cert_name": row.cert_name,
        "cert_level": row.cert_level,
        "specialty": row.specialty,
        "issue_date": row.issue_date,
        "verified_at": row.verified_at,
        "verify_result": row.verify_result,
        "cert_file_path": row.cert_file_path,
        "remark": row.remark,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


# ---------------------------------------------------------------- 机构资质 CRUD（T1~T5）
@log_calls
async def create_org_credential(
    session: AsyncSession, *, payload: dict[str, Any], created_by: Optional[str] = None
) -> OrgCredential:
    """T1 登记机构资质（verify_status=pending，待核验）。"""
    row = OrgCredential(
        credential_id=new_uuid(),
        org_name=str(payload["org_name"]).strip(),
        org_code=payload.get("org_code"),
        qualification_no=payload.get("qualification_no"),
        qualification_level=payload.get("qualification_level"),
        business_scope=list(payload.get("business_scope") or []),
        issued_by=payload.get("issued_by"),
        issue_date=_parse_date(payload.get("issue_date")),
        expiry_date=_parse_date(payload.get("expiry_date")),
        legal_rep=payload.get("legal_rep"),
        verify_status=VerifyStatus.PENDING.value,
        verify_result={},
        cert_file_path=payload.get("cert_file_path"),
        remark=payload.get("remark"),
        created_by=created_by,
        # MT-B2 S-01：写路径落租户归属（auth-off / 系统任务返回空 dict 行为不变）
        **tenant_values(OrgCredential),
    )
    _check_date_order(row.issue_date, row.expiry_date)
    session.add(row)
    await session.flush()
    logger.info("org_credential_created | credential_id=%s | org=%s", row.credential_id, row.org_name)
    return row


@log_calls
async def get_org_credential(session: AsyncSession, credential_id: str) -> OrgCredential:
    """T3 机构资质，不存在抛 40401。

    MT-B2 S-01：严格租户过滤（机构资质为租户私有数据，无平台共享行）；
    跨租户/不存在统一「机构资质不存在」404，不泄露存在性。
    """
    row = (
        await session.execute(
            apply_tenant_filter(
                select(OrgCredential).where(OrgCredential.credential_id == credential_id),
                OrgCredential,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"机构资质不存在：{credential_id}", code=ErrorCode.NOT_FOUND)
    return row


@log_calls
async def list_org_credentials(
    session: AsyncSession,
    *,
    org_name: Optional[str] = None,
    org_code: Optional[str] = None,
    qualification_level: Optional[str] = None,
    verify_status: Optional[str] = None,
    expiring_within_days: Optional[int] = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[OrgCredential], int]:
    """T2 机构资质分页列表（含到期预警过滤）。

    MT-B2 S-01：严格租户过滤（无平台共享行，跨租户资质不出现在列表）。
    """
    stmt = apply_tenant_filter(
        select(OrgCredential).order_by(OrgCredential.created_at.desc()), OrgCredential,
    )
    if org_name:
        stmt = stmt.where(OrgCredential.org_name.contains(org_name, autoescape=True))
    if org_code:
        stmt = stmt.where(OrgCredential.org_code == org_code)
    if qualification_level:
        stmt = stmt.where(OrgCredential.qualification_level == qualification_level)
    if verify_status:
        stmt = stmt.where(OrgCredential.verify_status == verify_status)
    if expiring_within_days is not None:
        limit = _today_plus(int(expiring_within_days))
        stmt = stmt.where(OrgCredential.expiry_date.is_not(None)).where(OrgCredential.expiry_date <= limit)
    return await paginate(session, stmt, page, page_size)


@log_calls
async def update_org_credential(
    session: AsyncSession, credential_id: str, *, payload: dict[str, Any]
) -> OrgCredential:
    """T4 更新机构资质（任意子集；有效期变更后同步 cert 状态）。"""
    row = await get_org_credential(session, credential_id)
    for field in ("org_name", "org_code", "qualification_no", "qualification_level", "issued_by",
                  "legal_rep", "cert_file_path", "remark"):
        if payload.get(field) is not None:
            setattr(row, field, payload[field])
    if payload.get("business_scope") is not None:
        row.business_scope = list(payload["business_scope"])
    for field in ("issue_date", "expiry_date"):
        if payload.get(field):
            setattr(row, field, _parse_date(payload[field]))
    _check_date_order(row.issue_date, row.expiry_date)
    _sync_cert_status(row, None)
    await session.flush()
    logger.info("org_credential_updated | credential_id=%s", credential_id)
    return row


@log_calls
async def delete_org_credential(session: AsyncSession, credential_id: str) -> dict[str, Any]:
    """T5 删除机构资质（级联删人员资质；服务记录由 FK 置空保留法规留痕）。"""
    row = await get_org_credential(session, credential_id)
    personnel = (
        await session.execute(
            # MT-B2 S-01：级联删除范围补租户过滤（org 已归属校验，此处为纵深防御）
            apply_tenant_filter(
                select(PersonnelCredential).where(
                    PersonnelCredential.org_credential_id == credential_id
                ),
                PersonnelCredential,
            )
        )
    ).scalars().all()
    for person in personnel:
        await session.delete(person)
    await session.delete(row)
    await session.flush()
    logger.info(
        "org_credential_deleted | credential_id=%s | cascaded_personnel=%d", credential_id, len(personnel)
    )
    return {
        "credential_id": credential_id,
        "deleted": True,
        "cascaded": {"personnel": len(personnel)},
        "retained": {"service_records": "org_credential_id 置空（法规留痕）"},
    }


# ---------------------------------------------------------------- T6 机构核验
@log_calls
async def verify_org_credential(
    session: AsyncSession,
    *,
    credential_id: str,
    check_items: Optional[list[str]] = None,
    source: str = "manual",
) -> dict[str, Any]:
    """T6 机构资质核验（规则核验：有效期/业务范围/关键人员/不良记录说明）。"""
    row = await get_org_credential(session, credential_id)
    wanted = check_items or list(ORG_VERIFY_CHECK_ITEMS)
    checked: list[dict[str, Any]] = []
    today = datetime.now(timezone.utc).date()

    for item in wanted:
        if item == "qualification_valid":
            status = cert_status_effective(row.expiry_date, today=today)
            passed = status in (CertStatus.VALID.value, CertStatus.EXPIRING.value)
            checked.append({
                "item": item,
                "passed": passed,
                "evidence": f"expiry_date={row.expiry_date} cert_status={status}",
            })
        elif item == "scope_covered":
            scope = [str(item_) for item_ in (row.business_scope or [])]
            checked.append({
                "item": item,
                "passed": bool(scope),
                "evidence": f"business_scope={scope or '未登记业务范围，请人工确认本次服务是否超范围'}",
            })
        elif item == "personnel_qualified":
            findings = await _key_personnel_findings(session, credential_id)
            failed = [finding for finding in findings if not finding["valid"]]
            checked.append({
                "item": item,
                "passed": not failed,
                "evidence": "; ".join(finding["evidence"] for finding in findings[:5])
                or "未登记任何人员资质，请补充关键人员信息",
            })
        elif item == "no_record_suspension":
            checked.append({
                "item": item,
                "passed": True,
                "evidence": "P1 未接入外部不良记录数据源，按人工确认通过（source=manual）",
            })

    passed = all(item["passed"] for item in checked)
    fail_reason = next(
        (f"{item['item']}：{item['evidence']}" for item in checked if not item["passed"]), None
    )
    status_now = cert_status_effective(row.expiry_date, today=today)
    if not passed:
        row.verify_status = VerifyStatus.FAILED.value
    elif status_now == CertStatus.EXPIRED.value:
        row.verify_status = VerifyStatus.EXPIRED.value
    else:
        row.verify_status = VerifyStatus.VERIFIED.value
    row.verified_at = datetime.now(timezone.utc)
    row.verify_result = {
        "passed": passed,
        "checked_items": checked,
        "fail_reason": fail_reason,
        "source": source,
    }
    await session.flush()
    logger.info(
        "org_credential_verified | credential_id=%s | passed=%s | items=%s", credential_id, passed, wanted
    )
    return {
        "credential_id": row.credential_id,
        "verify_status": row.verify_status,
        "passed": passed,
        "verify_result": row.verify_result,
        "verified_at": row.verified_at,
        "trace_id": get_trace_id() or new_trace_id(),
    }


async def _key_personnel_findings(session: AsyncSession, credential_id: str) -> list[dict[str, Any]]:
    """关键人员（授权签字人/技术负责人/质量负责人）资质有效性核查。"""
    today = datetime.now(timezone.utc).date()
    rows = (
        await session.execute(
            # MT-B2 S-01：关键人员核查只看本租户人员（org 已归属校验，此处为纵深防御）
            apply_tenant_filter(
                select(PersonnelCredential).where(
                    PersonnelCredential.org_credential_id == credential_id
                ),
                PersonnelCredential,
            )
        )
    ).scalars().all()
    findings: list[dict[str, Any]] = []
    key_types = {
        PersonType.AUTHORIZED_SIGNER.value,
        PersonType.TECH_LEADER.value,
        PersonType.QUALITY_MANAGER.value,
    }
    for row in rows:
        if row.person_type not in key_types:
            continue
        valid = row.expiry_date is None or row.expiry_date >= today
        findings.append({
            "person_id": row.person_id,
            "person_type": row.person_type,
            "valid": valid,
            "evidence": (
                f"{'过期' if not valid else '有效'} person_id={row.person_id} "
                f"person_type={row.person_type} expiry_date={row.expiry_date}"
            ),
        })
    return findings


# ---------------------------------------------------------------- 人员资质（T7~T12）
@log_calls
async def create_personnel(
    session: AsyncSession, *, payload: dict[str, Any], created_by: Optional[str] = None
) -> PersonnelCredential:
    """T7 新增人员资质（``cert_no`` 唯一冲突返回 40901；身份证号仅存脱敏值）。"""
    if payload.get("person_type") not in PersonType.values():
        raise BadRequestError(f"person_type 取值非法：{payload.get('person_type')}")
    cert_no = payload.get("cert_no")
    if cert_no:
        # MT-B2 裁定：证书编号全局唯一（DB 层 UNIQUE 全局约束），预检查重保持全局口径，
        # 以在 flush 前拦截跨租户撞号（否则 IntegrityError → 50002）。
        exists = (
            await session.execute(
                select(PersonnelCredential).where(PersonnelCredential.cert_no == cert_no).limit(1)
            )
        ).scalar_one_or_none()
        if exists is not None:
            # R-03：data 不回显他行 person_id（存在性信息泄露面，跨租户撞号场景尤甚）
            raise ConflictError(
                f"证书编号已登记：{cert_no}",
                data={"cert_no": cert_no},
            )
    issue_date = _parse_date(payload.get("issue_date"))
    expiry_date = _parse_date(payload.get("expiry_date"))
    _check_date_order(issue_date, expiry_date)
    row = PersonnelCredential(
        person_id=new_uuid(),
        org_credential_id=payload.get("org_credential_id"),
        person_name=str(payload["person_name"]).strip(),
        id_card_masked=mask_id_card(payload.get("id_card_no")),
        person_type=payload["person_type"],
        cert_name=payload.get("cert_name"),
        cert_no=cert_no,
        cert_level=payload.get("cert_level"),
        specialty=payload.get("specialty"),
        issue_date=issue_date,
        expiry_date=expiry_date,
        cert_status=cert_status_effective(expiry_date),
        verify_status=VerifyStatus.PENDING.value,
        verify_result={},
        cert_file_path=payload.get("cert_file_path"),
        remark=payload.get("remark"),
        created_by=created_by,
        # MT-B2 S-01：写路径落租户归属（auth-off / 系统任务返回空 dict 行为不变）
        **tenant_values(PersonnelCredential),
    )
    if payload.get("org_credential_id"):
        await get_org_credential(session, payload["org_credential_id"])
    session.add(row)
    await session.flush()
    logger.info(
        "personnel_credential_created | person_id=%s | person_type=%s", row.person_id, row.person_type
    )
    return row


@log_calls
async def get_personnel(session: AsyncSession, person_id: str) -> PersonnelCredential:
    """T9 人员资质，不存在抛 40401。

    MT-B2 S-01：严格租户过滤，跨租户/不存在统一「人员资质不存在」404。
    """
    row = (
        await session.execute(
            apply_tenant_filter(
                select(PersonnelCredential).where(PersonnelCredential.person_id == person_id),
                PersonnelCredential,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"人员资质不存在：{person_id}", code=ErrorCode.NOT_FOUND)
    return row


@log_calls
async def list_personnel(
    session: AsyncSession,
    *,
    org_credential_id: Optional[str] = None,
    person_type: Optional[str] = None,
    person_name: Optional[str] = None,
    cert_status: Optional[str] = None,
    verify_status: Optional[str] = None,
    expiring_within_days: Optional[int] = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[PersonnelCredential], int]:
    """T8 人员资质分页列表（含到期预警过滤）。

    MT-B2 S-01：严格租户过滤（无平台共享行，跨租户人员不出现在列表）。
    """
    stmt = apply_tenant_filter(
        select(PersonnelCredential).order_by(PersonnelCredential.created_at.desc()),
        PersonnelCredential,
    )
    if org_credential_id:
        stmt = stmt.where(PersonnelCredential.org_credential_id == org_credential_id)
    if person_type:
        stmt = stmt.where(PersonnelCredential.person_type == person_type)
    if person_name:
        stmt = stmt.where(PersonnelCredential.person_name.contains(person_name, autoescape=True))
    if cert_status:
        stmt = stmt.where(PersonnelCredential.cert_status == cert_status)
    if verify_status:
        stmt = stmt.where(PersonnelCredential.verify_status == verify_status)
    if expiring_within_days is not None:
        limit = _today_plus(int(expiring_within_days))
        stmt = stmt.where(PersonnelCredential.expiry_date.is_not(None)).where(
            PersonnelCredential.expiry_date <= limit
        )
    return await paginate(session, stmt, page, page_size)


@log_calls
async def update_personnel(session: AsyncSession, person_id: str, *, payload: dict[str, Any]) -> PersonnelCredential:
    """T10 更新人员资质（身份证号更新时仍只存脱敏值）。"""
    row = await get_personnel(session, person_id)
    if payload.get("id_card_no"):
        row.id_card_masked = mask_id_card(payload["id_card_no"])
    if payload.get("cert_no") and payload["cert_no"] != row.cert_no:
        # G5：更新证书编号时预检查重，撞 UNIQUE 返回 40901 而非 50002（与 T7 同口径）；
        # MT-B2 裁定：cert_no 全局唯一（DB 全局 UNIQUE），预检查重保持全局口径（见 T7 注释）
        duplicate = (
            await session.execute(
                select(PersonnelCredential.person_id).where(
                    PersonnelCredential.cert_no == payload["cert_no"],
                    PersonnelCredential.person_id != person_id,
                ).limit(1)
            )
        ).scalar_one_or_none()
        if duplicate is not None:
            # R-03：data 不回显他行 person_id（存在性信息泄露面，跨租户撞号场景尤甚）
            raise ConflictError(
                f"证书编号已登记：{payload['cert_no']}",
                data={"cert_no": payload["cert_no"]},
            )
    for field in ("person_name", "person_type", "cert_name", "cert_no", "cert_level",
                  "specialty", "cert_file_path", "remark", "org_credential_id"):
        if payload.get(field) is not None:
            setattr(row, field, payload[field])
    if payload.get("issue_date"):
        row.issue_date = _parse_date(payload["issue_date"])
    if payload.get("expiry_date"):
        row.expiry_date = _parse_date(payload["expiry_date"])
    _check_date_order(row.issue_date, row.expiry_date)
    _sync_cert_status(None, row)
    await session.flush()
    logger.info("personnel_credential_updated | person_id=%s", person_id)
    return row


@log_calls
async def delete_personnel(session: AsyncSession, person_id: str) -> dict[str, Any]:
    """T11 删除人员资质。"""
    row = await get_personnel(session, person_id)
    await session.delete(row)
    await session.flush()
    return {"person_id": person_id, "deleted": True}


@log_calls
async def verify_personnel(
    session: AsyncSession,
    *,
    person_id: str,
    check_items: Optional[list[str]] = None,
    source: str = "manual",
) -> dict[str, Any]:
    """T12 人员资质核验（证书有效期/编号可查/专业方向匹配，规则式）。"""
    row = await get_personnel(session, person_id)
    wanted = check_items or list(PERSON_VERIFY_CHECK_ITEMS)
    today = datetime.now(timezone.utc).date()
    checked: list[dict[str, Any]] = []
    for item in wanted:
        if item == "cert_valid":
            status = cert_status_effective(row.expiry_date, today=today)
            checked.append({
                "item": item,
                "passed": status in (CertStatus.VALID.value, CertStatus.EXPIRING.value),
                "evidence": f"expiry_date={row.expiry_date} cert_status={status}",
            })
        elif item == "cert_authentic":
            checked.append({
                "item": item,
                "passed": bool(row.cert_no),
                "evidence": f"cert_no={'已登记，可人工/发证机关核验' if row.cert_no else '未登记证书编号'}",
            })
        elif item == "scope_match":
            checked.append({
                "item": item,
                "passed": bool(row.specialty),
                "evidence": f"specialty={row.specialty or '未登记专业方向，请人工确认'}",
            })
    passed = all(item["passed"] for item in checked)
    status_now = cert_status_effective(row.expiry_date, today=today)
    row.cert_status = status_now
    if not passed:
        row.verify_status = VerifyStatus.FAILED.value
    elif status_now == CertStatus.EXPIRED.value:
        row.verify_status = VerifyStatus.EXPIRED.value
    else:
        row.verify_status = VerifyStatus.VERIFIED.value
    row.verified_at = datetime.now(timezone.utc)
    row.verify_result = {
        "passed": passed,
        "checked_items": checked,
        "fail_reason": next((f"{item['item']}：{item['evidence']}" for item in checked if not item["passed"]), None),
        "source": source,
    }
    await session.flush()
    logger.info("personnel_credential_verified | person_id=%s | passed=%s", person_id, passed)
    return {
        "person_id": row.person_id,
        "verify_status": row.verify_status,
        "passed": passed,
        "verify_result": row.verify_result,
        "verified_at": row.verified_at,
        "trace_id": get_trace_id() or new_trace_id(),
    }


# ---------------------------------------------------------------- 工具
def _sync_cert_status(org: Optional[OrgCredential], person: Optional[PersonnelCredential]) -> None:
    """把即时证书状态回写（更新有效期后调用）。"""
    today = datetime.now(timezone.utc).date()
    if org is not None:
        org.verify_result = dict(org.verify_result or {})
    if person is not None:
        person.cert_status = cert_status_effective(person.expiry_date, today=today)


def _check_date_order(issue: Optional[date], expiry: Optional[date]) -> None:
    """发证日期不得晚于到期日期。"""
    if issue and expiry and issue > expiry:
        raise BadRequestError(
            f"发证日期 {issue} 晚于到期日期 {expiry}", data={"issue_date": str(issue), "expiry_date": str(expiry)}
        )


def _today_plus(days: int) -> date:
    """当前日期 + N 天（到期预警过滤用）。"""
    return datetime.now(timezone.utc).date() + timedelta(days=days)


def _parse_date(value: Any) -> Optional[date]:
    if not value:
        return None
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None
