/** 上下文记忆类型 —— 契约《docs/API契约-语义记忆.md》MC-01~MC-06 */
import type { GenerationType, PageResult } from './common';

/** MemoryInteraction（MC-02 items；finalize 阶段 memory_record 自动写入） */
export interface MemoryInteraction {
  interaction_id: string;
  user_id: string;
  session_id: string | null;
  summary: string;
  generation_type: GenerationType | string;
  template_ids: string[] | null;
  /** 结果：success / failed / null（未知值原样展示） */
  outcome: string | null;
  trace_id: string | null;
  created_at: string;
}

/** MemoryTaskState（MC-04 items；用户 + scope 唯一，记录最近模板 / 最近会话 / 阶段） */
export interface MemoryTaskState {
  state_id: string;
  user_id: string;
  scope: string;
  state_json: Record<string, unknown>;
  updated_at: string | null;
}

/** 开放偏好 JSON 的用户偏好（M1/M2 /api/preferences；preferences_json 键不受固定结构限制） */
export interface UserPreferencesOpen {
  user_id: string | null;
  preferences_json: Record<string, unknown>;
  default_template_id: string | null;
  updated_at: string | null;
}

/** MC-01 响应 data：偏好 + 最近交互（≤5）+ 活动任务状态汇总（observe 注入同源视图） */
export interface MemoryOverview {
  preferences: UserPreferencesOpen | null;
  interactions: MemoryInteraction[];
  /** 兼容数组 / 历史单对象两种形态，页面侧统一归一为数组 */
  task_state: MemoryTaskState[] | MemoryTaskState | null;
}

/** MC-02 查询参数 */
export interface MemoryInteractionListQuery {
  user_id?: string;
  page?: number;
  page_size?: number;
}

/** MC-04 查询参数 */
export interface MemoryTaskStateListQuery {
  user_id?: string;
  page?: number;
  page_size?: number;
}

/** MC-02 响应（复用统一分页结构） */
export type MemoryInteractionPage = PageResult<MemoryInteraction>;

/** MC-04 响应（复用统一分页结构） */
export type MemoryTaskStatePage = PageResult<MemoryTaskState>;

/** MC-06 请求体：规则式提取「记住…/以后…」偏好语句（不调用 LLM） */
export interface MemoryPreferenceExtractPayload {
  user_id: string;
  text: string;
  /** true 时并入 user_preferences.preferences_json */
  apply?: boolean;
}

/** MC-06 提取出的偏好键值 */
export interface ExtractedPreference {
  key: string;
  value: string;
}

/** MC-06 响应 data */
export interface PreferenceExtractResult {
  extracted: ExtractedPreference[];
  applied: boolean;
}
