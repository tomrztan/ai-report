/**
 * 表单预览卡片：对话内展示 AI 生成结果（字段/表格/置信度高中低标识）。
 * RO-02：下载格式 pdf / docx / xlsx（P1 契约扩展点 C8）。
 * 填报结果统计与人工调整：schema 缺失时按 result_id 拉取 C7 详情（含 template_schema
 * 与 fill_stats），支持编辑（字段 + 表格）保存（C5）与补充填报（C9，见 FillResultPanel）。
 * G4 前端配套：C3 历史会话 results[] 兄弟项的 filled_data 可能被后端裁剪（空对象），
 * 渲染数据源取「result.content 非空优先，否则回退 C7 详情（content / filled_data 别名）」，
 * 编辑基线 editData 与渲染共用同一最终内容选择器，避免编辑态拿到空基线。
 * QL-06 证据透明化：confidence_details 的 QL-01 字段级证据（verified/unverified 图标 +
 * 引文 Popover）与 QL-03 待补清单折叠面板（PendingFieldsPanel，含「生成追问」）；
 * 旧数据无这些键时渲染路径与既有版本逐字节一致。
 * 展示形态（2026-12-10 用户需求）：variant 默认 card=对话卡片（既有行为逐字节不变）；
 * detail=详情弹窗内容（ResultDetailModal）——模板名/置信度/审核状态/来源统计等头部
 * 标识由弹窗头部区承载，本组件不再重复渲染（隐藏收起开关与 Descriptions 元数据区，
 * result_id/trace_id/审核策略弱化为小字），其余（表单主体/统计面板/下载/确认/编辑/
 * 待补与 JSON 页签）逻辑与 card 形态完全同源。
 */
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { Alert, Button, Descriptions, Dropdown, Space, Tabs, Tag, Tooltip, Typography, message } from 'antd';
import {
  CheckCircleFilled,
  CheckOutlined,
  DownloadOutlined,
  EditOutlined,
  EyeInvisibleOutlined,
  EyeOutlined,
  FileExcelOutlined,
  FilePdfOutlined,
  FileWordOutlined,
  QuestionCircleOutlined,
  SaveOutlined,
  StopOutlined,
} from '@ant-design/icons';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { downloadAiResult, getAiResult, submitAgentResult } from '@/api/agent';
import { notifyError } from '@/api/http';
import type { AiResult, ConfidenceDetails, FieldEvidence } from '@/types/agent';
import type { AiResultExportFormat, ExportFileFormat } from '@/types/common';
import type { TemplateSchemaNode } from '@/types/template';
import { EXPORT_FORMAT_TEXT, GENERATION_TYPE_TEXT } from '@/utils/constants';
import { saveBlob } from '@/utils/download';
import { normalizeFilledData, packFilledData } from '@/utils/schemaAdapter';
import { buildEvidenceIndex, buildPendingFields } from '@/utils/recordGuards';
import { REVIEW_STATUS_TEXT, REVIEW_STRATEGY_SHORT_TEXT } from '@/utils/confidence';
import { formatConfidence } from '@/utils/format';
import { useConfirmResult } from '@/hooks/useConfirmResult';
import ConfidenceTag from '@/components/common/ConfidenceTag';
import FillSourceTags from '@/components/common/FillSourceTags';
import FillResultPanel from './FillResultPanel';
import PendingFieldsPanel from './PendingFieldsPanel';
import SchemaRenderer, { normalizeSchema } from './SchemaRenderer';
import EditableSchemaRenderer from './EditableSchemaRenderer';
import styles from './FormPreview.module.css';

const { Text } = Typography;

export interface FormPreviewProps {
  result: AiResult;
  /** 模板 Schema（可选，用于结构化渲染；缺失时按 result_id 拉取，仍缺失回退 JSON 视图） */
  schema?: TemplateSchemaNode[] | Record<string, unknown> | null;
  /** 对话内以卡片形式呈现（H5 简化预览） */
  compact?: boolean;
  /** 展示形态：card=对话卡片（默认，既有行为）；detail=详情弹窗内容（头部标识由弹窗承载） */
  variant?: 'card' | 'detail';
  /** C5/C9 保存成功后回传更新后的结果（父组件同步气泡） */
  onResultUpdated?: (result: AiResult) => void;
}

/** 下载格式 → 图标 */
const FORMAT_ICON: Record<ExportFileFormat, ReactNode> = {
  pdf: <FilePdfOutlined />,
  docx: <FileWordOutlined />,
  xlsx: <FileExcelOutlined />,
};

/** 终审状态（已通过 / 已驳回）不可再编辑 */
const TERMINAL_STATUSES = new Set(['approved', 'rejected']);

/**
 * 填充内容空判定：null/undefined 或无任何键的空对象视为「无数据」。
 * G4：C3 兄弟项 filled_data 被裁剪后 content 为空对象，是触发 C7 回退懒拉的信号；
 * 非对象（字符串等）或数组形态按「有数据」处理，避免误判发起多余请求。
 */
function isEmptyContent(value: unknown): boolean {
  if (value == null) return true;
  if (typeof value !== 'object' || Array.isArray(value)) return false;
  return Object.keys(value).length === 0;
}

export default function FormPreview({
  result,
  schema,
  compact = false,
  variant = 'card',
  onResultUpdated,
}: FormPreviewProps) {
  /** 详情弹窗形态：头部标识（模板名/置信度/审核状态/来源统计）由 ResultDetailModal 头部区承载 */
  const isDetail = variant === 'detail';
  const [downloadingFormat, setDownloadingFormat] = useState<AiResultExportFormat | null>(null);
  const [editing, setEditing] = useState(false);
  /** 完整视图「预览」可收起：收起后仅保留头部概要（默认展开） */
  const [collapsed, setCollapsed] = useState(false);
  const queryClient = useQueryClient();
  /** C5「确认填报」：认可该结果原样提交并重算置信度（零编辑，载荷经 resolvedContent 兜底） */
  const { confirm, confirming, confirmed, confirmable } = useConfirmResult(result, onResultUpdated);
  const missingCount = result.missing_fields?.length ?? 0;

  /**
   * 拉取 C7 详情（queryKey 与 ResultSummaryTable 行操作共享缓存，不重复请求）。
   * enabled 三路触发：① schema 未随帧下发（补 template_schema / fill_stats，原行为）；
   * ② 填充内容为空（G4：C3 兄弟项 filled_data 被裁剪，须回填渲染数据）；
   * ③ fill_stats 缺失（compact 汇总表展开行等场景：帧未携带统计时拉取，保证
   * 「未填/低置信字段」面板在预览后、下载前对每个表单都可见——2026-10-24 用户需求）。
   */
  const detailQuery = useQuery({
    queryKey: ['ai-result', result.result_id],
    queryFn: () => getAiResult(result.result_id),
    enabled:
      Boolean(result.result_id) &&
      Boolean(result.template_id) &&
      (!schema || isEmptyContent(result.content) || !result.fill_stats),
  });

  /**
   * 最终内容选择器：优先 result.content（非空），否则回退 C7 详情的 content / filled_data 别名。
   * 渲染、JSON 视图与编辑基线 editData 共用此选择器，保证三处数据同源。
   */
  const resolvedContent = useMemo<Record<string, unknown>>(() => {
    if (!isEmptyContent(result.content)) return result.content;
    const detailContent = detailQuery.data?.content;
    if (detailContent && !isEmptyContent(detailContent)) return detailContent;
    const alias = detailQuery.data?.filled_data;
    if (alias != null && !isEmptyContent(alias)) return alias;
    return {};
  }, [result.content, detailQuery.data]);

  /** 编辑基线：与渲染同源（resolvedContent），C7 回填到位后经下方 useEffect 自动补齐 */
  const [editData, setEditData] = useState<Record<string, unknown>>(() => normalizeFilledData(resolvedContent));

  const schemaRecord = useMemo(
    () => schema ?? detailQuery.data?.template_schema ?? null,
    [schema, detailQuery.data],
  );
  const stats = result.fill_stats ?? detailQuery.data?.fill_stats ?? null;
  const nodes = useMemo(() => normalizeSchema(schemaRecord), [schemaRecord]);

  /**
   * QL-06 证据透明化：confidence_details 以 SSE 帧 / C7 详情先到者为准。
   * 旧 ai_results 无 extract_evidence/evidence/pending_fields 键 → 空索引 + 空清单，
   * 下方 SchemaRenderer 与面板渲染与既有路径逐字节一致。
   */
  const confidenceDetails = result.confidence_details ?? detailQuery.data?.confidence_details ?? null;
  const evidenceByKey = useMemo<ReadonlyMap<string, FieldEvidence>>(
    () => buildEvidenceIndex(confidenceDetails),
    [confidenceDetails],
  );
  const pendingFields = useMemo(() => buildPendingFields(confidenceDetails), [confidenceDetails]);
  /** 原格式 Excel 可用性：SSE 帧的 render_mode 或 C7 详情 schema 的 render_mode */
  const supportsOriginalXlsx = useMemo(
    () =>
      result.render_mode === 'xlsx_placeholder' ||
      (schemaRecord as { render_mode?: string } | null)?.render_mode === 'xlsx_placeholder',
    [result.render_mode, schemaRecord],
  );

  /** 编辑基线随最终内容刷新（C7 回填到位 / 保存或补充填报后重新进入编辑态时拿到最新值） */
  useEffect(() => {
    if (!editing) setEditData(normalizeFilledData(resolvedContent));
  }, [resolvedContent, editing]);

  const canEdit = Boolean(
    result.result_id && result.session_id && result.template_id &&
    !TERMINAL_STATUSES.has(result.review_status),
  );

  const saveMutation = useMutation({
    mutationFn: async () => {
      const packed = packFilledData(editData, schemaRecord ?? {});
      return submitAgentResult(result.session_id as string, {
        result_id: result.result_id,
        filled_data: packed,
        confirm: true,
      });
    },
    onSuccess: (data) => {
      message.success('人工调整已保存，已重新进入置信度审核');
      setEditing(false);
      void queryClient.invalidateQueries({ queryKey: ['ai-result', result.result_id] });
      // Q2（C5 保存后置信度明细陈旧）：C5 响应不含 confidence_details，而置信度已
      // 服务端重算——帧级旧明细不可信，方案 B 先将其置空（confidence_details: null），
      // 使明细选择器落到刷新后的 detailQuery.data；随后 fetchQuery 重拉 C7（绕过
      // enabled 条件强制刷新缓存）并把刷新后明细回灌本地帧，拉取失败不阻断保存流程
      //（选择器保持 null → 显示「暂无明细」，不展示陈旧分数）。
      onResultUpdated?.({
        ...result,
        content: normalizeFilledData(editData),
        confidence_score: data.confidence_score,
        confidence_details: null,
        review_strategy: data.review_strategy,
        review_status: data.review_status,
        fill_stats: data.fill_stats,
        missing_fields: data.fill_stats?.missing_fields.map((item) => item.field) ?? result.missing_fields,
      });
      void queryClient
        .fetchQuery({
          queryKey: ['ai-result', result.result_id],
          queryFn: () => getAiResult(result.result_id),
        })
        .then((detail) => {
          const refreshedDetails: ConfidenceDetails | null = detail.confidence_details ?? null;
          onResultUpdated?.({
            ...result,
            content: normalizeFilledData(editData),
            confidence_score: data.confidence_score,
            confidence_details: refreshedDetails,
            review_strategy: data.review_strategy,
            review_status: data.review_status,
            fill_stats: data.fill_stats,
            missing_fields:
              data.fill_stats?.missing_fields.map((item) => item.field) ?? result.missing_fields,
          });
        })
        .catch(() => undefined);
    },
    onError: notifyError,
  });

  const handleDownload = async (format: AiResultExportFormat) => {
    setDownloadingFormat(format);
    try {
      const file = await downloadAiResult(result.result_id, format);
      saveBlob(file);
      message.success(`${format === 'xlsx_original' ? '原格式 Excel' : EXPORT_FORMAT_TEXT[format]}已开始下载`);
    } catch (error) {
      notifyError(error);
    } finally {
      setDownloadingFormat(null);
    }
  };

  return (
    <div className={styles.preview}>
      <div className={styles.previewHead}>
        {/* 详情弹窗形态不重复渲染头部标识（由 ResultDetailModal 头部区突出承载） */}
        {!isDetail ? (
        <Space size={6} wrap>
          <Tag bordered={false} color="processing">
            {GENERATION_TYPE_TEXT[result.generation_type] ?? result.generation_type}
          </Tag>
          {(result.template_name || detailQuery.data?.template_name) ? (
            <Tag bordered={false} color="geekblue">
              {result.template_name ?? detailQuery.data?.template_name}
            </Tag>
          ) : null}
          <ConfidenceTag score={result.confidence_score} strategy={result.review_strategy} />
          {missingCount > 0 ? (
            <Tooltip title={`缺失字段将保留模板占位：${result.missing_fields.join('、')}`}>
              <Tag bordered={false} color="warning">
                占位字段 {missingCount}
              </Tag>
            </Tooltip>
          ) : (
            <Tag bordered={false} color="success">
              字段完整
            </Tag>
          )}
          <Tag bordered={false}>{REVIEW_STATUS_TEXT[result.review_status]}</Tag>
          {/* 填报来源统计（fill_sources）：后端上线前不展示，零影响 */}
          <FillSourceTags result={result} />
        </Space>
        ) : null}
        <Space size={6} wrap>
          {!compact && !isDetail ? (
            <Tooltip title={collapsed ? '展开完整表单预览' : '收起表单预览，仅保留头部概要'}>
              <Button
                size="small"
                type="text"
                icon={collapsed ? <EyeOutlined /> : <EyeInvisibleOutlined />}
                onClick={() => setCollapsed((value) => !value)}
              >
                {collapsed ? '展开' : '收起'}
              </Button>
            </Tooltip>
          ) : null}
          {!compact ? (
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
          ) : null}
          {canEdit ? (
            editing ? (
              <Space size={6}>
                <Tooltip title="保存后立即生效：更新填报内容并自动重算置信度（人工编辑不会被补充填报覆盖）">
                  <Button
                    size="small"
                    type="primary"
                    icon={<SaveOutlined />}
                    loading={saveMutation.isPending}
                    onClick={() => saveMutation.mutate()}
                  >
                    保存调整
                  </Button>
                </Tooltip>
                <Button
                  size="small"
                  icon={<StopOutlined />}
                  onClick={() => {
                    setEditing(false);
                    setEditData(normalizeFilledData(resolvedContent));
                  }}
                >
                  取消
                </Button>
              </Space>
            ) : (
              <Tooltip title="在预览中直接调整字段与表格内容，保存后立即生效并自动重算置信度">
                <Button size="small" type="primary" ghost icon={<EditOutlined />} onClick={() => setEditing(true)}>
                  人工校准
                </Button>
              </Tooltip>
            )
          ) : null}
        </Space>
      </div>

      {missingCount > 0 && !compact ? (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 8 }}
          message="为保证与模板 100% 一致，以下字段保留占位未删除"
          description={result.missing_fields.join('、')}
        />
      ) : null}

      {collapsed && !editing ? (
        <div className={styles.collapsedTip}>表单预览已收起，点击头部「展开」查看完整字段与表格</div>
      ) : (
        /* 双击预览直接进入人工校准编辑（2026-10-25 用户需求：预览表单可手工编辑，
           保存即生效——C5 提交重算置信度）；编辑态双击无副作用 */
        <div
          className={styles.previewBody}
          onDoubleClick={() => {
            if (canEdit && !editing) setEditing(true);
          }}
          title={canEdit && !editing ? '双击进入编辑（人工校准），保存后立即生效' : undefined}
        >
          {editing ? (
            /* 编辑态不出证据标识：人工核验以保存后重新计算的置信度与证据为准 */
            <EditableSchemaRenderer schema={nodes} value={editData} onChange={setEditData} />
          ) : (
            <SchemaRenderer
              schema={nodes}
              data={normalizeFilledData(resolvedContent)}
              evidenceByKey={evidenceByKey}
            />
          )}
        </div>
      )}

      {stats ? <FillResultPanel result={result} stats={stats} onRefilled={onResultUpdated ?? (() => undefined)} /> : null}

      {/* 次要信息：详情弹窗形态弱化为单行小字（2026-12-10 用户需求），卡片形态保持 Descriptions */}
      {isDetail ? (
        <div className={styles.previewMeta}>
          <Text type="secondary" style={{ fontSize: 12 }}>
            结果 ID {result.result_id} · trace_id {result.trace_id || '-'} · 审核策略{' '}
            {REVIEW_STRATEGY_SHORT_TEXT[result.review_strategy]} · 综合置信度{' '}
            {formatConfidence(result.confidence_score)}
          </Text>
        </div>
      ) : (
        <div className={styles.previewMeta}>
          <Descriptions
            size="small"
            column={compact ? 1 : 2}
            items={[
              { key: 'strategy', label: '审核策略', children: REVIEW_STRATEGY_SHORT_TEXT[result.review_strategy] },
              { key: 'score', label: '综合置信度', children: formatConfidence(result.confidence_score) },
              { key: 'result_id', label: '结果 ID', children: result.result_id },
              { key: 'trace', label: 'trace_id', children: result.trace_id || '-' },
            ].map((item) => ({ key: item.key, label: item.label, children: item.children }))}
          />
        </div>
      )}

      <div className={styles.previewActions}>
        <Space size={8} wrap>
          {/* 操作收敛：单个「下载」按钮。国标原表模板（xlsx_placeholder）只提供
              原格式 Excel（默认点击）与 PDF（按国标原表渲染）两项——Word/平铺 Excel
              布局与国标原表不一致，不再提供；其余模板维持 PDF 默认 + 全格式 */}
          <Dropdown
            menu={{
              items: supportsOriginalXlsx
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
                  ],
              onClick: ({ key }) => handleDownload(key as AiResultExportFormat),
            }}
          >
            <Button
              type="primary"
              size="small"
              icon={<DownloadOutlined />}
              loading={downloadingFormat !== null}
              onClick={() => handleDownload(supportsOriginalXlsx ? 'xlsx_original' : 'pdf')}
            >
              下载
            </Button>
          </Dropdown>
        </Space>
        {/* BUG-FE-01：原「原始链接」裸 <a href>（无鉴权头，auth-on 下 401 且暴露匿名下载面）
            已移除——统一走上方 downloadAiResult blob 链路（Authorization 头 + RFC 5987 文件名） */}
      </div>

      {/* QL-06 结果数据区（水平 Tabs，用户需求 2026-10-21/22）：待补字段 / 原始填充数据（JSON）
          两页签水平并列，默认「待补字段」且默认展开（非折叠）；「查看置信度明细」入口已移除
          （综合置信度与分级策略保留在头部与 Descriptions）。恒渲染（含 compact 汇总表展开行）：
          待补字段为空时仅剩 JSON 页签，保证汇总预览也能查看原始填充数据 */}
      <Tabs
        defaultActiveKey={pendingFields.length > 0 ? 'pending' : 'json'}
        size="small"
        items={[
          ...(pendingFields.length > 0
            ? [
                {
                  key: 'pending',
                  label: (
                    <Space size={6}>
                      <QuestionCircleOutlined className={styles.pendingIcon} />
                      <span>待补字段</span>
                      <Tag bordered={false} color="warning">
                        {pendingFields.length}
                      </Tag>
                    </Space>
                  ),
                  children: (
                    <div className={styles.pendingPanel}>
                      <PendingFieldsPanel fields={pendingFields} />
                    </div>
                  ),
                },
              ]
            : []),
          {
            key: 'json',
            label: '原始填充数据（JSON）',
            children: (
              <pre className={styles.jsonView}>{JSON.stringify(resolvedContent, null, 2)}</pre>
            ),
          },
        ]}
      />
    </div>
  );
}
