/**
 * 租户用户创建弹窗（MT-05）：username / password（≥8 位）/ display_name（选填）/
 * role（12 角色中文下拉，禁 platform_admin——42201 禁建，平台账号由 CLI 维护）。
 * 视角无关：创建端点由 createFn 注入（平台 → /api/admin/tenants/{id}/users，
 * 租户管理员 → /api/tenant/users）。40901 同名冲突 / 42201 校验失败由
 * notifyError 直显后端 message。
 */
import { useEffect } from 'react';
import { useMutation } from '@tanstack/react-query';
import { Form, Input, Modal, Select, message } from 'antd';
import { notifyError } from '@/api/http';
import TenantIdSelect from '@/components/common/TenantIdSelect';
import type { TenantUser, TenantUserCreatePayload } from '@/types/admin';
import { TENANT_ROLE_OPTIONS } from '@/utils/constants';

export interface TenantUserFormModalProps {
  open: boolean;
  /** 创建端点注入（平台 / 租户两视角共用同一套表单交互） */
  createFn: (payload: TenantUserCreatePayload) => Promise<TenantUser>;
  onClose: () => void;
  onSuccess: (user: TenantUser) => void;
  /** 平台身份经租户端点建号：需显式选择目标租户（2026-10-25 超管口径） */
  requireTenantId?: boolean;
}

interface TenantUserFormValues {
  username: string;
  password: string;
  display_name?: string;
  role: string;
  tenant_id?: string;
}

export default function TenantUserFormModal({
  open,
  createFn,
  onClose,
  onSuccess,
  requireTenantId = false,
}: TenantUserFormModalProps) {
  const [form] = Form.useForm<TenantUserFormValues>();

  // 打开即清空（G2 教训：防上次弹窗表单残留）
  useEffect(() => {
    if (open) form.resetFields();
  }, [open, form]);

  const createMutation = useMutation({
    mutationFn: (values: TenantUserFormValues) =>
      createFn({
        username: values.username.trim(),
        password: values.password,
        role: values.role,
        display_name: values.display_name?.trim() || undefined,
        tenant_id: requireTenantId ? values.tenant_id : undefined,
      }),
    onSuccess: (user) => {
      message.success(`用户已创建：${user.username}`);
      onSuccess(user);
      form.resetFields();
    },
    onError: notifyError,
  });

  const handleOk = () => {
    void form.validateFields().then((values) => createMutation.mutate(values));
  };

  return (
    <Modal
      title="新增用户"
      open={open}
      onOk={handleOk}
      onCancel={onClose}
      okText="创建"
      cancelText="取消"
      confirmLoading={createMutation.isPending}
      destroyOnClose
    >
      <Form form={form} layout="vertical" preserve={false}>
        <Form.Item
          name="username"
          label="登录名"
          rules={[
            { required: true, message: '请输入登录名' },
            { max: 64, message: '最长 64 字符' },
          ]}
          extra="租户内唯一，冲突将提示 40901"
        >
          <Input placeholder="登录账号" maxLength={64} autoComplete="off" />
        </Form.Item>
        {requireTenantId ? (
          <Form.Item name="tenant_id" label="目标租户" rules={[{ required: true, message: '请选择目标租户' }]}>
            <TenantIdSelect width="100%" placeholder="选择目标租户（可输入名称/编码模糊匹配）" />
          </Form.Item>
        ) : null}
        <Form.Item
          name="password"
          label="初始密码"
          rules={[
            { required: true, message: '请输入初始密码' },
            { min: 8, message: '密码至少 8 位' },
          ]}
          extra="至少 8 位（后端 42201 校验）；仅用于创建，不回显不落日志"
        >
          <Input.Password placeholder="至少 8 位" autoComplete="new-password" />
        </Form.Item>
        <Form.Item name="display_name" label="显示名（选填）" rules={[{ max: 128, message: '最长 128 字符' }]}>
          <Input placeholder="列表中优先展示" maxLength={128} />
        </Form.Item>
        <Form.Item name="role" label="角色" rules={[{ required: true, message: '请选择角色' }]}>
          <Select
            options={TENANT_ROLE_OPTIONS}
            placeholder="请选择角色"
            showSearch
            optionFilterProp="label"
          />
        </Form.Item>
      </Form>
    </Modal>
  );
}
