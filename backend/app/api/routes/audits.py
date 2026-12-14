# -*- coding: utf-8 -*-
"""置信度审核接口（G1~G4，CF-01~03）。

MT-02 功能包门控：本路由组挂 ``require_menu("/audits")``（未分配「置信度审核」
功能包的租户一律 403；auth-off 直通、平台身份不受限，见 core/tenant.py）。
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query

from app.api.deps import CurrentUser, DbSession, PageParams
from app.constants import TriggerType
from app.core.tenant import require_menu
from app.schemas.gov import FieldLabelsRequest, ReviewDecisionRequest
from app.services import audit_service, field_label_service
from app.utils.pagination import build_page_data

router = APIRouter(
    prefix="/api/audits", tags=["audits"],
    dependencies=[Depends(require_menu("/audits"))],  # MT-02 功能包门控
)


def _summary(row) -> dict:  # noqa: ANN001 - AiResult
    return {
        "audit_id": row.result_id,
        "task_id": row.task_id,
        "session_id": row.session_id,
        "generation_type": row.generation_type,
        "confidence_score": row.confidence_score,
        "review_strategy": row.review_strategy,
        "review_status": row.review_status,
        "reviewer_id": row.reviewer_id,
        "created_at": row.created_at,
    }


@router.get("", summary="G1 审核任务分页列表")
async def list_audits(
    session: DbSession,
    page: PageParams,
    status: Optional[str] = Query(default=None, description="review_status"),
    review_strategy: Optional[str] = Query(default=None),
    confidence_min: Optional[float] = Query(default=None, ge=0, le=1),
    confidence_max: Optional[float] = Query(default=None, ge=0, le=1),
    generation_type: Optional[str] = Query(default=None),
    task_id: Optional[str] = Query(default=None),
) -> dict:
    """审核任务分页列表（``{audit_id}`` = ``ai_results.result_id``）。"""
    rows, total = await audit_service.list_audits(
        session, status=status, review_strategy=review_strategy, confidence_min=confidence_min,
        confidence_max=confidence_max, generation_type=generation_type, task_id=task_id,
        page=page[0], page_size=page[1],
    )
    return {"code": 0, "message": "success", "data": build_page_data([_summary(r) for r in rows], page[0], page[1], total)}


@router.get("/stats", summary="G4 置信度分布统计")
async def audit_stats(session: DbSession) -> dict:
    """置信度分布统计（分桶 / 策略分布 / 状态分布 / 平均分 / 待审数）。"""
    return {"code": 0, "message": "success", "data": await audit_service.audit_stats(session)}


# ---- 字段级人工标注（2026-10-09 准确率真值闭环）--------------------------------
# 注意：/field-label-stats 为静态路径，必须注册在 /{audit_id} 之前（FastAPI 按注册
# 顺序匹配，否则会被详情路由吞掉）。

@router.get("/field-label-stats", summary="字段标注统计（真值准确率）")
async def field_label_stats(
    session: DbSession,
    date_from: Optional[str] = Query(default=None, description="起始日期 YYYY-MM-DD"),
    date_to: Optional[str] = Query(default=None, description="截止日期 YYYY-MM-DD"),
) -> dict:
    """按模板聚合真值准确率 = correct / (correct + wrong)（unknown 不入分母）。"""
    from datetime import datetime as _dt

    def _parse(value: Optional[str]) -> Optional["object"]:
        if not value:
            return None
        try:
            return _dt.strptime(value, "%Y-%m-%d")
        except ValueError:
            return None

    data = await field_label_service.label_stats(
        session, date_from=_parse(date_from), date_to=_parse(date_to),
    )
    return {"code": 0, "message": "success", "data": data}


@router.get("/{audit_id}/field-labels", summary="取结果字段标注")
async def get_field_labels(audit_id: str, session: DbSession) -> dict:
    """取单个结果的全部字段级人工标注。"""
    return {"code": 0, "message": "success", "data": await field_label_service.get_labels(session, audit_id)}


@router.put("/{audit_id}/field-labels", summary="提交字段标注（整结果替换，幂等）")
async def replace_field_labels(
    audit_id: str, payload: FieldLabelsRequest, session: DbSession, user: CurrentUser
) -> dict:
    """提交字段级标注（正确/错误/无法判断），一次提交全量替换。"""
    data = await field_label_service.replace_labels(
        session, audit_id,
        [item.model_dump() for item in payload.labels],
        operator_id=user,
    )
    await session.commit()
    return {"code": 0, "message": "success", "data": data}


@router.get("/{audit_id}", summary="G2 审核详情（含置信度明细）")
async def get_audit(audit_id: str, session: DbSession) -> dict:
    """审核详情（含置信度明细与模板 Schema 对照）。"""
    return {"code": 0, "message": "success", "data": await audit_service.audit_detail(session, audit_id)}


@router.post("/{audit_id}/review", summary="G3 提交人工审核结论")
async def review_audit(
    audit_id: str, payload: ReviewDecisionRequest, session: DbSession, user: CurrentUser
) -> dict:
    """提交人工审核结论：写 ai_results + audit_logs，并联动任务状态（CF-03 / DT-06）。"""
    trigger = (
        TriggerType.SAMPLING.value
        if (await audit_service.get_audit(session, audit_id)).review_strategy == "sampling_review"
        else TriggerType.MANUAL.value
    )
    result = await audit_service.submit_review(
        session, audit_id=audit_id, approved=payload.approved, comment=payload.comment,
        corrected_data=payload.corrected_data, operator_id=user, trigger_type=trigger,
    )
    await session.commit()
    return {"code": 0, "message": "success", "data": result}
