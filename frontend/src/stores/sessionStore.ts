/**
 * Agent 会话 store（客户端态，不走 TanStack Query）：
 * 会话列表、当前会话消息、SSE 流式状态、模板选择（≤20）、关联资料。
 */
import { create } from 'zustand';
import type {
  AgentSession,
  AiResult,
  ChatMessageView,
  ThinkingStep,
} from '@/types/agent';
import { newLocalId } from '@/utils/trace';
import { BATCH_LIMITS } from '@/types/common';

interface SessionState {
  sessions: AgentSession[];
  currentSessionId: string | null;
  messages: Record<string, ChatMessageView[]>;
  isStreaming: boolean;
  /** 已选模板（批量填报 ≤20） */
  selectedTemplateIds: string[];
  /** 已关联资料 material_id */
  attachedMaterialIds: string[];
  /** 流式中止句柄（由页面注入） */
  aborter: (() => void) | null;
  /** 追问草稿（QL-06）：待补面板「生成追问」写入，ChatInput 监听并追加到输入框 */
  chatDraft: string;
  /** 草稿写入序号（单调递增：同文案重复写入也能触发 ChatInput 同步） */
  chatDraftSeq: number;
  /** 结果预览弹窗目标（页面级渲染，不随消息气泡子树重挂载而关闭；null=关闭） */
  resultPreview: AiResult | null;

  setSessions: (sessions: AgentSession[]) => void;
  mergeSession: (session: AgentSession) => void;
  removeSession: (sessionId: string) => void;
  setCurrentSession: (sessionId: string | null) => void;
  setMessages: (sessionId: string, messages: ChatMessageView[]) => void;
  appendMessage: (sessionId: string, message: ChatMessageView) => void;
  updateMessage: (
    sessionId: string,
    messageId: string,
    patch: Partial<ChatMessageView>,
  ) => void;
  appendMessageDelta: (sessionId: string, messageId: string, delta: string) => void;
  upsertThinkingStep: (
    sessionId: string,
    messageId: string,
    step: ThinkingStep,
  ) => void;
  setMessageResult: (
    sessionId: string,
    messageId: string,
    result: AiResult,
    traceId?: string,
  ) => void;
  setMessageError: (sessionId: string, messageId: string, errorMessage: string) => void;
  setSelectedTemplateIds: (ids: string[]) => void;
  toggleTemplate: (templateId: string) => void;
  setAttachedMaterialIds: (ids: string[]) => void;
  addAttachedMaterialId: (materialId: string) => void;
  removeAttachedMaterialId: (materialId: string) => void;
  setStreaming: (streaming: boolean) => void;
  setAborter: (abort: (() => void) | null) => void;
  resetConversation: (sessionId: string) => void;
  /** 账号切换/登出清理（MT-B3 配套）：会话列表、消息、已选模板与挂载资料一并清空，
   * 防止上一账号的选择残留到下一账号（模板跨租户不可见会报「模板不存在或已停用」） */
  resetForAccountSwitch: () => void;
  /** 写入追问草稿（QL-06：待补面板「生成追问」→ ChatInput 输入框） */
  pushChatDraft: (text: string) => void;
  setResultPreview: (result: AiResult | null) => void;
}

function mapMessages(
  state: SessionState,
  sessionId: string,
  messageId: string,
  fn: (msg: ChatMessageView) => ChatMessageView,
): Record<string, ChatMessageView[]> {
  const list = state.messages[sessionId] ?? [];
  return {
    ...state.messages,
    [sessionId]: list.map((item) => (item.id === messageId ? fn(item) : item)),
  };
}

export const useSessionStore = create<SessionState>((set, _get) => ({
  sessions: [],
  currentSessionId: null,
  messages: {},
  isStreaming: false,
  selectedTemplateIds: [],
  attachedMaterialIds: [],
  aborter: null,
  chatDraft: '',
  chatDraftSeq: 0,
  resultPreview: null,

  setSessions: (sessions) => set({ sessions }),

  mergeSession: (session) =>
    set((state) => {
      const exists = state.sessions.some((item) => item.session_id === session.session_id);
      return {
        sessions: exists
          ? state.sessions.map((item) =>
              item.session_id === session.session_id ? session : item,
            )
          : [session, ...state.sessions],
      };
    }),

  removeSession: (sessionId) =>
    set((state) => {
      const messages = { ...state.messages };
      delete messages[sessionId];
      return {
        sessions: state.sessions.filter((item) => item.session_id !== sessionId),
        messages,
        currentSessionId:
          state.currentSessionId === sessionId ? null : state.currentSessionId,
      };
    }),

  setCurrentSession: (sessionId) => set({ currentSessionId: sessionId }),

  setMessages: (sessionId, messages) =>
    set((state) => ({ messages: { ...state.messages, [sessionId]: messages } })),

  appendMessage: (sessionId, message) =>
    set((state) => ({
      messages: {
        ...state.messages,
        [sessionId]: [...(state.messages[sessionId] ?? []), message],
      },
    })),

  updateMessage: (sessionId, messageId, patch) =>
    set((state) => ({
      messages: mapMessages(state, sessionId, messageId, (msg) => ({ ...msg, ...patch })),
    })),

  appendMessageDelta: (sessionId, messageId, delta) =>
    set((state) => ({
      messages: mapMessages(state, sessionId, messageId, (msg) => ({
        ...msg,
        content: msg.content + delta,
      })),
    })),

  upsertThinkingStep: (sessionId, messageId, step) =>
    set((state) => ({
      messages: mapMessages(state, sessionId, messageId, (msg) => {
        const steps = [...msg.thinking];
        // 仅按 stepSeq 匹配：同一 phase 现在可能有多条步骤（节点级 + 工具级子步骤），
        // 若按 phase 兜底匹配会导致同 phase 的工具子步骤互相覆盖
        const idx = steps.findIndex((item) => item.stepSeq === step.stepSeq);
        if (idx >= 0) steps[idx] = { ...steps[idx], ...step };
        else steps.push(step);
        steps.sort((a, b) => a.stepSeq - b.stepSeq);
        return { ...msg, thinking: steps };
      }),
    })),

  setMessageResult: (sessionId, messageId, result, traceId) =>
    set((state) => ({
      messages: mapMessages(state, sessionId, messageId, (msg) => ({
        ...msg,
        result,
        traceId: traceId ?? msg.traceId,
        status: 'done',
      })),
    })),

  setMessageError: (sessionId, messageId, errorMessage) =>
    set((state) => ({
      messages: mapMessages(state, sessionId, messageId, (msg) => ({
        ...msg,
        status: 'error',
        errorMessage,
      })),
    })),

  setSelectedTemplateIds: (ids) =>
    set({ selectedTemplateIds: ids.slice(0, BATCH_LIMITS.MAX_TEMPLATES_PER_BATCH) }),

  toggleTemplate: (templateId) =>
    set((state) => {
      const exists = state.selectedTemplateIds.includes(templateId);
      if (exists) {
        return {
          selectedTemplateIds: state.selectedTemplateIds.filter((id) => id !== templateId),
        };
      }
      if (state.selectedTemplateIds.length >= BATCH_LIMITS.MAX_TEMPLATES_PER_BATCH) {
        return { selectedTemplateIds: state.selectedTemplateIds };
      }
      return { selectedTemplateIds: [...state.selectedTemplateIds, templateId] };
    }),

  setAttachedMaterialIds: (ids) => set({ attachedMaterialIds: ids }),
  addAttachedMaterialId: (materialId) =>
    set((state) => ({
      attachedMaterialIds: state.attachedMaterialIds.includes(materialId)
        ? state.attachedMaterialIds
        : [...state.attachedMaterialIds, materialId],
    })),
  removeAttachedMaterialId: (materialId) =>
    set((state) => ({
      attachedMaterialIds: state.attachedMaterialIds.filter((id) => id !== materialId),
    })),

  setStreaming: (isStreaming) => set({ isStreaming }),
  setAborter: (aborter) => set({ aborter }),

  resetConversation: (sessionId) =>
    set((state) => ({
      messages: { ...state.messages, [sessionId]: [] },
      selectedTemplateIds: [],
      attachedMaterialIds: [],
    })),

  resetForAccountSwitch: () =>
    set({
      sessions: [],
      currentSessionId: null,
      messages: {},
      selectedTemplateIds: [],
      attachedMaterialIds: [],
      chatDraft: '',
      resultPreview: null,
    }),

  pushChatDraft: (text) =>
    set((state) => ({ chatDraft: text, chatDraftSeq: state.chatDraftSeq + 1 })),

  setResultPreview: (result) => set({ resultPreview: result }),
}));

/** 构造一条本地用户消息 */
export function createUserMessage(content: string, files: string[]): ChatMessageView {
  return {
    id: newLocalId('msg'),
    role: 'user',
    content,
    files: files.map((materialId) => ({ material_id: materialId, filename: materialId })),
    status: 'done',
    thinking: [],
    result: null,
    createdAt: new Date().toISOString(),
  };
}

/** 构造一条空的 Agent 消息（等待流式填充） */
export function createAssistantMessage(): ChatMessageView {
  return {
    id: newLocalId('msg'),
    role: 'assistant',
    content: '',
    files: [],
    status: 'streaming',
    thinking: [],
    result: null,
    createdAt: new Date().toISOString(),
  };
}

/** 读取当前会话消息列表 */
export function selectCurrentMessages(): ChatMessageView[] {
  const { currentSessionId, messages } = useSessionStore.getState();
  if (!currentSessionId) return [];
  return messages[currentSessionId] ?? [];
}
