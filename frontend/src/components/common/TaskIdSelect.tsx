/**
 * TaskIdSelect —— 检测任务 ID 下拉（IdSelect remote 模式封装）。
 *
 * 选项经 A2 任务分页列表（keyword 模糊匹配委托单位名称）远程检索，
 * label 携带业务信息「委托单位（编号｜状态）」，value 传 task_id——
 * 用户无需认识裸 UUID。供审计/标注/合规/日志等按 task_id 筛选处复用。
 */
import { useQuery } from '@tanstack/react-query';
import { listDetectionTasks } from '@/api/task';
import { TASK_STATUS_TEXT } from '@/utils/constants';
import type { IdSelectOption } from './IdSelect';
import IdSelect from './IdSelect';

export interface TaskIdSelectProps {
  value?: string;
  onChange?: (value: string | undefined) => void;
  placeholder?: string;
  width?: number | string;
  disabled?: boolean;
}

/** 候选加载：keyword 模糊匹配（委托单位名称），取前 50 条 */
async function loadTaskOptions(keyword: string): Promise<IdSelectOption[]> {
  const page = await listDetectionTasks({ keyword: keyword || undefined, page: 1, page_size: 50 });
  return (page.items ?? []).map((task) => ({
    value: task.task_id,
    label: `${task.client_name}（${task.task_no}｜${TASK_STATUS_TEXT[task.task_status] ?? task.task_status}）`,
  }));
}

export default function TaskIdSelect({
  value,
  onChange,
  placeholder = '按检测任务筛选（可输入委托单位模糊匹配）',
  width = 300,
  disabled = false,
}: TaskIdSelectProps) {
  // 预加载首屏候选（空关键字），后续 onSearch 走 IdSelect 防抖远程检索
  const preloadQuery = useQuery({
    queryKey: ['task-id-select-preload'],
    queryFn: () => loadTaskOptions(''),
    staleTime: 60_000,
  });

  return (
    <IdSelect
      value={value}
      onChange={onChange}
      placeholder={placeholder}
      width={width}
      disabled={disabled}
      options={preloadQuery.data ?? []}
      loadOptions={loadTaskOptions}
    />
  );
}
