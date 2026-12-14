# -*- coding: utf-8 -*-
"""多标准对比服务（DR-05 确定性查表对比 / N1~N4；AI-05 数据源）。

设计要点（契约 §4.4-1）：
- **确定性查表**：限值只读 ``standard_limits``，不做任何 LLM 推断；
- 单位换算：``ppm ↔ mg/m3`` 按 25℃、1 atm 换算，系数 ``mg/m3 = ppm × M / 24.45``，
  系数（摩尔质量 M）内置常见物质表，未收录物质不做换算并在 ``unit_conversion.notes`` 说明；
- 幂等去重键：``UNIQUE(standard_system, standard_no, substance_name, limit_type, version)``。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import (
    DEFAULT_EXPIRING_DAYS,
    ErrorCode,
    HazardCategory,
    LimitSourceType,
    LimitType,
    MAX_LIMITS_PER_IMPORT,
    StandardSystem,
)
from app.core.errors import BadRequestError, BatchLimitExceededError, NotFoundError
from app.models import StandardLimit
from app.utils.logging import get_logger, log_calls
from app.utils.pagination import paginate
from app.utils.trace import get_trace_id, new_trace_id

logger = get_logger(__name__)

#: 默认参与对比的标准体系（≤5）
DEFAULT_SYSTEMS: list[str] = ["GBZ", "NIOSH", "OSHA", "ACGIH", "EN"]

#: 常见物质摩尔质量（g/mol），用于 ppm → mg/m3 换算（25℃、1 atm：24.45 L/mol）
MOLAR_MASS: dict[str, float] = {
    "苯": 78.11,
    "甲苯": 92.14,
    "二甲苯": 106.16,
    "一氧化碳": 28.01,
    "二氧化碳": 44.01,
    "硫化氢": 34.08,
    "二氧化硫": 64.07,
    "氮氧化物": 46.01,
    "臭氧": 48.00,
    "氨": 17.03,
    "甲醛": 30.03,
    "甲醇": 32.04,
    "乙醇": 46.07,
    "丙酮": 58.08,
    "氯乙烯": 62.50,
    "二氯乙烷": 98.96,
    "三氯乙烯": 131.39,
    "四氯化碳": 153.82,
    "氯": 70.90,
    "氯化氢": 36.46,
    "氰化氢": 27.03,
    "硫酸": 98.08,
    "硝酸": 63.01,
    "氢氧化钠": 40.00,
    "汽油": 95.00,
}

#: CAS 号 → 中文名（跨标准物质对齐辅助）
CAS_TO_NAME: dict[str, str] = {
    "71-43-2": "苯",
    "108-88-3": "甲苯",
    "1330-20-7": "二甲苯",
    "630-08-0": "一氧化碳",
    "124-38-9": "二氧化碳",
    "7783-06-4": "硫化氢",
    "7446-09-5": "二氧化硫",
    "10102-44-0": "氮氧化物",
    "10028-15-6": "臭氧",
    "7664-41-7": "氨",
    "50-00-0": "甲醛",
    "67-56-1": "甲醇",
    "64-17-5": "乙醇",
    "67-64-1": "丙酮",
    "75-01-4": "氯乙烯",
    "107-06-2": "二氯乙烷",
    "79-01-6": "三氯乙烯",
    "56-23-5": "四氯化碳",
    "7782-50-5": "氯",
    "7647-01-0": "氯化氢",
    "74-90-8": "氰化氢",
}

#: 换算常数（25℃、1 atm 下的理想气体摩尔体积，L/mol）
MOLAR_VOLUME = 24.45

PPM_TO_MGM3 = "ppm"
MGM3 = "mg/m3"


def new_uuid() -> str:
    import uuid

    return str(uuid.uuid4())


# ---------------------------------------------------------------- 查表
@log_calls
async def query_limits(
    session: AsyncSession,
    *,
    substance: str,
    systems: Optional[list[str]] = None,
) -> tuple[str, str, list[StandardLimit], str]:
    """按 名称 → 英文名 → CAS 号 顺序匹配限值行。

    Returns:
        ``(中文名, cas_no, 行列表, matched_by)``；``matched_by`` 为实际命中路径
        （``name`` / ``name_en`` / ``cas_no``）；查无任何体系数据抛 40401。
    """
    systems = [s for s in (systems or DEFAULT_SYSTEMS) if s]
    keyword = (substance or "").strip()
    if not keyword:
        raise BadRequestError("substance 不能为空")

    base = select(StandardLimit).where(StandardLimit.is_active.is_(True))
    if systems:
        base = base.where(StandardLimit.standard_system.in_(systems))

    # 1) 中文名**精确**优先——「苯」不得模糊命中「甲苯/二甲苯/苯乙烯」污染限值表
    rows = (
        await session.execute(base.where(StandardLimit.substance_name == keyword))
    ).scalars().all()
    matched_by = "name"
    if not rows:
        # 1b) 精确未命中再模糊兜底（matched_by 仍为 name，命中路径对用户可见）
        rows = (
            await session.execute(
                base.where(StandardLimit.substance_name.contains(keyword, autoescape=True))
            )
        ).scalars().all()
        matched_by = "name"
    if not rows:
        # 2) 英文名（大小写不敏感；手动转义 %/_ 通配符防拖库——ilike 无 autoescape 参数）
        escaped = (keyword.replace("\\", "\\\\")
                          .replace("%", "\\%")
                          .replace("_", "\\_"))
        rows = (
            await session.execute(
                base.where(StandardLimit.substance_name_en.ilike(f"%{escaped}%", escape="\\"))
            )
        ).scalars().all()
        matched_by = "name_en"
    if not rows:
        # 3) CAS 号
        rows = (
            await session.execute(base.where(StandardLimit.cas_no == keyword))
        ).scalars().all()
        matched_by = "cas_no"
    if not rows:
        raise NotFoundError(
            f"限值库中未找到该危害因素的对照数据：{substance}",
            code=ErrorCode.NOT_FOUND,
            data={"substance": substance, "systems": systems},
        )

    # 同名多行取最规范的中文名 / CAS 号（跨体系对照对齐）
    substance_name = _canonical_name(rows, keyword)
    cas_no = next((row.cas_no for row in rows if row.cas_no), None) or ""
    logger.info(
        "standard_limits_queried | substance=%s | matched_by=%s | rows=%d",
        substance_name, matched_by, len(rows),
    )
    return substance_name, cas_no, list(rows), matched_by


def _canonical_name(rows: list[StandardLimit], keyword: str) -> str:
    """取出现次数最多的中文名；无命中时回退关键词。"""
    counter: dict[str, int] = {}
    for row in rows:
        counter[row.substance_name] = counter.get(row.substance_name, 0) + 1
    if not counter:
        return keyword
    return max(counter.items(), key=lambda item: item[1])[0]


def convert_unit(
    value: float, from_unit: str, to_unit: str, substance: str
) -> tuple[Optional[float], str]:
    """ppm ↔ mg/m3 换算（25℃、1 atm）；不可换算时返回 (None, 说明)。"""
    from_unit_norm = (from_unit or "").strip().lower().replace("³", "3")
    to_unit_norm = (to_unit or "").strip().lower().replace("³", "3")
    if from_unit_norm == to_unit_norm:
        return value, ""
    molar = MOLAR_MASS.get(substance)
    if molar is None:
        return None, f"{substance} 未收录摩尔质量，ppm/mg/m3 不做自动换算"
    if from_unit_norm == "ppm" and to_unit_norm == MGM3:
        return round(value * molar / MOLAR_VOLUME, 3), f"{substance} 系数 {molar}/{MOLAR_VOLUME}={round(molar / MOLAR_VOLUME, 3)}"
    if from_unit_norm == MGM3 and to_unit_norm == "ppm":
        return round(value * MOLAR_VOLUME / molar, 3), f"{substance} 系数 {MOLAR_VOLUME}/{molar}"
    return None, f"不支持 {from_unit} → {to_unit} 换算"


def _limit_label(row: StandardLimit) -> str:
    """体系 + 限值类型的行业称谓（如 GBZ+TWA → PC-TWA）。"""
    prefix = {
        StandardSystem.GBZ.value: "PC-",
        StandardSystem.NIOSH.value: "REL-",
        StandardSystem.OSHA.value: "PEL-",
        StandardSystem.ACGIH.value: "TLV-",
        StandardSystem.EN.value: "OEL-",
    }.get(row.standard_system, "")
    return f"{prefix}{row.limit_type}"


def limit_to_item(row: StandardLimit, *, include_meta: bool = False) -> dict[str, Any]:
    item: dict[str, Any] = {
        "limit_id": row.limit_id,
        "standard_system": row.standard_system,
        "standard_no": row.standard_no,
        "limit_type": row.limit_type,
        "limit_value": row.limit_value,
        "limit_unit": row.limit_unit,
        "limit_text": row.limit_text,
        "limit_note": row.limit_note,
        "version": row.version,
        "effective_date": row.effective_date,
    }
    if include_meta:
        item.update({
            "substance_name": row.substance_name,
            "substance_name_en": row.substance_name_en,
            "cas_no": row.cas_no,
            "hazard_category": row.hazard_category,
            "source_type": row.source_type,
            "is_active": row.is_active,
            "created_at": row.created_at,
        })
    return item


def to_base_unit(row: StandardLimit, substance: str) -> tuple[Optional[float], bool, str]:
    """把限值换算为 mg/m3（可换算时），返回 (值, 是否换算, 说明)。"""
    if row.limit_value is None:
        return None, False, ""
    unit = (row.limit_unit or "").strip().lower().replace("³", "3")
    if unit == MGM3 or unit in ("", "f/ml", "f/mL", "db(a)", "dB(A)".lower(), "j/cm3", "mj/m3"):
        return row.limit_value, False, ""
    if unit == "ppm":
        converted, note = convert_unit(row.limit_value, "ppm", MGM3, substance)
        return converted, converted is not None, note
    return row.limit_value, False, ""


@log_calls
async def compare_limits(
    session: AsyncSession,
    *,
    substance: str,
    systems: Optional[list[str]] = None,
    scenario: Optional[str] = None,
    exposure_value: Optional[float] = None,
    exposure_unit: Optional[str] = None,
    task_id: Optional[str] = None,
) -> dict[str, Any]:
    """N1 多标准限值对比（确定性查表 + 单位换算 + 差异说明；不调 LLM、不落 ai_results）。"""
    del task_id  # 关联检测任务仅用于链路追溯，本服务不读取任务数据
    del scenario  # 接触场景写入差异说明上下文（P1 仅透传给 AI-05，不影响查表）
    substance_name, cas_no, rows, matched_by = await query_limits(
        session, substance=substance, systems=systems
    )

    present_systems = {row.standard_system for row in rows}
    missing = [system for system in (systems or DEFAULT_SYSTEMS) if system not in present_systems]

    conversion_notes: list[str] = []
    normalized: list[dict[str, Any]] = []
    for row in rows:
        item = limit_to_item(row)
        value, converted, note = to_base_unit(row, substance_name)
        item["limit_value_base"] = value
        if converted:
            conversion_notes.append(
                f"{row.standard_system} 原文 {row.limit_value} {row.limit_unit} 已按 25℃、1 atm 换算为 "
                f"{value} mg/m3（{note}）"
            )
        elif not note and "换算" in (row.limit_note or ""):
            # 内置数据：原文以 ppm 计，入库时已保存换算后的 mg/m3 数值（原文见 limit_text）
            conversion_notes.append(
                f"{row.standard_system} 原文以 ppm 计（{row.limit_text}），库内已按 25℃、1 atm "
                f"保存换算后的 mg/m3 数值 {row.limit_value}"
            )
        normalized.append(item)

    # 按限值类型分组对比（同类型跨体系才有可比性）
    comparison: list[dict[str, Any]] = []
    by_type: dict[str, list[dict[str, Any]]] = {}
    for item in normalized:
        if item["limit_value_base"] is not None:
            by_type.setdefault(str(item["limit_type"]), []).append(item)
    for limit_type, items in by_type.items():
        strictest = min(items, key=lambda item: item["limit_value_base"])
        loosest = max(items, key=lambda item: item["limit_value_base"])
        ratio = round(loosest["limit_value_base"] / strictest["limit_value_base"], 3) \
            if strictest["limit_value_base"] else None
        note_parts = [
            f"{loosest['standard_system']} {_limit_label_by_item(loosest)} 宽于 "
            f"{strictest['standard_system']} {_limit_label_by_item(strictest)} 约 {ratio} 倍"
            if ratio and ratio != 1 else f"{limit_type} 各体系限值一致或量级相同"
        ]
        notes = [
            f"{item['standard_system']} 标注「{item['limit_note']}」，需单独评估该途径防护"
            for item in items if item["limit_note"]
        ]
        note_parts.extend(notes[:2])
        if missing:
            note_parts.append(f"以下体系无该物质数据：{'、'.join(missing)}")
        comparison.append({
            "dimension": limit_type,
            "strictest": {"standard_system": strictest["standard_system"],
                          "limit_value": strictest["limit_value_base"],
                          "limit_unit": "mg/m3"},
            "loosest": {"standard_system": loosest["standard_system"],
                        "limit_value": loosest["limit_value_base"],
                        "limit_unit": "mg/m3"},
            "diff_ratio": ratio,
            "diff_note": "；".join(note_parts),
        })

    exposure_judgement: list[dict[str, Any]] = []
    if exposure_value is not None:
        base_value, conv_note = _normalize_exposure(exposure_value, exposure_unit, substance_name)
        if conv_note:
            conversion_notes.append(conv_note)
        if base_value is not None:
            for item in normalized:
                if item["limit_value_base"] in (None, 0):
                    continue
                ratio = round(base_value / float(item["limit_value_base"]), 3)
                exposure_judgement.append({
                    "standard_system": item["standard_system"],
                    "limit_type": item["limit_type"],
                    "exposure_value": base_value,
                    "limit_value": item["limit_value_base"],
                    "ratio": ratio,
                    "verdict": "exceed" if ratio > 1 else "compliant",
                })

    payload = {
        "substance": substance_name,
        "cas_no": cas_no,
        # G1：返回 query_limits 的实际命中路径（name / name_en / cas_no），不再按输入形态推断
        "matched_by": matched_by,
        "rows": [{k: v for k, v in item.items() if k != "limit_value_base"} for item in normalized],
        "unit_conversion": {
            "applied": bool(conversion_notes),
            "notes": "；".join(conversion_notes) or "各体系限值单位一致，未做换算",
        },
        "comparison": comparison,
        "exposure_judgement": exposure_judgement,
        "missing_systems": missing,
        "trace_id": get_trace_id() or new_trace_id(),
    }
    logger.info(
        "standard_compare_done | substance=%s | systems=%s | rows=%d | missing=%s",
        substance_name, (systems or DEFAULT_SYSTEMS), len(normalized), missing,
    )
    return payload


def _limit_label_by_item(item: dict[str, Any]) -> str:
    prefix = {"GBZ": "PC-", "NIOSH": "REL-", "OSHA": "PEL-", "ACGIH": "TLV-", "EN": "OEL-"}.get(
        str(item["standard_system"]), ""
    )
    return f"{prefix}{item['limit_type']}"


def _normalize_exposure(
    value: float, unit: Optional[str], substance: str
) -> tuple[Optional[float], str]:
    """把实测接触浓度统一为 mg/m3（仅 ppm 需要换算）。"""
    normalized = (unit or MGM3).strip().lower().replace("³", "3")
    if normalized == MGM3 or normalized in ("", "db(a)"):
        return value, ""
    if normalized == "ppm":
        converted, note = convert_unit(value, "ppm", MGM3, substance)
        if converted is None:
            return None, note
        return converted, f"实测值 {value} ppm 已换算为 {converted} mg/m3（{note}）"
    return value, ""


# ---------------------------------------------------------------- N2~N4
@log_calls
async def list_limits(
    session: AsyncSession,
    *,
    substance: Optional[str] = None,
    cas_no: Optional[str] = None,
    standard_system: Optional[str] = None,
    hazard_category: Optional[str] = None,
    limit_type: Optional[str] = None,
    standard_no: Optional[str] = None,
    is_active: bool = True,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[StandardLimit], int]:
    """N2 限值参考数据分页查询。"""
    stmt = select(StandardLimit).order_by(
        StandardLimit.substance_name.asc(), StandardLimit.standard_system.asc()
    )
    if substance:
        stmt = stmt.where(StandardLimit.substance_name.contains(substance, autoescape=True))
    if cas_no:
        stmt = stmt.where(StandardLimit.cas_no == cas_no)
    if standard_system:
        stmt = stmt.where(StandardLimit.standard_system == standard_system)
    if hazard_category:
        stmt = stmt.where(StandardLimit.hazard_category == hazard_category)
    if limit_type:
        stmt = stmt.where(StandardLimit.limit_type == limit_type)
    if standard_no:
        stmt = stmt.where(StandardLimit.standard_no.contains(standard_no, autoescape=True))
    if is_active:
        stmt = stmt.where(StandardLimit.is_active.is_(True))
    return await paginate(session, stmt, page, page_size)


@log_calls
async def upsert_limits(
    session: AsyncSession,
    *,
    items: list[dict[str, Any]],
    created_by: Optional[str] = None,
) -> dict[str, Any]:
    """N3 限值数据批量录入/导入（upsert，幂等；≤100 条/次）。

    Returns:
        ``{created, updated, skipped, errors}``
    """
    if not items:
        raise BadRequestError("items 不能为空")
    if len(items) > MAX_LIMITS_PER_IMPORT:
        raise BatchLimitExceededError(
            f"单次限值导入条数超过限制（≤{MAX_LIMITS_PER_IMPORT}），实际 {len(items)}",
            data={"limit": MAX_LIMITS_PER_IMPORT, "actual": len(items)},
        )

    created = updated = skipped = 0
    errors: list[dict[str, Any]] = []
    now = datetime.now(timezone.utc)
    # G2：本会话 autoflush=False，同批重复去重键若仅靠 DB 查重会看不到未 flush 的新插入，
    # 触发 UNIQUE 冲突（50002）。这里用内存 seen 映射 + 插入后 flush 双保险，保证「命中即更新」。
    seen: dict[tuple[str, str, str, str, str], StandardLimit] = {}
    for index, raw in enumerate(items):
        try:
            payload = _normalize_limit_payload(raw)
        except BadRequestError as exc:
            errors.append({"index": index, "code": int(exc.code), "message": exc.message})
            continue
        dedup_key = (
            payload["standard_system"], payload["standard_no"], payload["substance_name"],
            payload["limit_type"], payload["version"],
        )
        existing = seen.get(dedup_key)
        if existing is None:
            existing = (
                await session.execute(
                    select(StandardLimit).where(
                        StandardLimit.standard_system == payload["standard_system"],
                        StandardLimit.standard_no == payload["standard_no"],
                        StandardLimit.substance_name == payload["substance_name"],
                        StandardLimit.limit_type == payload["limit_type"],
                        StandardLimit.version == payload["version"],
                    )
                )
            ).scalar_one_or_none()
        if existing is None:
            row = StandardLimit(limit_id=new_uuid(), created_by=created_by, **payload)
            session.add(row)
            await session.flush()  # 立即可见，供同批后续命中
            seen[dedup_key] = row
            created += 1
        else:
            for field in ("substance_name_en", "cas_no", "hazard_category", "limit_value",
                          "limit_unit", "limit_text", "limit_note", "effective_date"):
                setattr(existing, field, payload[field])
            existing.source_type = payload["source_type"]
            existing.is_active = True
            existing.updated_at = now
            seen[dedup_key] = existing
            updated += 1
    await session.flush()
    logger.info("standard_limits_upserted | created=%d | updated=%d | errors=%d", created, updated, len(errors))
    return {"created": created, "updated": updated, "skipped": skipped, "errors": errors}


def _normalize_limit_payload(raw: dict[str, Any]) -> dict[str, Any]:
    """校验与归一化单条限值数据（``limit_value``/``limit_text`` 至少其一必填）。"""
    required = ("standard_system", "standard_no", "substance", "limit_type")
    for key in required:
        if not str(raw.get(key) or "").strip():
            raise BadRequestError(f"缺少必填字段：{key}")
    if raw.get("limit_value") is None and not str(raw.get("limit_text") or "").strip():
        raise BadRequestError("limit_value 与 limit_text 至少提供其一")

    system = str(raw["standard_system"]).strip().upper()
    if system not in StandardSystem.values():
        raise BadRequestError(f"standard_system 取值非法：{system}")
    limit_type = str(raw["limit_type"]).strip().upper()
    if limit_type not in LimitType.values():
        raise BadRequestError(f"limit_type 取值非法：{limit_type}")
    category = str(raw.get("hazard_category") or HazardCategory.CHEMICAL.value).strip().lower()
    if category not in HazardCategory.values():
        raise BadRequestError(f"hazard_category 取值非法：{category}")

    value = raw.get("limit_value")
    return {
        "standard_system": system,
        "standard_no": str(raw["standard_no"]).strip()[:64],
        "substance_name": str(raw["substance"]).strip()[:256],
        "substance_name_en": (str(raw["substance_name_en"]).strip()[:256]
                              if raw.get("substance_name_en") else None),
        "cas_no": (str(raw["cas_no"]).strip()[:32] if raw.get("cas_no") else None),
        "hazard_category": category,
        "limit_type": limit_type,
        "limit_value": float(value) if value is not None else None,
        "limit_unit": (str(raw["limit_unit"]).strip()[:32] if raw.get("limit_unit") else None),
        "limit_text": (str(raw["limit_text"]).strip()[:128] if raw.get("limit_text") else None),
        "limit_note": (str(raw["limit_note"]).strip()[:256] if raw.get("limit_note") else None),
        "version": str(raw.get("version") or "v1.0").strip()[:32],
        "effective_date": _parse_date(raw.get("effective_date")),
        "source_type": (str(raw.get("source_type") or LimitSourceType.IMPORT.value)
                        if str(raw.get("source_type") or "import") in LimitSourceType.values()
                        else LimitSourceType.IMPORT.value),
    }


def _parse_date(value: Any) -> Optional[Any]:
    if not value:
        return None
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


@log_calls
async def get_limit(session: AsyncSession, limit_id: str) -> StandardLimit:
    """按 limit_id 取限值行（40401 兜底）。"""
    row = (
        await session.execute(select(StandardLimit).where(StandardLimit.limit_id == limit_id))
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"限值数据不存在：{limit_id}", code=ErrorCode.NOT_FOUND)
    return row


@log_calls
async def deactivate_limit(session: AsyncSession, limit_id: str) -> dict[str, Any]:
    """N4 软删（is_active=false，保留追溯）。"""
    row = await get_limit(session, limit_id)
    row.is_active = False
    await session.flush()
    logger.info("standard_limit_deactivated | limit_id=%s", limit_id)
    return {"limit_id": limit_id, "is_active": False}


def expiring_days_default() -> int:
    """到期预警默认天数（供路由层引用，避免散落魔法数）。"""
    return DEFAULT_EXPIRING_DAYS
