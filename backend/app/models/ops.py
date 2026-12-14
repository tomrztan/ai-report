# -*- coding: utf-8 -*-
"""标注 / 运维 / 报告 / 标准表 ORM：annotation_tasks / annotations / audit_logs /
llm_api_logs / user_preferences / reports / standards。

字段、约束、索引名称与 ``backend/sql/schema.sql`` 第 6~7/10/16~19 张表一一对应。
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Optional

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, IdMixin, JSONType, TimestampMixin, check_constraint, index, json_default, pk_type

CHECK_TASK_TYPE = (
    "task_type IN ('ner', 'relation', 'classification', 'bbox', 'transcription', 'other')"
)
CHECK_ANNOTATION_TYPE = (
    "annotation_type IN ('ner', 'relation', 'classification', 'bbox', 'transcription', 'other')"
)


# ---------------------------------------------------------------------------
# 6/17 annotation_tasks 标注任务表（/api/annotations/{annotation_id} 即 annotation_task_id）
# ---------------------------------------------------------------------------
class AnnotationTask(IdMixin, Base):
    """标注任务分配与跟踪（AN-02），对接 Label Studio 项目/任务（AN-01）。

    MT-B2 隔离改造：归属随任务/资料所在租户（标注任务为租户私有工作项）。
    """

    __tablename__ = "annotation_tasks"
    __table_args__ = (
        check_constraint("ck_annotation_tasks_task_type", CHECK_TASK_TYPE),
        check_constraint(
            "ck_annotation_tasks_status",
            "status IN ('pending', 'assigned', 'in_progress', 'completed', 'reviewed', 'cancelled')",
        ),
        index("idx_annotation_tasks_material_id", "material_id"),
        index("idx_annotation_tasks_assigned_to", "assigned_to"),
        index("idx_annotation_tasks_status", "status"),
        index("idx_annotation_tasks_task_id", "task_id"),
        Index("idx_annotation_tasks_tenant", "tenant_id", "annotation_task_id"),
    )

    annotation_task_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # MT-B2：所属租户（迁移 migrations_tenant.sql 2.1）
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    material_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("raw_materials.material_id", ondelete="CASCADE", name="fk_annotation_tasks_material_id"),
        nullable=False,
    )
    task_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("detection_tasks.task_id", ondelete="SET NULL", name="fk_annotation_tasks_task_id"),
        nullable=True,
    )
    task_type: Mapped[str] = mapped_column(String(32), nullable=False)
    assigned_to: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    label_studio_project_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    label_studio_task_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    due_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    annotations: Mapped[list["Annotation"]] = relationship(
        back_populates="annotation_task_ref", passive_deletes=True, viewonly=True
    )


# ---------------------------------------------------------------------------
# 7/17 annotations 标注数据表
# ---------------------------------------------------------------------------
class Annotation(IdMixin, Base):
    """Label Studio 集成标注数据（AN-03 产出 / AN-05 导出）。

    MT-B2 隔离改造：归属随标注任务所在租户。
    """

    __tablename__ = "annotations"
    __table_args__ = (
        check_constraint("ck_annotations_annotation_type", CHECK_ANNOTATION_TYPE),
        check_constraint(
            "ck_annotations_confidence", "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)"
        ),
        check_constraint(
            "ck_annotations_review_status", "review_status IN ('pending', 'approved', 'rejected')"
        ),
        index("idx_annotations_task_id", "task_id"),
        index("idx_annotations_material_id", "material_id"),
        index("idx_annotations_annotation_task_id", "annotation_task_id"),
        index("idx_annotations_review_status", "review_status"),
        index("idx_annotations_created_at", "created_at"),
        Index("idx_annotations_tenant", "tenant_id", "annotation_id"),
    )

    annotation_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # MT-B2：所属租户（迁移 migrations_tenant.sql 2.1）
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    task_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("detection_tasks.task_id", ondelete="SET NULL", name="fk_annotations_task_id"),
        nullable=True,
    )
    material_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("raw_materials.material_id", ondelete="SET NULL", name="fk_annotations_material_id"),
        nullable=True,
    )
    annotation_task_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey(
            "annotation_tasks.annotation_task_id",
            ondelete="SET NULL",
            name="fk_annotations_annotation_task_id",
        ),
        nullable=True,
    )
    annotation_type: Mapped[str] = mapped_column(String(32), nullable=False)
    annotation_data: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    confidence: Mapped[Optional[float]] = mapped_column(nullable=True)
    label_studio_result_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    review_status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    reviewed_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    annotation_task_ref: Mapped[Optional[AnnotationTask]] = relationship(
        back_populates="annotations", viewonly=True
    )


# ---------------------------------------------------------------------------
# 10/17 user_preferences 用户偏好表
# ---------------------------------------------------------------------------
class UserPreference(IdMixin, TimestampMixin, Base):
    """用户个性化设置与记忆（默认模板、行业/工序偏好、思考开关默认值）。

    MT-B2 隔离改造：记忆/偏好按租户隔离（同 user_id 不同租户互不可见；
    加载热路径 (tenant_id, user_id)）。
    """

    __tablename__ = "user_preferences"
    __table_args__ = (
        index("idx_user_preferences_default_template", "default_template_id"),
        Index("idx_user_preferences_tenant", "tenant_id", "user_id"),
    )

    # MT-B2：所属租户（迁移 migrations_tenant.sql 2.1）
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    user_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    preferences_json: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict, server_default=json_default("{}")
    )
    default_template_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey(
            "templates.template_id", ondelete="SET NULL", name="fk_user_preferences_default_template_id"
        ),
        nullable=True,
    )


# ---------------------------------------------------------------------------
# 16/17 audit_logs 审核日志表（/api/logs/audit、/api/logs/tasks 数据源）
# ---------------------------------------------------------------------------
class AuditLog(IdMixin, Base):
    """AI 结果人工审核与置信度复核日志（CF-03 审核工作流留痕）。

    MT-B1（MT-07 跨租户审计）扩展：
    - operation 枚举新增 ``admin_cross_tenant``（超级管理员跨租户操作）与
      ``tenant_access_denied``（越权拦截留痕）——存量 PG 库需执行
      ``sql/migrations_tenant_b1_followup.sql`` 同步放宽 CHECK；
    - 新增 nullable ``details`` JSONB 列（target_tenant/action 等结构化留痕）；
    - 新增 ``tenant_id`` 列（跨租户管理操作按目标租户落列，平台自身操作 NULL）。
    """

    __tablename__ = "audit_logs"
    __table_args__ = (
        check_constraint(
            "ck_audit_logs_operation",
            "operation IN ('submit_review', 'auto_approve', 'approve', 'reject', "
            "'return', 'recheck', 'retry', 'archive', "
            "'task_create', 'task_update', 'task_delete', 'report_generate', "
            "'admin_cross_tenant', 'tenant_access_denied')",
        ),
        check_constraint(
            "ck_audit_logs_trigger_type",
            "trigger_type IN ('auto', 'manual', 'sampling', 'scheduled', 'api')",
        ),
        check_constraint("ck_audit_logs_result", "result IN ('success', 'failed', 'pending')"),
        index("idx_audit_logs_result_id", "result_id"),
        index("idx_audit_logs_trace_id", "trace_id"),
        index("idx_audit_logs_created_at", "created_at"),
        index("idx_audit_logs_operator", "operator_id"),
        Index("idx_audit_logs_tenant", "tenant_id", "trace_id"),
    )

    audit_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    details: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONType, nullable=True)
    result_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("ai_results.result_id", ondelete="SET NULL", name="fk_audit_logs_result_id"),
        nullable=True,
    )
    form_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    bill_no: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    operation: Mapped[str] = mapped_column(String(32), nullable=False)
    trigger_type: Mapped[str] = mapped_column(String(32), nullable=False, default="manual")
    operator_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    result: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    error_message: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    duration_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


# ---------------------------------------------------------------------------
# 17/17 llm_api_logs LLM 调用日志表
# ---------------------------------------------------------------------------
class LlmApiLog(IdMixin, Base):
    """LLM API 调用全链路日志（每次调用必写；请求脱敏、响应截断）。

    MT-B2 隔离改造：tenant_id 由调用侧经 trace 上下文落列（auth-on 时租户用户
    仅见本租户调用日志；平台上下文看全量——最小语义见 log_service 注释）。
    """

    __tablename__ = "llm_api_logs"
    __table_args__ = (
        index("idx_llm_api_logs_trace_id", "trace_id"),
        index("idx_llm_api_logs_model", "model"),
        index("idx_llm_api_logs_biz_success", "biz_success"),
        index("idx_llm_api_logs_created_at", "created_at"),
        Index("idx_llm_api_logs_tenant", "tenant_id", "trace_id"),
    )

    log_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # MT-B2：所属租户（迁移 migrations_tenant.sql 2.1）
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    endpoint: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    request_payload: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONType, nullable=True)
    response_payload: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONType, nullable=True)
    duration_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    token_usage: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict, server_default=json_default("{}")
    )
    biz_success: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    retry_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    client_ip: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


# ---------------------------------------------------------------------------
# 18（补充） reports 生成的报告表
# ---------------------------------------------------------------------------
class Report(IdMixin, TimestampMixin, Base):
    """生成的报告/表单文件记录（RO-01 PDF 为 P0；单次批量 ≤10 份）。

    MT-B1 隔离改造：tenant_id 经任务归属（显式落列）。其余模块批次 2 跟进。
    """

    __tablename__ = "reports"
    __table_args__ = (
        check_constraint(
            "ck_reports_report_type",
            "report_type IN ('detection_report', 'sampling_plan', 'sample_handover', "
            "'sampling_record', 'lab_record', 'compliance_report', 'other')",
        ),
        check_constraint(
            "ck_reports_generation_status",
            "generation_status IN ('pending', 'generating', 'generated', 'failed')",
        ),
        check_constraint("ck_reports_file_format", "file_format IN ('pdf', 'docx', 'xlsx')"),
        index("idx_reports_task_id", "task_id"),
        index("idx_reports_template_id", "template_id"),
        index("idx_reports_status", "generation_status"),
        index("idx_reports_created_at", "created_at"),
        index("idx_reports_trace_id", "trace_id"),
        Index("idx_reports_tenant", "tenant_id", "report_id"),
    )

    report_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    task_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("detection_tasks.task_id", ondelete="CASCADE", name="fk_reports_task_id"),
        nullable=True,
    )
    template_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("templates.template_id", ondelete="SET NULL", name="fk_reports_template_id"),
        nullable=True,
    )
    result_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("ai_results.result_id", ondelete="SET NULL", name="fk_reports_result_id"),
        nullable=True,
    )
    report_type: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    generation_status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    file_format: Mapped[str] = mapped_column(String(16), nullable=False, default="pdf")
    file_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    file_size: Mapped[Optional[int]] = mapped_column(pk_type, nullable=True)
    content: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict, server_default=json_default("{}")
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_latest: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    generated_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    generated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False)

    # 说明：契约 E3 的 error_message 存于 content["error_message"]（schema.sql 未定义该列，
    # ORM 不新增列以保证与 backend/sql/schema.sql 严格一致）。


# ---------------------------------------------------------------------------
# 19（补充） standards 标准知识库元数据表
# ---------------------------------------------------------------------------
class Standard(IdMixin, TimestampMixin, Base):
    """职业卫生标准知识库元数据（DR-01 导入 / DR-02 更新追踪 / DR-03 版本 / DR-04 检索）。"""

    __tablename__ = "standards"
    __table_args__ = (
        UniqueConstraint("standard_no", "version", name="uq_standards_no_version"),
        check_constraint(
            "ck_standards_standard_system",
            "standard_system IN ('GBZ', 'GB', 'NIOSH', 'OSHA', 'ACGIH', 'EN', 'OTHER')",
        ),
        check_constraint(
            "ck_standards_status", "status IN ('draft', 'active', 'superseded', 'abolished')"
        ),
        check_constraint("ck_standards_source_type", "source_type IN ('import', 'sync', 'manual')"),
        index("idx_standards_standard_no", "standard_no"),
        index("idx_standards_name", "name"),
        index("idx_standards_standard_system", "standard_system"),
        index("idx_standards_status", "status"),
        index("idx_standards_effective_date", "effective_date"),
    )

    standard_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    standard_no: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    standard_system: Mapped[str] = mapped_column(String(32), nullable=False, default="GBZ")
    category: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    content: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    version: Mapped[str] = mapped_column(String(32), nullable=False, default="v1.0")
    effective_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    source_type: Mapped[str] = mapped_column(String(16), nullable=False, default="import")
    file_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    vector_collection: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    last_checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_checked_result: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
