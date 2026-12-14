/** 审核反馈统计看板（CF-04 S4）：状态汇总 / 类型与严重度分布 / Top 标签 / 趋势 / 模板聚合 / 优化建议 */
import { useQuery } from '@tanstack/react-query';
import { Button, Card, Col, Row, Space, Statistic, Table, Tag, Typography } from 'antd';
import { getFeedbackStats } from '@/api/optimization';
import type { FeedbackStats } from '@/types/optimization';
import type { FeedbackType } from '@/types/common';
import { FEEDBACK_TYPE_COLOR, FEEDBACK_TYPE_TEXT } from '@/utils/constants';
import QueryState from '@/components/common/QueryState';

const { Text, Paragraph } = Typography;

export interface FeedbackStatsPanelProps {
  /** 点击建议后带入优化任务创建表单 */
  onUseSuggestion: (text: string) => void;
}

export default function FeedbackStatsPanel({ onUseSuggestion }: FeedbackStatsPanelProps) {
  const statsQuery = useQuery({
    queryKey: ['feedback-stats'],
    queryFn: getFeedbackStats,
  });
  const stats = statsQuery.data;

  return (
    <QueryState
      status={statsQuery.status}
      error={statsQuery.error}
      hasData={Boolean(stats)}
      isEmpty={!stats}
      onRetry={() => statsQuery.refetch()}
      emptyText="暂无反馈数据"
    >
      {stats ? (
        <Row gutter={[12, 12]}>
          <Col xs={12} md={6}>
            <Card size="small"><Statistic title="反馈总数" value={stats.total} /></Card>
          </Col>
          <Col xs={12} md={6}>
            <Card size="small">
              <Statistic title="待处理" value={stats.open} valueStyle={{ color: '#d48806' }} />
            </Card>
          </Col>
          <Col xs={12} md={6}>
            <Card size="small">
              <Statistic title="已采纳" value={stats.applied} valueStyle={{ color: '#3f8600' }} />
            </Card>
          </Col>
          <Col xs={12} md={6}>
            <Card size="small"><Statistic title="已忽略" value={stats.dismissed} /></Card>
          </Col>

          <Col xs={24} md={12}>
            <Card size="small" title="按错误类型分布">
              <Space size={6} wrap>
                {Object.entries(stats.by_type).map(([type, count]) => (
                  <Tag key={type} bordered={false} color={FEEDBACK_TYPE_COLOR[type as FeedbackType]}>
                    {FEEDBACK_TYPE_TEXT[type as FeedbackType] ?? type}：{count}
                  </Tag>
                ))}
              </Space>
            </Card>
          </Col>
          <Col xs={24} md={12}>
            <Card size="small" title="按严重度分布">
              <Space size={6} wrap>
                {Object.entries(stats.by_severity).map(([severity, count]) => (
                  <Tag
                    key={severity}
                    bordered={false}
                    color={severity === 'error' ? 'red' : severity === 'warning' ? 'orange' : 'blue'}
                  >
                    {severity}：{count}
                  </Tag>
                ))}
              </Space>
            </Card>
          </Col>

          <Col xs={24} md={12}>
            <Card size="small" title="Top 错误标签">
              <Space size={6} wrap>
                {stats.top_tags.map((item) => (
                  <Tag key={item.tag} bordered={false} color="volcano">
                    {item.tag}（{item.count}）
                  </Tag>
                ))}
              </Space>
            </Card>
          </Col>
          <Col xs={24} md={12}>
            <Card size="small" title="反馈趋势（近月）">
              <Space size={16} wrap>
                {stats.trend.map((item) => (
                  <Statistic key={item.month} title={item.month} value={item.count} />
                ))}
              </Space>
            </Card>
          </Col>

          <Col xs={24} md={12}>
            <Card size="small" title="按模板聚合">
              <Table<FeedbackStats['by_template'][number]>
                rowKey="template_id"
                size="small"
                pagination={false}
                dataSource={stats.by_template}
                columns={[
                  { title: '模板', dataIndex: 'name', key: 'name', ellipsis: true },
                  { title: '反馈数', dataIndex: 'count', key: 'count', width: 90 },
                  {
                    title: '高频错误字段',
                    dataIndex: 'top_error_field',
                    key: 'top_error_field',
                    ellipsis: true,
                    render: (v: string | null) => v ?? '-',
                  },
                ]}
              />
            </Card>
          </Col>
          <Col xs={24} md={12}>
            <Card size="small" title="优化建议">
              {stats.suggestions.length === 0 ? (
                <Paragraph type="secondary">暂无建议</Paragraph>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  {stats.suggestions.map((item) => (
                    <div key={`${item.priority}_${item.text.slice(0, 12)}`}>
                      <Tag bordered={false} color="gold">优先级 {item.priority}</Tag>
                      <Text style={{ fontSize: 13 }}>{item.text}</Text>
                      <Button size="small" type="link" onClick={() => onUseSuggestion(item.text)}>
                        带入优化任务
                      </Button>
                    </div>
                  ))}
                </div>
              )}
            </Card>
          </Col>
        </Row>
      ) : null}
    </QueryState>
  );
}
