/** AI-05 多标准对比结果卡片（generation_type=standard_compare） */
import { Alert, Card, Space, Table, Tag, Typography } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { STANDARD_SYSTEM_TEXT } from '@/utils/constants';
import { asNumber, asRecordArray, asString, asStringArray, fieldAt, recordAt } from '@/utils/recordGuards';

const { Text, Paragraph } = Typography;

export interface StandardCompareCardProps {
  /** result 帧 filled_data */
  payload: Record<string, unknown>;
}

/** 限值行（结构宽容：仅渲染存在的字段） */
interface LimitRow {
  key: string;
  system: string;
  limitType: string;
  value: string;
}

/** 差异行 */
interface DiffRow {
  key: string;
  dimension: string;
  strictest: string;
  ratio: string;
  note: string;
}

/** 判定行 */
interface JudgementRow {
  key: string;
  system: string;
  ratio: number | null;
  verdict: string;
}

const SYSTEM_LABEL = (system: string): string => {
  const known = STANDARD_SYSTEM_TEXT[system as keyof typeof STANDARD_SYSTEM_TEXT];
  return known ?? system;
};

function verdictView(verdict: string): { text: string; color: string } {
  if (verdict === 'compliant') return { text: '符合', color: 'green' };
  if (verdict === 'exceed') return { text: '超标', color: 'red' };
  return { text: '无法判定', color: 'default' };
}

function formatValue(value: number | null, unit: string | null): string {
  if (value === null) return '-';
  const text = Number.isInteger(value) ? String(value) : String(Number(value.toFixed(4)));
  return unit ? `${text} ${unit}` : text;
}

export default function StandardCompareCard({ payload }: StandardCompareCardProps) {
  const substance = asString(fieldAt(payload, 'substance')) ?? '-';
  const systems = asStringArray(fieldAt(payload, 'systems'));
  const limits: LimitRow[] = asRecordArray(fieldAt(payload, 'limits')).map((item, index) => {
    const system = asString(fieldAt(item, 'standard_system')) ?? '-';
    const value = asNumber(fieldAt(item, 'limit_value'));
    const unit = asString(fieldAt(item, 'limit_unit'));
    return {
      key: `${system}_${asString(fieldAt(item, 'limit_type')) ?? index}`,
      system,
      limitType: asString(fieldAt(item, 'limit_type')) ?? '-',
      value: formatValue(value, unit),
    };
  });
  const comparison: DiffRow[] = asRecordArray(fieldAt(payload, 'comparison')).map((item, index) => {
    const strictest = recordAt(item, 'strictest');
    const ratio = asNumber(fieldAt(item, 'diff_ratio'));
    return {
      key: `${asString(fieldAt(item, 'dimension')) ?? 'dim'}_${index}`,
      dimension: asString(fieldAt(item, 'dimension')) ?? '-',
      strictest: strictest
        ? SYSTEM_LABEL(asString(fieldAt(strictest, 'standard_system')) ?? '-')
        : '-',
      ratio: ratio === null ? '-' : `${Number(ratio.toFixed(2))} 倍`,
      note: asString(fieldAt(item, 'diff_note')) ?? '',
    };
  });
  const judgement: JudgementRow[] = asRecordArray(fieldAt(payload, 'judgement')).map(
    (item, index) => ({
      key: `${asString(fieldAt(item, 'standard_system')) ?? 'sys'}_${index}`,
      system: SYSTEM_LABEL(asString(fieldAt(item, 'standard_system')) ?? '-'),
      ratio: asNumber(fieldAt(item, 'ratio')),
      verdict: asString(fieldAt(item, 'verdict')) ?? 'unknown',
    }),
  );
  const conclusion = asString(fieldAt(payload, 'llm_conclusion'));

  const limitColumns: ColumnsType<LimitRow> = [
    { title: '标准体系', dataIndex: 'system', key: 'system', width: 170 },
    { title: '限值类型', dataIndex: 'limitType', key: 'limitType', width: 110 },
    { title: '限值', dataIndex: 'value', key: 'value' },
  ];

  const diffColumns: ColumnsType<DiffRow> = [
    { title: '维度', dataIndex: 'dimension', key: 'dimension', width: 90 },
    { title: '最严标准', dataIndex: 'strictest', key: 'strictest', width: 140 },
    { title: '差异倍数', dataIndex: 'ratio', key: 'ratio', width: 110 },
    { title: '差异说明', dataIndex: 'note', key: 'note', ellipsis: true },
  ];

  return (
    <Card
      size="small"
      type="inner"
      title={`多标准限值对比 · ${substance}`}
      style={{ marginTop: 8 }}
    >
      <Space size={6} wrap style={{ marginBottom: 8 }}>
        {systems.map((system) => (
          <Tag key={system} bordered={false} color="geekblue">
            {SYSTEM_LABEL(system)}
          </Tag>
        ))}
      </Space>

      {limits.length > 0 ? (
        <Table<LimitRow>
          rowKey="key"
          size="small"
          columns={limitColumns}
          dataSource={limits}
          pagination={false}
        />
      ) : (
        <Alert type="warning" showIcon message="未匹配到标准限值数据（standard_limits 查表为空）" />
      )}

      {comparison.length > 0 ? (
        <Table<DiffRow>
          rowKey="key"
          size="small"
          columns={diffColumns}
          dataSource={comparison}
          pagination={false}
          style={{ marginTop: 8 }}
        />
      ) : null}

      {judgement.length > 0 ? (
        <div style={{ marginTop: 8 }}>
          <Text strong style={{ fontSize: 12 }}>接触判定</Text>
          <Space size={6} wrap style={{ marginTop: 4 }}>
            {judgement.map((item) => {
              const view = verdictView(item.verdict);
              return (
                <Tag key={item.key} bordered={false} color={view.color}>
                  {item.system}：{view.text}
                  {item.ratio !== null ? `（比值 ${Number(item.ratio.toFixed(2))}）` : ''}
                </Tag>
              );
            })}
          </Space>
        </div>
      ) : null}

      {conclusion ? (
        <Alert
          type="info"
          showIcon
          style={{ marginTop: 8 }}
          message="LLM 综合评价结论（限值以查表结果为准）"
          description={<Paragraph style={{ marginBottom: 0, whiteSpace: 'pre-wrap' }}>{conclusion}</Paragraph>}
        />
      ) : null}
    </Card>
  );
}
