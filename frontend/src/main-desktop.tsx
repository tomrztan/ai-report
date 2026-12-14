/** 桌面端（Electron）渲染层入口：DesktopRoot 已含 Provider 与主题，仅恢复登录态后挂载 */
import React from 'react';
import ReactDOM from 'react-dom/client';
import DesktopRoot from './desktop/DesktopRoot';
import { useAuthStore } from './stores/authStore';

// MT-B3：显式恢复持久化登录态（幂等；与 Web 入口同口径）
useAuthStore.getState().restore();

const rootElement = document.getElementById('root');
if (!rootElement) {
  throw new Error('未找到 #root 挂载节点');
}

ReactDOM.createRoot(rootElement).render(
  <React.StrictMode>
    <DesktopRoot />
  </React.StrictMode>,
);
