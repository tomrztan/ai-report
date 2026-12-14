/** 系统日志 API —— 契约 K1~K5（SYS-03~07，全部支持 trace_id 联查） */
import { getRequest } from './http';
import type { PageResult } from '@/types/common';
import type {
  AgentLog,
  AgentLogDetail,
  AgentLogQuery,
  AuditLog,
  AuditLogQuery,
  LlmLog,
  LlmLogQuery,
  TaskLog,
  TaskLogQuery,
} from '@/types/log';

/** K1 Agent 调用日志列表 */
export function listAgentLogs(query: AgentLogQuery) {
  return getRequest<PageResult<AgentLog>>('/api/logs/agent', query);
}

/** K2 Agent 调用详情（原始请求/响应，已脱敏） */
export function getAgentLog(logId: string) {
  return getRequest<AgentLogDetail>(`/api/logs/agent/${encodeURIComponent(logId)}`);
}

/** K3 LLM API 调用日志列表 */
export function listLlmLogs(query: LlmLogQuery) {
  return getRequest<PageResult<LlmLog>>('/api/logs/llm', query);
}

/** K4 审核日志列表 */
export function listAuditLogs(query: AuditLogQuery) {
  return getRequest<PageResult<AuditLog>>('/api/logs/audit', query);
}

/** K5 检测任务操作日志列表 */
export function listTaskLogs(query: TaskLogQuery) {
  return getRequest<PageResult<TaskLog>>('/api/logs/tasks', query);
}

/** ID-1 trace_id 候选建议（下拉模糊匹配，来源 llm_api_logs 去重） */
export async function suggestTraceIds(keyword?: string): Promise<string[]> {
  const data = await getRequest<{ items: string[] }>(
    '/api/logs/traces',
    keyword ? { keyword } : {},
  );
  return data.items;
}

/** ID-2 session_id 候选建议（下拉模糊匹配，来源 thinking_records 去重） */
export async function suggestSessionIds(keyword?: string): Promise<string[]> {
  const data = await getRequest<{ items: string[] }>(
    '/api/logs/sessions',
    keyword ? { keyword } : {},
  );
  return data.items;
}

/** ID-3 result_id/audit_id 候选建议（下拉模糊匹配，来源 ai_results 去重，两者同值域） */
export async function suggestResultIds(keyword?: string): Promise<string[]> {
  const data = await getRequest<{ items: string[] }>(
    '/api/logs/result-ids',
    keyword ? { keyword } : {},
  );
  return data.items;
}
