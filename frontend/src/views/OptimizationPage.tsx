/** 模型优化页（CF-04/05）：反馈统计 / 反馈列表与闭环 / 优化任务与版本登记 */
import { useState } from 'react';
import { Card, Select, Tag, message } from 'antd';
import PageContainer from '@/components/common/PageContainer';
import FeedbackStatsPanel from './optimization/FeedbackStatsPanel';
import FeedbackListPanel from './optimization/FeedbackListPanel';
import OptimizationTaskPanel from '@/components/Optimization/OptimizationTaskPanel';

type OptimizationTab = 'stats' | 'feedbacks' | 'tasks';

export default function OptimizationPage() {
  const [tab, setTab] = useState<OptimizationTab>('stats');
  /** 从统计建议带入优化任务创建表单的文案 */
  const [suggestionText, setSuggestionText] = useState('');

  return (
    <PageContainer
      title="模型优化"
      description="审核反馈闭环与模型优化登记（CF-04/05，不做在线训练）"
      extra={<Tag bordered={false} color="geekblue">反馈统计 → 优化任务 → 版本登记</Tag>}
    >
      <Card size="small" styles={{ body: { padding: 16 } }}>
        <Select
          value={tab}
          style={{ minWidth: 260 }}
          options={[
            { value: 'stats', label: '反馈统计（CF-04）' },
            { value: 'feedbacks', label: '反馈列表与处理（CF-04）' },
            { value: 'tasks', label: '优化任务与版本（CF-05）' },
          ]}
          onChange={(value) => setTab(value as OptimizationTab)}
        />
      </Card>

      <div style={{ marginTop: 12 }}>
        {tab === 'stats' ? (
          <FeedbackStatsPanel
            onUseSuggestion={(text) => {
              setSuggestionText(text);
              setTab('tasks');
              message.info('已带入优化任务创建表单，请在「优化任务与版本」页签完成创建');
            }}
          />
        ) : null}
        {tab === 'feedbacks' ? <FeedbackListPanel /> : null}
        {tab === 'tasks' ? <OptimizationTaskPanel suggestionText={suggestionText} /> : null}
      </div>
    </PageContainer>
  );
}
