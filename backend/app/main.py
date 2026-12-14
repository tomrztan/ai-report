# -*- coding: utf-8 -*-
"""应用入口（FastAPI）。

启动：``uvicorn app.main:app --reload --port 8000``
文档：``http://localhost:8000/docs``（OpenAPI）
"""

from __future__ import annotations

import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.middleware import TraceContextMiddleware, register_exception_handlers, register_lifecycle
from app.api.router import api_router, public_router
from app.config import get_settings
from app.utils.logging import configure_logging, get_logger

logger = get_logger(__name__)

#: 默认跨域白名单（S6：显式来源，替代 ``*``）
DEFAULT_CORS_ORIGINS = ["http://localhost:5173"]


def _cors_policy(settings) -> tuple[list[str], bool]:  # noqa: ANN001 - pydantic Settings
    """计算 CORS 策略：默认显式白名单；通配仅在 DEBUG=true 时允许且不携带凭证。"""
    if "*" in settings.cors_origins:
        if settings.debug:
            logger.warning("cors_wildcard_enabled_debug_only | allow_credentials=false")
            return ["*"], False
        logger.warning("cors_wildcard_ignored_use_explicit_origins | fallback=%s", DEFAULT_CORS_ORIGINS)
        return list(DEFAULT_CORS_ORIGINS), True
    origins = [origin for origin in settings.cors_origins if origin and origin != "*"]
    return (origins or list(DEFAULT_CORS_ORIGINS)), True


def create_app() -> FastAPI:
    """应用工厂。"""
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    for directory in (settings.data_dir, settings.upload_dir, settings.report_dir):
        os.makedirs(directory, exist_ok=True)

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "职业卫生智能管理系统后端（P0）：对话式 Agent 表单填报 / 报告生成 / 置信度分级审核。\n\n"
            "契约基线：docs/API契约-P0.md（70 个 P0 接口）；表结构基线：backend/sql/schema.sql。"
        ),
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )
    allow_origins, allow_credentials = _cors_policy(settings)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allow_origins,
        allow_credentials=allow_credentials,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Trace-Id", "X-Idempotency-Key", "X-Renderer"],
    )
    app.add_middleware(TraceContextMiddleware)
    register_exception_handlers(app)
    register_lifecycle(app)
    app.include_router(api_router)
    app.include_router(public_router)  # /health、/metrics 匿名白名单（S4）
    logger.info(
        "application_created | version=%s | auth_enabled=%s | cors_origins=%s",
        settings.app_version, settings.auth_enabled, allow_origins,
    )
    return app


app = create_app()
