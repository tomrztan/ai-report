/** 通用状态标签：统一枚举文案与颜色 */
import { Tag } from 'antd';

export interface StatusTagProps {
  /** 枚举原值 */
  value: string | null | undefined;
  /** 枚举 → 文案映射 */
  textMap: Record<string, string>;
  /** 枚举 → AntD 颜色映射（可选） */
  colorMap?: Record<string, string>;
  /** 未知枚举兜底颜色 */
  fallbackColor?: string;
}

export default function StatusTag({
  value,
  textMap,
  colorMap,
  fallbackColor = 'default',
}: StatusTagProps) {
  if (!value) return <span>-</span>;
  return (
    <Tag color={colorMap?.[value] ?? fallbackColor} bordered={false}>
      {textMap[value] ?? value}
    </Tag>
  );
}
