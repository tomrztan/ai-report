"""将旧开发库（120.76.96.72/ai_report）的系统模板同步到新库（59.38.129.14:5435/ai_report）。

范围：templates + template_versions 两表行级迁移（MinIO 原表与 Milvus 模板嵌入此前已迁移到位）。
幂等策略：
  * 两库种子模板的 template_id 各自独立生成（同名不同 ID），故按 **name** 判重跳过，
    避免同名重复；已存在同 template_id 的行也跳过（双保险）。
  * template_versions 按 version_id 跳过 + (template_id, version) 冲突 DO NOTHING。
用法：
  python scripts/sync_templates_to_new_pg.py --dry-run   # 只统计不写入
  python scripts/sync_templates_to_new_pg.py             # 执行同步
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys

import asyncpg

OLD_DSN = "postgres://postgres:change2026@120.76.96.72:5432/ai_report"
NEW_DSN = "postgres://postgres:change2026@59.38.129.14:5435/ai_report"


async def jsonb_columns(conn: asyncpg.Connection, table: str) -> set[str]:
    rows = await conn.fetch(
        "select column_name from information_schema.columns "
        "where table_name=$1 and data_type='jsonb'", table)
    return {r["column_name"] for r in rows}


async def insert_columns(conn: asyncpg.Connection, table: str) -> list[str]:
    """可插入列：排除 GENERATED ALWAYS identity 代理主键 id（新库自生成；FK 链走 template_id）。"""
    rows = await conn.fetch(
        "select column_name from information_schema.columns "
        "where table_name=$1 and is_identity='NO' order by ordinal_position", table)
    return [r["column_name"] for r in rows]


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="只统计不写入")
    args = parser.parse_args()

    old = await asyncpg.connect(OLD_DSN, timeout=20)
    new = await asyncpg.connect(NEW_DSN, timeout=20)
    try:
        existing_names = {
            r["name"] for r in await new.fetch("select name from templates")
        }
        existing_ids = {
            r["template_id"] for r in await new.fetch("select template_id from templates")
        }

        tpl_cols = await insert_columns(old, "templates")
        tpl_jsonb = await jsonb_columns(old, "templates")
        old_tpls = await old.fetch(
            f"select {', '.join(tpl_cols)} from templates order by created_at")

        skip, to_insert = 0, []
        for row in old_tpls:
            rec = dict(row)
            if rec["name"] in existing_names or rec["template_id"] in existing_ids:
                skip += 1
                continue
            to_insert.append(rec)

        print(f"old templates={len(old_tpls)} 按name/id跳过={skip} 待插入={len(to_insert)}")
        if args.dry_run:
            return 0

        tpl_ph = ", ".join(f"${i+1}" for i in range(len(tpl_cols)))
        ins_tpl = (
            f"insert into templates ({', '.join(tpl_cols)}) values ({tpl_ph}) "
            f"on conflict (template_id) do nothing")
        for rec in to_insert:
            # asyncpg 不对称：jsonb 读取返回 dict，写入要求 str
            vals = [json.dumps(rec[c], ensure_ascii=False)
                    if c in tpl_jsonb and not isinstance(rec[c], str) else rec[c]
                    for c in tpl_cols]
            await new.execute(ins_tpl, *vals)

        # ---- template_versions：两库 template_id 不同，按 name 映射新旧 ID ----
        name2new_id = {
            r["name"]: r["template_id"]
            for r in await new.fetch("select name, template_id from templates")
        }
        old_name_by_id = {
            r["template_id"]: r["name"] for r in await old.fetch(
                "select template_id, name from templates")}
        ver_cols = await insert_columns(old, "template_versions")
        ver_jsonb = await jsonb_columns(old, "template_versions")
        old_vers = await old.fetch(
            f"select {', '.join(ver_cols)} from template_versions "
            f"where template_id = any($1::text[])",
            list(old_name_by_id))
        ver_skip = 0
        ver_ph = ", ".join(f"${i+1}" for i in range(len(ver_cols)))
        ins_ver = (
            f"insert into template_versions ({', '.join(ver_cols)}) values ({ver_ph}) "
            f"on conflict (version_id) do nothing")
        for row in old_vers:
            rec = dict(row)
            # 按旧模板 name 重映射为新库 template_id
            rec["template_id"] = name2new_id[old_name_by_id[row["template_id"]]]
            dup = await new.fetchval(
                "select 1 from template_versions where template_id=$1 and version=$2",
                rec["template_id"], rec["version"])
            if dup:
                ver_skip += 1
                continue
            vals = [json.dumps(rec[c], ensure_ascii=False)
                    if c in ver_jsonb and not isinstance(rec[c], str) else rec[c]
                    for c in ver_cols]
            await new.execute(ins_ver, *vals)

        print(f"versions: old命中={len(old_vers)} 按(template_id,version)跳过={ver_skip} "
              f"插入={len(old_vers) - ver_skip}")

        # ---- 校验 ----
        n_t = await new.fetchval("select count(*) from templates")
        n_v = await new.fetchval("select count(*) from template_versions")
        n_active = await new.fetchval("select count(*) from templates where is_active")
        n_mismatch = await new.fetchval(
            "select count(*) from templates t left join template_versions v "
            "on v.template_id=t.template_id and v.is_active "
            "where t.is_active and v.version_id is null")
        print(f"校验: new templates={n_t} versions={n_v} active={n_active} "
              f"active模板缺active版本行={n_mismatch}")
        print("[ok] 同步完成")
        return 0
    finally:
        await old.close()
        await new.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
