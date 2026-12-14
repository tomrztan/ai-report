/** 审核反馈与模型优化 API —— 契约 S1~S12（CF-04 / CF-05） */
import { downloadPostRequest, getRequest, postRequest, putRequest } from './http';
import type { DownloadResult } from './http';
import type { PageResult } from '@/types/common';
import type {
  AuditFeedback,
  AuditFeedbackPayload,
  FeedbackHandlePayload,
  FeedbackHandleResult,
  FeedbackListQuery,
  FeedbackStats,
  ModelVersion,
  ModelVersionActivateResult,
  ModelVersionListQuery,
  OptimizationCancelResult,
  OptimizationCreatePayload,
  OptimizationListQuery,
  OptimizationTask,
  OptimizationTaskDetail,
  TrainingDatasetExportPayload,
} from '@/types/optimization';

const AUDIT_BASE = '/api/audits';
const MODEL_BASE = '/api/models';

/** S1 提交反馈（错误标注 / 修正值 / 优化建议，{audit_id} = ai_results.result_id） */
export function submitAuditFeedback(auditId: string, body: AuditFeedbackPayload) {
  return postRequest<AuditFeedback>(
    `${AUDIT_BASE}/${encodeURIComponent(auditId)}/feedback`,
    body,
  );
}

/** S2 单个 AI 结果的反馈列表（后端返回分页信封 build_page_data） */
export function listResultFeedbacks(
  auditId: string,
  query?: { page?: number; page_size?: number },
) {
  return getRequest<PageResult<AuditFeedback>>(
    `${AUDIT_BASE}/${encodeURIComponent(auditId)}/feedback`,
    query,
  );
}

/** S3 反馈分页列表（全局多维过滤） */
export function listFeedbacks(query: FeedbackListQuery) {
  return getRequest<PageResult<AuditFeedback>>(`${AUDIT_BASE}/feedback`, query);
}

/** S4 反馈统计（错误分布 / 趋势 / Top 问题 / 优化建议） */
export function getFeedbackStats() {
  return getRequest<FeedbackStats>(`${AUDIT_BASE}/feedback/stats`);
}

/** S5 更新反馈（闭环：applied / dismissed） */
export function handleFeedback(feedbackId: string, body: FeedbackHandlePayload) {
  return putRequest<FeedbackHandleResult>(
    `${AUDIT_BASE}/feedback/${encodeURIComponent(feedbackId)}`,
    body,
  );
}

/** S6 创建模型优化任务（管理流程，不做在线训练） */
export function createOptimization(body: OptimizationCreatePayload) {
  return postRequest<OptimizationTask>(`${MODEL_BASE}/optimizations`, body);
}

/** S7 优化任务分页列表 */
export function listOptimizations(query: OptimizationListQuery) {
  return getRequest<PageResult<OptimizationTask>>(`${MODEL_BASE}/optimizations`, query);
}

/** S8 优化任务详情（统计 / 产物 / 指标） */
export function getOptimization(optimizationId: string) {
  return getRequest<OptimizationTaskDetail>(
    `${MODEL_BASE}/optimizations/${encodeURIComponent(optimizationId)}`,
  );
}

/** S9 取消任务（仅 pending / running 可取消，否则 40901） */
export function cancelOptimization(optimizationId: string) {
  return postRequest<OptimizationCancelResult>(
    `${MODEL_BASE}/optimizations/${encodeURIComponent(optimizationId)}/cancel`,
  );
}

/** S10 模型 / 数据集 / 提示词版本列表 */
export function listModelVersions(query: ModelVersionListQuery) {
  return getRequest<PageResult<ModelVersion>>(`${MODEL_BASE}/versions`, query);
}

/** S11 激活指定版本（同对象唯一 active，原子事务） */
export function activateModelVersion(modelVersionId: string) {
  return postRequest<ModelVersionActivateResult>(
    `${MODEL_BASE}/versions/${encodeURIComponent(modelVersionId)}/activate`,
  );
}

/** S12 导出训练数据集（JSONL 文件流，同时落库一条 dataset 版本登记） */
export function exportTrainingDataset(
  body: TrainingDatasetExportPayload,
): Promise<DownloadResult> {
  return downloadPostRequest(`${MODEL_BASE}/training-datasets/export`, body, 'training-dataset.jsonl');
}
