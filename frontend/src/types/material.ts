/** 资料处理类型 —— 契约 B1~B5（DP-01~05 / LIM-01） */
import type { MaterialFileType, ProcessingStatus } from './common';

/** 拆分片段（split_results） */
export interface MaterialSplit {
  split_id: string;
  content_type: string;
  content_text: string;
  metadata: Record<string, unknown> | null;
  page_no: number | null;
}

/** 解析后的结构化内容（raw_materials.parsed_content） */
export type ParsedContent = Record<string, unknown> | null;

/** B2 items 元素（B3 基础） */
export interface Material {
  material_id: string;
  task_id: string | null;
  session_id: string | null;
  filename: string;
  file_type: MaterialFileType;
  file_size: number;
  processing_status: ProcessingStatus;
  uploaded_at: string;
  error_message?: string | null;
}

/** B6 资料绑定/解绑检测任务载荷（task_id=null 解绑） */
export interface MaterialTaskBindPayload {
  task_id: string | null;
}

/** B3 资料详情 */
export interface MaterialDetail extends Material {
  file_path: string;
  parsed_content: ParsedContent;
  splits: MaterialSplit[];
}

/** B1 响应 data 单项 */
export interface MaterialUploadItem {
  material_id: string;
  filename: string;
  file_type: MaterialFileType;
  file_size: number;
  processing_status: ProcessingStatus;
  error?: string;
}

/** B1 同名资料查重命中（overwrite=false 时该文件跳过上传，等用户确认后覆盖重传） */
export interface MaterialDuplicateInfo {
  filename: string;
  existing_count: number;
  existing_material_ids?: string[];
  message?: string;
}

/** B1 响应 data */
export interface MaterialUploadResult {
  batch_id: string;
  items: MaterialUploadItem[];
  /** 同租户同名资料命中（2026-10-24：一个文件只保留一条解析记录，确认后覆盖） */
  duplicates?: MaterialDuplicateInfo[];
}

/**
 * B1 上传上下文：契约要求 `task_id` 与 `session_id` **二者至少其一**，
 * 否则后端返回 40001 参数错误。使用联合类型在编译期强制该约束。
 * `overwrite`：同名资料已存在时覆盖旧记录（级联删拆分片段后重新上传）。
 */
export type MaterialUploadContext =
  | { taskId: string; sessionId?: string; overwrite?: boolean }
  | { taskId?: string; sessionId: string; overwrite?: boolean };

/** B2 查询参数 */
export interface MaterialListQuery {
  task_id?: string;
  session_id?: string;
  file_type?: MaterialFileType;
  processing_status?: ProcessingStatus;
  page?: number;
  page_size?: number;
}

/** B4 响应 data */
export interface MaterialParseResult {
  material_id: string;
  processing_status: ProcessingStatus;
}
