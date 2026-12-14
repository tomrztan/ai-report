# -*- coding: utf-8 -*-
"""标注任务迁移：旧库（120.76.96.72）→ 服务器 Label Studio（+ 可选同步新库行）。

背景：服务器 Label Studio 重新部署，旧项目/任务全部丢失；数据库已切到新实例
（59.38.129.14:5435/ai_report，全新空库）。本脚本从旧库读取
``annotation_tasks`` + ``raw_materials``，在 LS 重建项目与任务并回填新 ID；
``--sync-db`` 同时把资料行与任务行写入新库（session_id/task_id 归属置 NULL，
标注链路不依赖会话归属），保证系统界面可见且 sync_with_label_studio 可拉取。

幂等：以 ``annotation_task_id`` 为键，LS 上已存在同名 meta 的任务则跳过重建；
新库行 upsert（ON CONFLICT DO NOTHING）。

用法（backend 目录下，需 .env 已配置可用的新 LS 令牌）::

    .venv/Scripts/python scripts/migrate_annotations_to_ls.py             # LS 重建 + 同步新库
    .venv/Scripts/python scripts/migrate_annotations_to_ls.py --dry-run   # 只打印计划
    .venv/Scripts/python scripts/migrate_annotations_to_ls.py --ls-only   # 只重建 LS，不写新库
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import asyncpg  # noqa: E402

from app.utils.logging import get_logger  # noqa: E402

logger = get_logger(__name__)

#: 旧库（标注数据源）
SOURCE_DSN = os.environ.get(
    "MIGRATE_SOURCE_DSN",
    "postgresql://postgres:change2026@120.76.96.72:5432/ai_report",
)
LS_PROJECT_TITLE = "职业卫生标注-ner"


async def fetch_source() -> list[dict]:
    """读旧库标注任务 + 关联资料（含解析全文）。"""
    conn = await asyncio.wait_for(asyncpg.connect(SOURCE_DSN, timeout=8), 15)
    try:
        rows = await conn.fetch(
            "SELECT t.annotation_task_id, t.material_id, t.task_type, t.status, "
            "       t.assigned_to, t.due_date, "
            "       m.filename, m.file_type, m.file_size, m.parsed_content "
            "FROM annotation_tasks t "
            "LEFT JOIN raw_materials m ON m.material_id = t.material_id "
            "ORDER BY t.created_at"
        )
        return [dict(r) for r in rows]
    finally:
        await conn.close()


async def rebuild_on_ls(rows: list[dict], dry_run: bool) -> dict:
    """在新 LS 上重建项目与任务（幂等：按 meta.annotation_task_id 查重）。"""
    from app.services.annotation_service import LabelStudioClient

    client = LabelStudioClient()
    if not client.available:
        return {"skipped": "Label Studio 未配置或令牌不可用（检查 LABEL_STUDIO_URL/TOKEN）"}
    headers = await client._headers()
    if "Authorization" not in headers:
        return {"skipped": "LS 令牌不可用（refresh 失败）"}

    if dry_run:
        return {"planned_project": LS_PROJECT_TITLE, "planned_tasks": len(rows)}

    import httpx

    project_id = await client.ensure_project(LS_PROJECT_TITLE, "ner")
    if not project_id:
        return {"error": "LS 项目创建失败"}
    # 拉取项目下已有任务的 meta，用于幂等查重
    existing_meta: set[str] = set()
    async with httpx.AsyncClient(timeout=20) as http:
        # 用 /api/tasks?project= 列表端点（/api/projects/{id}/tasks 在当前部署
        # 对空项目/无特定参数时报 404）
        resp = await http.get(
            client.base_url.rstrip("/") + f"/api/tasks?project={project_id}",
            headers=headers,
        )
        if resp.status_code == 200:
            payload = resp.json()
            task_rows = payload.get("results") if isinstance(payload, dict) else payload
            for task_row in task_rows or []:
                meta = (task_row.get("data") or {}).get("annotation_task_id")
                if meta:
                    existing_meta.add(str(meta))
        else:
            return {"error": f"LS 任务列表拉取失败：{resp.status_code}"}

    created, skipped, failed = [], [], []
    for row in rows:
        task_key = str(row["annotation_task_id"])
        if task_key in existing_meta:
            skipped.append(task_key)
            continue
        ls_task_id = await client.create_task(
            project_id,
            text=row.get("parsed_content") or row.get("filename") or "",
            meta={"material_id": row["material_id"], "annotation_task_id": task_key,
                  "filename": row.get("filename") or ""},
        )
        if ls_task_id:
            created.append({"annotation_task_id": task_key, "material_id": row["material_id"],
                            "ls_task_id": ls_task_id})
            existing_meta.add(task_key)
        else:
            failed.append({"annotation_task_id": task_key, "material_id": row["material_id"]})

    # 全量任务按 meta 建 annotation_task_id → ls_task_id 映射：
    # /api/tasks 列表端点恒按 id 升序且不支持排序参数，逐条"取最新"回查不可靠，
    # 以 meta 键映射回填才是稳定口径。
    async with httpx.AsyncClient(timeout=20) as http:
        resp_all = await http.get(
            client.base_url.rstrip("/") + f"/api/tasks?project={project_id}",
            headers=headers,
        )
    payload_all = resp_all.json()
    task_rows = payload_all.get("tasks") if isinstance(payload_all, dict) else payload_all
    task_id_map = {
        str((t.get("data") or {}).get("annotation_task_id")): str(t["id"])
        for t in (task_rows or []) if (t.get("data") or {}).get("annotation_task_id")
    }
    for item in created:
        mapped = task_id_map.get(item["annotation_task_id"])
        if mapped:
            item["ls_task_id"] = mapped
    return {"project_id": project_id, "task_id_map": task_id_map,
            "created": created, "skipped": skipped, "failed": failed}


async def sync_rows_to_new_db(rows: list[dict], ls_result: dict, dry_run: bool) -> dict:
    """资料行 + 任务行写入新库（upsert），并回填重建后的 LS ID。"""
    if dry_run:
        return {"planned_materials": len({r["material_id"] for r in rows}),
                "planned_tasks": len(rows)}
    from app.config import get_settings

    settings = get_settings()
    dsn = settings.database_url.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncio.wait_for(asyncpg.connect(dsn, timeout=8), 15)
    try:
        ls_by_key = ls_result.get("task_id_map", {})
        mats = 0
        for material_id in {r["material_id"] for r in rows if r["material_id"]}:
            sample = next(r for r in rows if r["material_id"] == material_id)
            # 归属占位会话（raw_materials.session_id FK → conversations）：迁移行不依赖
            # 会话语义，建最小占位行满足外键
            sess_key = f"migrated_sess_{material_id[:8]}"
            await conn.execute(
                "INSERT INTO conversations (session_id, user_id, title, messages, context, "
                "thinking_enabled, status, created_at, updated_at, tenant_id) "
                "VALUES ($1, 'migrated', '标注迁移占位会话', $2::jsonb, $3::jsonb, "
                "false, 'active', now(), now(), NULL) "
                "ON CONFLICT (session_id) DO NOTHING",
                sess_key, "[]", "{}",
            )
            await conn.execute(
                "INSERT INTO raw_materials (material_id, task_id, session_id, filename, "
                "file_type, file_size, file_path, processing_status, parsed_content, "
                "uploaded_by, tenant_id) "
                "VALUES ($1, NULL, $2, $3, $4, $5, $6, $7, $8, 'migrated', NULL) "
                "ON CONFLICT (material_id) DO NOTHING",
                material_id, sess_key,
                sample.get("filename") or "migrated",
                sample.get("file_type") or "other",
                sample.get("file_size") or 0,
                f"migrated/{material_id}",
                "parsed" if sample.get("parsed_content") else "uploaded",
                sample.get("parsed_content"),
            )
            mats += 1
        tasks = 0
        for row in rows:
            key = str(row["annotation_task_id"])
            project_id = ls_result.get("project_id") or row.get("label_studio_project_id")
            task_id = ls_by_key.get(key) or row.get("label_studio_task_id")
            status = "assigned" if task_id else (row.get("status") or "pending")
            await conn.execute(
                "INSERT INTO annotation_tasks (annotation_task_id, material_id, task_id, "
                "task_type, assigned_to, status, label_studio_project_id, "
                "label_studio_task_id, tenant_id) "
                "VALUES ($1, $2, NULL, $3, $4, $5, $6, $7, NULL) "
                "ON CONFLICT (annotation_task_id) DO UPDATE SET "
                "label_studio_project_id = EXCLUDED.label_studio_project_id, "
                "label_studio_task_id = EXCLUDED.label_studio_task_id, "
                "status = EXCLUDED.status",
                key, row["material_id"], row.get("task_type") or "ner",
                row.get("assigned_to") or "migrated", status,
                str(project_id) if project_id else None,
                str(task_id) if task_id else None,
            )
            tasks += 1
        return {"materials_upserted": mats, "tasks_upserted": tasks}
    finally:
        await conn.close()


async def main() -> int:
    parser = argparse.ArgumentParser(description="标注任务迁移到服务器 Label Studio")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划不执行")
    parser.add_argument("--ls-only", action="store_true", help="只重建 LS，不写新库")
    args = parser.parse_args()

    rows = await fetch_source()
    if not rows:
        print(json.dumps({"skipped": "旧库无标注任务"}, ensure_ascii=False))
        return 0
    summary: dict = {"source_tasks": len(rows)}
    ls_result = await rebuild_on_ls(rows, args.dry_run)
    summary["label_studio"] = ls_result
    if not args.ls_only and not (isinstance(ls_result, dict) and "error" in ls_result):
        summary["new_db"] = await sync_rows_to_new_db(rows, ls_result, args.dry_run)
    print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
