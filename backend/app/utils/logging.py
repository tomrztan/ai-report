# -*- coding: utf-8 -*-
"""统一日志封装（.claude/rules/rules.md R1 强制）。

- 使用标准库 ``logging``，支持文本 / JSON 两种格式；
- ``log_calls`` 装饰器为公开方法自动记录进入 / 退出（DEBUG）与异常（ERROR），
  满足「每个公开方法进入/退出 DEBUG 日志 + 关键路径 INFO/WARNING/ERROR」的编码规范；
- 日志自动附带 ``trace_id``，与 ai_results / audit_logs / llm_api_logs / thinking_records 联查。
"""

from __future__ import annotations

import functools
import json
import logging
import sys
import time
from typing import Any, Awaitable, Callable, TypeVar, cast

from app.utils.masking import mask_text
from app.utils.trace import get_trace_id

_LOG_FORMAT = "%(asctime)s | %(levelname)s | %(name)s | trace_id=%(trace_id)s | %(message)s"
_T = TypeVar("_T")

_CONFIGURED = False


class TraceLogRecord(logging.LogRecord):
    """注入 trace_id 的 LogRecord（缺失时取上下文变量，再缺失时填 '-'）。"""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.trace_id = get_trace_id() or "-"


def _build_handler(json_format: bool) -> logging.Handler:
    handler = logging.StreamHandler(stream=sys.stdout)
    if json_format:
        handler.setFormatter(logging.Formatter("%(message)s"))
    else:
        handler.setFormatter(logging.Formatter(_LOG_FORMAT))
    return handler


def configure_logging(level: str = "INFO", json_format: bool = False) -> None:
    """初始化全局日志（应用启动时调用一次）。

    Args:
        level: 日志级别（DEBUG/INFO/WARNING/ERROR）。
        json_format: True 时输出单行 JSON（便于采集到 ELK / Loki）。
    """
    global _CONFIGURED
    root = logging.getLogger()
    logging.setLogRecordFactory(TraceLogRecord)
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    for handler in list(root.handlers):
        root.removeHandler(handler)
    root.addHandler(_build_handler(json_format))
    # 降低第三方库噪音
    for noisy in ("httpx", "httpcore", "asyncio", "sqlalchemy.engine", "urllib3", "weasyprint"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    """获取带 trace_id 的模块 Logger；未显式初始化时自动套用默认配置。"""
    if not _CONFIGURED:
        configure_logging()
    return logging.getLogger(name)


def _dump(value: Any, limit: int = 300) -> str:
    """将参数摘要为短字符串（脱敏 + 截断），避免日志膨胀或泄露敏感信息。"""
    try:
        if isinstance(value, dict):
            text = json.dumps(value, ensure_ascii=False, default=str)
        else:
            text = str(value)
    except Exception:  # noqa: BLE001 - 日志序列化失败不应影响业务
        text = f"<unserializable {type(value).__name__}>"
    return mask_text(text[:limit])


def log_calls(func: Callable[..., _T]) -> Callable[..., _T]:
    """方法级日志装饰器：进入/退出 DEBUG、耗时、异常 ERROR（同步与异步通用）。

    Usage::

        @log_calls
        async def fill_template(self, schema: dict, data: dict) -> dict: ...
    """
    logger = get_logger(func.__module__)

    @functools.wraps(func)
    async def _async_wrapper(*args: Any, **kwargs: Any) -> _T:
        logger.debug("%s enter | args=%s kwargs=%s", func.__name__, _dump(args), _dump(kwargs))
        started = time.perf_counter()
        try:
            result = await cast(Callable[..., Awaitable[_T]], func)(*args, **kwargs)
        except Exception as exc:
            logger.exception(
                "%s failed | duration_ms=%.1f | error=%s", func.__name__,
                (time.perf_counter() - started) * 1000, exc,
            )
            raise
        logger.debug("%s exit | duration_ms=%.1f", func.__name__, (time.perf_counter() - started) * 1000)
        return result

    @functools.wraps(func)
    def _sync_wrapper(*args: Any, **kwargs: Any) -> _T:
        logger.debug("%s enter | args=%s kwargs=%s", func.__name__, _dump(args), _dump(kwargs))
        started = time.perf_counter()
        try:
            result = func(*args, **kwargs)
        except Exception as exc:
            logger.exception(
                "%s failed | duration_ms=%.1f | error=%s", func.__name__,
                (time.perf_counter() - started) * 1000, exc,
            )
            raise
        logger.debug("%s exit | duration_ms=%.1f", func.__name__, (time.perf_counter() - started) * 1000)
        return result

    import inspect

    if inspect.iscoroutinefunction(func):
        return _async_wrapper
    return _sync_wrapper
