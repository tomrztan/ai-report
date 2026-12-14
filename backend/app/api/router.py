# -*- coding: utf-8 -*-
"""路由聚合（P0 70 接口 + P1 53 接口按契约分组挂载）。

鉴权（S4）：``api_router`` 挂载 router 级鉴权依赖，消除匿名读写；
``/health`` 与 ``/metrics`` 属监控探针白名单，经 ``public_router`` 匿名挂载。

路由顺序敏感项（通配路由抢先匹配）：
- ``feedback``（S1~S5，前缀 /api/audits）必须先于 ``audits`` 注册；
- ``standard_limits`` 相关路由（N1~N4）写在 ``standards.py`` 内 /{standard_id} 之前。
"""

from fastapi import APIRouter, Depends

from app.api.routes import (
    admin,
    agent,
    annotations,
    audits,
    auth,
    compliance,
    credentials,
    detection_tasks,
    feedback,
    logs,
    materials,
    me,
    memory,
    models_optimization,
    ops,
    prompts,
    report_charts,
    reports,
    semantic,
    standards,
    template_versions,
    templates,
    tenant_users,
)
from app.core.security import get_current_user
from app.core.tenant import get_principal

# MT-B1：get_principal 与 get_current_user 同源解析（FastAPI 依赖缓存去重），
# 为全部业务路由写入 tenant_context（隔离过滤 helper 的上下文来源）
api_router = APIRouter(dependencies=[Depends(get_current_user), Depends(get_principal)])
api_router.include_router(detection_tasks.router)     # A1~A5
api_router.include_router(materials.router)           # B1~B5
api_router.include_router(agent.router)               # C1~C6（会话与对话）
api_router.include_router(agent.ai_results_router)    # C7/C8（/api/ai-results）
api_router.include_router(templates.router)           # D1~D12 + P1 乐观锁/版本快照
api_router.include_router(template_versions.router)   # O1~O4（RT-03/04 模板版本）
api_router.include_router(reports.router)             # E1~E6（RO-01/02/03）
api_router.include_router(report_charts.router)       # P1~P5（RO-03 图表）
api_router.include_router(feedback.router)            # S1~S5（CF-04，须先于 audits 注册）
api_router.include_router(audits.router)              # G1~G4
api_router.include_router(compliance.router)          # Q1~Q8（GC-01/02/03/04）
api_router.include_router(prompts.router)             # H1~H8
api_router.include_router(standards.router)           # I1~I6 + N1~N4（DR-05）
api_router.include_router(annotations.router)         # J1~J6 + R1~R3（AN-04）
api_router.include_router(models_optimization.router) # S6~S12（CF-05）
api_router.include_router(credentials.router)         # T1~T17（SP-01/02/03）
api_router.include_router(logs.router)                # K1~K5（MT-B2 挂 require_menu("/logs")）
api_router.include_router(logs.preferences_router)    # M1/M2 用户偏好（不受 /logs 菜单门控）
api_router.include_router(semantic.router)            # SC-01~SC-22（语义坐标系，阶段 2）
api_router.include_router(memory.router)              # MC-01~MC-06（上下文记忆，阶段 2）
api_router.include_router(me.router)                  # /api/me/menu + require_menu 样例（MT-B1）
api_router.include_router(admin.router)               # /api/admin/tenants（MT-B1 平台端点）
api_router.include_router(tenant_users.router)        # /api/tenant/users（MT-05 收口 租户管理员视角）

# 监控探针白名单（无需认证）
public_router = APIRouter()
public_router.include_router(ops.router)              # L1 /health、L2 /metrics
# 登录端点必须匿名可达（鉴权前置）；auth-off 直通形态下同样可用
public_router.include_router(auth.router)             # POST /api/auth/login（MT-B1）

__all__ = ["api_router", "public_router"]
