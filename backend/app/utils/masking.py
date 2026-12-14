# -*- coding: utf-8 -*-
"""敏感信息脱敏与截断（强制约束：LLM 请求/响应日志脱敏、响应截断）。

规则（.claude/rules/rules.md R6）：
- 键名脱敏：api_key / key / authorization / token / password / secret / credential 等
- 内容脱敏：身份证号、手机号、银行卡号
- 超长内容截断，防止日志膨胀
"""

from __future__ import annotations

import copy
import re
from typing import Any, Iterable

SENSITIVE_KEY_PATTERN = re.compile(
    r"(api[-_]?key|apikey|secret|token|authorization|passwd|password|credential|cookie)",
    re.IGNORECASE,
)
MASKED_VALUE = "***MASKED***"

# 身份证（18 位）、手机号（11 位）、银行卡（16~19 位）
ID_CARD_PATTERN = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
PHONE_PATTERN = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
BANK_CARD_PATTERN = re.compile(r"(?<!\d)\d{16,19}(?!\d)")


def mask_id_card(value: str) -> str:
    """身份证号掩码（仓库统一口径：保留前 6 位与后 2 位，中间以 ``*`` 占位）。

    18 位证件号 → 16 字符（6 + 8 星 + 2）；短于 8 位视为无法安全脱敏，整体掩码。
    """
    text = (value or "").strip()
    if len(text) < 8:
        return "***"
    return f"{text[:6]}{'*' * (len(text) - 8)}{text[-2:]}"


def mask_phone(value: str) -> str:
    """手机号掩码（统一口径：保留前 3 位与后 4 位，中间以 ``*`` 占位，如 ``138****5678``）。

    11 位标准手机号 → 3 + 4 星 + 4；短于 7 位视为无法安全脱敏，整体掩码。
    """
    text = (value or "").strip()
    if len(text) < 7:
        return "***"
    return f"{text[:3]}{'*' * (len(text) - 7)}{text[-4:]}"


def mask_text(text: str) -> str:
    """对自由文本中的身份证号 / 手机号 / 银行卡号做掩码处理。"""
    if not text:
        return text
    text = ID_CARD_PATTERN.sub(lambda m: mask_id_card(m.group(0)), text)
    text = PHONE_PATTERN.sub(lambda m: mask_phone(m.group(0)), text)
    text = BANK_CARD_PATTERN.sub(lambda m: "****" + m.group(0)[-4:], text)
    return text


def mask_payload(payload: Any, sensitive_keys: Iterable[str] | None = None) -> Any:
    """递归脱敏 dict / list 结构；命中敏感键名的值整体掩码。

    Args:
        payload: 任意可 JSON 序列化结构（LLM 请求/响应载荷）。
        sensitive_keys: 额外的敏感键名清单。

    Returns:
        脱敏后的新结构（不修改入参）。
    """
    extra = {key.lower() for key in (sensitive_keys or [])}

    def _walk(node: Any) -> Any:
        if isinstance(node, dict):
            cleaned: dict[str, Any] = {}
            for key, value in node.items():
                key_text = str(key)
                if SENSITIVE_KEY_PATTERN.search(key_text) or key_text.lower() in extra:
                    cleaned[key_text] = MASKED_VALUE
                else:
                    cleaned[key_text] = _walk(value)
            return cleaned
        if isinstance(node, (list, tuple)):
            return [_walk(item) for item in node]
        if isinstance(node, str):
            return mask_text(node)
        return node

    return _walk(copy.deepcopy(payload))


def truncate_text(text: str | None, limit: int = 2000, suffix: str = "...[TRUNCATED]") -> str | None:
    """超长文本截断（响应日志防膨胀）。"""
    if text is None:
        return None
    if len(text) <= limit:
        return text
    return text[:limit] + suffix


def truncate_payload(payload: Any, limit: int = 2000) -> Any:
    """递归截断结构中的长字符串（响应载荷截断）。"""
    if isinstance(payload, dict):
        return {key: truncate_payload(value, limit) for key, value in payload.items()}
    if isinstance(payload, (list, tuple)):
        return [truncate_payload(item, limit) for item in payload]
    if isinstance(payload, str):
        return truncate_text(payload, limit)
    return payload
