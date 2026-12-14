/**
 * 租户管理页（MT-B3 / MT-01/02/05/07，仅超级管理员）：
 * 租户分页列表（搜索/状态过滤）+ 创建/编辑（40903 编码冲突后端校验）+
 * 停用/启用（确认）+ 功能包分配抽屉（整包替换）+ 租户用户只读清单。
 * 非平台身份渲染 403（路由层亦不注册，此处为兜底）。
 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Button, Card, Input, Popconfirm, Result, Select, Space, Table, Tag, Tooltip, message } from 'antd';
import { ApartmentOutlined, PlusOutlined, ReloadOutlined, SafetyOutlined, TeamOutlined } from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import PageContainer from '@/components/common/PageContainer';
import QueryState from '@/components/common/QueryState';
import { listTenants, updateTenant } from '@/api/admin';
import { notifyError } from '@/api/http';
import { useMeMenu } from '@/hooks/useMeMenu';
import type { TenantListQuery, TenantStatus, TenantSummary } from '@/types/admin';
import { TENANT_STATUS_COLOR, TENANT_STATUS_TEXT } from '@/utils/constants';
import { formatDateTime } from '@/utils/format';
import MenuPackageDrawer from './MenuPackageDrawer';
import TenantFormModal from './TenantFormModal';
import TenantUsersDrawer from './TenantUsersDrawer';

/** 状态过滤选项 */
const STATUS_OPTIONS = [
  { value: 'active', label: '启用' },
  { value: 'disabled', label: '停用' },
];

export default function TenantsPage() {
  const { isPlatform } = useMeMenu();
  const queryClient = useQueryClient();
  const [query, setQuery] = useState<TenantListQuery>({ page: 1, page_size: 20 });
  const [keywordInput, setKeywordInput] = useState('');
  const [formOpen, setFormOpen] = useState(false);
  const [editTarget, setEditTarget] = useState<TenantSummary | null>(null);
  const [menuTarget, setMenuTarget] = useState<TenantSummary | null>(null);
  const [usersTarget, setUsersTarget] = useState<TenantSummary | null>(null);

  const listQuery = useQuery({
    queryKey: ['admin-tenants', query],
    queryFn: () => listTenants(query),
    enabled: isPlatform,
  });

  const statusMutation = useMutation({
    mutationFn: ({ tenantId, status }: { tenantId: string; status: TenantStatus }) =>
      updateTenant(tenantId, { status }),
    onSuccess: (tenant) => {
      message.success(`租户已${TENANT_STATUS_TEXT[tenant.status] ?? tenant.status}：${tenant.tenant_name}`);
      void queryClient.invalidateQueries({ queryKey: ['admin-tenants'] });
    },
    onError: notifyError,
  });

  const handleSearch = () => {
    setQuery((prev) => ({ ...prev, page: 1, keyword: keywordInput.trim() || undefined }));
  };

  const handleCreateSuccess = (tenant: TenantSummary) => {
    setFormOpen(false);
    message.success(`租户已创建：${tenant.tenant_name}`);
    void queryClient.invalidateQueries({ queryKey: ['admin-tenants'] });
  };

  const columns: ColumnsType<TenantSummary> = [
    {
      title: '租户名称',
      dataIndex: 'tenant_name',
      render: (value: string, record) => (
        <Space size={6}>
          <ApartmentOutlined />
          <span>{value}</span>
          {record.tenant_id === 'default' ? <Tag bordered={false}>默认</Tag> : null}
        </Space>
      ),
    },
    { title: '租户编码', dataIndex: 'tenant_code', width: 160 },
    { title: '联系方式', dataIndex: 'contact', width: 160, render: (value: string | null) => value || '-' },
    {
      title: '状态',
      dataIndex: 'status',
      width: 90,
      render: (value: TenantStatus) => (
        <Tag bordered={false} color={TENANT_STATUS_COLOR[value]}>
          {TENANT_STATUS_TEXT[value] ?? value}
        </Tag>
      ),
    },
    { title: '用户数', dataIndex: 'user_count', width: 80, render: (value?: number) => value ?? 0 },
    { title: '创建时间', dataIndex: 'created_at', width: 170, render: (value: string) => formatDateTime(value) },
    {
      title: '操作',
      key: 'actions',
      width: 280,
      render: (_, record) => (
        <Space size={4} wrap>
          <Button size="small" type="link" icon={<SafetyOutlined />} onClick={() => setMenuTarget(record)}>
            功能包
          </Button>
          <Button size="small" type="link" icon={<TeamOutlined />} onClick={() => setUsersTarget(record)}>
            用户
          </Button>
          <Button size="small" type="link" onClick={() => setEditTarget(record)}>
            编辑
          </Button>
          {record.status === 'active' ? (
            record.tenant_id === 'default' ? (
              // B3-S4：默认租户不允许停用——入口保留但禁用，Tooltip 说明原因
              <Tooltip title="默认租户不允许停用">
                <span>
                  <Button size="small" type="link" danger disabled>
                    停用
                  </Button>
                </span>
              </Tooltip>
            ) : (
              <Popconfirm
                title="停用后该租户全部用户将禁止登录（数据保留），确认停用？"
                okText="停用"
                cancelText="取消"
                okButtonProps={{ danger: true }}
                onConfirm={() => statusMutation.mutate({ tenantId: record.tenant_id, status: 'disabled' })}
              >
                <Button size="small" type="link" danger>
                  停用
                </Button>
              </Popconfirm>
            )
          ) : (
            <Popconfirm
              title="确认启用该租户？"
              okText="启用"
              cancelText="取消"
              onConfirm={() => statusMutation.mutate({ tenantId: record.tenant_id, status: 'active' })}
            >
              <Button size="small" type="link">
                启用
              </Button>
            </Popconfirm>
          )}
        </Space>
      ),
    },
  ];

  if (!isPlatform) {
    return (
      <PageContainer title="租户管理" description="MT-01/02/05/07">
        <Result
          status="403"
          title="403"
          subTitle="仅平台管理员可访问租户管理"
          extra={<span>如需开通请联系平台管理员</span>}
        />
      </PageContainer>
    );
  }

  return (
    <PageContainer
      title="租户管理"
      description="租户 CRUD / 功能包分配 / 租户用户查看（MT-01/02/05）；跨租户操作已写入审计日志（MT-07）"
    >
      <Card size="small" styles={{ body: { padding: 16 } }}>
        <Space size={8} wrap>
          <Input
            style={{ width: 240 }}
            allowClear
            placeholder="搜索租户名称 / 编码"
            value={keywordInput}
            onChange={(event) => setKeywordInput(event.target.value)}
            onPressEnter={handleSearch}
          />
          <Select
            style={{ width: 120 }}
            allowClear
            placeholder="状态"
            options={STATUS_OPTIONS}
            value={query.status}
            onChange={(value) => setQuery((prev) => ({ ...prev, page: 1, status: value }))}
          />
          <Button icon={<ReloadOutlined />} onClick={handleSearch}>
            查询
          </Button>
          <Button
            type="primary"
            icon={<PlusOutlined />}
            onClick={() => {
              setEditTarget(null);
              setFormOpen(true);
            }}
          >
            创建租户
          </Button>
        </Space>
      </Card>

      <QueryState
        status={listQuery.status}
        error={listQuery.error}
        hasData={(listQuery.data?.items.length ?? 0) > 0}
        isEmpty={(listQuery.data?.items.length ?? 0) === 0}
        onRetry={() => void listQuery.refetch()}
      >
        <Table<TenantSummary>
          style={{ marginTop: 12 }}
          rowKey="tenant_id"
          size="small"
          columns={columns}
          loading={listQuery.isFetching}
          dataSource={listQuery.data?.items ?? []}
          pagination={{
            current: listQuery.data?.page ?? query.page,
            pageSize: listQuery.data?.page_size ?? query.page_size,
            total: listQuery.data?.total ?? 0,
            showSizeChanger: false,
            showTotal: (total) => `共 ${total} 个租户`,
            onChange: (page, pageSize) => setQuery((prev) => ({ ...prev, page, page_size: pageSize })),
          }}
        />
      </QueryState>

      <TenantFormModal
        open={formOpen}
        initial={editTarget}
        onClose={() => setFormOpen(false)}
        onSuccess={handleCreateSuccess}
        onEditSuccess={(tenant) => {
          setEditTarget(null);
          message.success(`租户已更新：${tenant.tenant_name}`);
          void queryClient.invalidateQueries({ queryKey: ['admin-tenants'] });
        }}
      />
      <MenuPackageDrawer
        tenant={menuTarget}
        onClose={() => setMenuTarget(null)}
      />
      <TenantUsersDrawer tenant={usersTarget} onClose={() => setUsersTarget(null)} />
    </PageContainer>
  );
}
