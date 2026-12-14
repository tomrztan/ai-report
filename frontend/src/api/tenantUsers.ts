/**
 * 租户用户管理 API（MT-05 收口）——两视角统一收口本模块（方案 A，注释裁定：
 * 未采用「平台视角挂 api/admin.ts」的备选，避免用户域端点散落两处；admin.ts 中
 * 原只读 listTenantUsers 已迁入为 listTenantUsersByAdmin，行为不变）。
 *
 * - 平台视角（require_platform_admin）：/api/admin/tenants/{tenant_id}/users*，
 *   可管理任意租户用户，每次操作后端写审计（operation=admin_cross_tenant）；
 * - 租户视角（require_tenant_admin）：/api/tenant/users*，目标租户恒为 JWT
 *   tenant_id claim，路径不带 tenant_id，严格租户过滤。
 *
 * 错误契约（调用方 notifyError 直显后端 message，不转译）：
 * - 40901 username 租户内唯一冲突；
 * - 42201 role 枚举非法 / 禁建 platform_admin / 密码 <8 位；
 * - 40001 空 PATCH / 平台身份误调租户端点；404 租户或用户不存在（跨租户同文案）。
 */
import { getRequest, patchRequest, postRequest } from './http';
import type {
  TenantUser,
  TenantUserCreatePayload,
  TenantUserListQuery,
  TenantUserPage,
  TenantUserUpdatePayload,
} from '@/types/admin';

/* ==================== 平台视角（/api/admin/tenants/{tenant_id}/users*） ==================== */

/** MT-05 租户用户分页清单（平台侧视图；自 admin.ts 迁入，URL 与响应结构不变） */
export function listTenantUsersByAdmin(
  tenantId: string,
  query: TenantUserListQuery,
): Promise<TenantUserPage> {
  return getRequest<TenantUserPage>(`/api/admin/tenants/${tenantId}/users`, query);
}

/** MT-05 创建租户用户（平台侧）：role 限 12 枚举内非 platform_admin（42201）；同名冲突 40901 */
export function createTenantUserByAdmin(
  tenantId: string,
  payload: TenantUserCreatePayload,
): Promise<TenantUser> {
  return postRequest<TenantUser>(`/api/admin/tenants/${tenantId}/users`, payload);
}

/** MT-05 更新租户用户（平台侧）：{display_name?, role?, status?, new_password?} 至少一项（空 PATCH 40001） */
export function updateTenantUserByAdmin(
  tenantId: string,
  userId: string,
  payload: TenantUserUpdatePayload,
): Promise<TenantUser> {
  return patchRequest<TenantUser>(`/api/admin/tenants/${tenantId}/users/${userId}`, payload);
}

/* ==================== 租户管理员视角（/api/tenant/users*） ==================== */

/** MT-05 本租户用户分页清单（租户管理员；status 可选过滤，严格租户隔离） */
export function listTenantUsers(query: TenantUserListQuery): Promise<TenantUserPage> {
  return getRequest<TenantUserPage>('/api/tenant/users', query);
}

/** MT-05 创建本租户用户（租户管理员；平台身份调用后端 40001 指引平台端点） */
export function createTenantUser(payload: TenantUserCreatePayload): Promise<TenantUser> {
  return postRequest<TenantUser>('/api/tenant/users', payload);
}

/** MT-05 更新本租户用户（租户管理员；跨租户 user_id 统一 404 不泄露存在性） */
export function updateTenantUser(
  userId: string,
  payload: TenantUserUpdatePayload,
): Promise<TenantUser> {
  return patchRequest<TenantUser>(`/api/tenant/users/${userId}`, payload);
}
