/** AI-06 异常数据分析结果卡片（generation_type=data_analysis） */
import { Alert, Card, List, Space, Statistic, Table, Tag, Typography } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { asNumber, asRecordArray, asString, asStringArray, fieldAt, recordAt } from '@/utils/recordGuards';

const { Text, Paragraph } = Typography;

export interface DataAnalysisCardProps {
  /** result 帧 filled_data */
  payload: Record<string, unknown>;
}

interface AbnormalRow {
  key: string;
  seq: string;
  samplePoint: string;
  metric: string;
  value: string;
  issue: string;
  standardRef: string;
  severity: string;
}

const ISSUE_TEXT: Record<string, string> = {
  zero_value: '零值可疑',
  duration_below_standard: '采样时长不足',
  negative_value: '负值异常',
  above_limit: '超过限值',
  below_lod: '低于检出限',
  outlier: '离群值',
};

const SEVERITY_VIEW: Record<string, { text: string; color: string }> = {
  error: { text: '严重', color: 'red' },
  warning: { text: '警告', color: 'orange' },
  info: { text: '提示', color: 'blue' },
};

function formatValue(value: number | null): string {
  if (value === null) return '-';
  return Number.isInteger(value) ? String(value) : String(Number(value.toFixed(4)));
}

export default function DataAnalysisCard({ payload }: DataAnalysisCardProps) {
  const abnormalities: AbnormalRow[] = asRecordArray(fieldAt(payload, 'abnormalities')).map(
    (item, index) => {
      const value = asNumber(fieldAt(item, 'value'));
      return {
        key: `${asString(fieldAt(item, 'seq')) ?? index}`,
        seq: asString(fieldAt(item, 'seq')) ?? String(index + 1),
        samplePoint: asString(fieldAt(item, 'sample_point')) ?? '-',
        metric: asString(fieldAt(item, 'metric')) ?? '-',
        value: formatValue(value),
        issue: asString(fieldAt(item, 'issue')) ?? '-',
        standardRef: asString(fieldAt(item, 'standard_ref')) ?? '',
        severity: asString(fieldAt(item, 'severity')) ?? 'info',
      };
    },
  );
  const causeAnalysis = asString(fieldAt(payload, 'cause_analysis'));
  const suggestions = asStringArray(fieldAt(payload, 'suggestions'));
  const quality = recordAt(payload, 'data_quality');
  const totalRecords = quality ? asNumber(fieldAt(quality, 'total_records')) : null;
  const abnormalCount = quality ? asNumber(fieldAt(quality, 'abnormal_count')) : null;
  const abnormalRatio = quality ? asNumber(fieldAt(quality, 'abnormal_ratio')) : null;

  const columns: ColumnsType<AbnormalRow> = [
    { title: '序号', dataIndex: 'seq', key: 'seq', width: 70 },
    { title: '采样点', dataIndex: 'samplePoint', key: 'samplePoint', width: 150, ellipsis: true },
    { title: '指标', dataIndex: 'metric', key: 'metric', width: 140, ellipsis: true },
    { title: '数值', dataIndex: 'value', key: 'value', width: 100 },
    {
      title: '异常类型',
      dataIndex: 'issue',
      key: 'issue',
      width: 150,
      render: (value: string) => ISSUE_TEXT[value] ?? value,
    },
    {
      title: '严重度',
      dataIndex: 'severity',
      key: 'severity',
      width: 90,
      render: (value: string) => {
        const view = SEVERITY_VIEW[value] ?? { text: value, color: 'default' };
        return <Tag bordered={false} color={view.color}>{view.text}</Tag>;
      },
    },
    {
      title: '依据',
      dataIndex: 'standardRef',
      key: 'standardRef',
      ellipsis: true,
      render: (value: string) => value || '-',
    },
  ];

  return (
    <Card size="small" type="inner" title="采样数据异常分析" style={{ marginTop: 8 }}>
      {quality ? (
        <Space size={24} wrap style={{ marginBottom: 8 }}>
          <Statistic title="记录总数" value={totalRecords ?? '-'} />
          <Statistic
            title="异常项"
            value={abnormalCount ?? '-'}
            valueStyle={abnormalCount && abnormalCount > 0 ? { color: '#cf1322' } : undefined}
          />
          <Statistic
            title="异常占比"
            value={abnormalRatio === null ? '-' : Number((abnormalRatio * 100).toFixed(2))}
            suffix="%"
          />
        </Space>
      ) : null}

      {abnormalities.length > 0 ? (
        <Table<AbnormalRow>
          rowKey="key"
          size="small"
          columns={columns}
          dataSource={abnormalities}
          pagination={false}
          scroll={{ x: 'max-content' }}
        />
      ) : (
        <Alert type="success" showIcon message="未发现明显异常数据" />
      )}

      {causeAnalysis ? (
        <Alert
          type="warning"
          showIcon
          style={{ marginTop: 8 }}
          message="原因分析"
          description={<Paragraph style={{ marginBottom: 0, whiteSpace: 'pre-wrap' }}>{causeAnalysis}</Paragraph>}
        />
      ) : null}

      {suggestions.length > 0 ? (
        <div style={{ marginTop: 8 }}>
          <Text strong style={{ fontSize: 12 }}>处置建议</Text>
          <List
            size="small"
            dataSource={suggestions}
            renderItem={(item, index) => (
              <List.Item style={{ padding: '4px 0' }}>
                <Text style={{ fontSize: 13 }}>{index + 1}. {item}</Text>
              </List.Item>
            )}
          />
        </div>
      ) : null}
    </Card>
  );
}
