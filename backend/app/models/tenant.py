# -*- coding: utf-8 -*-
"""租户体系 ORM：tenants / tenant_menu_packages / users（MT-B1，ADR-9/10）。

与 ``backend/sql/migrations_tenant.sql`` 第一部分一一对应（全新库由 ORM create_all 建表，
存量 PG 库由该迁移脚本演进，二者列/约束/索引名严格一致）：

- 主键裁定：三表均以业务键为主键（tenants.tenant_id / users.user_id /
  tenant_menu_packages.package_id），**无代理 id 列**（与既有 37 表的 IdMixin 风格不同，
  以迁移 SQL 为准）；
- ``users.role``：VARCHAR + SQL 层 CHECK（ck_users_role 枚举十二角色），
  应用层校验在 ``app/schemas/tenant.py``（Pydantic 校验）；
- 部分唯一索引：租户内 username 唯一 / 平台 username 全局唯一
  （``postgresql_where`` + ``sqlite_where`` 双方言声明，create_all 两端一致）；
- ``users.tenant_id`` FK ON DELETE RESTRICT（防误删有用户的租户）、
  ``tenant_menu_packages.tenant_id`` FK ON DELETE CASCADE（租户删除级联清配置）。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, JSONType, TimestampMixin, check_constraint, json_default

#: 用户角色取值（对照 SRS §2.2.2 十二角色；与 ck_users_role CHECK 严格一致）
USER_ROLES: list[str] = [
    "platform_admin", "tenant_admin", "project_manager", "data_processor",
    "annotator", "annotation_reviewer", "sampler", "lab_analyst",
    "report_editor", "ai_reviewer", "reviewer", "signer",
]

CHECK_TENANT_STATUS = "status IN ('active', 'disabled')"
CHECK_USER_ROLE = f"role IN ({', '.join(repr(role) for role in USER_ROLES)})"
CHECK_USER_STATUS = "status IN ('active', 'disabled')"
CHECK_USER_PLATFORM_TENANT = (
    "(is_platform = TRUE AND tenant_id IS NULL) OR "
    "(is_platform = FALSE AND tenant_id IS NOT NULL)"
)


class Tenant(TimestampMixin, Base):
    """租户主表（MT-01）：租户即隔离边界（SRS §2.2.1），仅超级管理员经 /api/admin/* 管理。"""

    __tablename__ = "tenants"
    __table_args__ = (
        UniqueConstraint("tenant_code", name="uq_tenants_tenant_code"),
        check_constraint("ck_tenants_status", CHECK_TENANT_STATUS),
    )

    tenant_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tenant_name: Mapped[str] = mapped_column(String(128), nullable=False)
    tenant_code: Mapped[str] = mapped_column(String(64), nullable=False)
    contact: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    quota: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict, server_default=json_default("{}")
    )


class TenantMenuPackage(TimestampMixin, Base):
    """租户菜单功能包配置（MT-02 / ADR-10 双层隔离）。

    menu_key 对应前端导航 key；未分配菜单前端不渲染 + 后端 ``require_menu(menu_key)``
    端点级强校验 403；``enabled=False`` 为临时下线（保留配置行便于重新启用）。
    """

    __tablename__ = "tenant_menu_packages"
    __table_args__ = (
        UniqueConstraint("tenant_id", "menu_key", name="uq_tenant_menu_packages_tenant_menu"),
        Index("idx_tenant_menu_packages_tenant", "tenant_id"),
    )

    package_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("tenants.tenant_id", ondelete="CASCADE", name="fk_tenant_menu_packages_tenant_id"),
        nullable=False,
    )
    menu_key: Mapped[str] = mapped_column(String(64), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    config: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict, server_default=json_default("{}")
    )


class User(TimestampMixin, Base):
    """用户表（最小账号体系，MT-05）。

    - ``user_id`` 全局唯一：业务表既有 user_id/creator_id/uploaded_by 列一律引用本表；
    - ``username`` 租户内唯一（部分唯一索引）；平台账号（tenant_id IS NULL）全局唯一；
    - 超级管理员不变式：is_platform=TRUE 必须 tenant_id IS NULL（CHECK 强制）；
    - 登录链路校验 users.status=active 且所属 tenants.status=active（MT-01 停用拒登）。
    """

    __tablename__ = "users"
    __table_args__ = (
        check_constraint("ck_users_role", CHECK_USER_ROLE),
        check_constraint("ck_users_status", CHECK_USER_STATUS),
        check_constraint("ck_users_platform_tenant", CHECK_USER_PLATFORM_TENANT),
        ForeignKeyConstraint(
            ["tenant_id"], ["tenants.tenant_id"],
            ondelete="RESTRICT", name="fk_users_tenant_id",
        ),
        Index(
            "uq_users_tenant_username", "tenant_id", "username", unique=True,
            sqlite_where=text("tenant_id IS NOT NULL"),
            postgresql_where=text("tenant_id IS NOT NULL"),
        ),
        Index(
            "uq_users_platform_username", "username", unique=True,
            sqlite_where=text("tenant_id IS NULL"),
            postgresql_where=text("tenant_id IS NULL"),
        ),
    )

    user_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    display_name: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="tenant_admin")
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    is_platform: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


_ = func  # TimestampMixin 已含 func.now()；保留导入占位以对齐模块 lint 口径
