/**
 * SSE 流式客户端。
 *
 * `POST /api/agent/chat` 返回 text/event-stream，EventSource 不支持 POST，
 * 因此基于 fetch + ReadableStream 自行解析契约 2.1 定义的六类事件帧：
 *   session → (thinking × N) → message × N → result → (done | error)
 */
import { useAuthStore } from '@/stores/authStore';
import { newTraceId } from '@/utils/trace';
import type {
  AgentStreamHandlers,
  SseDoneFrame,
  SseErrorFrame,
  SseEventName,
  SseMessageFrame,
  SseResultFrame,
  SseSessionFrame,
  SseThinkingFrame,
} from '@/types/agent';
import { getApiBaseUrl, getLlmApiKey } from '@/utils/desktopBridge';
import { resolveErrorMessage } from './http';

/** 流式请求体 */
export interface SseRequestBody {
  message: string;
  session_id?: string;
  template_id?: string;
  template_ids?: string[];
  task_id?: string;
  thinking?: boolean;
  files?: string[];
}

/** 流式控制句柄 */
export interface SseStreamHandle {
  abort: () => void;
}

/** 已注册的事件名集合（契约六类） */
const KNOWN_EVENTS: ReadonlySet<string> = new Set<SseEventName>([
  'session',
  'thinking',
  'message',
  'result',
  'error',
  'done',
]);

/** SSE 解析状态机 */
interface SseParserState {
  buffer: string;
  eventName: string;
  dataLines: string[];
}

function createParserState(): SseParserState {
  return { buffer: '', eventName: '', dataLines: [] };
}

/**
 * 处理一段文本，按空行切分事件帧并派发。
 * 返回未消费的残余 buffer。
 */
function consumeChunk(state: SseParserState, chunk: string, handlers: AgentStreamHandlers): void {
  state.buffer += chunk;
  let idx = state.buffer.indexOf('\n');
  while (idx >= 0) {
    const rawLine = state.buffer.slice(0, idx);
    state.buffer = state.buffer.slice(idx + 1);
    handleLine(state, rawLine, handlers);
    idx = state.buffer.indexOf('\n');
  }
}

function handleLine(state: SseParserState, rawLine: string, handlers: AgentStreamHandlers): void {
  const line = rawLine.replace(/\r$/, '');

  // 空行 = 帧结束
  if (line === '') {
    if (state.dataLines.length > 0) {
      dispatchFrame(state.eventName || 'message', state.dataLines.join('\n'), handlers);
    }
    state.eventName = '';
    state.dataLines = [];
    return;
  }

  if (line.startsWith(':')) return; // 注释行

  const colon = line.indexOf(':');
  const field = colon < 0 ? line : line.slice(0, colon);
  const value = colon < 0 ? '' : line.slice(colon + 1).replace(/^ /, '');

  if (field === 'event') {
    state.eventName = value;
    return;
  }
  if (field === 'data') {
    state.dataLines.push(value);
    return;
  }
  // id / retry 等字段 P0 未使用，忽略
}

function dispatchFrame(
  eventName: string,
  dataText: string,
  handlers: AgentStreamHandlers,
): void {
  if (!KNOWN_EVENTS.has(eventName)) return;
  let payload: unknown;
  try {
    payload = JSON.parse(dataText);
  } catch {
    // 非 JSON 帧（如心跳文本）直接忽略
    return;
  }

  switch (eventName as SseEventName) {
    case 'session':
      handlers.onSession?.(payload as SseSessionFrame);
      break;
    case 'thinking':
      handlers.onThinking?.(payload as SseThinkingFrame);
      break;
    case 'message':
      handlers.onMessage?.(payload as SseMessageFrame);
      break;
    case 'result':
      handlers.onResult?.(payload as SseResultFrame);
      break;
    case 'error':
      handlers.onError?.(payload as SseErrorFrame);
      break;
    case 'done':
      handlers.onDone?.(payload as SseDoneFrame);
      break;
    default:
      break;
  }
}

/**
 * 发起 SSE 流式 POST 请求。
 * 返回 abort 句柄；流结束或异常时 Promise resolve（错误通过 onError 帧回调透出）。
 */
export async function postSse(
  url: string,
  body: SseRequestBody,
  handlers: AgentStreamHandlers,
): Promise<SseStreamHandle> {
  const controller = new AbortController();
  const apiKey = import.meta.env.VITE_API_KEY || useAuthStore.getState().apiKey;
  const token = import.meta.env.VITE_AUTH_TOKEN || useAuthStore.getState().token;
  const traceId = newTraceId();

  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    Accept: 'text/event-stream',
    'X-Trace-Id': traceId,
    'Cache-Control': 'no-cache',
  };
  if (apiKey) headers['X-API-Key'] = apiKey;
  else if (token) headers.Authorization = `Bearer ${token}`;
  // 桌面端：运行时服务器地址前缀 + 大模型 Key 按请求覆盖（Web 环境均为空，零影响）
  const desktopBase = getApiBaseUrl();
  const targetUrl = desktopBase ? `${desktopBase}${url}` : url;
  const llmKey = getLlmApiKey();
  if (llmKey) headers['X-LLM-API-KEY'] = llmKey;

  void (async () => {
    // onDone 必须恰好下发一次：正常收尾 / reader 缺失 / fetch 异常三条路径全覆盖，
    // 否则上层 isStreaming 永远无法复位（发送按钮永久停留在「停止」态）
    let finished = false;
    // 兜底帧的 trace_id 优先取 session 帧下发的后端 trace_id，避免本地随机 id 覆盖真实链路 trace
    let backendTraceId = traceId;
    const finishOnce = () => {
      if (finished) return;
      finished = true;
      handlers.onDone?.({ session_id: body.session_id ?? '', trace_id: backendTraceId, duration_ms: 0 });
    };
    // 真实 done 帧派发即视为已收尾（防兜底 finishOnce 二次触发 onDone，
    // 否则前端会用本地 trace_id 覆盖消息气泡里已记录的后端 trace_id）
    const wrappedHandlers: AgentStreamHandlers = {
      ...handlers,
      onSession: (frame) => {
        if (frame.trace_id) backendTraceId = frame.trace_id;
        handlers.onSession?.(frame);
      },
      onDone: (frame) => {
        finished = true;
        handlers.onDone?.(frame);
      },
    };
    try {
      const resp = await fetch(targetUrl, {
        method: 'POST',
        headers,
        body: JSON.stringify(body),
        signal: controller.signal,
      });

      // 同步错误（参数校验、超限 40002 等）以 JSON 响应返回
      const contentType = resp.headers.get('content-type') ?? '';
      if (!resp.ok || contentType.includes('application/json')) {
        const text = await resp.text();
        let code = resp.status;
        let msg = resp.statusText || '请求失败';
        try {
          const parsed = JSON.parse(text) as { code?: number; message?: string };
          if (typeof parsed.code === 'number') code = parsed.code;
          if (parsed.message) msg = parsed.message;
        } catch {
          /* 保留默认文案 */
        }
        wrappedHandlers.onError?.({ code, message: msg });
        finishOnce();
        return;
      }

      const reader = resp.body?.getReader();
      if (!reader) {
        wrappedHandlers.onError?.({ code: 50001, message: "当前浏览器不支持流式响应" });
        finishOnce();
        return;
      }

      const state = createParserState();
      const decoder = new TextDecoder('utf-8');
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        consumeChunk(state, decoder.decode(value, { stream: true }), wrappedHandlers);
      }
      // flush 残余帧
      if (state.dataLines.length > 0) {
        dispatchFrame(state.eventName || 'message', state.dataLines.join('\n'), wrappedHandlers);
      }
      // 流自然结束但服务端未发 done 帧（如后端异常中断）→ 兜底收尾
      finishOnce();
    } catch (error) {
      if (controller.signal.aborted) return;
      wrappedHandlers.onError?.({ code: 50001, message: resolveErrorMessage(error) });
      finishOnce();
    }
  })();

  return { abort: () => controller.abort() };
}
