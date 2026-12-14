/** 人员资质面板（SP-02）：登记 / 列表 / 核验 / 删除（身份证号仅录入提交，列表只展示脱敏值） */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Alert,
  Button,
  DatePicker,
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
import { DeleteOutlined, PlusOutlined, ReloadOutlined, SafetyOutlined } from '@ant-design/icons';
import {
  createPersonnel,
  deletePersonnel,
  listPersonnel,
  verifyPersonnel,
} from '@/api/agency';
import { notifyError } from '@/api/http';
import type {
  PersonnelCredential,
  PersonnelListQuery,
} from '@/types/agency';
import type { CertStatus, PersonType, VerifyStatus } from '@/types/common';
import {
  CERT_STATUS_COLOR,
  CERT_STATUS_TEXT,
  PERSON_TYPE_TEXT,
  VERIFY_STATUS_COLOR,
  VERIFY_STATUS_TEXT,
} from '@/utils/constants';
import QueryState from '@/components/common/QueryState';
import StatusTag from '@/components/common/StatusTag';
import { isAgencyAdmin } from '@/utils/permissions';

const { Text } = Typography;

export default function PersonnelPanel() {
  const queryClient = useQueryClient();
  const isAdmin = isAgencyAdmin();
  const [query, setQuery] = useState<PersonnelListQuery>({ page: 1, page_size: 20 });
  const [createOpen, setCreateOpen] = useState(false);
  const [form] = Form.useForm<{
    person_name: string;
    id_card_no?: string;
    person_type: PersonType;
    cert_name?: string;
    cert_no?: string;
    cert_level?: string;
    specialty?: string;
    issue_date?: Dayjs;
    expiry_date?: Dayjs;
  }>();

  const listQuery = useQuery({
    queryKey: ['personnel', query],
    queryFn: () => listPersonnel(query),
  });

  const createMutation = useMutation({
    mutationFn: createPersonnel,
    onSuccess: (result) => {
      message.success(`人员资质已登记：${result.person_name}（${PERSON_TYPE_TEXT[result.person_type]}）`);
      setCreateOpen(false);
      form.resetFields();
      queryClient.invalidateQueries({ queryKey: ['personnel'] });
    },
    onError: notifyError,
  });

  const verifyMutation = useMutation({
    mutationFn: (personId: string) => verifyPersonnel(personId),
    onSuccess: (result) => {
      message[result.passed ? 'success' : 'warning'](
        result.passed ? '人员资质核验通过' : `核验不通过：${result.verify_result.fail_reason ?? '存在不符合项'}`,
      );
      queryClient.invalidateQueries({ queryKey: ['personnel'] });
    },
    onError: notifyError,
  });

  const deleteMutation = useMutation({
    mutationFn: (personId: string) => deletePersonnel(personId),
    onSuccess: () => {
      message.success('人员资质已删除');
      queryClient.invalidateQueries({ queryKey: ['personnel'] });
    },
    onError: notifyError,
  });

  const columns: ColumnsType<PersonnelCredential> = [
    { title: '姓名', dataIndex: 'person_name', key: 'person_name', width: 110 },
    {
      title: '身份证号（脱敏）',
      dataIndex: 'id_card_masked',
      key: 'id_card_masked',
      width: 160,
      render: (value: string | undefined) => <Text type="secondary">{value ?? '-'}</Text>,
    },
    {
      title: '岗位',
      dataIndex: 'person_type',
      key: 'person_type',
      width: 130,
      render: (value: PersonType) => <Tag bordered={false} color="geekblue">{PERSON_TYPE_TEXT[value] ?? value}</Tag>,
    },
    { title: '证书名称', dataIndex: 'cert_name', key: 'cert_name', ellipsis: true, render: (v: string | null) => v || '-' },
    { title: '证书编号', dataIndex: 'cert_no', key: 'cert_no', width: 150, ellipsis: true, render: (v: string | null) => v || '-' },
    { title: '专业方向', dataIndex: 'specialty', key: 'specialty', width: 130, ellipsis: true, render: (v: string | null) => v || '-' },
    { title: '到期日期', dataIndex: 'expiry_date', key: 'expiry_date', width: 120, render: (v: string | null) => v || '-' },
    {
      title: '证书状态',
      dataIndex: 'cert_status',
      key: 'cert_status',
      width: 110,
      render: (value: CertStatus) => <StatusTag value={value} textMap={CERT_STATUS_TEXT} colorMap={CERT_STATUS_COLOR} />,
    },
    {
      title: '核验',
      dataIndex: 'verify_status',
      key: 'verify_status',
      width: 100,
      render: (value: VerifyStatus) => <StatusTag value={value} textMap={VERIFY_STATUS_TEXT} colorMap={VERIFY_STATUS_COLOR} />,
    },
    {
      title: '操作',
      key: 'action',
      width: 160,
      render: (_, record) => (
        <Space size={2} wrap>
          <Button
            type="link"
            size="small"
            icon={<SafetyOutlined />}
            disabled={!isAdmin}
            onClick={() => verifyMutation.mutate(record.person_id)}
          >
            核验
          </Button>
          <Popconfirm title="确认删除该人员资质？" onConfirm={() => deleteMutation.mutate(record.person_id)}>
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
          placeholder="姓名（模糊）"
          allowClear
          style={{ width: 180 }}
          onSearch={(value) => setQuery((prev) => ({ ...prev, person_name: value.trim() || undefined, page: 1 }))}
        />
        <Select
          placeholder="岗位"
          allowClear
          style={{ width: 160 }}
          options={Object.entries(PERSON_TYPE_TEXT).map(([value, label]) => ({ value, label }))}
          onChange={(value) => setQuery((prev) => ({ ...prev, person_type: value, page: 1 }))}
        />
        <Select
          placeholder="证书状态"
          allowClear
          style={{ width: 140 }}
          options={Object.entries(CERT_STATUS_TEXT).map(([value, label]) => ({ value, label }))}
          onChange={(value) => setQuery((prev) => ({ ...prev, cert_status: value, page: 1 }))}
        />
        <Button icon={<ReloadOutlined />} onClick={() => listQuery.refetch()} />
        <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>
          登记人员资质
        </Button>
      </Space>

      <QueryState
        status={listQuery.status}
        error={listQuery.error}
        hasData={Boolean(listQuery.data)}
        isEmpty={(listQuery.data?.items ?? []).length === 0}
        onRetry={() => listQuery.refetch()}
        emptyText="暂无人员资质记录"
      >
        <Table<PersonnelCredential>
          rowKey="person_id"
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
        title="登记人员资质（SP-02）"
        open={createOpen}
        onCancel={() => setCreateOpen(false)}
        onOk={() => form.submit()}
        confirmLoading={createMutation.isPending}
        okText="登记"
        cancelText="取消"
        destroyOnClose
      >
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 12 }}
          message="身份证号明文仅用于本次提交，服务端脱敏后存储（id_card_masked），不落明文、不入日志"
        />
        <Form
          form={form}
          layout="vertical"
          onFinish={(values) =>
            createMutation.mutate({
              person_name: values.person_name,
              id_card_no: values.id_card_no || undefined,
              person_type: values.person_type,
              cert_name: values.cert_name || undefined,
              cert_no: values.cert_no || undefined,
              cert_level: values.cert_level || undefined,
              specialty: values.specialty || undefined,
              issue_date: values.issue_date?.format('YYYY-MM-DD'),
              expiry_date: values.expiry_date?.format('YYYY-MM-DD'),
            })
          }
        >
          <Space size={12} wrap>
            <Form.Item name="person_name" label="姓名" rules={[{ required: true, message: '请输入姓名' }]}>
              <Input style={{ width: 130 }} maxLength={64} />
            </Form.Item>
            <Form.Item name="id_card_no" label="身份证号（仅提交）">
              <Input style={{ width: 200 }} maxLength={18} autoComplete="off" />
            </Form.Item>
            <Form.Item
              name="person_type"
              label="岗位"
              rules={[{ required: true, message: '请选择岗位' }]}
              initialValue="sampler"
            >
              <Select
                style={{ width: 160 }}
                options={Object.entries(PERSON_TYPE_TEXT).map(([value, label]) => ({ value, label }))}
              />
            </Form.Item>
          </Space>
          <Space size={12} wrap>
            <Form.Item name="cert_name" label="证书名称">
              <Input style={{ width: 200 }} />
            </Form.Item>
            <Form.Item name="cert_no" label="证书编号" extra="唯一，重复返回 40901">
              <Input style={{ width: 180 }} />
            </Form.Item>
            <Form.Item name="specialty" label="专业方向">
              <Input style={{ width: 160 }} />
            </Form.Item>
          </Space>
          <Space size={12} wrap>
            <Form.Item name="issue_date" label="发证日期">
              <DatePicker style={{ width: 150 }} />
            </Form.Item>
            <Form.Item name="expiry_date" label="到期日期">
              <DatePicker style={{ width: 150 }} />
            </Form.Item>
          </Space>
        </Form>
      </Modal>
    </div>
  );
}
