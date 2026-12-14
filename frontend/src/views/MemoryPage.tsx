/** 上下文记忆管理（契约 MC-01~MC-06）：用户偏好 / 交互历史 / 任务状态 */
import { Tabs } from 'antd';
import PageContainer from '@/components/common/PageContainer';
import PreferencesTab from './memory/PreferencesTab';
import InteractionsTab from './memory/InteractionsTab';
import TaskStatesTab from './memory/TaskStatesTab';

export default function MemoryPage() {
  return (
    <PageContainer
      title="上下文记忆"
      description="跨会话用户偏好 / 历史交互摘要（memory_record 自动写入）/ 当前任务状态（memory_observe 注入同源视图）"
    >
      <Tabs
        defaultActiveKey="preferences"
        items={[
          { key: 'preferences', label: '用户偏好', children: <PreferencesTab /> },
          { key: 'interactions', label: '交互历史', children: <InteractionsTab /> },
          { key: 'tasks', label: '任务状态', children: <TaskStatesTab /> },
        ]}
      />
    </PageContainer>
  );
}
