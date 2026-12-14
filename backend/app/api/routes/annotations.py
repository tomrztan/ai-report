# -*- coding: utf-8 -*-
"""标注管理接口（J1~J6，AN-01/02/03/05）与标注质量控制（R1~R3，AN-04）。

MT-B2 require_menu 挂载清单：本路由组挂 require_menu("/annotations")。
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession, PageParams
from app.core.tenant import require_menu
from app.models import Annotation, AnnotationTask
from app.schemas.gov import AnnotationCreateRequest, AnnotationSubmitRequest
from app.schemas.p1 import AnnotationConsistencyRequest, AnnotationSpecCheckRequest
from app.services import annotation_quality_service, annotation_service
from app.utils.logging import get_logger
from app.utils.pagination import build_page_data, paginate

router = APIRouter(
    prefix="/api/annotations", tags=["annotations"],
    dependencies=[Depends(require_menu("/annotations"))],  # MT-B2 功能包门控
)


def _summary(row: AnnotationTask) -> dict:
    return {
        "annotation_task_id": row.annotation_task_id,
        "material_id": row.material_id,
        "task_id": row.task_id,
        "task_type": row.task_type,
        "assigned_to": row.assigned_to,
        "status": row.status,
        "label_studio_project_id": row.label_studio_project_id,
        "label_studio_task_id": row.label_studio_task_id,
        "due_date": row.due_date,
        "created_at": row.created_at,
    }


@router.post("", summary="J1 创建标注任务（含 Label Studio 同步）")
async def create_annotation_tasks(
    payload: AnnotationCreateRequest, session: DbSession, user: CurrentUser
) -> dict:
    """创建标注任务（AN-01/AN-02）：每个资料一条任务；未配置 Label Studio 时降级本地标注。"""
    result = await annotation_service.create_annotation_tasks(
        session, annotation_type=payload.annotation_type, material_ids=payload.material_ids,
        task_id=payload.task_id, assigned_to=payload.assigned_to, due_date=payload.due_date,
    )
    await session.commit()
    return {"code": 0, "message": "success", "data": result}


@router.get("", summary="J2 标注任务分页列表")
async def list_annotation_tasks(
    session: DbSession,
    page: PageParams,
    task_id: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    task_type: Optional[str] = Query(default=None),
    assigned_to: Optional[str] = Query(default=None),
) -> dict:
    """标注任务分页列表（AN-02）。"""
    rows, total = await annotation_service.list_annotation_tasks(
        session, task_id=task_id, status=status, task_type=task_type,
        assigned_to=assigned_to, page=page[0], page_size=page[1],
    )
    return {"code": 0, "message": "success", "data": build_page_data([_summary(r) for r in rows], page[0], page[1], total)}


@router.get("/{annotation_id}", summary="J3 标注任务详情（P1 起含 quality_summary）")
async def get_annotation_task(annotation_id: str, session: DbSession) -> dict:
    """标注任务详情（含已提交标注数据）。

    P1 扩展（契约 §3.2 J3）：响应新增 ``quality_summary:{quality_score, passed, last_checked_at}``。
    """
    row = await annotation_service.get_annotation_task(session, annotation_id)
    annotations = (
        await session.execute(
            select(Annotation).where(Annotation.annotation_task_id == annotation_id)
        )
    ).scalars().all()
    return {
        "code": 0,
        "message": "success",
        "data": {
            **_summary(row),
            "completed_at": row.completed_at,
            "quality_summary": await annotation_quality_service.quality_summary(session, annotation_id),
            "annotations": [
                {
                    "annotation_id": item.annotation_id,
                    "annotation_type": item.annotation_type,
                    "annotation_data": item.annotation_data,
                    "confidence": item.confidence,
                    "review_status": item.review_status,
                    "reviewed_by": item.reviewed_by,
                    "reviewed_at": item.reviewed_at,
                }
                for item in annotations
            ],
        },
    }


# ---------------------------------------------------------------- R1~R3 标注质量控制（AN-04）
@router.post("/{annotation_id}/quality-check", summary="R1 标注规范检查 + 质量评分（AN-04）")
async def run_quality_check(
    annotation_id: str, payload: AnnotationSpecCheckRequest, session: DbSession, user: CurrentUser
) -> dict:
    """规范检查（标签枚举/必填属性/几何合法性/转录时长匹配）或综合质量评分。"""
    if payload.check_type == "quality_score":
        result = await annotation_quality_service.run_quality_score(session, annotation_id, checked_by=user)
    else:
        result = await annotation_quality_service.run_spec_check(
            session, annotation_id, sample_size=payload.sample_size, checked_by="system"
        )
    await session.commit()
    return {"code": 0, "message": "success", "data": result}


@router.post("/{annotation_id}/consistency-check", summary="R2 一致性验证（多标注员/人机交叉 Kappa）")
async def run_consistency_check(
    annotation_id: str, payload: AnnotationConsistencyRequest, session: DbSession, user: CurrentUser
) -> dict:
    """一致性验证：标注员 ≥2 时计算 Kappa，否则降级为人机一致性（method 标注实际方式）。"""
    result = await annotation_quality_service.run_consistency_check(
        session, annotation_id, method=payload.method,
        reference_annotation_ids=payload.reference_annotation_ids,
        sample_size=payload.sample_size, checked_by="system",
    )
    await session.commit()
    return {"code": 0, "message": "success", "data": result}


@router.get("/{annotation_id}/quality", summary="R3 标注质量概览（最新评分 + 历史）")
async def get_quality_overview(annotation_id: str, session: DbSession) -> dict:
    """质量概览：最新规范/一致性/综合评分与历史检查记录。"""
    return {
        "code": 0,
        "message": "success",
        "data": await annotation_quality_service.quality_overview(session, annotation_id),
    }


@router.post("/{annotation_id}/submit", summary="J4 提交标注结果（AN-03）")
async def submit_annotation(
    annotation_id: str, payload: AnnotationSubmitRequest, session: DbSession, user: CurrentUser
) -> dict:
    """提交标注结果（AN-03）：写 annotations，任务状态置 completed。"""
    result = await annotation_service.submit_annotation(
        session, annotation_id, annotation_data=payload.annotation_data,
        confidence=payload.confidence, submitted_by=user,
    )
    await session.commit()
    return {"code": 0, "message": "success", "data": result}


@router.post("/{annotation_id}/sync", summary="J5 与 Label Studio 同步（AN-01）")
async def sync_annotation(annotation_id: str, session: DbSession) -> dict:
    """与 Label Studio 同步（拉取标注结果/状态）；未配置时按本地模式返回。"""
    result = await annotation_service.sync_with_label_studio(session, annotation_id)
    await session.commit()
    return {"code": 0, "message": "success", "data": result}


@router.get("/{annotation_id}/export", summary="J6 导出标注数据（AN-05）")
async def export_annotations(
    annotation_id: str,
    session: DbSession,
    format: str = Query(default="json", description="label_studio / json / csv"),
) -> Response:
    """导出标注数据（AN-05：Label Studio 格式 / JSON / CSV）。"""
    content, media_type, filename = await annotation_service.export_annotations(
        session, annotation_id, export_format=format
    )
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
