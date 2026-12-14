/**
 * 「确认填报」Hook（C5 零编辑提交）：
 * 用户认可 AI 结果时直接确认——以当前填充内容原样提交 submitAgentResult(confirm:true)，
 * 服务端重算置信度并进入审核工作流（既有 sanctioned 行为）。
 * C5 契约（backend/app/schemas/agent.py SessionSubmitRequest）：filled_data 必填、
 * confirm 必须为 true——零编辑提交时回填 resolvedContent（结果帧 content 为空的
 * G4 裁剪场景经 C7 详情懒拉补齐，确保提交载荷合法）。
 */
import { useState } from 'react';
import { message } from 'antd';
import { useQueryClient } from '@tanstack/react-query';
import { getAiResult, submitAgentResult } from '@/api/agent';
import { notifyError } from '@/api/http';
import type { AiResult } from '@/types/agent';
import { isEmptyRecordContent } from '@/utils/recordGuards';
import { isResultConfirmed, markResultConfirmed } from '@/utils/resultConfirmState';

export interface UseConfirmResultReturn {
  /** 触发确认提交（幂等安全：已确认后调用方应禁用入口） */
  confirm: () => Promise<void>;
  /** 提交进行中（loading 态） */
  confirming: boolean;
  /** 是否已确认过（本地状态，见 resultConfirmState.ts 说明） */
  confirmed: boolean;
  /** 该结果是否具备确认条件（缺会话归属的存量结果不可确认） */
  confirmable: boolean;
}

/**
 * @param result 目标 AI 结果
 * @param onResultUpdated 确认成功后回传更新后的结果（置信度/审核状态随服务端重算变化）
 */
export function useConfirmResult(
  result: AiResult,
  onResultUpdated?: (result: AiResult) => void,
): UseConfirmResultReturn {
  const [confirming, setConfirming] = useState(false);
  const [confirmed, setConfirmed] = useState<boolean>(() => isResultConfirmed(result.result_id));
  const queryClient = useQueryClient();

  const confirm = async (): Promise<void> => {
    if (!result.session_id) {
      message.warning('该结果缺少会话归属，无法确认提交');
      return;
    }
    setConfirming(true);
    try {
      // 零编辑提交基线：content 非空直接用；被裁剪（G4）时经 C7 详情补齐
      let filledData = result.content;
      if (isEmptyRecordContent(filledData)) {
        const detail = await queryClient.fetchQuery({
          queryKey: ['ai-result', result.result_id],
          queryFn: () => getAiResult(result.result_id),
        });
        filledData = !isEmptyRecordContent(detail.content)
          ? detail.content
          : (detail.filled_data ?? {});
      }
      const data = await submitAgentResult(result.session_id, {
        result_id: result.result_id,
        filled_data: filledData,
        confirm: true,
      });
      markResultConfirmed(result.result_id);
      setConfirmed(true);
      message.success('已确认填报，置信度已重新核算并进入审核');
      onResultUpdated?.({
        ...result,
        confidence_score: data.confidence_score,
        review_strategy: data.review_strategy,
        review_status: data.review_status,
        fill_stats: data.fill_stats ?? result.fill_stats,
      });
    } catch (error) {
      notifyError(error);
    } finally {
      setConfirming(false);
    }
  };

  return {
    confirm,
    confirming,
    confirmed,
    confirmable: Boolean(result.session_id),
  };
}
