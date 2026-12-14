"""国标原表工作簿 → PDF（原表布局保真）。

C8 ``format=pdf`` 对 ``render_mode=xlsx_placeholder`` 模板自动升级为「原格式 PDF」：
先由 :func:`xlsx_template_renderer.render_filled_xlsx` 按占位符回写产出原格式工作簿，
再把工作簿网格（含合并单元格、列宽）转为 HTML 表格，走既有 ``render_html_to_pdf``
渲染链（WeasyPrint → Edge/Chrome headless → minimal 降级）——布局与国标原表一致，
仅产物文件格式为 PDF。
"""

from __future__ import annotations

import datetime
from typing import Any, Optional

from openpyxl.utils import get_column_letter

from app.utils.logging import get_logger

logger = get_logger(__name__)

#: 默认列宽（字符，Excel 默认 8.43）
_DEFAULT_COL_WIDTH_CHARS = 8.43
#: 字符宽 → 像素近似换算（Excel 标准字体口径）
_CHARS_TO_PX = 7

_WORKBOOK_CSS = """
@page { size: A4 landscape; margin: 10mm; }
body { margin: 0; font-family: 'SimSun', 'Noto Serif CJK SC', 'Noto Sans CJK SC', serif; }
table {
  border-collapse: collapse;
  table-layout: fixed;
  width: 100%;
  page-break-after: always;
}
table:last-child { page-break-after: auto; }
td {
  border: 1px solid #000;
  padding: 3px 5px;
  font-size: 11px;
  line-height: 1.4;
  vertical-align: top;
  word-break: break-all;
  white-space: pre-wrap;
}
"""


def _cell_text(value: Any) -> str:
    """单元格值 → 文本（空值/公式缓存值/日期统一转字符串，None 归空串）。"""
    if value is None:
        return ""
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat(sep=" ", timespec="seconds") if isinstance(value, datetime.datetime) else value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _used_bounds(ws: Any) -> tuple[int, int]:
    """实际使用边界（裁掉尾部全空行/列，避免渲染大片空白页）。"""
    max_row = 0
    max_col = 0
    for row in ws.iter_rows():
        for cell in row:
            if cell.value is not None and str(cell.value).strip():
                if cell.row > max_row:
                    max_row = cell.row
                if cell.column > max_col:
                    max_col = cell.column
    for rng in ws.merged_cells.ranges:
        max_row = max(max_row, rng.max_row)
        max_col = max(max_col, rng.max_col)
    return max_row, max_col


def _column_width_px(ws: Any, col: int) -> int:
    """列宽（像素）：读列维度定义，缺失用 Excel 默认宽。"""
    dim = ws.column_dimensions.get(get_column_letter(col))
    width = getattr(dim, "width", None) if dim is not None else None
    if not width or width <= 0:
        width = _DEFAULT_COL_WIDTH_CHARS
    return max(int(width * _CHARS_TO_PX), 20)


def _sheet_to_html(ws: Any) -> str:
    """单工作表 → HTML 表格（合并单元格转 rowspan/colspan，被覆盖格不输出）。"""
    max_row, max_col = _used_bounds(ws)

    # 合并区：锚点格带 span，覆盖格跳过
    anchors: dict[tuple[int, int], tuple[int, int]] = {}
    covered: set[tuple[int, int]] = set()
    for rng in ws.merged_cells.ranges:
        anchor = (rng.min_row, rng.min_col)
        anchors[anchor] = (rng.max_row - rng.min_row + 1, rng.max_col - rng.min_col + 1)
        for r in range(rng.min_row, rng.max_row + 1):
            for c in range(rng.min_col, rng.max_col + 1):
                if (r, c) != anchor:
                    covered.add((r, c))

    col_pcts = []
    width_sum = sum(_column_width_px(ws, c) for c in range(1, max_col + 1))
    for c in range(1, max_col + 1):
        col_pcts.append(_column_width_px(ws, c) / width_sum * 100)

    cols_html = "".join(f'<col style="width:{pct:.2f}%" />' for pct in col_pcts)
    body_rows: list[str] = []
    for r in range(1, max_row + 1):
        cells_html: list[str] = []
        for c in range(1, max_col + 1):
            if (r, c) in covered:
                continue
            span = ""
            if (r, c) in anchors:
                rowspan, colspan = anchors[(r, c)]
                if rowspan > 1:
                    span += f' rowspan="{rowspan}"'
                if colspan > 1:
                    span += f' colspan="{colspan}"'
            text = _cell_text(ws.cell(row=r, column=c).value)
            cells_html.append(f"<td{span}>{text}</td>")
        body_rows.append(f"<tr>{''.join(cells_html)}</tr>")
    return f"<table>{cols_html}{''.join(body_rows)}</table>"


def render_xlsx_to_pdf(xlsx_path: str, output_path: str, title: str = "表单") -> dict[str, Any]:
    """原格式工作簿 → PDF（多工作表逐页，合并单元格/列宽保真）。

    Args:
        xlsx_path: 已回填的 xlsx 文件路径（``render_filled_xlsx`` 产物）。
        output_path: PDF 输出路径。
        title: 文档标题（PDF 元数据）。

    Returns:
        ``{"file_path", "renderer"}``（与既有渲染器返回口径一致）。
    """
    # 延迟导入：pdf_renderer 引入 WeasyPrint 等重依赖，避免模块加载即拉起
    from app.core.pdf_renderer import html_escape, render_html_to_pdf

    import openpyxl

    workbook = openpyxl.load_workbook(xlsx_path, data_only=True)
    sheets_html = "".join(_sheet_to_html(ws) for ws in workbook.worksheets)
    html = (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<title>{html_escape(title)}</title>"
        f"<style>{_WORKBOOK_CSS}</style></head>"
        f"<body>{sheets_html}</body></html>"
    )
    rendered = render_html_to_pdf(html, output_path, title)
    logger.info(
        "xlsx_to_pdf_rendered | path=%s | renderer=%s | sheets=%d",
        output_path, rendered.get("renderer"), len(workbook.worksheets),
    )
    return {"file_path": output_path, "renderer": f"xlsx_{rendered.get('renderer')}"}


def original_format_pdf_eligible(schema: Optional[dict[str, Any]]) -> bool:
    """模板 Schema 是否具备原格式渲染条件（render_mode=xlsx_placeholder + source_xlsx）。"""
    return bool(schema) and schema.get("render_mode") == "xlsx_placeholder" and bool(schema.get("source_xlsx"))
