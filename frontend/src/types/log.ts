/** 系统日志与健康检查类型 —— 契约 K1~K5 / L1~L2 / M1~M2（SYS-01~07） */

/** 通用日期区间 + 分页 */
export interface LogDateRangeQuery {
  start_date?: string;
  end_date?: string;
  page?: number;
  page_size?: number;
}

/** K1 查询参数（SYS-03） */
export interface AgentLogQuery extends LogDateRangeQuery {
  session_id?: string;
  agent_type?: string;
  operation?: string;
  status?: string;
  trace_id?: string;
}

/** K1 items 元素 */
export interface AgentLog {
  log_id: string;
  session_id: string | null;
  agent_type: string;
  operation: string;
  status: string;
  duration_ms: number | null;
  error_message: string | null;
  trace_id: string | null;
  created_at: string;
}

/** K2 响应 data */
export interface AgentLogDetail extends AgentLog {
  request_payload: Record<string, unknown> | string | null;
  response_payload: Record<string, unknown> | string | null;
}

/** K3 查询参数（SYS-04） */
export interface LlmLogQuery extends LogDateRangeQuery {
  model?: string;
  endpoint?: string;
  biz_success?: boolean;
  trace_id?: string;
  error_code?: number;
}

/** K3 items 元素（列表不含 payload） */
export interface LlmLog {
  log_id: string;
  trace_id: string | null;
  model: string;
  endpoint: string;
  duration_ms: number | null;
  token_usage: Record<string, number> | null;
  biz_success: boolean;
  error_code: number | null;
  retry_seq: number;
  created_at: string;
}

/** K4 查询参数（SYS-05） */
export interface AuditLogQuery extends LogDateRangeQuery {
  audit_id?: string;
  result_id?: string;
  operator?: string;
  result?: string;
  operation?: string;
  trace_id?: string;
}

/** K4 items 元素 */
export interface AuditLog {
  log_id: string;
  audit_id: string | null;
  result_id: string | null;
  operator_id: string | null;
  operation: string;
  trigger_type: string | null;
  result: string;
  comment: string | null;
  trace_id: string | null;
  created_at: string;
}

/** K5 查询参数（SYS-06） */
export interface TaskLogQuery extends LogDateRangeQuery {
  task_id?: string;
  operation?: string;
  operator?: string;
  trace_id?: string;
}

/** K5 items 元素 */
export interface TaskLog {
  log_id: string;
  task_id: string | null;
  bill_no: string | null;
  operation: string;
  operator_id: string | null;
  detail: string | null;
  trace_id: string | null;
  created_at: string;
}

/** L1 健康检查（SYS-01） */
export interface HealthStatus {
  status: 'ok' | 'degraded';
  checks: {
    database: 'up' | 'down';
    llm: 'up' | 'down' | 'fallback';
    vector_db: 'up' | 'down';
  };
  version: string;
  uptime_seconds: number;
}

/** M1/M2 用户偏好（AG-09） */
export interface UserPreferences {
  user_id: string | null;
  preferences_json: {
    thinking_default?: boolean;
    industry_defaults?: Record<string, unknown>;
    field_memory?: Record<string, unknown>;
  };
  default_template_id: string | null;
  updated_at: string | null;
}
