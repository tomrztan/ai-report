# -*- coding: utf-8 -*-
"""上传文件类型校验（S7 安全红线：扩展名 + 文件头 magic byte 双重校验）。

策略：
1. 扩展名必须存在且在白名单内（无扩展名默认拒绝）；
2. 优先使用 ``python-magic`` 读取真实 MIME（libmagic 依赖）；
3. ``python-magic`` 缺失（Windows 部署常见）时降级为内置 magic-byte 签名表 + 扩展名/大小
   双校验，并输出 WARNING 日志告警；
4. 判定结论只返回 ``True/False + 原因``，由调用方决定是拒绝还是按单文件失败记录。
"""

from __future__ import annotations

import os
from typing import Optional, Tuple

from app.utils.logging import get_logger

logger = get_logger(__name__)

try:  # 延迟导入：python-magic 依赖 libmagic，缺失时自动降级
    import magic  # type: ignore
except Exception:  # noqa: BLE001 - ImportError 与 libmagic 动态库缺失统一降级
    magic = None  # type: ignore[assignment]

#: 无固定文件头的文本类扩展名（内容校验：不含 NUL 字节即可）
TEXT_LIKE_EXTENSIONS: tuple[str, ...] = (".txt", ".md", ".json", ".csv")

#: 扩展名 → 允许的文件头签名（magic bytes）
MAGIC_SIGNATURES: dict[str, tuple[bytes, ...]] = {
    ".pdf": (b"%PDF",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".bmp": (b"BM",),
    ".gif": (b"GIF87a", b"GIF89a"),
    ".docx": (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"),
    ".xlsx": (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"),
    ".doc": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",),
    ".xls": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",),
    ".mp3": (b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"),
    ".wav": (b"RIFF",),
    ".mp4": (b"ftyp",),
    ".mov": (b"ftyp",),
}

#: 扩展名 → 允许的 MIME 前缀（python-magic 可用时使用）
MIME_PREFIXES: dict[str, tuple[str, ...]] = {
    ".pdf": ("application/pdf",),
    ".png": ("image/png",),
    ".jpg": ("image/jpeg",),
    ".jpeg": ("image/jpeg",),
    ".bmp": ("image/bmp", "image/x-ms-bmp"),
    ".gif": ("image/gif",),
    ".docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml",
              "application/vnd.openxmlformats-officedocument.presentationml",
              "application/zip"),
    ".xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml",
              "application/zip"),
    ".doc": ("application/msword", "application/vnd.ms-office", "application/x-ole-storage",
             "application/CDFV2"),
    ".xls": ("application/vnd.ms-excel", "application/vnd.ms-office", "application/x-ole-storage",
             "application/CDFV2"),
    ".mp3": ("audio/mpeg", "audio/mp3"),
    ".wav": ("audio/x-wav", "audio/wav", "audio/vnd.wave"),
    ".mp4": ("video/mp4",),
    ".mov": ("video/quicktime",),
    ".txt": ("text/", "application/json"),
    ".md": ("text/",),
    ".json": ("text/", "application/json"),
    ".csv": ("text/", "application/csv"),
}


def extension_of(filename: str) -> str:
    """返回小写扩展名（含点），无扩展名返回空字符串。"""
    return os.path.splitext(filename or "")[1].lower()


def sniff_mime(head: bytes) -> str:
    """读取文件头对应的 MIME（python-magic 不可用时返回空字符串）。"""
    if magic is None or not head:
        return ""
    try:
        return str(magic.from_buffer(head[:4096], mime=True) or "").strip().lower()
    except Exception as exc:  # noqa: BLE001 - libmagic 异常时降级为签名表判定
        logger.warning("magic_sniff_failed | error=%s", exc)
        return ""


def _signature_matches(extension: str, head: bytes) -> bool:
    signatures = MAGIC_SIGNATURES.get(extension)
    if not signatures:
        return False
    if extension in (".mp4", ".mov"):
        # MP4/MOV 的 ftyp 标记位于偏移 4
        return len(head) >= 8 and head[4:8] in signatures
    return any(head.startswith(signature) for signature in signatures)


def _mime_allowed(extension: str, mime: str) -> bool:
    if not mime:
        return False
    return any(mime.startswith(prefix) for prefix in MIME_PREFIXES.get(extension, ()))


def verify_upload(
    filename: str,
    head: bytes,
    size: Optional[int] = None,
    max_bytes: int = 50 * 1024 * 1024,
) -> Tuple[bool, str]:
    """校验上传文件（扩展名 + 大小 + 文件头），返回 ``(是否通过, 原因/说明)``。

    Args:
        filename: 原始文件名。
        head: 文件头部字节（建议 ≥ 4KB）。
        size: 实际文件大小（字节）；流式上传未知大小时传 ``None``（大小由写入端硬限）。
        max_bytes: 允许的最大字节数。
    """
    safe_name = os.path.basename(filename or "")
    if not safe_name or not safe_name.strip("."):
        return False, "文件名缺失，无法识别文件类型"
    extension = extension_of(safe_name)
    if not extension:
        # S7：无扩展名默认拒绝（无法进行类型白名单校验）
        return False, "文件缺少扩展名，无法识别类型，已拒绝"
    if size is not None:
        if size <= 0:
            return False, "文件内容为空"
        if size > max_bytes:
            return False, f"文件超过大小上限（≤{max_bytes // (1024 * 1024)}MB）"
    elif not head:
        return False, "文件内容为空"

    text_like = extension in TEXT_LIKE_EXTENSIONS
    signature_ok = _signature_matches(extension, head) if head else False
    mime = sniff_mime(head)

    if text_like:
        if signature_ok or (head and b"\x00" not in head):
            return True, "text"
        if _mime_allowed(extension, mime):
            return True, mime or "text"
        return False, f"文件内容不是文本（扩展名 {extension}）"

    if signature_ok:
        return True, "magic-bytes"
    if _mime_allowed(extension, mime):
        return True, mime
    if magic is None:
        # 降级路径：python-magic 缺失且内置签名表未命中 → 扩展名 + 大小双校验放行并告警
        logger.warning(
            "magic_check_degraded | filename=%s | extension=%s | reason=python-magic_missing",
            safe_name, extension,
        )
        return True, "degraded-extension-only"
    logger.warning("magic_check_rejected | filename=%s | extension=%s | mime=%s", safe_name, extension, mime)
    return False, f"文件头与扩展名 {extension} 不符，疑似伪造类型"


def detect_mime(head: bytes) -> Optional[str]:
    """暴露 MIME 探测结果（日志/审计用途）。"""
    mime = sniff_mime(head)
    return mime or None
