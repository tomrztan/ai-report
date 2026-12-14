# -*- coding: utf-8 -*-
"""LLM 调用日志服务（llm_api_logs 写入与保留策略）。

强制约束：每次 LLM 调用必写日志；请求脱敏（剔除 key/Authorization、掩码身份证/手机号）、
响应截断；密钥不入库、不入日志。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.tenant import current_principal
from app.db import get_session_factory
from app.models import LlmApiLog
from app.utils.logging import get_logger, log_calls
from app.utils.masking import mask_payload, truncate_payload
from app.utils.trace import get_trace_id, new_trace_id

logger = get_logger(__name__)


def _uuid() -> str:
    import uuid

    return str(uuid.uuid4())


def log_tenant_id() -> Optional[str]:
    """日志写点软取租户（MT-B2 R3 收口：thinking/llm/audit 三表写路径落 tenant_id）。

    与 :func:`app.core.tenant.tenant_values` 的差异：日志是旁路数据，缺上下文
    **不抛 TenantContextError**（不阻断写日志主流程），只 WARNING 留痕（auth-on
    下缺上下文属异常信号，提示排查上下文传递链）。取值通道与 ai_results 落租户
    （form_generation_service ``tenant_values(AiResult)``）同源——租户 ContextVar：

    - auth-off / 上下文未设置：None（落 NULL，与迁移「存量行 NULL」口径一致，
      读侧 auth-off 整体直通不过滤，行为不变）；
    - auth-on 租户身份：principal.tenant_id（K1/K3/K4 等值过滤可命中）；
    - auth-on 平台身份 / 系统作用域：None（平台行 NULL，读侧平台看全量）。
    """
    principal = current_principal()
    if principal is None:
        if get_settings().auth_enabled:
            logger.warning(
                "log_write_missing_tenant_context | hint=auth_on 缺租户上下文，日志行落 NULL",
            )
        return None
    return principal.tenant_id


@log_calls
async def record_llm_call(
    *,
    messages: list[dict[str, str]],
    response_text: str = "",
    reasoning_text: str = "",
    model: Optional[str] = None,
    endpoint: Optional[str] = None,
    provider: str = "unknown",
    duration_ms: int = 0,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    biz_success: bool = True,
    error_code: Optional[str] = None,
    retry_seq: int = 0,
    finish_reason: Optional[str] = None,
    client_ip: Optional[str] = None,
    session: Optional[AsyncSession] = None,
) -> str:
    """写一条 LLM 调用日志，返回 log_id（失败仅告警，不影响业务主链路）。

    MT-B2 R3：tenant_id 软落列（observer 由 llm_client._notify 在**调用方上下文内联
    await**，无 create_task 上下文断裂——租户 ContextVar 直接可见，chat 图后台任务
    经 asyncio.create_task 复制请求上下文同样可见，与 ai_results 落租户同通道）。
    """
    settings = get_settings()
    payload: dict[str, Any] = {
        "log_id": _uuid(),
        "trace_id": get_trace_id() or new_trace_id(),
        "tenant_id": log_tenant_id(),
        "model": model or "unknown",
        "endpoint": endpoint,
        "request_payload": mask_payload(
            {"provider": provider, "messages": messages, "temperature": settings.llm_temperature},
        ),
        "response_payload": truncate_payload(
            mask_payload({
                "text": response_text[: settings.llm_log_payload_limit],
                # 思考型模型推理文本（截 2000，会话复盘/空正文归因的关键证据）
                "reasoning": reasoning_text[:2000],
                # finish_reason=length（输出截断）是「空正文零命中」类故障的关键排查依据
                "finish_reason": finish_reason,
            }),
            settings.llm_log_payload_limit,
        ),
        "duration_ms": duration_ms,
        "token_usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
        "biz_success": bool(biz_success),
        "error_code": error_code,
        "retry_seq": retry_seq,
        "client_ip": client_ip,
    }
    try:
        log_row = LlmApiLog(**payload)
        if session is not None:
            session.add(log_row)
            await session.flush()
        else:
            factory = get_session_factory()
            async with factory() as owned:
                owned.add(log_row)
                await owned.commit()
        return payload["log_id"]
    except Exception as exc:  # noqa: BLE001 - 日志失败不应影响业务
        logger.error("llm_api_log_write_failed | error=%s", exc)
        return ""


@log_calls
async def purge_expired_logs() -> int:
    """清理超过 ``API_LOG_RETENTION_DAYS`` 的 LLM 日志（定时任务调用）。"""
    settings = get_settings()
    threshold = datetime.now(timezone.utc) - timedelta(days=settings.api_log_retention_days)
    factory = get_session_factory()
    async with factory() as session:
        result = await session.execute(delete(LlmApiLog).where(LlmApiLog.created_at < threshold))
        await session.commit()
        removed = int(result.rowcount or 0)
    if removed:
        logger.info("llm_api_logs_purged | removed=%d | retention_days=%d", removed, settings.api_log_retention_days)
    return removed
