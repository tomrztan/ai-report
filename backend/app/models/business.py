# -*- coding: utf-8 -*-
"""核心业务表 ORM：detection_tasks / templates / conversations / raw_materials / split_results。

字段、约束、索引名称与 ``backend/sql/schema.sql`` 第 1~5/17 张表一一对应。
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import (
    Base,
    IdMixin,
    JSONType,
    TimestampMixin,
    check_constraint,
    index,
    json_default,
    pk_type,
)

# ---------------------------------------------------------------------------
# 1/17 detection_tasks 检测任务主表
# ---------------------------------------------------------------------------
CHECK_DT_TYPE = "detection_type IN ('commission', 'periodic', 'evaluation', 'other')"
CHECK_DT_STATUS = (
    "task_status IN ('pending', 'filled', 'reviewed', 'approved', 'rejected', 'archived')"
)


class DetectionTask(IdMixin, TimestampMixin, Base):
    """职业卫生检测任务主表（task_status 遵循 pending → filled → reviewed → approved/rejected → archived）。

    MT-B1 隔离改造：tenant_id 列（迁移 migrations_tenant.sql 2.1；nullable 无 DEFAULT，
    平台上下文禁止静默兜底 default，写路径经 app/core/tenant.py::tenant_values 注入）。
    其余模块批次 2 跟进。
    """

    __tablename__ = "detection_tasks"
    __table_args__ = (
        check_constraint("ck_detection_tasks_detection_type", CHECK_DT_TYPE),
        check_constraint("ck_detection_tasks_task_status", CHECK_DT_STATUS),
        index("idx_detection_tasks_client_name", "client_name"),
        index("idx_detection_tasks_task_status", "task_status"),
        index("idx_detection_tasks_created_at", "created_at"),
        # 迁移 migrations_tenant.sql：隔离查询一律以 tenant_id 前缀等值过滤
        Index("idx_detection_tasks_tenant", "tenant_id", "task_id"),
        Index("idx_detection_tasks_tenant_status", "tenant_id", "task_status"),
    )

    task_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    task_no: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    client_name: Mapped[str] = mapped_column(String(256), nullable=False)
    detection_type: Mapped[str] = mapped_column(String(32), nullable=False, default="commission")
    industry_type: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    process_desc: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    task_status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    creator_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)

    materials: Mapped[list["RawMaterial"]] = relationship(
        back_populates="detection_task", passive_deletes=True
    )


# ---------------------------------------------------------------------------
# 2/17 templates 表单/报告模板表
# ---------------------------------------------------------------------------
class Template(IdMixin, TimestampMixin, Base):
    """GBZ 331 / 国家专项 / 自定义模板定义；schema_json 为模板精准填报的唯一契约。

    MT-B1 隔离改造（MT-04 混合归属）：tenant_id NULL = 平台内置共享模板（GBZ 331 种子，
    租户可消费）；非空 = 租户自定义模板。其余模块批次 2 跟进。
    """

    __tablename__ = "templates"
    __table_args__ = (
        check_constraint(
            "ck_templates_standard_type", "standard_type IN ('gbz331', 'national_special', 'custom')"
        ),
        index("idx_templates_standard_type", "standard_type"),
        index("idx_templates_is_public", "is_public"),
        index("idx_templates_name", "name"),
        Index("idx_templates_tenant", "tenant_id", "template_id"),
    )

    template_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    standard_type: Mapped[str] = mapped_column(String(32), nullable=False)
    category: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    schema_json: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    file_path: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    is_public: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)

    rules: Mapped[list["CustomRule"]] = relationship(
        back_populates="template", passive_deletes=True
    )


# ---------------------------------------------------------------------------
# 3/17 conversations Agent 对话会话表
# ---------------------------------------------------------------------------
class Conversation(IdMixin, TimestampMixin, Base):
    """Agent 对话会话：完整对话历史与上下文（含 LangGraph 检查点）。

    MT-B1 隔离改造：tenant_id 归属发起用户所在租户。其余模块批次 2 跟进。
    """

    __tablename__ = "conversations"
    __table_args__ = (
        check_constraint("ck_conversations_status", "status IN ('active', 'closed', 'archived')"),
        index("idx_conversations_user_id", "user_id"),
        index("idx_conversations_template_id", "template_id"),
        index("idx_conversations_task_id", "task_id"),
        index("idx_conversations_status", "status"),
        index("idx_conversations_created_at", "created_at"),
        Index("idx_conversations_tenant", "tenant_id", "session_id"),
    )

    session_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    title: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    template_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("templates.template_id", ondelete="SET NULL", name="fk_conversations_template_id"),
        nullable=True,
    )
    task_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("detection_tasks.task_id", ondelete="SET NULL", name="fk_conversations_task_id"),
        nullable=True,
    )
    messages: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONType, nullable=False, default=list, server_default=json_default("[]")
    )
    context: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict, server_default=json_default("{}")
    )
    thinking_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")


# ---------------------------------------------------------------------------
# 4/17 raw_materials 原始资料表
# ---------------------------------------------------------------------------
class RawMaterial(IdMixin, Base):
    """用户上传的原始资料（单次 ≤10 文件），状态机 uploaded → parsing → parsed/failed。

    MT-B1 隔离改造：tenant_id 随任务/会话归属（显式落列保证隔离查询不依赖多表 join）。
    其余模块批次 2 跟进。
    """

    __tablename__ = "raw_materials"
    __table_args__ = (
        check_constraint(
            "ck_raw_materials_file_type",
            "file_type IN ('pdf', 'word', 'excel', 'image', 'audio', 'video', 'other')",
        ),
        check_constraint(
            "ck_raw_materials_processing_status",
            "processing_status IN ('uploaded', 'parsing', 'parsed', 'failed')",
        ),
        check_constraint("ck_raw_materials_file_size", "file_size >= 0"),
        index("idx_raw_materials_task_id", "task_id"),
        index("idx_raw_materials_session_id", "session_id"),
        index("idx_raw_materials_processing_status", "processing_status"),
        index("idx_raw_materials_uploaded_at", "uploaded_at"),
        Index("idx_raw_materials_tenant", "tenant_id", "material_id"),
    )

    material_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    task_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("detection_tasks.task_id", ondelete="CASCADE", name="fk_raw_materials_task_id"),
        nullable=True,
    )
    session_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("conversations.session_id", ondelete="SET NULL", name="fk_raw_materials_session_id"),
        nullable=True,
    )
    filename: Mapped[str] = mapped_column(String(512), nullable=False)
    file_type: Mapped[str] = mapped_column(String(32), nullable=False)
    file_size: Mapped[int] = mapped_column(pk_type, nullable=False, default=0)
    file_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    processing_status: Mapped[str] = mapped_column(String(16), nullable=False, default="uploaded")
    parsed_content: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    uploaded_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    detection_task: Mapped[Optional[DetectionTask]] = relationship(
        back_populates="materials", viewonly=True
    )
    splits: Mapped[list["SplitResult"]] = relationship(
        back_populates="material", cascade="all, delete-orphan", passive_deletes=True
    )


# ---------------------------------------------------------------------------
# 5/17 split_results 资料智能拆分结果表
# ---------------------------------------------------------------------------
class SplitResult(IdMixin, Base):
    """资料智能拆分后的结构化内容片段（field_mapping 的数据来源）。

    MT-B1 隔离改造：tenant_id 随 raw_materials 归属（显式落列）。
    其余模块批次 2 跟进。
    """

    __tablename__ = "split_results"
    __table_args__ = (
        check_constraint(
            "ck_split_results_content_type",
            "content_type IN ('text', 'table', 'image', 'audio', 'video', 'key_value', 'section')",
        ),
        index("idx_split_results_material_id", "material_id"),
        index("idx_split_results_content_type", "content_type"),
        Index("idx_split_results_tenant", "tenant_id", "material_id"),
    )

    split_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    material_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("raw_materials.material_id", ondelete="CASCADE", name="fk_split_results_material_id"),
        nullable=False,
    )
    content_type: Mapped[str] = mapped_column(String(16), nullable=False)
    content_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    metadata_: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONType, nullable=False, default=dict, server_default=json_default("{}")
    )
    page_no: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    material: Mapped[RawMaterial] = relationship(back_populates="splits")


# ---------------------------------------------------------------------------
# 9/17 custom_rules 模板自定义校验规则表
# ---------------------------------------------------------------------------
class CustomRule(IdMixin, Base):
    """模板自定义校验规则：validation 阶段与模板 Schema 校验共同把关填充结果。

    MT-B2 隔离改造：自定义校验规则为创建租户私有（挂平台内置模板的规则仍属创建租户）。
    """

    __tablename__ = "custom_rules"
    __table_args__ = (
        check_constraint("ck_custom_rules_severity", "severity IN ('error', 'warning', 'info')"),
        index("idx_custom_rules_template_id", "template_id"),
        index("idx_custom_rules_is_active", "is_active"),
        Index("idx_custom_rules_tenant", "tenant_id", "template_id"),
    )

    rule_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # MT-B2：所属租户（迁移 migrations_tenant.sql 2.1；校验热路径 (tenant_id, template_id)）
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    template_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("templates.template_id", ondelete="CASCADE", name="fk_custom_rules_template_id"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    expression: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="error")
    message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    template: Mapped[Template] = relationship(back_populates="rules", viewonly=True)


# 说明：raw_materials / split_results / custom_rules 无 updated_at，故未混入 TimestampMixin
_ = (date,)
