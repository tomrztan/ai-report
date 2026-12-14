/** 训练数据集导出弹窗（CF-05 S12）：时间区间 / 来源多选 / 脱敏声明提示 / JSONL 文件流下载 */
import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { Alert, DatePicker, Form, Modal, Select, Switch, message } from 'antd';
import type { Dayjs } from 'dayjs';
import { exportTrainingDataset } from '@/api/optimization';
import { notifyError } from '@/api/http';
import type { TrainingDatasetExportPayload } from '@/types/optimization';
import { saveBlob } from '@/utils/download';

export interface DatasetExportModalProps {
  open: boolean;
  onClose: () => void;
}

interface ExportFormValues {
  range: [Dayjs, Dayjs];
  sources: TrainingDatasetExportPayload['sources'];
  include_annotator: boolean;
}

export default function DatasetExportModal({ open, onClose }: DatasetExportModalProps) {
  const [form] = Form.useForm<ExportFormValues>();
  const [submitting, setSubmitting] = useState(false);

  const exportMutation = useMutation({
    mutationFn: (payload: TrainingDatasetExportPayload) => exportTrainingDataset(payload),
    onSuccess: (file) => {
      saveBlob(file);
      message.success('训练数据集已导出（JSONL），并登记一条 dataset 版本');
      onClose();
      form.resetFields();
    },
    onError: notifyError,
    onSettled: () => setSubmitting(false),
  });

  return (
    <Modal
      title="导出训练数据集（S12）"
      open={open}
      onCancel={onClose}
      onOk={() => form.submit()}
      confirmLoading={submitting || exportMutation.isPending}
      okText="导出"
      cancelText="取消"
      destroyOnClose
    >
      <Alert
        type="warning"
        showIcon
        style={{ marginBottom: 12 }}
        message="脱敏红线声明"
        description="数据集不含身份证号、手机号与密钥；person_name 仅在勾选「含标注人信息」时输出并自动脱敏为姓名首字 + **。导出会同步登记一条 dataset 版本。"
      />
      <Form
        form={form}
        layout="vertical"
        initialValues={{ sources: ['feedbacks'], include_annotator: false }}
        onFinish={(values) => {
          setSubmitting(true);
          exportMutation.mutate({
            from: values.range[0].format('YYYY-MM-DD'),
            to: values.range[1].format('YYYY-MM-DD'),
            sources: values.sources,
            include_annotator: values.include_annotator,
            format: 'jsonl',
          });
        }}
      >
        <Form.Item name="range" label="时间区间" rules={[{ required: true, message: '请选择时间区间' }]}>
          <DatePicker.RangePicker style={{ width: '100%' }} />
        </Form.Item>
        <Form.Item name="sources" label="数据来源" rules={[{ required: true, message: '请选择至少一个来源' }]}>
          <Select
            mode="multiple"
            options={[
              { value: 'annotations', label: '标注数据 annotations' },
              { value: 'feedbacks', label: '审核反馈 feedbacks' },
              { value: 'ai_results_corrections', label: '人工修正 ai_results_corrections' },
            ]}
          />
        </Form.Item>
        <Form.Item name="include_annotator" label="含标注人信息（自动脱敏）" valuePropName="checked">
          <Switch />
        </Form.Item>
      </Form>
    </Modal>
  );
}
