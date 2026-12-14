# -*- coding: utf-8 -*-
"""业务常量与枚举字典。

取值与 ``backend/sql/schema.sql`` 头部「枚举字典」及 ``docs/API契约-P0.md`` §1.2/1.5 完全一致。
"""

from __future__ import annotations

from enum import Enum, IntEnum


class ErrorCode(IntEnum):
    """统一业务错误码（契约 §1.2）。"""

    OK = 0
    BAD_REQUEST = 40001
    BATCH_LIMIT_EXCEEDED = 40002
    UNAUTHORIZED = 40101
    FORBIDDEN = 40301
    NOT_FOUND = 40401
    CONFLICT = 40901
    VALIDATION_FAILED = 42201
    RATE_LIMITED = 42901
    INTERNAL_ERROR = 50001
    LLM_UNAVAILABLE = 50002
    MATERIAL_PARSE_FAILED = 50003
    VECTOR_DB_UNAVAILABLE = 50301
    # ---- P1 新增（docs/API契约-P1.md §1.2）---------------------------------
    CREDENTIAL_VERIFY_FAILED = 40903   # 资质未通过核验或已过期（SP-01/03 阻断场景）
    CHART_DATA_INVALID = 42202         # 图表数据源不足或类型不支持（RO-03）
    ARCHIVE_CHECKLIST_EMPTY = 42203    # 归档检查清单未配置（GC-03）
    EXPORT_UNAVAILABLE = 50302         # 导出依赖缺失（RO-02 降级码，契约未定义时本系统登记使用）


class HTTPStatus(IntEnum):
    """业务错误码对应的 HTTP 状态码。"""

    OK = 200
    BAD_REQUEST = 400
    UNAUTHORIZED = 401
    FORBIDDEN = 403
    NOT_FOUND = 404
    CONFLICT = 409
    UNPROCESSABLE = 422
    TOO_MANY_REQUESTS = 429
    INTERNAL_ERROR = 500
    SERVICE_UNAVAILABLE = 503


# 错误码 → HTTP 状态码映射
ERROR_CODE_TO_HTTP: dict[int, int] = {
    ErrorCode.OK: HTTPStatus.OK,
    ErrorCode.BAD_REQUEST: HTTPStatus.BAD_REQUEST,
    ErrorCode.BATCH_LIMIT_EXCEEDED: HTTPStatus.BAD_REQUEST,
    ErrorCode.UNAUTHORIZED: HTTPStatus.UNAUTHORIZED,
    ErrorCode.FORBIDDEN: HTTPStatus.FORBIDDEN,
    ErrorCode.NOT_FOUND: HTTPStatus.NOT_FOUND,
    ErrorCode.CONFLICT: HTTPStatus.CONFLICT,
    ErrorCode.VALIDATION_FAILED: HTTPStatus.UNPROCESSABLE,
    ErrorCode.RATE_LIMITED: HTTPStatus.TOO_MANY_REQUESTS,
    ErrorCode.INTERNAL_ERROR: HTTPStatus.INTERNAL_ERROR,
    ErrorCode.LLM_UNAVAILABLE: HTTPStatus.SERVICE_UNAVAILABLE,
    ErrorCode.MATERIAL_PARSE_FAILED: HTTPStatus.INTERNAL_ERROR,
    ErrorCode.VECTOR_DB_UNAVAILABLE: HTTPStatus.SERVICE_UNAVAILABLE,
    # ---- P1 新增映射 -------------------------------------------------------
    ErrorCode.CREDENTIAL_VERIFY_FAILED: HTTPStatus.CONFLICT,
    ErrorCode.CHART_DATA_INVALID: HTTPStatus.UNPROCESSABLE,
    ErrorCode.ARCHIVE_CHECKLIST_EMPTY: HTTPStatus.UNPROCESSABLE,
    ErrorCode.EXPORT_UNAVAILABLE: HTTPStatus.SERVICE_UNAVAILABLE,
}


class StrChoice(str, Enum):
    """带取值清单的字符串枚举基类（兼容 Python 3.10，无 StrEnum 依赖）。"""

    @classmethod
    def values(cls) -> list[str]:
        return [item.value for item in cls]

    def __str__(self) -> str:  # 保证 f-string / 日志输出为取值而非「ClassName.MEMBER」
        return str(self.value)


class DetectionType(StrChoice):
    COMMISSION = "commission"
    PERIODIC = "periodic"
    EVALUATION = "evaluation"
    OTHER = "other"


class TaskStatus(StrChoice):
    PENDING = "pending"
    FILLED = "filled"
    REVIEWED = "reviewed"
    APPROVED = "approved"
    REJECTED = "rejected"
    ARCHIVED = "archived"


# 任务状态机合法流转（DT-06）
TASK_STATUS_TRANSITIONS: dict[str, set[str]] = {
    TaskStatus.PENDING: {TaskStatus.FILLED, TaskStatus.ARCHIVED},
    TaskStatus.FILLED: {TaskStatus.REVIEWED, TaskStatus.ARCHIVED},
    TaskStatus.REVIEWED: {TaskStatus.APPROVED, TaskStatus.REJECTED},
    TaskStatus.APPROVED: {TaskStatus.ARCHIVED},
    TaskStatus.REJECTED: {TaskStatus.FILLED, TaskStatus.ARCHIVED},
    TaskStatus.ARCHIVED: set(),
}


class ProcessingStatus(StrChoice):
    UPLOADED = "uploaded"
    PARSING = "parsing"
    PARSED = "parsed"
    FAILED = "failed"


class FileType(StrChoice):
    PDF = "pdf"
    WORD = "word"
    EXCEL = "excel"
    IMAGE = "image"
    AUDIO = "audio"
    VIDEO = "video"
    OTHER = "other"


class StandardType(StrChoice):
    GBZ331 = "gbz331"
    NATIONAL_SPECIAL = "national_special"
    CUSTOM = "custom"


class TemplateCategory(StrChoice):
    SAMPLING_PLAN = "sampling_plan"
    SAMPLE_HANDOVER = "sample_handover"
    SAMPLING_RECORD = "sampling_record"
    LAB_RECORD = "lab_record"
    REPORT = "report"
    OTHER = "other"


class GenerationType(StrChoice):
    FORM = "form"
    REPORT = "report"
    DETECTION_SCHEME = "detection_scheme"
    ITEM_RECOMMEND = "item_recommend"
    SAMPLING_METHOD = "sampling_method"
    RESULT_EVALUATION = "result_evaluation"
    DATA_ANALYSIS = "data_analysis"
    STANDARD_COMPARE = "standard_compare"  # P1 AI-05 多标准对比评价
    OTHER = "other"


class ReviewStrategy(StrChoice):
    AUTO_APPROVE = "auto_approve"
    SAMPLING_REVIEW = "sampling_review"
    MANUAL_REVIEW = "manual_review"


class ReviewStatus(StrChoice):
    PENDING = "pending"
    AUTO_APPROVED = "auto_approved"
    APPROVED = "approved"
    REJECTED = "rejected"


class StepPhase(StrChoice):
    INTENT_RECOGNITION = "intent_recognition"
    TEMPLATE_MATCHING = "template_matching"
    KNOWLEDGE_RETRIEVAL = "knowledge_retrieval"
    FIELD_MAPPING = "field_mapping"
    DATA_FILLING = "data_filling"
    VALIDATION = "validation"
    GENERATION = "generation"
    OTHER = "other"


# 推理链标准顺序（v6.0 §9.2，AG-04）
THINKING_PHASE_ORDER: list[str] = [
    StepPhase.INTENT_RECOGNITION,
    StepPhase.TEMPLATE_MATCHING,
    StepPhase.KNOWLEDGE_RETRIEVAL,
    StepPhase.FIELD_MAPPING,
    StepPhase.DATA_FILLING,
    StepPhase.VALIDATION,
    StepPhase.GENERATION,
]


class AgentRole(StrChoice):
    TEAM_LEADER = "team_leader"
    FORM_FILLER = "form_filler"
    REPORT_GENERATOR = "report_generator"
    AUDITOR = "auditor"
    KNOWLEDGE_RETRIEVER = "knowledge_retriever"
    # 智能体架构对齐阶段 2：语义坐标系 / 上下文记忆管理两个核心 Agent（第 4 层数据与知识层）
    SEMANTIC_COORDINATOR = "semantic_coordinator"
    MEMORY_MANAGER = "memory_manager"


class AuditOperation(StrChoice):
    SUBMIT_REVIEW = "submit_review"
    AUTO_APPROVE = "auto_approve"
    APPROVE = "approve"
    REJECT = "reject"
    RETURN = "return"
    RECHECK = "recheck"
    RETRY = "retry"
    ARCHIVE = "archive"
    # 任务操作留痕（DT-06 / K5，DEFECT-015）
    TASK_CREATE = "task_create"
    TASK_UPDATE = "task_update"
    TASK_DELETE = "task_delete"
    # 报告批量生成受理留痕（P2 RO-04，E7 每份受理成功写一行）
    REPORT_GENERATE = "report_generate"


class TriggerType(StrChoice):
    AUTO = "auto"
    MANUAL = "manual"
    SAMPLING = "sampling"
    SCHEDULED = "scheduled"
    API = "api"


class LogResult(StrChoice):
    SUCCESS = "success"
    FAILED = "failed"
    PENDING = "pending"


class AnnotationType(StrChoice):
    NER = "ner"
    RELATION = "relation"
    CLASSIFICATION = "classification"
    BBOX = "bbox"
    TRANSCRIPTION = "transcription"
    OTHER = "other"


class AnnotationTaskStatus(StrChoice):
    PENDING = "pending"
    ASSIGNED = "assigned"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    REVIEWED = "reviewed"
    CANCELLED = "cancelled"


class ReportType(StrChoice):
    DETECTION_REPORT = "detection_report"
    SAMPLING_PLAN = "sampling_plan"
    SAMPLE_HANDOVER = "sample_handover"
    SAMPLING_RECORD = "sampling_record"
    LAB_RECORD = "lab_record"
    COMPLIANCE_REPORT = "compliance_report"
    OTHER = "other"


class GenerationStatus(StrChoice):
    PENDING = "pending"
    GENERATING = "generating"
    GENERATED = "generated"
    FAILED = "failed"


class FileFormat(StrChoice):
    PDF = "pdf"
    DOCX = "docx"
    XLSX = "xlsx"


class PromptCategory(StrChoice):
    INTENT = "intent"
    FORM_FILL = "form_fill"
    REPORT_GENERATE = "report_generate"
    AUDIT = "audit"
    KNOWLEDGE_RETRIEVAL = "knowledge_retrieval"
    OTHER = "other"


class StandardSystem(StrChoice):
    GBZ = "GBZ"
    GB = "GB"
    NIOSH = "NIOSH"
    OSHA = "OSHA"
    ACGIH = "ACGIH"
    EN = "EN"
    OTHER = "OTHER"


class StandardStatus(StrChoice):
    DRAFT = "draft"
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    ABOLISHED = "abolished"


class Severity(StrChoice):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


# 扩展枚举（契约预留，P1 使用）
COMPLIANCE_CHECK_TYPES: list[str] = ["content", "signature", "archive"]

# GBZ 331—2024 条款号（GC-01 / GC-02）
GBZ331_CONTENT_RULE_NO = "5.2.8.4"
GBZ331_SIGNATURE_RULE_NO = "5.2.9"

# GC-01 检测报告必填要素（GBZ 331—2024 5.2.8.4 精简落地清单）
GBZ331_REPORT_REQUIRED_FIELDS: list[dict[str, str]] = [
    {"key": "report_no", "label": "报告编号"},
    {"key": "client_name", "label": "用人单位名称"},
    {"key": "detection_type", "label": "检测类型"},
    {"key": "detection_category", "label": "检测类别"},
    {"key": "sample_description", "label": "样品描述"},
    {"key": "detection_basis", "label": "检测依据"},
    {"key": "detection_result", "label": "检测结果"},
    {"key": "evaluation_conclusion", "label": "评价结论"},
    {"key": "sampling_date", "label": "采样日期"},
    {"key": "writer", "label": "编写人"},
    {"key": "reviewer", "label": "审核人"},
    {"key": "approver", "label": "签发人"},
]

# GC-02 签名与盖章要素（GBZ 331—2024 5.2.9）
GBZ331_SIGNATURE_FIELDS: list[dict[str, str]] = [
    {"key": "writer", "label": "编写人签名"},
    {"key": "reviewer", "label": "审核人签名"},
    {"key": "approver", "label": "签发人签名"},
    {"key": "official_seal", "label": "公章"},
]


# =============================================================================
# P1 新增枚举与常量（docs/API契约-P1.md §1.1/§1.4）
# =============================================================================

#: 单份报告图表上限（RO-03，超出 40002；契约 §4.4-8 留待评审调整）
MAX_CHARTS_PER_REPORT: int = 10

#: 单次限值数据批量导入上限（N3）
MAX_LIMITS_PER_IMPORT: int = 100

#: 限值类型（与 standard_system 组合解读：GBZ+TWA=PC-TWA、ACGIH+TWA=TLV-TWA…）
class LimitType(StrChoice):
    TWA = "TWA"
    STEL = "STEL"
    C = "C"
    MAC = "MAC"
    OTHER = "OTHER"


class HazardCategory(StrChoice):
    DUST = "dust"
    CHEMICAL = "chemical"
    PHYSICAL = "physical"
    BIOLOGICAL = "biological"
    OTHER = "other"


class LimitSourceType(StrChoice):
    BUILTIN = "builtin"
    MANUAL = "manual"
    IMPORT = "import"


class ChartType(StrChoice):
    BAR = "bar"
    LINE = "line"
    PIE = "pie"
    BOX = "box"
    SCATTER = "scatter"
    OTHER = "other"


class ComplianceCheckType(StrChoice):
    CONTENT = "content"        # GC-01（5.2.8.4）
    SIGNATURE = "signature"    # GC-02（5.2.9）
    ARCHIVE = "archive"        # GC-03（5.2.10）


class ArchiveMatchType(StrChoice):
    AUTO_TEMPLATE = "auto_template"
    AUTO_REPORT = "auto_report"
    AUTO_MATERIAL = "auto_material"
    MANUAL = "manual"


class AnnotationQualityCheckType(StrChoice):
    SPEC_CHECK = "spec_check"
    CONSISTENCY_CHECK = "consistency_check"
    QUALITY_SCORE = "quality_score"


class AnnotationQualityMethod(StrChoice):
    RULE_ENGINE = "rule_engine"
    COHEN_KAPPA = "cohen_kappa"
    FLEISS_KAPPA = "fleiss_kappa"
    CROSS_ANNOTATION = "cross_annotation"
    LLM_REVIEW = "llm_review"
    WEIGHTED_SUMMARY = "weighted_summary"


class FeedbackType(StrChoice):
    FIELD_ERROR = "field_error"
    MISSING_CONTENT = "missing_content"
    FORMAT_ERROR = "format_error"
    LOGIC_ERROR = "logic_error"
    DATA_ERROR = "data_error"
    KNOWLEDGE_ERROR = "knowledge_error"
    SUGGESTION = "suggestion"
    OTHER = "other"


class FeedbackStatus(StrChoice):
    OPEN = "open"
    APPLIED = "applied"
    DISMISSED = "dismissed"


class OptimizationType(StrChoice):
    FEEDBACK_ANALYSIS = "feedback_analysis"
    DATASET_EXPORT = "dataset_export"
    PROMPT_TUNING = "prompt_tuning"
    RETRAIN = "retrain"
    EVALUATION = "evaluation"
    OTHER = "other"


class OptimizationStatus(StrChoice):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


#: 优化任务状态机合法流转（model_optimization_tasks.status 注释）
OPTIMIZATION_STATUS_TRANSITIONS: dict[str, set[str]] = {
    OptimizationStatus.PENDING: {OptimizationStatus.RUNNING, OptimizationStatus.CANCELLED},
    OptimizationStatus.RUNNING: {OptimizationStatus.COMPLETED, OptimizationStatus.FAILED, OptimizationStatus.CANCELLED},
    OptimizationStatus.COMPLETED: set(),
    OptimizationStatus.FAILED: {OptimizationStatus.RUNNING},  # 失败可重跑（接续而非回滚）
    OptimizationStatus.CANCELLED: {OptimizationStatus.PENDING},
}


class ModelVersionType(StrChoice):
    PROMPT = "prompt"
    DATASET = "dataset"
    MODEL = "model"


class VerifyStatus(StrChoice):
    PENDING = "pending"
    VERIFIED = "verified"
    FAILED = "failed"
    EXPIRED = "expired"


class CertStatus(StrChoice):
    VALID = "valid"
    EXPIRING = "expiring"
    EXPIRED = "expired"
    INVALID = "invalid"


class ArchiveStatus(StrChoice):
    PENDING_ARCHIVING = "pending_archiving"
    ARCHIVED = "archived"
    OVERDUE = "overdue"


class TemplateChangeType(StrChoice):
    CREATE = "create"
    EDIT = "edit"
    IMPORT = "import"
    ROLLBACK = "rollback"


class PersonType(StrChoice):
    SAMPLER = "sampler"
    ANALYST = "analyst"
    AUTHORIZED_SIGNER = "authorized_signer"
    TECH_LEADER = "tech_leader"
    QUALITY_MANAGER = "quality_manager"
    REVIEWER = "reviewer"
    OTHER = "other"


class QualificationLevel(StrChoice):
    GRADE_A = "grade_a"
    GRADE_B = "grade_b"
    GRADE_C = "grade_c"
    OTHER = "other"


# SP-01 机构资质核验项（T6 默认全部）
ORG_VERIFY_CHECK_ITEMS: list[str] = [
    "qualification_valid", "scope_covered", "personnel_qualified", "no_record_suspension",
]

# SP-02 人员资质核验项（T12 默认）
PERSON_VERIFY_CHECK_ITEMS: list[str] = ["cert_valid", "cert_authentic", "scope_match"]

# 证书/资质到期预警默认天数（T2/T8 expiring_within_days 默认值）
DEFAULT_EXPIRING_DAYS: int = 60

# GC-03 归档检查依据条款号（GBZ 331—2024 5.2.10）
GBZ331_ARCHIVE_RULE_NO = "5.2.10"

# 标注质量评分阈值（与置信度分级审核 sampling 阈值同口径）
ANNOTATION_QUALITY_THRESHOLD: float = 0.85

# SP-03 归档时限（工作日）
ARCHIVE_WORKDAY_LIMIT: int = 20
