/**
 * 重置密码弹窗（MT-05 reset-password 语义）：PATCH {new_password} 重写 PBKDF2
 * 哈希，下次登录生效；存量 JWT 不失效（无状态令牌）——需即时掐断请配合「停用」。
 * 视角无关：更新端点由 updateFn 注入（平台 / 租户两视角共用）。
 */
import { useEffect } from 'react';
import { useMutation } from '@tanstack/react-query';
import { Form, Input, Modal, message } from 'antd';
import { notifyError } from '@/api/http';
import type { TenantUser, TenantUserUpdatePayload } from '@/types/admin';

export interface TenantUserPasswordModalProps {
  open: boolean;
  /** 目标用户（非空 = 打开） */
  user: TenantUser | null;
  /** 更新端点注入（平台 / 租户两视角共用同一套交互） */
  updateFn: (userId: string, payload: TenantUserUpdatePayload) => Promise<TenantUser>;
  onClose: () => void;
  onSuccess: (user: TenantUser) => void;
}

interface PasswordFormValues {
  new_password: string;
}

export default function TenantUserPasswordModal({
  open,
  user,
  updateFn,
  onClose,
  onSuccess,
}: TenantUserPasswordModalProps) {
  const [form] = Form.useForm<PasswordFormValues>();

  // 打开即清空：密码字段不回显不残留（G2 教训）
  useEffect(() => {
    if (open) form.resetFields();
  }, [open, form]);

  const resetMutation = useMutation({
    mutationFn: (values: PasswordFormValues) =>
      updateFn(user?.user_id ?? '', { new_password: values.new_password }),
    onSuccess: (updated) => {
      message.success(`密码已重置：${updated.username}（下次登录生效）`);
      onSuccess(updated);
      form.resetFields();
    },
    onError: notifyError,
  });

  const handleOk = () => {
    void form.validateFields().then((values) => resetMutation.mutate(values));
  };

  return (
    <Modal
      title={`重置密码：${user?.display_name || (user?.username ?? '')}`}
      open={open && user !== null}
      onOk={handleOk}
      onCancel={onClose}
      okText="重置"
      cancelText="取消"
      confirmLoading={resetMutation.isPending}
      destroyOnClose
    >
      <Form form={form} layout="vertical" preserve={false}>
        <Form.Item
          name="new_password"
          label="新密码"
          rules={[
            { required: true, message: '请输入新密码' },
            { min: 8, message: '密码至少 8 位' },
          ]}
          extra="至少 8 位（后端 42201 校验）；重置后下次登录生效，不回显不落日志"
        >
          <Input.Password placeholder="至少 8 位" autoComplete="new-password" />
        </Form.Item>
      </Form>
    </Modal>
  );
}
