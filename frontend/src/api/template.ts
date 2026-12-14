/** 模板管理与自定义校验规则 API —— 契约 D1~D12 + P1 O1~O4（RT-03/04） */
import { deleteRequest, getRequest, postRequest, putRequest } from './http';
import { uploadRequest } from './http';
import type { PageResult, StandardType } from '@/types/common';
import type {
  CustomRule,
  CustomRulePayload,
  Template,
  TemplateCreatePayload,
  TemplateFillBatchResult,
  TemplateFillResult,
  TemplateImportResult,
  TemplateListQuery,
  TemplateRollbackPayload,
  TemplateRollbackResult,
  TemplateSourceData,
  TemplateUpdatePayload,
  TemplateVersionComparePayload,
  TemplateVersionCompareResult,
  TemplateVersionDetail,
  TemplateVersionItem,
} from '@/types/template';

const BASE = '/api/templates';

/** D1 模板分页列表 */
export function listTemplates(query: TemplateListQuery) {
  return getRequest<PageResult<Template>>(BASE, query);
}

/** D2 模板详情 + Schema */
export function getTemplate(templateId: string) {
  return getRequest<Template>(`${BASE}/${encodeURIComponent(templateId)}`);
}

/** D3 创建自定义模板（服务端校验 schema_json 完整性） */
export function createTemplate(body: TemplateCreatePayload) {
  return postRequest<Template>(BASE, body);
}

/** D4 更新模板（schema_json 变更时 version 递增） */
export function updateTemplate(templateId: string, body: TemplateUpdatePayload) {
  return putRequest<Template>(`${BASE}/${encodeURIComponent(templateId)}`, body);
}

/** D5 删除模板（被报告/结果引用时 40901） */
export function deleteTemplate(templateId: string) {
  return deleteRequest<{ template_id: string; deleted: boolean }>(
    `${BASE}/${encodeURIComponent(templateId)}`,
  );
}

/** D6 上传 .docx / .xlsx 模板并解析为 schema_json（RT-02）
 *  standard_type：页签上下文类型（GBZ 331 等标准页签上传时透传；不传时服务端默认 custom/other） */
export function importTemplate(
  file: File,
  options?: { standard_type?: StandardType; onProgress?: (percent: number) => void },
) {
  const formData = new FormData();
  formData.append('file', file);
  if (options?.standard_type) {
    formData.append('standard_type', options.standard_type);
  }
  return uploadRequest<TemplateImportResult>(`${BASE}/import`, formData, options?.onProgress);
}

/** D7 按模板精准填充（非对话方式，FG-01~04） */
export function fillTemplate(
  templateId: string,
  body: { task_id: string; source_data: TemplateSourceData },
) {
  return postRequest<TemplateFillResult>(`${BASE}/${encodeURIComponent(templateId)}/fill`, body);
}

/** D8 一键批量填充全套表单（FG-05，≤20 模板） */
export function fillTemplatesBatch(body: {
  task_id: string;
  template_ids: string[];
  source_data: TemplateSourceData;
}) {
  return postRequest<TemplateFillBatchResult>(`${BASE}/fill-batch`, body);
}

/** D9 自定义校验规则列表 */
export function listTemplateRules(templateId: string) {
  return getRequest<CustomRule[]>(`${BASE}/${encodeURIComponent(templateId)}/rules`);
}

/** D10 新增自定义校验规则 */
export function createTemplateRule(templateId: string, body: CustomRulePayload) {
  return postRequest<CustomRule>(`${BASE}/${encodeURIComponent(templateId)}/rules`, body);
}

/** D11 更新规则 */
export function updateTemplateRule(
  templateId: string,
  ruleId: string,
  body: CustomRulePayload,
) {
  return putRequest<CustomRule>(
    `${BASE}/${encodeURIComponent(templateId)}/rules/${encodeURIComponent(ruleId)}`,
    body,
  );
}

/** D12 删除规则 */
export function deleteTemplateRule(templateId: string, ruleId: string) {
  return deleteRequest<{ rule_id: string; deleted: boolean }>(
    `${BASE}/${encodeURIComponent(templateId)}/rules/${encodeURIComponent(ruleId)}`,
  );
}

/** O1 模板版本历史列表（RT-04，默认按 version 倒序） */
export function listTemplateVersions(templateId: string, query?: { page?: number; page_size?: number }) {
  return getRequest<PageResult<TemplateVersionItem>>(
    `${BASE}/${encodeURIComponent(templateId)}/versions`,
    query,
  );
}

/** O2 指定版本内容（含 schema_json；version 支持 latest 别名） */
export function getTemplateVersion(templateId: string, version: number | 'latest') {
  const target = typeof version === 'number' ? String(version) : version;
  return getRequest<TemplateVersionDetail>(
    `${BASE}/${encodeURIComponent(templateId)}/versions/${encodeURIComponent(target)}`,
  );
}

/** O3 回滚到指定版本（以新版本写回，不删历史） */
export function rollbackTemplate(templateId: string, body: TemplateRollbackPayload) {
  return postRequest<TemplateRollbackResult>(
    `${BASE}/${encodeURIComponent(templateId)}/rollback`,
    body,
  );
}

/** O4 两版本 Schema 差异对比（字段名称/顺序/类型、表格列头、章节结构） */
export function compareTemplateVersions(templateId: string, body: TemplateVersionComparePayload) {
  return postRequest<TemplateVersionCompareResult>(
    `${BASE}/${encodeURIComponent(templateId)}/versions/compare`,
    body,
  );
}
