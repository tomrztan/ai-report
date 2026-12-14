# -*- coding: utf-8 -*-
"""租户用户管理服务（MT-05 收口）：平台视角与租户管理员视角共用的创建/更新/摘要逻辑。

两个视角的差异只在「目标租户来源」与「审计 action 前缀」，校验链与写路径完全共用：

- 平台视角（POST/PATCH /api/admin/tenants/{tenant_id}/users*）：目标租户 = 路径参数，
  审计 action=``tenant_user_create`` / ``tenant_user_update``（跨租户留痕）；
- 租户管理员视角（/api/tenant/users*）：目标租户 = principal.tenant_id，
  审计 action=``user_create`` / ``user_update``（本租户操作留痕）。

校验链（任务书裁定错误码）：
1. ``role`` 必须在 12 枚举内且**非 platform_admin**（42201/422——平台账号由
   create_platform_admin CLI 维护，两类端点均不得创建或改派该角色）；
2. 密码最短 8 位（42201/422）；
3. ``username`` 租户内唯一（40901/409；他租户同名不冲突——users 表部分唯一
   双索引两轴：uq_users_tenant_username / uq_users_platform_username）；
4. 跨租户 / 不存在 user_id 统一 404「用户不存在」（不泄露存在性）。

安全纪律（R6）：口令明文**只存在于请求体与 PBKDF2 入参**——本模块全部日志与
audit_logs details 均不含口令；因 :func:`app.utils.logging.log_calls` 会把 kwargs
摘要进 DEBUG 日志且仅做通用 mask（非 password 键名脱敏），本模块函数**不挂
log_calls**，改为显式无密码日志。

审计枚举复用裁定：operation 一律 ``admin_cross_tenant``（不加新枚举、免
ops.py CHECK 与迁移变更），具体动作以 ``details.action`` 区分。
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import ErrorCode, LogResult, TriggerType
from app.core.errors import ConflictError, NotFoundError, ValidationFailedError
from app.core.security import hash_password
from app.models import AuditLog, Tenant, User
from app.models.tenant import USER_ROLES
from app.utils.logging import get_logger
from app.utils.trace import get_trace_id, new_trace_id

logger = get_logger(__name__)

#: 口令最小长度（42201；创建与 reset-password 同口径）
MIN_PASSWORD_LENGTH: int = 8

#: 租户端点可分配角色（12 枚举去掉 platform_admin；platform_admin 由 CLI 维护）
TENANT_ASSIGNABLE_ROLES: list[str] = [role for role in USER_ROLES if role != "platform_admin"]

_VALID_STATUSES: tuple[str, ...] = ("active", "disabled")


def validate_role(role: str) -> str:
    """角色校验：12 枚举内（42201）且禁止 platform_admin（42201）。"""
    if role not in USER_ROLES:
        raise ValidationFailedError(
            f"role 取值非法：{role}（允许：{', '.join(USER_ROLES)}）",
            code=ErrorCode.VALIDATION_FAILED,
        )
    if role == "platform_admin":
        raise ValidationFailedError(
            "不允许创建或改派 platform_admin 角色（平台账号由平台侧维护）",
            code=ErrorCode.VALIDATION_FAILED,
        )
    return role


def validate_password(password: str) -> str:
    """口令强度校验：最短 8 位（42201）。"""
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValidationFailedError(
            f"密码长度至少 {MIN_PASSWORD_LENGTH} 位",
            code=ErrorCode.VALIDATION_FAILED,
        )
    return password


def validate_status(status: str) -> str:
    """状态校验：仅 active / disabled（42201）。"""
    if status not in _VALID_STATUSES:
        raise ValidationFailedError(
            "status 仅允许 active / disabled",
            code=ErrorCode.VALIDATION_FAILED,
        )
    return status


def user_summary(row: User) -> dict[str, Any]:
    """响应结构（对齐前端 types/admin.ts ``TenantUser``，含平台清单同款字段超集）。"""
    return {
        "user_id": row.user_id,
        "username": row.username,
        "display_name": row.display_name,
        "role": row.role,
        "tenant_id": row.tenant_id,
        "is_platform": bool(row.is_platform),
        "status": row.status,
        "last_login_at": row.last_login_at,
        "created_at": row.created_at,
    }


async def get_tenant_or_404(session: AsyncSession, tenant_id: str) -> Tenant:
    """目标租户存在性校验（平台视角路径参数直连防 404 泄露绕过）。"""
    row = (
        await session.execute(select(Tenant).where(Tenant.tenant_id == tenant_id))
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"租户不存在：{tenant_id}")
    return row


async def _record_manage_log(
    session: AsyncSession,
    *,
    action: str,
    tenant_id: Optional[str],
    operator_id: str,
    target_user: str,
    note: Optional[str] = None,
) -> None:
    """用户管理操作审计留痕（复用 operation=admin_cross_tenant，details.action 区分动作）。"""
    session.add(
        AuditLog(
            audit_id=uuid.uuid4().hex,
            tenant_id=tenant_id,
            result_id=None,
            form_id=None,
            bill_no=None,
            operation="admin_cross_tenant",
            trigger_type=TriggerType.API.value,
            operator_id=operator_id,
            retry_count=0,
            result=LogResult.SUCCESS.value,
            error_message=note[:1000] if note else None,
            details={"target_tenant": tenant_id, "action": action, "target_user": target_user},
            trace_id=get_trace_id() or new_trace_id(),
        )
    )
    await session.flush()


async def create_tenant_user(
    session: AsyncSession,
    *,
    tenant_id: str,
    username: str,
    password: str,
    role: str,
    operator_id: str,
    display_name: Optional[str] = None,
    audit_action: str = "user_create",
) -> User:
    """在指定租户内创建用户（写路径显式落目标租户 tenant_id）。

    - 校验链：租户存在（404）→ role（42201，禁 platform_admin）→ 密码强度
      （42201）→ username 租户内唯一（40901）；
    - ``user_id`` 一律 ``uuid4().hex``（32 字符；users.user_id 列宽虽为 64，
      统一禁用带连字符 uuid 与 PG VARCHAR 长度既往事故对齐）；
    - 预查 + 唯一索引双保险：并发同名插入触发 IntegrityError 时转 40901；
    - 成功写审计（audit_action 由调用视角决定），失败（含并发冲突）整事务回滚、
      不留成功审计。

    Returns:
        创建后的 :class:`User` 行（已 flush，commit 由调用方执行）。
    """
    logger.info(
        "tenant_user_create_start | tenant=%s | username=%s | role=%s | by=%s",
        tenant_id, username, role, operator_id,
    )
    await get_tenant_or_404(session, tenant_id)
    validate_role(role)
    validate_password(password)
    dup = (
        await session.execute(
            select(User.user_id)
            .where(User.tenant_id == tenant_id, User.username == username)
            .limit(1)
        )
    ).scalar_one_or_none()
    if dup is not None:
        logger.warning("tenant_user_create_conflict | tenant=%s | username=%s", tenant_id, username)
        raise ConflictError(f"用户名已存在：{username}")

    row = User(
        user_id=uuid.uuid4().hex,
        tenant_id=tenant_id,
        username=username,
        display_name=display_name,
        role=role,
        password_hash=hash_password(password),
        is_platform=False,
        status="active",
    )
    session.add(row)
    try:
        await session.flush()
    except IntegrityError as exc:
        # 并发同名兜底：部分唯一索引 uq_users_tenant_username 冲突 → 40901
        raise ConflictError(f"用户名已存在：{username}") from exc
    await _record_manage_log(
        session, action=audit_action, tenant_id=tenant_id, operator_id=operator_id,
        target_user=row.user_id, note=f"创建用户 {username}（role={role}）",
    )
    logger.info(
        "tenant_user_created | tenant=%s | user=%s | role=%s | by=%s",
        tenant_id, row.user_id, role, operator_id,
    )
    return row


async def update_tenant_user(
    session: AsyncSession,
    *,
    tenant_id: str,
    user_id: str,
    operator_id: str,
    display_name: Optional[str] = None,
    role: Optional[str] = None,
    status: Optional[str] = None,
    new_password: Optional[str] = None,
    audit_action: str = "user_update",
) -> User:
    """更新指定租户内用户（display_name/role/status/reset-password，全可选）。

    - 「租户 + user_id」联合定位：跨租户 / 不存在统一 404「用户不存在」
      （平台账号 tenant_id IS NULL 永不命中，天然不可经本入口改派）；
    - reset-password 重写 PBKDF2 哈希（下次登录生效）；``status=disabled`` 立即
      生效——``get_principal`` 逐请求复查 ``users.status``（G4 已接线，存量 JWT
      即时 403）；
    - 无任何变更字段时由调用方预检 40001（本函数零字段直接原样返回）。

    Returns:
        更新后的 :class:`User` 行（已 flush，commit 由调用方执行）。
    """
    logger.info(
        "tenant_user_update_start | tenant=%s | user=%s | by=%s", tenant_id, user_id, operator_id,
    )
    row = (
        await session.execute(
            select(User).where(User.tenant_id == tenant_id, User.user_id == user_id)
        )
    ).scalar_one_or_none()
    if row is None:
        logger.warning("tenant_user_update_not_found | tenant=%s | user=%s", tenant_id, user_id)
        raise NotFoundError(f"用户不存在：{user_id}")

    changes: list[str] = []
    if role is not None:
        validate_role(role)
        row.role = role
        changes.append(f"role→{role}")
    if status is not None:
        validate_status(status)
        row.status = status
        changes.append(f"status→{status}")
    if display_name is not None:
        row.display_name = display_name
        changes.append("display_name")
    if new_password is not None:
        validate_password(new_password)
        row.password_hash = hash_password(new_password)
        changes.append("reset_password")
    await session.flush()
    if changes:
        await _record_manage_log(
            session, action=audit_action, tenant_id=tenant_id, operator_id=operator_id,
            target_user=row.user_id, note="；".join(changes),
        )
        logger.info(
            "tenant_user_updated | tenant=%s | user=%s | changes=%d | by=%s",
            tenant_id, row.user_id, len(changes), operator_id,
        )
    return row
