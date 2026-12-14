# -*- coding: utf-8 -*-
"""模型优化接口（S6~S12，CF-05）。管理端点：JWT 带 role claim 时要求 admin，缺失放行。

MT-B2 require_menu 挂载清单：本路由组挂 require_menu("/optimization")。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from app.api.deps import AdminGuard, DbSession, PageParams
from app.core.tenant import require_menu
from app.schemas.p1 import OptimizationTaskCreateRequest, TrainingDatasetExportRequest
from app.services import model_optimization_service as opt_service
from app.utils.logging import get_logger
from app.utils.pagination import build_page_data
from app.utils.trace import get_trace_id, new_trace_id

logger = get_logger(__name__)

router = APIRouter(
    prefix="/api/models", tags=["model-optimization"],
    dependencies=[Depends(require_menu("/optimization"))],  # MT-B2 功能包门控
)


@router.post("/optimizations", summary="S6 创建模型优化任务")
async def create_optimization(
    payload: OptimizationTaskCreateRequest, session: DbSession, user: AdminGuard
) -> dict:
    """创建并同步执行优化任务（feedback_analysis / dataset_export / prompt_tuning / retrain）。"""
    task = await opt_service.create_task(
        session,
        title=payload.title,
        optimization_type=payload.optimization_type,
        feedback_from=payload.feedback_from,
        feedback_to=payload.feedback_to,
        prompt_id=payload.prompt_id,
        notes=payload.notes,
        created_by=user,
    )
    await session.commit()
    return {
        "code": 0,
        "message": "success",
        "data": {
            "optimization_id": task.optimization_id,
            "status": task.status,
            "optimization_type": task.optimization_type,
            "feedback_count": task.feedback_count,
            "source_stats": task.source_stats,
            "trace_id": task.trace_id,
        },
    }


@router.get("/optimizations", summary="S7 优化任务分页列表")
async def list_optimizations(
    session: DbSession,
    page: PageParams,
    optimization_type: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    trigger_type: Optional[str] = Query(default=None),
    created_by: Optional[str] = Query(default=None),
) -> dict:
    """优化任务分页列表。"""
    rows, total = await opt_service.list_tasks(
        session, optimization_type=optimization_type, status=status,
        trigger_type=trigger_type, created_by=created_by, page=page[0], page_size=page[1],
    )
    items = [opt_service.task_to_item(row) for row in rows]
    return {"code": 0, "message": "success", "data": build_page_data(items, page[0], page[1], total)}


@router.get("/optimizations/{optimization_id}", summary="S8 优化任务详情（统计/产物/指标）")
async def get_optimization(optimization_id: str, session: DbSession) -> dict:
    """任务详情（S6 data 全量 + 反馈窗口/产物/指标/关联版本）。"""
    from sqlalchemy import select

    from app.models import ModelVersion

    task = await opt_service.get_task(session, optimization_id)
    versions = (
        await session.execute(
            select(ModelVersion).where(ModelVersion.optimization_id == optimization_id)
        )
    ).scalars().all()
    return {
        "code": 0,
        "message": "success",
        "data": opt_service.task_to_item(
            task, detail=True, versions=[opt_service.version_to_item(row) for row in versions]
        ),
    }


@router.post("/optimizations/{optimization_id}/cancel", summary="S9 取消优化任务")
async def cancel_optimization(optimization_id: str, session: DbSession, user: AdminGuard) -> dict:
    """取消任务（仅 pending/running 可取消，否则 40901）。"""
    task = await opt_service.cancel_task(session, optimization_id)
    await session.commit()
    return {"code": 0, "message": "success", "data": {"optimization_id": task.optimization_id,
                                                      "status": task.status}}


@router.get("/versions", summary="S10 模型/数据集/提示词版本列表")
async def list_model_versions(
    session: DbSession,
    page: PageParams,
    version_type: Optional[str] = Query(default=None),
    target: Optional[str] = Query(default=None),
    is_active: Optional[bool] = Query(default=None),
) -> dict:
    """版本列表（按 created_at 倒序）。"""
    rows, total = await opt_service.list_versions(
        session, version_type=version_type, target=target, is_active=is_active,
        page=page[0], page_size=page[1],
    )
    items = [opt_service.version_to_item(row) for row in rows]
    return {"code": 0, "message": "success", "data": build_page_data(items, page[0], page[1], total)}


@router.post("/versions/{model_version_id}/activate", summary="S11 激活指定版本")
async def activate_model_version(model_version_id: str, session: DbSession, user: AdminGuard) -> dict:
    """激活版本（同对象原 active 自动置 FALSE，原子事务）。"""
    result = await opt_service.activate_version(session, model_version_id)
    await session.commit()
    return {"code": 0, "message": "success", "data": result}


@router.post("/training-datasets/export", summary="S12 导出训练数据集（JSONL，脱敏后）")
async def export_training_dataset(
    payload: TrainingDatasetExportRequest, session: DbSession, user: AdminGuard
) -> Response:
    """导出 JSONL 训练集：响应头 ``X-Dataset-Size`` / ``X-Trace-Id``；同时落库 dataset 版本。

    ``from`` / ``to``（契约 S12 必填）作为反馈窗口下推到 ``build_training_dataset``，
    只导出窗口内的样本；窗口非法（from 晚于 to / 无法解析）返回 40001。
    脱敏红线：数据集不含身份证号/手机号/密钥；``person_name`` 仅在
    ``include_annotator=true`` 时输出且脱敏为「首字 + **」。
    """
    window_from, window_to = opt_service.parse_window(payload.from_, payload.to)
    content, sample_count = await opt_service.build_training_dataset(
        session, sources=payload.sources,
        feedback_from=window_from, feedback_to=window_to,
        include_annotator=payload.include_annotator,
    )
    await opt_service.register_version(
        session,
        optimization_id=None,
        version_type="dataset",
        target=f"manual_export_{datetime.now(timezone.utc).strftime('%Y%m')}",
        version=opt_service.next_version("v1.0.0"),
        changelog=f"手动导出训练数据集（{user}，sources={payload.sources}）"[:512],
        artifact_path=None,
        dataset_manifest={
            "sample_count": sample_count,
            "sources": payload.sources,
            "format": "jsonl",
            "desensitized": True,
            "include_annotator": payload.include_annotator,
            "window": {"from": payload.from_, "to": payload.to},
            "desensitization_statement": "已掩码身份证号/手机号/银行卡号并剔除密钥类字段",
        },
        metrics={"sample_count": sample_count},
        is_active=False,
    )
    await session.commit()
    trace_id = get_trace_id() or new_trace_id()
    filename = f"training_dataset_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}.jsonl"
    return Response(
        content=content,
        media_type="application/x-ndjson",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Dataset-Size": str(sample_count),
            "X-Trace-Id": trace_id,
        },
    )
