# -*- coding: utf-8 -*-
"""GBZ 331-2024 附录 C 十张调查表模板资产化（RT-01 / xlsx_placeholder 原格式输出）。

数据源：``backend/data/331-excel-models/表 C.1~C.10.xlsx``（国标原表，单元格内嵌
``[[N]]`` 序号占位符）。seed 时解析原表生成增强 schema_json：

- 字段/列携带 ``placeholder_id``（对应原表 ``[[N]]``，渲染器据此写值）
- 语义化 key（复用 TemplateEngine.FIELD_SYNONYMS 规则匹配）
- 脚注（a~e）转 ``hint``；「可参考“…”」类封闭取值域转 ``enum.options``
- 多级表头拍平：列 label 取末级文本，``header_path`` 保留完整层级
- 贴图字段（流程简图/设备布局图）标记 ``type: "image"``（值为材料 ID）
- 顶层 ``source_xlsx`` / ``render_mode: "xlsx_placeholder"`` 供原格式渲染定位

解析失败（原表缺失/损坏）时记 ERROR 并跳过，不阻断启动种子流程。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.utils.logging import get_logger

logger = get_logger(__name__)

MODELS_DIR = Path(__file__).resolve().parent.parent / "data" / "331-excel-models"

PLACEHOLDER_RE = re.compile(r"\[\[(\d+)\]\]")
FOOTNOTE_MARK_RE = re.compile(r"^([a-e])\s*(.+)$", re.S)
LABEL_MARKER_RE = re.compile(r"\s*([a-e])\s*$")
ENUM_REF_RE = re.compile(r"可参考“(.+?)”")
IMAGE_LABEL_RE = re.compile(r"简图|布局图|示意图")

_DATE_LABELS = {"出厂日期"}
_INTEGER_LABELS = {
    ("c1", "在册职工人数"), ("c1", "劳务派遣人员数量"),
    ("c8", "总数"), ("c8", "运行"), ("c9", "总数"), ("c9", "数/班"),
    ("c4", "数量"), ("c5", "数量"),
}
_REQUIRED_LABELS = {("c1", "用人单位")}

#: (表代码, 规整后 label) → 语义 key；未命中回退 f"{code}_c{placeholder_id}"
_SEMANTIC_KEYS: dict[tuple[str, str], str] = {
    # C.1 用人单位基本信息
    ("c1", "用人单位"): "client_name",
    ("c1", "统一社会信用代码"): "credit_code",
    ("c1", "单位注册地址"): "registered_address",
    ("c1", "技术服务地址"): "service_address",
    ("c1", "所属行业"): "industry_type",
    ("c1", "经济类型"): "economy_type",
    ("c1", "企业规模"): "enterprise_scale",
    ("c1", "法定代表人/负责人姓名"): "legal_representative",
    ("c1", "在册职工人数"): "employee_count",
    ("c1", "劳务派遣人员数量"): "dispatch_worker_count",
    ("c1", "联系人姓名"): "contact_name",
    ("c1", "联系人电话"): "contact_phone",
    ("c1", "联系人邮箱"): "contact_email",
    ("c1", "传真"): "fax_no",
    ("c1", "受控编号"): "control_no",
    # 通用列（跨表复用同义 key，利于规则/LLM 映射一致性）
    ("c4", "单元"): "unit", ("c5", "单元"): "unit",
    ("c6", "单元"): "unit", ("c8", "单元"): "unit",
    ("c9", "单元"): "unit", ("c10", "单元"): "unit",
    ("c2", "工作场所"): "workshop", ("c3", "工作场所"): "workshop",
    ("c4", "工作场所"): "workshop", ("c5", "工作场所"): "workshop",
    ("c6", "工作场所"): "workshop", ("c8", "工作场所"): "workshop",
    ("c9", "工作场所"): "workshop", ("c10", "工作场所"): "workshop",
    ("c2", "使用岗位（工种）"): "post", ("c3", "影响岗位（工种）"): "post",
    ("c8", "操作岗位"): "post",
    ("c9", "岗位（工种）"): "post", ("c10", "岗位（工种）"): "post",
    ("c9", "职业病危害因素"): "hazard_factor", ("c10", "职业病危害因素"): "hazard_factor",
    # C.2 原、辅材料
    ("c2", "物料名称"): "material_name", ("c3", "物料名称"): "material_name",
    ("c2", "主要成分"): "main_components", ("c3", "主要成分"): "main_components",
    ("c2", "物理状态"): "physical_state", ("c3", "物理状态"): "physical_state",
    ("c2", "年用量"): "annual_usage",
    ("c2", "运输方式"): "transport_mode",
    ("c2", "储存方式"): "storage_mode",
    ("c2", "加药/投料方式"): "feeding_mode",
    ("c2", "装卸方式"): "loading_mode",
    ("c2", "装卸周期"): "loading_cycle",
    # C.3 产品
    ("c3", "年产量"): "annual_output",
    ("c3", "包装方式"): "packing_mode",
    # C.4 射线装置
    ("c4", "射线装置名称和类别"): "ray_device_name",
    ("c4", "型号"): "model_spec", ("c8", "型号及规格"): "model_spec",
    ("c4", "生产厂家"): "manufacturer",
    ("c4", "数量"): "quantity", ("c5", "数量"): "quantity",
    ("c4", "额定参数"): "rated_params",
    ("c4", "使用参数"): "operating_params",
    ("c4", "人员操作方式和位置"): "operation_position",
    # C.5 密封源
    ("c5", "源类别"): "source_category",
    ("c5", "出厂日期"): "production_date",
    ("c5", "出厂活度"): "initial_activity",
    ("c5", "位置"): "source_location",
    ("c5", "操作方式"): "operation_mode", ("c6", "操作方式"): "operation_mode",
    ("c5", "储存场所"): "storage_place", ("c6", "储存场所"): "storage_place",
    # C.6 非密封放射性物质
    ("c6", "工作场所级别"): "workshop_level",
    ("c6", "核素名称"): "nuclide_name",
    ("c6", "日操作最大量"): "daily_max_amount",
    ("c6", "日等效最大操作量"): "daily_equiv_amount",
    ("c6", "年最大操作量"): "annual_max_amount",
    ("c6", "物理状态"): "physical_state",
    # C.7 生产工艺
    ("c7", "工艺名称"): "process_name",
    ("c7", "流程简图"): "process_diagram",
    ("c7", "手工作业工序/内容"): "manual_work",
    # C.8 生产设备及布局
    ("c8", "设备名称"): "device_name",
    ("c8", "总数"): "device_total", ("c8", "运行"): "device_running",
    ("c8", "设备布局"): "device_layout",
    ("c8", "设备布局图"): "layout_diagram",
    # C.9 劳动定员与接触
    ("c9", "总数"): "staff_total", ("c9", "数/班"): "staff_per_shift",
    ("c9", "工作地点及内容"): "work_place_content",
    ("c9", "工作班制"): "work_shift",
    ("c9", "作业方式"): "work_mode",
    ("c9", "作业类型"): "work_type",
    ("c9", "来源"): "hazard_source",
    ("c9", "工作"): "work_hours", ("c9", "接触"): "contact_hours",
    ("c9", "体力劳动强度"): "physical_intensity",
    ("c9", "接触类型"): "contact_type",
    # C.10 浓度/强度相对不稳定岗位
    ("c10", "劳动者姓名"): "worker_name",
    ("c10", "接触时机/时段"): "exposure_phase",
    ("c10", "工作地点"): "work_location",
    ("c10", "工作内容"): "work_content",
    ("c10", "接触时间"): "exposure_hours",
    ("c10", "接触频度"): "exposure_frequency",
}


def normalize_label(text: str) -> str:
    """表头/标签规整：去换行与空白（含全角空格），保留原字符（括号/斜杠）。"""
    return re.sub(r"[\s\u3000]+", "", str(text))


def _merged_value(ws: Any, row: int, col: int) -> str | None:
    """取 (row, col) 处的表头有效值（合并单元格返回左上角值）。"""
    for rng in ws.merged_cells.ranges:
        if rng.min_row <= row <= rng.max_row and rng.min_col <= col <= rng.max_col:
            value = ws.cell(rng.min_row, rng.min_col).value
            return str(value).strip() if value is not None else None
    value = ws.cell(row, col).value
    return str(value).strip() if value is not None else None


def _scan_placeholders(ws: Any) -> dict[int, tuple[int, int]]:
    """扫描全部 ``[[N]]`` 单元格 → {N: (row, col)}；重复 N 取首个并告警。"""
    found: dict[int, tuple[int, int]] = {}
    for row in ws.iter_rows():
        for cell in row:
            if isinstance(cell.value, str):
                matched = PLACEHOLDER_RE.fullmatch(cell.value.strip())
                if matched:
                    n = int(matched.group(1))
                    if n in found:
                        logger.warning("c331_duplicate_placeholder | cell=%s n=%d", cell.coordinate, n)
                    else:
                        found[n] = (cell.row, cell.column)
    return found


def _left_label(ws: Any, row: int, col: int) -> str | None:
    """键值式字段取标签：同行向左找最近的非空、非占位符单元格。"""
    for col_index in range(col - 1, 0, -1):
        value = ws.cell(row, col_index).value
        if isinstance(value, str) and value.strip() and not PLACEHOLDER_RE.search(value):
            return normalize_label(value)
    return None


def _parse_footnotes(ws: Any, after_row: int) -> dict[str, str]:
    """解析占位行之后的脚注（a~e，单格内可多行）→ {marker: 文本}。"""
    footnotes: dict[str, str] = {}
    for row in ws.iter_rows(min_row=after_row + 1):
        for cell in row:
            if not isinstance(cell.value, str):
                continue
            for line in cell.value.split("\n"):
                matched = FOOTNOTE_MARK_RE.match(line.strip())
                if matched and len(matched.group(2).strip()) >= 4:
                    footnotes.setdefault(matched.group(1), matched.group(2).strip())
    return footnotes


def _resolve_enum(text: str) -> list[str] | None:
    """「可参考“A、B、C”」类封闭取值域 → options；其余脚注仅作 hint。"""
    matched = ENUM_REF_RE.search(text)
    if not matched:
        return None
    return [item.strip() for item in matched.group(1).replace(" ", "").split("、") if item.strip()]


def _column_def(code: str, placeholder_id: int, label: str, header_path: list[str],
                footnotes: dict[str, str], marker: str | None, used_keys: set[str]) -> dict[str, Any]:
    """占位列 → schema 列定义（key 去重、类型推断、脚注转 hint/options）。"""
    if (code, label) in _SEMANTIC_KEYS:
        key = _SEMANTIC_KEYS[(code, label)]
    else:
        key = f"{code}_c{placeholder_id}"
    while key in used_keys:
        key += "_2"
    used_keys.add(key)

    definition: dict[str, Any] = {"key": key, "label": label, "type": "string",
                                  "placeholder_id": placeholder_id}
    if header_path:
        definition["header_path"] = header_path
    if placeholder_id == 1 or (code, label) in _REQUIRED_LABELS:
        definition["required"] = True
    if (code, label) in _INTEGER_LABELS:
        definition["type"] = "integer"
    if (code, label) in _DATE_LABELS:
        definition["type"] = "date"
    if IMAGE_LABEL_RE.search(label):
        definition["type"] = "image"
    if marker and marker in footnotes:
        definition["hint"] = footnotes[marker]
        options = _resolve_enum(footnotes[marker])
        if options and definition["type"] == "string":
            definition["type"] = "enum"
            definition["options"] = options
    return definition


def _parse_workbook(path: Path) -> dict[str, Any]:
    """单份调查表 xlsx → 模板定义（name/standard_type/schema_json/...）。"""
    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb.worksheets[0]
    title = str(ws.cell(1, 1).value or path.stem).strip()
    code_match = re.search(r"C\.(\d+)", title)
    code = f"c{code_match.group(1)}" if code_match else path.stem[:8]
    section_title = re.sub(r"^表\s*C\.\d+\s*", "", title)

    placeholders = _scan_placeholders(ws)
    if not placeholders:
        raise ValueError(f"{path.name} 未扫描到 [[N]] 占位符")
    placeholder_row = placeholders[1][0]

    fields: list[dict[str, Any]] = []
    columns: list[dict[str, Any]] = []
    extra_fields: list[dict[str, Any]] = []
    used_keys: set[str] = set()
    footnotes = _parse_footnotes(ws, placeholder_row)
    header_rows = list(range(2, placeholder_row))
    table_form = sum(1 for r, _ in placeholders.values() if r == placeholder_row) >= 3

    if table_form:
        for n in sorted(placeholders):
            row, col = placeholders[n]
            if row != placeholder_row:
                # 占位行之外的散落占位（如 C.8 设备布局图 [[9]]）→ 章节级字段
                label = _left_label(ws, row, col) or f"字段{n}"
                extra_fields.append(_column_def(code, n, label, [], footnotes, None, used_keys))
                continue
            header_path: list[str] = []
            marker = None
            for header_row in header_rows:
                raw = _merged_value(ws, header_row, col)
                if not raw:
                    continue
                marker_match = LABEL_MARKER_RE.search(raw)
                cleaned = normalize_label(LABEL_MARKER_RE.sub("", raw))
                if marker_match and marker is None:
                    marker = marker_match.group(1)
                if cleaned and cleaned not in header_path:
                    header_path.append(cleaned)
            label = header_path[-1] if header_path else f"列{n}"
            columns.append(_column_def(code, n, label, header_path, footnotes, marker, used_keys))
    else:
        for n in sorted(placeholders):
            row, col = placeholders[n]
            label = _left_label(ws, row, col) or f"字段{n}"
            marker_match = LABEL_MARKER_RE.search(label)
            cleaned = normalize_label(LABEL_MARKER_RE.sub("", label))
            fields.append(_column_def(code, n, cleaned, [], footnotes,
                                      marker_match.group(1) if marker_match else None, used_keys))

    section: dict[str, Any] = {"key": code if table_form else f"{code}_info",
                               "title": section_title, "order": 1}
    if fields:
        section["fields"] = fields
    if table_form:
        section["table"] = {"columns": columns, "row_rule": {"dynamic": True, "min_rows": 1}}
        if extra_fields:
            section["fields"] = extra_fields

    schema: dict[str, Any] = {
        "schema_version": "1.1",
        "template_no": f"GBZ331-{code.upper()}",
        "title": title,
        "placeholder": None,
        "source_xlsx": path.name,
        "render_mode": "xlsx_placeholder",
        "sections": [section],
    }
    return {
        "name": title,
        "standard_type": "gbz331",
        "category": "调查记录表",
        "is_public": True,
        "description": f"GBZ 331-2024 附录 C {section_title}（原表 [[N]] 占位，支持原格式 Excel 输出）",
        "schema_json": schema,
    }


def build_c331_templates(models_dir: Path | None = None) -> list[dict[str, Any]]:
    """解析 data/331-excel-models 全部调查表 → 模板定义清单（按表号排序）。"""
    directory = Path(models_dir or MODELS_DIR)
    if not directory.is_dir():
        logger.error("c331_models_dir_missing | dir=%s", directory)
        return []
    items: list[tuple[str, dict[str, Any]]] = []
    for path in sorted(directory.glob("表 C.*.xlsx")):
        if path.name.startswith("~$"):
            continue
        try:
            item = _parse_workbook(path)
        except Exception as exc:  # noqa: BLE001 —— 单表解析失败不阻断其余模板
            logger.error("c331_parse_failed | file=%s | error=%s", path.name, exc)
            continue
        order = re.search(r"C\.(\d+)", item["name"])
        items.append((order.group(1).zfill(3) if order else path.name, item))
    items.sort(key=lambda pair: pair[0])
    logger.info("c331_templates_built | count=%d", len(items))
    return [item for _, item in items]
