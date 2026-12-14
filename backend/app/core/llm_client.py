# -*- coding: utf-8 -*-
"""LLM 统一客户端（多供应商：DeepSeek V4 Pro 默认 / GLM 5.3 / Qwen 3.8 多模态 + Ollama fallback + Mock 降级）。

能力与强制约束对应：
- temperature 默认 0.15（0.1~0.2 区间，配置层校验）、max_tokens 8192（思考型模型推理与正文共享预算，4096 会被长思考耗尽致正文为空）、超时 60s；
- 限速 10 QPS（内置异步令牌桶，针对 LLM API 合理限流）；
- 错误码分类：401/403 → 熔断不重试（密钥问题）；429 → 降速重试 1 次；
  5xx / 网络错误 → 指数退避重试（≤ ``llm_max_retries``）；
- 主模型 provider 由 ``LLM_PROVIDER`` 选择（deepseek 默认 / glm / qwen），调用方可按请求覆盖；
  全部不可用时自动 fallback 到 ``LLM_FALLBACK_URL``（Ollama，OpenAI 兼容端点）；
- 每次调用写 ``llm_api_logs``：请求脱敏（剔除 key/Authorization）、响应截断、
  耗时、token_usage、biz_success、error_code、retry_seq；
- 未配置任何供应商密钥或 ``LLM_MODE=mock`` 时使用 MockLLM（规则式降级，接口一致）。

说明：为减少依赖面，限速与重试在本模块内实现（语义等价于 aiolimiter + tenacity），
错误分类策略更贴合契约要求（401/403 不重试等）。
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable, Optional

import httpx

from app.config import get_settings
from app.core.errors import LLMUnavailableError, RateLimitedError
from app.core.llm_override import get_llm_key_override
from app.core.mock_llm import MockLLMClient
from app.utils.logging import get_logger, log_calls
from app.utils.masking import mask_payload, truncate_payload
from app.utils.trace import get_trace_id

logger = get_logger(__name__)

_JSON_BLOCK_PATTERN = re.compile(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", re.DOTALL)


class _RateLimiter:
    """异步令牌桶限速器（默认 10 QPS）。"""

    def __init__(self, qps: float) -> None:
        self.qps = max(qps, 0.1)
        self._interval = 1.0 / self.qps
        self._lock = asyncio.Lock()
        self._last: float = 0.0

    async def acquire(self) -> None:
        """获取一个令牌（超过 QPS 时异步等待）。"""
        async with self._lock:
            now = time.monotonic()
            wait = self._last + self._interval - now
            if wait > 0:
                await asyncio.sleep(wait)
                now = time.monotonic()
            self._last = now


@dataclass
class LLMResponse:
    """LLM 调用结果。"""

    text: str
    model: str
    provider: str  # deepseek | glm | qwen | ollama | mock
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    duration_ms: int = 0
    retry_seq: int = 0
    fallback_used: bool = False
    error_code: Optional[str] = None
    finish_reason: Optional[str] = None
    #: 思考型模型推理文本（``message.reasoning_content``，deepseek/GLM 思考模式产物；
    #: 空串=模型未输出思考。截断由消费方负责——思考链步骤 4000 / llm_api_logs 2000）
    reasoning_text: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


#: 模型思考上报 sink（运行时注入，如 agent 图把思考文本记录为思考链步骤并推 SSE）。
#: 与 ``LLMClient.observer`` 同构的 ContextVar 钩子：仅在安装了 sink 的调用上下文内
#: 生效（chat 图运行期间安装，脚本/REST 直连等场景默认无 sink 零开销）。payload：
#: ``{"task", "provider", "model", "reasoning", "duration_ms"}``
LLM_REASONING_SINK: ContextVar[Optional[Callable[[dict[str, Any]], Awaitable[None]]]] = ContextVar(
    "llm_reasoning_sink", default=None
)


class LLMClient:
    """统一 LLM 客户端（GLM → Ollama → Mock 三级降级）。"""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._limiter = _RateLimiter(self._settings.llm_rate_limit_qps)
        self._mock = MockLLMClient()
        self._client: Optional[httpx.AsyncClient] = None
        self._auth_broken = False  # 401/403 熔断标记（本轮进程内不再重试主模型）
        #: 观察者钩子：由应用层注入（写 llm_api_logs），core 层不依赖 DB
        self.observer: Optional[Any] = None

    async def _notify(self, response: LLMResponse, messages: list[dict[str, str]]) -> None:
        """调用观察者（写 LLM 调用日志），失败仅告警。"""
        if self.observer is None:
            return
        try:
            result = self.observer(response, messages)
            if hasattr(result, "__await__"):
                await result
        except Exception as exc:  # noqa: BLE001 - 日志失败不影响业务
            logger.error("llm_observer_failed | error=%s", exc)

    @staticmethod
    def _record_metrics(response: LLMResponse) -> None:
        """记录 LLM 指标（延迟导入避免 core→metrics 循环依赖，实际无环仅统一入口）。"""
        from app.core.metrics import registry

        registry.observe(
            "llm_request_duration_seconds", max(response.duration_ms / 1000.0, 0.0),
            {"model": response.model, "provider": response.provider},
        )
        registry.inc("llm_calls_total", {
            "model": response.model,
            "biz_success": "true" if response.error_code is None else "false",
        })

    async def _notify_reasoning(
        self, response: LLMResponse, *, task: str, raw_reasoning: str = ""
    ) -> None:
        """通知模型思考 sink（2026-12-04 用户需求：模型自身思考过程透出到思考链）。

        ``raw_reasoning``：流式路径的思考增量累积缓冲（非流式路径取
        ``response.reasoning_text``）。sink 未安装（脚本/REST 直连等场景）或模型无
        思考输出时零操作；sink 异常仅告警不影响主链路。
        """
        sink = LLM_REASONING_SINK.get()
        if sink is None:
            return
        reasoning = raw_reasoning or response.reasoning_text
        if not reasoning.strip():
            return
        try:
            await sink({
                "task": task,
                "provider": response.provider,
                "model": response.model,
                "reasoning": reasoning,
                "duration_ms": response.duration_ms,
            })
        except Exception:  # noqa: BLE001 - 思考上报失败不影响业务
            logger.warning("llm_reasoning_sink_failed | task=%s", task, exc_info=True)

    # ---------------------------------------------------------------- 生命周期
    async def _http(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=self._settings.llm_timeout_seconds)
        return self._client

    async def aclose(self) -> None:
        """释放 HTTP 连接（应用关闭时调用）。"""
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()

    @property
    def mode(self) -> str:
        """当前模式：mock / remote。"""
        return "mock" if self._settings.use_mock_llm else "remote"

    # ---------------------------------------------------------------- 同步式调用
    @log_calls
    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        json_mode: bool = False,
        task: str = "generic",
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        provider: Optional[str] = None,
    ) -> LLMResponse:
        """对话补全（非流式）。

        Args:
            messages: OpenAI 兼容消息数组。
            json_mode: True 时强制 JSON 输出（response_format=json_object）。
            task: 任务标识（用于 Mock 模式与日志定位）。
            temperature: 覆盖默认温度（仍受 0.1~0.2 约束）。
            max_tokens: 覆盖默认 max_tokens。
            provider: 指定供应商（deepseek / glm / qwen），缺省用配置默认（LLM_PROVIDER）。
        """
        if self.mode == "mock":
            started = time.perf_counter()
            payload = await self._mock.chat(messages, json_mode=json_mode, task=task)
            response = LLMResponse(
                text=payload["text"],
                model=payload["model"],
                provider=self._mock.provider,
                prompt_tokens=payload["prompt_tokens"],
                completion_tokens=payload["completion_tokens"],
                total_tokens=payload["prompt_tokens"] + payload["completion_tokens"],
                duration_ms=int((time.perf_counter() - started) * 1000),
            )
            self._record_metrics(response)
            await self._notify(response, messages)
            return response

        errors: list[str] = []
        for provider, base_url, model, api_key in self._provider_chain(provider):
            try:
                response = await self._call_provider(
                    provider=provider,
                    base_url=base_url,
                    model=model,
                    api_key=api_key,
                    messages=messages,
                    json_mode=json_mode,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
                response.fallback_used = provider != self._primary_provider(provider)
                self._record_metrics(response)
                await self._notify(response, messages)
                await self._notify_reasoning(response, task=task)
                return response
            except _AuthError as exc:
                # 密钥问题：熔断告警，不重试、不尝试同一 provider
                errors.append(f"{provider}:auth_error:{exc}")
                logger.error("llm_auth_broken | provider=%s | error=%s", provider, exc)
                break
            except (_RetryableError, RateLimitedError) as exc:
                errors.append(f"{provider}:{exc.error_code}:{exc}")
                logger.warning("llm_provider_failed | provider=%s | error=%s", provider, exc)
                continue
            except Exception as exc:  # noqa: BLE001 - 转换为统一 LLM 异常
                errors.append(f"{provider}:unexpected:{exc}")
                logger.exception("llm_unexpected_error | provider=%s", provider)
                continue
        raise LLMUnavailableError(
            "LLM 服务不可用（主模型与 fallback 均失败）",
            data={"providers": errors, "trace_id": get_trace_id()},
        )

    @log_calls
    async def chat_json(
        self, messages: list[dict[str, str]], *, task: str = "generic",
        provider: Optional[str] = None,
    ) -> dict[str, Any]:
        """要求返回 JSON 的对话补全，自动解析并容错（代码块/前后缀文本）。"""
        response = await self.chat(messages, json_mode=True, task=task, provider=provider)
        return self.parse_json(response.text)

    async def stream(
        self,
        messages: list[dict[str, str]],
        *,
        task: str = "generic",
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        provider: Optional[str] = None,
    ) -> AsyncIterator[str]:
        """流式对话补全，逐段产出文本增量（SSE message 帧内容）。

        降级策略（G3）：仅在**未产出任何增量**时降级 Mock；已输出真实增量后再失败必须
        终止并抛出（避免报告正文被无感知替换为占位内容）。
        日志（G2）：无论成功、失败或降级，均写 ``llm_api_logs``（trace_id 贯穿）。
        """
        if self.mode == "mock":
            started = time.perf_counter()
            chunks: list[str] = []
            async for chunk in self._mock.stream(messages, task=task):
                chunks.append(chunk)
                yield chunk
            response = LLMResponse(
                text="".join(chunks), model="mock-llm", provider="mock",
                duration_ms=int((time.perf_counter() - started) * 1000),
            )
            self._record_metrics(response)
            await self._notify(response, messages)
            return

        provider, base_url, model, api_key = self._provider_chain(provider)[0]
        started = time.perf_counter()
        chunks: list[str] = []
        reasoning_chunks: list[str] = []  # 思考增量累积（收尾上报思考链，不外发）
        failure: Optional[BaseException] = None
        try:
            async for kind, delta in self._stream_provider(
                base_url=base_url, model=model, api_key=api_key,
                messages=messages, temperature=temperature, max_tokens=max_tokens,
            ):
                if kind == "reasoning":
                    reasoning_chunks.append(delta)
                    continue
                chunks.append(delta)
                yield delta
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 统一在收尾处决定降级或抛出
            failure = exc

        if failure is None:
            response = LLMResponse(
                text="".join(chunks), model=model, provider=provider,
                duration_ms=int((time.perf_counter() - started) * 1000),
            )
            self._record_metrics(response)
            await self._notify(response, messages)
            await self._notify_reasoning(
                response, task=task, raw_reasoning="".join(reasoning_chunks),
            )
            return

        if chunks:
            logger.error(
                "llm_stream_failed_after_delta | produced_chars=%d | error=%s",
                len("".join(chunks)), failure,
            )
            raise LLMUnavailableError(
                "LLM 流式输出中断，正文可能不完整",
                data={"trace_id": get_trace_id(), "detail": str(failure)[:200]},
            ) from failure

        logger.warning("llm_stream_failed_fallback_to_mock | error=%s", failure)
        fallback_started = time.perf_counter()
        fallback_chunks: list[str] = []
        async for chunk in self._mock.stream(messages, task=task):
            fallback_chunks.append(chunk)
            yield chunk
        response = LLMResponse(
            text="".join(fallback_chunks), model="mock-llm", provider="mock",
            duration_ms=int((time.perf_counter() - fallback_started) * 1000),
            fallback_used=True,
            error_code="stream_fallback",
        )
        self._record_metrics(response)
        await self._notify(response, messages)

    # ---------------------------------------------------------------- Provider 细节
    def _primary_provider(self, override: Optional[str] = None) -> str:
        """当前主 provider：显式覆盖 > 配置默认（LLM_PROVIDER，默认 deepseek）。"""
        if override and override in self._settings.llm_provider_specs:
            return override
        return self._settings.llm_provider

    def _provider_chain(self, override: Optional[str] = None) -> list[tuple[str, str, str, Optional[str]]]:
        """provider 调用链：所选主模型（需已配置密钥）→ 其他已配置供应商 → Ollama fallback。

        多模型选择：deepseek / glm / qwen 中已配置密钥者依次作为降级候选；
        未配置密钥的云端供应商直接跳过（避免无鉴权 401 熔断整条链）。
        """
        settings = self._settings
        specs = settings.llm_provider_specs
        primary = self._primary_provider(override)
        # 桌面端按请求覆盖主模型密钥（X-LLM-API-KEY → ContextVar）；仅主模型生效，
        # 降级候选与 Ollama fallback 沿用服务端配置，避免用户 Key 污染其他供应商鉴权
        request_key = get_llm_key_override()
        chain: list[tuple[str, str, str, Optional[str]]] = []
        for order, name in enumerate((primary, "deepseek", "glm", "qwen")):
            spec = specs[name]
            api_key: Optional[str] = spec["api_key"]
            if order == 0 and request_key:
                api_key = request_key
            if api_key and all(name != item[0] for item in chain):
                chain.append((name, spec["base_url"], spec["model"], api_key))
        if settings.llm_fallback_url:
            chain.append(("ollama", settings.llm_fallback_url, settings.llm_fallback_model, None))
        return chain

    async def _call_provider(
        self,
        *,
        provider: str,
        base_url: str,
        model: str,
        api_key: Optional[str],
        messages: list[dict[str, str]],
        json_mode: bool,
        temperature: Optional[float],
        max_tokens: Optional[int],
    ) -> LLMResponse:
        """调用单一 provider，内置限速 + 错误分类重试。"""
        settings = self._settings
        url = base_url.rstrip("/") + "/chat/completions"
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        body: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": settings.llm_temperature if temperature is None else temperature,
            "max_tokens": max_tokens or settings.llm_max_tokens,
            "stream": False,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}

        client = await self._http()
        retry_seq = 0
        slowed_once = False
        last_error: Optional[str] = None
        while retry_seq <= settings.llm_max_retries:
            await self._limiter.acquire()
            started = time.perf_counter()
            try:
                response = await client.post(url, headers=headers, json=body)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = f"network_error:{exc}"
                logger.warning("llm_network_error | url=%s | retry=%d | error=%s", url, retry_seq, exc)
                retry_seq += 1
                await asyncio.sleep(min(0.25 * (2 ** retry_seq), 8))
                continue

            duration_ms = int((time.perf_counter() - started) * 1000)
            if response.status_code in (401, 403):
                raise _AuthError(f"HTTP {response.status_code}")
            if response.status_code == 429:
                if slowed_once:
                    raise _RetryableError("rate_limited", "429 降速重试仍失败")
                slowed_once = True  # 429 → 降速重试 1 次
                retry_seq += 1
                await asyncio.sleep(1.5)
                continue
            if response.status_code >= 500:
                last_error = f"server_error:{response.status_code}"
                retry_seq += 1
                await asyncio.sleep(min(0.25 * (2 ** retry_seq), 8))
                continue
            if response.status_code >= 400:
                raise _RetryableError("client_error", f"HTTP {response.status_code}: {response.text[:200]}")

            payload = response.json()
            text = ""
            reasoning = ""
            finish_reason = ""
            choices = payload.get("choices") or []
            if choices:
                message = choices[0].get("message") or {}
                text = message.get("content") or choices[0].get("text") or ""
                # 思考型模型推理文本（deepseek reasoning_content / GLM reasoning 等变体）
                reasoning = str(message.get("reasoning_content") or message.get("reasoning") or "")
                finish_reason = str(choices[0].get("finish_reason") or "")
            usage = payload.get("usage") or {}
            completion_tokens = int(usage.get("completion_tokens") or 0)
            # 思考型模型（deepseek-v4-pro 等）推理与正文共享 max_tokens 预算：思考过长
            # 耗尽预算后正文为空（finish_reason=length）。空正文必须视为可重试失败
            # （触发重试/供应商降级链），否则上层 parse_json 得空 dict 静默丢批次
            effective_max = max_tokens or settings.llm_max_tokens
            if not text and (finish_reason == "length" or completion_tokens >= effective_max):
                raise _RetryableError(
                    "empty_completion",
                    f"LLM 返回空正文（finish_reason={finish_reason or 'unknown'}，"
                    f"completion_tokens={completion_tokens} 达 max_tokens={effective_max} 上限，"
                    "思考预算耗尽）",
                )
            return LLMResponse(
                text=text,
                model=payload.get("model") or model,
                provider=provider,
                prompt_tokens=int(usage.get("prompt_tokens") or 0),
                completion_tokens=completion_tokens,
                total_tokens=int(usage.get("total_tokens") or 0),
                duration_ms=duration_ms,
                retry_seq=retry_seq,
                finish_reason=finish_reason or None,
                reasoning_text=reasoning,
                raw=payload,
            )
        raise _RetryableError("retries_exhausted", last_error or "重试次数已用尽")

    async def _stream_provider(
        self,
        *,
        base_url: str,
        model: str,
        api_key: Optional[str],
        messages: list[dict[str, str]],
        temperature: Optional[float],
        max_tokens: Optional[int],
    ) -> AsyncIterator[tuple[str, str]]:
        """SSE 流式调用（OpenAI 兼容 ``data:`` 帧），产出 ``(通道, 文本增量)`` 二元组。

        通道：``content``=正文增量（对外 yield 的 message 帧内容）；``reasoning``=
        思考型模型推理增量（``delta.reasoning_content``，仅内部累积上报思考链，不外发）。
        """
        settings = self._settings
        url = base_url.rstrip("/") + "/chat/completions"
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        body = {
            "model": model,
            "messages": messages,
            "temperature": settings.llm_temperature if temperature is None else temperature,
            "max_tokens": max_tokens or settings.llm_max_tokens,
            "stream": True,
        }
        client = await self._http()
        await self._limiter.acquire()
        async with client.stream("POST", url, headers=headers, json=body) as response:
            if response.status_code >= 400:
                raise _RetryableError("stream_error", f"HTTP {response.status_code}")
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                chunk = line[len("data:"):].strip()
                if chunk in ("", "[DONE]"):
                    continue
                try:
                    data = json.loads(chunk)
                except json.JSONDecodeError:
                    continue
                choices = data.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                reasoning_delta = delta.get("reasoning_content")
                if reasoning_delta:
                    yield "reasoning", str(reasoning_delta)
                content_delta = delta.get("content")
                if content_delta:
                    yield "content", str(content_delta)

    # ---------------------------------------------------------------- 工具
    @staticmethod
    def parse_json(text: str) -> dict[str, Any]:
        """从 LLM 文本中解析 JSON（兼容 Markdown 代码块与前后缀说明文字）。"""
        if not text:
            return {}
        try:
            parsed = json.loads(text)
            return parsed if isinstance(parsed, dict) else {"items": parsed}
        except json.JSONDecodeError:
            pass
        match = _JSON_BLOCK_PATTERN.search(text)
        if match:
            try:
                parsed = json.loads(match.group(1))
                return parsed if isinstance(parsed, dict) else {"items": parsed}
            except json.JSONDecodeError:
                logger.warning("llm_json_block_parse_failed")
        start, end = text.find("{"), text.rfind("}")
        if 0 <= start < end:
            try:
                parsed = json.loads(text[start:end + 1])
                return parsed if isinstance(parsed, dict) else {"items": parsed}
            except json.JSONDecodeError:
                logger.warning("llm_json_brace_parse_failed")
        return {}


# 内部错误类型（不对外抛出，由 chat() 统一转换为 LLMUnavailableError）
class _AuthError(Exception):
    """401/403 鉴权失败（熔断，不重试）。"""


class _RetryableError(Exception):
    """可重试错误（网络 / 5xx / 429 用尽 / 4xx 客户端错误）。"""

    def __init__(self, error_code: str, detail: str) -> None:
        super().__init__(detail)
        self.error_code = error_code


_llm_client: LLMClient | None = None


def get_llm_client() -> LLMClient:
    """获取全局 LLM 客户端单例。"""
    global _llm_client
    if _llm_client is None:
        _llm_client = LLMClient()
    return _llm_client


__all__ = ["LLMClient", "LLMResponse", "MockLLMClient", "get_llm_client", "mask_payload", "truncate_payload"]
