# -*- coding: utf-8 -*-
"""粤职防质控〔2025〕3 号质控规范接入（知识库 + 图谱 + 默认提示词）。

1. **知识库（DR-01 标准导入）**：把整理好的规范全文（``data/uploads/`` 下）按标准导入
   流程入库（元数据落 PG + 全文切块向量化进 Milvus/降级本地），幂等（同编号追加版本）；
2. **图谱（Neo4j）**：MERGE ``(:StandardDocument {standard_no})`` 节点，并与被规范的
   GBZ 331 表单节点（附录 H 报告、D.1 采样计划、C 系调查记录代表）建立 ``REGULATES`` 边；
3. **默认提示词**：在「表单填报-字段映射」（form_fill）与「报告生成-检测报告」
   （report_generate）两类别创建 v1.1.0 新版本并激活，内容追加粤职防质控〔2025〕3 号
   的关键质控要求（原 v1.0.0 置为非激活保留回滚）。

用法（backend 目录下）::

    .venv/Scripts/python scripts/onboard_quality_spec.py
"""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.utils.logging import get_logger  # noqa: E402

logger = get_logger(__name__)

SPEC_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data", "uploads", "粤职防质控2025-3号_质控规范.txt",
)
STANDARD_NO = "粤职防质控2025-3"
STANDARD_NAME = "广东省职业病危害因素定期检测质量控制技术规范"

#: 规范直接约束的 GBZ 331 表单（图谱 REGULATES 边的目标）
REGULATED_FORMS = ("H", "D.1", "C.1", "C.9", "C.10", "C.11")

FORM_FILL_PROMPT_V11 = (
    "你是职业卫生检测表单填报助手。任务：把用户提供的资料各小节（用户描述、资料摘录、"
    "结构化键值、资料表格片段）内容映射到模板字段。\n"
    "规则：\n"
    "1. 严格使用模板给出的字段 key，禁止新增、删除或合并字段；\n"
    "2. 无法确定的字段值输出 null（保留占位，不得臆造）；\n"
    "3. 输出 JSON，格式以用户消息开头的格式说明为准（标量字段在 values，"
    "表格行在 tables）；\n"
    "4. 数值/日期/枚举字段必须符合模板类型定义；\n"
    "5. 依据 GBZ 331—2024、GBZ 159—2004 与粤职防质控〔2025〕3 号《广东省职业病危害"
    "因素定期检测质量控制技术规范》的术语规范填写；\n"
    "6. 质控规范关键口径（粤职防质控〔2025〕3 号）：\n"
    "   - 检测岗位＝同质暴露组：工作场所、工作内容、班制、作业类型、接触类型与接触因素"
    "均相同或相近的劳动者划为同一岗位；\n"
    "   - 作业类型只填「固定作业/流动作业」（流动含周期性巡检）；接触类型只填"
    "「接触水平相对稳定/接触水平相对不稳定」；\n"
    "   - 正常生产＝日生产量或设备开工率≥近三年最高负荷的 75%；现场调查与采样均须在"
    "正常生产状态下进行，调查至少 2 名专业技术人员共同开展；\n"
    "   - 全工作时间含常规性加班；接触时间＝从事产生该因素作业至离开工作地点的累计时间"
    "（多点作业为各点之和）；\n"
    "   - 排除性检测判定：全工作班 CTWA < 职业接触限值 1% 排除接触，≥1% 确认接触；\n"
    "   - 采样记录要素（表 13）：任务编号、用人单位、工作场所地址、检测类别、采样依据、"
    "空气收集器、流量计名称（型号）及编号、采样日期、样品编号、采样器编号、采样起止时间、"
    "采样流量、样品代表时间、采样时生产状况/防护设施运行/呼吸防护佩戴、温度气压；\n"
    "   - 样品空白：同一检测项目同一批次至少 2 个，与样品同批次收集器并一同运输储存测定；"
    "样品 RER≤5% 可直接扣空白，RER>5% 时按行动水平（50%OELs）规则处理。\n"
    "7. 资料中未出现的信息一律 null，禁止推测默认值。"
)

REPORT_PROMPT_V11 = (
    "你是职业卫生检测报告编制专家。按 GBZ 331—2024 附录 H 结构与粤职防质控〔2025〕3 号"
    "第二十二条要求编写定期检测报告正文，章节包括：任务来源与检测范围、检测项目与依据、"
    "检测仪器与方法、检测结果、评价结论与建议。\n"
    "报告结构（粤职防质控〔2025〕3 号第二十二条，检测与评价报告正文至少包括）：\n"
    "1. 检测与评价依据；2. 检测类别及范围；3. 用人单位概况（基本情况/原辅材料及产品/"
    "辐射源项/生产工艺及设备/防护设施/个人防护用品/岗位设置及生产制度/劳动者作业情况）；"
    "4. 职业病危害因素识别（含排除性检测结果与判定）；5. 检测项目确定（说明不检测原因与"
    "委托检测）；6. 现场采样与测量（生产状况/布点/方式时长频次/气象条件/未测说明）；"
    "7. 检测结果分析与评价；8. 检测结论；9. 建议；10. 附录（布点表、接触因素种类及人数、"
    "检测点数与超标点数）。\n"
    "结果评价口径（粤职防质控〔2025〕3 号第二十一条）：\n"
    "1. 接触浓度 ≤ OELs 符合卫生要求，> OELs 不符合；\n"
    "2. 同时有 PC-TWA 和 PC-STEL：当日 CTWA ≤ OELs（PC-TWA 或调整后 PC-TWAa）且"
    " CSTE ≤ PC-STEL；\n"
    "3. 仅有 PC-TWA：CTWA ≤ OELs 且 CPE ≤ 5 倍 PC-TWA；实际判定可用 3 倍 PC-TWA，"
    "拟用 5 倍判定时须满足接触频度（每次 ≤15min、每班 ≤4 次、间隔 ≥60min）；\n"
    "4. MAC 因素：工作班内任何时间地点 CME ≤ MAC；\n"
    "5. 同时接触多种具相加作用因素：计算混合接触比值 I=Σ(Ci/OELi)，I≤1 符合，I>1 超标；"
    "未制定 PC-STEL 时 OEL 用 5 倍 PC-TWA；已折减用 PC-TWAa；\n"
    "6. 需要限值折减的因素（资料性附录三）：接触>8h/工作日或>40h/周时按 Brief 和 Scala "
    "模型计算折减因子 RF（日 RFd=(8/Td)×(24-Td)/16；周 RFw=(40/Tw)×(168-Tw)/128），"
    "PC-TWAa=PC-TWA×RF；\n"
    "7. 噪声：5d/w 且每天接触相同报 LEX.8h；≠5d/w 或按周综合计算报 LEX.W；\n"
    "8. 放射性因素：以最高检测结果判定，任一结果超剂量限值即不符合。\n"
    "结论要素：用人单位职业病危害风险分类、主要职业病危害因素及接触人数、超标情况与超标率、"
    "超标原因分析、防治存在的主要问题。建议按「消除替代→工程控制→管理控制→个体防护」"
    "优先级提出，对致癌（G1）、致敏和可经皮吸收因素提出减少或消除接触建议。\n"
    "硬性要求：1. 只使用给定数据，不得编造检测结果；2. 输出 Markdown；3. 结论须明确各"
    "检测岗位是否符合职业接触限值（GBZ 2.1—2019 / GBZ 2.2—2019）。"
)


async def import_spec_standard() -> dict:
    """标准导入（元数据 + 向量切块）。

    手动拆分两步以规避公网 PG 死连接：向量化（批量 upsert + 单次 flush）不占
    DB 会话；元数据行用独立短事务插入（import_standard 的会话会在长向量写入期间
    闲置数分钟被链路掐断，commit 时报 ConnectionDoesNotExistError）。
    """
    import uuid as _uuid
    from datetime import date

    from sqlalchemy import select

    from app.config import get_settings
    from app.core.vector_store import get_vector_store
    from app.db import get_session_factory, init_database
    from app.models import Standard
    from app.services.standard_service import _chunk_text, _collection_name

    if not os.path.exists(SPEC_PATH):
        return {"error": f"规范全文缺失：{SPEC_PATH}"}
    with open(SPEC_PATH, "r", encoding="utf-8") as handle:
        content = handle.read()

    await init_database()
    store = get_vector_store()
    collection = _collection_name(STANDARD_NO)

    # 1) 向量化（批量，不占 DB 会话）
    chunks = _chunk_text(content)
    items = [
        (f"spec_{index}", chunk,
         {"standard_no": STANDARD_NO, "version": "v1.0", "chunk_index": index})
        for index, chunk in enumerate(chunks)
    ]
    await store.upsert_many(collection, items)

    # 2) 元数据（短事务）
    factory = get_session_factory()
    async with factory() as session:
        from sqlalchemy import delete

        old_rows = (
            await session.execute(
                select(Standard).where(Standard.standard_no == STANDARD_NO)
            )
        ).scalars().all()
        if old_rows:
            await session.execute(
                delete(Standard).where(
                    Standard.standard_id.in_([r.standard_id for r in old_rows])
                )
            )
        row = Standard(
            standard_id=str(_uuid.uuid4()),
            standard_no=STANDARD_NO,
            name=STANDARD_NAME,
            standard_system="OTHER",
            category="质量控制规范",
            content=content,
            version="v1.0",
            effective_date=date(2025, 5, 1),
            status="active",
            source_type="import",
            vector_collection=collection,
            created_by="onboard_quality_spec",
        )
        session.add(row)
        await session.commit()
        return {
            "standard_id": row.standard_id,
            "version": row.version,
            "vector_collection": collection,
            "vector_mode": getattr(store, "mode", "?"),
            "chunks": len(chunks),
            "content_chars": len(content),
            "old_rows_removed": len(old_rows),
        }


async def sync_spec_to_neo4j() -> dict:
    """规范节点 + REGULATES 关联写入 Neo4j（不可达时降级说明）。"""
    from app.services.form_graph_service import _driver

    driver = _driver()
    if driver is None:
        return {"skipped": "Neo4j 不可达（图谱在内存降级模式）"}
    try:
        with driver.session() as session:
            session.run(
                "MERGE (d:StandardDocument {standard_no: $no}) "
                "SET d.name = $name, d.issuer = '广东省职业卫生技术质量控制中心', "
                "    d.doc_no = '粤职防质控〔2025〕3 号', d.effective_date = '2025-05-01', "
                "    d.category = '质量控制规范'",
                no=STANDARD_NO, name=STANDARD_NAME,
            )
            edges = 0
            for form_no in REGULATED_FORMS:
                session.run(
                    "MERGE (f:Form {form_no: $form_no}) "
                    "MERGE (d:StandardDocument {standard_no: $no}) "
                    "MERGE (d)-[r:REGULATES]->(f) "
                    "SET r.rationale = '粤职防质控〔2025〕3 号对该表单的填报/采样/报告提出质控要求'",
                    form_no=form_no, no=STANDARD_NO,
                )
                edges += 1
        return {"standard_no": STANDARD_NO, "regulates_edges": edges}
    except Exception as exc:  # noqa: BLE001 - Neo4j 服务端故障容错
        logger.warning("spec_neo4j_sync_degraded | error=%s", exc)
        return {"error": str(exc)[:200]}
    finally:
        driver.close()


async def upsert_default_prompts() -> dict:
    """form_fill / report_generate 两类别创建并激活 v1.1.0（含质控规范要求）。"""
    import asyncpg
    from app.config import get_settings

    settings = get_settings()
    dsn = settings.database_url.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncio.wait_for(asyncpg.connect(dsn, timeout=8), 15)
    try:
        updated = []
        for category, new_content in (
            ("form_fill", FORM_FILL_PROMPT_V11),
            ("report_generate", REPORT_PROMPT_V11),
        ):
            row = await conn.fetchrow(
                "SELECT prompt_id, current_version FROM prompts WHERE category = $1",
                category,
            )
            if row is None:
                updated.append({"category": category, "skipped": "prompt 行不存在"})
                continue
            prompt_id = row["prompt_id"]
            # 幂等：已存在 v1.1.0 则更新内容，否则插入
            existing = await conn.fetchval(
                "SELECT version_id FROM prompt_versions "
                "WHERE prompt_id = $1 AND version = 'v1.1.0'",
                prompt_id,
            )
            await conn.execute(
                "UPDATE prompt_versions SET is_active = false WHERE prompt_id = $1 "
                "AND version <> 'v1.1.0'",
                prompt_id,
            )
            if existing:
                await conn.execute(
                    "UPDATE prompt_versions SET content = $2, is_active = true, "
                    "changelog = $3 WHERE version_id = $1",
                    existing, new_content,
                    "接入粤职防质控〔2025〕3 号质控要求（检测岗位/接触类型口径、采样记录要素、"
                    "结果评价规则、报告十要素结构）",
                )
            else:
                await conn.execute(
                    "INSERT INTO prompt_versions (version_id, prompt_id, version, content, "
                    "changelog, is_active, created_at) "
                    "VALUES ($1, $2, 'v1.1.0', $3, $4, true, $5)",
                    str(uuid.uuid4()), prompt_id, new_content,
                    "接入粤职防质控〔2025〕3 号质控要求",
                    datetime.now(timezone.utc),
                )
            await conn.execute(
                "UPDATE prompts SET content = $2, current_version = 'v1.1.0', "
                "updated_at = $3 WHERE prompt_id = $1",
                prompt_id, new_content, datetime.now(timezone.utc),
            )
            updated.append({"category": category, "active_version": "v1.1.0"})
        return {"updated": updated}
    finally:
        await conn.close()


async def main() -> int:
    import json

    summary: dict = {}
    summary["standard_import"] = await import_spec_standard()
    summary["neo4j"] = await sync_spec_to_neo4j()
    summary["prompts"] = await upsert_default_prompts()
    print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
