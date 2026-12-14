/** 报告生成与合规检查 API —— 契约 E1~E6 / F1 + P1 P1~P5（RO-03） */
import { deleteRequest, downloadRequest, getRequest, postRequest, putRequest } from './http';
import type { DownloadResult } from './http';
import type { ExportFileFormat, PageResult } from '@/types/common';
import type {
  Report,
  ReportChartCreatePayload,
  ReportChartCreateResult,
  ReportChartListQuery,
  ReportChartUpdatePayload,
  ReportChart,
  ReportCreatePayload,
  ReportCreateResult,
  ReportDetail,
  ReportListQuery,
} from '@/types/report';

const BASE = '/api/reports';

/** E1 生成报告（P0 仅 pdf；单次 1 份，批量用 /api/reports/batch（P2）） */
export function createReport(body: ReportCreatePayload) {
  return postRequest<ReportCreateResult>(BASE, body);
}

/** E2 报告分页列表 */
export function listReports(query: ReportListQuery) {
  return getRequest<PageResult<Report>>(BASE, query);
}

/** E3 报告详情 + 下载链接（异步生成时前端轮询此接口） */
export function getReport(reportId: string) {
  return getRequest<ReportDetail>(`${BASE}/${encodeURIComponent(reportId)}`);
}

/** E4 重新生成（version 递增，历史保留） */
export function regenerateReport(reportId: string) {
  return postRequest<ReportCreateResult>(
    `${BASE}/${encodeURIComponent(reportId)}/regenerate`,
  );
}

/** E5 删除报告 */
export function deleteReport(reportId: string) {
  return deleteRequest<{ report_id: string; deleted: boolean }>(
    `${BASE}/${encodeURIComponent(reportId)}`,
  );
}

/** E6 报告文件流下载（RO-02：P0 pdf，P1 追加 docx / xlsx） */
export function downloadReport(reportId: string, format: ExportFileFormat = 'pdf'): Promise<DownloadResult> {
  const query = format === 'pdf' ? '' : `?format=${encodeURIComponent(format)}`;
  return downloadRequest(
    `${BASE}/${encodeURIComponent(reportId)}/download${query}`,
    `report-${reportId}.${format}`,
  );
}

/** P1 报告图表列表（RO-03） */
export function listReportCharts(reportId: string, query?: ReportChartListQuery) {
  return getRequest<PageResult<ReportChart>>(
    `${BASE}/${encodeURIComponent(reportId)}/charts`,
    query,
  );
}

/** P2 生成图表（单图或 auto=true 自动选型批量，≤10 张/报告，超限 40002） */
export function createReportCharts(reportId: string, body: ReportChartCreatePayload) {
  return postRequest<ReportChartCreateResult>(
    `${BASE}/${encodeURIComponent(reportId)}/charts`,
    body,
  );
}

/** P3 图表图片流（Content-Disposition: inline，前端取 blob 后用 objectURL 展示） */
export function fetchReportChartImage(
  reportId: string,
  chartId: string,
  fallbackName: string,
): Promise<DownloadResult> {
  return downloadRequest(
    `${BASE}/${encodeURIComponent(reportId)}/charts/${encodeURIComponent(chartId)}/image`,
    fallbackName,
  );
}

/** P4 更新图表配置并重绘 */
export function updateReportChart(
  reportId: string,
  chartId: string,
  body: ReportChartUpdatePayload,
) {
  return putRequest<ReportChart>(
    `${BASE}/${encodeURIComponent(reportId)}/charts/${encodeURIComponent(chartId)}`,
    body,
  );
}

/** P5 删除图表（含图片文件） */
export function deleteReportChart(reportId: string, chartId: string) {
  return deleteRequest<{ chart_id: string; deleted: boolean }>(
    `${BASE}/${encodeURIComponent(reportId)}/charts/${encodeURIComponent(chartId)}`,
  );
}
