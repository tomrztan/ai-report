/**
 * AI 结果 filled_data 载荷窄化守卫（零 any：unknown + 类型守卫）。
 * Agent result 帧 content 为 Record<string, unknown>，子结构需运行时收窄后才能安全渲染。
 */
import type {
  EvidenceState,
  ExtractEvidenceSummary,
  FieldEvidence,
  PendingField,
  PendingFieldReason,
  PendingFieldsSummary,
} from '@/types/agent';

/** 是否为普通对象（排除数组与 null） */
export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/** unknown → 对象数组（非对象元素剔除） */
export function asRecordArray(value: unknown): Record<string, unknown>[] {
  return Array.isArray(value) ? value.filter(isRecord) : [];
}

/** unknown → 字符串（空串视为缺失） */
export function asString(value: unknown): string | null {
  if (typeof value === 'string' && value.trim() !== '') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  return null;
}

/** unknown → 数值（可解析字符串兼容） */
export function asNumber(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value === 'string' && value.trim() !== '' && Number.isFinite(Number(value))) {
    return Number(value);
  }
  return null;
}

/** unknown → 字符串数组 */
export function asStringArray(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.map((item) => asString(item)).filter((item): item is string => item !== null);
}

/** 从记录中取嵌套对象 */
export function recordAt(source: Record<string, unknown>, key: string): Record<string, unknown> | null {
  const value = source[key];
  return isRecord(value) ? value : null;
}

/** 从记录中取字段（返回 unknown，调用方再窄化） */
export function fieldAt(source: Record<string, unknown>, key: string): unknown {
  return source[key];
}

/**
 * 填充内容空判定（G4 口径）：null/undefined 或无任何键的空对象视为「无数据」；
 * 非对象（字符串等）或数组形态按「有数据」处理，避免误判。
 */
export function isEmptyRecordContent(value: unknown): boolean {
  if (value == null) return true;
  if (typeof value !== 'object' || Array.isArray(value)) return false;
  return Object.keys(value).length === 0;
}

/* ===== QL-06 前端证据透明化（confidence_details 内 QL-01/03 新键的运行时收窄）===== */

/** unknown → EvidenceState（字面量白名单外返回 null） */
export function asEvidenceState(value: unknown): EvidenceState | null {
  return value === 'verified' || value === 'unverified' || value === 'no_evidence' ? value : null;
}

/** unknown → PendingFieldReason（五分类白名单外返回 null） */
export function asPendingFieldReason(value: unknown): PendingFieldReason | null {
  return value === 'not_found' ||
    value === 'weak_signal' ||
    value === 'invalid_type' ||
    value === 'unverified' ||
    value === 'unknown'
    ? value
    : null;
}

/**
 * unknown → 字段级证据数组（confidence_details.evidence）。
 * Q1 契约键：后端 evidence[] 条目主键为 field（confidence_service.py L116），兼容读取
 * 旧数据的 key 键；field 与 key 均缺失的残缺条目剔除。
 */
export function asFieldEvidenceList(value: unknown): FieldEvidence[] {
  return asRecordArray(value)
    .map((item) => ({
      key: asString(item.field) ?? asString(item.key) ?? '',
      source: asString(item.source),
      confidence: asNumber(item.confidence),
      evidence: asString(item.evidence),
      evidence_state: asEvidenceState(item.evidence_state),
    }))
    .filter((item) => item.key !== '');
}

/** unknown → 非负整数（Q6 计数守卫：计数必须为整数且 ≥0，浮点/负数/字符串视为缺失） */
function asNonNegativeInt(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0 ? value : null;
}

/** unknown → 非负整数计数（fill_sources 等宽松计数键的公开守卫：口径同 asNonNegativeInt） */
export function asNonNegativeCount(value: unknown): number | null {
  return asNonNegativeInt(value);
}

/** unknown → QL-01 证据统计摘要（全键缺失或结构不符返回 null） */
export function asExtractEvidenceSummary(value: unknown): ExtractEvidenceSummary | null {
  if (!isRecord(value)) return null;
  const verified = asNonNegativeInt(value.verified_count);
  const unverified = asNonNegativeInt(value.unverified_count);
  const candidates = asStringArray(value.reextract_candidates);
  if (verified === null && unverified === null && candidates.length === 0) return null;
  return {
    verified_count: verified ?? 0,
    unverified_count: unverified ?? 0,
    reextract_candidates: candidates,
  };
}

/** unknown → 待补字段数组（confidence_details.pending_fields.fields；缺 key 残缺条目剔除） */
export function asPendingFieldList(value: unknown): PendingField[] {
  return asRecordArray(value)
    .map((item) => ({
      key: asString(item.key) ?? '',
      label: asString(item.label),
      reason: asPendingFieldReason(item.reason),
    }))
    .filter((item) => item.key !== '');
}

/** unknown → QL-03 待补清单摘要（fields 为空视为无待补，返回 null） */
export function asPendingFieldsSummary(value: unknown): PendingFieldsSummary | null {
  if (!isRecord(value)) return null;
  const fields = asPendingFieldList(value.fields);
  if (fields.length === 0) return null;
  return { fields, count: asNumber(value.count) ?? fields.length };
}

/** confidence_details（unknown）→ 字段 key → 证据条目索引（旧数据/结构不符返回空 Map，渲染零影响；Q6：同 key 冲突时保留首条，与后端 sorted(mapping) 唯一键语义一致） */
export function buildEvidenceIndex(details: unknown): ReadonlyMap<string, FieldEvidence> {
  const list = isRecord(details) ? asFieldEvidenceList(details.evidence) : [];
  const index = new Map<string, FieldEvidence>();
  for (const item of list) {
    if (!index.has(item.key)) index.set(item.key, item);
  }
  return index;
}

/** confidence_details（unknown）→ 待补字段数组（旧数据返回空数组，渲染零影响） */
export function buildPendingFields(details: unknown): PendingField[] {
  return (isRecord(details) ? asPendingFieldsSummary(details.pending_fields) : null)?.fields ?? [];
}

/** confidence_details（unknown）→ QL-01 证据统计摘要（旧数据返回 null） */
export function buildExtractEvidenceSummary(details: unknown): ExtractEvidenceSummary | null {
  return isRecord(details) ? asExtractEvidenceSummary(details.extract_evidence) : null;
}
