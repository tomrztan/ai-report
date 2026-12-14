/** 导航菜单定义（P0 全部 11 页 + P1 新增合规检查 / 机构资质 / 模型优化；阶段 2 新增语义坐标系 / 上下文记忆；模板管理 / 模型优化 / 系统日志归入「系统管理」分组；MT-B3 新增平台保留「租户管理」） */
import type { ReactNode } from 'react';
import {
  AuditOutlined,
  BookOutlined,
  CloudUploadOutlined,
  DatabaseOutlined,
  ExperimentOutlined,
  FileDoneOutlined,
  FileProtectOutlined,
  FileTextOutlined,
  MessageOutlined,
  ProfileOutlined,
  SafetyCertificateOutlined,
  ClusterOutlined,
  TagsOutlined,
  TeamOutlined,
  ThunderboltOutlined,
  UserOutlined,
} from '@ant-design/icons';

/**
 * 导航可见性覆盖（MT-05 治理面扩展）：独立于 menu_keys 功能包语义——
 * 治理面条目（平台管理 / 用户管理）不参与功能包分配，按身份角色直接裁定可见性。
 * 缺省 undefined = 跟随菜单功能包（menuKeys）过滤，既有条目行为不变。
 */
export type NavVisibility = 'platform' | 'admin';

export interface NavItem {
  /** 路由 path */
  path: string;
  /** 菜单 key（与 path 一致） */
  key: string;
  /** 中文文案 */
  label: string;
  icon: ReactNode;
  /** 所属分组 key；缺省为顶层 */
  group?: string;
  /** H5 底部导航（最多 4 个 + 更多） */
  primary?: boolean;
  /** 可见性覆盖（platform/admin 治理面条目专用；勿与 menu_keys 语义混用） */
  visibility?: NavVisibility;
}

export interface NavGroup {
  key: string;
  label: string;
  items: NavItem[];
}

export const NAV_ITEMS: NavItem[] = [
  {
    path: '/agent/chat',
    key: '/agent/chat',
    label: '智能填报',
    icon: <MessageOutlined />,
    primary: true,
  },
  { path: '/tasks', key: '/tasks', label: '检测任务', icon: <ProfileOutlined />, primary: true },
  {
    path: '/materials',
    key: '/materials',
    label: '资料处理',
    icon: <CloudUploadOutlined />,
    primary: true,
  },
  {
    path: '/reports',
    key: '/reports',
    label: '报告管理',
    icon: <FileDoneOutlined />,
    primary: true,
  },
  {
    path: '/audits',
    key: '/audits',
    label: '置信度审核',
    icon: <AuditOutlined />,
  },
  {
    path: '/prompts',
    key: '/prompts',
    label: '提示词版本',
    icon: <TagsOutlined />,
  },
  {
    path: '/standards',
    key: '/standards',
    label: '知识库',
    icon: <BookOutlined />,
  },
  {
    path: '/semantic',
    key: '/semantic',
    label: '语义坐标系',
    icon: <ClusterOutlined />,
  },
  {
    path: '/memory',
    key: '/memory',
    label: '上下文记忆',
    icon: <DatabaseOutlined />,
  },
  {
    path: '/annotations',
    key: '/annotations',
    label: '标注管理',
    icon: <ExperimentOutlined />,
  },
  {
    path: '/compliance',
    key: '/compliance',
    label: '合规检查',
    icon: <FileProtectOutlined />,
  },
  {
    path: '/agencies',
    key: '/agencies',
    label: '机构资质',
    icon: <SafetyCertificateOutlined />,
  },
  {
    path: '/templates',
    key: '/templates',
    label: '模板管理',
    icon: <FileTextOutlined />,
    group: 'system',
  },
  {
    path: '/optimization',
    key: '/optimization',
    label: '模型优化',
    icon: <ThunderboltOutlined />,
    group: 'system',
  },
  { path: '/logs', key: '/logs', label: '系统日志', icon: <ThunderboltOutlined />, group: 'system' },
];

/** 平台保留导航（MT-B3）：仅超级管理员可见，不参与租户功能包分配（后端 PLATFORM_RESERVED_MENU_KEYS） */
export const PLATFORM_NAV_ITEM: NavItem = {
  path: '/admin/tenants',
  key: '/admin/tenants',
  label: '租户管理',
  icon: <TeamOutlined />,
  group: 'system',
  visibility: 'platform',
};

/** 用户管理导航（MT-05 治理面）：不受功能包门控（后端 require_tenant_admin），
 * 仅租户管理员 / 平台身份可见；走 /api/tenant/users 租户视角端点 */
export const TENANT_USERS_NAV_ITEM: NavItem = {
  path: '/tenant/users',
  key: '/tenant/users',
  label: '用户管理',
  icon: <UserOutlined />,
  group: 'system',
  visibility: 'admin',
};

/** 全量导航（含平台 / 治理面保留项）：菜单过滤的输入源 */
export const ALL_NAV_ITEMS: NavItem[] = [...NAV_ITEMS, PLATFORM_NAV_ITEM, TENANT_USERS_NAV_ITEM];

/**
 * 桌面端（Electron）导航白名单（2026-10-18 用户裁定：单会话窗口收敛）：
 * 桌面应用仅保留「智能填报」一个会话入口（会话内意图路由已承载
 * 填报 / 报告生成 / 知识问答），其余菜单全部隐藏；
 * 仅在 filterNavItems 传 options.desktop 时生效，Web 端不受影响。
 */
export const DESKTOP_NAV_KEYS: ReadonlySet<string> = new Set(['/agent/chat']);

/** 分组定义（按分组顺序渲染于顶层菜单之后；分组内成员随过滤结果动态计算） */
export const NAV_GROUPS: NavGroup[] = [
  {
    key: 'system',
    label: '系统管理',
    items: [],
  },
];

/** 导航过滤附加身份条件（治理面条目使用；缺省值不影响既有两参调用契约） */
export interface NavFilterOptions {
  /** 当前用户是否租户管理员（role=tenant_admin）；平台身份无需声明即满足 admin 可见 */
  isTenantAdmin?: boolean;
  /** 桌面端模式：在功能包/身份过滤之上再叠加 DESKTOP_NAV_KEYS 白名单（Web 不传即不受影响） */
  desktop?: boolean;
}

/**
 * 按菜单功能包过滤导航（MT-B3 动态菜单核心；MT-05 扩展治理面条目）：
 * - visibility=platform：仅 isPlatform 可见（原平台保留项判定，改为字段驱动）；
 * - visibility=admin：isPlatform 或 isTenantAdmin 可见（用户管理，治理面不进功能包）；
 * - 其余项：menuKeys = null 回退全量（me/menu 失败或未返回，auth-off 开发态兼容），
 *   否则以 menuKeys 是否包含该 key 为准（空集合 = 默认拒绝，全部隐藏）。
 */
export function filterNavItems(
  menuKeys: ReadonlySet<string> | null,
  isPlatform: boolean,
  options: NavFilterOptions = {},
): NavItem[] {
  return ALL_NAV_ITEMS.filter((item) => {
    // 桌面白名单**最先**判定：治理面条目（租户管理/用户管理）虽不受功能包约束，
    // 但桌面应用只保留三个核心功能——平台管理员登录时也不得漏进「系统管理」分组
    if (options.desktop === true && !DESKTOP_NAV_KEYS.has(item.key)) return false;
    if (item.visibility === 'platform') return isPlatform;
    if (item.visibility === 'admin') return isPlatform || options.isTenantAdmin === true;
    if (menuKeys === null) return true;
    return menuKeys.has(item.key);
  });
}

/** 导航视图：侧边栏（顶层 + 分组）与 H5（底部主 + 更多）所需的全部分组结果 */
export interface NavView {
  top: NavItem[];
  groups: NavGroup[];
  primary: NavItem[];
  secondary: NavItem[];
}

/** 由过滤后的导航项构建各分组视图（分组顺序沿用 NAV_GROUPS 定义，空分组剔除） */
export function buildNavView(items: NavItem[]): NavView {
  return {
    top: items.filter((item) => !item.group),
    groups: NAV_GROUPS.map((group) => ({
      ...group,
      items: items.filter((item) => item.group === group.key),
    })).filter((group) => group.items.length > 0),
    primary: items.filter((item) => item.primary),
    secondary: items.filter((item) => !item.primary),
  };
}

/** 静态全量视图（供不依赖功能包的场景使用，如 activeKey 匹配） */
export const FULL_NAV_VIEW: NavView = buildNavView(ALL_NAV_ITEMS);
