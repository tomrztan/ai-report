/** 报告生成与合规检查类型 —— 契约 E1~E6 / F1 + P1 P1~P5（RO-03）/ RO-02 扩展点 */
import type { ChartType, ExportFileFormat, GenerationStatus, ReportType } from './common';

/** E2 items 元素（E3 基础） */
export interface Report {
  report_id: string;
  task_id: string;
  template_id: string | null;
  report_type: ReportType;
  title: string;
  generation_status: GenerationStatus;
  file_format: string;
  file_size: number | null;
  version: number;
  is_latest: boolean;
  download_url: string;
  generated_at: string | null;
  created_at: string;
}

/** E3 响应 data */
export interface ReportDetail extends Report {
  compliance: ReportCompliance | null;
  trace_id: string | null;
  error_message?: string | null;
}

/** 合规检查结果（GC-01/GC-02） */
export interface ReportCompliance {
  content_ok: boolean;
  signature_ok: boolean;
  issues: ComplianceIssue[];
}

export interface ComplianceIssue {
  /** 内容 / 签名检查的问题字段；archive 检查为清单项编号 */
  field?: string;
  /** P1：归档检查问题对应的清单项编号（如 ARC-07） */
  item_code?: string;
  message: string;
  severity: 'error' | 'warning' | 'info';
}

/** E1 请求体（P1 起 file_format 支持 pdf/docx/xlsx，并支持以既有报告重渲染与指定图表） */
export interface ReportCreatePayload {
  task_id: string;
  template_id: string;
  report_type: ReportType;
  file_format?: ExportFileFormat;
  result_id?: string;
  /** 以既有报告 content 重新渲染为另一格式（RO-02） */
  source_report_id?: string;
  /** 指定嵌入的图表；缺省取该报告全部 generated 图表（RO-03） */
  chart_ids?: string[];
}

/** E1 响应 data */
export interface ReportCreateResult {
  report_id: string;
  generation_status: GenerationStatus;
  trace_id: string | null;
}

/** E2 查询参数 */
export interface ReportListQuery {
  task_id?: string;
  report_type?: ReportType;
  generation_status?: GenerationStatus;
  page?: number;
  page_size?: number;
}

/* ------------------------------------------------------------------ */
/* P1 P1~P5（RO-03 报告图表，后端 matplotlib 渲染静态图，前端仅展示）      */
/* ------------------------------------------------------------------ */

/** 图表数据源配置（契约 P2） */
export interface ReportChartDataSource {
  /** ai_results：按 result_id + field_path 取数；dataset：按任务检测数据聚合 */
  kind: 'ai_results' | 'dataset';
  result_id?: string;
  field_path?: string;
  task_id?: string;
  metric?: string;
  group_by?: string;
  [key: string]: unknown;
}

/** P1 items 元素（report_charts） */
export interface ReportChart {
  chart_id: string;
  chart_type: ChartType;
  title: string;
  chart_seq: number;
  chart_config: { data_source?: ReportChartDataSource } & Record<string, unknown>;
  data_snapshot: Record<string, unknown> | null;
  image_format: 'png' | 'svg' | null;
  image_width: number | null;
  image_height: number | null;
  generation_status: GenerationStatus;
  error_message: string | null;
  generated_at: string | null;
  image_url: string;
}

/** P1 查询参数 */
export interface ReportChartListQuery {
  chart_type?: ChartType;
  generation_status?: GenerationStatus;
}

/** P2 请求体 items 元素 */
export interface ReportChartCreateItem {
  chart_type: ChartType;
  title?: string;
  chart_config?: { data_source: ReportChartDataSource } & Record<string, unknown>;
  chart_seq?: number;
}

/** P2 请求体（items 与 auto 二选一） */
export interface ReportChartCreatePayload {
  items?: ReportChartCreateItem[];
  auto?: boolean;
}

/** P2 响应 data（单图失败不阻断，如 42202 数据源不足） */
export interface ReportChartCreateResult {
  items: ReportChart[];
  failed: Array<{ index: number; code: number; message: string }>;
}

/** P4 请求体（配置变更即重绘） */
export interface ReportChartUpdatePayload {
  title?: string;
  chart_config?: { data_source: ReportChartDataSource } & Record<string, unknown>;
  chart_seq?: number;
  regenerate?: boolean;
}
