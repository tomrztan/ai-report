# -*- coding: utf-8 -*-
"""检索查询改写/扩展服务（阶段三批次①）。

知识检索节点的查询此前为 ``user_text[:200]`` 原文截断，无改写/扩展。本服务提供
两层查询优化（统一入口 :func:`rewrite_query`）：

1. **确定性扩展**（``QUERY_EXPANSION_ENABLED=true`` 默认开，零 LLM 零成本）：
   - 清洗：去边缘空白/标点、折叠连续空白（保留核心词；纯文本查询清洗为恒等变换）；
   - 语义术语扩展：查询（归一化后）命中 confirmed 领域术语（``semantic_terms``，
     精确/归一化子串）→ 把该术语的别名/同义词（aliases）并入扩展词；
   - 中英单位归一：查询含 ``mg/m3`` 类单位时并入 ``mg/m³`` 等常见书写变体。
   产出 ``expanded_query`` 与 ``expansion_terms`` 留痕；扩展词上限 3 个防爆炸。

2. **LLM 改写**（``QUERY_REWRITE_LLM_ENABLED=false`` 默认关，成本敏感）：
   开启时一次 ``chat_json`` 生成改写查询与扩展词；失败/超时/空回退确定性扩展
   结果（WARNING 留痕，不阻断检索主链路）。

接线面（唯一消费方）：知识检索节点（``knowledge_retrieval``）——快速通道与
主链路共用该节点，检索与重排统一使用扩展后查询。

关闭态语义：两开关均关闭时查询与原文逐字节一致（不清洗、不查术语表、不调 LLM、
不留思考链步骤），由调用方判定开关后短路。
"""

from __future__ import annotations

import unicodedata
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.llm_client import get_llm_client
from app.core.tenant import apply_tenant_filter
from app.models import SemanticTerm
from app.utils.logging import get_logger, log_calls

logger = get_logger(__name__)

#: 确定性扩展词上限（术语别名 + 单位归一变体合计，防查询爆炸）
MAX_EXPANSION_TERMS = 3
#: 术语加载上限（与语义坐标系运行时口径同数量级；confirmed 条目通常数百内）
_MAX_TERM_ROWS = 500
#: 术语命中的最小归一化长度（避免单字符术语在长查询中到处误命中）
_MIN_TERM_LENGTH = 2

#: 边缘标点清洗字符集（仅去首尾，不动查询内部结构）
_EDGE_PUNCTUATION = "。，、；：！？!?.,;:\"'“”‘’（）()【】[]《》<>|"

#: 中英单位书写变体表（同一物理单位的常见写法互为扩展；量纲一致零误伤）。
#: 键为归一化小写形态，值为该单位的全部常见写法（含键自身）。
_UNIT_VARIANTS: dict[str, tuple[str, ...]] = {
    "mg/m3": ("mg/m3", "mg/m³"),
    "μg/m3": ("μg/m3", "μg/m³", "ug/m3", "ug/m³", "µg/m3", "µg/m³"),
    "db(a)": ("db(a)", "dB(A)"),
}


def normalize_text(value: str) -> str:
    """查询/术语归一化（NFKC 全半角折叠 + 小写 + 去全部空白），仅用于命中判定。

    与证据引文校验（QL-01）的宽容归一化同思路；不改变返回给检索层的原文。
    """
    return "".join(unicodedata.normalize("NFKC", str(value or "")).casefold().split())


def clean_query(query: str) -> str:
    """清洗查询：去首尾空白与边缘标点、折叠连续空白为单个空格。

    纯文本查询（无首尾标点/无连续空白）清洗为恒等变换——保证「无术语命中时
    查询与现状逐字节一致」对常规查询成立。纯标点查询清洗为空串时回退原文
    （审查 B4：不允许空串进检索）。
    """
    original = str(query or "").strip()
    text = original.strip(_EDGE_PUNCTUATION)
    # 折叠连续空白（含全角空格）为单个半角空格
    cleaned = " ".join(text.split())
    return cleaned if cleaned else original


def _unit_expansion_terms(query: str) -> list[str]:
    """按单位书写变体表产出扩展词候选（查询含某写法时并入其余写法）。"""
    normalized = normalize_text(query)
    candidates: list[str] = []
    for variants in _UNIT_VARIANTS.values():
        hit = next((v for v in variants if normalize_text(v) and normalize_text(v) in normalized), None)
        if hit is None:
            continue
        candidates.extend(v for v in variants if v not in candidates and v != hit)
    return candidates


async def load_expansion_terms(session: AsyncSession) -> list[dict[str, Any]]:
    """加载 confirmed 领域术语（租户过滤：平台共享 + 本租户，租户行优先）。

    Returns:
        ``[{term, aliases}]``；查询失败抛出由调用方兜底（检索主链路降级安全）。
    """
    rows = (
        await session.execute(
            apply_tenant_filter(
                select(SemanticTerm).where(SemanticTerm.status == "confirmed"),
                SemanticTerm,
                include_shared=True,
                # 限截前租户行前置（对齐 load_runtime_semantics 的 G-09 口径）
            ).order_by(SemanticTerm.tenant_id.is_not(None).desc(), SemanticTerm.id)
            .limit(_MAX_TERM_ROWS)
        )
    ).scalars().all()
    return [
        {
            "term": row.term,
            "aliases": [str(item) for item in (row.aliases or []) if str(item).strip()],
        }
        for row in rows
    ]


def expand_query_deterministic(
    query: str, terms: list[dict[str, Any]]
) -> tuple[str, list[str]]:
    """确定性查询扩展（零 LLM）：清洗 + 术语命中扩展 + 单位归一变体。

    Args:
        query: 原始查询（调用方已截断）。
        terms: confirmed 术语清单（:func:`load_expansion_terms` 产物）。

    Returns:
        ``(expanded_query, expansion_terms)``——``expansion_terms`` 为并入查询的
        扩展词留痕（≤3 个）；无命中时 ``expanded_query == clean_query(query)``。
    """
    cleaned = clean_query(query)
    normalized = normalize_text(cleaned)
    candidates: list[str] = []
    # 术语命中扩展：查询包含术语（或其别名）时，该术语其余别名并入扩展词
    for entry in terms:
        keys = [str(entry.get("term") or ""), *[str(a) for a in (entry.get("aliases") or [])]]
        keys = [k for k in keys if k.strip()]
        if not keys:
            continue
        norm_keys = [normalize_text(k) for k in keys]
        hit = next(
            (k for k, nk in zip(keys, norm_keys)
             if len(nk) >= _MIN_TERM_LENGTH and nk in normalized),
            None,
        )
        if hit is None:
            continue
        for alias in keys:
            if alias != hit and alias not in candidates and normalize_text(alias) not in normalized:
                candidates.append(alias)
    # 单位归一变体
    for variant in _unit_expansion_terms(cleaned):
        if variant not in candidates:
            candidates.append(variant)
    expansion_terms = candidates[:MAX_EXPANSION_TERMS]
    if not expansion_terms:
        return cleaned, []
    return " ".join([cleaned, *expansion_terms]), expansion_terms


async def _rewrite_query_llm(
    query: str, *, provider: Optional[str] = None
) -> Optional[dict[str, Any]]:
    """LLM 查询改写（一次 chat_json；失败/空返回 None 由调用方回退确定性扩展）。"""
    system_prompt = (
        "你是职业卫生领域的检索查询改写器。把用户输入改写为适合知识库向量检索的"
        "查询（保留专业术语，去除口语与寒暄），并可补充不超过 3 个同义/相关扩展词。"
        "仅输出 JSON：{\"query\": \"改写后的查询\", \"terms\": [\"扩展词\", ...]}"
    )
    try:
        data = await get_llm_client().chat_json(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": query[:800]},
            ],
            task="query_rewrite",
            provider=provider,
        )
    except Exception as exc:  # noqa: BLE001 - LLM 失败回退确定性扩展，不阻断检索
        logger.warning("query_rewrite_llm_failed | error=%s", exc)
        return None
    rewritten = str(data.get("query") or "").strip()
    if not rewritten:
        logger.warning("query_rewrite_llm_empty | fallback=deterministic")
        return None
    terms_raw = data.get("terms")
    terms = [
        str(item).strip()[:50] for item in (terms_raw if isinstance(terms_raw, list) else [])
        if str(item).strip()
    ][:MAX_EXPANSION_TERMS]
    return {"expanded_query": rewritten[:200], "expansion_terms": terms, "source": "llm"}


@log_calls
async def rewrite_query(
    session: AsyncSession,
    query: str,
    *,
    provider: Optional[str] = None,
) -> dict[str, Any]:
    """检索查询改写统一入口（知识检索节点唯一消费方）。

    Returns:
        ``{"expanded_query": str, "expansion_terms": [str], "source": str}``；
        ``source ∈ {"disabled", "deterministic", "llm", "llm_fallback_deterministic"}``。
        两开关均关闭时 ``expanded_query`` 与入参逐字节一致（source=disabled）。
    """
    settings = get_settings()
    if not settings.query_expansion_enabled and not settings.query_rewrite_llm_enabled:
        # 关闭态：零清洗零扩展零查询，调用方据此跳过思考链留痕（逐字节一致）
        return {"expanded_query": query, "expansion_terms": [], "source": "disabled"}
    deterministic: dict[str, Any] | None = None
    if settings.query_rewrite_llm_enabled and not settings.use_mock_llm:
        llm_result = await _rewrite_query_llm(query, provider=provider)
        if llm_result is not None:
            return llm_result
        logger.warning("query_rewrite_llm_fallback | fallback=deterministic")
    if settings.query_expansion_enabled:
        try:
            terms = await load_expansion_terms(session)
        except Exception as exc:  # noqa: BLE001 - 术语加载失败降级为仅清洗，不阻断检索
            logger.warning("query_expansion_terms_load_failed | error=%s", exc)
            terms = []
        expanded, expansion_terms = expand_query_deterministic(query, terms)
        source = (
            "llm_fallback_deterministic"
            if settings.query_rewrite_llm_enabled and not settings.use_mock_llm
            else "deterministic"
        )
        deterministic = {
            "expanded_query": expanded,
            "expansion_terms": expansion_terms,
            "source": source,
        }
    if deterministic is None:
        # 仅 LLM 开关开启且确定性扩展关闭：LLM 失败时保持原文（不半途清洗）
        return {"expanded_query": query, "expansion_terms": [], "source": "disabled"}
    return deterministic
