/** 枚举中文文案集中定义（界面统一使用中文文案、英文标识符） */
import type {
  AnnotationQualityCheckType,
  AnnotationTaskStatus,
  AnnotationType,
  ArchiveMatchType,
  ArchiveStatus,
  CertStatus,
  ChartType,
  ComplianceCheckType,
  DetectionType,
  ExportFileFormat,
  FeedbackStatus,
  FeedbackType,
  GenerationStatus,
  GenerationType,
  HazardCategory,
  LimitType,
  MaterialFileType,
  ModelVersionType,
  OptimizationType,
  PersonType,
  ProcessingStatus,
  ReportType,
  ServiceType,
  StandardStatus,
  StandardSystem,
  StandardType,
  StepPhase,
  TaskStatus,
  TemplateChangeType,
  VerifyStatus,
} from '@/types/common';
import type {
  SemanticBackend,
  SemanticDomain,
  SemanticRelationSource,
  SemanticRelationType,
  SemanticStatus,
} from '@/types/semantic';
import type { PendingFieldReason } from '@/types/agent';

export const DETECTION_TYPE_TEXT: Record<DetectionType, string> = {
  commission: '委托检测',
  periodic: '定期检测',
  evaluation: '评价检测',
  other: '其他',
};

export const TASK_STATUS_TEXT: Record<TaskStatus, string> = {
  pending: '待填报',
  filled: '已填报',
  reviewed: '已审核',
  approved: '已通过',
  rejected: '已驳回',
  archived: '已归档',
};

/** 任务状态机（DT-06）合法流转 */
export const TASK_STATUS_FLOW: Record<TaskStatus, TaskStatus[]> = {
  pending: ['filled', 'archived'],
  filled: ['reviewed', 'archived'],
  reviewed: ['approved', 'rejected', 'archived'],
  approved: ['archived'],
  rejected: ['filled', 'archived'],
  archived: [],
};

export const TASK_STATUS_COLOR: Record<TaskStatus, string> = {
  pending: 'default',
  filled: 'blue',
  reviewed: 'cyan',
  approved: 'green',
  rejected: 'red',
  archived: 'purple',
};

export const PROCESSING_STATUS_TEXT: Record<ProcessingStatus, string> = {
  uploaded: '已上传',
  parsing: '解析中',
  parsed: '已解析',
  failed: '解析失败',
};

export const PROCESSING_STATUS_COLOR: Record<ProcessingStatus, string> = {
  uploaded: 'default',
  parsing: 'processing',
  parsed: 'success',
  failed: 'error',
};

export const MATERIAL_FILE_TYPE_TEXT: Record<MaterialFileType, string> = {
  pdf: 'PDF 文档',
  word: 'Word 文档',
  excel: 'Excel 表格',
  image: '图片',
  audio: '音频',
  video: '视频',
  other: '其他',
};

export const STANDARD_TYPE_TEXT: Record<StandardType, string> = {
  gbz331: 'GBZ 331 标准模板',
  national_special: '国家专项模板',
  custom: '自定义模板',
};

export const STANDARD_TYPE_COLOR: Record<StandardType, string> = {
  gbz331: 'geekblue',
  national_special: 'cyan',
  custom: 'orange',
};

export const GENERATION_TYPE_TEXT: Record<GenerationType, string> = {
  form: '表单填报',
  report: '报告生成',
  detection_scheme: '检测方案',
  item_recommend: '项目推荐',
  sampling_method: '采样方法匹配',
  result_evaluation: '结果评价',
  data_analysis: '数据分析',
  standard_compare: '多标准对比评价',
  other: '其他',
};

export const STEP_PHASE_TEXT: Record<StepPhase, string> = {
  intent_recognition: '意图识别',
  template_matching: '模板匹配',
  knowledge_retrieval: '知识检索',
  field_mapping: '字段映射',
  data_filling: '数据填充',
  validation: '结果校验',
  generation: '内容生成',
};

/** 未入契约七阶段枚举的阶段（如 auditor 落 other）统一归入的分组标题 */
export const STEP_PHASE_OTHER_TEXT = '其他';

/** 阶段中文名（兼容 other 等扩展阶段；未知标识原样返回） */
export function stepPhaseText(phase: string): string {
  if (phase === 'other') return STEP_PHASE_OTHER_TEXT;
  return (STEP_PHASE_TEXT as Record<string, string>)[phase] ?? phase;
}

/** 工具标识 → 中文名（thinking 步骤 tool 字段；未知标识原样展示） */
export const TOOL_TEXT: Record<string, string> = {
  llm_intent: 'LLM 意图识别',
  rule_intent: '规则意图识别',
  route_rule: '规则路由',
  load_templates: '加载模板',
  rule_map_fields: '规则字段映射',
  llm_extract_scalar: 'LLM 标量补抽',
  llm_extract_table_batch: 'LLM 表格分批抽取',
  filter_fragments: '无关片段过滤',
  table_row_cleanup: '表格行清理（去重/必填闸门）',
  schema_fill: '模板引擎填充',
  render_preview: 'Markdown 预览渲染',
  llm_analysis: 'LLM 分析生成',
  knowledge_search: '标准知识检索',
  schema_validate: 'Schema 一致性校验',
  confidence_eval: '置信度评估',
  review_route: '审核分级路由',
  llm_report: 'LLM 报告生成',
  // 阶段 1 质量策略新增工具（field_refine 自校验补抽 / 报告三段管线 / 意图仲裁 / 抽样审校）
  field_refine: '校验后定向补抽',
  report_spec: '报告规格生成',
  report_section: '报告分段生成',
  report_check: '报告自检',
  intent_confirm: '意图分歧仲裁',
  sample_audit: '抽样带 LLM 审校',
  // 智能体架构对齐阶段 2 新增工具（语义坐标系 / 上下文记忆，契约第 3 节）
  semantic_match: '语义坐标系匹配',
  semantic_prompt: '语义提示词扩充',
  memory_observe: '记忆观察（上下文加载）',
  memory_apply_template: '应用默认模板偏好',
  memory_record: '记忆写入',
  // 2026-12-04 模型思考透出（LLM reasoning_content → 思考链步骤）
  llm_thinking: '模型思考',
  limit_lookup: '限值数据源查表',
  team_config_apply: '团队配置生效',
};

/** Agent 角色标识 → 中文名（thinking 步骤 agent 字段；未知标识原样展示） */
export const AGENT_TEXT: Record<string, string> = {
  team_leader: '团队协调器',
  form_filler: '表单填报器',
  report_generator: '报告生成器',
  auditor: '审核器',
  knowledge_retriever: '知识检索器',
  // 架构对齐阶段 2 新增角色（semantic_coordinator / memory_manager）
  semantic_coordinator: '语义协调器',
  memory_manager: '记忆管理器',
};

/** 取 Agent 角色中文名；空值返回 null（不渲染），未知标识原样返回 */
export function agentText(agent?: string | null): string | null {
  if (!agent) return null;
  return AGENT_TEXT[agent] ?? agent;
}

/** 取工具中文名；空值返回 null（不渲染），未知标识原样返回 */
export function toolText(tool?: string | null): string | null {
  if (!tool) return null;
  return TOOL_TEXT[tool] ?? tool;
}

export const REPORT_TYPE_TEXT: Record<ReportType, string> = {
  detection_report: '检测报告',
  sampling_plan: '采样计划',
  sample_handover: '样品交接单',
  sampling_record: '采样原始记录',
  lab_record: '实验室原始记录',
  compliance_report: '合规检查报告',
  other: '其他',
};

export const GENERATION_STATUS_TEXT: Record<GenerationStatus, string> = {
  pending: '排队中',
  generating: '生成中',
  generated: '已生成',
  failed: '生成失败',
};

export const GENERATION_STATUS_COLOR: Record<GenerationStatus, string> = {
  pending: 'default',
  generating: 'processing',
  generated: 'success',
  failed: 'error',
};

export const STANDARD_SYSTEM_TEXT: Record<StandardSystem, string> = {
  GBZ: 'GBZ（国家职业卫生）',
  GB: 'GB（国家标准）',
  NIOSH: 'NIOSH（美国）',
  OSHA: 'OSHA（美国）',
  ACGIH: 'ACGIH（美国）',
  EN: 'EN（欧洲）',
  OTHER: '其他',
};

export const STANDARD_STATUS_TEXT: Record<StandardStatus, string> = {
  active: '现行',
  superseded: '被替代',
  abolished: '废止',
};

export const ANNOTATION_TYPE_TEXT: Record<AnnotationType, string> = {
  ner: '实体识别',
  relation: '关系抽取',
  classification: '文本分类',
  bbox: '边界框标注',
  transcription: '转写标注',
  other: '其他',
};

export const ANNOTATION_STATUS_TEXT: Record<AnnotationTaskStatus, string> = {
  pending: '待标注',
  in_progress: '标注中',
  completed: '已完成',
  reviewed: '已审核',
  failed: '失败',
};

/* ------------------------------------------------------------------ */
/* P1 枚举文案（API契约-P1 1.4）                                       */
/* ------------------------------------------------------------------ */

/** 限值类型 */
export const LIMIT_TYPE_TEXT: Record<LimitType, string> = {
  TWA: 'TWA（8h 时间加权平均）',
  STEL: 'STEL（15min 短时间接触）',
  C: 'C（瞬时浓度）',
  MAC: 'MAC（最高容许浓度）',
  OTHER: '其他',
};

export const HAZARD_CATEGORY_TEXT: Record<HazardCategory, string> = {
  dust: '粉尘',
  chemical: '化学毒物',
  physical: '物理因素',
  biological: '生物因素',
  other: '其他',
};

export const HAZARD_CATEGORY_COLOR: Record<HazardCategory, string> = {
  dust: 'orange',
  chemical: 'purple',
  physical: 'cyan',
  biological: 'green',
  other: 'default',
};

export const CHART_TYPE_TEXT: Record<ChartType, string> = {
  bar: '柱状图',
  line: '折线图',
  pie: '饼图',
  box: '箱线图',
  scatter: '散点图',
  other: '其他',
};

export const COMPLIANCE_CHECK_TYPE_TEXT: Record<ComplianceCheckType, string> = {
  content: '内容检查（GC-01）',
  signature: '签名盖章（GC-02）',
  archive: '归档资料（GC-03）',
};

export const COMPLIANCE_CHECK_TYPE_COLOR: Record<ComplianceCheckType, string> = {
  content: 'blue',
  signature: 'purple',
  archive: 'cyan',
};

export const ANNOTATION_QUALITY_CHECK_TYPE_TEXT: Record<AnnotationQualityCheckType, string> = {
  spec_check: '规范检查',
  consistency_check: '一致性验证',
  quality_score: '质量评分',
};

export const FEEDBACK_TYPE_TEXT: Record<FeedbackType, string> = {
  field_error: '字段错误',
  missing_content: '内容缺失',
  format_error: '格式错误',
  logic_error: '逻辑错误',
  data_error: '数据错误',
  knowledge_error: '知识引用错误',
  suggestion: '优化建议',
  other: '其他',
};

export const FEEDBACK_TYPE_COLOR: Record<FeedbackType, string> = {
  field_error: 'red',
  missing_content: 'orange',
  format_error: 'gold',
  logic_error: 'purple',
  data_error: 'volcano',
  knowledge_error: 'geekblue',
  suggestion: 'cyan',
  other: 'default',
};

export const FEEDBACK_STATUS_TEXT: Record<FeedbackStatus, string> = {
  open: '待处理',
  applied: '已采纳',
  dismissed: '已忽略',
};

export const FEEDBACK_STATUS_COLOR: Record<FeedbackStatus, string> = {
  open: 'gold',
  applied: 'green',
  dismissed: 'default',
};

export const OPTIMIZATION_TYPE_TEXT: Record<OptimizationType, string> = {
  feedback_analysis: '反馈分析',
  dataset_export: '训练集导出',
  prompt_tuning: '提示词调优',
  retrain: '离线训练登记',
  evaluation: '效果评估',
  other: '其他',
};

export const MODEL_VERSION_TYPE_TEXT: Record<ModelVersionType, string> = {
  prompt: '提示词版本',
  dataset: '数据集版本',
  model: '模型版本',
};

export const MODEL_VERSION_TYPE_COLOR: Record<ModelVersionType, string> = {
  prompt: 'geekblue',
  dataset: 'cyan',
  model: 'purple',
};

export const VERIFY_STATUS_TEXT: Record<VerifyStatus, string> = {
  pending: '待核验',
  verified: '核验通过',
  failed: '核验不通过',
  expired: '已过期',
};

export const VERIFY_STATUS_COLOR: Record<VerifyStatus, string> = {
  pending: 'gold',
  verified: 'green',
  failed: 'red',
  expired: 'default',
};

export const CERT_STATUS_TEXT: Record<CertStatus, string> = {
  valid: '有效',
  expiring: '即将到期',
  expired: '已过期',
  invalid: '无效',
};

export const CERT_STATUS_COLOR: Record<CertStatus, string> = {
  valid: 'green',
  expiring: 'orange',
  expired: 'red',
  invalid: 'default',
};

export const ARCHIVE_STATUS_TEXT: Record<ArchiveStatus, string> = {
  pending_archiving: '待归档',
  archived: '已归档',
  overdue: '已逾期',
};

export const ARCHIVE_STATUS_COLOR: Record<ArchiveStatus, string> = {
  pending_archiving: 'gold',
  archived: 'green',
  overdue: 'red',
};

export const TEMPLATE_CHANGE_TYPE_TEXT: Record<TemplateChangeType, string> = {
  create: '创建',
  edit: '编辑',
  import: '导入',
  rollback: '回滚',
};

export const TEMPLATE_CHANGE_TYPE_COLOR: Record<TemplateChangeType, string> = {
  create: 'green',
  edit: 'blue',
  import: 'cyan',
  rollback: 'orange',
};

export const EXPORT_FORMAT_TEXT: Record<ExportFileFormat, string> = {
  pdf: 'PDF 文档',
  docx: 'Word 文档',
  xlsx: 'Excel 表格',
};

export const PERSON_TYPE_TEXT: Record<PersonType, string> = {
  sampler: '采样人员',
  analyst: '检验人员',
  authorized_signer: '授权签字人',
  tech_leader: '技术负责人',
  quality_manager: '质量负责人',
  reviewer: '审核人',
  other: '其他',
};

export const SERVICE_TYPE_TEXT: Record<ServiceType, string> = {
  commission: '委托检测',
  periodic: '定期检测',
  evaluation: '评价检测',
  other: '其他',
};

/** 归档清单自动判定方式（GC-03） */
export const ARCHIVE_MATCH_TYPE_TEXT: Record<ArchiveMatchType, string> = {
  auto_template: '模板类别比对',
  auto_report: '报告类型比对',
  auto_material: '已解析资料关键字',
  manual: '人工确认',
};

/* ------------------------------------------------------------------ */
/* 语义坐标系（API契约-语义记忆 SC）                                     */
/* ------------------------------------------------------------------ */

/** 语义领域 */
export const SEMANTIC_DOMAIN_TEXT: Record<SemanticDomain, string> = {
  occupational_hygiene: '职业卫生',
  atmospheric_env: '大气环境',
  general: '通用',
};

export const SEMANTIC_DOMAIN_COLOR: Record<SemanticDomain, string> = {
  occupational_hygiene: 'blue',
  atmospheric_env: 'cyan',
  general: 'default',
};

/** 条目状态（draft 仅维护界面预览 / confirmed 运行时消费 / disabled 全链路不可见） */
export const SEMANTIC_STATUS_TEXT: Record<SemanticStatus, string> = {
  draft: '草稿',
  confirmed: '已确认',
  disabled: '已停用',
};

export const SEMANTIC_STATUS_COLOR: Record<SemanticStatus, string> = {
  draft: 'gold',
  confirmed: 'green',
  disabled: 'default',
};

/** 表单关联类型（SC-15） */
export const SEMANTIC_RELATION_TYPE_TEXT: Record<SemanticRelationType, string> = {
  DEPENDS_ON: '依赖',
  SUMMARIZES: '汇总',
  REFERENCES: '引用',
};

/** SC-19 关系来源 */
export const SEMANTIC_SOURCE_TEXT: Record<SemanticRelationSource, string> = {
  builtin: '内置',
  custom: '自定义',
};

export const SEMANTIC_SOURCE_COLOR: Record<SemanticRelationSource, string> = {
  builtin: 'cyan',
  custom: 'purple',
};

/** 图谱 / 嵌入后端形态文本（backend） */
export const SEMANTIC_BACKEND_TEXT: Record<SemanticBackend, string> = {
  neo4j: 'Neo4j 图数据库',
  memory: '内存图谱（降级）',
  chroma: 'Chroma 向量库',
  local: '本地兜底索引',
};

/** 租户用户角色文案（MT-B3；对齐 backend/app/models/tenant.py USER_ROLES，未知角色回退原文） */
export const TENANT_ROLE_TEXT: Record<string, string> = {
  platform_admin: '平台管理员',
  tenant_admin: '租户管理员',
  project_manager: '项目负责人',
  data_processor: '数据处理员',
  annotator: '标注员',
  annotation_reviewer: '标注审核员',
  sampler: '采样员',
  lab_analyst: '实验室分析员',
  report_editor: '报告编辑员',
  ai_reviewer: 'AI 审核员',
  reviewer: '审核人',
  signer: '签署人',
};

/** 账号 / 租户通用状态文案与颜色（MT-B1） */
export const TENANT_STATUS_TEXT: Record<string, string> = {
  active: '启用',
  disabled: '停用',
};

export const TENANT_STATUS_COLOR: Record<string, string> = {
  active: 'success',
  disabled: 'default',
};

/** 角色下拉选项（MT-05 用户创建/改派）：12 枚举中文映射，剔除 platform_admin（契约 42201 禁建） */
export const TENANT_ROLE_OPTIONS = Object.entries(TENANT_ROLE_TEXT)
  .filter(([value]) => value !== 'platform_admin')
  .map(([value, label]) => ({ value, label }));

/* ------------------------------------------------------------------ */
/* QL-06 前端证据透明化（QL-01/03 落库数据透出）                         */
/* ------------------------------------------------------------------ */

/** QL-03 待补原因中文映射（confidence_details.pending_fields.fields[].reason） */
export const PENDING_FIELD_REASON_TEXT: Record<PendingFieldReason, string> = {
  not_found: '资料中未找到',
  weak_signal: '线索模糊需人工确认',
  invalid_type: '格式不符已剔除',
  unverified: '机器存疑待核',
  unknown: '原因未知',
};
