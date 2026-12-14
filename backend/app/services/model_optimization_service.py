# -*- coding: utf-8 -*-
"""模型优化服务（CF-05，表 ``model_optimization_tasks`` + ``model_versions``）。

契约定位（§4.4-6）：**不做在线训练** —— 落地为管理流程：
- ``feedback_analysis``：反馈数据统计分析，产出结论（S8 返回）；
- ``dataset_export``：导出训练数据集（JSONL，**脱敏后**）并登记 ``model_versions(version_type=dataset)``；
- ``prompt_tuning``：产出提示词新版本（写 ``prompt_versions``，并同步登记 ``model_versions(version_type=prompt)``）；
- ``retrain``：仅登记离线训练任务与产物路径。

版本号统一「主.次.修订」（如 ``v1.2.0``）；同一对象仅一条 ``is_active=TRUE``。
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.constants import (
    ErrorCode,
    ModelVersionType,
    OptimizationStatus,
    OptimizationType,
    OPTIMIZATION_STATUS_TRANSITIONS,
)
from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core import object_storage
from app.core.tenant import apply_tenant_filter, ensure_tenant_owned_row, tenant_values
from app.models import (
    AiResult,
    Annotation,
    AuditFeedback,
    ModelOptimizationTask,
    ModelVersion,
    Prompt,
    PromptVersion,
)
from app.services import feedback_service
from app.services.form_generation_service import new_uuid
from app.utils.logging import get_logger, log_calls
from app.utils.masking import ID_CARD_PATTERN, PHONE_PATTERN, BANK_CARD_PATTERN, mask_text
from app.utils.pagination import paginate
from app.utils.trace import get_trace_id, new_trace_id

logger = get_logger(__name__)

#: 版本号格式（主.次.修订）
VERSION_PATTERN = re.compile(r"^v?\d+\.\d+\.\d+$")

#: 反馈量达到该阈值时建议人工创建优化任务（feedback_threshold 触发依据，契约 S6）
FEEDBACK_THRESHOLD = 50


def next_version(current: str, *, level: str = "minor") -> str:
    """计算下一版本号（主.次.修订；level=major/minor/patch）。"""
    text = (current or "v1.0.0").lstrip("v")
    parts = [int(item) for item in text.split(".")] if VERSION_PATTERN.match("v" + text) else [1, 0, 0]
    while len(parts) < 3:
        parts.append(0)
    major, minor, patch = parts[0], parts[1], parts[2]
    if level == "major":
        major, minor, patch = major + 1, 0, 0
    elif level == "patch":
        patch += 1
    else:
        minor += 1
    return f"v{major}.{minor}.{patch}"


# ---------------------------------------------------------------- 序列化
def task_to_item(task: ModelOptimizationTask, *, detail: bool = False,
                 versions: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
    """S6/S7/S8 响应结构。"""
    item: dict[str, Any] = {
        "optimization_id": task.optimization_id,
        "title": task.title,
        "status": task.status,
        "optimization_type": task.optimization_type,
        "trigger_type": task.trigger_type,
        "feedback_count": task.feedback_count,
        "source_stats": task.source_stats,
        "trace_id": task.trace_id,
        "created_at": task.created_at,
    }
    if detail:
        item.update({
            "feedback_from": task.feedback_from,
            "feedback_to": task.feedback_to,
            "dataset_path": task.dataset_path,
            "dataset_size": task.dataset_size,
            "baseline_metrics": task.baseline_metrics,
            "result_metrics": task.result_metrics,
            "conclusion": task.conclusion,
            "started_at": task.started_at,
            "completed_at": task.completed_at,
            "notes": (task.source_stats or {}).get("notes"),
            "model_versions": versions or [],
        })
    return item


def version_to_item(row: ModelVersion) -> dict[str, Any]:
    """S10 items / S8 model_versions 结构。"""
    return {
        "model_version_id": row.model_version_id,
        "optimization_id": row.optimization_id,
        "version_type": row.version_type,
        "target": row.target,
        "version": row.version,
        "changelog": row.changelog,
        "metrics": row.metrics,
        "artifact_path": row.artifact_path,
        "dataset_manifest": row.dataset_manifest,
        "is_active": row.is_active,
        "created_at": row.created_at,
    }


# ---------------------------------------------------------------- 读取
async def get_task(session: AsyncSession, optimization_id: str) -> ModelOptimizationTask:
    """按 optimization_id 取任务（40401 兜底）。

    MT-B2 S-03：严格租户过滤，跨租户/不存在统一「优化任务不存在」404。
    """
    row = (
        await session.execute(
            apply_tenant_filter(
                select(ModelOptimizationTask).where(
                    ModelOptimizationTask.optimization_id == optimization_id
                ),
                ModelOptimizationTask,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"优化任务不存在：{optimization_id}", code=ErrorCode.NOT_FOUND)
    return row


@log_calls
async def list_tasks(
    session: AsyncSession,
    *,
    optimization_type: Optional[str] = None,
    status: Optional[str] = None,
    trigger_type: Optional[str] = None,
    created_by: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[ModelOptimizationTask], int]:
    """S7 优化任务分页列表。

    MT-B2 S-03：严格租户过滤（任务为租户私有数据，无平台共享行）。
    """
    stmt = apply_tenant_filter(
        select(ModelOptimizationTask).order_by(ModelOptimizationTask.created_at.desc()),
        ModelOptimizationTask,
    )
    if optimization_type:
        stmt = stmt.where(ModelOptimizationTask.optimization_type == optimization_type)
    if status:
        stmt = stmt.where(ModelOptimizationTask.status == status)
    if trigger_type:
        stmt = stmt.where(ModelOptimizationTask.trigger_type == trigger_type)
    if created_by:
        stmt = stmt.where(ModelOptimizationTask.created_by == created_by)
    return await paginate(session, stmt, page, page_size)


@log_calls
async def list_versions(
    session: AsyncSession,
    *,
    version_type: Optional[str] = None,
    target: Optional[str] = None,
    is_active: Optional[bool] = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[ModelVersion], int]:
    """S10 模型/数据集/提示词版本列表。

    MT-B2 S-03：严格租户过滤（版本登记均落租户归属，跨租户版本不可见）。
    """
    stmt = apply_tenant_filter(
        select(ModelVersion).order_by(ModelVersion.created_at.desc()), ModelVersion,
    )
    if version_type:
        stmt = stmt.where(ModelVersion.version_type == version_type)
    if target:
        stmt = stmt.where(ModelVersion.target == target)
    if is_active is not None:
        stmt = stmt.where(ModelVersion.is_active.is_(is_active))
    return await paginate(session, stmt, page, page_size)


# ---------------------------------------------------------------- S6 创建与执行
@log_calls
async def create_task(
    session: AsyncSession,
    *,
    title: str,
    optimization_type: str,
    feedback_from: Optional[str] = None,
    feedback_to: Optional[str] = None,
    prompt_id: Optional[str] = None,
    notes: Optional[str] = None,
    trigger_type: str = "manual",
    created_by: Optional[str] = None,
) -> ModelOptimizationTask:
    """S6 创建优化任务并同步执行（CF-05 为管理流程，执行即产出结论/产物）。"""
    if optimization_type not in OptimizationType.values():
        raise BadRequestError(f"optimization_type 取值非法：{optimization_type}")
    start = _parse_dt(feedback_from)
    end = _parse_dt(feedback_to)
    if start and end and start > end:
        raise BadRequestError("feedback_from 不得晚于 feedback_to")

    stats = await _collect_feedback_stats(session, start, end)
    if notes:
        stats["notes"] = notes[:2000]

    task = ModelOptimizationTask(
        optimization_id=new_uuid(),
        title=title[:256],
        optimization_type=optimization_type,
        status=OptimizationStatus.PENDING.value,
        trigger_type=trigger_type,
        feedback_from=start,
        feedback_to=end,
        feedback_count=int(stats.get("total") or 0),
        source_stats=stats,
        baseline_metrics=await _baseline_metrics(session),
        started_at=datetime.now(timezone.utc),
        created_by=created_by,
        trace_id=get_trace_id() or new_trace_id(),
        # MT-B2 S-03：任务落租户归属（auth-off / 系统任务空 dict 行为不变）
        **tenant_values(ModelOptimizationTask),
    )
    session.add(task)
    await session.flush()

    await execute_task(session, task, prompt_id=prompt_id)
    return task


@log_calls
async def execute_task(
    session: AsyncSession, task: ModelOptimizationTask, *, prompt_id: Optional[str] = None
) -> ModelOptimizationTask:
    """执行优化任务（按 optimization_type 分派），状态机 pending → running → completed/failed。"""
    if task.status not in (OptimizationStatus.PENDING.value, OptimizationStatus.FAILED.value):
        logger.warning("optimization_task_skip_execute | id=%s | status=%s", task.optimization_id, task.status)
        return task
    task.status = OptimizationStatus.RUNNING.value
    task.started_at = task.started_at or datetime.now(timezone.utc)
    await session.flush()
    try:
        if task.optimization_type == OptimizationType.DATASET_EXPORT.value:
            await _run_dataset_export(session, task)
        elif task.optimization_type == OptimizationType.PROMPT_TUNING.value:
            await _run_prompt_tuning(session, task, prompt_id=prompt_id)
        elif task.optimization_type == OptimizationType.RETRAIN.value:
            await _run_retrain_registry(session, task)
        elif task.optimization_type == OptimizationType.FEEDBACK_ANALYSIS.value:
            task.result_metrics = {
                "feedback_count": task.feedback_count,
                "open_ratio": (task.source_stats or {}).get("open"),
            }
        # evaluation / other：仅登记任务与统计，等待人工填写结论
        task.status = OptimizationStatus.COMPLETED.value
        task.completed_at = datetime.now(timezone.utc)
        task.conclusion = _conclusion_of(task)
        logger.info("optimization_task_completed | id=%s | type=%s", task.optimization_id, task.optimization_type)
    except Exception as exc:  # noqa: BLE001 - 执行失败落库为 failed（可重跑，接续而非回滚）
        task.status = OptimizationStatus.FAILED.value
        task.conclusion = f"执行失败：{exc}"[:2000]
        logger.exception("optimization_task_failed | id=%s", task.optimization_id)
    await session.flush()
    return task


def _conclusion_of(task: ModelOptimizationTask) -> str:
    """规则式结论（供 S8 展示）。"""
    stats = task.source_stats or {}
    if task.optimization_type == OptimizationType.DATASET_EXPORT.value:
        return (f"已导出训练数据集 {task.dataset_size} 条（脱敏后），产物：{task.dataset_path}；"
                f"高频错误标签：{', '.join((stats.get('top_tags') or [])[:3]) or '—'}。")
    if task.optimization_type == OptimizationType.PROMPT_TUNING.value:
        return "已产出提示词新版本（prompt_versions）并同步登记 model_versions(version_type=prompt)。"
    if task.optimization_type == OptimizationType.RETRAIN.value:
        return "已登记离线训练任务与产物路径（本系统不做在线训练），请由算法侧执行后回填指标。"
    if task.optimization_type == OptimizationType.FEEDBACK_ANALYSIS.value:
        return (f"反馈分析完成：共 {task.feedback_count} 条，"
                f"待处理 {stats.get('open', 0)} 条；Top 类型：{list((stats.get('by_type') or {}).items())[:3]}。")
    return "任务已登记。"


async def _collect_feedback_stats(
    session: AsyncSession, start: Optional[datetime], end: Optional[datetime]
) -> dict[str, Any]:
    """反馈窗口统计（供 source_stats）。

    MT-B2 S-03：只统计本租户反馈。
    """
    stmt = apply_tenant_filter(select(AuditFeedback), AuditFeedback)
    if start:
        stmt = stmt.where(AuditFeedback.created_at >= start)
    if end:
        stmt = stmt.where(AuditFeedback.created_at <= end)
    rows = (await session.execute(stmt)).scalars().all()
    by_type: dict[str, int] = {}
    tags: dict[str, int] = {}
    status_counter: dict[str, int] = {}
    for row in rows:
        by_type[row.feedback_type] = by_type.get(row.feedback_type, 0) + 1
        status_counter[row.status] = status_counter.get(row.status, 0) + 1
        for tag in row.error_tags or []:
            tags[str(tag)] = tags.get(str(tag), 0) + 1
    ordered_tags = sorted(tags.items(), key=lambda item: item[1], reverse=True)
    return {
        "total": len(rows),
        "open": status_counter.get("open", 0),
        "by_type": by_type,
        "top_tags": [tag for tag, _count in ordered_tags[:10]],
        "tag_counts": dict(ordered_tags[:10]),
        "status": status_counter,
        "window": {"from": start.isoformat() if start else None, "to": end.isoformat() if end else None},
    }


async def _baseline_metrics(session: AsyncSession) -> dict[str, Any]:
    """优化前基线指标（平均置信度 / 错误率 / 人工审核占比）。"""
    from sqlalchemy import func

    from app.models import AiResult

    row = (
        await session.execute(
            # MT-B2 S-03：基线指标只统计本租户结果
            apply_tenant_filter(
                select(func.avg(AiResult.confidence_score), func.count()), AiResult,
            )
        )
    ).one()
    avg = float(row[0] or 0.0)
    total = int(row[1] or 0)
    manual = (
        await session.execute(
            apply_tenant_filter(
                select(func.count()).select_from(AiResult).where(
                    AiResult.review_strategy == "manual_review"
                ),
                AiResult,
            )
        )
    ).scalar_one()
    return {
        "avg_confidence": round(avg, 4),
        "ai_result_total": total,
        "manual_review_ratio": round(manual / total, 4) if total else 0.0,
    }


# ---------------------------------------------------------------- dataset_export
async def _run_dataset_export(session: AsyncSession, task: ModelOptimizationTask) -> None:
    """导出训练数据集（JSONL，脱敏）并登记 dataset 版本。"""
    end = task.feedback_to or datetime.now(timezone.utc)
    start = task.feedback_from
    content, sample_count = await build_training_dataset(
        session, sources=["feedbacks", "ai_results_corrections", "annotations"],
        feedback_from=start, feedback_to=end, include_annotator=False,
    )
    settings = get_settings()
    file_name = f"dataset_{task.optimization_id[:8]}_{datetime.now(timezone.utc).strftime('%Y%m%d')}.jsonl"
    artifact_path = os.path.join(settings.dataset_dir, file_name)
    # G3：写盘为同步阻塞 IO，放入线程池执行，避免阻塞事件循环（参照 report_service G9）
    await asyncio.to_thread(_write_text_file, artifact_path, content)
    object_storage.replicate(artifact_path)  # minio 模式：数据集产物同步对象存储

    task.dataset_path = artifact_path
    task.dataset_size = sample_count
    await register_version(
        session,
        optimization_id=task.optimization_id,
        version_type=ModelVersionType.DATASET.value,
        target=f"feedback_dataset_{datetime.now(timezone.utc).strftime('%Y%m')}",
        version=next_version("v1.0.0"),
        changelog=f"任务「{task.title}」导出的训练数据集",
        artifact_path=artifact_path,
        dataset_manifest={
            "sample_count": sample_count,
            "sources": ["feedbacks", "ai_results_corrections", "annotations"],
            "format": "jsonl",
            "desensitized": True,
            "desensitization_statement": "已移除身份证号/手机号/银行卡号/密钥；person_name 类字段未包含（include_annotator=false）",
            "fields": ["instruction", "input", "output", "meta"],
        },
        metrics={"sample_count": sample_count},
    )


async def _run_prompt_tuning(
    session: AsyncSession, task: ModelOptimizationTask, *, prompt_id: Optional[str]
) -> None:
    """提示词调优：产出 prompt_versions 新版本 + 登记 model_versions(version_type=prompt)。"""
    if not prompt_id:
        raise BadRequestError("prompt_tuning 任务必须提供 prompt_id（目标提示词）")
    # MT-B2 S-03：目标提示词混合归属过滤（跨租户 prompt_id 统一 404，不泄露存在性）
    prompt = (
        await session.execute(
            apply_tenant_filter(
                select(Prompt).where(Prompt.prompt_id == prompt_id), Prompt, include_shared=True,
            )
        )
    ).scalar_one_or_none()
    if prompt is None:
        raise NotFoundError(f"提示词不存在：{prompt_id}", code=ErrorCode.NOT_FOUND)
    # MT-B2 S-02 同口径：平台内置提示词基线不可被调优改写（异常由 execute_task
    # 捕获落任务 failed，可换目标提示词重跑——接续而非回滚）
    ensure_tenant_owned_row(prompt, what="提示词")

    stats = task.source_stats or {}
    tuning_note = "；".join(
        suggestion.get("text", "") for suggestion in (stats.get("suggestions") or [])
    ) or (stats.get("notes") or "")
    tuned = (
        (prompt.content or "")
        + "\n\n# 优化补充（CF-05 自动生成）\n"
        + f"- 依据反馈分析（{task.feedback_count} 条）补充约束：{tuning_note[:600]}\n"
        + "- 输出必须与模板 Schema 100% 同构；禁止编造限值与标准条文。\n"
    )
    version = next_version(prompt.current_version or "v1.0.0")
    version_id = new_uuid()
    session.add(PromptVersion(
        version_id=version_id,
        prompt_id=prompt.prompt_id,
        version=version,
        content=tuned,
        changelog=f"CF-05 任务「{task.title}」自动调优"[:512],
        is_active=False,  # 需人工评审后激活（P0 H 组语义：激活即生效）
        # S-03：版本行落租户归属（平台基线已被上行拦截，此处必为本租户）
        **tenant_values(PromptVersion),
    ))
    prompt.current_version = version
    await session.flush()
    await register_version(
        session,
        optimization_id=task.optimization_id,
        version_type=ModelVersionType.PROMPT.value,
        target=prompt.prompt_id,
        version=version,
        changelog=f"提示词调优（依据 {task.feedback_count} 条反馈）"[:512],
        artifact_path=None,
        dataset_manifest={"prompt_version_id": version_id, "review_required": True},
        metrics={"feedback_count": task.feedback_count},
    )


async def _run_retrain_registry(session: AsyncSession, task: ModelOptimizationTask) -> None:
    """再训练登记：仅记录离线任务与产物路径（不做真实训练）。"""
    stats = task.source_stats or {}
    artifact_path = os.path.join(
        get_settings().dataset_dir, f"retrain_{task.optimization_id[:8]}"
    )
    task.result_metrics = {
        "registered_artifact": artifact_path,
        "feedback_count": task.feedback_count,
        "note": "离线训练任务已登记，待算法侧执行后回填 result_metrics",
    }
    await register_version(
        session,
        optimization_id=task.optimization_id,
        version_type=ModelVersionType.MODEL.value,
        target="occupational-health-agent",
        version=next_version("v1.0.0"),
        changelog=f"再训练登记（反馈 {task.feedback_count} 条；Top 标签 {', '.join((stats.get('top_tags') or [])[:3])}）"[:512],
        artifact_path=artifact_path,
        dataset_manifest={"offline": True, "trained_in_system": False},
        metrics={"feedback_count": task.feedback_count},
    )


# ---------------------------------------------------------------- S9/S11
@log_calls
async def cancel_task(session: AsyncSession, optimization_id: str) -> ModelOptimizationTask:
    """S9 取消任务（仅 pending/running 可取消，否则 40901）。"""
    task = await get_task(session, optimization_id)
    allowed = {OptimizationStatus.PENDING.value, OptimizationStatus.RUNNING.value}
    if task.status not in allowed:
        raise ConflictError(
            f"当前状态 {task.status} 不允许取消",
            data={"optimization_id": optimization_id, "status": task.status},
        )
    task.status = OptimizationStatus.CANCELLED.value
    task.completed_at = datetime.now(timezone.utc)
    await session.flush()
    logger.info("optimization_task_cancelled | id=%s", optimization_id)
    return task


@log_calls
async def register_version(
    session: AsyncSession,
    *,
    optimization_id: Optional[str],
    version_type: str,
    target: str,
    version: str,
    changelog: Optional[str] = None,
    artifact_path: Optional[str] = None,
    dataset_manifest: Optional[dict[str, Any]] = None,
    metrics: Optional[dict[str, Any]] = None,
    is_active: bool = False,
) -> ModelVersion:
    """登记版本（``UNIQUE(tenant_id, version_type, target, version)``；同对象唯一 active 由调用方决定）。

    MT-B2 S-03：查重与写入均按租户收敛——同租户同 (type,target,version) 幂等返回既有行；
    不同租户同目标同版本号不冲突（唯一约束已扩展 tenant_id 维度）。
    """
    if version_type not in ModelVersionType.values():
        raise BadRequestError(f"version_type 取值非法：{version_type}")
    normalized = version if version.startswith("v") else f"v{version}"
    existing = (
        await session.execute(
            apply_tenant_filter(
                select(ModelVersion).where(
                    ModelVersion.version_type == version_type,
                    ModelVersion.target == target,
                    ModelVersion.version == normalized,
                ),
                ModelVersion,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        logger.info("model_version_exists | target=%s | version=%s", target, normalized)
        return existing
    row = ModelVersion(
        model_version_id=new_uuid(),
        optimization_id=optimization_id,
        version_type=version_type,
        target=target[:128],
        version=normalized[:20],
        changelog=(changelog or "")[:512] or None,
        metrics=metrics or {},
        artifact_path=artifact_path,
        dataset_manifest=dataset_manifest or {},
        is_active=is_active,
        created_by="system",
        # MT-B2 S-03：版本登记落租户归属（auth-off / 系统任务空 dict 行为不变）
        **tenant_values(ModelVersion),
    )
    session.add(row)
    await session.flush()
    logger.info("model_version_registered | type=%s | target=%s | version=%s", version_type, target, normalized)
    return row


@log_calls
async def activate_version(session: AsyncSession, model_version_id: str) -> dict[str, Any]:
    """S11 激活指定版本（同对象原 active 自动置 FALSE，原子事务内完成）。

    MT-B2 S-03：行读取与「原 active」扫描均严格租户过滤（跨租户版本 404，
    同对象 active 置反只在租户范围内生效）。
    """
    row = (
        await session.execute(
            apply_tenant_filter(
                select(ModelVersion).where(ModelVersion.model_version_id == model_version_id),
                ModelVersion,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"版本记录不存在：{model_version_id}", code=ErrorCode.NOT_FOUND)
    previous = (
        await session.execute(
            apply_tenant_filter(
                select(ModelVersion).where(
                    ModelVersion.version_type == row.version_type,
                    ModelVersion.target == row.target,
                    ModelVersion.is_active.is_(True),
                ),
                ModelVersion,
            )
        )
    ).scalars().all()
    previous_id = None
    for item in previous:
        if item.model_version_id == model_version_id:
            continue
        item.is_active = False
        previous_id = item.model_version_id
    row.is_active = True
    await session.flush()
    logger.info("model_version_activated | id=%s | previous=%s", model_version_id, previous_id)
    return {
        "model_version_id": row.model_version_id,
        "version_type": row.version_type,
        "target": row.target,
        "version": row.version,
        "is_active": True,
        "previous_active_version_id": previous_id,
    }


# ---------------------------------------------------------------- S12 数据集导出（脱敏）
#: 数据集红线：身份证号 / 手机号 / 银行卡号 / 密钥一律不得进入数据集
SENSITIVE_TEXT_KEYS = ("password", "token", "secret", "api_key", "apikey", "authorization")


async def build_training_dataset(
    session: AsyncSession,
    *,
    sources: list[str],
    feedback_from: Optional[datetime] = None,
    feedback_to: Optional[datetime] = None,
    include_annotator: bool = False,
) -> tuple[str, int]:
    """构建 JSONL 训练数据集（脱敏后），返回 ``(内容, 样本数)``。

    脱敏红线（契约 S12）：
    - 身份证号 / 手机号 / 银行卡号以掩码替换；
    - ``person_name`` 类字段仅在 ``include_annotator=true`` 时输出并脱敏为「首字 + ``**``」；
    - 密钥类键值整体剔除。
    """
    samples: list[dict[str, Any]] = []
    if "feedbacks" in sources or "ai_results_corrections" in sources:
        # MT-B2 S-03：数据集只取本租户反馈
        stmt = apply_tenant_filter(select(AuditFeedback), AuditFeedback)
        if feedback_from:
            stmt = stmt.where(AuditFeedback.created_at >= feedback_from)
        if feedback_to:
            stmt = stmt.where(AuditFeedback.created_at <= feedback_to)
        rows = (await session.execute(stmt)).scalars().all()
        for row in rows:
            if row.corrected_value is None and "feedbacks" not in sources:
                continue
            samples.append({
                "instruction": "按模板 Schema 修正字段值",
                "input": {"feedback_type": row.feedback_type, "error_field": row.error_field,
                          "error_tags": row.error_tags},
                "output": _sanitize(row.corrected_value, include_annotator=include_annotator),
                "meta": {"source": "audit_feedbacks", "feedback_id": row.feedback_id},
            })
    if "annotations" in sources:
        # MT-B2 S-03：数据集只取本租户标注
        rows = (
            await session.execute(
                apply_tenant_filter(select(Annotation).limit(2000), Annotation)
            )
        ).scalars().all()
        for row in rows:
            samples.append({
                "instruction": "按标注规范输出标注结果",
                "input": {"annotation_type": row.annotation_type},
                "output": _sanitize(row.annotation_data, include_annotator=include_annotator),
                "meta": {"source": "annotations", "annotation_id": row.annotation_id},
            })

    lines = [json.dumps(sample, ensure_ascii=False, default=str) for sample in samples]
    content = "\n".join(lines) + ("\n" if lines else "")
    logger.info(
        "training_dataset_built | samples=%d | sources=%s | include_annotator=%s",
        len(samples), sources, include_annotator,
    )
    return content, len(samples)


def _sanitize(value: Any, *, include_annotator: bool = False) -> Any:
    """递归脱敏：剔除密钥键、掩码证号/手机号、按需脱敏 person_name。"""
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            key_text = str(key)
            if key_text.lower() in SENSITIVE_TEXT_KEYS:
                cleaned[key_text] = "***"
            elif key_text.lower() in ("person_name", "annotator", "reviewer", "created_by"):
                if include_annotator:
                    cleaned[key_text] = _mask_name(str(item))
                continue
            else:
                cleaned[key_text] = _sanitize(item, include_annotator=include_annotator)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [_sanitize(item, include_annotator=include_annotator) for item in value]
    if isinstance(value, str):
        return mask_pii_text(value)
    return value


def _mask_name(name: str) -> str:
    """姓名脱敏：保留首字 + ``**``。"""
    text = (name or "").strip()
    return f"{text[:1]}**" if text else text


def mask_pii_text(text: str) -> str:
    """文本级 PII 掩码（身份证/手机/银行卡）。"""
    if not text:
        return text
    masked = ID_CARD_PATTERN.sub(lambda m: m.group(0)[:6] + "********" + m.group(0)[-2:], text)
    masked = PHONE_PATTERN.sub(lambda m: m.group(0)[:3] + "****" + m.group(0)[-4:], masked)
    masked = BANK_CARD_PATTERN.sub(lambda m: "****" + m.group(0)[-4:], masked)
    return mask_text(masked)


def _write_text_file(path: str, text: str) -> None:
    """同步写盘（供 :func:`asyncio.to_thread` 调用；makedirs + UTF-8 写入）。"""
    settings = get_settings()
    os.makedirs(settings.dataset_dir, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def parse_window(from_value: str, to_value: str) -> tuple[datetime, datetime]:
    """解析并校验反馈时间窗（契约 S12 from*/to*；非法或倒挂抛 40001）。"""
    start = _parse_dt(from_value)
    end = _parse_dt(to_value)
    if start is None or end is None:
        raise BadRequestError(
            "反馈时间窗格式非法：from/to 需为 YYYY-MM-DD 或 ISO8601",
            data={"from": str(from_value), "to": str(to_value)},
        )
    if start > end:
        raise BadRequestError(
            "反馈时间窗倒挂：from 不得晚于 to",
            data={"from": str(from_value), "to": str(to_value)},
        )
    return start, end


def _parse_dt(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value)[:19])
    except ValueError:
        try:
            parsed = datetime.strptime(str(value)[:10], "%Y-%m-%d")
        except ValueError:
            return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed
