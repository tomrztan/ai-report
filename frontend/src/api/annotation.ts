/** 标注管理 API —— 契约 J1~J6（注意：{annotation_id} = annotation_tasks.annotation_task_id） */
import { downloadRequest, getRequest, postRequest } from './http';
import type { DownloadResult } from './http';
import type { PageResult } from '@/types/common';
import type { AnnotationExportFormat } from '@/types/common';
import type {
  AnnotationConsistencyCheckPayload,
  AnnotationCreatePayload,
  AnnotationCreateResult,
  AnnotationListQuery,
  AnnotationQualityCheckRecord,
  AnnotationQualityOverview,
  AnnotationSpecCheckPayload,
  AnnotationSubmitPayload,
  AnnotationSubmitResult,
  AnnotationSyncResult,
  AnnotationTask,
  AnnotationTaskDetail,
} from '@/types/annotation';

const BASE = '/api/annotations';

/** J1 创建标注任务（AN-01/02，含 Label Studio 项目/任务同步） */
export function createAnnotationTask(body: AnnotationCreatePayload) {
  return postRequest<AnnotationCreateResult>(BASE, body);
}

/** J2 标注任务分页列表（AN-02） */
export function listAnnotationTasks(query: AnnotationListQuery) {
  return getRequest<PageResult<AnnotationTask>>(BASE, query);
}

/** J3 标注任务详情 */
export function getAnnotationTask(annotationId: string) {
  return getRequest<AnnotationTaskDetail>(`${BASE}/${encodeURIComponent(annotationId)}`);
}

/** J4 提交标注结果（AN-03） */
export function submitAnnotation(annotationId: string, body: AnnotationSubmitPayload) {
  return postRequest<AnnotationSubmitResult>(
    `${BASE}/${encodeURIComponent(annotationId)}/submit`,
    body,
  );
}

/** J5 与 Label Studio 同步（AN-01：拉取标注结果/状态） */
export function syncAnnotationTask(annotationId: string) {
  return postRequest<AnnotationSyncResult>(
    `${BASE}/${encodeURIComponent(annotationId)}/sync`,
  );
}

/** J6 导出标注数据（AN-05：label_studio/json/csv） */
export function exportAnnotationData(
  annotationId: string,
  format: AnnotationExportFormat,
): Promise<DownloadResult> {
  const ext = format === 'label_studio' ? 'json' : format;
  return downloadRequest(
    `${BASE}/${encodeURIComponent(annotationId)}/export?format=${encodeURIComponent(format)}`,
    `annotation-${annotationId}.${ext}`,
  );
}

/** R1 标注规范检查 + 质量评分（AN-04，阈值 0.85） */
export function runAnnotationSpecCheck(annotationId: string, body: AnnotationSpecCheckPayload) {
  return postRequest<AnnotationQualityCheckRecord>(
    `${BASE}/${encodeURIComponent(annotationId)}/quality-check`,
    body,
  );
}

/** R2 一致性验证（多标注员 / 人机交叉 Kappa，≥0.8 判定一致性良好） */
export function runAnnotationConsistencyCheck(
  annotationId: string,
  body: AnnotationConsistencyCheckPayload = {},
) {
  return postRequest<AnnotationQualityCheckRecord>(
    `${BASE}/${encodeURIComponent(annotationId)}/consistency-check`,
    body,
  );
}

/** R3 质量概览（最新评分 + 历史检查记录） */
export function getAnnotationQuality(annotationId: string) {
  return getRequest<AnnotationQualityOverview>(
    `${BASE}/${encodeURIComponent(annotationId)}/quality`,
  );
}
