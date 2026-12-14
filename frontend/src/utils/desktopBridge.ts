/**
 * 桌面端（Electron）桥接层。
 *
 * Electron preload 通过 contextBridge 暴露 `window.ohsDesktop`（见 desktop/src/preload.ts）；
 * Web 部署下该对象不存在，本模块全部回退为空实现，对既有 Web 链路零影响。
 *
 * 桌面特有能力：
 * - 服务器地址运行时配置（app:// 本地加载，无法走同源 /api 相对路径）；
 * - 大模型 API Key 本地保存（主进程 safeStorage 加密），经 X-LLM-API-KEY 请求头传后端按请求覆盖。
 */

/** 桌面本地配置 */
export interface DesktopConfig {
  /** 后端服务地址，如 http://59.38.129.14:8080（空串 = 未配置，走同源相对路径） */
  serverUrl: string;
  /** 大模型 API Key（可选；空串 = 使用服务端环境变量密钥） */
  llmKey: string;
}

/** 预置默认服务器（安装即可用；用户可在设置中修改） */
export const DEFAULT_SERVER_URL = 'http://59.38.129.14:8080';

declare global {
  interface Window {
    ohsDesktop?: {
      /** 同步取配置（preload 启动时 sendSync 预取，保证首屏请求前可用） */
      getConfigSync(): DesktopConfig;
      saveConfig(patch: Partial<DesktopConfig>): Promise<DesktopConfig>;
    };
  }
}

let cached: DesktopConfig | null = null;

/** 是否运行在桌面壳内 */
export function isDesktop(): boolean {
  return typeof window !== 'undefined' && !!window.ohsDesktop;
}

/** 读取桌面配置（Web 环境返回空配置） */
export function getDesktopConfig(): DesktopConfig {
  if (!isDesktop()) {
    return { serverUrl: '', llmKey: '' };
  }
  if (!cached) {
    const raw = window.ohsDesktop?.getConfigSync();
    cached = {
      serverUrl: typeof raw?.serverUrl === 'string' ? raw.serverUrl : '',
      llmKey: typeof raw?.llmKey === 'string' ? raw.llmKey : '',
    };
  }
  return cached;
}

/** API 基地址：桌面取配置的服务器地址（去尾斜杠），Web 返回空串走同源相对路径 */
export function getApiBaseUrl(): string {
  const { serverUrl } = getDesktopConfig();
  return serverUrl ? serverUrl.replace(/\/+$/, '') : '';
}

/** 大模型 API Key（桌面设置填写；空串 = 用服务端配置） */
export function getLlmApiKey(): string {
  return getDesktopConfig().llmKey || '';
}

/** 保存桌面配置（主进程持久化 + Key 加密；更新内存缓存立即生效） */
export async function saveDesktopConfig(patch: Partial<DesktopConfig>): Promise<DesktopConfig> {
  if (!isDesktop() || !window.ohsDesktop) {
    return getDesktopConfig();
  }
  const next = await window.ohsDesktop.saveConfig(patch);
  cached = {
    serverUrl: typeof next?.serverUrl === 'string' ? next.serverUrl : '',
    llmKey: typeof next?.llmKey === 'string' ? next.llmKey : '',
  };
  return cached;
}

/** 规范化服务器地址输入：补协议头、去尾斜杠、去空白 */
export function normalizeServerUrl(input: string): string {
  let url = input.trim().replace(/\/+$/, '');
  if (url && !/^https?:\/\//i.test(url)) {
    url = `http://${url}`;
  }
  return url;
}
