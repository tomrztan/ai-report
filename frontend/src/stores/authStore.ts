/**
 * 认证/凭证 store（MT-B3）：登录态（JWT + 用户）与开发态凭证（API Key）。
 * 仅存内存 + localStorage（key：ohs-auth），禁止入库入日志。
 *
 * - loginSuccess：写入 token/user/role 并清空开发态 API Key（保证 Bearer 头优先生效）；
 * - logout：清空登录态（保留手动配置的 API Key，便于开发态继续使用）；
 * - clearCredentials：401 全局兜底，全量清空；
 * - restore：显式从 localStorage 恢复（persist 自动水合的兜底，幂等）。
 */
import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import type { AuthUser, LoginData } from '@/types/auth';
import { useSessionStore } from '@/stores/sessionStore';
import { clearConfirmedResults } from '@/utils/resultConfirmState';

/** localStorage 持久化 key（ohs_ 前缀） */
export const AUTH_STORAGE_KEY = 'ohs-auth';

/** 旧版持久化 key（本批次前使用），一次性迁移到 ohs-auth，避免存量开发凭证丢失 */
const LEGACY_STORAGE_KEY = 'oh-auth';

interface AuthState {
  apiKey: string;
  token: string;
  operatorId: string;
  /** P1 软权限：角色声明（登录后取 user.role），空值表示未声明（操作全部放行） */
  role: string;
  /** 登录用户（null = 未登录 / 开发态凭证模式） */
  user: AuthUser | null;
  setApiKey: (key: string) => void;
  setToken: (token: string) => void;
  setOperatorId: (id: string) => void;
  setRole: (role: string) => void;
  /** 登录成功（MT-05）：落 token/user/role，清空 API Key 使 Bearer 优先 */
  loginSuccess: (data: LoginData) => void;
  /** 退出登录：清空登录态（保留开发态 API Key 与角色声明） */
  logout: () => void;
  /** 全量清空（401 未认证兜底路径使用） */
  clearCredentials: () => void;
  /** 从 localStorage 显式恢复持久化登录态（幂等；内存态已有 token 时不覆盖） */
  restore: () => void;
}

/** AuthUser 类型守卫（unknown → AuthUser，零 any） */
function isAuthUser(value: unknown): value is AuthUser {
  if (value === null || typeof value !== 'object') return false;
  const candidate = value as Partial<Record<keyof AuthUser, unknown>>;
  return (
    typeof candidate.user_id === 'string' &&
    typeof candidate.username === 'string' &&
    typeof candidate.role === 'string' &&
    typeof candidate.is_platform === 'boolean'
  );
}

/** 旧 key 一次性迁移（须在 store 创建前执行，persist 水合才能读到） */
function migrateLegacyStorage(): void {
  try {
    const legacy = window.localStorage.getItem(LEGACY_STORAGE_KEY);
    if (!legacy) return;
    if (!window.localStorage.getItem(AUTH_STORAGE_KEY)) {
      window.localStorage.setItem(AUTH_STORAGE_KEY, legacy);
    }
    // B3-S1：迁移成功即删旧 key，防止凭证明文双份残留
    // （新 key 已存在时旧值视为已被取代，同样删除）
    window.localStorage.removeItem(LEGACY_STORAGE_KEY);
  } catch {
    /* 隐私模式等 localStorage 不可用场景：跳过迁移 */
  }
}
migrateLegacyStorage();

export const useAuthStore = create<AuthState>()(
  persist(
    (set, get) => ({
      apiKey: '',
      token: '',
      operatorId: 'local_user',
      role: '',
      user: null,
      setApiKey: (apiKey) => set({ apiKey }),
      setToken: (token) => set({ token }),
      setOperatorId: (operatorId) => set({ operatorId }),
      setRole: (role) => set({ role }),
      loginSuccess: (data) => {
        // 账号切换清理先行：上一账号的会话列表/已选模板/挂载资料/确认态不残留到新账号
        useSessionStore.getState().resetForAccountSwitch();
        clearConfirmedResults();
        set({
          token: data.access_token,
          user: data.user,
          role: data.user.role,
          operatorId: data.user.user_id,
          apiKey: '',
        });
      },
      logout: () => {
        useSessionStore.getState().resetForAccountSwitch();
        clearConfirmedResults();
        set({ token: '', user: null, role: '' });
      },
      clearCredentials: () => {
        useSessionStore.getState().resetForAccountSwitch();
        clearConfirmedResults();
        set({ apiKey: '', token: '', user: null, role: '' });
      },
      restore: () => {
        try {
          const raw = window.localStorage.getItem(AUTH_STORAGE_KEY);
          if (!raw) return;
          const parsed: unknown = JSON.parse(raw);
          if (parsed === null || typeof parsed !== 'object') return;
          const state = (parsed as { state?: unknown }).state;
          if (state === null || typeof state !== 'object') return;
          const candidate = state as { token?: unknown; role?: unknown; user?: unknown };
          // 幂等：内存态已有 token（persist 已水合或活跃会话）时不覆盖
          if (get().token) return;
          if (typeof candidate.token !== 'string' || !candidate.token) return;
          set({
            token: candidate.token,
            role: typeof candidate.role === 'string' ? candidate.role : '',
            user: isAuthUser(candidate.user) ? candidate.user : null,
          });
        } catch {
          /* 解析失败（损坏的持久化数据）：忽略 */
        }
      },
    }),
    { name: AUTH_STORAGE_KEY, version: 1 },
  ),
);
