/** 模型优化任务面板（CF-05）：任务列表 / 创建 / 详情 / 取消（版本登记与数据集导出为独立子组件） */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Alert,
  Button,
  Card,
  Col,
  DatePicker,
  Descriptions,
  Drawer,
  Form,
  Input,
  Modal,
  Popconfirm,
  Row,
  Select,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import type { Dayjs } from 'dayjs';
import { CloudDownloadOutlined, PlusOutlined, ReloadOutlined, StopOutlined } from '@ant-design/icons';
import { cancelOptimization, createOptimization, getOptimization, listOptimizations } from '@/api/optimization';
import { listPrompts } from '@/api/prompt';
import { notifyError } from '@/api/http';
import IdSelect from '@/components/common/IdSelect';
import type { OptimizationListQuery, OptimizationTask } from '@/types/optimization';
import type { OptimizationType } from '@/types/common';
import { OPTIMIZATION_TYPE_TEXT } from '@/utils/constants';
import { formatDateTime, formatFileSize } from '@/utils/format';
import QueryState from '@/components/common/QueryState';
import StatusTag from '@/components/common/StatusTag';
import ModelVersionsPanel, { ModelVersionTable } from './ModelVersionsPanel';
import DatasetExportModal from './DatasetExportModal';

const { Text, Paragraph } = Typography;

/** 优化任务状态文案与颜色 */
const TASK_STATUS_TEXT: Record<OptimizationTask['status'], string> = {
  pending: '排队中',
  running: '执行中',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
};

const TASK_STATUS_COLOR: Record<OptimizationTask['status'], string> = {
  pending: 'default',
  running: 'processing',
  completed: 'success',
  failed: 'error',
  cancelled: 'default',
};

export interface OptimizationTaskPanelProps {
  /** 反馈统计中的优化建议（一键带参创建） */
  suggestionText?: string;
}

export default function OptimizationTaskPanel({ suggestionText = '' }: OptimizationTaskPanelProps) {
  const queryClient = useQueryClient();
  const [query, setQuery] = useState<OptimizationListQuery>({ page: 1, page_size: 20 });
  const [createOpen, setCreateOpen] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const [detailId, setDetailId] = useState<string | null>(null);
  const [createForm] = Form.useForm<{
    title: string;
    optimization_type: OptimizationType;
    range: [Dayjs, Dayjs];
    prompt_id?: string;
    notes?: string;
  }>();

  const listQuery = useQuery({
    queryKey: ['model-optimizations', query],
    queryFn: () => listOptimizations(query),
  });

  const detailQuery = useQuery({
    queryKey: ['model-optimization', detailId],
    queryFn: () => getOptimization(detailId as string),
    enabled: Boolean(detailId),
  });

  const createMutation = useMutation({
    mutationFn: createOptimization,
    onSuccess: (result) => {
      message.success(`优化任务已创建（${result.optimization_id}），状态 ${result.status}`);
      setCreateOpen(false);
      createForm.resetFields();
      queryClient.invalidateQueries({ queryKey: ['model-optimizations'] });
    },
    onError: notifyError,
  });

  const cancelMutation = useMutation({
    mutationFn: (optimizationId: string) => cancelOptimization(optimizationId),
    onSuccess: () => {
      message.success('任务已取消');
      queryClient.invalidateQueries({ queryKey: ['model-optimizations'] });
      if (detailId) queryClient.invalidateQueries({ queryKey: ['model-optimization', detailId] });
    },
    onError: notifyError,
  });

  const columns: ColumnsType<OptimizationTask> = [
    { title: '任务标题', dataIndex: 'title', key: 'title', ellipsis: true },
    {
      title: '类型',
      dataIndex: 'optimization_type',
      key: 'optimization_type',
      width: 140,
      render: (value: OptimizationType) => (
        <Tag bordered={false} color="geekblue">{OPTIMIZATION_TYPE_TEXT[value] ?? value}</Tag>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 100,
      render: (value: OptimizationTask['status']) => (
        <StatusTag value={value} textMap={TASK_STATUS_TEXT} colorMap={TASK_STATUS_COLOR} />
      ),
    },
    { title: '反馈量', dataIndex: 'feedback_count', key: 'feedback_count', width: 90 },
    { title: '触发方式', dataIndex: 'trigger_type', key: 'trigger_type', width: 110, render: (v: string | null) => v ?? '-' },
    { title: '创建人', dataIndex: 'created_by', key: 'created_by', width: 120, render: (v: string | null) => v ?? '-' },
    { title: '创建时间', dataIndex: 'created_at', key: 'created_at', width: 150, render: (value) => formatDateTime(value) },
    {
      title: '操作',
      key: 'action',
      width: 140,
      render: (_, record) => (
        <Space size={4}>
          <Button type="link" size="small" onClick={() => setDetailId(record.optimization_id)}>
            详情
          </Button>
          {record.status === 'pending' || record.status === 'running' ? (
            <Popconfirm title="确认取消该优化任务？" onConfirm={() => cancelMutation.mutate(record.optimization_id)}>
              <Button type="link" size="small" danger icon={<StopOutlined />}>
                取消
              </Button>
            </Popconfirm>
          ) : null}
        </Space>
      ),
    },
  ];

  const detail = detailQuery.data;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <Card size="small" title="优化任务（CF-05）">
        <Space size={8} wrap style={{ marginBottom: 12 }}>
          <Select
            placeholder="优化类型"
            allowClear
            style={{ width: 180 }}
            options={Object.entries(OPTIMIZATION_TYPE_TEXT).map(([value, label]) => ({ value, label }))}
            onChange={(value) => setQuery((prev) => ({ ...prev, optimization_type: value, page: 1 }))}
          />
          <Select
            placeholder="状态"
            allowClear
            style={{ width: 140 }}
            options={Object.entries(TASK_STATUS_TEXT).map(([value, label]) => ({ value, label }))}
            onChange={(value) => setQuery((prev) => ({ ...prev, status: value, page: 1 }))}
          />
          <Button icon={<ReloadOutlined />} onClick={() => listQuery.refetch()} />
          <Button
            type="primary"
            icon={<PlusOutlined />}
            onClick={() => {
              createForm.setFieldsValue({ title: suggestionText });
              setCreateOpen(true);
            }}
          >
            创建优化任务
          </Button>
          <Button icon={<CloudDownloadOutlined />} onClick={() => setExportOpen(true)}>
            导出训练数据集
          </Button>
        </Space>

        <QueryState
          status={listQuery.status}
          error={listQuery.error}
          hasData={Boolean(listQuery.data)}
          isEmpty={(listQuery.data?.items ?? []).length === 0}
          onRetry={() => listQuery.refetch()}
          emptyText="暂无优化任务"
        >
          <Table<OptimizationTask>
            rowKey="optimization_id"
            size="small"
            columns={columns}
            dataSource={listQuery.data?.items ?? []}
            loading={listQuery.isFetching}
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
      </Card>

      <ModelVersionsPanel />

      <Modal
        title="创建模型优化任务"
        open={createOpen}
        onCancel={() => setCreateOpen(false)}
        onOk={() => createForm.submit()}
        confirmLoading={createMutation.isPending}
        okText="创建"
        cancelText="取消"
        destroyOnClose
      >
        <Form
          form={createForm}
          layout="vertical"
          onFinish={(values) =>
            createMutation.mutate({
              title: values.title,
              optimization_type: values.optimization_type,
              feedback_from: values.range?.[0]?.format('YYYY-MM-DD'),
              feedback_to: values.range?.[1]?.format('YYYY-MM-DD'),
              prompt_id: values.prompt_id || undefined,
              notes: values.notes || undefined,
            })
          }
        >
          <Form.Item name="title" label="任务标题" rules={[{ required: true, message: '请输入任务标题' }]}>
            <Input maxLength={128} />
          </Form.Item>
          <Form.Item
            name="optimization_type"
            label="优化类型"
            rules={[{ required: true, message: '请选择类型' }]}
            initialValue="feedback_analysis"
          >
            <Select options={Object.entries(OPTIMIZATION_TYPE_TEXT).map(([value, label]) => ({ value, label }))} />
          </Form.Item>
          <Form.Item name="range" label="反馈统计区间">
            <DatePicker.RangePicker style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item name="prompt_id" label="目标提示词（prompt_tuning 时选择）">
            <IdSelect
              width="100%"
              placeholder="选择提示词（可输入名称模糊匹配）"
              loadOptions={async (keyword) => {
                const page = await listPrompts({ keyword: keyword || undefined, page: 1, page_size: 50 });
                return (page.items ?? []).map((prompt) => ({
                  value: prompt.prompt_id,
                  label: `${prompt.name}（${prompt.category}｜v${prompt.current_version}）`,
                }));
              }}
            />
          </Form.Item>
          <Form.Item name="notes" label="备注">
            <Input.TextArea rows={3} />
          </Form.Item>
        </Form>
      </Modal>

      <DatasetExportModal open={exportOpen} onClose={() => setExportOpen(false)} />

      <Drawer
        title={detail ? `优化任务 · ${detail.title ?? detail.optimization_id}` : '优化任务详情'}
        placement="right"
        width={720}
        open={Boolean(detailId)}
        onClose={() => setDetailId(null)}
        styles={{ body: { padding: 16 } }}
        destroyOnClose
      >
        {detail ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <Descriptions
              size="small"
              bordered
              column={2}
              items={[
                { key: 'id', label: 'optimization_id', children: detail.optimization_id },
                { key: 'type', label: '类型', children: OPTIMIZATION_TYPE_TEXT[detail.optimization_type] },
                { key: 'status', label: '状态', children: TASK_STATUS_TEXT[detail.status] },
                { key: 'count', label: '反馈量', children: detail.feedback_count },
                { key: 'from', label: '统计起点', children: detail.feedback_from ?? '-' },
                { key: 'to', label: '统计终点', children: detail.feedback_to ?? '-' },
                { key: 'dataset', label: '数据集路径', children: detail.dataset_path ?? '-' },
                { key: 'size', label: '数据集大小', children: formatFileSize(detail.dataset_size) },
                { key: 'start', label: '开始时间', children: formatDateTime(detail.started_at) },
                { key: 'end', label: '完成时间', children: formatDateTime(detail.completed_at) },
              ]}
            />

            {detail.conclusion ? <Alert type="info" showIcon message="分析结论" description={detail.conclusion} /> : null}

            <Row gutter={[12, 12]}>
              <Col xs={24} md={12}>
                <Card size="small" title="基线指标">
                  <pre style={{ fontSize: 12, margin: 0, whiteSpace: 'pre-wrap' }}>
                    {detail.baseline_metrics ? JSON.stringify(detail.baseline_metrics, null, 2) : '-'}
                  </pre>
                </Card>
              </Col>
              <Col xs={24} md={12}>
                <Card size="small" title="结果指标">
                  <pre style={{ fontSize: 12, margin: 0, whiteSpace: 'pre-wrap' }}>
                    {detail.result_metrics ? JSON.stringify(detail.result_metrics, null, 2) : '-'}
                  </pre>
                </Card>
              </Col>
            </Row>

            {detail.model_versions.length > 0 ? (
              <Card size="small" title="关联版本">
                <ModelVersionTable versions={detail.model_versions} />
              </Card>
            ) : null}

            <Space>
              {detail.status === 'pending' || detail.status === 'running' ? (
                <Button danger icon={<StopOutlined />} onClick={() => cancelMutation.mutate(detail.optimization_id)}>
                  取消任务
                </Button>
              ) : null}
              <Paragraph type="secondary" style={{ marginBottom: 0, fontSize: 12 }}>
                CF-05 不做在线训练：仅登记离线训练任务与产物路径。
              </Paragraph>
            </Space>
          </div>
        ) : null}
      </Drawer>
    </div>
  );
}
