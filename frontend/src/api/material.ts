/** 资料处理 API —— 契约 B1~B5（DP-01~05、LIM-01） */
import { deleteRequest, getRequest, patchRequest, postRequest, uploadRequest } from './http';
import type { PageResult } from '@/types/common';
import type {
  Material,
  MaterialTaskBindPayload,
  MaterialDetail,
  MaterialListQuery,
  MaterialParseResult,
  MaterialUploadContext,
  MaterialUploadResult,
} from '@/types/material';

const BASE = '/api/materials';

/**
 * B1 上传原始资料（multipart，≤10 文件）
 * @param files 文件列表，超过 10 个由调用方先行校验禁用
 * @param context 关联上下文，taskId / sessionId 二者至少其一（缺省后端返回 40001）
 */
export function uploadMaterials(
  files: File[],
  context: MaterialUploadContext,
  onProgress?: (percent: number) => void,
) {
  const formData = new FormData();
  files.forEach((file) => formData.append('files[]', file));
  if (context.taskId) formData.append('task_id', context.taskId);
  if (context.sessionId) formData.append('session_id', context.sessionId);
  // 同名资料覆盖（2026-10-24）：首次上传命中重名时后端跳过并返回 duplicates，
  // 用户确认覆盖后携 overwrite=true 重传
  if (context.overwrite) formData.append('overwrite', 'true');
  return uploadRequest<MaterialUploadResult>(BASE, formData, onProgress);
}

/** B2 资料分页列表 */
export function listMaterials(query: MaterialListQuery) {
  return getRequest<PageResult<Material>>(BASE, query);
}

/** B3 资料详情 + 解析内容 + 拆分结果 */
export function getMaterial(materialId: string) {
  return getRequest<MaterialDetail>(`${BASE}/${encodeURIComponent(materialId)}`);
}

/** B4 触发解析流水线（DP-01→04，异步执行需轮询 B3） */
export function parseMaterial(materialId: string) {
  return postRequest<MaterialParseResult>(`${BASE}/${encodeURIComponent(materialId)}/parse`);
}

/** B6 资料绑定/解绑检测任务（taskId=null 解绑） */
export function bindMaterialTask(materialId: string, taskId: string | null) {
  const payload: MaterialTaskBindPayload = { task_id: taskId };
  return patchRequest<Material>(`${BASE}/${encodeURIComponent(materialId)}`, payload);
}

/** B5 删除资料（级联删拆分片段） */
export function deleteMaterial(materialId: string) {
  return deleteRequest<{ material_id: string; deleted: boolean }>(
    `${BASE}/${encodeURIComponent(materialId)}`,
  );
}
