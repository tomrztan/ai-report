/** LLM 供应商选择 store：多模型选择记忆（Zustand persist），缺省 deepseek（DeepSeek V4 Pro） */
import { create } from 'zustand';
import { persist } from 'zustand/middleware';

interface LlmState {
  /** 选中的供应商（deepseek / glm / qwen），随对话请求 llm_provider 下发 */
  provider: string;
  setProvider: (provider: string) => void;
}

export const useLlmStore = create<LlmState>()(
  persist(
    (set) => ({
      provider: 'deepseek',
      setProvider: (provider) => set({ provider }),
    }),
    { name: 'oh-llm' },
  ),
);
