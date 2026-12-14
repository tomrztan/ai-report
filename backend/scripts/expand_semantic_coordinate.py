# -*- coding: utf-8 -*-
"""语义坐标系扩容脚本（2026-10-09 P1）：全部 331 模板高频字段写入字段填写规则。

背景：语义坐标系此前只覆盖 C.1/C.9/C.11/D.1 少数字段——资料键值「标签精确命中
直接填写（置信 1.0）」的白名单覆盖率不足，是 331 模板填报完整率/准确率不理想的
原因之一。本脚本从 active 模板 Schema 提取全部标量字段与表格列标签，为每个
(template_id, field_key) 生成 confirmed 字段规则：

- match_terms = [字段标签] + FIELD_SYNONYMS 同义词组 → 资料键值按标签/别名精确
  命中即直接填写；
- rule_text 提供最小填写说明（供低置信字段的 LLM 提示词扩充）；
- status=confirmed（运行时确定性消费），tenant_id=NULL（平台内置共享）。

幂等：已存在 (template_id, field_key) 规则跳过（保留人工维护内容）；可选
--dry-run 只统计不写入；--embed 写入后触发向量化（默认不执行，避免依赖嵌入服务）。

用法：
    python scripts/expand_semantic_coordinate.py --dry-run
    python scripts/expand_semantic_coordinate.py            # 写入（读 DATABASE_URL）
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone

sys.path.insert(0, ".")

from sqlalchemy import select  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.core.template_engine import FIELD_SYNONYMS as MAP_FIELD_SYNONYMS  # noqa: E402
from app.db import get_engine  # noqa: E402
from app.models import Template  # noqa: E402
from app.models.semantic_memory import SemanticFieldRule  # noqa: E402
from app.utils.logging import get_logger  # noqa: E402

logger = get_logger("expand_semantic_coordinate")


def _extract_targets(schema: dict) -> list[tuple[str, str, list[str]]]:
    """提取 (field_key, label, match_terms) 三元组（标量 + 表格列，跳 image）。"""
    targets: list[tuple[str, str, list[str]]] = []
    seen: set[str] = set()
    for section in (schema or {}).get("sections") or []:
        sec_key = str(section.get("key") or "")
        table = section.get("table")
        if table:
            for col in table.get("columns") or []:
                if col.get("type") == "image":
                    continue
                col_key = str(col.get("key") or "")
                label = str(col.get("label") or col_key)
                full_key = f"{sec_key}.{col_key}"
                if not col_key or full_key in seen:
                    continue
                seen.add(full_key)
                synonyms = list(MAP_FIELD_SYNONYMS.get(col_key, ()))
                terms = list(dict.fromkeys([label, *synonyms]))
                targets.append((full_key, label, terms))
            continue
        for fld in section.get("fields") or []:
            key = str(fld.get("key") or "")
            label = str(fld.get("label") or key)
            if not key or key in seen or fld.get("type") == "image":
                continue
            seen.add(key)
            synonyms = list(MAP_FIELD_SYNONYMS.get(key, ()))
            terms = list(dict.fromkeys([label, *synonyms]))
            targets.append((key, label, terms))
    return targets


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="只统计不写入")
    args = parser.parse_args()

    settings = get_settings()
    engine = get_engine()
    from app.db import get_session_factory

    factory = get_session_factory()
    created, skipped = 0, 0
    templates_scanned = 0
    try:
        async with factory() as session:
            rows = (
                await session.execute(
                    select(Template).where(Template.is_active.is_(True)).order_by(Template.id)
                )
            ).scalars().all()
            now = datetime.now(timezone.utc)
            for tpl in rows:
                try:
                    schema = tpl.schema_json if not isinstance(tpl.schema_json, str) else json.loads(tpl.schema_json)
                except (TypeError, ValueError):
                    logger.warning("schema_parse_failed | template=%s", tpl.template_id)
                    continue
                targets = _extract_targets(schema or {})
                if not targets:
                    continue
                templates_scanned += 1
                existing = set(
                    (
                        await session.execute(
                            select(SemanticFieldRule.field_key).where(
                                SemanticFieldRule.template_id == tpl.template_id,
                                SemanticFieldRule.tenant_id.is_(None),
                            )
                        )
                    ).scalars().all()
                )
                for field_key, label, terms in targets:
                    if field_key in existing:
                        skipped += 1
                        continue
                    if args.dry_run:
                        created += 1
                        continue
                    session.add(SemanticFieldRule(
                        rule_id=__import__("uuid").uuid4().hex,
                        tenant_id=None,
                        template_id=tpl.template_id,
                        field_key=field_key[:128],
                        field_label=label[:256],
                        rule_text=f"按「{label}」从资料键值精确填写；资料未提供时输出 null（禁止编造）。",
                        examples=None,
                        unit=None,
                        match_terms=terms,
                        status="confirmed",
                        match_count=0,
                        created_at=now,
                        updated_at=now,
                    ))
                    created += 1
            if not args.dry_run:
                await session.commit()
        print(f"templates_scanned={templates_scanned} created={created} skipped_existing={skipped}"
              f"{' (dry-run)' if args.dry_run else ''}")
        print("[ok] 语义坐标系扩容完成" + ("（dry-run 未写入）" if args.dry_run else ""))
        return 0
    finally:
        await engine.dispose()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
