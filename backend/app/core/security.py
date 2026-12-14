# -*- coding: utf-8 -*-
"""认证与身份（契约 §1.1：Bearer JWT 或 X-API-Key）。

P0 说明：``AUTH_ENABLED=false``（默认）时系统以 ``default_user_id`` 匿名身份运行，
便于本地开发与集成测试；``AUTH_ENABLED=true`` 时强制校验 JWT / API Key。
密钥仅存环境变量（``JWT_SECRET`` / ``API_KEY``）。
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Optional

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import get_settings
from app.core.errors import ForbiddenError, UnauthorizedError
from app.utils.logging import get_logger

logger = get_logger(__name__)

_bearer_scheme = HTTPBearer(auto_error=False)


def hash_password(password: str, salt: Optional[str] = None) -> str:
    """PBKDF2 口令摘要（P0 预留，无外部依赖）。"""
    import hashlib

    salt = salt or uuid.uuid4().hex
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000)
    return f"pbkdf2${salt}${digest.hex()}"


def verify_password(password: str, hashed: str) -> bool:
    """校验 PBKDF2 口令摘要。"""
    import hashlib
    import hmac

    try:
        _, salt, expected = hashed.split("$", 2)
    except ValueError:
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000)
    return hmac.compare_digest(digest.hex(), expected)


def _jwt_secret() -> str:
    """读取 JWT 签名密钥（S5：缺失时直接抛错，禁止回退到可预测密钥）。"""
    secret = get_settings().jwt_secret
    if not secret:
        raise RuntimeError(
            "JWT_SECRET 未配置：签发/校验 JWT 需要显式密钥（AUTH_ENABLED=true 时启动即失败）"
        )
    return secret


def create_access_token(
    user_id: str,
    expires_minutes: Optional[int] = None,
    role: Optional[str] = None,
    tenant_id: Optional[str] = None,
    is_platform: bool = False,
) -> str:
    """签发 JWT（HS256）。

    F10：签发时写入 ``role`` claim（显式入参优先，缺省取 ``DEFAULT_USER_ROLE`` 配置），
    使 P1 管理端点的 ``AdminGuard`` 软校验分支（40301）对自签令牌可达；
    ``role`` 缺失时仍保持「放行 + WARNING」语义不变。

    MT-B1（ADR-9）：新增可选 ``tenant_id`` / ``is_platform`` claim——由登录链路
    （POST /api/auth/login）携带 users 行的租户归属写入；存量调用点不传参 =
    payload 不含这两个键，行为不变（get_principal 对无 claim 令牌回落默认租户）。
    """
    settings = get_settings()
    secret = _jwt_secret()
    expire_minutes = expires_minutes or settings.access_token_expire_minutes
    payload = {
        "sub": user_id,
        "role": role or settings.default_user_role,
        "iat": int(time.time()),
        "exp": int(time.time()) + expire_minutes * 60,
        "jti": uuid.uuid4().hex,
    }
    if tenant_id is not None:
        payload["tenant_id"] = tenant_id
    if is_platform:
        payload["is_platform"] = True
    return _jwt_encode(payload, secret)


def decode_token(token: str) -> dict[str, Any]:
    """校验并解析 JWT（自带实现，避免强依赖 PyJWT）。"""
    secret = _jwt_secret()
    payload = _jwt_decode(token, secret)
    if int(payload.get("exp", 0)) < int(time.time()):
        raise UnauthorizedError("凭证已过期")
    return payload


def _b64url(data: bytes) -> str:
    import base64

    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(value: str) -> bytes:
    import base64

    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def _jwt_encode(payload: dict[str, Any], secret: str) -> str:
    import hashlib
    import hmac
    import json

    header = _b64url(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    body = _b64url(json.dumps(payload, separators=(",", ":")).encode())
    signing_input = f"{header}.{body}".encode()
    signature = _b64url(hmac.new(secret.encode(), signing_input, hashlib.sha256).digest())
    return f"{header}.{body}.{signature}"


def _jwt_decode(token: str, secret: str) -> dict[str, Any]:
    import hashlib
    import hmac
    import json

    try:
        header, body, signature = token.split(".")
    except ValueError as exc:
        raise UnauthorizedError("凭证格式错误") from exc
    expected = _b64url(hmac.new(secret.encode(), f"{header}.{body}".encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(expected, signature):
        raise UnauthorizedError("凭证签名校验失败")
    try:
        return json.loads(_b64url_decode(body))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise UnauthorizedError("凭证载荷解析失败") from exc


async def get_current_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer_scheme),
) -> str:
    """FastAPI 依赖：返回当前用户标识。

    - ``AUTH_ENABLED=false``：取 ``X-User-Id`` 请求头，缺省为 ``default_user_id``；
    - ``AUTH_ENABLED=true``：必须携带有效 ``Authorization: Bearer <jwt>`` 或 ``X-API-Key``。
    """
    settings = get_settings()
    header_user = request.headers.get("X-User-Id")
    if not settings.auth_enabled:
        return header_user or settings.default_user_id

    api_key = request.headers.get("X-API-Key")
    if api_key and settings.api_key and hmac_compare(api_key, settings.api_key):
        # MT-B2（G8）：机器身份固定 "api-client"，忽略 X-User-Id（防伪造用户身份）
        return "api-client"
    if credentials is not None and credentials.credentials:
        payload = decode_token(credentials.credentials)
        return str(payload.get("sub") or header_user or settings.default_user_id)
    raise UnauthorizedError("缺少认证凭证")


def hmac_compare(left: str, right: str) -> bool:
    """常量时间比较（防时序攻击）。"""
    import hmac as _hmac

    return _hmac.compare_digest(left.encode(), right.encode())


async def require_admin(user_id: str = Depends(get_current_user)) -> str:
    """预留管理员鉴权依赖（P0 所有接口均不强制，P1 结合角色扩展）。"""
    if get_settings().auth_enabled and user_id == "anonymous":
        raise ForbiddenError("需要管理员权限")
    return user_id


# ---------------------------------------------------------------------------
# MT-B1：登录链路（最小账号体系，MT-05）
# ---------------------------------------------------------------------------
_dummy_hash: Optional[str] = None


def _dummy_verify(password: str) -> None:
    """对占位哈希做一次真实 PBKDF2 校验（SUG-14 时序均衡；结果恒不匹配）。

    惰性初始化占位哈希（100k 轮 PBKDF2 计算一次，后续复用），使「用户不存在」
    与「口令错误」路径的响应耗时接近，防用户名枚举时序探测。
    """
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = hash_password("timing-equalizer-placeholder")
    verify_password(password, _dummy_hash)


async def authenticate_user(
    db: Any,
    *,
    username: str,
    password: str,
    tenant_code: Optional[str] = None,
) -> tuple[Optional[Any], str]:
    """校验用户名/口令并返回 ``(user, 失败原因)``（成功时原因为空串）。

    校验链（任一失败返回 ``(None, reason)``，由路由层统一转 401 + WARNING 留痕）：
    1. 用户定位：指定 ``tenant_code`` 时按「username + 租户」精确匹配；
       未指定时平台账号（tenant_id IS NULL）优先，否则要求租户用户名全局唯一
       （多租户同名 → ambiguous，要求显式 tenant_code，不泄露存在性）；
    2. ``verify_password`` PBKDF2 校验；
    3. ``users.status == 'active'``（MT-05 停用用户拒登）；
    4. 所属 ``tenants.status == 'active'``（MT-01 停用租户拒登，数据保留不删除）。

    成功时写入 ``users.last_login_at``（账号审计用，由调用方 commit）。
    失败原因枚举：``not_found`` / ``bad_password`` / ``user_disabled`` /
    ``tenant_disabled`` / ``ambiguous``。
    """
    from sqlalchemy import select

    from app.models import Tenant, User

    stmt = select(User).where(User.username == username)
    if tenant_code:
        stmt = stmt.where(
            User.tenant_id.in_(select(Tenant.tenant_id).where(Tenant.tenant_code == tenant_code))
        )
    rows = (await db.execute(stmt)).scalars().all()
    if not rows:
        # SUG-14（MT-B2）：not_found 路径执行一次等价 PBKDF2 校验——「用户不存在」
        # 与「口令错误」的响应耗时对齐，防用户名枚举时序探测（响应仍为 401 同文案）
        _dummy_verify(password)
        return None, "not_found"

    candidates = [row for row in rows if row.is_platform] or list(rows)
    if not tenant_code and not any(row.is_platform for row in rows) and len(candidates) > 1:
        # 多租户同名且未指定租户编码：拒绝（避免猜测式登录命中任意租户）
        logger.warning("login_ambiguous_username | username=%s | matches=%d", username, len(candidates))
        return None, "ambiguous"

    user = candidates[0]
    if not verify_password(password, user.password_hash):
        return None, "bad_password"
    if user.status != "active":
        return None, "user_disabled"

    if user.tenant_id:
        tenant_status = (
            await db.execute(select(Tenant.status).where(Tenant.tenant_id == user.tenant_id))
        ).scalar_one_or_none()
        if tenant_status is None:
            logger.error("login_tenant_row_missing | user=%s | tenant=%s", user.user_id, user.tenant_id)
            return None, "not_found"
        if tenant_status != "active":
            return None, "tenant_disabled"

    from datetime import datetime, timezone

    user.last_login_at = datetime.now(timezone.utc)
    await db.flush()
    logger.info("login_succeeded | user=%s | tenant=%s | platform=%s",
                user.user_id, user.tenant_id, user.is_platform)
    return user, ""
