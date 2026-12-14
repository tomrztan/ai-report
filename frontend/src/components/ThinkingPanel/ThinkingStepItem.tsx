/** 思考链单步：状态图标 + 角色/工具标识 + 耗时 + 可展开详情（需求 5.3 ThinkingStep + C6 增强 agent/tool） */
import { useMemo, useState, type ReactNode } from 'react';
import {
  CheckCircleFilled,
  CloseCircleFilled,
  LoadingOutlined,
  MinusOutlined,
  RightOutlined,
} from '@ant-design/icons';
import clsx from 'clsx';
import { Tag } from 'antd';
import type { ThinkingStep } from '@/types/agent';
import { stepPhaseText, toolText } from '@/utils/constants';
import { formatDuration } from '@/utils/format';
import styles from './ThinkingPanel.module.css';

export interface ThinkingStepItemProps {
  step: ThinkingStep;
  index: number;
}

/** detail JSON 序列化截断阈值（超长截断并提示，避免面板渲染超大输出） */
const DETAIL_MAX_CHARS = 2000;

/** 详情展开后的渲染分段 */
interface DetailSection {
  label: string;
  text: unknown;
}

function renderStatusIcon(status: ThinkingStep['status'], index: number): ReactNode {
  switch (status) {
    case 'completed':
      return <CheckCircleFilled className={styles.iconOk} />;
    case 'failed':
      return <CloseCircleFilled className={styles.iconFail} />;
    case 'running':
      return <LoadingOutlined className={styles.iconRunning} spin />;
    default:
      return (
        <span className={styles.iconPending}>
          <MinusOutlined />
          <em>{index + 1}</em>
        </span>
      );
  }
}

/** JSON 序列化（两空格缩进），超长截断并追加提示 */
function stringifyTruncated(value: unknown): string {
  if (value === undefined) return '（无）';
  const text = JSON.stringify(value, null, 2) ?? String(value);
  return text.length > DETAIL_MAX_CHARS ? `${text.slice(0, DETAIL_MAX_CHARS)}…已截断` : text;
}

/**
 * detail 分段解析：
 * - 工具级子步骤 detail 为 JSON 字符串 {"agent","tool","input","output","status"} → 输出「输入 / 输出」两段；
 * - 其他合法 JSON 对象 → 整段格式化；
 * - 非 JSON / 解析失败 → 返回 null，回退现有纯文本渲染。
 */
function buildDetailSections(detail?: string): DetailSection[] | null {
  if (typeof detail !== 'string') return null;
  const trimmed = detail.trim();
  if (!trimmed.startsWith('{')) return null;
  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    return null;
  }
  if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) return null;
  const record = parsed as Record<string, unknown>;
  if ('input' in record || 'output' in record) {
    return [
      { label: '输入', text: record.input },
      { label: '输出', text: record.output },
    ];
  }
  return [{ label: '详情', text: record }];
}

export default function ThinkingStepItem({ step, index }: ThinkingStepItemProps) {
  const [open, setOpen] = useState(false);
  const metadata = step.metadata;
  /** 工具中文名（未知标识原样展示；无工具为 null 不渲染） */
  const toolName = toolText(step.tool);
  const detailSections = useMemo(() => buildDetailSections(step.detail), [step.detail]);
  const expandable = Boolean(step.detail || metadata);
  const confidence = metadata?.confidence;

  return (
    <div className={clsx(styles.step, styles[`step_${step.status}`])}>
      <button
        type="button"
        className={styles.stepHead}
        onClick={() => {
          if (expandable) setOpen((prev) => !prev);
        }}
        disabled={!expandable}
      >
        <span className={styles.stepIcon}>{renderStatusIcon(step.status, index)}</span>
        <span className={styles.stepTitle}>{stepPhaseText(step.phase)}</span>
        {step.agent ? <span className={styles.stepAgent}>{step.agent}</span> : null}
        <span className={styles.stepDesc}>{step.description || step.title}</span>
        {toolName ? (
          <Tag bordered={false} color="blue" className={styles.stepTool}>
            {toolName}
          </Tag>
        ) : null}
        {step.duration !== undefined && step.duration !== null ? (
          <Tag bordered={false} color="default" className={styles.stepDuration}>
            {formatDuration(step.duration)}
          </Tag>
        ) : null}
        {expandable ? (
          <RightOutlined className={clsx(styles.arrow, open ? styles.arrowOpen : '')} />
        ) : (
          <span className={styles.arrowPlaceholder} />
        )}
      </button>
      {open && expandable ? (
        <div className={styles.stepBody}>
          {detailSections ? (
            detailSections.map((section) => (
              <div key={section.label}>
                <div className={styles.metaLabel}>{section.label}：</div>
                <pre className={styles.stepDetail}>{stringifyTruncated(section.text)}</pre>
              </div>
            ))
          ) : step.detail ? (
            <pre className={styles.stepDetail}>{step.detail}</pre>
          ) : null}
          {metadata?.matchedFields?.length ? (
            <div className={styles.metaRow}>
              <span className={styles.metaLabel}>匹配字段：</span>
              {metadata.matchedFields.join('、')}
            </div>
          ) : null}
          {metadata?.retrievedDocs?.length ? (
            <div className={styles.metaRow}>
              <span className={styles.metaLabel}>检索文档：</span>
              {metadata.retrievedDocs.join('、')}
            </div>
          ) : null}
          {confidence !== undefined && confidence !== null ? (
            <div className={styles.metaRow}>
              <span className={styles.metaLabel}>阶段置信度：</span>
              {(confidence * 100).toFixed(1)}%
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
