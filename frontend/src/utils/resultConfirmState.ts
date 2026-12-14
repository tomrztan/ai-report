/**
 * 填报结果「用户确认」前端状态（C5 确认按钮配套）。
 * 后端 C5 无持久化「用户已确认」标记字段（review_status 属审核工作流状态，
 * 不能作为确认标记），因此已确认态由前端记录：
 * - 模块级 Set：SPA 生命周期内（跨组件实例）一致；
 * - sessionStorage 持久化：同标签页刷新不丢失。
 * 重复提交 C5 本身幂等安全（服务端重算置信度），该状态仅用于避免误触重复提交。
 */
const STORAGE_KEY = 'ohs-confirmed-result-ids';

const confirmedIds: Set<string> = loadFromStorage();

function loadFromStorage(): Set<string> {
  try {
    const raw = window.sessionStorage.getItem(STORAGE_KEY);
    if (raw === null) return new Set();
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return new Set();
    return new Set(parsed.filter((item): item is string => typeof item === 'string'));
  } catch {
    return new Set();
  }
}

function persist(): void {
  try {
    window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify([...confirmedIds]));
  } catch {
    // sessionStorage 不可用（隐私模式等）时降级为仅内存态
  }
}

/** 该结果是否已被用户确认（C5 已提交过） */
export function isResultConfirmed(resultId: string): boolean {
  return confirmedIds.has(resultId);
}

/** 标记结果为已确认（C5 提交成功后调用） */
export function markResultConfirmed(resultId: string): void {
  confirmedIds.add(resultId);
  persist();
}

/** 账号切换/登出清理：确认态不跨账号保留（result_id 归属校验在后端，误留仅影响前端按钮态） */
export function clearConfirmedResults(): void {
  confirmedIds.clear();
  persist();
}
