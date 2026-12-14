/** 智能填报页：组合 AgentChat 容器（全屏高度布局） */
import AgentChat from '@/components/AgentChat';

export default function AgentChatPage() {
  return (
    <div style={{ height: 'calc(100vh - 40px)', minHeight: 480 }}>
      <AgentChat />
    </div>
  );
}
