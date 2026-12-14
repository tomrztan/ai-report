# -*- coding: utf-8 -*-
"""当前身份接口（MT-B1）：GET /api/me/menu（租户菜单功能包清单，ADR-10）。

- 平台身份 / auth-off 直通：返回全部已知菜单 key（超级管理员不受功能包限制）；
- 租户身份：返回 tenant_menu_packages 中 enabled=TRUE 的 menu_key 清单；
  未配置任何功能包的租户返回空清单（ADR-10 默认拒绝：前端不渲染任何菜单、
  后端 require_menu 全部 403，须由超级管理员分配功能包后开放）。

另含 ``GET /api/me/menu-probe`` 样例路由：以 ``/annotations`` 为守卫对象验证
``require_menu`` 端点级强校验行为（MT-B1 验收项；生产路由组挂载在批次 2 跟进）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import DbSession
from app.config import get_settings
from app.core.tenant import Principal, get_principal, require_menu
from app.schemas.common import UnifiedResponse
from app.schemas.tenant import MeMenuData
from app.utils.logging import get_logger
from sqlalchemy import select

logger = get_logger(__name__)

router = APIRouter(prefix="/api/me", tags=["me"])

#: 平台保留 key（仅超级管理员导航，不参与租户功能包分配；与迁移 SQL 注释一致）
PLATFORM_RESERVED_MENU_KEYS: list[str] = ["/admin/tenants"]

#: 租户可分配菜单 key 全集（对照前端 navItems 与迁移 SQL tenant_menu_packages.menu_key 注释）
KNOWN_MENU_KEYS: list[str] = [
    "/agent/chat",      # 智能填报
    "/tasks",           # 检测任务
    "/materials",       # 资料处理
    "/reports",         # 报告管理
    "/audits",          # 置信度审核
    "/prompts",         # 提示词版本
    "/standards",       # 知识库
    "/semantic",        # 语义坐标系
    "/memory",          # 上下文记忆
    "/annotations",     # 标注管理
    "/compliance",      # 合规检查
    "/agencies",        # 机构资质
    "/templates",       # 模板管理
    "/optimization",    # 模型优化
    "/logs",            # 系统日志
]


@router.get("/menu", response_model=UnifiedResponse, summary="MT-02 当前身份可用菜单清单")
async def my_menu(session: DbSession, principal: Principal = Depends(get_principal)) -> dict:
    """返回当前身份可用菜单 key 列表（前端动态渲染导航的数据源）。

    - auth-off 直通 / 平台身份：全部 ``KNOWN_MENU_KEYS`` + 平台保留 key；
    - 租户身份：本租户 enabled=TRUE 的 menu_key（未配置返回空清单，默认拒绝）。
    """
    from app.models import TenantMenuPackage

    settings_enabled = get_settings().auth_enabled
    if not settings_enabled or principal.is_platform:
        menu_keys = KNOWN_MENU_KEYS + PLATFORM_RESERVED_MENU_KEYS
        if settings_enabled:
            logger.info("me_menu_platform_full | user=%s", principal.sub)
        data = MeMenuData(
            tenant_id=principal.tenant_id, is_platform=principal.is_platform, menu_keys=menu_keys,
        )
        return {"code": 0, "message": "success", "data": data.model_dump()}

    rows = (
        await session.execute(
            select(TenantMenuPackage.menu_key).where(
                TenantMenuPackage.tenant_id == principal.tenant_id,
                TenantMenuPackage.enabled.is_(True),
            )
        )
    ).scalars().all()
    menu_keys = sorted(set(rows) & set(KNOWN_MENU_KEYS))
    logger.info(
        "me_menu_tenant | tenant=%s | user=%s | menus=%d", principal.tenant_id, principal.sub, len(menu_keys),
    )
    data = MeMenuData(tenant_id=principal.tenant_id, is_platform=False, menu_keys=menu_keys)
    return {"code": 0, "message": "success", "data": data.model_dump()}


@router.get(
    "/menu-probe",
    dependencies=[Depends(require_menu("/annotations"))],
    response_model=UnifiedResponse,
    summary="MT-02 require_menu 样例守卫路由（/annotations 功能包探测）",
)
async def menu_probe(principal: Principal = Depends(get_principal)) -> dict:
    """``require_menu`` 端点级强校验样例：租户未启用 /annotations 时 403。

    生产路由组的功能包挂载在批次 2 跟进（本路由为 MT-B1 验收锚点）。
    """
    return {
        "code": 0,
        "message": "success",
        "data": {"menu_key": "/annotations", "tenant_id": principal.tenant_id, "allowed": True},
    }
