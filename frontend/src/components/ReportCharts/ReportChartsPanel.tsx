/** 报告图表面板（RO-03）：生成入口 / 图表列表（缩略图 + 状态）/ 大图预览（前端只展示后端 PNG） */
import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  Alert,
  Button,
  Card,
  Col,
  Empty,
  Modal,
  Popconfirm,
  Row,
  Space,
  Tag,
  Tooltip,
  Typography,
  message,
} from 'antd';
import { BarChartOutlined, DeleteOutlined, EyeOutlined, PlusOutlined, ReloadOutlined } from '@ant-design/icons';
import {
  deleteReportChart,
  fetchReportChartImage,
  listReportCharts,
  updateReportChart,
} from '@/api/report';
import { notifyError } from '@/api/http';
import type { ReportChart } from '@/types/report';
import { BATCH_LIMITS } from '@/types/common';
import { CHART_TYPE_TEXT, GENERATION_STATUS_COLOR, GENERATION_STATUS_TEXT } from '@/utils/constants';
import { formatDateTime } from '@/utils/format';
import StatusTag from '@/components/common/StatusTag';
import QueryState from '@/components/common/QueryState';
import ChartCreateModal from './ChartCreateModal';

const { Text, Paragraph } = Typography;

export interface ReportChartsPanelProps {
  reportId: string;
}

/** 图表缩略图：通过 P3 接口取图片流（需鉴权头，不能用 <img src> 直连） */
function ChartThumb({ reportId, chart, onPreview }: { reportId: string; chart: ReportChart; onPreview: (chart: ReportChart) => void }) {
  const imageQuery = useQuery({
    queryKey: ['report-chart-image', reportId, chart.chart_id],
    queryFn: () => fetchReportChartImage(reportId, chart.chart_id, `chart-${chart.chart_id}.${chart.image_format ?? 'png'}`),
    enabled: chart.generation_status === 'generated',
    staleTime: 5 * 60_000,
    retry: 0,
  });

  // blob → objectURL：创建与释放配对（数据变化 / 卸载时 revoke，避免泄漏）
  const [objectUrl, setObjectUrl] = useState<string | null>(null);
  useEffect(() => {
    if (!imageQuery.data) {
      setObjectUrl(null);
      return;
    }
    const url = URL.createObjectURL(imageQuery.data.blob);
    setObjectUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [imageQuery.data]);

  return (
    <div
      style={{
        border: '1px solid #f0f0f0',
        borderRadius: 6,
        padding: 8,
        background: '#fff',
        display: 'flex',
        flexDirection: 'column',
        gap: 6,
        minHeight: 180,
      }}
    >
      <Space size={6} wrap style={{ justifyContent: 'space-between', width: '100%' }}>
        <Text strong ellipsis style={{ maxWidth: 150 }}>
          {chart.chart_seq}. {chart.title}
        </Text>
        <StatusTag
          value={chart.generation_status}
          textMap={GENERATION_STATUS_TEXT}
          colorMap={GENERATION_STATUS_COLOR}
        />
      </Space>
      <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', flex: 1 }}>
        {chart.generation_status !== 'generated' ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={GENERATION_STATUS_TEXT[chart.generation_status]} />
        ) : imageQuery.isLoading ? (
          <Text type="secondary" style={{ fontSize: 12 }}>图片加载中...</Text>
        ) : objectUrl ? (
          <img
            src={objectUrl}
            alt={chart.title}
            style={{ maxWidth: '100%', maxHeight: 160, cursor: 'zoom-in' }}
            onClick={() => onPreview(chart)}
          />
        ) : (
          <Tooltip title={imageQuery.error instanceof Error ? imageQuery.error.message : '图片不可用'}>
            <Text type="danger" style={{ fontSize: 12 }}>图片加载失败</Text>
          </Tooltip>
        )}
      </div>
      <Space size={4} wrap>
        <Tag bordered={false} color="geekblue">{CHART_TYPE_TEXT[chart.chart_type] ?? chart.chart_type}</Tag>
        <Text type="secondary" style={{ fontSize: 12 }}>
          {chart.image_width ?? '-'}×{chart.image_height ?? '-'} · {formatDateTime(chart.generated_at)}
        </Text>
      </Space>
      {chart.error_message ? (
        <Tooltip title={chart.error_message}>
          <Text type="danger" style={{ fontSize: 12 }} ellipsis>
            失败原因：{chart.error_message}
          </Text>
        </Tooltip>
      ) : null}
      <Space size={4}>
        <Button size="small" type="link" icon={<EyeOutlined />} disabled={chart.generation_status !== 'generated'} onClick={() => onPreview(chart)}>
          预览
        </Button>
        <Button
          size="small"
          type="link"
          onClick={() =>
            updateReportChart(reportId, chart.chart_id, { regenerate: true })
              .then(() => message.success('已重新提交绘制'))
              .then(() => imageQuery.refetch())
              .catch(notifyError)
          }
        >
          重绘
        </Button>
        <Popconfirm title="确认删除该图表（含图片文件）？" onConfirm={() => deleteReportChart(reportId, chart.chart_id).then(() => message.success('图表已删除')).catch(notifyError)}>
          <Button size="small" type="link" danger icon={<DeleteOutlined />} />
        </Popconfirm>
      </Space>
    </div>
  );
}

export default function ReportChartsPanel({ reportId }: ReportChartsPanelProps) {
  const [createOpen, setCreateOpen] = useState(false);
  const [preview, setPreview] = useState<ReportChart | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);

  // 预览大图 objectURL：切换 / 关闭 / 卸载时释放
  useEffect(() => {
    return () => {
      if (previewUrl) URL.revokeObjectURL(previewUrl);
    };
  }, [previewUrl]);

  const chartsQuery = useQuery({
    queryKey: ['report-charts', reportId],
    queryFn: () => listReportCharts(reportId),
    refetchInterval: (query) => {
      const items = query.state.data?.items ?? [];
      return items.some((item) => item.generation_status === 'generating' || item.generation_status === 'pending')
        ? 3000
        : false;
    },
  });

  const charts = chartsQuery.data?.items ?? [];
  const remaining = BATCH_LIMITS.MAX_CHARTS_PER_REPORT - charts.length;

  const handlePreview = (chart: ReportChart) => {
    setPreview(chart);
    fetchReportChartImage(reportId, chart.chart_id, `chart-${chart.chart_id}.png`)
      .then((file) => setPreviewUrl(URL.createObjectURL(file.blob)))
      .catch(notifyError);
  };

  return (
    <Card
      size="small"
      title={`报告图表（RO-03，上限 ${BATCH_LIMITS.MAX_CHARTS_PER_REPORT} 张）`}
      extra={
        <Space size={6} wrap>
          <Button size="small" icon={<ReloadOutlined />} onClick={() => chartsQuery.refetch()} />
          <Button
            size="small"
            type="primary"
            icon={<PlusOutlined />}
            disabled={remaining <= 0}
            onClick={() => setCreateOpen(true)}
          >
            生成图表
          </Button>
        </Space>
      }
    >
      {remaining <= 0 ? (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 8 }}
          message={`已达单报告图表上限 ${BATCH_LIMITS.MAX_CHARTS_PER_REPORT} 张（超限返回 40002），请先删除部分图表`}
        />
      ) : null}

      <QueryState
        status={chartsQuery.status}
        error={chartsQuery.error}
        hasData={Boolean(chartsQuery.data)}
        isEmpty={charts.length === 0}
        onRetry={() => chartsQuery.refetch()}
        emptyText="暂无图表，可单张生成或使用自动选型（检测结果对比 → bar、历史批次 → line）"
      >
        <Row gutter={[12, 12]}>
          {charts.map((chart) => (
            <Col key={chart.chart_id} xs={24} sm={12} md={8} lg={6}>
              <ChartThumb reportId={reportId} chart={chart} onPreview={handlePreview} />
            </Col>
          ))}
        </Row>
      </QueryState>

      <ChartCreateModal
        reportId={reportId}
        open={createOpen}
        remaining={remaining}
        onClose={() => setCreateOpen(false)}
      />

      <Modal
        title={preview ? `图表预览 · ${preview.title}` : '图表预览'}
        open={Boolean(preview)}
        onCancel={() => {
          setPreview(null);
          setPreviewUrl(null);
        }}
        footer={null}
        width={880}
        destroyOnClose
      >
        {previewUrl ? (
          <img src={previewUrl} alt={preview?.title ?? 'chart'} style={{ width: '100%' }} />
        ) : (
          <Paragraph type="secondary">图片加载中...</Paragraph>
        )}
        {preview?.data_snapshot ? (
          <CollapseJson data={preview.data_snapshot} />
        ) : null}
      </Modal>
    </Card>
  );
}

/** 图表数据快照查看（JSON） */
function CollapseJson({ data }: { data: Record<string, unknown> }) {
  return (
    <details style={{ marginTop: 12 }}>
      <summary style={{ cursor: 'pointer', fontSize: 12, color: 'rgba(0,0,0,0.45)' }}>
        <BarChartOutlined /> 查看数据快照
      </summary>
      <pre style={{ fontSize: 12, maxHeight: 240, overflow: 'auto', background: '#fafafa', padding: 8 }}>
        {JSON.stringify(data, null, 2)}
      </pre>
    </details>
  );
}
