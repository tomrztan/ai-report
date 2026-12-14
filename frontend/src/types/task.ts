/** 检测任务类型 —— 契约 A1~A5 */
import type { DetectionType, TaskStatus } from './common';

/** A2 items 元素 / A3 详情基础 */
export interface DetectionTask {
  task_id: string;
  task_no: string;
  client_name: string;
  detection_type: DetectionType;
  industry_type: string | null;
  task_status: TaskStatus;
  created_at: string;
}

/** A3 任务详情 */
export interface DetectionTaskDetail extends DetectionTask {
  process_desc: string | null;
  creator_id: string | null;
  materials_count: number;
  ai_results_count: number;
  reports_count: number;
  updated_at: string | null;
}

/** A1 创建任务请求体 */
export interface DetectionTaskCreatePayload {
  client_name: string;
  detection_type?: DetectionType;
  industry_type?: string;
  process_desc?: string;
}

/** A1 响应 data */
export interface DetectionTaskCreateResult {
  task_id: string;
  task_no: string;
  task_status: TaskStatus;
  created_at: string;
}

/** A2 查询参数 */
export interface DetectionTaskListQuery {
  status?: TaskStatus;
  industry_type?: string;
  keyword?: string;
  page?: number;
  page_size?: number;
}

/** A4 更新任务请求体（A1 字段子集 + 合法状态流转） */
export interface DetectionTaskUpdatePayload {
  client_name?: string;
  detection_type?: DetectionType;
  industry_type?: string;
  process_desc?: string;
  task_status?: TaskStatus;
}

/** A5 响应 data */
export interface DetectionTaskDeleteResult {
  task_id: string;
  deleted: boolean;
  cascaded: {
    materials: number;
    split_results: number;
  };
}
