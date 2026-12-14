/** 置信度审核（CF-01~03）：分级筛选 / 统计看板 / 审核弹窗 */
import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  Button,
  Card,
  Col,
  Progress,
  Row,
  Select,
  Slider,
  Space,
  Statistic,
  Table,
  Tag,
  Typography,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { ReloadOutlined } from '@ant-design/icons';
import { Link } from 'react-router-dom';
import { getAuditStats, getFieldLabelStats, listAudits } from '@/api/audit';
import type { AuditItem } from '@/types/audit';
import type { GenerationType, ReviewStatus, ReviewStrategy } from '@/types/common';
import { CONFIDENCE_LEVEL_COLOR, REVIEW_STATUS_TEXT, REVIEW_STRATEGY_SHORT_TEXT, confidenceLevel } from '@/utils/confidence';
import { GENERATION_TYPE_TEXT } from '@/utils/constants';
import TaskIdSelect from '@/components/common/TaskIdSelect';
import { formatConfidence, formatDateTime } from '@/utils/format';
import PageContainer from '@/components/common/PageContainer';
import QueryState from '@/components/common/QueryState';
import AuditModal from '@/components/AuditModal/AuditModal';
import styles from './AuditsPage.module.css';

const { Text } = Typography;

interface AuditQuery {
  status?: ReviewStatus;
  review_strategy?: ReviewStrategy;
  confidence_min?: number;
  confidence_max?: number;
  generation_type?: string;
  task_id?: string;
  page: number;
  page_size: number;
}

export default function AuditsPage() {
  const [query, setQuery] = useState<AuditQuery>({ page: 1, page_size: 20 });
  const [activeId, setActiveId] = useState<string | null>(null);

  const listQuery = useQuery({
    queryKey: ['audits', query],
    queryFn: () => listAudits({ ...query, generation_type: query.generation_type as GenerationType | undefined }),
  });

  const statsQuery = useQuery({
    queryKey: ['audit-stats'],
    queryFn: getAuditStats,
  });

  // 字段标注真值准确率（准确率真值闭环：total 为跨模板汇总）
  const labelStatsQuery = useQuery({
    queryKey: ['field-label-stats'],
    queryFn: () => getFieldLabelStats(),
  });

  const columns: ColumnsType<AuditItem> = [
    {
      title: '审核对象 ID（audit_id）',
      dataIndex: 'audit_id',
      key: 'audit_id',
      width: 280,
      render: (value: string) => (
        <Button type="link" size="small" style={{ paddingInlineStart: 0 }} onClick={() => setActiveId(value)}>
          {value}
        </Button>
      ),
    },
    {
      title: '生成类型',
      dataIndex: 'generation_type',
      key: 'generation_type',
      width: 130,
      render: (value: string) => (
        <Tag bordered={false} color="blue">
          {GENERATION_TYPE_TEXT[value as keyof typeof GENERATION_TYPE_TEXT] ?? value}
        </Tag>
      ),
    },
    {
      title: '置信度',
      dataIndex: 'confidence_score',
      key: 'confidence_score',
      width: 150,
      sorter: (a, b) => a.confidence_score - b.confidence_score,
      render: (value: number) => {
        const level = confidenceLevel(value);
        return (
          <Space size={6}>
            <Progress
              percent={Math.round(value * 100)}
              size="small"
              style={{ width: 80 }}
              strokeColor={level === 'high' ? '#52c41a' : level === 'medium' ? '#faad14' : '#ff4d4f'}
              showInfo={false}
            />
            <Tag bordered={false} color={CONFIDENCE_LEVEL_COLOR[level]}>
              {formatConfidence(value)}
            </Tag>
          </Space>
        );
      },
    },
    {
      title: '审核策略',
      dataIndex: 'review_strategy',
      key: 'review_strategy',
      width: 120,
      render: (value: ReviewStrategy) => REVIEW_STRATEGY_SHORT_TEXT[value],
    },
    {
      title: '审核状态',
      dataIndex: 'review_status',
      key: 'review_status',
      width: 110,
      render: (value: ReviewStatus) => (
        <Tag
          bordered={false}
          color={
            value === 'approved' || value === 'auto_approved'
              ? 'green'
              : value === 'rejected'
                ? 'red'
                : 'gold'
          }
        >
          {REVIEW_STATUS_TEXT[value]}
        </Tag>
      ),
    },
    {
      title: '检测任务',
      dataIndex: 'task_id',
      key: 'task_id',
      width: 150,
      render: (value: string | null) =>
        value ? <Link to={`/tasks/${value}`}>{value.slice(0, 12)}…</Link> : '-',
    },
    { title: '创建时间', dataIndex: 'created_at', key: 'created_at', width: 150, render: (value) => formatDateTime(value) },
    {
      title: '操作',
      key: 'action',
      width: 100,
      render: (_, record) => (
        <Button
          type="link"
          size="small"
          disabled={record.review_status === 'auto_approved'}
          onClick={() => setActiveId(record.audit_id)}
        >
          审核
        </Button>
      ),
    },
  ];

  const stats = statsQuery.data;
  const labelTotal = labelStatsQuery.data?.total;
  const hasFieldLabels =
    labelTotal !== undefined && labelTotal.correct + labelTotal.wrong + labelTotal.unknown > 0;

  return (
    <PageContainer
      title="置信度审核"
      description="≥0.95 自动通过 · 0.85~0.94 抽样审核 · <0.85 强制人工审核（CF-01/02/03）"
      extra={
        <Button icon={<ReloadOutlined />} onClick={() => listQuery.refetch()}>
          刷新
        </Button>
      }
    >
      <Row gutter={[12, 12]}>
        <Col xs={24} md={4}>
          <Card size="small">
            <Statistic title="待审核总数" value={stats?.pending_total ?? 0} />
          </Card>
        </Col>
        <Col xs={24} md={4}>
          <Card size="small">
            <Statistic
              title="平均置信度"
              value={stats ? (stats.avg_confidence * 100).toFixed(1) : 0}
              suffix="%"
            />
          </Card>
        </Col>
        <Col xs={24} md={4}>
          <Card size="small">
            <Statistic
              title="真值准确率"
              value={hasFieldLabels ? `${(labelTotal.accuracy * 100).toFixed(1)}%` : '暂无标注'}
            />
          </Card>
        </Col>
        <Col xs={24} md={12}>
          <Card size="small" title="按审核策略分布" className={styles.statCard}>
            <div className={styles.strategyRow}>
              {(['auto_approve', 'sampling_review', 'manual_review'] as ReviewStrategy[]).map((strategy) => (
                <Button
                  key={strategy}
                  size="small"
                  type={query.review_strategy === strategy ? 'primary' : 'default'}
                  onClick={() =>
                    setQuery((prev) => ({
                      ...prev,
                      review_strategy: prev.review_strategy === strategy ? undefined : strategy,
                      page: 1,
                    }))
                  }
                >
                  {REVIEW_STRATEGY_SHORT_TEXT[strategy]}：{stats?.by_strategy?.[strategy] ?? 0}
                </Button>
              ))}
            </div>
          </Card>
        </Col>
      </Row>

      {stats && stats.distribution.length > 0 ? (
        <Card size="small" title="置信度分布" style={{ marginTop: 12 }}>
          <div className={styles.distributionRow}>
            {stats.distribution.map((bucket) => (
              <div key={bucket.bucket} className={styles.distributionItem}>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  {bucket.bucket}
                </Text>
                <Progress
                  percent={Math.round((bucket.count / Math.max(1, stats.distribution.reduce((sum, item) => sum + item.count, 0))) * 100)}
                  size="small"
                  strokeColor={CONFIDENCE_LEVEL_COLOR[confidenceLevel(Number(bucket.bucket.slice(0, 4)) || 0)]}
                  format={() => bucket.count}
                />
              </div>
            ))}
          </div>
        </Card>
      ) : null}

      <Card size="small" title="筛选" style={{ marginTop: 12 }}>
        <Space size={12} wrap>
          <Select
            placeholder="审核状态"
            allowClear
            style={{ width: 150 }}
            options={Object.entries(REVIEW_STATUS_TEXT).map(([value, label]) => ({ value, label }))}
            onChange={(value) => setQuery((prev) => ({ ...prev, status: value, page: 1 }))}
          />
          <Select
            placeholder="生成类型"
            allowClear
            style={{ width: 160 }}
            options={Object.entries(GENERATION_TYPE_TEXT).map(([value, label]) => ({ value, label }))}
            onChange={(value) => setQuery((prev) => ({ ...prev, generation_type: value, page: 1 }))}
          />
          <div className={styles.confidenceFilter}>
            <Text type="secondary" style={{ fontSize: 12 }}>
              置信度区间
            </Text>
            <Slider
              range
              min={0}
              max={1}
              step={0.05}
              style={{ width: 180 }}
              value={[query.confidence_min ?? 0, query.confidence_max ?? 1]}
              onAfterChange={(value) =>
                setQuery((prev) => ({
                  ...prev,
                  confidence_min: value[0] > 0 ? value[0] : undefined,
                  confidence_max: value[1] < 1 ? value[1] : undefined,
                  page: 1,
                }))
              }
            />
          </div>
          <TaskIdSelect
            value={query.task_id}
            onChange={(value) => setQuery((prev) => ({ ...prev, task_id: value, page: 1 }))}
            width={280}
          />
        </Space>
      </Card>

      <QueryState
        status={listQuery.status}
        error={listQuery.error}
        hasData={Boolean(listQuery.data)}
        isEmpty={(listQuery.data?.items ?? []).length === 0}
        onRetry={() => listQuery.refetch()}
        emptyText="暂无审核任务"
      >
        <Table<AuditItem>
          rowKey="audit_id"
          columns={columns}
          dataSource={listQuery.data?.items ?? []}
          loading={listQuery.isFetching}
          size="middle"
          scroll={{ x: 'max-content' }}
          pagination={{
            current: listQuery.data?.page ?? 1,
            pageSize: listQuery.data?.page_size ?? 20,
            total: listQuery.data?.total ?? 0,
            showSizeChanger: true,
            showTotal: (total) => <Text type="secondary">共 {total} 条</Text>,
            onChange: (page, pageSize) => setQuery((prev) => ({ ...prev, page, page_size: pageSize })),
          }}
        />
      </QueryState>

      <AuditModal open={Boolean(activeId)} auditId={activeId} onClose={() => setActiveId(null)} onReviewed={() => listQuery.refetch()} />
    </PageContainer>
  );
}
