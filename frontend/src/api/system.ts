/** 系统 API —— 契约 L1 健康检查 / M1~M2 用户偏好（AG-09、SYS-01）/ LLM 供应商列表 */
import { getRequest, putRequest } from './http';
import type { HealthStatus, UserPreferences } from '@/types/log';

/** 可选 LLM 供应商（多模型选择） */
export interface LlmProviderInfo {
  provider: string;
  label: string;
  model: string;
  base_url: string;
  /** 是否已配置密钥（未配置时调用会自动降级到其他已配置供应商） */
  configured: boolean;
  /** 是否为系统默认供应商（LLM_PROVIDER） */
  active: boolean;
}

export interface LlmProvidersResult {
  providers: LlmProviderInfo[];
  default_provider: string;
  mock_mode: boolean;
}

/** LLM 供应商列表（仅展示信息，不含密钥） */
export function getLlmProviders() {
  return getRequest<LlmProvidersResult>('/api/llm-providers');
}

/** L1 健康检查（无需认证；任一依赖 down 时 status=degraded） */
export function getHealth() {
  return getRequest<HealthStatus>('/health');
}

/** M1 获取当前用户偏好 */
export function getUserPreferences() {
  return getRequest<UserPreferences>('/api/preferences');
}

/** M2 更新偏好（upsert） */
export function updateUserPreferences(body: Partial<UserPreferences>) {
  return putRequest<UserPreferences>('/api/preferences', body);
}
