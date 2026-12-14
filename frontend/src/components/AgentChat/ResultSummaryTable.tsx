/**
 * 填报结果汇总表格（多模板批量填报 AG-02）：
 * results 长度 > 1 时替代「首个完整 FormPreview + 其余 compact 卡片堆叠」的两段渲染，
 * 以表格汇总各模板结果（表名 / 综合置信度 / 逐行下载）。
 * 「详情」打开页面级弹窗承载完整明细（ResultDetailModal，2026-12-10 用户需求：明细不再
 * 内联展示，弹窗形式聚焦单表；2026-10-25 起即为弹窗形式）。
 * 下载逻辑与 FormPreview 一致：C8 downloadAiResult + saveBlob + notifyError。
 * 操作收敛：详情（弹窗）/ 下载（Dropdown 合并全部格式，PDF 默认项）/ 确认（C5 零编辑提交）。
 */
import { useState } from 'react';
import { Button, Dropdown, Space, Table, Tag, Tooltip, Typography, message } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import {
  CheckCircleFilled,
  DownloadOutlined,
  EyeOutlined,
  FileExcelOutlined,
  FilePdfOutlined,
  FileWordOutlined,
  FileZipOutlined,
  CheckOutlined,
} from '@ant-design/icons';
import { useQuery } from '@tanstack/react-query';
import { downloadAiResult, downloadAiResultsZip, getAiResult } from '@/api/agent';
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

export interface ResultSummaryTableProps {
  /** 多模板批量结果（含首个自身结果，长度 > 1 才由调用方渲染本表格） */
  results: AiResult[];
  /** C5/C9 保存成功后回传更新后的结果（父组件按 result_id 同步气泡与汇总行） */
  onResultUpdated?: (result: AiResult) => void;
}

/** 审核状态小 Tag 颜色（对齐 MessageBubble 气泡内配色：pending 金色、终态绿色/红色） */
const REVIEW_STATUS_COLOR: Record<ReviewStatus, string> = {
  pending: 'gold',
  auto_approved: 'green',
  approved: 'green',
  rejected: 'red',
};

/** 下载格式 → 图标（与 FormPreview 一致） */
const FORMAT_ICON = {
  pdf: <FilePdfOutlined />,
  docx: <FileWordOutlined />,
  xlsx: <FileExcelOutlined />,
} as const;

/** 原格式 Excel 可用性：render_mode 直接命中，或 C7 详情 schema 的 render_mode（与 FormPreview 判断一致） */
function resolveSupportsOriginalXlsx(
  renderMode: string | null | undefined,
  schemaRecord: Record<string, unknown> | null,
): boolean {
  if (renderMode === 'xlsx_placeholder') return true;
  return (schemaRecord as { render_mode?: string } | null)?.render_mode === 'xlsx_placeholder';
}

/** 下载菜单项。国标原表模板只提供原格式 Excel（默认）/ PDF（按国标原表）两项；
 * 其余模板维持 PDF 默认 + 全格式（Word/平铺 Excel 与国标原表布局不一致，不提供） */
function buildDownloadItems(supportsOriginalXlsx: boolean) {
  if (supportsOriginalXlsx) {
    return [
      { key: 'xlsx_original', icon: FORMAT_ICON.xlsx, label: '原格式 Excel（国标原表·默认）' },
      { key: 'pdf', icon: FORMAT_ICON.pdf, label: 'PDF（按国标原表）' },
    ];
  }
  return [
    { key: 'pdf', icon: FORMAT_ICON.pdf, label: `PDF 文档（默认）` },
    ...(['docx', 'xlsx'] as ExportFileFormat[]).map((format) => ({
      key: format,
      icon: FORMAT_ICON[format],
      label: EXPORT_FORMAT_TEXT[format],
    })),
  ];
}

interface RowActionsProps {
  result: AiResult;
  /** 打开详情弹窗（页面级渲染，见 sessionStore.resultPreview） */
  onOpenDetail: () => void;
  /** 确认成功后回传更新后的结果（父组件同步汇总行） */
  onResultUpdated?: (result: AiResult) => void;
}

/**
 * 行内操作列：详情 + 下载（Dropdown.Button，PDF 默认项）+ 确认。
 * 独立组件实例天然承载每行独立的下载/确认 loading 态。
 */
function ResultRowActions({ result, onOpenDetail, onResultUpdated }: RowActionsProps) {
  const [downloading, setDownloading] = useState<AiResultExportFormat | null>(null);
  const { confirm, confirming, confirmed, confirmable } = useConfirmResult(result, onResultUpdated);

  // 缺 render_mode 的历史数据才拉 C7 详情补判断；queryKey 与详情弹窗共享缓存，不重复请求
  const detailQuery = useQuery({
    queryKey: ['ai-result', result.result_id],
    queryFn: () => getAiResult(result.result_id),
    enabled:
      Boolean(result.result_id) &&
      result.render_mode !== 'xlsx_placeholder' &&
      Boolean(result.template_id),
  });
  const schemaRecord = detailQuery.data?.template_schema ?? null;
  const supportsOriginalXlsx = resolveSupportsOriginalXlsx(result.render_mode, schemaRecord);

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

  return (
    <Space size={4} className={styles.rowActions}>
      <Button size="small" type="link" onClick={onOpenDetail} className={styles.rowActionPreview}>
        <EyeOutlined />
        详情
      </Button>
      <Dropdown
        menu={{
          items: buildDownloadItems(supportsOriginalXlsx),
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
          {confirmed ? '已确认' : '确认'}
        </Button>
      </Tooltip>
    </Space>
  );
}

export default function ResultSummaryTable({ results, onResultUpdated }: ResultSummaryTableProps) {
  /** 详情弹窗目标存页面级 store（sessionStore.resultPreview）——弹窗在 AgentChat 页
   * 渲染，不随本组件（消息气泡子树）重挂载而关闭（2026-10-25 追问关闭问题） */
  const setPreviewResult = useSessionStore((state) => state.setResultPreview);
  /** C10 一键导出 zip 进行中（整包下载，单行下载 loading 不受影响） */
  const [exporting, setExporting] = useState(false);

  /** C10 一键导出：全部模板结果打包 zip（国标模板原格式 Excel + 其余 PDF，由后端混合裁定） */
  const handleExportZip = async () => {
    setExporting(true);
    try {
      const file = await downloadAiResultsZip(results.map((item) => item.result_id));
      saveBlob(file);
      message.success(`已导出 ${results.length} 个模板结果（${file.filename}）`);
    } catch (error) {
      notifyError(error);
    } finally {
      setExporting(false);
    }
  };

  const columns: ColumnsType<AiResult> = [
    {
      title: '序号',
      width: 56,
      align: 'center',
      render: (_: unknown, __: AiResult, index: number) => index + 1,
    },
    {
      title: '表名',
      ellipsis: true,
      render: (_: unknown, record: AiResult) => (
        <div className={styles.nameCell}>
          <Tooltip title={record.template_name ?? record.template_id ?? undefined}>
            <Text strong style={{ fontSize: 13 }}>
              {record.template_name ?? record.template_id ?? '-'}
            </Text>
          </Tooltip>
          {/* 填报来源统计（fill_sources）：后端上线前不展示，零影响 */}
          <FillSourceTags result={record} />
        </div>
      ),
    },
    {
      title: '综合置信度',
      width: 200,
      render: (_: unknown, record: AiResult) => (
        <Space size={4} wrap>
          <ConfidenceTag score={record.confidence_score} strategy={record.review_strategy} />
          <Tag bordered={false} color={REVIEW_STATUS_COLOR[record.review_status]}>
            {REVIEW_STATUS_TEXT[record.review_status]}
          </Tag>
        </Space>
      ),
    },
    {
      title: '操作',
      width: 250,
      render: (_: unknown, record: AiResult) => (
        <ResultRowActions
          result={record}
          onOpenDetail={() => setPreviewResult(record)}
          onResultUpdated={onResultUpdated}
        />
      ),
    },
  ];

  return (
    <div className={styles.summaryTable}>
      <div className={styles.summaryHead}>
        <Text strong>填报结果汇总</Text>
        <Text type="secondary" style={{ fontSize: 12 }}>
          共 {results.length} 个模板结果；「详情」弹窗查看完整表单，「确认」认可后重算置信度
        </Text>
        {results.length > 1 && (
          <Button
            size="small"
            className={styles.summaryHeadAction}
            icon={<FileZipOutlined />}
            loading={exporting}
            onClick={handleExportZip}
          >
            一键导出 ZIP
          </Button>
        )}
      </div>
      <Table<AiResult>
        size="small"
        bordered
        rowKey={(record) => record.result_id}
        columns={columns}
        dataSource={results}
        pagination={false}
      />
    </div>
  );
}
