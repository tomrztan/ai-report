/**
 * TenantIdSelect —— 租户 ID 下拉（IdSelect remote 模式封装）。
 *
 * 选项经 MT-01 租户分页列表（keyword 名称/编码模糊匹配）远程检索，
 * label 携带「租户名称（编码｜状态）」，value 传 tenant_id——用户无需认识裸 UUID。
 * 供平台身份筛选/目标租户选择等处复用（租户数据平台可见性对齐 ADR-9 豁免段）。
 */
import { useQuery } from '@tanstack/react-query';
import { listTenants } from '@/api/admin';
import { TENANT_STATUS_TEXT } from '@/utils/constants';
import type { IdSelectOption } from './IdSelect';
import IdSelect from './IdSelect';

export interface TenantIdSelectProps {
  value?: string;
  onChange?: (value: string | undefined) => void;
  placeholder?: string;
  width?: number | string;
  disabled?: boolean;
}

/** 候选加载：keyword 模糊匹配（租户名称/编码），取前 50 条 */
async function loadTenantOptions(keyword: string): Promise<IdSelectOption[]> {
  const page = await listTenants({ keyword: keyword || undefined, page: 1, page_size: 50 });
  return (page.items ?? []).map((tenant) => ({
    value: tenant.tenant_id,
    label: `${tenant.tenant_name}（${tenant.tenant_code}｜${TENANT_STATUS_TEXT[tenant.status] ?? tenant.status}）`,
  }));
}

export default function TenantIdSelect({
  value,
  onChange,
  placeholder = '选择租户（可输入名称/编码模糊匹配）',
  width = 300,
  disabled = false,
}: TenantIdSelectProps) {
  // 预加载首屏候选（空关键字），后续 onSearch 走 IdSelect 防抖远程检索
  const preloadQuery = useQuery({
    queryKey: ['tenant-id-select-preload'],
    queryFn: () => loadTenantOptions(''),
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
      loadOptions={loadTenantOptions}
    />
  );
}
