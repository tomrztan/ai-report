/**
 * 租户用户管理抽屉（MT-05 平台视角）：GET /api/admin/tenants/{id}/users 分页清单
 * + 新增用户（POST 同路径）+ 行操作「重置密码」（PATCH new_password）与
 * 「停用/启用」（PATCH status，Popconfirm 确认）。平台账号行只读不可操作
 * （防御性兜底）；40901/42201 由 notifyError 直显后端 message。
 */
import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Button, Drawer, Popconfirm, Space, Table, Tag, Typography, message } from 'antd';
import { KeyOutlined, PlusOutlined } from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import {
  createTenantUserByAdmin,
  listTenantUsersByAdmin,
  updateTenantUserByAdmin,
} from '@/api/tenantUsers';
import { notifyError } from '@/api/http';
import type { TenantSummary, TenantUser, TenantUserUpdatePayload } from '@/types/admin';
import { TENANT_ROLE_TEXT, TENANT_STATUS_COLOR, TENANT_STATUS_TEXT } from '@/utils/constants';
import { formatDateTime } from '@/utils/format';
import QueryState from '@/components/common/QueryState';
import TenantUserFormModal from './TenantUserFormModal';
import TenantUserPasswordModal from './TenantUserPasswordModal';

const { Text } = Typography;

export interface TenantUsersDrawerProps {
  /** 非空 = 打开抽屉 */
  tenant: TenantSummary | null;
  onClose: () => void;
}

export default function TenantUsersDrawer({ tenant, onClose }: TenantUsersDrawerProps) {
  const tenantId = tenant?.tenant_id ?? '';
  const open = tenant !== null;
  const queryClient = useQueryClient();
  const [query, setQuery] = useState({ page: 1, page_size: 20 });
  const [formOpen, setFormOpen] = useState(false);
  const [passwordTarget, setPasswordTarget] = useState<TenantUser | null>(null);

  // 切换租户时重置分页与行内弹窗目标，防上一租户状态残留
  useEffect(() => {
    setQuery({ page: 1, page_size: 20 });
    setPasswordTarget(null);
  }, [tenantId]);

  const usersQuery = useQuery({
    queryKey: ['tenant-users', tenantId, query],
    queryFn: () => listTenantUsersByAdmin(tenantId, query),
    enabled: open,
  });

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['tenant-users'] });
  };

  const statusMutation = useMutation({
    mutationFn: ({ user, status }: { user: TenantUser; status: TenantUserUpdatePayload['status'] }) =>
      updateTenantUserByAdmin(tenantId, user.user_id, { status }),
    onSuccess: (user) => {
      message.success(`用户已${TENANT_STATUS_TEXT[user.status] ?? user.status}：${user.username}`);
      invalidate();
    },
    onError: notifyError,
  });

  const handleToggleStatus = (user: TenantUser) => {
    statusMutation.mutate({ user, status: user.status === 'active' ? 'disabled' : 'active' });
  };

  const columns: ColumnsType<TenantUser> = [
    {
      title: '用户',
      dataIndex: 'display_name',
      render: (value: string | null, record) => (
        <Space size={4}>
          <Text>{value || record.username}</Text>
          {record.is_platform ? <Tag bordered={false} color="purple">平台</Tag> : null}
        </Space>
      ),
    },
    {
      title: '登录名',
      dataIndex: 'username',
      width: 130,
      render: (value: string) => <Text type="secondary">{value}</Text>,
    },
    {
      title: '角色',
      dataIndex: 'role',
      width: 110,
      render: (value: string) => TENANT_ROLE_TEXT[value] ?? value,
    },
    {
      title: '状态',
      dataIndex: 'status',
      width: 80,
      render: (value: string) => (
        <Tag bordered={false} color={TENANT_STATUS_COLOR[value]}>
          {TENANT_STATUS_TEXT[value] ?? value}
        </Tag>
      ),
    },
    {
      title: '最近登录',
      dataIndex: 'last_login_at',
      width: 140,
      render: (value: string | null) => (value ? formatDateTime(value) : '从未登录'),
    },
    {
      title: '操作',
      key: 'actions',
      width: 180,
      render: (_, record) =>
        record.is_platform ? (
          <Text type="secondary">平台账号不可操作</Text>
        ) : (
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

  return (
    <Drawer
      title={`租户用户：${tenant?.tenant_name ?? ''}`}
      width={760}
      open={open}
      onClose={onClose}
      destroyOnClose
      extra={
        <Button
          type="primary"
          size="small"
          icon={<PlusOutlined />}
          disabled={!open}
          onClick={() => setFormOpen(true)}
        >
          新增用户
        </Button>
      }
    >
      <QueryState
        status={usersQuery.status}
        error={usersQuery.error}
        hasData={(usersQuery.data?.items.length ?? 0) > 0}
        isEmpty={(usersQuery.data?.items.length ?? 0) === 0}
        onRetry={() => void usersQuery.refetch()}
        emptyText="该租户暂无用户"
      >
        <Table<TenantUser>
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
        createFn={(payload) => createTenantUserByAdmin(tenantId, payload)}
        onClose={() => setFormOpen(false)}
        onSuccess={() => {
          setFormOpen(false);
          invalidate();
        }}
      />
      <TenantUserPasswordModal
        open={passwordTarget !== null}
        user={passwordTarget}
        updateFn={(userId, payload) => updateTenantUserByAdmin(tenantId, userId, payload)}
        onClose={() => setPasswordTarget(null)}
        onSuccess={() => {
          setPasswordTarget(null);
          invalidate();
        }}
      />
    </Drawer>
  );
}
