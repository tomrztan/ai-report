/**
 * 思考过程面板：按契约 step_phase 顺序分组展示推理链。
 * 同一 phase 现在可能有多条步骤（节点级 1 条 + 工具级 N 条子步骤），组内按 step_seq 升序全部展示；
 * 非七阶段枚举的 phase（如 auditor 落 other）归到末尾「其他」组。
 * Web 端由页面放入右侧抽屉，H5 放入底部抽屉（由调用方决定 placement）。
 */
import { Button, Empty, Space, Tag } from 'antd';
import { HistoryOutlined, SyncOutlined } from '@ant-design/icons';
import type { ThinkingStep } from '@/types/agent';
import { STEP_PHASE_ORDER, type StepRunStatus } from '@/types/common';
import { STEP_PHASE_OTHER_TEXT, stepPhaseText } from '@/utils/constants';
import ThinkingStepItem from './ThinkingStepItem';
import styles from './ThinkingPanel.module.css';

export interface ThinkingPanelProps {
  steps: ThinkingStep[];
  /** 正在流式生成中（未出现的阶段补 pending 占位组） */
  streaming?: boolean;
  /** 加载历史思考记录（AG-04 追溯） */
  onLoadHistory?: () => void;
  historyLoading?: boolean;
  traceId?: string;
}

/** phase 分组（known 七阶段按契约顺序；未知 phase 合并进末尾「其他」组） */
interface PhaseGroup {
  /** 分组 key：七阶段 phase 或 other */
  phase: string;
  /** 分组标题（中文） */
  title: string;
  /** 组内步骤（按 stepSeq 升序） */
  steps: ThinkingStep[];
}

/** 阶段是否在七阶段契约枚举内 */
function isKnownPhase(phase: string): boolean {
  return (STEP_PHASE_ORDER as readonly string[]).includes(phase);
}

/** 构造 pending 占位步骤（流式中尚未出现的阶段） */
function makePendingStep(phase: string): ThinkingStep {
  return {
    id: `pending_${phase}`,
    stepSeq: -1,
    phase: (isKnownPhase(phase) ? phase : 'other') as ThinkingStep['phase'],
    status: 'pending',
    title: phase,
    description: '',
    timestamp: new Date().toISOString(),
  };
}

/**
 * 步骤按 phase 分组：
 * - 七阶段组恒按契约顺序排列；未知 phase 的步骤合并进末尾「其他」组；
 * - 流式中为尚未出现的阶段补 pending 占位组（保持七阶段推理链全景）；
 * - 非流式时隐藏无步骤的组（历史会话部分阶段未记录时不渲染空占位）。
 */
function buildPhaseGroups(steps: ThinkingStep[], streaming: boolean): PhaseGroup[] {
  const groups: PhaseGroup[] = STEP_PHASE_ORDER.map((phase) => ({
    phase,
    title: stepPhaseText(phase),
    steps: steps
      .filter((step) => step.phase === phase)
      .sort((a, b) => a.stepSeq - b.stepSeq),
  }));
  const otherSteps = steps
    .filter((step) => !isKnownPhase(step.phase))
    .sort((a, b) => a.stepSeq - b.stepSeq);
  if (otherSteps.length > 0) {
    groups.push({ phase: 'other', title: STEP_PHASE_OTHER_TEXT, steps: otherSteps });
  }
  if (streaming) {
    return groups.map((group) =>
      group.steps.length === 0 ? { ...group, steps: [makePendingStep(group.phase)] } : group,
    );
  }
  return groups.filter((group) => group.steps.length > 0);
}

/** 组聚合状态：任一 failed → failed；任一 running → running；否则 completed */
function groupStatus(group: PhaseGroup): StepRunStatus {
  if (group.steps.some((step) => step.status === 'failed')) return 'failed';
  if (group.steps.some((step) => step.status === 'running')) return 'running';
  return 'completed';
}

/** 组聚合状态 Tag */
const GROUP_STATUS_TAG: Record<StepRunStatus, { color: string; text: string }> = {
  pending: { color: 'default', text: '待执行' },
  running: { color: 'processing', text: '进行中' },
  completed: { color: 'success', text: '已完成' },
  failed: { color: 'error', text: '失败' },
};

export default function ThinkingPanel({
  steps,
  streaming = false,
  onLoadHistory,
  historyLoading = false,
  traceId,
}: ThinkingPanelProps) {
  if (steps.length === 0) {
    return (
      <div className={styles.panel}>
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description={streaming ? '等待 Agent 输出思考过程…' : '本条消息未生成思考过程'}
          style={{ padding: '24px 0' }}
        />
        {onLoadHistory ? (
          <div className={styles.historyBar}>
            <Button
              size="small"
              icon={<HistoryOutlined />}
              loading={historyLoading}
              onClick={onLoadHistory}
            >
              加载会话历史思考记录
            </Button>
          </div>
        ) : null}
      </div>
    );
  }

  const groups = buildPhaseGroups(steps, streaming);
  const completedCount = groups.filter((group) => groupStatus(group) === 'completed').length;
  const anyFailed = groups.some((group) => groupStatus(group) === 'failed');

  return (
    <div className={styles.panel}>
      <div className={styles.toolbar}>
        <Space size={8} wrap>
          <Tag bordered={false} color={anyFailed ? 'error' : streaming ? 'processing' : 'success'}>
            {streaming ? <SyncOutlined spin /> : null} 已完成阶段 {completedCount}/{groups.length}
          </Tag>
          {traceId ? (
            <Tag bordered={false}>trace_id: {traceId}</Tag>
          ) : null}
        </Space>
      </div>
      <div className={styles.stepList}>
        {groups.map((group) => {
          const status = groupStatus(group);
          return (
            <section key={group.phase} className={styles.phaseGroup}>
              <div className={styles.phaseHead}>
                <span className={styles.phaseTitle}>{group.title}</span>
                <Tag bordered={false} color={GROUP_STATUS_TAG[status].color}>
                  {GROUP_STATUS_TAG[status].text}
                </Tag>
                <span className={styles.phaseCount}>{group.steps.length} 步</span>
              </div>
              <div className={styles.phaseSteps}>
                {group.steps.map((step, index) => (
                  <ThinkingStepItem
                    key={`${group.phase}_${step.stepSeq}_${step.id}`}
                    step={step}
                    index={index}
                  />
                ))}
              </div>
            </section>
          );
        })}
      </div>
      {/* 历史记录入口固定在弹窗最底部（2026-10-25 用户需求） */}
      {onLoadHistory ? (
        <div className={styles.historyBar}>
          <Button
            size="small"
            type="text"
            icon={<HistoryOutlined />}
            loading={historyLoading}
            onClick={onLoadHistory}
          >
            历史记录
          </Button>
        </div>
      ) : null}
    </div>
  );
}
