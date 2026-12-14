/** 标注管理类型 —— 契约 J1~J6（AN-01/02/03/05）+ P1 R1~R3（AN-04） */
import type {
  AnnotationExportFormat,
  AnnotationQualityCheckType,
  AnnotationTaskStatus,
  AnnotationType,
} from './common';

/** J2 items 元素（annotation_tasks） */
export interface AnnotationTask {
  annotation_task_id: string;
  task_id: string | null;
  material_id: string;
  task_type: AnnotationType;
  status: AnnotationTaskStatus;
  assigned_to: string | null;
  due_date: string | null;
  label_studio_project_id: string | null;
  label_studio_task_id: string | null;
  created_at: string;
}

/** J3 响应 data */
export interface AnnotationTaskDetail extends AnnotationTask {
  annotations: AnnotationRecord[];
  completed_at: string | null;
}

/** J3 annotations 元素 */
export interface AnnotationRecord {
  annotation_id: string;
  annotation_type: AnnotationType;
  annotation_data: Record<string, unknown>;
  confidence: number | null;
  review_status: string;
  reviewed_by: string | null;
  reviewed_at: string | null;
}

/** J1 请求体 */
export interface AnnotationCreatePayload {
  task_id?: string;
  annotation_type: AnnotationType;
  material_ids: string[];
  assigned_to?: string;
  due_date?: string;
}

/** J1 响应 data */
export interface AnnotationCreateResult {
  items: Array<{
    annotation_task_id: string;
    material_id: string;
    task_type: AnnotationType;
    status: AnnotationTaskStatus;
    label_studio_project_id: string | null;
    label_studio_task_id: string | null;
  }>;
}

/** J2 查询参数 */
export interface AnnotationListQuery {
  task_id?: string;
  status?: AnnotationTaskStatus;
  task_type?: AnnotationType;
  assigned_to?: string;
  page?: number;
  page_size?: number;
}

/** J4 请求体 */
export interface AnnotationSubmitPayload {
  annotation_data: Record<string, unknown>;
  confidence?: number;
}

/** J4 响应 data */
export interface AnnotationSubmitResult {
  annotation_id: string;
  annotation_task_id: string;
  status: AnnotationTaskStatus;
  label_studio_result_id: string | null;
}

/** J5 响应 data */
export interface AnnotationSyncResult {
  annotation_task_id: string;
  status: AnnotationTaskStatus;
  synced_annotations: number;
  label_studio_task_id: string | null;
}

/** 导出格式常量（复用类型） */
export type { AnnotationExportFormat };

/* ------------------------------------------------------------------ */
/* P1 R1~R3（AN-04 标注质量控制）                                       */
/* ------------------------------------------------------------------ */

/** 规范检查违例项 */
export interface AnnotationQualityViolation {
  annotation_id: string;
  rule: string;
  field: string | null;
  count: number;
}

/** 一致性验证不一致对 */
export interface AnnotationMismatchPair {
  annotation_id: string;
  reference_id: string | null;
  field: string;
  a: string;
  b: string;
}

/** R1/R2/R3 history 元素共用的检查记录（annotation_quality_checks） */
export interface AnnotationQualityCheckRecord {
  check_id: string;
  annotation_task_id: string;
  check_type: AnnotationQualityCheckType;
  /** rule_engine / cohen_kappa / fleiss_kappa / cross_annotation 等 */
  method: string;
  sample_size: number;
  issue_count: number;
  quality_score: number | null;
  /** 阈值 0.85，与置信度分级审核口径一致 */
  passed: boolean;
  kappa: number | null;
  agreement_ratio: number | null;
  result: {
    violations?: AnnotationQualityViolation[];
    mismatch_pairs?: AnnotationMismatchPair[];
    confidence_distribution?: Record<string, number>;
    suggestion?: { rework_annotation_ids: string[]; retrain_suggestion: boolean };
  };
  checked_by: string;
  checked_at: string | null;
  trace_id: string | null;
}

/** R1 请求体（规范检查 / 质量评分） */
export interface AnnotationSpecCheckPayload {
  check_type: Extract<AnnotationQualityCheckType, 'spec_check' | 'quality_score'>;
  sample_size?: number;
}

/** R2 请求体（一致性验证） */
export interface AnnotationConsistencyCheckPayload {
  method?: 'cohen_kappa' | 'fleiss_kappa' | 'cross_annotation';
  reference_annotation_ids?: string[];
  sample_size?: number;
}

/** R3 响应 data */
export interface AnnotationQualityOverview {
  annotation_task_id: string;
  latest: {
    spec_check: AnnotationQualityCheckRecord | null;
    consistency_check: AnnotationQualityCheckRecord | null;
    quality_score: number | null;
    passed: boolean | null;
  };
  history: AnnotationQualityCheckRecord[];
  annotation_count: number;
  avg_confidence: number | null;
}
