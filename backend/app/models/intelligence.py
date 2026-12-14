# -*- coding: utf-8 -*-
"""AI 生成与编排相关表 ORM：ai_results / prompts / prompt_versions / prompt_loads /
thinking_records / agent_teams。

字段、约束、索引名称与 ``backend/sql/schema.sql`` 第 8/11~15/17 张表一一对应。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, IdMixin, JSONType, TimestampMixin, check_constraint, index, json_default

CHECK_GENERATION_TYPE = (
    "generation_type IN ('form', 'report', 'detection_scheme', 'item_recommend', "
    "'sampling_method', 'result_evaluation', 'data_analysis', 'standard_compare', 'other')"
)
CHECK_STEP_PHASE = (
    "step_phase IN ('intent_recognition', 'template_matching', 'knowledge_retrieval', "
    "'field_mapping', 'data_filling', 'validation', 'generation', 'other')"
)
CHECK_THINKING_STATUS = "status IN ('running', 'completed', 'failed')"


# ---------------------------------------------------------------------------
# 8/17 ai_results AI 生成结果表（审核对象：/api/audits/{audit_id} 即 result_id）
# ---------------------------------------------------------------------------
class AiResult(IdMixin, TimestampMixin, Base):
    """Agent 生成的表单/报告/方案结果及置信度评估。

    MT-B1 隔离改造：tenant_id 经会话/任务归属（显式落列）。其余模块批次 2 跟进。
    """

    __tablename__ = "ai_results"
    __table_args__ = (
        check_constraint("ck_ai_results_generation_type", CHECK_GENERATION_TYPE),
        check_constraint("ck_ai_results_confidence_score", "confidence_score >= 0 AND confidence_score <= 1"),
        check_constraint(
            "ck_ai_results_review_strategy",
            "review_strategy IN ('auto_approve', 'sampling_review', 'manual_review')",
        ),
        check_constraint(
            "ck_ai_results_review_status",
            "review_status IN ('pending', 'auto_approved', 'approved', 'rejected')",
        ),
        index("idx_ai_results_task_id", "task_id"),
        index("idx_ai_results_generation_type", "generation_type"),
        index("idx_ai_results_confidence_score", "confidence_score"),
        index("idx_ai_results_review_status", "review_status"),
        index("idx_ai_results_trace_id", "trace_id"),
        index("idx_ai_results_session_id", "session_id"),
        index("idx_ai_results_created_at", "created_at"),
        Index("idx_ai_results_tenant", "tenant_id", "result_id"),
        Index("idx_ai_results_tenant_session", "tenant_id", "session_id"),
    )

    result_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    task_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("detection_tasks.task_id", ondelete="SET NULL", name="fk_ai_results_task_id"),
        nullable=True,
    )
    session_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("conversations.session_id", ondelete="SET NULL", name="fk_ai_results_session_id"),
        nullable=True,
    )
    template_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("templates.template_id", ondelete="SET NULL", name="fk_ai_results_template_id"),
        nullable=True,
    )
    generation_type: Mapped[str] = mapped_column(String(32), nullable=False)
    content: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    confidence_score: Mapped[float] = mapped_column(nullable=False, default=0.0)
    confidence_details: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict, server_default=json_default("{}")
    )
    review_strategy: Mapped[str] = mapped_column(String(16), nullable=False)
    review_status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    reviewer_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    review_comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False)

    thinking_records: Mapped[list["ThinkingRecord"]] = relationship(
        back_populates="ai_result", passive_deletes=True, viewonly=True
    )


# ---------------------------------------------------------------------------
# 11/17 prompts 提示词主表
# ---------------------------------------------------------------------------
class Prompt(IdMixin, TimestampMixin, Base):
    """提示词工程主表（Prompt 作为控制面）：content 始终等于 current_version 指向的版本内容。

    MT-B2 隔离改造（MT-04 混合归属）：tenant_id NULL = 平台内置基线（seeds 种子，
    共享只读）；非空 = 租户私有提示词；解析链「会话锁定 → 本租户最新 active →
    平台内置最新 active → 代码默认」。
    """

    __tablename__ = "prompts"
    __table_args__ = (
        index("idx_prompts_category", "category"),
        index("idx_prompts_name", "name"),
        Index("idx_prompts_tenant", "tenant_id", "prompt_id"),
    )

    prompt_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # MT-B2：归属租户（NULL = 平台内置共享只读行）
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    current_version: Mapped[str] = mapped_column(String(20), nullable=False, default="v1.0.0")
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    versions: Mapped[list["PromptVersion"]] = relationship(
        back_populates="prompt", passive_deletes=True, order_by="PromptVersion.id.desc()"
    )


# ---------------------------------------------------------------------------
# 12/17 prompt_versions 提示词版本表（版本快照不可修改，保证可回溯）
# ---------------------------------------------------------------------------
class PromptVersion(IdMixin, Base):
    """提示词版本历史：版本号 主.次.修订，每次保存自动创建新版本。"""

    __tablename__ = "prompt_versions"
    __table_args__ = (
        UniqueConstraint("prompt_id", "version", name="uq_prompt_versions_prompt_version"),
        index("idx_prompt_versions_prompt_id", "prompt_id"),
        index("idx_prompt_versions_version", "version"),
        index("idx_prompt_versions_is_active", "is_active"),
        Index("idx_prompt_versions_tenant", "tenant_id", "prompt_id"),
    )

    version_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # MT-B2：随父提示词归属（内置基线版本 NULL / 租户提示词版本落租户）
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    prompt_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("prompts.prompt_id", ondelete="CASCADE", name="fk_prompt_versions_prompt_id"),
        nullable=False,
    )
    version: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    changelog: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    prompt: Mapped[Prompt] = relationship(back_populates="versions", viewonly=True)


# ---------------------------------------------------------------------------
# 13/17 prompt_loads 提示词加载记录表（released_at 为空即锁定中）
# ---------------------------------------------------------------------------
class PromptLoad(IdMixin, Base):
    """提示词加载到会话的记录：加载即锁定该版本，会话期间不变。

    MT-B2 隔离改造：归属随会话所在租户（加载/解析热路径按 (tenant_id, session_id)）。
    """

    __tablename__ = "prompt_loads"
    __table_args__ = (
        index("idx_prompt_loads_prompt_id", "prompt_id"),
        index("idx_prompt_loads_session_id", "session_id"),
        index("idx_prompt_loads_loaded_at", "loaded_at"),
        Index("idx_prompt_loads_tenant", "tenant_id", "session_id"),
    )

    load_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # MT-B2：会话归属租户
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    prompt_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("prompts.prompt_id", ondelete="CASCADE", name="fk_prompt_loads_prompt_id"),
        nullable=False,
    )
    version_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("prompt_versions.version_id", ondelete="CASCADE", name="fk_prompt_loads_version_id"),
        nullable=False,
    )
    session_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("conversations.session_id", ondelete="CASCADE", name="fk_prompt_loads_session_id"),
        nullable=False,
    )
    loaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    released_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


# ---------------------------------------------------------------------------
# 14/17 thinking_records 思考过程记录表（AG-03/AG-04，亦是 /api/logs/agent 数据源）
# ---------------------------------------------------------------------------
class ThinkingRecord(IdMixin, Base):
    """Agent 思考过程分步记录（thinking_enabled=true 时写入；亦是 Agent 调用日志载体）。

    MT-B2 隔离改造：归属随会话所在租户（日志按 (tenant_id, session_id) 隔离）。
    """

    __tablename__ = "thinking_records"
    __table_args__ = (
        check_constraint("ck_thinking_records_step_phase", CHECK_STEP_PHASE),
        check_constraint("ck_thinking_records_status", CHECK_THINKING_STATUS),
        index("idx_thinking_records_session_id", "session_id"),
        index("idx_thinking_records_step_phase", "step_phase"),
        index("idx_thinking_records_trace_id", "trace_id"),
        index("idx_thinking_records_created_at", "created_at"),
        index("idx_thinking_records_session_step_seq", "session_id", "step_seq"),
        Index("idx_thinking_records_tenant", "tenant_id", "session_id"),
    )

    record_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # MT-B2：会话归属租户（日志租户过滤前置列）
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    session_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("conversations.session_id", ondelete="CASCADE", name="fk_thinking_records_session_id"),
        nullable=False,
    )
    result_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("ai_results.result_id", ondelete="SET NULL", name="fk_thinking_records_result_id"),
        nullable=True,
    )
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    step_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    step_phase: Mapped[str] = mapped_column(String(32), nullable=False)
    step_content: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    detail: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    metadata_: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONType, nullable=False, default=dict, server_default=json_default("{}")
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="completed")
    duration_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    ai_result: Mapped[Optional[AiResult]] = relationship(
        back_populates="thinking_records", viewonly=True
    )


# ---------------------------------------------------------------------------
# 15/17 agent_teams Agent 团队表
# ---------------------------------------------------------------------------
class AgentTeam(IdMixin, TimestampMixin, Base):
    """多 Agent 协同团队配置（AgentTeams：Manager → TeamAdmin → TeamLeader → Workers）。"""

    __tablename__ = "agent_teams"
    __table_args__ = (
        index("idx_agent_teams_team_name", "team_name"),
        index("idx_agent_teams_is_active", "is_active"),
    )

    team_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    team_name: Mapped[str] = mapped_column(String(128), nullable=False)
    leader_agent_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    workers: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONType, nullable=False, default=list, server_default=json_default("[]")
    )
    config: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict, server_default=json_default("{}")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
