/** 平台租户管理 API（MT-B1/B3，仅超级管理员；租户身份调用返回 403） */
import { getRequest, postRequest, putRequest } from './http';
import type {
  MenuPackageResult,
  TenantCreatePayload,
  TenantDetail,
  TenantListQuery,
  TenantSummary,
  TenantUpdatePayload,
} from '@/types/admin';
import type { PageResult } from '@/types/common';

/** MT-01 租户分页列表（keyword 名称/编码模糊匹配；含每租户用户计数） */
export function listTenants(query: TenantListQuery): Promise<PageResult<TenantSummary>> {
  return getRequest<PageResult<TenantSummary>>('/api/admin/tenants', query);
}

/** MT-01 创建租户（tenant_code 全局唯一，冲突 40903） */
export function createTenant(payload: TenantCreatePayload): Promise<TenantSummary> {
  return postRequest<TenantSummary>('/api/admin/tenants', payload);
}

/** MT-01 租户详情（含用户计数与当前启用功能包清单） */
export function getTenant(tenantId: string): Promise<TenantDetail> {
  return getRequest<TenantDetail>(`/api/admin/tenants/${tenantId}`);
}

/** MT-01 更新租户基础信息 / 停用启用（status=disabled 停用，其用户禁止登录） */
export function updateTenant(tenantId: string, payload: TenantUpdatePayload): Promise<TenantSummary> {
  return putRequest<TenantSummary>(`/api/admin/tenants/${tenantId}`, payload);
}

/** MT-02 分配菜单功能包（整包替换：以请求清单为准全量覆盖；未知 key 40001） */
export function updateTenantMenuPackage(tenantId: string, menuKeys: string[]): Promise<MenuPackageResult> {
  return putRequest<MenuPackageResult>(`/api/admin/tenants/${tenantId}/menu-package`, { menu_keys: menuKeys });
}

/**
 * MT-05 租户用户端点已整体迁至 api/tenantUsers.ts（两视角统一收口）：
 * 平台侧清单为 listTenantUsersByAdmin，创建/更新为 createTenantUserByAdmin /
 * updateTenantUserByAdmin（MT-05 收口后新增写端点）。
 */
