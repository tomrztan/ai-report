/** 会话本地标题映射：P0 契约未提供会话重命名接口，重命名仅存浏览器本地 */
import { useCallback, useState } from 'react';

const STORAGE_KEY = 'oh-session-titles';

type TitleMap = Record<string, string>;

function read(): TitleMap {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return {};
    const parsed: unknown = JSON.parse(raw);
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
      return parsed as TitleMap;
    }
    return {};
  } catch {
    return {};
  }
}

function write(map: TitleMap): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(map));
  } catch {
    /* 存储不可用时静默降级 */
  }
}

export interface LocalTitlesApi {
  getTitle: (sessionId: string) => string | null;
  setTitle: (sessionId: string, title: string | null) => void;
}

export function useLocalTitles(): LocalTitlesApi {
  const [, force] = useState(0);

  const getTitle = useCallback((sessionId: string): string | null => {
    const map = read();
    return map[sessionId] ?? null;
  }, []);

  const setTitle = useCallback((sessionId: string, title: string | null) => {
    const map = read();
    if (title === null) delete map[sessionId];
    else map[sessionId] = title;
    write(map);
    force((value) => value + 1);
  }, []);

  return { getTitle, setTitle };
}
