/** 语义坐标系类型 —— 契约《docs/API契约-语义记忆.md》SC-01~SC-22 */

/** 语义领域（SC-01 query / SC-02 body） */
export type SemanticDomain = 'occupational_hygiene' | 'atmospheric_env' | 'general';

/** 条目状态：draft 仅供维护界面预览 / confirmed 运行时消费 / disabled 全链路不可见 */
export type SemanticStatus = 'draft' | 'confirmed' | 'disabled';

/** 表单关联类型（SC-15） */
export type SemanticRelationType = 'DEPENDS_ON' | 'SUMMARIZES' | 'REFERENCES';

/** SC-19 关系来源：builtin=GBZ 331 内置常量 / custom=自定义关系 */
export type SemanticRelationSource = 'builtin' | 'custom';

/** 图谱 / 嵌入后端形态：Neo4j 不可达降级 memory；嵌入为 chroma 或 local 兜底 */
export type SemanticBackend = 'neo4j' | 'memory' | 'chroma' | 'local';

/** 分页查询通用参数 */
export interface SemanticPageQuery {
  page?: number;
  page_size?: number;
}

/* ------------------------------------------------------------------ */
/* 1.1 领域语义条目（terms）                                            */
/* ------------------------------------------------------------------ */

/** SC-01 查询参数 */
export interface SemanticTermListQuery extends SemanticPageQuery {
  domain?: SemanticDomain;
  status?: SemanticStatus;
  /** 术语 / 别名 / 定义模糊匹配 */
  keyword?: string;
}

/** SemanticTerm（契约 1.1） */
export interface SemanticTerm {
  term_id: string;
  domain: SemanticDomain;
  term: string;
  aliases: string[] | null;
  definition: string;
  usage_note: string | null;
  status: SemanticStatus;
  match_count: number;
  /** 最近嵌入时间；编辑后置空待重新嵌入 */
  embedded_at: string | null;
  created_by: string | null;
  created_at: string;
  updated_at: string | null;
}

/** SC-02 请求体（term+domain 唯一，重复返回 40901） */
export interface SemanticTermPayload {
  domain: SemanticDomain;
  term: string;
  aliases?: string[];
  definition: string;
  usage_note?: string;
}

/** SC-03 请求体（SC-02 可选字段；embedded_at 更新后置空） */
export type SemanticTermUpdatePayload = Partial<SemanticTermPayload>;

/** SC-05 批量状态请求体 */
export interface SemanticBatchStatusPayload {
  ids: string[];
  status: SemanticStatus;
}

/* ------------------------------------------------------------------ */
/* 1.2 模板表单语义（form profile，每模板一条）                          */
/* ------------------------------------------------------------------ */

/** SemanticProfile（契约 1.2） */
export interface SemanticProfile {
  profile_id: string;
  template_id: string;
  scenario: string;
  purpose: string;
  keywords: string[] | null;
  status: SemanticStatus;
  embedded_at: string | null;
  updated_at: string | null;
}

/** SC-07 upsert 请求体 */
export interface SemanticProfilePayload {
  scenario: string;
  purpose: string;
  keywords?: string[];
  status?: SemanticStatus;
}

/* ------------------------------------------------------------------ */
/* 1.3 字段填写规则（field rules）                                       */
/* ------------------------------------------------------------------ */

/** SC-08 查询参数（template_id 必填） */
export interface SemanticFieldRuleListQuery extends SemanticPageQuery {
  template_id: string;
  status?: SemanticStatus;
}

/** SemanticFieldRule（契约 1.3） */
export interface SemanticFieldRule {
  rule_id: string;
  template_id: string;
  field_key: string;
  field_label: string;
  rule_text: string;
  examples: string | null;
  unit: string | null;
  /** 额外精确匹配别名（match_terms） */
  match_terms: string[] | null;
  status: SemanticStatus;
  match_count: number;
  embedded_at: string | null;
  created_at: string;
  updated_at: string | null;
}

/** SC-09 请求体（template_id+field_key 唯一，重复 40901） */
export interface SemanticFieldRulePayload {
  template_id: string;
  field_key: string;
  field_label: string;
  rule_text: string;
  examples?: string;
  unit?: string;
  match_terms?: string[];
  status?: SemanticStatus;
}

/** SC-10 请求体 */
export type SemanticFieldRuleUpdatePayload = Partial<Omit<SemanticFieldRulePayload, 'template_id'>>;

/** SC-12 批量状态请求体 */
export type SemanticFieldRuleBatchPayload = SemanticBatchStatusPayload;

/** SC-13 响应 data：按模板 Schema 全部字段一键生成草稿规则（已存在跳过） */
export interface SemanticBootstrapResult {
  created: number;
  skipped: number;
}

/* ------------------------------------------------------------------ */
/* 1.4 表单间关联关系（relations）                                       */
/* ------------------------------------------------------------------ */

/** SC-14 查询参数 */
export interface SemanticRelationListQuery extends SemanticPageQuery {
  status?: SemanticStatus;
  /** 按源 / 目标表单号过滤 */
  form_no?: string;
}

/** SemanticRelation（契约 1.4） */
export interface SemanticRelation {
  relation_id: string;
  source_form_no: string;
  target_form_no: string;
  rel_type: SemanticRelationType;
  rationale: string | null;
  status: SemanticStatus;
  created_at: string;
  updated_at: string | null;
}

/** SC-15 请求体（三元组唯一） */
export interface SemanticRelationPayload {
  source_form_no: string;
  target_form_no: string;
  rel_type: SemanticRelationType;
  rationale?: string;
}

/** SC-16 请求体 */
export type SemanticRelationUpdatePayload = Partial<SemanticRelationPayload>;

/** SC-18 响应 data：内置 GBZ 331 常量 + confirmed 自定义关系合并同步（MERGE 幂等） */
export interface SemanticRelationSyncResult {
  backend: SemanticBackend;
  nodes: number;
  edges: number;
  custom_edges: number;
}

/** SC-19 related 数组元素（direction 契约未限定枚举，常见 upstream/downstream） */
export interface SemanticRelatedFormItem {
  direction: string;
  rel_type: string;
  form_no: string;
  title: string;
  rationale: string | null;
  source: SemanticRelationSource;
}

/** SC-19 响应 data：合并视图（内置常量 + confirmed 自定义；Neo4j 优先、降级内存） */
export interface SemanticRelatedFormsResult {
  form_no: string;
  backend: SemanticBackend;
  related: SemanticRelatedFormItem[];
}

/* ------------------------------------------------------------------ */
/* 1.5 嵌入知识库与运行时预览                                            */
/* ------------------------------------------------------------------ */

/** SC-21 单类条目嵌入统计 */
export interface SemanticEmbedCategoryStatus {
  confirmed: number;
  embedded: number;
}

/** SC-21 响应 data */
export interface SemanticEmbedStatus {
  backend: SemanticBackend;
  terms: SemanticEmbedCategoryStatus;
  field_rules: SemanticEmbedCategoryStatus;
  form_profiles: SemanticEmbedCategoryStatus;
}

/** SC-20 响应 data：嵌入各类条目数 */
export interface SemanticEmbedResult {
  backend: SemanticBackend;
  terms: number;
  field_rules: number;
  form_profiles: number;
}

/** SC-22 请求体键值对 */
export interface SemanticMatchPair {
  key: string;
  value: string;
}

/** SC-22 请求体 */
export interface SemanticMatchPreviewPayload {
  template_id: string;
  pairs: SemanticMatchPair[];
}

/** SC-22 直接填写项（≥ 阈值，structured 置信 1.0） */
export interface SemanticMatchDirectItem {
  field_key: string;
  field_label: string;
  value: string;
  /** 命中依据（术语 / 别名 / match_terms 等） */
  matched_by: string;
}

/** SC-22 转 LLM 填报项（低于阈值，携带规则摘要扩充提示词） */
export interface SemanticMatchLlmPendingItem {
  field_key: string;
  field_label: string;
  rule_summary: string;
}

/** SC-22 响应 data */
export interface SemanticMatchPreviewResult {
  direct: SemanticMatchDirectItem[];
  llm_pending: SemanticMatchLlmPendingItem[];
  /** 直接填写阈值（SEMANTIC_MATCH_DIRECT_THRESHOLD，默认 0.95） */
  threshold: number;
}
