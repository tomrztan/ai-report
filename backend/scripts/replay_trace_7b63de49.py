"""回放验证：用 PG 库中 trace 7b63de49 那份素材的真实 split_results，
验证消费侧修复（表格行内 label-value 候选展开 + 归一化匹配）对存量素材立即生效。
只读，不写库、不调 LLM。"""
import asyncio
import io
import sys

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.path.insert(0, ".")

from app.core.template_engine import TemplateEngine, key_values_to_structured  # noqa: E402

C1_SCHEMA = {
    "sections": [{
        "key": "c1_info", "title": "用人单位基本信息调查记录表", "order": 1,
        "fields": [
            {"key": "client_name", "label": "用人单位", "type": "string", "required": True},
            {"key": "credit_code", "label": "统一社会信用代码", "type": "string"},
            {"key": "registered_address", "label": "单位注册地址", "type": "string"},
            {"key": "c1_c4", "label": "技术服务地址（多个地址应逐一详细填写）", "type": "string"},
            {"key": "industry_type", "label": "所属行业", "type": "string"},
            {"key": "economy_type", "label": "经济类型", "type": "string"},
            {"key": "enterprise_scale", "label": "企业规模", "type": "string"},
            {"key": "legal_representative", "label": "法定代表人/负责人姓名", "type": "string"},
            {"key": "employee_count", "label": "在册职工人数", "type": "integer"},
            {"key": "dispatch_worker_count", "label": "劳务派遣人员数量", "type": "integer"},
            {"key": "contact_name", "label": "联系人姓名", "type": "string"},
            {"key": "contact_phone", "label": "联系人电话", "type": "string"},
            {"key": "contact_email", "label": "联系人邮箱", "type": "string"},
            {"key": "fax_no", "label": "传真", "type": "string"},
            {"key": "control_no", "label": "受控编号", "type": "string"},
        ],
    }],
}

MATERIAL = "99853837-0233-49dc-b717-336b34583c27"
DB = "postgresql+asyncpg://postgres:change2026@120.76.96.72:5432/ai_report"


async def main():
    eng = create_async_engine(DB)
    async with eng.connect() as conn:
        rows = (await conn.execute(sa.text(
            "select content_type, content_text, metadata from split_results "
            "where material_id = :m"), {"m": MATERIAL})).mappings().all()

    # 模拟 load_material_fragments 的消费逻辑（不依赖 ORM 会话）
    from app.services.material_service import table_key_value_candidates, _key_values_from_split

    key_values, candidates = [], []
    for row in rows:
        meta = row["metadata"] if isinstance(row["metadata"], dict) else {}
        if row["content_type"] == "key_value":
            key_values.extend(_key_values_from_split(row["content_text"], meta))
        elif row["content_type"] == "table":
            raw_rows = meta.get("raw") if isinstance(meta.get("raw"), list) else []
            candidates.extend(table_key_value_candidates(
                [r for r in raw_rows if isinstance(r, list)],
                headers=meta.get("headers") if isinstance(meta.get("headers"), list) else None,
            ))

    print(f"key_value 片段: {len(key_values)} 条；表格行内候选: {len(candidates)} 条")
    structured = key_values_to_structured(C1_SCHEMA, key_values + candidates)
    print(f"\nstructured 规则命中（置信 1.0）: {len(structured)}/15")
    engine = TemplateEngine()
    fields_by_key = {f["key"]: f for f in C1_SCHEMA["sections"][0]["fields"]}
    missing = []
    for fld in C1_SCHEMA["sections"][0]["fields"]:
        key = fld["key"]
        if key in structured:
            value = structured[key]
            normalized, error = engine.cast_value(value, fields_by_key[key])
            mark = "OK " if error is None else f"CAST_FAIL({error})"
            print(f"  [{mark}] {key} = {normalized!r}")
        else:
            missing.append(key)
    print(f"\n规则未命中（留给 LLM 兜底/素材真缺）: {missing}")
    await eng.dispose()


if __name__ == "__main__":
    asyncio.run(main())
