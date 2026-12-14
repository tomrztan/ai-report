/** 审核反馈与模型优化类型 —— 契约 S1~S12（CF-04 / CF-05） */
import type { GenerationType } from './common';
import type {
  FeedbackStatus,
  FeedbackType,
  ModelVersionType,
  OptimizationType,
} from './common';

/** 错误严重度 */
export type FeedbackSeverity = 'error' | 'warning' | 'info';

/** S1 响应 data / S3 items 元素（audit_feedbacks） */
export interface AuditFeedback {
  feedback_id: string;
  /** 即 ai_results.result_id（沿用 P0 裁定） */
  result_id: string;
  task_id: string | null;
  generation_type: GenerationType | null;
  template_id: string | null;
  feedback_type: FeedbackType;
  error_field: string | null;
  error_severity: FeedbackSeverity;
  error_tags: string[];
  status: FeedbackStatus;
  reviewer_id: string | null;
  created_at: string;
  /** 反馈原文与修正值（S1 提交值回显，用于 original → corrected 对比） */
  original_value?: unknown;
  corrected_value?: unknown;
  feedback_comment?: string | null;
  optimization_suggestion?: string | null;
}

/** S1 请求体 */
export interface AuditFeedbackPayload {
  feedback_type: FeedbackType;
  error_field?: string;
  error_severity?: FeedbackSeverity;
  original_value?: unknown;
  corrected_value?: unknown;
  error_tags?: string[];
  feedback_comment?: string;
  optimization_suggestion?: string;
}

/** S3 查询参数 */
export interface FeedbackListQuery {
  result_id?: string;
  task_id?: string;
  feedback_type?: FeedbackType;
  error_severity?: FeedbackSeverity;
  error_tag?: string;
  status?: FeedbackStatus;
  reviewer_id?: string;
  start_date?: string;
  end_date?: string;
  trace_id?: string;
  page?: number;
  page_size?: number;
}

/** S4 by_template 元素 */
export interface FeedbackTemplateStat {
  template_id: string;
  name: string;
  count: number;
  top_error_field: string | null;
}

/** S4 响应 data（错误分布 / 趋势 / Top 问题） */
export interface FeedbackStats {
  total: number;
  open: number;
  applied: number;
  dismissed: number;
  by_type: Partial<Record<FeedbackType, number>>;
  by_severity: Partial<Record<FeedbackSeverity, number>>;
  by_template: FeedbackTemplateStat[];
  top_tags: Array<{ tag: string; count: number }>;
  trend: Array<{ month: string; count: number }>;
  suggestions: Array<{ priority: number; text: string; related_prompt_id?: string }>;
}

/** S5 请求体（闭环处理） */
export interface FeedbackHandlePayload {
  status: Extract<FeedbackStatus, 'applied' | 'dismissed'>;
  handled_note?: string;
}

/** S5 响应 data */
export interface FeedbackHandleResult {
  feedback_id: string;
  status: FeedbackStatus;
  handled_by: string | null;
  handled_at: string;
}

/** S6 请求体 */
export interface OptimizationCreatePayload {
  title: string;
  optimization_type: OptimizationType;
  feedback_from?: string;
  feedback_to?: string;
  prompt_id?: string;
  notes?: string;
}

/** S6 响应 data / S7 items 元素（model_optimization_tasks） */
export interface OptimizationTask {
  optimization_id: string;
  title: string | null;
  status: 'pending' | 'running' | 'completed' | 'failed' | 'cancelled';
  optimization_type: OptimizationType;
  trigger_type: string | null;
  feedback_count: number;
  source_stats: Record<string, unknown> | null;
  created_by: string | null;
  created_at: string;
}

/** S8 响应 data */
export interface OptimizationTaskDetail extends OptimizationTask {
  feedback_from: string | null;
  feedback_to: string | null;
  dataset_path: string | null;
  dataset_size: number | null;
  baseline_metrics: Record<string, unknown> | null;
  result_metrics: Record<string, unknown> | null;
  conclusion: string | null;
  notes: string | null;
  started_at: string | null;
  completed_at: string | null;
  model_versions: ModelVersion[];
}

/** S7 查询参数 */
export interface OptimizationListQuery {
  optimization_type?: OptimizationType;
  status?: OptimizationTask['status'];
  trigger_type?: string;
  created_by?: string;
  page?: number;
  page_size?: number;
}

/** S9 响应 data */
export interface OptimizationCancelResult {
  optimization_id: string;
  status: 'cancelled';
}

/** S10 items 元素（model_versions，模型 / 数据集 / 提示词版本登记） */
export interface ModelVersion {
  model_version_id: string;
  optimization_id: string | null;
  version_type: ModelVersionType;
  /** 目标对象：prompt_id / 模型名 / 数据集标识 */
  target: string;
  version: string;
  changelog: string | null;
  metrics: Record<string, unknown> | null;
  artifact_path: string | null;
  is_active: boolean;
  created_at: string;
}

/** S10 查询参数 */
export interface ModelVersionListQuery {
  version_type?: ModelVersionType;
  target?: string;
  is_active?: boolean;
  page?: number;
  page_size?: number;
}

/** S11 响应 data */
export interface ModelVersionActivateResult {
  model_version_id: string;
  version_type: ModelVersionType;
  target: string;
  version: string;
  is_active: boolean;
  previous_active_version_id: string | null;
}

/** S12 请求体 */
export interface TrainingDatasetExportPayload {
  from: string;
  to: string;
  sources: Array<'annotations' | 'feedbacks' | 'ai_results_corrections'>;
  /** 含标注人信息时默认脱敏为姓名首字 + ** */
  include_annotator?: boolean;
  format?: 'jsonl';
}
