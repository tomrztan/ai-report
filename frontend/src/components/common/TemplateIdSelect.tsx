/**
 * TemplateIdSelect —— 模板 ID 下拉（IdSelect remote 模式封装，RT-05 模板选择）。
 *
 * 选项经 D1 模板分页列表（keyword 模糊匹配模板名称）远程检索，
 * label 携带「模板名称（v 版本）」，value 传 template_id——用户无需认识裸 UUID。
 * 供生成报告/报告模板选择等处复用。
 */
import { useQuery } from '@tanstack/react-query';
import { listTemplates } from '@/api/template';
import type { IdSelectOption } from './IdSelect';
import IdSelect from './IdSelect';

export interface TemplateIdSelectProps {
  value?: string;
  onChange?: (value: string | undefined) => void;
  placeholder?: string;
  width?: number | string;
  disabled?: boolean;
}

/** 候选加载：keyword 模糊匹配（模板名称），取前 50 条 */
async function loadTemplateOptions(keyword: string): Promise<IdSelectOption[]> {
  const page = await listTemplates({ keyword: keyword || undefined, page: 1, page_size: 50 });
  return (page.items ?? []).map((template) => ({
    value: template.template_id,
    label: `${template.name}（v${template.version}）`,
  }));
}

export default function TemplateIdSelect({
  value,
  onChange,
  placeholder = '选择模板（可输入名称模糊匹配）',
  width = 300,
  disabled = false,
}: TemplateIdSelectProps) {
  // 预加载首屏候选（空关键字），后续 onSearch 走 IdSelect 防抖远程检索
  const preloadQuery = useQuery({
    queryKey: ['template-id-select-preload'],
    queryFn: () => loadTemplateOptions(''),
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
      loadOptions={loadTemplateOptions}
    />
  );
}
