/**
 * 平台租户管理契约类型（MT-B3）：对应 backend/app/api/routes/admin.py 响应结构
 * 与 backend/app/schemas/tenant.py（TenantCreate / TenantUpdate / MenuPackageUpdate）。
 */
import type { PageResult } from './common';

/** 租户状态：active 启用 / disabled 停用（停用后其全部用户禁止登录，数据保留） */
export type TenantStatus = 'active' | 'disabled';

/** 租户摘要（列表行 / 创建与更新响应） */
export interface TenantSummary {
  tenant_id: string;
  tenant_name: string;
  tenant_code: string;
  contact: string | null;
  status: TenantStatus;
  /** 配额（预留字段，当前版本后端不消费） */
  quota: Record<string, unknown>;
  created_at: string;
  updated_at: string;
  /** 列表 / 详情接口附带；更新接口响应不附带 */
  user_count?: number;
}

/** 租户详情：摘要 + 当前启用功能包清单 */
export interface TenantDetail extends TenantSummary {
  menu_keys: string[];
}

/** 租户列表查询参数（keyword 名称/编码模糊匹配） */
export interface TenantListQuery {
  page?: number;
  page_size?: number;
  keyword?: string;
  status?: TenantStatus;
}

/** 创建租户入参（tenant_code 全局唯一，冲突 40903） */
export interface TenantCreatePayload {
  tenant_name: string;
  tenant_code: string;
  contact?: string;
}

/** 更新租户入参（status=disabled 即停用） */
export interface TenantUpdatePayload {
  tenant_name?: string;
  contact?: string;
  status?: TenantStatus;
}

/** 功能包整包替换响应 */
export interface MenuPackageResult {
  tenant_id: string;
  menu_keys: string[];
}

/** 租户用户（平台侧视图，MT-05；MT-05 收口后含归属租户与写端点） */
export interface TenantUser {
  user_id: string;
  username: string;
  display_name: string | null;
  role: string;
  /** 归属租户（平台账号为 null） */
  tenant_id: string | null;
  /** 归属租户编码/名称（平台身份全租户账号视图附带；租户视角清单不带） */
  tenant_code?: string;
  tenant_name?: string;
  status: string;
  is_platform: boolean;
  last_login_at: string | null;
  created_at: string;
}

/** 创建租户用户入参（MT-05 收口：role 限 12 枚举内非 platform_admin；密码 ≥8 位） */
export interface TenantUserCreatePayload {
  username: string;
  password: string;
  role: string;
  display_name?: string;
  /** 目标租户（平台身份经租户端点建号时必填；租户身份忽略） */
  tenant_id?: string;
}

/** 更新租户用户入参（全部可选，至少一项；new_password 即 reset-password） */
export interface TenantUserUpdatePayload {
  display_name?: string;
  role?: string;
  status?: TenantStatus;
  new_password?: string;
}

/** 租户用户列表查询参数 */
export interface TenantUserListQuery {
  page?: number;
  page_size?: number;
  status?: string;
  /** 按租户过滤（仅平台身份全租户账号视图生效） */
  tenant_id?: string;
}

/** 用户分页响应别名（后端 build_page_data 与 PageResult 同构） */
export type TenantUserPage = PageResult<TenantUser>;
