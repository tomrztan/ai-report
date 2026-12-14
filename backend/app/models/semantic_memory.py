# -*- coding: utf-8 -*-
"""语义坐标系与上下文记忆管理 ORM（智能体架构对齐阶段 2，schema.sql 32~37 表）。

语义坐标系（第 4 层数据与知识层 · 业务语义仓库）：
- ``semantic_terms``：领域语义条目（职业卫生/大气环境专业术语的语义解析）；
- ``semantic_form_profiles``：模板表单语义（场景/用途/检索关键词，每模板一条）；
- ``semantic_field_rules``：模板字段填写规则（含额外精确匹配别名 match_terms）；
- ``semantic_form_relations``：表单间关联关系（与 GBZ 331 内置图谱常量合并生效）。

上下文记忆（第 4 层数据与知识层 · 用户上下文记忆）：
- ``memory_interactions``：跨会话历史交互记录摘要（finalize 节点自动写入）；
- ``memory_task_states``：当前任务状态（user_id + scope 唯一）。

运行时（填报/生成链路）只消费 ``status='confirmed'`` 条目；``draft`` 仅供维护界面预览。
字段、约束、索引名称与 ``backend/sql/schema.sql`` 第 32~37 张表一一对应。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, JSONType, TimestampMixin, check_constraint, index, json_default

CHECK_SEMANTIC_STATUS = "status IN ('draft', 'confirmed', 'disabled')"
CHECK_SEMANTIC_DOMAIN = "domain IN ('occupational_hygiene', 'atmospheric_env', 'general')"
CHECK_SEMANTIC_REL_TYPE = "rel_type IN ('DEPENDS_ON', 'SUMMARIZES', 'REFERENCES')"
CHECK_MEMORY_OUTCOME = "outcome IN ('success', 'failed')"


# ---------------------------------------------------------------------------
# 32 semantic_terms 领域语义条目表
# ---------------------------------------------------------------------------
class SemanticTerm(IdMixin, TimestampMixin, Base):
    """领域专业术语的语义解析条目（语义坐标系 · 领域词汇层）。

    运行时用途：① term/aliases 参与提示词语义解析（术语出现在资料/用户输入时，
    定义注入抽取上下文）；② 嵌入向量知识库（``sem_coord_terms`` 集合）供语义检索。

    MT-B2 隔离改造（混合归属）：tenant_id NULL = 平台内置种子（共享只读）；
    非空 = 租户私有语义条目。唯一约束拆分为部分唯一索引（平台/租户两轴，
    与迁移 migrations_tenant.sql 第三部分一致）。
    """

    __tablename__ = "semantic_terms"
    __table_args__ = (
        check_constraint("ck_semantic_terms_domain", CHECK_SEMANTIC_DOMAIN),
        check_constraint("ck_semantic_terms_status", CHECK_SEMANTIC_STATUS),
        Index(
            "uq_semantic_terms_domain_term_platform",
            "domain", "term",
            unique=True,
            sqlite_where=text("tenant_id IS NULL"),
            postgresql_where=text("tenant_id IS NULL"),
        ),
        Index(
            "uq_semantic_terms_domain_term_tenant",
            "tenant_id", "domain", "term",
            unique=True,
            sqlite_where=text("tenant_id IS NOT NULL"),
            postgresql_where=text("tenant_id IS NOT NULL"),
        ),
        index("idx_semantic_terms_domain", "domain"),
        index("idx_semantic_terms_status", "status"),
        Index("idx_semantic_terms_tenant", "tenant_id", "term_id"),
    )

    term_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # MT-B2：NULL = 平台内置共享只读行 / 非空 = 租户私有
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    domain: Mapped[str] = mapped_column(String(32), nullable=False)
    term: Mapped[str] = mapped_column(String(128), nullable=False)
    aliases: Mapped[list[str]] = mapped_column(
        JSONType, nullable=False, default=list, server_default=json_default("[]")
    )
    definition: Mapped[str] = mapped_column(Text, nullable=False)
    usage_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    match_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    embedded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


# ---------------------------------------------------------------------------
# 33 semantic_form_profiles 模板表单语义表
# ---------------------------------------------------------------------------
class SemanticFormProfile(IdMixin, TimestampMixin, Base):
    """模板表单的场景与用途语义（每模板一条，upsert）。

    运行时用途：填报/生成时把「该表单的业务场景与用途」注入 LLM 抽取提示词，
    使模型理解整表语境（如 C.1 是用人单位基础信息调查，值多来自企业资质材料）。

    MT-B2 隔离改造（混合归属）：平台内置种子 NULL / 租户私有非空；
    每模板唯一性按平台/租户两轴拆分部分唯一索引。
    """

    __tablename__ = "semantic_form_profiles"
    __table_args__ = (
        check_constraint("ck_semantic_form_profiles_status", CHECK_SEMANTIC_STATUS),
        Index(
            "uq_semantic_form_profiles_platform",
            "template_id",
            unique=True,
            sqlite_where=text("tenant_id IS NULL"),
            postgresql_where=text("tenant_id IS NULL"),
        ),
        Index(
            "uq_semantic_form_profiles_tenant",
            "tenant_id", "template_id",
            unique=True,
            sqlite_where=text("tenant_id IS NOT NULL"),
            postgresql_where=text("tenant_id IS NOT NULL"),
        ),
        index("idx_semantic_form_profiles_status", "status"),
        Index("idx_semantic_form_profiles_tenant", "tenant_id", "template_id"),
    )

    profile_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # MT-B2：NULL = 平台内置共享只读行 / 非空 = 租户私有
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    template_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("templates.template_id", ondelete="CASCADE", name="fk_semantic_form_profiles_template_id"),
        nullable=False,
    )
    scenario: Mapped[str] = mapped_column(Text, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    keywords: Mapped[list[str]] = mapped_column(
        JSONType, nullable=False, default=list, server_default=json_default("[]")
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    embedded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


# ---------------------------------------------------------------------------
# 34 semantic_field_rules 模板字段填写规则表
# ---------------------------------------------------------------------------
class SemanticFieldRule(IdMixin, TimestampMixin, Base):
    """模板字段的填写规则（语义坐标系 · 字段规则层，每模板每字段一条）。

    运行时用途（核心，减少概率性）：
    - ``match_terms`` 作为该字段的**额外精确匹配别名**并入
      ``key_values_to_structured`` 白名单——资料键值精确命中即直接填写
      （structured 路径，置信 1.0，≥0.95 阈值语义）；
    - ``rule_text``/``examples``/``unit`` 对规则未命中的字段扩充 LLM 抽取提示词
      （语义置信度低于阈值 → 提示词发送大模型填报）；
    - ``match_count`` 统计直接填写命中次数（维护界面可观测命中热度）。

    MT-B2 隔离改造（混合归属）：平台内置种子 NULL / 租户私有非空；
    每模板每字段唯一性按平台/租户两轴拆分部分唯一索引。
    """

    __tablename__ = "semantic_field_rules"
    __table_args__ = (
        check_constraint("ck_semantic_field_rules_status", CHECK_SEMANTIC_STATUS),
        Index(
            "uq_semantic_field_rules_platform",
            "template_id", "field_key",
            unique=True,
            sqlite_where=text("tenant_id IS NULL"),
            postgresql_where=text("tenant_id IS NULL"),
        ),
        Index(
            "uq_semantic_field_rules_tenant",
            "tenant_id", "template_id", "field_key",
            unique=True,
            sqlite_where=text("tenant_id IS NOT NULL"),
            postgresql_where=text("tenant_id IS NOT NULL"),
        ),
        index("idx_semantic_field_rules_template_id", "template_id"),
        index("idx_semantic_field_rules_status", "status"),
        Index("idx_semantic_field_rules_tenant", "tenant_id", "template_id"),
    )

    rule_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # MT-B2：NULL = 平台内置共享只读行 / 非空 = 租户私有
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    template_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("templates.template_id", ondelete="CASCADE", name="fk_semantic_field_rules_template_id"),
        nullable=False,
    )
    field_key: Mapped[str] = mapped_column(String(128), nullable=False)
    field_label: Mapped[str] = mapped_column(String(256), nullable=False)
    rule_text: Mapped[str] = mapped_column(Text, nullable=False)
    examples: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    unit: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    match_terms: Mapped[list[str]] = mapped_column(
        JSONType, nullable=False, default=list, server_default=json_default("[]")
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    match_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    embedded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


# ---------------------------------------------------------------------------
# 35 semantic_form_relations 表单关联关系表
# ---------------------------------------------------------------------------
class SemanticFormRelation(IdMixin, TimestampMixin, Base):
    """用户维护的表单间关联关系（与 form_graph_service 内置 GBZ 331 常量合并生效）。

    运行时用途：``upstream_form_nos_with_custom`` 合并查询（跨表字段复用）；
    confirmed 关系经 ``sync_relations`` MERGE 进 Neo4j（``Form`` 节点 + ``RELATES`` 边）。

    MT-B2 隔离改造（混合归属）：平台内置种子 NULL / 租户私有非空；
    三元组唯一性按平台/租户两轴拆分部分唯一索引（租户轴含 tenant_id 前缀）。
    """

    __tablename__ = "semantic_form_relations"
    __table_args__ = (
        check_constraint("ck_semantic_form_relations_rel_type", CHECK_SEMANTIC_REL_TYPE),
        check_constraint("ck_semantic_form_relations_status", CHECK_SEMANTIC_STATUS),
        Index(
            "uq_semantic_form_relations_platform",
            "source_form_no", "target_form_no", "rel_type",
            unique=True,
            sqlite_where=text("tenant_id IS NULL"),
            postgresql_where=text("tenant_id IS NULL"),
        ),
        Index(
            "uq_semantic_form_relations_tenant",
            "tenant_id", "source_form_no", "target_form_no", "rel_type",
            unique=True,
            sqlite_where=text("tenant_id IS NOT NULL"),
            postgresql_where=text("tenant_id IS NOT NULL"),
        ),
        index("idx_semantic_form_relations_source", "source_form_no"),
        index("idx_semantic_form_relations_target", "target_form_no"),
        index("idx_semantic_form_relations_status", "status"),
        Index("idx_semantic_form_relations_tenant", "tenant_id", "source_form_no"),
    )

    relation_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # MT-B2：NULL = 平台内置共享只读行 / 非空 = 租户私有
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    source_form_no: Mapped[str] = mapped_column(String(32), nullable=False)
    target_form_no: Mapped[str] = mapped_column(String(32), nullable=False)
    rel_type: Mapped[str] = mapped_column(String(32), nullable=False, default="DEPENDS_ON")
    rationale: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")


# ---------------------------------------------------------------------------
# 36 memory_interactions 历史交互记录摘要表
# ---------------------------------------------------------------------------
class MemoryInteraction(IdMixin, Base):
    """跨会话历史交互记录摘要（finalize 节点自动写入，observe 阶段回读注入）。

    MT-B2 隔离改造：记忆摘要按租户隔离（observe 加载热路径 (tenant_id, user_id)）。
    """

    __tablename__ = "memory_interactions"
    __table_args__ = (
        check_constraint("ck_memory_interactions_outcome", CHECK_MEMORY_OUTCOME),
        index("idx_memory_interactions_user_id", "user_id"),
        index("idx_memory_interactions_session_id", "session_id"),
        index("idx_memory_interactions_created_at", "created_at"),
        Index("idx_memory_interactions_tenant", "tenant_id", "user_id"),
    )

    interaction_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # MT-B2：所属租户（迁移 migrations_tenant.sql 2.1）
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    session_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)
    summary: Mapped[str] = mapped_column(String(512), nullable=False)
    generation_type: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    template_ids: Mapped[list[str]] = mapped_column(
        JSONType, nullable=False, default=list, server_default=json_default("[]")
    )
    outcome: Mapped[str] = mapped_column(String(16), nullable=False, default="success")
    trace_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


# ---------------------------------------------------------------------------
# 37 memory_task_states 当前任务状态表
# ---------------------------------------------------------------------------
class MemoryTaskState(IdMixin, TimestampMixin, Base):
    """当前任务状态（user_id + scope 唯一；scope=task_id 或 'chat'）。

    运行时用途：observe 阶段回读「上次进行到哪个模板/哪些字段待补」，配合用户
    「继续填/接着上次」类输入恢复执行上下文，提高填报连续性与完整率。

    MT-B2 隔离改造：任务状态按租户隔离（user_id 全局唯一故保留原唯一约束；
    加载热路径 (tenant_id, user_id)）。
    """

    __tablename__ = "memory_task_states"
    __table_args__ = (
        UniqueConstraint("user_id", "scope", name="uq_memory_task_states_user_scope"),
        index("idx_memory_task_states_user_id", "user_id"),
        Index("idx_memory_task_states_tenant", "tenant_id", "user_id"),
    )

    state_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # MT-B2：所属租户（迁移 migrations_tenant.sql 2.1）
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="chat")
    state_json: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict, server_default=json_default("{}")
    )
