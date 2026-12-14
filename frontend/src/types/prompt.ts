/** 提示词版本管理类型 —— 契约 H1~H8（PV-01~07） */
import type { PromptCategory } from './common';

/** H1 items 元素 */
export interface Prompt {
  prompt_id: string;
  name: string;
  category: PromptCategory;
  current_version: string;
  description: string | null;
  updated_at: string;
}

/** H2 响应 data */
export interface PromptDetail extends Prompt {
  content: string;
  created_by: string | null;
  created_at: string;
}

/** H1 查询参数 */
export interface PromptListQuery {
  category?: PromptCategory;
  keyword?: string;
  page?: number;
  page_size?: number;
}

/** H3 请求体 */
export interface PromptCreatePayload {
  name: string;
  category: PromptCategory;
  content: string;
  description?: string;
}

/** H4 请求体（content 未变化返回 40901） */
export interface PromptUpdatePayload {
  content: string;
  changelog?: string;
}

/** H3/H4 响应 data */
export interface PromptVersionResult {
  prompt_id: string;
  current_version: string;
  version_id: string;
}

/** H5 items 元素 */
export interface PromptVersion {
  version_id: string;
  version: string;
  changelog: string | null;
  is_active: boolean;
  created_at: string;
}

/** H6 响应 data */
export interface PromptVersionDetail extends PromptVersion {
  prompt_id: string;
  content: string;
  created_by: string | null;
}

/** H7 请求体 */
export interface PromptLoadPayload {
  session_id: string;
}

/** H7 响应 data（加载即锁定） */
export interface PromptLoadResult {
  load_id: string;
  prompt_id: string;
  version_id: string;
  version: string;
  session_id: string;
  loaded_at: string;
  locked: boolean;
}

/** H8 请求体 */
export interface PromptRollbackPayload {
  version: string;
}
