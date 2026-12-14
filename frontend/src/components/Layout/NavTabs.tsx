/**
 * Web 端水平多标签页导航条（2026-10-18 用户需求）。
 *
 * 行为：
 * - 路由变化时，若 pathname 精确命中某个已启用菜单项（query 不参与匹配，
 *   location.pathname 本身即不含 query），则新增/激活对应 tab（去重）；
 * - 菜单详情子路由（如 /tasks/:taskId）不新增 tab，仅当父级菜单 tab 已存在时高亮父级；
 * - 首个打开的 tab 为固定页签不可关闭，其余可关闭；
 * - 关闭当前激活 tab 时跳向相邻剩余 tab（右侧优先，无则左侧）；全部关闭回默认页
 *   （与 RootRedirect 同源：过滤后菜单首项）；
 * - tab 过多时横向滚动（不换行）。
 *
 * 状态归属：tab 列表为本组件内部 state（AppLayout 局部）——/login 路由注册在
 * AppLayout 之外，登出/切换账号时 AppLayout unmount，tab 状态随之自然重置，
 * 无需全局 store；菜单权限收缩（me/menu 变化）时同步移除已无权限的 tab。
 *
 * 已知限制：不做真实 keep-alive——tab 切换仍走 react-router 重挂载，
 * 页面内部状态（表单输入、滚动位置、Agent 会话临时态等）不会跨 tab 保留。
 */
import { useEffect, useMemo, useRef, useState, type MouseEvent as ReactMouseEvent } from 'react';
import { CloseOutlined } from '@ant-design/icons';
import { useLocation, useNavigate } from 'react-router-dom';
import NavTabsCss from './NavTabs.module.css';
import type { NavItem } from './navItems';

/** 单个页签数据 */
interface TabEntry {
  /** 菜单 key（与 path 一致），作 tab 唯一标识 */
  key: string;
  /** 跳转路径 */
  path: string;
  /** 中文标题（菜单 label） */
  label: string;
  /** 菜单小图标 */
  icon: NavItem['icon'];
}

function toEntry(item: NavItem): TabEntry {
  return { key: item.key, path: item.path, label: item.label, icon: item.icon };
}

interface NavTabsProps {
  /** 当前已启用的导航菜单项（filterNavItems/buildNavView 过滤结果，与侧栏同源） */
  items: NavItem[];
  /** 全部关闭时的回退路径（默认页，取过滤后菜单首项） */
  fallbackPath: string;
}

/** Web 端水平页签导航条：位于侧栏右侧内容列顶部（桌面分支不渲染，见 AppLayout） */
export default function NavTabs({ items, fallbackPath }: NavTabsProps) {
  const location = useLocation();
  const navigate = useNavigate();
  const [tabs, setTabs] = useState<TabEntry[]>([]);
  const [activeKey, setActiveKey] = useState<string | null>(null);
  // 关闭/权限收缩等回调中需要读取最新 tab 列表，用 ref 镜像避免闭包过期
  const tabsRef = useRef<TabEntry[]>([]);
  tabsRef.current = tabs;
  // items 为 useMemo 派生数组，父组件重渲染时引用可能变化，这里取 key 集合做依赖
  const itemKeys = useMemo(() => items.map((item) => item.key).join(','), [items]);

  // 路由变化：精确命中菜单 → 新增/激活 tab；子路由 → 仅激活已存在的父级 tab
  useEffect(() => {
    const pathname = location.pathname;
    const exact = items.find((item) => item.path === pathname);
    if (exact) {
      setTabs((prev) => (prev.some((tab) => tab.key === exact.key) ? prev : [...prev, toEntry(exact)]));
      setActiveKey(exact.key);
      return;
    }
    const parent = items.find((item) => pathname.startsWith(`${item.path}/`));
    if (parent && tabsRef.current.some((tab) => tab.key === parent.key)) {
      setActiveKey(parent.key);
    }
    // 其余路径（/404、未知路由等）不高亮，保持最后激活项
  }, [location.pathname, items, itemKeys]);

  // 菜单权限收缩（me/menu 变化）：移除已无权限的 tab；激活项被移除时回默认页
  useEffect(() => {
    const keys = new Set(itemKeys ? itemKeys.split(',') : []);
    const next = tabs.filter((tab) => keys.has(tab.key));
    if (next.length !== tabs.length) setTabs(next);
    if (activeKey !== null && !keys.has(activeKey)) {
      setActiveKey(null);
      navigate(fallbackPath, { replace: true });
    }
  }, [itemKeys, tabs, activeKey, navigate, fallbackPath]);

  /** 点击 tab：navigate 到该菜单路径 */
  const handleTabClick = (entry: TabEntry) => {
    setActiveKey(entry.key);
    navigate(entry.path);
  };

  /** 关闭 tab：首个（固定页签）拒绝；关闭激活项时右侧优先跳相邻 tab，无则回默认页 */
  const handleTabClose = (key: string) => {
    const current = tabsRef.current;
    const idx = current.findIndex((tab) => tab.key === key);
    if (idx <= 0) return;
    const next = current.filter((tab) => tab.key !== key);
    setTabs(next);
    if (key !== activeKey) return;
    // 移除后 next[idx] 即原右侧相邻项，无则取左侧
    const target = next[idx] ?? next[idx - 1];
    if (target) {
      setActiveKey(target.key);
      navigate(target.path);
    } else {
      setActiveKey(null);
      navigate(fallbackPath);
    }
  };

  /** 关闭按钮点击：阻止冒泡（避免触发页签本身的点击跳转） */
  const handleTabCloseClick = (event: ReactMouseEvent, key: string) => {
    event.stopPropagation();
    handleTabClose(key);
  };

  return (
    <div className={NavTabsCss.tabsBar}>
      <div className={NavTabsCss.tabs} role="tablist" aria-label="页面标签">
        {tabs.map((tab, idx) => (
          <div
            key={tab.key}
            role="tab"
            aria-selected={tab.key === activeKey}
            tabIndex={0}
            className={`${NavTabsCss.tab} ${tab.key === activeKey ? NavTabsCss.tabActive : ''}`}
            onClick={() => handleTabClick(tab)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' || event.key === ' ') handleTabClick(tab);
            }}
          >
            <span className={NavTabsCss.tabIcon}>{tab.icon}</span>
            <span className={NavTabsCss.tabLabel}>{tab.label}</span>
            {idx > 0 ? (
              <span
                role="button"
                tabIndex={-1}
                aria-label={`关闭 ${tab.label}`}
                className={NavTabsCss.closeBtn}
                onClick={(event) => handleTabCloseClick(event, tab.key)}
              >
                <CloseOutlined />
              </span>
            ) : null}
          </div>
        ))}
      </div>
    </div>
  );
}
