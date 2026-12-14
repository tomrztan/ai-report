# -*- coding: utf-8 -*-
"""trace_id 上下文管理（强制约束：trace_id 贯穿 ai_results / audit_logs / llm_api_logs / thinking_records）。

- 请求可携带 ``X-Trace-Id``；未携带时服务端生成；
- 所有响应回写 ``X-Trace-Id`` 响应头（见 ``app/api/middleware.py``）；
- 全链路通过 ContextVar 传播，异步任务（asyncio.create_task）内仍可读取。
"""

from __future__ import annotations

import contextvars
import uuid
from typing import Optional

_TRACE_ID: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("trace_id", default=None)


def new_trace_id() -> str:
    """生成 32 位十六进制追踪 ID。"""
    return uuid.uuid4().hex


def set_trace_id(trace_id: str) -> contextvars.Token:
    """在当前上下文写入 trace_id，返回 Token 供请求结束时重置。"""
    return _TRACE_ID.set(trace_id)


def get_trace_id() -> Optional[str]:
    """读取当前上下文的 trace_id；无则为 None。"""
    return _TRACE_ID.get()


def reset_trace_id(token: contextvars.Token) -> None:
    """重置上下文（请求结束调用，避免线程/协程复用串号）。"""
    _TRACE_ID.reset(token)
