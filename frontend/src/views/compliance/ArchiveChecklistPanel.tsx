/** 归档清单核对面板（GC-03 Q4~Q7）：清单项配置与逐项 auto / manual 判定方式 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Button,
  Card,
  Form,
  Input,
  Modal,
  Popconfirm,
  Select,
  Space,
  Switch,
  Table,
  Tag,
  Typography,
  message,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { DeleteOutlined, EditOutlined, PlusOutlined } from '@ant-design/icons';
import {
  createArchiveChecklistItem,
  deleteArchiveChecklistItem,
  listArchiveChecklist,
  updateArchiveChecklistItem,
} from '@/api/compliance';
import { notifyError } from '@/api/http';
import type {
  ArchiveChecklistItem,
  ArchiveChecklistItemPayload,
} from '@/types/compliance';
import type { ArchiveMatchType } from '@/types/common';
import { ARCHIVE_MATCH_TYPE_TEXT } from '@/utils/constants';
import QueryState from '@/components/common/QueryState';

const { Text } = Typography;

export default function ArchiveChecklistPanel() {
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState<ArchiveChecklistItem | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [form] = Form.useForm<ArchiveChecklistItemPayload & { sort_no?: number }>();

  const listQuery = useQuery({
    queryKey: ['archive-checklist'],
    queryFn: () => listArchiveChecklist(),
  });

  const saveMutation = useMutation({
    mutationFn: (values: { itemId?: string; body: ArchiveChecklistItemPayload }) =>
      values.itemId
        ? updateArchiveChecklistItem(values.itemId, values.body)
        : createArchiveChecklistItem(values.body),
    onSuccess: () => {
      message.success('归档清单已保存');
      setEditing(null);
      setCreateOpen(false);
      form.resetFields();
      queryClient.invalidateQueries({ queryKey: ['archive-checklist'] });
    },
    onError: notifyError,
  });

  const deleteMutation = useMutation({
    mutationFn: (itemId: string) => deleteArchiveChecklistItem(itemId),
    onSuccess: () => {
      message.success('清单项已删除');
      queryClient.invalidateQueries({ queryKey: ['archive-checklist'] });
    },
    onError: notifyError,
  });

  const openEdit = (item: ArchiveChecklistItem) => {
    setEditing(item);
    form.setFieldsValue({
      item_name: item.item_name,
      clause_no: item.clause_no ?? '',
      is_required: item.is_required,
      sort_no: item.sort_no,
      match_type: item.match_type,
      match_rule: item.match_rule ?? '',
      is_active: item.is_active,
    });
  };

  const columns: ColumnsType<ArchiveChecklistItem> = [
    { title: '编号', dataIndex: 'item_code', key: 'item_code', width: 100 },
    { title: '归档资料名称', dataIndex: 'item_name', key: 'item_name', ellipsis: true },
    { title: '条款', dataIndex: 'clause_no', key: 'clause_no', width: 110, render: (v: string | null) => v || '-' },
    {
      title: '必备',
      dataIndex: 'is_required',
      key: 'is_required',
      width: 80,
      render: (value: boolean) =>
        value ? <Tag bordered={false} color="red">必备</Tag> : <Tag bordered={false}>选配</Tag>,
    },
    { title: '排序', dataIndex: 'sort_no', key: 'sort_no', width: 70 },
    {
      title: '判定方式',
      dataIndex: 'match_type',
      key: 'match_type',
      width: 170,
      render: (value: ArchiveMatchType) => (
        <Tag bordered={false} color={value === 'manual' ? 'gold' : 'cyan'}>
          {ARCHIVE_MATCH_TYPE_TEXT[value] ?? value}
        </Tag>
      ),
    },
    { title: '判定规则', dataIndex: 'match_rule', key: 'match_rule', ellipsis: true, render: (v: string | null) => v || '-' },
    {
      title: '启用',
      dataIndex: 'is_active',
      key: 'is_active',
      width: 90,
      render: (value: boolean) =>
        value ? <Tag bordered={false} color="green">启用</Tag> : <Tag bordered={false}>停用</Tag>,
    },
    {
      title: '操作',
      key: 'action',
      width: 130,
      render: (_, record) => (
        <Space size={4}>
          <Button type="link" size="small" icon={<EditOutlined />} onClick={() => openEdit(record)}>
            编辑
          </Button>
          <Popconfirm title="确认删除该清单项？" onConfirm={() => deleteMutation.mutate(record.item_id)}>
            <Button type="link" size="small" danger icon={<DeleteOutlined />} />
          </Popconfirm>
        </Space>
      ),
    },
  ];

  return (
    <Card
      size="small"
      title="归档资料清单核对（GBZ 331—2024 5.2.10）"
      extra={
        <Button
          size="small"
          type="primary"
          icon={<PlusOutlined />}
          onClick={() => {
            setEditing(null);
            form.resetFields();
            setCreateOpen(true);
          }}
        >
          新增清单项
        </Button>
      }
    >
      <QueryState
        status={listQuery.status}
        error={listQuery.error}
        hasData={Boolean(listQuery.data)}
        isEmpty={(listQuery.data?.items ?? []).length === 0}
        onRetry={() => listQuery.refetch()}
        emptyText="清单为空：执行 GC-03 将返回 42203（归档检查清单未配置）"
      >
        <Table<ArchiveChecklistItem>
          rowKey="item_id"
          size="small"
          columns={columns}
          dataSource={listQuery.data?.items ?? []}
          loading={listQuery.isFetching}
          pagination={false}
          scroll={{ x: 'max-content' }}
        />
      </QueryState>

      <Modal
        title={editing ? `编辑清单项 · ${editing.item_code}` : '新增归档清单项'}
        open={createOpen || Boolean(editing)}
        onCancel={() => {
          setCreateOpen(false);
          setEditing(null);
        }}
        onOk={() => form.submit()}
        confirmLoading={saveMutation.isPending}
        okText="保存"
        cancelText="取消"
        destroyOnClose
      >
        <Form
          form={form}
          layout="vertical"
          initialValues={{ is_required: true, match_type: 'auto_material', is_active: true }}
          onFinish={(values) =>
            saveMutation.mutate({
              itemId: editing?.item_id,
              body: {
                item_name: values.item_name,
                clause_no: values.clause_no || undefined,
                is_required: values.is_required,
                sort_no:
                  values.sort_no === undefined || values.sort_no === null ? undefined : Number(values.sort_no),
                match_type: values.match_type,
                match_rule: values.match_rule || undefined,
                is_active: values.is_active,
              },
            })
          }
        >
          <Form.Item name="item_name" label="资料名称" rules={[{ required: true, message: '请输入资料名称' }]}>
            <Input maxLength={128} placeholder="如：实验室原始记录" />
          </Form.Item>
          <Space size={12} wrap>
            <Form.Item name="clause_no" label="条款号">
              <Input style={{ width: 140 }} placeholder="如 5.2.10.3" />
            </Form.Item>
            <Form.Item name="sort_no" label="排序号">
              <Input type="number" style={{ width: 120 }} />
            </Form.Item>
            <Form.Item name="is_required" label="是否必备" valuePropName="checked">
              <Switch />
            </Form.Item>
            <Form.Item name="is_active" label="是否启用" valuePropName="checked">
              <Switch />
            </Form.Item>
          </Space>
          <Form.Item name="match_type" label="自动判定方式">
            <Select options={Object.entries(ARCHIVE_MATCH_TYPE_TEXT).map(([value, label]) => ({ value, label }))} />
          </Form.Item>
          <Form.Item name="match_rule" label="判定规则（match_rule）">
            <Input.TextArea rows={2} placeholder="如 category=lab_record 或关键字：原始记录" />
          </Form.Item>
        </Form>
        <Text type="secondary" style={{ fontSize: 12 }}>
          match_type=manual 的项目在检查结果中为「待人工确认」，需线下核对后在检查明细中闭环。
        </Text>
      </Modal>
    </Card>
  );
}
