/** 机构资质面板（SP-01）：登记 / 列表 / 详情 / 核验 / 删除 */
/* eslint-disable react-refresh/only-export-components --
 * ORG_CHECK_ITEMS 为该面板契约常量（T6 核验项），与面板组件同文件维护 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Alert,
  Button,
  Card,
  DatePicker,
  Descriptions,
  Drawer,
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
  createOrgCredential,
  deleteOrgCredential,
  getOrgCredential,
  listOrgCredentials,
  verifyOrgCredential,
} from '@/api/agency';
import { ApiErrorCode } from '@/types/common';
import { notifyError, resolveErrorCode } from '@/api/http';
import type {
  OrgCredential,
  OrgCredentialListQuery,
  OrgCredentialPayload,
} from '@/types/agency';
import type { CertStatus, VerifyStatus } from '@/types/common';
import { CERT_STATUS_COLOR, CERT_STATUS_TEXT, VERIFY_STATUS_COLOR, VERIFY_STATUS_TEXT } from '@/utils/constants';
import { formatDateTime } from '@/utils/format';
import QueryState from '@/components/common/QueryState';
import StatusTag from '@/components/common/StatusTag';
import { isAgencyAdmin } from '@/utils/permissions';

const { Text } = Typography;

/** 机构资质核验项（默认全量，契约 T6） */
export const ORG_CHECK_ITEMS = [
  { value: 'qualification_valid', label: '证书在有效期内' },
  { value: 'scope_covered', label: '业务范围覆盖本次服务' },
  { value: 'personnel_qualified', label: '关键人员资质齐全' },
  { value: 'no_record_suspension', label: '无不良记录' },
];

/** 到期预警窗口输入 */
function ExpiringWithinInput({ onChange }: { onChange: (value: number | undefined) => void }) {
  const [text, setText] = useState('');
  return (
    <Input
      style={{ width: 170 }}
      placeholder="到期预警（天，默认 60）"
      value={text}
      onChange={(event) => {
        setText(event.target.value);
        const parsed = Number(event.target.value);
        onChange(event.target.value.trim() === '' || !Number.isFinite(parsed) ? undefined : parsed);
      }}
    />
  );
}

export default function OrgCredentialsPanel() {
  const queryClient = useQueryClient();
  const isAdmin = isAgencyAdmin();
  const [query, setQuery] = useState<OrgCredentialListQuery>({ page: 1, page_size: 20 });
  const [createOpen, setCreateOpen] = useState(false);
  const [detailId, setDetailId] = useState<string | null>(null);
  const [verifyTarget, setVerifyTarget] = useState<OrgCredential | null>(null);
  const [form] = Form.useForm<{
    org_name: string;
    org_code?: string;
    qualification_no?: string;
    qualification_level: string;
    issued_by?: string;
    issue_date?: Dayjs;
    expiry_date?: Dayjs;
    legal_rep?: string;
    business_scope?: string;
    remark?: string;
  }>();

  const listQuery = useQuery({
    queryKey: ['org-credentials', query],
    queryFn: () => listOrgCredentials(query),
  });

  const detailQuery = useQuery({
    queryKey: ['org-credential', detailId],
    queryFn: () => getOrgCredential(detailId as string),
    enabled: Boolean(detailId),
  });

  const createMutation = useMutation({
    mutationFn: (values: OrgCredentialPayload) => createOrgCredential(values),
    onSuccess: (result) => {
      message.success(`机构资质已登记：${result.org_name}（待核验）`);
      setCreateOpen(false);
      form.resetFields();
      queryClient.invalidateQueries({ queryKey: ['org-credentials'] });
    },
    onError: notifyError,
  });

  const verifyMutation = useMutation({
    mutationFn: (credentialId: string) =>
      verifyOrgCredential(credentialId, { check_items: ORG_CHECK_ITEMS.map((item) => item.value), source: 'manual' }),
    onSuccess: (result) => {
      message[result.passed ? 'success' : 'warning'](
        result.passed ? '核验通过' : `核验不通过：${result.verify_result.fail_reason ?? '存在不符合项'}`,
      );
      setVerifyTarget(null);
      queryClient.invalidateQueries({ queryKey: ['org-credentials'] });
      if (detailId) queryClient.invalidateQueries({ queryKey: ['org-credential', detailId] });
    },
    onError: (error) => {
      // 40401：资质不存在；其余交由统一错误提示
      if (resolveErrorCode(error) === ApiErrorCode.NOT_FOUND) {
        message.error('核验失败（40401）：机构资质不存在或已被删除');
      } else {
        notifyError(error);
      }
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (credentialId: string) => deleteOrgCredential(credentialId),
    onSuccess: (result) => {
      message.success(
        `已删除机构资质（级联删除人员 ${result.cascaded.personnel} 条，服务记录保留 ${result.retained.service_records} 条）`,
      );
      queryClient.invalidateQueries({ queryKey: ['org-credentials'] });
    },
    onError: notifyError,
  });

  const columns: ColumnsType<OrgCredential> = [
    { title: '机构名称', dataIndex: 'org_name', key: 'org_name', ellipsis: true },
    { title: '统一社会信用代码', dataIndex: 'org_code', key: 'org_code', width: 180, render: (v: string | null) => v || '-' },
    { title: '资质证书号', dataIndex: 'qualification_no', key: 'qualification_no', width: 170, ellipsis: true, render: (v: string | null) => v || '-' },
    { title: '资质等级', dataIndex: 'qualification_level', key: 'qualification_level', width: 110, render: (v: string | null) => v || '-' },
    { title: '证书到期', dataIndex: 'expiry_date', key: 'expiry_date', width: 120, render: (v: string | null) => v || '-' },
    {
      title: '证书状态',
      dataIndex: 'cert_status_effective',
      key: 'cert_status_effective',
      width: 110,
      render: (value: CertStatus) => <StatusTag value={value} textMap={CERT_STATUS_TEXT} colorMap={CERT_STATUS_COLOR} />,
    },
    {
      title: '核验状态',
      dataIndex: 'verify_status',
      key: 'verify_status',
      width: 110,
      render: (value: VerifyStatus) => <StatusTag value={value} textMap={VERIFY_STATUS_TEXT} colorMap={VERIFY_STATUS_COLOR} />,
    },
    {
      title: '操作',
      key: 'action',
      width: 210,
      render: (_, record) => (
        <Space size={2} wrap>
          <Button type="link" size="small" onClick={() => setDetailId(record.credential_id)}>
            详情
          </Button>
          <Button
            type="link"
            size="small"
            icon={<SafetyOutlined />}
            disabled={!isAdmin}
            onClick={() => setVerifyTarget(record)}
          >
            核验
          </Button>
          <Popconfirm
            title="确认删除该机构资质？"
            description="将级联删除人员资质；服务记录保留并置空关联"
            onConfirm={() => deleteMutation.mutate(record.credential_id)}
          >
            <Button type="link" size="small" danger icon={<DeleteOutlined />} disabled={!isAdmin} />
          </Popconfirm>
        </Space>
      ),
    },
  ];

  const detail = detailQuery.data;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      {!isAdmin ? (
        <Alert type="info" showIcon message="核验与删除操作仅对管理员 / 质量负责人开放（可在「接口凭证」中声明角色）" />
      ) : null}
      <Space size={8} wrap>
        <Input.Search
          placeholder="机构名称（模糊）"
          allowClear
          style={{ width: 220 }}
          onSearch={(value) => setQuery((prev) => ({ ...prev, org_name: value.trim() || undefined, page: 1 }))}
        />
        <Select
          placeholder="核验状态"
          allowClear
          style={{ width: 140 }}
          options={Object.entries(VERIFY_STATUS_TEXT).map(([value, label]) => ({ value, label }))}
          onChange={(value) => setQuery((prev) => ({ ...prev, verify_status: value, page: 1 }))}
        />
        <ExpiringWithinInput onChange={(value) => setQuery((prev) => ({ ...prev, expiring_within_days: value, page: 1 }))} />
        <Button icon={<ReloadOutlined />} onClick={() => listQuery.refetch()} />
        <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>
          登记机构资质
        </Button>
      </Space>

      <QueryState
        status={listQuery.status}
        error={listQuery.error}
        hasData={Boolean(listQuery.data)}
        isEmpty={(listQuery.data?.items ?? []).length === 0}
        onRetry={() => listQuery.refetch()}
        emptyText="暂无机构资质记录"
      >
        <Table<OrgCredential>
          rowKey="credential_id"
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
        title={detail ? `机构资质 · ${detail.org_name}` : '机构资质详情'}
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
                { key: 'name', label: '机构名称', children: detail.org_name },
                { key: 'code', label: '信用代码', children: detail.org_code ?? '-' },
                { key: 'level', label: '资质等级', children: detail.qualification_level ?? '-' },
                { key: 'no', label: '证书号', children: detail.qualification_no ?? '-' },
                { key: 'issue', label: '发证日期', children: detail.issue_date ?? '-' },
                { key: 'expiry', label: '到期日期', children: detail.expiry_date ?? '-' },
                { key: 'by', label: '发证机关', children: detail.issued_by ?? '-' },
                { key: 'legal', label: '法定代表人', children: detail.legal_rep ?? '-' },
                { key: 'verify', label: '核验状态', children: VERIFY_STATUS_TEXT[detail.verify_status] },
                { key: 'cert', label: '证书状态', children: CERT_STATUS_TEXT[detail.cert_status_effective] },
                { key: 'personnel', label: '人员数', children: detail.personnel_count },
                { key: 'updated', label: '更新时间', children: formatDateTime(detail.updated_at) },
                {
                  key: 'scope',
                  label: '业务范围',
                  children: detail.business_scope.length > 0 ? detail.business_scope.join('、') : '-',
                  span: 2,
                },
              ]}
            />

            {detail.verify_result ? (
              <Card size="small" title={`核验明细（${formatDateTime(detail.verified_at)}）`}>
                {detail.verify_result.checked_items.map((item) => (
                  <div key={item.item} style={{ marginBottom: 4 }}>
                    <Tag bordered={false} color={item.passed ? 'green' : 'red'}>
                      {item.passed ? '通过' : '不通过'}
                    </Tag>
                    <Text style={{ fontSize: 13 }}>{item.item}</Text>
                    <Text type="secondary" style={{ fontSize: 12 }}> · {item.evidence}</Text>
                  </div>
                ))}
                {detail.verify_result.fail_reason ? (
                  <Alert type="error" showIcon style={{ marginTop: 8 }} message={detail.verify_result.fail_reason} />
                ) : null}
              </Card>
            ) : null}
          </div>
        ) : null}
      </Drawer>

      <Modal
        title="登记机构资质（SP-01）"
        open={createOpen}
        onCancel={() => setCreateOpen(false)}
        onOk={() => form.submit()}
        confirmLoading={createMutation.isPending}
        okText="登记"
        cancelText="取消"
        destroyOnClose
      >
        <Form
          form={form}
          layout="vertical"
          onFinish={(values) =>
            createMutation.mutate({
              org_name: values.org_name,
              org_code: values.org_code || undefined,
              qualification_no: values.qualification_no || undefined,
              qualification_level: values.qualification_level as 'grade_a' | 'grade_b' | 'grade_c' | 'other',
              issued_by: values.issued_by || undefined,
              issue_date: values.issue_date?.format('YYYY-MM-DD'),
              expiry_date: values.expiry_date?.format('YYYY-MM-DD'),
              legal_rep: values.legal_rep || undefined,
              business_scope: values.business_scope
                ? values.business_scope.split(/[，,、\s]+/).map((item) => item.trim()).filter(Boolean)
                : undefined,
              remark: values.remark || undefined,
            })
          }
        >
          <Form.Item name="org_name" label="机构名称" rules={[{ required: true, message: '请输入机构名称' }]}>
            <Input maxLength={256} />
          </Form.Item>
          <Space size={12} wrap>
            <Form.Item name="org_code" label="统一社会信用代码">
              <Input style={{ width: 220 }} />
            </Form.Item>
            <Form.Item name="qualification_no" label="资质证书号">
              <Input style={{ width: 180 }} />
            </Form.Item>
            <Form.Item name="qualification_level" label="资质等级" initialValue="grade_a">
              <Select
                style={{ width: 140 }}
                options={[
                  { value: 'grade_a', label: '甲级' },
                  { value: 'grade_b', label: '乙级' },
                  { value: 'grade_c', label: '丙级' },
                  { value: 'other', label: '其他' },
                ]}
              />
            </Form.Item>
          </Space>
          <Space size={12} wrap>
            <Form.Item name="issued_by" label="发证机关">
              <Input style={{ width: 200 }} />
            </Form.Item>
            <Form.Item name="legal_rep" label="法定代表人">
              <Input style={{ width: 140 }} />
            </Form.Item>
            <Form.Item name="issue_date" label="发证日期">
              <DatePicker style={{ width: 150 }} />
            </Form.Item>
            <Form.Item name="expiry_date" label="到期日期">
              <DatePicker style={{ width: 150 }} />
            </Form.Item>
          </Space>
          <Form.Item name="business_scope" label="业务范围（顿号 / 逗号分隔）">
            <Input.TextArea rows={2} placeholder="职业病危害因素检测、职业病危害评价" />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title={verifyTarget ? `机构资质核验 · ${verifyTarget.org_name}` : '机构资质核验'}
        open={Boolean(verifyTarget)}
        onCancel={() => setVerifyTarget(null)}
        onOk={() => verifyTarget && verifyMutation.mutate(verifyTarget.credential_id)}
        confirmLoading={verifyMutation.isPending}
        okText="执行核验"
        cancelText="取消"
        destroyOnClose
      >
        <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
          P1 为规则核验 + 人工确认，不依赖外部数据源；核验不通过时报告签发与归档登记将被阻断（40903）。
        </Typography.Paragraph>
        <Alert
          type="info"
          showIcon
          message={`默认核验全部 ${ORG_CHECK_ITEMS.length} 项：${ORG_CHECK_ITEMS.map((item) => item.label).join('、')}`}
        />
      </Modal>
    </div>
  );
}
