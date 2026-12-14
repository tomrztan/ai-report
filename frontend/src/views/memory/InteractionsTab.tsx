/** 交互历史页签（MC-02 / MC-03）：分页表格 + user_id 下拉模糊筛选 + 删除 */
import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { App, Button, Table, Tag, Typography, message } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { DeleteOutlined, ReloadOutlined } from '@ant-design/icons';
import { deleteMemoryInteraction, listMemoryInteractions, listMemoryUserOptions } from '@/api/memory';
import { notifyError } from '@/api/http';
import type { MemoryInteraction } from '@/types/memory';
import { GENERATION_TYPE_TEXT } from '@/utils/constants';
import { formatDateTime } from '@/utils/format';
import IdSelect, { type IdSelectOption } from '@/components/common/IdSelect';
import QueryState from '@/components/common/QueryState';
import styles from '../MemoryPage.module.css';

const { Text } = Typography;

interface InteractionQuery {
  user_id?: string;
  page: number;
  page_size: number;
}

/** 结果 outcome 中文映射（未知值原样展示） */
const OUTCOME_TEXT: Record<string, string> = {
  success: '成功',
  failed: '失败',
};

const OUTCOME_COLOR: Record<string, string> = {
  success: 'green',
  failed: 'red',
};

export default function InteractionsTab() {
  const { modal } = App.useApp();
  const queryClient = useQueryClient();
  const [query, setQuery] = useState<InteractionQuery>({ page: 1, page_size: 20 });

  const listQuery = useQuery({
    queryKey: ['memory-interactions', query],
    queryFn: () => listMemoryInteractions(query),
  });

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

  const invalidate = () =>
    queryClient.invalidateQueries({ queryKey: ['memory-interactions'] });

  const deleteMutation = useMutation({
    mutationFn: (interactionId: string) => deleteMemoryInteraction(interactionId),
    onSuccess: () => {
      message.success('交互记录已删除');
      invalidate();
    },
    onError: notifyError,
  });

  const handleDelete = (record: MemoryInteraction) => {
    modal.confirm({
      title: '确认删除该交互记录？',
      content: `${formatDateTime(record.created_at)} 的交互摘要「${record.summary}」删除后不可恢复`,
      okText: '删除',
      okType: 'danger',
      cancelText: '取消',
      onOk: () => deleteMutation.mutateAsync(record.interaction_id),
    });
  };

  const columns: ColumnsType<MemoryInteraction> = [
    {
      title: '摘要',
      dataIndex: 'summary',
      key: 'summary',
      ellipsis: true,
    },
    {
      title: '生成类型',
      dataIndex: 'generation_type',
      key: 'generation_type',
      width: 140,
      render: (value: string) =>
        GENERATION_TYPE_TEXT[value as keyof typeof GENERATION_TYPE_TEXT] ?? value,
    },
    {
      title: '模板',
      dataIndex: 'template_ids',
      key: 'template_ids',
      width: 160,
      render: (value: string[] | null) => {
        const ids = value ?? [];
        if (ids.length === 0) return <Text type="secondary">-</Text>;
        return (
          <span>
            {ids.map((id) => (
              <Tag key={id} bordered={false}>
                {id.length > 10 ? `${id.slice(0, 10)}…` : id}
              </Tag>
            ))}
          </span>
        );
      },
    },
    {
      title: '结果',
      dataIndex: 'outcome',
      key: 'outcome',
      width: 90,
      render: (value: string | null) =>
        value ? (
          <Tag bordered={false} color={OUTCOME_COLOR[value] ?? 'default'}>
            {OUTCOME_TEXT[value] ?? value}
          </Tag>
        ) : (
          <Tag bordered={false} color="default">
            未知
          </Tag>
        ),
    },
    {
      title: 'trace_id',
      dataIndex: 'trace_id',
      key: 'trace_id',
      width: 150,
      render: (value: string | null) => (value ? <Text code>{value}</Text> : <Text type="secondary">-</Text>),
    },
    {
      title: '时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 140,
      render: (value: string) => formatDateTime(value),
    },
    {
      title: '操作',
      key: 'action',
      width: 80,
      fixed: 'right',
      render: (_, record) => (
        <Button type="link" size="small" danger icon={<DeleteOutlined />} onClick={() => handleDelete(record)} />
      ),
    },
  ];

  return (
    <div>
      <div className={styles.toolbar}>
        <IdSelect
          placeholder="按 user_id 筛选（可输入模糊匹配）"
          options={userOptions}
          onChange={(value) => setQuery((prev) => ({ ...prev, user_id: value, page: 1 }))}
        />
        <Button icon={<ReloadOutlined />} onClick={() => listQuery.refetch()} />
      </div>
      <QueryState
        status={listQuery.status}
        error={listQuery.error}
        hasData={Boolean(listQuery.data)}
        isEmpty={(listQuery.data?.items ?? []).length === 0}
        onRetry={() => listQuery.refetch()}
        emptyText="暂无交互历史（finalize 阶段自动写入）"
      >
        <Table<MemoryInteraction>
          rowKey="interaction_id"
          columns={columns}
          dataSource={listQuery.data?.items ?? []}
          loading={listQuery.isFetching}
          size="middle"
          scroll={{ x: 'max-content' }}
          pagination={{
            current: listQuery.data?.page ?? 1,
            pageSize: listQuery.data?.page_size ?? 20,
            total: listQuery.data?.total ?? 0,
            showSizeChanger: true,
            showTotal: (total) => <Text type="secondary">共 {total} 条</Text>,
            onChange: (page, pageSize) => setQuery((prev) => ({ ...prev, page, page_size: pageSize })),
          }}
        />
      </QueryState>
    </div>
  );
}
