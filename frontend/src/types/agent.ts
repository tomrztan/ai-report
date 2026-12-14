/** Agent 对话填报类型 —— 契约 C1~C8 与 SSE 帧规范（AG-01~09） */
import type {
  GenerationType,
  ReviewStatus,
  ReviewStrategy,
  StepRunStatus,
  ThinkingPhase,
  ThinkingStep,
} from './common';

export type { ThinkingStep };

/** C2 items 元素（conversations） */
export interface AgentSession {
  session_id: string;
  title: string;
  template_id: string | null;
  task_id: string | null;
  thinking_enabled: boolean;
  status: string;
  last_message_preview: string | null;
  message_count: number;
  created_at: string;
  updated_at: string;
}

/** C2/C3 查询参数 */
export interface AgentSessionListQuery {
  user_id?: string;
  status?: string;
  keyword?: string;
  page?: number;
  page_size?: number;
}

/** 会话内消息（C3 messages 元素） */
export interface AgentHistoryMessage {
  role: 'user' | 'assistant' | 'system';
  content: string;
  /** 资料引用；历史存量数据可能为 string[]（material_id 即文件名），前端统一归一化 */
  files: Array<AgentMessageFile | string>;
  result_id?: string | null;
  /** C3 增强：assistant 消息关联的填报结果（可选，历史数据无） */
  result?: ResultDetail | null;
  /** C3 增强：同 trace_id 多模板批量结果（含自身，>1 条才输出，可选） */
  results?: ResultDetail[] | null;
  thinking?: AgentThinkingRecord[] | null;
  created_at: string;
}

/** C3 历史消息 result/results 元素（ai_results 轻量投影；不含 template_schema，FormPreview 按 result_id 懒拉 C7 补齐）。
 * G4 配套：多模板批量时 results[] 兄弟项可能省略 filled_data 键（消息级 result 恒携带），前端经 C7 详情懒拉回填。 */
export interface ResultDetail {
  result_id: string;
  task_id: string | null;
  session_id: string | null;
  template_id: string | null;
  template_name: string | null;
  generation_type: GenerationType;
  /** 模板渲染模式（国标附录 C 为 xlsx_placeholder，可原格式 Excel 导出） */
  render_mode: string | null;
  /** 填充数据（与模板 schema_json 同构）；results[] 兄弟项可能省略该键（视为空内容，FormPreview 经 C7 回填） */
  filled_data?: Record<string, unknown> | null;
  missing_fields: string[];
  confidence_score: number;
  confidence_details: ConfidenceDetails | null;
  review_strategy: ReviewStrategy;
  review_status: ReviewStatus;
  trace_id: string;
  created_at: string;
}

/** C3 响应 data */
export interface AgentSessionDetail extends AgentSession {
  messages: AgentHistoryMessage[];
  context: Record<string, unknown> | null;
  prompt_version_ids: string[] | null;
}

/** 消息内关联的资料引用 */
export interface AgentMessageFile {
  material_id: string;
  filename: string;
  file_type?: string;
  processing_status?: string;
}

/** C6 思考记录 items 元素（thinking_records） */
export interface AgentThinkingRecord {
  record_id: string;
  step_seq: number;
  step_phase: ThinkingPhase;
  step_content: string;
  /** 工具级子步骤为 JSON 字符串 {"agent","tool","input","output","status"} */
  detail: string | null;
  status: StepRunStatus;
  duration_ms: number | null;
  /** 执行角色（worker 标识），可选（C6 增强） */
  agent?: string | null;
  /** 工具标识，可选（C6 增强） */
  tool?: string | null;
  created_at: string;
}

/** C6 查询参数 */
export interface ThinkingQuery {
  result_id?: string;
  trace_id?: string;
  page?: number;
  page_size?: number;
}

/** C1 请求体 */
export interface AgentChatPayload {
  message: string;
  session_id?: string;
  template_id?: string;
  /** 批量填报模板，≤20，超限 40002 */
  template_ids?: string[];
  task_id?: string;
  thinking?: boolean;
  /** 已上传资料 material_id 数组 */
  files?: string[];
  /** LLM 供应商（deepseek / glm / qwen），缺省用系统默认（LLM_PROVIDER） */
  llm_provider?: string;
}

/** C11 AI 结果列表项（检测任务详情「已填报表单」；轻量概要，不含 filled_data/template_schema） */
export interface AiResultListItem {
  result_id: string;
  task_id: string | null;
  session_id: string | null;
  template_id: string | null;
  template_name: string | null;
  generation_type: GenerationType;
  confidence_score: number;
  review_strategy: ReviewStrategy;
  review_status: ReviewStatus;
  trace_id: string;
  created_at: string;
}

/** C7 / SSE result 帧共用：AI 结果（表单预览数据 + 置信度） */
export interface AiResult {
  result_id: string;
  task_id: string | null;
  session_id: string | null;
  template_id: string | null;
  generation_type: GenerationType;
  /** content 即 filled_data，与模板 schema_json 同构；允许空对象形态（G4：C3 兄弟项 filled_data 被裁剪时，经 C7 详情回填） */
  content: Record<string, unknown>;
  /** C7 响应附带：content 的别名键（后端 result_to_detail 同时输出两键，回退链兜底用） */
  filled_data?: Record<string, unknown> | null;
  confidence_score: number;
  confidence_details: ConfidenceDetails | null;
  review_strategy: ReviewStrategy;
  review_status: ReviewStatus;
  missing_fields: string[];
  trace_id: string;
  created_at?: string;
  /** C7 详情响应附带：填报统计（SSE 帧不含，按需经 getAiResult 拉取） */
  fill_stats?: FillStats;
  /** C7 详情响应附带：模板 schema_json（缺失时回退 JSON 视图） */
  template_schema?: Record<string, unknown> | null;
  /** SSE result 帧附带：模板渲染模式（国标附录 C 为 xlsx_placeholder，可原格式导出） */
  render_mode?: string | null;
  /** SSE result 帧附带：模板名称（多模板批量卡片标题展示） */
  template_name?: string | null;
  /** C5 响应附带：人工编辑过的字段键清单（含历史提交并集） */
  manual_edited_fields?: string[];
}

/** 低置信字段（<0.85，对齐审核分级口径） */
export interface FillStatsLowConfidenceField {
  field: string;
  label: string;
  confidence: number;
  source: string | null;
}

/** 未填字段（保留占位） */
export interface FillStatsMissingField {
  field: string;
  label: string;
  required: boolean;
}

/** 表格行数摘要（表格不计入字段总数） */
export interface FillStatsTableSummary {
  section_key: string;
  row_count: number;
}

/** 填报结果统计（契约 C7 扩展）：总字段 / 已填 / 低置信 / 未填 + 字段名单 */
export interface FillStats {
  total_fields: number;
  filled_count: number;
  low_confidence_fields: FillStatsLowConfidenceField[];
  missing_fields: FillStatsMissingField[];
  table_summary: FillStatsTableSummary[];
}

/** 置信度明细（CF-01：实体识别/关系抽取/逻辑推理/数据完整性） */
export interface ConfidenceDetails {
  entity_score?: number;
  relation_score?: number;
  logic_score?: number;
  completeness_score?: number;
  /** 填报来源统计（后端逐步上线；缺失/结构不符时前端经 unknown 守卫降级为不展示） */
  fill_sources?: FillSourcesSummary | null;
  [key: string]: unknown;
}

/**
 * 填报来源统计（confidence_details.fill_sources）：
 * 各来源命中的字段数计数，0 值项前端不展示；历史复用附带溯源信息。
 * 后端未上线时该键整体缺失——渲染路径必须零影响（不得报错）。
 */
export interface FillSourcesSummary {
  /** 规则/语义白名单精确命中字段数 */
  rule_matched?: number;
  /** 同会话上游表单历史复用字段数 */
  history?: number;
  /** LLM 抽取字段数 */
  llm?: number;
  /** 待补（缺失）字段数 */
  missing?: number;
  /** 历史复用来源结果 ID（溯源用，可选） */
  history_result_id?: string | null;
  /** 历史结果填写时间（ISO 字符串，可选；Tooltip 展示） */
  history_filled_at?: string | null;
}

/* ------------------------------------------------------------------ */
/* QL-06 前端证据透明化（QL-01 字段级证据 / QL-03 待补清单）              */
/* 旧 ai_results 的 confidence_details 无这些键：全部可选，渲染零影响；   */
/* 运行时收窄守卫见 utils/recordGuards.ts（unknown + 类型守卫，零 any）   */
/* ------------------------------------------------------------------ */

/** 字段证据状态（QL-01）：verified=引文与原文一致；unverified=机器未能证实；no_evidence=未绑定证据引文 */
export type EvidenceState = 'verified' | 'unverified' | 'no_evidence';

/** 待补原因五分类（QL-03 classify_missing_fields） */
export type PendingFieldReason =
  | 'not_found'
  | 'weak_signal'
  | 'invalid_type'
  | 'unverified'
  | 'unknown';

/** 字段级证据条目（confidence_details.evidence[] 元素；后端契约键为 field/source/evidence/confidence/evidence_state，见 confidence_service.py —— 前端模型以 key 承载契约 field，旧数据兼容读 key） */
export interface FieldEvidence {
  /** 字段 key（承载后端契约键 field；旧数据兼容读 key） */
  key: string;
  /** 证据来源标识（如 llm_verified） */
  source?: string | null;
  /** 证据置信度 */
  confidence?: number | null;
  /** LLM 引文摘录（原文片段；服务端逐字校验一致才计 verified） */
  evidence?: string | null;
  evidence_state?: EvidenceState | null;
}

/** 待补字段条目（confidence_details.pending_fields.fields[] 元素） */
export interface PendingField {
  key: string;
  /** 展示名（缺失时界面回退 key） */
  label?: string | null;
  reason?: PendingFieldReason | null;
}

/** QL-01 证据统计摘要（confidence_details.extract_evidence） */
export interface ExtractEvidenceSummary {
  verified_count?: number;
  unverified_count?: number;
  /** unverified 建议重抽的字段名单 */
  reextract_candidates?: string[];
}

/** QL-03 待补清单（confidence_details.pending_fields） */
export interface PendingFieldsSummary {
  fields?: PendingField[];
  count?: number;
}

/** C5 提交填报结果请求体 */
export interface AgentSubmitPayload {
  result_id: string;
  filled_data: Record<string, unknown>;
  confirm: boolean;
}

/** C5 响应 data */
export interface AgentSubmitResult {
  result_id: string;
  review_strategy: ReviewStrategy;
  review_status: ReviewStatus;
  confidence_score: number;
  task_status: string;
  manual_edited_fields?: string[];
  fill_stats?: FillStats;
}

/** C9 补充填报请求体（material_ids 与 additional_text 至少其一；材料须同会话/任务；>10 返回 40002） */
export interface RefillPayload {
  /** 补充资料 material_id 清单（与 additional_text 至少提供其一） */
  material_ids?: string[];
  /** 补充文本描述（增量合并：仅覆盖原值为空的字段；「覆盖/修改 XXX: 值」句式可显式覆盖） */
  additional_text?: string;
  /** 补充覆盖值（仅对空字段生效，不覆盖已填与人工编辑字段） */
  overrides?: Record<string, unknown>;
}

/** C9 响应 data：更新后的完整结果 + 统计 + 合并摘要 */
export interface RefillResult extends AiResult {
  fill_stats: FillStats;
  refill_summary?: {
    filled_fields: string[];
    appended_rows: number;
    skipped_protected: string[];
  };
}

/* ------------------------------------------------------------------ */
/* SSE 帧类型（契约 2.1，P0 冻结）                                      */
/* ------------------------------------------------------------------ */

export type SseEventName =
  | 'session'
  | 'thinking'
  | 'message'
  | 'result'
  | 'error'
  | 'done';

/** session 帧 */
export interface SseSessionFrame {
  session_id: string;
  trace_id: string;
}

/** thinking 帧 */
export interface SseThinkingFrame {
  step_seq: number;
  step_phase: ThinkingPhase;
  step_content: string;
  status: StepRunStatus;
  duration_ms: number | null;
  detail?: string | null;
  /** 执行角色（worker 标识），可选（帧增强） */
  agent?: string | null;
  /** 工具标识，可选（帧增强） */
  tool?: string | null;
}

/** message 帧（正文增量，Markdown） */
export interface SseMessageFrame {
  delta: string;
}

/** result 帧 */
export interface SseResultFrame {
  result_id: string;
  template_id: string | null;
  generation_type: GenerationType;
  /** 模板渲染模式（国标附录 C 为 xlsx_placeholder，可原格式 Excel 导出） */
  render_mode?: string | null;
  /** 模板名称（多模板批量卡片区分展示） */
  template_name?: string | null;
  filled_data: Record<string, unknown>;
  missing_fields: string[];
  confidence_score: number;
  confidence_details: ConfidenceDetails | null;
  review_strategy: ReviewStrategy;
  review_status: ReviewStatus;
  preview_url: string;
  download_url: string;
  /** 多模板批量填报（AG-02）：各模板完整结果数组；顶层字段 = 首个结果（单模板无此键） */
  results?: SseResultFrame[];
}

/** error 帧 */
export interface SseErrorFrame {
  code: number;
  message: string;
}

/** done 帧 */
export interface SseDoneFrame {
  session_id: string;
  trace_id: string;
  duration_ms: number;
}

/** SSE 帧统一载荷 */
export type SseFramePayload =
  | SseSessionFrame
  | SseThinkingFrame
  | SseMessageFrame
  | SseResultFrame
  | SseErrorFrame
  | SseDoneFrame;

/** SSE 事件回调集合 */
export interface AgentStreamHandlers {
  onSession?: (frame: SseSessionFrame) => void;
  onThinking?: (frame: SseThinkingFrame) => void;
  onMessage?: (frame: SseMessageFrame) => void;
  onResult?: (frame: SseResultFrame) => void;
  onError?: (frame: SseErrorFrame) => void;
  onDone?: (frame: SseDoneFrame) => void;
}

/** 前端会话消息视图模型（含流式态） */
export interface ChatMessageView {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  files: AgentMessageFile[];
  /** 流式状态 */
  status: 'sending' | 'streaming' | 'done' | 'error';
  thinking: ThinkingStep[];
  result: AiResult | null;
  /** 多模板批量填报（AG-02）：各模板完整结果（单模板/历史会话无此字段） */
  results?: AiResult[];
  errorMessage?: string;
  traceId?: string;
  createdAt: string;
}
