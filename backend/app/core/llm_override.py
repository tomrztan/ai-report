# -*- coding: utf-8 -*-
"""LLM 密钥按请求覆盖（桌面端自有 Key 场景，2026-10-09）。

桌面客户端可在设置中填写自己的大模型 API Key，经请求头 ``X-LLM-API-KEY`` 传入；
中间件（TraceContextMiddleware）将其写入本模块 ContextVar，LLMClient 构造
provider 调用链时对**主模型**替换密钥（降级候选与 Ollama fallback 不受影响，
避免用户 Key 污染其他供应商的鉴权）。

安全红线：
- Key 只在进程内存 ContextVar 存活单个请求，不入库、不写日志；
- ``llm_api_logs`` 记录的是 messages/payload，不含请求头，天然不落 Key；
- 访问日志与异常日志一律只记「是否携带覆盖 Key」，不记值。
"""
from __future__ import annotations

from contextvars import ContextVar, Token
from typing import Optional

_override_key: ContextVar[str] = ContextVar("llm_key_override", default="")

# 请求头单值长度上限（超长视为非法直接忽略，防滥用）
MAX_OVERRIDE_KEY_LENGTH = 512


def set_llm_key_override(key: str) -> Token[str]:
    """写入当前请求上下文的覆盖 Key（调用方负责在 finally 中 reset Token）。"""
    return _override_key.set(key or "")


def reset_llm_key_override(token: Token[str]) -> None:
    """恢复 ContextVar 到中间件进入前状态。"""
    _override_key.reset(token)


def get_llm_key_override() -> str:
    """读取覆盖 Key；空串表示未覆盖（走服务端环境变量密钥）。"""
    return _override_key.get()


def sanitize_llm_key_header(raw: Optional[str]) -> str:
    """清洗请求头携带的覆盖 Key：去空白、限长；非法输入一律返回空串。"""
    if not raw:
        return ""
    key = raw.strip()
    if not key or len(key) > MAX_OVERRIDE_KEY_LENGTH:
        return ""
    return key
