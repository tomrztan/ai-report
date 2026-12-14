/**
 * 气泡内紧凑结果卡片（单模板填报结果，2026-12-10 用户需求）：
 * 填报明细（字段/表格渲染、JSON、待补面板等）不再内联展示于气泡——本组件仅保留
 * 紧凑摘要：模板名 + 综合置信度 + 审核状态 + 占位/完整情况 + 填报来源统计，
 * 操作收敛为「详情」（打开页面级 ResultDetailModal，目标存 sessionStore.resultPreview，
 * 不随气泡子树重挂载而关闭）/「下载」（Dropdown，国标原表模板默认原格式 Excel）/「确认填报」（C5）。
 * 下载与确认逻辑与 ResultSummaryTable 行操作 / FormPreview 同源同契约。
 */
import { useState } from 'react';
import { Button, Dropdown, Space, Tag, Tooltip, Typography, message } from 'antd';
import {
  CheckCircleFilled,
  CheckOutlined,
  DownloadOutlined,
  EyeOutlined,
  FileExcelOutlined,
  FilePdfOutlined,
  FileWordOutlined,
} from '@ant-design/icons';
import { useQuery } from '@tanstack/react-query';
import { downloadAiResult, getAiResult } from '@/api/agent';
import { notifyError } from '@/api/http';
import type { AiResult } from '@/types/agent';
import type { AiResultExportFormat, ExportFileFormat, ReviewStatus } from '@/types/common';
import { EXPORT_FORMAT_TEXT } from '@/utils/constants';
import { REVIEW_STATUS_TEXT } from '@/utils/confidence';
import { saveBlob } from '@/utils/download';
import { useConfirmResult } from '@/hooks/useConfirmResult';
import { useSessionStore } from '@/stores/sessionStore';
import ConfidenceTag from '@/components/common/ConfidenceTag';
import FillSourceTags from '@/components/common/FillSourceTags';
import styles from './AgentChat.module.css';

const { Text } = Typography;

/** 审核状态小 Tag 颜色（对齐 ResultSummaryTable 配色：pending 金色、终态绿色/红色） */
const REVIEW_STATUS_COLOR: Record<ReviewStatus, string> = {
  pending: 'gold',
  auto_approved: 'green',
  approved: 'green',
  rejected: 'red',
};

/** 下载格式 → 图标（与 ResultSummaryTable 一致） */
const FORMAT_ICON = {
  pdf: <FilePdfOutlined />,
  docx: <FileWordOutlined />,
  xlsx: <FileExcelOutlined />,
} as const;

export interface CompactResultCardProps {
  /** 单模板填报结果（SSE result 帧或 C3 历史恢复） */
  result: AiResult;
  /** C5 确认成功后回传更新后的结果（父组件同步气泡） */
  onResultUpdated?: (result: AiResult) => void;
}

export default function CompactResultCard({ result, onResultUpdated }: CompactResultCardProps) {
  /** 详情弹窗目标存页面级 store（sessionStore.resultPreview），弹窗在 AgentChat 页渲染 */
  const setResultPreview = useSessionStore((state) => state.setResultPreview);
  const [downloading, setDownloading] = useState<AiResultExportFormat | null>(null);
  const { confirm, confirming, confirmed, confirmable } = useConfirmResult(result, onResultUpdated);
  const missingCount = result.missing_fields?.length ?? 0;

  // 原格式 Excel 可用性：render_mode 帧直判；缺 render_mode 的历史数据拉 C7 详情补判断
  // （与 ResultSummaryTable 行操作同口径；queryKey 与详情弹窗共享缓存，不重复请求）
  const detailQuery = useQuery({
    queryKey: ['ai-result', result.result_id],
    queryFn: () => getAiResult(result.result_id),
    enabled:
      Boolean(result.result_id) &&
      result.render_mode !== 'xlsx_placeholder' &&
      Boolean(result.template_id),
  });
  const supportsOriginalXlsx =
    result.render_mode === 'xlsx_placeholder' ||
    (detailQuery.data?.template_schema as { render_mode?: string } | null)?.render_mode ===
      'xlsx_placeholder';

  const handleDownload = async (format: AiResultExportFormat) => {
    setDownloading(format);
    try {
      const file = await downloadAiResult(result.result_id, format);
      saveBlob(file);
      message.success(
        `${format === 'xlsx_original' ? '原格式 Excel' : EXPORT_FORMAT_TEXT[format]}已开始下载`,
      );
    } catch (error) {
      notifyError(error);
    } finally {
      setDownloading(null);
    }
  };

  /** 下载菜单项：国标原表模板只提供原格式 Excel（默认）/ PDF 两项；其余维持 PDF 默认 + 全格式 */
  const downloadItems = supportsOriginalXlsx
    ? [
        { key: 'xlsx_original', icon: FORMAT_ICON.xlsx, label: '原格式 Excel（国标原表·默认）' },
        { key: 'pdf', icon: FORMAT_ICON.pdf, label: 'PDF（按国标原表）' },
      ]
    : [
        { key: 'pdf', icon: FORMAT_ICON.pdf, label: 'PDF 文档（默认）' },
        ...(['docx', 'xlsx'] as ExportFileFormat[]).map((format) => ({
          key: format,
          icon: FORMAT_ICON[format],
          label: EXPORT_FORMAT_TEXT[format],
        })),
      ];

  return (
    <div className={styles.compactResult}>
      <div className={styles.compactResultMain}>
        <Tooltip title={result.template_name ?? result.template_id ?? undefined}>
          <Text strong ellipsis className={styles.compactResultTitle}>
            {result.template_name ?? '填报结果'}
          </Text>
        </Tooltip>
        <div className={styles.compactResultTags}>
          <ConfidenceTag score={result.confidence_score} strategy={result.review_strategy} />
          <Tag bordered={false} color={REVIEW_STATUS_COLOR[result.review_status]}>
            {REVIEW_STATUS_TEXT[result.review_status]}
          </Tag>
          {missingCount > 0 ? (
            <Tooltip title={`缺失字段保留模板占位：${result.missing_fields.join('、')}`}>
              <Tag bordered={false} color="warning">
                占位字段 {missingCount}
              </Tag>
            </Tooltip>
          ) : (
            <Tag bordered={false} color="success">
              字段完整
            </Tag>
          )}
          {/* 填报来源统计（fill_sources）：后端未上线时渲染 null，零影响 */}
          <FillSourceTags result={result} />
        </div>
      </div>
      <Space size={4} className={styles.compactResultActions}>
        <Tooltip title="查看完整填报明细（表单内容 / 待补字段 / 原始填充数据）">
          <Button
            size="small"
            type="link"
            icon={<EyeOutlined />}
            onClick={() => setResultPreview(result)}
          >
            详情
          </Button>
        </Tooltip>
        <Dropdown
          menu={{
            items: downloadItems,
            onClick: ({ key }) => void handleDownload(key as AiResultExportFormat),
          }}
        >
          <Button
            size="small"
            icon={<DownloadOutlined />}
            loading={downloading !== null}
            onClick={() => void handleDownload(supportsOriginalXlsx ? 'xlsx_original' : 'pdf')}
          >
            下载
          </Button>
        </Dropdown>
        <Tooltip
          title={
            confirmed
              ? '已确认填报：置信度已重新核算并进入审核'
              : confirmable
                ? '认可该结果：原样提交并重算置信度（C5）'
                : '该结果缺少会话归属，无法确认'
          }
        >
          <Button
            size="small"
            icon={confirmed ? <CheckCircleFilled /> : <CheckOutlined />}
            loading={confirming}
            disabled={confirmed || !confirmable}
            onClick={() => void confirm()}
          >
            {confirmed ? '已确认' : '确认填报'}
          </Button>
        </Tooltip>
      </Space>
    </div>
  );
}
