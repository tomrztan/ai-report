/**
 * 功能包分配抽屉（MT-02）：全菜单 checkbox 清单 → PUT menu-package **整包替换**
 * （以提交清单为准全量覆盖；平台保留 key /admin/tenants 不参与分配）。
 */
import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Alert, Button, Checkbox, Drawer, Space, Spin, Tag, Typography, message } from 'antd';
import { getTenant, updateTenantMenuPackage } from '@/api/admin';
import { notifyError } from '@/api/http';
import { ALL_NAV_ITEMS, PLATFORM_NAV_ITEM } from '@/components/Layout/navItems';
import type { TenantSummary } from '@/types/admin';

const { Text } = Typography;

export interface MenuPackageDrawerProps {
  /** 非空 = 打开抽屉 */
  tenant: TenantSummary | null;
  onClose: () => void;
}

export default function MenuPackageDrawer({ tenant, onClose }: MenuPackageDrawerProps) {
  const queryClient = useQueryClient();
  const tenantId = tenant?.tenant_id ?? '';
  const open = tenant !== null;
  const [checked, setChecked] = useState<string[]>([]);

  // 当前功能包（tenant 详情含 menu_keys）
  const detailQuery = useQuery({
    queryKey: ['tenant-detail', tenantId],
    queryFn: () => getTenant(tenantId),
    enabled: open,
  });

  // B3-G2：组件常驻挂载，勾选必须随打开周期重置——否则关闭未保存再开同一租户时
  // 残留上次勾选，点「保存（整包替换）」即意外整包覆盖。打开期间以服务端功能包同步；
  // 关闭即清空；切换租户 / 详情数据到达时同样回源。
  useEffect(() => {
    setChecked(open ? (detailQuery.data?.menu_keys ?? []) : []);
  }, [open, tenantId, detailQuery.data]);

  // 可分配清单 = 租户可分配菜单全集（排除平台保留项）
  const assignableOptions = useMemo(
    () =>
      ALL_NAV_ITEMS.filter((item) => item.key !== PLATFORM_NAV_ITEM.key).map((item) => ({
        value: item.key,
        label: item.label,
      })),
    [],
  );

  const saveMutation = useMutation({
    mutationFn: (menuKeys: string[]) => updateTenantMenuPackage(tenantId, menuKeys),
    onSuccess: (result) => {
      message.success(`功能包已保存（${result.menu_keys.length} 项，整包替换生效）`);
      void queryClient.invalidateQueries({ queryKey: ['tenant-detail', tenantId] });
      void queryClient.invalidateQueries({ queryKey: ['admin-tenants'] });
      onClose();
    },
    onError: notifyError,
  });

  const handleToggleAll = (selectAll: boolean) => {
    setChecked(selectAll ? assignableOptions.map((option) => option.value) : []);
  };

  return (
    <Drawer
      title={`功能包分配：${tenant?.tenant_name ?? ''}`}
      width={420}
      open={open}
      onClose={onClose}
      footer={
        <Space style={{ display: 'flex', justifyContent: 'space-between' }}>
          <Button onClick={() => handleToggleAll(checked.length < assignableOptions.length)}>
            {checked.length < assignableOptions.length ? '全选' : '全不选'}
          </Button>
          <Space>
            <Button onClick={onClose}>取消</Button>
            <Button
              type="primary"
              loading={saveMutation.isPending}
              onClick={() => saveMutation.mutate(checked)}
            >
              保存（整包替换）
            </Button>
          </Space>
        </Space>
      }
    >
      {detailQuery.isPending ? (
        <div style={{ textAlign: 'center', padding: 32 }}>
          <Spin />
        </div>
      ) : (
        <>
          <Alert
            type="info"
            showIcon
            style={{ marginBottom: 12 }}
            message="整包替换语义"
            description="保存后以本次勾选清单为准全量覆盖该租户启用功能包；未勾选项将被停用（对租户下次请求生效）。"
          />
          <Space size={6} style={{ marginBottom: 8 }}>
            <Text type="secondary">已选</Text>
            <Tag bordered={false} color="processing">
              {checked.length} / {assignableOptions.length}
            </Tag>
          </Space>
          <Checkbox.Group
            style={{ display: 'flex', flexDirection: 'column', gap: 8 }}
            options={assignableOptions}
            value={checked}
            onChange={(values) => setChecked(values as string[])}
          />
        </>
      )}
    </Drawer>
  );
}
