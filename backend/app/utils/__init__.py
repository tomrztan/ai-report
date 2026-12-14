# -*- coding: utf-8 -*-
"""工具层：日志、脱敏、追踪、分页。"""

from app.utils.logging import configure_logging, get_logger, log_calls
from app.utils.masking import mask_payload, mask_phone, mask_text, truncate_text
from app.utils.trace import get_trace_id, new_trace_id, set_trace_id

__all__ = [
    "configure_logging",
    "get_logger",
    "log_calls",
    "mask_payload",
    "mask_phone",
    "mask_text",
    "truncate_text",
    "get_trace_id",
    "new_trace_id",
    "set_trace_id",
]
