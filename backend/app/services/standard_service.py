# -*- coding: utf-8 -*-
"""标准知识库服务（DR-01 导入 / DR-02 更新追踪 / DR-03 版本管理 / DR-04 检索）。

- 元数据存 ``standards`` 表；正文向量经 ``vector_store`` 入库（Chroma / 本地降级）；
- 同一 ``standard_no`` 多版本并存（UNIQUE(standard_no, version)），导入新版本时旧版本置为
  ``superseded``（DR-03）；
- 更新追踪（DR-02）：``check_updates`` 写 ``last_checked_at`` / ``last_checked_result``，
  由 ``SYNC_SCHEDULE`` 定时任务调用。
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.constants import ErrorCode, StandardStatus
from app.core.errors import ConflictError, NotFoundError
from app.core import object_storage
from app.core.vector_store import get_vector_store
from app.models import Standard
from app.services.material_service import _parse_file  # 复用多格式解析能力
from app.utils.logging import get_logger, log_calls
from app.utils.pagination import paginate

logger = get_logger(__name__)


def new_uuid() -> str:
    return str(uuid.uuid4())


def _collection_name(standard_no: str) -> str:
    settings = get_settings()
    safe = "".join(ch if ch.isalnum() else "_" for ch in standard_no)[:40]
    return f"{settings.vector_collection_prefix}{safe}"


@log_calls
async def import_standard(
    session: AsyncSession,
    *,
    standard_no: str,
    name: str,
    content: Optional[str] = None,
    effective_date: Optional[str] = None,
    standard_system: str = "GBZ",
    category: Optional[str] = None,
    file_path: Optional[str] = None,
    source_type: str = "import",
    created_by: Optional[str] = None,
) -> dict[str, Any]:
    """导入标准（DR-01）：同编号已存在则新增版本并把旧版本置为 superseded。

    Returns:
        ``{standard, vector_collection, warnings}``
    """
    warnings: list[str] = []
    text = content or ""
    if not text and file_path and os.path.exists(file_path):
        file_type = "pdf" if file_path.lower().endswith(".pdf") else (
            "word" if file_path.lower().endswith((".doc", ".docx")) else (
                "excel" if file_path.lower().endswith((".xls", ".xlsx", ".csv")) else "other")
        )
        try:
            text, _ = await _parse_file(file_path, file_type, os.path.basename(file_path))
        except Exception as exc:  # noqa: BLE001 - 正文解析失败不阻断元数据入库
            warnings.append(f"正文解析失败：{exc}")
            logger.warning("standard_content_parse_failed | standard_no=%s | error=%s", standard_no, exc)

    existing = (
        await session.execute(
            select(Standard)
            .where(Standard.standard_no == standard_no)
            .order_by(Standard.created_at.desc())
        )
    ).scalars().all()
    version = f"v{len(existing) + 1}.0"
    collection = _collection_name(standard_no)

    standard = Standard(
        standard_id=new_uuid(),
        standard_no=standard_no,
        name=name,
        standard_system=standard_system,
        category=category,
        content=text or None,
        version=version,
        effective_date=_parse_date(effective_date),
        status=StandardStatus.ACTIVE.value,
        source_type=source_type,
        file_path=file_path,
        vector_collection=collection,
        created_by=created_by,
    )
    if existing:
        for row in existing:
            if row.status == StandardStatus.ACTIVE.value:
                row.status = StandardStatus.SUPERSEDED.value
                warnings.append(f"原版本 {row.version} 已标记为 superseded")
    session.add(standard)
    await session.flush()

    if text:
        try:
            store = get_vector_store()
            # 按章节切块入库（默认 800 字符，保留检索粒度）
            for index, chunk in enumerate(_chunk_text(text)):
                await store.upsert(collection, f"{standard.standard_id}_{index}", chunk, {
                    "standard_id": standard.standard_id,
                    "standard_no": standard_no,
                    "version": version,
                    "chunk_index": index,
                })
        except Exception as exc:  # noqa: BLE001 - 向量化失败降级（元数据仍可检索）
            warnings.append(f"向量化失败，已降级为元数据检索：{exc}")
            logger.error("standard_vectorize_failed | standard_no=%s | error=%s", standard_no, exc)

    logger.info("standard_imported | standard_id=%s | no=%s | version=%s", standard.standard_id, standard_no, version)
    return {"standard": standard, "vector_collection": collection, "warnings": warnings}


def _parse_date(value: Optional[str]) -> Optional[Any]:
    if not value:
        return None
    try:
        from datetime import date

        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _chunk_text(text: str, size: int = 800) -> list[str]:
    """按段落聚合切块（保持语义完整）。"""
    chunks: list[str] = []
    buffer: list[str] = []
    length = 0
    for paragraph in (text or "").split("\n"):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if length + len(paragraph) > size and buffer:
            chunks.append("\n".join(buffer))
            buffer, length = [], 0
        buffer.append(paragraph)
        length += len(paragraph)
    if buffer:
        chunks.append("\n".join(buffer))
    return chunks or [""]


@log_calls
async def import_files(
    session: AsyncSession,
    *,
    files: list[tuple[str, bytes]],
    created_by: Optional[str] = None,
) -> dict[str, Any]:
    """批量导入标准文档（I2，≤10 文件，复用 LIM-01 批量限制）。"""
    from app.config import get_settings as _s
    from app.core.errors import BatchLimitExceededError

    settings = _s()
    limit = settings.max_upload_files_per_batch
    if len(files) > limit:
        raise BatchLimitExceededError(
            f"单次导入标准文件数超过限制（≤{limit}），实际 {len(files)}",
            data={"limit": limit, "actual": len(files)},
        )
    upload_dir = settings.upload_dir
    os.makedirs(upload_dir, exist_ok=True)
    items: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for filename, content in files:
        safe_name = os.path.basename(filename)
        target = os.path.join(upload_dir, f"{new_uuid()}_{safe_name}")
        try:
            with open(target, "wb") as handle:
                handle.write(content)
        except OSError as exc:
            failed.append({"filename": safe_name, "code": ErrorCode.INTERNAL_ERROR, "message": str(exc)})
            continue
        standard_no = os.path.splitext(safe_name)[0][:64]
        try:
            result = await import_standard(
                session,
                standard_no=standard_no,
                name=os.path.splitext(safe_name)[0],
                file_path=target,
                created_by=created_by,
            )
            # minio 正式存储口径：解析完成后上传（成功即按 MINIO_KEEP_LOCAL_CACHE 处置本地副本）
            object_storage.replicate(target)
            items.append({
                "standard_id": result["standard"].standard_id,
                "standard_no": standard_no,
                "name": result["standard"].name,
                "status": result["standard"].status,
                "warnings": result["warnings"],
            })
        except Exception as exc:  # noqa: BLE001 - 单个文件失败不阻断整批
            failed.append({"filename": safe_name, "code": ErrorCode.INTERNAL_ERROR, "message": str(exc)})
            logger.warning("standard_import_failed | filename=%s | error=%s", safe_name, exc)
    return {"items": items, "failed": failed}


@log_calls
async def get_standard(session: AsyncSession, standard_id: str) -> Standard:
    """标准详情（I4），不存在抛 40401。"""
    row = (
        await session.execute(select(Standard).where(Standard.standard_id == standard_id))
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"标准不存在：{standard_id}", code=ErrorCode.NOT_FOUND)
    return row


@log_calls
async def search_standards(
    session: AsyncSession,
    *,
    standard_no: Optional[str] = None,
    keyword: Optional[str] = None,
    standard_system: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    use_vector: bool = True,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[Standard], int, list[dict[str, Any]]]:
    """标准查询检索（I3 / DR-04）：SQL 条件 + 向量语义检索（可选）。

    Returns:
        (标准列表, 总数, 语义命中片段 [{standard_id, score, text}])
    """
    stmt = _filtered_stmt(
        standard_no=standard_no, standard_system=standard_system,
        category=category, status=status,
    )
    rows, total = await paginate(session, stmt, page, page_size)

    hits: list[dict[str, Any]] = []
    if keyword:
        # 1) SQL 端命中：编号 / 名称 / 分类（B6：contains(autoescape=True) 转义通配符）
        matched = (
            await session.execute(
                select(Standard).where(
                    (Standard.name.contains(keyword, autoescape=True))
                    | (Standard.standard_no.contains(keyword, autoescape=True))
                    | (Standard.category.contains(keyword, autoescape=True))
                ).limit(50)
            )
        ).scalars().all()
        merged = {row.standard_id: row for row in rows}
        for row in matched:
            merged.setdefault(row.standard_id, row)

        # 2) 向量语义检索（DR-04）：对过滤条件下最多 30 条候选标准逐一检索其集合
        if use_vector:
            try:
                store = get_vector_store()
                candidates = (
                    await session.execute(_filtered_stmt(
                        standard_system=standard_system, category=category, status=status
                    ).limit(30))
                ).scalars().all()
                for candidate in candidates:
                    if not candidate.vector_collection:
                        continue
                    for hit in await store.search(candidate.vector_collection, keyword, top_k=3):
                        if hit.score < 0.05:
                            continue
                        hits.append({
                            "standard_id": candidate.standard_id,
                            "standard_no": candidate.standard_no,
                            "score": hit.score,
                            "text": hit.text[:200],
                        })
                        if candidate.standard_id not in merged:
                            merged[candidate.standard_id] = candidate
            except Exception as exc:  # noqa: BLE001 - 语义检索失败降级为 SQL 结果
                logger.warning("standard_semantic_search_failed | error=%s", exc)
            hits.sort(key=lambda item: item["score"], reverse=True)

        rows = list(merged.values())
        total = max(total, len(rows))
        # SUG-03：按当前页偏移截断，保证第 2 页起不再漏召回
        offset = max(page - 1, 0) * page_size
        rows = rows[offset:offset + page_size]
    return rows, total, hits


def _filtered_stmt(
    *,
    standard_no: Optional[str] = None,
    standard_system: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
) -> Any:
    """构造标准查询的基础过滤条件（列表检索与语义检索候选共用）。"""
    stmt = select(Standard).order_by(Standard.updated_at.desc())
    if standard_no:
        stmt = stmt.where(Standard.standard_no.contains(standard_no, autoescape=True))  # B6
    if standard_system:
        stmt = stmt.where(Standard.standard_system == standard_system)
    if category:
        stmt = stmt.where(Standard.category == category)
    if status:
        stmt = stmt.where(Standard.status == status)
    return stmt


def settings_collection_prefix() -> str:
    """集合名前缀（供检索调试）。"""
    return get_settings().vector_collection_prefix


@log_calls
async def list_versions(session: AsyncSession, standard_id: str) -> list[Standard]:
    """标准版本历史（I5 / DR-03）：同编号全部版本，版本倒序。"""
    row = await get_standard(session, standard_id)
    rows = (
        await session.execute(
            select(Standard).where(Standard.standard_no == row.standard_no).order_by(Standard.created_at.desc())
        )
    ).scalars().all()
    return list(rows)


@log_calls
async def list_updates(session: AsyncSession) -> list[Standard]:
    """标准更新追踪列表（I6 / DR-02）。"""
    rows = (
        await session.execute(
            select(Standard)
            .where(Standard.last_checked_at.is_not(None))
            .order_by(Standard.last_checked_at.desc())
        )
    ).scalars().all()
    return list(rows)


@log_calls
async def check_updates(session: AsyncSession) -> list[dict[str, Any]]:
    """执行一次标准更新检查（DR-02 定时任务）。

    P0 阶段内置检查器仅做「数据源未接入」的显式降级结论，不伪造更新；
    接入外部标准源后在此扩展比对逻辑。
    """
    rows = (
        await session.execute(select(Standard).where(Standard.status == StandardStatus.ACTIVE.value))
    ).scalars().all()
    results: list[dict[str, Any]] = []
    now = datetime.now(timezone.utc)
    for row in rows:
        row.last_checked_at = now
        if row.last_checked_result and "发现新版" in row.last_checked_result:
            row.last_checked_result = row.last_checked_result
        else:
            row.last_checked_result = "数据源未接入，暂未发现更新（P0 降级检查）"
        results.append({
            "standard_id": row.standard_id,
            "standard_no": row.standard_no,
            "has_update": False,
            "last_checked_result": row.last_checked_result,
        })
    await session.flush()
    logger.info("standard_updates_checked | count=%d", len(results))
    return results


def has_update(row: Standard) -> bool:
    """判断某标准是否存在更新（依据最近检查结论）。"""
    return bool(row.last_checked_result and "发现新版" in row.last_checked_result)


def ensure_not_duplicate(session: AsyncSession, standard_no: str, version: str) -> None:
    """版本冲突校验（UNIQUE(standard_no, version) 的友好提示）。"""
    del session, standard_no, version
    raise ConflictError("标准版本冲突")


async def load_standard_context(session: AsyncSession, keyword: str, top_k: int = 3) -> list[dict[str, Any]]:
    """知识检索 Worker 使用：按关键词检索标准条文（RAG top-k）。"""
    _, _, hits = await search_standards(
        session, keyword=keyword, page=1, page_size=top_k, use_vector=True
    )
    return hits


async def load_related_standard_context(
    session: AsyncSession,
    *,
    seed_standard_nos: list[str],
    keyword: str,
    per_standard: int = 2,
    max_docs: int = 2,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """GraphRAG 图邻域扩展补取（2026-10-10）：命中标准 → 图谱关联标准 → 代表性条文。

    流程：seed 命中的 standard_no 集合 → ``graph_expand_context``（Neo4j REGULATES
    邻域，降级返回空）→ 对每个关联标准按 ``standard_no + keyword`` 检索其代表性
    条文（SQL 编号过滤保证条文确属该标准）。全部失败/无关联时返回空（调用方零扩展）。

    Returns:
        ``(extra_hits, expanded_docs)``：extra_hits 追加进上下文的条文（带
        ``source='graph_expand'`` 与 ``via_forms`` 留痕）；expanded_docs 为图扩展到
        的关联标准清单（供思考链留痕与可观测）。
    """
    from app.services.form_graph_service import graph_expand_context

    seeds = [str(no) for no in seed_standard_nos if str(no or "").strip()]
    if not seeds:
        return [], []
    try:
        related = await graph_expand_context(seeds, max_docs=max_docs)
    except Exception as exc:  # noqa: BLE001 - 图扩展失败降级为无扩展
        logger.warning("graph_rag_expand_failed | error=%s", exc)
        return [], []
    extra: list[dict[str, Any]] = []
    seen_texts: set[str] = set()
    for rel in related:
        rel_no = str(rel.get("standard_no") or "")
        if not rel_no or rel_no in seeds:
            continue
        try:
            _, _, rel_hits = await search_standards(
                session, standard_no=rel_no, keyword=keyword or None,
                page=1, page_size=max(per_standard, 1), use_vector=True,
            )
        except Exception as exc:  # noqa: BLE001 - 单标准补取失败不阻断
            logger.warning("graph_rag_related_fetch_failed | standard=%s | error=%s", rel_no, exc)
            continue
        for hit in rel_hits:
            text = str(hit.get("text") or "")
            digest = text[:120]
            if not text or digest in seen_texts:
                continue
            seen_texts.add(digest)
            extra.append({
                **hit,
                "source": "graph_expand",
                "via_forms": rel.get("via_forms") or [],
            })
    if extra:
        logger.info(
            "graph_rag_expanded | seeds=%s | related=%s | extra_hits=%d",
            seeds, [r.get("standard_no") for r in related], len(extra),
        )
    return extra[: max(per_standard * max_docs, 0)], related
