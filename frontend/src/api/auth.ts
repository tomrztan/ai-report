/** 认证与当前身份 API（MT-B3）：登录签发租户绑定 JWT + 当前身份菜单功能包 */
import { getRequest, postRequest } from './http';
import type { LoginData, LoginPayload, MeMenuData } from '@/types/auth';

/** MT-05 登录：成功返回 access_token + user{user_id, username, role, tenant_id, is_platform}；失败 401 统一文案 */
export function loginApi(payload: LoginPayload): Promise<LoginData> {
  return postRequest<LoginData>('/api/auth/login', payload);
}

/** MT-02 当前身份可用菜单清单（平台 / auth-off 返回全量；租户返回本租户启用 key） */
export function getMeMenu(): Promise<MeMenuData> {
  return getRequest<MeMenuData>('/api/me/menu');
}
