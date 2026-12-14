/** 知识库标准管理 API —— 契约 I1~I6 + P1 N1~N4（DR-05） */
import { deleteRequest, getRequest, postRequest, uploadRequest } from './http';
import type { PageResult } from '@/types/common';
import type {
  Standard,
  StandardComparePayload,
  StandardCompareResult,
  StandardCreatePayload,
  StandardCreateResult,
  StandardDetail,
  StandardImportResult,
  StandardLimitDeleteResult,
  StandardLimitImportItem,
  StandardLimitImportResult,
  StandardLimitItem,
  StandardLimitListQuery,
  StandardListQuery,
  StandardUpdateItem,
  StandardVersionItem,
} from '@/types/standard';

const BASE = '/api/standards';

/** I1 导入单个标准（DR-01，导入后异步向量化） */
export function createStandard(body: StandardCreatePayload) {
  if (body.file) {
    const formData = new FormData();
    formData.append('standard_no', body.standard_no);
    formData.append('name', body.name);
    if (body.content) formData.append('content', body.content);
    if (body.effective_date) formData.append('effective_date', body.effective_date);
    if (body.standard_system) formData.append('standard_system', body.standard_system);
    if (body.category) formData.append('category', body.category);
    formData.append('file', body.file);
    return uploadRequest<StandardCreateResult>(BASE, formData);
  }
  return postRequest<StandardCreateResult>(BASE, body);
}

/** I2 批量导入标准文档（multipart，≤10 文件） */
export function importStandards(files: File[], onProgress?: (percent: number) => void) {
  const formData = new FormData();
  files.forEach((file) => formData.append('files[]', file));
  return uploadRequest<StandardImportResult>(`${BASE}/import`, formData, onProgress);
}

/** I3 标准查询检索（DR-04：关键词 + 向量语义检索） */
export function listStandards(query: StandardListQuery) {
  return getRequest<PageResult<Standard>>(BASE, query);
}

/** I4 标准详情 */
export function getStandard(standardId: string) {
  return getRequest<StandardDetail>(`${BASE}/${encodeURIComponent(standardId)}`);
}

/** I5 标准版本历史（DR-03） */
export function listStandardVersions(standardId: string) {
  return getRequest<PageResult<StandardVersionItem>>(
    `${BASE}/${encodeURIComponent(standardId)}/versions`,
  );
}

/** I6 标准更新追踪列表（DR-02，SYNC_SCHEDULE 定时任务结果） */
export function listStandardUpdates(page?: number, pageSize?: number) {
  return getRequest<PageResult<StandardUpdateItem>>(`${BASE}/updates`, {
    page,
    page_size: pageSize,
  });
}

/** N1 多标准限值对比（DR-05，确定性查表 + 单位换算 + 差异说明，不调 LLM） */
export function compareStandards(body: StandardComparePayload) {
  return postRequest<StandardCompareResult>(`${BASE}/compare`, body);
}

/** N2 限值参考数据分页查询 */
export function listStandardLimits(query: StandardLimitListQuery) {
  return getRequest<PageResult<StandardLimitItem>>(`${BASE}/limits`, query);
}

/** N3 限值数据录入 / 批量导入（upsert，items ≤100，幂等去重键五元组） */
export function importStandardLimits(items: StandardLimitImportItem[]) {
  return postRequest<StandardLimitImportResult>(`${BASE}/limits`, { items });
}

/** N4 删除限值数据（软删 is_active=false，保留追溯） */
export function deleteStandardLimit(limitId: string) {
  return deleteRequest<StandardLimitDeleteResult>(
    `${BASE}/limits/${encodeURIComponent(limitId)}`,
  );
}
