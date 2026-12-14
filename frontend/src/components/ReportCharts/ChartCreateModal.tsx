/** 生成图表弹窗（RO-03 P2）：单张（类型 + 数据源）或 auto 自动选型批量生成 */
import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Alert, Form, Input, InputNumber, Modal, Select, Space, message } from 'antd';
import { createReportCharts } from '@/api/report';
import { notifyError, resolveErrorCode } from '@/api/http';
import { ApiErrorCode } from '@/types/common';
import type { ReportChartCreateResult, ReportChartDataSource } from '@/types/report';
import type { ChartType } from '@/types/common';
import { BATCH_LIMITS } from '@/types/common';
import { CHART_TYPE_TEXT } from '@/utils/constants';
import ResultIdSelect from '@/components/common/ResultIdSelect';
import TaskIdSelect from '@/components/common/TaskIdSelect';

export interface ChartCreateModalProps {
  reportId: string;
  open: boolean;
  /** 当前剩余可生成张数（用于上限提示） */
  remaining: number;
  onClose: () => void;
}

interface ChartFormValues {
  mode: 'single' | 'auto';
  chart_type: ChartType;
  title?: string;
  source_kind: 'ai_results' | 'dataset';
  result_id?: string;
  field_path?: string;
  task_id?: string;
  metric?: string;
  group_by?: string;
  chart_seq?: number;
}

export default function ChartCreateModal({ reportId, open, remaining, onClose }: ChartCreateModalProps) {
  const queryClient = useQueryClient();
  const [form] = Form.useForm<ChartFormValues>();
  const [submitting, setSubmitting] = useState(false);

  const createMutation = useMutation({
    mutationFn: (payload: ChartFormValues) => buildPayload(reportId, payload),
    onSuccess: (result: ReportChartCreateResult) => {
      message.success(`图表生成已提交：成功 ${result.items.length} 张，失败 ${result.failed.length} 张`);
      if (result.failed.length > 0) {
        message.warning(
          result.failed.map((item) => `第 ${item.index + 1} 张：${item.message}（code=${item.code}）`).join('；'),
        );
      }
      setSubmitting(false);
      onClose();
      form.resetFields();
      queryClient.invalidateQueries({ queryKey: ['report-charts', reportId] });
    },
    onError: (error) => {
      setSubmitting(false);
      // 42202：检测结果为空 / 字段路径无法解析 / chart_type 与数据形状不匹配
      if (resolveErrorCode(error) === ApiErrorCode.CHART_DATA_UNSUPPORTED) {
        message.warning('图表生成失败（42202）：数据源不足或类型不支持，请检查数据源配置或更换图表类型');
      } else {
        notifyError(error);
      }
    },
  });

  return (
    <Modal
      title="生成图表"
      open={open}
      onCancel={onClose}
      onOk={() => form.submit()}
      confirmLoading={submitting || createMutation.isPending}
      okText="提交生成"
      cancelText="取消"
      destroyOnClose
    >
      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 12 }}
        message={`由后端 matplotlib 渲染静态图片后落盘；当前报告还可新增 ${Math.max(0, remaining)} 张（上限 ${BATCH_LIMITS.MAX_CHARTS_PER_REPORT}）`}
      />
      <Form
        form={form}
        layout="vertical"
        initialValues={{ mode: 'single', source_kind: 'ai_results', chart_type: 'bar' }}
        onFinish={(values) => {
          setSubmitting(true);
          createMutation.mutate(values);
        }}
      >
        <Form.Item name="mode" label="生成方式">
          <Select
            options={[
              { value: 'single', label: '单张生成（指定类型与数据源）' },
              { value: 'auto', label: '自动选型批量生成（各 ≤5 张）' },
            ]}
          />
        </Form.Item>
        <Form.Item shouldUpdate={(prev, next) => prev.mode !== next.mode} style={{ marginBottom: 0 }}>
          {({ getFieldValue }) =>
            getFieldValue('mode') === 'auto' ? (
              <Alert type="info" showIcon message="自动模式：服务端按报告数据特征自动选型并生成" />
            ) : (
              <>
                <Space size={12} wrap>
                  <Form.Item name="chart_type" label="图表类型" rules={[{ required: true }]}>
                    <Select
                      style={{ width: 140 }}
                      options={Object.entries(CHART_TYPE_TEXT).map(([value, label]) => ({ value, label }))}
                    />
                  </Form.Item>
                  <Form.Item name="title" label="图表标题">
                    <Input style={{ width: 220 }} placeholder="缺省由服务端命名" />
                  </Form.Item>
                  <Form.Item name="chart_seq" label="序号">
                    <InputNumber min={1} style={{ width: 100 }} />
                  </Form.Item>
                </Space>
                <Form.Item name="source_kind" label="数据源类型">
                  <Select
                    style={{ width: 260 }}
                    options={[
                      { value: 'ai_results', label: 'ai_results（AI 结果字段）' },
                      { value: 'dataset', label: 'dataset（检测任务数据聚合）' },
                    ]}
                  />
                </Form.Item>
                <Form.Item shouldUpdate={(prev, next) => prev.source_kind !== next.source_kind} style={{ marginBottom: 0 }}>
                  {({ getFieldValue: getKind }) =>
                    getKind('source_kind') === 'ai_results' ? (
                      <Space size={12} wrap>
                        <Form.Item name="result_id" label="AI 结果" rules={[{ required: true, message: '请选择 AI 结果' }]}>
                          <ResultIdSelect width={280} placeholder="选择 AI 结果（可输入模糊匹配）" />
                        </Form.Item>
                        <Form.Item name="field_path" label="field_path">
                          <Input style={{ width: 200 }} placeholder="如 results" />
                        </Form.Item>
                      </Space>
                    ) : (
                      <Space size={12} wrap>
                        <Form.Item name="task_id" label="检测任务">
                          <TaskIdSelect width={280} placeholder="选择检测任务（可输入委托单位模糊匹配）" />
                        </Form.Item>
                        <Form.Item name="metric" label="指标">
                          <Input style={{ width: 160 }} placeholder="如 concentration" />
                        </Form.Item>
                        <Form.Item name="group_by" label="分组维度">
                          <Input style={{ width: 160 }} placeholder="如 sample_point" />
                        </Form.Item>
                      </Space>
                    )
                  }
                </Form.Item>
              </>
            )
          }
        </Form.Item>
      </Form>
    </Modal>
  );
}

/** 组装 P2 请求体（items 与 auto 二选一） */
function buildPayload(reportId: string, payload: ChartFormValues) {
  if (payload.mode === 'auto') return createReportCharts(reportId, { auto: true });
  const dataSource: ReportChartDataSource = { kind: payload.source_kind };
  if (payload.source_kind === 'ai_results') {
    dataSource.result_id = payload.result_id;
    if (payload.field_path) dataSource.field_path = payload.field_path;
  } else {
    if (payload.task_id) dataSource.task_id = payload.task_id;
    if (payload.metric) dataSource.metric = payload.metric;
    if (payload.group_by) dataSource.group_by = payload.group_by;
  }
  return createReportCharts(reportId, {
    items: [
      {
        chart_type: payload.chart_type,
        title: payload.title || undefined,
        chart_seq:
          payload.chart_seq === undefined || payload.chart_seq === null ? undefined : Number(payload.chart_seq),
        chart_config: { data_source: dataSource },
      },
    ],
  });
}
