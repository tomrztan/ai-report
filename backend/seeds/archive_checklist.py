# -*- coding: utf-8 -*-
"""内置归档资料检查清单（GC-03，依据 GBZ 331—2024 5.2.10 条，ARC-01~ARC-12）。

字段与 ``archive_checklist_items`` 表对齐：
- ``match_type``：auto_template（按模板 category）/ auto_report（按报告类型）/
  auto_material（按已解析资料关键字）/ manual（人工确认）；
- ``match_rule``：自动判定规则（``{template_category, report_type, material_keyword, min_count}``），
  服务端据此自动判 ``present``。

机构可在 Q5~Q7 端点按需增删改（配置驱动，不硬编码）。
"""

from __future__ import annotations

from typing import Any

BUILTIN_ARCHIVE_CHECKLIST: list[dict[str, Any]] = [
    {
        "item_code": "ARC-01",
        "item_name": "检测委托协议书/合同",
        "clause_no": "5.2.10",
        "is_required": True,
        "sort_no": 1,
        "match_type": "auto_material",
        "match_rule": {"material_keyword": "委托协议", "min_count": 1},
        "is_active": True,
    },
    {
        "item_code": "ARC-02",
        "item_name": "现场调查与现场陪同记录",
        "clause_no": "5.2.10",
        "is_required": True,
        "sort_no": 2,
        "match_type": "auto_material",
        "match_rule": {"material_keyword": "现场调查", "min_count": 1},
        "is_active": True,
    },
    {
        "item_code": "ARC-03",
        "item_name": "现场采样计划",
        "clause_no": "5.2.10",
        "is_required": True,
        "sort_no": 3,
        "match_type": "auto_report",
        "match_rule": {"report_type": "sampling_plan"},
        "is_active": True,
    },
    {
        "item_code": "ARC-04",
        "item_name": "采样原始记录",
        "clause_no": "5.2.10",
        "is_required": True,
        "sort_no": 4,
        "match_type": "auto_report",
        "match_rule": {"report_type": "sampling_record"},
        "is_active": True,
    },
    {
        "item_code": "ARC-05",
        "item_name": "样品交接单",
        "clause_no": "5.2.10",
        "is_required": True,
        "sort_no": 5,
        "match_type": "auto_report",
        "match_rule": {"report_type": "sample_handover"},
        "is_active": True,
    },
    {
        "item_code": "ARC-06",
        "item_name": "实验室原始记录（含仪器打印条/谱图）",
        "clause_no": "5.2.10",
        "is_required": True,
        "sort_no": 6,
        "match_type": "auto_report",
        "match_rule": {"report_type": "lab_record"},
        "is_active": True,
    },
    {
        "item_code": "ARC-07",
        "item_name": "检测报告正本",
        "clause_no": "5.2.10",
        "is_required": True,
        "sort_no": 7,
        "match_type": "auto_report",
        "match_rule": {"report_type": "detection_report"},
        "is_active": True,
    },
    {
        "item_code": "ARC-08",
        "item_name": "评价/结论相关资料（评价报告或结论说明）",
        "clause_no": "5.2.10",
        "is_required": False,
        "sort_no": 8,
        "match_type": "auto_template",
        "match_rule": {"template_category": "report"},
        "is_active": True,
    },
    {
        "item_code": "ARC-09",
        "item_name": "用人单位反馈与整改资料",
        "clause_no": "5.2.10",
        "is_required": False,
        "sort_no": 9,
        "match_type": "auto_material",
        "match_rule": {"material_keyword": "反馈", "min_count": 1},
        "is_active": True,
    },
    {
        "item_code": "ARC-10",
        "item_name": "质量内控记录（采样/检测质控与空白对照）",
        "clause_no": "5.2.10",
        "is_required": True,
        "sort_no": 10,
        "match_type": "auto_material",
        "match_rule": {"material_keyword": "质控", "min_count": 1},
        "is_active": True,
    },
    {
        "item_code": "ARC-11",
        "item_name": "仪器检定/校准证书复印件",
        "clause_no": "5.2.10",
        "is_required": True,
        "sort_no": 11,
        "match_type": "auto_material",
        "match_rule": {"material_keyword": "检定证书", "min_count": 1},
        "is_active": True,
    },
    {
        "item_code": "ARC-12",
        "item_name": "归档资料清单与移交签字表",
        "clause_no": "5.2.10",
        "is_required": True,
        "sort_no": 12,
        "match_type": "manual",
        "match_rule": {},
        "is_active": True,
    },
]
