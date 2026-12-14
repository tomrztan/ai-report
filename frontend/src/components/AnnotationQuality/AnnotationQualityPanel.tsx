/** 标注质量控制面板（AN-04）：规范检查 / 一致性验证 / 质量评分 / 检查历史 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Alert,
  Button,
  Card,
  Descriptions,
  Drawer,
  Input,
  Modal,
  Select,
  Space,
  Statistic,
  Table,
  Tag,
  Typography,
  message,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { ExperimentOutlined, ReloadOutlined, SafetyOutlined } from '@ant-design/icons';
import {
  getAnnotationQuality,
  listAnnotationTasks,
  runAnnotationConsistencyCheck,
  runAnnotationSpecCheck,
} from '@/api/annotation';
import { notifyError } from '@/api/http';
import type {
  AnnotationConsistencyCheckPayload,
  AnnotationQualityCheckRecord,
  AnnotationSpecCheckPayload,
} from '@/types/annotation';
import { ANNOTATION_QUALITY_CHECK_TYPE_TEXT, ANNOTATION_STATUS_TEXT } from '@/utils/constants';
import { formatConfidence, formatDateTime } from '@/utils/format';
import ConfidenceTag from '@/components/common/ConfidenceTag';
import QueryState from '@/components/common/QueryState';

const { Text, Paragraph } = Typography;

export interface AnnotationQualityPanelProps {
  open: boolean;
  annotationId: string | null;
  onClose: () => void;
}

/** 一致性验证方式 */
const METHOD_OPTIONS = [
  { value: 'cohen_kappa', label: 'Cohen Kappa（两人交叉）' },
  { value: 'fleiss_kappa', label: 'Fleiss Kappa（多人交叉）' },
  { value: 'cross_annotation', label: '人机交叉对照' },
];

export default function AnnotationQualityPanel({
  open,
  annotationId,
  onClose,
}: AnnotationQualityPanelProps) {
  const queryClient = useQueryClient();
  const [sampleSize, setSampleSize] = useState<number | undefined>(undefined);
  const [method, setMethod] = useState<AnnotationConsistencyCheckPayload['method']>(undefined);
  const [referenceIds, setReferenceIds] = useState<string[]>([]);
  const [detail, setDetail] = useState<AnnotationQualityCheckRecord | null>(null);

  const overviewQuery = useQuery({
    queryKey: ['annotation-quality', annotationId],
    queryFn: () => getAnnotationQuality(annotationId as string),
    enabled: open && Boolean(annotationId),
  });

  // 对照标注候选：一次取 50 条（label 携带资料与状态），本地模糊过滤
  const referenceOptionsQuery = useQuery({
    queryKey: ['annotation-reference-options'],
    queryFn: () => listAnnotationTasks({ page: 1, page_size: 50 }),
    enabled: open,
    staleTime: 30_000,
  });

  const specCheckMutation = useMutation({
    mutationFn: (payload: AnnotationSpecCheckPayload) =>
      runAnnotationSpecCheck(annotationId as string, payload),
    onSuccess: (record) => {
      message[record.passed ? 'success' : 'warning'](
        `规范检查完成：${record.issue_count} 个问题，质量评分 ${formatConfidence(record.quality_score)}`,
      );
      queryClient.invalidateQueries({ queryKey: ['annotation-quality', annotationId] });
    },
    onError: notifyError,
  });

  const consistencyMutation = useMutation({
    mutationFn: (payload: AnnotationConsistencyCheckPayload) =>
      runAnnotationConsistencyCheck(annotationId as string, payload),
    onSuccess: (record) => {
      message[record.passed ? 'success' : 'warning'](
        `一致性验证完成：Kappa ${record.kappa ?? '-'}，一致率 ${formatConfidence(record.agreement_ratio)}`,
      );
      queryClient.invalidateQueries({ queryKey: ['annotation-quality', annotationId] });
    },
    onError: notifyError,
  });

  const overview = overviewQuery.data;
  const history = overview?.history ?? [];

  const historyColumns: ColumnsType<AnnotationQualityCheckRecord> = [
    {
      title: '检查类型',
      dataIndex: 'check_type',
      key: 'check_type',
      width: 120,
      render: (value: AnnotationQualityCheckRecord['check_type']) => (
        <Tag bordered={false} color="purple">{ANNOTATION_QUALITY_CHECK_TYPE_TEXT[value] ?? value}</Tag>
      ),
    },
    { title: '方式', dataIndex: 'method', key: 'method', width: 130, ellipsis: true },
    { title: '抽样', dataIndex: 'sample_size', key: 'sample_size', width: 80 },
    { title: '问题数', dataIndex: 'issue_count', key: 'issue_count', width: 80 },
    {
      title: '评分 / Kappa',
      key: 'score',
      width: 150,
      render: (_, record) => (
        <Space size={4} wrap>
          {record.quality_score !== null ? (
            <ConfidenceTag score={record.quality_score} showScore />
          ) : null}
          {record.kappa !== null ? <Tag bordered={false}>Kappa {record.kappa.toFixed(2)}</Tag> : null}
        </Space>
      ),
    },
    {
      title: '结论',
      dataIndex: 'passed',
      key: 'passed',
      width: 90,
      render: (value: boolean) => (
        <Tag bordered={false} color={value ? 'green' : 'red'}>{value ? '通过' : '未通过'}</Tag>
      ),
    },
    { title: '检查时间', dataIndex: 'checked_at', key: 'checked_at', width: 150, render: (value) => formatDateTime(value) },
    {
      title: '操作',
      key: 'action',
      width: 80,
      render: (_, record) => (
        <Button type="link" size="small" onClick={() => setDetail(record)}>
          明细
        </Button>
      ),
    },
  ];

  return (
    <Drawer
      title="标注质量控制（AN-04）"
      placement="right"
      width={820}
      open={open}
      onClose={onClose}
      styles={{ body: { padding: 16 } }}
      destroyOnClose
    >
      <Space size={8} wrap style={{ marginBottom: 12 }}>
        <Button
          type="primary"
          icon={<SafetyOutlined />}
          loading={specCheckMutation.isPending}
          disabled={!annotationId}
          onClick={() => specCheckMutation.mutate({ check_type: 'spec_check', sample_size: sampleSize })}
        >
          发起规范检查
        </Button>
        <Button
          icon={<ExperimentOutlined />}
          loading={consistencyMutation.isPending}
          disabled={!annotationId}
          onClick={() =>
            consistencyMutation.mutate({
              method,
              sample_size: sampleSize,
              reference_annotation_ids: referenceIds.length ? referenceIds : undefined,
            })
          }
        >
          发起一致性验证
        </Button>
        <Select
          placeholder="验证方式"
          allowClear
          style={{ width: 200 }}
          options={METHOD_OPTIONS}
          value={method}
          onChange={(value) => setMethod(value)}
        />
        <Select
          mode="multiple"
          showSearch
          allowClear
          maxTagCount={1}
          placeholder="对照标注（可输入模糊匹配，可选）"
          style={{ width: 300 }}
          loading={referenceOptionsQuery.isFetching}
          value={referenceIds}
          onChange={(value) => setReferenceIds(value)}
          options={(referenceOptionsQuery.data?.items ?? [])
            .filter((task) => task.annotation_task_id !== annotationId)
            .map((task) => ({
              value: task.annotation_task_id,
              label: `${task.annotation_task_id.slice(0, 8)}…（${task.material_id.slice(0, 8)}…｜${
                ANNOTATION_STATUS_TEXT[task.status] ?? task.status
              }）`,
            }))}
        />
        <Input
          placeholder="抽样数量（默认全量）"
          style={{ width: 150 }}
          value={sampleSize === undefined ? '' : String(sampleSize)}
          onChange={(event) => {
            const parsed = Number(event.target.value);
            setSampleSize(Number.isFinite(parsed) && event.target.value !== '' ? parsed : undefined);
          }}
        />
        <Button icon={<ReloadOutlined />} onClick={() => overviewQuery.refetch()} />
      </Space>

      <QueryState
        status={overviewQuery.status}
        error={overviewQuery.error}
        hasData={Boolean(overview)}
        isEmpty={!overview}
        onRetry={() => overviewQuery.refetch()}
        emptyText="暂无质量概览"
      >
        {overview ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <Card size="small">
              <Space size={32} wrap>
                <Statistic title="标注条数" value={overview.annotation_count} />
                <Statistic
                  title="平均置信度"
                  value={overview.avg_confidence === null ? '-' : (overview.avg_confidence * 100).toFixed(1)}
                  suffix="%"
                />
                <Statistic
                  title="质量评分（阈值 0.85）"
                  value={overview.latest.quality_score === null ? '-' : (overview.latest.quality_score * 100).toFixed(1)}
                  suffix="%"
                  valueStyle={
                    overview.latest.passed === false ? { color: '#cf1322' } : { color: '#3f8600' }
                  }
                />
                {overview.latest.passed !== null ? (
                  <Tag bordered={false} color={overview.latest.passed ? 'green' : 'red'}>
                    {overview.latest.passed ? '质量达标' : '低于阈值，建议返工'}
                  </Tag>
                ) : null}
              </Space>
            </Card>

            {overview.latest.consistency_check ? (
              <Alert
                type={overview.latest.consistency_check.passed ? 'success' : 'warning'}
                showIcon
                message={`最近一致性验证：${overview.latest.consistency_check.method}，Kappa ${overview.latest.consistency_check.kappa ?? '-'}，一致率 ${formatConfidence(overview.latest.consistency_check.agreement_ratio)}`}
              />
            ) : null}

            {overview.latest.spec_check?.result.suggestion &&
            overview.latest.spec_check.result.suggestion.rework_annotation_ids.length > 0 ? (
              <Alert
                type="warning"
                showIcon
                message={`建议返工 ${overview.latest.spec_check.result.suggestion.rework_annotation_ids.length} 条标注`}
                description={overview.latest.spec_check.result.suggestion.rework_annotation_ids.join('、')}
              />
            ) : null}

            <Card size="small" title={`检查历史（${history.length}）`}>
              <Table<AnnotationQualityCheckRecord>
                rowKey="check_id"
                size="small"
                columns={historyColumns}
                dataSource={history}
                pagination={false}
                scroll={{ x: 'max-content' }}
              />
            </Card>
          </div>
        ) : null}
      </QueryState>

      <Modal
        title={detail ? `检查明细 · ${ANNOTATION_QUALITY_CHECK_TYPE_TEXT[detail.check_type]}` : '检查明细'}
        open={Boolean(detail)}
        onCancel={() => setDetail(null)}
        footer={<Button onClick={() => setDetail(null)}>关闭</Button>}
        width={680}
        destroyOnClose
      >
        {detail ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <Descriptions
              size="small"
              bordered
              column={2}
              items={[
                { key: 'id', label: 'check_id', children: detail.check_id },
                { key: 'type', label: '类型', children: ANNOTATION_QUALITY_CHECK_TYPE_TEXT[detail.check_type] },
                { key: 'method', label: '方式', children: detail.method },
                { key: 'by', label: '执行方', children: detail.checked_by },
                { key: 'sample', label: '抽样数', children: detail.sample_size },
                { key: 'issues', label: '问题数', children: detail.issue_count },
                { key: 'score', label: '质量评分', children: formatConfidence(detail.quality_score) },
                { key: 'trace', label: 'trace_id', children: detail.trace_id ?? '-' },
              ]}
            />

            {detail.result.violations && detail.result.violations.length > 0 ? (
              <Table
                rowKey={(record) => `${record.annotation_id}_${record.rule}_${record.field ?? ''}`}
                size="small"
                pagination={false}
                dataSource={detail.result.violations}
                columns={[
                  { title: '标注 ID', dataIndex: 'annotation_id', key: 'annotation_id', ellipsis: true },
                  { title: '规则', dataIndex: 'rule', key: 'rule' },
                  { title: '字段', dataIndex: 'field', key: 'field', render: (v: string | null) => v ?? '-' },
                  { title: '次数', dataIndex: 'count', key: 'count', width: 80 },
                ]}
              />
            ) : null}

            {detail.result.mismatch_pairs && detail.result.mismatch_pairs.length > 0 ? (
              <Table
                rowKey={(record) => `${record.annotation_id}_${record.field}`}
                size="small"
                pagination={false}
                dataSource={detail.result.mismatch_pairs}
                columns={[
                  { title: '标注', dataIndex: 'annotation_id', key: 'annotation_id', ellipsis: true },
                  { title: '字段', dataIndex: 'field', key: 'field', width: 110 },
                  { title: '标注值', dataIndex: 'a', key: 'a', width: 120 },
                  { title: '对照值', dataIndex: 'b', key: 'b', width: 120 },
                ]}
              />
            ) : null}

            {detail.result.confidence_distribution ? (
              <div>
                <Text strong style={{ fontSize: 12 }}>置信度分布</Text>
                <Space size={6} wrap style={{ marginTop: 4 }}>
                  {Object.entries(detail.result.confidence_distribution).map(([bucket, count]) => (
                    <Tag key={bucket} bordered={false}>{`${bucket}：${count}`}</Tag>
                  ))}
                </Space>
              </div>
            ) : null}

            {detail.result.suggestion?.retrain_suggestion ? (
              <Paragraph type="warning" style={{ marginBottom: 0 }}>
                建议将本次返工语料回流模型优化（CF-05），可在「模型优化」页创建优化任务。
              </Paragraph>
            ) : null}
          </div>
        ) : null}
      </Modal>
    </Drawer>
  );
}
