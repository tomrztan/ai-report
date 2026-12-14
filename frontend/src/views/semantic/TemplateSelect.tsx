/** 模板下拉（语义坐标系各页签共用）：调 GET /api/templates 列表（D1），支持按名称搜索 */
import { useQuery } from '@tanstack/react-query';
import { Select } from 'antd';
import { listTemplates } from '@/api/template';

export interface TemplateSelectProps {
  value?: string;
  onChange?: (value: string | undefined) => void;
  /** 是否允许清空（默认允许） */
  allowClear?: boolean;
  placeholder?: string;
  style?: React.CSSProperties;
}

export default function TemplateSelect({
  value,
  onChange,
  allowClear = true,
  placeholder = '选择模板',
  style,
}: TemplateSelectProps) {
  const { data, isLoading } = useQuery({
    queryKey: ['semantic-template-options'],
    queryFn: () => listTemplates({ page: 1, page_size: 100 }),
    staleTime: 60_000,
  });

  const options = (data?.items ?? []).map((item) => ({
    value: item.template_id,
    label: item.name,
  }));

  return (
    <Select
      showSearch
      optionFilterProp="label"
      loading={isLoading}
      value={value}
      onChange={onChange}
      allowClear={allowClear}
      placeholder={placeholder}
      options={options}
      style={{ minWidth: 260, ...style }}
    />
  );
}
