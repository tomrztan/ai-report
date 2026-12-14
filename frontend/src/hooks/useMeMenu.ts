/**
 * 当前身份菜单功能包（MT-B3）：AppLayout 动态导航与 App 条件注册路由的数据源。
 *
 * 回退语义（向后兼容 auth-off 开发态）：
 * - 请求成功：menuKeys = 本租户启用 key 集合（可为空集合 = 默认拒绝，不回退）；
 * - 请求失败：menuKeys = null（全量菜单兜底）+ console.warning 留痕（B3-S3：在 useEffect 打印，防渲染期重复）；
 * - 请求进行中（isPending）：menuKeys = null 但调用方应等待——RootRedirect 等依赖具体菜单
 *   的重定向决策在 isPending 期间渲染等待态（B3-G1：避免先按全量首项跳转、功能包返回后
 *   该项被注销落 /404 的竞态）；
 * - isPlatform：me/menu 响应与登录用户（authStore）任一为平台身份即视为平台。
 */
import { useEffect } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useLocation } from 'react-router-dom';
import { getMeMenu } from '@/api/auth';
import { useAuthStore } from '@/stores/authStore';

export interface MeMenuResult {
  /** 启用 menu_key 集合；null = 回退全量菜单（请求失败或尚未返回） */
  menuKeys: ReadonlySet<string> | null;
  /** 是否平台身份（超级管理员：追加「租户管理」导航与路由） */
  isPlatform: boolean;
  /** me/menu 请求进行中（未返回且未失败）；依赖具体菜单的决策（如根重定向）应等待其结束 */
  isPending: boolean;
  /** 请求已失败（menuKeys 已回退全量菜单） */
  isError: boolean;
}

export function useMeMenu(): MeMenuResult {
  const loginUserPlatform = useAuthStore((state) => state.user?.is_platform ?? false);
  const { pathname } = useLocation();
  const query = useQuery({
    queryKey: ['me-menu'],
    queryFn: getMeMenu,
    retry: 0,
    staleTime: 60_000,
    // 登录页不请求（未登录时 auth-on 后端必回 401，徒增提示与噪音）
    enabled: pathname !== '/login',
  });

  // B3-S3：失败留痕移入副作用，避免渲染期间在 StrictMode / 并发渲染下重复打印
  useEffect(() => {
    if (query.isError) {
      // eslint-disable-next-line no-console
      console.warn('[me-menu] 菜单功能包加载失败，回退全量菜单：', query.error);
    }
  }, [query.isError, query.error]);

  const data = query.data;
  if (!data) {
    return {
      menuKeys: null,
      isPlatform: loginUserPlatform,
      isPending: query.isPending,
      isError: query.isError,
    };
  }
  return {
    menuKeys: new Set(data.menu_keys),
    isPlatform: data.is_platform || loginUserPlatform,
    isPending: false,
    isError: false,
  };
}
