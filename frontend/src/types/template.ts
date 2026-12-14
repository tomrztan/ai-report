/** 模板管理与自定义校验规则类型 —— 契约 D1~D12（RT/FG/CR）+ P1 O1~O4（RT-03/04） */
import type { AiResult } from './agent';
import type { StandardType, TemplateChangeType } from './common';

/** 模板 Schema（schema_json）：字段 / 表格 / 章节三类节点 */
export interface TemplateSchemaField {
  name: string;
  key: string;
  type: string;
  required?: boolean;
  placeholder?: string;
  options?: string[];
  /** 填写提示（GBZ 331 表脚注转写），渲染于 label 旁 tooltip */
  hint?: string;
  /** 原格式占位符编号（render_mode=xlsx_placeholder 模板；编辑保存需原样保留） */
  placeholder_id?: number;
  /** 多级表头路径（末级为 label） */
  header_path?: string[];
  children?: TemplateSchemaField[];
}

export interface TemplateSchemaTable {
  type: 'table';
  key: string;
  name: string;
  columns: TemplateSchemaField[];
  /** 行数按实际数据动态生成 */
  dynamic_rows?: boolean;
  min_rows?: number;
}

export interface TemplateSchemaSection {
  type: 'section';
  key: string;
  name: string;
  /** 章节编号，如 "5.2.8.4" */
  no?: string;
  children?: TemplateSchemaNode[];
}

export type TemplateSchemaNode =
  | TemplateSchemaField
  | TemplateSchemaTable
  | TemplateSchemaSection;

/** D2 响应 data */
export interface Template {
  template_id: string;
  name: string;
  standard_type: StandardType;
  category: string | null;
  schema_json: TemplateSchemaNode[] | Record<string, unknown>;
  description: string | null;
  version: number;
  file_path: string | null;
  is_public: boolean;
  is_active: boolean;
  created_by: string | null;
  created_at: string;
  updated_at: string | null;
}

/** D1 查询参数 */
export interface TemplateListQuery {
  standard_type?: StandardType;
  category?: string;
  keyword?: string;
  is_public?: boolean;
  page?: number;
  page_size?: number;
}

/** D3 请求体 */
export interface TemplateCreatePayload {
  name: string;
  standard_type: StandardType;
  category?: string;
  schema_json: TemplateSchemaNode[] | Record<string, unknown>;
  description?: string;
  is_public?: boolean;
}

/** D4 请求体（P1 起 base_version 为并发编辑乐观锁，冲突返回 40901） */
export interface TemplateUpdatePayload {
  name?: string;
  standard_type?: StandardType;
  category?: string;
  schema_json?: TemplateSchemaNode[] | Record<string, unknown>;
  description?: string;
  is_public?: boolean;
  is_active?: boolean;
  /** 基准版本号：与 templates.version 不一致时服务端拒绝 */
  base_version?: number;
}

/** D6 响应 data */
export interface TemplateImportResult {
  template_id: string;
  name: string;
  /** 入库模板类型（请求未传 standard_type 时为 custom） */
  standard_type?: StandardType;
  /** 入库分类（标准模板未显式指定时按标题/表号推导） */
  category?: string | null;
  schema_json: TemplateSchemaNode[] | Record<string, unknown>;
  file_path: string;
  parse_warnings: string[];
}

/** D7 source_data：文本描述 + material_id 数组 + 结构化键值（多源融合） */
export interface TemplateSourceData {
  text?: string;
  material_ids?: string[];
  fields?: Record<string, unknown>;
}

/** D7 校验结果 */
export interface TemplateValidationResult {
  schema_ok: boolean;
  rule_errors: string[];
  rule_warnings: string[];
}

/** D7 响应 data：C7 结构 + validation_result */
export interface TemplateFillResult extends AiResult {
  validation_result?: TemplateValidationResult;
}

/** D8 响应 data */
export interface TemplateFillBatchResult {
  items: TemplateFillResult[];
  failed: Array<{ template_id: string; code: number; message: string }>;
}

/** D10/D11 请求体 */
export interface CustomRulePayload {
  name: string;
  expression: string;
  severity?: 'error' | 'warning' | 'info';
  message?: string;
  is_active?: boolean;
}

/** D9 items 元素 */
export interface CustomRule {
  rule_id: string;
  template_id: string;
  name: string;
  expression: string;
  severity: 'error' | 'warning' | 'info';
  message: string | null;
  is_active: boolean;
  created_at: string;
}

/* ------------------------------------------------------------------ */
/* P1 O1~O4（RT-03 在线编辑 / RT-04 版本管理）                          */
/* ------------------------------------------------------------------ */

/** O1 items 元素（template_versions，默认按 version 倒序） */
export interface TemplateVersionItem {
  version_id: string;
  version: number;
  name: string;
  change_type: TemplateChangeType;
  changelog: string | null;
  base_version: number | null;
  is_active: boolean;
  edited_by: string | null;
  created_at: string;
}

/** O2 响应 data（{version} 支持 latest 别名） */
export interface TemplateVersionDetail extends TemplateVersionItem {
  schema_json: TemplateSchemaNode[] | Record<string, unknown>;
}

/** O3 请求体 */
export interface TemplateRollbackPayload {
  version: number;
  changelog?: string;
}

/** O3 响应 data（回滚以新版本写回，不删历史） */
export interface TemplateRollbackResult {
  template_id: string;
  current_version: number;
  rollback_from: number;
  version_id: string;
  is_active: boolean;
}

/** O4 请求体 */
export interface TemplateVersionComparePayload {
  /** 后端 schema 为 str（支持 latest），发送前需 String() 转换 */
  source_version: number | string;
  target_version: number | string;
}

/** O4 changed_fields 元素 */
export interface TemplateFieldChange {
  path: string;
  source: unknown;
  target: unknown;
}

/** O4 table_changes 元素（表格列头变更） */
export interface TemplateTableChange {
  table_path: string;
  source_columns: string[];
  target_columns: string[];
}

/** O4 section_changes 元素 */
export interface TemplateSectionChange {
  path: string;
  type: 'added' | 'removed' | 'renamed';
}

/** O4 响应 data（与模板精准填报约束同口径：字段名称/顺序/类型、表格列头、章节结构） */
export interface TemplateVersionCompareResult {
  source_version: number | string;
  target_version: number | string;
  added_fields: string[];
  removed_fields: string[];
  changed_fields: TemplateFieldChange[];
  table_changes: TemplateTableChange[];
  section_changes: TemplateSectionChange[];
  summary: string;
}
