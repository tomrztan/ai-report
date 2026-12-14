# -*- coding: utf-8 -*-
"""本地存量数据 → 远端正式存储一次性同步（Milvus / Neo4j / MinIO / Label Studio）。

按 .env 正式配置执行（幂等，可重复运行）：
1. **Milvus**：本地向量知识库（``data/vector_store.json``，DR-01 标准切块）全量
   upsert 进 Milvus 对应集合；语义坐标系 confirmed 条目经 ``embed_semantic_system``
   重建 ``sem_coord_terms/fields/forms`` 三集合；
2. **Neo4j**：表单关联图谱同步（GBZ 331 内置常量 + confirmed 自定义关系，MERGE 幂等）；
3. **MinIO**：``data/`` 下资料/模板原文件与渲染产物全量上传对象存储
   （MINIO_KEEP_LOCAL_CACHE=false 时上传成功即清本地副本；vector_store.json 本地降级
   数据保留不迁移）；
4. **Label Studio**：尚无标注任务的资料批量创建 NER 标注任务（已有任务的资料跳过）。

用法（backend 目录下）::

    .venv/Scripts/python scripts/sync_remote_services.py            # 全部
    .venv/Scripts/python scripts/sync_remote_services.py --minio    # 仅对象存储
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.utils.logging import get_logger  # noqa: E402

logger = get_logger(__name__)

#: MinIO 迁移覆盖的 DATA_DIR 子目录（其余：vector_store.json 本地降级数据、chroma 本地库等保留）
_MIGRATE_SUBDIRS = ("uploads", "331-excel-models", "reports", "charts", "datasets")


async def sync_milvus(session: Any) -> dict[str, Any]:
    """标准知识库（本地 JSON → Milvus）+ 语义坐标系嵌入重建。"""
    from app.config import get_settings
    from app.core.vector_store import MilvusVectorStore

    settings = get_settings()
    store = MilvusVectorStore()
    if not store.is_available():
        return {"skipped": "Milvus 不可用（检查 VECTOR_DB_URL / pymilvus）"}

    kb_path = os.path.join(settings.data_dir, "vector_store.json")
    chunk_count = 0
    collections: dict[str, int] = {}
    if os.path.exists(kb_path):
        with open(kb_path, "r", encoding="utf-8") as handle:
            local_kb = json.load(handle)
        for collection, docs in local_kb.items():
            if collection.startswith("sem_coord_"):
                continue  # 语义坐标走 embed_semantic_system 重建（含 embedded_at 回写）
            items = [
                (doc_id, item.get("text", ""), item.get("metadata", {}))
                for doc_id, item in docs.items()
            ]
            await store.upsert_many(collection, items)
            chunk_count += len(items)
            collections[collection] = len(items)
        logger.info("sync_milvus_kb_done | collections=%s | chunks=%d", collections, chunk_count)
    else:
        logger.warning("sync_milvus_kb_missing | path=%s", kb_path)

    from app.services.semantic_coordinate_service import embed_semantic_system

    embed_result = await embed_semantic_system(session)
    return {"kb_collections": collections, "kb_chunks": chunk_count, "semantic_embed": embed_result}


async def sync_neo4j(session: Any) -> dict[str, Any]:
    """表单关联图谱（内置常量 + confirmed 自定义关系）MERGE 同步。"""
    from app.services.semantic_coordinate_service import sync_relations

    return await sync_relations(session)


async def sync_label_studio(session: Any) -> dict[str, Any]:
    """尚无标注任务的资料批量创建 NER 任务（Label Studio 不可用时报告跳过）。"""
    from sqlalchemy import select

    from app.config import get_settings
    from app.models import AnnotationTask, RawMaterial
    from app.services.annotation_service import LabelStudioClient, create_annotation_tasks

    settings = get_settings()
    if not settings.label_studio_ready:
        return {"skipped": "Label Studio 未配置（LABEL_STUDIO_URL / LABEL_STUDIO_TOKEN）"}
    client = LabelStudioClient()

    # 可用性探测：构造认证头（复用 refresh token 换发链路）
    try:
        probe = await client._headers()
        if "Authorization" not in probe:
            return {"skipped": "Label Studio 令牌不可用"}
    except Exception as exc:  # noqa: BLE001
        return {"skipped": f"Label Studio 不可达：{exc}"}

    existing = set(
        (await session.execute(select(AnnotationTask.material_id))).scalars().all()
    )
    stmt = select(RawMaterial.material_id, RawMaterial.filename).order_by(
        RawMaterial.created_at.asc()
    )
    if existing:
        stmt = stmt.where(RawMaterial.material_id.not_in(existing))
    materials = (await session.execute(stmt)).all()
    if not materials:
        return {"created": 0, "message": "全部资料已有标注任务，无需同步"}

    result = await create_annotation_tasks(
        session,
        annotation_type="ner",
        material_ids=[row.material_id for row in materials],
        assigned_to="system",
    )
    return {
        "created": len(result.get("items", [])),
        "integration": result.get("integration"),
        "warnings": result.get("warnings", []),
    }


async def sync_minio() -> dict[str, Any]:
    """DATA_DIR 存量文件全量上传对象存储（成功后按 MINIO_KEEP_LOCAL_CACHE 处置本地）。"""
    from app.config import get_settings
    from app.core import object_storage

    settings = get_settings()
    if not object_storage.minio_enabled():
        return {"skipped": "MinIO 未启用（STORAGE_BACKEND / MINIO_* 未配置完整）"}
    uploaded = 0
    failed: list[str] = []
    files: list[str] = []
    for sub in _MIGRATE_SUBDIRS:
        base = os.path.join(settings.data_dir, sub)
        if not os.path.isdir(base):
            continue
        for root, _dirs, names in os.walk(base):
            for name in names:
                files.append(os.path.join(root, name))
    for path in files:
        try:
            object_storage.replicate(path)
            uploaded += 1
        except Exception as exc:  # noqa: BLE001 - 单文件失败不阻断整批
            failed.append(f"{path}: {exc}")
            logger.warning("sync_minio_file_failed | path=%s | error=%s", path, exc)
    return {"uploaded": uploaded, "failed": failed, "scanned": len(files)}


async def main() -> int:
    parser = argparse.ArgumentParser(description="本地存量 → 远端正式存储同步")
    parser.add_argument("--milvus", action="store_true", help="仅同步 Milvus（知识库+语义坐标）")
    parser.add_argument("--neo4j", action="store_true", help="仅同步 Neo4j 图谱")
    parser.add_argument("--minio", action="store_true", help="仅同步 MinIO 文件")
    parser.add_argument("--label-studio", action="store_true", help="仅同步 Label Studio 标注任务")
    args = parser.parse_args()
    run_all = not (args.milvus or args.neo4j or args.minio or args.label_studio)

    from app.db import dispose_engine, get_session_factory, init_database

    await init_database()
    factory = get_session_factory()
    summary: dict[str, Any] = {}

    # 各阶段独立会话 + 即时提交：远端同步耗时较长，公网 PG 闲置连接可能被中间设备
    # 掐断（ConnectionDoesNotExistError 实测）；单阶段失败不阻断其余阶段。
    stages = []
    if run_all or args.milvus:
        stages.append(("milvus", sync_milvus))
    if run_all or args.neo4j:
        stages.append(("neo4j", sync_neo4j))
    if run_all or args.label_studio:
        stages.append(("label_studio", sync_label_studio))
    for name, stage in stages:
        try:
            async with factory() as session:
                summary[name] = await stage(session)
                await session.commit()
        except Exception as exc:  # noqa: BLE001 - 阶段失败留痕后继续
            logger.exception("sync_stage_failed | stage=%s", name)
            summary[name] = {"error": f"{type(exc).__name__}: {exc}"}
        await dispose_engine()  # 丢弃本阶段连接（防止死连接跨阶段复用）

    if run_all or args.minio:
        summary["minio"] = await sync_minio()

    print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
