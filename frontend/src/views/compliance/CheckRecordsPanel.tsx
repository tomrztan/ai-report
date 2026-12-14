/** 合规检查记录面板（GC-01/02/03）：发起检查 / 记录列表 / 逐项明细抽屉 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Alert,
  Button,
  Drawer,
  Form,
  Modal,
  Progress,
  Select,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { ReloadOutlined, SafetyCertificateOutlined } from '@ant-design/icons';
import { Link } from 'react-router-dom';
import IdSelect from '@/components/common/IdSelect';
import TaskIdSelect from '@/components/common/TaskIdSelect';
import { suggestTraceIds } from '@/api/log';
import { listReports } from '@/api/report';
import {
  getComplianceCheck,
  listComplianceChecks,
  runComplianceCheck,
} from '@/api/compliance';
import { notifyError } from '@/api/http';
import type {
  ComplianceArchiveItem,
  ComplianceCheckExecuteResult,
  ComplianceCheckListQuery,
  ComplianceCheckRecord,
} from '@/types/compliance';
import type { ComplianceCheckType } from '@/types/common';
import { COMPLIANCE_CHECK_TYPE_COLOR, COMPLIANCE_CHECK_TYPE_TEXT, GENERATION_STATUS_TEXT } from '@/utils/constants';
import { formatDateTime } from '@/utils/format';
import QueryState from '@/components/common/QueryState';
import StatusTag from '@/components/common/StatusTag';

const { Text } = Typography;

/** issue 结构在 content / archive 两类间字段不同，生成稳定 key */
function issueKey(issue: { item_code?: string; field?: string }): string {
  return issue.item_code ?? issue.field ?? 'issue';
}

export default function CheckRecordsPanel() {
  const queryClient = useQueryClient();
  const [query, setQuery] = useState<ComplianceCheckListQuery>({ page: 1, page_size: 20 });
  const [runOpen, setRunOpen] = useState(false);
  const [detailId, setDetailId] = useState<string | null>(null);
  const [lastResult, setLastResult] = useState<ComplianceCheckExecuteResult | null>(null);
  const [form] = Form.useForm<{
    task_id: string;
    report_id?: string;
    check_types: ComplianceCheckType[];
  }>();
  // 报告候选随所选检测任务联动（GC-01/02 的 report_id 检查依据）
  const watchedTaskId = Form.useWatch('task_id', form);
  const reportOptionsQuery = useQuery({
    queryKey: ['compliance-report-options', watchedTaskId ?? ''],
    queryFn: () => listReports({ task_id: watchedTaskId, page: 1, page_size: 50 }),
    enabled: runOpen,
    staleTime: 30_000,
  });

  const listQuery = useQuery({
    queryKey: ['compliance-checks', query],
    queryFn: () => listComplianceChecks(query),
  });

  const detailQuery = useQuery({
    queryKey: ['compliance-check', detailId],
    queryFn: () => getComplianceCheck(detailId as string),
    enabled: Boolean(detailId),
  });

  const runMutation = useMutation({
    mutationFn: runComplianceCheck,
    onSuccess: (result) => {
      setLastResult(result);
      setRunOpen(false);
      form.resetFields();
      message[result.passed ? 'success' : 'warning'](
        `检查完成：${result.items.length} 类检查，整体${result.passed ? '通过' : '存在问题'}`,
      );
      queryClient.invalidateQueries({ queryKey: ['compliance-checks'] });
    },
    onError: notifyError,
  });

  const columns: ColumnsType<ComplianceCheckRecord> = [
    { title: 'check_id', dataIndex: 'check_id', key: 'check_id', width: 200, ellipsis: true },
    {
      title: '检查类型',
      dataIndex: 'check_type',
      key: 'check_type',
      width: 170,
      render: (value: ComplianceCheckType) => (
        <StatusTag value={value} textMap={COMPLIANCE_CHECK_TYPE_TEXT} colorMap={COMPLIANCE_CHECK_TYPE_COLOR} />
      ),
    },
    { title: '规则', dataIndex: 'rule_no', key: 'rule_no', width: 110, render: (v: string | null) => v || '-' },
    {
      title: '结论',
      dataIndex: 'passed',
      key: 'passed',
      width: 90,
      render: (value: boolean) => (
        <Tag bordered={false} color={value ? 'green' : 'red'}>{value ? '通过' : '未通过'}</Tag>
      ),
    },
    {
      title: '完成率',
      dataIndex: 'complete_ratio',
      key: 'complete_ratio',
      width: 170,
      render: (value: number | null, record) =>
        value === null || value === undefined ? (
          '-'
        ) : (
          <Progress
            percent={Math.round(value * 100)}
            size="small"
            status={record.passed ? 'success' : 'exception'}
          />
        ),
    },
    {
      title: '检测任务',
      dataIndex: 'task_id',
      key: 'task_id',
      width: 150,
      render: (value: string) => <Link to={`/tasks/${value}`}>{value.slice(0, 12)}…</Link>,
    },
    { title: '检查时间', dataIndex: 'checked_at', key: 'checked_at', width: 150, render: (value) => formatDateTime(value) },
    {
      title: 'trace_id',
      dataIndex: 'trace_id',
      key: 'trace_id',
      width: 150,
      ellipsis: true,
      render: (v: string | null) => v || '-',
    },
    {
      title: '操作',
      key: 'action',
      width: 90,
      render: (_, record) => (
        <Button type="link" size="small" onClick={() => setDetailId(record.check_id)}>
          明细
        </Button>
      ),
    },
  ];

  const detail = detailQuery.data;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <Space size={8} wrap>
        <TaskIdSelect
          value={query.task_id}
          onChange={(value) => setQuery((prev) => ({ ...prev, task_id: value, page: 1 }))}
          width={280}
        />
        <Select
          placeholder="检查类型"
          allowClear
          style={{ width: 200 }}
          options={Object.entries(COMPLIANCE_CHECK_TYPE_TEXT).map(([value, label]) => ({ value, label }))}
          onChange={(value) => setQuery((prev) => ({ ...prev, check_type: value, page: 1 }))}
        />
        <Select
          placeholder="结论"
          allowClear
          style={{ width: 120 }}
          options={[
            { value: 'true', label: '通过' },
            { value: 'false', label: '未通过' },
          ]}
          onChange={(value) =>
            setQuery((prev) => ({ ...prev, passed: value === undefined ? undefined : value === 'true', page: 1 }))
          }
        />
        <IdSelect
          placeholder="按 trace_id 联查（可输入模糊匹配）"
          loadOptions={async (keyword) => (await suggestTraceIds(keyword)).map((id) => ({ value: id, label: id }))}
          onChange={(value) => setQuery((prev) => ({ ...prev, trace_id: value, page: 1 }))}
          width={260}
        />
        <Button icon={<ReloadOutlined />} onClick={() => listQuery.refetch()} />
        <Button type="primary" icon={<SafetyCertificateOutlined />} onClick={() => setRunOpen(true)}>
          发起检查
        </Button>
      </Space>

      {lastResult && !lastResult.passed ? (
        <Alert
          type="warning"
          showIcon
          message={`最近一次检查发现 ${lastResult.items.reduce((sum, item) => sum + item.issues.length, 0)} 个问题`}
          description={lastResult.items
            .flatMap((item) => item.issues.map((issue) => `${issue.item_code ?? issue.field ?? '-'}：${issue.message}`))
            .slice(0, 5)
            .join('；')}
        />
      ) : null}

      <QueryState
        status={listQuery.status}
        error={listQuery.error}
        hasData={Boolean(listQuery.data)}
        isEmpty={(listQuery.data?.items ?? []).length === 0}
        onRetry={() => listQuery.refetch()}
        emptyText="暂无检查记录"
      >
        <Table<ComplianceCheckRecord>
          rowKey="check_id"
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
        title="发起合规检查（GC-01/02/03）"
        open={runOpen}
        onCancel={() => setRunOpen(false)}
        onOk={() => form.submit()}
        confirmLoading={runMutation.isPending}
        okText="执行检查"
        cancelText="取消"
        destroyOnClose
      >
        <Form
          form={form}
          layout="vertical"
          initialValues={{ check_types: ['content', 'signature'] }}
          onFinish={(values) =>
            runMutation.mutate({
              task_id: values.task_id,
              report_id: values.report_id || undefined,
              check_types: values.check_types,
            })
          }
        >
          <Form.Item name="task_id" label="检测任务" rules={[{ required: true, message: '请选择检测任务' }]}>
            <TaskIdSelect width="100%" placeholder="选择检测任务（可输入委托单位/任务编号模糊匹配）" />
          </Form.Item>
          <Form.Item
            name="report_id"
            label="报告（content / signature 检查必填其一）"
            extra="archive 检查依据归档清单自动比对资料与模板产物；清单无启用项返回 42203"
          >
            <IdSelect
              width="100%"
              placeholder="选择报告（随检测任务联动，可留空）"
              options={(reportOptionsQuery.data?.items ?? []).map((report) => ({
                value: report.report_id,
                label: `${report.title || report.report_type}（${
                  GENERATION_STATUS_TEXT[report.generation_status] ?? report.generation_status
                }｜v${report.version}）`,
              }))}
            />
          </Form.Item>
          <Form.Item
            name="check_types"
            label="检查类型（多选）"
            rules={[{ required: true, message: '请至少选择一类检查' }]}
          >
            <Select
              mode="multiple"
              options={Object.entries(COMPLIANCE_CHECK_TYPE_TEXT).map(([value, label]) => ({ value, label }))}
            />
          </Form.Item>
        </Form>
      </Modal>

      <Drawer
        title={detail ? `检查明细 · ${COMPLIANCE_CHECK_TYPE_TEXT[detail.check_type]}` : '检查明细'}
        placement="right"
        width={720}
        open={Boolean(detailId)}
        onClose={() => setDetailId(null)}
        styles={{ body: { padding: 16 } }}
        destroyOnClose
      >
        {detail ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <Alert
              type={detail.passed ? 'success' : 'error'}
              showIcon
              message={detail.passed ? '检查通过' : '检查未通过'}
              description={`共 ${detail.total_items ?? 0} 项，通过 ${detail.passed_items ?? 0} 项，完成率 ${
                detail.complete_ratio === null || detail.complete_ratio === undefined
                  ? '-'
                  : `${Math.round(detail.complete_ratio * 100)}%`
              }`}
            />
            {detail.result.length > 0 ? (
              <Table<ComplianceArchiveItem>
                rowKey="item_code"
                size="small"
                pagination={false}
                dataSource={detail.result}
                columns={[
                  { title: '编号', dataIndex: 'item_code', key: 'item_code', width: 100 },
                  { title: '资料名称', dataIndex: 'item_name', key: 'item_name', ellipsis: true },
                  {
                    title: '必备',
                    dataIndex: 'required',
                    key: 'required',
                    width: 80,
                    render: (value: boolean) =>
                      value ? <Tag bordered={false} color="red">必备</Tag> : <Tag bordered={false}>选配</Tag>,
                  },
                  {
                    title: '状态',
                    dataIndex: 'present',
                    key: 'present',
                    width: 120,
                    render: (value: boolean | null) =>
                      value === null ? (
                        <Tag bordered={false} color="gold">待人工确认</Tag>
                      ) : value ? (
                        <Tag bordered={false} color="green">已具备</Tag>
                      ) : (
                        <Tag bordered={false} color="red">缺失</Tag>
                      ),
                  },
                  { title: '备注', dataIndex: 'remark', key: 'remark', ellipsis: true, render: (v: string) => v || '-' },
                ]}
              />
            ) : null}
            {detail.issues.map((issue, index) => (
              <Alert
                key={`${issueKey(issue)}_${index}`}
                type={issue.severity === 'error' ? 'error' : 'warning'}
                showIcon
                message={`${issue.item_code ?? issue.field ?? '检查项'}：${issue.message}`}
              />
            ))}
          </div>
        ) : null}
      </Drawer>
    </div>
  );
}
