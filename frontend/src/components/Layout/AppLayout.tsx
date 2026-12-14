/**
 * 应用布局：Web 侧边栏 + 内容区；H5 顶部栏 + 底部导航（<768px）。
 * 顶栏提供凭证配置（API Key / Token，仅存本地）与健康状态入口。
 * MT-B3：导航按 GET /api/me/menu 菜单功能包动态过滤（失败回退全量）；
 * 平台身份追加「租户管理」；已登录用户可退出登录。
 */
import { useMemo, useState } from 'react';
import { Navigate, Outlet, useLocation, useNavigate } from 'react-router-dom';
import {
  AppstoreOutlined,
  ApiOutlined,
  KeyOutlined,
  LogoutOutlined,
  MessageOutlined,
  MoreOutlined,
  SettingOutlined,
  SafetyCertificateOutlined,
} from '@ant-design/icons';
import { Badge, Button, Drawer, Form, Input, Modal, Result, Select, Spin, Tag, Tooltip } from 'antd';
import { useQuery } from '@tanstack/react-query';
import AppLayoutCss from './AppLayout.module.css';
import NavTabs from './NavTabs';
import {
  ALL_NAV_ITEMS,
  buildNavView,
  filterNavItems,
  type NavItem,
  type NavView,
} from './navItems';
import { useIsMobile } from '@/hooks/useIsMobile';
import { useMeMenu } from '@/hooks/useMeMenu';
import { useAuthStore } from '@/stores/authStore';
import { isDesktop } from '@/utils/desktopBridge';
import { getHealth } from '@/api/system';
import { ROLE_OPTIONS } from '@/utils/permissions';

/** 当前激活的导航 key */
function useActiveKey(): string {
  const { pathname } = useLocation();
  return useMemo(() => {
    const hit = ALL_NAV_ITEMS.find(
      (item) => pathname === item.path || pathname.startsWith(`${item.path}/`),
    );
    return hit?.key ?? pathname;
  }, [pathname]);
}

/** 凭证配置弹窗（API Key / Bearer Token / 角色声明） */
function CredentialModal({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const [form] = Form.useForm<{ apiKey: string; token: string; role: string }>();
  const { apiKey, token, role, setApiKey, setToken, setRole } = useAuthStore();

  const handleSave = () => {
    const values = form.getFieldsValue();
    setApiKey((values.apiKey ?? '').trim());
    setToken((values.token ?? '').trim());
    setRole((values.role ?? '').trim());
    onClose();
  };

  return (
    <Modal
      title="接口凭证配置"
      open={open}
      onOk={handleSave}
      onCancel={onClose}
      okText="保存"
      cancelText="取消"
      destroyOnClose
    >
      <Form
        form={form}
        layout="vertical"
        initialValues={{ apiKey, token, role }}
        preserve={false}
      >
        <Form.Item
          name="apiKey"
          label="API Key（X-API-Key）"
          extra="仅保存在浏览器本地，通过请求头 X-API-Key 发送，不会写入数据库或日志"
        >
          <Input.Password placeholder="留空则使用环境变量 VITE_API_KEY" autoComplete="off" />
        </Form.Item>
        <Form.Item name="token" label="JWT Token（Authorization: Bearer）">
          <Input.Password placeholder="可选" autoComplete="off" />
        </Form.Item>
        <Form.Item
          name="role"
          label="角色声明（P1 软权限）"
          extra="声明为管理员 / 质量负责人后可见资质核验、反馈处理等操作；未声明时全部放行"
        >
          <Select options={ROLE_OPTIONS} allowClear />
        </Form.Item>
      </Form>
    </Modal>
  );
}

/** 健康状态徽标（SYS-01） */
function HealthBadge() {
  const { data } = useQuery({
    queryKey: ['health'],
    queryFn: getHealth,
    refetchInterval: 60_000,
    retry: 0,
    staleTime: 30_000,
  });

  if (!data) {
    return (
      <Tag icon={<ApiOutlined />} color="default" bordered={false}>
        服务未连接
      </Tag>
    );
  }
  const degraded = data.status === 'degraded';
  return (
    <Tooltip
      title={`数据库 ${data.checks.database} · LLM ${data.checks.llm} · 向量库 ${data.checks.vector_db} · v${data.version}`}
    >
      <Tag icon={<SafetyCertificateOutlined />} color={degraded ? 'warning' : 'success'} bordered={false}>
        {degraded ? '服务降级' : '服务正常'}
      </Tag>
    </Tooltip>
  );
}

/** 侧边栏菜单项按钮 */
function MenuButton({
  item,
  activeKey,
  onNavigate,
}: {
  item: NavItem;
  activeKey: string;
  onNavigate: (path: string) => void;
}) {
  return (
    <button
      key={item.key}
      type="button"
      className={`${AppLayoutCss.menuItem} ${activeKey === item.key ? AppLayoutCss.menuItemActive : ''}`}
      onClick={() => onNavigate(item.path)}
    >
      {item.icon}
      <span>{item.label}</span>
    </button>
  );
}

/** 登录用户徽标（MT-B3）：显示用户名 + 退出登录 */
function UserBadge() {
  const user = useAuthStore((state) => state.user);
  const logout = useAuthStore((state) => state.logout);
  const navigate = useNavigate();

  const handleLogout = () => {
    logout();
    navigate('/login', { replace: true });
  };

  if (!user) return null;
  return (
    <div className={AppLayoutCss.userChip}>
      <span className={AppLayoutCss.userName} title={user.username}>
        {user.username}
      </span>
      <Tooltip title="退出登录">
        <Button
          type="text"
          size="small"
          icon={<LogoutOutlined />}
          onClick={handleLogout}
          aria-label="退出登录"
        />
      </Tooltip>
    </div>
  );
}

export default function AppLayout() {
  const isMobile = useIsMobile();
  const activeKey = useActiveKey();
  const navigate = useNavigate();
  const [credOpen, setCredOpen] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const { apiKey, token } = useAuthStore();
  const role = useAuthStore((state) => state.role);
  // 桌面端（Electron）模式：菜单白名单收敛到三个核心功能，侧栏呈 DeepSeek Harness 式布局
  const desktop = isDesktop();
  // MT-B3：菜单功能包动态过滤（失败回退全量，见 useMeMenu）；
  // MT-05：用户管理为治理面条目，按角色（tenant_admin）可见
  const { menuKeys, isPlatform } = useMeMenu();
  const isTenantAdmin = role === 'tenant_admin';
  const navView: NavView = useMemo(
    () => buildNavView(filterNavItems(menuKeys, isPlatform, { isTenantAdmin, desktop })),
    [menuKeys, isPlatform, isTenantAdmin, desktop],
  );
  // 水平页签（NavTabs）数据源：与侧栏同源的过滤结果拉平（顶层 + 分组内全部条目）
  const navItems: NavItem[] = useMemo(
    () => [...navView.top, ...navView.groups.flatMap((group) => group.items)],
    [navView],
  );
  // 全部页签关闭时的回退路径：与 RootRedirect 同源（过滤后菜单首项）
  const defaultNavPath = navItems[0]?.path ?? '/404';

  // 未配置任何凭证时引导配置（不做硬阻断，允许浏览页面结构）
  const showAuthGuide = !apiKey && !token && !import.meta.env.VITE_API_KEY && !import.meta.env.VITE_AUTH_TOKEN;

  const handleNavigate = (path: string) => {
    navigate(path);
    setMoreOpen(false);
  };

  /** 桌面端侧栏「新会话」：跳转填报页并置待处理标记（挂载时跳过自动回载最近会话） */
  const handleDesktopNewSession = () => {
    window.sessionStorage.setItem('ohs-new-session-pending', '1');
    navigate('/agent/chat');
    window.dispatchEvent(new CustomEvent('ohs-new-session'));
  };

  if (isMobile) {
    return (
      <div className={AppLayoutCss.mobileShell}>
        <header className={AppLayoutCss.mobileHeader}>
          <span className={AppLayoutCss.brand}>
            <MessageOutlined /> 职业卫生智能填报
          </span>
          <Badge dot={showAuthGuide}>
            <Button
              type="text"
              size="small"
              icon={<KeyOutlined />}
              onClick={() => setCredOpen(true)}
              aria-label="接口凭证配置"
            />
          </Badge>
          <UserBadge />
        </header>
        <main className={AppLayoutCss.mobileMain}>
          {showAuthGuide ? (
            <Result
              status="info"
              title="尚未配置接口凭证"
              subTitle="点击右上角钥匙图标配置 API Key 或 Token 后即可联通后端服务"
              style={{ padding: 16 }}
            />
          ) : null}
          <Outlet />
        </main>
        <nav className={AppLayoutCss.mobileNav}>
          {navView.primary.map((item) => (
            <button
              key={item.key}
              type="button"
              className={`${AppLayoutCss.navBtn} ${activeKey === item.key ? AppLayoutCss.navBtnActive : ''}`}
              onClick={() => handleNavigate(item.path)}
            >
              {item.icon}
              <span>{item.label}</span>
            </button>
          ))}
          <button
            type="button"
            className={AppLayoutCss.navBtn}
            onClick={() => setMoreOpen(true)}
          >
            <MoreOutlined />
            <span>更多</span>
          </button>
        </nav>
        <Drawer
          title="更多功能"
          placement="bottom"
          height="auto"
          open={moreOpen}
          onClose={() => setMoreOpen(false)}
          styles={{
            content: {
              borderRadius: 'var(--oui-radius-sheet) var(--oui-radius-sheet) 0 0',
            },
            body: { padding: '8px 16px 24px' },
          }}
        >
          <div className={AppLayoutCss.moreGrid}>
            {navView.secondary.map((item) => (
              <button
                key={item.key}
                type="button"
                className={AppLayoutCss.moreItem}
                onClick={() => handleNavigate(item.path)}
              >
                {item.icon}
                <span>{item.label}</span>
              </button>
            ))}
          </div>
        </Drawer>
        <CredentialModal open={credOpen} onClose={() => setCredOpen(false)} />
      </div>
    );
  }

  return (
    <div className={AppLayoutCss.shell}>
      <aside className={`${AppLayoutCss.sider} ${desktop ? AppLayoutCss.siderDesktop : ''}`}>
        <div className={AppLayoutCss.brand}>
          <AppstoreOutlined />
          <span>{desktop ? '职业卫生智能填报助手' : '职业卫生智能管理系统'}</span>
        </div>
        {desktop && (
          <button
            type="button"
            className={AppLayoutCss.newChatBtn}
            onClick={handleDesktopNewSession}
          >
            <MessageOutlined />
            <span>新会话</span>
          </button>
        )}
        <nav className={AppLayoutCss.menu}>
          {navView.top.map((item) => (
            <MenuButton key={item.key} item={item} activeKey={activeKey} onNavigate={navigate} />
          ))}
          {navView.groups.map((group) => (
            <div key={group.key} className={AppLayoutCss.menuGroup}>
              <div className={AppLayoutCss.menuGroupLabel}>{group.label}</div>
              {group.items.map((item) => (
                <MenuButton
                  key={item.key}
                  item={item}
                  activeKey={activeKey}
                  onNavigate={navigate}
                />
              ))}
            </div>
          ))}
        </nav>
        <div className={AppLayoutCss.siderFooter}>
          <HealthBadge />
          <UserBadge />
          {desktop ? (
            // 桌面端：设置入口固定侧栏左下角（服务器地址 / 大模型 Key）
            <Button
              block
              size="small"
              icon={<SettingOutlined />}
              onClick={() => window.dispatchEvent(new CustomEvent('ohs-open-settings'))}
            >
              设置
            </Button>
          ) : (
            <Badge dot={showAuthGuide}>
              <Button
                block
                size="small"
                icon={<KeyOutlined />}
                onClick={() => setCredOpen(true)}
              >
                接口凭证
              </Button>
            </Badge>
          )}
        </div>
      </aside>
      <div className={AppLayoutCss.mainArea}>
        {/* 水平页签导航条：仅 Web 分支渲染（桌面 Electron 分支不出现，H5 在上方已提前返回） */}
        {!desktop ? <NavTabs items={navItems} fallbackPath={defaultNavPath} /> : null}
        <main className={AppLayoutCss.content}>
          {showAuthGuide ? (
            <Result
              status="info"
              title="尚未配置接口凭证"
              subTitle="点击左下角「接口凭证」配置 API Key 或 Token 后即可联通后端服务"
            />
          ) : null}
          <Outlet />
        </main>
      </div>
      <CredentialModal open={credOpen} onClose={() => setCredOpen(false)} />
    </div>
  );
}

/** 根路由重定向（MT-B3）：等待 me/menu 返回后落首个已启用菜单，无任何启用菜单时落 404 页 */
export function RootRedirect() {
  const { menuKeys, isPlatform, isPending } = useMeMenu();
  const role = useAuthStore((state) => state.role);
  // B3-G1：me/menu 请求期间不执行重定向——否则先按全量首项跳转，
  // 功能包返回后若不含该项则路由被注销，落 /404（竞态）。
  if (isPending) {
    return (
      <div className={AppLayoutCss.redirectPending}>
        <Spin size="large" />
      </div>
    );
  }
  const items = filterNavItems(menuKeys, isPlatform, {
    isTenantAdmin: role === 'tenant_admin',
    desktop: isDesktop(),
  });
  // 登录后首页固定为智能填报（Web / 桌面统一，用户需求 2026-10-21）；
  // 功能包未启用智能填报时回退首个已启用菜单
  const defaultPath = items.some((item) => item.path === '/agent/chat')
    ? '/agent/chat'
    : items[0]?.path ?? '/404';
  return <Navigate to={defaultPath} replace />;
}
