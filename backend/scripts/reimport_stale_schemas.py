"""存量旧版模板 Schema 重导（占位符驱动 v1.1 修复）。

背景：
    部分模板（F 系原始记录表、N 系审核表、I 系归档表、C.14/C.22/C.25/C.28/C.29/C.30/C.32
    等 32 个）的 schema 仍是旧启发式导入器（schema_version 1.0）的产物——表单式行
    （``用人单位: | [[1]] | 地址: | [[2]] | …``）的占位符被误当成表格列头，导致：
    * 填报预览中占位符 ``[[1]]`` 作为列头显示、字段重复呈现；
    * 无 ``render_mode=xlsx_placeholder``/``source_xlsx``，下载无法走国标原表格式。

处理：
    按 ``{template_id}_{模板名}.xlsx``（331-excel-models/ 或 uploads/，MinIO 自动回源）
    定位原表 → ``build_schema_from_xlsx`` 重导（v1.1，占位符 → 标量字段/表格列）→
    ``template_version_service.create_version``（保存即建版，历史版本可回滚）→
    全量模板重嵌入 Milvus 知识库（``oh_tpl_forms``）。

用法：
    python scripts/reimport_stale_schemas.py --dry-run   # 只盘点不落库
    python scripts/reimport_stale_schemas.py             # 执行修复
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings
from app.core.xlsx_schema_importer import build_schema_from_xlsx
from app.utils.logging import get_logger

logger = get_logger(__name__)

#: 新版 Schema 版本号（xlsx_schema_importer 当前输出）
TARGET_SCHEMA_VERSION = "1.1"

STALE_SQL = (
    "select template_id, name, tenant_id from templates "
    "where coalesce(schema_json->>'schema_version', '1.0') != :target "
    "order by name"
)


def _locate_source_xlsx(template_id: str, name: str) -> str | None:
    """定位模板原表：约定命名直查 → 目录内模糊匹配（忽略 UUID 前缀），MinIO 自动回源。"""
    from app.core import object_storage

    settings = get_settings()
    candidates = [
        os.path.join(settings.data_dir, "331-excel-models", f"{template_id}_{name}.xlsx"),
        os.path.join(settings.data_dir, "uploads", f"{template_id}_{name}.xlsx"),
    ]
    for candidate in candidates:
        path = object_storage.ensure_local(candidate)
        if os.path.isfile(path):
            return path
    # 模糊兜底：目录内「{uuid}_{name}.xlsx」命名（历史导入 UUID 前缀不一致的场景）
    for sub in ("331-excel-models", "uploads"):
        folder = Path(settings.data_dir) / sub
        if not folder.is_dir():
            continue
        for item in folder.glob(f"*_{name}.xlsx"):
            return str(item)
    return None


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="只盘点不落库")
    args = parser.parse_args()

    from sqlalchemy import select, text

    from app.core.tenant import tenant_system_scope
    from app.db import get_session_factory, init_database
    from app.models import Template
    from app.services import template_version_service as version_service

    await init_database()
    factory = get_session_factory()
    # G-13：脚本无用户租户上下文，版本查询/写入走系统作用域（对齐 seeds auth-on 先例）
    system_scope = tenant_system_scope()
    system_scope.__enter__()

    async with factory() as session:
        stale_rows = (
            await session.execute(text(STALE_SQL), {"target": TARGET_SCHEMA_VERSION})
        ).fetchall()
    print(f"存量旧版 Schema 模板：{len(stale_rows)} 个")

    repaired: list[dict[str, str]] = []
    missing: list[dict[str, str]] = []
    failed: list[dict[str, str]] = []
    keep_old: list[dict[str, str]] = []
    for row in stale_rows:
        template_id, name = row[0], row[1]
        source = _locate_source_xlsx(template_id, str(name))
        if source is None:
            missing.append({"template_id": template_id, "name": str(name)})
            print(f"  [缺原表] {name}")
            continue
        try:
            schema, warnings = build_schema_from_xlsx(source, str(name))
        except Exception as exc:  # noqa: BLE001 —— 单模板解析失败不阻断整批
            failed.append({"template_id": template_id, "name": str(name), "reason": str(exc)[:200]})
            print(f"  [解析失败] {name}: {exc}")
            continue
        if not warnings:
            warnings = []
        if schema.get("render_mode") != "xlsx_placeholder":
            # 原表无占位符（重导成 0 字段空 schema，模板将不可填报）——保留旧 Schema 并留痕
            keep_old.append({"template_id": template_id, "name": str(name)})
            print(f"  [保留旧版] {name}: 原表未识别到占位符（render_mode={schema.get('render_mode')}），重导将产生空 Schema")
            continue
        if args.dry_run:
            field_count = sum(
                len(item.get("fields", [])) + len((item.get("table") or {}).get("columns", []))
                for item in schema.get("sections", [])
            )
            print(f"  [dry-run] {name}: v{TARGET_SCHEMA_VERSION} render_mode={schema.get('render_mode')} "
                  f"字段/列={field_count} warnings={len(warnings)}")
            repaired.append({"template_id": template_id, "name": str(name)})
            continue
        try:
            async with factory() as session:
                # templates.id 为 identity 整数代理主键，业务键是 template_id UUID 列
                template = (
                    await session.execute(
                        select(Template).where(Template.template_id == template_id)
                    )
                ).scalar_one_or_none()
                if template is None:
                    missing.append({"template_id": template_id, "name": str(name)})
                    continue
                await version_service.create_version(
                    session,
                    template,
                    change_type="edit",
                    schema_json=schema,
                    changelog="旧版 Schema 重导（占位符驱动 v1.1：修复占位符误作表格列头）",
                )
                await version_service.sync_active_version(session, template)
                await session.commit()
            repaired.append({"template_id": template_id, "name": str(name)})
            print(f"  [已修复] {name}（warnings={len(warnings)}）")
            for warning in warnings[:3]:
                print(f"      - {warning}")
        except Exception as exc:  # noqa: BLE001
            failed.append({"template_id": template_id, "name": str(name), "reason": str(exc)[:200]})
            print(f"  [落库失败] {name}: {exc}")

    print(f"\n修复 {len(repaired)} / 缺原表 {len(missing)} / 保留旧版 {len(keep_old)} / 失败 {len(failed)}")

    # 修复后重嵌入模板知识库（标题+字段标签文本已变化，Milvus upsert 幂等）
    if repaired and not args.dry_run:
        try:
            from scripts.import_template_dir import embed_templates_to_knowledge_base

            summary = await embed_templates_to_knowledge_base()
            print(f"模板知识库重嵌入：{summary}")
        except Exception as exc:  # noqa: BLE001 —— 嵌入失败不阻断（可单独重跑）
            print(f"模板知识库重嵌入失败（可重跑 scripts/import_template_dir.py --skip-import）：{exc}")

    if missing:
        print("\n缺原表清单（需人工补原表后重跑）：")
        for item in missing:
            print(f"  - {item['name']} ({item['template_id'][:8]})")
    system_scope.__exit__(None, None, None)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
