/** 置信度审核类型 —— 契约 G1~G4（CF-01~03） */
import type { GenerationType, ReviewStatus, ReviewStrategy } from './common';
import type { ConfidenceDetails } from './agent';
import type { TemplateSchemaNode } from './template';

/** G1 items 元素（audit_id = ai_results.result_id） */
export interface AuditItem {
  audit_id: string;
  task_id: string | null;
  session_id: string | null;
  generation_type: GenerationType;
  confidence_score: number;
  review_strategy: ReviewStrategy;
  review_status: ReviewStatus;
  reviewer_id: string | null;
  created_at: string;
}

/** G2 响应 data */
export interface AuditDetail extends AuditItem {
  content: Record<string, unknown>;
  confidence_details: ConfidenceDetails | null;
  review_comment: string | null;
  reviewed_at: string | null;
  /** 表单类结果的模板 Schema，用于人工对照 */
  template_schema: TemplateSchemaNode[] | Record<string, unknown> | null;
  trace_id: string | null;
}

/** G1 查询参数 */
export interface AuditListQuery {
  status?: ReviewStatus;
  review_strategy?: ReviewStrategy;
  confidence_min?: number;
  confidence_max?: number;
  generation_type?: GenerationType;
  task_id?: string;
  page?: number;
  page_size?: number;
}

/** G3 请求体 */
export interface AuditReviewPayload {
  approved: boolean;
  /** 驳回时必填 */
  comment?: string;
  /** 人工修正后的填充数据，回流 CF-04 */
  corrected_data?: Record<string, unknown>;
}

/** G3 响应 data */
export interface AuditReviewResult {
  audit_id: string;
  review_status: 'approved' | 'rejected';
  reviewer_id: string | null;
  reviewed_at: string;
  audit_log_id: string;
}

/** G4 置信度分布统计 */
export interface AuditStats {
  distribution: Array<{ bucket: string; count: number }>;
  by_strategy: Record<ReviewStrategy, number>;
  by_status: Record<ReviewStatus, number>;
  avg_confidence: number;
  pending_total: number;
}

/* ===== 字段级人工标注（准确率真值闭环） ===== */

/** 字段标注取值：正确 / 错误 / 无法判断 */
export type FieldLabelValue = 'correct' | 'wrong' | 'unknown';

/** 字段标注条目（GET 响应，含留痕信息） */
export interface FieldLabelEntry {
  field_key: string;
  label: FieldLabelValue;
  note?: string | null;
  created_by?: string | null;
  created_at?: string | null;
}

/** GET / PUT /api/audits/{audit_id}/field-labels 响应 data */
export interface FieldLabelsData {
  result_id: string;
  labels: FieldLabelEntry[];
  count: number;
}

/** PUT 请求体条目（整结果替换、幂等） */
export interface FieldLabelPayload {
  field_key: string;
  label: FieldLabelValue;
  note?: string;
}

/** 字段标注统计查询参数 */
export interface FieldLabelStatsQuery {
  date_from?: string;
  date_to?: string;
}

/** 按模板维度的标注统计条目 */
export interface FieldLabelStatsItem {
  template_id: string;
  correct: number;
  wrong: number;
  unknown: number;
  accuracy: number;
}

/** 标注总量统计（跨模板汇总） */
export interface FieldLabelStatsTotal {
  correct: number;
  wrong: number;
  unknown: number;
  accuracy: number;
}

/** GET /api/audits/field-label-stats 响应 data */
export interface FieldLabelStatsData {
  items: FieldLabelStatsItem[];
  total: FieldLabelStatsTotal;
}
