/** 生成报告弹窗（E1 / RO-01 + RO-02 多格式导出）。
 * 2026-10-25：task_id / template_id / result_id 由手输 ID 改为模糊查询下拉
 * （TaskIdSelect / TemplateIdSelect / ResultIdSelect），用户无需认识裸 UUID。 */
import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Alert, Form, Modal, Select, message } from 'antd';
import { createReport } from '@/api/report';
import { notifyError } from '@/api/http';
import type { ExportFileFormat, ReportType } from '@/types/common';
import { EXPORT_FORMAT_TEXT, REPORT_TYPE_TEXT } from '@/utils/constants';
import ResultIdSelect from '@/components/common/ResultIdSelect';
import TaskIdSelect from '@/components/common/TaskIdSelect';
import TemplateIdSelect from '@/components/common/TemplateIdSelect';

export interface ReportCreateModalProps {
  open: boolean;
  onClose: () => void;
  /** 提交成功后回调（父组件打开详情轮询） */
  onCreated: (reportId: string) => void;
}

interface CreateFormValues {
  task_id: string;
  template_id: string;
  report_type: string;
  file_format: ExportFileFormat;
  result_id?: string;
}

export default function ReportCreateModal({ open, onClose, onCreated }: ReportCreateModalProps) {
  const queryClient = useQueryClient();
  const [form] = Form.useForm<CreateFormValues>();
  const [submitting, setSubmitting] = useState(false);
  // 来源 AI 结果候选随所选检测任务联动（未选任务时列出最近结果）
  const watchedTaskId = Form.useWatch('task_id', form);

  const createMutation = useMutation({
    mutationFn: createReport,
    onSuccess: (result) => {
      message.success(`报告生成任务已提交（${result.generation_status}），正在异步生成`);
      setSubmitting(false);
      onClose();
      form.resetFields();
      queryClient.invalidateQueries({ queryKey: ['reports'] });
      onCreated(result.report_id);
    },
    onError: (error) => {
      setSubmitting(false);
      notifyError(error);
    },
  });

  return (
    <Modal
      title="生成报告"
      open={open}
      onCancel={onClose}
      onOk={() => form.submit()}
      confirmLoading={submitting || createMutation.isPending}
      okText="开始生成"
      cancelText="取消"
      destroyOnClose
    >
      <Form
        form={form}
        layout="vertical"
        initialValues={{ file_format: 'pdf', report_type: 'detection_report' }}
        onFinish={(values) => {
          setSubmitting(true);
          createMutation.mutate({ ...values, report_type: values.report_type as ReportType, file_format: values.file_format ?? 'pdf' });
        }}
      >
        <Form.Item name="task_id" label="检测任务" rules={[{ required: true, message: '请选择检测任务' }]}>
          <TaskIdSelect width="100%" placeholder="选择检测任务（可输入委托单位/任务编号模糊匹配）" />
        </Form.Item>
        <Form.Item
          name="template_id"
          label="报告模板（RT-05 模板选择）"
          rules={[{ required: true, message: '请选择报告模板' }]}
        >
          <TemplateIdSelect width="100%" placeholder="选择模板（可输入模板名称模糊匹配）" />
        </Form.Item>
        <Form.Item name="report_type" label="报告类型" rules={[{ required: true }]}>
          <Select options={Object.entries(REPORT_TYPE_TEXT).map(([value, label]) => ({ value, label }))} />
        </Form.Item>
        <Form.Item name="file_format" label="导出格式（RO-02）">
          <Select options={Object.entries(EXPORT_FORMAT_TEXT).map(([value, label]) => ({ value, label }))} />
        </Form.Item>
        <Form.Item name="result_id" label="来源 AI 结果（可选）" extra="留空则使用任务已有填报数据">
          <ResultIdSelect taskId={watchedTaskId} width="100%" placeholder="选择 AI 结果（随检测任务联动）" />
        </Form.Item>
        <Alert
          type="info"
          showIcon
          message="图表（RO-03）在报告详情内生成与嵌入；批量生成（≤10 份）为 P2（RO-04）"
        />
      </Form>
    </Modal>
  );
}
