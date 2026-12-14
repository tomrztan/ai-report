/** 检测任务详情（DT-03~06）：任务信息 + 状态流转 + 关联资料（选择已解析/上传）/ 已填报表单 + 关联报告 */
import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Button,
  Card,
  Descriptions,
  Form,
  Input,
  Modal,
  Popconfirm,
  Select,
  Space,
  Table,
  Tabs,
  Tag,
  Typography,
  Upload,
  message,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import {
  ArrowLeftOutlined,
  DeleteOutlined,
  EditOutlined,
  LinkOutlined,
  ReloadOutlined,
  UploadOutlined,
} from '@ant-design/icons';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { deleteDetectionTask, getDetectionTask, updateDetectionTask } from '@/api/task';
import { bindMaterialTask, listMaterials, parseMaterial, uploadMaterials } from '@/api/material';
import { listReports } from '@/api/report';
import { downloadAiResult, listAiResults } from '@/api/agent';
import { notifyError } from '@/api/http';
import { useMeMenu } from '@/hooks/useMeMenu';
import type { Material } from '@/types/material';
import type { Report as ReportItem } from '@/types/report';
import type { AiResultListItem } from '@/types/agent';
import type { TaskStatus } from '@/types/common';
import {
  DETECTION_TYPE_TEXT,
  GENERATION_TYPE_TEXT,
  PROCESSING_STATUS_COLOR,
  PROCESSING_STATUS_TEXT,
  TASK_STATUS_COLOR,
  TASK_STATUS_FLOW,
  TASK_STATUS_TEXT,
} from '@/utils/constants';
import { REVIEW_STATUS_TEXT, confidenceLevel, CONFIDENCE_LEVEL_COLOR } from '@/utils/confidence';
import { formatDateTime, formatFileSize } from '@/utils/format';
import PageContainer from '@/components/common/PageContainer';
import StatusTag from '@/components/common/StatusTag';
import QueryState from '@/components/common/QueryState';
import { useIsMobile } from '@/hooks/useIsMobile';

const { Text } = Typography;

const PICKER_PAGE_SIZE = 100;

export default function TaskDetailPage() {
  const { taskId = '' } = useParams();
  const navigate = useNavigate();
  const isMobile = useIsMobile();
  const queryClient = useQueryClient();
  const [editOpen, setEditOpen] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickerSelected, setPickerSelected] = useState<string[]>([]);
  const [form] = Form.useForm();
  const { menuKeys } = useMeMenu();
  /** 「已填报表单」依赖智能填报功能域（C11 与 C7 同组门控 /agent/chat）；menuKeys=null 为回退全量口径 */
  const canViewAiResults = menuKeys === null || menuKeys.has('/agent/chat');

  const taskQuery = useQuery({
    queryKey: ['task', taskId],
    queryFn: () => getDetectionTask(taskId),
    enabled: Boolean(taskId),
  });

  const materialsQuery = useQuery({
    queryKey: ['materials', { task_id: taskId }],
    queryFn: () => listMaterials({ task_id: taskId, page: 1, page_size: PICKER_PAGE_SIZE }),
    enabled: Boolean(taskId),
  });

  const aiResultsQuery = useQuery({
    queryKey: ['ai-results', { task_id: taskId }],
    queryFn: () => listAiResults({ task_id: taskId, page: 1, page_size: 50 }),
    enabled: Boolean(taskId) && canViewAiResults,
  });

  const reportsQuery = useQuery({
    queryKey: ['reports', { task_id: taskId }],
    queryFn: () => listReports({ task_id: taskId, page: 1, page_size: 50 }),
    enabled: Boolean(taskId),
  });

  /** 选择已解析资料弹窗：全租户已解析资料（打开时才拉取） */
  const pickerQuery = useQuery({
    queryKey: ['materials', 'parsed-picker'],
    queryFn: () => listMaterials({ processing_status: 'parsed', page: 1, page_size: PICKER_PAGE_SIZE }),
    enabled: pickerOpen,
  });

  const invalidateAll = () => {
    queryClient.invalidateQueries({ queryKey: ['materials'] });
    queryClient.invalidateQueries({ queryKey: ['task', taskId] });
  };

  const updateMutation = useMutation({
    mutationFn: (values: Record<string, unknown>) => updateDetectionTask(taskId, values),
    onSuccess: () => {
      message.success('任务已更新');
      setEditOpen(false);
      queryClient.invalidateQueries({ queryKey: ['task', taskId] });
      queryClient.invalidateQueries({ queryKey: ['tasks'] });
    },
    onError: notifyError,
  });

  /** 绑定/解绑（B6）：批量按顺序执行，单个失败不阻断其余 */
  const bindMutation = useMutation({
    mutationFn: async (params: { toBind: string[]; toUnbind: string[] }) => {
      const { toBind, toUnbind } = params;
      for (const materialId of toUnbind) {
        await bindMaterialTask(materialId, null);
      }
      for (const materialId of toBind) {
        await bindMaterialTask(materialId, taskId);
      }
      return { bound: toBind.length, unbound: toUnbind.length };
    },
    onSuccess: ({ bound, unbound }) => {
      message.success(`关联已保存（新关联 ${bound} 个，解除 ${unbound} 个）`);
      setPickerOpen(false);
      invalidateAll();
    },
    onError: notifyError,
  });

  const unbindMutation = useMutation({
    mutationFn: (materialId: string) => bindMaterialTask(materialId, null),
    onSuccess: () => {
      message.success('已解除关联');
      invalidateAll();
    },
    onError: notifyError,
  });

  /** 任务页上传：直接携 task_id（B1），后端自动异步解析，天然关联本任务 */
  const uploadMutation = useMutation({
    mutationFn: (payload: { files: File[]; overwrite?: boolean }) =>
      uploadMaterials(payload.files, { taskId, overwrite: payload.overwrite }),
    onSuccess: (result, variables) => {
      const failed = result.items.filter((item) => item.error);
      const duplicates = result.duplicates ?? [];
      if (result.items.length > 0) {
        message.success(`已接收 ${result.items.length} 个文件，开始异步解析（关联本任务）`);
        // 异步解析中把行置为 parsing 口径由轮询/刷新体现；这里立即刷新一次
        invalidateAll();
      }
      if (failed.length > 0) {
        message.warning(`${failed.length} 个文件上传失败：${failed.map((item) => item.filename).join('、')}`);
      }
      if (duplicates.length > 0) {
        Modal.confirm({
          title: '文档已存在',
          content: `以下文档已存在解析记录：${duplicates.map((item) => item.filename).join('、')}。是否覆盖？（将删除旧记录及其拆分结果后重新上传解析）`,
          okText: '覆盖',
          cancelText: '取消',
          onOk: () =>
            uploadMutation.mutateAsync({
              files: variables.files.filter((file) => duplicates.some((item) => item.filename === file.name)),
              overwrite: true,
            }),
        });
      }
    },
    onError: notifyError,
  });

  const parseMutation = useMutation({
    mutationFn: (materialId: string) => parseMaterial(materialId),
    onSuccess: () => {
      message.info('解析流水线已触发');
      invalidateAll();
    },
    onError: notifyError,
  });

  const task = taskQuery.data;
  const nextStatuses: TaskStatus[] = task ? TASK_STATUS_FLOW[task.task_status] ?? [] : [];

  /** 已关联本任务的资料 id（选择弹窗的初始勾选与差量计算基线） */
  const boundMaterialIds = useMemo(
    () => new Set((materialsQuery.data?.items ?? []).map((item) => item.material_id)),
    [materialsQuery.data],
  );

  const openPicker = () => {
    setPickerSelected([...boundMaterialIds]);
    setPickerOpen(true);
  };

  const pickerSave = () => {
    const selected = new Set(pickerSelected);
    const toBind = pickerSelected.filter((id) => !boundMaterialIds.has(id));
    const toUnbind = [...boundMaterialIds].filter((id) => !selected.has(id));
    if (toBind.length === 0 && toUnbind.length === 0) {
      setPickerOpen(false);
      return;
    }
    bindMutation.mutate({ toBind, toUnbind });
  };

  const materialColumns: ColumnsType<Material> = [
    { title: '文件名', dataIndex: 'filename', key: 'filename', ellipsis: true },
    { title: '类型', dataIndex: 'file_type', key: 'file_type', width: 90 },
    {
      title: '大小',
      dataIndex: 'file_size',
      key: 'file_size',
      width: 100,
      render: formatFileSize,
    },
    {
      title: '解析状态',
      dataIndex: 'processing_status',
      key: 'processing_status',
      width: 110,
      render: (value: string) => (
        <StatusTag value={value} textMap={PROCESSING_STATUS_TEXT} colorMap={PROCESSING_STATUS_COLOR} />
      ),
    },
    { title: '上传时间', dataIndex: 'uploaded_at', key: 'uploaded_at', width: 150, render: (value) => formatDateTime(value) },
    {
      title: '操作',
      key: 'actions',
      width: 150,
      render: (_, record) => (
        <Space size={4}>
          {record.processing_status === 'failed' && (
            <Button
              type="link"
              size="small"
              onClick={() => parseMutation.mutate(record.material_id)}
            >
              重新解析
            </Button>
          )}
          <Popconfirm
            title="确认解除关联？"
            description="解除后资料仍保留在「资料处理」，可再次关联"
            onConfirm={() => unbindMutation.mutate(record.material_id)}
          >
            <Button type="link" size="small" danger>
              解除关联
            </Button>
          </Popconfirm>
        </Space>
      ),
    },
  ];

  const aiResultColumns: ColumnsType<AiResultListItem> = [
    {
      title: '表单/模板',
      dataIndex: 'template_name',
      key: 'template_name',
      ellipsis: true,
      render: (value: string | null, record) => value ?? `${GENERATION_TYPE_TEXT[record.generation_type] ?? record.generation_type}结果`,
    },
    {
      title: '类型',
      dataIndex: 'generation_type',
      key: 'generation_type',
      width: 110,
      render: (value: AiResultListItem['generation_type']) => GENERATION_TYPE_TEXT[value] ?? value,
    },
    {
      title: '置信度',
      dataIndex: 'confidence_score',
      key: 'confidence_score',
      width: 110,
      render: (value: number) => (
        <Tag color={CONFIDENCE_LEVEL_COLOR[confidenceLevel(value)]}>
          {(value * 100).toFixed(1)}%
        </Tag>
      ),
    },
    {
      title: '审核状态',
      dataIndex: 'review_status',
      key: 'review_status',
      width: 110,
      render: (value: AiResultListItem['review_status']) => REVIEW_STATUS_TEXT[value] ?? value,
    },
    { title: '生成时间', dataIndex: 'created_at', key: 'created_at', width: 160, render: (value) => formatDateTime(value) },
    {
      title: '操作',
      key: 'actions',
      width: 120,
      render: (_, record) => (
        <Button
          type="link"
          size="small"
          onClick={() =>
            downloadAiResult(record.result_id, 'pdf').catch(notifyError)
          }
        >
          下载 PDF
        </Button>
      ),
    },
  ];

  const reportColumns: ColumnsType<ReportItem> = [
    { title: '报告标题', dataIndex: 'title', key: 'title', ellipsis: true },
    { title: '格式', dataIndex: 'file_format', key: 'file_format', width: 90 },
    { title: '版本', dataIndex: 'version', key: 'version', width: 80 },
    { title: '生成时间', dataIndex: 'generated_at', key: 'generated_at', width: 150, render: (value) => formatDateTime(value) },
  ];

  const pickerColumns: ColumnsType<Material> = [
    { title: '文件名', dataIndex: 'filename', key: 'filename', ellipsis: true },
    { title: '类型', dataIndex: 'file_type', key: 'file_type', width: 80 },
    {
      title: '解析状态',
      dataIndex: 'processing_status',
      key: 'processing_status',
      width: 100,
      render: (value: string) => (
        <StatusTag value={value} textMap={PROCESSING_STATUS_TEXT} colorMap={PROCESSING_STATUS_COLOR} />
      ),
    },
    {
      title: '归属',
      key: 'owner',
      width: 130,
      render: (_, record) => {
        if (record.task_id === taskId) return <Tag color="blue">本任务</Tag>;
        if (record.task_id) return <Tag>其他任务</Tag>;
        if (record.session_id) return <Tag>会话</Tag>;
        return <Tag>未关联</Tag>;
      },
    },
    { title: '上传时间', dataIndex: 'uploaded_at', key: 'uploaded_at', width: 150, render: (value) => formatDateTime(value) },
  ];

  return (
    <PageContainer
      title={task ? `任务 ${task.task_no}` : '检测任务详情'}
      description={task?.client_name}
      extra={
        <Space size={8} wrap>
          <Button icon={<ArrowLeftOutlined />} onClick={() => navigate('/tasks')}>
            返回
          </Button>
          <Button icon={<ReloadOutlined />} onClick={() => taskQuery.refetch()} />
          <Button
            type="primary"
            icon={<EditOutlined />}
            disabled={!task}
            onClick={() => {
              if (!task) return;
              form.setFieldsValue({
                client_name: task.client_name,
                detection_type: task.detection_type,
                industry_type: task.industry_type ?? undefined,
                process_desc: task.process_desc ?? undefined,
                task_status: task.task_status,
              });
              setEditOpen(true);
            }}
          >
            编辑
          </Button>
          <Popconfirm
            title="确认删除该任务？"
            description="将级联删除关联资料与拆分结果，审核/LLM 日志保留"
            onConfirm={() => deleteDetectionTask(taskId).then((result) => {
              message.success(
                `任务已删除，级联删除资料 ${result.cascaded.materials} 个、拆分片段 ${result.cascaded.split_results} 条`,
              );
              queryClient.invalidateQueries({ queryKey: ['tasks'] });
              navigate('/tasks');
            }).catch(notifyError)}
          >
            <Button danger icon={<DeleteOutlined />}>
              删除
            </Button>
          </Popconfirm>
        </Space>
      }
    >
      <QueryState
        status={taskQuery.status}
        error={taskQuery.error}
        hasData={Boolean(task)}
        isEmpty={false}
        onRetry={() => taskQuery.refetch()}
      >
        <Card size="small" title="任务信息">
          <Descriptions
            size="small"
            column={isMobile ? 1 : 3}
            items={[
              { key: 'no', label: '业务编号', children: task?.task_no ?? '-' },
              { key: 'client', label: '委托单位', children: task?.client_name ?? '-' },
              {
                key: 'type',
                label: '检测类型',
                children: task ? DETECTION_TYPE_TEXT[task.detection_type] : '-',
              },
              { key: 'industry', label: '行业类型', children: task?.industry_type ?? '-' },
              {
                key: 'status',
                label: '任务状态',
                children: (
                  <Space size={6} wrap>
                    <StatusTag value={task?.task_status} textMap={TASK_STATUS_TEXT} colorMap={TASK_STATUS_COLOR} />
                    {nextStatuses.map((status) => (
                      <Button
                        key={status}
                        size="small"
                        type="link"
                        onClick={() =>
                          updateMutation.mutate({ task_status: status })
                        }
                      >
                        流转为{TASK_STATUS_TEXT[status]}
                      </Button>
                    ))}
                  </Space>
                ),
              },
              { key: 'creator', label: '创建人', children: task?.creator_id ?? '-' },
              { key: 'created', label: '创建时间', children: formatDateTime(task?.created_at) },
              { key: 'updated', label: '更新时间', children: formatDateTime(task?.updated_at) },
              {
                key: 'counts',
                label: '关联数量',
                children: (
                  <Space size={4} wrap>
                    <Tag bordered={false}>资料 {task?.materials_count ?? 0}</Tag>
                    <Tag bordered={false}>AI 结果 {task?.ai_results_count ?? 0}</Tag>
                    <Tag bordered={false}>报告 {task?.reports_count ?? 0}</Tag>
                  </Space>
                ),
              },
            ]}
          />
          <div style={{ marginTop: 8 }}>
            <Text type="secondary">工艺描述：</Text>
            <Text>{task?.process_desc || '（未填写）'}</Text>
          </div>
        </Card>

        <Card size="small" style={{ marginTop: 12 }} styles={{ body: { paddingTop: 4 } }}>
          <Tabs
            defaultActiveKey="materials"
            items={[
              {
                key: 'materials',
                label: `关联资料（${materialsQuery.data?.total ?? 0}）`,
                children: (
                  <>
                    {/* 工具栏恒渲染（QueryState 空态不渲染 children，放外面保证 0 条资料时仍可关联） */}
                    <div style={{ marginBottom: 12 }}>
                      <Space size={8} wrap>
                        <Button icon={<LinkOutlined />} onClick={openPicker}>
                          选择已解析资料
                        </Button>
                        <Upload
                          multiple
                          showUploadList={false}
                          beforeUpload={(file, fileList) => {
                            // 整批只触发一次（首个文件），批量提交
                            if (fileList.length > 0 && file === fileList[0]) {
                              uploadMutation.mutate({ files: [...fileList] });
                            }
                            return false; // 阻止 antd 默认上传
                          }}
                          accept=".pdf,.doc,.docx,.xls,.xlsx,.csv,.png,.jpg,.jpeg,.txt,.md"
                        >
                          <Button type="primary" icon={<UploadOutlined />} loading={uploadMutation.isPending}>
                            上传资料（自动解析并关联）
                          </Button>
                        </Upload>
                      </Space>
                    </div>
                    <QueryState
                      status={materialsQuery.status}
                      error={materialsQuery.error}
                      hasData={Boolean(materialsQuery.data)}
                      isEmpty={(materialsQuery.data?.items ?? []).length === 0}
                      onRetry={() => materialsQuery.refetch()}
                      emptyText="该任务尚未关联资料：可选择上方「选择已解析资料」，或直接上传（自动解析并关联）"
                    >
                    <Table<Material>
                      rowKey="material_id"
                      size="small"
                      columns={materialColumns}
                      dataSource={materialsQuery.data?.items ?? []}
                      loading={materialsQuery.isFetching}
                      scroll={{ x: 'max-content' }}
                      pagination={false}
                    />
                    </QueryState>
                  </>
                ),
              },
              {
                key: 'ai-results',
                label: `已填报表单（${canViewAiResults ? aiResultsQuery.data?.total ?? 0 : 0}）`,
                children: canViewAiResults ? (
                  <QueryState
                    status={aiResultsQuery.status}
                    error={aiResultsQuery.error}
                    hasData={Boolean(aiResultsQuery.data)}
                    isEmpty={(aiResultsQuery.data?.items ?? []).length === 0}
                    onRetry={() => aiResultsQuery.refetch()}
                    emptyText="该任务尚无已填报表单：可在「智能填报」会话中关联本任务填报"
                    emptyExtra={
                      <Link to="/agent/chat">
                        <Button type="primary" size="small">
                          去智能填报
                        </Button>
                      </Link>
                    }
                  >
                    <Table<AiResultListItem>
                      rowKey="result_id"
                      size="small"
                      columns={aiResultColumns}
                      dataSource={aiResultsQuery.data?.items ?? []}
                      loading={aiResultsQuery.isFetching}
                      scroll={{ x: 'max-content' }}
                      pagination={false}
                    />
                  </QueryState>
                ) : (
                  <Text type="secondary">当前账号未开通「智能填报」功能，无法查看已填报表单</Text>
                ),
              },
              {
                key: 'reports',
                label: `关联报告（${reportsQuery.data?.total ?? 0}）`,
                children: (
                  <QueryState
                    status={reportsQuery.status}
                    error={reportsQuery.error}
                    hasData={Boolean(reportsQuery.data)}
                    isEmpty={(reportsQuery.data?.items ?? []).length === 0}
                    onRetry={() => reportsQuery.refetch()}
                    emptyText="该任务尚未生成报告"
                    emptyExtra={
                      <Link to="/reports">
                        <Button type="primary" size="small">
                          去生成报告
                        </Button>
                      </Link>
                    }
                  >
                    <Table<ReportItem>
                      rowKey="report_id"
                      size="small"
                      columns={reportColumns}
                      dataSource={reportsQuery.data?.items ?? []}
                      loading={reportsQuery.isFetching}
                      scroll={{ x: 'max-content' }}
                      pagination={false}
                    />
                  </QueryState>
                ),
              },
            ]}
          />
        </Card>
      </QueryState>

      <Modal
        title="编辑检测任务"
        open={editOpen}
        onCancel={() => setEditOpen(false)}
        onOk={() => form.submit()}
        confirmLoading={updateMutation.isPending}
        okText="保存"
        cancelText="取消"
        destroyOnClose
      >
        <Form form={form} layout="vertical" onFinish={(values) => updateMutation.mutate(values)}>
          <Form.Item
            name="client_name"
            label="委托单位"
            rules={[{ required: true, message: '请输入委托单位' }, { max: 256 }]}
          >
            <Input />
          </Form.Item>
          <Form.Item name="detection_type" label="检测类型">
            <Select options={Object.entries(DETECTION_TYPE_TEXT).map(([value, label]) => ({ value, label }))} />
          </Form.Item>
          <Form.Item name="industry_type" label="行业类型">
            <Input maxLength={64} />
          </Form.Item>
          <Form.Item name="process_desc" label="工艺描述">
            <Input.TextArea rows={3} />
          </Form.Item>
          <Form.Item name="task_status" label="任务状态（仅允许合法流转，非法流转返回 40901）">
            <Select
              allowClear
              options={Object.entries(TASK_STATUS_TEXT).map(([value, label]) => ({ value, label }))}
            />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title="选择已解析资料（关联到本任务）"
        open={pickerOpen}
        onCancel={() => setPickerOpen(false)}
        onOk={pickerSave}
        confirmLoading={bindMutation.isPending}
        okText="保存关联"
        cancelText="取消"
        width={isMobile ? '96%' : 780}
      >
        <Text type="secondary" style={{ display: 'block', marginBottom: 8 }}>
          勾选=关联到本任务；取消勾选已关联项=解除关联（资料本身不会被删除）。归属「其他任务」的资料保存后转移到本任务。
        </Text>
        <QueryState
          status={pickerQuery.status}
          error={pickerQuery.error}
          hasData={Boolean(pickerQuery.data)}
          isEmpty={(pickerQuery.data?.items ?? []).length === 0}
          onRetry={() => pickerQuery.refetch()}
          emptyText="暂无已解析资料：请先在「资料处理」上传解析，或在本页直接上传"
          emptyExtra={
            <Link to="/materials">
              <Button type="primary" size="small">
                去上传资料
              </Button>
            </Link>
          }
        >
          <Table<Material>
            rowKey="material_id"
            size="small"
            columns={pickerColumns}
            dataSource={pickerQuery.data?.items ?? []}
            loading={pickerQuery.isFetching}
            scroll={{ y: 360 }}
            pagination={false}
            rowSelection={{
              selectedRowKeys: pickerSelected,
              onChange: (keys) => setPickerSelected(keys as string[]),
            }}
          />
        </QueryState>
      </Modal>
    </PageContainer>
  );
}
