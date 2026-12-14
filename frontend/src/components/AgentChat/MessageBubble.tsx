/**
 * 消息气泡：区分用户 / Agent，Markdown 流式渲染，思考过程摘要与表单预览卡片。
 */
import { Alert, Button, Skeleton, Space, Tag, Tooltip, Typography } from 'antd';
import { CloudUploadOutlined, RobotOutlined, ThunderboltOutlined, UserOutlined } from '@ant-design/icons';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import clsx from 'clsx';
import type { AgentMessageFile, ChatMessageView } from '@/types/agent';
import { REVIEW_STATUS_TEXT } from '@/utils/confidence';
import { formatDateTime } from '@/utils/format';
import CompactResultCard from './CompactResultCard';
import FillProgress from './FillProgress';
import ResultSummaryTable from './ResultSummaryTable';
import StandardCompareCard from './StandardCompareCard';
import DataAnalysisCard from './DataAnalysisCard';
import styles from './AgentChat.module.css';

const { Text } = Typography;

/** 文件 Tag 文案：兼容 string 形态（历史数据未归一化时不崩，以 material_id 前 8 位兜底展示） */
function fileTagLabel(file: AgentMessageFile | string): string {
  if (typeof file === 'string') return file !== '' ? file : '资料';
  return file.filename && file.filename !== file.material_id
    ? file.filename
    : `资料 ${(file.material_id ?? '').slice(0, 8)}`;
}

/** 文件 Tag key：优先 material_id，缺失时退化为下标 */
function fileTagKey(file: AgentMessageFile | string, index: number): string {
  if (typeof file === 'string') return file || `file_${index}`;
  return file.material_id || `file_${index}`;
}

export interface MessageBubbleProps {
  message: ChatMessageView;
  /** 思考过程是否开启（决定是否渲染分步面板） */
  thinkingEnabled: boolean;
  /** 思考面板是否展开（展开时消息内仅显示摘要，避免重复） */
  panelOpen: boolean;
  onOpenPanel: () => void;
  onLoadThinkingHistory: () => void;
  historyLoading?: boolean;
  /** C5/C9 保存成功后同步气泡内结果（编辑保存/补充填报） */
  onResultUpdated?: (result: ChatMessageView['result']) => void;
}

export default function MessageBubble({
  message,
  thinkingEnabled,
  panelOpen,
  onOpenPanel,
  /** 历史思考加载入口当前由思考面板承担，气泡内暂不使用（保留 props 兼容调用方） */
  onLoadThinkingHistory: _onLoadThinkingHistory,
  historyLoading: _historyLoading = false,
  onResultUpdated,
}: MessageBubbleProps) {
  const isUser = message.role === 'user';

  if (isUser) {
    return (
      <div className={styles.bubbleRowUser}>
        <div className={clsx(styles.bubble, styles.bubbleUser)}>
          <div className={styles.bubbleText}>{message.content}</div>
          {message.files.length > 0 ? (
            <div className={styles.bubbleFiles}>
              {message.files.map((file, index) => {
                // 防御性守卫：将视图模型放宽为「对象 | string」联合再分支，
                // 即使收到未归一化的历史 string 形态也不会在 string 上取属性导致白屏
                const item = file as AgentMessageFile | string;
                return (
                  <Tag key={fileTagKey(item, index)} bordered={false} icon={<CloudUploadOutlined />}>
                    {fileTagLabel(item)}
                  </Tag>
                );
              })}
            </div>
          ) : null}
          <div className={styles.bubbleTime}>{formatDateTime(message.createdAt, 'HH:mm')}</div>
        </div>
        <div className={styles.avatarUser}>
          <UserOutlined />
        </div>
      </div>
    );
  }

  const streaming = message.status === 'streaming';
  const thinkingCount = message.thinking.length;
  const runningStep = message.thinking.find((step) => step.status === 'running');

  // 多模板批量判定（以 results 为准，不论 result 是否为 null）：
  // 防御性并入缺失的首个自身结果后，仅 >1 条才走汇总表格；单模板 / 分析型路径不受影响
  const rawResults = message.results ?? [];
  const multiResults = (() => {
    const merged =
      message.result && !rawResults.some((item) => item.result_id === message.result?.result_id)
        ? [message.result, ...rawResults]
        : rawResults;
    return merged.length > 1 ? merged : null;
  })();

  // 填报完成收敛（2026-12-10 用户需求）：填报结果帧到达后（非流式），气泡内只保留
  // 结果模块（单模板紧凑卡 / 多模板汇总表格），逐模板播报正文与思考过程摘要按钮
  // 统一隐藏（影响页面简洁）；流式过程中正文照常流式渲染。仅限定 form 填报结果，
  // 分析型（AI-05/06）正文 + 专用卡片、知识问答正文、报告类 Markdown 均不受影响
  const isFormResultDone =
    !streaming && (multiResults !== null || message.result?.generation_type === 'form');

  return (
    <div className={styles.bubbleRowAgent}>
      <div className={styles.avatarAgent}>
        <RobotOutlined />
      </div>
      <div className={clsx(styles.bubble, styles.bubbleAgent)}>
        {thinkingEnabled && thinkingCount > 0 && !panelOpen && !isFormResultDone ? (
          <div className={styles.thinkingSummary}>
            <Button
              type="link"
              size="small"
              icon={<ThunderboltOutlined />}
              onClick={onOpenPanel}
              style={{ paddingInlineStart: 0 }}
            >
              思考过程 {runningStep ? '进行中' : `${thinkingCount} 步`}
            </Button>
            {runningStep ? (
              <Text type="secondary" style={{ fontSize: 12 }}>
                {runningStep.description}
              </Text>
            ) : null}
          </div>
        ) : null}

        {/* 填报完成后（isFormResultDone）正文（逐模板播报）整体隐藏，仅保留结果模块 */}
        {isFormResultDone ? null : streaming && message.content === '' && thinkingCount === 0 ? (
          <Skeleton active title={false} paragraph={{ rows: 2 }} />
        ) : (
          <div className={`${styles.bubbleMarkdown} oh-markdown`}>
            <ReactMarkdown remarkPlugins={[remarkGfm]}>{message.content}</ReactMarkdown>
            {streaming ? <span className={styles.caret} /> : null}
          </div>
        )}

        {/* 填报进度（流式中、结果未出）：阶段百分比 + 已用时 + 预计剩余时间（分钟） */}
        {streaming && !message.result ? <FillProgress message={message} /> : null}

        {message.errorMessage ? (
          <Alert
            type="error"
            showIcon
            style={{ marginTop: 8 }}
            message="生成失败"
            description={message.errorMessage}
          />
        ) : null}

        {message.result ? (
          <div className={styles.bubbleResult}>
            {/* AI-05 / AI-06 结果为分析型载荷，用专用卡片呈现。
                标准知识问答（generation_type=other，2026-10-25 用户需求）：正文已由
                message 帧 Markdown 渲染，不渲染任何表单外壳。
                多模板批量（AG-02）：汇总表格呈现（行「详情」打开页面级弹窗）。
                单模板（2026-12-10 用户需求）：气泡内仅保留紧凑结果摘要（CompactResultCard），
                填报明细不再内联渲染，统一经「详情」弹窗查看 */}
            {message.result.generation_type === 'standard_compare' ? (
              <StandardCompareCard payload={message.result.content} />
            ) : message.result.generation_type === 'data_analysis' ? (
              <DataAnalysisCard payload={message.result.content} />
            ) : message.result.generation_type === 'other' ? null : multiResults ? (
              <ResultSummaryTable results={multiResults} onResultUpdated={onResultUpdated} />
            ) : (
              <CompactResultCard result={message.result} onResultUpdated={onResultUpdated} />
            )}
            {/* 状态补充标识：紧凑卡片已自带审核状态与确认入口，仅分析型 / 多模板分支需要
                （多模板展示首个结果的审核状态 + 批量确认提示） */}
            {message.result.generation_type === 'other' ||
            (!multiResults &&
              message.result.generation_type !== 'standard_compare' &&
              message.result.generation_type !== 'data_analysis') ? null : (
            <Space size={8} wrap style={{ marginTop: 8 }}>
              <Tag bordered={false} color={message.result.review_status === 'pending' ? 'gold' : 'green'}>
                {REVIEW_STATUS_TEXT[message.result.review_status]}
              </Tag>
              {message.result.generation_type === 'standard_compare' ||
              message.result.generation_type === 'data_analysis' ? (
                <Tooltip title="分析型结果直接落 ai_results 并进入置信度审核，无需表单确认提交">
                  <Tag bordered={false}>分析结果（免表单确认）</Tag>
                </Tooltip>
              ) : (
                <Tooltip title="确认后将触发模板校验与置信度审核（AG-08）">
                  <Tag bordered={false}>
                    {(message.results?.length ?? 0) > 1
                      ? `待用户确认提交（共 ${message.results?.length ?? 1} 个模板结果，均可独立下载）`
                      : '待用户确认提交'}
                  </Tag>
                </Tooltip>
              )}
            </Space>
            )}
          </div>
        ) : multiResults ? (
          /* result 缺失但 results 多条（C3 历史数据形态）：仍以汇总表格呈现 */
          <div className={styles.bubbleResult}>
            <ResultSummaryTable results={multiResults} onResultUpdated={onResultUpdated} />
          </div>
        ) : null}

        <div className={styles.bubbleFooter}>
          <Text type="secondary" style={{ fontSize: 11 }}>
            {formatDateTime(message.createdAt, 'HH:mm:ss')}
          </Text>
          {message.traceId ? (
            <Tooltip title={`trace_id: ${message.traceId}`}>
              <Text type="secondary" style={{ fontSize: 11 }} ellipsis>
                trace {message.traceId.slice(0, 8)}…
              </Text>
            </Tooltip>
          ) : null}
        </div>
      </div>
    </div>
  );
}
