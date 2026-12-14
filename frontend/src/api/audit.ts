/** 置信度审核 API —— 契约 G1~G4 + 字段级人工标注（真值闭环） */
import { getRequest, postRequest, putRequest } from './http';
import type { PageResult } from '@/types/common';
import type {
  AuditDetail,
  AuditItem,
  AuditListQuery,
  AuditReviewPayload,
  AuditReviewResult,
  AuditStats,
  FieldLabelPayload,
  FieldLabelStatsData,
  FieldLabelStatsQuery,
  FieldLabelsData,
} from '@/types/audit';

const BASE = '/api/audits';

/** G1 审核任务分页列表 */
export function listAudits(query: AuditListQuery) {
  return getRequest<PageResult<AuditItem>>(BASE, query);
}

/** G2 审核详情（含置信度明细） */
export function getAudit(auditId: string) {
  return getRequest<AuditDetail>(`${BASE}/${encodeURIComponent(auditId)}`);
}

/** G3 提交人工审核结论 */
export function reviewAudit(auditId: string, body: AuditReviewPayload) {
  return postRequest<AuditReviewResult>(
    `${BASE}/${encodeURIComponent(auditId)}/review`,
    body,
  );
}

/** G4 置信度分布统计 */
export function getAuditStats() {
  return getRequest<AuditStats>(`${BASE}/stats`);
}

/** 字段级人工标注：读取已有标注（打开弹窗时回显） */
export function getFieldLabels(auditId: string) {
  return getRequest<FieldLabelsData>(
    `${BASE}/${encodeURIComponent(auditId)}/field-labels`,
  );
}

/** 字段级人工标注：整结果替换（幂等），labels 覆盖该结果全部字段标注 */
export function replaceFieldLabels(auditId: string, labels: FieldLabelPayload[]) {
  return putRequest<FieldLabelsData>(
    `${BASE}/${encodeURIComponent(auditId)}/field-labels`,
    { labels },
  );
}

/** 字段标注真值准确率统计（可按日期窗口过滤） */
export function getFieldLabelStats(params?: FieldLabelStatsQuery) {
  return getRequest<FieldLabelStatsData>(`${BASE}/field-label-stats`, params);
}
