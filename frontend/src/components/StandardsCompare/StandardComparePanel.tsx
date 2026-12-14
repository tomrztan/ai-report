/** 多标准限值对比面板（DR-05）：物质搜索 → 多体系限值对照表 + 差异高亮 + 接触判定 */
import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import {
  Alert,
  Button,
  Card,
  Col,
  Empty,
  Form,
  Input,
  InputNumber,
  Row,
  Select,
  Space,
  Spin,
  Table,
  Tag,
  Typography,
} from 'antd';
import { SearchOutlined } from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import { compareStandards } from '@/api/standard';
import { notifyError } from '@/api/http';
import type {
  StandardCompareResult,
  StandardLimit,
} from '@/types/standard';
import type { LimitType, StandardSystem } from '@/types/common';
import {
  STANDARD_SYSTEM_TEXT,
} from '@/utils/constants';

const { Text, Paragraph } = Typography;

/** 默认对比体系（契约 N1：≤5 个） */
const DEFAULT_SYSTEMS: StandardSystem[] = ['GBZ', 'NIOSH', 'OSHA', 'ACGIH', 'EN'];

const SYSTEM_OPTIONS: Array<{ value: StandardSystem; label: string }> = (
  ['GBZ', 'GB', 'NIOSH', 'OSHA', 'ACGIH', 'EN'] as StandardSystem[]
).map((value) => ({ value, label: STANDARD_SYSTEM_TEXT[value] }));

/** 越限判定 → 文案与颜色 */
function verdictView(verdict: string): { text: string; color: string } {
  if (verdict === 'compliant') return { text: '符合', color: 'green' };
  if (verdict === 'exceed') return { text: '超标', color: 'red' };
  return { text: '无法判定', color: 'default' };
}

/** 数值安全格式化 */
function formatNumber(value: number | null | undefined): string {
  if (value === null || value === undefined) return '-';
  return Number.isInteger(value) ? String(value) : String(Number(value.toFixed(4)));
}

export interface StandardComparePanelProps {
  /** 可选的默认查询词（如从标准详情带入） */
  initialSubstance?: string;
}

export default function StandardComparePanel({ initialSubstance = '' }: StandardComparePanelProps) {
  const [form] = Form.useForm<{
    substance: string;
    systems: StandardSystem[];
    scenario?: string;
    exposure_value?: number;
    exposure_unit?: string;
  }>();
  const [result, setResult] = useState<StandardCompareResult | null>(null);

  const compareMutation = useMutation({
    mutationFn: compareStandards,
    onSuccess: (data) => setResult(data),
    onError: notifyError,
  });

  const handleSubmit = (values: {
    substance: string;
    systems: StandardSystem[];
    scenario?: string;
    exposure_value?: number;
    exposure_unit?: string;
  }) => {
    compareMutation.mutate({
      substance: values.substance.trim(),
      systems: values.systems?.length ? values.systems : DEFAULT_SYSTEMS,
      scenario: values.scenario?.trim() || undefined,
      exposure_value:
        values.exposure_value === undefined || values.exposure_value === null
          ? undefined
          : Number(values.exposure_value),
      exposure_unit: values.exposure_unit?.trim() || undefined,
    });
  };

  const columns: ColumnsType<StandardLimit> = [
    {
      title: '标准体系',
      dataIndex: 'standard_system',
      key: 'standard_system',
      width: 150,
      render: (value: StandardSystem) => (
        <Tag bordered={false} color="geekblue">
          {STANDARD_SYSTEM_TEXT[value] ?? value}
        </Tag>
      ),
    },
    { title: '标准编号', dataIndex: 'standard_no', key: 'standard_no', width: 190, ellipsis: true },
    {
      title: '限值类型',
      dataIndex: 'limit_type',
      key: 'limit_type',
      width: 120,
      render: (value: LimitType) => value,
    },
    {
      title: '限值（换算后）',
      dataIndex: 'limit_value',
      key: 'limit_value',
      width: 150,
      render: (value: number | null, record) => (
        <Text strong>
          {formatNumber(value)} {record.limit_unit ?? ''}
        </Text>
      ),
    },
    {
      title: '原文限值',
      dataIndex: 'limit_text',
      key: 'limit_text',
      width: 130,
      render: (value: string | null) => value || '-',
    },
    {
      title: '标注 / 版本',
      dataIndex: 'limit_note',
      key: 'limit_note',
      ellipsis: true,
      render: (value: string | null, record) => (
        <Space size={4} wrap>
          {value ? <Tag bordered={false} color="warning">{value}</Tag> : null}
          <Text type="secondary" style={{ fontSize: 12 }}>{record.version}</Text>
        </Space>
      ),
    },
  ];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <Card size="small" title="多标准限值对比（GBZ / NIOSH / OSHA / ACGIH / EN）">
        <Form
          form={form}
          layout="inline"
          initialValues={{ substance: initialSubstance, systems: DEFAULT_SYSTEMS }}
          onFinish={handleSubmit}
          style={{ rowGap: 8 }}
        >
          <Form.Item
            name="substance"
            label="物质 / 危害因素"
            rules={[{ required: true, message: '请输入物质中文名、英文名或 CAS 号' }]}
          >
            <Input
              placeholder="如：苯 / Benzene / 71-43-2"
              allowClear
              style={{ width: 240 }}
              prefix={<SearchOutlined />}
            />
          </Form.Item>
          <Form.Item name="systems" label="对比体系">
            <Select
              mode="multiple"
              maxTagCount="responsive"
              style={{ minWidth: 280 }}
              options={SYSTEM_OPTIONS}
            />
          </Form.Item>
          <Form.Item name="exposure_value" label="实测接触浓度">
            <InputNumber min={0} style={{ width: 130 }} placeholder="可选" />
          </Form.Item>
          <Form.Item name="exposure_unit" label="单位">
            <Input style={{ width: 110 }} placeholder="mg/m3" allowClear />
          </Form.Item>
          <Form.Item name="scenario" label="接触场景">
            <Input style={{ width: 160 }} placeholder="工种 / 场景（可选）" allowClear />
          </Form.Item>
          <Form.Item>
            <Button
              type="primary"
              htmlType="submit"
              icon={<SearchOutlined />}
              loading={compareMutation.isPending}
            >
              开始对比
            </Button>
          </Form.Item>
        </Form>
        <Paragraph type="secondary" style={{ fontSize: 12, marginBottom: 0 }}>
          说明：对比结果由标准限值库（standard_limits）查表得出，不做模型推断；提供实测浓度时输出各体系越限判定。
        </Paragraph>
      </Card>

      {compareMutation.isPending ? (
        <div style={{ textAlign: 'center', padding: '24px 0' }}>
          <Spin />
          <Paragraph type="secondary" style={{ marginTop: 8 }}>正在查表对比...</Paragraph>
        </div>
      ) : null}

      {!result && !compareMutation.isPending ? (
        <Empty description="输入物质名称开始多标准限值对比" style={{ padding: '24px 0' }} />
      ) : null}

      {result ? (
        <>
          <Card size="small" title="对比概览">
            <Space size={16} wrap>
              <Tag bordered={false} color="processing">{result.substance}</Tag>
              {result.cas_no ? <Tag bordered={false}>CAS {result.cas_no}</Tag> : null}
              <Tag bordered={false}>
                匹配方式：
                {result.matched_by === 'name' ? '中文名' : result.matched_by === 'cas_no' ? 'CAS 号' : '英文名'}
              </Tag>
              <Tag bordered={false} color="cyan">
                共 {result.rows.length} 条限值记录
              </Tag>
            </Space>
            {result.unit_conversion?.notes ? (
              <Alert
                type="info"
                showIcon
                style={{ marginTop: 8 }}
                message="单位换算说明"
                description={result.unit_conversion.notes}
              />
            ) : null}
            {result.missing && result.missing.length > 0 ? (
              <Alert
                type="warning"
                showIcon
                style={{ marginTop: 8 }}
                message="部分体系无限值数据"
                description={result.missing.map((item) => `${STANDARD_SYSTEM_TEXT[item.standard_system] ?? item.standard_system}：${item.message}`).join('；')}
              />
            ) : null}
          </Card>

          <Card size="small" title="限值对照表">
            <Table<StandardLimit>
              rowKey="limit_id"
              size="small"
              columns={columns}
              dataSource={result.rows}
              pagination={false}
              scroll={{ x: 'max-content' }}
              locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="该物质在所选体系下无限值数据" /> }}
            />
          </Card>

          {result.comparison.length > 0 ? (
            <Card size="small" title="差异分析（宽松 ↔ 严格）">
              <Row gutter={[12, 12]}>
                {result.comparison.map((diff) => (
                  <Col key={diff.dimension} xs={24} md={12}>
                    <div
                      style={{
                        border: `1px solid ${diff.diff_ratio && diff.diff_ratio >= 2 ? '#ffa39e' : '#ffd591'}`,
                        background: diff.diff_ratio && diff.diff_ratio >= 2 ? '#fff1f0' : '#fffbe6',
                        borderRadius: 6,
                        padding: 12,
                        height: '100%',
                      }}
                    >
                      <Space size={8} wrap>
                        <Tag bordered={false} color="processing">{diff.dimension}</Tag>
                        {diff.diff_ratio !== null && diff.diff_ratio !== undefined ? (
                          <Text strong>差异倍数 {formatNumber(diff.diff_ratio)}</Text>
                        ) : null}
                      </Space>
                      <div style={{ marginTop: 8, fontSize: 13 }}>
                        <div>
                          最严：
                          <Text strong>
                            {diff.strictest
                              ? `${STANDARD_SYSTEM_TEXT[diff.strictest.standard_system] ?? diff.strictest.standard_system} ${formatNumber(diff.strictest.limit_value)}`
                              : '-'}
                          </Text>
                        </div>
                        <div>
                          最宽：
                          <Text strong>
                            {diff.loosest
                              ? `${STANDARD_SYSTEM_TEXT[diff.loosest.standard_system] ?? diff.loosest.standard_system} ${formatNumber(diff.loosest.limit_value)}`
                              : '-'}
                          </Text>
                        </div>
                      </div>
                      {diff.diff_note ? (
                        <Paragraph style={{ marginTop: 8, marginBottom: 0, fontSize: 12 }}>
                          {diff.diff_note}
                        </Paragraph>
                      ) : null}
                    </div>
                  </Col>
                ))}
              </Row>
            </Card>
          ) : null}

          {result.exposure_judgement.length > 0 ? (
            <Card size="small" title="实测接触浓度越限判定">
              <Table<StandardCompareResult['exposure_judgement'][number]>
                rowKey={(record) => `${record.standard_system}_${record.limit_type}`}
                size="small"
                pagination={false}
                dataSource={result.exposure_judgement}
                columns={[
                  {
                    title: '标准体系',
                    dataIndex: 'standard_system',
                    key: 'standard_system',
                    width: 160,
                    render: (value: StandardSystem) => STANDARD_SYSTEM_TEXT[value] ?? value,
                  },
                  { title: '限值类型', dataIndex: 'limit_type', key: 'limit_type', width: 110 },
                  { title: '实测值', dataIndex: 'exposure_value', key: 'exposure_value', width: 120, render: formatNumber },
                  { title: '限值', dataIndex: 'limit_value', key: 'limit_value', width: 120, render: formatNumber },
                  {
                    title: '比值',
                    dataIndex: 'ratio',
                    key: 'ratio',
                    width: 110,
                    render: (value: number | null) =>
                      value === null || value === undefined ? '-' : (
                        <Text type={value > 1 ? 'danger' : 'secondary'}>{formatNumber(value)}</Text>
                      ),
                  },
                  {
                    title: '判定',
                    dataIndex: 'verdict',
                    key: 'verdict',
                    width: 110,
                    render: (value: string) => {
                      const view = verdictView(value);
                      return <Tag bordered={false} color={view.color}>{view.text}</Tag>;
                    },
                  },
                ]}
              />
            </Card>
          ) : null}

          <Card size="small" title="下一步">
            <Text type="secondary">
              需要带置信度的综合评价结论时，请到「智能填报」对话输入：按 ACGIH 和 OSHA 对比
              {result.substance}的限值并评价（AI-05）
            </Text>
          </Card>
        </>
      ) : null}
    </div>
  );
}
