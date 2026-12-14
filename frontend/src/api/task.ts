/** 检测任务 API —— 契约 A1~A5 */
import { deleteRequest, getRequest, postRequest, putRequest } from './http';
import type { PageResult } from '@/types/common';
import type {
  DetectionTask,
  DetectionTaskCreatePayload,
  DetectionTaskCreateResult,
  DetectionTaskDeleteResult,
  DetectionTaskDetail,
  DetectionTaskListQuery,
  DetectionTaskUpdatePayload,
} from '@/types/task';

const BASE = '/api/detection-tasks';

/** A1 创建检测任务 */
export function createDetectionTask(body: DetectionTaskCreatePayload) {
  return postRequest<DetectionTaskCreateResult>(BASE, body);
}

/** A2 任务分页列表 */
export function listDetectionTasks(query: DetectionTaskListQuery) {
  return getRequest<PageResult<DetectionTask>>(BASE, query);
}

/** A3 任务详情 */
export function getDetectionTask(taskId: string) {
  return getRequest<DetectionTaskDetail>(`${BASE}/${encodeURIComponent(taskId)}`);
}

/** A4 更新任务 */
export function updateDetectionTask(taskId: string, body: DetectionTaskUpdatePayload) {
  return putRequest<DetectionTaskDetail>(`${BASE}/${encodeURIComponent(taskId)}`, body);
}

/** A5 删除任务（级联删资料/拆分，保留日志） */
export function deleteDetectionTask(taskId: string) {
  return deleteRequest<DetectionTaskDeleteResult>(`${BASE}/${encodeURIComponent(taskId)}`);
}
