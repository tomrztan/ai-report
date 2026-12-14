/** 导入单个标准弹窗（DR-01，导入后异步向量化入库） */
import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Alert, DatePicker, Form, Input, Modal, Select, Space, message } from 'antd';
import type { Dayjs } from 'dayjs';
import { createStandard } from '@/api/standard';
import { notifyError } from '@/api/http';
import type { StandardSystem } from '@/types/common';
import { STANDARD_SYSTEM_TEXT } from '@/utils/constants';

export interface StandardImportModalProps {
  open: boolean;
  onClose: () => void;
}

interface ImportFormValues {
  standard_no: string;
  name: string;
  content?: string;
  effective_date?: Dayjs;
  standard_system: StandardSystem;
  category?: string;
}

export default function StandardImportModal({ open, onClose }: StandardImportModalProps) {
  const queryClient = useQueryClient();
  const [form] = Form.useForm<ImportFormValues>();
  const [submitting, setSubmitting] = useState(false);

  const createMutation = useMutation({
    mutationFn: createStandard,
    onSuccess: (result) => {
      message.success(`标准 ${result.standard_no} 已导入（${result.version}），后台异步向量化入库`);
      setSubmitting(false);
      onClose();
      form.resetFields();
      queryClient.invalidateQueries({ queryKey: ['standards'] });
    },
    onError: (error) => {
      setSubmitting(false);
      notifyError(error);
    },
  });

  return (
    <Modal
      title="导入单个标准"
      open={open}
      onCancel={onClose}
      onOk={() => form.submit()}
      confirmLoading={submitting || createMutation.isPending}
      okText="导入"
      cancelText="取消"
      destroyOnClose
    >
      <Form
        form={form}
        layout="vertical"
        onFinish={(values) => {
          setSubmitting(true);
          createMutation.mutate({
            ...values,
            effective_date: values.effective_date?.format('YYYY-MM-DD'),
          });
        }}
      >
        <Space size={12} wrap style={{ width: '100%' }}>
          <Form.Item name="standard_no" label="标准编号" rules={[{ required: true, message: '请输入标准编号' }]}>
            <Input placeholder="如 GBZ 331—2024" style={{ width: 220 }} />
          </Form.Item>
          <Form.Item name="standard_system" label="标准体系" initialValue="GBZ">
            <Select
              style={{ width: 200 }}
              options={Object.entries(STANDARD_SYSTEM_TEXT).map(([value, label]) => ({ value, label }))}
            />
          </Form.Item>
        </Space>
        <Form.Item name="name" label="标准名称" rules={[{ required: true, message: '请输入标准名称' }]}>
          <Input maxLength={256} />
        </Form.Item>
        <Form.Item name="category" label="分类">
          <Input maxLength={64} placeholder="如：职业接触限值" />
        </Form.Item>
        <Form.Item name="effective_date" label="实施日期">
          <DatePicker style={{ width: 200 }} />
        </Form.Item>
        <Form.Item name="content" label="标准内容（可选）">
          <Input.TextArea rows={6} />
        </Form.Item>
        <Form.Item label="标准原文文件（可选，导入后自动向量化入 Milvus/Chroma）">
          <Input placeholder="批量原文请使用右上角「批量导入」" disabled />
        </Form.Item>
        <Alert
          type="info"
          showIcon
          message="多标准对比已上线：切换到顶部「多标准对比」页签，或到对话内使用 AI-05 多标准对比评价"
        />
      </Form>
    </Modal>
  );
}
