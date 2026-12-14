/**
 * 通用契约类型 —— 严格对应《docs/API契约-P0.md》第 1 章「通用约定」。
 * 字段命名一律 snake_case，时间统一 ISO 8601。
 */

/** 统一响应包 {code, message, data} */
export interface ApiEnvelope<T = unknown> {
  code: number;
  message: string;
  data: T;
}

/** 分页请求参数 */
export interface PageQuery {
  page?: number;
  page_size?: number;
  order_by?: string;
  order?: 'asc' | 'desc';
}

/** 分页响应结构 */
export interface PageResult<T> {
  items: T[];
  page: number;
  page_size: number;
  total: number;
  total_pages: number;
}

/** 业务错误码（契约 1.2） */
export enum ApiErrorCode {
  OK = 0,
  BAD_PARAM = 40001,
  BATCH_LIMIT = 40002,
  UNAUTHORIZED = 40101,
  FORBIDDEN = 40301,
  NOT_FOUND = 40401,
  STATE_CONFLICT = 40901,
  VALIDATION_FAILED = 42201,
  RATE_LIMITED = 42901,
  INTERNAL = 50001,
  LLM_UNAVAILABLE = 50002,
  MATERIAL_PARSE_FAILED = 50003,
  VECTOR_DB_UNAVAILABLE = 50301,
  /** P1：资质未通过核验或已过期（报告签发 / 归档登记阻断） */
  CREDENTIAL_INVALID = 40903,
  /** P1：图表数据源不足或类型不支持 */
  CHART_DATA_UNSUPPORTED = 42202,
  /** P1：归档检查清单未配置（无启用项） */
  ARCHIVE_CHECKLIST_EMPTY = 42203,
}

/** 检测类型 */
export type DetectionType = 'commission' | 'periodic' | 'evaluation' | 'other';

/** 任务状态机 pending → filled → reviewed → approved/rejected → archived */
export type TaskStatus =
  | 'pending'
  | 'filled'
  | 'reviewed'
  | 'approved'
  | 'rejected'
  | 'archived';

/** 资料解析状态 uploaded → parsing → parsed / failed */
export type ProcessingStatus = 'uploaded' | 'parsing' | 'parsed' | 'failed';

/** 模板类型 */
export type StandardType = 'gbz331' | 'national_special' | 'custom';

/** 资料文件类型 */
export type MaterialFileType =
  | 'pdf'
  | 'word'
  | 'excel'
  | 'image'
  | 'audio'
  | 'video'
  | 'other';

/** AI 生成类型（P1 扩展 standard_compare，见 API契约-P1 3.1） */
export type GenerationType =
  | 'form'
  | 'report'
  | 'detection_scheme'
  | 'item_recommend'
  | 'sampling_method'
  | 'result_evaluation'
  | 'data_analysis'
  | 'standard_compare'
  | 'other';

/** 审核策略：≥0.95 自动通过 / 0.85~0.94 抽样审核 / <0.85 强制人工审核 */
export type ReviewStrategy = 'auto_approve' | 'sampling_review' | 'manual_review';

/** 审核状态 */
export type ReviewStatus = 'pending' | 'auto_approved' | 'approved' | 'rejected';

/** 思考链阶段（契约 1.5 / 需求 5.3） */
export const STEP_PHASE_ORDER = [
  'intent_recognition',
  'template_matching',
  'knowledge_retrieval',
  'field_mapping',
  'data_filling',
  'validation',
  'generation',
] as const;

export type StepPhase = (typeof STEP_PHASE_ORDER)[number];

/** 思考阶段扩展：auditor 等非七阶段链路的记录落在兜底值 other（前端归入「其他」组展示） */
export type ThinkingPhase = StepPhase | 'other';

export type StepRunStatus = 'pending' | 'running' | 'completed' | 'failed';

/** 报告类型（P1 新增 compliance_report，Q8 合规报告复用 reports 表） */
export type ReportType =
  | 'detection_report'
  | 'sampling_plan'
  | 'sample_handover'
  | 'sampling_record'
  | 'lab_record'
  | 'compliance_report'
  | 'other';

/** 报告 / 图表生成状态（后端 ck_reports_generation_status、ck_report_charts_generation_status 均为 generated，非 completed） */
export type GenerationStatus = 'pending' | 'generating' | 'generated' | 'failed';

/** 提示词分类 */
export type PromptCategory =
  | 'intent'
  | 'form_fill'
  | 'report_generate'
  | 'audit'
  | 'knowledge_retrieval'
  | 'other';

/** 标准体系 */
export type StandardSystem =
  | 'GBZ'
  | 'GB'
  | 'NIOSH'
  | 'OSHA'
  | 'ACGIH'
  | 'EN'
  | 'OTHER';

/** 标准状态 */
export type StandardStatus = 'active' | 'superseded' | 'abolished';

/** 标注类型 */
export type AnnotationType =
  | 'ner'
  | 'relation'
  | 'classification'
  | 'bbox'
  | 'transcription'
  | 'other';

/** 标注任务状态 */
export type AnnotationTaskStatus =
  | 'pending'
  | 'in_progress'
  | 'completed'
  | 'reviewed'
  | 'failed';

/** 导出格式 */
export type AnnotationExportFormat = 'label_studio' | 'json' | 'csv';

/** 置信度档位（高/中/低） */
export type ConfidenceLevel = 'high' | 'medium' | 'low';

/** 思考步骤元数据（需求 5.3 ThinkingStep.metadata） */
export interface ThinkingStepMetadata {
  matchedFields?: string[];
  retrievedDocs?: string[];
  confidence?: number;
  [key: string]: unknown;
}

/** 思考步骤（需求文档 5.3 ThinkingStep 接口） */
export interface ThinkingStep {
  id: string;
  /** 记录序号，对应契约 thinking_records.step_seq */
  stepSeq: number;
  phase: ThinkingPhase;
  status: StepRunStatus;
  title: string;
  description: string;
  /** 详细推理内容（可展开）；工具级子步骤为 JSON 字符串 {"agent","tool","input","output","status"} */
  detail?: string;
  /** 执行角色（worker 标识，如 form_filler / auditor），可选（C6/thinking 帧增强） */
  agent?: string | null;
  /** 工具标识（如 llm_intent / schema_fill），可选（C6/thinking 帧增强） */
  tool?: string | null;
  metadata?: ThinkingStepMetadata;
  timestamp: string;
  /** 耗时(ms) */
  duration?: number;
}

/** 批量限制（契约 1.4；P1 追加单报告图表上限） */
export const BATCH_LIMITS = {
  MAX_UPLOAD_FILES_PER_BATCH: 10,
  MAX_TEMPLATES_PER_BATCH: 20,
  MAX_REPORTS_PER_BATCH: 10,
  /** P1：单份报告图表上限（含自动生成），超限 40002 */
  MAX_CHARTS_PER_REPORT: 10,
} as const;

/* ------------------------------------------------------------------ */
/* P1 新增枚举（API契约-P1 1.4）                                       */
/* ------------------------------------------------------------------ */

/** 限值类型（与 standard_system 组合解读） */
export type LimitType = 'TWA' | 'STEL' | 'C' | 'MAC' | 'OTHER';

/** 危害因素类别 */
export type HazardCategory = 'dust' | 'chemical' | 'physical' | 'biological' | 'other';

/** 图表类型（前端只展示后端 PNG，不做客户端渲染） */
export type ChartType = 'bar' | 'line' | 'pie' | 'box' | 'scatter' | 'other';

/** 合规检查类型（GC-01 内容 / GC-02 签名盖章 / GC-03 归档） */
export type ComplianceCheckType = 'content' | 'signature' | 'archive';

/** 标注质量检查类型（AN-04） */
export type AnnotationQualityCheckType = 'spec_check' | 'consistency_check' | 'quality_score';

/** 审核反馈类型（CF-04） */
export type FeedbackType =
  | 'field_error'
  | 'missing_content'
  | 'format_error'
  | 'logic_error'
  | 'data_error'
  | 'knowledge_error'
  | 'suggestion'
  | 'other';

/** 审核反馈状态：open → applied / dismissed */
export type FeedbackStatus = 'open' | 'applied' | 'dismissed';

/** 模型优化任务类型（CF-05） */
export type OptimizationType =
  | 'feedback_analysis'
  | 'dataset_export'
  | 'prompt_tuning'
  | 'retrain'
  | 'evaluation'
  | 'other';

/** 模型 / 数据集 / 提示词版本类型 */
export type ModelVersionType = 'prompt' | 'dataset' | 'model';

/** 资质核验状态：pending → verified / failed / expired */
export type VerifyStatus = 'pending' | 'verified' | 'failed' | 'expired';

/** 证书有效状态（服务端按当前日期即时计算） */
export type CertStatus = 'valid' | 'expiring' | 'expired' | 'invalid';

/** 服务记录归档状态 */
export type ArchiveStatus = 'pending_archiving' | 'archived' | 'overdue';

/** 模板版本变更类型（RT-04） */
export type TemplateChangeType = 'create' | 'edit' | 'import' | 'rollback';

/** 归档清单项自动判定方式（GC-03） */
export type ArchiveMatchType = 'auto_template' | 'auto_report' | 'auto_material' | 'manual';

/** 报告 / 结果导出格式（RO-02：P0 pdf，P1 追加 docx / xlsx） */
export type ExportFileFormat = 'pdf' | 'docx' | 'xlsx';

/** AI 结果下载格式（额外支持按国标原表渲染的 xlsx_original；报告下载不支持） */
export type AiResultExportFormat = ExportFileFormat | 'xlsx_original';

/** 人员资质岗位类型（SP-02） */
export type PersonType =
  | 'sampler'
  | 'analyst'
  | 'authorized_signer'
  | 'tech_leader'
  | 'quality_manager'
  | 'reviewer'
  | 'other';

/** 技术服务类型（SP-03） */
export type ServiceType = 'commission' | 'periodic' | 'evaluation' | 'other';
