# -*- coding: utf-8 -*-
"""外部模板表单目录批量导入（RT-02 + 知识库 + Neo4j + MinIO）。

把指定目录下的 .xlsx / .docx 模板表单按正式配置导入：
1. **模板库（D6 /api/templates/import）**：走运行中后端的完整导入链路——解析 Schema、
   建版本快照、原表落 331-excel-models 并上传 MinIO；**已存在同名模板跳过**；
2. **知识库（Milvus ``oh_tpl_forms`` 集合）**：全部模板（含既有）以「标题 + 字段/表格
   列标签」文本嵌入，供知识检索按表名/字段命中模板；
3. **Neo4j**：模板节点（``OhsTemplate``）MERGE；名称中识别出 GBZ 331 表号（如 C.11）
   时建立 ``(:OhsTemplate)-[:IMPLEMENTS]->(:Form {form_no})`` 关联（Form 节点由
   表单关联图谱同步负责存在性）。

用法（backend 目录下，后端需已启动）::

    .venv/Scripts/python scripts/import_template_dir.py --dir "D:/work/项目/331填表/331表单/结构化"
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx  # noqa: E402

from app.utils.logging import get_logger  # noqa: E402

logger = get_logger(__name__)

BACKEND_BASE = os.environ.get("SYNC_BACKEND_BASE", "http://127.0.0.1:8000")
#: 模板知识库集合（Milvus/本地降级均用此名；集合名合法无需净化）
TEMPLATE_COLLECTION = "oh_tpl_forms"
#: GBZ 331 表号识别（C/D/N 系 + H；优先长编号避免 C.1 吞掉 C.11）
_FORM_NO_PATTERN = re.compile(r"\b([CDHN]\.\d{1,2}|H)\b")


def _collect_template_files(root: str) -> list[tuple[str, str]]:
    """递归收集模板文件 → [(路径, standard_type)]；跳过 Office 临时文件与压缩包。

    子目录名含「专项」时按 national_special 导入，其余顶层按 gbz331。
    """
    files: list[tuple[str, str]] = []
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            if name.startswith("~$"):
                continue  # Office 打开时的临时文件
            lower = name.lower()
            if not lower.endswith((".xlsx", ".docx")):
                continue
            standard_type = "national_special" if "专项" in dirpath else "gbz331"
            files.append((os.path.join(dirpath, name), standard_type))
    return sorted(files)


def _schema_embedding_text(schema: dict[str, Any]) -> str:
    """模板 → 知识库文本：标题 + 名称 + 字段 label / 表格列头（截断保护）。"""
    parts: list[str] = [
        str(schema.get("title") or ""),
        str(schema.get("name") or ""),
    ]
    footnotes = schema.get("footnotes") or []
    if isinstance(footnotes, list):
        parts.extend(str(item) for item in footnotes[:20])
    for section in schema.get("sections") or []:
        if not isinstance(section, dict):
            continue
        parts.append(str(section.get("title") or ""))
        for field in section.get("fields") or []:
            if isinstance(field, dict):
                parts.append(str(field.get("label") or ""))
        for table in section.get("tables") or []:
            if not isinstance(table, dict):
                continue
            columns = table.get("columns") or []
            if isinstance(columns, list):
                parts.extend(
                    str(col.get("label") or "") for col in columns if isinstance(col, dict)
                )
    text = " ".join(part for part in parts if part)
    return text[:6000]


def _detect_form_no(name: str) -> str | None:
    """从模板名称识别 GBZ 331 表号（优先长编号，避免 C.1 吞掉 C.11）。"""
    matches = _FORM_NO_PATTERN.findall(name or "")
    if not matches:
        return None
    return max(matches, key=len)


async def import_templates(root: str) -> dict[str, Any]:
    """批量导入目录下模板（已存在同名跳过），返回导入清单。"""
    from sqlalchemy import select

    from app.db import get_session_factory, init_database
    from app.models import Template

    files = _collect_template_files(root)
    if not files:
        return {"skipped": f"目录下没有 .xlsx/.docx 模板文件：{root}"}

    await init_database()
    factory = get_session_factory()
    async with factory() as session:
        existing_names = {
            row for row in (await session.execute(select(Template.name))).scalars().all()
        }

    imported: list[dict[str, Any]] = []
    skipped: list[str] = []
    failed: list[dict[str, str]] = []
    async with httpx.AsyncClient(timeout=120) as client:
        for path, standard_type in files:
            stem = os.path.splitext(os.path.basename(path))[0]
            if stem in existing_names:
                skipped.append(stem)
                continue
            with open(path, "rb") as handle:
                response = await client.post(
                    f"{BACKEND_BASE}/api/templates/import",
                    files={"file": (os.path.basename(path), handle)},
                    data={"standard_type": standard_type},
                )
            if response.status_code == 200:
                data = (response.json().get("data") or {})
                imported.append({"name": stem, "standard_type": standard_type,
                                 "template_id": data.get("template_id")})
                logger.info("template_imported | name=%s | type=%s", stem, standard_type)
            else:
                failed.append({"name": stem, "status": str(response.status_code),
                               "message": response.text[:200]})
                logger.warning("template_import_failed | name=%s | status=%s | body=%s",
                               stem, response.status_code, response.text[:200])
    return {"scanned": len(files), "imported": imported, "skipped": skipped, "failed": failed}


async def embed_templates_to_knowledge_base() -> dict[str, Any]:
    """全部模板（含既有）嵌入 Milvus 知识库 ``oh_tpl_forms``（upsert 幂等）。"""
    from sqlalchemy import select

    from app.core.vector_store import MilvusVectorStore, get_vector_store
    from app.db import get_session_factory
    from app.models import Template

    store = get_vector_store()
    if isinstance(store, MilvusVectorStore) and not store.is_available():
        return {"skipped": "Milvus 不可用"}
    factory = get_session_factory()
    async with factory() as session:
        rows = (await session.execute(select(Template))).scalars().all()
        items = []
        for row in rows:
            schema = row.schema_json if isinstance(row.schema_json, dict) else {}
            form_no = _detect_form_no(str(schema.get("title") or row.name or ""))
            items.append((
                row.template_id,
                _schema_embedding_text(schema) or str(row.name or row.template_id),
                {"kind": "template", "template_id": row.template_id, "name": row.name,
                 "category": row.category, "form_no": form_no or ""},
            ))
        await store.upsert_many(TEMPLATE_COLLECTION, items)
    return {"embedded": len(items), "collection": TEMPLATE_COLLECTION}


async def sync_templates_to_neo4j() -> dict[str, Any]:
    """模板节点 MERGE 进 Neo4j；识别出表号的模板与 Form 节点建立 IMPLEMENTS 关联。"""
    from sqlalchemy import select

    from app.db import get_session_factory
    from app.models import Template
    from app.services.form_graph_service import _driver

    driver = _driver()
    if driver is None:
        return {"skipped": "Neo4j 不可达（图谱在内存降级模式）"}
    factory = get_session_factory()
    async with factory() as session:
        rows = (await session.execute(select(Template))).scalars().all()
    nodes = 0
    edges = 0
    try:
        with driver.session() as neo:
            for row in rows:
                schema = row.schema_json if isinstance(row.schema_json, dict) else {}
                title = str(schema.get("title") or row.name or "")
                form_no = _detect_form_no(title) or _detect_form_no(str(row.name or ""))
                neo.run(
                    "MERGE (t:OhsTemplate {template_id: $template_id}) "
                    "SET t.name = $name, t.title = $title, t.category = $category, "
                    "    t.form_no = $form_no",
                    template_id=row.template_id, name=row.name, title=title,
                    category=row.category, form_no=form_no or "",
                )
                nodes += 1
                if form_no:
                    neo.run(
                        "MATCH (t:OhsTemplate {template_id: $template_id}) "
                        "MERGE (f:Form {form_no: $form_no}) "
                        "MERGE (t)-[:IMPLEMENTS]->(f)",
                        template_id=row.template_id, form_no=form_no,
                    )
                    edges += 1
    except Exception as exc:  # noqa: BLE001 - Neo4j 服务端故障（如库需重启）不阻断导入
        logger.warning("template_neo4j_sync_degraded | error=%s", exc)
        return {"nodes": nodes, "implements_edges": edges, "error": str(exc)[:300]}
    finally:
        driver.close()
    return {"nodes": nodes, "implements_edges": edges}


async def main() -> int:
    parser = argparse.ArgumentParser(description="外部模板表单目录批量导入")
    parser.add_argument("--dir", required=True, help="模板表单目录（递归收集 .xlsx/.docx）")
    parser.add_argument("--skip-import", action="store_true",
                        help="跳过模板导入（只做知识库嵌入与图谱同步）")
    args = parser.parse_args()

    summary: dict[str, Any] = {}
    if not args.skip_import:
        summary["import"] = await import_templates(args.dir)
    summary["knowledge_base"] = await embed_templates_to_knowledge_base()
    summary["neo4j"] = await sync_templates_to_neo4j()
    import json as _json

    print(_json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
