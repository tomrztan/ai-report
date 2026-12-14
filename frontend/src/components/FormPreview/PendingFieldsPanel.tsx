/**
 * 待补字段清单内容（QL-06 / QL-03）：展示 confidence_details.pending_fields
 * （label + 原因中文映射），并提供「生成追问」。
 *
 * 版式演进（用户需求 2026-10-21）：原独立折叠面板并入 FormPreview 底部
 * 「待补字段 / 原始填充数据（JSON）」水平 Tabs（默认待补字段、默认展开），
 * 本组件只负责 Tab 内容；图标/计数 Tag 由 FormPreview 的 Tab label 承担。
 *
 * 追问通路裁定：FormPreview 仅在 AgentChat 页内被引用（MessageBubble / ResultSummaryTable
 * 展开行），ChatInput 与其同页常驻，故「生成追问」直接写入 sessionStore.chatDraft
 * （seq 自增驱动 ChatInput 追加到输入框），无需剪贴板兜底；非会话场景写入 store
 * 无消费者、无副作用。
 */
import { useMemo } from 'react';
import { Button, Tooltip, Typography } from 'antd';
import { SendOutlined } from '@ant-design/icons';
import type { PendingField } from '@/types/agent';
import { PENDING_FIELD_REASON_TEXT } from '@/utils/constants';
import { useSessionStore } from '@/stores/sessionStore';
import styles from './FormPreview.module.css';

const { Text } = Typography;

/** 单条待补字段的展示名（label 缺失回退 key） */
function pendingLabel(field: PendingField): string {
  return field.label ?? field.key;
}

/** 单条待补字段的原因中文文案（白名单外/缺失按「原因未知」） */
function pendingReasonText(field: PendingField): string {
  return field.reason ? PENDING_FIELD_REASON_TEXT[field.reason] : PENDING_FIELD_REASON_TEXT.unknown;
}

/** 把待补字段拼接为一条追问文案（例：「请补充以下信息：\n1. 联系人（资料中未找到）…」） */
function buildFollowUpText(fields: PendingField[]): string {
  const items = fields.map(
    (field, index) => `${index + 1}. ${pendingLabel(field)}（${pendingReasonText(field)}）`,
  );
  return `请补充以下信息：\n${items.join('\n')}`;
}

export interface PendingFieldsPanelProps {
  /** 待补字段清单（由 FormPreview 经 recordGuards 守卫收窄后传入；空数组时本组件不渲染） */
  fields: PendingField[];
}

export default function PendingFieldsPanel({ fields }: PendingFieldsPanelProps) {
  const followUpText = useMemo(() => buildFollowUpText(fields), [fields]);

  /** 「生成追问」：写入全局草稿，由 ChatInput 追加进输入框（不清空用户已输入内容） */
  const handleGenerateFollowUp = () => {
    useSessionStore.getState().pushChatDraft(followUpText);
  };

  if (fields.length === 0) return null;

  return (
    <div>
      <Text type="secondary" className={styles.pendingHint}>
        资料中未找到或存疑的字段，可补充资料后追问重填
      </Text>
      <ol className={styles.pendingList}>
        {fields.map((field) => (
          <li key={field.key}>
            <Text strong>{pendingLabel(field)}</Text>
            <Text type="secondary">（{pendingReasonText(field)}）</Text>
          </li>
        ))}
      </ol>
      <div className={styles.pendingActions}>
        <Tooltip title="把待补字段拼接为追问文案，写入下方聊天输入框">
          <Button
            size="small"
            type="link"
            icon={<SendOutlined />}
            onClick={handleGenerateFollowUp}
          >
            生成追问
          </Button>
        </Tooltip>
      </div>
    </div>
  );
}
