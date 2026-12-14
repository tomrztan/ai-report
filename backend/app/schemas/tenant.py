# -*- coding: utf-8 -*-
"""多租户（MT-B1）请求/响应模型：登录、租户管理（平台端点）、菜单功能包。

``role`` 应用层校验口径（任务书裁定）：ORM 层为 VARCHAR + SQL CHECK
（``app/models/tenant.py``），本模块以字段校验收口非法取值（422/40001）。
"""

from __future__ import annotations

from typing import Any, List, Optional

from pydantic import BaseModel, Field, field_validator

from app.models.tenant import USER_ROLES


# ---------------------------------------------------------------------------
# 登录（POST /api/auth/login）
# ---------------------------------------------------------------------------
class LoginRequest(BaseModel):
    """登录请求：username/password 必填；tenant_code 选填（多租户同名消歧）。"""

    username: str = Field(min_length=1, max_length=64, description="登录名")
    password: str = Field(min_length=1, max_length=128, description="口令（明文仅存在于请求体，绝不入日志）")
    tenant_code: Optional[str] = Field(default=None, max_length=64, description="租户编码（可选）")


class LoginUser(BaseModel):
    """登录响应中的用户信息。"""

    user_id: str
    username: str
    role: str
    tenant_id: Optional[str] = None
    is_platform: bool = False


class LoginData(BaseModel):
    """登录响应数据（契约对齐 OAuth2 口令模式形态）。"""

    access_token: str
    token_type: str = "bearer"
    user: LoginUser


# ---------------------------------------------------------------------------
# 租户管理（/api/admin/tenants，仅超级管理员）
# ---------------------------------------------------------------------------
class TenantCreate(BaseModel):
    """创建租户（MT-01）：tenant_code 全局唯一（冲突 40903）。"""

    tenant_name: str = Field(min_length=1, max_length=128, description="租户名称")
    tenant_code: str = Field(min_length=1, max_length=64, description="租户编码（唯一）")
    contact: Optional[str] = Field(default=None, max_length=128, description="联系方式")
    quota: dict[str, Any] = Field(default_factory=dict, description="配额（预留字段，当前版本不消费）")

    @field_validator("tenant_code")
    @classmethod
    def _check_code(cls, value: str) -> str:
        code = value.strip()
        if not code:
            raise ValueError("tenant_code 不能为空白")
        return code


class TenantUpdate(BaseModel):
    """更新租户（MT-01）：status=disabled 即停用（其全部用户禁止登录，数据保留）。"""

    tenant_name: Optional[str] = Field(default=None, max_length=128)
    contact: Optional[str] = Field(default=None, max_length=128)
    status: Optional[str] = Field(default=None, description="active 启用 / disabled 停用")
    quota: Optional[dict[str, Any]] = None

    @field_validator("status")
    @classmethod
    def _check_status(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and value not in ("active", "disabled"):
            raise ValueError("status 仅允许 active / disabled")
        return value


class MenuPackageUpdate(BaseModel):
    """整包替换租户菜单功能包（MT-02）：以请求清单为准全量覆盖。"""

    menu_keys: List[str] = Field(default_factory=list, description="启用的 menu_key 清单（整包替换）")


# ---------------------------------------------------------------------------
# 租户用户管理（MT-05 收口）：平台视角 POST/PATCH /api/admin/tenants/{id}/users
# 与租户管理员视角 /api/tenant/users 共用
# ---------------------------------------------------------------------------
class TenantUserCreate(BaseModel):
    """创建租户用户（角色限 12 枚举内**非 platform_admin**；密码强度由服务层校验）。

    422 口径裁定：密码最短 8 位 / role 枚举非法**必须返回 422（42201）**，
    而 Pydantic 字段校验失败会被统一处理器转为 400/40001（见 api/middleware.py
    RequestValidationError handler），故这两项约束在服务层显式抛
    ``ValidationFailedError``，本模型只收字段类型与长度上限。
    """

    username: str = Field(min_length=1, max_length=64, description="登录名（租户内唯一）")
    display_name: Optional[str] = Field(default=None, max_length=128, description="显示名")
    role: str = Field(min_length=1, max_length=32, description="角色（USER_ROLES 内，禁 platform_admin）")
    password: str = Field(min_length=1, max_length=128, description="初始口令（明文仅存在于请求体，绝不入日志）")
    # 平台超管经租户端点建号时显式指定目标租户（租户身份忽略此字段，恒落 JWT claim）
    tenant_id: Optional[str] = Field(default=None, max_length=64, description="目标租户（平台身份必填）")


class TenantUserUpdate(BaseModel):
    """更新租户用户（全部可选，至少一项；role/status/new_password 由服务层校验）。

    ``new_password`` 即 reset-password：重置后新口令下次登录生效；存量 JWT 不受
    影响（无状态令牌），停用语义（status=disabled）才由逐请求复查即时掐断。
    """

    display_name: Optional[str] = Field(default=None, max_length=128, description="显示名")
    role: Optional[str] = Field(default=None, min_length=1, max_length=32, description="角色（禁 platform_admin）")
    status: Optional[str] = Field(default=None, min_length=1, max_length=16, description="active / disabled")
    new_password: Optional[str] = Field(default=None, min_length=1, max_length=128, description="重置后的新口令（绝不入日志）")


# ---------------------------------------------------------------------------
# /api/me/menu（当前租户可用菜单）
# ---------------------------------------------------------------------------
class MeMenuData(BaseModel):
    """当前身份可用菜单清单（platform 返回全部）。"""

    tenant_id: Optional[str] = Field(default=None, description="当前租户（平台身份为 null）")
    is_platform: bool = Field(default=False)
    menu_keys: List[str] = Field(default_factory=list)


__all__ = [
    "USER_ROLES",
    "LoginRequest",
    "LoginUser",
    "LoginData",
    "TenantCreate",
    "TenantUpdate",
    "MenuPackageUpdate",
    "TenantUserCreate",
    "TenantUserUpdate",
    "MeMenuData",
]
