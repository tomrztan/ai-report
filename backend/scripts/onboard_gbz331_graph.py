# -*- coding: utf-8 -*-
"""把 GBZ 331-2024 入知识图谱（GraphRAG 数据补全，2026-10-10）。

MERGE (:StandardDocument {standard_no:'GBZ 331-2024'}) 并对 14 个 GBZ 331 附录表单
Form 节点建立 (GBZ 331)-[:REGULATES]->(Form) 边——与质控规范（粤职防质控2025-3，
此前已入图）形成「两个文档共同管辖同一表单」的一步邻域，GraphRAG 扩展检索由此
可发现跨标准关联。幂等（MERGE），可重复执行。
"""
from __future__ import annotations

import asyncio
import sys

sys.path.insert(0, ".")

from app.config import get_settings  # noqa: E402
from app.services.form_graph_service import FORM_NODES  # noqa: E402
from app.utils.logging import get_logger  # noqa: E402

logger = get_logger("onboard_gbz331_graph")

GBZ331_NO = "GBZ 331-2024"
GBZ331_NAME = "职业卫生技术服务机构检测报告规范"


async def main() -> int:
    settings = get_settings()
    from neo4j import GraphDatabase

    driver = GraphDatabase.driver(
        settings.neo4j_uri,
        auth=(settings.neo4j_user, settings.neo4j_password),
        connection_timeout=5,
    )
    edges = 0
    try:
        with driver.session() as session:
            session.run(
                "MERGE (d:StandardDocument {standard_no: $no}) "
                "SET d.name = $name, d.standard_system = 'gbz331' ",
                no=GBZ331_NO, name=GBZ331_NAME,
            )
            for node in FORM_NODES:
                form_no = node["form_no"]
                session.run(
                    "MERGE (f:Form {form_no: $form_no}) "
                    "SET f.title = coalesce(f.title, $title) "
                    "MERGE (d:StandardDocument {standard_no: $no}) "
                    "MERGE (d)-[r:REGULATES]->(f) ",
                    form_no=form_no, title=node.get("title") or form_no, no=GBZ331_NO,
                )
                edges += 1
        print(f"[ok] GBZ 331-2024 入图完成：REGULATES 边 {edges} 条")
        return 0
    finally:
        driver.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
