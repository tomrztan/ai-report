/** 标注管理（AN-01~05）：任务创建 / 列表 / 详情 / 提交 / 同步 / 导出 / 质量控制（AN-04） */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Button,
  Col,
  DatePicker,
  Descriptions,
  Drawer,
  Form,
  Input,
  Modal,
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
import {
  ExperimentOutlined,
  PlusOutlined,
  ReloadOutlined,
  SafetyOutlined,
  SyncOutlined,
} from '@ant-design/icons';
import {
  createAnnotationTask,
  exportAnnotationData,
  getAnnotationTask,
  listAnnotationTasks,
  submitAnnotation,
  syncAnnotationTask,
} from '@/api/annotation';
import { listMaterials } from '@/api/material';
import { notifyError } from '@/api/http';
import type { AnnotationRecord, AnnotationTask } from '@/types/annotation';
import type { AnnotationExportFormat, AnnotationTaskStatus, AnnotationType } from '@/types/common';
import { ANNOTATION_STATUS_TEXT, ANNOTATION_TYPE_TEXT } from '@/utils/constants';
import TaskIdSelect from '@/components/common/TaskIdSelect';
import { formatConfidence, formatDateTime } from '@/utils/format';
import { saveBlob } from '@/utils/download';
import PageContainer from '@/components/common/PageContainer';
import StatusTag from '@/components/common/StatusTag';
import QueryState from '@/components/common/QueryState';
import { useIsMobile } from '@/hooks/useIsMobile';
import AnnotationQualityPanel from '@/components/AnnotationQuality/AnnotationQualityPanel';

const { Text, Paragraph } = Typography;

interface AnnotationQuery {
  status?: AnnotationTaskStatus;
  task_type?: AnnotationType;
  task_id?: string;
  page: number;
  page_size: number;
}

export default function AnnotationsPage() {
  const isMobile = useIsMobile();
  const queryClient = useQueryClient();
  const [query, setQuery] = useState<AnnotationQuery>({ page: 1, page_size: 20 });
  const [detailId, setDetailId] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [submitId, setSubmitId] = useState<string | null>(null);
  /** AN-04 质量控制面板目标标注任务 */
  const [qualityId, setQualityId] = useState<string | null>(null);
  const [createForm] = Form.useForm<{
    task_id?: string;
    annotation_type: AnnotationType;
    material_ids: string[];
    assigned_to?: string;
    due_date?: Dayjs;
  }>();
  // 资料候选：一次取 50 条（label=文件名），选择时本地按文件名模糊过滤
  const materialOptionsQuery = useQuery({
    queryKey: ['annotation-material-options'],
    queryFn: () => listMaterials({ page: 1, page_size: 50 }),
    staleTime: 30_000,
  });
  const [submitForm] = Form.useForm<{ annotation_data: string; confidence?: number }>();

  const listQuery = useQuery({
    queryKey: ['annotations', query],
    queryFn: () => listAnnotationTasks(query),
  });

  const detailQuery = useQuery({
    queryKey: ['annotation', detailId],
    queryFn: () => getAnnotationTask(detailId as string),
    enabled: Boolean(detailId),
  });

  const createMutation = useMutation({
    mutationFn: createAnnotationTask,
    onSuccess: (result) => {
      message.success(`已创建 ${result.items.length} 个标注任务并同步 Label Studio 项目/任务`);
      setCreateOpen(false);
      createForm.resetFields();
      queryClient.invalidateQueries({ queryKey: ['annotations'] });
    },
    onError: notifyError,
  });

  const submitMutation = useMutation({
    mutationFn: (values: { annotationId: string; body: { annotation_data: Record<string, unknown>; confidence?: number } }) =>
      submitAnnotation(values.annotationId, values.body),
    onSuccess: () => {
      message.success('标注结果已提交');
      setSubmitId(null);
      submitForm.resetFields();
      queryClient.invalidateQueries({ queryKey: ['annotations'] });
      if (detailId) queryClient.invalidateQueries({ queryKey: ['annotation', detailId] });
    },
    onError: notifyError,
  });

  const syncMutation = useMutation({
    mutationFn: (annotationId: string) => syncAnnotationTask(annotationId),
    onSuccess: (result) => {
      message.success(`同步完成：拉取 ${result.synced_annotations} 条标注，状态 ${result.status}`);
      queryClient.invalidateQueries({ queryKey: ['annotations'] });
      if (detailId) queryClient.invalidateQueries({ queryKey: ['annotation', detailId] });
    },
    onError: notifyError,
  });

  const exportMutation = useMutation({
    mutationFn: (values: { annotationId: string; format: AnnotationExportFormat }) =>
      exportAnnotationData(values.annotationId, values.format),
    onSuccess: (file) => {
      saveBlob(file);
      message.success('标注数据导出成功');
    },
    onError: notifyError,
  });

  const columns: ColumnsType<AnnotationTask> = [
    { title: '标注任务 ID', dataIndex: 'annotation_task_id', key: 'annotation_task_id', width: 280, ellipsis: true },
    { title: 'material_id', dataIndex: 'material_id', key: 'material_id', width: 220, ellipsis: true },
    {
      title: '标注类型',
      dataIndex: 'task_type',
      key: 'task_type',
      width: 120,
      render: (value: AnnotationType) => (
        <Tag bordered={false} color="purple">{ANNOTATION_TYPE_TEXT[value] ?? value}</Tag>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 100,
      render: (value: string) => <StatusTag value={value} textMap={ANNOTATION_STATUS_TEXT} />,
    },
    { title: '负责人', dataIndex: 'assigned_to', key: 'assigned_to', width: 110, render: (v: string | null) => v || '-' },
    { title: '截止日期', dataIndex: 'due_date', key: 'due_date', width: 120, render: (v: string | null) => v || '-' },
    {
      title: '操作',
      key: 'action',
      width: 330,
      render: (_, record) => (
        <Space size={2} wrap>
          <Button type="link" size="small" onClick={() => setDetailId(record.annotation_task_id)}>
            详情
          </Button>
          <Button type="link" size="small" onClick={() => setSubmitId(record.annotation_task_id)}>
            提交标注
          </Button>
          <Button
            type="link"
            size="small"
            icon={<SafetyOutlined />}
            onClick={() => setQualityId(record.annotation_task_id)}
          >
            质量
          </Button>
          <Button
            type="link"
            size="small"
            icon={<SyncOutlined />}
            onClick={() => syncMutation.mutate(record.annotation_task_id)}
          >
            同步
          </Button>
          <Select<AnnotationExportFormat>
            size="small"
            style={{ width: 128 }}
            placeholder="导出"
            value={undefined}
            options={[
              { value: 'label_studio', label: 'Label Studio' },
              { value: 'json', label: 'JSON' },
              { value: 'csv', label: 'CSV' },
            ]}
            onChange={(value) =>
              exportMutation.mutate({
                annotationId: record.annotation_task_id,
                format: value,
              })
            }
          />
        </Space>
      ),
    },
  ];

  return (
    <PageContainer
      title="标注管理"
      description="Label Studio 集成 / 标注任务管理 / 标注执行 / 数据导出 / 质量控制（AN-01~05）"
      extra={
        <Space size={8} wrap>
          <Button icon={<ReloadOutlined />} onClick={() => listQuery.refetch()} />
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>
            创建标注任务
          </Button>
        </Space>
      }
    >
      <Space size={8} wrap>
        <Select
          placeholder="标注类型"
          allowClear
          style={{ width: 150 }}
          options={Object.entries(ANNOTATION_TYPE_TEXT).map(([value, label]) => ({ value, label }))}
          onChange={(value) => setQuery((prev) => ({ ...prev, task_type: value, page: 1 }))}
        />
        <Select
          placeholder="状态"
          allowClear
          style={{ width: 130 }}
          options={Object.entries(ANNOTATION_STATUS_TEXT).map(([value, label]) => ({ value, label }))}
          onChange={(value) => setQuery((prev) => ({ ...prev, status: value, page: 1 }))}
        />
        <TaskIdSelect
          value={query.task_id}
          onChange={(value) => setQuery((prev) => ({ ...prev, task_id: value, page: 1 }))}
          placeholder="按检测任务 task_id（可输入模糊匹配）"
          width={280}
        />
      </Space>

      <QueryState
        status={listQuery.status}
        error={listQuery.error}
        hasData={Boolean(listQuery.data)}
        isEmpty={(listQuery.data?.items ?? []).length === 0}
        onRetry={() => listQuery.refetch()}
        emptyText="暂无标注任务"
      >
        <Table<AnnotationTask>
          rowKey="annotation_task_id"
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

      <Drawer
        title="标注任务详情"
        placement="right"
        width={isMobile ? '100%' : 760}
        open={Boolean(detailId)}
        onClose={() => setDetailId(null)}
        styles={{ body: { padding: 16 } }}
        destroyOnClose
      >
        {detailQuery.data ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <Descriptions
              size="small"
              bordered
              column={2}
              items={[
                { key: 'id', label: 'annotation_task_id', children: detailQuery.data.annotation_task_id },
                { key: 'type', label: '标注类型', children: ANNOTATION_TYPE_TEXT[detailQuery.data.task_type] },
                { key: 'status', label: '状态', children: ANNOTATION_STATUS_TEXT[detailQuery.data.status] },
                { key: 'material', label: 'material_id', children: detailQuery.data.material_id },
                { key: 'ls_project', label: 'Label Studio 项目', children: detailQuery.data.label_studio_project_id ?? '-' },
                { key: 'ls_task', label: 'Label Studio 任务', children: detailQuery.data.label_studio_task_id ?? '-' },
                { key: 'assignee', label: '负责人', children: detailQuery.data.assigned_to ?? '-' },
                { key: 'completed', label: '完成时间', children: formatDateTime(detailQuery.data.completed_at) },
              ]}
            />

            {detailQuery.data.annotations.length === 0 ? (
              <Tag bordered={false}>暂无标注结果</Tag>
            ) : (
              <Row gutter={[8, 8]}>
                {detailQuery.data.annotations.map((record: AnnotationRecord) => (
                  <Col key={record.annotation_id} xs={24} md={12}>
                    <Descriptions
                      size="small"
                      bordered
                      column={1}
                      title={`标注 ${record.annotation_id.slice(0, 8)}`}
                      items={[
                        { key: 'type', label: '类型', children: ANNOTATION_TYPE_TEXT[record.annotation_type] },
                        { key: 'conf', label: '置信度', children: formatConfidence(record.confidence) },
                        { key: 'review', label: '审核状态', children: record.review_status },
                        {
                          key: 'data',
                          label: '数据',
                          children: (
                            <pre className="oh-markdown" style={{ margin: 0, fontSize: 12, maxHeight: 140, overflow: 'auto' }}>
                              {JSON.stringify(record.annotation_data, null, 2)}
                            </pre>
                          ),
                        },
                      ]}
                    />
                  </Col>
                ))}
              </Row>
            )}

            <Button
              type="primary"
              icon={<ExperimentOutlined />}
              onClick={() => setSubmitId(detailQuery.data.annotation_task_id)}
            >
              提交标注结果
            </Button>
          </div>
        ) : null}
      </Drawer>

      <Modal
        title="创建标注任务（AN-01/02）"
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
              task_id: values.task_id || undefined,
              annotation_type: values.annotation_type,
              material_ids: values.material_ids,
              assigned_to: values.assigned_to || undefined,
              due_date: values.due_date?.format('YYYY-MM-DD'),
            })
          }
        >
          <Form.Item name="annotation_type" label="标注类型" rules={[{ required: true, message: '请选择标注类型' }]}>
            <Select options={Object.entries(ANNOTATION_TYPE_TEXT).map(([value, label]) => ({ value, label }))} />
          </Form.Item>
          <Form.Item
            name="material_ids"
            label="标注资料"
            rules={[{ required: true, message: '请选择至少一个资料' }]}
            extra="可多选，系统按资料逐个创建标注任务"
          >
            <Select
              mode="multiple"
              showSearch
              allowClear
              placeholder="选择资料（可输入文件名模糊匹配）"
              loading={materialOptionsQuery.isFetching}
              options={(materialOptionsQuery.data?.items ?? []).map((material) => ({
                value: material.material_id,
                label: `${material.filename}（${material.processing_status}）`,
              }))}
            />
          </Form.Item>
          <Form.Item name="task_id" label="关联检测任务（可选）">
            <TaskIdSelect width="100%" placeholder="选择检测任务（可输入委托单位模糊匹配）" />
          </Form.Item>
          <Form.Item name="assigned_to" label="负责人（可选）">
            <Input />
          </Form.Item>
          <Form.Item name="due_date" label="截止日期（可选）">
            <DatePicker style={{ width: 200 }} />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title="提交标注结果（AN-03）"
        open={Boolean(submitId)}
        onCancel={() => setSubmitId(null)}
        onOk={() => submitForm.submit()}
        confirmLoading={submitMutation.isPending}
        okText="提交"
        cancelText="取消"
        destroyOnClose
      >
        <Form
          form={submitForm}
          layout="vertical"
          onFinish={(values) => {
            if (!submitId) return;
            let data: Record<string, unknown>;
            try {
              data = JSON.parse(values.annotation_data) as Record<string, unknown>;
            } catch {
              message.error('标注数据必须是合法 JSON（Label Studio result 结构）');
              return;
            }
            submitMutation.mutate({
              annotationId: submitId,
              body: {
                annotation_data: data,
                confidence:
                  values.confidence === undefined || values.confidence === null
                    ? undefined
                    : Number(values.confidence),
              },
            });
          }}
        >
          <Form.Item
            name="annotation_data"
            label="标注数据（Label Studio result 结构 JSON）"
            rules={[{ required: true, message: '请输入标注数据 JSON' }]}
          >
            <Input.TextArea
              rows={8}
              placeholder='{"result": [{"from_name": "labels", "type": "labels", "value": {"labels": ["危害因素"]}}]}'
            />
          </Form.Item>
          <Form.Item name="confidence" label="标注置信度（0~1，可选）">
            <Input type="number" min={0} max={1} step={0.05} placeholder="如 0.92" />
          </Form.Item>
          <Paragraph type="secondary" style={{ fontSize: 12, marginBottom: 0 }}>
            提示：内嵌 Label Studio 标注工作台为 P0 交付目标，当前以 JSON 直提方式提供。
          </Paragraph>
        </Form>
      </Modal>

      <AnnotationQualityPanel
        open={Boolean(qualityId)}
        annotationId={qualityId}
        onClose={() => setQualityId(null)}
      />
    </PageContainer>
  );
}
