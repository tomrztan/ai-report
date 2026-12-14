/** 字段填写规则面板（SC-08~SC-13）：列表 / 新建编辑删除 / 从模板 Schema 生成草稿 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { App, Button, Select, Space, Table, Tag, Typography, message } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import {
  DeleteOutlined,
  EditOutlined,
  PlusOutlined,
  ReloadOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons';
import {
  bootstrapSemanticFieldRules,
  deleteSemanticFieldRule,
  listSemanticFieldRules,
} from '@/api/semantic';
import { notifyError } from '@/api/http';
import type { SemanticFieldRule, SemanticStatus } from '@/types/semantic';
import { SEMANTIC_STATUS_COLOR, SEMANTIC_STATUS_TEXT } from '@/utils/constants';
import QueryState from '@/components/common/QueryState';
import StatusTag from '@/components/common/StatusTag';
import SemanticFieldRuleModal from './SemanticFieldRuleModal';
import styles from '../SemanticCoordinatePage.module.css';

const { Text } = Typography;

export interface FieldRulesPanelProps {
  templateId: string;
}

interface RuleQuery {
  status?: SemanticStatus;
  page: number;
  page_size: number;
}

const STATUS_OPTIONS = Object.entries(SEMANTIC_STATUS_TEXT).map(([value, label]) => ({
  value,
  label,
}));

export default function FieldRulesPanel({ templateId }: FieldRulesPanelProps) {
  const { modal } = App.useApp();
  const queryClient = useQueryClient();
  const [query, setQuery] = useState<RuleQuery>({ page: 1, page_size: 10 });
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<SemanticFieldRule | null>(null);

  const listQuery = useQuery({
    queryKey: ['semantic-field-rules', templateId, query],
    queryFn: () => listSemanticFieldRules({ template_id: templateId, ...query }),
  });

  const invalidate = () =>
    queryClient.invalidateQueries({ queryKey: ['semantic-field-rules', templateId] });

  const deleteMutation = useMutation({
    mutationFn: (ruleId: string) => deleteSemanticFieldRule(ruleId),
    onSuccess: () => {
      message.success('字段规则已删除');
      invalidate();
    },
    onError: notifyError,
  });

  /** SC-13：按模板 Schema 全部字段一键生成草稿规则（已存在跳过） */
  const bootstrapMutation = useMutation({
    mutationFn: () => bootstrapSemanticFieldRules(templateId),
    onSuccess: (result) => {
      message.success(`草稿规则生成完成：新增 ${result.created} 条，跳过已存在 ${result.skipped} 条`);
      invalidate();
    },
    onError: notifyError,
  });

  const handleDelete = (record: SemanticFieldRule) => {
    modal.confirm({
      title: '确认删除该字段规则？',
      content: `字段「${record.field_label || record.field_key}」删除后不可恢复`,
      okText: '删除',
      okType: 'danger',
      cancelText: '取消',
      onOk: () => deleteMutation.mutateAsync(record.rule_id),
    });
  };

  const columns: ColumnsType<SemanticFieldRule> = [
    {
      title: '字段 Key',
      dataIndex: 'field_key',
      key: 'field_key',
      width: 160,
      ellipsis: true,
      render: (value: string) => <Text code>{value}</Text>,
    },
    { title: '字段名', dataIndex: 'field_label', key: 'field_label', width: 160, ellipsis: true },
    { title: '填写规则', dataIndex: 'rule_text', key: 'rule_text', ellipsis: true },
    {
      title: '示例',
      dataIndex: 'examples',
      key: 'examples',
      width: 180,
      ellipsis: true,
      render: (value: string | null) =>
        value ? <Text>{value}</Text> : <Text type="secondary">-</Text>,
    },
    {
      title: '单位',
      dataIndex: 'unit',
      key: 'unit',
      width: 90,
      render: (value: string | null) => value || <Text type="secondary">-</Text>,
    },
    {
      title: '匹配别名',
      dataIndex: 'match_terms',
      key: 'match_terms',
      width: 200,
      render: (value: string[] | null) => {
        const terms = value ?? [];
        if (terms.length === 0) return <Text type="secondary">-</Text>;
        return (
          <span>
            {terms.map((term) => (
              <Tag key={term} bordered={false}>
                {term}
              </Tag>
            ))}
          </span>
        );
      },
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
    <div>
      <div className={styles.toolbar}>
        <Select
          placeholder="状态"
          allowClear
          style={{ width: 130 }}
          options={STATUS_OPTIONS}
          onChange={(value) => setQuery((prev) => ({ ...prev, status: value as SemanticStatus | undefined, page: 1 }))}
        />
        <Button icon={<ReloadOutlined />} onClick={() => listQuery.refetch()} />
        <Button
          icon={<ThunderboltOutlined />}
          loading={bootstrapMutation.isPending}
          onClick={() => bootstrapMutation.mutate()}
        >
          从模板 Schema 生成草稿
        </Button>
        <Button
          type="primary"
          icon={<PlusOutlined />}
          onClick={() => {
            setEditing(null);
            setModalOpen(true);
          }}
        >
          新建规则
        </Button>
      </div>

      <QueryState
        status={listQuery.status}
        error={listQuery.error}
        hasData={Boolean(listQuery.data)}
        isEmpty={(listQuery.data?.items ?? []).length === 0}
        onRetry={() => listQuery.refetch()}
        emptyText="暂无字段规则，可从模板 Schema 一键生成草稿"
      >
        <Table<SemanticFieldRule>
          rowKey="rule_id"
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

      <SemanticFieldRuleModal
        open={modalOpen}
        templateId={templateId}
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
