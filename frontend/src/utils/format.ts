/** 展示格式化工具 */
import dayjs from 'dayjs';

/** ISO 时间 → 本地可读时间 */
export function formatDateTime(value?: string | null, pattern = 'YYYY-MM-DD HH:mm'): string {
  if (!value) return '-';
  const day = dayjs(value);
  if (!day.isValid()) return '-';
  return day.format(pattern);
}

/** 相对时间（用于会话列表与时间分组） */
export function formatRelative(value?: string | null): string {
  if (!value) return '-';
  const day = dayjs(value);
  if (!day.isValid()) return '-';
  const diffMinutes = dayjs().diff(day, 'minute');
  if (diffMinutes < 1) return '刚刚';
  if (diffMinutes < 60) return `${diffMinutes} 分钟前`;
  const diffHours = dayjs().diff(day, 'hour');
  if (diffHours < 24) return `${diffHours} 小时前`;
  const diffDays = dayjs().diff(day, 'day');
  if (diffDays < 7) return `${diffDays} 天前`;
  return day.format('YYYY-MM-DD');
}

/** 文件大小（人类可读） */
export function formatFileSize(bytes?: number | null): string {
  if (bytes === null || bytes === undefined) return '-';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(2)} MB`;
  return `${(bytes / 1024 / 1024 / 1024).toFixed(2)} GB`;
}

/** 置信度百分比 */
export function formatConfidence(score?: number | null): string {
  if (score === null || score === undefined) return '-';
  return `${(score * 100).toFixed(1)}%`;
}

/** 耗时（ms → 可读） */
export function formatDuration(ms?: number | null): string {
  if (ms === null || ms === undefined) return '-';
  if (ms < 1000) return `${ms} ms`;
  return `${(ms / 1000).toFixed(2)} s`;
}

/** 枚举 → 中文文案 */
export function enumText<T extends string>(value: T | undefined | null, mapping: Record<T, string>): string {
  if (!value) return '-';
  return mapping[value] ?? value;
}
