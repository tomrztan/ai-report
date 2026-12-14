/** 置信度分级工具（CF-02：≥0.95 自动通过 / 0.85~0.94 抽样审核 / <0.85 强制人工审核） */
import type { ConfidenceLevel, ReviewStatus, ReviewStrategy } from '@/types/common';

export const CONFIDENCE_AUTO_APPROVE_THRESHOLD = 0.95;
export const CONFIDENCE_SAMPLING_THRESHOLD = 0.85;

/** 置信度 → 档位（高/中/低） */
export function confidenceLevel(score?: number | null): ConfidenceLevel {
  if (score === null || score === undefined) return 'low';
  if (score >= CONFIDENCE_AUTO_APPROVE_THRESHOLD) return 'high';
  if (score >= CONFIDENCE_SAMPLING_THRESHOLD) return 'medium';
  return 'low';
}

export const CONFIDENCE_LEVEL_TEXT: Record<ConfidenceLevel, string> = {
  high: '高',
  medium: '中',
  low: '低',
};

export const REVIEW_STRATEGY_TEXT: Record<ReviewStrategy, string> = {
  auto_approve: '自动通过（≥95%）',
  sampling_review: '抽样审核（85%~94%）',
  manual_review: '强制人工审核（<85%）',
};

export const REVIEW_STRATEGY_SHORT_TEXT: Record<ReviewStrategy, string> = {
  auto_approve: '自动通过',
  sampling_review: '抽样审核',
  manual_review: '人工审核',
};

export const REVIEW_STATUS_TEXT: Record<ReviewStatus, string> = {
  pending: '待审核',
  auto_approved: '自动通过',
  approved: '已通过',
  rejected: '已驳回',
};

/** 置信度分布 bucket → 档位 */
export function bucketToLevel(bucket: string): ConfidenceLevel {
  if (bucket.startsWith('0.95') || bucket.includes('0.95')) return 'high';
  if (bucket.startsWith('0.85')) return 'medium';
  return 'low';
}

/** AntD Tag 颜色映射 */
export const CONFIDENCE_LEVEL_COLOR: Record<ConfidenceLevel, string> = {
  high: 'green',
  medium: 'gold',
  low: 'red',
};
