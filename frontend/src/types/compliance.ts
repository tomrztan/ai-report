/** 合规检查与合规报告类型 —— 契约 Q1~Q8（GC-01/02/03/04） */
import type { ArchiveMatchType, ComplianceCheckType, ExportFileFormat, GenerationStatus } from './common';
import type { ComplianceIssue } from './report';

/** 归档清单逐项结论（GC-03，人工确认项 present=null 待前端待办闭环） */
export interface ComplianceArchiveItem {
  item_code: string;
  item_name: string;
  required: boolean;
  present: boolean | null;
  evidence: Record<string, unknown>;
  remark: string;
}

/** Q1 items 元素 / Q3 响应 data（compliance_checks） */
export interface ComplianceCheckRecord {
  check_id: string;
  report_id: string | null;
  task_id: string;
  check_type: ComplianceCheckType;
  rule_no: string | null;
  passed: boolean;
  total_items: number | null;
  passed_items: number | null;
  complete_ratio: number | null;
  /** 逐项结论（archive 类为清单项；content/signature 类以 issues 为准） */
  result: ComplianceArchiveItem[];
  issues: ComplianceIssue[];
  checked_at: string;
  trace_id: string | null;
}

/** Q1 请求体（P1 起落库：task_id 必填，report_id 在 content/signature 时必填其一） */
export interface ComplianceCheckExecutePayload {
  task_id: string;
  report_id?: string;
  check_types: ComplianceCheckType[];
}

/** Q1 响应 data */
export interface ComplianceCheckExecuteResult {
  items: ComplianceCheckRecord[];
  passed: boolean;
}

/** Q2 查询参数 */
export interface ComplianceCheckListQuery {
  task_id?: string;
  report_id?: string;
  check_type?: ComplianceCheckType;
  passed?: boolean;
  start_date?: string;
  end_date?: string;
  trace_id?: string;
  page?: number;
  page_size?: number;
}

/** Q4 items 元素（archive_checklist_items，GBZ 331—2024 5.2.10） */
export interface ArchiveChecklistItem {
  item_id: string;
  item_code: string;
  item_name: string;
  clause_no: string | null;
  is_required: boolean;
  sort_no: number;
  match_type: ArchiveMatchType;
  match_rule: string | null;
  is_active: boolean;
}

/** Q5/Q6 请求体 */
export interface ArchiveChecklistItemPayload {
  item_name: string;
  clause_no?: string;
  is_required?: boolean;
  sort_no?: number;
  match_type?: ArchiveMatchType;
  match_rule?: string;
  is_active?: boolean;
}

/** Q8 请求体 */
export interface ComplianceReportPayload {
  task_id: string;
  /** 缺省则取该任务最近一次各类检查 */
  check_ids?: string[];
  report_title?: string;
  file_format?: Extract<ExportFileFormat, 'pdf' | 'docx'>;
}

/** Q8 响应 data（复用 reports 表，report_type=compliance_report） */
export interface ComplianceReportResult {
  report_id: string;
  report_type: 'compliance_report';
  generation_status: GenerationStatus;
  source_check_ids: string[];
  passed: boolean;
  complete_ratio: number | null;
  download_url: string;
  trace_id: string | null;
}
