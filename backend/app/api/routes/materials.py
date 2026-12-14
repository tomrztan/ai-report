# -*- coding: utf-8 -*-
"""资料处理接口（B1~B5，DP-01~05 / LIM-01）。

MT-02 功能包门控：本路由组挂 ``require_menu("/materials")``（未分配「资料处理」
功能包的租户一律 403；auth-off 直通、平台身份不受限，见 core/tenant.py）。
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Form, Query, Request, UploadFile

from app.api.deps import DbSession, PageParams, extract_upload_files
from app.constants import ErrorCode
from app.core.errors import BadRequestError
from app.core.tenant import require_menu
from app.schemas.business import MaterialTaskBind
from app.services import material_service as service
from app.utils.filecheck import verify_upload
from app.utils.logging import get_logger
from app.utils.pagination import build_page_data

logger = get_logger(__name__)

router = APIRouter(
    prefix="/api/materials", tags=["materials"],
    dependencies=[Depends(require_menu("/materials"))],  # MT-02 功能包门控
)

#: 流式读取分块大小（S7：不整读入内存）
_READ_CHUNK = 1024 * 1024


def _summary(material) -> dict:  # noqa: ANN001
    return {
        "material_id": material.material_id,
        "task_id": material.task_id,
        "session_id": material.session_id,
        "filename": material.filename,
        "file_type": material.file_type,
        "file_size": material.file_size,
        "processing_status": material.processing_status,
        "error_message": material.error_message,
        "uploaded_at": material.uploaded_at,
    }


async def _upload_stream(upload: UploadFile):
    """返回 ``(完整字节流, 文件头)``：先读首块做 magic 校验，其余分块流式落盘（S7）。"""
    first = await upload.read(_READ_CHUNK)

    async def _stream():
        if first:
            yield first
        while True:
            chunk = await upload.read(_READ_CHUNK)
            if not chunk:
                break
            yield chunk

    return _stream(), first[:4096]


@router.post("", response_model=None, summary="B1 上传原始资料（≤10 文件）")
async def upload_materials(
    request: Request,
    session: DbSession,
    task_id: Optional[str] = Form(default=None),
    session_id: Optional[str] = Form(default=None),
    uploaded_by: Optional[str] = Form(default=None),
    overwrite: bool = Form(default=False),
) -> dict:
    """批量上传资料（LIM-01：超限返回 40002；单文件失败不阻断整批）。

    multipart 字段：``files[]``（契约 B1 / 前端 FormData，兼容 ``files``）+
    ``task_id?`` / ``session_id?``（二者至少其一）+ ``uploaded_by?``。

    安全约束（S7）：流式读取限长（不整读内存）、无扩展名默认拒绝、
    文件头 magic-byte 校验（python-magic 缺失时降级为扩展名 + 大小双校验并告警）。
    """
    from app.agents.harness import HARNESS

    files = await extract_upload_files(request)
    if not task_id and not session_id:
        raise BadRequestError("task_id 与 session_id 至少提供一个", code=ErrorCode.BAD_REQUEST)
    if not files:
        raise BadRequestError("未接收到任何上传文件（字段名：files[]）", code=ErrorCode.BAD_REQUEST)
    if len(files) > get_upload_limit():
        raise BadRequestError(
            f"单次上传文件数超过限制（≤{get_upload_limit()}），实际 {len(files)}",
            code=ErrorCode.BATCH_LIMIT_EXCEEDED,
            data={"limit": get_upload_limit(), "actual": len(files),
                  "message": "资料上传单次最多 10 个文件，请分批上传"},
        )

    payload: list[tuple[str, object]] = []
    rejected: list[dict] = []
    for upload in files:
        filename = upload.filename or ""
        try:
            HARNESS.validate_upload_name(filename)
        except BadRequestError as exc:
            rejected.append({"filename": filename, "code": int(ErrorCode.BAD_REQUEST),
                             "message": exc.message, "error": exc.message})
            continue
        stream, head = await _upload_stream(upload)
        # 头部校验（扩展名/签名）；大小校验在流式写入时以 MAX_UPLOAD_BYTES 硬限执行
        ok, reason = verify_upload(filename, head, None, service.MAX_UPLOAD_BYTES)
        if not ok:
            rejected.append({"filename": filename, "code": int(ErrorCode.BAD_REQUEST),
                             "message": reason, "error": reason})
            logger.warning("upload_rejected_by_magic_check | filename=%s | reason=%s", filename, reason)
            continue
        payload.append((filename, stream))

    result = await service.upload_materials(
        session, files=payload, task_id=task_id, session_id=session_id,
        uploaded_by=uploaded_by, overwrite=overwrite,
    )
    result["failed"] = list(result.get("failed") or []) + rejected
    await session.commit()
    return {"code": 0, "message": "success", "data": result}


def get_upload_limit() -> int:
    """单次上传文件数上限（LIM-01）。"""
    from app.config import get_settings

    return get_settings().max_upload_files_per_batch


@router.get("", summary="B2 资料分页列表")
async def list_materials(
    session: DbSession,
    page: PageParams,
    task_id: Optional[str] = Query(default=None),
    session_id: Optional[str] = Query(default=None),
    file_type: Optional[str] = Query(default=None),
    processing_status: Optional[str] = Query(default=None),
) -> dict:
    """资料分页列表（DP-05）。"""
    rows, total = await service.list_materials(
        session, task_id=task_id, session_id=session_id, file_type=file_type,
        processing_status=processing_status, page=page[0], page_size=page[1],
    )
    return {"code": 0, "message": "success", "data": build_page_data([_summary(r) for r in rows], page[0], page[1], total)}


@router.patch("/{material_id}", response_model=None, summary="B6 资料绑定/解绑检测任务")
async def bind_material_task(
    material_id: str, payload: MaterialTaskBind, session: DbSession
) -> dict:
    """将已解析（或任意状态）资料关联到检测任务；``task_id=null`` 解绑（任务详情「关联资料」）。"""
    material = await service.set_material_task(session, material_id, payload.task_id)
    await session.commit()
    return {"code": 0, "message": "success", "data": _summary(material)}


@router.get("/{material_id}", summary="B3 资料详情（含解析内容与拆分结果）")
async def get_material(material_id: str, session: DbSession) -> dict:
    """资料详情 + 解析内容 + 拆分结果（DP-05）。"""
    material = await service.get_material(session, material_id)
    return {
        "code": 0,
        "message": "success",
        "data": {
            **_summary(material),
            "file_path": material.file_path,
            "parsed_content": material.parsed_content,
            "splits": [
                {
                    "split_id": split.split_id,
                    "content_type": split.content_type,
                    "content_text": split.content_text,
                    "metadata": split.metadata_,
                    "page_no": split.page_no,
                }
                for split in material.splits
            ],
        },
    }


@router.post("/{material_id}/parse", summary="B4 触发解析流水线（DP-01~04）")
async def parse_material(material_id: str, session: DbSession) -> dict:
    """触发解析流水线（异步执行，前端轮询 B3 获取状态）。

    S8：同步阶段完成乐观抢占，重复触发或并发抢占失败返回 40901。
    """
    await service.claim_parse(session, material_id)
    # 先提交再调度后台任务，避免后台会话读不到未提交数据
    await session.commit()
    await service.schedule_parse(material_id, claimed=True)
    return {
        "code": 0,
        "message": "success",
        "data": {"material_id": material_id, "processing_status": "parsing"},
    }


@router.delete("/{material_id}", summary="B5 删除资料")
async def delete_material(material_id: str, session: DbSession) -> dict:
    """删除资料（级联删除拆分片段）。"""
    result = await service.delete_material(session, material_id)
    await session.commit()
    return {"code": 0, "message": "success", "data": result}
