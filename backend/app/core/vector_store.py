# -*- coding: utf-8 -*-
"""向量库轻封装（DR-04 标准检索 / knowledge_retriever Worker）。

- ``MilvusVectorStore``：VECTOR_DB_TYPE=milvus，或 auto 且配置了 VECTOR_DB_URL 时
  优先使用（连接失败自动降级 ``LocalVectorStore``）；
- ``ChromaVectorStore``：VECTOR_DB_TYPE=chroma 时使用；
- ``LocalVectorStore``：未配置向量库时的本地降级实现（哈希词袋向量 + 余弦相似度，
  持久化到 ``DATA_DIR/vector_store.json``），保证「未配置向量库不报 50301，功能可用」；
- 嵌入向量默认使用本地确定性哈希嵌入（避免依赖需联网下载的 ONNX 模型）；
  配置 ``EMBEDDING_API_KEY`` 时经 :func:`app.core.embedding.embed_texts` 走
  OpenAI 兼容 API 嵌入（调用失败单次降级哈希词袋，WARNING 留痕）；
- **维度裁定（2026-11 资料向量化批次）**：集合维度参数化——API 嵌入时以响应维度建
  集合，降级时 256 维；同一集合维度一经创建不混用，检索/写入前校验维度兼容性，
  不匹配时 WARNING 并跳过该次向量操作（不做自动重建）。运维口径：切换嵌入方式后
  需清空对应集合并重新导入数据（哈希=256 维，API 维度以模型为准）。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from app.config import get_settings
from app.utils.logging import get_logger, log_calls

logger = get_logger(__name__)

EMBED_DIM = 256
_TOKEN_PATTERN = re.compile(r"[一-鿿]|[a-zA-Z0-9]+")


def hashing_embedding(text: str, dim: int = EMBED_DIM) -> List[float]:
    """确定性哈希词袋嵌入（中文单字 + 英文/数字词，L2 归一化）。"""
    vector = [0.0] * dim
    tokens = _TOKEN_PATTERN.findall(text or "")
    for index, token in enumerate(tokens):
        grams = {token}
        if len(token) > 1 and not token.isascii():
            grams.update(token[i:i + 2] for i in range(len(token) - 1))
        for gram in grams:
            digest = hashlib.md5(gram.encode("utf-8")).digest()
            bucket = int.from_bytes(digest[:4], "little") % dim
            # 位置衰减，保留一定语序信息
            vector[bucket] += 1.0 / (1.0 + index * 0.01)
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / norm for v in vector]


@dataclass
class SearchHit:
    """检索命中项。"""

    doc_id: str
    text: str
    score: float
    metadata: Dict[str, Any]


def _escape_expr_value(value: str) -> str:
    """过滤表达式字符串值的引号转义（Milvus 表达式用双引号包字符串）。

    注意：仅适用于**系统生成的标识符**（UUID / 租户 ID / material_id 等受控字符集），
    不适用于用户自由输入——自由输入须在上游做白名单/长度校验后再进表达式。
    """
    return str(value or "").replace("\\", "\\\\").replace('"', "'")


def milvus_json_expr(key: str, value: Any) -> str:
    """Milvus JSON 字段键访问表达式（``metadata["key"] == "value"``，公开名供服务层复用）。"""
    return f'metadata["{_escape_expr_value(key)}"] == "{_escape_expr_value(str(value))}"'


class VectorStore:
    """向量库抽象基类。

    租户过滤（R-04 资料侧，2026-11 批次）：
    - ``filter_expr``：Milvus 过滤表达式（如 ``metadata["tenant_id"] == "t1"``）；
    - ``metadata_filter``：local/chroma 的 metadata 等值过滤（如 ``{"tenant_id": "t1"}``）。
    调用方按 store 实现二选一传入（见 ``material_vector_service``），**租户检索必传其一**。
    """

    mode = "base"

    async def upsert(self, collection: str, doc_id: str, text: str, metadata: Dict[str, Any]) -> None:
        raise NotImplementedError

    async def upsert_many(
        self, collection: str, items: List[tuple[str, str, Dict[str, Any]]]
    ) -> None:
        """批量写入（默认逐条复用 upsert；子类可覆写为单次批量提交）。"""
        for doc_id, text, metadata in items:
            await self.upsert(collection, doc_id, text, metadata)

    async def search(
        self,
        collection: str,
        query: str,
        top_k: int = 5,
        *,
        filter_expr: Optional[str] = None,
        metadata_filter: Optional[Dict[str, Any]] = None,
    ) -> List[SearchHit]:
        raise NotImplementedError

    async def delete(self, collection: str, doc_id: str) -> None:
        raise NotImplementedError

    async def delete_by_filter(
        self,
        collection: str,
        *,
        filter_expr: Optional[str] = None,
        metadata_filter: Optional[Dict[str, Any]] = None,
    ) -> int:
        """按过滤条件批量删除（返回删除条数；子类按各自表达式语义实现）。"""
        raise NotImplementedError

    def is_available(self) -> bool:
        return True


class LocalVectorStore(VectorStore):
    """本地降级向量库：文件持久化的内存索引（无外部依赖）。

    维度裁定：进程内按集合记录维度（``_collection_dims``，加载期从存量向量推断），
    写入/检索维度不匹配时 WARNING 并跳过该次操作（与 Milvus 口径一致）。
    """

    mode = "local"

    def __init__(self, persist_path: Optional[str] = None) -> None:
        settings = get_settings()
        self._path = persist_path or os.path.join(settings.data_dir, "vector_store.json")
        self._lock = threading.RLock()
        self._collections: Dict[str, Dict[str, Dict[str, Any]]] = {}
        self._collection_dims: Dict[str, int] = {}
        self._load()

    def _load(self) -> None:
        try:
            if os.path.exists(self._path):
                with open(self._path, "r", encoding="utf-8") as handle:
                    self._collections = json.load(handle)
            # 从存量向量推断各集合维度（历史数据无维度元信息）
            for name, bucket in self._collections.items():
                for item in bucket.values():
                    vector = item.get("vector")
                    if isinstance(vector, list) and vector:
                        self._collection_dims[name] = len(vector)
                        break
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("vector_store_load_failed | error=%s", exc)
            self._collections = {}

    def _persist(self) -> None:
        os.makedirs(os.path.dirname(self._path) or ".", exist_ok=True)
        try:
            with open(self._path, "w", encoding="utf-8") as handle:
                json.dump(self._collections, handle, ensure_ascii=False)
        except OSError as exc:
            logger.error("vector_store_persist_failed | error=%s", exc)

    def _dim_compatible(self, collection: str, dim: int) -> bool:
        """维度兼容校验：已知集合维度与当前嵌入维度不一致 → WARNING 并跳过。"""
        with self._lock:
            known = self._collection_dims.get(collection)
        if known is not None and known != dim:
            logger.warning(
                "vector_dim_mismatch_skip | store=local | collection=%s | known=%d | current=%d",
                collection, known, dim,
            )
            return False
        return True

    @log_calls
    async def upsert(self, collection: str, doc_id: str, text: str, metadata: Dict[str, Any]) -> None:
        from app.core.embedding import embed_texts  # 延迟导入避免循环依赖

        vector = (await embed_texts([text]))[0]
        if not self._dim_compatible(collection, len(vector)):
            return
        with self._lock:
            bucket = self._collections.setdefault(collection, {})
            bucket[doc_id] = {
                "text": text,
                "metadata": metadata,
                "vector": vector,
            }
            self._collection_dims.setdefault(collection, len(vector))
            self._persist()

    async def search(
        self,
        collection: str,
        query: str,
        top_k: int = 5,
        *,
        filter_expr: Optional[str] = None,
        metadata_filter: Optional[Dict[str, Any]] = None,
    ) -> List[SearchHit]:
        from app.core.embedding import embed_texts  # 延迟导入避免循环依赖

        query_vector = (await embed_texts([query]))[0]
        if not self._dim_compatible(collection, len(query_vector)):
            return []
        hits: List[SearchHit] = []
        with self._lock:
            bucket = self._collections.get(collection, {})
            items = list(bucket.items())
        for doc_id, item in items:
            if metadata_filter and not _metadata_matches(item.get("metadata", {}), metadata_filter):
                continue
            vector = item.get("vector") or []
            if len(vector) != len(query_vector):
                # 存量异维数据（如切换嵌入后未重导）：跳过单条，不影响其余召回
                logger.debug("vector_dim_mismatch_row_skipped | collection=%s | doc=%s",
                             collection, doc_id)
                continue
            score = _cosine(query_vector, vector)
            hits.append(SearchHit(doc_id=doc_id, text=item["text"], score=round(score, 6),
                                  metadata=item.get("metadata", {})))
        hits.sort(key=lambda hit: hit.score, reverse=True)
        return hits[:top_k]

    async def delete(self, collection: str, doc_id: str) -> None:
        with self._lock:
            self._collections.get(collection, {}).pop(doc_id, None)
            self._persist()

    async def delete_by_filter(
        self,
        collection: str,
        *,
        filter_expr: Optional[str] = None,
        metadata_filter: Optional[Dict[str, Any]] = None,
    ) -> int:
        """按 metadata 等值条件批量删除（资料删除级联清理向量）。

        ``filter_expr`` 为 Milvus 专用语义，本地实现不支持——显式拒绝而非静默删 0 条。
        """
        if filter_expr:
            raise ValueError(
                "LocalVectorStore.delete_by_filter 仅支持 metadata_filter"
                "（filter_expr 为 Milvus 专用语义）"
            )
        with self._lock:
            bucket = self._collections.get(collection)
            if not bucket:
                return 0
            doomed = [
                doc_id for doc_id, item in bucket.items()
                if metadata_filter and _metadata_matches(item.get("metadata", {}), metadata_filter)
            ]
            for doc_id in doomed:
                bucket.pop(doc_id, None)
            if doomed:
                self._persist()
            return len(doomed)


def _metadata_matches(metadata: Dict[str, Any], cond: Dict[str, Any]) -> bool:
    """metadata 等值匹配（cond 全部键值对命中才算匹配）。"""
    return all(metadata.get(key) == value for key, value in cond.items())


class ChromaVectorStore(VectorStore):
    """Chroma 向量库封装（惰性导入，未安装 chromadb 时自动降级 LocalVectorStore）。"""

    mode = "chroma"

    def __init__(self) -> None:
        self._settings = get_settings()
        self._client: Any = None
        self._error: Optional[str] = None

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            import chromadb  # 延迟导入：未安装时不阻断启动
        except ImportError as exc:
            self._error = f"chromadb 未安装：{exc}"
            logger.warning("chroma_unavailable | %s", self._error)
            raise
        try:
            if self._settings.vector_db_url:
                host = self._settings.vector_db_url.replace("http://", "").replace("https://", "")
                host_part, _, port_part = host.partition(":")
                self._client = chromadb.HttpClient(
                    host=host_part or "localhost", port=int(port_part or 8000)
                )
            else:
                persist_dir = os.path.join(self._settings.data_dir, "chroma")
                os.makedirs(persist_dir, exist_ok=True)
                self._client = chromadb.PersistentClient(path=persist_dir)
            return self._client
        except Exception as exc:  # noqa: BLE001 - 连接失败降级
            self._error = str(exc)
            logger.warning("chroma_connect_failed | error=%s", self._error)
            raise

    def is_available(self) -> bool:
        try:
            self._get_client()
            return True
        except Exception:  # noqa: BLE001
            return False

    def _collection(self, name: str) -> Any:
        client = self._get_client()
        return client.get_or_create_collection(name=name, metadata={"hnsw:space": "cosine"})

    @log_calls
    async def upsert(self, collection: str, doc_id: str, text: str, metadata: Dict[str, Any]) -> None:
        from app.core.embedding import embed_texts  # 延迟导入避免循环依赖

        col = self._collection(collection)
        vector = (await embed_texts([text]))[0]
        col.upsert(ids=[doc_id], documents=[text], embeddings=[vector],
                   metadatas=[_flatten_metadata(metadata)])

    async def search(
        self,
        collection: str,
        query: str,
        top_k: int = 5,
        *,
        filter_expr: Optional[str] = None,
        metadata_filter: Optional[Dict[str, Any]] = None,
    ) -> List[SearchHit]:
        from app.core.embedding import embed_texts  # 延迟导入避免循环依赖

        col = self._collection(collection)
        vector = (await embed_texts([query]))[0]
        query_kwargs: Dict[str, Any] = {"n_results": top_k}
        if metadata_filter:
            query_kwargs["where"] = _flatten_metadata(metadata_filter)
        try:
            result = col.query(query_embeddings=[vector], **query_kwargs)
        except Exception as exc:  # noqa: BLE001 - 维度不匹配等集合级错误降级为无召回
            logger.warning("chroma_query_failed | collection=%s | error=%s", collection, exc)
            return []
        hits: List[SearchHit] = []
        ids = (result.get("ids") or [[]])[0]
        docs = (result.get("documents") or [[]])[0]
        metas = (result.get("metadatas") or [[]])[0]
        dists = (result.get("distances") or [[]])[0]
        for index, doc_id in enumerate(ids):
            score = 1.0 - float(dists[index]) if index < len(dists) else 0.0
            hits.append(SearchHit(doc_id=doc_id, text=docs[index] if index < len(docs) else "",
                                  score=round(score, 6),
                                  metadata=metas[index] if index < len(metas) else {}))
        return hits

    async def delete(self, collection: str, doc_id: str) -> None:
        self._collection(collection).delete(ids=[doc_id])

    async def delete_by_filter(
        self,
        collection: str,
        *,
        filter_expr: Optional[str] = None,
        metadata_filter: Optional[Dict[str, Any]] = None,
    ) -> int:
        """按 metadata 等值条件批量删除（Chroma ``where`` 语义）。

        ``filter_expr`` 为 Milvus 专用语义，显式拒绝而非静默删 0 条。
        """
        if filter_expr:
            raise ValueError(
                "ChromaVectorStore.delete_by_filter 仅支持 metadata_filter"
                "（filter_expr 为 Milvus 专用语义）"
            )
        if not metadata_filter:
            return 0
        col = self._collection(collection)
        col.delete(where=_flatten_metadata(metadata_filter))
        return 0  # Chroma 删除接口不返回条数，调用方不得依赖返回值


def _flatten_metadata(metadata: Dict[str, Any]) -> Dict[str, Any]:
    """Chroma 元数据仅支持标量，嵌套结构序列化为 JSON 字符串。"""
    flat: Dict[str, Any] = {}
    for key, value in (metadata or {}).items():
        if isinstance(value, (str, int, float, bool)) or value is None:
            flat[key] = value
        else:
            flat[key] = json.dumps(value, ensure_ascii=False)
    return flat


def _milvus_safe_collection(name: str) -> str:
    """集合名净化：Milvus 仅允许字母/数字/下划线（本地实现无此限制）。

    合法名原样透传；含中文等非法字符时做确定性映射（非法字符替换为下划线 +
    原名 MD5 前 8 位后缀防碰撞），写入/检索/删除同口径，DB 存量集合名无需迁移。
    """
    if re.fullmatch(r"[A-Za-z0-9_]+", name or ""):
        return name
    sanitized = re.sub(r"[^A-Za-z0-9_]", "_", name or "")[:200]
    digest = hashlib.md5((name or "").encode("utf-8")).hexdigest()[:8]
    return f"{sanitized}_{digest}"


class MilvusVectorStore(VectorStore):
    """Milvus 向量库封装（延迟导入 pymilvus，未安装/连接失败自动降级本地实现）。

    - 每个 ``collection`` 名对应一个 Milvus Collection（懒创建）：
      ``id`` VARCHAR 主键 / ``vector`` FLOAT_VECTOR(EMBED_DIM) / ``text`` VARCHAR /
      ``metadata`` JSON；度量 COSINE（本实现的哈希嵌入为 L2 归一化向量，COSINE/IP/L2 序一致）；
    - 集合名经 :func:`_milvus_safe_collection` 确定性净化（本地库允许中文等字符）；
    - 语义坐标系集合（sem_coord_*）与标准检索集合（oh_std_*）共用同一实现。
    """

    mode = "milvus"

    def __init__(self, client: Any = None) -> None:
        self._settings = get_settings()
        self._client = client  # 测试注入点；None 时惰性连接
        self._error: Optional[str] = None
        self._ensured: set[str] = set()
        self._collection_dims: Dict[str, int] = {}  # 集合维度缓存（创建/探查后记录）

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            from pymilvus import MilvusClient  # 延迟导入：未安装时不阻断启动
        except ImportError as exc:
            self._error = f"pymilvus 未安装：{exc}"
            logger.warning("milvus_unavailable | %s", self._error)
            raise
        try:
            uri = self._settings.vector_db_url or "http://localhost:19530"
            if not uri.startswith(("http://", "https://", "unix://")):
                # 允许裸 host:port 写法
                uri = f"http://{uri}"
            self._client = MilvusClient(
                uri=uri,
                user=self._settings.milvus_user or "",
                password=self._settings.milvus_password or "",
            )
            return self._client
        except Exception as exc:  # noqa: BLE001 - 连接失败降级
            self._error = str(exc)
            logger.warning("milvus_connect_failed | error=%s", self._error)
            raise

    def is_available(self) -> bool:
        try:
            self._get_client().list_collections()
            return True
        except Exception:  # noqa: BLE001
            return False

    def _ensure_collection(self, collection: str, dim: int = EMBED_DIM) -> None:
        """懒创建 Collection（幂等；已确认过的直接复用；维度以首次写入嵌入为准）。"""
        if collection in self._ensured:
            return
        client = self._get_client()
        milvus_name = _milvus_safe_collection(collection)
        if client.has_collection(milvus_name):
            self._ensured.add(collection)
            return
        from pymilvus import DataType

        schema = client.create_schema(auto_id=False, enable_dynamic_field=False)
        schema.add_field("id", DataType.VARCHAR, is_primary=True, max_length=128)
        schema.add_field("vector", DataType.FLOAT_VECTOR, dim=dim)
        schema.add_field("text", DataType.VARCHAR, max_length=65535)
        schema.add_field("metadata", DataType.JSON)
        index_params = client.prepare_index_params()
        index_params.add_index(field_name="vector", index_type="AUTOINDEX", metric_type="COSINE")
        client.create_collection(milvus_name, schema=schema, index_params=index_params)
        logger.info("milvus_collection_created | collection=%s | dim=%d", milvus_name, dim)
        self._collection_dims[collection] = dim
        self._ensured.add(collection)

    def _known_collection_dim(self, collection: str, client: Any) -> Optional[int]:
        """读已知集合维度（缓存优先；缓存缺失时 ``describe_collection`` 探查一次）。"""
        known = self._collection_dims.get(collection)
        if known is not None:
            return known
        milvus_name = _milvus_safe_collection(collection)
        try:
            info = client.describe_collection(milvus_name) or {}
            for field in info.get("fields", []):
                if field.get("name") == "vector":
                    dim = int((field.get("params") or {}).get("dim", 0))
                    if dim:
                        self._collection_dims[collection] = dim
                        return dim
        except Exception as exc:  # noqa: BLE001 - 探查失败按未知维度处理（放行哈希维度）
            logger.debug("milvus_describe_collection_failed | collection=%s | error=%s",
                         collection, exc)
        return None

    def _dim_compatible(self, collection: str, client: Any, dim: int) -> bool:
        """维度兼容校验（裁定口径）：已知集合维度与当前嵌入不一致 → WARNING + 跳过。

        仅在维度非默认 256（即 API 嵌入生效）时需要探查存量集合；哈希嵌入恒 256
        与既有集合兼容，探查零开销（老用例假客户端无需实现 describe_collection）。
        """
        if dim == EMBED_DIM:
            return True
        known = self._known_collection_dim(collection, client)
        if known is not None and known != dim:
            logger.warning(
                "vector_dim_mismatch_skip | store=milvus | collection=%s | known=%d | current=%d"
                " | hint=切换嵌入方式后需清空集合并重新导入",
                collection, known, dim,
            )
            return False
        return True

    @log_calls
    async def upsert(self, collection: str, doc_id: str, text: str, metadata: Dict[str, Any]) -> None:
        await self.upsert_many(collection, [(doc_id, text, metadata)])

    @log_calls
    async def upsert_many(
        self, collection: str, items: List[tuple[str, str, Dict[str, Any]]]
    ) -> None:
        """批量写入：单次 upsert 提交 + 单次 flush（导入/迁移批量场景避免逐条 RPC）。

        维度裁定：整批先嵌入（维度取批内首个向量，同批必然同维），与集合已知维度
        不一致时 WARNING 并整体跳过（不做自动重建，运维口径见模块 docstring）。
        """
        if not items:
            return
        from app.core.embedding import embed_texts  # 延迟导入避免循环依赖

        client = self._get_client()
        vectors = await embed_texts([text for _, text, _ in items])
        dim = len(vectors[0]) if vectors else EMBED_DIM
        if not self._dim_compatible(collection, client, dim):
            return
        self._ensure_collection(collection, dim)
        milvus_name = _milvus_safe_collection(collection)
        client.upsert(
            milvus_name,
            data=[{"id": doc_id, "vector": vector,
                   "text": text[:60000], "metadata": _flatten_metadata(metadata)}
                  for (doc_id, text, metadata), vector in zip(items, vectors)],
        )
        self._flush_quietly(client, milvus_name)

    async def search(
        self,
        collection: str,
        query: str,
        top_k: int = 5,
        *,
        filter_expr: Optional[str] = None,
        metadata_filter: Optional[Dict[str, Any]] = None,
    ) -> List[SearchHit]:
        from app.core.embedding import embed_texts  # 延迟导入避免循环依赖

        client = self._get_client()
        milvus_name = _milvus_safe_collection(collection)
        if not client.has_collection(milvus_name):
            return []
        query_vector = (await embed_texts([query]))[0]
        if not self._dim_compatible(collection, client, len(query_vector)):
            return []
        try:
            client.load_collection(milvus_name)
        except Exception as exc:  # noqa: BLE001 - 已加载/重复加载容忍
            logger.debug("milvus_load_collection_skipped | error=%s", exc)
        # Milvus 检索深度下限保护：top_k 小于配置召回深度时按扩大深度召回再截断
        limit = max(top_k, min(self._settings.milvus_search_limit, 16384))
        search_kwargs: Dict[str, Any] = {}
        if filter_expr:
            # R-04 资料侧租户过滤：表达式必传（如 metadata["tenant_id"] == "..."）
            search_kwargs["filter"] = filter_expr
        rows = client.search(
            milvus_name,
            data=[query_vector],
            limit=limit,
            output_fields=["text", "metadata"],
            **search_kwargs,
        )
        hits: List[SearchHit] = []
        for row in (rows[0] if rows else []):
            entity = row.get("entity", {}) if isinstance(row, dict) else {}
            hits.append(SearchHit(
                doc_id=str(row.get("id", "")),
                text=entity.get("text", "") or "",
                score=round(float(row.get("distance", 0.0) or 0.0), 6),
                metadata=entity.get("metadata", {}) or {},
            ))
        return hits[:top_k]

    @staticmethod
    def _flush_quietly(client: Any, collection: str) -> None:
        """flush 使 growing segment 数据立即可检索（Milvus 最终一致语义；失败仅告警）。"""
        try:
            client.flush(collection)
        except Exception as exc:  # noqa: BLE001 - flush 失败不影响写入（数据稍后可见）
            logger.debug("milvus_flush_skipped | collection=%s | error=%s", collection, exc)

    async def delete(self, collection: str, doc_id: str) -> None:
        client = self._get_client()
        milvus_name = _milvus_safe_collection(collection)
        if not client.has_collection(milvus_name):
            return
        client.delete(milvus_name, filter=f'id == "{doc_id}"')
        self._flush_quietly(client, milvus_name)

    async def delete_by_filter(
        self,
        collection: str,
        *,
        filter_expr: Optional[str] = None,
        metadata_filter: Optional[Dict[str, Any]] = None,
    ) -> int:
        """按过滤表达式批量删除（资料删除级联清理向量，表达式必传其一）。

        Returns:
            Milvus 删除接口不返回条数，恒返回 0（调用方不得依赖返回值）。
        """
        expr = filter_expr or (
            " and ".join(milvus_json_expr(k, v) for k, v in metadata_filter.items())
            if metadata_filter else None
        )
        if not expr:
            raise ValueError("delete_by_filter 需要 filter_expr 或 metadata_filter 之一")
        client = self._get_client()
        milvus_name = _milvus_safe_collection(collection)
        if not client.has_collection(milvus_name):
            return 0
        client.delete(milvus_name, filter=expr)
        self._flush_quietly(client, milvus_name)
        return 0


def _cosine(left: List[float], right: List[float]) -> float:
    dot = sum(a * b for a, b in zip(left, right))
    na = math.sqrt(sum(a * a for a in left)) or 1.0
    nb = math.sqrt(sum(b * b for b in right)) or 1.0
    return dot / (na * nb)


_store: Optional[VectorStore] = None


def _reset_store_cache() -> None:
    """重置进程内向量库单例（测试与配置热切换用）。"""
    global _store
    _store = None


def _try_milvus_store() -> Optional[VectorStore]:
    """尝试构建 Milvus 适配器（未安装/未配置/连接失败返回 None 走降级）。"""
    settings = get_settings()
    if not (settings.vector_db_url or settings.vector_db_type == "milvus"):
        return None
    try:
        candidate = MilvusVectorStore()
        if candidate.is_available():
            logger.info("vector_store_ready | mode=milvus | url=%s", settings.vector_db_url)
            return candidate
        logger.warning("vector_store_fallback_to_local | reason=milvus_unreachable")
    except ImportError:
        logger.warning("vector_store_fallback_to_local | reason=pymilvus_missing")
    except Exception:  # noqa: BLE001 - 连接失败等一律降级
        logger.warning("vector_store_fallback_to_local | reason=milvus_error")
    return None


def get_vector_store() -> VectorStore:
    """获取向量库实例（milvus/chroma 不可用时自动降级 local，不抛 50301）。

    - ``milvus``：显式指定 Milvus（连接失败降级 local）；
    - ``chroma``：显式指定 Chroma（未安装 chromadb 时降级 local）；
    - ``auto``：配置了 VECTOR_DB_URL 时优先 Milvus，否则 local；
    - ``local``：本地实现（现状行为）。
    """
    global _store
    if _store is not None:
        return _store
    settings = get_settings()
    if settings.vector_db_type == "milvus":
        _store = _try_milvus_store() or LocalVectorStore()
        if _store.mode == "local":
            logger.info("vector_store_ready | mode=local")
        return _store
    if settings.vector_db_type == "chroma":
        try:
            candidate: VectorStore = ChromaVectorStore()
            if candidate.is_available():
                _store = candidate
                logger.info("vector_store_ready | mode=chroma")
                return _store
        except ImportError:
            logger.warning("vector_store_fallback_to_local | reason=chromadb_missing")
    elif settings.vector_db_type == "auto":
        candidate = _try_milvus_store()
        if candidate is not None:
            _store = candidate
            return _store
    elif settings.vector_db_type not in ("local",):
        logger.warning("vector_store_unknown_type | type=%s", settings.vector_db_type)
    _store = LocalVectorStore()
    logger.info("vector_store_ready | mode=local")
    return _store


EmbeddingFn = Callable[[str], List[float]]
