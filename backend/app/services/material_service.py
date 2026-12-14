# -*- coding: utf-8 -*-
"""资料智能处理服务（DP-01 解析 / DP-02 拆分 / DP-03 提取 / DP-04 转换 / DP-05 管理 / LIM-01）。

- 多格式解析：PDF（pdfplumber；扫描件空文本页 OCR 回退，阶段二批次①）、
  Word（python-docx）、Excel（openpyxl；sheet 摘要 + 全量行级 key_value，阶段二批次③）；
  图片 OCR / 音视频 whisper 采用**延迟导入 + 未配置降级**（返回明确的降级说明，不抛 500）；
- 结构增强（阶段二批次②）：Word/PDF/文本片段 metadata 携带 ``section_path``
  （所属章节标题链，如「二、检测结果｜2.1 粉尘」，``_SectionTracker`` 纯确定性维护）；
- 状态机：``uploaded → parsing → parsed / failed``；
- 拆分产出 ``split_results``：section（标题/章节）、text（段落）、table（表格）、
  key_value（键值对，供字段映射直接命中）。

MT-B1 隔离改造（ADR-9）：raw_materials / split_results 的增查删统一经
``apply_tenant_filter`` / ``tenant_values``（迁移 SQL 2.1 显式落列口径）；
AUTH_ENABLED=false 整体直通（行为不变）。其余模块批次 2 跟进。
"""

from __future__ import annotations

import asyncio
import os
import re
import uuid
from typing import Any, AsyncIterator, Optional, Union

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.constants import FileType, ProcessingStatus
from app.core.errors import BatchLimitExceededError, ConflictError, MaterialParseError, NotFoundError
from app.core import object_storage
from app.core.template_engine import detect_heading_level, extract_key_values
from app.core.tenant import apply_tenant_filter, tenant_values
from app.models import AnnotationTask, DetectionTask, RawMaterial, SplitResult
from app.utils.logging import get_logger, log_calls
from app.utils.pagination import paginate

logger = get_logger(__name__)

#: 单文件大小上限（S7，与 agents/harness.MAX_UPLOAD_BYTES 同语义：50MB）
MAX_UPLOAD_BYTES = 50 * 1024 * 1024

#: 允许触发解析的状态集合（S8：乐观抢占，防止重复触发 / 与 Agent file_parsing 并发双写）
PARSE_CLAIMABLE_STATUSES = (
    ProcessingStatus.UPLOADED.value,
    ProcessingStatus.FAILED.value,
    ProcessingStatus.PARSED.value,  # 重新解析（re-parse）允许，parsing 状态互斥
)

#: 后台任务强引用集合（防止 asyncio.create_task 的任务被 GC 中途回收，S8）
_BACKGROUND_TASKS: set[asyncio.Task] = set()

EXTENSION_TO_TYPE: dict[str, str] = {
    ".pdf": FileType.PDF,
    ".doc": FileType.WORD,
    ".docx": FileType.WORD,
    ".xls": FileType.EXCEL,
    ".xlsx": FileType.EXCEL,
    ".csv": FileType.EXCEL,
    ".png": FileType.IMAGE,
    ".jpg": FileType.IMAGE,
    ".jpeg": FileType.IMAGE,
    ".bmp": FileType.IMAGE,
    ".mp3": FileType.AUDIO,
    ".wav": FileType.AUDIO,
    ".mp4": FileType.VIDEO,
    ".mov": FileType.VIDEO,
    ".txt": FileType.OTHER,
    ".md": FileType.OTHER,
    ".json": FileType.OTHER,
}


def detect_file_type(filename: str) -> str:
    """按扩展名识别文件类型。"""
    extension = os.path.splitext(filename)[1].lower()
    return EXTENSION_TO_TYPE.get(extension, FileType.OTHER)


def new_uuid() -> str:
    return str(uuid.uuid4())


# ---------------------------------------------------------------- 上传
async def _ensure_upload_context(
    session: AsyncSession, *, task_id: Optional[str], session_id: Optional[str],
    uploaded_by: Optional[str],
) -> None:
    """确保上传归属的外键目标存在，避免 IntegrityError（fk_raw_materials_session_id/task_id）。

    - ``session_id`` 无对应会话时补建占位会话：前端资料页未选任务时生成本地临时
      session_id 直接上传，历史上该会话从未入库导致 FOREIGN KEY constraint failed；
    - ``task_id`` 不存在时抛 404（任务只能从真实列表选择，出现缺失属非法引用）。
    """
    from app.models import Conversation, DetectionTask

    if session_id:
        exists = (
            await session.execute(
                select(Conversation).where(Conversation.session_id == session_id).limit(1)
            )
        ).scalar_one_or_none()
        if exists is None:
            # 并行上传同一 pending 会话时，另一请求可能已抢先插入（SELECT 不可见未提交事务），
            # 用 SAVEPOINT 包裹 INSERT，撞 uq_conversations_session_id 时回滚并视为已存在
            nested = await session.begin_nested()
            try:
                session.add(Conversation(
                    session_id=session_id, user_id=uploaded_by or "anonymous",
                    title="资料上传临时会话", messages=[], context={}, thinking_enabled=False,
                    **tenant_values(Conversation),  # MT-B1：占位会话同样归属租户
                ))
                await nested.commit()
                logger.info("material_upload_temp_conversation_created | session_id=%s", session_id)
            except IntegrityError:
                await nested.rollback()
                logger.info("material_upload_temp_conversation_exists | session_id=%s", session_id)
    if task_id:
        # MT-B1：任务存在性校验带租户过滤（跨租户引用统一 404）
        exists = (
            await session.execute(
                apply_tenant_filter(
                    select(DetectionTask).where(DetectionTask.task_id == task_id).limit(1),
                    DetectionTask,
                )
            )
        ).scalar_one_or_none()
        if exists is None:
            raise NotFoundError(f"检测任务不存在：{task_id}")


@log_calls
async def upload_materials(
    session: AsyncSession,
    *,
    files: list[tuple[str, Union[bytes, bytearray, AsyncIterator[bytes]]]],
    task_id: Optional[str] = None,
    session_id: Optional[str] = None,
    uploaded_by: Optional[str] = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """批量上传资料（LIM-01：单次 ≤ ``MAX_UPLOAD_FILES_PER_BATCH`` 个，超限 40002）。

    同名查重（2026-10-24，用户需求）：同租户内已存在同名资料时不再重复建解析记录——
    ``overwrite=False`` 时该文件跳过并返回 ``duplicates``（前端提示「文档已存在」，用户
    确认后携 ``overwrite=True`` 重传覆盖）；``overwrite=True`` 时先级联删除旧资料及其
    拆分片段再正常入库，保证一个文件只保留一条记录。

    Args:
        files: ``(filename, content)`` 列表；``content`` 支持 ``bytes`` 或异步字节流
            （S7：路由层流式写入，超限立即中断，不整读入内存）。
        task_id / session_id: 归属任务或会话（二者至少其一由路由层校验）。
        overwrite: 同名资料已存在时是否覆盖（删除旧记录后重新上传）。

    Returns:
        ``{"batch_id": str, "items": [...], "failed": [...], "duplicates": [...]}``
    """
    settings = get_settings()
    limit = settings.max_upload_files_per_batch
    if len(files) > limit:
        raise BatchLimitExceededError(
            f"单次上传文件数超过限制（≤{limit}），实际 {len(files)}",
            data={"limit": limit, "actual": len(files),
                  "message": "资料上传单次最多 10 个文件，请分批上传"},
        )
    await _ensure_upload_context(session, task_id=task_id, session_id=session_id,
                                 uploaded_by=uploaded_by)
    upload_dir = settings.upload_dir
    os.makedirs(upload_dir, exist_ok=True)
    batch_id = new_uuid()
    items: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    duplicates: list[dict[str, Any]] = []
    # 同租户同名查重：一个文件只保留一条解析记录（重复上传提示确认后覆盖）
    existing_map: dict[str, list[RawMaterial]] = {}
    filenames = list({os.path.basename(name) or "unnamed" for name, _ in files})
    if filenames:
        rows = (
            await session.execute(
                apply_tenant_filter(
                    select(RawMaterial).where(RawMaterial.filename.in_(filenames)),
                    RawMaterial,
                )
            )
        ).scalars().all()
        for row in rows:
            existing_map.setdefault(row.filename, []).append(row)
    for filename, content in files:
        safe_name = os.path.basename(filename) or "unnamed"
        existing_rows = existing_map.get(safe_name) or []
        if existing_rows:
            if not overwrite:
                logger.info("material_upload_duplicate_skipped | filename=%s | existing=%d",
                            safe_name, len(existing_rows))
                duplicates.append({
                    "filename": safe_name,
                    "existing_count": len(existing_rows),
                    "existing_material_ids": [row.material_id for row in existing_rows[:10]],
                    "message": f"文档已存在：{safe_name}（已有 {len(existing_rows)} 条记录）",
                })
                continue
            # 覆盖：级联删除旧资料（拆分片段随 FK 级联清理）后按新上传入库；
            # 向量集合同步清理旧资料片段（旧 material_id 不随新解析覆盖，需显式删除）
            for row in existing_rows:
                await _delete_material_vectors(row.material_id)
                await session.delete(row)
            await session.flush()
            logger.info("material_upload_overwrite | filename=%s | removed=%d",
                        safe_name, len(existing_rows))
        material_id = new_uuid()
        file_path = os.path.join(upload_dir, f"{material_id}_{safe_name}")
        try:
            size = await _write_content(file_path, content)
            object_storage.replicate(file_path)  # minio 模式：写入即上传对象存储（失败仅告警）
            material = RawMaterial(
                material_id=material_id,
                task_id=task_id,
                session_id=session_id,
                filename=safe_name,
                file_type=detect_file_type(safe_name),
                file_size=size,
                file_path=file_path,
                processing_status=ProcessingStatus.UPLOADED.value,
                uploaded_by=uploaded_by,
                **tenant_values(RawMaterial),  # MT-B1：租户上下文注入 tenant_id
            )
            session.add(material)
            await session.flush()
            items.append({
                "material_id": material_id,
                "filename": safe_name,
                "file_type": material.file_type,
                "file_size": size,
                "processing_status": material.processing_status,
            })
        except FileTooLargeError as exc:
            _safe_remove(file_path)
            logger.warning("material_upload_rejected | filename=%s | error=%s", safe_name, exc)
            failed.append({
                "filename": safe_name, "code": 40001, "message": str(exc),
                "error": str(exc),
            })
        except OSError as exc:
            _safe_remove(file_path)
            logger.error("material_upload_failed | filename=%s | error=%s", safe_name, exc)
            failed.append({
                "filename": safe_name, "file_type": detect_file_type(safe_name),
                "processing_status": ProcessingStatus.FAILED.value,
                "error": f"文件写入失败：{exc}",
            })
    logger.info("materials_uploaded | batch_id=%s | count=%d | ok=%d | failed=%d | duplicates=%d",
                batch_id, len(files), len(items), len(failed), len(duplicates))
    return {"batch_id": batch_id, "items": items, "failed": failed, "duplicates": duplicates}


class FileTooLargeError(Exception):
    """上传文件超过大小上限（S7 流式写入时限长中断）。"""


async def _write_content(
    file_path: str, content: Union[bytes, bytearray, AsyncIterator[bytes]]
) -> int:
    """把上传内容写入磁盘并返回字节数；流式读取限长，超限立即中断。"""
    size = 0
    with open(file_path, "wb") as handle:
        if isinstance(content, (bytes, bytearray)):
            size = len(content)
            if size > MAX_UPLOAD_BYTES:
                raise FileTooLargeError(f"文件过大（≤{MAX_UPLOAD_BYTES // (1024 * 1024)}MB），实际 {size} 字节")
            handle.write(bytes(content))
            return size
        async for chunk in content:
            if not chunk:
                continue
            size += len(chunk)
            if size > MAX_UPLOAD_BYTES:
                raise FileTooLargeError(
                    f"文件过大（≤{MAX_UPLOAD_BYTES // (1024 * 1024)}MB），已中断写入"
                )
            handle.write(chunk)
    return size


def _safe_remove(file_path: str) -> None:
    """清理写入失败的落盘文件（失败仅告警）。"""
    try:
        if os.path.exists(file_path):
            os.remove(file_path)
    except OSError as exc:  # noqa: BLE001
        logger.warning("material_temp_remove_failed | path=%s | error=%s", file_path, exc)


# ---------------------------------------------------------------- 查询
@log_calls
async def get_material(session: AsyncSession, material_id: str, *, with_splits: bool = True) -> RawMaterial:
    """获取资料（可带拆分结果，selectinload 防 N+1）。

    MT-B1：租户过滤（跨租户 id 猜测直连统一 404）。
    """
    stmt = apply_tenant_filter(
        select(RawMaterial).where(RawMaterial.material_id == material_id), RawMaterial,
    )
    if with_splits:
        stmt = stmt.options(selectinload(RawMaterial.splits))
    material = (await session.execute(stmt)).scalar_one_or_none()
    if material is None:
        raise NotFoundError(f"资料不存在：{material_id}")
    return material


@log_calls
async def list_materials(
    session: AsyncSession,
    *,
    task_id: Optional[str] = None,
    session_id: Optional[str] = None,
    file_type: Optional[str] = None,
    processing_status: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[RawMaterial], int]:
    """资料分页列表（DP-05）。MT-B1：租户过滤。"""
    stmt = apply_tenant_filter(select(RawMaterial), RawMaterial).order_by(RawMaterial.uploaded_at.desc())
    if task_id:
        stmt = stmt.where(RawMaterial.task_id == task_id)
    if session_id:
        stmt = stmt.where(RawMaterial.session_id == session_id)
    if file_type:
        stmt = stmt.where(RawMaterial.file_type == file_type)
    if processing_status:
        stmt = stmt.where(RawMaterial.processing_status == processing_status)
    return await paginate(session, stmt, page, page_size)


@log_calls
async def delete_material(session: AsyncSession, material_id: str) -> dict[str, Any]:
    """删除资料（级联删除拆分片段，DP-05）。"""
    material = await get_material(session, material_id, with_splits=False)
    # G1：以 count 查询统计拆分片段（避免访问懒加载关系触发 MissingGreenlet）
    split_count = int(
        (
            await session.execute(
                select(func.count()).select_from(SplitResult).where(SplitResult.material_id == material_id)
            )
        ).scalar_one()
    )
    await session.delete(material)
    await session.flush()
    await _delete_material_vectors(material_id)
    return {"material_id": material_id, "deleted": True, "cascaded": {"split_results": split_count}}


@log_calls
async def set_material_task(
    session: AsyncSession, material_id: str, task_id: Optional[str]
) -> RawMaterial:
    """绑定/解绑资料与检测任务（B6，任务详情「关联资料」）。

    MT-B1：资料与目标任务均租户过滤（跨租户 id 统一 404 不泄露存在性）。
    绑定幂等（重复绑定同任务直接返回）；``task_id`` 为 None 即解绑。
    """
    material = await get_material(session, material_id, with_splits=False)
    normalized = task_id or None
    if normalized is not None:
        task = (
            await session.execute(
                apply_tenant_filter(
                    select(DetectionTask).where(DetectionTask.task_id == normalized), DetectionTask,
                )
            )
        ).scalar_one_or_none()
        if task is None:
            raise NotFoundError(f"检测任务不存在：{normalized}")
    if material.task_id == normalized:
        return material
    material.task_id = normalized
    await session.flush()
    logger.info(
        "material_task_rebind | material_id=%s | task_id=%s", material_id, normalized
    )
    return material


# ---------------------------------------------------------------- 解析流水线
@log_calls
async def claim_parse(session: AsyncSession, material_id: str) -> RawMaterial:
    """乐观抢占解析权（S8）：``UPDATE ... WHERE status IN (claimable)``，失败抛 40901。

    用于 B4 路由在**同步阶段**判冲突（重复触发 / 与 Agent file_parsing 并发），
    避免两个流水线同时进入 parsing 导致 splits 重复写入与状态互相覆盖。
    """
    material = await get_material(session, material_id, with_splits=True)
    claimed = await session.execute(
        update(RawMaterial)
        .where(
            RawMaterial.material_id == material_id,
            RawMaterial.processing_status.in_(PARSE_CLAIMABLE_STATUSES),
        )
        .values(processing_status=ProcessingStatus.PARSING.value, error_message=None)
    )
    if int(claimed.rowcount or 0) == 0:
        await session.refresh(material)
        raise ConflictError(
            f"资料当前状态为 {material.processing_status}，无法触发解析（可能正在解析中）",
            data={"material_id": material_id, "processing_status": material.processing_status},
        )
    material.processing_status = ProcessingStatus.PARSING.value
    material.error_message = None
    await session.flush()
    return material


@log_calls
async def parse_material(
    session: AsyncSession, material_id: str, *, claimed: bool = False
) -> RawMaterial:
    """执行解析流水线：DP-01 解析 → DP-02 拆分 → DP-03 提取 → DP-04 转换。

    S8：默认先乐观抢占（``claimed=False``）；后台任务在路由层已完成抢占时传
    ``claimed=True`` 跳过二次抢占。

    解析超时护栏（2026-11 批次⑥）：``_parse_file`` 以 ``asyncio.wait_for`` 包装，
    超时（``PARSE_TIMEOUT_SECONDS``，默认 300s）把资料置 failed 并给可读提示——
    已知限制：wait_for 只取消**等待**，线程池里已开跑的阻塞解析无法强杀，会继续
    占用线程直至自然结束（事件循环不再被拖死；大文件请拆分后重传）。

    Returns:
        更新后的资料记录（``processing_status`` / ``parsed_content`` / splits）。
    """
    material = await get_material(session, material_id, with_splits=True)
    if not claimed:
        await claim_parse(session, material_id)
    material.processing_status = ProcessingStatus.PARSING.value
    await session.flush()
    settings = get_settings()

    try:
        parsed_text, splits = await asyncio.wait_for(
            _parse_file(material.file_path, material.file_type, material.filename),
            timeout=max(settings.parse_timeout_seconds, 1),
        )
        if not parsed_text.strip() and not splits:
            raise MaterialParseError("未解析到有效内容")
    except asyncio.TimeoutError as exc:
        material.processing_status = ProcessingStatus.FAILED.value
        material.error_message = (
            f"解析超时（超过 {settings.parse_timeout_seconds} 秒）：建议拆分文件后重新上传；"
            "后台解析线程无法立即终止，请稍候再试"
        )[:1000]
        await session.flush()
        logger.warning("material_parse_timeout | material_id=%s | timeout=%ds",
                       material_id, settings.parse_timeout_seconds)
        return material
    except MaterialParseError as exc:
        material.processing_status = ProcessingStatus.FAILED.value
        material.error_message = str(exc.message if hasattr(exc, "message") else exc)[:1000]
        await session.flush()
        logger.error("material_parse_failed | material_id=%s | error=%s", material_id, exc)
        return material
    except Exception as exc:  # noqa: BLE001 - 解析异常统一转状态机 failed
        material.processing_status = ProcessingStatus.FAILED.value
        material.error_message = f"解析异常：{exc}"[:1000]
        await session.flush()
        logger.exception("material_parse_error | material_id=%s", material_id)
        return material

    material.parsed_content = parsed_text
    material.processing_status = ProcessingStatus.PARSED.value
    material.error_message = None
    for split in list(material.splits):
        await session.delete(split)
        material.splits.remove(split)  # 无 delete-orphan 级联，需同步维护集合避免同会话读到已删行
    for spec in splits:
        # 挂到关系集合（back_populates 双侧维护）：同会话内 material.splits 立即可见
        material.splits.append(
            SplitResult(
                split_id=new_uuid(),
                material_id=material.material_id,
                content_type=spec["content_type"],
                content_text=spec.get("content_text"),
                metadata_=spec.get("metadata", {}),
                page_no=spec.get("page_no"),
                **tenant_values(SplitResult),  # MT-B1：拆分片段随资料归属租户
            )
        )
    await session.flush()
    await _auto_annotate(session, material)
    # 嵌入**不在本事务内**执行（G1，代码审查修复）：由调用方 commit 后经
    # ``schedule_vector_embed`` 触发，避免大资料嵌入（300 splits × 批量调用最长
    # 数分钟）挂起未提交事务（公网 PG 死连接同型暴露），并杜绝「向量先于 commit
    # 写入、commit 失败导致向量与 DB splits 错位」。
    logger.info(
        "material_parsed | material_id=%s | splits=%d | chars=%d",
        material_id, len(splits), len(parsed_text),
    )
    return material


async def embed_material_vectors_now(material_id: str) -> None:
    """资料片段向量嵌入（独立会话，commit 后调用；``schedule_vector_embed`` 任务体）。

    - 受 ``MATERIAL_VECTOR_ENABLED`` 门控（默认关：关闭态零额外行为，逐字节一致）；
    - 幂等 upsert（doc id = ``material_id:chunk_index``，重复解析覆盖）；
    - 调用方（后台任务/测试）负责异常兜底——本函数失败向上抛，由调度包装 WARNING。
    """
    settings = get_settings()
    if not settings.material_vector_enabled:
        return
    from app.db import get_session_factory
    from app.services.material_vector_service import embed_material_splits

    factory = get_session_factory()
    async with factory() as owned_session:
        material = await get_material(owned_session, material_id, with_splits=True)
        embedded = await embed_material_splits(material)
        logger.debug(
            "material_vector_embedded_now | material_id=%s | embedded=%s",
            material_id, embedded,
        )


def schedule_vector_embed(material_id: str) -> None:
    """commit 后异步嵌入资料片段（G1：绝不内联在调用方未提交事务中执行）。

    后台任务以独立会话读取**已提交**的 splits（调用方未 commit 时数据不可见，
    这正是必须 commit 后触发的原因之一）；任务强引用集合防 GC（对齐 schedule_parse）；
    失败仅 WARNING，不影响调用方链路。
    """
    settings = get_settings()
    if not settings.material_vector_enabled:
        return
    from app.db import get_session_factory

    factory = get_session_factory()

    async def _run() -> None:
        try:
            await embed_material_vectors_now(material_id)
        except asyncio.CancelledError:
            logger.warning("material_vector_embed_task_cancelled | material_id=%s", material_id)
            raise
        except Exception as exc:  # noqa: BLE001 - 向量化失败只告警，不影响主链路
            logger.warning(
                "material_vector_embed_task_failed | material_id=%s | error=%s",
                material_id, exc,
            )
        finally:
            _BACKGROUND_TASKS.discard(asyncio.current_task())  # type: ignore[arg-type]

    task = asyncio.create_task(_run())
    _BACKGROUND_TASKS.add(task)
    logger.debug("material_vector_embed_scheduled | material_id=%s", material_id)


async def _delete_material_vectors(material_id: str) -> None:
    """资料删除时级联清理向量片段（失败仅 WARNING 不阻断删除主流程）。

    最终性顺序（G5 裁定）：清理在调用方事务内、先于 DB commit——DB 回滚时向量已删，
    属接受的最终性顺序（删除不可逆，重解析可幂等重建向量）。
    """
    settings = get_settings()
    if not settings.material_vector_enabled:
        return
    try:
        from app.services.material_vector_service import delete_material_vectors

        await delete_material_vectors(material_id)
    except Exception as exc:  # noqa: BLE001 - 向量清理失败不阻断删除主流程
        logger.warning(
            "material_vector_delete_failed | material_id=%s | error=%s", material_id, exc,
        )


async def _auto_annotate(session: AsyncSession, material: RawMaterial) -> None:
    """解析成功后自动创建标注任务（Label Studio，未配置自动降级本地任务）。

    - 受 ``AUTO_ANNOTATION_ENABLED`` 门控（默认开启；关闭时零额外行为）；
    - 幂等：该资料已存在任一标注任务时跳过（重复解析/手动创建均不重复建）；
    - 失败仅 WARNING 不阻断解析主流程（标注为旁路增强能力，事务由调用方统一定论）。
    """
    settings = get_settings()
    if not settings.auto_annotation_enabled:
        return
    try:
        # 延迟导入避免模块加载期依赖（annotation_service 不反向依赖本模块，防御性处理）
        from app.services.annotation_service import create_annotation_tasks

        exists = (
            await session.execute(
                select(func.count()).select_from(AnnotationTask)
                .where(AnnotationTask.material_id == material.material_id)
            )
        ).scalar_one()
        if int(exists or 0) > 0:
            logger.debug("auto_annotation_skipped_exists | material_id=%s", material.material_id)
            return
        result = await create_annotation_tasks(
            session, annotation_type="ner", material_ids=[material.material_id],
        )
        logger.info(
            "auto_annotation_created | material_id=%s | integration=%s | tasks=%d | warnings=%d",
            material.material_id, result["integration"], len(result["items"]), len(result["warnings"]),
        )
    except Exception as exc:  # noqa: BLE001 - 自动标注失败不阻断解析主流程
        logger.warning("auto_annotation_failed | material_id=%s | error=%s", material.material_id, exc)


@log_calls
async def schedule_parse(material_id: str, *, claimed: bool = False) -> None:
    """后台异步解析（B4 立即返回 parsing，前端轮询资料详情）。

    S8：模块级集合持有任务强引用，防止任务被 GC 中途回收；完成后自动移除。

    Args:
        claimed: 路由层已抢占解析权时传 True（跳过二次抢占）。
    """
    from app.db import get_session_factory

    factory = get_session_factory()

    async def _run() -> None:
        try:
            async with factory() as owned_session:
                await parse_material(owned_session, material_id, claimed=claimed)
                await owned_session.commit()
                # G1：嵌入必须在 commit 成功后触发（独立会话读已提交 splits）
                schedule_vector_embed(material_id)
        except asyncio.CancelledError:
            logger.warning("material_parse_task_cancelled | material_id=%s", material_id)
            raise
        except ConflictError as exc:
            logger.warning("material_parse_claim_conflict | material_id=%s | error=%s", material_id, exc)
        except Exception as exc:  # noqa: BLE001 - 后台任务失败不能让事件循环带异常退出
            logger.exception("material_parse_task_failed | material_id=%s | error=%s", material_id, exc)
        finally:
            _BACKGROUND_TASKS.discard(asyncio.current_task())  # type: ignore[arg-type]

    task = asyncio.create_task(_run())
    _BACKGROUND_TASKS.add(task)


# ---------------------------------------------------------------- 解析实现
# ---------------------------------------------------------------- 阶段二批次常量
#: PDF 空文本页判定阈值：extract_text 有效长度低于该值视为扫描页（进入 OCR 回退）
_PDF_PAGE_TEXT_MIN_CHARS = 20
#: PDF OCR 回退光栅化 DPI（pypdfium2 render scale = DPI / 72）
_PDF_OCR_RENDER_DPI = 200
#: 合计行判定中文关键词（行首列值包含即命中）
_TOTAL_ROW_CN_KEYWORDS = ("合计", "总计", "小计", "累计")
#: 合计行判定英文关键词（词边界匹配，G4：防 "Summary"/"summarize" 子串误判）
_TOTAL_ROW_EN_PATTERN = re.compile(r"\b(sum|total)\b", re.IGNORECASE)
#: sheet 摘要片段列头展示上限
_SHEET_SUMMARY_MAX_COLUMNS = 20
#: sheet 摘要片段样本行数
_SHEET_SUMMARY_SAMPLE_ROWS = 3
#: sheet 摘要片段样本单元格截断长度
_SHEET_SUMMARY_CELL_CHARS = 30
#: 重复装饰行判定：连续 N 行内容完全相同视为合并标题行的重复展开，只保留首个
_DECORATIVE_RUN_LENGTH = 3


class _SectionTracker:
    """章节标题链状态机（阶段二批次②）：维护「当前章节标题路径」，纯确定性零 LLM。

    标题识别复用 ``detect_heading_level`` 既有正则；标题链形如
    「二、检测结果｜2.1 粉尘」——进入更深层级时追加，回到浅层级时弹出深层项。
    产出 ``section_path`` 仅写入片段 metadata（不进 prompt 文本，避免预算膨胀）；
    无章节上下文时不加键（与「缺省不加键」契约一致）。
    """

    def __init__(self) -> None:
        self._chain: list[tuple[int, str]] = []

    def advance(self, title: str, level: int) -> None:
        """推进标题链（识别到新标题时调用；浅层级覆盖同名深层历史）。

        标题清洗：剥离行首 Markdown ``#`` 标记与空白（section 片段正文保留原行
        不变，标题链仅取可读标题文本，如「检测结果｜粉尘」）。
        """
        cleaned = title.lstrip("#").strip()
        while self._chain and self._chain[-1][0] >= level:
            self._chain.pop()
        self._chain.append((level, cleaned or title.strip()))

    @property
    def path(self) -> Optional[str]:
        """当前章节路径（无章节上下文返回 None）。"""
        if not self._chain:
            return None
        return "｜".join(title for _, title in self._chain)

    def mark(self, metadata: dict[str, Any]) -> dict[str, Any]:
        """把当前章节路径写入片段 metadata（无章节时不加键，返回同一 dict）。"""
        path = self.path
        if path:
            metadata["section_path"] = path
        return metadata


def _is_total_row(row: list[Any]) -> bool:
    """合计行判定：行首列值（首个非空格）命中合计类关键词。

    中文关键词（合计/总计/小计/累计）子串包含；英文 ``sum``/``total`` 词边界匹配
    （G4：``Summary``/``summarize`` 等子串不误判），大小写不敏感。命中行在 key_value
    展开时标记 ``derived=true`` 并跳过列级展开（table 片段 raw 仍全量保留）——
    防止合计值污染精确匹配白名单。
    """
    first = ""
    for cell in row:
        text = str(cell or "").strip()
        if text:
            first = text
            break
    if not first:
        return False
    if any(keyword in first for keyword in _TOTAL_ROW_CN_KEYWORDS):
        return True
    return bool(_TOTAL_ROW_EN_PATTERN.search(first))


def _is_junk_row(row: list[Any]) -> bool:
    """junk 行判定：非空格数量 ≤1（全空行已在清洗阶段剔除，此处兜底单格行）。"""
    return sum(1 for cell in row if str(cell or "").strip()) <= 1


def _decorative_run_mask(rows: list[list[Any]]) -> list[bool]:
    """重复装饰行掩码：连续 N 行内容完全相同（合并标题行重复展开）只保留首个。

    返回与 ``rows`` 等长的布尔列表，True 表示该行系重复展开（不产 key_value、
    不计入 MAX_ROWS 配额；table 片段 raw 仍全量保留）。
    """
    mask = [False] * len(rows)
    if _DECORATIVE_RUN_LENGTH < 2:
        return mask
    for i in range(len(rows) - _DECORATIVE_RUN_LENGTH + 1):
        first = rows[i]
        if mask[i]:
            continue
        identical = all(rows[i + k] == first for k in range(1, _DECORATIVE_RUN_LENGTH))
        if identical:
            for k in range(1, _DECORATIVE_RUN_LENGTH):
                mask[i + k] = True
    return mask


def _run_ocr_chain(file_path: str) -> tuple[str, str]:
    """依次尝试 paddleocr → easyocr 识别图片文本（阻塞，调用方在线程内执行）。

    Returns:
        ``(识别文本, 引擎名)``。

    Raises:
        MaterialParseError: 两引擎均未安装（与 ``_parse_image`` 既有降级文案同一
            口径）；引擎运行异常原样上抛由调用方分级处理。
    """
    for module_name, factory in (("paddleocr", _paddle_ocr), ("easyocr", _easy_ocr)):
        try:
            text = factory(file_path)
        except ImportError:
            continue
        return str(text or ""), module_name
    raise MaterialParseError(
        "图片 OCR 能力未配置（需安装 paddleocr 或 easyocr）；"
        "该资料已保留，请安装 OCR 引擎后重新解析，或改用 PDF/Word/Excel 格式上传"
    )


def _ocr_engine_available() -> bool:
    """探测 OCR 引擎可用性（paddleocr/easyocr 任一可导入即 True；延迟导入探测）。

    R1（阶段二审查）：``_parse_pdf`` 进入页循环前探测一次，双缺失直接跳过整段
    OCR 回退 + WARNING——防几百页扫描件每页空转光栅化拖满解析超时护栏。
    """
    for module_name in ("paddleocr", "easyocr"):
        try:
            __import__(module_name)
        except ImportError:
            continue
        return True
    return False


def _render_page_and_ocr(document: Any, page_index: int) -> tuple[str, str]:
    """pypdfium2 光栅化单页（~200 DPI）+ OCR 识别（阻塞，调用方在线程内执行）。

    Args:
        document: 已打开的 pypdfium2 PdfDocument 句柄（R2：整档只打开一次，
            逐页复用，避免每页重开文档句柄的开销）。

    Raises:
        MaterialParseError: 光栅化失败（文案「PDF 页面光栅化失败」）或 OCR 引擎
            运行异常（文案「OCR 解析失败」，G1 对齐 ``_parse_image`` 口径）；
            两 OCR 引擎均未安装时维持 ``_run_ocr_chain`` 既有降级文案原样上抛。
    """
    import tempfile

    handle, image_path = tempfile.mkstemp(suffix=".png")
    os.close(handle)
    try:
        # 仅光栅化/save 段按「PDF 页面光栅化失败」包装（G1：不误标 OCR 引擎异常）
        try:
            bitmap = document[page_index].render(scale=_PDF_OCR_RENDER_DPI / 72)
            image = bitmap.to_pil()
            image.save(image_path, format="PNG")
        except MaterialParseError:
            raise
        except Exception as exc:  # noqa: BLE001 - 光栅化异常统一转可读解析失败
            raise MaterialParseError(f"PDF 页面光栅化失败：{exc}") from exc
        try:
            return _run_ocr_chain(image_path)
        except MaterialParseError:
            raise  # 两引擎未配置：维持既有降级文案口径
        except Exception as exc:  # noqa: BLE001 - OCR 引擎运行异常按 _parse_image 口径包装
            raise MaterialParseError(f"OCR 解析失败：{exc}") from exc
    finally:
        _safe_remove(image_path)


async def _parse_file(file_path: str, file_type: str, filename: str) -> tuple[str, list[dict[str, Any]]]:
    """按文件类型解析，返回 (全文文本, 拆分片段清单)。"""
    file_path = object_storage.ensure_local(file_path)  # minio 模式：本地缺失自动回源
    if not os.path.exists(file_path):
        raise MaterialParseError(f"文件不存在：{file_path}")
    if file_type == FileType.PDF:
        return await _parse_pdf(file_path)
    if file_type == FileType.WORD:
        return await _parse_word(file_path)
    if file_type == FileType.EXCEL:
        # .csv 走 stdlib 独立解析（openpyxl 打不开 CSV）；.xls 显式拒绝（见 _parse_excel）
        if file_path.lower().endswith(".csv"):
            return await _parse_csv(file_path)
        return await _parse_excel(file_path)
    if file_type == FileType.IMAGE:
        return await _parse_image(file_path)
    if file_type in (FileType.AUDIO, FileType.VIDEO):
        return await _parse_media(file_path, file_type)
    return await _parse_text(file_path)


async def _run_in_thread(func, *args):  # noqa: ANN001 - 阻塞解析放入线程池
    return await asyncio.to_thread(func, *args)


async def _parse_pdf(file_path: str) -> tuple[str, list[dict[str, Any]]]:
    """PDF 解析（pdfplumber；含表格结构化 DP-04；扫描件 OCR 回退，阶段二批次①）。

    页级判定：``extract_text`` 有效长度 ≥ ``_PDF_PAGE_TEXT_MIN_CHARS`` 的文本页走
    现状解析；空/近空文本页在 ``PDF_OCR_FALLBACK_ENABLED`` 开启且 pypdfium2 可用时，
    以 ~200 DPI 光栅化该页并复用图片 OCR 降级链（paddleocr→easyocr）识别，识别文本
    作为该页内容（content_type=text、page_no 保留、metadata 标记 ``ocr=true``）；
    该页表格不做线框探测（扫描件无线框信息，如实缺省）。混合型 PDF（部分文本页 +
    部分扫描页）由页级判定天然支持。

    降级语义（行为新增用开关门控，默认 true＝缺陷修正性质）：
    - pypdfium2 未安装：跳过 OCR 回退，整档与现状逐字节一致（WARNING 留痕）；
    - OCR 引擎双缺失（页循环前探测一次，R1）：整段回退跳过（防几百页扫描件每页
      空转光栅化拖满解析超时护栏），WARNING 留痕，失败文案回现状口径；
    - 单页 OCR 失败/引擎异常：该页产出空内容片段（metadata ``ocr_failed=true``，
      reason 标注「OCR 解析失败」或「PDF 页面光栅化失败」分级原因，G1）+
      WARNING，其余页照常（页级失败不整档失败）；OCR 成功但识别结果为空（合法
      空白页，G2）不产失败标记、该页无可用文本；
    - 整档所有页均无内容且回退已尝试：抛 ``MaterialParseError``，文案维持现状前缀
      「未解析到有效内容」并注明「疑为扫描件，OCR 回退失败：原因」；pypdfium2
      缺失、引擎双缺失或开关关闭时维持现状失败文案（由 ``parse_material`` 统一抛
      「未解析到有效内容」）。

    OCR 回退同受解析超时护栏约束（``parse_material`` 的 wait_for 覆盖本协程整体）。
    片段 metadata 另携带 ``section_path``（章节标题链，``_SectionTracker`` 页级状态
    跨页延续；页内表格/键值取该页最后一个标题的章节链，页级近似）。
    """
    try:
        import pdfplumber
    except ImportError as exc:
        raise MaterialParseError("PDF 解析器未安装（pdfplumber），请安装 requirements.txt 依赖") from exc

    settings = get_settings()
    ocr_enabled = settings.pdf_ocr_fallback_enabled
    pdfium_module: Any = None
    if ocr_enabled:
        try:
            import pypdfium2 as pdfium_module  # noqa: PLC0415
        except ImportError:
            pdfium_module = None
            logger.warning(
                "pdf_ocr_fallback_unavailable | reason=pypdfium2_not_installed | "
                "hint=扫描件 PDF OCR 回退不可用（pip install pypdfium2 后生效），扫描页按现状解析"
            )

    def _do() -> tuple[str, list[dict[str, Any]]]:
        texts: list[str] = []
        splits: list[dict[str, Any]] = []
        tracker = _SectionTracker()
        ocr_failures: list[str] = []
        ocr_attempted = False
        # R1：页循环前探测一次 OCR 引擎可用性——双缺失直接跳过整段回退（防几百页
        # 扫描件每页空转光栅化拖满解析超时护栏），WARNING 留痕
        ocr_engines_ready = ocr_enabled and pdfium_module is not None and _ocr_engine_available()
        if ocr_enabled and pdfium_module is not None and not ocr_engines_ready:
            logger.warning(
                "pdf_ocr_fallback_engines_missing | hint=需安装 paddleocr 或 easyocr，"
                "扫描件 PDF OCR 回退整体跳过（扫描页按现状解析）"
            )
        # R2：整档只打开一次 PdfDocument 句柄，逐页复用；惰性打开——纯文本 PDF
        # （全程无 OCR 页）零额外句柄开销
        pdfium_document: Any = None
        try:
            with pdfplumber.open(file_path) as pdf:
                for page_no, page in enumerate(pdf.pages, start=1):
                    page_text = page.extract_text() or ""
                    if len(page_text.strip()) >= _PDF_PAGE_TEXT_MIN_CHARS:
                        # 文本页：现状解析（标题/表格/键值 + section_path）
                        texts.append(page_text)
                        _collect_pdf_page_splits(page, page_text, page_no, splits, tracker)
                        continue
                    # 空/近空文本页：OCR 回退（开关开启 + pypdfium2 可用 + 引擎就绪）
                    if ocr_engines_ready:
                        ocr_attempted = True
                        if pdfium_document is None:
                            pdfium_document = pdfium_module.PdfDocument(file_path)
                        ocr_error: Optional[str] = None
                        ocr_text = ""
                        engine = ""
                        try:
                            ocr_text, engine = _render_page_and_ocr(pdfium_document, page_no - 1)
                        except MaterialParseError as exc:
                            ocr_error = str(getattr(exc, "message", exc))
                            logger.warning(
                                "pdf_ocr_page_failed | page=%d | reason=%s", page_no, ocr_error,
                            )
                        except Exception as exc:  # noqa: BLE001 - 页级失败不整档失败
                            ocr_error = str(exc)
                            logger.warning("pdf_ocr_page_failed | page=%d | reason=%s", page_no, exc)
                        if ocr_error is not None:
                            # OCR 失败：空片段留痕（嵌入侧自动跳过空文本），其余页照常
                            texts.append(page_text)
                            ocr_failures.append(f"第{page_no}页：{ocr_error}")
                            splits.append({
                                "content_type": "text",
                                "content_text": "",
                                "page_no": page_no,
                                "metadata": {"ocr_failed": True, "reason": ocr_error[:200]},
                            })
                        elif ocr_text.strip():
                            merged = (
                                f"{page_text}\n{ocr_text}".strip() if page_text.strip() else ocr_text
                            )
                            texts.append(merged)
                            splits.append({
                                "content_type": "text",
                                "content_text": ocr_text,
                                "page_no": page_no,
                                "metadata": {"ocr": True, "engine": engine},
                            })
                        else:
                            # G2：OCR 成功但结果为空（合法空白页）——不产失败标记，
                            # 该页无可用文本（不填 reason，避免误抄他页失败原因）
                            texts.append(page_text)
                        continue
                    # 现状路径（OCR 关闭 / pypdfium2 缺失 / 引擎双缺失 / 文本页照旧）
                    texts.append(page_text)
                    _collect_pdf_page_splits(page, page_text, page_no, splits, tracker)
        finally:
            if pdfium_document is not None:
                pdfium_document.close()

        full_text = "\n".join(texts)
        has_content = bool(full_text.strip()) or any(
            str(item.get("content_text") or "").strip() for item in splits
        )
        if not has_content:
            if ocr_attempted:
                reason = "；".join(ocr_failures) or "OCR 识别结果为空（扫描页无可用文本）"
                raise MaterialParseError(
                    f"未解析到有效内容（疑为扫描件，OCR 回退失败：{reason[:200]}）"
                )
            return "", []
        return full_text, splits

    return await _run_in_thread(_do)


def _collect_pdf_page_splits(
    page: Any, page_text: str, page_no: int, splits: list[dict[str, Any]], tracker: _SectionTracker
) -> None:
    """PDF 单页现状解析（标题/表格/键值拆分 + section_path，阶段二批次②）。

    与历史逐页解析逻辑等价，仅新增 metadata ``section_path``（页内表格/键值取该页
    最后一个标题的章节链——pdfplumber 表格无 y 坐标，页级近似，docstring 已注明）。
    """
    for line in page_text.splitlines():
        level = detect_heading_level(line)
        if level:
            tracker.advance(line.strip(), level)
            splits.append({
                "content_type": "section",
                "content_text": line.strip(),
                "page_no": page_no,
                "metadata": {"level": level},
            })
    for table in page.extract_tables() or []:
        splits.append({
            "content_type": "table",
            "content_text": _table_to_text(table),
            "page_no": page_no,
            "metadata": tracker.mark({"rows": len(table), "columns": len(table[0]) if table else 0,
                                      "raw": table}),
        })
        # label-value 型表格同步产出 key_value 片段（与 Word 解析口径一致）
        splits.extend({**item, "page_no": page_no}
                      for item in _table_key_value_splits(table, section_tracker=tracker))
    for pair in extract_key_values(page_text):
        splits.append({
            "content_type": "key_value",
            "content_text": f"{pair['key']}: {pair['value']}",
            "page_no": page_no,
            "metadata": tracker.mark(dict(pair)),
        })


async def _parse_word(file_path: str) -> tuple[str, list[dict[str, Any]]]:
    """Word 解析（python-docx：段落 + 表格；section_path 归属，阶段二批次②）。

    python-docx ≥1.1 提供 ``iter_inner_content``：按**真实文档序**遍历段落与表格，
    章节标题链（``_SectionTracker``）随遍历推进，表格片段归属其所在章节的标题路径
    （修正旧「段落全部在前、表格全部在后」伪序下的章节错配）。旧版 python-docx
    缺失该 API 时退回两段式旧序（行为与历史一致，表格章节取段落流末态近似）。

    旧版二进制 ``.doc``（OLE 复合文档）非 zip 包结构，python-docx 打开必报
    「Package not found」且无解析价值——提前显式拒绝并给出可操作的转存指引
    （2026-10-25 用户报障：国技科技评价方案 .doc 20MB 解析失败）。
    """
    if file_path.lower().endswith(".doc"):
        raise MaterialParseError(
            "暂不支持旧版 .doc 格式解析：请用 Word/WPS 将文档另存为 .docx（或转存 PDF）后重新上传"
        )
    try:
        import docx
        from docx.table import Table as _DocxTable
        from docx.text.paragraph import Paragraph as _DocxParagraph
    except ImportError as exc:
        raise MaterialParseError("Word 解析器未安装（python-docx），请安装依赖") from exc

    def _do() -> tuple[str, list[dict[str, Any]]]:
        try:
            document = docx.Document(file_path)
        except Exception as exc:  # noqa: BLE001 - 统一转可读的解析失败（损坏/伪装扩展名等）
            raise MaterialParseError(
                f"Word 文档打开失败（文件可能损坏或实际非 .docx 包结构）：{exc}"
            ) from exc
        texts: list[str] = []
        splits: list[dict[str, Any]] = []
        tracker = _SectionTracker()

        def _handle_paragraph(paragraph: Any) -> None:
            """处理单个段落（标题推进章节链 / 正文片段归属当前章节）。"""
            text = paragraph.text.strip()
            if not text:
                return
            texts.append(text)
            level = detect_heading_level(text)
            if level or (paragraph.style is not None and str(paragraph.style.name).startswith("Heading")):
                tracker.advance(text, level or 2)
                splits.append({
                    "content_type": "section", "content_text": text,
                    "metadata": {"level": level or 2},
                })
            else:
                splits.append({"content_type": "text", "content_text": text,
                               "metadata": tracker.mark({})})

        def _handle_table(table: Any) -> None:
            """处理单个表格（table + key_value 片段均归属当前章节路径）。"""
            rows = [[cell.text.strip() for cell in row.cells] for row in table.rows]
            splits.append({
                "content_type": "table",
                "content_text": _table_to_text(rows),
                "metadata": tracker.mark({"rows": len(rows), "columns": len(rows[0]) if rows else 0,
                                          "raw": rows}),
            })
            # label-value 型表格同步产出 key_value 片段（规则 structured 路径置信 1.0 直接命中）
            splits.extend(_table_key_value_splits(rows, section_tracker=tracker))

        blocks: Optional[list[Any]] = None
        try:
            blocks = list(document.iter_inner_content())  # python-docx ≥1.1：真实文档序
        except AttributeError:
            blocks = None
        if blocks is not None:
            for block in blocks:
                if isinstance(block, _DocxParagraph):
                    _handle_paragraph(block)
                elif isinstance(block, _DocxTable):
                    _handle_table(block)
        else:
            # 旧版 python-docx 兜底：两段式旧序（段落全部在前、表格全部在后）
            for paragraph in document.paragraphs:
                _handle_paragraph(paragraph)
            for table in document.tables:
                _handle_table(table)
        return "\n".join(texts), splits

    return await _run_in_thread(_do)


async def _parse_excel(file_path: str) -> tuple[str, list[dict[str, Any]]]:
    """Excel 解析（openpyxl：sheet 摘要 + 表格片段 + 全量行级 key_value，阶段二批次③）。

    相对旧版（仅前 10 行硬编码展开）的行为新增（默认生效，``EXCEL_KEY_VALUE_MAX_ROWS``
    控制展开上限）：
    - **sheet 摘要片段**：每 sheet 新增一个 text 片段（metadata ``sheet_summary=true``），
      内容 = 工作表规模 + 列头（≤20 列）+ 前 3 行样本值（每格截 30 字），作为 sheet 级
      语义检索锚（资料向量嵌入自动覆盖）；
    - **全量行级展开**：数据行不再截断于前 10 行，超 ``EXCEL_KEY_VALUE_MAX_ROWS`` 截断
      并 WARNING 留痕（table 片段 raw 仍全量保留）；
    - **junk 行排除**：单格行（仅 1 个非空格，全空行已在清洗阶段剔除）、重复装饰行
      （连续 3 行内容完全相同的合并标题行只保留首个）不产 key_value、不计配额；
    - **合计行分离**：行首列值命中「合计/总计/小计/累计/sum/total」（大小写不敏感）的
      行，产出 metadata ``derived=true`` 的标记片段并跳过列级展开（防止合计值污染
      精确匹配白名单；table 片段保留该行）。

    旧版 ``.xls``（BIFF 二进制格式）openpyxl 不支持（``InvalidFileException`` 且无
    解析价值）——提前显式拒绝并给出可操作的转存指引（对齐 .doc 拒绝先例，
    2026-11 批次⑤：.csv 已改走独立解析，.xls 不再被静默映射进 openpyxl 必失败路径）。
    """
    if file_path.lower().endswith(".xls"):
        raise MaterialParseError(
            "暂不支持旧版 .xls 格式解析：请用 Excel/WPS 将文件另存为 .xlsx（或转存 .csv）后重新上传"
        )
    try:
        import openpyxl
    except ImportError as exc:
        raise MaterialParseError("Excel 解析器未安装（openpyxl），请安装依赖") from exc

    def _do() -> tuple[str, list[dict[str, Any]]]:
        settings = get_settings()
        max_rows = max(settings.excel_key_value_max_rows, 0)
        workbook = openpyxl.load_workbook(file_path, data_only=True, read_only=True)
        texts: list[str] = []
        splits: list[dict[str, Any]] = []
        for sheet in workbook.worksheets:
            rows = [list(row) for row in sheet.iter_rows(values_only=True)]
            rows = [[("" if cell is None else str(cell)) for cell in row] for row in rows if any(row)]
            if not rows:
                continue
            headers = rows[0]
            texts.append(f"[{sheet.title}] " + " | ".join(headers))
            # 行级 key_value 展开（junk/合计行分离 + MAX_ROWS 上限），先算后装配
            # 保证片段顺序 = [sheet 摘要, table, key_value...]（摘要为 sheet 级检索锚置首）
            row_splits, derived_count = _excel_row_key_value_splits(
                sheet.title, rows, headers, max_rows,
            )
            summary_text, summary_meta = _build_sheet_summary(
                sheet.title, rows, headers, derived_count,
            )
            splits.append({
                "content_type": "text",
                "content_text": summary_text,
                "metadata": summary_meta,
            })
            splits.append({
                "content_type": "table",
                "content_text": _table_to_text(rows),
                "metadata": {"sheet": sheet.title, "rows": len(rows), "columns": len(headers),
                             "headers": headers, "raw": rows},
            })
            splits.extend(row_splits)
        return "\n".join(texts), splits

    return await _run_in_thread(_do)


def _build_sheet_summary(
    sheet_title: str, rows: list[list[str]], headers: list[str], derived_count: int
) -> tuple[str, dict[str, Any]]:
    """构造 sheet 摘要片段文本与 metadata（阶段二批次③）。

    内容 = 「工作表 {名}：{N行}×{M列}，列头：…（≤20 列）」+ 前 3 行样本值（每格截
    30 字）；metadata ``sheet_summary=true`` + ``derived_rows_excluded``（合计行剔除
    数留痕）。该片段作为 sheet 级语义检索锚，资料向量嵌入自动覆盖。
    """
    header_text = "、".join(
        str(h).strip() for h in headers[:_SHEET_SUMMARY_MAX_COLUMNS] if str(h).strip()
    )
    lines = [f"工作表 {sheet_title}：{len(rows)}行×{len(headers)}列，列头：{header_text}"]
    for row in rows[1:_SHEET_SUMMARY_SAMPLE_ROWS + 1]:
        sample = " | ".join(
            str(cell)[:_SHEET_SUMMARY_CELL_CHARS] for cell in row[:_SHEET_SUMMARY_MAX_COLUMNS]
        )
        lines.append(f"样本：{sample}")
    metadata: dict[str, Any] = {
        "sheet_summary": True,
        "sheet": sheet_title,
        "rows": len(rows),
        "columns": len(headers),
        "derived_rows_excluded": derived_count,
    }
    return "\n".join(lines), metadata


def _excel_row_key_value_splits(
    sheet_title: str, rows: list[list[str]], headers: list[str], max_rows: int
) -> tuple[list[dict[str, Any]], int]:
    """sheet 数据行的 key_value 展开片段（junk/合计行分离 + ``max_rows`` 上限）。

    Returns:
        ``(key_value 片段清单, 合计行剔除数)``。展开上限 ``max_rows`` 超限截断并
        WARNING 留痕；junk/装饰行不计配额；合计行产 ``derived=true`` 标记片段
        （``record`` 置空 dict，消费侧 ``_key_values_from_split`` 展开为零键值对，
        不污染精确匹配白名单）。
    """
    data_rows = rows[1:]
    decorative = _decorative_run_mask(data_rows)
    row_splits: list[dict[str, Any]] = []
    derived_count = 0
    expanded = 0
    truncated = False
    for idx, row in enumerate(data_rows):
        if decorative[idx]:
            continue  # 重复装饰行：不产 key_value、不计配额
        if _is_junk_row(row):
            continue  # 单格行（全空行已在清洗阶段剔除）
        if _is_total_row(row):
            derived_count += 1
            first = next((str(cell).strip() for cell in row if str(cell).strip()), "")
            row_splits.append({
                "content_type": "key_value",
                "content_text": f"{first}（合计行，不参与字段匹配）",
                "metadata": {"sheet": sheet_title, "derived": True, "record": {}},
            })
            continue
        if max_rows and expanded >= max_rows:
            # G5：配额满后不 break——继续扫描剩余行（合计行仍产 derived 片段、
            # derived_rows_excluded 不欠数），仅可展开行停止产出
            truncated = True
            continue
        record = {str(headers[i]): row[i] for i in range(min(len(headers), len(row)))}
        row_splits.append({
            "content_type": "key_value",
            "content_text": "; ".join(f"{k}: {v}" for k, v in record.items() if v),
            "metadata": {"sheet": sheet_title, "record": record},
        })
        expanded += 1
    if truncated:
        logger.warning(
            "excel_key_value_truncated | sheet=%s | limit=%d | total_data_rows=%d",
            sheet_title, max_rows, len(data_rows),
        )
    return row_splits, derived_count


#: CSV 替换字符阈值（G6）：超过「字节数 1% 与 16 个」二者取大即判定编码不可识别
_CSV_REPLACEMENT_MIN_CHARS = 16


def _decode_csv_bytes(raw: bytes) -> str:
    """CSV 字节流解码（G6，代码审查修复）：UTF-8(BOM) → GB18030 → 可读报错。

    - 先按 ``utf-8-sig`` 严格解码（兼容带 BOM 的 Excel 导出）；
    - 失败回退 ``gb18030`` 严格解码（GBK/GB2312 系 Excel 导出的超集）；
    - 仍失败按替换字符解码，U+FFFD 超阈值即抛 ``MaterialParseError``——不再用
      ``errors="ignore"`` 静默丢字节（二进制伪装 csv 直接给可读指引）。
    """
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    text = raw.decode("utf-8-sig", errors="replace")
    threshold = max(len(raw) // 100, _CSV_REPLACEMENT_MIN_CHARS)
    if text.count("�") > threshold:
        raise MaterialParseError(
            "CSV 文件编码无法识别（非 UTF-8/GBK 文本，疑似二进制或已损坏）："
            "请用 Excel/WPS 将文件另存为「CSV UTF-8」后重新上传"
        )
    return text


async def _parse_csv(file_path: str) -> tuple[str, list[dict[str, Any]]]:
    """CSV 解析（stdlib csv：首行表头 + 数据行，产 table 片段，2026-11 批次⑤）。

    - 编码链 ``utf-8-sig → gb18030 → 可读报错``（G6：GBK 导出不再静默乱码）；
    - 产一个 table 片段（headers 入 metadata，与 Excel/Word 表格片段口径一致，
      ``table_key_value_candidates`` 可直接消费 headers×数据行做规则精确匹配）；
    - 空文件/全空行：返回空清单，由 ``parse_material`` 统一判「未解析到有效内容」。
    """
    import csv

    def _do() -> tuple[str, list[dict[str, Any]]]:
        with open(file_path, "rb") as handle:
            text = _decode_csv_bytes(handle.read())
        rows = [
            row for row in csv.reader(text.splitlines())
            if any((cell or "").strip() for cell in row)
        ]
        if not rows:
            return "", []
        rows = [[("" if cell is None else str(cell)) for cell in row] for row in rows]
        headers = rows[0]
        texts = [" | ".join(headers)] + [" | ".join(row) for row in rows[1:]]
        split = {
            "content_type": "table",
            "content_text": _table_to_text(rows),
            "metadata": {"sheet": "", "rows": len(rows), "columns": len(headers),
                         "headers": headers, "raw": rows, "format": "csv"},
        }
        return "\n".join(texts), [split]

    return await _run_in_thread(_do)


async def _parse_image(file_path: str) -> tuple[str, list[dict[str, Any]]]:
    """图片 OCR（paddleocr/easyocr 延迟导入；未配置时明确降级，不报 500）。

    引擎降级链抽为 ``_run_ocr_chain`` 供 PDF 扫描页 OCR 回退复用（阶段二批次①）；
    本函数行为与历史逐字节一致。
    """
    try:
        text, engine = await _run_in_thread(_run_ocr_chain, file_path)
    except MaterialParseError:
        raise  # 两引擎未配置：维持既有降级文案口径
    except Exception as exc:  # noqa: BLE001 - OCR 引擎异常按失败记录
        raise MaterialParseError(f"OCR 解析失败：{exc}") from exc
    return text, [{
        "content_type": "image",
        "content_text": text,
        "metadata": {"engine": engine, "degraded": False},
    }]


def _paddle_ocr(file_path: str) -> str:
    from paddleocr import PaddleOCR  # noqa: PLC0415

    engine = PaddleOCR(use_angle_cls=True, lang="ch", show_log=False)
    result = engine.ocr(file_path, cls=True)
    lines: list[str] = []
    for page in result or []:
        for item in page or []:
            if item and len(item) > 1 and isinstance(item[1], (list, tuple)):
                lines.append(str(item[1][0]))
    return "\n".join(lines)


def _easy_ocr(file_path: str) -> str:
    import easyocr  # noqa: PLC0415

    reader = easyocr.Reader(["ch_sim", "en"])
    return "\n".join(item[1] for item in reader.readtext(file_path) if len(item) > 1)


async def _parse_media(file_path: str, file_type: str) -> tuple[str, list[dict[str, Any]]]:
    """音视频转写（whisper 延迟导入；未配置时明确降级）。"""
    try:
        import whisper  # noqa: PLC0415
    except ImportError:
        raise MaterialParseError(
            f"{'音频' if file_type == FileType.AUDIO else '视频'}转写能力未配置（需安装 openai-whisper）；"
            "请安装后重新解析，或改用文档格式上传"
        )

    def _do() -> str:
        model = whisper.load_model("base")
        result = model.transcribe(file_path)
        return str(result.get("text", ""))

    text = await _run_in_thread(_do)
    return text, [{
        "content_type": FileType.AUDIO if file_type == FileType.AUDIO else FileType.VIDEO,
        "content_text": text,
        "metadata": {"engine": "whisper-base", "degraded": False},
    }]


async def _parse_text(file_path: str) -> tuple[str, list[dict[str, Any]]]:
    """纯文本解析（txt/md/json：标题/段落/键值拆分；section_path 归属，阶段二批次②）。

    键值提取改为逐行在主循环内计算（``extract_key_values`` 本就按行处理），键值片段
    归属其所在行的章节路径；片段生成顺序与历史逐字节一致（正文/标题先行、键值殿后）。
    """
    def _do() -> tuple[str, list[dict[str, Any]]]:
        with open(file_path, "r", encoding="utf-8", errors="ignore") as handle:
            content = handle.read()
        splits: list[dict[str, Any]] = []
        deferred_key_values: list[dict[str, Any]] = []
        tracker = _SectionTracker()
        buffer: list[str] = []
        for line in content.splitlines():
            level = detect_heading_level(line)
            if level:
                if buffer:
                    splits.append({"content_type": "text", "content_text": "\n".join(buffer),
                                   "metadata": tracker.mark({})})
                    buffer = []
                tracker.advance(line.strip(), level)
                splits.append({"content_type": "section", "content_text": line.strip(),
                               "metadata": {"level": level}})
            else:
                buffer.append(line)
                for pair in extract_key_values(line):
                    deferred_key_values.append({
                        "content_type": "key_value",
                        "content_text": f"{pair['key']}: {pair['value']}",
                        "metadata": tracker.mark(dict(pair)),
                    })
        if buffer:
            splits.append({"content_type": "text", "content_text": "\n".join(buffer),
                           "metadata": tracker.mark({})})
        splits.extend(deferred_key_values)
        return content, splits

    return await _run_in_thread(_do)


def _table_to_text(table: list[list[Any]]) -> str:
    """表格转结构化文本（行列以 ``|`` 分隔，DP-04 格式转换）。"""
    return "\n".join(" | ".join("" if cell is None else str(cell) for cell in row) for row in table)


async def load_material_texts(session: AsyncSession, material_ids: list[str]) -> tuple[list[str], list[str]]:
    """加载已解析资料文本（Agent field_mapping 输入）。

    Returns:
        (文本块清单, 未能提供的 material_id 清单)
    """
    texts: list[str] = []
    missing: list[str] = []
    for material_id in material_ids:
        try:
            material = await get_material(session, material_id, with_splits=False)
        except NotFoundError:
            missing.append(material_id)
            continue
        if material.processing_status == ProcessingStatus.PARSED.value and material.parsed_content:
            texts.append(material.parsed_content)
        else:
            missing.append(material_id)
    return texts, missing


#: 单资料表格片段行数安全上限（防异常大表拖垮上下文；正常资料远小于该值）
_MAX_FRAGMENT_TABLE_ROWS = 2000

#: label-value 表格行内成对展开的行宽约束：2~8 列的偶数列表格通常是
#: 「标签 值 标签 值」布局；更宽的表为行记录式，成对展开会产生语义错配噪音
_PAIR_TABLE_MAX_COLUMNS = 8
#: label 单元格长度上限（标签为短文本；过长视为描述性内容）
_PAIR_LABEL_MAX_CHARS = 24
#: value 单元格长度上限（过长视为段落描述而非字段值）
_PAIR_VALUE_MAX_CHARS = 200
#: 单表键值候选上限（防异常大表）
_MAX_TABLE_KEY_CANDIDATES = 200


def table_key_value_candidates(
    rows: list[list[Any]], headers: Optional[list[Any]] = None
) -> list[dict[str, Any]]:
    """从表格原始行提取「标签: 值」键值候选（label-value 型调查表，C1 基本信息表等）。

    两种形态：
    - 表头×数据行：``headers`` 非空时按列配对（Excel 行记录之外的 docx/pdf 补充）；
    - 行内成对：无表头且行宽为 2~8 偶数列时按「(cell0,cell1),(cell2,cell3)…」配对，
      label 位与值位相同（合并单元格标题行）或超长的候选自然跳过。

    候选仅供 ``key_values_to_structured`` 白名单精确匹配消费（无命中即忽略，不误填），
    与 LLM 上下文隔离；解析侧（``_parse_word``/``_parse_pdf``）复用本函数产出
    key_value 拆分片段。
    """
    candidates: list[dict[str, Any]] = []

    def _add(label: Any, value: Any) -> None:
        key = str(label or "").strip()
        val = "" if value is None else str(value).strip()
        if not key or not val or key == val:
            return
        if len(key) > _PAIR_LABEL_MAX_CHARS or len(val) > _PAIR_VALUE_MAX_CHARS:
            return
        candidates.append({"key": key, "value": val})

    header_names = [str(h or "").strip() for h in (headers or []) if str(h or "").strip()]
    for row in rows[:_MAX_TABLE_KEY_CANDIDATES]:
        if not isinstance(row, list):
            continue
        cells = ["" if cell is None else str(cell) for cell in row]
        if header_names:
            # 有表头：按「表头列 × 单元格」配对（行记录语义，不做行内成对）
            for j, header in enumerate(header_names):
                if j < len(cells):
                    _add(header, cells[j])
            continue
        width = len(cells)
        if width % 2 == 0 and 2 <= width <= _PAIR_TABLE_MAX_COLUMNS:
            for j in range(0, width, 2):
                _add(cells[j], cells[j + 1])
    return candidates[:_MAX_TABLE_KEY_CANDIDATES]


def _table_key_value_splits(
    rows: list[list[Any]],
    *,
    section_tracker: Optional[_SectionTracker] = None,
) -> list[dict[str, Any]]:
    """把表格键值候选转为 key_value 拆分片段（解析侧入库形态，含溯源标记）。

    ``section_tracker`` 非空时片段 metadata 附带当前章节路径（阶段二批次②）。
    """
    splits: list[dict[str, Any]] = []
    for pair in table_key_value_candidates(rows):
        metadata: dict[str, Any] = {"key": pair["key"], "value": pair["value"], "source": "table_pair"}
        if section_tracker is not None:
            section_tracker.mark(metadata)
        splits.append({
            "content_type": "key_value",
            "content_text": f"{pair['key']}: {pair['value']}",
            "metadata": metadata,
        })
    return splits


@log_calls
async def load_material_fragments(session: AsyncSession, material_ids: list[str]) -> dict[str, Any]:
    """加载资料拆分片段（DP-02 产物的结构化消费，智能填报优化 AG-02/05）。

    - ``key_value`` 片段 → ``[{"key", "value"}]``，供规则抽取 structured 路径（置信 1.0）；
    - ``table`` 片段 → ``[{"material_id", "title", "headers", "rows"}]``（表头 + 数据行，
      不含表头行），供 LLM 抽取按「表头+行」结构化序列化，不与纯文本混块截断；
    - ``table`` 片段同时做行内 label-value 候选展开 → ``table_key_candidates``
      （仅供规则精确匹配，不注入 LLM 上下文；存量素材无需重新解析即可命中）。

    Returns:
        ``{"key_values": [...], "tables": [...], "table_key_candidates": [...],
        "missing": [material_id]}``
    """
    key_values: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    table_key_candidates: list[dict[str, Any]] = []
    missing: list[str] = []
    for material_id in material_ids:
        try:
            material = await get_material(session, material_id, with_splits=True)
        except NotFoundError:
            missing.append(material_id)
            continue
        if material.processing_status != ProcessingStatus.PARSED.value:
            missing.append(material_id)
            continue
        for split in material.splits:
            meta = split.metadata_ if isinstance(split.metadata_, dict) else {}
            if split.content_type == "key_value":
                key_values.extend(_key_values_from_split(split.content_text, meta))
            elif split.content_type == "table":
                fragment = _table_from_split(split.content_text, meta)
                if fragment is not None:
                    fragment["material_id"] = material.material_id
                    tables.append(fragment)
                raw_rows = meta.get("raw") if isinstance(meta.get("raw"), list) else []
                table_key_candidates.extend(table_key_value_candidates(
                    [row for row in raw_rows if isinstance(row, list)],
                    headers=meta.get("headers") if isinstance(meta.get("headers"), list) else None,
                ))
    logger.debug(
        "material_fragments_loaded | materials=%d | key_values=%d | tables=%d | table_key_candidates=%d",
        len(material_ids), len(key_values), len(tables), len(table_key_candidates),
    )
    return {
        "key_values": key_values, "tables": tables,
        "table_key_candidates": table_key_candidates, "missing": missing,
    }


def _key_values_from_split(content_text: Optional[str], meta: dict[str, Any]) -> list[dict[str, Any]]:
    """从 key_value 片段还原 ``[{"key", "value"}]``（Excel 行记录展开 / 解析器键值对 / 文本兜底）。"""
    record = meta.get("record")
    if isinstance(record, dict):
        # Excel 行记录：多列展开为多个键值对，由 key_values_to_structured 按列名精确匹配
        return [
            {"key": str(k).strip(), "value": v}
            for k, v in record.items()
            if str(k).strip() and v not in (None, "")
        ]
    meta_key = meta.get("key")
    if meta_key is not None and meta.get("value") not in (None, ""):
        return [{"key": str(meta_key).strip(), "value": meta["value"]}]
    text = (content_text or "").strip()
    if not text:
        return []
    normalized = text.replace("：", ":")
    head, _, tail = normalized.partition(":")
    if head.strip() and tail.strip():
        return [{"key": head.strip(), "value": tail.strip()}]
    return []


def _table_from_split(content_text: Optional[str], meta: dict[str, Any]) -> Optional[dict[str, Any]]:
    """从 table 片段还原 ``{"title", "headers", "rows"}``（raw 优先，管道符文本兜底）。"""
    raw_rows = meta.get("raw") if isinstance(meta.get("raw"), list) else None
    if raw_rows is None:
        raw_rows = [
            [cell.strip() for cell in line.split("|")]
            for line in (content_text or "").splitlines() if line.strip()
        ]
    rows = [list(row) for row in raw_rows if isinstance(row, list)]
    if not rows:
        return None
    meta_headers = meta.get("headers")
    if isinstance(meta_headers, list) and meta_headers:
        headers = [str(h) for h in meta_headers]
        body = rows[1:] if len(rows) > 1 else []
    else:
        headers = [("" if cell is None else str(cell)) for cell in rows[0]]
        body = rows[1:]
    body = [
        [("" if cell is None else str(cell)) for cell in row][: _MAX_FRAGMENT_TABLE_ROWS]
        for row in body[:_MAX_FRAGMENT_TABLE_ROWS]
    ]
    return {
        "title": str(meta.get("sheet") or ""),
        "headers": headers,
        "rows": body,
    }
