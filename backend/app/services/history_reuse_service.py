# -*- coding: utf-8 -*-
"""历史填报记录复用服务（三级填报顺序第 2 级：规则精准匹配 → 历史填报复用 → LLM 抽取）。

定位（纯确定性，零 LLM 调用）：在字段映射链路中，规则匹配之后、LLM 抽取之前，
回看**本租户**内「同名称表单 × 同被调查/采样企业」的最近历史填报（``ai_results``
generation_type=form），把其标量字段值作为「预填层」复用：

- 优先级：低于规则命中（规则已命中的字段绝不被历史值覆盖）、高于 LLM 抽取
 （历史命中字段进入 LLM 抽取的 skip_keys，LLM 只兜底剩余字段）；
- 企业一致性判定：企业标识字段值**归一化精确相等**（NFKC + 去空白 + 去括号后缀，
 与 ``normalize_match_name`` 同口径），不引入模糊/向量匹配（防跨企业串档）；
- 复用范围：仅标量字段（``sections[].fields``），**不碰表格 section**——表格行结构
 因次采样而异（同企业两次调查的检测项目/岗位行不同），复用历史表格行会造成行数
 与本次资料不符，违反「表格行数按实际数据动态生成」红线。

租户隔离（ADR-9/10）：查询强制 ``tenant_id`` 等值过滤（调用方传入生效租户；auth-on
下另有 ``apply_tenant_filter`` 双保险），跨租户历史一律不可见。

开关：``HISTORY_REUSE_ENABLED``（默认 true）。关闭时调用方整段跳过——不查询、
不留痕、不播报、skip_keys 不变，链路与现状逐字节一致。
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.template_engine import normalize_match_name
from app.core.tenant import apply_tenant_filter
from app.utils.logging import get_logger

logger = get_logger(__name__)

#: 企业标识字段 key 组（「同被调查/采样企业」判定依据）。
#: ``client_name`` 是 FIELD_SYNONYMS 主键（用人单位/委托单位/企业名称/受检单位/单位名称）；
#: 其余为合理扩充的常见变体 key（GBZ 331 调查类表单与自定义模板中实际出现过的命名，
#: 如「被调查单位」「被采样单位」「受检企业」等）——历史 ``filled_data`` 中任一 key
#: 的值与当前企业值归一化相等即视为同企业。按 **key** 匹配而非按 label 匹配：
#: 历史值已按模板字段 key 结构化落库，key 是稳定契约。
ENTERPRISE_FIELD_KEYS: tuple[str, ...] = (
    "client_name",
    "investigated_unit",   # 被调查单位
    "sampled_unit",        # 被采样单位
    "inspected_unit",      # 受检单位
    "inspected_enterprise",  # 受检企业
    "unit_name",           # 单位名称（部分自定义模板直接以该 key 命名）
)

#: 候选扫描上限基数（每模板 ``limit`` 条命中之外的整体扫描上限，防止全表回溯）
_SCAN_CAP_MIN = 50


def normalize_enterprise_value(value: Any) -> str:
    """企业名归一化（精确相等比较口径，对齐既有 ``normalize_match_name``）。

    NFKC 折叠全半角 → 去全部空白 → 去括号后缀修饰。**不做**后缀语义剥离
    （如「有限公司/股份」），不引入模糊相似度：宁可漏配不可错配。
    """
    text = unicodedata.normalize("NFKC", str(value or ""))
    return normalize_match_name(text)


def collect_enterprise_values(sources: list[dict[str, Any]]) -> set[str]:
    """从本批次全部模板的规则命中输入源中抽取归一化企业标识值集合。

    Args:
        sources: 各模板 ``_build_source`` 产出的输入源字典（顶层键 = overrides/
            覆盖值，``fields`` 键 = 资料键值片段经规则精确映射的结构化命中值）。

    Returns:
        归一化后的企业值集合（空集合 = 无法确认企业，不得复用历史）。
    """
    values: set[str] = set()
    for source in sources or []:
        if not isinstance(source, dict):
            continue
        candidates: list[Any] = []
        # 顶层键（overrides / 用户显式覆盖）
        for key in ENTERPRISE_FIELD_KEYS:
            if key in source and not isinstance(source[key], dict):
                candidates.append(source[key])
        # 规则精确命中的结构化字段
        fields = source.get("fields")
        if isinstance(fields, dict):
            for key in ENTERPRISE_FIELD_KEYS:
                candidates.append(fields.get(key))
        for raw in candidates:
            if raw in (None, ""):
                continue
            normalized = normalize_enterprise_value(raw)
            if normalized:
                values.add(normalized)
    return values


@dataclass
class HistoryHit:
    """一条可复用的历史填报命中。

    Attributes:
        history_result_id: 历史 ``ai_results.result_id``（字段留痕与溯源）。
        template_id: 历史结果所属模板 ID（同名表单跨 template_id 也算，按 name 判）。
        template_name: 模板名称（同名匹配键）。
        filled_at: 历史填写时间（ISO 字符串；JSON 快照口径 datetime 一律 isoformat）。
        values: 可复用的历史标量字段值（仅 ``sections[].fields``，**不含表格行**）。
    """

    history_result_id: str
    template_id: Optional[str]
    template_name: str
    filled_at: str
    values: dict[str, Any] = field(default_factory=dict)


def _filled_scalar_values(content: Any) -> dict[str, Any]:
    """从历史 filled_data 提取标量字段值（仅 ``sections[].fields``，排除表格行）。"""
    values: dict[str, Any] = {}
    for section in (content or {}).get("sections") or []:
        if not isinstance(section, dict):
            continue
        for key, value in (section.get("fields") or {}).items():
            if value not in (None, ""):
                values[str(key)] = value
    return values


def _is_same_enterprise(content: Any, enterprise_values: set[str]) -> bool:
    """历史填充内容的企业标识值与当前企业值归一化精确相等判定。"""
    if not enterprise_values:
        return False
    for key, value in _filled_scalar_values(content).items():
        if key in ENTERPRISE_FIELD_KEYS:
            if normalize_enterprise_value(value) in enterprise_values:
                return True
    return False


async def find_reusable_history(
    session: AsyncSession,
    *,
    template_names: list[str],
    enterprise_values: set[str],
    exclude_session_id: Optional[str] = None,
    tenant_id: Optional[str] = None,
    limit: Optional[int] = None,
) -> dict[str, HistoryHit]:
    """查找每个模板名最近一条「同企业」历史填报。

    查询条件：同租户（``tenant_id`` 等值 + ``apply_tenant_filter`` 双保险）、
    ``generation_type='form'``、非当前会话（``session_id != 当前``；session_id 为
    NULL 的历史行按保守口径排除）、模板 **name 相同**（同名表单跨 template_id
    也算——模板可能被重建导致 ID 变化，name 是业务层面的「同名称表单」判据）、
    按创建时间倒序。候选经企业一致性过滤后，每个模板名取最新一条。

    Args:
        template_names: 本批次模板名称清单（去重由调用方/内部处理）。
        enterprise_values: 当前企业归一化值集合（空集合直接返回空）。
        exclude_session_id: 当前会话 ID（本会话内的历史结果不参与复用，
            会话内跨表复用由 form_graph 既有链路承担）。
        tenant_id: 生效租户 ID（auth-on 时由调用方传 ``current_tenant_id()``；
            auth-off 整体直通口径下为 None，不过滤——单租户退化语义）。
        limit: 每模板最多回看的最近命中条数（缺省取
            ``HISTORY_REUSE_MAX_RECORDS``；本函数返回每名称的最优一条）。

    Returns:
        ``{模板名: HistoryHit}``（无命中/无法确认企业时为空 dict）。
    """
    from app.models import AiResult, Template  # 局部导入避免模型装载顺序耦合

    settings = get_settings()
    per_name_limit = max(int(limit or settings.history_reuse_max_records), 1)
    names = sorted({str(name) for name in (template_names or []) if str(name).strip()})
    if not names or not enterprise_values:
        return {}
    # 候选扫描上限：命中条数限制之外再留足余量（同名不同企业等被过滤的候选）
    scan_cap = max(per_name_limit * 10, _SCAN_CAP_MIN)

    stmt = (
        select(AiResult, Template)
        .join(Template, AiResult.template_id == Template.template_id)
        .where(
            AiResult.generation_type == "form",
            Template.name.in_(names),
        )
        .order_by(AiResult.created_at.desc())
        .limit(scan_cap)
    )
    if tenant_id:
        stmt = stmt.where(AiResult.tenant_id == tenant_id)
    if exclude_session_id:
        stmt = stmt.where(AiResult.session_id != exclude_session_id)
    # auth-on 双保险：与显式 tenant_id 同值等值过滤；auth-off 下为直通 no-op
    stmt = apply_tenant_filter(stmt, AiResult)

    rows = (await session.execute(stmt)).all()
    matched: dict[str, HistoryHit] = {}
    counts: dict[str, int] = {}
    for result, template in rows:
        name = str(template.name)
        if name in matched:
            continue
        if counts.get(name, 0) >= per_name_limit:
            continue  # 已回看满 N 条同名历史仍未命中企业，停止该名称的回看
        counts[name] = counts.get(name, 0) + 1
        if not _is_same_enterprise(result.content, enterprise_values):
            continue
        matched[name] = HistoryHit(
            history_result_id=str(result.result_id),
            template_id=result.template_id,
            template_name=name,
            filled_at=result.created_at.isoformat() if result.created_at else "",
            values=_filled_scalar_values(result.content),
        )
        if len(matched) == len(names):
            break
    if matched:
        logger.info(
            "history_reuse_matched | templates=%s | enterprise_values=%d",
            sorted(matched), len(enterprise_values),
        )
    return matched
