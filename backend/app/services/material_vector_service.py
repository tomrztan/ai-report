# -*- coding: utf-8 -*-
"""资料片段向量集合服务（R-04 资料侧，2026-11 资料向量化批次②）。

- **单集合多租户**：全部资料片段落单一集合（``MATERIAL_VECTOR_COLLECTION_PREFIX``，
  默认 ``oh_mat``），租户隔离靠 metadata ``tenant_id`` 过滤**不靠集合名**（标准集合
  按编号分集合的先例不适用于高基数资料）；
- **写入**：``parse_material`` 成功后异步嵌入该资料全部 splits（幂等 upsert，重复
  解析覆盖）；失败仅 WARNING 不阻断解析主链路（对齐自动标注接线先例）；受
  ``MATERIAL_VECTOR_ENABLED`` 门控（默认关，关闭态零额外行为）；
- **检索**：租户过滤必传（Milvus 走 ``filter_expr``、local/chroma 走
  ``metadata_filter``），无租户上下文抛错——禁止匿名/跨租户召回路径；auth-off
  直通默认租户（与 ``apply_tenant_filter`` 口径一致）；
- **删除级联**：``delete_material`` 时按 ``material_id`` 过滤表达式清理向量；
- **邻居回捞**（批次④）：命中片段按 DB（split_results 按 id 插入序 = 嵌入时的
  chunk_index）回捞前后各 1 段相邻文本，标注【相邻上下文】拼接（每段 1500 字截断）。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.tenant import TenantContextError, current_principal
from app.core.vector_store import (
    SearchHit,
    get_vector_store,
    milvus_json_expr,
)
from app.utils.logging import get_logger, log_calls

logger = get_logger(__name__)

#: 邻居回捞单段文本截断（与资料片段既有截断口径一致）
NEIGHBOR_TEXT_LIMIT = 1500
#: 向量召回最低分数下限（哈希词袋余弦的分值噪声地板，低于视为无关）
DEFAULT_SCORE_MIN = 0.05
#: 解析侧 split.metadata_ 透传进向量 metadata 的白名单（阶段二批次：全标量，local/chroma
#: 兼容——section_path 章节标题链 str、sheet_summary/ocr/ocr_failed/derived 布尔标记）
INHERITED_METADATA_KEYS = ("section_path", "sheet_summary", "ocr", "ocr_failed", "derived")


def material_collection_name() -> str:
    """资料片段向量集合名（单集合，租户靠过滤）。"""
    return get_settings().material_vector_collection_prefix


def resolve_tenant_id() -> str:
    """解析当前租户 ID（auth-off 直通默认租户，与 DB 层 apply_tenant_filter 一致）。

    - auth-on + 租户身份：principal.tenant_id；
    - auth-off：get_principal 直通态 principal.tenant_id=default_tenant_code，
      上下文完全缺失（后台任务/脚本）时也回落默认租户（直通口径）；
    - auth-on 但上下文缺失：抛 :class:`TenantContextError`（禁止匿名写入/召回）。
    """
    settings = get_settings()
    principal = current_principal()
    if principal is None:
        if settings.auth_enabled:
            raise TenantContextError(
                "资料向量操作缺少租户上下文（AUTH_ENABLED=true 禁止匿名/全量召回）"
            )
        return settings.default_tenant_code
    if principal.tenant_id:
        return principal.tenant_id
    if settings.auth_enabled:
        raise TenantContextError(f"租户身份缺少 tenant_id：user={principal.sub}")
    return settings.default_tenant_code


# ---------------------------------------------------------------- 写入/删除
@log_calls
async def embed_material_splits(material: Any) -> int:
    """把资料全部拆分片段嵌入向量集合（幂等 upsert；调用方负责开关门控）。

    - doc id = ``{material_id}:{chunk_index}``（chunk_index = 解析产片顺序，重复
      解析同 id 覆盖）；
    - **S1（阶段二审查修复）重解析 = 全量重建语义**：upsert 前先按
      material_id+tenant_id 清理该资料全部旧向量——重解析片段数变少时旧尾部
      doc id 若仅靠 upsert 覆盖会永久残留旧文本（召回 DB 已不存在的片段、
      邻居回捞错位），故删除先行（幂等，无旧向量时零删除）；
    - metadata：tenant_id / material_id / content_type / chunk_index / page_no /
      file_name（全标量，local/chroma 兼容）+ 解析侧白名单透传键
      （``INHERITED_METADATA_KEYS``：section_path / sheet_summary / ocr 等
      阶段二结构增强标记，缺失不加键）；
    - 维度裁定：与集合已知维度不一致时向量库内部 WARNING 并跳过（本服务不重复处理）。

    Returns:
        实际写入的片段数。
    """
    settings = get_settings()
    if not settings.material_vector_enabled:
        return 0
    # S1：先删后写（新解析 0 片段可嵌入时同样清理旧向量，保证重建语义完整）
    await delete_material_vectors(material.material_id)
    splits = list(getattr(material, "splits", None) or [])
    if not splits:
        return 0
    tenant_id = resolve_tenant_id()
    items: List[tuple[str, str, Dict[str, Any]]] = []
    for chunk_index, split in enumerate(splits):
        text = str(getattr(split, "content_text", None) or "").strip()
        if not text:
            continue
        metadata = getattr(split, "metadata_", None)
        inherited = {
            key: metadata[key]
            for key in INHERITED_METADATA_KEYS
            if isinstance(metadata, dict) and metadata.get(key) is not None
        }
        items.append((
            f"{material.material_id}:{chunk_index}",
            text,
            {
                "tenant_id": tenant_id,
                "material_id": material.material_id,
                "content_type": getattr(split, "content_type", None),
                "chunk_index": chunk_index,
                "page_no": getattr(split, "page_no", None),
                "file_name": getattr(material, "filename", None),
                "source": "material_fragment",
                **inherited,
            },
        ))
    if not items:
        return 0
    store = get_vector_store()
    await store.upsert_many(material_collection_name(), items)
    logger.info(
        "material_vector_embedded | material_id=%s | chunks=%d | store=%s",
        material.material_id, len(items), store.mode,
    )
    return len(items)


@log_calls
async def delete_material_vectors(material_id: str) -> int:
    """按 material_id 删除该资料全部向量（资料删除级联；调用方负责开关门控）。

    最终性顺序（G5 裁定）：本清理在调用方事务内、先于 DB commit 执行——DB 回滚时
    向量已删（向量与 DB 短暂错位），属接受的最终性顺序（删除为不可逆旁路操作，
    重解析可幂等重建向量）。

    Returns:
        删除条数（Milvus 删除接口不返回条数，恒 0；local 返回实际删除数）。
    """
    tenant_id = resolve_tenant_id()
    store = get_vector_store()
    if store.mode == "milvus":
        expr = (
            f'{milvus_json_expr("tenant_id", tenant_id)} and '
            f'{milvus_json_expr("material_id", material_id)}'
        )
        removed = await store.delete_by_filter(material_collection_name(), filter_expr=expr)
    else:
        removed = await store.delete_by_filter(
            material_collection_name(),
            metadata_filter={"tenant_id": tenant_id, "material_id": material_id},
        )
    logger.info(
        "material_vectors_deleted | material_id=%s | tenant=%s | store=%s | removed=%s",
        material_id, tenant_id, store.mode, removed,
    )
    return int(removed or 0)


# ---------------------------------------------------------------- 检索
@log_calls
async def search_material_fragments(
    session: AsyncSession,
    query: str,
    *,
    tenant_id: str,
    top_k: int = 5,
    score_min: float = DEFAULT_SCORE_MIN,
    neighbor_context: bool = True,
) -> List[Dict[str, Any]]:
    """租户内资料片段向量检索（含命中邻居上下文回捞）。

    Args:
        session: 数据库会话（邻居回捞单次查询用）。
        query: 查询文本（调用方已截断）。
        tenant_id: **必传**租户 ID（空值抛 :class:`TenantContextError`，禁止匿名召回）。
        top_k: 召回条数上限。
        score_min: 分数下限（低于丢弃）。
        neighbor_context: 是否回捞命中片段前后各 1 段相邻文本（标注【相邻上下文】）。

    Returns:
        与标准知识 hit 结构兼容的命中清单（score/text/source=material_fragment +
        material_id/file_name/chunk_index；ThinkingPanel 无需改动）。
    """
    if not tenant_id:
        raise TenantContextError("资料片段检索必须携带租户 ID（禁止匿名/跨租户召回）")
    store = get_vector_store()
    if store.mode == "milvus":
        hits = await store.search(
            material_collection_name(), query, top_k=top_k,
            filter_expr=milvus_json_expr("tenant_id", tenant_id),
        )
    else:
        hits = await store.search(
            material_collection_name(), query, top_k=top_k,
            metadata_filter={"tenant_id": tenant_id},
        )
    results: List[Dict[str, Any]] = []
    neighbor_cache: Dict[str, Dict[int, str]] = {}
    for hit in hits:
        if hit.score < score_min:
            continue
        meta = hit.metadata if isinstance(hit.metadata, dict) else {}
        material_id = str(meta.get("material_id") or "")
        chunk_index = meta.get("chunk_index")
        text = hit.text
        if neighbor_context and material_id and isinstance(chunk_index, int):
            neighbors = neighbor_cache.get(material_id)
            if neighbors is None:
                neighbors = await _load_neighbor_texts(
                    session, material_id, int(chunk_index), tenant_id=tenant_id,
                )
                neighbor_cache[material_id] = neighbors
            text = _compose_with_neighbors(text, int(chunk_index), neighbors)
        results.append({
            "standard_no": None,
            "score": hit.score,
            "text": text,
            "source": "material_fragment",
            "material_id": material_id,
            "file_name": meta.get("file_name"),
            "content_type": meta.get("content_type"),
            "chunk_index": chunk_index,
        })
    logger.debug(
        "material_vector_searched | tenant=%s | query_len=%d | recalled=%d | kept=%d | store=%s",
        tenant_id, len(query or ""), len(hits), len(results), store.mode,
    )
    return results


async def _load_neighbor_texts(
    session: AsyncSession, material_id: str, chunk_index: int, *, tenant_id: str
) -> Dict[int, str]:
    """回捞同资料相邻片段文本（单次 DB 查询：split_results 按 id 插入序）。

    隔离（S1，代码审查修复）：auth-on 时强制 ``tenant_id`` 等值过滤（跨租户同
    material_id 零回捞，idx_split_results_tenant 索引可命中）；auth-off 整体直通
    不过滤（对齐 ``apply_tenant_filter`` 口径——直通态租户行 tenant_id 为 NULL，
    等值过滤会误杀全部存量行）。

    split_results.id 为自增代理主键，插入顺序即解析产片顺序，与嵌入时的
    chunk_index 一致；索引位 ``i`` 对应 ``chunk_index=i``。
    """
    from app.models import SplitResult

    stmt = select(SplitResult.content_text).where(SplitResult.material_id == material_id)
    if get_settings().auth_enabled:
        stmt = stmt.where(SplitResult.tenant_id == tenant_id)
    rows = (
        await session.execute(stmt.order_by(SplitResult.id.asc()))
    ).scalars().all()
    texts = [str(row or "") for row in rows]
    neighbors: Dict[int, str] = {}
    for offset in (-1, 1):
        index = chunk_index + offset
        if 0 <= index < len(texts):
            neighbors[index] = texts[index][:NEIGHBOR_TEXT_LIMIT]
    return neighbors


def _compose_with_neighbors(text: str, chunk_index: int, neighbors: Dict[int, str]) -> str:
    """把相邻上下文标注【相邻上下文】拼接在命中文本后（缺侧自然跳过）。"""
    parts = [text]
    for offset in (-1, 1):
        neighbor = neighbors.get(chunk_index + offset)
        if neighbor:
            parts.append(f"【相邻上下文】{neighbor}")
    return "\n".join(parts)


def search_hit_summary(hit: SearchHit) -> Dict[str, Any]:
    """向量库原生 hit 的轻量摘要（思考链留痕用）。"""
    return {"doc_id": hit.doc_id, "score": hit.score, "text": str(hit.text)[:120]}
