# -*- coding: utf-8 -*-
"""认证接口（MT-B1）：POST /api/auth/login（最小账号体系登录，MT-05）。

登录成功签发携带 ``tenant_id`` / ``is_platform`` / ``role`` claim 的 JWT
（``create_access_token`` 扩展），供 ``app/core/tenant.py::get_principal``
解析为租户上下文。失败统一 401 口径：

- 用户不存在 / 口令错误 / 多租户同名未指定租户编码 → 「用户名或密码错误」；
- 用户停用 → 「账号已停用」；
- 租户停用 → 「租户已停用，请联系平台管理员」（MT-01 验收：拒绝并提示）。

全部失败路径 WARNING 留痕（含用户名与原因，**绝不含口令**）。
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from app.api.deps import DbSession
from app.config import get_settings
from app.core.errors import RateLimitedError, UnauthorizedError
from app.core.login_rate_limit import login_rate_limiter
from app.core.security import authenticate_user, create_access_token
from app.schemas.common import UnifiedResponse
from app.schemas.tenant import LoginData, LoginRequest, LoginUser
from app.utils.logging import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])

#: 失败原因 → 统一文案（用户不存在与口令错误同文案，不泄露存在性；
#: G7：ambiguous 提示为条件式表述，不断言「该用户名已存在」）
_FAILURE_MESSAGES: dict[str, str] = {
    "not_found": "用户名或密码错误",
    "bad_password": "用户名或密码错误",
    "ambiguous": "用户名或密码错误（如账号归属多个机构，请提供 tenant_code 后重试）",
    "user_disabled": "账号已停用，请联系租户管理员",
    "tenant_disabled": "租户已停用，请联系平台管理员",
}


@router.post("/login", response_model=UnifiedResponse, summary="MT-05 登录并签发租户绑定 JWT")
async def login(payload: LoginRequest, request: Request, session: DbSession) -> dict:
    """校验用户名/口令/租户状态，签发携带租户 claim 的访问令牌。

    - G3 登录限流：同一 IP+用户名 5 次/5 分钟失败锁定（``login_rate_limiter``），
      锁定期内 429（code=42901）直接拒绝，成功登录清零计数；
    - ``users.status=active`` 且所属 ``tenants.status=active`` 才放行（MT-01/05）；
    - 成功：``{access_token, token_type, user:{user_id, username, role, tenant_id, is_platform}}``；
    - 失败：401 统一响应包（code=40101），WARNING 留痕不含口令。
    """
    # G3：直连取 request.client.host（反代场景如需 X-Forwarded-For 属部署裁定，
    # 不在应用层信任可伪造头——防限流绕过）
    client_ip = request.client.host if request.client else "unknown"
    state = login_rate_limiter.check(client_ip, payload.username)
    if state.locked:
        logger.warning(
            "login_rate_limited | ip=%s | username=%s | remaining_s=%d",
            client_ip, payload.username, state.remaining_seconds,
        )
        # SUG-15（MT-B2）：429 携带 Retry-After 头（秒），客户端可据此退避重试
        raise RateLimitedError(
            f"失败次数过多，账号已临时锁定，请 {state.remaining_seconds} 秒后重试",
            headers={"Retry-After": str(max(state.remaining_seconds, 1))},
        )

    logger.info("login_attempt | username=%s | tenant_code=%s", payload.username, payload.tenant_code or "-")
    user, failure = await authenticate_user(
        session,
        username=payload.username,
        password=payload.password,
        tenant_code=payload.tenant_code,
    )
    if user is None:
        reason = failure or "not_found"
        logger.warning(
            "login_failed | username=%s | tenant_code=%s | reason=%s",
            payload.username, payload.tenant_code or "-", reason,
        )
        login_rate_limiter.record_failure(client_ip, payload.username)
        raise UnauthorizedError(_FAILURE_MESSAGES.get(reason, "用户名或密码错误"))

    login_rate_limiter.clear(client_ip, payload.username)  # G3：成功清零
    await session.commit()  # last_login_at 落库
    settings = get_settings()
    token = create_access_token(
        user.user_id,
        role=user.role,
        tenant_id=user.tenant_id,
        is_platform=bool(user.is_platform),
    )
    logger.info(
        "login_issued | user=%s | tenant=%s | platform=%s | expire_minutes=%d",
        user.user_id, user.tenant_id, user.is_platform, settings.access_token_expire_minutes,
    )
    data = LoginData(
        access_token=token,
        token_type="bearer",
        user=LoginUser(
            user_id=user.user_id,
            username=user.username,
            role=user.role,
            tenant_id=user.tenant_id,
            is_platform=bool(user.is_platform),
        ),
    )
    return {"code": 0, "message": "success", "data": data.model_dump()}
