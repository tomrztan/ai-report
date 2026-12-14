/** 合规报告面板（GC-04 Q8）：汇总检查结论生成 compliance_report 并下载 */
import { useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { Alert, Button, Card, Form, Input, Select, Space, Typography, message } from 'antd';
import { DownloadOutlined, FileDoneOutlined } from '@ant-design/icons';
import { Link } from 'react-router-dom';
import { createComplianceReport, listComplianceChecks } from '@/api/compliance';
import { downloadReport } from '@/api/report';
import { notifyError } from '@/api/http';
import { COMPLIANCE_CHECK_TYPE_TEXT } from '@/utils/constants';
import { formatDateTime } from '@/utils/format';
import { saveBlob } from '@/utils/download';
import TaskIdSelect from '@/components/common/TaskIdSelect';

const { Text, Paragraph } = Typography;

interface ReportFormValues {
  task_id: string;
  check_ids?: string[];
  report_title?: string;
  file_format: 'pdf' | 'docx';
}

interface LastReport {
  reportId: string;
  passed: boolean;
  ratio: number | null;
  status: string;
  createdAt: string;
}

export default function ComplianceReportPanel() {
  const [form] = Form.useForm<ReportFormValues>();
  const [lastReport, setLastReport] = useState<LastReport | null>(null);
  // 检查记录候选：一次取 50 条，label 携带类型/结论便于人读（选择时本地模糊过滤）
  const checkOptionsQuery = useQuery({
    queryKey: ['compliance-check-options'],
    queryFn: async () => {
      const page = await listComplianceChecks({ page: 1, page_size: 50 });
      return (page.items ?? []).map((check) => ({
        value: check.check_id,
        label: `${check.check_id.slice(0, 8)}…（${
          COMPLIANCE_CHECK_TYPE_TEXT[check.check_type] ?? check.check_type
        }｜${check.passed ? '通过' : '未通过'}）`,
      }));
    },
    staleTime: 30_000,
  });

  const createMutation = useMutation({
    mutationFn: createComplianceReport,
    onSuccess: (result) => {
      setLastReport({
        reportId: result.report_id,
        passed: result.passed,
        ratio: result.complete_ratio,
        status: result.generation_status,
        createdAt: formatDateTime(new Date().toISOString()),
      });
      message.success(`合规报告已提交生成（${result.generation_status}），可在报告管理查看`);
    },
    onError: notifyError,
  });

  const downloadMutation = useMutation({
    mutationFn: (reportId: string) => downloadReport(reportId, 'pdf'),
    onSuccess: (file) => {
      saveBlob(file);
      message.success('合规报告已开始下载');
    },
    onError: notifyError,
  });

  return (
    <Card size="small" title="合规检查报告（GC-04）">
      <Paragraph type="secondary" style={{ fontSize: 12 }}>
        汇总该任务最近一次内容 / 签名盖章 / 归档检查结论，生成 report_type=compliance_report 的独立报告；
        检查快照固化在报告中，后续删除检查记录不影响已生成报告。
      </Paragraph>
      <Form
        form={form}
        layout="inline"
        initialValues={{ file_format: 'pdf' }}
        onFinish={(values) =>
          createMutation.mutate({
            task_id: values.task_id.trim(),
            check_ids: values.check_ids?.length ? values.check_ids : undefined,
            report_title: values.report_title?.trim() || undefined,
            file_format: values.file_format ?? 'pdf',
          })
        }
      >
        <Form.Item name="task_id" label="task_id" rules={[{ required: true, message: '请选择检测任务' }]}>
          <TaskIdSelect placeholder="选择检测任务（可输入委托单位模糊匹配）" width={320} />
        </Form.Item>
        <Form.Item name="check_ids" label="检查记录（缺省取最近一次各类检查）">
          <Select
            mode="multiple"
            showSearch
            allowClear
            maxTagCount={2}
            style={{ width: 320 }}
            placeholder="选择检查记录（可输入 ID 模糊匹配）"
            options={checkOptionsQuery.data ?? []}
            loading={checkOptionsQuery.isFetching}
          />
        </Form.Item>
        <Form.Item name="report_title" label="报告标题">
          <Input style={{ width: 200 }} placeholder="可选" />
        </Form.Item>
        <Form.Item name="file_format" label="格式">
          <Select
            style={{ width: 120 }}
            options={[
              { value: 'pdf', label: 'PDF' },
              { value: 'docx', label: 'Word' },
            ]}
          />
        </Form.Item>
        <Form.Item>
          <Button
            type="primary"
            htmlType="submit"
            loading={createMutation.isPending}
            icon={<FileDoneOutlined />}
          >
            生成合规报告
          </Button>
        </Form.Item>
      </Form>

      {lastReport ? (
        <Alert
          style={{ marginTop: 12 }}
          type={lastReport.passed ? 'success' : 'warning'}
          showIcon
          message={`报告 ${lastReport.reportId}（${lastReport.passed ? '合规' : '存在不符合项'}）· ${lastReport.status} · ${lastReport.createdAt}`}
          description={
            <Space size={12} wrap>
              <Text type="secondary">
                完成率：
                {lastReport.ratio === null || lastReport.ratio === undefined
                  ? '-'
                  : `${Math.round(lastReport.ratio * 100)}%`}
              </Text>
              <Button
                size="small"
                icon={<DownloadOutlined />}
                loading={downloadMutation.isPending}
                onClick={() => downloadMutation.mutate(lastReport.reportId)}
              >
                下载 PDF
              </Button>
              <Link to="/reports">前往报告管理</Link>
            </Space>
          }
        />
      ) : null}
    </Card>
  );
}
