/**
 * 前端软权限判断（API契约-P1 4.4-7：P0 未引入 RBAC，JWT claim role 软校验，缺失时放行）。
 * 规则：authStore.role 已声明时，核验 / 处理类操作仅 MANAGE_ROLES 可见；未声明（空值，
 * 历史 Token 或 API Key 接入）时全部显示，不破坏 P0 行为。
 */
import { useAuthStore } from '@/stores/authStore';

/** 可执行核验 / 处理类操作的角色 */
export const MANAGE_ROLES = ['admin', 'quality_manager'] as const;

/** 全量角色候选（用于凭证配置处选择） */
export const ROLE_OPTIONS: Array<{ value: string; label: string }> = [
  { value: '', label: '未声明（全部操作放行）' },
  { value: 'admin', label: '管理员' },
  { value: 'quality_manager', label: '质量负责人' },
  { value: 'reviewer', label: '审核人' },
  { value: 'operator', label: '业务操作员' },
];

/** 是否可执行核验 / 处理类操作 */
export function isAgencyAdmin(): boolean {
  const role = useAuthStore.getState().role;
  if (!role) return true;
  return (MANAGE_ROLES as readonly string[]).includes(role);
}
