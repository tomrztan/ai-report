# -*- coding: utf-8 -*-
"""对象存储轻封装（S3/MinIO 协议；资料上传 / 报告渲染产物 / 图表 / 数据集共用）。

模式（``STORAGE_BACKEND``）：
- ``local``（默认）：现状行为——所有读写落本地磁盘（DATA_DIR），行为与此前逐字节一致；
- ``minio``（正式配置口径）：**对象存储为唯一正式存储**——写入即上传，上传成功后本地
  副本按 ``MINIO_KEEP_LOCAL_CACHE`` 处置（false=默认，立即清理本地；true=保留写穿缓存）；
  读取时本地缺失自动从对象存储回源（``ensure_local``），解析/渲染/下载链路零改动。

对象键 = 相对 ``DATA_DIR`` 的规范化 POSIX 路径（``uploads/xxx``、``reports/xxx.pdf``），
数据库存量 file_path 无需迁移。对象存储不可用时按 ``MINIO_DEGRADE_ON_ERROR`` 放行
（默认仅告警，本地副本照常可用），绝不阻断主业务链路。
"""

from __future__ import annotations

import os

from app.config import get_settings
from app.utils.logging import get_logger

logger = get_logger(__name__)

_client = None  # Minio 实例缓存（进程内单例）
_bucket_ensured = False


def _norm_key(path: str) -> str:
    """任意形态的文件路径 → 对象键（相对 DATA_DIR 的 POSIX 路径）。

    兼容 ``./data/...`` / 反斜杠分隔（Windows） / 绝对路径等存量写法：
    - 可归一化到 DATA_DIR 内 → 取其相对布局（``uploads/xxx``、``reports/xxx.pdf``）；
    - 其余绝对路径 → 启发式取 ``<data_dir 末段>/`` 之后的相对布局；
    - 纯相对路径 → 原样保留（视为相对 DATA_DIR 布局）。
    """

    def _clean(value: str) -> str:
        value = (value or "").replace("\\", "/")
        while value.startswith("./"):
            value = value[2:]
        return value.strip("/")

    raw = _clean(path)
    if not raw:
        return ""
    base = _clean(get_settings().data_dir)
    if base and raw.lower().startswith(base.lower() + "/"):
        return raw[len(base) + 1:]
    marker = (base.rpartition("/")[2] or "data").lower()
    position = raw.lower().find(f"/{marker}/")
    if position >= 0:
        return raw[position + len(marker) + 2:]
    return raw


def _get_client():
    """获取 Minio 客户端（延迟导入；未配置/不可用返回 None）。"""
    global _client
    if _client is not None:
        return _client
    settings = get_settings()
    if settings.storage_backend != "minio" or not (
        settings.minio_endpoint and settings.minio_access_key and settings.minio_secret_key
    ):
        return None
    try:
        from minio import Minio  # 延迟导入：未安装 minio SDK 时不阻断启动

        _client = Minio(
            settings.minio_endpoint,
            access_key=settings.minio_access_key,
            secret_key=settings.minio_secret_key,
            secure=settings.minio_secure,
        )
        return _client
    except ImportError as exc:
        logger.warning("minio_sdk_missing | %s（对象存储退化为纯本地）", exc)
        return None
    except Exception as exc:  # noqa: BLE001 - 客户端构建失败按降级处理
        logger.warning("minio_client_init_failed | error=%s", exc)
        return None


def _ensure_bucket(client) -> bool:
    """目标桶不存在时创建（幂等；失败按降级策略处理）。"""
    global _bucket_ensured
    if _bucket_ensured:
        return True
    settings = get_settings()
    try:
        if not client.bucket_exists(settings.minio_bucket):
            client.make_bucket(settings.minio_bucket)
            logger.info("minio_bucket_created | bucket=%s", settings.minio_bucket)
        _bucket_ensured = True
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("minio_bucket_ensure_failed | bucket=%s | error=%s",
                       settings.minio_bucket, exc)
        return False


def _fput_degraded(client, key: str, local_path: str) -> bool:
    """上传单个文件（失败按 MINIO_DEGRADE_ON_ERROR 策略处理；返回是否上传成功）。"""
    settings = get_settings()
    try:
        client.fput_object(settings.minio_bucket, key, local_path)
        logger.debug("minio_object_uploaded | key=%s", key)
        return True
    except Exception as exc:  # noqa: BLE001
        if settings.minio_degrade_on_error:
            logger.warning("minio_upload_degraded | key=%s | error=%s", key, exc)
            return False
        raise


def _maybe_cleanup_local(local_path: str, uploaded: bool) -> None:
    """正式存储口径（MINIO_KEEP_LOCAL_CACHE=false）：上传成功后立即清理本地副本。

    清理失败仅告警（不影响主流程；下次读取走对象存储回源亦可）。
    """
    settings = get_settings()
    if not uploaded or settings.minio_keep_local_cache:
        return
    try:
        os.remove(local_path)
        logger.debug("minio_local_cache_removed | key=%s", _norm_key(local_path))
    except OSError as exc:
        logger.warning("minio_local_cache_remove_failed | path=%s | error=%s", local_path, exc)


def minio_enabled() -> bool:
    """对象存储是否启用（storage_backend=minio 且客户端可用）。"""
    return _get_client() is not None


def save_bytes(local_path: str, data: bytes) -> str:
    """写本地文件（现状行为）并在 minio 模式下同步上传对象存储。

    minio 模式上传成功后按 ``MINIO_KEEP_LOCAL_CACHE`` 处置本地副本（默认即清）。
    返回传入的 ``local_path``（调用方无需改动落库路径逻辑）。
    """
    os.makedirs(os.path.dirname(local_path) or ".", exist_ok=True)
    with open(local_path, "wb") as handle:
        handle.write(data)
    client = _get_client()
    uploaded = False
    if client is not None and _ensure_bucket(client):
        uploaded = _fput_degraded(client, _norm_key(local_path), local_path)
    _maybe_cleanup_local(local_path, uploaded)
    return local_path


def replicate(local_path: str) -> str:
    """把已生成的本地文件（渲染器/图表等直接落盘的产物）上传对象存储。

    minio 模式上传成功后按 ``MINIO_KEEP_LOCAL_CACHE`` 处置本地副本（默认即清）。
    """
    client = _get_client()
    if client is not None and os.path.exists(local_path) and _ensure_bucket(client):
        uploaded = _fput_degraded(client, _norm_key(local_path), local_path)
        _maybe_cleanup_local(local_path, uploaded)
    return local_path


def ensure_local(local_path: str) -> str:
    """读取前确保本地存在：minio 模式下本地缺失时从对象存储回源。

    返回本地路径（不存在且回源失败时原样返回，由调用方既有 404 逻辑兜底）。
    """
    if os.path.exists(local_path):
        return local_path
    client = _get_client()
    if client is None or not _ensure_bucket(client):
        return local_path
    key = _norm_key(local_path)
    settings = get_settings()
    try:
        os.makedirs(os.path.dirname(local_path) or ".", exist_ok=True)
        client.fget_object(settings.minio_bucket, key, local_path)
        logger.info("minio_object_restored | key=%s", key)
    except Exception as exc:  # noqa: BLE001 - 回源失败走调用方 404/错误分支
        logger.warning("minio_restore_failed | key=%s | error=%s", key, exc)
    return local_path


def delete_object(local_path: str) -> None:
    """删除对象（minio 模式；本地文件由调用方按需自行删除，此处不删缓存副本）。"""
    client = _get_client()
    if client is None:
        return
    settings = get_settings()
    try:
        client.remove_object(settings.minio_bucket, _norm_key(local_path))
    except Exception as exc:  # noqa: BLE001
        logger.warning("minio_delete_failed | key=%s | error=%s", _norm_key(local_path), exc)


def reset_state() -> None:
    """重置进程内缓存（测试用）。"""
    global _client, _bucket_ensured
    _client = None
    _bucket_ensured = False
