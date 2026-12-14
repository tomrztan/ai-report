# -*- coding: utf-8 -*-
"""ORM 模型汇总导出（与 backend/sql/schema.sql 一一对应：P0 19 表 + P1 12 表 + 语义/记忆 6 表）。"""

from app.models.base import Base, JSONType, TimestampMixin, IdMixin
from app.models.tenant import Tenant, TenantMenuPackage, User
from app.models.semantic_memory import (
    MemoryInteraction,
    MemoryTaskState,
    SemanticFieldRule,
    SemanticFormProfile,
    SemanticFormRelation,
    SemanticTerm,
)
from app.models.business import (
    Conversation,
    CustomRule,
    DetectionTask,
    RawMaterial,
    SplitResult,
    Template,
)
from app.models.intelligence import (
    AgentTeam,
    AiResult,
    Prompt,
    PromptLoad,
    PromptVersion,
    ThinkingRecord,
)
from app.models.ops import (
    Annotation,
    AnnotationTask,
    AuditLog,
    LlmApiLog,
    Report,
    Standard,
    UserPreference,
)
from app.models.p1 import (
    AnnotationQualityCheck,
    ArchiveChecklistItem,
    AuditFeedback,
    ComplianceCheck,
    ModelOptimizationTask,
    ModelVersion,
    OrgCredential,
    PersonnelCredential,
    ReportChart,
    ServiceRecord,
    StandardLimit,
    TemplateVersion,
)

__all__ = [
    "Base",
    "JSONType",
    "IdMixin",
    "TimestampMixin",
    # ---- P0（19 表）----
    "DetectionTask",
    "Template",
    "Conversation",
    "RawMaterial",
    "SplitResult",
    "CustomRule",
    "AnnotationTask",
    "Annotation",
    "AiResult",
    "Prompt",
    "PromptVersion",
    "PromptLoad",
    "ThinkingRecord",
    "AgentTeam",
    "AuditLog",
    "LlmApiLog",
    "UserPreference",
    "Report",
    "Standard",
    # ---- P1（12 表）----
    "StandardLimit",
    "TemplateVersion",
    "ReportChart",
    "ArchiveChecklistItem",
    "ComplianceCheck",
    "AnnotationQualityCheck",
    "AuditFeedback",
    "ModelOptimizationTask",
    "ModelVersion",
    "OrgCredential",
    "PersonnelCredential",
    "ServiceRecord",
    # ---- 语义坐标系与上下文记忆（智能体架构对齐阶段 2，6 表）----
    "SemanticTerm",
    "SemanticFormProfile",
    "SemanticFieldRule",
    "SemanticFormRelation",
    "MemoryInteraction",
    "MemoryTaskState",
    # ---- 租户体系（MT-B1，ADR-9/10，3 表）----
    "Tenant",
    "TenantMenuPackage",
    "User",
]
