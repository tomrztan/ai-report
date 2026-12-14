/** 系统日志（SYS-03~07）：Agent / LLM / 审核 / 任务操作 四个 Tab，支持 trace_id 联查、日期区间、分页 */
import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  Alert,
  Button,
  Col,
  DatePicker,
  Descriptions,
  Input,
  Modal,
  Row,
  Segmented,
  Select,
  Space,
  Table,
  Tag,
  Typography,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import type { Dayjs } from 'dayjs';
import { ReloadOutlined } from '@ant-design/icons';
import {
  getAgentLog,
  listAgentLogs,
  listAuditLogs,
  listLlmLogs,
  listTaskLogs,
  suggestResultIds,
  suggestSessionIds,
  suggestTraceIds,
} from '@/api/log';
import type {
  AgentLog,
  AgentLogDetail,
  AgentLogQuery,
  AuditLog,
  AuditLogQuery,
  LlmLog,
  LlmLogQuery,
  TaskLog,
  TaskLogQuery,
} from '@/types/log';
import { formatDateTime, formatDuration } from '@/utils/format';
import IdSelect from '@/components/common/IdSelect';
import TaskIdSelect from '@/components/common/TaskIdSelect';
import PageContainer from '@/components/common/PageContainer';
import QueryState from '@/components/common/QueryState';
import styles from './LogsPage.module.css';

const { Text } = Typography;
const { RangePicker } = DatePicker;

type LogTab = 'agent' | 'llm' | 'audit' | 'tasks';

/** 通用筛选条件 */
interface CommonFilter {
  trace_id?: string;
  start_date?: string;
  end_date?: string;
  page: number;
  page_size: number;
}

export default function LogsPage() {
  const [tab, setTab] = useState<LogTab>('agent');
  const [traceId, setTraceId] = useState('');
  const [range, setRange] = useState<[Dayjs | null, Dayjs | null] | null>(null);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  /** 各 Tab 专属筛选 */
  const [agentFilter, setAgentFilter] = useState<Partial<AgentLogQuery>>({});
  const [llmFilter, setLlmFilter] = useState<Partial<LlmLogQuery>>({});
  const [auditFilter, setAuditFilter] = useState<Partial<AuditLogQuery>>({});
  const [taskFilter, setTaskFilter] = useState<Partial<TaskLogQuery>>({});
  const [detailId, setDetailId] = useState<string | null>(null);

  const common: CommonFilter = {
    trace_id: traceId.trim() || undefined,
    start_date: range?.[0]?.format('YYYY-MM-DD') || undefined,
    end_date: range?.[1]?.format('YYYY-MM-DD') || undefined,
    page,
    page_size: pageSize,
  };

  const agentQuery = useQuery({
    queryKey: ['logs', 'agent', { ...common, ...agentFilter }],
    queryFn: () => listAgentLogs({ ...common, ...agentFilter } as AgentLogQuery),
    enabled: tab === 'agent',
    throwOnError: false,
  });

  const llmQuery = useQuery({
    queryKey: ['logs', 'llm', { ...common, ...llmFilter }],
    queryFn: () => listLlmLogs({ ...common, ...llmFilter } as LlmLogQuery),
    enabled: tab === 'llm',
    throwOnError: false,
  });

  const auditQuery = useQuery({
    queryKey: ['logs', 'audit', { ...common, ...auditFilter }],
    queryFn: () => listAuditLogs({ ...common, ...auditFilter } as AuditLogQuery),
    enabled: tab === 'audit',
    throwOnError: false,
  });

  const taskQuery = useQuery({
    queryKey: ['logs', 'tasks', { ...common, ...taskFilter }],
    queryFn: () => listTaskLogs({ ...common, ...taskFilter } as TaskLogQuery),
    enabled: tab === 'tasks',
    throwOnError: false,
  });

  const detailQuery = useQuery({
    queryKey: ['logs', 'agent-detail', detailId],
    queryFn: () => getAgentLog(detailId as string),
    enabled: Boolean(detailId),
  });

  const activeQuery =
    tab === 'agent' ? agentQuery : tab === 'llm' ? llmQuery : tab === 'audit' ? auditQuery : taskQuery;
  const activeData = activeQuery.data;

  const agentColumns: ColumnsType<AgentLog> = [
    { title: 'log_id', dataIndex: 'log_id', key: 'log_id', width: 220, ellipsis: true },
    { title: 'agent_type', dataIndex: 'agent_type', key: 'agent_type', width: 150 },
    { title: 'operation', dataIndex: 'operation', key: 'operation', width: 160 },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 100,
      render: (value: string) => (
        <Tag bordered={false} color={value === 'success' || value === 'ok' ? 'green' : value === 'failed' ? 'red' : 'default'}>
          {value}
        </Tag>
      ),
    },
    { title: '耗时', dataIndex: 'duration_ms', key: 'duration_ms', width: 90, render: formatDuration },
    {
      title: 'trace_id',
      dataIndex: 'trace_id',
      key: 'trace_id',
      width: 200,
      render: (value: string | null) => (value ? <Tag bordered={false}>{value.slice(0, 12)}…</Tag> : '-'),
    },
    { title: '时间', dataIndex: 'created_at', key: 'created_at', width: 150, render: (value) => formatDateTime(value) },
    {
      title: '操作',
      key: 'action',
      width: 80,
      render: (_, record) => (
        <Button type="link" size="small" onClick={() => setDetailId(record.log_id)}>
          详情
        </Button>
      ),
    },
  ];

  const llmColumns: ColumnsType<LlmLog> = [
    { title: 'model', dataIndex: 'model', key: 'model', width: 140 },
    { title: 'endpoint', dataIndex: 'endpoint', key: 'endpoint', ellipsis: true },
    { title: '耗时', dataIndex: 'duration_ms', key: 'duration_ms', width: 90, render: formatDuration },
    {
      title: 'token 用量',
      dataIndex: 'token_usage',
      key: 'token_usage',
      width: 160,
      render: (value: Record<string, number> | null) =>
        value
          ? Object.entries(value)
              .map(([key, num]) => `${key}=${num}`)
              .join(' / ')
          : '-',
    },
    {
      title: '业务结果',
      dataIndex: 'biz_success',
      key: 'biz_success',
      width: 100,
      render: (value: boolean) => (
        <Tag bordered={false} color={value ? 'green' : 'red'}>
          {value ? '成功' : '失败'}
        </Tag>
      ),
    },
    {
      title: '错误码',
      dataIndex: 'error_code',
      key: 'error_code',
      width: 90,
      render: (value: number | null) => value ?? '-',
    },
    { title: '重试序号', dataIndex: 'retry_seq', key: 'retry_seq', width: 90 },
    {
      title: 'trace_id',
      dataIndex: 'trace_id',
      key: 'trace_id',
      width: 180,
      render: (value: string | null) => (value ? <Tag bordered={false}>{value.slice(0, 12)}…</Tag> : '-'),
    },
    { title: '时间', dataIndex: 'created_at', key: 'created_at', width: 150, render: (value) => formatDateTime(value) },
  ];

  const auditColumns: ColumnsType<AuditLog> = [
    { title: 'log_id', dataIndex: 'log_id', key: 'log_id', width: 220, ellipsis: true },
    { title: 'audit_id', dataIndex: 'audit_id', key: 'audit_id', width: 200, ellipsis: true, render: (v: string | null) => v ?? '-' },
    { title: 'operation', dataIndex: 'operation', key: 'operation', width: 140 },
    { title: 'trigger', dataIndex: 'trigger_type', key: 'trigger_type', width: 110, render: (v: string | null) => v ?? '-' },
    {
      title: '结果',
      dataIndex: 'result',
      key: 'result',
      width: 110,
      render: (value: string) => (
        <Tag bordered={false} color={value === 'approve' || value === 'approved' ? 'green' : value === 'reject' ? 'red' : 'default'}>
          {value}
        </Tag>
      ),
    },
    { title: '操作人', dataIndex: 'operator_id', key: 'operator_id', width: 140, render: (v: string | null) => v ?? '-' },
    {
      title: 'trace_id',
      dataIndex: 'trace_id',
      key: 'trace_id',
      width: 180,
      render: (value: string | null) => (value ? <Tag bordered={false}>{value.slice(0, 12)}…</Tag> : '-'),
    },
    { title: '时间', dataIndex: 'created_at', key: 'created_at', width: 150, render: (value) => formatDateTime(value) },
  ];

  const taskColumns: ColumnsType<TaskLog> = [
    { title: 'log_id', dataIndex: 'log_id', key: 'log_id', width: 220, ellipsis: true },
    { title: 'bill_no', dataIndex: 'bill_no', key: 'bill_no', width: 160, render: (v: string | null) => v ?? '-' },
    { title: 'operation', dataIndex: 'operation', key: 'operation', width: 160 },
    { title: '操作人', dataIndex: 'operator_id', key: 'operator_id', width: 140, render: (v: string | null) => v ?? '-' },
    { title: '明细', dataIndex: 'detail', key: 'detail', ellipsis: true, render: (v: string | null) => v ?? '-' },
    {
      title: 'trace_id',
      dataIndex: 'trace_id',
      key: 'trace_id',
      width: 180,
      render: (value: string | null) => (value ? <Tag bordered={false}>{value.slice(0, 12)}…</Tag> : '-'),
    },
    { title: '时间', dataIndex: 'created_at', key: 'created_at', width: 150, render: (value) => formatDateTime(value) },
  ];

  const columns =
    tab === 'agent' ? agentColumns : tab === 'llm' ? llmColumns : tab === 'audit' ? auditColumns : taskColumns;

  return (
    <PageContainer
      title="系统日志"
      description="Agent 调用 / LLM 调用 / 审核 / 任务操作日志，支持 trace_id 全链路联查（SYS-03~07，保留 90 天）"
      extra={
        <Button icon={<ReloadOutlined />} onClick={() => activeQuery.refetch()}>
          刷新
        </Button>
      }
    >
      <Space size={12} wrap>
        <Segmented
          value={tab}
          onChange={(value) => {
            setTab(value as LogTab);
            setPage(1);
          }}
          options={[
            { label: 'Agent 调用日志', value: 'agent' },
            { label: 'LLM 调用日志', value: 'llm' },
            { label: '审核日志', value: 'audit' },
            { label: '任务操作日志', value: 'tasks' },
          ]}
        />
      </Space>

      <div className={styles.filterBar}>
        <Space size={8} wrap>
          <IdSelect
            placeholder="trace_id 全链路联查（可输入模糊匹配）"
            value={traceId || undefined}
            loadOptions={async (keyword) =>
              (await suggestTraceIds(keyword)).map((id) => ({ value: id, label: id }))
            }
            onChange={(value) => {
              setTraceId(value ?? '');
              setPage(1);
            }}
            width={300}
          />
          <RangePicker
            onChange={(value) => {
              setRange(value as [Dayjs | null, Dayjs | null] | null);
              setPage(1);
            }}
          />
          {tab === 'agent' ? (
            <>
              <IdSelect
                placeholder="session_id（可输入模糊匹配）"
                value={agentFilter.session_id}
                loadOptions={async (keyword) =>
                  (await suggestSessionIds(keyword)).map((id) => ({ value: id, label: id }))
                }
                onChange={(value) => {
                  setAgentFilter((prev) => ({ ...prev, session_id: value }));
                  setPage(1);
                }}
                width={240}
              />
              <Select
                placeholder="agent_type"
                allowClear
                style={{ width: 170 }}
                options={['form_filler', 'report_generator', 'auditor', 'knowledge_retriever', 'team_leader'].map(
                  (value) => ({ value, label: value }),
                )}
                onChange={(value) => {
                  setAgentFilter((prev) => ({ ...prev, agent_type: value }));
                  setPage(1);
                }}
              />
              <Select
                placeholder="status"
                allowClear
                style={{ width: 130 }}
                options={['success', 'failed', 'running'].map((value) => ({ value, label: value }))}
                onChange={(value) => {
                  setAgentFilter((prev) => ({ ...prev, status: value }));
                  setPage(1);
                }}
              />
            </>
          ) : null}
          {tab === 'llm' ? (
            <>
              <Input.Search
                placeholder="model"
                allowClear
                style={{ width: 160 }}
                onSearch={(value) => {
                  setLlmFilter((prev) => ({ ...prev, model: value.trim() || undefined }));
                  setPage(1);
                }}
              />
              <Select
                placeholder="业务结果"
                allowClear
                style={{ width: 130 }}
                options={[
                  { value: true, label: '成功' },
                  { value: false, label: '失败' },
                ]}
                onChange={(value) => {
                  setLlmFilter((prev) => ({ ...prev, biz_success: value }));
                  setPage(1);
                }}
              />
            </>
          ) : null}
          {tab === 'audit' ? (
            <IdSelect
              placeholder="audit_id / result_id（可输入模糊匹配）"
              value={auditFilter.audit_id}
              loadOptions={async (keyword) =>
                (await suggestResultIds(keyword)).map((id) => ({ value: id, label: id }))
              }
              onChange={(value) => {
                setAuditFilter((prev) => ({ ...prev, audit_id: value }));
                setPage(1);
              }}
              width={260}
            />
          ) : null}
          {tab === 'tasks' ? (
            <TaskIdSelect
              value={taskFilter.task_id}
              placeholder="按检测任务筛选（可输入委托单位模糊匹配）"
              width={280}
              onChange={(value) => {
                setTaskFilter((prev) => ({ ...prev, task_id: value }));
                setPage(1);
              }}
            />
          ) : null}
        </Space>
      </div>

      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 12 }}
        message="LLM 日志请求已脱敏、响应已截断（质量红线）；日志按 API_LOG_RETENTION_DAYS=90 清理"
      />

      <Row gutter={12}>
        <Col span={24}>
          <QueryState
            status={activeQuery.status}
            error={activeQuery.error}
            hasData={Boolean(activeData)}
            isEmpty={(activeData?.items ?? []).length === 0}
            onRetry={() => activeQuery.refetch()}
            emptyText="暂无日志记录"
          >
            <Table<AgentLog & LlmLog & AuditLog & TaskLog>
              rowKey="log_id"
              size="middle"
              columns={columns as ColumnsType<AgentLog & LlmLog & AuditLog & TaskLog>}
              dataSource={(activeData?.items ?? []) as Array<AgentLog & LlmLog & AuditLog & TaskLog>}
              loading={activeQuery.isFetching}
              scroll={{ x: 'max-content' }}
              pagination={{
                current: activeData?.page ?? page,
                pageSize: activeData?.page_size ?? pageSize,
                total: activeData?.total ?? 0,
                showSizeChanger: true,
                showTotal: (total) => <Text type="secondary">共 {total} 条</Text>,
                onChange: (nextPage, nextSize) => {
                  setPage(nextPage);
                  setPageSize(nextSize);
                },
              }}
            />
          </QueryState>
        </Col>
      </Row>

      <Modal
        title="Agent 调用详情（请求/响应已脱敏）"
        open={Boolean(detailId)}
        onCancel={() => setDetailId(null)}
        footer={null}
        width={820}
      >
        {detailQuery.data ? (
          <AgentLogDetailBody detail={detailQuery.data} />
        ) : (
          <Text type="secondary">加载中…</Text>
        )}
      </Modal>
    </PageContainer>
  );
}

function AgentLogDetailBody({ detail }: { detail: AgentLogDetail }) {
  return (
    <Descriptions
      size="small"
      bordered
      column={2}
      items={[
        { key: 'id', label: 'log_id', children: detail.log_id },
        { key: 'session', label: 'session_id', children: detail.session_id ?? '-' },
        { key: 'type', label: 'agent_type', children: detail.agent_type },
        { key: 'op', label: 'operation', children: detail.operation },
        { key: 'status', label: 'status', children: detail.status },
        { key: 'duration', label: '耗时', children: formatDuration(detail.duration_ms) },
        { key: 'trace', label: 'trace_id', children: detail.trace_id ?? '-', span: 2 },
        { key: 'time', label: '时间', children: formatDateTime(detail.created_at), span: 2 },
        {
          key: 'req',
          label: 'request_payload',
          children: (
            <pre className={styles.pre}>
              {typeof detail.request_payload === 'string'
                ? detail.request_payload
                : JSON.stringify(detail.request_payload, null, 2)}
            </pre>
          ),
          span: 2,
        },
        {
          key: 'resp',
          label: 'response_payload（截断）',
          children: (
            <pre className={styles.pre}>
              {typeof detail.response_payload === 'string'
                ? detail.response_payload
                : JSON.stringify(detail.response_payload, null, 2)}
            </pre>
          ),
          span: 2,
        },
        { key: 'error', label: 'error_message', children: detail.error_message ?? '-', span: 2 },
      ]}
    />
  );
}
