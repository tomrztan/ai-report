/** 表单关联关系页签（SC-14~SC-19）：关系列表 / 新建编辑删除 / 同步 Neo4j / 按表单号查询 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { App, Button, Card, Descriptions, Input, Select, Space, Table, Typography, message } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import {
  ApartmentOutlined,
  DeleteOutlined,
  EditOutlined,
  PlusOutlined,
  ReloadOutlined,
} from '@ant-design/icons';
import {
  deleteSemanticRelation,
  listSemanticRelations,
  syncSemanticRelations,
} from '@/api/semantic';
import { notifyError } from '@/api/http';
import type {
  SemanticRelation,
  SemanticRelationSyncResult,
  SemanticStatus,
} from '@/types/semantic';
import {
  SEMANTIC_BACKEND_TEXT,
  SEMANTIC_RELATION_TYPE_TEXT,
  SEMANTIC_STATUS_COLOR,
  SEMANTIC_STATUS_TEXT,
} from '@/utils/constants';
import { formatDateTime } from '@/utils/format';
import QueryState from '@/components/common/QueryState';
import StatusTag from '@/components/common/StatusTag';
import SemanticRelationModal from './SemanticRelationModal';
import RelatedFormsPanel from './RelatedFormsPanel';
import styles from '../SemanticCoordinatePage.module.css';

const { Text } = Typography;

interface RelationQuery {
  status?: SemanticStatus;
  form_no?: string;
  page: number;
  page_size: number;
}

const STATUS_OPTIONS = Object.entries(SEMANTIC_STATUS_TEXT).map(([value, label]) => ({
  value,
  label,
}));

function relTypeText(value: string): string {
  return SEMANTIC_RELATION_TYPE_TEXT[value as keyof typeof SEMANTIC_RELATION_TYPE_TEXT] ?? value;
}

export default function SemanticRelationsTab() {
  const { modal } = App.useApp();
  const queryClient = useQueryClient();
  const [query, setQuery] = useState<RelationQuery>({ page: 1, page_size: 10 });
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<SemanticRelation | null>(null);
  const [syncResult, setSyncResult] = useState<SemanticRelationSyncResult | null>(null);

  const listQuery = useQuery({
    queryKey: ['semantic-relations', query],
    queryFn: () => listSemanticRelations(query),
  });

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['semantic-relations'] });

  const deleteMutation = useMutation({
    mutationFn: (relationId: string) => deleteSemanticRelation(relationId),
    onSuccess: () => {
      message.success('关联关系已删除');
      invalidate();
    },
    onError: notifyError,
  });

  /** SC-18：内置 GBZ 331 常量 + confirmed 自定义关系合并同步 Neo4j（MERGE 幂等；不可达降级 memory） */
  const syncMutation = useMutation({
    mutationFn: syncSemanticRelations,
    onSuccess: (result) => {
      setSyncResult(result);
      message.success(`同步完成（后端：${SEMANTIC_BACKEND_TEXT[result.backend] ?? result.backend}）`);
    },
    onError: notifyError,
  });

  const handleDelete = (record: SemanticRelation) => {
    modal.confirm({
      title: '确认删除该关联关系？',
      content: `${record.source_form_no} → ${record.target_form_no}（${relTypeText(record.rel_type)}）删除后不可恢复`,
      okText: '删除',
      okType: 'danger',
      cancelText: '取消',
      onOk: () => deleteMutation.mutateAsync(record.relation_id),
    });
  };

  const columns: ColumnsType<SemanticRelation> = [
    { title: '源表单号', dataIndex: 'source_form_no', key: 'source_form_no', width: 110 },
    {
      title: '方向',
      key: 'direction',
      width: 50,
      render: () => <Text type="secondary">→</Text>,
    },
    { title: '目标表单号', dataIndex: 'target_form_no', key: 'target_form_no', width: 110 },
    {
      title: '关系类型',
      dataIndex: 'rel_type',
      key: 'rel_type',
      width: 110,
      render: (value: string) => relTypeText(value),
    },
    {
      title: '业务依据',
      dataIndex: 'rationale',
      key: 'rationale',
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
          <Button
            type="link"
            size="small"
            icon={<EditOutlined />}
            onClick={() => {
              setEditing(record);
              setModalOpen(true);
            }}
          >
            编辑
          </Button>
          <Button type="link" size="small" danger icon={<DeleteOutlined />} onClick={() => handleDelete(record)} />
        </Space>
      ),
    },
  ];

  return (
    <div className={styles.section}>
      <div className={styles.toolbar}>
        <Select
          placeholder="状态"
          allowClear
          style={{ width: 130 }}
          options={STATUS_OPTIONS}
          onChange={(value) => setQuery((prev) => ({ ...prev, status: value as SemanticStatus | undefined, page: 1 }))}
        />
        <Input.Search
          placeholder="按表单号过滤（源 / 目标）"
          allowClear
          style={{ width: 220 }}
          onSearch={(value) => setQuery((prev) => ({ ...prev, form_no: value.trim() || undefined, page: 1 }))}
        />
        <Button icon={<ReloadOutlined />} onClick={() => listQuery.refetch()} />
        <Button
          icon={<ApartmentOutlined />}
          loading={syncMutation.isPending}
          onClick={() => syncMutation.mutate()}
        >
          同步到 Neo4j
        </Button>
        <Button
          type="primary"
          icon={<PlusOutlined />}
          onClick={() => {
            setEditing(null);
            setModalOpen(true);
          }}
        >
          新建关系
        </Button>
      </div>

      {syncResult ? (
        <Card size="small" title="同步结果（SC-18）">
          <Descriptions
            size="small"
            column={4}
            items={[
              {
                key: 'backend',
                label: '图谱后端',
                children: SEMANTIC_BACKEND_TEXT[syncResult.backend] ?? syncResult.backend,
              },
              { key: 'nodes', label: '节点数', children: syncResult.nodes },
              { key: 'edges', label: '关系边数', children: syncResult.edges },
              { key: 'custom', label: '自定义边数', children: syncResult.custom_edges },
            ]}
          />
        </Card>
      ) : null}

      <QueryState
        status={listQuery.status}
        error={listQuery.error}
        hasData={Boolean(listQuery.data)}
        isEmpty={(listQuery.data?.items ?? []).length === 0}
        onRetry={() => listQuery.refetch()}
        emptyText="暂无自定义关联关系（GBZ 331 内置关系可经「按表单号查询」查看）"
      >
        <Table<SemanticRelation>
          rowKey="relation_id"
          columns={columns}
          dataSource={listQuery.data?.items ?? []}
          loading={listQuery.isFetching}
          size="middle"
          scroll={{ x: 'max-content' }}
          pagination={{
            current: listQuery.data?.page ?? 1,
            pageSize: listQuery.data?.page_size ?? 10,
            total: listQuery.data?.total ?? 0,
            showSizeChanger: true,
            showTotal: (total) => <Text type="secondary">共 {total} 条</Text>,
            onChange: (page, pageSize) => setQuery((prev) => ({ ...prev, page, page_size: pageSize })),
          }}
        />
      </QueryState>

      <RelatedFormsPanel />

      <SemanticRelationModal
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
