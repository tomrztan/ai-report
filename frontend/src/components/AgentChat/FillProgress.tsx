/**
 * 填报进度指示（流式过程中）：按七阶段思考链推进估算完成百分比，并线性外推
 * 预计剩余时间（分钟为单位）。仅在消息 streaming 且尚未产出 result 时渲染。
 *
 * 估算口径（确定性，零后端依赖）：
 * - 进度 = 已到达的最大阶段序号 / 七阶段数（STEP_PHASE_ORDER），封顶 95%；
 *   「其他」（other）等扩展阶段不计入推进，但计入已用时；
 * - 剩余时间 = (1 - p) / p × 已用时（线性外推，≥1 分钟按分钟向上取整，
 *   封顶 10 分钟防长尾误导；p 过小或无思考步时按经验总时长 90s 折算兜底）；
 * - 每秒重渲染一次刷新已用时（streaming 结束由父组件卸载本组件）。
 */
import { useEffect, useState } from 'react';
import { Progress, Space, Typography } from 'antd';
import { STEP_PHASE_ORDER } from '@/types/common';
import { stepPhaseText } from '@/utils/constants';
import type { ChatMessageView } from '@/types/agent';
import styles from './AgentChat.module.css';

const { Text } = Typography;

/** 经验总时长（秒）：思考关闭/尚未产生阶段步时的兜底折算基准 */
const FALLBACK_TOTAL_SECONDS = 90;
/** 进度百分比上限（result 帧到达前不显示 100%，避免「假完成」） */
const PROGRESS_CAP = 95;
/** 剩余时间外推上限（分钟） */
const REMAINING_CAP_MINUTES = 10;

/** 已到达的最大七阶段序号（-1 = 尚未进入任何契约阶段） */
function maxPhaseIndex(message: ChatMessageView): number {
  let max = -1;
  message.thinking.forEach((step) => {
    const idx = (STEP_PHASE_ORDER as readonly string[]).indexOf(step.phase);
    if (idx > max) max = idx;
  });
  return max;
}

export default function FillProgress({ message }: { message: ChatMessageView }) {
  const [, setTick] = useState(0);

  // streaming 期间每秒刷新「已用时」（组件仅在 streaming 态挂载，无需清理外的守卫）
  useEffect(() => {
    const timer = window.setInterval(() => setTick((value) => value + 1), 1000);
    return () => window.clearInterval(timer);
  }, []);

  const startedAt = message.createdAt ? new Date(message.createdAt).getTime() : Date.now();
  const elapsedSeconds = Math.max(0, (Date.now() - startedAt) / 1000);

  const phaseIdx = maxPhaseIndex(message);
  const currentPhase = [...message.thinking].reverse().find((step) => step.status === 'running');

  let percent: number;
  if (phaseIdx >= 0) {
    percent = Math.min(PROGRESS_CAP, ((phaseIdx + 1) / STEP_PHASE_ORDER.length) * 100);
  } else {
    percent = Math.min(PROGRESS_CAP, (elapsedSeconds / FALLBACK_TOTAL_SECONDS) * 100);
  }

  let remainingText: string;
  const progressRatio = percent / 100;
  if (elapsedSeconds >= 15 && progressRatio > 0.1) {
    const remainingMinutes = Math.min(
      REMAINING_CAP_MINUTES,
      ((1 - progressRatio) / progressRatio) * (elapsedSeconds / 60),
    );
    remainingText = `预计剩余约 ${remainingMinutes < 1 ? 1 : Math.ceil(remainingMinutes)} 分钟`;
  } else {
    remainingText = '预估总时长约 2 分钟';
  }

  const elapsedText =
    elapsedSeconds >= 60
      ? `已用时 ${Math.floor(elapsedSeconds / 60)} 分 ${Math.round(elapsedSeconds % 60)} 秒`
      : `已用时 ${Math.round(elapsedSeconds)} 秒`;

  return (
    <div className={styles.fillProgress}>
      <Progress percent={Math.round(percent)} size="small" status="active" showInfo={false} />
      <Space size={10} wrap>
        <Text type="secondary" style={{ fontSize: 12 }}>
          {currentPhase ? `当前阶段：${stepPhaseText(currentPhase.phase)}` : '正在解析请求…'}
        </Text>
        <Text type="secondary" style={{ fontSize: 12 }}>
          {elapsedText}
        </Text>
        <Text type="secondary" style={{ fontSize: 12 }}>
          {remainingText}
        </Text>
      </Space>
    </div>
  );
}
