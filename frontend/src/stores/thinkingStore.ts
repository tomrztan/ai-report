/** 思考过程 store：开关记忆（Zustand persist）+ 抽屉展开状态（需求 5.3 / AG-03） */
import { create } from 'zustand';
import { persist } from 'zustand/middleware';

interface ThinkingState {
  /** 是否请求并展示推理链（默认 THINKING_MODE_DEFAULT=false） */
  enabled: boolean;
  /** 思考面板抽屉是否展开 */
  panelOpen: boolean;
  /** 当前追溯的 trace_id / result_id（AG-04 历史追溯） */
  traceId: string;
  setEnabled: (enabled: boolean) => void;
  toggleEnabled: () => void;
  setPanelOpen: (open: boolean) => void;
  setTraceId: (traceId: string) => void;
}

export const useThinkingStore = create<ThinkingState>()(
  persist(
    (set) => ({
      enabled: false,
      panelOpen: false,
      traceId: '',
      setEnabled: (enabled) => set({ enabled }),
      toggleEnabled: () => set((state) => ({ enabled: !state.enabled })),
      setPanelOpen: (panelOpen) => set({ panelOpen }),
      setTraceId: (traceId) => set({ traceId }),
    }),
    {
      name: 'oh-thinking',
      // 仅持久化开关偏好，抽屉展开状态属于会话内 UI 态
      partialize: (state) => ({ enabled: state.enabled }),
    },
  ),
);
