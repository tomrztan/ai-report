/** 资料上传与管理（DP-01~05、LIM-01）：拖拽上传、解析状态轮询、拆分结果预览 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Alert,
  Button,
  Card,
  Col,
  Descriptions,
  Drawer,
  Empty,
  Modal,
  Popconfirm,
  Row,
  Select,
  Space,
  Table,
  Tag,
  Typography,
  Upload,
  message,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { InboxOutlined, DeleteOutlined, FileSearchOutlined, ReloadOutlined } from '@ant-design/icons';
import { deleteMaterial, getMaterial, listMaterials, parseMaterial, uploadMaterials } from '@/api/material';
import { suggestSessionIds } from '@/api/log';
import IdSelect from '@/components/common/IdSelect';
import TaskIdSelect from '@/components/common/TaskIdSelect';
import { listDetectionTasks } from '@/api/task';
import { notifyError, resolveErrorCode } from '@/api/http';
import type {
  Material,
  MaterialDetail,
  MaterialSplit,
  MaterialUploadContext,
} from '@/types/material';
import type { MaterialFileType, ProcessingStatus } from '@/types/common';
import { ApiErrorCode, BATCH_LIMITS } from '@/types/common';
import { newLocalId } from '@/utils/trace';
import {
  MATERIAL_FILE_TYPE_TEXT,
  PROCESSING_STATUS_COLOR,
  PROCESSING_STATUS_TEXT,
} from '@/utils/constants';
import { formatDateTime, formatFileSize } from '@/utils/format';
import PageContainer from '@/components/common/PageContainer';
import StatusTag from '@/components/common/StatusTag';
import QueryState from '@/components/common/QueryState';
import styles from './MaterialsPage.module.css';

const { Text, Paragraph } = Typography;
const { Dragger } = Upload;

interface MaterialQuery {
  file_type?: MaterialFileType;
  processing_status?: ProcessingStatus;
  task_id?: string;
  session_id?: string;
  page: number;
  page_size: number;
}

export default function MaterialsPage() {
  const queryClient = useQueryClient();
  const [query, setQuery] = useState<MaterialQuery>({ page: 1, page_size: 20 });
  const [detailId, setDetailId] = useState<string | null>(null);
  /** 上传关联上下文：选中的检测任务（为空则自动使用临时会话 session_id） */
  const [contextTaskId, setContextTaskId] = useState<string>('');
  const [taskKeyword, setTaskKeyword] = useState('');
  /** 本页生命周期内复用的临时会话，保证同一批资料可按 session_id 检索 */
  const [tempSessionId] = useState<string>(() => newLocalId('sess'));

  const listQuery = useQuery({
    queryKey: ['materials', query],
    queryFn: () => listMaterials(query),
  });

  // 关联检测任务选项（B1 要求 task_id / session_id 至少其一）
  const taskOptionsQuery = useQuery({
    queryKey: ['tasks', 'options', taskKeyword],
    queryFn: () =>
      listDetectionTasks({ keyword: taskKeyword || undefined, page: 1, page_size: 50 }),
  });

  const detailQuery = useQuery({
    queryKey: ['material', detailId],
    queryFn: () => getMaterial(detailId as string),
    enabled: Boolean(detailId),
    // 解析中自动轮询（TanStack Query v5 回调入参为 Query 对象）
    refetchInterval: (query) => {
      const data = query.state.data as MaterialDetail | undefined;
      return data && (data.processing_status === 'parsing' || data.processing_status === 'uploaded')
        ? 2000
        : false;
    },
  });

  /** 解析上传上下文：优先关联任务，否则落到临时会话 */
  const resolveUploadContext = (): MaterialUploadContext => {
    if (contextTaskId) return { taskId: contextTaskId };
    return { sessionId: tempSessionId };
  };

  /** 上传失败的可见、可操作提示（40002 超限 / 40001 参数错误 / 其他） */
  const handleUploadError = (error: unknown, fileCount: number) => {
    const code = resolveErrorCode(error);
    if (code === ApiErrorCode.BATCH_LIMIT) {
      message.error(
        `单次最多上传 ${BATCH_LIMITS.MAX_UPLOAD_FILES_PER_BATCH} 个文件（LIM-01）：当前 ${fileCount} 个，请分批上传（每批不超过 ${BATCH_LIMITS.MAX_UPLOAD_FILES_PER_BATCH} 个）`,
      );
      return;
    }
    if (code === ApiErrorCode.BAD_PARAM) {
      message.error(
        '上传失败：缺少关联上下文。请在「关联检测任务」中选择任务（未选择时系统会自动生成临时会话）后重试',
      );
      return;
    }
    notifyError(error);
  };

  const uploadMutation = useMutation({
    mutationFn: (payload: { files: File[]; context: MaterialUploadContext }) =>
      uploadMaterials(payload.files, payload.context),
    onSuccess: (result, variables) => {
      const failed = result.items.filter((item) => item.error);
      const duplicates = result.duplicates ?? [];
      const succeeded = result.items.length;
      const contextText = variables.context.taskId
        ? `检测任务 ${variables.context.taskId}`
        : `临时会话 ${variables.context.sessionId}`;
      if (succeeded > 0) {
        message.success(`已接收 ${succeeded} 个文件，开始异步解析（关联 ${contextText}）`);
      }
      if (failed.length > 0) {
        message.warning(`${failed.length} 个文件上传失败：${failed.map((item) => item.filename).join('、')}`);
      }
      // 同名资料已存在（2026-10-24）：不重复建解析记录，确认后覆盖重传
      if (duplicates.length > 0) {
        Modal.confirm({
          title: '文档已存在',
          content: `以下文档已存在解析记录：${duplicates.map((item) => item.filename).join('、')}。是否覆盖？（将删除旧记录及其拆分结果后重新上传解析）`,
          okText: '覆盖',
          cancelText: '取消',
          onOk: () => uploadMutation.mutateAsync({
            files: variables.files.filter((file) => duplicates.some((item) => item.filename === file.name)),
            context: { ...variables.context, overwrite: true },
          }),
        });
      }
      queryClient.invalidateQueries({ queryKey: ['materials'] });
    },
    onError: (error: unknown, variables) => handleUploadError(error, variables.files.length),
  });

  const parseMutation = useMutation({
    mutationFn: (materialId: string) => parseMaterial(materialId),
    onSuccess: () => {
      message.info('解析流水线已触发（解析 → 拆分 → 提取 → 格式转换）');
      queryClient.invalidateQueries({ queryKey: ['materials'] });
      if (detailId) queryClient.invalidateQueries({ queryKey: ['material', detailId] });
    },
    onError: notifyError,
  });

  const deleteMutation = useMutation({
    mutationFn: (materialId: string) => deleteMaterial(materialId),
    onSuccess: () => {
      message.success('资料已删除（级联删除拆分片段）');
      queryClient.invalidateQueries({ queryKey: ['materials'] });
      if (detailId) setDetailId(null);
    },
    onError: notifyError,
  });

  const columns: ColumnsType<Material> = [
    { title: '文件名', dataIndex: 'filename', key: 'filename', ellipsis: true },
    {
      title: '类型',
      dataIndex: 'file_type',
      key: 'file_type',
      width: 110,
      render: (value: MaterialFileType) => MATERIAL_FILE_TYPE_TEXT[value] ?? value,
    },
    { title: '大小', dataIndex: 'file_size', key: 'file_size', width: 100, render: formatFileSize },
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
      key: 'action',
      width: 200,
      render: (_, record) => (
        <Space size={4}>
          <Button type="link" size="small" icon={<FileSearchOutlined />} onClick={() => setDetailId(record.material_id)}>
            详情
          </Button>
          <Button
            type="link"
            size="small"
            disabled={record.processing_status === 'parsing'}
            onClick={() => parseMutation.mutate(record.material_id)}
          >
            重新解析
          </Button>
          <Popconfirm title="确认删除该资料？" onConfirm={() => deleteMutation.mutate(record.material_id)}>
            <Button type="link" size="small" danger icon={<DeleteOutlined />} />
          </Popconfirm>
        </Space>
      ),
    },
  ];

  return (
    <PageContainer title="资料智能处理" description="多格式解析 / 智能拆分 / 内容提取 / 格式转换（DP-01~05）">
      <Card
        size="small"
        title={`上传资料（单次 ≤ ${BATCH_LIMITS.MAX_UPLOAD_FILES_PER_BATCH} 个，LIM-01）`}
        extra={
          <Select
            style={{ minWidth: 260 }}
            placeholder="关联检测任务（可搜索）"
            allowClear
            showSearch
            value={contextTaskId || undefined}
            filterOption={false}
            loading={taskOptionsQuery.isFetching}
            notFoundContent={taskOptionsQuery.isPending ? '加载中...' : '暂无检测任务'}
            onSearch={(value) => setTaskKeyword(value.trim())}
            onChange={(value) => setContextTaskId(value ?? '')}
            options={(taskOptionsQuery.data?.items ?? []).map((task) => ({
              value: task.task_id,
              label: `${task.task_no} · ${task.client_name}`,
            }))}
          />
        }
      >
        <Alert
          type={contextTaskId ? 'success' : 'info'}
          showIcon
          style={{ marginBottom: 12 }}
          message={
            contextTaskId
              ? `上传的资料将关联到检测任务 ${contextTaskId}`
              : '未选择检测任务：系统将自动生成本页临时会话并以此 session_id 关联资料'
          }
          description={
            contextTaskId
              ? undefined
              : `临时 session_id：${tempSessionId}（可在下方列表按 session_id 过滤查看）`
          }
        />
        <Dragger
          multiple
          maxCount={BATCH_LIMITS.MAX_UPLOAD_FILES_PER_BATCH}
          directory={false}
          showUploadList={false}
          customRequest={() => undefined}
          beforeUpload={() => false}
          onChange={({ fileList }) => {
            const files = fileList.flatMap((item) => (item.originFileObj ? [item.originFileObj] : []));
            if (files.length > BATCH_LIMITS.MAX_UPLOAD_FILES_PER_BATCH) {
              message.error(
                `单次最多上传 ${BATCH_LIMITS.MAX_UPLOAD_FILES_PER_BATCH} 个文件（LIM-01）：当前选择了 ${files.length} 个，请分批上传`,
              );
              return;
            }
            if (files.length > 0) {
              uploadMutation.mutate({ files, context: resolveUploadContext() });
            }
          }}
          disabled={uploadMutation.isPending}
        >
          <p className="ant-upload-drag-icon">
            <InboxOutlined />
          </p>
          <p className="ant-upload-text">点击或拖拽文件到此处上传</p>
          <p className="ant-upload-hint">
            支持 PDF / Word / Excel / 图片 / 音频 / 视频；上传后自动触发解析流水线（需关联检测任务或临时会话）
          </p>
        </Dragger>
      </Card>

      <Space size={8} wrap style={{ marginTop: 12 }}>
        <Select
          placeholder="文件类型"
          allowClear
          style={{ width: 160 }}
          options={Object.entries(MATERIAL_FILE_TYPE_TEXT).map(([value, label]) => ({ value, label }))}
          onChange={(value) => setQuery((prev) => ({ ...prev, file_type: value, page: 1 }))}
        />
        <Select
          placeholder="解析状态"
          allowClear
          style={{ width: 140 }}
          options={Object.entries(PROCESSING_STATUS_TEXT).map(([value, label]) => ({ value, label }))}
          onChange={(value) => setQuery((prev) => ({ ...prev, processing_status: value, page: 1 }))}
        />
        <TaskIdSelect
          value={query.task_id ?? undefined}
          placeholder="按检测任务筛选（可输入委托单位模糊匹配）"
          width={260}
          onChange={(value) => setQuery((prev) => ({ ...prev, task_id: value, page: 1 }))}
        />
        <IdSelect
          placeholder="按会话 session_id 筛选（可输入模糊匹配）"
          loadOptions={async (keyword) =>
            (await suggestSessionIds(keyword)).map((id) => ({ value: id, label: id }))
          }
          onChange={(value) => setQuery((prev) => ({ ...prev, session_id: value, page: 1 }))}
          width={240}
        />
        <Button icon={<ReloadOutlined />} onClick={() => listQuery.refetch()}>
          刷新
        </Button>
      </Space>

      <QueryState
        status={listQuery.status}
        error={listQuery.error}
        hasData={Boolean(listQuery.data)}
        isEmpty={(listQuery.data?.items ?? []).length === 0}
        onRetry={() => listQuery.refetch()}
        emptyText="暂无资料，请先上传"
      >
        <Table<Material>
          rowKey="material_id"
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
        title="资料详情与拆分结果"
        placement="right"
        width={720}
        open={Boolean(detailId)}
        onClose={() => setDetailId(null)}
        styles={{ body: { padding: 16 } }}
        destroyOnClose
      >
        <MaterialDetailBody
          detail={detailQuery.data}
          loading={detailQuery.isFetching}
          splits={detailQuery.data?.splits ?? []}
        />
      </Drawer>
    </PageContainer>
  );
}

interface DetailBodyProps {
  detail?: MaterialDetail;
  loading: boolean;
  splits: MaterialSplit[];
}

function MaterialDetailBody({ detail, loading, splits }: DetailBodyProps) {
  if (loading && !detail) return <Empty description="加载中..." />;
  if (!detail) return <Empty description="未找到资料" />;

  return (
    <div className={styles.detail}>
      <Descriptions
        size="small"
        bordered
        column={2}
        items={[
          { key: 'id', label: 'material_id', children: detail.material_id },
          {
            key: 'status',
            label: '解析状态',
            children: (
              <StatusTag value={detail.processing_status} textMap={PROCESSING_STATUS_TEXT} colorMap={PROCESSING_STATUS_COLOR} />
            ),
          },
          { key: 'type', label: '文件类型', children: MATERIAL_FILE_TYPE_TEXT[detail.file_type] ?? detail.file_type },
          { key: 'size', label: '文件大小', children: formatFileSize(detail.file_size) },
          { key: 'task', label: 'task_id', children: detail.task_id ?? '-' },
          { key: 'session', label: 'session_id', children: detail.session_id ?? '-' },
          { key: 'path', label: 'file_path', children: <Text copyable>{detail.file_path}</Text> },
          { key: 'time', label: '上传时间', children: formatDateTime(detail.uploaded_at) },
        ]}
      />
      {detail.error_message ? (
        <Text type="danger">解析失败原因：{detail.error_message}</Text>
      ) : null}

      <div className={styles.sectionTitle}>
        <Text strong>提取内容（DP-03）</Text>
      </div>
      {detail.parsed_content && Object.keys(detail.parsed_content).length > 0 ? (
        <pre className={styles.pre}>{JSON.stringify(detail.parsed_content, null, 2)}</pre>
      ) : (
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无提取内容" />
      )}

      <div className={styles.sectionTitle}>
        <Text strong>智能拆分结果（DP-02，共 {splits.length} 个片段）</Text>
      </div>
      {splits.length === 0 ? (
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无拆分片段" />
      ) : (
        <Row gutter={[8, 8]}>
          {splits.map((split) => (
            <Col key={split.split_id} xs={24} md={12}>
              <Card size="small" title={`#${split.split_id.slice(0, 6)} · ${split.content_type || 'text'}`}>
                <Paragraph ellipsis={{ rows: 5, expandable: true, symbol: '展开' }} style={{ marginBottom: 4 }}>
                  {split.content_text || '（空）'}
                </Paragraph>
                <Space size={6} wrap>
                  {split.page_no !== null ? <Tag bordered={false}>第 {split.page_no} 页</Tag> : null}
                  {split.metadata && Object.keys(split.metadata).length > 0 ? (
                    <Tag bordered={false} color="blue">
                      {Object.keys(split.metadata).length} 个元数据字段
                    </Tag>
                  ) : null}
                </Space>
              </Card>
            </Col>
          ))}
        </Row>
      )}
    </div>
  );
}
