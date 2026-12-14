# -*- coding: utf-8 -*-
"""PDF 渲染（RO-01）。

- 首选 WeasyPrint（HTML → PDF，保真还原模板结构），支持 Windows 中文字体配置：
  ``PDF_FONT_FILES=C:/Windows/Fonts/msyh.ttc,C:/Windows/Fonts/simhei.ttf`` 与
  ``PDF_FONT_FAMILY=Microsoft YaHei``；
- WeasyPrint 缺 GTK 运行库（Windows 常见）时降级为 **Edge/Chrome headless 打印**
  （浏览器内核渲染，中文与表格保真，Windows/macOS 桌面机普遍可用）；
- 仍不可用时降级为内置纯 Python PDF 写入器（无第三方依赖）：
  保留章节/字段/表格结构，中文文本降级为 ``?`` 占位（写入 ``renderer=fallback`` 标记）。
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
from typing import Any, Optional

from app.config import get_settings
from app.utils.logging import get_logger, log_calls

logger = get_logger(__name__)

_CJK_PATTERN = re.compile(r"[一-鿿]")

#: 浏览器可执行文件探测顺序（headless 打印 PDF；Windows/Linux/macOS 常见安装位置）
_BROWSER_CANDIDATES: tuple[str, ...] = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/usr/bin/google-chrome",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
)


class PdfRenderError(Exception):
    """PDF 渲染失败。"""


def build_base_css() -> str:
    """构造包含中文字体注册的基础 CSS（Windows 字体兼容）。"""
    settings = get_settings()
    css_parts = [
        "@page { size: A4; margin: 20mm 15mm; }",
        "body { font-family: '%s', 'SimHei', 'SimSun', sans-serif; font-size: 10.5pt; }" % settings.pdf_font_family,
        "table { width: 100%; border-collapse: collapse; }",
        "th, td { border: 1px solid #333; padding: 4px 6px; font-size: 9.5pt; }",
        "h1 { font-size: 18pt; text-align: center; }",
        "h2 { font-size: 13pt; margin-top: 14px; }",
    ]
    for font_path in settings.pdf_font_file_list:
        if not os.path.exists(font_path):
            logger.warning("pdf_font_not_found | path=%s", font_path)
            continue
        family = os.path.splitext(os.path.basename(font_path))[0]
        css_parts.insert(0, "@font-face { font-family: '%s'; src: url('file://%s'); }" % (family, font_path))
    return "\n".join(css_parts)


def render_html_to_pdf(html: str, output_path: str, title: str = "报告") -> dict[str, Any]:
    """渲染 HTML 为 PDF，返回 ``{file_path, file_size, renderer}``。"""
    settings = get_settings()
    renderer = settings.pdf_renderer
    if renderer in ("auto", "weasyprint"):
        try:
            return _render_with_weasyprint(html, output_path)
        except ImportError:
            if renderer == "weasyprint":
                raise PdfRenderError("WeasyPrint 未安装，且已显式指定 PDF_RENDERER=weasyprint")
            logger.warning("pdf_renderer_fallback | reason=weasyprint_missing")
        except Exception as exc:  # noqa: BLE001 - 渲染失败降级或抛错
            if renderer == "weasyprint":
                raise PdfRenderError(f"WeasyPrint 渲染失败：{exc}") from exc
            logger.warning("pdf_renderer_fallback | reason=%s", exc)
        # WeasyPrint 失败（Windows 缺 GTK 运行库为最常见原因）→ 浏览器 headless 打印。
        # 仅 auto 模式自动尝试（browser 不可用时继续走 minimal，不中断下载链路）。
        try:
            return _render_with_browser(html, output_path)
        except Exception as exc:  # noqa: BLE001 - 浏览器打印不可用则继续 minimal
            logger.warning("pdf_browser_print_failed | reason=%s", exc)
    return _render_minimal_pdf(html, output_path, title)


def _find_browser_executable() -> Optional[str]:
    """探测可用的浏览器可执行文件（Edge/Chrome/Chromium）。"""
    for candidate in _BROWSER_CANDIDATES:
        if os.path.isfile(candidate):
            return candidate
    for name in ("msedge", "chrome", "chromium", "chromium-browser", "google-chrome"):
        located = shutil.which(name)
        if located:
            return located
    return None


def _render_with_browser(html: str, output_path: str) -> dict[str, Any]:
    """Edge/Chrome headless 打印 PDF（浏览器内核渲染，中文/表格保真，零 Python 依赖）。"""
    executable = _find_browser_executable()
    if not executable:
        raise RuntimeError("未找到可用的 Edge/Chrome/Chromium")
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".html", encoding="utf-8", delete=False) as handle:
        handle.write(html)
        html_path = handle.name
    try:
        command = [
            executable,
            "--headless=new" if "msedge" in os.path.basename(executable).lower() or "chrome" in os.path.basename(executable).lower() else "--headless",
            "--disable-gpu",
            "--no-pdf-header-footer",
            "--run-all-compositor-stages-before-draw",
            f"--print-to-pdf={os.path.abspath(output_path)}",
            "--virtual-time-budget=5000",
            "file:///" + html_path.replace("\\", "/").lstrip("/"),
        ]
        completed = subprocess.run(
            command, capture_output=True, timeout=60,
            creationflags=(subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0),
        )
        deadline = time.time() + 10
        while not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
            if time.time() > deadline:
                raise RuntimeError(
                    f"浏览器打印超时（exit={completed.returncode}）"
                    f" stderr={completed.stderr.decode('utf-8', 'ignore')[:200]}"
                )
            time.sleep(0.3)
    finally:
        try:
            os.remove(html_path)
        except OSError:
            pass
    logger.info("pdf_rendered_by_browser | path=%s | browser=%s", output_path,
                os.path.basename(executable))
    return {
        "file_path": output_path,
        "file_size": os.path.getsize(output_path),
        "renderer": "browser",
    }


def _render_with_weasyprint(html: str, output_path: str) -> dict[str, Any]:
    """WeasyPrint 渲染（含中文字体注册）。"""
    from weasyprint import CSS, HTML  # 延迟导入

    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    document = HTML(string=html, base_url=os.getcwd())
    document.write_pdf(output_path, stylesheets=[CSS(string=build_base_css())])
    logger.info("pdf_rendered_by_weasyprint | path=%s", output_path)
    return {
        "file_path": output_path,
        "file_size": os.path.getsize(output_path),
        "renderer": "weasyprint",
    }


def _render_minimal_pdf(html: str, output_path: str, title: str) -> dict[str, Any]:
    """内置纯 Python PDF 写入器（降级路径，保留文本结构与表格行）。"""
    lines = _html_to_text_lines(html)
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    content = _build_pdf_document(lines, title)
    with open(output_path, "wb") as handle:
        handle.write(content)
    logger.info("pdf_rendered_by_fallback | path=%s | lines=%d", output_path, len(lines))
    return {
        "file_path": output_path,
        "file_size": os.path.getsize(output_path),
        "renderer": "fallback",
    }


def _html_to_text_lines(html: str) -> list[str]:
    """极简 HTML → 文本行（保留标题/表格分隔，供降级 PDF 使用）。"""
    text = re.sub(r"<br\s*/?>", "\n", html, flags=re.IGNORECASE)
    text = re.sub(r"</(p|div|tr|h1|h2|h3|li)>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</(td|th)>", " | ", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    lines = [line.strip() for line in text.splitlines()]
    return [line for line in lines if line]


def _build_pdf_document(lines: list[str], title: str) -> bytes:
    """生成合法的单字体 PDF（Helvetica/WinAnsi，非拉丁字符降级为 ``?``）。"""
    def sanitize(value: str) -> str:
        return _CJK_PATTERN.sub("?", value.encode("latin-1", "replace").decode("latin-1"))

    page_height, page_width = 842, 595
    margin, line_height, font_size = 48, 14, 10
    lines_per_page = max(1, (page_height - 2 * margin) // line_height)
    pages = [lines[i:i + lines_per_page] for i in range(0, len(lines), lines_per_page)] or [[]]

    stream_parts: list[str] = []
    for page_no, page_lines in enumerate(pages):
        stream_parts.append(f"BT /F1 {font_size} Tf {margin} {page_height - margin} Td")
        for index, line in enumerate(page_lines):
            stream_parts.append(f"{sanitize(line)[:100]} Tj T*")
        stream_parts.append("ET")
        stream_parts.append(f"BT /F1 8 Tf {page_width // 2 - 30} {margin - 20} Td "
                            f"({title[:40]} - {page_no + 1}) Tj ET")
    content_stream = "\n".join(stream_parts).encode("latin-1", "replace")

    objects: list[bytes] = []
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{4 + 2 * index} 0 R" for index in range(len(pages)))
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode("latin-1"))
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    for index in range(len(pages)):
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {page_width} {page_height}] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * index} 0 R >>".encode("latin-1")
        )
        objects.append(b"<< /Length " + str(len(content_stream)).encode() + b" >>\nstream\n"
                       + content_stream + b"\nendstream")

    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf += f"{index} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref_offset = len(pdf)
    pdf += f"xref\n0 {len(objects) + 1}\n".encode()
    pdf += b"0000000000 65535 f \n"
    for offset in offsets[1:]:
        pdf += f"{offset:010d} 00000 n \n".encode()
    pdf += (f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n").encode()
    return bytes(pdf)


def html_escape(value: Any) -> str:
    """HTML 转义（模板渲染用，防注入）。"""
    text = "" if value is None else str(value)
    return (
        text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        .replace('"', "&quot;").replace("'", "&#39;")
    )


def get_renderer_status() -> dict[str, Optional[str]]:
    """返回当前 PDF 渲染器可用状态（/health 使用）。"""
    settings = get_settings()
    if settings.pdf_renderer == "minimal":
        return {"pdf_renderer": "fallback"}
    try:
        import weasyprint  # noqa: F401
        return {"pdf_renderer": "weasyprint"}
    except ImportError:
        return {"pdf_renderer": "fallback"}
