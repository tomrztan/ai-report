/** 报告管理（RO-01/02/03/05/06、GC-01/02）：生成 / 多格式导出 / 图表 / 轮询 / 下载 / 合规检查 */
import { useState, type ReactNode } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Alert,
  Button,
  Descriptions,
  Dropdown,
  Modal,
  Popconfirm,
  Select,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import {
  DownloadOutlined,
  FileExcelOutlined,
  FilePdfOutlined,
  FileWordOutlined,
  PlusOutlined,
  SafetyCertificateOutlined,
} from '@ant-design/icons';
import { Link } from 'react-router-dom';
import { deleteReport, downloadReport, getReport, listReports, regenerateReport } from '@/api/report';
import { runComplianceCheck } from '@/api/compliance';
import { notifyError } from '@/api/http';
import type { ComplianceCheckExecuteResult } from '@/types/compliance';
import type { Report as ReportItem } from '@/types/report';
import type { ExportFileFormat, GenerationStatus, ReportType } from '@/types/common';
import { EXPORT_FORMAT_TEXT, GENERATION_STATUS_COLOR, GENERATION_STATUS_TEXT, REPORT_TYPE_TEXT } from '@/utils/constants';
import { formatDateTime, formatFileSize } from '@/utils/format';
import { saveBlob } from '@/utils/download';
import PageContainer from '@/components/common/PageContainer';
import StatusTag from '@/components/common/StatusTag';
import QueryState from '@/components/common/QueryState';
import TaskIdSelect from '@/components/common/TaskIdSelect';
import ReportChartsPanel from '@/components/ReportCharts/ReportChartsPanel';
import ReportCreateModal from './reports/ReportCreateModal';
import CheckResultList from './reports/CheckResultList';

const { Text } = Typography;

/** RO-02 导出格式 → 图标 */
const FORMAT_ICON: Record<ExportFileFormat, ReactNode> = {
  pdf: <FilePdfOutlined />,
  docx: <FileWordOutlined />,
  xlsx: <FileExcelOutlined />,
};

interface ReportQuery {
  task_id?: string;
  report_type?: string;
  generation_status?: string;
  page: number;
  page_size: number;
}

export default function ReportsPage() {
  const queryClient = useQueryClient();
  const [query, setQuery] = useState<ReportQuery>({ page: 1, page_size: 20 });
  const [createOpen, setCreateOpen] = useState(false);
  const [detailId, setDetailId] = useState<string | null>(null);
  const [checkResult, setCheckResult] = useState<ComplianceCheckExecuteResult | null>(null);

  const listQuery = useQuery({
    queryKey: ['reports', query],
    queryFn: () => listReports({ ...query, report_type: query.report_type as ReportType | undefined, generation_status: query.generation_status as GenerationStatus | undefined }),
  });

  // 详情（生成中时每 2s 轮询 E3）
  const detailQuery = useQuery({
    queryKey: ['report', detailId],
    queryFn: () => getReport(detailId as string),
    enabled: Boolean(detailId),
    refetchInterval: (query) => {
      const data = query.state.data as ReportItem | undefined;
      return data && (data.generation_status === 'pending' || data.generation_status === 'generating')
        ? 2000
        : false;
    },
  });

  const regenerateMutation = useMutation({
    mutationFn: (reportId: string) => regenerateReport(reportId),
    onSuccess: () => {
      message.success('重新生成已提交，历史版本保留');
      queryClient.invalidateQueries({ queryKey: ['reports'] });
      if (detailId) queryClient.invalidateQueries({ queryKey: ['report', detailId] });
    },
    onError: notifyError,
  });

  const deleteMutation = useMutation({
    mutationFn: (reportId: string) => deleteReport(reportId),
    onSuccess: () => {
      message.success('报告已删除');
      queryClient.invalidateQueries({ queryKey: ['reports'] });
    },
    onError: notifyError,
  });

  const checkMutation = useMutation({
    mutationFn: (report: ReportItem) =>
      runComplianceCheck({
        // P1 起 GC-01/02 需携带 task_id 并落库返回 check_id（Q1）
        task_id: report.task_id,
        report_id: report.report_id,
        check_types: ['content', 'signature'],
      }),
    onSuccess: (result) => {
      setCheckResult(result);
      message[result.passed ? 'success' : 'warning'](
        result.passed ? '合规检查通过（GC-01 / GC-02），结果已留存' : '合规检查发现问题，请查看明细',
      );
    },
    onError: notifyError,
  });

  const downloadMutation = useMutation({
    mutationFn: (values: { reportId: string; format: ExportFileFormat }) =>
      downloadReport(values.reportId, values.format),
    onSuccess: (file) => {
      saveBlob(file);
      message.success('报告已开始下载');
    },
    onError: notifyError,
  });

  const columns: ColumnsType<ReportItem> = [
    { title: '报告标题', dataIndex: 'title', key: 'title', ellipsis: true },
    {
      title: '报告类型',
      dataIndex: 'report_type',
      key: 'report_type',
      width: 140,
      render: (value: string) => REPORT_TYPE_TEXT[value as keyof typeof REPORT_TYPE_TEXT] ?? value,
    },
    {
      title: '状态',
      dataIndex: 'generation_status',
      key: 'generation_status',
      width: 100,
      render: (value: string) => (
        <StatusTag value={value} textMap={GENERATION_STATUS_TEXT} colorMap={GENERATION_STATUS_COLOR} />
      ),
    },
    { title: '格式', dataIndex: 'file_format', key: 'file_format', width: 80 },
    { title: '版本', dataIndex: 'version', key: 'version', width: 80, render: (v: number) => `v${v}` },
    { title: '大小', dataIndex: 'file_size', key: 'file_size', width: 100, render: formatFileSize },
    {
      title: '任务',
      dataIndex: 'task_id',
      key: 'task_id',
      width: 140,
      render: (value: string) => <Link to={`/tasks/${value}`}>{value.slice(0, 12)}…</Link>,
    },
    { title: '生成时间', dataIndex: 'generated_at', key: 'generated_at', width: 150, render: (value) => formatDateTime(value) },
    {
      title: '操作',
      key: 'action',
      width: 300,
      render: (_, record) => (
        <Space size={2} wrap>
          <Button type="link" size="small" onClick={() => setDetailId(record.report_id)}>
            详情
          </Button>
          <Dropdown
            menu={{
              items: (['pdf', 'docx', 'xlsx'] as ExportFileFormat[]).map((format) => ({
                key: format,
                icon: FORMAT_ICON[format],
                label: EXPORT_FORMAT_TEXT[format],
                disabled: record.generation_status !== 'generated',
              })),
              onClick: ({ key }) =>
                downloadMutation.mutate({ reportId: record.report_id, format: key as ExportFileFormat }),
            }}
          >
            <Button
              type="link"
              size="small"
              icon={<DownloadOutlined />}
              disabled={record.generation_status !== 'generated'}
            >
              下载
            </Button>
          </Dropdown>
          <Button
            type="link"
            size="small"
            icon={<SafetyCertificateOutlined />}
            onClick={() => checkMutation.mutate(record)}
          >
            合规检查
          </Button>
          <Button
            type="link"
            size="small"
            disabled={record.generation_status === 'generating'}
            onClick={() => regenerateMutation.mutate(record.report_id)}
          >
            重新生成
          </Button>
          <Popconfirm title="确认删除该报告？" onConfirm={() => deleteMutation.mutate(record.report_id)}>
            <Button type="link" size="small" danger>
              删除
            </Button>
          </Popconfirm>
        </Space>
      ),
    },
  ];

  const detail = detailQuery.data;

  return (
    <PageContainer
      title="报告管理"
      description="PDF 报告生成 / 列表 / 下载 / 内容与签名盖章合规检查（RO-01/05/06、GC-01/02）"
      extra={
        <Space size={8}>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>
            生成报告
          </Button>
        </Space>
      }
    >
      <Space size={8} wrap>
        <TaskIdSelect
          value={query.task_id}
          placeholder="按检测任务筛选（可输入委托单位模糊匹配）"
          width={280}
          onChange={(value) => setQuery((prev) => ({ ...prev, task_id: value, page: 1 }))}
        />
        <Select
          placeholder="报告类型"
          allowClear
          style={{ width: 180 }}
          options={Object.entries(REPORT_TYPE_TEXT).map(([value, label]) => ({ value, label }))}
          onChange={(value) => setQuery((prev) => ({ ...prev, report_type: value, page: 1 }))}
        />
        <Select
          placeholder="生成状态"
          allowClear
          style={{ width: 140 }}
          options={Object.entries(GENERATION_STATUS_TEXT).map(([value, label]) => ({ value, label }))}
          onChange={(value) => setQuery((prev) => ({ ...prev, generation_status: value, page: 1 }))}
        />
      </Space>

      <QueryState
        status={listQuery.status}
        error={listQuery.error}
        hasData={Boolean(listQuery.data)}
        isEmpty={(listQuery.data?.items ?? []).length === 0}
        onRetry={() => listQuery.refetch()}
        emptyText="暂无报告"
      >
        <Table<ReportItem>
          rowKey="report_id"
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

      <ReportCreateModal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        onCreated={(reportId) => setDetailId(reportId)}
      />

      <Modal
        title={detail ? `报告详情 · ${detail.title}` : '报告详情'}
        open={Boolean(detailId)}
        onCancel={() => {
          setDetailId(null);
          setCheckResult(null);
        }}
        width={820}
        footer={
          <Space>
            <Dropdown
              menu={{
                items: (['pdf', 'docx', 'xlsx'] as ExportFileFormat[]).map((format) => ({
                  key: format,
                  icon: FORMAT_ICON[format],
                  label: EXPORT_FORMAT_TEXT[format],
                })),
                onClick: ({ key }) =>
                  detail && downloadMutation.mutate({ reportId: detail.report_id, format: key as ExportFileFormat }),
              }}
            >
              <Button
                type="primary"
                icon={<DownloadOutlined />}
                disabled={detail?.generation_status !== 'generated'}
              >
                下载（选择格式）
              </Button>
            </Dropdown>
            <Button onClick={() => setDetailId(null)}>关闭</Button>
          </Space>
        }
      >
        {detail ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <Descriptions
              size="small"
              bordered
              column={2}
              items={[
                { key: 'id', label: 'report_id', children: detail.report_id },
                { key: 'status', label: '生成状态', children: GENERATION_STATUS_TEXT[detail.generation_status] },
                { key: 'type', label: '报告类型', children: REPORT_TYPE_TEXT[detail.report_type] ?? detail.report_type },
                { key: 'format', label: '格式', children: detail.file_format },
                { key: 'version', label: '版本', children: `v${detail.version}${detail.is_latest ? '（最新）' : ''}` },
                { key: 'size', label: '大小', children: formatFileSize(detail.file_size) },
                { key: 'task', label: 'task_id', children: detail.task_id },
                { key: 'template', label: 'template_id', children: detail.template_id ?? '-' },
                { key: 'trace', label: 'trace_id', children: detail.trace_id ?? '-' },
                { key: 'generated', label: '生成时间', children: formatDateTime(detail.generated_at) },
              ]}
            />
            {detail.error_message ? <Alert type="error" showIcon message={detail.error_message} /> : null}
            {detail.generation_status === 'generating' ? (
              <Alert type="info" showIcon message="报告生成中，页面每 2 秒自动刷新状态…" />
            ) : null}

            {detail.compliance ? (
              <Alert
                type={detail.compliance.content_ok && detail.compliance.signature_ok ? 'success' : 'warning'}
                showIcon
                message="上次合规检查结果"
                description={
                  <Space size={6} wrap>
                    <Tag bordered={false} color={detail.compliance.content_ok ? 'green' : 'red'}>
                      GC-01 内容检查 {detail.compliance.content_ok ? '通过' : '未通过'}
                    </Tag>
                    <Tag bordered={false} color={detail.compliance.signature_ok ? 'green' : 'red'}>
                      GC-02 签名盖章 {detail.compliance.signature_ok ? '通过' : '未通过'}
                    </Tag>
                    {detail.compliance.issues.length > 0 ? (
                      <Text type="secondary">{detail.compliance.issues.length} 个问题</Text>
                    ) : null}
                  </Space>
                }
              />
            ) : null}

            {checkResult ? <CheckResultList result={checkResult} /> : null}

            {detail.generation_status === 'generated' ? (
              <ReportChartsPanel reportId={detail.report_id} />
            ) : null}
          </div>
        ) : null}
      </Modal>
    </PageContainer>
  );
}
