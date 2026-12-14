# -*- coding: utf-8 -*-
"""字段级人工标注服务（2026-10-09 准确率真值闭环，P1）。

置信度审核页对单个结果的字段做 正确/错误/无法判断 三值标注：
- 写入走「整结果替换」语义（一次提交全量 upsert，重复提交幂等）；
- 统计产出真值准确率 = correct / (correct + wrong)（unknown 不入分母），
  按模板/时间窗聚合，作为「准确率 ≥95%」验收与 CF-05 优化的数据源。

MT 隔离：读写均经 apply_tenant_filter 行级过滤；result 归属校验复用 audit_service
的既有取数口径（跨租户 404 不泄露存在性）。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.core.tenant import apply_tenant_filter
from app.models import AiResult
from app.models.p1 import AiFieldLabel
from app.utils.logging import get_logger, log_calls


def new_uuid() -> str:
    """生成 36 位无连字符 UUID（与既有服务同口径）。"""
    import uuid

    return uuid.uuid4().hex

logger = get_logger(__name__)

#: 合法标注值（与模型 CHECK 约束一致）
LABEL_VALUES = ("correct", "wrong", "unknown")


async def _get_result_or_404(session: AsyncSession, result_id: str) -> AiResult:
    """取结果行（租户过滤）；不存在/跨租户统一 404 不泄露存在性。"""
    stmt = apply_tenant_filter(
        select(AiResult).where(AiResult.result_id == result_id), AiResult
    )
    row = (await session.execute(stmt)).scalar_one_or_none()
    if row is None:
        raise NotFoundError("审核结果不存在")
    return row


@log_calls
async def replace_labels(
    session: AsyncSession,
    result_id: str,
    labels: list[dict[str, Any]],
    *,
    operator_id: Optional[str] = None,
) -> dict[str, Any]:
    """整结果替换字段标注（幂等）：先删旧再插新，返回当前标注全量。

    Args:
        labels: ``[{field_key, label, note?}]``；label ∈ correct/wrong/unknown。
    """
    result = await _get_result_or_404(session, result_id)
    # 清洗：空 key / 非法 label 剔除；同字段重复条目**取最后一条**（同一次提交内
    # 用户改口的语义）；保序输出
    by_key: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for item in labels or []:
        key = str(item.get("field_key") or "").strip()
        label = str(item.get("label") or "").strip()
        if not key or label not in LABEL_VALUES:
            continue
        key = key[:255]
        if key not in by_key:
            order.append(key)
        by_key[key] = {
            "field_key": key,
            "label": label,
            "note": (str(item.get("note") or "").strip() or None),
        }
    cleaned = [by_key[key] for key in order]
    # 整结果替换（先删后插；同 (result_id, field_key) 唯一约束由替换语义天然满足）
    old = (await session.execute(
        select(AiFieldLabel).where(AiFieldLabel.result_id == result_id)
    )).scalars().all()
    for row in old:
        await session.delete(row)
    await session.flush()
    now = datetime.now(timezone.utc)
    for item in cleaned:
        session.add(AiFieldLabel(
            label_id=new_uuid(),
            tenant_id=result.tenant_id,
            result_id=result_id,
            field_key=item["field_key"],
            label=item["label"],
            note=item["note"],
            created_by=operator_id,
            created_at=now,
            updated_at=now,
        ))
    await session.flush()
    logger.info(
        "field_labels_replaced | result=%s | labels=%d | by=%s", result_id, len(cleaned), operator_id,
    )
    return await get_labels(session, result_id)


async def get_labels(session: AsyncSession, result_id: str) -> dict[str, Any]:
    """取结果的全量字段标注。"""
    await _get_result_or_404(session, result_id)
    rows = (await session.execute(
        apply_tenant_filter(
            select(AiFieldLabel).where(AiFieldLabel.result_id == result_id), AiFieldLabel
        )
    )).scalars().all()
    return {
        "result_id": result_id,
        "labels": [
            {
                "field_key": row.field_key,
                "label": row.label,
                "note": row.note,
                "created_by": row.created_by,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in rows
        ],
        "count": len(rows),
    }


async def label_stats(
    session: AsyncSession,
    *,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
) -> dict[str, Any]:
    """标注统计：按模板聚合真值准确率 = correct / (correct + wrong)（unknown 不入分母）。"""
    stmt = (
        select(
            AiResult.template_id,
            func.count().filter(AiFieldLabel.label == "correct").label("correct"),
            func.count().filter(AiFieldLabel.label == "wrong").label("wrong"),
            func.count().filter(AiFieldLabel.label == "unknown").label("unknown"),
        )
        .join(AiFieldLabel, AiFieldLabel.result_id == AiResult.result_id)
        .group_by(AiResult.template_id)
    )
    if date_from:
        stmt = stmt.where(AiFieldLabel.created_at >= date_from)
    if date_to:
        stmt = stmt.where(AiFieldLabel.created_at <= date_to)
    rows = (await session.execute(apply_tenant_filter(stmt, AiFieldLabel))).all()
    items = []
    for row in rows:
        correct, wrong = int(row.correct or 0), int(row.wrong or 0)
        denom = correct + wrong
        items.append({
            "template_id": row.template_id,
            "correct": correct,
            "wrong": wrong,
            "unknown": int(row.unknown or 0),
            "accuracy": round(correct / denom, 4) if denom else None,
        })
    total_correct = sum(i["correct"] for i in items)
    total_wrong = sum(i["wrong"] for i in items)
    denom = total_correct + total_wrong
    return {
        "items": items,
        "total": {
            "correct": total_correct,
            "wrong": total_wrong,
            "unknown": sum(i["unknown"] for i in items),
            "accuracy": round(total_correct / denom, 4) if denom else None,
        },
    }
