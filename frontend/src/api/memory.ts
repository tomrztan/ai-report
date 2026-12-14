/** 上下文记忆 API —— 契约《docs/API契约-语义记忆.md》MC-01~MC-07 + M2 偏好保存（开放 JSON） */
import { deleteRequest, getRequest, postRequest, putRequest } from './http';
import type {
  MemoryInteractionListQuery,
  MemoryInteractionPage,
  MemoryOverview,
  MemoryPreferenceExtractPayload,
  MemoryTaskStateListQuery,
  MemoryTaskStatePage,
  PreferenceExtractResult,
  UserPreferencesOpen,
} from '@/types/memory';

const BASE = '/api/memory';

/** MC-07 记忆用户 ID 候选（交互 + 任务状态两表去重并集，供 IdSelect 下拉模糊匹配） */
export async function listMemoryUserOptions(keyword?: string): Promise<string[]> {
  const data = await getRequest<{ items: string[] }>(`${BASE}/users`, keyword ? { keyword } : {});
  return data.items;
}

/** MC-01 偏好 + 最近交互（≤5）+ 活动任务状态汇总（observe 阶段注入内容的同源视图） */
export function getMemoryOverview(userId: string) {
  return getRequest<MemoryOverview>(`${BASE}/overview`, { user_id: userId });
}

/** MC-02 交互历史分页列表 */
export function listMemoryInteractions(query: MemoryInteractionListQuery) {
  return getRequest<MemoryInteractionPage>(`${BASE}/interactions`, query);
}

/** MC-03 删除交互记录 */
export function deleteMemoryInteraction(interactionId: string) {
  return deleteRequest<{ interaction_id: string }>(
    `${BASE}/interactions/${encodeURIComponent(interactionId)}`,
  );
}

/** MC-04 任务状态分页列表（用户 + scope 唯一） */
export function listMemoryTaskStates(query: MemoryTaskStateListQuery) {
  return getRequest<MemoryTaskStatePage>(`${BASE}/task-states`, query);
}

/** MC-05 删除任务状态 */
export function deleteMemoryTaskState(stateId: string) {
  return deleteRequest<{ state_id: string }>(
    `${BASE}/task-states/${encodeURIComponent(stateId)}`,
  );
}

/** MC-06 偏好语句提取（规则式、确定性；apply=true 时并入 preferences_json） */
export function extractMemoryPreferences(body: MemoryPreferenceExtractPayload) {
  return postRequest<PreferenceExtractResult>(`${BASE}/preferences/extract`, body);
}

/** M2 偏好保存（upsert）：preferences_json 为开放 JSON，供偏好 JSON 文本域整包保存 */
export function saveUserPreferencesJson(body: {
  preferences_json?: Record<string, unknown>;
  default_template_id?: string | null;
}) {
  return putRequest<UserPreferencesOpen>('/api/preferences', body);
}
