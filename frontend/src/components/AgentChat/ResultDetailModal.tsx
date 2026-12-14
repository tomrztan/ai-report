/**
 * 填报结果详情弹窗内容（2026-12-10 用户需求）：
 * 头部区突出模板名 + 综合置信度（环形大字号）+ 审核策略/审核状态 Tag + 填报来源统计；
 * 重点信息带展示填报结果统计（已填/总数/未填/低置信）与未填字段醒目警示；
 * 内容区复用 FormPreview（variant="detail"）：表单主体 → 统计与待补名单（C9 补填入口）
 * → 待补字段/原始填充数据（JSON）页签；下载/人工校准/确认填报（C5）等操作由
 * FormPreview 既有按钮承载，逻辑与对话内完全同源。
 * C7 详情懒拉与 FormPreview 共享 queryKey（ai-result），同一结果不重复请求。
 */
import { Alert, Button, Space, Spin, Tag, Tooltip, Typography } from 'antd';
import { useQuery } from '@tanstack/react-query';
import { getAiResult } from '@/api/agent';
import type { AiResult } from '@/types/agent';
import type { ReviewStatus } from '@/types/common';
import { GENERATION_TYPE_TEXT } from '@/utils/constants';
import {
  REVIEW_STATUS_TEXT,
  REVIEW_STRATEGY_SHORT_TEXT,
  REVIEW_STRATEGY_TEXT,
} from '@/utils/confidence';
import { ConfidenceGauge } from '@/components/common/ConfidenceTag';
import FillSourceTags from '@/components/common/FillSourceTags';
import FormPreview from '@/components/FormPreview/FormPreview';
import styles from './ResultDetailModal.module.css';

const { Text } = Typography;

/** 审核状态 Tag 颜色（对齐气泡/汇总表配色） */
const REVIEW_STATUS_COLOR: Record<ReviewStatus, string> = {
  pending: 'gold',
  auto_approved: 'green',
  approved: 'green',
  rejected: 'red',
};

export interface ResultDetailModalProps {
  /** 详情目标结果（sessionStore.resultPreview） */
  result: AiResult;
  /** 关闭弹窗（Modal X / 头部「关闭」按钮共用） */
  onClose: () => void;
  /** C5/C9 保存成功后回传更新后的结果（页面按 result_id 同步气泡与汇总行） */
  onResultUpdated?: (result: AiResult) => void;
}

export default function ResultDetailModal({
  result,
  onClose,
  onResultUpdated,
}: ResultDetailModalProps) {
  // C7 详情（与 FormPreview 同 queryKey 共享缓存）：头部统计 / 模板名兜底来源
  const detailQuery = useQuery({
    queryKey: ['ai-result', result.result_id],
    queryFn: () => getAiResult(result.result_id),
    enabled: Boolean(result.result_id) && Boolean(result.template_id),
  });

  const stats = result.fill_stats ?? detailQuery.data?.fill_stats ?? null;
  const templateName = result.template_name ?? detailQuery.data?.template_name ?? null;
  const missingCount = stats?.missing_fields.length ?? result.missing_fields?.length ?? 0;
  const requiredMissingCount = stats?.missing_fields.filter((item) => item.required).length ?? 0;
  const lowConfidenceCount = stats?.low_confidence_fields.length ?? 0;

  return (
    <div>
      {/* 头部区：置信度环形 + 模板名 / 标识 / 统计（重点信息带） */}
      <div className={styles.detailHead}>
        <div className={styles.detailGauge}>
          <ConfidenceGauge score={result.confidence_score} size={84} />
        </div>
        <div className={styles.detailHeadMain}>
          <div className={styles.detailTitle}>{templateName ?? '填报结果'}</div>
          <div className={styles.detailTags}>
            <Tag bordered={false} color="processing">
              {GENERATION_TYPE_TEXT[result.generation_type] ?? result.generation_type}
            </Tag>
            <Tooltip title={REVIEW_STRATEGY_TEXT[result.review_strategy]}>
              <Tag bordered={false} color="purple">
                {REVIEW_STRATEGY_SHORT_TEXT[result.review_strategy]}
              </Tag>
            </Tooltip>
            <Tag bordered={false} color={REVIEW_STATUS_COLOR[result.review_status]}>
              {REVIEW_STATUS_TEXT[result.review_status]}
            </Tag>
            {/* 填报来源统计（fill_sources）：后端未上线时渲染 null，零影响 */}
            <FillSourceTags result={result} />
          </div>
          <div className={styles.detailStats}>
            {stats ? (
              <>
                <Tag bordered={false} color="processing">
                  已填 {stats.filled_count} / 总数 {stats.total_fields}
                </Tag>
                <Tag bordered={false} color={missingCount > 0 ? 'error' : 'success'}>
                  未填 {missingCount}
                </Tag>
                <Tag bordered={false} color={lowConfidenceCount > 0 ? 'warning' : 'success'}>
                  低置信 {lowConfidenceCount}
                </Tag>
                {stats.table_summary.map((table) => (
                  <Tag key={table.section_key} bordered={false}>
                    表格 {table.section_key}：{table.row_count} 行
                  </Tag>
                ))}
              </>
            ) : (
              <Space size={6}>
                <Spin size="small" />
                <Text type="secondary" style={{ fontSize: 12 }}>
                  正在加载填报统计…
                </Text>
              </Space>
            )}
          </div>
        </div>
        <Button size="small" className={styles.detailClose} onClick={onClose}>
          关闭
        </Button>
      </div>

      {/* 未填字段醒目警示（有缺失时）：提示占位保留口径与补填入口 */}
      {missingCount > 0 ? (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 12 }}
          message={
            requiredMissingCount > 0
              ? `未填字段 ${missingCount} 个（其中必填 ${requiredMissingCount} 个）`
              : `未填字段 ${missingCount} 个`
          }
          description="为保证与模板 100% 一致，缺失字段保留占位不删除；可在下方「待补字段与补填」上传补充资料执行补充填报，或使用「人工校准」直接编辑。"
        />
      ) : null}

      {/* 内容区：FormPreview detail 形态（表单主体 / 统计与待补名单 / 待补字段与 JSON 页签 /
          下载 / 人工校准 / 确认填报，逻辑与对话内同源） */}
      <FormPreview result={result} variant="detail" onResultUpdated={onResultUpdated} />
    </div>
  );
}
