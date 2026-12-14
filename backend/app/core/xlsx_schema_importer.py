# -*- coding: utf-8 -*-
"""通用 xlsx 模板 Schema 导入解析器（RT-02 增强，GBZ 331-2024 典型表单适配）。

从国标/自定义 xlsx 模板自动生成**可精准填报**的 schema_json：

- 占位符：单元格文本为 ``[[N]]`` 或 ``[N]``（整格）→ 字段/表格列，携带 ``placeholder_id``
  （与 ``xlsx_template_renderer`` 的原格式回写对接）；
- 布局三类（可混合，如 D.1）：
  * 动态表格：连续表头行（可两级，父表头为合并单元格）+ 全占位数据行 → ``table`` section，
    列 label 取**末级表头**（沿列向上取最近非占位文本），多级标记（「类型 a」尾字母）剥离；
  * 固定行表单：占位行内含固定文本列（如 C.30 的 A 列「职业病防护设施」…）→ 行内按文本格
    切分区段，每个占位格生成标量字段，label = 「行头·列头」组合；
  * 标量键值：``label：[[N]]``（同格前缀）或「label 格 | 占位格」→ 标量字段（label 去冒号）；
- 区段标题（「一、用人单位情况」等中文序号行）→ section 边界；脚注行（``a ``/``注：``/``*``
  开头）→ 顶层 ``footnotes``；
- 字段 key：label（含同义词）语义命中 → 语义 key；否则 ``p{placeholder_id}``；
- 字段 type：按 label 关键词推断（数量/人数/流量 → integer、金额/经费 → number、日期 → date，
  「类型」结尾为枚举语义回退 string）。

输出 schema 顶层携带 ``render_mode="xlsx_placeholder"`` 与 ``source_xlsx``，使 C8 下载
自动走原格式渲染（表头/字段布局与模板一致）。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from app.core.template_engine import FIELD_SYNONYMS
from app.utils.logging import get_logger

logger = get_logger(__name__)

#: 整格占位符：[[N]]（国标附录 C/D 主流）与 [N]（部分表如 C.30）
_PLACEHOLDER_BRACKETS = re.compile(r"\[\[(\d+)\]\]|\[(\d+)\]")
#: 区段标题行（「一、…」中文序号，D.1 等混合布局的 section 边界）
_SECTION_RE = re.compile(r"^[一二三四五六七八九十]{1,3}、\S{2,60}$")
#: 脚注行（a/b/c 标记说明、注：、* 开头）
_FOOTNOTE_RE = re.compile(r"^(?:[a-e]\s|注[：:]|\*|备注[：:])")
#: label 尾部的脚注字母标记（「类型a」→「类型」）
_LABEL_MARKER = re.compile(r"[a-e]$")
#: label 关键词 → 字段类型（顺序即优先级）
_TYPE_KEYWORDS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("日期", "时间类型"), "__skip__"),  # 占位：见 _infer_type 的组合判定
    (("金额", "经费", "费用"), "number"),
    (("数量", "人数", "个数", "流量", "样品数", "年用量", "总数"), "integer"),
)

#: 常见字段语义 key 映射（label 归一化后命中；超出 FIELD_SYNONYMS 的补充）
_SEMANTIC_LABELS: dict[str, str] = {
    "检测任务编号": "task_no",
    "任务编号": "task_no",
    "用人单位": "client_name",
    "工作场所地址": "work_address",
    "单位地址": "work_address",
    "邮箱": "contact_email",
    "业务联系人": "contact_name",
    "联系人": "contact_name",
    "电话": "contact_phone",
    "传真": "fax_no",
    "项目负责人": "project_leader",
    "预计采样与测量时间": "sampling_date",
    "检测类别": "detection_type",
    "编制人": "writer",
    "审核人": "reviewer",
    "批准人": "approver",
}


@dataclass
class _CellRow:
    """单行解析产物：占位格与文本格分布。"""

    row: int
    placeholders: dict[int, int] = field(default_factory=dict)  # col -> placeholder_id
    texts: dict[int, str] = field(default_factory=dict)         # col -> 非占位文本

    @property
    def is_empty(self) -> bool:
        return not self.placeholders and not self.texts

    @property
    def is_all_placeholder(self) -> bool:
        return bool(self.placeholders) and not self.texts

    @property
    def has_placeholder(self) -> bool:
        return bool(self.placeholders)


def _placeholder_number(text: str) -> Optional[int]:
    """整格占位符识别：[[N]] / [N]，返回 N；残缺形式 ``[[N]``（缺右括号）宽容识别。"""
    matched = _PLACEHOLDER_BRACKETS.fullmatch(text.strip())
    if not matched:
        matched = re.fullmatch(r"\[\[(\d+)\]", text.strip())  # 残缺：缺右括号
        if matched:
            logger.warning("xlsx_placeholder_malformed | text=%s（缺右括号，建议修正为 [[%s]]）",
                           text.strip(), matched.group(1))
            return int(matched.group(1))
        return None
    return int(matched.group(1) or matched.group(2))


def _label_marker(text: str) -> Optional[str]:
    """提取 label 尾部的脚注标记（「采样点/对象、时机 a」→ "a"；「空气收集器*」→ "*"）。"""
    stripped = re.sub(r"\s+", "", str(text or ""))
    if len(stripped) >= 3:
        matched = re.search(r"([a-e*])$", stripped)
        if matched:
            return matched.group(1)
    return None


def _clean_label(text: str) -> str:
    """label 清理：去空白/换行/冒号/尾部脚注字母标记。"""
    cleaned = re.sub(r"\s+", "", str(text or ""))
    cleaned = cleaned.rstrip("：:")
    if len(cleaned) >= 3:
        cleaned = _LABEL_MARKER.sub("", cleaned)
    return cleaned.strip()


def _infer_type(label: str) -> str:
    """按 label 关键词推断字段类型（「类型」结尾为枚举语义，回退 string）。"""
    cleaned = _clean_label(label)
    if cleaned.endswith("类型"):
        return "string"
    if "日期" in cleaned or cleaned.endswith("时间"):
        return "date"
    for keywords, ftype in _TYPE_KEYWORDS:
        if ftype == "__skip__":
            continue
        if any(keyword in cleaned for keyword in keywords):
            return ftype
    return "string"


def _semantic_key(label: str) -> Optional[str]:
    """label（含同义词）语义 key 命中。"""
    normalized = _clean_label(label)
    if not normalized:
        return None
    if normalized in _SEMANTIC_LABELS:
        return _SEMANTIC_LABELS[normalized]
    for synonym, key in _SEMANTIC_LABELS.items():
        if synonym in normalized:
            return key
    for key, synonyms in FIELD_SYNONYMS.items():
        for synonym in synonyms:
            if normalized == synonym or normalized in synonym:
                return key
    return None


def _unique_key(base_key: str, used: set[str]) -> str:
    """同 schema 内 key 去重（语义命中冲突时加序号）。"""
    if base_key and base_key not in used:
        used.add(base_key)
        return base_key
    index = 2
    while f"{base_key}_{index}" in used:
        index += 1
    used.add(f"{base_key}_{index}")
    return f"{base_key}_{index}"


@dataclass
class _Grid:
    """工作表网格：非空文本分布（占位格与文本格区分）。"""

    placeholders: dict[tuple[int, int], int] = field(default_factory=dict)  # (row,col)->N
    texts: dict[tuple[int, int], str] = field(default_factory=dict)         # (row,col)->文本
    max_row: int = 0
    max_col: int = 0

    def text_above(self, row: int, col: int, *, stop_rows: int = 16) -> str:
        """沿列向上取最近非占位文本（表头链；遇区段标题行即返回空由调用方处理）。"""
        for probe in range(row - 1, max(row - stop_rows, 0), -1):
            value = self.texts.get((probe, col))
            if value:
                return value
        return ""

    def section_title_above(self, row: int) -> str:
        """向上找最近的区段标题行文本。"""
        for probe in range(row - 1, 0, -1):
            for (r, _c), text in self.texts.items():
                if r == probe and _SECTION_RE.match(text):
                    return _clean_label(text)
        return ""


def _load_grid(file_path: str) -> _Grid:
    """加载工作簿首个工作表为网格（非 read_only；占位格与文本格分流）。"""
    import openpyxl

    workbook = openpyxl.load_workbook(file_path, data_only=True)
    sheet = workbook.worksheets[0]
    grid = _Grid()
    for row in sheet.iter_rows():
        for cell in row:
            value = cell.value
            if value is None or not str(value).strip():
                continue
            text = str(value).strip()
            placeholder = _placeholder_number(text)
            if placeholder is not None:
                grid.placeholders[(cell.row, cell.column)] = placeholder
            else:
                grid.texts[(cell.row, cell.column)] = text
            grid.max_row = max(grid.max_row, cell.row)
            grid.max_col = max(grid.max_col, cell.column)
    workbook.close()
    return grid


def _column_header(grid: _Grid, row: int, col: int) -> str:
    """列头：沿列向上取最近非占位文本（穿透合并单元格的锚点归属）。"""
    return _clean_label(grid.text_above(row, col))


def _split_segments(row: int, placeholders: dict[int, int], texts: dict[int, str]) -> list[tuple[str, list[tuple[int, int]]]]:
    """行内按文本格切分区段：[(区段label, [(col, pid), ...]), ...]。

    文本格作为区段分隔与行头（D.1 行 5「用人单位 | [[3]] … 邮箱 | [[4]]」切两段；
    C.30 行 4「职业病防护设施 | [1] [2] [3]」一段三占位）。
    """
    segments: list[tuple[str, list[tuple[int, int]]]] = []
    current_label = ""
    current_pairs: list[tuple[int, int]] = []
    for col in sorted(set(texts) | set(placeholders)):
        if col in texts:
            if current_pairs:
                segments.append((current_label, current_pairs))
                current_pairs = []
            current_label = _clean_label(texts[col])
        else:
            current_pairs.append((col, placeholders[col]))
    if current_pairs:
        segments.append((current_label, current_pairs))
    return segments


def build_schema_from_xlsx(file_path: str, name: str) -> tuple[dict[str, Any], list[str]]:
    """解析 xlsx 模板为 schema_json（占位符驱动，支持 C.11/C.30/D.1 三类典型布局）。

    Returns:
        ``(schema, warnings)``；schema 顶层含 ``render_mode="xlsx_placeholder"`` 与
        ``source_xlsx``（原文件名，导入方负责把文件落到 331-excel-models 寻址目录）。
    """
    warnings: list[str] = []
    template_no = f"CUSTOM-{int(hashlib.md5(name.encode('utf-8')).hexdigest(), 16) % 100000:05d}"
    grid = _load_grid(file_path)

    title = name
    footnotes: list[str] = []
    sections: list[dict[str, Any]] = []
    used_keys: set[str] = set()

    scalar_fields: list[dict[str, Any]] = []
    scalar_section_title = "基本信息"
    last_kind = ""  # scalar / table（section 切分与标量区重置判定用）

    def _flush_scalar() -> None:
        nonlocal scalar_fields, scalar_section_title
        if not scalar_fields:
            return
        order = len(sections) + 1
        sections.append({
            "key": f"section_{order}", "title": scalar_section_title, "order": order,
            "fields": scalar_fields,
        })
        scalar_fields = []
        scalar_section_title = "其他信息"

    def _add_scalar(label: str, placeholder_id: int, marker: Optional[str] = None) -> Optional[dict[str, Any]]:
        label = _clean_label(label) or f"字段{placeholder_id}"
        key = _unique_key(_semantic_key(label) or f"p{placeholder_id}", used_keys)
        field_def = {
            "key": key, "label": label, "type": _infer_type(label),
            "placeholder_id": placeholder_id,
        }
        if marker:
            field_def["footnote_marker"] = marker  # 脚注回填 hint 依据（字段填写规则）
        scalar_fields.append(field_def)
        return field_def

    def _append_table(title: str, data_row: int, placeholder_cols: dict[int, int]) -> None:
        columns: list[dict[str, Any]] = []
        for col in sorted(placeholder_cols):
            pid = placeholder_cols[col]
            raw_header = grid.text_above(data_row, col)
            label = _clean_label(raw_header) or f"列{col}"
            key = _unique_key(_semantic_key(label) or f"p{pid}", used_keys)
            column_def = {
                "key": key, "label": label, "type": _infer_type(label),
                "placeholder_id": pid,
            }
            marker = _label_marker(raw_header)
            if marker:
                column_def["footnote_marker"] = marker
            columns.append(column_def)
        order = len(sections) + 1
        sections.append({
            "key": f"table_{order}", "title": title or f"表格{order}", "order": order,
            "table": {"columns": columns, "row_rule": {"dynamic": True, "min_rows": 1}},
        })

    pending_header: list[int] = []  # 连续表头行号（父/子两级）
    pending_header_end = 0

    # 逐行分类（占位格按行聚合）
    rows_placeholders: dict[int, dict[int, int]] = {}
    rows_texts: dict[int, dict[int, str]] = {}
    for (r, c), pid in grid.placeholders.items():
        rows_placeholders.setdefault(r, {})[c] = pid
    for (r, c), text in grid.texts.items():
        rows_texts.setdefault(r, {})[c] = text

    for row_no in range(1, grid.max_row + 1):
        placeholders = rows_placeholders.get(row_no, {})
        texts = rows_texts.get(row_no, {})
        texts_joined = " ".join(texts[c] for c in sorted(texts))

        if not placeholders and not texts:
            continue
        # 1) 脚注行/脚注格（可一格多行：D.1 的 a~e 五条说明在同一单元格，按行拆分）
        if not placeholders and texts:
            split_rules = [
                line.strip() for line in texts_joined.splitlines()
                if line.strip() and _FOOTNOTE_RE.match(line.strip())
            ]
            if split_rules:
                footnotes.extend(rule[:300] for rule in split_rules)
                pending_header = []
                continue
        # 2) 表名行（首行「表 X.X …」）
        if row_no <= 2 and not placeholders and re.match(r"^表\s*\S+", texts_joined):
            title = _clean_label(re.sub(r"^表\s*\S*\s*", "", texts_joined))[:60] or name
            continue
        # 3) 区段标题行
        if not placeholders and _SECTION_RE.match(texts_joined):
            _flush_scalar()
            scalar_section_title = _clean_label(texts_joined)
            pending_header = []
            continue
        # 4) 占位行
        if placeholders:
            block_title = grid.section_title_above(row_no)
            if not texts:
                # 全占位行 → 动态表格（列头 = 沿列向上最近文本）
                if not pending_header:
                    warnings.append(
                        f"第 {row_no} 行占位符缺少相邻表头行，已按列头「列N」生成（建议表头行紧邻占位行）"
                    )
                _append_table(block_title or title, row_no, placeholders)
                last_kind = "table"
                pending_header = []
                continue
            # 混排行 → 区段切分，标量字段（label = 行头 或 行头·列头）
            if last_kind == "table":
                # 表格后新起的标量区（签署区等）独立成段
                _flush_scalar()
            for seg_label, pairs in _split_segments(row_no, placeholders, texts):
                multi = len(pairs) > 1
                for index, (col, pid) in enumerate(pairs):
                    header = _column_header(grid, row_no, col)
                    combined = f"{seg_label}·{header}" if (multi and header) else (seg_label or header or f"字段{pid}")
                    # 行头是天然填报锚点（「职业病防护设施：3 套」→ 内容列），
                    # 以 match_terms 声明额外精确别名：组合 / 无间隔拼接 / 行头（首个占位）
                    terms = {combined, combined.replace("·", "")}
                    if seg_label and index == 0:
                        terms.add(seg_label)
                    field_def = _add_scalar(combined, pid)
                    if field_def is not None:
                        field_def["match_terms"] = sorted(term for term in terms if term and term != field_def["label"])
            last_kind = "scalar"
            pending_header = []
            continue
        # 5) 非占位行：表头候选（≥2 文本格且与上一表头行相邻）
        if len(texts) >= 2:
            if pending_header and row_no - pending_header_end <= 2:
                pending_header.append(row_no)
            else:
                pending_header = [row_no]
            pending_header_end = row_no
            continue
        pending_header = []

    _flush_scalar()

    placeholder_count = sum(
        len(item.get("fields", [])) + len((item.get("table") or {}).get("columns", []))
        for item in sections
    )
    if not placeholder_count:
        warnings.append(
            "未在模板中识别到 [[N]]/[N] 占位符，生成的 schema 不含 placeholder_id，"
            "无法按原格式精准回写；请在模板单元格中使用 [[1]]、[[2]]… 占位符后重新导入"
        )

    schema: dict[str, Any] = {
        "schema_version": "1.1",
        "template_no": template_no,
        "title": title or name,
        "placeholder": None,
        "render_mode": "xlsx_placeholder" if placeholder_count else "standard",
        "source_xlsx": Path(file_path).name if placeholder_count else None,
        "sections": sections,
    }
    if footnotes:
        schema["footnotes"] = footnotes
        # 脚注 → 字段填写规则：按「label 尾标记 ↔ 脚注首标记」关联为字段 hint
        rule_by_marker: dict[str, str] = {}
        for text in footnotes:
            first = text[:1]
            if first.isalpha():
                rule_by_marker.setdefault(first.lower(), text)
            elif first == "*":
                rule_by_marker.setdefault("*", text)
        for section in sections:
            for fld in section.get("fields") or []:
                marker = fld.pop("footnote_marker", None)
                if marker and marker in rule_by_marker:
                    fld["hint"] = rule_by_marker[marker]
            for col in (section.get("table") or {}).get("columns") or []:
                marker = col.pop("footnote_marker", None)
                if marker and marker in rule_by_marker:
                    col["hint"] = rule_by_marker[marker]
    else:
        for section in sections:
            for fld in section.get("fields") or []:
                fld.pop("footnote_marker", None)
            for col in (section.get("table") or {}).get("columns") or []:
                col.pop("footnote_marker", None)
    return schema, warnings


def normalize_placeholder_brackets(source_path: str | Path, dest_path: str | Path) -> int:
    """复制模板文件并把整格 ``[N]`` 占位规整为 ``[[N]]``（渲染器扫描只认双括号）。

    Returns:
        改写的单元格数量（无单括号占位时为 0，内容与源文件一致）。
    """
    import openpyxl
    import shutil

    shutil.copy(source_path, dest_path)
    workbook = openpyxl.load_workbook(dest_path)
    rewritten = 0
    for sheet in workbook.worksheets:
        for row in sheet.iter_rows():
            for cell in row:
                if isinstance(cell.value, str):
                    matched = re.fullmatch(r"\s*\[(\d+)\]\s*", cell.value)
                    if matched:
                        cell.value = f"[[{matched.group(1)}]]"
                        rewritten += 1
    if rewritten:
        workbook.save(dest_path)
        logger.info("xlsx_placeholder_brackets_normalized | cells=%d", rewritten)
    else:
        workbook.close()
    return rewritten
