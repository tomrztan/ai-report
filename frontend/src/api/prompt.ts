/** 提示词版本管理 API —— 契约 H1~H8 */
import { getRequest, postRequest, putRequest } from './http';
import type { PageResult } from '@/types/common';
import type {
  Prompt,
  PromptCreatePayload,
  PromptDetail,
  PromptListQuery,
  PromptLoadPayload,
  PromptLoadResult,
  PromptUpdatePayload,
  PromptVersion,
  PromptVersionDetail,
  PromptVersionResult,
} from '@/types/prompt';

const BASE = '/api/prompts';

/** H1 提示词分页列表 */
export function listPrompts(query: PromptListQuery) {
  return getRequest<PageResult<Prompt>>(BASE, query);
}

/** H2 提示词详情（含当前版本内容） */
export function getPrompt(promptId: string) {
  return getRequest<PromptDetail>(`${BASE}/${encodeURIComponent(promptId)}`);
}

/** H3 创建提示词（自动建 v1.0.0） */
export function createPrompt(body: PromptCreatePayload) {
  return postRequest<PromptVersionResult>(BASE, body);
}

/** H4 保存修改（每次保存自动新建版本；content 未变化返回 40901） */
export function updatePrompt(promptId: string, body: PromptUpdatePayload) {
  return putRequest<PromptVersionResult>(`${BASE}/${encodeURIComponent(promptId)}`, body);
}

/** H5 版本历史列表（版本倒序） */
export function listPromptVersions(promptId: string) {
  return getRequest<PageResult<PromptVersion>>(
    `${BASE}/${encodeURIComponent(promptId)}/versions`,
  );
}

/** H6 指定版本内容 */
export function getPromptVersion(promptId: string, version: string) {
  return getRequest<PromptVersionDetail>(
    `${BASE}/${encodeURIComponent(promptId)}/versions/${encodeURIComponent(version)}`,
  );
}

/** H7 加载指定版本到会话（加载即锁定） */
export function loadPromptVersion(
  promptId: string,
  version: string,
  body: PromptLoadPayload,
) {
  return postRequest<PromptLoadResult>(
    `${BASE}/${encodeURIComponent(promptId)}/versions/${encodeURIComponent(version)}/load`,
    body,
  );
}

/** H8 回滚到指定版本（以新版本形式生效，历史可追溯） */
export function rollbackPrompt(promptId: string, version: string) {
  return postRequest<PromptVersionResult>(
    `${BASE}/${encodeURIComponent(promptId)}/rollback`,
    { version },
  );
}
