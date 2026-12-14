# -*- coding: utf-8 -*-
"""标注质量控制服务（AN-04，表 ``annotation_quality_checks``）。

三类检查（契约 R 组）：
- ``spec_check`` 规范检查：标签枚举合法性、必填属性齐全、bbox 坐标越界、
  转录文本与音频时长匹配、ner 起止越界（规则引擎，``method='rule_engine'``）；
- ``consistency_check`` 一致性验证：标注员间 Cohen/Fleiss Kappa 或人机交叉一致
  （标注员 ≥2 时计算；否则降级为人机一致性并标注实际使用的 ``method``）；
- ``quality_score`` 综合评分：规范检查 + 一致性 + 置信度分布加权，阈值 0.85
  （与置信度分级审核口径一致），低于阈值在 ``suggestion`` 给出返工建议。
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import (
    ANNOTATION_QUALITY_THRESHOLD,
    AnnotationQualityCheckType,
    AnnotationQualityMethod,
    ErrorCode,
)
from app.core.errors import BadRequestError, NotFoundError
from app.core.tenant import apply_tenant_filter, tenant_values
from app.models import Annotation, AnnotationTask, AnnotationQualityCheck
from app.services import annotation_service
from app.services.form_generation_service import new_uuid
from app.utils.logging import get_logger, log_calls
from app.utils.trace import get_trace_id, new_trace_id

logger = get_logger(__name__)

#: 置信度分布分桶（契约 R1 示例口径）
CONFIDENCE_BUCKETS: tuple[str, ...] = ("<0.6", "0.6-0.85", ">=0.85")

#: 综合评分权重（spec / consistency / confidence）
WEIGHT_SPEC = 0.5
WEIGHT_CONSISTENCY = 0.3
WEIGHT_CONFIDENCE = 0.2

#: bbox 归一化坐标合法区间（Label Studio 百分比坐标）
BBOX_MIN, BBOX_MAX = 0.0, 100.0


# ---------------------------------------------------------------- 数据读取
async def _require_task(session: AsyncSession, annotation_task_id: str) -> AnnotationTask:
    """标注任务存在性校验。

    MT-B2 S-03：严格租户过滤（R1/R2/R3 全部经此收口），跨租户/不存在统一
    「标注任务不存在」404，不泄露存在性。
    """
    task = (
        await session.execute(
            apply_tenant_filter(
                select(AnnotationTask).where(
                    AnnotationTask.annotation_task_id == annotation_task_id
                ),
                AnnotationTask,
            )
        )
    ).scalar_one_or_none()
    if task is None:
        raise NotFoundError(f"标注任务不存在：{annotation_task_id}", code=ErrorCode.NOT_FOUND)
    return task


async def _load_annotations(
    session: AsyncSession, annotation_task_id: str, sample_size: Optional[int] = None
) -> list[Annotation]:
    stmt = (
        select(Annotation)
        .where(Annotation.annotation_task_id == annotation_task_id)
        .order_by(Annotation.created_at.asc())
    )
    if sample_size:
        stmt = stmt.limit(int(sample_size))
    return list((await session.execute(stmt)).scalars().all())


def _flatten_items(annotation_data: dict[str, Any]) -> list[dict[str, Any]]:
    """兼容多种标注结构：Label Studio result 数组 / 本地简化结构。"""
    if not isinstance(annotation_data, dict):
        return []
    items = annotation_data.get("result") or annotation_data.get("items")
    if isinstance(items, list) and items:
        return [item for item in items if isinstance(item, dict)]
    return [annotation_data]


def _item_field(item: dict[str, Any], *names: str) -> Any:
    value = item.get("value") if isinstance(item.get("value"), dict) else {}
    for name in names:
        if item.get(name) not in (None, ""):
            return item[name]
        if value.get(name) not in (None, ""):
            return value[name]
    return None


def _item_label(item: dict[str, Any]) -> Any:
    labels = _item_field(item, "labels")
    if isinstance(labels, list) and labels:
        return labels[0]
    return _item_field(item, "label", "from_name")


def _annotator_of(data: dict[str, Any], items: list[dict[str, Any]], row: Annotation) -> str:
    """标注人标识：优先单条标注声明，其次任务指派（用于标注员间一致性分组）。"""
    for item in items:
        annotator = item.get("annotator") or item.get("created_by") or item.get("annotated_by")
        if annotator:
            return str(annotator)
    if isinstance(data.get("annotator"), (str, int)):
        return str(data["annotator"])
    return row.reviewed_by or "default"


def _allowed_labels(task_type: str) -> list[str]:
    """从 Label Studio labeling config 中解析允许标签集合（复用既有配置生成逻辑）。"""
    config = annotation_service._label_config(task_type)  # noqa: SLF001 - 同项目内部复用
    return re.findall(r'value="([^"]+)"', config)


# ---------------------------------------------------------------- R1 规范检查
@log_calls
async def run_spec_check(
    session: AsyncSession,
    annotation_task_id: str,
    *,
    sample_size: Optional[int] = None,
    checked_by: Optional[str] = None,
) -> dict[str, Any]:
    """R1 标注规范检查（标签合法性 / 必填属性 / 几何合法性）。"""
    task = await _require_task(session, annotation_task_id)
    rows = await _load_annotations(session, annotation_task_id, sample_size)
    if not rows:
        raise BadRequestError(
            "该标注任务暂无标注数据，无法执行规范检查", data={"annotation_task_id": annotation_task_id}
        )
    allowed = _allowed_labels(task.task_type)

    violations: list[dict[str, Any]] = []
    confidences: list[float] = []
    for row in rows:
        items = _flatten_items(row.annotation_data or {})
        if not items:
            violations.append({"annotation_id": row.annotation_id, "rule": "missing_result",
                               "field": "result", "count": 1})
            continue
        for item in items:
            violations.extend(
                _check_item(row, item, task.task_type, allowed)
            )
        if row.confidence is not None:
            confidences.append(float(row.confidence))

    issue_count = sum(int(item.get("count") or 0) for item in violations)
    sample_count = len(rows)
    spec_ok_ratio = max(0.0, 1.0 - issue_count / max(sample_count, 1))
    score = _quality_score(spec_ok_ratio, confidences)
    result = {
        "violations": _merge_violations(violations),
        "confidence_distribution": _confidence_distribution(confidences),
        "suggestion": _suggestion(issue_count, score, rows),
        "spec_ok_ratio": round(spec_ok_ratio, 4),
    }
    payload = await _persist(
        session,
        annotation_task_id=annotation_task_id,
        check_type=AnnotationQualityCheckType.SPEC_CHECK.value,
        method=AnnotationQualityMethod.RULE_ENGINE.value,
        sample_size=sample_count,
        issue_count=issue_count,
        quality_score=score,
        passed=score >= ANNOTATION_QUALITY_THRESHOLD,
        result=result,
        checked_by=checked_by,
    )
    logger.info(
        "annotation_spec_check | task=%s | issues=%d | score=%s", annotation_task_id, issue_count, score
    )
    return payload


def _check_item(row: Annotation, item: dict[str, Any], task_type: str, allowed: list[str]) -> list[dict[str, Any]]:
    """单条标注项规则校验（违规清单）。"""
    found: list[dict[str, Any]] = []
    label = _item_label(item)
    text = _item_field(item, "text", "transcription")
    value = _item_field(item, "value", "output")

    def _add(rule: str, field: str, count: int = 1) -> None:
        found.append({"annotation_id": row.annotation_id, "rule": rule, "field": field, "count": count})

    if task_type == "bbox":
        for axis in ("x", "y", "width", "height"):
            coordinate = _item_field(item, axis, f"{axis}%")
            if coordinate is None:
                _add("missing_required_attr", axis)
                continue
            try:
                number = float(coordinate)
            except (TypeError, ValueError):
                _add("bbox_not_numeric", axis)
                continue
            if not (BBOX_MIN <= number <= BBOX_MAX):
                _add("bbox_out_of_range", axis)
        return found

    if task_type == "ner":
        start, end = _item_field(item, "start"), _item_field(item, "end")
        text_length = len(str(text)) if text else 0
        if start is None or end is None:
            _add("missing_required_attr", "start/end")
        else:
            try:
                if not (0 <= int(start) < int(end) <= max(text_length, 1)):
                    _add("ner_span_out_of_range", "start/end")
            except (TypeError, ValueError):
                _add("ner_span_not_numeric", "start/end")

    if label in (None, ""):
        _add("missing_required_attr", "label")
    elif allowed and str(label) not in allowed:
        _add("label_not_allowed", "label")

    if task_type == "transcription" and not text:
        _add("missing_required_attr", "text")
    if task_type == "relation" and (_item_field(item, "from_id") is None or _item_field(item, "to_id") is None):
        _add("missing_required_attr", "from_id/to_id")
    if value in (None, "") and text in (None, ""):
        _add("missing_required_attr", "value")

    duration = _item_field(item, "duration", "audio_duration")
    if task_type == "transcription" and text and duration:
        try:
            expected_min_chars = float(duration) * 1.0  # 1 字/秒的保守下限（中文语速 3~5 字/秒）
            if len(str(text)) < expected_min_chars * 0.3:
                _add("transcription_duration_mismatch", "text/duration")
        except (TypeError, ValueError):
            pass
    return found


def _merge_violations(violations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """同标注 + 同规则合并计数（减少响应体积）。"""
    merged: dict[tuple[str, str, str], dict[str, Any]] = {}
    for item in violations:
        key = (str(item.get("annotation_id")), str(item.get("rule")), str(item.get("field")))
        if key in merged:
            merged[key]["count"] = int(merged[key]["count"]) + int(item.get("count") or 1)
        else:
            merged[key] = dict(item)
    return list(merged.values())


def _confidence_distribution(confidences: Iterable[float]) -> dict[str, int]:
    buckets = {key: 0 for key in CONFIDENCE_BUCKETS}
    for value in confidences:
        if value < 0.6:
            buckets["<0.6"] += 1
        elif value < 0.85:
            buckets["0.6-0.85"] += 1
        else:
            buckets[">=0.85"] += 1
    return buckets


def _suggestion(issue_count: int, score: float, rows: list[Annotation]) -> dict[str, Any]:
    """返工/复训建议（评分低于阈值时给出返工清单）。"""
    rework: list[str] = []
    if score < ANNOTATION_QUALITY_THRESHOLD:
        rework = [row.annotation_id for row in rows if row.confidence is not None and float(row.confidence) < 0.6]
    return {
        "rework_annotation_ids": rework[:50],
        "retrain_suggestion": issue_count > max(len(rows) * 0.1, 5),
    }


def _quality_score(spec_ok_ratio: float, confidences: list[float],
                   consistency: Optional[float] = None) -> float:
    """综合评分：规范 + 一致性（可选）+ 置信度加权，阈值 0.85 与置信度分级审核同口径。"""
    confidence_avg = (sum(confidences) / len(confidences)) if confidences else 0.6
    if consistency is None:
        score = spec_ok_ratio * 0.7 + confidence_avg * 0.3
    else:
        score = (
            spec_ok_ratio * WEIGHT_SPEC + consistency * WEIGHT_CONSISTENCY + confidence_avg * WEIGHT_CONFIDENCE
        )
    return round(min(max(score, 0.0), 1.0), 4)


# ---------------------------------------------------------------- R2 一致性验证
@log_calls
async def run_consistency_check(
    session: AsyncSession,
    annotation_task_id: str,
    *,
    method: Optional[str] = None,
    reference_annotation_ids: Optional[list[str]] = None,
    sample_size: Optional[int] = None,
    checked_by: Optional[str] = None,
) -> dict[str, Any]:
    """R2 一致性验证：标注员间 Kappa（≥2 名标注员）或人机交叉一致性（降级路径）。"""
    task = await _require_task(session, annotation_task_id)
    rows = await _load_annotations(session, annotation_task_id, sample_size)
    if not rows:
        raise BadRequestError(
            "该标注任务暂无标注数据，无法执行一致性验证", data={"annotation_task_id": annotation_task_id}
        )
    allowed = _allowed_labels(task.task_type)

    groups = _group_by_item(rows)
    pairs = _annotator_pairs(groups)
    mismatch_pairs: list[dict[str, Any]] = []
    if pairs:
        labels_a, labels_b = [], []
        for (row_a, item_a), (row_b, item_b) in pairs:
            label_a, label_b = _item_label(item_a), _item_label(item_b)
            labels_a.append(str(label_a))
            labels_b.append(str(label_b))
            if str(label_a) != str(label_b):
                mismatch_pairs.append({
                    "annotation_id": row_a.annotation_id,
                    "reference_id": row_b.annotation_id,
                    "field": "label",
                    "a": str(label_a),
                    "b": str(label_b),
                })
        kappa = cohen_kappa(labels_a, labels_b)
        agreement = _agreement_ratio(labels_a, labels_b)
        used_method = method or AnnotationQualityMethod.COHEN_KAPPA.value
    else:
        # 降级：人机一致性（annotations.confidence/规则复检），method 标注实际使用方式
        labels_a, labels_b = [], []
        for row in rows:
            items = _flatten_items(row.annotation_data or {})
            for item in items:
                predicted = _rule_guess(str(_item_field(item, "text", "value") or ""), allowed)
                if predicted is None:
                    continue
                labels_a.append(str(_item_label(item)))
                labels_b.append(predicted)
                if str(_item_label(item)) != predicted:
                    mismatch_pairs.append({
                        "annotation_id": row.annotation_id,
                        "reference_id": "rule_engine",
                        "field": "label",
                        "a": str(_item_label(item)),
                        "b": predicted,
                    })
        kappa = cohen_kappa(labels_a, labels_b)
        agreement = _agreement_ratio(labels_a, labels_b)
        used_method = method or AnnotationQualityMethod.CROSS_ANNOTATION.value

    confidences = [float(row.confidence) for row in rows if row.confidence is not None]
    score = _quality_score(
        max(0.0, 1.0 - len(mismatch_pairs) / max(len(labels_a) or 1, 1)), confidences, consistency=max(kappa, 0.0)
    )
    result = {
        "mismatch_pairs": mismatch_pairs[:50],
        "paired_items": len(labels_a),
        "annotator_count": _annotator_count(groups),
        "degraded_to_human_machine": not pairs,
    }
    payload = await _persist(
        session,
        annotation_task_id=annotation_task_id,
        check_type=AnnotationQualityCheckType.CONSISTENCY_CHECK.value,
        method=used_method,
        sample_size=len(rows),
        issue_count=len(mismatch_pairs),
        kappa=kappa,
        agreement_ratio=agreement,
        quality_score=score,
        passed=kappa >= 0.8,  # 契约：Kappa ≥0.8 判定一致性良好
        result=result,
        checked_by=checked_by,
    )
    logger.info(
        "annotation_consistency_check | task=%s | method=%s | kappa=%s | agreement=%s",
        annotation_task_id, used_method, kappa, agreement,
    )
    return payload


def _group_by_item(rows: list[Annotation]) -> dict[str, list[tuple[Annotation, dict[str, Any]]]]:
    """按标注对象（文本片段）分组，供标注员间对比。"""
    groups: dict[str, list[tuple[Annotation, dict[str, Any]]]] = {}
    for row in rows:
        data = row.annotation_data or {}
        source = data.get("data") or {}
        key = str(source.get("text") or _item_field(
            (_flatten_items(data) or [{}])[0], "text", "value") or row.material_id or row.annotation_id)[:120]
        for item in _flatten_items(data):
            groups.setdefault(key, []).append((row, item))
    return groups


def _annotator_pairs(
    groups: dict[str, list[tuple[Annotation, dict[str, Any]]]]
) -> list[tuple[tuple[Annotation, dict[str, Any]], tuple[Annotation, dict[str, Any]]]]:
    """同一对象不同标注员的成对样本。"""
    pairs: list[tuple[tuple[Annotation, dict[str, Any]], tuple[Annotation, dict[str, Any]]]] = []
    for items in groups.values():
        if len(items) < 2:
            continue
        for index in range(len(items) - 1):
            left = items[index]
            right = items[index + 1]
            if _annotator_of(left[0].annotation_data or {}, [left[1]], left[0]) != _annotator_of(
                right[0].annotation_data or {}, [right[1]], right[0]
            ):
                pairs.append((left, right))
    return pairs


def _annotator_count(groups: dict[str, list[tuple[Annotation, dict[str, Any]]]]) -> int:
    annotators: set[str] = set()
    for items in groups.values():
        for row, item in items:
            annotators.add(_annotator_of(row.annotation_data or {}, [item], row))
    return len(annotators)


def _rule_guess(text: str, allowed: list[str]) -> Optional[str]:
    """规则式复检（人机一致性的机器侧）：关键词命中即给出标签猜测。"""
    if not text:
        return None
    keywords = {
        "危害因素": ["苯", "粉尘", "噪声", "毒物", "高温", "危害因素"],
        "岗位": ["岗位", "工种", "操作工", "车间"],
        "采样点": ["采样点", "点位", "测点"],
        "仪器": ["仪器", "设备", "泵"],
        "数值": ["mg", "ppm", "db", "浓度", "值"],
    }
    for label in allowed:
        for keyword in keywords.get(label, []):
            if keyword in text.lower():
                return label
    return None


def cohen_kappa(labels_a: list[str], labels_b: list[str]) -> float:
    """Cohen's Kappa（手工实现，避免引入 sklearn 依赖；样本不足返回 0.0）。"""
    if not labels_a or len(labels_a) != len(labels_b):
        return 0.0
    categories = sorted(set(labels_a) | set(labels_b))
    index_of = {category: position for position, category in enumerate(categories)}
    size = len(categories)
    matrix = [[0] * size for _ in range(size)]
    for left, right in zip(labels_a, labels_b):
        matrix[index_of[left]][index_of[right]] += 1
    total = float(len(labels_a))
    observed = sum(matrix[i][i] for i in range(size)) / total
    row_sums = [sum(row) for row in matrix]
    col_sums = [sum(matrix[row][col] for row in range(size)) for col in range(size)]
    expected = sum(row_sums[i] * col_sums[i] for i in range(size)) / (total * total)
    if expected >= 1.0:
        return 1.0
    return round((observed - expected) / (1 - expected), 4) if expected < 1 else 1.0


def _agreement_ratio(labels_a: list[str], labels_b: list[str]) -> float:
    if not labels_a:
        return 0.0
    same = sum(1 for left, right in zip(labels_a, labels_b) if left == right)
    return round(same / len(labels_a), 4)


# ---------------------------------------------------------------- R3 综合评分与概览
@log_calls
async def run_quality_score(
    session: AsyncSession, annotation_task_id: str, *, checked_by: Optional[str] = None
) -> dict[str, Any]:
    """综合质量评分：汇总最近一次规范检查与一致性检查 + 置信度分布。"""
    await _require_task(session, annotation_task_id)
    history = (
        await session.execute(
            # MT-B2 S-03：质量检查历史补租户过滤（任务已归属校验，纵深防御）
            apply_tenant_filter(
                select(AnnotationQualityCheck)
                .where(AnnotationQualityCheck.annotation_task_id == annotation_task_id)
                .order_by(AnnotationQualityCheck.created_at.desc()),
                AnnotationQualityCheck,
            )
        )
    ).scalars().all()
    spec = next((row for row in history if row.check_type == AnnotationQualityCheckType.SPEC_CHECK.value), None)
    consistency = next(
        (row for row in history if row.check_type == AnnotationQualityCheckType.CONSISTENCY_CHECK.value), None
    )
    spec_ratio = 1.0 - min((spec.issue_count or 0) / max(spec.sample_size or 1, 1), 1.0) if spec else 0.6
    consistency_value = max(consistency.kappa, 0.0) if consistency and consistency.kappa is not None else None
    confidences = [
        float(value) for value in (
            await session.execute(
                select(Annotation.confidence).where(
                    Annotation.annotation_task_id == annotation_task_id,
                    Annotation.confidence.is_not(None),
                )
            )
        ).scalars().all()
    ]
    score = _quality_score(spec_ratio, confidences, consistency=consistency_value)
    payload = await _persist(
        session,
        annotation_task_id=annotation_task_id,
        check_type=AnnotationQualityCheckType.QUALITY_SCORE.value,
        method=AnnotationQualityMethod.WEIGHTED_SUMMARY.value,
        sample_size=len(confidences),
        issue_count=(spec.issue_count if spec else 0) or 0,
        quality_score=score,
        passed=score >= ANNOTATION_QUALITY_THRESHOLD,
        result={
            "weights": {"spec": WEIGHT_SPEC, "consistency": WEIGHT_CONSISTENCY, "confidence": WEIGHT_CONFIDENCE},
            "threshold": ANNOTATION_QUALITY_THRESHOLD,
            "spec_check_id": spec.check_id if spec else None,
            "consistency_check_id": consistency.check_id if consistency else None,
            "avg_confidence": round(sum(confidences) / len(confidences), 4) if confidences else None,
        },
        checked_by=checked_by,
    )
    logger.info("annotation_quality_score | task=%s | score=%s", annotation_task_id, score)
    return payload


@log_calls
async def quality_overview(session: AsyncSession, annotation_task_id: str) -> dict[str, Any]:
    """R3 质量概览：最新评分 + 历史检查记录 + 标注统计。"""
    task = await _require_task(session, annotation_task_id)
    rows = await _load_annotations(session, annotation_task_id)
    history_rows = (
        await session.execute(
            # MT-B2 S-03：质量检查历史补租户过滤（同 run_quality_score 口径）
            apply_tenant_filter(
                select(AnnotationQualityCheck)
                .where(AnnotationQualityCheck.annotation_task_id == annotation_task_id)
                .order_by(AnnotationQualityCheck.created_at.desc())
                .limit(50),
                AnnotationQualityCheck,
            )
        )
    ).scalars().all()

    latest: dict[str, Any] = {}
    for row in history_rows:
        latest.setdefault(row.check_type, {
            "check_id": row.check_id,
            "check_type": row.check_type,
            "method": row.method,
            "quality_score": row.quality_score,
            "kappa": row.kappa,
            "agreement_ratio": row.agreement_ratio,
            "issue_count": row.issue_count,
            "passed": row.passed,
            "checked_at": row.checked_at,
        })
    overall = latest.get(AnnotationQualityCheckType.QUALITY_SCORE.value) or {}
    confidences = [float(row.confidence) for row in rows if row.confidence is not None]
    return {
        "annotation_task_id": annotation_task_id,
        "latest": {
            "spec_check": latest.get(AnnotationQualityCheckType.SPEC_CHECK.value),
            "consistency_check": latest.get(AnnotationQualityCheckType.CONSISTENCY_CHECK.value),
            "quality_score": overall.get("quality_score"),
            "passed": overall.get("passed"),
        },
        "history": [
            {
                "check_id": row.check_id,
                "check_type": row.check_type,
                "method": row.method,
                "sample_size": row.sample_size,
                "issue_count": row.issue_count,
                "kappa": row.kappa,
                "agreement_ratio": row.agreement_ratio,
                "quality_score": row.quality_score,
                "passed": row.passed,
                "checked_at": row.checked_at,
            }
            for row in history_rows
        ],
        "annotation_count": len(rows),
        "avg_confidence": round(sum(confidences) / len(confidences), 4) if confidences else None,
        "task_status": task.status,
    }


# ---------------------------------------------------------------- 落库
@log_calls
async def quality_summary(session: AsyncSession, annotation_task_id: str) -> dict[str, Any]:
    """J3 扩展用轻量摘要：``{quality_score, passed, last_checked_at}``（无记录时返回 None 值）。

    MT-B2 S-03：严格租户过滤（无路由层父级校验的直连出口，服务层自收口）。
    """
    row = (
        await session.execute(
            apply_tenant_filter(
                select(AnnotationQualityCheck)
                .where(AnnotationQualityCheck.annotation_task_id == annotation_task_id)
                .order_by(AnnotationQualityCheck.created_at.desc())
                .limit(1),
                AnnotationQualityCheck,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return {"quality_score": None, "passed": None, "last_checked_at": None}
    return {
        "quality_score": row.quality_score,
        "passed": row.passed,
        "last_checked_at": row.checked_at,
    }


async def _persist(
    session: AsyncSession,
    *,
    annotation_task_id: str,
    check_type: str,
    method: Optional[str],
    sample_size: int,
    issue_count: int,
    quality_score: Optional[float],
    passed: Optional[bool],
    result: dict[str, Any],
    checked_by: Optional[str],
    kappa: Optional[float] = None,
    agreement_ratio: Optional[float] = None,
) -> dict[str, Any]:
    """写入检查记录并组装契约响应结构。"""
    check_id = new_uuid()
    now = datetime.now(timezone.utc)
    session.add(AnnotationQualityCheck(
        check_id=check_id,
        annotation_task_id=annotation_task_id,
        check_type=check_type,
        method=method,
        sample_size=sample_size,
        issue_count=issue_count,
        kappa=kappa,
        agreement_ratio=agreement_ratio,
        quality_score=quality_score,
        passed=passed,
        result=result,
        checked_by=checked_by or "system",
        checked_at=now,
        trace_id=get_trace_id() or new_trace_id(),
        # MT-B2 S-03：检查记录落租户归属（auth-off / 系统任务空 dict 行为不变）
        **tenant_values(AnnotationQualityCheck),
    ))
    await session.flush()
    return {
        "check_id": check_id,
        "annotation_task_id": annotation_task_id,
        "check_type": check_type,
        "method": method,
        "sample_size": sample_size,
        "issue_count": issue_count,
        "kappa": kappa,
        "agreement_ratio": agreement_ratio,
        "quality_score": quality_score,
        "passed": passed,
        "result": result,
        "checked_by": checked_by or "system",
        "trace_id": get_trace_id() or new_trace_id(),
    }
