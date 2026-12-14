# -*- coding: utf-8 -*-
"""原格式 xlsx 渲染器（xlsx_placeholder）。

以国标原表（含 ``[[N]]`` 占位符）为模板：按增强 schema 的 ``placeholder_id``
把 filled_data 的值写回原单元格，保留原表样式/合并/打印布局；空值统一写「——」；
表格多行时在占位行下插行并复制样式；image 字段（材料 ID）解析文件后锚定嵌入。

同步实现，调用方须放线程池（对齐 G9）。
"""

from __future__ import annotations

import re
from copy import copy
from pathlib import Path
from typing import Any, Callable, Optional

from app.utils.logging import get_logger

logger = get_logger(__name__)

PLACEHOLDER_RE = re.compile(r"\[\[(\d+)\]\]")
#: 未填字段输出文本（用户裁定：与国标表格惯例一致）
EMPTY_TEXT = "——"
IMAGE_MAX_W, IMAGE_MAX_H = 320, 200

#: 材料解析器：material_id → (文件路径, 文件名)；查不到返回 None
MaterialResolver = Callable[[str], Optional[tuple[str, str]]]


def _scan_placeholder_cells(ws: Any) -> dict[int, tuple[int, int]]:
    """全表扫描 ``[[N]]`` → {N: (row, col)}；合并区仅左上角持有值，天然唯一。"""
    coords: dict[int, tuple[int, int]] = {}
    for row in ws.iter_rows():
        for cell in row:
            if isinstance(cell.value, str):
                matched = PLACEHOLDER_RE.fullmatch(cell.value.strip())
                if matched:
                    n = int(matched.group(1))
                    if n in coords:
                        logger.warning("xlsx_render_duplicate_placeholder | n=%d", n)
                    else:
                        coords[n] = (cell.row, cell.column)
    return coords


def _section_plan(schema: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """schema → {section_key: {"fields": {pid: col_def}, "columns": {pid: col_def}}}。"""
    plan: dict[str, dict[str, Any]] = {}
    for section in schema.get("sections", []) or []:
        key = str(section.get("key"))
        fields = {fld.get("placeholder_id"): fld
                  for fld in (section.get("fields") or []) if fld.get("placeholder_id")}
        columns = {col.get("placeholder_id"): col
                   for col in ((section.get("table") or {}).get("columns") or [])
                   if col.get("placeholder_id")}
        plan[key] = {"fields": fields, "columns": columns}
    return plan


def _collect_writes(
    schema: dict[str, Any],
    filled_data: dict[str, Any],
    plan: dict[str, dict[str, Any]],
) -> tuple[dict[int, Any], list[dict[str, Any]], set[str]]:
    """schema 驱动汇总写入数据 → (标量 {pid: value}, 表格 section 列表, image 键集合)。

    schema 的每个字段/列都产出条目：filled_data 未提供的位置为 None，
    渲染时统一落「——」，保证占位符不残留。
    表格按 **section** 分组返回（同一 section 的列占位须同行；多个表格 section
    各自独立插行，渲染时按占位行降序处理避免坐标平移互相影响）。
    """
    scalars: dict[int, Any] = {}
    table_sections: list[dict[str, Any]] = []
    image_ids: set[str] = set()

    def _mark_image(col_def: dict[str, Any], value: Any) -> bool:
        return col_def.get("type") == "image" and value not in (None, "")

    filled_sections = {
        str(section.get("key")): section
        for section in (filled_data.get("sections") or []) if isinstance(section, dict)
    }
    for key, section_plan in plan.items():
        filled = filled_sections.get(key, {})
        filled_fields = filled.get("fields") or {}
        for pid, col_def in section_plan["fields"].items():
            value = filled_fields.get(col_def.get("key"))
            if _mark_image(col_def, value):
                image_ids.add(str(value))
            scalars[int(pid)] = value
        if section_plan["columns"]:
            rows = [row for row in ((filled.get("table") or {}).get("rows") or []) if isinstance(row, dict)]
            if not rows:
                rows = [{}]
            values_by_pid: dict[int, list[Any]] = {}
            for pid, col_def in section_plan["columns"].items():
                values = [row.get(col_def.get("key")) for row in rows]
                if any(_mark_image(col_def, v) for v in values):
                    image_ids.update(str(v) for v in values if v not in (None, ""))
                values_by_pid[int(pid)] = values
            table_sections.append({"columns": section_plan["columns"], "values": values_by_pid})
    return scalars, table_sections, image_ids


def _lift_merged_below(ws: Any, insert_row: int) -> list[tuple[int, int, int, int]]:
    """插行**前**解除插入点下方的合并区（此时单元格状态一致），返回平移后的新坐标。"""
    moved: list[tuple[int, int, int, int]] = []
    for rng in list(ws.merged_cells.ranges):
        if rng.min_row > insert_row:
            moved.append((rng.min_row, rng.min_col, rng.max_row, rng.max_col))
            ws.unmerge_cells(str(rng))
    return moved


def _restore_merged(ws: Any, moved: list[tuple[int, int, int, int]], insert_row: int, amount: int) -> None:
    """插行**后**按平移坐标恢复合并区（openpyxl insert_rows 不处理合并单元格）。"""
    for min_row, min_col, max_row, max_col in moved:
        ws.merge_cells(start_row=min_row + amount, start_column=min_col,
                       end_row=max_row + amount, end_column=max_col)


def _ensure_style(target: Any, source: Any) -> None:
    """复制单元格样式：StyleArray（连带 numFmt）+ font/border/fill/alignment 逐属性兜底。"""
    if source is None or target is None:
        return
    try:
        target._style = copy(source._style)
    except AttributeError:
        pass
    for attr in ("font", "border", "fill", "alignment", "number_format", "protection"):
        try:
            setattr(target, attr, copy(getattr(source, attr)))
        except (AttributeError, TypeError):
            continue


def _write_cell(ws: Any, row: int, col: int, value: Any, style_source: Any) -> bool:
    """写单个单元格；空值写「——」。返回是否为有效填报值。"""
    cell = ws.cell(row=row, column=col)
    _ensure_style(cell, style_source)
    filled = value not in (None, "")
    cell.value = str(value) if filled else EMPTY_TEXT
    return filled


def _embed_image(ws: Any, path: str, row: int, col: int) -> bool:
    """按目标单元格区域缩放并锚定嵌入图片（须在全部插行之后调用）。"""
    try:
        from openpyxl.drawing.image import Image as XLImage

        image = XLImage(path)
        scale = min(IMAGE_MAX_W / max(image.width, 1), IMAGE_MAX_H / max(image.height, 1), 1.0)
        image.width = int(image.width * scale)
        image.height = int(image.height * scale)
        image.anchor = ws.cell(row=row, column=col).coordinate
        ws.add_image(image)
        return True
    except Exception as exc:  # noqa: BLE001 —— Pillow 缺失/文件损坏降级为占位文本
        logger.warning("xlsx_render_image_failed | row=%d col=%d | error=%s", row, col, exc)
        return False


def render_filled_xlsx(
    *,
    schema: dict[str, Any],
    filled_data: dict[str, Any],
    template_path: str | Path,
    output_path: str | Path,
    resolve_material: Optional[MaterialResolver] = None,
) -> dict[str, Any]:
    """按原表模板渲染填报结果（保留原样式/合并；空值「——」；多行插行；图片锚定）。

    Args:
        schema: 增强 schema_json（字段/列携带 placeholder_id）。
        filled_data: ai_results.content（sections 字典形态）。
        template_path: 原表 xlsx 路径（schema.source_xlsx 对应文件）。
        output_path: 产物输出路径。
        resolve_material: image 字段材料解析器（material_id → 路径/文件名）。

    Returns:
        ``{"filled_cells", "empty_cells", "images", "warnings"}``。
    """
    import openpyxl

    if not Path(template_path).is_file():
        raise FileNotFoundError(f"原表模板文件不存在：{template_path}")

    wb = openpyxl.load_workbook(template_path)
    ws = wb.worksheets[0]
    coords = _scan_placeholder_cells(ws)
    plan = _section_plan(schema)
    scalars, table_sections, image_ids = _collect_writes(schema, filled_data, plan)

    warnings: list[str] = []
    filled_cells = empty_cells = 0
    image_items: list[tuple[int, int, str]] = []

    # 1) 标量（键值式字段 + 章节级 image 字段）
    for pid, value in scalars.items():
        if pid not in coords:
            warnings.append(f"placeholder [[{pid}]] 不在原表中")
            continue
        row, col = coords[pid]
        col_def = next((d for d in plan_flat(plan) if d.get("placeholder_id") == pid and d.get("type") == "image"), None)
        if col_def is not None and value not in (None, ""):
            resolved = resolve_material(str(value)) if resolve_material else None
            if resolved and _embed_image(ws, resolved[0], row, col):
                ws.cell(row=row, column=col).value = None
                image_items.append((row, col, resolved[1]))
                filled_cells += 1
            else:
                ws.cell(row=row, column=col).value = f"[图片:{resolved[1] if resolved else value}]"
                filled_cells += 1
            continue
        if _write_cell(ws, row, col, value, None):
            filled_cells += 1
        else:
            empty_cells += 1

    # 2) 表格：按 section 分组，先插行（样式/合并平移）再写值。
    #    多表格 section（如 D.1 双表格）按占位行**降序**处理：先插下方表格的行，
    #    上方表格的坐标不受平移影响（coords 为插行前扫描值）。
    render_plans: list[tuple[int, dict[int, Any], dict[int, list[Any]]]] = []
    for section in table_sections:
        known_rows = [coords[p][0] for p in section["values"] if p in coords]
        if not known_rows:
            for pid in section["values"]:
                warnings.append(f"placeholder [[{pid}]] 不在原表中")
            continue
        placeholder_row = min(known_rows)
        render_plans.append((placeholder_row, section["columns"], section["values"]))
    for placeholder_row, columns_map, values_by_pid in sorted(render_plans, key=lambda item: -item[0]):
        max_rows = max((len(v) for v in values_by_pid.values()), default=1)
        extra = max(max_rows - 1, 0)
        if extra:
            moved_merges = _lift_merged_below(ws, placeholder_row)
            ws.insert_rows(placeholder_row + 1, amount=extra)
            _restore_merged(ws, moved_merges, placeholder_row, extra)
            for offset in range(1, extra + 1):
                source_row = ws[placeholder_row]
                target_row = ws[placeholder_row + offset]
                for source_cell, target_cell in zip(source_row, target_row):
                    _ensure_style(target_cell, source_cell)
                if ws.row_dimensions[placeholder_row].height:
                    ws.row_dimensions[placeholder_row + offset].height = ws.row_dimensions[placeholder_row].height
        for pid, values in values_by_pid.items():
            if pid not in coords:
                warnings.append(f"placeholder [[{pid}]] 不在原表中")
                continue
            row0, col = coords[pid]
            col_def = columns_map.get(pid)
            style_source = ws.cell(row=row0, column=col)
            for index, value in enumerate(values):
                row = row0 + index
                if col_def is not None and col_def.get("type") == "image" and value not in (None, ""):
                    resolved = resolve_material(str(value)) if resolve_material else None
                    if resolved and _embed_image(ws, resolved[0], row, col):
                        ws.cell(row=row, column=col).value = None
                        image_items.append((row, col, resolved[1]))
                    else:
                        ws.cell(row=row, column=col).value = f"[图片:{resolved[1] if resolved else value}]"
                    filled_cells += 1
                    continue
                if _write_cell(ws, row, col, value, style_source):
                    filled_cells += 1
                else:
                    empty_cells += 1

    wb.save(output_path)
    logger.info(
        "xlsx_render_done | filled=%d empty=%d images=%d warnings=%d",
        filled_cells, empty_cells, len(image_items), len(warnings),
    )
    return {"file_path": str(output_path), "renderer": "xlsx_template",
            "filled_cells": filled_cells, "empty_cells": empty_cells,
            "images": len(image_items), "warnings": warnings}


def plan_flat(plan: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """全部字段/列定义拍平（image 判定用）。"""
    items: list[dict[str, Any]] = []
    for section in plan.values():
        items.extend(section["fields"].values())
        items.extend(section["columns"].values())
    return items


def plan_col(plan: dict[str, dict[str, Any]], placeholder_id: int) -> Optional[dict[str, Any]]:
    """按 placeholder_id 取列定义。"""
    for section in plan.values():
        definition = section["columns"].get(placeholder_id)
        if definition is not None:
            return definition
    return None
