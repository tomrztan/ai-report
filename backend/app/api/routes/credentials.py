# -*- coding: utf-8 -*-
"""机构资质 / 人员资质 / 服务记录接口（T1~T17，SP-01/02/03）。

管理端点（登记/更新/删除/核验）为权限软校验：JWT 带 ``role`` claim 时要求 admin，缺失放行。

MT-B2 require_menu 挂载清单：本路由组挂 require_menu("/agencies")。
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query

from app.api.deps import AdminGuard, CurrentUser, DbSession, PageParams
from app.core.tenant import require_menu
from app.config import get_settings
from app.schemas.p1 import (
    OrgCredentialCreateRequest,
    OrgCredentialUpdateRequest,
    OrgVerifyRequest,
    PersonnelCredentialCreateRequest,
    PersonnelCredentialUpdateRequest,
    PersonnelVerifyRequest,
    ServiceRecordCreateRequest,
    ServiceRecordUpdateRequest,
)
from app.services import credential_service, service_record_service
from app.utils.logging import get_logger
from app.utils.pagination import build_page_data

logger = get_logger(__name__)

router = APIRouter(
    prefix="/api/org-credentials", tags=["credentials"],
    dependencies=[Depends(require_menu("/agencies"))],  # MT-B2 功能包门控
)


# ---------------------------------------------------------------- T1~T6 机构资质
@router.post("", summary="T1 登记机构资质")
async def create_org_credential(
    payload: OrgCredentialCreateRequest, session: DbSession, user: AdminGuard
) -> dict:
    """登记资质认可证书（verify_status=pending，待核验）。"""
    row = await credential_service.create_org_credential(
        session, payload=payload.model_dump(exclude_none=True), created_by=user
    )
    await session.commit()
    await session.refresh(row)
    data = credential_service.org_to_summary(row)
    data.update({"created_at": row.created_at})
    return {"code": 0, "message": "success", "data": data}


@router.get("", summary="T2 机构资质分页列表")
async def list_org_credentials(
    session: DbSession,
    page: PageParams,
    org_name: Optional[str] = Query(default=None, description="机构名称（模糊）"),
    org_code: Optional[str] = Query(default=None),
    qualification_level: Optional[str] = Query(default=None),
    verify_status: Optional[str] = Query(default=None),
    expiring_within_days: Optional[int] = Query(default=None, ge=0, description="到期预警天数"),
) -> dict:
    """机构资质分页（``cert_status_effective`` 服务端即时计算）。"""
    rows, total = await credential_service.list_org_credentials(
        session, org_name=org_name, org_code=org_code, qualification_level=qualification_level,
        verify_status=verify_status, expiring_within_days=expiring_within_days,
        page=page[0], page_size=page[1],
    )
    items = [credential_service.org_to_summary(row) for row in rows]
    return {"code": 0, "message": "success", "data": build_page_data(items, page[0], page[1], total)}


@router.post("/verify", summary="T6 机构资质核验")
async def verify_org_credential(payload: OrgVerifyRequest, session: DbSession, user: AdminGuard) -> dict:
    """规则核验 + 人工确认（有效期/业务范围/关键人员/不良记录说明）；不依赖外部数据源。"""
    result = await credential_service.verify_org_credential(
        session, credential_id=payload.credential_id, check_items=payload.check_items, source=payload.source
    )
    await session.commit()
    return {"code": 0, "message": "success", "data": result}


# 注意（B4）：GET/PUT/DELETE /{credential_id} 通配路由必须位于本文件**末尾**注册，
# 否则会抢先捕获 GET /personnel（T8）与 GET /service-records（T14）等静态前缀路由
# （做法参照 feedback.py 与 standards.py 中 N1~N4 先于 /{standard_id} 的约定）。


# ---------------------------------------------------------------- T7~T12 人员资质
@router.post("/personnel", summary="T7 新增人员资质（身份证号仅存脱敏值）")
async def create_personnel(
    payload: PersonnelCredentialCreateRequest, session: DbSession, user: AdminGuard
) -> dict:
    """新增人员资质：``id_card_no`` 明文仅用于请求，服务端脱敏后存 ``id_card_masked``。"""
    row = await credential_service.create_personnel(
        session, payload=payload.model_dump(exclude_none=True), created_by=user
    )
    await session.commit()
    return {
        "code": 0,
        "message": "success",
        "data": {
            "person_id": row.person_id,
            "person_name": row.person_name,
            "person_type": row.person_type,
            "cert_status": row.cert_status,
            "verify_status": row.verify_status,
        },
    }


@router.get("/personnel", summary="T8 人员资质分页列表")
async def list_personnel(
    session: DbSession,
    page: PageParams,
    org_credential_id: Optional[str] = Query(default=None),
    person_type: Optional[str] = Query(default=None),
    person_name: Optional[str] = Query(default=None, description="姓名（模糊）"),
    cert_status: Optional[str] = Query(default=None),
    verify_status: Optional[str] = Query(default=None),
    expiring_within_days: Optional[int] = Query(default=None, ge=0),
) -> dict:
    """人员资质分页（身份证号只回脱敏值）。"""
    rows, total = await credential_service.list_personnel(
        session, org_credential_id=org_credential_id, person_type=person_type,
        person_name=person_name, cert_status=cert_status, verify_status=verify_status,
        expiring_within_days=expiring_within_days, page=page[0], page_size=page[1],
    )
    items = [credential_service.person_to_summary(row) for row in rows]
    return {"code": 0, "message": "success", "data": build_page_data(items, page[0], page[1], total)}


@router.get("/personnel/{person_id}", summary="T9 人员资质详情")
async def get_personnel(person_id: str, session: DbSession) -> dict:
    """人员资质详情（响应中永远只有脱敏身份证号）。"""
    row = await credential_service.get_personnel(session, person_id)
    return {"code": 0, "message": "success", "data": credential_service.person_to_detail(row)}


@router.put("/personnel/{person_id}", summary="T10 更新人员资质")
async def update_personnel(
    person_id: str, payload: PersonnelCredentialUpdateRequest, session: DbSession, user: AdminGuard
) -> dict:
    """更新人员资质（身份证号更新时仍只存脱敏值）。"""
    row = await credential_service.update_personnel(
        session, person_id, payload=payload.model_dump(exclude_none=True)
    )
    await session.commit()
    await session.refresh(row)
    return {"code": 0, "message": "success", "data": credential_service.person_to_detail(row)}


@router.post("/personnel/{person_id}/verify", summary="T12 人员资质核验")
async def verify_personnel(
    person_id: str, payload: PersonnelVerifyRequest, session: DbSession, user: AdminGuard
) -> dict:
    """人员资质核验（证书有效期/编号可查/专业方向匹配，规则式 + 人工确认）。"""
    result = await credential_service.verify_personnel(
        session, person_id=person_id, check_items=payload.check_items, source=payload.source
    )
    await session.commit()
    return {"code": 0, "message": "success", "data": result}


@router.delete("/personnel/{person_id}", summary="T11 删除人员资质")
async def delete_personnel(person_id: str, session: DbSession, user: AdminGuard) -> dict:
    """删除人员资质记录。"""
    result = await credential_service.delete_personnel(session, person_id)
    await session.commit()
    return {"code": 0, "message": "success", "data": result}


# ---------------------------------------------------------------- T13~T17 服务记录
@router.post("/service-records", summary="T13 登记技术服务记录（归档时限 20 个工作日）")
async def create_service_record(
    payload: ServiceRecordCreateRequest, session: DbSession, user: CurrentUser
) -> dict:
    """登记服务记录：``archive_deadline`` 由服务端按 ``report_issued_at + 20 个工作日`` 计算。"""
    record = await service_record_service.create_record(
        session, payload=payload.model_dump(exclude_none=True), created_by=user
    )
    await session.commit()
    return {
        "code": 0,
        "message": "success",
        "data": {
            "record_id": record.record_id,
            "service_no": record.service_no,
            "archive_status": record.archive_status,
            "archive_deadline": record.archive_deadline,
            "workdays_limit": int(get_settings().archive_workday_limit),
        },
    }


@router.get("/service-records", summary="T14 服务记录分页列表（含归档时限过滤）")
async def list_service_records(
    session: DbSession,
    page: PageParams,
    task_id: Optional[str] = Query(default=None),
    client_name: Optional[str] = Query(default=None, description="用人单位（模糊）"),
    service_type: Optional[str] = Query(default=None),
    archive_status: Optional[str] = Query(default=None),
    deadline_within_days: Optional[int] = Query(default=None, ge=0, description="归档时限预警天数"),
    overdue_only: bool = Query(default=False),
    start_date: Optional[str] = Query(default=None, description="YYYY-MM-DD"),
    end_date: Optional[str] = Query(default=None, description="YYYY-MM-DD"),
) -> dict:
    """服务记录分页（``days_remaining`` 即时计算，负值表示已超期）。"""
    rows, total = await service_record_service.list_records(
        session, task_id=task_id, client_name=client_name, service_type=service_type,
        archive_status=archive_status, deadline_within_days=deadline_within_days,
        overdue_only=overdue_only, start_date=start_date, end_date=end_date,
        page=page[0], page_size=page[1],
    )
    items = [service_record_service.record_to_item(row) for row in rows]
    return {"code": 0, "message": "success", "data": build_page_data(items, page[0], page[1], total)}


@router.get("/service-records/{record_id}", summary="T15 服务记录详情")
async def get_service_record(record_id: str, session: DbSession) -> dict:
    """服务记录详情（含归档位置、资料份数）。"""
    row = await service_record_service.get_record(session, record_id)
    return {"code": 0, "message": "success", "data": service_record_service.record_to_item(row, detail=True)}


@router.put("/service-records/{record_id}", summary="T16 更新服务记录（含归档登记，资质阻断 40903）")
async def update_service_record(
    record_id: str, payload: ServiceRecordUpdateRequest, session: DbSession, user: AdminGuard
) -> dict:
    """更新服务记录；``archive_status`` 仅允许 pending_archiving→archived（非法流转 40901）。"""
    row = await service_record_service.update_record(
        session, record_id, payload=payload.model_dump(exclude_none=True), operator=user
    )
    await session.commit()
    await session.refresh(row)
    return {"code": 0, "message": "success", "data": service_record_service.record_to_item(row, detail=True)}


@router.delete("/service-records/{record_id}", summary="T17 删除服务记录")
async def delete_service_record(record_id: str, session: DbSession, user: AdminGuard) -> dict:
    """删除服务记录。"""
    result = await service_record_service.delete_record(session, record_id)
    await session.commit()
    return {"code": 0, "message": "success", "data": result}


# ---------------------------------------------------------------- T3~T5 机构资质（参数路由，须最后注册）
@router.get("/{credential_id}", summary="T3 机构资质详情")
async def get_org_credential(credential_id: str, session: DbSession) -> dict:
    """机构资质详情（含核验结论与人员数量）。"""
    row = await credential_service.get_org_credential(session, credential_id)
    personnel = await credential_service.list_personnel(
        session, org_credential_id=credential_id, page=1, page_size=1
    )
    return {
        "code": 0,
        "message": "success",
        "data": credential_service.org_to_detail(row, personnel_count=personnel[1]),
    }


@router.put("/{credential_id}", summary="T4 更新机构资质")
async def update_org_credential(
    credential_id: str, payload: OrgCredentialUpdateRequest, session: DbSession, user: AdminGuard
) -> dict:
    """更新机构资质（T1 字段任意子集）。"""
    row = await credential_service.update_org_credential(
        session, credential_id, payload=payload.model_dump(exclude_none=True)
    )
    await session.commit()
    await session.refresh(row)
    return {"code": 0, "message": "success", "data": credential_service.org_to_detail(row)}


@router.delete("/{credential_id}", summary="T5 删除机构资质（级联删人员资质，服务记录保留）")
async def delete_org_credential(credential_id: str, session: DbSession, user: AdminGuard) -> dict:
    """删除机构资质（人员资质级联删除；服务记录置空保留法规留痕）。"""
    result = await credential_service.delete_org_credential(session, credential_id)
    await session.commit()
    return {"code": 0, "message": "success", "data": result}
