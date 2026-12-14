/**
 * 租户创建 / 编辑弹窗（MT-01）：创建必填 tenant_name + tenant_code（全局唯一，
 * 冲突 40903 由后端校验并 message 直显）；编辑模式 tenant_code 只读，支持改名称 / 联系方式。
 */
import { useEffect } from 'react';
import { useMutation } from '@tanstack/react-query';
import { Form, Input, Modal, message } from 'antd';
import { createTenant, updateTenant } from '@/api/admin';
import { notifyError } from '@/api/http';
import type { TenantSummary } from '@/types/admin';

export interface TenantFormModalProps {
  open: boolean;
  /** 非空 = 编辑模式 */
  initial: TenantSummary | null;
  onClose: () => void;
  onSuccess: (tenant: TenantSummary) => void;
  onEditSuccess: (tenant: TenantSummary) => void;
}

interface TenantFormValues {
  tenant_name: string;
  tenant_code: string;
  contact?: string;
}

export default function TenantFormModal({
  open,
  initial,
  onClose,
  onSuccess,
  onEditSuccess,
}: TenantFormModalProps) {
  const [form] = Form.useForm<TenantFormValues>();
  const editing = initial !== null;

  // 打开时同步初始值（编辑回显 / 创建清空）
  useEffect(() => {
    if (!open) return;
    if (initial) {
      form.setFieldsValue({
        tenant_name: initial.tenant_name,
        tenant_code: initial.tenant_code,
        contact: initial.contact ?? undefined,
      });
    } else {
      form.resetFields();
    }
  }, [open, initial, form]);

  const saveMutation = useMutation({
    mutationFn: (values: TenantFormValues) =>
      editing
        ? updateTenant(initial.tenant_id, {
            tenant_name: values.tenant_name,
            contact: values.contact || undefined,
          })
        : createTenant({
            tenant_name: values.tenant_name,
            tenant_code: values.tenant_code,
            contact: values.contact || undefined,
          }),
    onSuccess: (tenant) => {
      message.success(
        editing
          ? `租户已更新：${tenant.tenant_name}`
          : `租户已创建：${tenant.tenant_name}（可在「功能包」分配菜单）`,
      );
      if (editing) onEditSuccess(tenant);
      else onSuccess(tenant);
      form.resetFields();
    },
    onError: notifyError,
  });

  const handleOk = () => {
    void form.validateFields().then((values) => saveMutation.mutate(values));
  };

  return (
    <Modal
      title={editing ? `编辑租户：${initial.tenant_name}` : '创建租户'}
      open={open}
      onOk={handleOk}
      onCancel={onClose}
      okText={editing ? '保存' : '创建'}
      cancelText="取消"
      confirmLoading={saveMutation.isPending}
      destroyOnClose
    >
      <Form form={form} layout="vertical" preserve={false}>
        <Form.Item
          name="tenant_name"
          label="租户名称"
          rules={[{ required: true, message: '请输入租户名称' }, { max: 128, message: '最长 128 字符' }]}
        >
          <Input placeholder="如：XX 职业卫生技术服务有限公司" maxLength={128} />
        </Form.Item>
        <Form.Item
          name="tenant_code"
          label="租户编码"
          extra={editing ? '编码创建后不可修改' : '全局唯一，登录消歧用'}
          rules={[{ required: true, message: '请输入租户编码' }, { max: 64, message: '最长 64 字符' }]}
        >
          <Input placeholder="如 tenant-a" maxLength={64} disabled={editing} />
        </Form.Item>
        <Form.Item name="contact" label="联系方式（选填）" rules={[{ max: 128, message: '最长 128 字符' }]}>
          <Input placeholder="联系人 / 电话" maxLength={128} />
        </Form.Item>
      </Form>
    </Modal>
  );
}
