# -*- coding: utf-8 -*-
"""租户用户管理端点——租户管理员视角（MT-05 收口，/api/tenant/users）。

与平台视角（/api/admin/tenants/{tenant_id}/users*）共用
``app/services/tenant_user_service`` 的校验链与审计写点，差异仅两点：

1. **目标租户来源**：本租户身份 = ``principal.tenant_id``（JWT claim），路径不带
   tenant_id——租户管理员只能管理**本租户**用户；平台身份（tenant_id=None）为
   超级管理员（2026-10-25 用户裁定）：不受租户限制，GET 返回**全租户账号视图**
   （每项附 tenant_code/tenant_name，支持 tenant_id/status 过滤），写路径经
   请求体/目标行显式定位租户（平台账号行本身不可经本入口改动）；
2. **守卫**：``require_tenant_admin``（role=tenant_admin 软权限，对齐 AdminGuard
   先例：auth-off 直通、claim 缺失回落 tenant_admin 放行、显式非管理员 403）。
   未挂 require_menu——用户管理属租户治理面（对齐 /api/admin/tenants 平台保留
   键不参与功能包分配的先例），不做菜单级门控。

审计：operation=admin_cross_tenant（复用既有枚举免迁移），action=user_create /
user_update，tenant_id 列落目标租户；租户身份跨租户 user_id 统一 404 不泄露存在性。
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select

from app.api.deps import DbSession, PageParams
from app.constants import ErrorCode
from app.core.errors import BadRequestError, NotFoundError
from app.core.tenant import Principal, require_tenant_admin
from app.models import Tenant, User
from app.schemas.common import UnifiedResponse
from app.schemas.tenant import TenantUserCreate, TenantUserUpdate
from app.services import tenant_user_service
from app.utils.logging import get_logger
from app.utils.pagination import build_page_data, paginate

logger = get_logger(__name__)

router = APIRouter(
    prefix="/api/tenant",
    tags=["tenant-users"],
    dependencies=[Depends(require_tenant_admin)],
)


def _resolve_tenant_id(principal: Principal) -> str:
    """解析目标租户（本租户身份恒有 tenant_id；平台身份显式 40001 指引平台端点）。"""
    tenant_id = principal.tenant_id
    if not tenant_id:
        raise BadRequestError(
            "平台身份请经 /api/admin/tenants/{tenant_id}/users 管理租户用户",
            code=ErrorCode.BAD_REQUEST,
        )
    return tenant_id


@router.get("/users", response_model=UnifiedResponse, summary="MT-05 本租户用户分页清单（平台身份=全租户账号视图）")
async def list_tenant_users(
    session: DbSession,
    page: PageParams,
    principal: Principal = Depends(require_tenant_admin),
    status: Optional[str] = Query(default=None, description="按用户状态过滤"),
    tenant_id: Optional[str] = Query(default=None, description="按租户过滤（仅平台身份生效）"),
) -> dict:
    """用户分页清单。

    - 租户身份：严格 tenant_id 过滤，跨租户用户不可见（原 MT-05 口径）；
    - 平台身份（超级管理员）：**全租户账号视图**——列出系统下所有租户的全部账号
      （含平台账号），每项附 ``tenant_code`` / ``tenant_name``，支持 ``tenant_id``
      与 ``status`` 过滤（2026-10-25 用户裁定，不受租户限制）。
    """
    if principal.tenant_id is None:
        stmt = select(User).order_by(User.created_at.desc())
        count_stmt = select(func.count()).select_from(User)
        if status:
            stmt = stmt.where(User.status == status)
            count_stmt = count_stmt.where(User.status == status)
        if tenant_id:
            stmt = stmt.where(User.tenant_id == tenant_id)
            count_stmt = count_stmt.where(User.tenant_id == tenant_id)
        rows, total = await paginate(session, stmt, page[0], page[1])
        # 批量补租户信息（一页一次查询，防 N+1；平台账号 tenant_id 为 NULL 自然落空）
        tenant_map: dict[str, Tenant] = {}
        page_tenant_ids = {row.tenant_id for row in rows if row.tenant_id}
        if page_tenant_ids:
            trows = await session.execute(select(Tenant).where(Tenant.tenant_id.in_(page_tenant_ids)))
            tenant_map = {t.tenant_id: t for t in trows.scalars()}
        items = []
        for row in rows:
            item = tenant_user_service.user_summary(row)
            tenant = tenant_map.get(row.tenant_id or "")
            if tenant is not None:
                item["tenant_code"] = tenant.tenant_code
                item["tenant_name"] = tenant.tenant_name
            items.append(item)
        logger.debug(
            "tenant_users_listed | scope=all_tenants | total=%d | by=%s", total, principal.sub,
        )
        return {"code": 0, "message": "success", "data": build_page_data(items, page[0], page[1], total)}

    tenant_id = _resolve_tenant_id(principal)
    stmt = select(User).where(User.tenant_id == tenant_id).order_by(User.created_at.desc())
    count_stmt = select(func.count()).select_from(User).where(User.tenant_id == tenant_id)
    if status:
        stmt = stmt.where(User.status == status)
        count_stmt = count_stmt.where(User.status == status)
    rows, total = await paginate(session, stmt, page[0], page[1])
    items = [tenant_user_service.user_summary(row) for row in rows]
    logger.debug(
        "tenant_users_listed | tenant=%s | total=%d | by=%s", tenant_id, total, principal.sub,
    )
    return {"code": 0, "message": "success", "data": build_page_data(items, page[0], page[1], total)}


@router.post("/users", response_model=UnifiedResponse, summary="MT-05 创建本租户用户")
async def create_tenant_user(
    payload: TenantUserCreate,
    session: DbSession,
    principal: Principal = Depends(require_tenant_admin),
) -> dict:
    """创建用户（写路径显式落目标租户；role 禁 platform_admin）。

    - 租户身份：目标租户恒为 principal.tenant_id（原 MT-05 口径）；
    - 平台身份（超级管理员）：须在请求体显式指定 ``tenant_id``（目标租户存在性由
      服务层校验 404），不传 40001——与全租户账号视图配套，超管可向任意租户建号。
    校验链：role 12 枚举内（42201）→ 禁 platform_admin（42201）→ 密码最短 8 位
    （42201）→ username 租户内唯一（40901，他租户同名不冲突）。
    成功写 audit_logs(operation=admin_cross_tenant, action=user_create)。
    """
    if principal.tenant_id is None:
        tenant_id = payload.tenant_id
        if not tenant_id:
            raise BadRequestError(
                "平台身份创建租户用户须指定目标租户（payload.tenant_id）",
                code=ErrorCode.BAD_REQUEST,
            )
    else:
        if payload.tenant_id and payload.tenant_id != principal.tenant_id:
            raise BadRequestError(
                "租户身份不可指定其他租户（tenant_id 与登录租户不一致）",
                code=ErrorCode.BAD_REQUEST,
            )
        tenant_id = _resolve_tenant_id(principal)
    row = await tenant_user_service.create_tenant_user(
        session,
        tenant_id=tenant_id,
        username=payload.username,
        password=payload.password,
        role=payload.role,
        operator_id=principal.sub,
        display_name=payload.display_name,
        audit_action="user_create",
    )
    await session.commit()
    await session.refresh(row)
    return {"code": 0, "message": "success", "data": tenant_user_service.user_summary(row)}


@router.patch("/users/{user_id}", response_model=UnifiedResponse, summary="MT-05 更新本租户用户")
async def update_tenant_user(
    user_id: str,
    payload: TenantUserUpdate,
    session: DbSession,
    principal: Principal = Depends(require_tenant_admin),
) -> dict:
    """更新用户（display_name/role/status/reset-password，至少一项）。

    - 租户身份：目标恒为本租户，跨租户 user_id / 不存在 user_id 统一 404
      「用户不存在」（不泄露存在性）；
    - 平台身份（超级管理员）：不受租户限制——按 user_id 全局定位目标用户并落其
      所属租户；平台账号行（tenant_id IS NULL）不可经本入口改动（平台账号由
      create_platform_admin 脚本维护）；
    - role 禁 platform_admin（42201）、status 限 active/disabled（42201）、
      new_password 最短 8 位（42201）；status=disabled 由逐请求复查即时生效
      （存量 JWT 403）。
    """
    if principal.tenant_id is None:
        # 平台超管：全局定位目标用户（平台账号行不放行）
        target = (
            await session.execute(select(User).where(User.user_id == user_id).limit(1))
        ).scalar_one_or_none()
        if target is None or target.tenant_id is None:
            raise NotFoundError(f"用户不存在：{user_id}")
        tenant_id = target.tenant_id
    else:
        tenant_id = _resolve_tenant_id(principal)
    if not payload.model_dump(exclude_none=True):
        raise BadRequestError("至少提供一个更新字段（display_name/role/status/new_password）")
    row = await tenant_user_service.update_tenant_user(
        session,
        tenant_id=tenant_id,
        user_id=user_id,
        operator_id=principal.sub,
        display_name=payload.display_name,
        role=payload.role,
        status=payload.status,
        new_password=payload.new_password,
        audit_action="user_update",
    )
    await session.commit()
    await session.refresh(row)
    return {"code": 0, "message": "success", "data": tenant_user_service.user_summary(row)}
