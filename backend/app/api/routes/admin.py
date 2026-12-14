# -*- coding: utf-8 -*-
"""平台租户管理端点（MT-B1，MT-01/02/07，仅超级管理员）。

全部路由挂 ``require_platform_admin``（租户用户 403）；auth-off 直通放行 + WARNING
（对齐 soft_admin_guard 先例，生产红线 AUTH_ENABLED=true）。

审计（MT-07）：每次跨租户操作写 ``audit_logs``（operation=admin_cross_tenant，
``details`` JSONB 记 ``target_tenant``/``action``，``tenant_id`` 列落目标租户，
平台自身操作为 NULL）。

MT-05 收口新增：POST/PATCH /{tenant_id}/users*（平台视角租户用户管理，与租户
管理员视角 /api/tenant/users* 共用 ``app/services/tenant_user_service`` 校验链
与审计写点；审计 action 前缀 ``tenant_user_*`` 区分跨租户来源）。
"""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select

from app.api.deps import DbSession, PageParams
from app.constants import ErrorCode, LogResult, TriggerType
from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.tenant import Principal, require_platform_admin
from app.models import AuditLog, Tenant, TenantMenuPackage, User
from app.schemas.common import UnifiedResponse
from app.schemas.tenant import (
    MenuPackageUpdate,
    TenantCreate,
    TenantUpdate,
    TenantUserCreate,
    TenantUserUpdate,
)
from app.services import tenant_user_service
from app.utils.logging import get_logger
from app.utils.pagination import build_page_data, paginate
from app.utils.trace import get_trace_id, new_trace_id

logger = get_logger(__name__)

router = APIRouter(
    prefix="/api/admin/tenants",
    tags=["admin-tenants"],
    dependencies=[Depends(require_platform_admin)],
)


def _summary(row: Tenant, *, user_count: Optional[int] = None) -> dict:
    data = {
        "tenant_id": row.tenant_id,
        "tenant_name": row.tenant_name,
        "tenant_code": row.tenant_code,
        "contact": row.contact,
        "status": row.status,
        "quota": row.quota or {},
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }
    if user_count is not None:
        data["user_count"] = int(user_count)
    return data


async def _record_admin_log(
    session: DbSession,
    *,
    action: str,
    target_tenant: str,
    operator: str,
    note: Optional[str] = None,
) -> None:
    """MT-07 跨租户操作审计留痕（operation=admin_cross_tenant）。"""
    session.add(
        AuditLog(
            audit_id=uuid.uuid4().hex,
            tenant_id=target_tenant,
            result_id=None,
            form_id=None,
            bill_no=None,
            operation="admin_cross_tenant",
            trigger_type=TriggerType.API.value,
            operator_id=operator,
            retry_count=0,
            result=LogResult.SUCCESS.value,
            error_message=note[:1000] if note else None,
            details={"target_tenant": target_tenant, "action": action},
            trace_id=get_trace_id() or new_trace_id(),
        )
    )
    await session.flush()


async def _get_tenant(session: DbSession, tenant_id: str) -> Tenant:
    row = (
        await session.execute(select(Tenant).where(Tenant.tenant_id == tenant_id))
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"租户不存在：{tenant_id}")
    return row


@router.post("", response_model=UnifiedResponse, summary="MT-01 创建租户（平台端点）")
async def create_tenant(
    payload: TenantCreate,
    session: DbSession,
    admin: Principal = Depends(require_platform_admin),
) -> dict:
    """创建租户：tenant_code 全局唯一（冲突 40903）；默认状态 active。"""
    exists = (
        await session.execute(select(Tenant.tenant_id).where(Tenant.tenant_code == payload.tenant_code).limit(1))
    ).scalar_one_or_none()
    if exists is not None:
        logger.warning("tenant_create_conflict | code=%s", payload.tenant_code)
        # 40903（任务书裁定的租户编码唯一性冲突码；40901 保留给既有状态冲突语义）
        raise ConflictError(
            f"租户编码已存在：{payload.tenant_code}",
            code=ErrorCode.CREDENTIAL_VERIFY_FAILED,
        )
    row = Tenant(
        tenant_id=uuid.uuid4().hex,  # 列宽 VARCHAR(32)，uuid4().hex=32 字符（PG 长度校验，勿用带连字符 uuid）
        tenant_name=payload.tenant_name,
        tenant_code=payload.tenant_code,
        contact=payload.contact,
        status="active",
        quota=payload.quota or {},
    )
    session.add(row)
    await session.flush()
    await _record_admin_log(
        session, action="tenant_create", target_tenant=row.tenant_id, operator=admin.sub,
        note=f"创建租户 {row.tenant_code}",
    )
    await session.commit()
    await session.refresh(row)
    logger.info("tenant_created | tenant=%s | code=%s | by=%s", row.tenant_id, row.tenant_code, admin.sub)
    return {"code": 0, "message": "success", "data": _summary(row, user_count=0)}


@router.get("", response_model=UnifiedResponse, summary="MT-01 租户分页列表（平台端点）")
async def list_tenants(
    session: DbSession,
    page: PageParams,
    status: Optional[str] = Query(default=None, description="按状态过滤"),
    keyword: Optional[str] = Query(default=None, description="名称/编码模糊匹配"),
) -> dict:
    """租户分页列表（含每租户用户计数）。"""
    stmt = select(Tenant).order_by(Tenant.created_at.desc())
    count_stmt = select(func.count()).select_from(Tenant)
    if status:
        stmt = stmt.where(Tenant.status == status)
        count_stmt = count_stmt.where(Tenant.status == status)
    if keyword:
        escaped = keyword.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")  # B6：手动转义
        like = f"%{escaped}%"
        stmt = stmt.where((Tenant.tenant_name.ilike(like, escape="\\")) | (Tenant.tenant_code.ilike(like, escape="\\")))
        count_stmt = count_stmt.where((Tenant.tenant_name.ilike(like, escape="\\")) | (Tenant.tenant_code.ilike(like, escape="\\")))
    rows, total = await paginate(session, stmt, page[0], page[1])
    user_counts = {
        tenant_id: int(count)
        for tenant_id, count in (
            await session.execute(select(User.tenant_id, func.count()).group_by(User.tenant_id))
        ).all()
    }
    data = build_page_data(
        [_summary(r, user_count=user_counts.get(r.tenant_id, 0)) for r in rows], page[0], page[1], total,
    )
    return {"code": 0, "message": "success", "data": data}


@router.get("/{tenant_id}", response_model=UnifiedResponse, summary="MT-01 租户详情（平台端点）")
async def get_tenant(tenant_id: str, session: DbSession) -> dict:
    """租户详情（含用户计数与功能包清单）。"""
    row = await _get_tenant(session, tenant_id)
    user_count = int(
        (await session.execute(select(func.count()).select_from(User).where(User.tenant_id == tenant_id))).scalar_one()
    )
    menus = (
        await session.execute(
            select(TenantMenuPackage.menu_key).where(
                TenantMenuPackage.tenant_id == tenant_id, TenantMenuPackage.enabled.is_(True),
            )
        )
    ).scalars().all()
    return {
        "code": 0,
        "message": "success",
        "data": {**_summary(row, user_count=user_count), "menu_keys": sorted(menus)},
    }


@router.put("/{tenant_id}", response_model=UnifiedResponse, summary="MT-01 更新租户/停用启用（平台端点）")
async def update_tenant(
    tenant_id: str,
    payload: TenantUpdate,
    session: DbSession,
    admin: Principal = Depends(require_platform_admin),
) -> dict:
    """更新租户基础信息；``status=disabled`` 停用语义：其全部用户禁止登录，数据保留不删除。"""
    row = await _get_tenant(session, tenant_id)
    changes = payload.model_dump(exclude_none=True)
    if "status" in changes and row.tenant_id == "default" and changes["status"] == "disabled":
        raise BadRequestError("默认租户（default）不允许停用（单租户退化形态的兜底租户）")
    action = "tenant_update"
    for field in ("tenant_name", "contact", "quota"):
        if field in changes:
            setattr(row, field, changes[field])
    if "status" in changes and changes["status"] != row.status:
        row.status = changes["status"]
        action = "tenant_disable" if row.status == "disabled" else "tenant_enable"
        logger.info("tenant_status_changed | tenant=%s | to=%s", row.tenant_id, row.status)
    await session.flush()
    await _record_admin_log(
        session, action=action, target_tenant=row.tenant_id, operator=admin.sub,
        note=f"更新租户（{action}）",
    )
    await session.commit()
    await session.refresh(row)
    return {"code": 0, "message": "success", "data": _summary(row)}


@router.put("/{tenant_id}/menu-package", response_model=UnifiedResponse, summary="MT-02 分配菜单功能包（整包替换）")
async def update_menu_package(
    tenant_id: str,
    payload: MenuPackageUpdate,
    session: DbSession,
    admin: Principal = Depends(require_platform_admin),
) -> dict:
    """以请求清单为准**整包替换**该租户 enabled 功能包（对租户下次请求生效）。

    未知 menu_key 返回 40001（平台保留 key /admin/tenants 不参与分配）。
    """
    from app.api.routes.me import KNOWN_MENU_KEYS

    row = await _get_tenant(session, tenant_id)
    unknown = [key for key in payload.menu_keys if key not in KNOWN_MENU_KEYS]
    if unknown:
        raise BadRequestError(
            f"未知菜单 key：{', '.join(sorted(unknown))}",
            data={"known": sorted(KNOWN_MENU_KEYS), "unknown": sorted(unknown)},
        )
    existing = (
        await session.execute(select(TenantMenuPackage).where(TenantMenuPackage.tenant_id == tenant_id))
    ).scalars().all()
    by_key = {item.menu_key: item for item in existing}
    for key in payload.menu_keys:
        item = by_key.get(key)
        if item is None:
            session.add(TenantMenuPackage(
                package_id=uuid.uuid4().hex, tenant_id=tenant_id, menu_key=key, enabled=True, config={},
            ))
        elif not item.enabled:
            item.enabled = True
    for key, item in by_key.items():
        if key not in payload.menu_keys and item.enabled:
            item.enabled = False  # 保留配置行便于重新启用（迁移 SQL enabled 列注释口径）
    await session.flush()
    await _record_admin_log(
        session, action="menu_package_replace", target_tenant=tenant_id, operator=admin.sub,
        note=f"功能包整包替换：{sorted(payload.menu_keys)}",
    )
    await session.commit()
    logger.info(
        "tenant_menu_package_replaced | tenant=%s | menus=%d | by=%s", tenant_id, len(payload.menu_keys), admin.sub,
    )
    return {"code": 0, "message": "success", "data": {"tenant_id": tenant_id, "menu_keys": sorted(payload.menu_keys)}}


@router.get("/{tenant_id}/users", response_model=UnifiedResponse, summary="MT-05 租户用户清单（平台端点）")
async def list_tenant_users(
    tenant_id: str,
    session: DbSession,
    page: PageParams,
    status: Optional[str] = Query(default=None, description="按用户状态过滤"),
) -> dict:
    """租户内用户分页清单（MT-05 租户内用户与角色管理的平台侧视图）。"""
    await _get_tenant(session, tenant_id)
    stmt = select(User).where(User.tenant_id == tenant_id).order_by(User.created_at.desc())
    count_stmt = select(func.count()).select_from(User).where(User.tenant_id == tenant_id)
    if status:
        stmt = stmt.where(User.status == status)
        count_stmt = count_stmt.where(User.status == status)
    rows, total = await paginate(session, stmt, page[0], page[1])
    items = [tenant_user_service.user_summary(row) for row in rows]
    return {"code": 0, "message": "success", "data": build_page_data(items, page[0], page[1], total)}


@router.post(
    "/{tenant_id}/users",
    response_model=UnifiedResponse,
    summary="MT-05 创建租户用户（平台端点；role 限非 platform_admin）",
)
async def create_tenant_user(
    tenant_id: str,
    payload: TenantUserCreate,
    session: DbSession,
    admin: Principal = Depends(require_platform_admin),
) -> dict:
    """平台视角在指定租户内创建用户（目标租户 = 路径参数，写路径显式落列）。

    校验链（详见 ``tenant_user_service.create_tenant_user``）：租户存在（404）→
    role 12 枚举内且禁 platform_admin（42201）→ 密码最短 8 位（42201）→
    username 租户内唯一（40901，他租户同名不冲突）。
    成功写 audit_logs(operation=admin_cross_tenant, action=tenant_user_create)。
    """
    row = await tenant_user_service.create_tenant_user(
        session,
        tenant_id=tenant_id,
        username=payload.username,
        password=payload.password,
        role=payload.role,
        operator_id=admin.sub,
        display_name=payload.display_name,
        audit_action="tenant_user_create",
    )
    await session.commit()
    await session.refresh(row)
    return {"code": 0, "message": "success", "data": tenant_user_service.user_summary(row)}


@router.patch(
    "/{tenant_id}/users/{user_id}",
    response_model=UnifiedResponse,
    summary="MT-05 更新租户用户（平台端点：display_name/role/status/reset-password）",
)
async def update_tenant_user(
    tenant_id: str,
    user_id: str,
    payload: TenantUserUpdate,
    session: DbSession,
    admin: Principal = Depends(require_platform_admin),
) -> dict:
    """平台视角更新指定租户内用户（全部字段可选，至少一项）。

    - 「租户 + user_id」联合定位：租户不存在 / 用户不存在 / 跨租户统一 404；
    - role 禁 platform_admin（42201）、status 限 active/disabled（42201）、
      new_password 最短 8 位（42201）；status=disabled 由逐请求复查即时生效；
    - 成功写 audit_logs(operation=admin_cross_tenant, action=tenant_user_update)。
    """
    await _get_tenant(session, tenant_id)
    if not payload.model_dump(exclude_none=True):
        raise BadRequestError("至少提供一个更新字段（display_name/role/status/new_password）")
    row = await tenant_user_service.update_tenant_user(
        session,
        tenant_id=tenant_id,
        user_id=user_id,
        operator_id=admin.sub,
        display_name=payload.display_name,
        role=payload.role,
        status=payload.status,
        new_password=payload.new_password,
        audit_action="tenant_user_update",
    )
    await session.commit()
    await session.refresh(row)
    return {"code": 0, "message": "success", "data": tenant_user_service.user_summary(row)}
