# -*- coding: utf-8 -*-
"""标注管理服务（AN-01 Label Studio 集成 / AN-02 任务管理 / AN-03 标注执行 / AN-05 数据导出）。

降级策略（强制要求：未配置 LS_TOKEN / LS_URL 时不报 500）：
- 未配置 Label Studio → 本地标注模式（不写 label_studio_* 字段，``integration='local'``），
  任务创建 / 提交 / 导出全部可用；
- 已配置 → 创建 LS 项目与任务并回填 ``label_studio_project_id`` / ``label_studio_task_id``，
  失败时降级为本地模式并记录告警。
"""

from __future__ import annotations

import base64
import csv
import io
import json
import time
import uuid
from typing import Any, Optional

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.constants import AnnotationTaskStatus, ErrorCode
from app.core.errors import NotFoundError
from app.core.tenant import apply_tenant_filter, tenant_values
from app.models import Annotation, AnnotationTask, RawMaterial
from app.utils.logging import get_logger, log_calls
from app.utils.pagination import paginate

logger = get_logger(__name__)


def new_uuid() -> str:
    return str(uuid.uuid4())


class LabelStudioClient:
    """Label Studio 轻客户端（未配置时 ``available=False``）。

    令牌兼容两种形态（Label Studio ≥1.13 采用 JWT 认证）：
    - legacy token（非 JWT）：直接以 ``Authorization: Token <token>`` 调用（现状行为）；
    - JWT refresh token（payload ``token_type=refresh``）：每次请求前经
      ``POST /api/token/refresh`` 换取短期 access token（提前 30s 刷新），
      以 ``Authorization: Bearer <access>`` 调用——refresh token 本身不能直接调 API。
    """

    def __init__(self) -> None:
        settings = get_settings()
        self.base_url = settings.label_studio_url
        self.token = settings.label_studio_token
        self.available = settings.label_studio_ready
        self._access_token: Optional[str] = None
        self._access_expires_at: float = 0.0

    @staticmethod
    def _jwt_payload(token: str) -> Optional[dict[str, Any]]:
        """解析 JWT payload（非 JWT / 解析失败返回 None）。"""
        parts = (token or "").split(".")
        if len(parts) != 3:
            return None
        try:
            padded = parts[1] + "=" * (-len(parts[1]) % 4)
            payload = json.loads(base64.urlsafe_b64decode(padded.encode("utf-8")))
            return payload if isinstance(payload, dict) else None
        except (ValueError, json.JSONDecodeError):
            return None

    def _is_refresh_jwt(self) -> bool:
        """配置令牌是否为需换发的 JWT refresh token。"""
        payload = self._jwt_payload(self.token or "")
        return bool(payload) and payload.get("token_type") == "refresh"

    def _access_exp(self, access_token: str) -> float:
        """读取 access token 过期时间（解析失败按 4 分钟保守估计）。"""
        payload = self._jwt_payload(access_token)
        exp = (payload or {}).get("exp")
        try:
            return float(exp) if exp else time.time() + 240
        except (TypeError, ValueError):
            return time.time() + 240

    async def _refresh_access_token(self) -> None:
        """用 refresh token 换取新的 access token（失败保留旧值走兜底）。"""
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                response = await client.post(
                    self.base_url.rstrip("/") + "/api/token/refresh",
                    json={"refresh": self.token},
                )
                response.raise_for_status()
                self._access_token = response.json()["access"]
                self._access_expires_at = self._access_exp(self._access_token) - 30
                logger.info("ls_access_token_refreshed")
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            logger.warning("ls_access_token_refresh_failed | error=%s", exc)

    async def _headers(self) -> dict[str, str]:
        """构造认证请求头（refresh token 场景自动换发短期 access token）。"""
        headers = {"Content-Type": "application/json"}
        if not self.token:
            return headers
        if not self._is_refresh_jwt():
            headers["Authorization"] = f"Token {self.token}"
            return headers
        if not self._access_token or time.time() >= self._access_expires_at:
            await self._refresh_access_token()
        if self._access_token:
            headers["Authorization"] = f"Bearer {self._access_token}"
        else:  # 换发失败兜底：按原方式发送（服务端 401 时走既有降级路径）
            headers["Authorization"] = f"Token {self.token}"
        return headers

    @log_calls
    async def ensure_project(self, name: str, task_type: str) -> Optional[str]:
        """获取或创建 Label Studio 项目，返回项目 ID（失败返回 None）。

        按标题精确匹配复用既有项目（部分部署对无参数的 /api/projects/{id}/tasks
        列表报 404，项目查重走 /api/projects 全列表）；避免每次解析资料都新建项目。
        """
        if not self.available:
            return None
        try:
            headers = await self._headers()
            async with httpx.AsyncClient(timeout=15) as client:
                listing = await client.get(
                    self.base_url.rstrip("/") + "/api/projects", headers=headers,
                )
                if listing.status_code == 200:
                    payload = listing.json()
                    rows = payload.get("results") if isinstance(payload, dict) else payload
                    for row in rows or []:
                        if row.get("title") == name:
                            return str(row["id"])
                response = await client.post(
                    self.base_url.rstrip("/") + "/api/projects/",
                    headers=headers,
                    json={"title": name, "label_config": _label_config(task_type)},
                )
                if response.status_code in (200, 201):
                    return str(response.json().get("id"))
                logger.warning("ls_project_create_failed | status=%s | body=%s", response.status_code, response.text[:200])
        except httpx.HTTPError as exc:
            logger.warning("ls_project_create_error | error=%s", exc)
        return None

    @log_calls
    async def create_task(
        self, project_id: str, *, text: str, meta: dict[str, Any]
    ) -> Optional[str]:
        """在项目中创建标注任务，返回 LS task ID（失败返回 None）。"""
        if not self.available:
            return None
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                response = await client.post(
                    self.base_url.rstrip("/") + f"/api/projects/{project_id}/import",
                    headers=await self._headers(),
                    json=[{"data": {"text": text[:8000], **{k: str(v) for k, v in meta.items()}}}],
                )
                if response.status_code in (200, 201):
                    tasks = response.json().get("tasks") or []
                    if tasks:
                        return str(tasks[0].get("id"))
                    # 新版 Label Studio import 响应只回 task_count 不回任务清单：
                    # 回查项目任务列表（按 id 倒序取最新导入的一条）。
                    # 用 /api/tasks?project= 列表端点——/api/projects/{id}/tasks 在
                    # 部分部署（空项目/无查询参数）时报 404。
                    headers = await self._headers()
                    listing = await client.get(
                        self.base_url.rstrip("/") + f"/api/tasks?project={project_id}&order=-id",
                        headers=headers,
                    )
                    if listing.status_code == 200:
                        payload = listing.json()
                        # 列表端点两种响应形态：裸数组（projects/{id}/tasks）或
                        # 包装对象 {total, tasks}（/api/tasks?project=）
                        rows = payload.get("tasks") if isinstance(payload, dict) else payload
                        if rows:
                            return str(rows[0].get("id"))
                    logger.warning("ls_task_id_resolve_failed | status=%s", listing.status_code)
                logger.warning("ls_task_import_failed | status=%s | body=%s", response.status_code, response.text[:200])
        except httpx.HTTPError as exc:
            logger.warning("ls_task_import_error | error=%s", exc)
        return None

    @log_calls
    async def pull_annotations(self, ls_task_id: str) -> list[dict[str, Any]]:
        """拉取 Label Studio 标注结果（未配置/失败返回空列表）。"""
        if not self.available:
            return []
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                response = await client.get(
                    self.base_url.rstrip("/") + f"/api/tasks/{ls_task_id}/",
                    headers=await self._headers(),
                )
                if response.status_code != 200:
                    logger.warning("ls_pull_failed | status=%s", response.status_code)
                    return []
                payload = response.json()
                return payload.get("annotations") or []
        except httpx.HTTPError as exc:
            logger.warning("ls_pull_error | error=%s", exc)
            return []


def _label_config(task_type: str) -> str:
    """按标注类型生成 Label Studio labeling config。"""
    if task_type == "relation":
        return ("<View><Text name=\"text\" value=\"$text\"/>"
                "<Relations name=\"relation\" toName=\"text\"/></View>")
    if task_type == "classification":
        return ("<View><Text name=\"text\" value=\"$text\"/>"
                "<Choices name=\"label\" toName=\"text\" allowNested=\"true\">"
                "<Choice value=\"职业病危害因素\"/><Choice value=\"防护措施\"/><Choice value=\"其他\"/></Choices></View>")
    return ("<View><Text name=\"text\" value=\"$text\"/>"
            "<Labels name=\"label\" toName=\"text\">"
            "<Label value=\"危害因素\"/><Label value=\"岗位\"/><Label value=\"采样点\"/>"
            "<Label value=\"仪器\"/><Label value=\"数值\"/></Labels></View>")


# ---------------------------------------------------------------- 任务 CRUD
@log_calls
async def create_annotation_tasks(
    session: AsyncSession,
    *,
    annotation_type: str,
    material_ids: list[str],
    task_id: Optional[str] = None,
    assigned_to: Optional[str] = None,
    due_date: Optional[str] = None,
) -> dict[str, Any]:
    """创建标注任务（J1）：每个资料一条任务，逐个同步 Label Studio。"""
    from datetime import date, datetime

    ls_client = LabelStudioClient()
    project_id: Optional[str] = None
    if ls_client.available:
        project_id = await ls_client.ensure_project(f"职业卫生标注-{annotation_type}", annotation_type)

    due: Optional[date] = None
    if due_date:
        try:
            due = datetime.strptime(str(due_date)[:10], "%Y-%m-%d").date()
        except ValueError:
            due = None

    items: list[dict[str, Any]] = []
    warnings: list[str] = []
    for material_id in material_ids:
        material = (
            await session.execute(
                # MT-B1 S4：标注主体资料按租户过滤（他租户资料按不存在跳过，不进标注集）
                apply_tenant_filter(
                    select(RawMaterial).where(RawMaterial.material_id == material_id), RawMaterial,
                )
            )
        ).scalar_one_or_none()
        if material is None:
            warnings.append(f"资料不存在，已跳过：{material_id}")
            continue
        annotation_task = AnnotationTask(
            # MT-B2（R4 配套）：标注任务行写路径注入租户归属（auth-off 行为不变）
            **tenant_values(AnnotationTask),
            annotation_task_id=new_uuid(),
            material_id=material_id,
            task_id=task_id,
            task_type=annotation_type,
            assigned_to=assigned_to,
            status=AnnotationTaskStatus.PENDING.value,
            due_date=due,
        )
        session.add(annotation_task)
        await session.flush()

        if project_id:
            ls_task_id = await ls_client.create_task(
                project_id,
                text=material.parsed_content or material.filename,
                meta={"material_id": material_id, "annotation_task_id": annotation_task.annotation_task_id},
            )
            if ls_task_id:
                annotation_task.label_studio_project_id = project_id
                annotation_task.label_studio_task_id = ls_task_id
                annotation_task.status = AnnotationTaskStatus.ASSIGNED.value
            else:
                warnings.append(f"Label Studio 任务创建失败，已降级本地标注：{material_id}")
        items.append({
            "annotation_task_id": annotation_task.annotation_task_id,
            "material_id": material_id,
            "task_type": annotation_type,
            "status": annotation_task.status,
            "label_studio_project_id": annotation_task.label_studio_project_id,
            "label_studio_task_id": annotation_task.label_studio_task_id,
        })
    integration = "label_studio" if project_id else "local"
    logger.info("annotation_tasks_created | count=%d | integration=%s", len(items), integration)
    return {"items": items, "warnings": warnings, "integration": integration}


@log_calls
async def get_annotation_task(session: AsyncSession, annotation_task_id: str) -> AnnotationTask:
    """获取标注任务（J3），不存在抛 40401。

    MT-B2：租户过滤——跨租户任务直连同文案 404 不泄露存在性。
    """
    row = (
        await session.execute(
            apply_tenant_filter(
                select(AnnotationTask).where(
                    AnnotationTask.annotation_task_id == annotation_task_id
                ),
                AnnotationTask,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"标注任务不存在：{annotation_task_id}", code=ErrorCode.NOT_FOUND)
    return row


@log_calls
async def list_annotation_tasks(
    session: AsyncSession,
    *,
    task_id: Optional[str] = None,
    status: Optional[str] = None,
    task_type: Optional[str] = None,
    assigned_to: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[AnnotationTask], int]:
    """标注任务分页列表（J2；MT-B2：租户隔离）。"""
    stmt = apply_tenant_filter(
        select(AnnotationTask), AnnotationTask,
    ).order_by(AnnotationTask.created_at.desc())
    if task_id:
        stmt = stmt.where(AnnotationTask.task_id == task_id)
    if status:
        stmt = stmt.where(AnnotationTask.status == status)
    if task_type:
        stmt = stmt.where(AnnotationTask.task_type == task_type)
    if assigned_to:
        stmt = stmt.where(AnnotationTask.assigned_to == assigned_to)
    return await paginate(session, stmt, page, page_size)


@log_calls
async def submit_annotation(
    session: AsyncSession,
    annotation_task_id: str,
    *,
    annotation_data: dict[str, Any],
    confidence: Optional[float] = None,
    submitted_by: Optional[str] = None,
) -> dict[str, Any]:
    """提交标注结果（J4 / AN-03）：写 annotations，任务状态置 completed。"""
    annotation_task = await get_annotation_task(session, annotation_task_id)
    from datetime import datetime, timezone

    annotation = Annotation(
        # MT-B2：标注数据行随提交者租户落归属（auth-off 行为不变）
        **tenant_values(Annotation),
        annotation_id=new_uuid(),
        task_id=annotation_task.task_id,
        material_id=annotation_task.material_id,
        annotation_task_id=annotation_task_id,
        annotation_type=annotation_task.task_type,
        annotation_data=annotation_data,
        confidence=confidence,
        label_studio_result_id=None,
        review_status="pending",
        reviewed_by=None,
    )
    session.add(annotation)
    annotation_task.status = AnnotationTaskStatus.COMPLETED.value
    annotation_task.completed_at = datetime.now(timezone.utc)
    await session.flush()
    logger.info("annotation_submitted | annotation_id=%s | task=%s", annotation.annotation_id, annotation_task_id)
    del submitted_by
    return {
        "annotation_id": annotation.annotation_id,
        "annotation_task_id": annotation_task_id,
        "status": annotation_task.status,
        "label_studio_result_id": annotation.label_studio_result_id,
    }


@log_calls
async def sync_with_label_studio(session: AsyncSession, annotation_task_id: str) -> dict[str, Any]:
    """与 Label Studio 同步（J5）：拉取标注结果入库；未配置时按本地模式返回。"""
    annotation_task = await get_annotation_task(session, annotation_task_id)
    ls_client = LabelStudioClient()
    if not annotation_task.label_studio_task_id:
        local_count = int(
            len((
                await session.execute(
                    select(Annotation).where(Annotation.annotation_task_id == annotation_task_id)
                )
            ).scalars().all())
        )
        return {
            "annotation_task_id": annotation_task_id,
            "status": annotation_task.status,
            "synced_annotations": local_count,
            "label_studio_task_id": None,
            "integration": "local",
        }
    pulled = await ls_client.pull_annotations(annotation_task.label_studio_task_id)
    synced = 0
    # 标注默认置信度（AUTO_ANNOTATION_CONFIDENCE，默认 0.92）：LS 结果未带置信度时统一落默认值
    default_confidence = get_settings().auto_annotation_confidence
    for item in pulled:
        confidence = item.get("confidence")
        if confidence is None:
            confidence = default_confidence
        session.add(Annotation(
            **tenant_values(Annotation),  # MT-B2：Label Studio 拉回行同租户落归属
            annotation_id=new_uuid(),
            task_id=annotation_task.task_id,
            material_id=annotation_task.material_id,
            annotation_task_id=annotation_task_id,
            annotation_type=annotation_task.task_type,
            annotation_data=item,
            confidence=confidence,
            label_studio_result_id=str(item.get("id") or uuid.uuid4().hex),
        ))
        synced += 1
    if pulled:
        annotation_task.status = AnnotationTaskStatus.COMPLETED.value
    await session.flush()
    logger.info("annotation_synced | task=%s | pulled=%d", annotation_task_id, synced)
    return {
        "annotation_task_id": annotation_task_id,
        "status": annotation_task.status,
        "synced_annotations": synced,
        "label_studio_task_id": annotation_task.label_studio_task_id,
        "integration": "label_studio",
    }


# ---------------------------------------------------------------- 导出
@log_calls
async def export_annotations(
    session: AsyncSession, annotation_task_id: str, *, export_format: str
) -> tuple[str, str, str]:
    """导出标注数据（J6 / AN-05）。

    Returns:
        ``(content, media_type, filename)``
    """
    annotation_task = await get_annotation_task(session, annotation_task_id)
    rows = (
        await session.execute(
            select(Annotation).where(Annotation.annotation_task_id == annotation_task_id)
        )
    ).scalars().all()
    payload = [
        {
            "annotation_id": row.annotation_id,
            "annotation_task_id": annotation_task_id,
            "material_id": row.material_id,
            "annotation_type": row.annotation_type,
            "annotation_data": row.annotation_data,
            "confidence": row.confidence,
            "review_status": row.review_status,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]
    stem = annotation_task_id[:8]
    if export_format == "label_studio":
        ls_payload = [
            {
                "id": index + 1,
                "data": {"text": item["annotation_data"].get("text", "")},
                "annotations": [{"result": item["annotation_data"].get("result", [])}],
            }
            for index, item in enumerate(payload)
        ]
        return (json.dumps(ls_payload, ensure_ascii=False, indent=2), "application/json",
                f"annotations_{stem}_label_studio.json")
    if export_format == "csv":
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["annotation_id", "material_id", "annotation_type", "confidence", "review_status", "data"])
        for item in payload:
            writer.writerow([
                item["annotation_id"], item["material_id"], item["annotation_type"],
                item["confidence"], item["review_status"], json.dumps(item["annotation_data"], ensure_ascii=False),
            ])
        return buffer.getvalue(), "text/csv", f"annotations_{stem}.csv"
    return json.dumps({"items": payload}, ensure_ascii=False, indent=2), "application/json", f"annotations_{stem}.json"
