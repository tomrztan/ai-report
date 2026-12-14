/** 任务状态页签（MC-04 / MC-05）：分页表格 + user_id 下拉模糊筛选 + state_json 展开 + 删除 */
import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { App, Button, Table, Typography, message } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { DeleteOutlined, ReloadOutlined } from '@ant-design/icons';
import { deleteMemoryTaskState, listMemoryTaskStates, listMemoryUserOptions } from '@/api/memory';
import { notifyError } from '@/api/http';
import type { MemoryTaskState } from '@/types/memory';
import { formatDateTime } from '@/utils/format';
import IdSelect, { type IdSelectOption } from '@/components/common/IdSelect';
import QueryState from '@/components/common/QueryState';
import styles from '../MemoryPage.module.css';

const { Text } = Typography;

interface TaskStateQuery {
  user_id?: string;
  page: number;
  page_size: number;
}

export default function TaskStatesTab() {
  const { modal } = App.useApp();
  const queryClient = useQueryClient();
  const [query, setQuery] = useState<TaskStateQuery>({ page: 1, page_size: 20 });

  const listQuery = useQuery({
    queryKey: ['memory-task-states', query],
    queryFn: () => listMemoryTaskStates(query),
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

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['memory-task-states'] });

  const deleteMutation = useMutation({
    mutationFn: (stateId: string) => deleteMemoryTaskState(stateId),
    onSuccess: () => {
      message.success('任务状态已删除');
      invalidate();
    },
    onError: notifyError,
  });

  const handleDelete = (record: MemoryTaskState) => {
    modal.confirm({
      title: '确认删除该任务状态？',
      content: `用户 ${record.user_id} 的「${record.scope}」状态删除后，下次会话将重新建立`,
      okText: '删除',
      okType: 'danger',
      cancelText: '取消',
      onOk: () => deleteMutation.mutateAsync(record.state_id),
    });
  };

  const columns: ColumnsType<MemoryTaskState> = [
    { title: '用户', dataIndex: 'user_id', key: 'user_id', width: 160, ellipsis: true },
    {
      title: 'scope',
      dataIndex: 'scope',
      key: 'scope',
      width: 200,
      ellipsis: true,
      render: (value: string) => <Text code>{value}</Text>,
    },
    {
      title: '更新时间',
      dataIndex: 'updated_at',
      key: 'updated_at',
      width: 150,
      render: (value: string | null) => formatDateTime(value),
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
        emptyText="暂无任务状态（用户 + scope 唯一，记录最近模板 / 最近会话 / 阶段）"
      >
        <Table<MemoryTaskState>
          rowKey="state_id"
          columns={columns}
          dataSource={listQuery.data?.items ?? []}
          loading={listQuery.isFetching}
          size="middle"
          scroll={{ x: 'max-content' }}
          expandable={{
            /** state_json 展开行：JSON 预览（记录最近模板 / 最近会话 / 阶段等） */
            expandedRowRender: (record) => (
              <pre className={styles.pre}>{JSON.stringify(record.state_json ?? {}, null, 2)}</pre>
            ),
            rowExpandable: () => true,
          }}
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
