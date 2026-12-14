/** 消息流：自动滚动到底部，空状态 / 流式加载态 */
import { useEffect, useRef } from 'react';
import { Empty, Skeleton } from 'antd';
import { MessageOutlined } from '@ant-design/icons';
import type { ChatMessageView } from '@/types/agent';
import MessageBubble from './MessageBubble';
import styles from './AgentChat.module.css';

export interface MessageListProps {
  messages: ChatMessageView[];
  thinkingEnabled: boolean;
  panelOpen: boolean;
  onOpenPanel: () => void;
  onLoadThinkingHistory: (messageId: string) => void;
  historyLoading: boolean;
  loadingHistory: boolean;
  /** C5/C9 保存成功后同步气泡内结果 */
  onResultUpdated?: (messageId: string, result: ChatMessageView['result']) => void;
}

export default function MessageList({
  messages,
  thinkingEnabled,
  panelOpen,
  onOpenPanel,
  onLoadThinkingHistory,
  historyLoading,
  loadingHistory,
  onResultUpdated,
}: MessageListProps) {
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const nearBottom =
      container.scrollHeight - container.scrollTop - container.clientHeight < 200;
    if (nearBottom || messages.length <= 2) {
      bottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
    }
  }, [messages]);

  if (loadingHistory) {
    return (
      <div className={styles.messageList} ref={containerRef}>
        <Skeleton active avatar paragraph={{ rows: 3 }} style={{ padding: 16 }} />
      </div>
    );
  }

  if (messages.length === 0) {
    return (
      <div className={styles.messageList} ref={containerRef}>
        <div className={styles.emptyWrap}>
          <Empty
            image={<MessageOutlined style={{ fontSize: 44, color: 'rgba(22,119,255,0.35)' }} />}
            description={
              <span>
                开始对话式填报：选择模板 → 描述现场信息或上传资料 → Agent 生成与模板 100% 一致的表单
              </span>
            }
            style={{ maxWidth: 420 }}
          />
        </div>
      </div>
    );
  }

  return (
    <div className={styles.messageList} ref={containerRef}>
      {messages.map((message) => (
        <MessageBubble
          key={message.id}
          message={message}
          thinkingEnabled={thinkingEnabled}
          panelOpen={panelOpen}
          onOpenPanel={onOpenPanel}
          onLoadThinkingHistory={() => onLoadThinkingHistory(message.id)}
          historyLoading={historyLoading}
          onResultUpdated={onResultUpdated ? (result) => onResultUpdated(message.id, result) : undefined}
        />
      ))}
      <div ref={bottomRef} />
    </div>
  );
}
