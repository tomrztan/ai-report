# -*- coding: utf-8 -*-
"""路由依赖：数据库会话、当前用户、分页参数、multipart 文件提取、管理端点权限软校验。"""

from __future__ import annotations

from typing import Annotated, List

from fastapi import Depends, Query, Request, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.core.security import get_current_user
from app.db import get_session
from app.utils.logging import get_logger
from app.utils.pagination import normalize_page

logger = get_logger(__name__)

DbSession = Annotated[AsyncSession, Depends(get_session)]
CurrentUser = Annotated[str, Depends(get_current_user)]

#: 契约（B1/I2）与前端 FormData 使用的字段名集合（数组惯例后缀 ``[]``）
UPLOAD_FIELD_NAMES = ("files", "files[]")


async def extract_upload_files(request: Request) -> List[UploadFile]:
    """从 multipart 请求提取文件列表，兼容 ``files[]`` 与 ``files`` 两种字段名。

    契约 §B1/§I2 与前端 ``api/material.ts`` / ``api/standard.ts`` 均以 ``files[]``
    追加文件；而 FastAPI 声明式参数 ``List[UploadFile] = File(...)`` 会按**参数名**
    ``files`` 精确匹配表单字段，字段名不一致时直接 422（集成验证项 INT-01）。
    故这里显式读取表单并兼容两种命名（代价仅为 OpenAPI 不再展示该文件字段）。

    类型判断同时兼容 fastapi 与 starlette 两个 UploadFile 类：新版 FastAPI（≥0.121
    配合 starlette 1.x）中 ``request.form()`` 产出 ``starlette.datastructures.UploadFile``，
    与 ``fastapi.UploadFile`` 不再是同一类，仅判后者会导致所有上传被误判为空（40001）。
    """
    form = await request.form()
    return [
        value
        for key, value in form.multi_items()
        if key in UPLOAD_FIELD_NAMES and isinstance(value, (UploadFile, StarletteUploadFile))
    ]


def page_params(
    page: Annotated[int, Query(ge=1, description="页码，从 1 开始")] = 1,
    page_size: Annotated[int, Query(ge=1, le=100, description="每页条数，最大 100")] = 20,
) -> tuple[int, int]:
    """分页参数（契约 §1.3，自动规范化）。"""
    return normalize_page(page, page_size)


PageParams = Annotated[tuple[int, int], Depends(page_params)]


async def soft_admin_guard(
    request: Request,
    user: str = Depends(get_current_user),
) -> str:
    """P1 管理端点权限**软校验**（契约 §4.4-7：P0 未引入 RBAC，不破坏既有行为）。

    规则：JWT 携带 ``role`` claim 时，要求 ``role=admin``（否则 40301）；
    claim 缺失 / 鉴权关闭 / 解析失败时**放行**并记录 WARNING（可审计、可后续收紧）。
    """
    from app.config import get_settings
    from app.core.errors import ForbiddenError
    from app.core.security import decode_token

    settings = get_settings()
    header = request.headers.get("authorization") or ""
    if not settings.auth_enabled or not header.lower().startswith("bearer "):
        logger.warning("soft_admin_guard_skipped | user=%s | reason=auth_disabled_or_no_bearer", user)
        return user
    try:
        payload = decode_token(header.split(" ", 1)[1].strip())
    except Exception as exc:  # noqa: BLE001 - 解析失败按缺失处理（放行 + 告警）
        logger.warning("soft_admin_guard_skipped | user=%s | reason=token_decode_failed | error=%s", user, exc)
        return user
    role = str(payload.get("role") or "").strip().lower()
    if not role:
        logger.warning("soft_admin_guard_role_missing | user=%s | allowed=true", user)
        return user
    if role != "admin":
        raise ForbiddenError("该操作需要管理员权限（role=admin）")
    return user


AdminGuard = Annotated[str, Depends(soft_admin_guard)]
