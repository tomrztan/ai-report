# -*- coding: utf-8 -*-
"""统一响应包构造器（强制约束：所有接口返回 ``{code, message, data}``）。"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import Response
from fastapi.responses import JSONResponse

from app.constants import ErrorCode
from app.utils.trace import get_trace_id


def ok(data: Any = None, message: str = "success") -> dict[str, Any]:
    """成功响应包。"""
    return {"code": int(ErrorCode.OK), "message": message, "data": data}


def fail(
    code: int,
    message: str,
    data: Any = None,
    http_status: int = 400,
    headers: Optional[dict[str, str]] = None,
) -> JSONResponse:
    """失败响应包（HTTP 状态码与业务 code 并用）。"""
    return JSONResponse(
        status_code=http_status,
        content={"code": int(code), "message": message, "data": data},
        headers=headers,
    )


def ok_with_trace(response: Response, data: Any = None, message: str = "success") -> dict[str, Any]:
    """成功响应包，并把 trace_id 写入响应头（由依赖注入时使用）。"""
    trace_id = get_trace_id()
    if trace_id:
        response.headers["X-Trace-Id"] = trace_id
    return ok(data, message)
