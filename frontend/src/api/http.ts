import axios, {
  AxiosError,
  type AxiosInstance,
  type AxiosRequestConfig,
  type AxiosResponse,
  type InternalAxiosRequestConfig,
} from 'axios';
import { message as antdMessage } from 'antd';
import { ApiErrorCode, type ApiEnvelope, type PageResult } from '@/types/common';
import { useAuthStore } from '@/stores/authStore';
import { getApiBaseUrl, getLlmApiKey } from '@/utils/desktopBridge';
import { newTraceId } from '@/utils/trace';

/** 业务异常：携带契约中的 code / message / data */
export class ApiError extends Error {
  public readonly code: number;
  public readonly data: unknown;
  public readonly httpStatus: number;

  constructor(code: number, msg: string, data: unknown, httpStatus: number) {
    super(msg);
    this.name = 'ApiError';
    this.code = code;
    this.data = data;
    this.httpStatus = httpStatus;
  }
}

/** 是否为业务异常类型守卫 */
export function isApiError(error: unknown): error is ApiError {
  return error instanceof ApiError;
}

/** 从 unknown 中提取可展示的错误文案 */
export function resolveErrorMessage(error: unknown): string {
  if (isApiError(error)) return error.message;
  if (error instanceof Error) return error.message;
  if (typeof error === 'string') return error;
  return '请求失败，请稍后重试';
}

/** 提取契约错误码（非业务异常时返回 undefined） */
export function resolveErrorCode(error: unknown): number | undefined {
  return isApiError(error) ? error.code : undefined;
}

/** 429 限流降级提示文案 */
const RATE_LIMIT_HINT = '请求过于频繁，系统已触发限流保护，请稍后重试或降低并发';

/** 统一错误提示（供拦截器与页面复用） */
export function notifyError(error: unknown): void {
  const msg = resolveErrorMessage(error);
  if (isApiError(error) && error.code === ApiErrorCode.RATE_LIMITED) {
    antdMessage.warning(`${RATE_LIMIT_HINT}（${msg}）`);
    return;
  }
  antdMessage.error(msg);
}

/**
 * Axios 实例
 * - baseURL 来自 VITE_API_BASE_URL，默认为空（开发期走 vite proxy /api → 127.0.0.1:8000）
 * - 请求头注入 X-API-Key 或 Authorization: Bearer <token>
 * - 响应拦截器统一解包 {code, message, data}
 */
const http: AxiosInstance = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || '',
  timeout: 60_000,
  headers: { 'Content-Type': 'application/json' },
});

interface RetriableConfig extends InternalAxiosRequestConfig {
  meta?: { traceId?: string };
}

/** 请求拦截器：注入认证头与 trace_id */
http.interceptors.request.use((config: InternalAxiosRequestConfig) => {
  const retriable = config as RetriableConfig;
  retriable.meta = { ...(retriable.meta ?? {}), traceId: newTraceId() };

  const apiKey = import.meta.env.VITE_API_KEY || useAuthStore.getState().apiKey;
  const token = import.meta.env.VITE_AUTH_TOKEN || useAuthStore.getState().token;
  if (apiKey) {
    config.headers.set('X-API-Key', apiKey);
  } else if (token) {
    config.headers.set('Authorization', `Bearer ${token}`);
  }
  config.headers.set('X-Trace-Id', retriable.meta?.traceId ?? newTraceId());
  // 桌面端：运行时服务器地址 + 大模型 Key 按请求覆盖（Web 环境两者均为空，零影响）
  const desktopBase = getApiBaseUrl();
  if (desktopBase) {
    config.baseURL = desktopBase;
  }
  const llmKey = getLlmApiKey();
  if (llmKey) {
    config.headers.set('X-LLM-API-KEY', llmKey);
  }
  return config;
});

/** 把 HTTP 层错误转换为 ApiError（契约错误码优先取响应体 code） */
function toApiError(error: AxiosError): ApiError {
  const status = error.response?.status ?? 0;
  const payload = error.response?.data as ApiEnvelope<unknown> | undefined;
  const code = payload && typeof payload.code === 'number' ? payload.code : status;
  const msg =
    payload && typeof payload.message === 'string' && payload.message
      ? payload.message
      : error.message || '网络异常';
  return new ApiError(code, msg, payload?.data ?? null, status);
}

/** 响应拦截器 */
http.interceptors.response.use(
  (response: AxiosResponse) => response,
  (error: unknown) => {
    if (error instanceof AxiosError) {
      const apiError = toApiError(error);
      // 429 限流：统一降级提示
      if (apiError.httpStatus === 429 || apiError.code === ApiErrorCode.RATE_LIMITED) {
        antdMessage.warning(RATE_LIMIT_HINT);
      }
      // 401 未认证：清除本地凭证并引导登录（MT-B3；不强制阻断 auth-off 开发态——
      // auth-off 后端不会返回 401，此处仅在真实收到 401 时触发）。
      // B3-G3：登录页自身的 401（用户名或密码错误）由页面 Alert 直显后端 message，
      // 跳过全局 toast 与凭证清理，避免双重提示（与跳转守卫同口径）。
      if (
        (apiError.httpStatus === 401 || apiError.code === ApiErrorCode.UNAUTHORIZED) &&
        window.location.pathname !== '/login'
      ) {
        useAuthStore.getState().clearCredentials();
        antdMessage.error('登录已失效，请重新登录');
        window.location.assign('/login');
      }
      // 403 禁止（含越租户访问）：统一由页面 notifyError 提示后端 message，不做跳转，
      // 避免暴露跨租户资源存在性（契约：403/404 均不显示跨租户数据痕迹）
      return Promise.reject(apiError);
    }
    return Promise.reject(
      new ApiError(ApiErrorCode.INTERNAL, resolveErrorMessage(error), null, 0),
    );
  },
);

/** 通用 GET：自动解包 data */
export async function getRequest<T>(url: string, params?: unknown): Promise<T> {
  const resp = await http.get<ApiEnvelope<T>>(url, { params });
  return unwrap(resp);
}

/** 通用 POST */
export async function postRequest<T>(url: string, body?: unknown): Promise<T> {
  const resp = await http.post<ApiEnvelope<T>>(url, body ?? {});
  return unwrap(resp);
}

/** 通用 PUT */
export async function putRequest<T>(url: string, body?: unknown): Promise<T> {
  const resp = await http.put<ApiEnvelope<T>>(url, body ?? {});
  return unwrap(resp);
}

/** 通用 PATCH（部分更新语义，MT-05 租户用户管理起用） */
export async function patchRequest<T>(url: string, body?: unknown): Promise<T> {
  const resp = await http.patch<ApiEnvelope<T>>(url, body ?? {});
  return unwrap(resp);
}

/** 通用 DELETE */
export async function deleteRequest<T>(url: string): Promise<T> {
  const resp = await http.delete<ApiEnvelope<T>>(url);
  return unwrap(resp);
}

/** multipart 上传（可监听进度） */
export async function uploadRequest<T>(
  url: string,
  formData: FormData,
  onUploadProgress?: (percent: number) => void,
): Promise<T> {
  const config: AxiosRequestConfig = {
    headers: { 'Content-Type': 'multipart/form-data' },
  };
  if (onUploadProgress) {
    config.onUploadProgress = (event: AxiosProgressEventLike) => {
      if (event.total) {
        onUploadProgress(Math.round((event.loaded / event.total) * 100));
      }
    };
  }
  const resp = await http.post<ApiEnvelope<T>>(url, formData, config);
  return unwrap(resp);
}

/** 兼容 axios 进度事件的最小结构 */
interface AxiosProgressEventLike {
  loaded: number;
  total?: number;
}

/** 解包 {code, message, data}；非 0 抛 ApiError 并提示 */
function unwrap<T>(resp: AxiosResponse<ApiEnvelope<T>>): T {
  const body = resp.data;
  if (!body || typeof body.code !== 'number') {
    // 兼容未包一层的接口（如文件流）
    return resp.data as unknown as T;
  }
  if (body.code !== ApiErrorCode.OK) {
    const err = new ApiError(body.code, body.message || '请求失败', body.data, resp.status);
    if (err.code !== ApiErrorCode.RATE_LIMITED) {
      antdMessage.error(err.message);
    } else {
      antdMessage.warning(RATE_LIMIT_HINT);
    }
    throw err;
  }
  return body.data;
}

/** 下载结果结构 */
export interface DownloadResult {
  blob: Blob;
  filename: string;
  contentType: string;
}

/** 从 Content-Disposition 解析文件名 */
function parseFilename(disposition: string | null, fallback: string): string {
  if (!disposition) return fallback;
  const utf8Match = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
  if (utf8Match?.[1]) {
    try {
      return decodeURIComponent(utf8Match[1]);
    } catch {
      /* 忽略解码失败，回退普通匹配 */
    }
  }
  const plainMatch = /filename="?([^";]+)"?/i.exec(disposition);
  return plainMatch?.[1] ?? fallback;
}

/** 文件流下载（报告 / AI 结果 / 标注导出），不经过 unwrap */
export async function downloadRequest(url: string, fallbackName: string): Promise<DownloadResult> {
  const resp = await http.get<Blob>(url, { responseType: 'blob' });
  const disposition = resp.headers['content-disposition'] as string | null | undefined;
  const contentType = resp.headers['content-type'] as string | undefined;
  return {
    blob: resp.data,
    filename: parseFilename(disposition ?? null, fallbackName),
    contentType: contentType ?? 'application/octet-stream',
  };
}

/** POST 文件流下载（P1 S12 训练数据集导出，JSONL），不经过 unwrap */
export async function downloadPostRequest(
  url: string,
  body?: unknown,
  fallbackName = 'download',
): Promise<DownloadResult> {
  const resp = await http.post<Blob>(url, body ?? {}, { responseType: 'blob' });
  const disposition = resp.headers['content-disposition'] as string | null | undefined;
  const contentType = resp.headers['content-type'] as string | undefined;
  return {
    blob: resp.data,
    filename: parseFilename(disposition ?? null, fallbackName),
    contentType: contentType ?? 'application/octet-stream',
  };
}

/** 空分页兜底 */
export function emptyPage<T>(): PageResult<T> {
  return { items: [], page: 1, page_size: 20, total: 0, total_pages: 0 };
}

export default http;
