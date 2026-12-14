/** 领域语义条目页签（SC-01~SC-05）：检索筛选 / 新建编辑 / 批量确认停用 / 删除 */
import { useState } from 'react';
import type { Key } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { App, Button, Input, Select, Space, Table, Tag, Typography, message } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { DeleteOutlined, EditOutlined, PlusOutlined, ReloadOutlined } from '@ant-design/icons';
import { batchSemanticTermStatus, deleteSemanticTerm, listSemanticTerms } from '@/api/semantic';
import { notifyError } from '@/api/http';
import type { SemanticDomain, SemanticStatus, SemanticTerm } from '@/types/semantic';
import {
  SEMANTIC_DOMAIN_COLOR,
  SEMANTIC_DOMAIN_TEXT,
  SEMANTIC_STATUS_COLOR,
  SEMANTIC_STATUS_TEXT,
} from '@/utils/constants';
import { formatDateTime } from '@/utils/format';
import QueryState from '@/components/common/QueryState';
import StatusTag from '@/components/common/StatusTag';
import SemanticTermsModal from './SemanticTermsModal';
import styles from '../SemanticCoordinatePage.module.css';

const { Text } = Typography;

interface TermQuery {
  domain?: SemanticDomain;
  status?: SemanticStatus;
  keyword?: string;
  page: number;
  page_size: number;
}

const DOMAIN_OPTIONS = Object.entries(SEMANTIC_DOMAIN_TEXT).map(([value, label]) => ({
  value,
  label,
}));

const STATUS_OPTIONS = Object.entries(SEMANTIC_STATUS_TEXT).map(([value, label]) => ({
  value,
  label,
}));

export default function SemanticTermsTab() {
  const { modal } = App.useApp();
  const queryClient = useQueryClient();
  const [query, setQuery] = useState<TermQuery>({ page: 1, page_size: 20 });
  const [selectedIds, setSelectedIds] = useState<Key[]>([]);
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<SemanticTerm | null>(null);

  const listQuery = useQuery({
    queryKey: ['semantic-terms', query],
    queryFn: () => listSemanticTerms(query),
  });

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['semantic-terms'] });

  const deleteMutation = useMutation({
    mutationFn: (termId: string) => deleteSemanticTerm(termId),
    onSuccess: () => {
      message.success('语义条目已删除');
      invalidate();
    },
    onError: notifyError,
  });

  const batchMutation = useMutation({
    mutationFn: batchSemanticTermStatus,
    onSuccess: (result) => {
      message.success(`批量更新完成，共 ${result.updated} 条`);
      setSelectedIds([]);
      invalidate();
    },
    onError: notifyError,
  });

  const handleDelete = (record: SemanticTerm) => {
    modal.confirm({
      title: '确认删除该语义条目？',
      content: `「${record.term}」删除后不可恢复`,
      okText: '删除',
      okType: 'danger',
      cancelText: '取消',
      onOk: () => deleteMutation.mutateAsync(record.term_id),
    });
  };

  const handleBatchStatus = (status: SemanticStatus) => {
    if (selectedIds.length === 0) return;
    const label = SEMANTIC_STATUS_TEXT[status];
    modal.confirm({
      title: `确认批量设为「${label}」？`,
      content: `共 ${selectedIds.length} 条；运行时链路只消费「已确认」条目`,
      okText: '确认',
      cancelText: '取消',
      onOk: () => batchMutation.mutateAsync({ ids: selectedIds.map(String), status }),
    });
  };

  const openCreate = () => {
    setEditing(null);
    setModalOpen(true);
  };

  const openEdit = (record: SemanticTerm) => {
    setEditing(record);
    setModalOpen(true);
  };

  const columns: ColumnsType<SemanticTerm> = [
    { title: '术语', dataIndex: 'term', key: 'term', width: 150, ellipsis: true },
    {
      title: '领域',
      dataIndex: 'domain',
      key: 'domain',
      width: 110,
      render: (value: string) => (
        <StatusTag value={value} textMap={SEMANTIC_DOMAIN_TEXT} colorMap={SEMANTIC_DOMAIN_COLOR} />
      ),
    },
    {
      title: '别名',
      dataIndex: 'aliases',
      key: 'aliases',
      width: 220,
      render: (value: string[] | null) => {
        const aliases = value ?? [];
        if (aliases.length === 0) return <Text type="secondary">-</Text>;
        return (
          <span>
            {aliases.map((alias) => (
              <Tag key={alias} bordered={false}>
                {alias}
              </Tag>
            ))}
          </span>
        );
      },
    },
    { title: '定义', dataIndex: 'definition', key: 'definition', ellipsis: true },
    {
      title: '用途说明',
      dataIndex: 'usage_note',
      key: 'usage_note',
      ellipsis: true,
      render: (value: string | null) => value || <Text type="secondary">-</Text>,
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 100,
      render: (value: string) => (
        <StatusTag value={value} textMap={SEMANTIC_STATUS_TEXT} colorMap={SEMANTIC_STATUS_COLOR} />
      ),
    },
    {
      title: '嵌入时间',
      dataIndex: 'embedded_at',
      key: 'embedded_at',
      width: 140,
      render: (value: string | null) =>
        value ? (
          formatDateTime(value)
        ) : (
          <Tag bordered={false} color="warning">
            待嵌入
          </Tag>
        ),
    },
    {
      title: '更新时间',
      dataIndex: 'updated_at',
      key: 'updated_at',
      width: 140,
      render: (value: string | null) => formatDateTime(value),
    },
    {
      title: '操作',
      key: 'action',
      width: 120,
      fixed: 'right',
      render: (_, record) => (
        <Space size={4}>
          <Button type="link" size="small" icon={<EditOutlined />} onClick={() => openEdit(record)}>
            编辑
          </Button>
          <Button type="link" size="small" danger icon={<DeleteOutlined />} onClick={() => handleDelete(record)} />
        </Space>
      ),
    },
  ];

  return (
    <div>
      <div className={styles.toolbar}>
        <Select
          placeholder="领域"
          allowClear
          style={{ width: 150 }}
          options={DOMAIN_OPTIONS}
          onChange={(value) => setQuery((prev) => ({ ...prev, domain: value as SemanticDomain | undefined, page: 1 }))}
        />
        <Select
          placeholder="状态"
          allowClear
          style={{ width: 130 }}
          options={STATUS_OPTIONS}
          onChange={(value) => setQuery((prev) => ({ ...prev, status: value as SemanticStatus | undefined, page: 1 }))}
        />
        <Input.Search
          placeholder="术语 / 别名 / 定义关键词"
          allowClear
          style={{ width: 240 }}
          onSearch={(value) => setQuery((prev) => ({ ...prev, keyword: value.trim() || undefined, page: 1 }))}
        />
        <Space size={4}>
          <Button
            size="small"
            disabled={selectedIds.length === 0}
            loading={batchMutation.isPending}
            onClick={() => handleBatchStatus('confirmed')}
          >
            批量确认
          </Button>
          <Button
            size="small"
            disabled={selectedIds.length === 0}
            loading={batchMutation.isPending}
            onClick={() => handleBatchStatus('disabled')}
          >
            批量停用
          </Button>
        </Space>
        <Button icon={<ReloadOutlined />} onClick={() => listQuery.refetch()} />
        <Button type="primary" icon={<PlusOutlined />} onClick={openCreate}>
          新建条目
        </Button>
      </div>

      <QueryState
        status={listQuery.status}
        error={listQuery.error}
        hasData={Boolean(listQuery.data)}
        isEmpty={(listQuery.data?.items ?? []).length === 0}
        onRetry={() => listQuery.refetch()}
        emptyText="暂无语义条目"
      >
        <Table<SemanticTerm>
          rowKey="term_id"
          columns={columns}
          dataSource={listQuery.data?.items ?? []}
          loading={listQuery.isFetching}
          size="middle"
          scroll={{ x: 'max-content' }}
          rowSelection={{
            selectedRowKeys: selectedIds,
            onChange: (keys: Key[]) => setSelectedIds(keys),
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

      <SemanticTermsModal
        open={modalOpen}
        editing={editing}
        onClose={() => {
          setModalOpen(false);
          setEditing(null);
        }}
        onSaved={() => {
          setModalOpen(false);
          setEditing(null);
          invalidate();
        }}
      />
    </div>
  );
}
