import React from 'react';
import ReactDOM from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { App as AntdApp, ConfigProvider, theme as antdTheme } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import dayjs from 'dayjs';
import 'dayjs/locale/zh-cn';
import App from './App';
import { useAuthStore } from './stores/authStore';
import './styles/global.css';

dayjs.locale('zh-cn');

/*
 * Siemens iX 工业级主题令牌（Web 端）：
 * 与 src/styles/tokens.css 的 --ix-* CSS 变量保持同源取值（AntD token 不支持 var()，
 * 需以字面量同步，改动时两处必须一起更新）。
 * 工业风：深蓝主色 / 小圆角 / 13px 基准字号 + 30px 控件高度（高信息密度）。
 */
const ixThemeToken = {
  colorPrimary: '#000048',
  colorSuccess: '#1f7a3d',
  colorWarning: '#b25e00',
  colorError: '#cc3b3b',
  colorInfo: '#00646b',
  colorLink: '#00646b',
  colorBgLayout: '#eff2f4',
  colorBorder: '#dcdfe3',
  colorBorderSecondary: '#e6e9ec',
  colorText: '#16191d',
  colorTextSecondary: '#545a62',
  colorTextTertiary: '#8e949c',
  borderRadius: 2,
  borderRadiusLG: 4,
  fontSize: 13,
  controlHeight: 30,
} as const;

/** TanStack Query 全局默认：失败重试 1 次、窗口聚焦不自动刷新 */
const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
      staleTime: 15_000,
    },
  },
});

const rootElement = document.getElementById('root');
if (!rootElement) {
  throw new Error('未找到 #root 挂载节点');
}

// MT-B3：显式恢复持久化登录态（幂等；persist 已水合时为空操作）
useAuthStore.getState().restore();

ReactDOM.createRoot(rootElement).render(
  <React.StrictMode>
    <ConfigProvider
      locale={zhCN}
      theme={{
        algorithm: antdTheme.defaultAlgorithm,
        token: ixThemeToken,
      }}
    >
      <AntdApp>
        <QueryClientProvider client={queryClient}>
          <BrowserRouter>
            <App />
          </BrowserRouter>
        </QueryClientProvider>
      </AntdApp>
    </ConfigProvider>
  </React.StrictMode>,
);
