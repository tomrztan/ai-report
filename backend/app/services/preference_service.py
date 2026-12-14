# -*- coding: utf-8 -*-
"""用户偏好服务（AG-09 / M1 / M2，upsert）。"""

from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.core.tenant import apply_tenant_filter, tenant_values
from app.models import UserPreference
from app.utils.logging import get_logger, log_calls

logger = get_logger(__name__)


@log_calls
async def get_preferences(session: AsyncSession, user_id: str) -> dict[str, Any]:
    """获取用户偏好（M1），不存在时返回默认值（不报 404，便于前端首次进入）。

    MT-B2：偏好按租户隔离（auth-off 直通不变；auth-on 严格本租户行）。
    """
    row = (
        await session.execute(
            apply_tenant_filter(
                select(UserPreference).where(UserPreference.user_id == user_id), UserPreference,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        logger.debug("preferences_default_returned | user_id=%s", user_id)
        return {"user_id": user_id, "preferences_json": {}, "default_template_id": None, "updated_at": None}
    return {
        "user_id": row.user_id,
        "preferences_json": row.preferences_json or {},
        "default_template_id": row.default_template_id,
        "updated_at": row.updated_at,
    }


@log_calls
async def upsert_preferences(
    session: AsyncSession,
    *,
    user_id: str,
    preferences_json: Optional[dict[str, Any]] = None,
    default_template_id: Optional[str] = None,
) -> dict[str, Any]:
    """更新用户偏好（M2 upsert；MT-B2：查找限定本租户行，新建注入租户归属）。"""
    row = (
        await session.execute(
            apply_tenant_filter(
                select(UserPreference).where(UserPreference.user_id == user_id), UserPreference,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = UserPreference(**tenant_values(UserPreference), user_id=user_id,
                             preferences_json=preferences_json or {},
                             default_template_id=default_template_id)
        session.add(row)
    else:
        if preferences_json is not None:
            merged = dict(row.preferences_json or {})
            merged.update(preferences_json)
            row.preferences_json = merged
        if default_template_id is not None:
            row.default_template_id = default_template_id
    await session.flush()
    # UPDATE 后 updated_at 由 DB 生成（onupdate=func.now()）并被标记过期；
    # 异步会话中直接读取会走同步懒加载（MissingGreenlet → 500），必须先 refresh
    await session.refresh(row)
    logger.info("preferences_upserted | user_id=%s", user_id)
    return {
        "user_id": row.user_id,
        "preferences_json": row.preferences_json or {},
        "default_template_id": row.default_template_id,
        "updated_at": row.updated_at,
    }


async def require_preferences(session: AsyncSession, user_id: str) -> UserPreference:
    """存在性校验版本（供内部使用；MT-B2：租户过滤）。"""
    row = (
        await session.execute(
            apply_tenant_filter(
                select(UserPreference).where(UserPreference.user_id == user_id), UserPreference,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"用户偏好不存在：{user_id}")
    return row
