/** 语义坐标系 API —— 契约《docs/API契约-语义记忆.md》SC-01~SC-22 */
import { deleteRequest, getRequest, postRequest, putRequest } from './http';
import type { PageResult } from '@/types/common';
import type {
  SemanticBatchStatusPayload,
  SemanticBootstrapResult,
  SemanticEmbedResult,
  SemanticEmbedStatus,
  SemanticFieldRule,
  SemanticFieldRuleBatchPayload,
  SemanticFieldRuleListQuery,
  SemanticFieldRulePayload,
  SemanticFieldRuleUpdatePayload,
  SemanticMatchPreviewPayload,
  SemanticMatchPreviewResult,
  SemanticProfile,
  SemanticProfilePayload,
  SemanticRelatedFormsResult,
  SemanticRelation,
  SemanticRelationListQuery,
  SemanticRelationPayload,
  SemanticRelationSyncResult,
  SemanticRelationUpdatePayload,
  SemanticTerm,
  SemanticTermListQuery,
  SemanticTermPayload,
  SemanticTermUpdatePayload,
} from '@/types/semantic';

const BASE = '/api/semantic';

/* ---------------- 1.1 领域语义条目（terms） ---------------- */

/** SC-01 领域语义条目分页列表 */
export function listSemanticTerms(query: SemanticTermListQuery) {
  return getRequest<PageResult<SemanticTerm>>(`${BASE}/terms`, query);
}

/** SC-02 新建条目（term+domain 唯一，重复返回 40901） */
export function createSemanticTerm(body: SemanticTermPayload) {
  return postRequest<SemanticTerm>(`${BASE}/terms`, body);
}

/** SC-03 更新条目（更新后 embedded_at 置空，待重新嵌入） */
export function updateSemanticTerm(termId: string, body: SemanticTermUpdatePayload) {
  return putRequest<SemanticTerm>(`${BASE}/terms/${encodeURIComponent(termId)}`, body);
}

/** SC-04 删除条目 */
export function deleteSemanticTerm(termId: string) {
  return deleteRequest<{ term_id: string }>(`${BASE}/terms/${encodeURIComponent(termId)}`);
}

/** SC-05 批量确认 / 停用（draft / confirmed / disabled） */
export function batchSemanticTermStatus(body: SemanticBatchStatusPayload) {
  return postRequest<{ updated: number }>(`${BASE}/terms/batch-status`, body);
}

/* ---------------- 1.2 模板表单语义（form profile） ---------------- */

/** SC-06 查询表单语义 profile（不存在返回 null，不报 404） */
export function getSemanticProfile(templateId: string) {
  return getRequest<SemanticProfile | null>(
    `${BASE}/forms/${encodeURIComponent(templateId)}/profile`,
  );
}

/** SC-07 upsert 表单语义（每模板一条） */
export function upsertSemanticProfile(templateId: string, body: SemanticProfilePayload) {
  return putRequest<SemanticProfile>(
    `${BASE}/forms/${encodeURIComponent(templateId)}/profile`,
    body,
  );
}

/* ---------------- 1.3 字段填写规则（field rules） ---------------- */

/** SC-08 字段规则分页列表（template_id 必填） */
export function listSemanticFieldRules(query: SemanticFieldRuleListQuery) {
  return getRequest<PageResult<SemanticFieldRule>>(`${BASE}/field-rules`, query);
}

/** SC-09 新建字段规则（template_id+field_key 唯一，重复 40901） */
export function createSemanticFieldRule(body: SemanticFieldRulePayload) {
  return postRequest<SemanticFieldRule>(`${BASE}/field-rules`, body);
}

/** SC-10 更新字段规则 */
export function updateSemanticFieldRule(ruleId: string, body: SemanticFieldRuleUpdatePayload) {
  return putRequest<SemanticFieldRule>(`${BASE}/field-rules/${encodeURIComponent(ruleId)}`, body);
}

/** SC-11 删除字段规则 */
export function deleteSemanticFieldRule(ruleId: string) {
  return deleteRequest<{ rule_id: string }>(`${BASE}/field-rules/${encodeURIComponent(ruleId)}`);
}

/** SC-12 字段规则批量状态 */
export function batchSemanticFieldRuleStatus(body: SemanticFieldRuleBatchPayload) {
  return postRequest<{ updated: number }>(`${BASE}/field-rules/batch-status`, body);
}

/** SC-13 按模板 Schema 全部字段一键生成草稿规则（已存在跳过） */
export function bootstrapSemanticFieldRules(templateId: string) {
  return postRequest<SemanticBootstrapResult>(`${BASE}/field-rules/bootstrap`, {
    template_id: templateId,
  });
}

/* ---------------- 1.4 表单间关联关系（relations） ---------------- */

/** SC-14 关系分页列表 */
export function listSemanticRelations(query: SemanticRelationListQuery) {
  return getRequest<PageResult<SemanticRelation>>(`${BASE}/relations`, query);
}

/** SC-15 新建关系（三元组唯一） */
export function createSemanticRelation(body: SemanticRelationPayload) {
  return postRequest<SemanticRelation>(`${BASE}/relations`, body);
}

/** SC-16 更新关系 */
export function updateSemanticRelation(
  relationId: string,
  body: SemanticRelationUpdatePayload,
) {
  return putRequest<SemanticRelation>(
    `${BASE}/relations/${encodeURIComponent(relationId)}`,
    body,
  );
}

/** SC-17 删除关系 */
export function deleteSemanticRelation(relationId: string) {
  return deleteRequest<{ relation_id: string }>(
    `${BASE}/relations/${encodeURIComponent(relationId)}`,
  );
}

/** SC-18 同步 Neo4j（内置常量 + confirmed 自定义合并；Neo4j 不可达返回 backend=memory 不报错） */
export function syncSemanticRelations() {
  return postRequest<SemanticRelationSyncResult>(`${BASE}/relations/sync`);
}

/** SC-19 按表单号查询关联（合并视图；Neo4j 优先、降级内存） */
export function getSemanticRelatedForms(formNo: string) {
  return getRequest<SemanticRelatedFormsResult>(
    `${BASE}/relations/graph/${encodeURIComponent(formNo)}`,
  );
}

/* ---------------- 1.5 嵌入知识库与运行时预览 ---------------- */

/** SC-20 嵌入全部 confirmed 条目到向量知识库（upsert 幂等，刷新 embedded_at） */
export function embedSemanticKnowledge() {
  return postRequest<SemanticEmbedResult>(`${BASE}/embed`);
}

/** SC-21 嵌入状态（各类 confirmed / embedded 统计） */
export function getSemanticEmbedStatus() {
  return getRequest<SemanticEmbedStatus>(`${BASE}/embed/status`);
}

/** SC-22 匹配调试预览（模拟填报链路语义匹配，返回逐字段直接填写 / 转 LLM 判定） */
export function previewSemanticMatch(body: SemanticMatchPreviewPayload) {
  return postRequest<SemanticMatchPreviewResult>(`${BASE}/match-preview`, body);
}
