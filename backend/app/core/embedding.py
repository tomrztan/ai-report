# -*- coding: utf-8 -*-
"""Embedding API 客户端（OpenAI 兼容 ``/embeddings`` 接口，2026-11 资料向量化批次①）。

- 配置了 ``EMBEDDING_API_KEY`` 时启用 API 嵌入；未配置（默认）直接走本地哈希词袋，
  **零外呼零行为变化**；
- 单次调用失败（网络/HTTP/响应结构异常）→ WARNING 留痕并把**本次调用整体**降级为
  哈希词袋（不做熔断、不缓存失败态），绝不阻断向量写入/检索主链路；
- 维度以 API 响应为准（调用方据此校验集合维度兼容性，见 ``vector_store`` 维度裁定）；
- 密钥只从环境变量读取（强制约束），不入库、不入日志（日志只记 base/model/批量数）。

对外入口 :func:`embed_texts`：供 ``vector_store`` 嵌入钩子统一消费（API 优先、
哈希兜底），返回维度与输入文本一一对应。
"""

from __future__ import annotations

from typing import Any, List, Optional

import httpx

from app.config import get_settings
from app.core.vector_store import hashing_embedding
from app.utils.logging import get_logger

logger = get_logger(__name__)


class EmbeddingError(RuntimeError):
    """Embedding API 调用失败（网络/HTTP 状态/响应结构），由调用方降级处理。"""


class EmbeddingClient:
    """OpenAI 兼容 ``/embeddings`` 客户端（httpx AsyncClient，按批请求）。

    Attributes:
        base_url: API 根地址（如 ``https://api.openai.com/v1``，末尾斜杠归一）。
        model: 嵌入模型名（EMBEDDING_MODEL，响应维度由该模型决定）。
        batch_size: 单次请求批量文本数上限（EMBEDDING_BATCH_SIZE）。
        timeout: 单次请求超时秒数（EMBEDDING_TIMEOUT_SECONDS）。
    """

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        batch_size: int = 16,
        timeout: int = 30,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        """构造客户端（``transport`` 仅供测试注入假传输层，生产恒为 None）。"""
        self.base_url = (base_url or "").rstrip("/")
        self.model = model
        self.batch_size = max(int(batch_size or 16), 1)
        self.timeout = max(int(timeout or 30), 1)
        self._api_key = api_key  # 密钥仅内存持有，禁止日志/落库
        self._transport = transport

    def _client(self) -> httpx.AsyncClient:
        headers = {"Authorization": f"Bearer {self._api_key}"}
        if self._transport is not None:
            return httpx.AsyncClient(
                base_url=self.base_url, headers=headers, timeout=self.timeout,
                transport=self._transport,
            )
        return httpx.AsyncClient(base_url=self.base_url, headers=headers, timeout=self.timeout)

    async def embed_texts(self, texts: List[str]) -> List[List[float]]:
        """批量嵌入（自动按 ``batch_size`` 拆分请求，结果顺序与输入一致）。

        Raises:
            EmbeddingError: 任一批次网络失败 / 非 2xx / 响应缺 ``data`` 向量时抛出
                （调用方整体降级哈希词袋，不做部分结果拼接）。
        """
        if not texts:
            return []
        vectors: List[Optional[List[float]]] = [None] * len(texts)
        batches = [
            list(range(offset, min(offset + self.batch_size, len(texts))))
            for offset in range(0, len(texts), self.batch_size)
        ]
        logger.debug(
            "embedding_request_start | model=%s | texts=%d | batches=%d",
            self.model, len(texts), len(batches),
        )
        async with self._client() as client:
            for batch_indices in batches:
                batch_texts = [texts[i] for i in batch_indices]
                try:
                    response = await client.post(
                        "/embeddings", json={"model": self.model, "input": batch_texts},
                    )
                except httpx.HTTPError as exc:
                    raise EmbeddingError(f"embedding 请求失败：{exc}") from exc
                if response.status_code // 100 != 2:
                    # 响应体可能含敏感信息（回显 key 等），只记状态码不记 body
                    raise EmbeddingError(f"embedding 接口返回 HTTP {response.status_code}")
                try:
                    payload: dict[str, Any] = response.json()
                    data = payload["data"]
                    if not isinstance(data, list) or len(data) != len(batch_texts):
                        raise KeyError("data")
                    for item in data:
                        embedding = item["embedding"]
                        if not isinstance(embedding, list) or not embedding:
                            raise KeyError("embedding")
                        vectors[batch_indices[int(item.get("index", 0))]] = embedding
                except (KeyError, TypeError, ValueError, IndexError) as exc:
                    raise EmbeddingError(f"embedding 响应结构异常：{exc}") from exc
        result = [v if v is not None else [] for v in vectors]
        if any(not v for v in result):
            raise EmbeddingError("embedding 响应存在缺失向量（index 对齐失败）")
        logger.debug("embedding_request_done | dim=%d", len(result[0]))
        return result


_client: Optional[EmbeddingClient] = None


def _reset_client_cache() -> None:
    """重置进程内客户端单例（配置热切换与测试用）。"""
    global _client
    _client = None


def get_embedding_client() -> Optional[EmbeddingClient]:
    """按配置返回嵌入客户端；未配置 ``EMBEDDING_API_KEY``（默认）返回 None。

    返回 None 即「哈希词袋降级」语义——调用方零外呼、行为与现状逐字节一致。
    """
    global _client
    if _client is not None:
        return _client
    settings = get_settings()
    if not (settings.embedding_api_key and settings.embedding_api_base):
        return None
    _client = EmbeddingClient(
        base_url=settings.embedding_api_base,
        api_key=settings.embedding_api_key,
        model=settings.embedding_model,
        batch_size=settings.embedding_batch_size,
        timeout=settings.embedding_timeout_seconds,
    )
    logger.info(
        "embedding_client_ready | model=%s | batch_size=%d",
        settings.embedding_model, settings.embedding_batch_size,
    )
    return _client


async def embed_texts(texts: List[str]) -> List[List[float]]:
    """向量嵌入统一入口：API 优先、哈希词袋兜底（降级 WARNING 一次调用内生效）。

    - 未配置 EMBEDDING_API_KEY：直接哈希词袋（与现状逐字节一致，零外呼）；
    - 已配置但本次调用失败（任一批次）：WARNING 留痕后整批降级哈希词袋
      （不熔断、不重试——失败降级本次即可，下次调用重新尝试 API）。
    """
    client = get_embedding_client()
    if client is None:
        return [hashing_embedding(text) for text in texts]
    try:
        return await client.embed_texts(texts)
    except EmbeddingError as exc:
        logger.warning(
            "embedding_api_degraded_to_hashing | model=%s | texts=%d | error=%s",
            client.model, len(texts), exc,
        )
        return [hashing_embedding(text) for text in texts]
    except Exception as exc:  # noqa: BLE001 - 嵌入属旁路增强，任何异常都不得阻断主链路
        logger.warning(
            "embedding_api_unexpected_error_degraded | model=%s | texts=%d | error=%s",
            client.model, len(texts), exc,
        )
        return [hashing_embedding(text) for text in texts]
