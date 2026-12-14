/** 限值参考数据面板（DR-05 N2~N4）：分页查询 / 批量导入（upsert）/ 软删 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Alert,
  Button,
  Form,
  Input,
  Modal,
  Popconfirm,
  Select,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from 'antd';
import { DeleteOutlined, ImportOutlined, ReloadOutlined } from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import {
  deleteStandardLimit,
  importStandardLimits,
  listStandardLimits,
} from '@/api/standard';
import { notifyError } from '@/api/http';
import type {
  StandardLimitImportItem,
  StandardLimitItem,
} from '@/types/standard';
import type {
  HazardCategory,
  LimitType,
  StandardSystem,
} from '@/types/common';
import {
  HAZARD_CATEGORY_COLOR,
  HAZARD_CATEGORY_TEXT,
  LIMIT_TYPE_TEXT,
  STANDARD_SYSTEM_TEXT,
} from '@/utils/constants';
import { formatDateTime } from '@/utils/format';
import QueryState from '@/components/common/QueryState';
import StatusTag from '@/components/common/StatusTag';

const { Text, Paragraph } = Typography;

interface LimitQuery {
  substance?: string;
  cas_no?: string;
  standard_system?: StandardSystem;
  hazard_category?: HazardCategory;
  limit_type?: LimitType;
  page: number;
  page_size: number;
}

export default function StandardLimitsPanel() {
  const queryClient = useQueryClient();
  const [query, setQuery] = useState<LimitQuery>({ page: 1, page_size: 20 });
  const [importOpen, setImportOpen] = useState(false);
  const [form] = Form.useForm<{ items: string }>();

  const listQuery = useQuery({
    queryKey: ['standard-limits', query],
    queryFn: () => listStandardLimits(query),
  });

  const importMutation = useMutation({
    mutationFn: (items: StandardLimitImportItem[]) => importStandardLimits(items),
    onSuccess: (result) => {
      message.success(
        `导入完成：新增 ${result.created}，更新 ${result.updated}，跳过 ${result.skipped}，失败 ${result.errors.length}`,
      );
      setImportOpen(false);
      form.resetFields();
      queryClient.invalidateQueries({ queryKey: ['standard-limits'] });
    },
    onError: notifyError,
  });

  const deleteMutation = useMutation({
    mutationFn: (limitId: string) => deleteStandardLimit(limitId),
    onSuccess: () => {
      message.success('限值记录已停用（保留追溯）');
      queryClient.invalidateQueries({ queryKey: ['standard-limits'] });
    },
    onError: notifyError,
  });

  const handleSubmit = (values: { items: string }) => {
    let parsed: unknown;
    try {
      parsed = JSON.parse(values.items);
    } catch {
      message.error('JSON 格式不合法');
      return;
    }
    if (!Array.isArray(parsed)) {
      message.error('请输入对象数组（items ≤100）');
      return;
    }
    if (parsed.length > 100) {
      message.error('单次最多导入 100 条限值记录');
      return;
    }
    importMutation.mutate(parsed as StandardLimitImportItem[]);
  };

  const columns: ColumnsType<StandardLimitItem> = [
    { title: '物质', dataIndex: 'substance_name', key: 'substance_name', width: 150, ellipsis: true },
    {
      title: '类别',
      dataIndex: 'hazard_category',
      key: 'hazard_category',
      width: 110,
      render: (value: HazardCategory) => (
        <StatusTag value={value} textMap={HAZARD_CATEGORY_TEXT} colorMap={HAZARD_CATEGORY_COLOR} />
      ),
    },
    { title: 'CAS 号', dataIndex: 'cas_no', key: 'cas_no', width: 130, render: (v: string | null) => v || '-' },
    {
      title: '体系',
      dataIndex: 'standard_system',
      key: 'standard_system',
      width: 110,
      render: (value: StandardSystem) => (
        <Tag bordered={false} color="geekblue">{STANDARD_SYSTEM_TEXT[value] ?? value}</Tag>
      ),
    },
    { title: '标准编号', dataIndex: 'standard_no', key: 'standard_no', width: 180, ellipsis: true },
    { title: '类型', dataIndex: 'limit_type', key: 'limit_type', width: 90 },
    {
      title: '限值',
      dataIndex: 'limit_value',
      key: 'limit_value',
      width: 140,
      render: (value: number | null, record) => (
        <span>
          {value === null || value === undefined ? record.limit_text ?? '-' : `${value} ${record.limit_unit ?? ''}`}
        </span>
      ),
    },
    { title: '版本', dataIndex: 'version', key: 'version', width: 90 },
    { title: '录入时间', dataIndex: 'created_at', key: 'created_at', width: 150, render: (value) => formatDateTime(value) },
    {
      title: '操作',
      key: 'action',
      width: 90,
      render: (_, record) => (
        <Popconfirm
          title="确认停用该限值记录？"
          description="软删 is_active=false，保留追溯记录"
          onConfirm={() => deleteMutation.mutate(record.limit_id)}
        >
          <Button type="link" size="small" danger icon={<DeleteOutlined />} />
        </Popconfirm>
      ),
    },
  ];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <Space size={8} wrap>
        <Input.Search
          placeholder="物质名称（模糊）"
          allowClear
          style={{ width: 200 }}
          onSearch={(value) => setQuery((prev) => ({ ...prev, substance: value.trim() || undefined, page: 1 }))}
        />
        <Input.Search
          placeholder="CAS 号"
          allowClear
          style={{ width: 150 }}
          onSearch={(value) => setQuery((prev) => ({ ...prev, cas_no: value.trim() || undefined, page: 1 }))}
        />
        <Select
          placeholder="标准体系"
          allowClear
          style={{ width: 170 }}
          options={Object.entries(STANDARD_SYSTEM_TEXT).map(([value, label]) => ({ value, label }))}
          onChange={(value) => setQuery((prev) => ({ ...prev, standard_system: value, page: 1 }))}
        />
        <Select
          placeholder="危害因素类别"
          allowClear
          style={{ width: 150 }}
          options={Object.entries(HAZARD_CATEGORY_TEXT).map(([value, label]) => ({ value, label }))}
          onChange={(value) => setQuery((prev) => ({ ...prev, hazard_category: value, page: 1 }))}
        />
        <Select
          placeholder="限值类型"
          allowClear
          style={{ width: 130 }}
          options={Object.entries(LIMIT_TYPE_TEXT).map(([value, label]) => ({ value, label }))}
          onChange={(value) => setQuery((prev) => ({ ...prev, limit_type: value, page: 1 }))}
        />
        <Button icon={<ReloadOutlined />} onClick={() => listQuery.refetch()} />
        <Button type="primary" icon={<ImportOutlined />} onClick={() => setImportOpen(true)}>
          批量导入（≤100）
        </Button>
      </Space>

      <QueryState
        status={listQuery.status}
        error={listQuery.error}
        hasData={Boolean(listQuery.data)}
        isEmpty={(listQuery.data?.items ?? []).length === 0}
        onRetry={() => listQuery.refetch()}
        emptyText="暂无限值参考数据（可执行 seeds 初始化或批量导入）"
      >
        <Table<StandardLimitItem>
          rowKey="limit_id"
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

      <Modal
        title="批量导入限值数据（N3，幂等 upsert）"
        open={importOpen}
        onCancel={() => setImportOpen(false)}
        onOk={() => form.submit()}
        confirmLoading={importMutation.isPending}
        okText="导入"
        cancelText="取消"
        width={720}
        destroyOnClose
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="去重键 UNIQUE(standard_system, standard_no, substance_name, limit_type, version)，命中即更新"
        />
        <Form form={form} layout="vertical" onFinish={handleSubmit}>
          <Form.Item
            name="items"
            label="items JSON 数组"
            rules={[{ required: true, message: '请输入限值数据 JSON' }]}
            extra="limit_value 与 limit_text 至少其一必填；limit_value 数值统一为换算后 mg/m3"
          >
            <Input.TextArea
              rows={12}
              className="oh-markdown"
              placeholder='[{"standard_system":"GBZ","standard_no":"GBZ 2.1—2019","substance":"苯","limit_type":"TWA","limit_value":6,"limit_unit":"mg/m3","limit_note":"皮"}]'
            />
          </Form.Item>
        </Form>
        <Paragraph type="secondary" style={{ fontSize: 12, marginBottom: 0 }}>
          内置首批约 60 种常见危害因素限值已由 `python -m seeds.runner` 写入（source_type=builtin）。
        </Paragraph>
      </Modal>
    </div>
  );
}
