# -*- coding: utf-8 -*-
"""运维接口（L1 /health、L2 /metrics，SYS-01/02）。"""

from __future__ import annotations

from fastapi import APIRouter, Response

from app.config import get_settings
from app.core.metrics import registry
from app.db import check_database, get_session_factory
from app.services.audit_service import count_pending
from app.utils.logging import get_logger

logger = get_logger(__name__)

router = APIRouter(tags=["ops"])


@router.get("/api/llm-providers", summary="L-扩展 可选 LLM 供应商列表（多模型选择）")
async def llm_providers() -> dict:
    """列出可选 LLM 供应商（DeepSeek V4 Pro 默认 / GLM 5.3 / Qwen 3.8 多模态）。

    仅暴露展示信息与配置状态，不返回密钥（密钥只存环境变量，强制约束）。
    """
    settings = get_settings()
    items = [
        {
            "provider": name,
            "label": spec["label"],
            "model": spec["model"],
            "base_url": spec["base_url"],
            "configured": bool(spec["api_key"]),
            "active": name == settings.llm_provider,
        }
        for name, spec in settings.llm_provider_specs.items()
    ]
    return {
        "code": 0,
        "message": "success",
        "data": {
            "providers": items,
            "default_provider": settings.llm_provider,
            "mock_mode": settings.use_mock_llm,
        },
    }


@router.get("/health", summary="L1 健康检查（无需认证）")
async def health() -> dict:
    """健康检查：DB / LLM / 向量库连通性；任一依赖 down 时 status=degraded。"""
    checks: dict[str, str] = {}
    settings = get_settings()

    # 数据库
    checks["database"] = "up" if await check_database() else "down"

    # LLM（mock 模式视为 fallback 可用）
    if settings.use_mock_llm:
        checks["llm"] = "fallback"
    else:
        try:
            from app.core.llm_client import get_llm_client

            client = get_llm_client()
            checks["llm"] = "up" if client.mode == "remote" else "fallback"
        except Exception:  # noqa: BLE001
            checks["llm"] = "down"

    # 向量库
    try:
        from app.core.vector_store import get_vector_store

        store = get_vector_store()
        checks["vector_db"] = "up" if store.is_available() else "down"
    except Exception:  # noqa: BLE001
        checks["vector_db"] = "down"

    # PDF 渲染器（weasyprint / fallback 均视为可用，仅提示降级来源）
    try:
        from app.core.pdf_renderer import get_renderer_status

        checks.update(get_renderer_status())
    except Exception:  # noqa: BLE001
        checks["pdf_renderer"] = "fallback"

    # DEFECT-012：weasyprint 属正常可用状态，不应误报 degraded
    healthy_values = ("up", "fallback", "weasyprint")
    status = "ok" if all(value in healthy_values for value in checks.values()) else "degraded"
    return {
        "code": 0,
        "message": "success",
        "data": {
            "status": status,
            "checks": checks,
            "version": settings.app_version,
            "uptime_seconds": registry.uptime_seconds(),
        },
    }


@router.get("/metrics", summary="L2 Prometheus 指标（文本格式）", response_class=Response)
async def metrics() -> Response:
    """Prometheus 指标（SYS-02，P0 必备指标全集）。"""
    template_fill_total = registry.counter_value("agent_calls_total")
    template_fill_success = registry.counter_value("agent_calls_total", {"status": "success"})
    ratio = round(template_fill_success / template_fill_total, 4) if template_fill_total else 1.0

    lines = [registry.render().rstrip("\n")]
    # 派生指标：模板填充成功率
    lines.append("# TYPE template_fill_success_ratio gauge")
    lines.append(f"template_fill_success_ratio {ratio}")

    # 待审核数与置信度分桶（实时查询，G10：GROUP BY 聚合）
    try:
        from sqlalchemy import func, select

        from app.models import AiResult

        factory = get_session_factory()
        bucket = _confidence_bucket_expr()
        async with factory() as db_session:
            pending = await count_pending(db_session)
            rows = (await db_session.execute(
                select(bucket.label("bucket"), func.count()).group_by(bucket)
            )).all()
    except Exception as exc:  # noqa: BLE001 - 指标查询失败不影响响应
        logger.warning("metrics_db_query_failed | error=%s", exc)
        pending, rows = 0, []

    lines.append("# TYPE audit_pending_total gauge")
    lines.append(f"audit_pending_total {pending}")
    buckets = {"0.0-0.84": 0, "0.85-0.94": 0, "0.95-1.0": 0}
    for bucket_label, count in rows:
        buckets[bucket_label] = int(count)
    for bucket, count in buckets.items():
        label = 'bucket="%s"' % bucket
        lines.append(f'ai_result_confidence_bucket{{{label}}} {count}')

    return Response(content="\n".join(lines) + "\n", media_type="text/plain; version=0.0.4")


def _confidence_bucket_expr():
    """置信度分桶表达式（G10：SQL 端 GROUP BY 聚合，替代全表扫描逐行累加）。"""
    from sqlalchemy import case

    from app.models import AiResult

    score = AiResult.confidence_score
    return case(
        (score >= 0.95, "0.95-1.0"),
        (score >= 0.85, "0.85-0.94"),
        else_="0.0-0.84",
    )
