# -*- coding: utf-8 -*-
"""多格式导出渲染（RO-02）：docx（python-docx）/ xlsx（openpyxl）。

强制约束：docx/xlsx 与 PDF **共用同一内容管线**（章节顺序、字段名称/顺序/类型、
表格列头与行结构 100% 与模板一致；空字段保留占位、表格行数按实际数据动态生成）。
渲染依赖缺失时抛出 :class:`ExportUnavailableError`（50302）并说明缺失依赖，不中断服务。
"""

from __future__ import annotations

import asyncio
import os
from typing import Any, Optional

from app.core.errors import ExportUnavailableError
from app.core.pdf_renderer import html_escape
from app.utils.logging import get_logger

logger = get_logger(__name__)

DOCX_RENDERER = "python-docx"
XLSX_RENDERER = "openpyxl"

PLACEHOLDER_TEXT = "（待补充）"


def require_dependencies(*, docx: bool = False, xlsx: bool = False) -> None:
    """导出依赖检查（缺失抛 50302，说明缺失项与安装命令）。"""
    missing: list[str] = []
    if docx:
        try:
            import docx  # noqa: F401
        except ImportError:
            missing.append("python-docx")
    if xlsx:
        try:
            import openpyxl  # noqa: F401
        except ImportError:
            missing.append("openpyxl")
    if missing:
        raise ExportUnavailableError(
            f"导出依赖缺失：{'、'.join(missing)}（请执行 pip install {' '.join(missing)}）",
            data={"missing": missing},
        )


def normalize_sections(filled_data: dict[str, Any]) -> list[dict[str, Any]]:
    """抽取填充结果的章节结构（字段顺序、表格列头/行保持模板一致）。"""
    sections = (filled_data or {}).get("sections") or []
    normalized: list[dict[str, Any]] = []
    for section in sections:
        fields = section.get("fields") or {}
        table = section.get("table")
        normalized.append({
            "key": section.get("key") or "",
            "title": section.get("title") or section.get("key") or "",
            "fields": [(str(key), "" if value in (None, "") else str(value)) for key, value in fields.items()],
            "table": table if isinstance(table, dict) else None,
        })
    return normalized


def render_report_html(
    *,
    title: str,
    report_type: str,
    task_no: Optional[str],
    client_name: Optional[str],
    filled_data: dict[str, Any],
    compliance: dict[str, Any],
    chart_images: Optional[list[dict[str, Any]]] = None,
) -> str:
    """内容管线共用的 HTML 视图（PDF 使用；docx/xlsx 由 :func:`normalize_sections` 共享同源数据）。"""
    sections_html: list[str] = []
    for section in normalize_sections(filled_data):
        parts = [f"<h2>{html_escape(section['title'])}</h2>"]
        if section["fields"]:
            rows = "".join(
                f"<tr><th>{html_escape(key)}</th><td>{html_escape(value or PLACEHOLDER_TEXT)}</td></tr>"
                for key, value in section["fields"]
            )
            parts.append(f"<table>{rows}</table>")
        table = section["table"]
        if table:
            headers = "".join(
                f"<th>{html_escape(col.get('label') or col.get('key'))}</th>"
                for col in table.get("columns", [])
            )
            body = ""
            for row in table.get("rows", []):
                cells = "".join(
                    f"<td>{html_escape(row.get(col.get('key')) or PLACEHOLDER_TEXT)}</td>"
                    for col in table.get("columns", [])
                )
                body += f"<tr>{cells}</tr>"
            parts.append(f"<table><thead><tr>{headers}</tr></thead><tbody>{body}</tbody></table>")
        sections_html.append("".join(parts))

    issues = [
        issue
        for check in (compliance or {}).get("checks", [])
        for issue in check.get("issues", [])
        if issue.get("severity") == "error"
    ]
    compliance_html = ""
    if issues:
        items = "".join(f"<li>{html_escape(issue['message'])}</li>" for issue in issues)
        compliance_html = f"<h2>合规提示</h2><ul>{items}</ul>"

    charts_html = ""
    for image in chart_images or []:
        charts_html += (
            f"<h3>{html_escape(image.get('title') or '图表')}</h3>"
            f"<img src='file://{image.get('image_path')}' style='width:620px'/>"
        )

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>{html_escape(title)}</title></head>
<body>
<h1>{html_escape(title)}</h1>
<p style="text-align:center">任务编号：{html_escape(task_no or '—')}　|　用人单位：{html_escape(client_name or '—')}　|　报告类型：{html_escape(report_type)}</p>
{''.join(sections_html)}
{charts_html}
{compliance_html}
</body></html>"""


# ---------------------------------------------------------------- docx
def render_report_to_docx(
    *,
    title: str,
    report_type: str,
    task_no: Optional[str],
    client_name: Optional[str],
    filled_data: dict[str, Any],
    compliance: dict[str, Any],
    output_path: str,
    chart_images: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """渲染为 .docx（章节/字段/表格结构与模板一致；渲染在线程池中调用）。"""
    require_dependencies(docx=True)
    import docx
    from docx.shared import Inches

    document = docx.Document()
    document.add_heading(title or "职业卫生检测报告", level=0)
    document.add_paragraph(
        f"任务编号：{task_no or '—'}    用人单位：{client_name or '—'}    报告类型：{report_type}"
    )

    for section in normalize_sections(filled_data):
        document.add_heading(section["title"] or section["key"], level=1)
        if section["fields"]:
            table = document.add_table(rows=1, cols=2)
            table.style = "Table Grid"
            header = table.rows[0].cells
            header[0].text, header[1].text = "字段", "内容"
            for key, value in section["fields"]:
                cells = table.add_row().cells
                cells[0].text = key
                cells[1].text = value or PLACEHOLDER_TEXT
        table_def = section["table"]
        if table_def:
            columns = table_def.get("columns", [])
            rows = table_def.get("rows", [])
            grid = document.add_table(rows=1, cols=max(len(columns), 1))
            grid.style = "Table Grid"
            for index, column in enumerate(columns):
                grid.rows[0].cells[index].text = str(column.get("label") or column.get("key") or "")
            for row in rows:
                cells = grid.add_row().cells
                for index, column in enumerate(columns):
                    value = row.get(column.get("key")) if isinstance(row, dict) else None
                    cells[index].text = str(value) if value not in (None, "") else PLACEHOLDER_TEXT

    for image in chart_images or []:
        if not image.get("image_path") or not os.path.exists(image["image_path"]):
            continue
        document.add_picture(image["image_path"], width=Inches(6.0))
        document.add_paragraph(str(image.get("title") or "图表"))

    issues = [
        issue
        for check in (compliance or {}).get("checks", [])
        for issue in check.get("issues", [])
    ]
    if issues:
        document.add_heading("合规提示", level=1)
        for issue in issues:
            document.add_paragraph(
                f"[{issue.get('severity', 'error')}] {issue.get('message', '')}", style="List Bullet"
            )

    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    document.save(output_path)
    logger.info("docx_rendered | path=%s", output_path)
    return {"file_path": output_path, "file_size": os.path.getsize(output_path), "renderer": DOCX_RENDERER}


# ---------------------------------------------------------------- xlsx
def render_report_to_xlsx(
    *,
    title: str,
    report_type: str,
    task_no: Optional[str],
    client_name: Optional[str],
    filled_data: dict[str, Any],
    compliance: dict[str, Any],
    output_path: str,
) -> dict[str, Any]:
    """渲染为 .xlsx（概览表 + 每个表格章节一个工作表，列头与模板一致）。"""
    require_dependencies(xlsx=True)
    from openpyxl import Workbook
    from openpyxl.styles import Font

    workbook = Workbook()
    bold = Font(bold=True)

    overview = workbook.active
    overview.title = "报告概览"[:31]
    overview.append(["项目", "内容"])
    overview["A1"].font = bold
    overview["B1"].font = bold
    for key, value in (
        ("报告标题", title),
        ("报告类型", report_type),
        ("任务编号", task_no or "—"),
        ("用人单位", client_name or "—"),
    ):
        overview.append([key, value])

    for section in normalize_sections(filled_data):
        sheet = workbook.create_sheet(_sheet_name(section["title"] or section["key"], workbook))
        if section["fields"]:
            sheet.append(["字段", "内容"])
            sheet["A1"].font = bold
            sheet["B1"].font = bold
            for key, value in section["fields"]:
                sheet.append([key, value or PLACEHOLDER_TEXT])
        table_def = section["table"]
        if table_def:
            start = sheet.max_row + 2
            columns = table_def.get("columns", [])
            sheet.cell(row=start, column=1, value=str(section["title"])).font = bold
            header_row = start + 1
            for index, column in enumerate(columns, start=1):
                cell = sheet.cell(row=header_row, column=index,
                                  value=str(column.get("label") or column.get("key") or ""))
                cell.font = bold
            for offset, row in enumerate(table_def.get("rows", []), start=1):
                for index, column in enumerate(columns, start=1):
                    value = row.get(column.get("key")) if isinstance(row, dict) else None
                    sheet.cell(row=header_row + offset, column=index,
                               value="" if value in (None, "") else str(value))

    checks_sheet = workbook.create_sheet("合规检查"[:31])
    checks_sheet.append(["检查类型", "结论", "问题数", "问题明细"])
    for cell in checks_sheet[1]:
        cell.font = bold
    for check in (compliance or {}).get("checks", []):
        checks_sheet.append([
            str(check.get("check_type")),
            "通过" if check.get("passed") else "不通过",
            len(check.get("issues", []) or []),
            "; ".join(str(issue.get("message")) for issue in check.get("issues", []) or []) or "—",
        ])

    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    workbook.save(output_path)
    logger.info("xlsx_rendered | path=%s", output_path)
    return {"file_path": output_path, "file_size": os.path.getsize(output_path), "renderer": XLSX_RENDERER}


def _sheet_name(raw: str, workbook: Any) -> str:
    """工作表名：≤31 字符且不与既有表重名。"""
    base = raw.replace("/", "-").replace("\\", "-").replace("*", "")[:28] or "表格"
    name, index = base, 1
    while name in workbook.sheetnames:
        name = f"{base[:26]}_{index}"
        index += 1
    return name


async def render_async(func: Any, **kwargs: Any) -> dict[str, Any]:
    """把同步渲染调用放入线程池（docx/xlsx 均为阻塞 IO，避免阻塞事件循环）。"""
    return await asyncio.to_thread(func, **kwargs)
