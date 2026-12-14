/**
 * 认证与当前身份契约类型（MT-B3）：严格对应 backend/app/schemas/tenant.py
 * （LoginRequest / LoginData / MeMenuData）与 backend/app/api/routes/auth.py、me.py。
 */

/** 登录用户信息（JWT claims 同源：user_id / role / tenant_id / is_platform） */
export interface AuthUser {
  user_id: string;
  username: string;
  role: string;
  tenant_id: string | null;
  is_platform: boolean;
}

/** 登录请求体（username/password 必填；tenant_code 多租户同名消歧时选填） */
export interface LoginPayload {
  username: string;
  password: string;
  tenant_code?: string;
}

/** 登录响应数据（OAuth2 口令模式形态） */
export interface LoginData {
  access_token: string;
  token_type: string;
  user: AuthUser;
}

/** GET /api/me/menu 响应：当前身份可用菜单 key 清单（平台 / auth-off 返回全量） */
export interface MeMenuData {
  tenant_id: string | null;
  is_platform: boolean;
  menu_keys: string[];
}
