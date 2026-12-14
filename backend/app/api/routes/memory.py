# -*- coding: utf-8 -*-
"""上下文记忆管理接口（智能体架构对齐阶段 2，MC-01~MC-06，契约见 docs/API契约-语义记忆.md）。

既有 M1/M2（``GET/PUT /api/preferences``）保持不变；本路由提供跨会话记忆的
维护视图（总览/交互摘要/任务状态）与偏好语句提取（确定性规则，零 LLM 开销）。

权限口径（对齐 P1 管理端点软权限先例 S5~S12/T1~T17）：记忆为用户个人上下文，
跨用户查看/删除/写入属管理性质操作——全部端点挂 ``AdminGuard`` 软校验
（JWT 带 role claim 时要求 admin；鉴权关闭/claim 缺失放行 + WARNING 可审计）；
路由级 ``get_current_user``（api_router 挂载）保证 ``AUTH_ENABLED=true`` 时强制认证。
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.api.deps import AdminGuard, DbSession, PageParams
from app.core.tenant import require_menu
from app.services import memory_context_service as mcs

router = APIRouter(
    prefix="/api/memory", tags=["memory"],
    dependencies=[Depends(require_menu("/memory"))],  # MT-B2 功能包门控
)


class PreferenceExtractRequest(BaseModel):
    """MC-06 偏好语句提取（规则式）。"""

    user_id: str
    text: str = Field(..., max_length=8000)
    apply: bool = Field(default=False, description="true 时把提取结果并入用户偏好")


def _ok(data: object) -> dict:
    return {"code": 0, "message": "success", "data": data}


@router.get("/users", summary="MC-07 记忆用户 ID 候选建议（下拉模糊匹配）")
async def suggest_memory_users(
    session: DbSession,
    admin: AdminGuard,
    keyword: Optional[str] = Query(default=None, max_length=64, description="user_id 模糊匹配"),
    limit: int = Query(default=20, ge=1, le=50),
) -> dict:
    """交互历史/任务状态/偏好筛选的 user_id 下拉候选（两表去重并集，按值排序）。

    来源为本地小数据集，前端用本地模糊过滤即可；keyword 仍由服务端过滤兜底。
    """
    from sqlalchemy import select

    from app.core.tenant import apply_tenant_filter
    from app.models import MemoryInteraction, MemoryTaskState

    # MT-B2 G-10：候选只来自本租户记忆行（跨租户 user_id 不出现在下拉，
    # 防租户用户清单探测；auth-off 直通行为不变）
    rows_interactions = (
        await session.execute(
            apply_tenant_filter(
                select(MemoryInteraction.user_id).distinct(), MemoryInteraction,
            )
        )
    ).scalars().all()
    rows_states = (
        await session.execute(
            apply_tenant_filter(select(MemoryTaskState.user_id).distinct(), MemoryTaskState)
        )
    ).scalars().all()
    merged = sorted({str(row) for row in (*rows_interactions, *rows_states) if row})
    if keyword:
        merged = [item for item in merged if keyword in item]
    return _ok({"items": merged[:limit]})


@router.get("/overview", summary="MC-01 记忆总览（偏好+最近交互+任务状态，observe 同源视图）")
async def memory_overview(session: DbSession, admin: AdminGuard,
                          user_id: Optional[str] = Query(default=None)) -> dict:
    """未显式指定 user_id 时取当前管理员用户（AdminGuard 软校验见模块 docstring）。"""
    target = user_id or admin
    return _ok(await mcs.memory_overview(session, user_id=target))


@router.get("/interactions", summary="MC-02 交互摘要分页列表")
async def list_interactions(
    session: DbSession,
    page: PageParams,
    admin: AdminGuard,
    user_id: Optional[str] = Query(default=None),
) -> dict:
    return _ok(await mcs.list_interactions(session, user_id=user_id,
                                           page=page[0], page_size=page[1]))


@router.delete("/interactions/{interaction_id}", summary="MC-03 删除交互摘要")
async def delete_interaction(interaction_id: str, session: DbSession, admin: AdminGuard) -> dict:
    data = await mcs.delete_interaction(session, interaction_id)
    await session.commit()
    return _ok(data)


@router.get("/task-states", summary="MC-04 任务状态分页列表")
async def list_task_states(
    session: DbSession,
    page: PageParams,
    admin: AdminGuard,
    user_id: Optional[str] = Query(default=None),
) -> dict:
    return _ok(await mcs.list_task_states(session, user_id=user_id,
                                          page=page[0], page_size=page[1]))


@router.delete("/task-states/{state_id}", summary="MC-05 删除任务状态")
async def delete_task_state(state_id: str, session: DbSession, admin: AdminGuard) -> dict:
    data = await mcs.delete_task_state(session, state_id)
    await session.commit()
    return _ok(data)


@router.post("/preferences/extract", summary="MC-06 规则式提取「记住…」偏好语句（零 LLM 开销）")
async def extract_preferences(payload: PreferenceExtractRequest, session: DbSession,
                              admin: AdminGuard) -> dict:
    extracted = mcs.extract_preference_facts(payload.text)
    applied = False
    if payload.apply and extracted:
        await mcs.apply_preference_facts(session, user_id=payload.user_id, facts=extracted)
        applied = True
        await session.commit()
    return _ok({"extracted": extracted, "applied": applied})
