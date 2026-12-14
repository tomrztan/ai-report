/** Agent 对话填报 API —— 契约 C1~C8 */
import { deleteRequest, downloadPostRequest, downloadRequest, getRequest, postRequest } from './http';
import { postSse, type SseStreamHandle } from './sse';
import type { DownloadResult } from './http';
import type { AiResultExportFormat, PageResult } from '@/types/common';
import type {
  AgentChatPayload,
  AgentSession,
  AgentSessionDetail,
  AgentSessionListQuery,
  AgentSubmitPayload,
  AgentSubmitResult,
  AgentStreamHandlers,
  AiResult,
  AiResultListItem,
  AgentThinkingRecord,
  RefillPayload,
  RefillResult,
  ThinkingQuery,
} from '@/types/agent';

const SESSION_BASE = '/api/agent/sessions';
const RESULT_BASE = '/api/ai-results';

/**
 * C1 Agent 对话（SSE 流式）
 * 返回 abort 句柄；事件帧通过 handlers 回调透出。
 */
export function streamAgentChat(payload: AgentChatPayload, handlers: AgentStreamHandlers) {
  return postSse('/api/agent/chat', payload, handlers);
}

/** C2 会话分页列表 */
export function listAgentSessions(query: AgentSessionListQuery) {
  return getRequest<PageResult<AgentSession>>(SESSION_BASE, query);
}

/** C3 会话详情 + 历史消息 */
export function getAgentSession(sessionId: string) {
  return getRequest<AgentSessionDetail>(`${SESSION_BASE}/${encodeURIComponent(sessionId)}`);
}

/** C4 删除会话（级联删思考记录/加载记录） */
export function deleteAgentSession(sessionId: string) {
  return deleteRequest<{ session_id: string; deleted: boolean }>(
    `${SESSION_BASE}/${encodeURIComponent(sessionId)}`,
  );
}

/** C5 提交填报结果（确认，触发校验与置信度审核） */
export function submitAgentResult(sessionId: string, body: AgentSubmitPayload) {
  return postRequest<AgentSubmitResult>(
    `${SESSION_BASE}/${encodeURIComponent(sessionId)}/submit`,
    body,
  );
}

/** C6 会话思考过程记录（按 step_seq 升序） */
export function listSessionThinking(sessionId: string, query?: ThinkingQuery) {
  return getRequest<PageResult<AgentThinkingRecord>>(
    `${SESSION_BASE}/${encodeURIComponent(sessionId)}/thinking`,
    query,
  );
}

/** C11 AI 结果分页列表（检测任务详情「已填报表单」；轻量概要） */
export function listAiResults(query: { task_id?: string; generation_type?: string; page?: number; page_size?: number }) {
  return getRequest<PageResult<AiResultListItem>>(RESULT_BASE, query);
}

/** C7 AI 结果详情（表单预览数据 + 置信度 + fill_stats + template_schema） */
export function getAiResult(resultId: string) {
  return getRequest<AiResult>(`${RESULT_BASE}/${encodeURIComponent(resultId)}`);
}

/** C9 补充填报：上传新材料后回填合并进已有结果（保守合并，人工编辑不覆盖） */
export function refillAiResult(resultId: string, body: RefillPayload) {
  return postRequest<RefillResult>(
    `${RESULT_BASE}/${encodeURIComponent(resultId)}/refill`,
    body,
  );
}

/** C8 AI 结果文件下载（P1 起支持 pdf / docx / xlsx；xlsx_original 按国标原表渲染，见 API契约-P1 3.2） */
export function downloadAiResult(
  resultId: string,
  format: AiResultExportFormat = 'pdf',
): Promise<DownloadResult> {
  return downloadRequest(
    `${RESULT_BASE}/${encodeURIComponent(resultId)}/download?format=${encodeURIComponent(format)}`,
    `ai-result-${resultId}.${format === 'xlsx_original' ? 'xlsx' : format}`,
  );
}

/** C10 批量打包下载（一键导出 zip，混合格式：国标模板原格式 Excel + 其余 PDF；契约 API契约-P1 §7） */
export function downloadAiResultsZip(resultIds: string[]): Promise<DownloadResult> {
  return downloadPostRequest(
    `${RESULT_BASE}/batch-download`,
    { result_ids: resultIds },
    `ai-results-${resultIds.length}.zip`,
  );
}

/** 便捷包装：仅需要 abort 能力时的空句柄 */
export function noopStreamHandle(): SseStreamHandle {
  return { abort: () => undefined };
}
