# -*- coding: utf-8 -*-
"""GBZ 331-2024 表单关联图谱（Neo4j 存储 + 内存降级）。

业务规则数据化：梳理附录 C 调查表 / 附录 D 采样计划 / 附录 H 检测报告之间的
数据依赖与汇总关系，写入 Neo4j 图谱（``FORM`` 节点 + ``DEPENDS_ON``/``SUMMARIZES`` 边）。

调用方（填报/报告生成）经 ``related_forms`` 查询前置表单规则：
- 填报表单前提示所需的上游调查表（数据准备引导）；
- 同会话/同任务内上游表单已填报的字段可跨表复用（见 form_filler 关联注入）。

Neo4j 不可达时**自动降级为内存图**（关系数据本身是本模块常量，功能不中断）；
连接恢复后可经 ``sync_to_neo4j`` 重新同步。
"""

from __future__ import annotations

from typing import Any, Optional

from app.config import get_settings
from app.utils.logging import get_logger

logger = get_logger(__name__)

# ---------------------------------------------------------------- 关系数据（GBZ 331-2024）

#: 表单节点（form_no → 属性）；source 标记模板来源（331 内置 seed / 导入）
FORM_NODES: tuple[dict[str, Any], ...] = (
    {"form_no": "C.1", "title": "用人单位基本信息调查记录表", "category": "调查记录表", "phase": "基础调查"},
    {"form_no": "C.2", "title": "原、辅材料情况调查记录表", "category": "调查记录表", "phase": "基础调查"},
    {"form_no": "C.3", "title": "产品、中间产品、副产品和联产品情况调查记录表", "category": "调查记录表", "phase": "基础调查"},
    {"form_no": "C.4", "title": "射线装置使用情况调查记录表", "category": "调查记录表", "phase": "基础调查"},
    {"form_no": "C.5", "title": "密封源使用情况调查记录表", "category": "调查记录表", "phase": "基础调查"},
    {"form_no": "C.6", "title": "非密封放射性物质使用情况调查记录表", "category": "调查记录表", "phase": "基础调查"},
    {"form_no": "C.7", "title": "生产工艺调查记录表", "category": "调查记录表", "phase": "基础调查"},
    {"form_no": "C.8", "title": "生产设备及布局情况调查记录表", "category": "调查记录表", "phase": "基础调查"},
    {"form_no": "C.9", "title": "劳动定员和职业病危害因素接触情况调查记录表", "category": "调查记录表", "phase": "接触评估"},
    {"form_no": "C.10", "title": "浓度（或强度）相对不稳定岗位接触情况调查记录表", "category": "调查记录表", "phase": "接触评估"},
    {"form_no": "C.11", "title": "职业病防护设施设置及运行情况调查记录表", "category": "调查记录表", "phase": "防护评估"},
    {"form_no": "C.30", "title": "职业病危害防治经费调查记录表", "category": "调查记录表", "phase": "汇总统计"},
    {"form_no": "D.1", "title": "现场采样与测量计划记录表", "category": "采样计划", "phase": "采样检测"},
    {"form_no": "H", "title": "职业病危害因素检测报告（附录 H）", "category": "检测报告", "phase": "报告出具"},
)

#: 关联边：dependency（下游 form_no）依赖 dependency_on（上游 form_no）
FORM_EDGES: tuple[dict[str, str], ...] = (
    # 采样计划的上游数据依赖
    {"dependency": "D.1", "dependency_on": "C.1",
     "rationale": "采样计划的任务编号/用人单位信息来自基本信息表"},
    {"dependency": "D.1", "dependency_on": "C.2",
     "rationale": "原辅材料识别职业病危害因素，决定检测项目与空气收集器选择"},
    {"dependency": "D.1", "dependency_on": "C.7",
     "rationale": "生产工艺决定采样工序与时机"},
    {"dependency": "D.1", "dependency_on": "C.8",
     "rationale": "设备布局决定采样布点位置"},
    {"dependency": "D.1", "dependency_on": "C.9",
     "rationale": "劳动定员与接触情况决定采样对象（个体采样）与岗位布点"},
    {"dependency": "D.1", "dependency_on": "C.10",
     "rationale": "浓度不稳定岗位的接触波动决定采样时段与频次"},
    {"dependency": "D.1", "dependency_on": "C.11",
     "rationale": "防护设施运行状态影响布点对照（设施上/下风口）"},
    # 接触评估的上游
    {"dependency": "C.9", "dependency_on": "C.2",
     "rationale": "原辅材料/产品决定岗位接触的危害因素种类"},
    {"dependency": "C.9", "dependency_on": "C.7",
     "rationale": "生产工艺决定岗位设置与工作内容"},
    {"dependency": "C.9", "dependency_on": "C.8",
     "rationale": "设备布局决定工作地点与巡检路线"},
    {"dependency": "C.11", "dependency_on": "C.8",
     "rationale": "防护设施设置位置与产尘产毒设备布局对应"},
    # 汇总关系
    {"dependency": "C.30", "dependency_on": "C.11",
     "rationale": "职业病防护设施投入经费汇总自防护设施设置明细", "rel_type": "SUMMARIZES"},
    # 报告的上游
    {"dependency": "H", "dependency_on": "D.1",
     "rationale": "检测报告引用采样计划的样品/布点/流量信息"},
    {"dependency": "H", "dependency_on": "C.9",
     "rationale": "接触情况评价需要岗位定员与工时数据"},
    {"dependency": "H", "dependency_on": "C.1",
     "rationale": "报告封面与基本信息引用用人单位资料"},
)


class _MemGraph:
    """内存降级图（Neo4j 不可达时用常量数据提供同等查询）。"""

    @staticmethod
    def related(form_no: str) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        node_by_norm = {_norm_form_no(node["form_no"]): node for node in FORM_NODES}
        normalized = _norm_form_no(form_no)
        for edge in _NORM_EDGES:
            if edge["dependency"] == normalized:
                upstream = node_by_norm.get(edge["dependency_on"], {})
                results.append({
                    "direction": "upstream",
                    "rel_type": edge.get("rel_type", "DEPENDS_ON"),
                    "form_no": upstream.get("form_no") or edge["dependency_on"],
                    "title": upstream.get("title"),
                    "category": upstream.get("category"),
                    "rationale": edge["rationale"],
                })
            elif edge["dependency_on"] == normalized:
                downstream = node_by_norm.get(edge["dependency"], {})
                results.append({
                    "direction": "downstream",
                    "rel_type": edge.get("rel_type", "DEPENDS_ON"),
                    "form_no": downstream.get("form_no") or edge["dependency"],
                    "title": downstream.get("title"),
                    "category": downstream.get("category"),
                    "rationale": edge["rationale"],
                })
        return results


_MEM_GRAPH = _MemGraph()
_neo4j_unavailable = False


def _norm_form_no(form_no: str) -> str:
    """表单编号归一化：C.1 / C1 / c.1 等价（去点大写）。"""
    return (form_no or "").replace(".", "").strip().upper()


#: 归一化边表（dependency/dependency_on 均为去点形态，"D.1" 与 "D1" 等价）
_NORM_EDGES: tuple[dict[str, str], ...] = tuple({
    **edge,
    "dependency": _norm_form_no(edge["dependency"]),
    "dependency_on": _norm_form_no(edge["dependency_on"]),
} for edge in FORM_EDGES)


def _driver():  # noqa: ANN202 - 延迟导入 neo4j driver（可选依赖）
    global _neo4j_unavailable
    if _neo4j_unavailable:
        return None
    try:
        from neo4j import GraphDatabase

        settings = get_settings()
        return GraphDatabase.driver(
            settings.neo4j_uri,
            auth=(settings.neo4j_user, settings.neo4j_password),
            connection_timeout=5,
        )
    except Exception as exc:  # noqa: BLE001 - 驱动缺失/配置缺失统一降级
        logger.warning("form_graph_neo4j_unavailable | error=%s", exc)
        _neo4j_unavailable = True
        return None


def reset_neo4j_state() -> None:
    """重置降级标记（配置/网络恢复后重新尝试连接），供测试与运维使用。"""
    global _neo4j_unavailable
    _neo4j_unavailable = False


async def sync_to_neo4j(extra_edges: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
    """把表单关联关系（内置常量 + 语义坐标系自定义关系）同步写入 Neo4j（MERGE 幂等）。

    Args:
        extra_edges: 语义坐标系维护的自定义关系（semantic_coordinate_service 传入
            confirmed 条目；dependency=source、dependency_on=target、可选 rel_type/
            rationale）。自定义关系引用的 form_no 不在 FORM_NODES 时自动补
            ``Form`` 节点（title 缺省取 form_no，来源标记 custom）。

    Returns:
        ``{"backend": "neo4j"|"memory", "nodes": n, "edges": m}``。
    """
    edges = [
        {
            "dependency": str(item.get("dependency") or ""),
            "dependency_on": str(item.get("dependency_on") or ""),
            # 内置 DEPENDS_ON 边多数不带 rel_type/rationale 键（Cypher 参数必须齐全，缺省兜底）
            "rel_type": str(item.get("rel_type") or "DEPENDS_ON"),
            "rationale": item.get("rationale") or "GBZ 331 内置关联规则",
        }
        for item in list(FORM_EDGES) + [dict(extra) for extra in (extra_edges or [])]
        if str(item.get("dependency") or "") and str(item.get("dependency_on") or "")
    ]
    known = {_norm_form_no(node["form_no"]) for node in FORM_NODES}
    nodes = list(FORM_NODES)
    for edge in edges:
        for key in ("dependency", "dependency_on"):
            form_no = str(edge.get(key) or "")
            if form_no and _norm_form_no(form_no) not in known:
                known.add(_norm_form_no(form_no))
                nodes.append({"form_no": form_no, "title": form_no,
                              "category": "自定义", "phase": "语义坐标系"})
    driver = _driver()
    if driver is None:
        return {"backend": "memory", "nodes": len(nodes), "edges": len(edges)}
    try:
        with driver.session() as session:
            for node in nodes:
                session.run(
                    "MERGE (f:Form {form_no: $form_no}) "
                    "SET f.title = $title, f.category = $category, f.phase = $phase, f.standard = 'GBZ 331-2024'",
                    **node,
                )
            for edge in edges:
                session.run(
                    "MATCH (a:Form {form_no: $dependency}), (b:Form {form_no: $dependency_on}) "
                    "MERGE (a)-[r:RELATES {rel_type: $rel_type}]->(b) "
                    "SET r.rationale = $rationale",
                    **edge,
                )
        driver.close()
        logger.info("form_graph_synced | backend=neo4j | nodes=%d | edges=%d",
                    len(nodes), len(edges))
        return {"backend": "neo4j", "nodes": len(nodes), "edges": len(edges)}
    except Exception as exc:  # noqa: BLE001 - Neo4j 不可达降级内存图
        logger.warning("form_graph_sync_degraded | error=%s", exc)
        driver.close()
        return {"backend": "memory", "nodes": len(nodes), "edges": len(edges)}


async def related_forms(form_no: str) -> dict[str, Any]:
    """查询表单的关联关系（上游依赖 + 下游引用；Neo4j 优先，降级内存图）。

    Returns:
        ``{"form_no", "backend", "related": [{direction, rel_type, form_no, title, rationale}]}``
    """
    norm = _norm_form_no(form_no)
    form_no = next((node["form_no"] for node in FORM_NODES
                    if _norm_form_no(node["form_no"]) == norm), norm)
    driver = _driver()
    if driver is None:
        return {"form_no": form_no, "backend": "memory", "related": _MEM_GRAPH.related(form_no)}
    try:
        with driver.session() as session:
            records = session.run(
                "MATCH (a:Form {form_no: $form_no})-[r:RELATES]-(b:Form) "
                "RETURN a.form_no AS self, r.rel_type AS rel_type, b.form_no AS other, "
                "b.title AS title, b.category AS category, r.rationale AS rationale, "
                "startNode(r).form_no AS start_no",
                form_no=form_no,
            )
            related: list[dict[str, Any]] = []
            for record in records:
                direction = "upstream" if record["start_no"] == form_no else "downstream"
                related.append({
                    "direction": direction,
                    "rel_type": record["rel_type"],
                    "form_no": record["other"],
                    "title": record["title"],
                    "category": record["category"],
                    "rationale": record["rationale"],
                })
        driver.close()
        return {"form_no": form_no, "backend": "neo4j", "related": related}
    except Exception as exc:  # noqa: BLE001 - 查询失败降级内存图
        logger.warning("form_graph_query_degraded | error=%s", exc)
        driver.close()
        return {"form_no": form_no, "backend": "memory", "related": _MEM_GRAPH.related(form_no)}


def upstream_form_nos(form_no: str) -> list[str]:
    """上游依赖表单清单（同步、纯内存，供填报链路零开销调用）。

    返回**原带点形态**（C.1），与 FORM_NODES 的 form_no 一致。
    """
    normalized = _norm_form_no(form_no)
    original_by_norm = {_norm_form_no(node["form_no"]): node["form_no"] for node in FORM_NODES}
    return [
        original_by_norm.get(edge["dependency_on"], edge["dependency_on"])
        for edge in _NORM_EDGES if edge["dependency"] == normalized
    ]


def form_nos() -> tuple[str, ...]:
    """图谱覆盖的表单编号清单（模板 template_no 反查用）。"""
    return tuple(node["form_no"] for node in FORM_NODES)


# ============================================================================
# GraphRAG 图邻域扩展（2026-10-10，检索增强接线知识图谱）
# ============================================================================
async def graph_expand_context(standard_nos: list[str], *, max_docs: int = 2) -> list[dict[str, Any]]:
    """GraphRAG：命中标准 → (Neo4j) REGULATES → Form ← REGULATES − 关联标准文档。

    向量检索命中条文所属标准后，经知识图谱一步邻域扩展找到「共同管辖同一表单」
    的关联标准（如质控规范 ↔ GBZ 331 附录表单），供检索层补取关联标准代表性条文，
    上下文从「孤立 top-k 条文」升级为「标准间关联证据」。Neo4j 不可达 / 无关联 /
    驱动缺失时返回空 list（降级安全，调用方零扩展）。

    Args:
        standard_nos: 向量检索命中条文的所属标准号（去重后）。
        max_docs: 最多返回的关联标准文档数。

    Returns:
        ``[{standard_no, name, via_forms}]``（按关联表单数降序）。
    """
    nos = [str(no) for no in standard_nos if str(no or "").strip()]
    if not nos:
        return []
    driver = _driver()
    if driver is None:
        return []
    try:
        with driver.session() as session:
            records = session.run(
                "MATCH (d:StandardDocument)-[:REGULATES]->(f:Form)"
                "<-[:REGULATES]-(other:StandardDocument) "
                "WHERE d.standard_no IN $nos AND other.standard_no <> d.standard_no "
                "RETURN other.standard_no AS standard_no, other.name AS name, "
                "collect(DISTINCT f.form_no) AS via_forms",
                nos=nos,
            )
            related: list[dict[str, Any]] = []
            for record in records:
                related.append({
                    "standard_no": record["standard_no"],
                    "name": record.get("name") if hasattr(record, "get") else record["name"],
                    "via_forms": list(record["via_forms"] or []),
                })
        driver.close()
        related.sort(key=lambda item: -len(item.get("via_forms") or []))
        return related[: max(max_docs, 0)]
    except Exception as exc:  # noqa: BLE001 - 图查询失败降级为无扩展
        logger.warning("graph_rag_expand_degraded | error=%s", exc)
        try:
            driver.close()
        except Exception:  # noqa: BLE001
            pass
        return []
