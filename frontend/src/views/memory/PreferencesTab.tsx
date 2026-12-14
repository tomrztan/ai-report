/** 用户偏好页签（MC-01 / MC-06）：按 user_id 下拉模糊选择加载概览 + 偏好 JSON 编辑 + 偏好语句提取 */
import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Button, Card, Descriptions, Table, Tabs, Typography } from 'antd';
import { ReloadOutlined } from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import { getMemoryOverview, listMemoryUserOptions } from '@/api/memory';
import type { MemoryInteraction, MemoryOverview, MemoryTaskState } from '@/types/memory';
import { GENERATION_TYPE_TEXT } from '@/utils/constants';
import { formatDateTime } from '@/utils/format';
import IdSelect, { type IdSelectOption } from '@/components/common/IdSelect';
import QueryState from '@/components/common/QueryState';
import PreferenceJsonCard from './PreferenceJsonCard';
import PreferenceExtractCard from './PreferenceExtractCard';
import styles from '../MemoryPage.module.css';

const { Text } = Typography;

/** 任务状态概览列（scope / 更新时间） */
const taskColumns: ColumnsType<MemoryTaskState> = [
  { title: 'scope', dataIndex: 'scope', key: 'scope', width: 180, ellipsis: true, render: (v: string) => <Text code>{v}</Text> },
  {
    title: '状态摘要',
    key: 'summary',
    ellipsis: true,
    render: (_, record) => <Text code>{JSON.stringify(record.state_json ?? {})}</Text>,
  },
  { title: '更新时间', dataIndex: 'updated_at', key: 'updated_at', width: 150, render: (v: string | null) => formatDateTime(v) },
];

/** 最近交互列（≤5） */
const interactionColumns: ColumnsType<MemoryInteraction> = [
  { title: '时间', dataIndex: 'created_at', key: 'created_at', width: 140, render: (v: string) => formatDateTime(v) },
  { title: '摘要', dataIndex: 'summary', key: 'summary', ellipsis: true },
  {
    title: '生成类型',
    dataIndex: 'generation_type',
    key: 'generation_type',
    width: 130,
    render: (value: string) => GENERATION_TYPE_TEXT[value as keyof typeof GENERATION_TYPE_TEXT] ?? value,
  },
];

/** overview.task_state 兼容数组 / 历史单对象形态 */
function normalizeTaskStates(overview: MemoryOverview | null | undefined): MemoryTaskState[] {
  if (!overview?.task_state) return [];
  return Array.isArray(overview.task_state) ? overview.task_state : [overview.task_state];
}

export default function PreferencesTab() {
  const [queriedUserId, setQueriedUserId] = useState('');

  /** user_id 候选（MC-07 本地小数据集，一次性加载 + 本地模糊过滤） */
  const userOptionsQuery = useQuery({
    queryKey: ['memory-user-options'],
    queryFn: () => listMemoryUserOptions(),
    staleTime: 30_000,
  });
  const userOptions: IdSelectOption[] = useMemo(
    () => (userOptionsQuery.data ?? []).map((id) => ({ value: id, label: id })),
    [userOptionsQuery.data],
  );

  const overviewQuery = useQuery({
    queryKey: ['memory-overview', queriedUserId],
    queryFn: () => getMemoryOverview(queriedUserId),
    enabled: Boolean(queriedUserId),
  });

  const overview = overviewQuery.data ?? null;
  const taskStates = normalizeTaskStates(overview);

  return (
    <div>
      <div style={{ display: 'flex', gap: 8, maxWidth: 480, marginBottom: 12 }}>
        <IdSelect
          placeholder="选择 user_id 加载记忆概览（可输入模糊匹配）"
          options={userOptions}
          onChange={(value) => setQueriedUserId(value ?? '')}
        />
        <Button
          icon={<ReloadOutlined />}
          disabled={!queriedUserId}
          onClick={() => overviewQuery.refetch()}
        />
      </div>
      {queriedUserId ? (
        <QueryState
          status={overviewQuery.status}
          error={overviewQuery.error}
          hasData={Boolean(overviewQuery.data)}
          isEmpty={false}
          onRetry={() => overviewQuery.refetch()}
        >
          <div className={styles.section}>
            <PreferenceJsonCard
              overview={overview}
              onChanged={() => overviewQuery.refetch()}
            />
            <Card size="small" title="记忆概览（偏好 + 最近交互 ≤5 + 活动任务状态）">
              <Descriptions size="small" column={3}>
                <Descriptions.Item label="偏好项数">
                  {Object.keys(overview?.preferences?.preferences_json ?? {}).length}
                </Descriptions.Item>
                <Descriptions.Item label="最近交互">
                  {(overview?.interactions ?? []).length} 条
                </Descriptions.Item>
                <Descriptions.Item label="活动任务状态">
                  {taskStates.length} 项
                </Descriptions.Item>
              </Descriptions>
              <Tabs
                size="small"
                items={[
                  {
                    key: 'recent',
                    label: '最近交互',
                    children: (
                      <Table<MemoryInteraction>
                        rowKey="interaction_id"
                        columns={interactionColumns}
                        dataSource={overview?.interactions ?? []}
                        size="small"
                        scroll={{ x: 'max-content' }}
                        pagination={false}
                      />
                    ),
                  },
                  {
                    key: 'tasks',
                    label: '任务状态',
                    children: (
                      <Table<MemoryTaskState>
                        rowKey="state_id"
                        columns={taskColumns}
                        dataSource={taskStates}
                        size="small"
                        scroll={{ x: 'max-content' }}
                        pagination={false}
                      />
                    ),
                  },
                ]}
              />
            </Card>
            <PreferenceExtractCard
              userId={queriedUserId}
              onChanged={() => overviewQuery.refetch()}
            />
          </div>
        </QueryState>
      ) : (
        <Typography.Text type="secondary">
          输入 user_id 后加载该用户的偏好、最近交互与活动任务状态（observe 阶段注入内容的同源视图）
        </Typography.Text>
      )}
    </div>
  );
}
