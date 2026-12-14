/**
 * Agent 对话编排 Hook：封装 SSE 六类事件帧（session/thinking/message/result/error/done）
 * 到会话状态（sessionStore）的映射。SSE 走事件流，不经过 TanStack Query。
 */
import { useCallback, useMemo } from 'react';
import { message as antdMessage } from 'antd';
import { getAgentSession, listSessionThinking, streamAgentChat } from '@/api/agent';
import type {
  AgentHistoryMessage,
  AiResult,
  ChatMessageView,
  ResultDetail,
  SseResultFrame,
  ThinkingStep,
} from '@/types/agent';
import { useSessionStore, createAssistantMessage, createUserMessage } from '@/stores/sessionStore';
import { useThinkingStore } from '@/stores/thinkingStore';
import { useLlmStore } from '@/stores/llmStore';
import { newLocalId } from '@/utils/trace';

const EMPTY_MESSAGES: ChatMessageView[] = [];

/** result 帧 → AiResult 视图模型（多模板批量时各结果同样走此转换）。
 * session_id 落当前真实会话（session 帧已先于 result 帧到达）：人工校准（canEdit）、
 * C5 确认提交、确认态记录都依赖它——此前硬编码 null 导致弹窗预览无「人工校准」。 */
function toAiResult(frame: SseResultFrame, traceId: string, sessionId: string | null): AiResult {
  return {
    result_id: frame.result_id,
    task_id: null,
    session_id:
      sessionId && !sessionId.startsWith('pending_') ? sessionId : null,
    template_id: frame.template_id,
    generation_type: frame.generation_type,
    render_mode: frame.render_mode ?? null,
    template_name: frame.template_name ?? null,
    content: frame.filled_data,
    confidence_score: frame.confidence_score,
    confidence_details: frame.confidence_details,
    review_strategy: frame.review_strategy,
    review_status: frame.review_status,
    missing_fields: frame.missing_fields ?? [],
    trace_id: traceId,
  };
}

/** C3 历史消息 result/results 元素 → AiResult 视图模型（filled_data → content，其余透传；schema 由 FormPreview 懒拉 C7）。
 * G4 配套：results[] 兄弟项可能省略 filled_data 键 —— content 置空对象不报错，FormPreview 检测到空内容后按 result_id 经 C7 回填。 */
function fromResultDetail(detail: ResultDetail): AiResult {
  return {
    result_id: detail.result_id,
    task_id: detail.task_id ?? null,
    session_id: detail.session_id ?? null,
    template_id: detail.template_id,
    generation_type: detail.generation_type,
    render_mode: detail.render_mode,
    template_name: detail.template_name,
    content: detail.filled_data ?? {},
    confidence_score: detail.confidence_score,
    confidence_details: detail.confidence_details,
    review_strategy: detail.review_strategy,
    review_status: detail.review_status,
    missing_fields: detail.missing_fields ?? [],
    trace_id: detail.trace_id,
    created_at: detail.created_at,
  };
}

/** C3 历史 files 归一化：存量数据可能为 string[]（material_id 即文件名），对象形态透传 */
function normalizeHistoryFiles(files: AgentHistoryMessage['files']): ChatMessageView['files'] {
  return (files ?? []).map((file) =>
    typeof file === 'string' ? { material_id: file, filename: file } : file,
  );
}

export function useAgentChat() {
  const currentSessionId = useSessionStore((state) => state.currentSessionId);
  const messagesMap = useSessionStore((state) => state.messages);
  const isStreaming = useSessionStore((state) => state.isStreaming);

  const messages = currentSessionId ? messagesMap[currentSessionId] ?? EMPTY_MESSAGES : EMPTY_MESSAGES;

  const loadSession = useCallback(async (sessionId: string) => {
    const store = useSessionStore.getState();
    store.setCurrentSession(sessionId);
    // 已有本地消息直接复用，避免重复拉取
    if ((store.messages[sessionId] ?? []).length > 0) return;
    try {
      const detail = await getAgentSession(sessionId);
      const restored: ChatMessageView[] = detail.messages.map((item) => {
        const result = item.result ? fromResultDetail(item.result) : null;
        // 多模板批量历史：results 已含自身，仅 >1 条时作为批量视图恢复
        const batchResults = (item.results ?? []).map(fromResultDetail);
        return {
          id: newLocalId('msg'),
          role: item.role === 'user' ? 'user' : 'assistant',
          content: item.content,
          files: normalizeHistoryFiles(item.files),
          status: 'done',
          thinking: mapHistoryThinking(item.thinking ?? []),
          result,
          results: batchResults.length > 1 ? batchResults : undefined,
          createdAt: item.created_at,
        };
      });
      useSessionStore.getState().setMessages(sessionId, restored);
    } catch (error) {
      // 加载失败不裸抛：提示并兜底空消息列表，避免 Promise 异常导致整树卸载白屏
      antdMessage.error('会话加载失败');
      useSessionStore.getState().setMessages(sessionId, []);
      // eslint-disable-next-line no-console
      console.warn('[useAgentChat] loadSession failed', error);
    }
  }, []);

  /** 拉取会话历史思考记录（AG-04 追溯），合并到指定消息 */
  const loadThinkingHistory = useCallback(
    async (sessionId: string, messageId: string) => {
      try {
        const page = await listSessionThinking(sessionId, { page: 1, page_size: 100 });
        const store = useSessionStore.getState();
        const existing = store.messages[sessionId]?.find((item) => item.id === messageId);
        const merged = [...(existing?.thinking ?? [])];
        page.items.forEach((record) => {
          const step: ThinkingStep = {
            id: record.record_id,
            stepSeq: record.step_seq,
            phase: record.step_phase,
            status: record.status,
            title: record.step_content,
            description: record.step_content,
            detail: record.detail ?? undefined,
            duration: record.duration_ms ?? undefined,
            agent: record.agent ?? undefined,
            tool: record.tool ?? undefined,
            timestamp: record.created_at,
          };
          const idx = merged.findIndex((item) => item.stepSeq === step.stepSeq);
          if (idx >= 0) merged[idx] = step;
          else merged.push(step);
        });
        merged.sort((a, b) => a.stepSeq - b.stepSeq);
        store.updateMessage(sessionId, messageId, { thinking: merged });
      } catch (error) {
        antdMessage.error('思考记录加载失败');
        // eslint-disable-next-line no-console
        console.warn('[useAgentChat] loadThinkingHistory failed', error);
      }
    },
    [],
  );

  const stop = useCallback(() => {
    const store = useSessionStore.getState();
    store.aborter?.();
    store.setAborter(null);
    store.setStreaming(false);
  }, []);

  const send = useCallback(
    async (text: string) => {
      const store = useSessionStore.getState();
      const trimmed = text.trim();
      const attached = store.attachedMaterialIds;
      const templateIds = store.selectedTemplateIds;
      if (!trimmed && attached.length === 0) {
        antdMessage.warning('请输入填报描述或先上传资料');
        return;
      }

      // 会话尚未建立时先用临时 key 承载消息，收到 session 帧后再迁移
      const localKey = store.currentSessionId ?? `pending_${newLocalId('sess')}`;
      if (!store.currentSessionId) store.setCurrentSession(localKey);

      const userMessage = createUserMessage(trimmed, attached);
      const assistantMessage = createAssistantMessage();
      store.appendMessage(localKey, userMessage);
      store.appendMessage(localKey, assistantMessage);
      store.setStreaming(true);

      const thinkEnabled = useThinkingStore.getState().enabled;
      const llmProvider = useLlmStore.getState().provider;

      const handle = await streamAgentChat(
        {
          message: trimmed,
          session_id: store.currentSessionId && !store.currentSessionId.startsWith('pending_')
            ? store.currentSessionId
            : undefined,
          template_id: templateIds[0],
          template_ids: templateIds.length > 0 ? templateIds : undefined,
          task_id: undefined,
          thinking: thinkEnabled,
          files: attached.length > 0 ? attached : undefined,
          llm_provider: llmProvider || undefined,
        },
        {
          onSession: (frame) => {
            const current = useSessionStore.getState();
            current.setCurrentSession(frame.session_id);
            // 迁移临时 key 下的消息
            if (localKey !== frame.session_id) {
              const list = current.messages[localKey] ?? [];
              current.setMessages(frame.session_id, list);
              useSessionStore.setState((state) => {
                const next = { ...state.messages };
                delete next[localKey];
                return { messages: next };
              });
            }
            current.updateMessage(frame.session_id, assistantMessage.id, { traceId: frame.trace_id });
          },
          onThinking: (frame) => {
            const current = useSessionStore.getState();
            const sid = current.currentSessionId ?? localKey;
            const step: ThinkingStep = {
              id: `sse_${frame.step_phase}_${frame.step_seq}`,
              stepSeq: frame.step_seq,
              // 保留原始 phase（含 other）：面板按 phase 分组，非七阶段归入「其他」组
              phase: frame.step_phase,
              status: frame.status === 'failed' ? 'failed' : frame.status === 'running' ? 'running' : frame.status,
              title: frame.step_content,
              description: frame.step_content,
              detail: frame.detail ?? undefined,
              duration: frame.duration_ms ?? undefined,
              agent: frame.agent ?? undefined,
              tool: frame.tool ?? undefined,
              timestamp: new Date().toISOString(),
            };
            current.upsertThinkingStep(sid, assistantMessage.id, step);
          },
          onMessage: (frame) => {
            const current = useSessionStore.getState();
            const sid = current.currentSessionId ?? localKey;
            if (frame.delta) current.appendMessageDelta(sid, assistantMessage.id, frame.delta);
          },
          onResult: (frame) => {
            const current = useSessionStore.getState();
            const sid = current.currentSessionId ?? localKey;
            const traceId =
              current.messages[sid]?.find((item) => item.id === assistantMessage.id)?.traceId ?? '';
            // 真实会话 ID（pending_ 前缀为本地临时会话，不落结果归属）
            const realSessionId =
              current.currentSessionId && !current.currentSessionId.startsWith('pending_')
                ? current.currentSessionId
                : null;
            const messageResult = toAiResult(frame, traceId, realSessionId);
            // 多模板批量（AG-02）：单帧聚合 results 数组，随消息保存供批量预览/逐模板下载
            const batchResults = (frame.results ?? [])
              .filter((item) => item.result_id !== frame.result_id)
              .map((item) => toAiResult(item, traceId, realSessionId));
            current.setMessageResult(sid, assistantMessage.id, messageResult);
            if (batchResults.length > 0) {
              current.updateMessage(sid, assistantMessage.id, {
                results: [messageResult, ...batchResults],
              });
            }
          },
          onError: (frame) => {
            const current = useSessionStore.getState();
            const sid = current.currentSessionId ?? localKey;
            current.setMessageError(sid, assistantMessage.id, frame.message);
            antdMessage.error(frame.message || 'Agent 调用失败');
          },
          onDone: (frame) => {
            const current = useSessionStore.getState();
            const sid = current.currentSessionId ?? localKey;
            const msg = (current.messages[sid] ?? []).find((item) => item.id === assistantMessage.id);
            if (msg && msg.status !== 'error') {
              // 兜底：无正文、无结果、无错误的静默路径不得留空白气泡
              const empty = !msg.content.trim() && !msg.result;
              current.updateMessage(sid, assistantMessage.id, {
                status: 'done',
                traceId: frame.trace_id,
                ...(empty ? { content: '未获取到有效回复，请补充描述或选择模板后重试' } : {}),
              });
            }
            current.setStreaming(false);
            current.setAborter(null);
          },
        },
      );

      useSessionStore.getState().setAborter(() => handle.abort());
    },
    [],
  );

  return useMemo(
    () => ({
      sessionId: currentSessionId,
      messages,
      isStreaming,
      send,
      stop,
      loadSession,
      loadThinkingHistory,
    }),
    [currentSessionId, messages, isStreaming, send, stop, loadSession, loadThinkingHistory],
  );
}

/** 将历史消息中的思考记录映射为 ThinkingStep（agent/tool 随 C6 增强同步透传） */
function mapHistoryThinking(records: Array<{
  step_seq?: number;
  step_phase?: string;
  step_content?: string;
  detail?: string | null;
  status?: string;
  duration_ms?: number | null;
  created_at?: string;
  record_id?: string;
  agent?: string | null;
  tool?: string | null;
}>): ThinkingStep[] {
  return records.map((record, index) => ({
    id: record.record_id ?? `history_${index}`,
    stepSeq: record.step_seq ?? index,
    phase: (record.step_phase ?? 'generation') as ThinkingStep['phase'],
    status: (record.status ?? 'completed') as ThinkingStep['status'],
    title: record.step_content ?? '',
    description: record.step_content ?? '',
    detail: record.detail ?? undefined,
    duration: record.duration_ms ?? undefined,
    agent: record.agent ?? undefined,
    tool: record.tool ?? undefined,
    timestamp: record.created_at ?? new Date().toISOString(),
  }));
}
