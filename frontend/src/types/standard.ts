/** 知识库标准管理类型 —— 契约 I1~I6（DR-01~04）+ P1 N1~N4（DR-05） */
import type {
  HazardCategory,
  LimitType,
  StandardStatus,
  StandardSystem,
} from './common';

/** I3 items 元素（I4 基础） */
export interface Standard {
  standard_id: string;
  standard_no: string;
  name: string;
  standard_system: StandardSystem;
  category: string | null;
  version: string;
  status: StandardStatus;
  created_at: string;
}

/** I4 响应 data */
export interface StandardDetail extends Standard {
  content: string | null;
  effective_date: string | null;
  source_type: string | null;
  file_path: string | null;
  vector_collection: string | null;
  last_checked_at: string | null;
  last_checked_result: string | null;
}

/** I3 查询参数 */
export interface StandardListQuery {
  standard_no?: string;
  keyword?: string;
  standard_system?: StandardSystem;
  category?: string;
  status?: StandardStatus;
  page?: number;
  page_size?: number;
}

/** I1 请求体 */
export interface StandardCreatePayload {
  standard_no: string;
  name: string;
  content?: string;
  effective_date?: string;
  standard_system?: StandardSystem;
  category?: string;
  /** 可选，标准原文 */
  file?: File;
}

/** I1 响应 data */
export interface StandardCreateResult {
  standard_id: string;
  standard_no: string;
  version: string;
  status: StandardStatus;
  vector_collection: string | null;
}

/** I2 响应 data */
export interface StandardImportResult {
  items: Array<{
    standard_id: string;
    standard_no: string;
    name: string;
    status: StandardStatus;
    warnings: string[];
  }>;
  failed: Array<{ filename: string; code: number; message: string }>;
}

/** I5 items 元素 */
export interface StandardVersionItem {
  standard_id: string;
  standard_no: string;
  version: string;
  status: StandardStatus;
  effective_date: string | null;
  created_at: string;
}

/** I6 items 元素（DR-02 标准更新追踪） */
export interface StandardUpdateItem {
  standard_id: string;
  standard_no: string;
  name: string;
  last_checked_at: string | null;
  last_checked_result: string | null;
  has_update: boolean;
  new_version?: string | null;
}

/* ------------------------------------------------------------------ */
/* P1 N1~N4（DR-05 多标准限值对比）                                     */
/* ------------------------------------------------------------------ */

/** N1 rows 元素 / N2 items 元素共用的限值记录 */
export interface StandardLimit {
  limit_id: string;
  standard_system: StandardSystem;
  standard_no: string;
  limit_type: LimitType;
  limit_value: number | null;
  limit_unit: string | null;
  limit_text: string | null;
  limit_note: string | null;
  version: string;
  effective_date: string | null;
}

/** N2 items 元素（限值参考数据） */
export interface StandardLimitItem extends StandardLimit {
  substance_name: string;
  substance_name_en: string | null;
  cas_no: string | null;
  hazard_category: HazardCategory;
  source_type: string;
  created_at: string;
  is_active: boolean;
}

/** N1 请求体 */
export interface StandardComparePayload {
  /** 危害因素中文名 / 英文名 / CAS 号 */
  substance: string;
  /** 对比体系，默认 GBZ/NIOSH/OSHA/ACGIH/EN，≤5 */
  systems?: StandardSystem[];
  scenario?: string;
  exposure_value?: number;
  exposure_unit?: string;
  task_id?: string;
}

/** N1 comparison 元素（维度差异） */
export interface StandardCompareDiff {
  dimension: string;
  strictest: { standard_system: StandardSystem; limit_value: number | null } | null;
  loosest: { standard_system: StandardSystem; limit_value: number | null } | null;
  diff_ratio: number | null;
  diff_note: string | null;
}

/** N1 exposure_judgement 元素 */
export interface StandardCompareJudgement {
  standard_system: StandardSystem;
  limit_type: LimitType;
  exposure_value: number;
  limit_value: number | null;
  ratio: number | null;
  verdict: 'compliant' | 'exceed' | 'unknown';
}

/** N1 响应 data（确定性查表对比，不落 ai_results，无置信度概念） */
export interface StandardCompareResult {
  substance: string;
  cas_no: string | null;
  matched_by: 'name' | 'name_en' | 'cas_no';
  rows: StandardLimit[];
  unit_conversion: { applied: boolean; notes: string | null };
  comparison: StandardCompareDiff[];
  exposure_judgement: StandardCompareJudgement[];
  /** 某体系无数据时的 missing 说明（契约 2.N） */
  missing?: Array<{ standard_system: StandardSystem; message: string }>;
  trace_id: string;
}

/** N2 查询参数 */
export interface StandardLimitListQuery {
  substance?: string;
  cas_no?: string;
  standard_system?: StandardSystem;
  hazard_category?: HazardCategory;
  limit_type?: LimitType;
  standard_no?: string;
  is_active?: boolean;
  page?: number;
  page_size?: number;
}

/** N3 请求体 items 元素 */
export interface StandardLimitImportItem {
  standard_system: StandardSystem;
  standard_no: string;
  substance: string;
  substance_name_en?: string;
  cas_no?: string;
  hazard_category?: HazardCategory;
  limit_type: LimitType;
  limit_value?: number;
  limit_unit?: string;
  limit_text?: string;
  limit_note?: string;
  version?: string;
  effective_date?: string;
}

/** N3 响应 data（幂等 upsert 结果） */
export interface StandardLimitImportResult {
  created: number;
  updated: number;
  skipped: number;
  errors: Array<{ index: number; code: number; message: string }>;
}

/** N4 响应 data（软删） */
export interface StandardLimitDeleteResult {
  limit_id: string;
  is_active: boolean;
}
