# -*- coding: utf-8 -*-
"""提示词版本管理接口（H1~H8，PV-01~07）。

MT-02 功能包门控：本路由组挂 ``require_menu("/prompts")``（未分配「提示词版本」
功能包的租户一律 403）。**既定语义**：H7 加载提示词版本到会话（S3 提示词会话
绑定）在本路由组内，功能包未开通时 H7 同样不可用——租户须分配 /prompts 功能包
后才能使用会话级提示词锁定；填报链路的解析链（会话锁定 → 类别最新 active →
代码默认）不受影响，auth-off 直通、平台身份不受限。
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query

from app.api.deps import CurrentUser, DbSession, PageParams
from app.core.tenant import require_menu, require_owned_conversation
from app.schemas.gov import PromptCreateRequest, PromptLoadRequest, PromptRollbackRequest, PromptUpdateRequest
from app.services import prompt_service
from app.utils.pagination import build_page_data
from app.models import Prompt

router = APIRouter(
    prefix="/api/prompts", tags=["prompts"],
    dependencies=[Depends(require_menu("/prompts"))],  # MT-02 功能包门控（H7 随组）
)


def _summary(row: Prompt) -> dict:
    return {
        "prompt_id": row.prompt_id,
        "name": row.name,
        "category": row.category,
        "current_version": row.current_version,
        "description": row.description,
        "updated_at": row.updated_at,
    }


@router.get("", summary="H1 提示词分页列表")
async def list_prompts(
    session: DbSession,
    page: PageParams,
    category: Optional[str] = Query(default=None),
    keyword: Optional[str] = Query(default=None, description="名称模糊匹配"),
) -> dict:
    """提示词分页列表（PV-07）。

    MT-B2 S-02：统一走 service（混合归属过滤——本租户自建 + 平台内置基线可见，
    其他租户私有提示词不出现在列表；原路由内直连 select 绕过了租户过滤，收敛）。
    """
    rows, total = await prompt_service.list_prompts(
        session, category=category, keyword=keyword, page=page[0], page_size=page[1],
    )
    return {"code": 0, "message": "success", "data": build_page_data([_summary(r) for r in rows], page[0], page[1], total)}


@router.post("", summary="H3 创建提示词（自动建 v1.0.0）")
async def create_prompt(payload: PromptCreateRequest, session: DbSession, user: CurrentUser) -> dict:
    """创建提示词并自动建立 v1.0.0 版本（PV-01/PV-02）。"""
    prompt, version = await prompt_service.create_prompt(
        session, name=payload.name, category=payload.category, content=payload.content,
        description=payload.description, created_by=user,
    )
    await session.commit()
    return {
        "code": 0,
        "message": "success",
        "data": {
            "prompt_id": prompt.prompt_id,
            "current_version": prompt.current_version,
            "version_id": version.version_id,
        },
    }


@router.get("/{prompt_id}", summary="H2 提示词详情（含当前版本内容）")
async def get_prompt(prompt_id: str, session: DbSession) -> dict:
    """提示词详情（含当前版本内容，PV-07）。"""
    prompt = await prompt_service.get_prompt(session, prompt_id)
    return {
        "code": 0,
        "message": "success",
        "data": {**_summary(prompt), "content": prompt.content, "created_by": prompt.created_by,
                 "created_at": prompt.created_at},
    }


@router.put("/{prompt_id}", summary="H4 保存修改（自动新建版本）")
async def update_prompt(prompt_id: str, payload: PromptUpdateRequest, session: DbSession) -> dict:
    """保存修改（PV-02 保存即建版）：内容未变化返回 40901。"""
    prompt, version = await prompt_service.update_prompt(
        session, prompt_id, content=payload.content, changelog=payload.changelog,
        name=payload.name, description=payload.description,
    )
    await session.commit()
    return {
        "code": 0,
        "message": "success",
        "data": {
            "prompt_id": prompt.prompt_id,
            "current_version": prompt.current_version,
            "version_id": version.version_id,
        },
    }


@router.get("/{prompt_id}/versions", summary="H5 版本历史列表")
async def list_versions(prompt_id: str, session: DbSession) -> dict:
    """版本历史（PV-03，版本倒序）。"""
    rows = await prompt_service.list_versions(session, prompt_id)
    items = [
        {
            "version_id": row.version_id,
            "version": row.version,
            "changelog": row.changelog,
            "is_active": row.is_active,
            "created_at": row.created_at,
        }
        for row in rows
    ]
    # DEFECT-016：契约 §1.3 完整分页结构
    return {"code": 0, "message": "success",
            "data": build_page_data(items, 1, len(items) or 1, len(items))}


@router.get("/{prompt_id}/versions/{version}", summary="H6 指定版本内容")
async def get_version(prompt_id: str, version: str, session: DbSession) -> dict:
    """查看指定版本内容（PV-03）。"""
    row = await prompt_service.get_version(session, prompt_id, version)
    return {
        "code": 0,
        "message": "success",
        "data": {"version_id": row.version_id, "version": row.version, "content": row.content,
                 "changelog": row.changelog, "is_active": row.is_active, "created_at": row.created_at},
    }


@router.post("/{prompt_id}/versions/{version}/load", summary="H7 加载指定版本到会话（锁定）")
async def load_version(
    prompt_id: str, version: str, payload: PromptLoadRequest, session: DbSession, user: CurrentUser
) -> dict:
    """加载指定版本到会话（PV-04/PV-06：加载即锁定，会话期间不变）。

    MT-B1 S3：先经会话租户过滤 + 归属校验（与 agent.py C3/C4 G2 同口径），
    跨租户向他租户会话写入提示词绑定 → 404「会话不存在」（不泄露存在性）。
    """
    await require_owned_conversation(session, payload.session_id, user)
    result = await prompt_service.load_version_to_session(session, prompt_id, version, payload.session_id)
    await session.commit()
    return {"code": 0, "message": "success", "data": result}


@router.post("/{prompt_id}/rollback", summary="H8 回滚到指定版本（以新版本生效）")
async def rollback_prompt(prompt_id: str, payload: PromptRollbackRequest, session: DbSession) -> dict:
    """回滚到指定版本（PV-05：历史不删除，is_active 迁移到新版本）。"""
    result = await prompt_service.rollback_prompt(session, prompt_id, payload.version)
    await session.commit()
    return {"code": 0, "message": "success", "data": result}
