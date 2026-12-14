# -*- coding: utf-8 -*-
"""检测任务管理接口（A1~A5，DT-01~06）。

MT-02 功能包门控：本路由组挂 ``require_menu("/tasks")``（未分配「检测任务」
功能包的租户一律 403；auth-off 直通、平台身份不受限，见 core/tenant.py）。
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import CurrentUser, DbSession, PageParams
from app.core.tenant import require_menu
from app.schemas.business import DetectionTaskCreate, DetectionTaskUpdate
from app.schemas.common import UnifiedResponse
from app.services import detection_task_service as service
from app.utils.pagination import build_page_data

router = APIRouter(
    prefix="/api/detection-tasks", tags=["detection-tasks"],
    dependencies=[Depends(require_menu("/tasks"))],  # MT-02 功能包门控
)


def _summary(task) -> dict:  # noqa: ANN001 - ORM 模型
    return {
        "task_id": task.task_id,
        "task_no": task.task_no,
        "client_name": task.client_name,
        "detection_type": task.detection_type,
        "industry_type": task.industry_type,
        "task_status": task.task_status,
        "created_at": task.created_at,
    }


@router.post("", response_model=UnifiedResponse, summary="A1 创建检测任务")
async def create_task(payload: DetectionTaskCreate, session: DbSession, user: CurrentUser) -> dict:
    """创建检测任务并生成业务编号（DT-01）。"""
    task = await service.create_task(
        session,
        client_name=payload.client_name,
        detection_type=payload.detection_type,
        industry_type=payload.industry_type,
        process_desc=payload.process_desc,
        creator_id=user,
    )
    await session.commit()
    return {"code": 0, "message": "success", "data": _summary(task)}


@router.get("", response_model=UnifiedResponse, summary="A2 任务分页列表")
async def list_tasks(
    session: DbSession,
    page: PageParams,
    status: Optional[str] = Query(default=None, description="任务状态"),
    industry_type: Optional[str] = Query(default=None, description="行业类型"),
    keyword: Optional[str] = Query(default=None, description="委托单位名称模糊匹配"),
) -> dict:
    """任务分页列表（DT-02）。"""
    rows, total = await service.list_tasks(
        session, status=status, industry_type=industry_type, keyword=keyword, page=page[0], page_size=page[1]
    )
    return {"code": 0, "message": "success", "data": build_page_data([_summary(r) for r in rows], page[0], page[1], total)}


@router.get("/{task_id}", response_model=UnifiedResponse, summary="A3 任务详情")
async def get_task(task_id: str, session: DbSession) -> dict:
    """任务详情（含关联资料 / AI 结果 / 报告计数，DT-03）。"""
    detail = await service.get_task_detail(session, task_id)
    data = _summary(detail["task"])
    task = detail["task"]
    data.update({
        "process_desc": task.process_desc,
        "creator_id": task.creator_id,
        "materials_count": detail["materials_count"],
        "ai_results_count": detail["ai_results_count"],
        "reports_count": detail["reports_count"],
        "updated_at": task.updated_at,
    })
    return {"code": 0, "message": "success", "data": data}


@router.put("/{task_id}", response_model=UnifiedResponse, summary="A4 更新任务")
async def update_task(
    task_id: str, payload: DetectionTaskUpdate, session: DbSession, user: CurrentUser
) -> dict:
    """更新任务基础信息；状态流转非法返回 40901（DT-04/DT-06）。"""
    changes = payload.model_dump(exclude_none=True)
    task = await service.update_task(session, task_id, changes, operator_id=user)
    await session.commit()
    return {"code": 0, "message": "success", "data": _summary(task)}


@router.delete("/{task_id}", response_model=UnifiedResponse, summary="A5 删除任务")
async def delete_task(task_id: str, session: DbSession, response: Response) -> dict:
    """删除任务：级联删除资料与拆分结果，保留审核/LLM 日志（DT-05）。"""
    result = await service.delete_task(session, task_id)
    await session.commit()
    return {"code": 0, "message": "success", "data": result}
