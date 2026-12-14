/** 合规检查与合规报告 API —— 契约 Q1~Q8（GC-01/02/03/04） */
import { deleteRequest, getRequest, postRequest, putRequest } from './http';
import type { PageResult } from '@/types/common';
import type {
  ArchiveChecklistItem,
  ArchiveChecklistItemPayload,
  ComplianceCheckExecutePayload,
  ComplianceCheckExecuteResult,
  ComplianceCheckListQuery,
  ComplianceCheckRecord,
  ComplianceReportPayload,
  ComplianceReportResult,
} from '@/types/compliance';

const CHECK_BASE = '/api/compliance/checks';
const LIST_BASE = '/api/compliance/archive-checklist';

/** Q1 执行检查并持久化（P0 F1 的 P1 扩展：check_types 支持 archive，返回 check_id） */
export function runComplianceCheck(body: ComplianceCheckExecutePayload) {
  return postRequest<ComplianceCheckExecuteResult>(CHECK_BASE, body);
}

/** Q2 检查记录分页列表 */
export function listComplianceChecks(query: ComplianceCheckListQuery) {
  return getRequest<PageResult<ComplianceCheckRecord>>(CHECK_BASE, query);
}

/** Q3 检查记录详情（逐项结论） */
export function getComplianceCheck(checkId: string) {
  return getRequest<ComplianceCheckRecord>(`${CHECK_BASE}/${encodeURIComponent(checkId)}`);
}

/** Q4 归档检查清单配置（GBZ 331—2024 5.2.10，seeds 内置 12 项） */
export function listArchiveChecklist(query?: { is_active?: boolean }) {
  return getRequest<PageResult<ArchiveChecklistItem>>(LIST_BASE, query);
}

/** Q5 新增清单项 */
export function createArchiveChecklistItem(body: ArchiveChecklistItemPayload) {
  return postRequest<ArchiveChecklistItem>(LIST_BASE, body);
}

/** Q6 更新清单项（名称 / 必填性 / 自动判定规则 / 启用） */
export function updateArchiveChecklistItem(itemId: string, body: ArchiveChecklistItemPayload) {
  return putRequest<ArchiveChecklistItem>(
    `${LIST_BASE}/${encodeURIComponent(itemId)}`,
    body,
  );
}

/** Q7 删除清单项 */
export function deleteArchiveChecklistItem(itemId: string) {
  return deleteRequest<{ item_id: string; deleted: boolean }>(
    `${LIST_BASE}/${encodeURIComponent(itemId)}`,
  );
}

/** Q8 生成合规检查报告（汇总 GC-01/02/03 结论 → reports.report_type=compliance_report） */
export function createComplianceReport(body: ComplianceReportPayload) {
  return postRequest<ComplianceReportResult>('/api/compliance/reports', body);
}
