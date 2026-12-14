/**
 * 填报来源统计（confidence_details.fill_sources）运行时守卫与展示文案。
 * 后端逐步上线该键：缺失、结构不符、计数为 0 的项一律不展示（渲染零影响，不报错）。
 */
import { asNonNegativeCount, isRecord } from './recordGuards';
import type { AiResult, ConfidenceDetails, FillSourcesSummary } from '@/types/agent';

export type { FillSourcesSummary };

/** 单个来源标签视图（count=0 的项由本模块过滤，不进入渲染） */
export interface FillSourceTagItem {
  key: keyof Omit<FillSourcesSummary, 'history_result_id' | 'history_filled_at'>;
  /** 中文文案（规则命中 / 历史复用 / AI 抽取 / 待补） */
  label: string;
  /** antd Tag 颜色 */
  color: string;
  count: number;
}

/** 来源项展示顺序与文案配色（missing=待补放最后，颜色对齐「占位字段」警示色系） */
const SOURCE_TAG_DEFS: ReadonlyArray<{
  key: FillSourceTagItem['key'];
  label: string;
  color: string;
}> = [
  { key: 'rule_matched', label: '规则命中', color: 'green' },
  { key: 'history', label: '历史复用', color: 'geekblue' },
  { key: 'llm', label: 'AI 抽取', color: 'blue' },
  { key: 'missing', label: '待补', color: 'warning' },
];

/** 从 confidence_details（可能为 null / 残缺）中解析 fill_sources 摘要 */
function resolveFillSources(details: ConfidenceDetails | null): FillSourcesSummary | null {
  if (!isRecord(details as unknown)) return null;
  return asFillSourcesSummary((details as Record<string, unknown>).fill_sources);
}

/**
 * unknown → 填报来源统计摘要（后端未上线/结构不符返回 null）。
 * 计数键全部可选：仅收窄出非负整数计数；溯源字段透传字符串（缺失不写键）。
 */
export function asFillSourcesSummary(value: unknown): FillSourcesSummary | null {
  if (!isRecord(value)) return null;
  const counts = SOURCE_TAG_DEFS.map((def) => ({
    key: def.key,
    count: asNonNegativeCount(value[def.key]),
  }));
  // 所有计数键全部缺失视为结构不符（旧数据无 fill_sources 语义）
  if (counts.every((item) => item.count === null)) return null;
  const summary: FillSourcesSummary = {};
  for (const item of counts) {
    if (item.count !== null) summary[item.key] = item.count;
  }
  const historyResultId =
    typeof value.history_result_id === 'string' && value.history_result_id !== ''
      ? value.history_result_id
      : null;
  const historyFilledAt =
    typeof value.history_filled_at === 'string' && value.history_filled_at !== ''
      ? value.history_filled_at
      : null;
  if (historyResultId !== null) summary.history_result_id = historyResultId;
  if (historyFilledAt !== null) summary.history_filled_at = historyFilledAt;
  return summary;
}

/**
 * 从结果中解析「来源统计标签」渲染数据：0 计数项过滤，全部缺失返回空数组（不展示）。
 * 数据源：result.confidence_details.fill_sources（unknown 守卫）。
 */
export function buildFillSourceTags(result: AiResult): FillSourceTagItem[] {
  const summary = resolveFillSources(result.confidence_details ?? null);
  if (!summary) return [];
  return SOURCE_TAG_DEFS.filter((def) => (summary[def.key] ?? 0) > 0).map((def) => ({
    key: def.key,
    label: def.label,
    color: def.color,
    count: summary[def.key] ?? 0,
  }));
}

/** 历史复用溯源 Tooltip 文案（无溯源信息返回 null 不展示） */
export function buildHistoryTooltip(result: AiResult): string | null {
  const summary = resolveFillSources(result.confidence_details ?? null);
  if (!summary) return null;
  const parts: string[] = [];
  if (summary.history_result_id) parts.push(`来源结果：${summary.history_result_id}`);
  if (summary.history_filled_at) parts.push(`填写时间：${summary.history_filled_at}`);
  return parts.length > 0 ? parts.join('\n') : null;
}
