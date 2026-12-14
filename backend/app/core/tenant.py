"""多租户上下文与隔离基建（MT-B1，ADR-9/10，详细设计 §1.2/§2.15）。

组成：
- ``tenant_context`` ContextVar + ``Principal``：请求级租户身份（sub/user_id、tenant_id、
  role、is_platform），由 FastAPI 依赖 :func:`get_principal` 解析后写入；
- ``AUTH_ENABLED=false``（开发/测试态）**租户链路整体直通**：principal 解析为默认租户、
  过滤/写入 helper 全部旁路，既有行为逐字节不变、不抛 TenantContextError（迁移 SQL 口径）；
- ``AUTH_ENABLED=true``：JWT ``tenant_id`` / ``is_platform`` claim → 隔离过滤强制生效；
  缺租户上下文的私有数据访问抛 :class:`TenantContextError`（禁止静默全表兜底）；
- 查询过滤 :func:`apply_tenant_filter`（私有表严格等值 / 混合归属表 OR 平台共享 NULL 行）
  与写入注入 :func:`tenant_values`，统一 helper，禁止散落手写；
- 平台守卫 :func:`require_platform_admin`（租户用户访问 /api/admin/* 一律 403）与
  功能包校验 :func:`require_menu`（未分配菜单端点级 403，ADR-10 双层隔离）。

平台上下文（is_platform=TRUE）创建业务对象的语义（取简实现，任务书裁定）：抛 40001
「平台上下文不可直接创建租户业务对象」——平台侧仅操作 /api/admin/* 管理端点，
跨租户数据操作必须显式以目标租户身份进行（admin 路由留痕 MT-07）。
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Select, Update, or_, select

from app.api.deps import (
    DbSession,
)
from app.config import get_settings
from app.core.errors import BadRequestError, ForbiddenError, NotFoundError
from app.utils.logging import get_logger

logger = get_logger(__name__)

_bearer_scheme = HTTPBearer(auto_error=False)


class TenantContextError(Exception):
    """租户上下文缺失（AUTH_ENABLED=true 时私有数据访问未带租户上下文 = 代码缺陷）。

    按详细设计 §2.15：禁止静默全表兜底，直接抛错暴露缺陷（全局异常处理器转 50001）。
    """


@dataclass(frozen=True)
class Principal:
    """请求级租户身份。

    Attributes:
        sub: JWT ``sub``（用户标识；auth-off 直通时为 X-User-Id 或 default_user_id）。
        tenant_id: 所属租户 ID（tenants.tenant_id）；平台身份恒为 None。
        role: 角色（users.role，对照 SRS §2.2.2）。
        is_platform: 平台超级管理员标识（仅可访问 /api/admin/*）。
    """

    sub: str
    tenant_id: str | None
    role: str = "tenant_admin"
    is_platform: bool = False

    @property
    def user_id(self) -> str:
        """用户标识（``sub`` 别名，业务表 user_id/creator_id 列的取值来源）。"""
        return self.sub


_UNSET = object()
#: ContextVar 默认哨兵（区分「未设置」与「平台身份 tenant_id=None」两种形态）
tenant_context: Any = None


def _contextvar() -> Any:
    """惰性创建模块级 ContextVar（避免导入期与事件循环绑定问题）。"""
    global tenant_context
    if tenant_context is None:
        from contextvars import ContextVar

        tenant_context = ContextVar("tenant_context", default=_UNSET)
    return tenant_context


def current_principal() -> Principal | None:
    """读取当前租户身份；未设置返回 None（不区分 auth 开关，供低层判断）。"""
    value = _contextvar().get()
    return None if value is _UNSET else value  # type: ignore[no-any-return]


def _active_principal() -> Principal | None:
    """返回**参与隔离判定**的身份：auth-off 或未设置 → None（整体直通）。

    直通口径（迁移 SQL「后续任务备忘 3」）：AUTH_ENABLED=false 时租户链路整体旁路，
    既有 524+ 用例零感知；隔离过滤仅在 AUTH_ENABLED=true 生效。
    """
    principal = current_principal()
    if principal is None or not get_settings().auth_enabled:
        return None
    return principal


@contextmanager
def tenant_system_scope() -> Iterator[None]:
    """平台系统任务作用域（调度器/后台维护任务显式声明免过滤）。

    与「静默全表兜底」的区别：调用点显式声明系统身份（可审计、可 grep），
    仅允许平台内部任务使用；业务请求路径禁用。
    """
    token = _contextvar().set(_SYSTEM_PRINCIPAL)
    try:
        yield
    finally:
        _contextvar().reset(token)


_SYSTEM_PRINCIPAL = Principal(sub="system", tenant_id=None, role="platform_admin", is_platform=True)


def _is_system_scope() -> bool:
    return current_principal() is _SYSTEM_PRINCIPAL


# ---------------------------------------------------------------------------
# FastAPI 依赖：身份解析 + 上下文写入
# ---------------------------------------------------------------------------
async def get_principal(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),  # noqa: B008 —— FastAPI 依赖注入惯用法
) -> Principal:
    """解析请求级租户身份并写入 ``tenant_context``（路由级依赖，api_router 全局挂载）。

    - ``AUTH_ENABLED=false``：直通默认租户（tenant_id=default_tenant_code、
      is_platform=False），X-User-Id 头可覆盖 sub，行为与既有 get_current_user 一致；
    - ``AUTH_ENABLED=true`` + 有效 ``X-API-Key``：default 租户身份（api-client）；
    - ``AUTH_ENABLED=true`` + JWT：读 ``tenant_id`` / ``is_platform`` / ``role`` claim；
      无 tenant_id 的存量令牌回落默认租户（向后兼容，与迁移回填口径一致）；
      平台身份（is_platform=TRUE）tenant_id 恒 None；租户身份做 tenants.status
      二次校验（MT-01：停用租户存量 JWT 即时失效，拒绝并 WARNING 留痕）。
    """
    from app.core.security import decode_token, hmac_compare

    settings = get_settings()
    header_user = request.headers.get("X-User-Id")
    if not settings.auth_enabled:
        principal = Principal(
            sub=header_user or settings.default_user_id,
            tenant_id=settings.default_tenant_code,
            role="tenant_admin",
            is_platform=False,
        )
        _contextvar().set(principal)
        return principal

    api_key = request.headers.get("X-API-Key")
    if api_key and settings.api_key and hmac_compare(api_key, settings.api_key):
        # MT-B2（G8）：API-Key 是机器身份，sub 固定 "api-client" 并忽略 X-User-Id 头
        # ——防止调用方伪造用户身份（X-User-Id 仅 auth-off 直通态有语义）。
        principal = Principal(
            sub="api-client",
            tenant_id=settings.default_tenant_code,
            role="tenant_admin",
            is_platform=False,
        )
        _contextvar().set(principal)
        return principal

    if credentials is not None and credentials.credentials:
        payload = decode_token(credentials.credentials)
        sub = str(payload.get("sub") or header_user or settings.default_user_id)
        role = str(payload.get("role") or "tenant_admin")
        # G4：逐请求复查 users.status——停用用户存量 JWT 即时失效（对齐 MT-01
        # 租户停用二次校验；用户行不存在（存量自签令牌）保持放行，JWT claim 为准）
        user_status = await _user_status(sub)
        if user_status == "disabled":
            logger.warning("user_disabled_request_denied | user=%s", sub)
            raise ForbiddenError("账号已停用，请联系租户管理员")
        if payload.get("is_platform"):
            principal = Principal(sub=sub, tenant_id=None, role=role, is_platform=True)
            _contextvar().set(principal)
            return principal
        # MT-B2（G2）：存量令牌无 tenant_id claim 的处理受 strict_tenant_claim 灰度
        # 开关控制——false（默认）回落 default_tenant_code（兼容升级窗口，与迁移
        # 回填口径一致）；true 时 403 拒绝（存量 token 全部过期后的收敛态）。
        raw_tenant = payload.get("tenant_id")
        if raw_tenant:
            tenant_id = str(raw_tenant)
        elif settings.strict_tenant_claim:
            logger.warning(
                "legacy_token_missing_tenant_claim_denied | user=%s", sub,
            )
            raise ForbiddenError("登录令牌缺少租户信息，请重新登录")
        else:
            tenant_id = settings.default_tenant_code
        principal = Principal(sub=sub, tenant_id=tenant_id, role=role, is_platform=False)
        # MT-01：存量 JWT 二次校验租户状态（停用租户即时报 403，数据保留不删除）
        tenant_status = await _tenant_status(tenant_id)
        if tenant_status == "disabled":
            logger.warning(
                "tenant_disabled_request_denied | tenant=%s | user=%s", tenant_id, sub,
            )
            raise ForbiddenError("租户已停用，请联系平台管理员")
        _contextvar().set(principal)
        return principal

    # 无任何凭证：get_current_user 已先行 401（api_router 路由级依赖）；
    # 走到此处仅可能为直挂场景，保持与直通一致（隔离判定由 _active_principal 收口）
    principal = Principal(
        sub=header_user or settings.default_user_id,
        tenant_id=settings.default_tenant_code,
        role="tenant_admin",
        is_platform=False,
    )
    _contextvar().set(principal)
    return principal


async def _tenant_status(tenant_id: str) -> str | None:
    """查询租户状态（缓存于 request scope 外不可行，逐请求一次轻量查询）。"""
    from app.db import get_session_factory
    from app.models import Tenant

    factory = get_session_factory()
    async with factory() as session:
        row = (
            await session.execute(select(Tenant.status).where(Tenant.tenant_id == tenant_id))
        ).scalar_one_or_none()
        return row


async def _user_status(user_id: str) -> str | None:
    """查询用户状态（G4：停用用户存量 JWT 即时失效；行不存在返回 None 放行）。"""
    from app.db import get_session_factory
    from app.models import User

    factory = get_session_factory()
    async with factory() as session:
        row = (
            await session.execute(select(User.status).where(User.user_id == user_id))
        ).scalar_one_or_none()
        return row


async def require_platform_admin(
    principal: Principal = Depends(get_principal),  # noqa: B008 —— FastAPI 依赖注入惯用法
) -> Principal:
    """平台端点守卫（/api/admin/* 专用）：非平台身份 403（MT-01/MT-07）。

    - ``AUTH_ENABLED=false``：直通放行 + WARNING（对齐 soft_admin_guard 先例，
      开发/测试态不阻断；生产红线 AUTH_ENABLED=true）；
    - auth-on：``is_platform=TRUE`` 才放行，租户用户（含 tenant_admin）一律 403
      （G5：403 出口写 audit_logs(operation=tenant_access_denied) 留痕）。
    """
    settings = get_settings()
    if not settings.auth_enabled:
        logger.warning(
            "platform_admin_guard_skipped | reason=auth_disabled | user=%s", principal.sub,
        )
        return principal
    if not principal.is_platform:
        logger.warning(
            "platform_admin_denied | user=%s | tenant=%s | role=%s",
            principal.sub, principal.tenant_id, principal.role,
        )
        await record_access_denied(
            principal, object_type="platform_admin_endpoint", detail="非平台身份访问 /api/admin/*",
        )
        raise ForbiddenError("该操作需要平台管理员权限")
    return principal


async def require_tenant_admin(
    principal: Principal = Depends(get_principal),  # noqa: B008 —— FastAPI 依赖注入惯用法
) -> Principal:
    """租户用户管理端点守卫（/api/tenant/users，MT-05 收口）。

    - ``AUTH_ENABLED=false``：直通放行 + WARNING（对齐 require_platform_admin 先例，
      开发/测试态不阻断；auth-off 下 principal.tenant_id=default_tenant_code，
      handler 据此收敛到默认租户）；
    - 平台身份（is_platform=TRUE）：守卫层放行（超管不受角色限制），业务 handler
      按平台超管口径处理（2026-10-25 裁定：GET 全租户账号视图，写路径显式定位租户）；
    - 租户身份：``role == tenant_admin`` 才放行；其余角色 403
      （G5：403 出口写 audit_logs(operation=tenant_access_denied) 留痕）。
      role claim 缺失时 get_principal 已回落 tenant_admin（软权限语义，
      对齐 AdminGuard 先例——claim 缺失放行、claim 显式非管理员才拒）。
    """
    settings = get_settings()
    if not settings.auth_enabled:
        logger.warning(
            "tenant_admin_guard_skipped | reason=auth_disabled | user=%s", principal.sub,
        )
        return principal
    if principal.is_platform:
        logger.info(
            "tenant_admin_guard_platform | user=%s | hint=admin_tenants_users", principal.sub,
        )
        return principal
    if principal.role != "tenant_admin":
        logger.warning(
            "tenant_admin_denied | user=%s | tenant=%s | role=%s",
            principal.sub, principal.tenant_id, principal.role,
        )
        await record_access_denied(
            principal, object_type="tenant_admin_endpoint", detail="非租户管理员访问用户管理端点",
        )
        raise ForbiddenError("该操作需要租户管理员权限")
    return principal


def require_menu(menu_key: str):
    """功能包校验依赖工厂（MT-02 / ADR-10 后端层）：未启用该菜单 → 403。

    - auth-off：直通放行（整体直通口径，开发/测试态零感知）；
    - 平台身份：直通（超级管理员不受功能包限制，MT-02 验收项）；
    - 租户身份：查 tenant_menu_packages（enabled=TRUE），无启用行 403 + WARNING 留痕；
      配置变更对租户下次请求生效（逐请求查询，无缓存）。
    """
    async def _guard(
        principal: Principal = Depends(get_principal),  # noqa: B008 —— FastAPI 依赖注入惯用法
        db: DbSession = None,  # type: ignore[assignment] —— 注解经模块 globals 解析为依赖
    ) -> Principal:
        if not get_settings().auth_enabled:
            return principal
        if principal.is_platform:
            return principal
        from app.models import TenantMenuPackage

        enabled = (
            await db.execute(
                select(TenantMenuPackage.package_id).where(
                    TenantMenuPackage.tenant_id == principal.tenant_id,
                    TenantMenuPackage.menu_key == menu_key,
                    TenantMenuPackage.enabled.is_(True),
                ).limit(1)
            )
        ).scalar_one_or_none()
        if enabled is None:
            logger.warning(
                "menu_package_denied | menu=%s | tenant=%s | user=%s",
                menu_key, principal.tenant_id, principal.sub,
            )
            await record_access_denied(
                principal, object_type="menu", object_id=menu_key,
                detail="租户未开通该功能包",
            )
            raise ForbiddenError(f"当前租户未开通该功能（{menu_key}）")
        return principal

    _guard.__name__ = f"require_menu_{menu_key.strip('/').replace('/', '_')}"
    return _guard


# ---------------------------------------------------------------------------
# G5：越权拦截审计写点（MT-07 审计延伸）
# ---------------------------------------------------------------------------
#: 同一 (operation, principal, object_type, object_id) 每分钟至多 1 条（防扫描刷表）
_ACCESS_DENIED_THROTTLE_SECONDS = 60.0
#: 节流表容量上限（MT-B2 G-07）：超限时窗口淘汰后仍按 FIFO 截断，防无界增长
_ACCESS_DENIED_MAX_KEYS = 2048
_access_denied_lock = threading.Lock()
_access_denied_recent: dict[tuple[str, str, str, str], float] = {}


async def record_access_denied(
    principal: Principal | None,
    *,
    operation: str = "tenant_access_denied",
    object_type: str,
    object_id: str = "",
    detail: str = "",
) -> bool:
    """越权拦截审计写点（MT-B2 G5）：403/404 出口写 ``audit_logs`` 留痕。

    - 仅 ``AUTH_ENABLED=true`` 写（auth-off 直通口径零副作用）；
    - ``object_id`` 只留 8 位前缀（details），不回显完整标识（防日志探测面）；
    - 进程内节流：同一 (operation, principal, object_type, object_id) 每分钟至多
      1 条；SaaS 演进项为 Redis 计数器（多实例部署时改为集中节流）；
    - **独立 session** 写入并立即 commit——请求 session 在异常路径会被
      ``get_session`` rollback，审计行必须先于 raise 持久化；
    - 写入失败 ERROR 留痕并返回 False（审计为旁路，不吞/不阻断业务异常）。

    Returns:
        是否实际写入（False = auth-off / 节流命中 / 写入失败）。
    """
    if not get_settings().auth_enabled:
        return False
    if principal is None or principal is _SYSTEM_PRINCIPAL or principal.is_platform:
        return False  # 平台身份被 403 只可能来自配置错误，属 admin_cross_tenant 语义，不在此写
    oid_prefix = (object_id or "")[:8]
    key = (operation, principal.sub, object_type, oid_prefix)
    now = time.monotonic()
    with _access_denied_lock:
        last = _access_denied_recent.get(key)
        if last is not None and now - last < _ACCESS_DENIED_THROTTLE_SECONDS:
            return False
        _access_denied_recent[key] = now
        # MT-B2 G-07：防无界增长——先淘汰窗口外条目；仍超容量按 FIFO 截断
        # （丢弃最早写入的键，仅影响节流命中判定，最多多写一条审计，不影响正确性）
        if len(_access_denied_recent) > _ACCESS_DENIED_MAX_KEYS:
            cutoff = now - _ACCESS_DENIED_THROTTLE_SECONDS
            for stale in [k for k, v in _access_denied_recent.items() if v < cutoff]:
                _access_denied_recent.pop(stale, None)
        while len(_access_denied_recent) > _ACCESS_DENIED_MAX_KEYS:
            oldest = next(iter(_access_denied_recent))
            _access_denied_recent.pop(oldest, None)

    from app.db import get_session_factory
    from app.models import AuditLog
    from app.utils.trace import get_trace_id, new_trace_id

    try:
        factory = get_session_factory()
        async with factory() as session:
            session.add(
                AuditLog(
                    audit_id=str(uuid.uuid4()),
                    tenant_id=principal.tenant_id,
                    operation=operation,
                    trigger_type="api",
                    operator_id=principal.sub,
                    result="failed",
                    error_message=(detail or None) and detail[:1000],
                    details={"object_type": object_type, "object_id_prefix": oid_prefix},
                    trace_id=get_trace_id() or new_trace_id(),
                )
            )
            await session.commit()
        logger.warning(
            "access_denied_audited | operation=%s | object_type=%s | object_id=%s | "
            "user=%s | tenant=%s",
            operation, object_type, oid_prefix or "-", principal.sub, principal.tenant_id,
        )
        return True
    except Exception:  # noqa: BLE001 —— 审计旁路：失败留痕不阻断业务 403/404
        logger.exception("access_denied_audit_write_failed | object_type=%s", object_type)
        return False


# ---------------------------------------------------------------------------
# 隔离 helper：查询过滤 / 写入注入（统一入口，禁止散落手写）
# ---------------------------------------------------------------------------
def apply_tenant_filter(
    stmt: Select | Update, model: Any, *, include_shared: bool = False
) -> Select | Update:
    """为查询/更新语句追加租户隔离过滤（ADR-9：一次租户等值过滤，无特殊分支）。

    支持 ``select()`` 与 ``update()`` 两种语句（QL-04 R-02：prompt_loads 会话释放
    等 update 写路径同样接过滤）；行更新场景不适用 include_shared（共享行不可被
    租户更新，调用方应传默认 False）。

    - auth-off 或上下文未设置：原样返回（整体直通，既有行为逐字节不变）；
    - auth-on + 租户身份：追加 ``model.tenant_id == 租户``；
      ``include_shared=True``（MT-04 混合归属表，如 templates）放宽为
      ``OR(tenant_id IS NULL, tenant_id == 租户)``——平台内置共享行全租户可读；
    - auth-on + 平台身份 / 系统作用域：不过滤（平台仅经 /api/admin/* 显式跨租户）；
    - auth-on + 上下文未设置：抛 :class:`TenantContextError`（禁止全表兜底）。
    """
    principal = current_principal()
    if principal is None:
        if get_settings().auth_enabled and not _is_system_scope():
            raise TenantContextError(
                f"租户上下文缺失：{getattr(model, '__tablename__', model)} 查询未带租户身份"
                "（AUTH_ENABLED=true 禁止全表兜底，详细设计 §2.15）"
            )
        return stmt
    if not get_settings().auth_enabled or principal.is_platform or _is_system_scope():
        return stmt
    if not hasattr(model, "tenant_id"):
        raise TenantContextError(
            f"模型 {getattr(model, '__name__', model)} 缺少 tenant_id 列，无法做租户隔离过滤"
        )
    if include_shared:
        return stmt.where(or_(model.tenant_id.is_(None), model.tenant_id == principal.tenant_id))
    return stmt.where(model.tenant_id == principal.tenant_id)


def current_tenant_id() -> str | None:
    """当前租户 ID（auth-off 直通时为默认租户；平台上下文返回 None）。"""
    principal = _active_principal()
    if principal is None:
        return None
    return principal.tenant_id


def tenant_values(model: Any) -> dict[str, Any]:
    """构造 ORM 写入路径的租户归属键值（``Model(..., **tenant_values(Model))``）。

    - auth-off 或上下文未设置：空 dict（不写列，行为与既有完全一致）；
    - auth-on + 租户身份：``{"tenant_id": 租户}``（写路径强制注入，ADR-9）；
    - auth-on + 平台身份：抛 40001——平台上下文不可直接创建租户业务对象
      （取简实现，跨租户数据操作须以目标租户身份经 /api/admin/* 显式进行）；
    - 模型无 tenant_id 列（批次 2 未跟进的表）：空 dict + DEBUG（不阻断）。
    """
    principal = current_principal()
    if principal is None:
        if get_settings().auth_enabled and not _is_system_scope():
            raise TenantContextError(
                f"租户上下文缺失：{getattr(model, '__name__', model)} 写入未带租户身份"
                "（AUTH_ENABLED=true 禁止静默兜底 default，详细设计 §2.15）"
            )
        return {}
    if not get_settings().auth_enabled or _is_system_scope():
        return {}
    if principal.is_platform:
        raise BadRequestError(
            "平台上下文不可直接创建租户业务对象：请以目标租户身份操作，"
            "或经 /api/admin/* 平台端点显式指定租户（MT-B1 裁定）"
        )
    if not hasattr(model, "tenant_id"):
        logger.debug("tenant_values_skip_no_column | model=%s", getattr(model, "__name__", model))
        return {}
    if not principal.tenant_id:
        raise TenantContextError(f"租户身份缺少 tenant_id：user={principal.sub}")
    return {"tenant_id": principal.tenant_id}


def ensure_tenant_owned_row(row: Any, *, what: str = "对象") -> None:
    """平台内置共享行（tenant_id NULL）写拦截（MT-B1 B1：模板精准填报基线不可被租户改写）。

    - auth-off / 系统作用域 / 平台身份 / 行缺 tenant_id 列：放行（与既有行为一致，
      平台内置数据由平台经自身通道维护）；
    - auth-on 租户身份 + 行 ``tenant_id IS NULL`` → 403「{what}只读」（响应 message
      说明只读语义）；行归属他租户不可能到达此处（读路径已过滤）。
    """
    principal = current_principal()
    if principal is None or not get_settings().auth_enabled or _is_system_scope():
        return
    if principal.is_platform or not hasattr(row, "tenant_id"):
        return
    if row.tenant_id is None:
        logger.warning(
            "platform_shared_row_write_denied | user=%s | tenant=%s | what=%s",
            principal.sub, principal.tenant_id, what,
        )
        raise ForbiddenError(f"{what}为平台内置共享数据，只读不可修改或删除")


async def require_owned_conversation(session: Any, session_id: str, user_id: str) -> Any:
    """跨路由复用的会话访问校验（MT-B1 S3/H7 提示词会话绑定等写入口统一收口）。

    - 租户过滤（apply_tenant_filter）：跨租户 id 直连按不存在处理 → 404「会话不存在」；
    - auth-on 时叠加归属校验（``Conversation.user_id``，与 agent.py C3/C4 G2 同口径），
      不匹配同文案 404，不泄露存在性；auth-off 仅存在性校验（整体直通口径）；
    - G5：两个 404 出口均写 audit_logs(operation=tenant_access_denied) 留痕
      （auth-on 才写，节流见 :func:`record_access_denied`）。

    Returns:
        通过校验的 :class:`Conversation` 行。
    """
    from app.constants import ErrorCode
    from app.models import Conversation

    principal = current_principal()
    stmt = apply_tenant_filter(
        select(Conversation).where(Conversation.session_id == session_id), Conversation,
    )
    row = (await session.execute(stmt)).scalar_one_or_none()
    if row is None:
        await record_access_denied(
            principal, object_type="conversation", object_id=session_id,
            detail="跨租户/不存在会话访问被拒",
        )
        raise NotFoundError(f"会话不存在：{session_id}", code=ErrorCode.NOT_FOUND)
    if get_settings().auth_enabled and row.user_id != user_id:
        logger.warning(
            "session_ownership_denied | session=%s | owner=%s | requester=%s",
            session_id, row.user_id, user_id,
        )
        await record_access_denied(
            principal, object_type="conversation", object_id=session_id,
            detail="非属主会话访问被拒",
        )
        raise NotFoundError(f"会话不存在：{session_id}", code=ErrorCode.NOT_FOUND)
    return row
