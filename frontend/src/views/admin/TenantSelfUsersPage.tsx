/**
 * 用户管理页（MT-05，路由 /tenant/users）：用户分页清单（状态过滤）+ 新增 /
 * 重置密码 / 停用启用，全部走 /api/tenant/users。
 * - 租户管理员视角：目标租户恒为 JWT claim，本租户用户清单；
 * - 平台身份（超级管理员，2026-10-25 裁定）：**全租户账号视图**——系统下所有
 *   租户的全部账号（含平台账号），每行附租户编码/名称，支持按租户过滤；
 *   新增用户时显式选择目标租户。
 * 治理面语义：不受功能包门控（后端 require_tenant_admin）；其余非管理员落
 * 403 Result（路由层亦按角色注册，此处为兜底）。40901/42201 由 notifyError 直显。
 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Button,
  Card,
  Popconfirm,
  Result,
  Select,
  Space,
  Table,
  Tag,
  message,
} from 'antd';
import { KeyOutlined, PlusOutlined, ReloadOutlined } from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import PageContainer from '@/components/common/PageContainer';
import QueryState from '@/components/common/QueryState';
import TenantIdSelect from '@/components/common/TenantIdSelect';
import { createTenantUser, listTenantUsers, updateTenantUser } from '@/api/tenantUsers';
import { notifyError } from '@/api/http';
import { useMeMenu } from '@/hooks/useMeMenu';
import { useAuthStore } from '@/stores/authStore';
import type { TenantUser, TenantUserListQuery, TenantUserUpdatePayload } from '@/types/admin';
import { TENANT_ROLE_TEXT, TENANT_STATUS_COLOR, TENANT_STATUS_TEXT } from '@/utils/constants';
import { formatDateTime } from '@/utils/format';
import TenantUserFormModal from './TenantUserFormModal';
import TenantUserPasswordModal from './TenantUserPasswordModal';

/** 状态过滤选项（与契约 status=active/disabled 对齐） */
const STATUS_OPTIONS = [
  { value: 'active', label: '启用' },
  { value: 'disabled', label: '停用' },
];

export default function TenantSelfUsersPage() {
  const role = useAuthStore((state) => state.role);
  const { isPlatform } = useMeMenu();
  const isAdminUser = role === 'tenant_admin' || isPlatform;

  const queryClient = useQueryClient();
  const [query, setQuery] = useState<TenantUserListQuery>({ page: 1, page_size: 20 });
  const [statusInput, setStatusInput] = useState<string | undefined>(undefined);
  const [formOpen, setFormOpen] = useState(false);
  const [passwordTarget, setPasswordTarget] = useState<TenantUser | null>(null);

  const usersQuery = useQuery({
    queryKey: ['tenant-self-users', query],
    queryFn: () => listTenantUsers(query),
    enabled: isAdminUser,
  });

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['tenant-self-users'] });
  };

  const statusMutation = useMutation({
    mutationFn: ({ user, status }: { user: TenantUser; status: TenantUserUpdatePayload['status'] }) =>
      updateTenantUser(user.user_id, { status }),
    onSuccess: (user) => {
      message.success(`用户已${TENANT_STATUS_TEXT[user.status] ?? user.status}：${user.username}`);
      invalidate();
    },
    onError: notifyError,
  });

  const handleSearch = () => {
    setQuery((prev) => ({ ...prev, page: 1, status: statusInput }));
  };

  /** 平台身份：租户列 + 按租户过滤（全租户账号视图）；租户身份不渲染 */
  const tenantColumns: ColumnsType<TenantUser> = isPlatform
    ? [
        {
          title: '归属租户',
          dataIndex: 'tenant_name',
          width: 200,
          render: (value: string | null, record) =>
            record.is_platform ? (
              <Tag bordered={false} color="purple">平台账号</Tag>
            ) : (
              <span>{value || record.tenant_id}</span>
            ),
        },
      ]
    : [];

  const handleToggleStatus = (user: TenantUser) => {
    statusMutation.mutate({ user, status: user.status === 'active' ? 'disabled' : 'active' });
  };

  const columns: ColumnsType<TenantUser> = [
    ...tenantColumns,
    {
      title: '用户',
      dataIndex: 'display_name',
      render: (value: string | null, record) => (
        <Space size={4}>
          <span>{value || record.username}</span>
          {record.is_platform ? <Tag bordered={false} color="purple">平台</Tag> : null}
        </Space>
      ),
    },
    {
      title: '登录名',
      dataIndex: 'username',
      width: 140,
      render: (value: string) => <Tag bordered={false}>{value}</Tag>,
    },
    {
      title: '角色',
      dataIndex: 'role',
      width: 130,
      render: (value: string) => TENANT_ROLE_TEXT[value] ?? value,
    },
    {
      title: '状态',
      dataIndex: 'status',
      width: 90,
      render: (value: string) => (
        <Tag bordered={false} color={TENANT_STATUS_COLOR[value]}>
          {TENANT_STATUS_TEXT[value] ?? value}
        </Tag>
      ),
    },
    {
      title: '最近登录',
      dataIndex: 'last_login_at',
      width: 170,
      render: (value: string | null) => (value ? formatDateTime(value) : '从未登录'),
    },
    {
      title: '创建时间',
      dataIndex: 'created_at',
      width: 170,
      render: (value: string) => formatDateTime(value),
    },
    {
      title: '操作',
      key: 'actions',
      width: 190,
      render: (_, record) =>
        record.is_platform ? null : (
          <Space size={0}>
            <Button
              size="small"
              type="link"
              icon={<KeyOutlined />}
              onClick={() => setPasswordTarget(record)}
            >
              重置密码
            </Button>
            {record.status === 'active' ? (
              <Popconfirm
                title="停用后该用户将立即禁止登录（数据保留），确认停用？"
                okText="停用"
                cancelText="取消"
                okButtonProps={{ danger: true }}
                onConfirm={() => handleToggleStatus(record)}
              >
                <Button size="small" type="link" danger>
                  停用
                </Button>
              </Popconfirm>
            ) : (
              <Popconfirm
                title="确认启用该用户？"
                okText="启用"
                cancelText="取消"
                onConfirm={() => handleToggleStatus(record)}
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

  if (!isAdminUser) {
    return (
      <PageContainer title="用户管理" description="MT-05">
        <Result
          status="403"
          title="403"
          subTitle="仅租户管理员可管理本租户用户"
          extra={<span>如需开通请联系租户管理员或平台管理员</span>}
        />
      </PageContainer>
    );
  }

  return (
    <PageContainer
      title="用户管理"
      description={
        isPlatform
          ? '平台超级管理员视图：系统下所有租户的全部账号（含平台账号），新增需选择目标租户（MT-05）'
          : '本租户账号的新增 / 重置密码 / 停用启用（MT-05）；角色 12 枚举，platform_admin 由平台维护'
      }
    >
      <Card size="small" styles={{ body: { padding: 16 } }}>
        <Space size={8} wrap>
          {isPlatform ? (
            <TenantIdSelect
              value={query.tenant_id}
              placeholder="按租户筛选（可输入名称/编码模糊匹配）"
              width={300}
              onChange={(value) => setQuery((prev) => ({ ...prev, tenant_id: value, page: 1 }))}
            />
          ) : null}
          <Select
            style={{ width: 120 }}
            allowClear
            placeholder="状态"
            options={STATUS_OPTIONS}
            value={statusInput}
            onChange={(value) => setStatusInput(value)}
          />
          <Button icon={<ReloadOutlined />} onClick={handleSearch}>
            查询
          </Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setFormOpen(true)}>
            新增用户
          </Button>
        </Space>
      </Card>

      <QueryState
        status={usersQuery.status}
        error={usersQuery.error}
        hasData={(usersQuery.data?.items.length ?? 0) > 0}
        isEmpty={(usersQuery.data?.items.length ?? 0) === 0}
        onRetry={() => void usersQuery.refetch()}
        emptyText="暂无用户"
      >
        <Table<TenantUser>
          style={{ marginTop: 12 }}
          rowKey="user_id"
          size="small"
          columns={columns}
          loading={usersQuery.isFetching}
          dataSource={usersQuery.data?.items ?? []}
          pagination={{
            current: usersQuery.data?.page ?? query.page,
            pageSize: usersQuery.data?.page_size ?? query.page_size,
            total: usersQuery.data?.total ?? 0,
            showSizeChanger: false,
            showTotal: (total) => `共 ${total} 个用户`,
            onChange: (page, pageSize) => setQuery((prev) => ({ ...prev, page, page_size: pageSize })),
          }}
        />
      </QueryState>

      <TenantUserFormModal
        open={formOpen}
        createFn={createTenantUser}
        requireTenantId={isPlatform}
        onClose={() => setFormOpen(false)}
        onSuccess={() => {
          setFormOpen(false);
          invalidate();
        }}
      />
      <TenantUserPasswordModal
        open={passwordTarget !== null}
        user={passwordTarget}
        updateFn={updateTenantUser}
        onClose={() => setPasswordTarget(null)}
        onSuccess={() => {
          setPasswordTarget(null);
          invalidate();
        }}
      />
    </PageContainer>
  );
}
