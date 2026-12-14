/** 置信度标识：分数 + 高/中/低档位（CF-01/CF-02） */
import { Progress, Tag, Tooltip } from 'antd';
import {
  CONFIDENCE_LEVEL_COLOR,
  CONFIDENCE_LEVEL_TEXT,
  REVIEW_STRATEGY_SHORT_TEXT,
  confidenceLevel,
} from '@/utils/confidence';
import { formatConfidence } from '@/utils/format';
import type { ReviewStrategy } from '@/types/common';

export interface ConfidenceTagProps {
  score?: number | null;
  strategy?: ReviewStrategy | null;
  /** 是否显示分数文本 */
  showScore?: boolean;
}

export default function ConfidenceTag({ score, strategy, showScore = true }: ConfidenceTagProps) {
  const level = confidenceLevel(score);
  return (
    <Tooltip title={`置信度档位：${CONFIDENCE_LEVEL_TEXT[level]}（阈值 0.95 / 0.85）`}>
      <Tag color={CONFIDENCE_LEVEL_COLOR[level]} bordered={false} style={{ marginInlineEnd: 0 }}>
        {showScore ? `置信度 ${formatConfidence(score)}` : `置信度${CONFIDENCE_LEVEL_TEXT[level]}`}
        {strategy ? ` · ${REVIEW_STRATEGY_SHORT_TEXT[strategy]}` : ''}
      </Tag>
    </Tooltip>
  );
}

export interface ConfidenceGaugeProps {
  score?: number | null;
  size?: number;
}

/** 环形置信度展示（审核弹窗） */
export function ConfidenceGauge({ score, size = 96 }: ConfidenceGaugeProps) {
  const level = confidenceLevel(score);
  const percent = score === null || score === undefined ? 0 : Math.round(score * 100);
  return (
    <Progress
      type="circle"
      size={size}
      percent={percent}
      status={level === 'low' ? 'exception' : level === 'medium' ? 'normal' : 'success'}
      format={() => (
        <span>
          <div style={{ fontSize: 18, fontWeight: 600 }}>{formatConfidence(score)}</div>
          <div style={{ fontSize: 12, color: 'rgba(0,0,0,0.45)' }}>
            {CONFIDENCE_LEVEL_TEXT[level]}置信度
          </div>
        </span>
      )}
    />
  );
}
