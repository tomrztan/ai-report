# -*- coding: utf-8 -*-
"""中间件与全局异常处理：trace_id 贯穿、统一响应包、访问日志、幂等键记录。

强制约束：
- 请求可携带 ``X-Trace-Id``，未携带时服务端生成，**所有响应回写 ``X-Trace-Id``**；
- 所有异常（业务异常 / 校验异常 / 未捕获异常）统一转为 ``{code, message, data}``；
- ``Idempotency-Key`` P0 仅记录（响应头回显），不强制去重。
"""

from __future__ import annotations

import time
from contextvars import Token
from typing import Any, Awaitable, Callable, Optional

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from app.constants import ErrorCode, HTTPStatus
from app.core.errors import AppException
from app.core.llm_override import (
    reset_llm_key_override,
    sanitize_llm_key_header,
    set_llm_key_override,
)
from app.core.metrics import registry
from app.utils.logging import get_logger
from app.utils.masking import mask_text
from app.utils.trace import get_trace_id, new_trace_id, reset_trace_id, set_trace_id

logger = get_logger(__name__)


class TraceContextMiddleware(BaseHTTPMiddleware):
    """trace_id 中间件：ContextVar 注入 + 响应头回写 + 访问日志 + 指标。"""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        incoming = request.headers.get("X-Trace-Id") or new_trace_id()
        token = set_trace_id(incoming)
        request.state.trace_id = incoming
        idempotency_key = request.headers.get("Idempotency-Key")
        started = time.perf_counter()
        # LLM 密钥按请求覆盖（桌面端自有 Key）：只入 ContextVar，不落任何日志
        key_header = sanitize_llm_key_header(request.headers.get("X-LLM-API-KEY"))
        key_token: Optional[Token[str]] = set_llm_key_override(key_header) if key_header else None
        if key_header:
            logger.info("llm_key_override | path=%s | override=true", request.url.path)
        try:
            response = await call_next(request)
        except Exception:
            logger.exception("unhandled_exception | path=%s | method=%s", request.url.path, request.method)
            raise
        finally:
            duration_ms = (time.perf_counter() - started) * 1000
            if key_token is not None:
                reset_llm_key_override(key_token)
        response.headers["X-Trace-Id"] = incoming
        if idempotency_key:
            response.headers["X-Idempotency-Key"] = idempotency_key
        logger.info(
            "http_access | method=%s | path=%s | status=%s | duration_ms=%.1f",
            request.method, request.url.path, response.status_code, duration_ms,
        )
        registry.inc("http_requests_total", {"path": request.url.path, "method": request.method})
        reset_trace_id(token)
        return response


def _fail(
    code: int, message: str, data: Any = None, status: int = 400,
    extra_headers: Optional[dict[str, str]] = None,
) -> JSONResponse:
    trace_id = get_trace_id()
    headers = {"X-Trace-Id": trace_id} if trace_id else None
    if extra_headers:
        headers = {**(headers or {}), **extra_headers}
    return JSONResponse(
        status_code=status,
        content={"code": int(code), "message": message, "data": data},
        headers=headers,
    )


def register_exception_handlers(app: FastAPI) -> None:
    """注册全局异常处理器（业务异常 / 请求校验异常 / HTTP 异常 / 兜底异常）。"""

    @app.exception_handler(AppException)
    async def _app_exception_handler(request: Request, exc: AppException) -> JSONResponse:
        logger.warning("app_exception | code=%s | message=%s | path=%s", exc.code, exc.message, request.url.path)
        registry.inc("app_exceptions_total", {"code": str(exc.code)})
        # SUG-15：业务异常可携带附加响应头（如 429 Retry-After）随统一响应包一并返回
        return _fail(exc.code, exc.message, exc.data, exc.http_status, extra_headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {"field": ".".join(str(part) for part in item.get("loc", [])[1:]) or "body",
             "message": str(item.get("msg", "校验失败"))}
            for item in exc.errors()
        ]
        logger.warning("request_validation_failed | path=%s | errors=%s", request.url.path, errors)
        return _fail(ErrorCode.BAD_REQUEST, "参数错误", {"errors": errors}, int(HTTPStatus.BAD_REQUEST))

    @app.exception_handler(StarletteHTTPException)
    async def _http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        """404/405 等 HTTP 异常同样返回统一响应包（DEFECT-003）。"""
        code_map = {
            404: ErrorCode.NOT_FOUND,
            405: ErrorCode.CONFLICT,
            401: ErrorCode.UNAUTHORIZED,
            403: ErrorCode.FORBIDDEN,
        }
        code = code_map.get(exc.status_code, ErrorCode.BAD_REQUEST)
        message = "资源不存在" if exc.status_code == 404 else (
            "请求方法不允许" if exc.status_code == 405 else (str(exc.detail) or "请求失败")
        )
        logger.info("http_exception | status=%s | path=%s", exc.status_code, request.url.path)
        return _fail(code, message, {"status": exc.status_code}, exc.status_code)

    @app.exception_handler(Exception)
    async def _unhandled_handler(request: Request, exc: Exception) -> JSONResponse:
        # G8：对外固定文案，避免泄露 SQL/路径/内部细节（detail 仅写入日志）
        logger.exception("internal_error | path=%s | error=%s", request.url.path, mask_text(str(exc)))
        return _fail(ErrorCode.INTERNAL_ERROR, "内部错误", None, int(HTTPStatus.INTERNAL_ERROR))


def register_lifecycle(app: FastAPI) -> None:
    """注册应用启动 / 关闭钩子（建表、向量库预热、定时任务、连接释放）。"""

    @app.on_event("startup")
    async def _startup() -> None:
        from app.config import get_settings
        from app.db import init_database
        from app.utils.logging import configure_logging

        settings = get_settings()
        configure_logging(settings.log_level, settings.log_json)
        logger.info("application_starting | version=%s | llm_mode=%s", settings.app_version,
                    "mock" if settings.use_mock_llm else "remote")
        try:
            await init_database()
        except Exception as exc:  # noqa: BLE001 - 启动失败需显式暴露
            logger.exception("database_init_failed | error=%s", exc)
            raise
        try:
            # seeds 为 backend 顶层包（与 app/ 平级，Docker WORKDIR=/app 同样成立），
            # 不能写成 app.seeds（否则启动种子静默失败：seed_failed | No module named 'app.seeds'）
            from seeds.runner import seed_all

            await seed_all()
        except Exception as exc:  # noqa: BLE001 - 种子数据失败不阻断启动
            logger.error("seed_failed | error=%s", exc)
        try:
            from app.core.vector_store import get_vector_store

            logger.info("vector_store_mode | mode=%s", get_vector_store().mode)
        except Exception as exc:  # noqa: BLE001
            logger.warning("vector_store_init_failed | error=%s", exc)
        # LLM 调用日志观察者（每次 LLM 调用写 llm_api_logs，请求脱敏/响应截断）
        try:
            from app.core.llm_client import get_llm_client
            from app.services.llm_log_service import record_llm_call

            async def _llm_observer(response, messages):  # noqa: ANN001
                await record_llm_call(
                    messages=messages,
                    response_text=response.text,
                    reasoning_text=getattr(response, "reasoning_text", "") or "",
                    model=response.model,
                    endpoint=f"{response.provider}://chat/completions",
                    provider=response.provider,
                    duration_ms=response.duration_ms,
                    prompt_tokens=response.prompt_tokens,
                    completion_tokens=response.completion_tokens,
                    biz_success=response.error_code is None,
                    error_code=response.error_code,
                    retry_seq=response.retry_seq,
                    finish_reason=response.finish_reason,
                )

            get_llm_client().observer = _llm_observer
        except Exception as exc:  # noqa: BLE001
            logger.error("llm_observer_wiring_failed | error=%s", exc)
        if settings.standard_check_interval_seconds > 0:
            from app.core.scheduler import start_scheduler

            start_scheduler()

    @app.on_event("shutdown")
    async def _shutdown() -> None:
        from app.core.llm_client import get_llm_client
        from app.db import dispose_engine

        try:
            await get_llm_client().aclose()
        except Exception as exc:  # noqa: BLE001
            logger.warning("llm_client_close_failed | error=%s", exc)
        await dispose_engine()
        logger.info("application_stopped")
