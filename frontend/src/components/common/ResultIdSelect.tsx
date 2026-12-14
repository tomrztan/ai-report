/**
 * ResultIdSelect —— AI 结果 ID 下拉（IdSelect 封装，audit_id = ai_results.result_id）。
 *
 * 选项经 G1 审核列表（可按检测任务过滤）加载，label 携带业务信息
 * 「生成类型｜置信度｜审核状态｜ID 前 8 位」，value 传 result_id——用户无需认识裸 UUID。
 * G1 暂无 keyword 参数：一次取 50 条后本地包含式模糊过滤（IdSelect local 模式）。
 */
import { useQuery } from '@tanstack/react-query';
import { listAudits } from '@/api/audit';
import { GENERATION_TYPE_TEXT } from '@/utils/constants';
import { REVIEW_STATUS_TEXT } from '@/utils/confidence';
import { formatConfidence } from '@/utils/format';
import type { IdSelectOption } from './IdSelect';
import IdSelect from './IdSelect';

export interface ResultIdSelectProps {
  value?: string;
  onChange?: (value: string | undefined) => void;
  placeholder?: string;
  width?: number | string;
  disabled?: boolean;
  /** 按检测任务过滤候选（生成报告弹窗中随所选任务联动） */
  taskId?: string;
}

export default function ResultIdSelect({
  value,
  onChange,
  placeholder = '选择 AI 结果（可选）',
  width = 300,
  disabled = false,
  taskId,
}: ResultIdSelectProps) {
  const optionsQuery = useQuery({
    queryKey: ['result-id-select-options', taskId ?? ''],
    queryFn: async () => {
      const page = await listAudits({ task_id: taskId || undefined, page: 1, page_size: 50 });
      return (page.items ?? []).map<IdSelectOption>((item) => ({
        value: item.audit_id,
        label: `${GENERATION_TYPE_TEXT[item.generation_type] ?? item.generation_type}｜置信 ${formatConfidence(item.confidence_score)}｜${
          REVIEW_STATUS_TEXT[item.review_status] ?? item.review_status
        }｜${item.audit_id.slice(0, 8)}…`,
      }));
    },
    staleTime: 30_000,
  });

  return (
    <IdSelect
      value={value}
      onChange={onChange}
      placeholder={placeholder}
      width={width}
      disabled={disabled}
      options={optionsQuery.data ?? []}
    />
  );
}
