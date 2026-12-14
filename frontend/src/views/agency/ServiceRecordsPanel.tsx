/** 技术服务记录面板（SP-03）：登记 / 归档时限倒计时 / 逾期标识 / 归档登记 / 删除 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Alert,
  Button,
  DatePicker,
  Descriptions,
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
import type { ColumnsType } from 'antd/es/table';
import type { Dayjs } from 'dayjs';
import {
  AuditOutlined,
  DeleteOutlined,
  PlusOutlined,
  ReloadOutlined,
  SafetyCertificateOutlined,
} from '@ant-design/icons';
import {
  createServiceRecord,
  deleteServiceRecord,
  listServiceRecords,
  updateServiceRecord,
} from '@/api/agency';
import { ApiErrorCode } from '@/types/common';
import { notifyError, resolveErrorCode } from '@/api/http';
import type {
  ServiceRecord,
  ServiceRecordListQuery,
} from '@/types/agency';
import type { ArchiveStatus, ServiceType } from '@/types/common';
import { ARCHIVE_STATUS_COLOR, ARCHIVE_STATUS_TEXT, SERVICE_TYPE_TEXT } from '@/utils/constants';
import QueryState from '@/components/common/QueryState';
import StatusTag from '@/components/common/StatusTag';
import { isAgencyAdmin } from '@/utils/permissions';

const { Text, Paragraph } = Typography;

export default function ServiceRecordsPanel() {
  const queryClient = useQueryClient();
  const isAdmin = isAgencyAdmin();
  const [query, setQuery] = useState<ServiceRecordListQuery>({ page: 1, page_size: 20 });
  const [createOpen, setCreateOpen] = useState(false);
  const [archiveTarget, setArchiveTarget] = useState<ServiceRecord | null>(null);
  const [form] = Form.useForm<{
    service_type: ServiceType;
    client_name: string;
    task_id?: string;
    service_date?: Dayjs;
    report_issued_at?: Dayjs;
    archive_location?: string;
    materials_count?: number;
  }>();

  const listQuery = useQuery({
    queryKey: ['service-records', query],
    queryFn: () => listServiceRecords(query),
  });

  const createMutation = useMutation({
    mutationFn: createServiceRecord,
    onSuccess: (result) => {
      message.success(
        `服务记录已登记：${result.service_no}，归档期限 ${result.archive_deadline ?? '待报告签发后回填'}（${result.workdays_limit} 个工作日）`,
      );
      setCreateOpen(false);
      form.resetFields();
      queryClient.invalidateQueries({ queryKey: ['service-records'] });
    },
    onError: notifyError,
  });

  const archiveMutation = useMutation({
    mutationFn: (record: ServiceRecord) =>
      updateServiceRecord(record.record_id, {
        archive_status: 'archived',
        archived_at: new Date().toISOString().slice(0, 10),
      }),
    onSuccess: (_, record) => {
      message.success(`已登记归档：${record.service_no}`);
      setArchiveTarget(null);
      queryClient.invalidateQueries({ queryKey: ['service-records'] });
    },
    onError: (error) => {
      // 40903：机构资质未通过核验或已过期；40901：archive_status 非法流转
      if (resolveErrorCode(error) === ApiErrorCode.CREDENTIAL_INVALID) {
        message.error('归档登记被阻断（40903）：机构资质未通过核验或已过期，请先在「机构资质」完成核验');
      } else if (resolveErrorCode(error) === ApiErrorCode.STATE_CONFLICT) {
        message.error('归档登记失败（40901）：仅允许待归档 → 已归档的状态流转');
      } else {
        notifyError(error);
      }
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (recordId: string) => deleteServiceRecord(recordId),
    onSuccess: () => {
      message.success('服务记录已删除');
      queryClient.invalidateQueries({ queryKey: ['service-records'] });
    },
    onError: notifyError,
  });

  const columns: ColumnsType<ServiceRecord> = [
    { title: '服务编号', dataIndex: 'service_no', key: 'service_no', width: 160 },
    {
      title: '服务类型',
      dataIndex: 'service_type',
      key: 'service_type',
      width: 110,
      render: (value: ServiceType) => <Tag bordered={false} color="cyan">{SERVICE_TYPE_TEXT[value] ?? value}</Tag>,
    },
    { title: '委托单位', dataIndex: 'client_name', key: 'client_name', ellipsis: true },
    { title: '服务日期', dataIndex: 'service_date', key: 'service_date', width: 120, render: (v: string | null) => v || '-' },
    { title: '报告签发', dataIndex: 'report_issued_at', key: 'report_issued_at', width: 120, render: (v: string | null) => v || '-' },
    {
      title: '归档期限',
      dataIndex: 'archive_deadline',
      key: 'archive_deadline',
      width: 150,
      render: (value: string | null, record) => {
        if (!value) return '-';
        const overdue = record.days_remaining !== null && record.days_remaining < 0;
        return (
          <Text type={overdue ? 'danger' : undefined} strong={overdue}>
            {value}
            {record.days_remaining !== null ? `（剩余 ${record.days_remaining} 天）` : ''}
          </Text>
        );
      },
    },
    {
      title: '归档状态',
      dataIndex: 'archive_status',
      key: 'archive_status',
      width: 130,
      render: (value: ArchiveStatus, record) => (
        <Space size={4} wrap>
          <StatusTag value={value} textMap={ARCHIVE_STATUS_TEXT} colorMap={ARCHIVE_STATUS_COLOR} />
          {record.overdue_days !== null && record.overdue_days !== undefined ? (
            <Tag bordered={false} color="red">逾期 {record.overdue_days} 天</Tag>
          ) : null}
        </Space>
      ),
    },
    {
      title: '操作',
      key: 'action',
      width: 180,
      render: (_, record) => (
        <Space size={2} wrap>
          {record.archive_status === 'pending_archiving' ? (
            <Button
              type="link"
              size="small"
              icon={<AuditOutlined />}
              disabled={!isAdmin}
              onClick={() => setArchiveTarget(record)}
            >
              归档登记
            </Button>
          ) : null}
          <Popconfirm title="确认删除该服务记录？" onConfirm={() => deleteMutation.mutate(record.record_id)}>
            <Button type="link" size="small" danger icon={<DeleteOutlined />} disabled={!isAdmin} />
          </Popconfirm>
        </Space>
      ),
    },
  ];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <Space size={8} wrap>
        <Input.Search
          placeholder="委托单位（模糊）"
          allowClear
          style={{ width: 200 }}
          onSearch={(value) => setQuery((prev) => ({ ...prev, client_name: value.trim() || undefined, page: 1 }))}
        />
        <Select
          placeholder="归档状态"
          allowClear
          style={{ width: 140 }}
          options={Object.entries(ARCHIVE_STATUS_TEXT).map(([value, label]) => ({ value, label }))}
          onChange={(value) => setQuery((prev) => ({ ...prev, archive_status: value, page: 1 }))}
        />
        <Button
          icon={<SafetyCertificateOutlined />}
          onClick={() => setQuery((prev) => ({ ...prev, overdue_only: !prev.overdue_only, page: 1 }))}
        >
          {query.overdue_only ? '显示全部' : '仅看逾期'}
        </Button>
        <Button icon={<ReloadOutlined />} onClick={() => listQuery.refetch()} />
        <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>
          登记服务记录
        </Button>
      </Space>

      <QueryState
        status={listQuery.status}
        error={listQuery.error}
        hasData={Boolean(listQuery.data)}
        isEmpty={(listQuery.data?.items ?? []).length === 0}
        onRetry={() => listQuery.refetch()}
        emptyText="暂无技术服务记录"
      >
        <Table<ServiceRecord>
          rowKey="record_id"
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
        title="登记技术服务记录（SP-03）"
        open={createOpen}
        onCancel={() => setCreateOpen(false)}
        onOk={() => form.submit()}
        confirmLoading={createMutation.isPending}
        okText="登记"
        cancelText="取消"
        destroyOnClose
      >
        <Paragraph type="secondary" style={{ fontSize: 12 }}>
          归档期限 = 报告签发日 + 20 个工作日（跳过周末与节假日配置）；报告未签发时留空，签发后由更新接口回填。
        </Paragraph>
        <Form
          form={form}
          layout="vertical"
          onFinish={(values) =>
            createMutation.mutate({
              service_type: values.service_type,
              client_name: values.client_name,
              task_id: values.task_id || undefined,
              service_date: values.service_date?.format('YYYY-MM-DD'),
              report_issued_at: values.report_issued_at?.format('YYYY-MM-DD'),
              archive_location: values.archive_location || undefined,
              materials_count:
                values.materials_count === undefined || values.materials_count === null
                  ? undefined
                  : Number(values.materials_count),
            })
          }
        >
          <Space size={12} wrap>
            <Form.Item name="client_name" label="委托单位" rules={[{ required: true, message: '请输入委托单位' }]}>
              <Input style={{ width: 200 }} maxLength={256} />
            </Form.Item>
            <Form.Item name="service_type" label="服务类型" rules={[{ required: true }]} initialValue="commission">
              <Select
                style={{ width: 150 }}
                options={Object.entries(SERVICE_TYPE_TEXT).map(([value, label]) => ({ value, label }))}
              />
            </Form.Item>
            <Form.Item name="task_id" label="关联检测任务">
              <Input style={{ width: 180 }} placeholder="可选" />
            </Form.Item>
          </Space>
          <Space size={12} wrap>
            <Form.Item name="service_date" label="服务日期">
              <DatePicker style={{ width: 160 }} />
            </Form.Item>
            <Form.Item name="report_issued_at" label="报告签发日期">
              <DatePicker style={{ width: 160 }} />
            </Form.Item>
            <Form.Item name="materials_count" label="资料份数">
              <Input type="number" style={{ width: 120 }} />
            </Form.Item>
          </Space>
          <Form.Item name="archive_location" label="归档位置">
            <Input placeholder="如 档案室 A-03 柜" />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title={archiveTarget ? `归档登记 · ${archiveTarget.service_no}` : '归档登记'}
        open={Boolean(archiveTarget)}
        onCancel={() => setArchiveTarget(null)}
        onOk={() => archiveTarget && archiveMutation.mutate(archiveTarget)}
        confirmLoading={archiveMutation.isPending}
        okText="确认归档"
        cancelText="取消"
        destroyOnClose
      >
        <Alert
          type={archiveTarget?.overdue_days ? 'error' : 'info'}
          showIcon
          message={
            archiveTarget?.overdue_days
              ? `已逾期 ${archiveTarget.overdue_days} 天，归档登记将写入逾期快照（overdue_days）`
              : '归档登记仅允许 pending_archiving → archived（非法流转返回 40901）'
          }
          description="机构资质未通过核验（verify_status≠verified）时归档登记将被阻断（40903）。"
        />
        {archiveTarget ? (
          <Descriptions
            size="small"
            bordered
            column={1}
            style={{ marginTop: 12 }}
            items={[
              { key: 'client', label: '委托单位', children: archiveTarget.client_name },
              { key: 'deadline', label: '归档期限', children: archiveTarget.archive_deadline ?? '-' },
              { key: 'remaining', label: '剩余天数', children: archiveTarget.days_remaining ?? '-' },
            ]}
          />
        ) : null}
      </Modal>
    </div>
  );
}
