/** 创建自定义模板弹窗（RT-06/RT-07，JSON 直填方式；结构化编辑请用列表「编辑」抽屉） */
import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Form, Input, Modal, Select, Space, Switch, Typography, message } from 'antd';
import { createTemplate } from '@/api/template';
import { notifyError } from '@/api/http';
import type { TemplateSchemaNode } from '@/types/template';
import type { StandardType } from '@/types/common';
import { STANDARD_TYPE_TEXT } from '@/utils/constants';

const { Paragraph } = Typography;

export interface CreateTemplateModalProps {
  open: boolean;
  onClose: () => void;
}

interface CreateFormValues {
  name: string;
  standard_type: StandardType;
  category?: string;
  description?: string;
  schema_json: string;
  is_public: boolean;
}

export default function CreateTemplateModal({ open, onClose }: CreateTemplateModalProps) {
  const queryClient = useQueryClient();
  const [form] = Form.useForm<CreateFormValues>();
  const [submitting, setSubmitting] = useState(false);

  const createMutation = useMutation({
    mutationFn: createTemplate,
    onSuccess: () => {
      message.success('模板已创建并通过 Schema 完整性校验');
      setSubmitting(false);
      onClose();
      form.resetFields();
      queryClient.invalidateQueries({ queryKey: ['templates'] });
    },
    onError: (error) => {
      setSubmitting(false);
      notifyError(error);
    },
  });

  const handleSubmit = () => {
    form.validateFields().then((values) => {
      let schema: TemplateSchemaNode[] | Record<string, unknown>;
      try {
        schema = JSON.parse(values.schema_json) as TemplateSchemaNode[] | Record<string, unknown>;
      } catch {
        message.error('Schema JSON 格式不合法');
        return;
      }
      setSubmitting(true);
      createMutation.mutate({ ...values, schema_json: schema });
    });
  };

  return (
    <Modal
      title="创建自定义模板"
      open={open}
      onCancel={onClose}
      onOk={handleSubmit}
      confirmLoading={submitting || createMutation.isPending}
      okText="创建"
      cancelText="取消"
      width={760}
      destroyOnClose
    >
      <Form form={form} layout="vertical" initialValues={{ standard_type: 'custom', is_public: true }}>
        <Form.Item name="name" label="模板名称" rules={[{ required: true, message: '请输入模板名称' }]}>
          <Input maxLength={128} placeholder="如：职业病危害因素检测评价报告（GBZ 331 附录 H）" />
        </Form.Item>
        <Space size={12} wrap style={{ width: '100%' }}>
          <Form.Item name="standard_type" label="模板类型" rules={[{ required: true }]} style={{ minWidth: 200 }}>
            <Select options={Object.entries(STANDARD_TYPE_TEXT).map(([value, label]) => ({ value, label }))} />
          </Form.Item>
          <Form.Item name="category" label="分类" style={{ minWidth: 160 }}>
            <Input maxLength={64} placeholder="如：检测报告" />
          </Form.Item>
          <Form.Item name="is_public" label="是否公开" valuePropName="checked">
            <Switch />
          </Form.Item>
        </Space>
        <Form.Item name="description" label="描述">
          <Input.TextArea rows={2} maxLength={500} />
        </Form.Item>
        <Form.Item
          name="schema_json"
          label="Schema JSON（服务端校验完整性：字段 / 列头 / 章节 / 占位规则，不完整返回 42201）"
          rules={[{ required: true, message: '请输入 Schema JSON' }]}
          extra="结构约定：section（章节，含 no 编号）/ table（表格，含 columns 与 dynamic_rows）/ 字段（name、key、type、required、placeholder）"
        >
          <Input.TextArea rows={12} />
        </Form.Item>
      </Form>
      <Paragraph type="secondary" style={{ fontSize: 12, marginBottom: 0 }}>
        提示：JSON 方式适用于快速创建；需要结构化编辑（章节 / 字段 / 表格列头）请使用列表「编辑」抽屉，保存即生成新版本。
      </Paragraph>
    </Modal>
  );
}
