# -*- coding: utf-8 -*-
"""P1 阶段增量表 ORM（12 张，与 ``backend/sql/schema.sql`` 第四部分一一对应）。

表清单（编号沿用 schema.sql 第 20~31 表）：

========  ===========================  =====================
编号      表名                          功能 ID
========  ===========================  =====================
20        standard_limits              DR-05 / AI-05
21        template_versions            RT-03 / RT-04
22        report_charts                RO-03
23        archive_checklist_items      GC-03
24        compliance_checks            GC-01/02/03
25        annotation_quality_checks    AN-04
26        audit_feedbacks              CF-04
27        model_optimization_tasks     CF-05
28        model_versions               CF-05
29        org_credentials              SP-01
30        personnel_credentials        SP-02
31        service_records              SP-03
========  ===========================  =====================

删除策略与 schema.sql 第五部分一致：主数据级联、留痕类置空（SET NULL）。
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Optional

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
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
)
from app.models.business import Template

CHECK_STANDARD_SYSTEM = (
    "standard_system IN ('GBZ', 'GB', 'NIOSH', 'OSHA', 'ACGIH', 'EN', 'OTHER')"
)
CHECK_HAZARD_CATEGORY = "hazard_category IN ('dust', 'chemical', 'physical', 'biological', 'other')"
CHECK_LIMIT_TYPE = "limit_type IN ('TWA', 'STEL', 'C', 'MAC', 'OTHER')"
CHECK_LIMIT_SOURCE = "source_type IN ('builtin', 'manual', 'import')"
CHECK_CHANGE_TYPE = "change_type IN ('create', 'edit', 'import', 'rollback')"
CHECK_CHART_TYPE = "chart_type IN ('bar', 'line', 'pie', 'box', 'scatter', 'other')"
CHECK_CHART_STATUS = "generation_status IN ('pending', 'generating', 'generated', 'failed')"
CHECK_CHART_FORMAT = "image_format IN ('png', 'svg', 'jpg')"
CHECK_ARCHIVE_MATCH_TYPE = "match_type IN ('auto_template', 'auto_report', 'auto_material', 'manual')"
CHECK_COMPLIANCE_CHECK_TYPE = "check_type IN ('content', 'signature', 'archive')"
CHECK_QUALITY_CHECK_TYPE = "check_type IN ('spec_check', 'consistency_check', 'quality_score')"
CHECK_FEEDBACK_TYPE = (
    "feedback_type IN ('field_error', 'missing_content', 'format_error', 'logic_error', "
    "'data_error', 'knowledge_error', 'suggestion', 'other')"
)
CHECK_FEEDBACK_STATUS = "status IN ('open', 'applied', 'dismissed')"
CHECK_OPTIMIZATION_TYPE = (
    "optimization_type IN ('feedback_analysis', 'dataset_export', 'prompt_tuning', "
    "'retrain', 'evaluation', 'other')"
)
CHECK_OPTIMIZATION_STATUS = "status IN ('pending', 'running', 'completed', 'failed', 'cancelled')"
CHECK_OPTIMIZATION_TRIGGER = "trigger_type IN ('manual', 'scheduled', 'feedback_threshold', 'api')"
CHECK_MODEL_VERSION_TYPE = "version_type IN ('prompt', 'dataset', 'model')"
CHECK_VERIFY_STATUS = "verify_status IN ('pending', 'verified', 'failed', 'expired')"
CHECK_CERT_STATUS = "cert_status IN ('valid', 'expiring', 'expired', 'invalid')"
CHECK_ARCHIVE_STATUS = "archive_status IN ('pending_archiving', 'archived', 'overdue')"
CHECK_SERVICE_TYPE = "service_type IN ('commission', 'periodic', 'evaluation', 'other')"


# ---------------------------------------------------------------------------
# 20（P1） standard_limits 职业接触限值参考表（DR-05 / AI-05）
# ---------------------------------------------------------------------------
class StandardLimit(IdMixin, TimestampMixin, Base):
    """职业接触限值（OEL）参考数据：DR-05 确定性对比与 AI-05 评价的单一权威数据源。"""

    __tablename__ = "standard_limits"
    __table_args__ = (
        UniqueConstraint(
            "standard_system", "standard_no", "substance_name", "limit_type", "version",
            name="uq_standard_limits_row",
        ),
        check_constraint("ck_standard_limits_standard_system", CHECK_STANDARD_SYSTEM),
        check_constraint("ck_standard_limits_hazard_category", CHECK_HAZARD_CATEGORY),
        check_constraint("ck_standard_limits_limit_type", CHECK_LIMIT_TYPE),
        check_constraint("ck_standard_limits_source_type", CHECK_LIMIT_SOURCE),
        index("idx_standard_limits_substance", "substance_name"),
        index("idx_standard_limits_cas_no", "cas_no"),
        index("idx_standard_limits_system", "standard_system"),
        index("idx_standard_limits_hazard_cat", "hazard_category"),
        index("idx_standard_limits_is_active", "is_active"),
        index("idx_standard_limits_standard_no", "standard_no"),
    )

    limit_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    standard_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("standards.standard_id", ondelete="SET NULL", name="fk_standard_limits_standard_id"),
        nullable=True,
    )
    standard_system: Mapped[str] = mapped_column(String(16), nullable=False)
    standard_no: Mapped[str] = mapped_column(String(64), nullable=False)
    substance_name: Mapped[str] = mapped_column(String(256), nullable=False)
    substance_name_en: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    cas_no: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    hazard_category: Mapped[str] = mapped_column(String(16), nullable=False, default="chemical")
    limit_type: Mapped[str] = mapped_column(String(16), nullable=False)
    limit_value: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    limit_unit: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    limit_text: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    limit_note: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    version: Mapped[str] = mapped_column(String(32), nullable=False, default="v1.0")
    effective_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    source_type: Mapped[str] = mapped_column(String(16), nullable=False, default="builtin")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


# ---------------------------------------------------------------------------
# 21（P1） template_versions 模板版本历史表（RT-03 / RT-04）
# ---------------------------------------------------------------------------
class TemplateVersion(IdMixin, Base):
    """模板版本快照（不可修改）：保存即建版、回滚以新版本写回、is_active 唯一。

    MT-B2 隔离改造：随父模板归属（内置模板版本 NULL / 租户自定义模板版本落租户）。
    """

    __tablename__ = "template_versions"
    __table_args__ = (
        UniqueConstraint("template_id", "version", name="uq_template_versions_template_version"),
        check_constraint(
            "ck_template_versions_change_type", CHECK_CHANGE_TYPE
        ),
        check_constraint("ck_template_versions_version", "version >= 1"),
        index("idx_template_versions_template_id", "template_id"),
        index("idx_template_versions_is_active", "is_active"),
        index("idx_template_versions_created_at", "created_at"),
        Index("idx_template_versions_tenant", "tenant_id", "template_id"),
    )

    version_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # MT-B2：父模板归属租户（迁移 migrations_tenant.sql 2.1）
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    template_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("templates.template_id", ondelete="CASCADE", name="fk_template_versions_template_id"),
        nullable=False,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    schema_json: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    change_type: Mapped[str] = mapped_column(String(16), nullable=False, default="edit")
    changelog: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    base_version: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    edited_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    template: Mapped[Template] = relationship(viewonly=True)


# ---------------------------------------------------------------------------
# 22（P1） report_charts 报告图表表（RO-03）
# ---------------------------------------------------------------------------
class ReportChart(IdMixin, Base):
    """报告图表配置与 matplotlib 渲染产物（Agg 后端静态图片）。

    MT-B2 隔离改造：归属随报告所在租户。
    """

    __tablename__ = "report_charts"
    __table_args__ = (
        check_constraint("ck_report_charts_chart_type", CHECK_CHART_TYPE),
        check_constraint("ck_report_charts_generation_status", CHECK_CHART_STATUS),
        check_constraint("ck_report_charts_image_format", CHECK_CHART_FORMAT),
        index("idx_report_charts_report_id", "report_id"),
        index("idx_report_charts_task_id", "task_id"),
        index("idx_report_charts_type", "chart_type"),
        index("idx_report_charts_trace_id", "trace_id"),
        Index("idx_report_charts_tenant", "tenant_id", "report_id"),
    )

    chart_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # MT-B2：所属租户（迁移 migrations_tenant.sql 2.1）
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    report_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("reports.report_id", ondelete="CASCADE", name="fk_report_charts_report_id"),
        nullable=False,
    )
    task_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("detection_tasks.task_id", ondelete="CASCADE", name="fk_report_charts_task_id"),
        nullable=True,
    )
    chart_type: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    chart_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    chart_config: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict, server_default=json_default("{}")
    )
    data_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict, server_default=json_default("{}")
    )
    image_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    image_format: Mapped[str] = mapped_column(String(8), nullable=False, default="png")
    image_width: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    image_height: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    generation_status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    error_message: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    generated_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    generated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


# ---------------------------------------------------------------------------
# 23（P1） archive_checklist_items 归档资料检查清单配置表（GC-03）
# ---------------------------------------------------------------------------
class ArchiveChecklistItem(IdMixin, TimestampMixin, Base):
    """GBZ 331—2024 5.2.10 归档资料清单（seeds 内置，机构可增删改，配置驱动）。"""

    __tablename__ = "archive_checklist_items"
    __table_args__ = (
        UniqueConstraint("item_code", name="uq_archive_checklist_items_item_code"),
        check_constraint("ck_archive_checklist_items_match_type", CHECK_ARCHIVE_MATCH_TYPE),
        index("idx_archive_checklist_items_is_active", "is_active"),
        index("idx_archive_checklist_items_sort_no", "sort_no"),
    )

    item_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    item_code: Mapped[str] = mapped_column(String(32), nullable=False)
    item_name: Mapped[str] = mapped_column(String(256), nullable=False)
    clause_no: Mapped[str] = mapped_column(String(32), nullable=False, default="5.2.10")
    is_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_no: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    match_type: Mapped[str] = mapped_column(String(16), nullable=False, default="manual")
    match_rule: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict, server_default=json_default("{}")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


# ---------------------------------------------------------------------------
# 24（P1） compliance_checks 合规检查执行记录表（GC-01/02 持久化 + GC-03）
# ---------------------------------------------------------------------------
class ComplianceCheck(IdMixin, Base):
    """一次合规检查一条记录（GC-01 内容 / GC-02 签名 / GC-03 归档），GC-04 的数据源。

    MT-B2 隔离改造：归属随报告/任务所在租户。
    """

    __tablename__ = "compliance_checks"
    __table_args__ = (
        check_constraint("ck_compliance_checks_check_type", CHECK_COMPLIANCE_CHECK_TYPE),
        check_constraint(
            "ck_compliance_checks_complete_ratio",
            "complete_ratio IS NULL OR (complete_ratio >= 0 AND complete_ratio <= 1)",
        ),
        index("idx_compliance_checks_report_id", "report_id"),
        index("idx_compliance_checks_task_id", "task_id"),
        index("idx_compliance_checks_type", "check_type"),
        index("idx_compliance_checks_passed", "passed"),
        index("idx_compliance_checks_trace_id", "trace_id"),
        index("idx_compliance_checks_created_at", "created_at"),
        Index("idx_compliance_checks_tenant", "tenant_id", "check_id"),
    )

    check_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # MT-B2：所属租户（迁移 migrations_tenant.sql 2.1）
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    report_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("reports.report_id", ondelete="CASCADE", name="fk_compliance_checks_report_id"),
        nullable=True,
    )
    task_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("detection_tasks.task_id", ondelete="CASCADE", name="fk_compliance_checks_task_id"),
        nullable=True,
    )
    check_type: Mapped[str] = mapped_column(String(16), nullable=False)
    rule_no: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    checklist_version: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    total_items: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    passed_items: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    complete_ratio: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    result: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict, server_default=json_default("{}")
    )
    issues: Mapped[list[Any]] = mapped_column(
        JSONType, nullable=False, default=list, server_default=json_default("[]")
    )
    checked_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


# ---------------------------------------------------------------------------
# 25（P1） annotation_quality_checks 标注质量检查表（AN-04）
# ---------------------------------------------------------------------------
class AnnotationQualityCheck(IdMixin, Base):
    """标注质量检查记录：规范检查 / 一致性验证（Kappa）/ 综合质量评分。

    MT-B2 隔离改造：归属随标注任务所在租户。
    """

    __tablename__ = "annotation_quality_checks"
    __table_args__ = (
        check_constraint("ck_annotation_quality_checks_check_type", CHECK_QUALITY_CHECK_TYPE),
        check_constraint(
            "ck_annotation_quality_checks_score",
            "quality_score IS NULL OR (quality_score >= 0 AND quality_score <= 1)",
        ),
        check_constraint(
            "ck_annotation_quality_checks_kappa", "kappa IS NULL OR (kappa >= -1 AND kappa <= 1)"
        ),
        index("idx_annotation_quality_checks_task_id", "annotation_task_id"),
        index("idx_annotation_quality_checks_type", "check_type"),
        index("idx_annotation_quality_checks_score", "quality_score"),
        index("idx_annotation_quality_checks_created_at", "created_at"),
        Index("idx_annotation_quality_checks_tenant", "tenant_id", "annotation_task_id"),
    )

    check_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # MT-B2：所属租户（迁移 migrations_tenant.sql 2.1）
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    annotation_task_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "annotation_tasks.annotation_task_id",
            ondelete="CASCADE",
            name="fk_annotation_quality_checks_task_id",
        ),
        nullable=False,
    )
    check_type: Mapped[str] = mapped_column(String(32), nullable=False)
    method: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    sample_size: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    issue_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    kappa: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    agreement_ratio: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    quality_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    passed: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    result: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict, server_default=json_default("{}")
    )
    checked_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


# ---------------------------------------------------------------------------
# 26（P1） audit_feedbacks 审核反馈表（CF-04）
# ---------------------------------------------------------------------------
class AuditFeedback(IdMixin, TimestampMixin, Base):
    """人工审核/复核反馈（CF-04），CF-05 模型优化与训练集导出的原始数据源。

    MT-B2 隔离改造：归属随结果所在租户（反馈数据参与租户私有模型优化流程）。
    """

    __tablename__ = "audit_feedbacks"
    __table_args__ = (
        check_constraint("ck_audit_feedbacks_type", CHECK_FEEDBACK_TYPE),
        check_constraint("ck_audit_feedbacks_severity", "error_severity IN ('error', 'warning', 'info')"),
        check_constraint("ck_audit_feedbacks_status", CHECK_FEEDBACK_STATUS),
        index("idx_audit_feedbacks_result_id", "result_id"),
        index("idx_audit_feedbacks_task_id", "task_id"),
        index("idx_audit_feedbacks_type", "feedback_type"),
        index("idx_audit_feedbacks_status", "status"),
        index("idx_audit_feedbacks_created_at", "created_at"),
        index("idx_audit_feedbacks_trace_id", "trace_id"),
        Index("idx_audit_feedbacks_tenant", "tenant_id", "result_id"),
    )

    feedback_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # MT-B2：所属租户（迁移 migrations_tenant.sql 2.1）
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    result_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("ai_results.result_id", ondelete="SET NULL", name="fk_audit_feedbacks_result_id"),
        nullable=True,
    )
    task_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("detection_tasks.task_id", ondelete="SET NULL", name="fk_audit_feedbacks_task_id"),
        nullable=True,
    )
    audit_log_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)
    feedback_type: Mapped[str] = mapped_column(String(16), nullable=False)
    error_field: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    error_severity: Mapped[str] = mapped_column(String(16), nullable=False, default="error")
    original_value: Mapped[Optional[Any]] = mapped_column(JSONType, nullable=True)
    corrected_value: Mapped[Optional[Any]] = mapped_column(JSONType, nullable=True)
    error_tags: Mapped[list[Any]] = mapped_column(
        JSONType, nullable=False, default=list, server_default=json_default("[]")
    )
    feedback_comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    optimization_suggestion: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")
    reviewer_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    handled_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    handled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False)


# ---------------------------------------------------------------------------
# 27（P1） model_optimization_tasks 模型优化任务表（CF-05）
# ---------------------------------------------------------------------------
class ModelOptimizationTask(IdMixin, TimestampMixin, Base):
    """模型优化任务（管理流程：反馈分析 / 数据集导出 / 提示词调优 / 再训练登记）。

    MT-B2 隔离改造：优化任务为创建租户私有（反馈数据集仅含本租户数据）。
    """

    __tablename__ = "model_optimization_tasks"
    __table_args__ = (
        check_constraint("ck_model_optimization_tasks_type", CHECK_OPTIMIZATION_TYPE),
        check_constraint("ck_model_optimization_tasks_status", CHECK_OPTIMIZATION_STATUS),
        check_constraint("ck_model_optimization_tasks_trigger", CHECK_OPTIMIZATION_TRIGGER),
        index("idx_model_optimization_tasks_status", "status"),
        index("idx_model_optimization_tasks_type", "optimization_type"),
        index("idx_model_optimization_tasks_created_at", "created_at"),
        index("idx_model_optimization_tasks_trace_id", "trace_id"),
        Index("idx_model_optimization_tasks_tenant", "tenant_id", "optimization_id"),
    )

    optimization_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # MT-B2：所属租户（迁移 migrations_tenant.sql 2.1）
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    optimization_type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    trigger_type: Mapped[str] = mapped_column(String(32), nullable=False, default="manual")
    feedback_from: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    feedback_to: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    feedback_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source_stats: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict, server_default=json_default("{}")
    )
    dataset_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    dataset_size: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    baseline_metrics: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict, server_default=json_default("{}")
    )
    result_metrics: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict, server_default=json_default("{}")
    )
    conclusion: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False)

    versions: Mapped[list["ModelVersion"]] = relationship(viewonly=True)


# ---------------------------------------------------------------------------
# 28（P1） model_versions 模型/优化版本记录表（CF-05 版本管理）
# ---------------------------------------------------------------------------
class ModelVersion(IdMixin, Base):
    """按对象（提示词/数据集/模型）登记版本号 主.次.修订，同一对象仅一条 is_active。

    MT-B2 隔离改造：随优化任务归属租户。
    """

    __tablename__ = "model_versions"
    __table_args__ = (
        # MT-B2 S-03：唯一约束扩展租户维度——不同租户可各自登记同 (type,target,version)；
        # PG UNIQUE 视 NULL 互异，auth-off 单租户态（全 NULL 行）查重由
        # register_version 应用层收敛（与迁移前行为一致）。
        UniqueConstraint(
            "tenant_id", "version_type", "target", "version",
            name="uq_model_versions_tenant_target_version",
        ),
        check_constraint("ck_model_versions_type", CHECK_MODEL_VERSION_TYPE),
        index("idx_model_versions_optimization_id", "optimization_id"),
        index("idx_model_versions_target", "target"),
        index("idx_model_versions_is_active", "is_active"),
        index("idx_model_versions_created_at", "created_at"),
        Index("idx_model_versions_tenant", "tenant_id", "model_version_id"),
    )

    model_version_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # MT-B2：所属租户（迁移 migrations_tenant.sql 2.1）
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    optimization_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey(
            "model_optimization_tasks.optimization_id",
            ondelete="CASCADE",
            name="fk_model_versions_optimization_id",
        ),
        nullable=True,
    )
    version_type: Mapped[str] = mapped_column(String(16), nullable=False)
    target: Mapped[str] = mapped_column(String(128), nullable=False)
    version: Mapped[str] = mapped_column(String(20), nullable=False)
    changelog: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    metrics: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict, server_default=json_default("{}")
    )
    artifact_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    dataset_manifest: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict, server_default=json_default("{}")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


# ---------------------------------------------------------------------------
# 29（P1） org_credentials 机构资质表（SP-01）
# ---------------------------------------------------------------------------
class OrgCredential(IdMixin, TimestampMixin, Base):
    """职业卫生技术服务机构资质认可证书登记与核验（SP-01）。

    MT-B2 隔离改造：资质登记为创建租户私有（机构档案属租户敏感数据）。
    """

    __tablename__ = "org_credentials"
    __table_args__ = (
        check_constraint(
            "ck_org_credentials_level",
            "qualification_level IS NULL OR qualification_level IN ('grade_a', 'grade_b', 'grade_c', 'other')",
        ),
        check_constraint("ck_org_credentials_verify_status", CHECK_VERIFY_STATUS),
        index("idx_org_credentials_org_name", "org_name"),
        index("idx_org_credentials_org_code", "org_code"),
        index("idx_org_credentials_verify", "verify_status"),
        index("idx_org_credentials_expiry", "expiry_date"),
        Index("idx_org_credentials_tenant", "tenant_id", "credential_id"),
    )

    credential_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # MT-B2：所属租户（迁移 migrations_tenant.sql 2.1）
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    org_name: Mapped[str] = mapped_column(String(256), nullable=False)
    org_code: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    qualification_no: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    qualification_level: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    business_scope: Mapped[list[Any]] = mapped_column(
        JSONType, nullable=False, default=list, server_default=json_default("[]")
    )
    issued_by: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    issue_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    expiry_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    legal_rep: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    verify_status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    verify_result: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict, server_default=json_default("{}")
    )
    cert_file_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    remark: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    personnel: Mapped[list["PersonnelCredential"]] = relationship(viewonly=True)


# ---------------------------------------------------------------------------
# 30（P1） personnel_credentials 人员资质表（SP-02）
# ---------------------------------------------------------------------------
class PersonnelCredential(IdMixin, TimestampMixin, Base):
    """人员资格证书管理（SP-02）；身份证号仅存脱敏值 ``id_card_masked``（质量红线）。

    MT-B2 隔离改造：人员资质为创建租户私有（个人信息属租户敏感数据）。
    """

    __tablename__ = "personnel_credentials"
    __table_args__ = (
        UniqueConstraint("cert_no", name="uq_personnel_credentials_cert"),
        check_constraint(
            "ck_personnel_credentials_person_type",
            "person_type IN ('sampler', 'analyst', 'authorized_signer', 'tech_leader', "
            "'quality_manager', 'reviewer', 'other')",
        ),
        check_constraint("ck_personnel_credentials_cert_status", CHECK_CERT_STATUS),
        check_constraint("ck_personnel_credentials_verify_status", CHECK_VERIFY_STATUS),
        index("idx_personnel_credentials_org_id", "org_credential_id"),
        index("idx_personnel_credentials_person_type", "person_type"),
        index("idx_personnel_credentials_cert_status", "cert_status"),
        index("idx_personnel_credentials_expiry", "expiry_date"),
        index("idx_personnel_credentials_name", "person_name"),
        Index("idx_personnel_credentials_tenant", "tenant_id", "person_id"),
    )

    person_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # MT-B2：所属租户（迁移 migrations_tenant.sql 2.1）
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    org_credential_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey(
            "org_credentials.credential_id", ondelete="CASCADE", name="fk_personnel_credentials_org_id"
        ),
        nullable=True,
    )
    person_name: Mapped[str] = mapped_column(String(64), nullable=False)
    id_card_masked: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    person_type: Mapped[str] = mapped_column(String(32), nullable=False)
    cert_name: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    cert_no: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    cert_level: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    specialty: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    issue_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    expiry_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    cert_status: Mapped[str] = mapped_column(String(16), nullable=False, default="valid")
    verify_status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    verify_result: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict, server_default=json_default("{}")
    )
    cert_file_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    remark: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


# ---------------------------------------------------------------------------
# 31（P1） service_records 技术服务记录归档表（SP-03）
# ---------------------------------------------------------------------------
class ServiceRecord(IdMixin, TimestampMixin, Base):
    """技术服务活动与归档完成情况（SP-03）：archive_deadline = 签发日 + 20 个工作日。

    MT-B2 隔离改造：归属随任务所在租户（技术服务活动档案属租户私有）。
    """

    __tablename__ = "service_records"
    __table_args__ = (
        check_constraint("ck_service_records_service_type", CHECK_SERVICE_TYPE),
        check_constraint("ck_service_records_archive_status", CHECK_ARCHIVE_STATUS),
        index("idx_service_records_task_id", "task_id"),
        index("idx_service_records_org_id", "org_credential_id"),
        index("idx_service_records_deadline", "archive_deadline"),
        index("idx_service_records_arch_status", "archive_status"),
        index("idx_service_records_client", "client_name"),
        index("idx_service_records_trace_id", "trace_id"),
        Index("idx_service_records_tenant", "tenant_id", "record_id"),
    )

    record_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # MT-B2：所属租户（迁移 migrations_tenant.sql 2.1）
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    service_no: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    task_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("detection_tasks.task_id", ondelete="SET NULL", name="fk_service_records_task_id"),
        nullable=True,
    )
    org_credential_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey(
            "org_credentials.credential_id", ondelete="SET NULL", name="fk_service_records_org_id"
        ),
        nullable=True,
    )
    service_type: Mapped[str] = mapped_column(String(16), nullable=False, default="commission")
    client_name: Mapped[str] = mapped_column(String(256), nullable=False)
    service_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    report_issued_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    archive_deadline: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    archive_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending_archiving")
    archived_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    archive_location: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    materials_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    overdue_days: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    remark: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    trace_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


# 说明：schema.sql 中 report_charts.report_id/task_id、compliance_checks 两列、
#       personnel_credentials.org_credential_id、service_records 两列的删除策略
#       分别为 CASCADE / SET NULL，与第五部分 FK 约束一致。


# ---------------------------------------------------------------------------
# 27（P1，2026-10-09） ai_field_labels 字段级人工标注表（准确率真值闭环）
# ---------------------------------------------------------------------------
class AiFieldLabel(IdMixin, TimestampMixin, Base):
    """字段级人工标注（置信度审核页「字段标注」）：正确 / 错误 / 无法判断 三值。

    用途：为「填报准确率 ≥95%」提供真值口径——verified 证据绑定率是系统可测代理，
    真值准确率 = correct / (correct + wrong)，由人工标注闭环产出；同时作为
    CF-05 模型优化的高质量反馈数据源。

    MT 隔离：tenant_id 随结果所在租户（apply_tenant_filter 行级过滤）。
    """

    __tablename__ = "ai_field_labels"
    __table_args__ = (
        check_constraint("ck_ai_field_labels_label", "label IN ('correct', 'wrong', 'unknown')"),
        UniqueConstraint("result_id", "field_key", name="uq_ai_field_labels_result_field"),
        index("idx_ai_field_labels_result_id", "result_id"),
        index("idx_ai_field_labels_label", "label"),
        index("idx_ai_field_labels_created_at", "created_at"),
        Index("idx_ai_field_labels_tenant", "tenant_id", "result_id"),
    )

    label_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    result_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("ai_results.result_id", ondelete="CASCADE", name="fk_ai_field_labels_result_id"),
        nullable=False,
    )
    field_key: Mapped[str] = mapped_column(String(255), nullable=False)
    label: Mapped[str] = mapped_column(String(16), nullable=False)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
