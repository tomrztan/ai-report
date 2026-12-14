# -*- coding: utf-8 -*-
"""AgentTeams 团队配置运行时消费服务（架构审计 A4）。

背景：``agent_teams`` 表此前为**只写配置**——唯一写点 ``seeds/runner.py``，
全仓无读点，Manager/TeamAdmin 无运行时载体。本服务把团队配置接入真实运行时
消费（不重造四级动态编排引擎——那是过度工程；让团队配置真实影响运行时行为
并留下消费证据）。

字段 → 语义映射（复用既有 JSONB 字段，不加列、不出迁移 SQL）：

- ``workers[].enabled``（bool，缺省 True）→ False 时该 worker 承载的意图
  （:data:`GENERATION_TYPE_WORKER` 映射）不再作为 TeamLeader 意图路由候选；
  被禁用意图按既有降级语义回退 ``config.intent_fallback``（默认 ``other``，
  走知识问答快速通道），WARNING 留痕；
- ``workers[].provider``（可选 str）→ 该 worker 的 LLM 调用 provider 覆盖
  （经既有 ``llm_provider_selected`` state 通道下发；用户显式指定优先）；
- ``config.leader_provider``（可选 str）→ TeamLeader 意图识别 / 分歧仲裁
  调用的 provider（同样用户显式指定优先）；
- ``config.intent_fallback``（可选 str，默认 ``other``）→ 被禁用意图的回退
  generation_type（必须为合法 GenerationType 且自身未被禁用，否则回退
  ``other``——``other`` 不绑定专属 worker，恒可用，保证回退目标安全）；
- ``config.degrade_to_single_agent``（既有字段）：本轮不消费，留待编排层。

租户口径（红线）：``agent_teams`` 在 MT-B1 **平台共享只读白名单**（与
standards / standard_limits / archive_checklist_items 同列），表结构无
``tenant_id`` 列（schema.sql:640，表达「全租户共享同一份全局团队配置」）——
读取不加租户过滤（对齐 compliance_service 读 ArchiveChecklistItem /
standard_compare_service 读 StandardLimit 的白名单口径）；``apply_tenant_filter``
对该表会因缺 tenant_id 列抛 TenantContextError，故不适用。

开关：``AGENT_TEAM_CONFIG_ENABLED``（默认 false，加法行为新增、灰度可先关）。
关闭时本服务不被调用，意图路由行为与现状逐字节一致；配置缺失 / 解析失败 /
查询异常一律返回 None（WARNING 不阻断），调用方降级为现状路径。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import AgentRole, GenerationType
from app.models import AgentTeam
from app.utils.logging import get_logger

logger = get_logger(__name__)

#: 默认回退意图（知识问答快速通道承载，不依赖任何可禁用 worker）
FALLBACK_GENERATION_TYPE = GenerationType.OTHER.value

#: generation_type → 承载 worker（与 ``team_leader._route_worker`` 对齐）。
#: ``other``（知识问答）不绑定专属 worker，不受禁用约束——保证「被禁用意图
#: 回退」这一降级语义本身恒可用。
GENERATION_TYPE_WORKER: dict[str, str] = {
    GenerationType.REPORT.value: AgentRole.REPORT_GENERATOR.value,
    GenerationType.FORM.value: AgentRole.FORM_FILLER.value,
    GenerationType.DETECTION_SCHEME.value: AgentRole.FORM_FILLER.value,
    GenerationType.ITEM_RECOMMEND.value: AgentRole.FORM_FILLER.value,
    GenerationType.SAMPLING_METHOD.value: AgentRole.FORM_FILLER.value,
    GenerationType.RESULT_EVALUATION.value: AgentRole.FORM_FILLER.value,
    GenerationType.DATA_ANALYSIS.value: AgentRole.FORM_FILLER.value,
    GenerationType.STANDARD_COMPARE.value: AgentRole.FORM_FILLER.value,
}


@dataclass
class TeamRuntimeConfig:
    """生效团队配置的运行时归一化视图（只含可消费增量，字段语义见模块 docstring）。"""

    team_id: str
    team_name: str
    #: ``workers[].enabled=False`` 的 role 集合
    disabled_workers: frozenset[str] = frozenset()
    #: role → provider（仅非空 ``workers[].provider`` 收录）
    worker_provider: dict[str, str] = field(default_factory=dict)
    #: ``config.leader_provider``（TeamLeader 意图识别/仲裁 provider 覆盖）
    leader_provider: Optional[str] = None
    #: 被禁用意图的回退 generation_type（恒为合法且未被禁用的值）
    intent_fallback: str = FALLBACK_GENERATION_TYPE
    #: 是否显式配置了 intent_fallback（用于判断「是否有可留痕的消费增量」）
    explicit_fallback: bool = False

    def has_effect(self) -> bool:
        """配置是否存在可观测的运行时增量（决定是否记录 team_config_apply 思考步骤）。"""
        return bool(
            self.disabled_workers or self.worker_provider
            or self.leader_provider or self.explicit_fallback
        )


def disabled_generation_types(cfg: TeamRuntimeConfig) -> frozenset[str]:
    """被禁用 worker 承载的 generation_type 集合（意图路由候选收窄口径）。"""
    return frozenset(
        generation_type
        for generation_type, worker in GENERATION_TYPE_WORKER.items()
        if worker in cfg.disabled_workers
    )


def narrow_generation_type(
    cfg: TeamRuntimeConfig, generation_type: str
) -> tuple[str, Optional[str]]:
    """意图路由约束（消费点一）：被禁用意图回退既有降级语义。

    Returns:
        ``(final_type, demoted_from)``——未触发约束时 ``demoted_from`` 为 None
        （现状路径零变化）；触发时返回回退意图与被降级的原意图（供 WARNING 与
        思考链 ``team_config_apply`` 留痕）。
    """
    if generation_type not in disabled_generation_types(cfg):
        return generation_type, None
    fallback = cfg.intent_fallback
    if fallback in disabled_generation_types(cfg):
        # 回退目标自身被禁（如 intent_fallback=form 且 form_filler 禁用）：
        # 收敛到恒可用的知识问答，避免「禁了 report 回退到另一个禁用意图」死循环
        fallback = FALLBACK_GENERATION_TYPE
    return fallback, generation_type


def worker_provider_for(cfg: TeamRuntimeConfig, generation_type: str) -> Optional[str]:
    """消费点二：指定意图对应 worker 的 provider 路由覆盖（无配置返回 None）。"""
    worker = GENERATION_TYPE_WORKER.get(generation_type)
    if worker is None:
        return None
    return cfg.worker_provider.get(worker)


def _clean_str(value: Any) -> Optional[str]:
    """字符串字段清洗：仅接受非空 str（int 等其他类型视为配置错误，返回 None）。"""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def _parse_team_row(row: AgentTeam) -> Optional[TeamRuntimeConfig]:
    """把 agent_teams 行归一化为运行时配置（脏数据逐项容忍，不抛异常）。"""
    disabled: set[str] = set()
    provider_map: dict[str, str] = {}
    for item in row.workers or []:
        if not isinstance(item, dict):
            continue
        role = _clean_str(item.get("role"))
        if not role:
            continue
        # enabled 缺省视为启用（种子历史行无该字段时与现状一致）
        if item.get("enabled") is False:
            disabled.add(role)
        provider = _clean_str(item.get("provider"))
        if provider:
            provider_map[role] = provider
    config = row.config or {}
    if not isinstance(config, dict):
        config = {}
    leader_provider = _clean_str(config.get("leader_provider"))
    fallback = _clean_str(config.get("intent_fallback"))
    explicit_fallback = bool(fallback)
    valid_types = {item.value for item in GenerationType}
    if fallback not in valid_types:
        fallback = FALLBACK_GENERATION_TYPE
    return TeamRuntimeConfig(
        team_id=str(row.team_id or ""),
        team_name=str(row.team_name or ""),
        disabled_workers=frozenset(disabled),
        worker_provider=provider_map,
        leader_provider=leader_provider,
        intent_fallback=fallback,
        explicit_fallback=explicit_fallback,
    )


async def load_team_runtime_config(session: AsyncSession) -> Optional[TeamRuntimeConfig]:
    """读取生效团队配置（首条 ``is_active=True`` 行；共享只读白名单口径）。

    ``agent_teams`` 无 ``tenant_id`` 列（MT-B1 平台共享白名单，全租户共享同一份
    全局配置），读取不加租户过滤——与 compliance_service 读 ArchiveChecklistItem
    等白名单表同口径。配置缺失 / 查询异常 / 解析失败一律返回 None 并 WARNING
    （不阻断主链路），调用方（team_leader）降级为现状路径——意图路由行为与
    开关关闭态一致。
    """
    logger.debug("load_team_runtime_config_enter")
    try:
        stmt = (
            select(AgentTeam)
            .where(AgentTeam.is_active.is_(True))
            .order_by(AgentTeam.id.asc())
            .limit(1)
        )
        row = (await session.execute(stmt)).scalar_one_or_none()
    except Exception as exc:  # noqa: BLE001 - 配置读取失败降级现状（WARNING 不阻断）
        logger.warning("team_config_query_failed | error=%s", exc)
        return None
    if row is None:
        logger.debug("team_config_missing | fallback=current_behavior")
        return None
    try:
        cfg = _parse_team_row(row)
    except Exception as exc:  # noqa: BLE001 - 解析失败降级现状（WARNING 不阻断）
        logger.warning("team_config_parse_failed | team_id=%s | error=%s", row.team_id, exc)
        return None
    logger.info(
        "team_config_loaded | team=%s | disabled=%s | providers=%s | leader_provider=%s",
        cfg.team_name, sorted(cfg.disabled_workers),
        sorted(cfg.worker_provider), cfg.leader_provider,
    )
    return cfg
