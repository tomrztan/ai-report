# -*- coding: utf-8 -*-
"""合规检查服务（GC-01 内容 5.2.8.4 / GC-02 签名盖章 5.2.9 / GC-03 归档资料 5.2.10 /
GC-04 合规检查报告）。

P1 变更（契约 F1 扩展点 + Q 组）：
- 检查结果**持久化**到 ``compliance_checks``（一次检查一条记录，历史保留可追溯），
  响应新增 ``check_id`` 与逐项明细；
- 新增 ``check_type=archive``：按 ``archive_checklist_items`` 清单自动比对
  （模板 category / 报告类型 / 已解析资料关键字）+ 人工确认项；清单无启用项返回 42203；
- GC-04：汇总检查记录生成合规检查报告（复用 ``reports`` 表，``report_type=compliance_report``）。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import (
    GBZ331_ARCHIVE_RULE_NO,
    GBZ331_CONTENT_RULE_NO,
    GBZ331_REPORT_REQUIRED_FIELDS,
    GBZ331_SIGNATURE_FIELDS,
    GBZ331_SIGNATURE_RULE_NO,
    GenerationStatus,
    Severity,
)
from app.core.errors import ArchiveChecklistEmptyError, BadRequestError, NotFoundError
from app.core import object_storage
from app.core.template_engine import TemplateEngine
from app.core.tenant import apply_tenant_filter, tenant_values
from app.models import (
    AiResult,
    ArchiveChecklistItem,
    ComplianceCheck,
    DetectionTask,
    RawMaterial,
    Report,
    Template,
)
from app.services.form_generation_service import new_uuid
from app.utils.logging import get_logger, log_calls
from app.utils.pagination import paginate
from app.utils.trace import get_trace_id, new_trace_id

logger = get_logger(__name__)

_ENGINE = TemplateEngine()


def check_to_item(check: ComplianceCheck) -> dict[str, Any]:
    """Q1 items / Q3 详情响应结构。"""
    return {
        "check_id": check.check_id,
        "report_id": check.report_id,
        "task_id": check.task_id,
        "check_type": check.check_type,
        "rule_no": check.rule_no,
        "checklist_version": check.checklist_version,
        "passed": check.passed,
        "total_items": check.total_items,
        "passed_items": check.passed_items,
        "complete_ratio": check.complete_ratio,
        "result": check.result,
        "issues": check.issues,
        "checked_by": check.checked_by,
        # checked_at 会进入 reports.content（JSON 列快照），必须为字符串
        "checked_at": check.checked_at.isoformat(timespec="seconds") if check.checked_at else None,
        "trace_id": check.trace_id,
    }


@log_calls
async def run_checks(
    session: AsyncSession,
    *,
    report_id: Optional[str] = None,
    check_types: Optional[list[str]] = None,
    task_id: Optional[str] = None,
    persist: bool = False,
    checked_by: Optional[str] = None,
) -> dict[str, Any]:
    """执行合规检查（F1 / Q1）。

    Args:
        report_id: 被检查报告（content/signature 必填其一）。
        check_types: content / signature / archive。
        task_id: 归档检查主体（archive 必填，Q1 请求体）；省略时从报告回溯任务。
        persist: True 时把检查记录写入 ``compliance_checks``（Q1）；报告生成期间的
            内嵌检查传 False，避免生成过程产生多余检查记录。
        checked_by: 执行人（系统自动为 system）。

    Returns:
        ``{report_id, task_id, passed, checks, items, trace_id}``（``checks`` 为 P0 兼容别名）。
    """
    report: Optional[Report] = None
    if report_id:
        report = (
            await session.execute(
                # MT-B1 S4：被检查报告按租户过滤（跨租户 report_id 直连统一 404）
                apply_tenant_filter(select(Report).where(Report.report_id == report_id), Report)
            )
        ).scalar_one_or_none()
        if report is None:
            raise NotFoundError(f"报告不存在：{report_id}")
        task_id = task_id or report.task_id

    content = await _load_report_content(session, report) if report is not None else {}
    items: list[dict[str, Any]] = []
    for check_type in check_types or []:
        if check_type == "content":
            if report is None:
                raise BadRequestError("content 检查必须提供 report_id")
            items.append(await _check_content(session, report, content))
        elif check_type == "signature":
            if report is None:
                raise BadRequestError("signature 检查必须提供 report_id")
            items.append(_check_signature(content))
        elif check_type == "archive":
            items.append(await _check_archive(session, task_id=task_id))
        else:
            raise BadRequestError(f"不支持的检查类型：{check_type}")

    if persist:
        now = datetime.now(timezone.utc)
        for item in items:
            row = ComplianceCheck(
                check_id=new_uuid(),
                report_id=report.report_id if report is not None else None,
                task_id=task_id,
                check_type=item["check_type"],
                rule_no=item.get("rule_no"),
                checklist_version=item.get("checklist_version"),
                passed=bool(item["passed"]),
                total_items=int(item.get("total_items") or 0),
                passed_items=int(item.get("passed_items") or 0),
                complete_ratio=item.get("complete_ratio"),
                result=item.get("result") or {},
                issues=item.get("issues") or [],
                checked_by=checked_by or "system",
                checked_at=now,
                trace_id=get_trace_id() or new_trace_id(),
                # MT-B2 S-03：检查记录落租户归属（auth-off / 系统任务空 dict 行为不变）
                **tenant_values(ComplianceCheck),
            )
            session.add(row)
            item["check_id"] = row.check_id
            item["checked_at"] = row.checked_at
            item["trace_id"] = row.trace_id
        await session.flush()

    passed = all(item["passed"] for item in items)
    trace_id = get_trace_id() or new_trace_id()
    logger.info(
        "compliance_checked | report_id=%s | task_id=%s | passed=%s | types=%s | persisted=%s",
        report_id, task_id, passed, check_types, persist,
    )
    return {
        "report_id": report_id,
        "task_id": task_id,
        "passed": passed,
        "items": items,
        # P0 兼容别名：旧客户端读取 ``checks`` 字段不受影响
        "checks": items,
        "trace_id": trace_id,
    }


# ---------------------------------------------------------------- 检查记录查询（Q2/Q3）
@log_calls
async def list_checks(
    session: AsyncSession,
    *,
    task_id: Optional[str] = None,
    report_id: Optional[str] = None,
    check_type: Optional[str] = None,
    passed: Optional[bool] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    trace_id: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[ComplianceCheck], int]:
    """Q2 检查记录分页列表。

    MT-B2 S-03：严格租户过滤（检查记录为租户私有数据，无平台共享行）。
    """
    stmt = apply_tenant_filter(
        select(ComplianceCheck).order_by(ComplianceCheck.created_at.desc()), ComplianceCheck,
    )
    if task_id:
        stmt = stmt.where(ComplianceCheck.task_id == task_id)
    if report_id:
        stmt = stmt.where(ComplianceCheck.report_id == report_id)
    if check_type:
        stmt = stmt.where(ComplianceCheck.check_type == check_type)
    if passed is not None:
        stmt = stmt.where(ComplianceCheck.passed.is_(passed))
    if trace_id:
        stmt = stmt.where(ComplianceCheck.trace_id == trace_id)
    started = _parse_date(start_date)
    if started is not None:
        stmt = stmt.where(ComplianceCheck.created_at >= started)
    ended = _parse_date(end_date)
    if ended is not None:
        stmt = stmt.where(ComplianceCheck.created_at <= ended)
    return await paginate(session, stmt, page, page_size)


@log_calls
async def get_check(session: AsyncSession, check_id: str) -> ComplianceCheck:
    """Q3 检查记录详情，不存在抛 40401。

    MT-B2 S-03：严格租户过滤，跨租户/不存在统一「检查记录不存在」404。
    """
    row = (
        await session.execute(
            apply_tenant_filter(
                select(ComplianceCheck).where(ComplianceCheck.check_id == check_id), ComplianceCheck,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"检查记录不存在：{check_id}")
    return row


@log_calls
async def latest_checks_by_type(
    session: AsyncSession, task_id: str, check_types: Optional[list[str]] = None
) -> list[ComplianceCheck]:
    """Q8 缺省取该任务最近一次各类检查。"""
    wanted = check_types or ["content", "signature", "archive"]
    rows: list[ComplianceCheck] = []
    for check_type in wanted:
        row = (
            await session.execute(
                # MT-B2 S-03：严格租户过滤（跨租户 task_id 的检查记录不可见）
                apply_tenant_filter(
                    select(ComplianceCheck)
                    .where(ComplianceCheck.task_id == task_id, ComplianceCheck.check_type == check_type)
                    .order_by(ComplianceCheck.created_at.desc())
                    .limit(1),
                    ComplianceCheck,
                )
            )
        ).scalar_one_or_none()
        if row is not None:
            rows.append(row)
    return rows


# ---------------------------------------------------------------- 内容解析
async def _load_report_content(session: AsyncSession, report: Report) -> dict[str, Any]:
    """取报告内容：优先 reports.content，其次来源 AI 结果填充数据（扁平化）。"""
    if report.content:
        flattened = _ENGINE.extract_field_values(report.content)
        if flattened:
            return flattened
    if report.result_id:
        result = (
            await session.execute(select(AiResult).where(AiResult.result_id == report.result_id))
        ).scalar_one_or_none()
        if result is not None:
            return _ENGINE.extract_field_values(result.content or {})
    return {}


async def _check_content(
    session: AsyncSession, report: Report, values: dict[str, Any]
) -> dict[str, Any]:
    """GC-01：报告必填要素检查（5.2.8.4）。"""
    required = list(GBZ331_REPORT_REQUIRED_FIELDS)
    # 模板若声明 compliance_refs，则以模板声明为准补充检查字段
    if report.template_id:
        from app.services.form_generation_service import get_template

        try:
            template = await get_template(session, report.template_id, include_inactive=True)
            for ref in (template.schema_json or {}).get("compliance_refs", []) or []:
                if ref.get("rule_no") == GBZ331_CONTENT_RULE_NO:
                    for field_key in ref.get("fields", []) or []:
                        if field_key and all(item["key"] != field_key for item in required):
                            required.append({"key": field_key, "label": field_key})
        except NotFoundError:
            logger.warning("compliance_template_missing | template_id=%s", report.template_id)

    issues: list[dict[str, Any]] = []
    result: list[dict[str, Any]] = []
    for item in required:
        value = values.get(item["key"])
        present = value not in (None, "")
        result.append({"item_code": item["key"], "item_name": item["label"],
                       "required": True, "present": present, "evidence": {}, "remark": ""})
        if not present:
            issues.append({
                "field": item["key"],
                "message": f"缺少 GBZ 331—2024 5.2.8.4 要求的必填要素：{item['label']}",
                "severity": Severity.ERROR.value,
            })
    return _finalize_item(
        check_type="content",
        rule_no=GBZ331_CONTENT_RULE_NO,
        result=result,
        issues=issues,
        key_of=lambda entry: entry["item_code"],
    )


def _check_signature(values: dict[str, Any]) -> dict[str, Any]:
    """GC-02：编写人/审核人/签发人签名及公章检查（5.2.9）。"""
    issues: list[dict[str, Any]] = []
    result: list[dict[str, Any]] = []
    for item in GBZ331_SIGNATURE_FIELDS:
        value = values.get(item["key"])
        present = value not in (None, "")
        result.append({"item_code": item["key"], "item_name": item["label"],
                       "required": True, "present": present, "evidence": {}, "remark": ""})
        if not present:
            issues.append({
                "field": item["key"],
                "message": f"缺少 5.2.9 要求的{item['label']}",
                "severity": Severity.ERROR.value,
            })
    seal_present = values.get("signature_images") not in (None, "", []) or values.get("official_seal") not in (
        None, ""
    )
    result.append({"item_code": "official_seal", "item_name": "公章", "required": True,
                   "present": seal_present, "evidence": {}, "remark": ""})
    if not seal_present:
        issues.append({
            "field": "official_seal",
            "message": "未检测到公章（需在报告中加盖检验检测专用章或公章）",
            "severity": Severity.ERROR.value,
        })
    return _finalize_item(
        check_type="signature",
        rule_no=GBZ331_SIGNATURE_RULE_NO,
        result=result,
        issues=issues,
        key_of=lambda entry: entry["item_code"],
    )


# ---------------------------------------------------------------- GC-03 归档检查
async def _check_archive(session: AsyncSession, *, task_id: Optional[str]) -> dict[str, Any]:
    """GC-03：按 ``archive_checklist_items`` 清单判定归档资料齐全性（5.2.10）。"""
    items = (
        await session.execute(
            select(ArchiveChecklistItem)
            .where(ArchiveChecklistItem.is_active.is_(True))
            .order_by(ArchiveChecklistItem.sort_no.asc())
        )
    ).scalars().all()
    if not items:
        raise ArchiveChecklistEmptyError(
            "归档检查清单未配置（archive_checklist_items 无启用项），请先执行 seeds 或配置清单",
            data={"clause_no": GBZ331_ARCHIVE_RULE_NO},
        )
    if not task_id:
        raise BadRequestError("archive 检查必须提供 task_id（归档资料按任务聚合）")

    task = (
        await session.execute(
            # MT-B1 S4：归档检查主体任务按租户过滤
            apply_tenant_filter(select(DetectionTask).where(DetectionTask.task_id == task_id), DetectionTask)
        )
    ).scalar_one_or_none()
    if task is None:
        raise NotFoundError(f"检测任务不存在：{task_id}")

    materials = (
        await session.execute(
            apply_tenant_filter(select(RawMaterial).where(RawMaterial.task_id == task_id), RawMaterial)
        )
    ).scalars().all()
    reports = (
        await session.execute(
            apply_tenant_filter(select(Report).where(Report.task_id == task_id), Report)
        )
    ).scalars().all()
    templates: dict[str, Template] = {}
    for row in reports:
        if row.template_id and row.template_id not in templates:
            found = (
                await session.execute(select(Template).where(Template.template_id == row.template_id))
            ).scalar_one_or_none()
            if found is not None:
                templates[row.template_id] = found

    result: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    for item in items:
        present: Optional[bool]
        evidence: dict[str, Any] = {}
        remark = ""
        rule = item.match_rule or {}
        if item.match_type == "auto_template":
            target_category = rule.get("template_category") or item.item_code
            matched = [row for row in reports if _template_category(templates, row) == target_category]
            present = bool(matched)
            evidence = {"report_id": matched[0].report_id} if matched else {}
            remark = "" if matched else f"未检索到 category={target_category} 的模板产物"
        elif item.match_type == "auto_report":
            target_type = rule.get("report_type") or item.item_code
            matched = [row for row in reports if row.report_type == target_type]
            present = bool(matched)
            evidence = {"report_id": matched[0].report_id} if matched else {}
            remark = "" if matched else f"未检索到 report_type={target_type} 的报告"
        elif item.match_type == "auto_material":
            keyword = str(rule.get("material_keyword") or item.item_name)
            min_count = int(rule.get("min_count") or 1)
            matched = [
                row for row in materials
                if keyword in (row.parsed_content or "") or keyword in (row.filename or "")
            ]
            present = len(matched) >= min_count
            evidence = {"material_id": matched[0].material_id} if matched else {}
            remark = "" if present else f"未检索到含「{keyword}」的已解析资料（需 ≥{min_count} 份）"
        else:  # manual：人工确认项，present=null 由前端待办闭环
            present = None
            remark = "人工确认项：请核对纸质/电子档案后确认"

        result.append({
            "item_code": item.item_code,
            "item_name": item.item_name,
            "required": bool(item.is_required),
            "present": present,
            "evidence": evidence,
            "remark": remark,
        })
        if present is False and item.is_required:
            issues.append({
                "field": item.item_code,
                "item_code": item.item_code,
                "message": f"缺少必备归档资料：{item.item_name}",
                "severity": Severity.ERROR.value,
            })
        elif present is None and item.is_required:
            issues.append({
                "field": item.item_code,
                "item_code": item.item_code,
                "message": f"待人工确认：{item.item_name}",
                "severity": Severity.WARNING.value,
            })

    checked = _finalize_item(
        check_type="archive",
        rule_no=GBZ331_ARCHIVE_RULE_NO,
        result=result,
        issues=issues,
        key_of=lambda entry: entry["item_code"],
        checklist_version=datetime.now(timezone.utc).strftime("%Y%m%d"),
    )
    logger.info(
        "archive_check_done | task_id=%s | total=%d | present=%d | ratio=%s",
        task_id, checked["total_items"], checked["passed_items"], checked["complete_ratio"],
    )
    return checked


def _template_category(templates: dict[str, Template], report: Report) -> Optional[str]:
    template = templates.get(report.template_id or "")
    return template.category if template is not None else None


def _finalize_item(
    *,
    check_type: str,
    rule_no: str,
    result: list[dict[str, Any]],
    issues: list[dict[str, Any]],
    key_of: Any,
    checklist_version: Optional[str] = None,
) -> dict[str, Any]:
    """统一计算 total_items / passed_items / complete_ratio / passed。"""
    total = len(result)
    passed_items = sum(1 for entry in result if entry.get("present") is True)
    ratio = round(passed_items / total, 4) if total else None
    hard_issues = [issue for issue in issues if issue.get("severity") == Severity.ERROR.value]
    return {
        "check_type": check_type,
        "rule_no": rule_no,
        "checklist_version": checklist_version,
        "passed": not hard_issues,
        "total_items": total,
        "passed_items": passed_items,
        "complete_ratio": ratio,
        "result": result,
        "issues": issues,
    }


def _parse_date(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value)[:19])
    except ValueError:
        try:
            return datetime.strptime(str(value)[:10], "%Y-%m-%d")
        except ValueError:
            return None


# ---------------------------------------------------------------- 清单配置（Q4~Q7）
def checklist_item_to_item(row: ArchiveChecklistItem) -> dict[str, Any]:
    """Q4 items / Q5/Q6 响应结构。"""
    return {
        "item_id": row.item_id,
        "item_code": row.item_code,
        "item_name": row.item_name,
        "clause_no": row.clause_no,
        "is_required": row.is_required,
        "sort_no": row.sort_no,
        "match_type": row.match_type,
        "match_rule": row.match_rule,
        "is_active": row.is_active,
    }


@log_calls
async def list_checklist_items(
    session: AsyncSession, *, is_active: bool = True
) -> list[ArchiveChecklistItem]:
    """Q4 归档检查清单配置（sort_no 升序）。"""
    stmt = select(ArchiveChecklistItem).order_by(ArchiveChecklistItem.sort_no.asc())
    if is_active:
        stmt = stmt.where(ArchiveChecklistItem.is_active.is_(True))
    rows = (await session.execute(stmt)).scalars().all()
    return list(rows)


@log_calls
async def get_checklist_item(session: AsyncSession, item_id: str) -> ArchiveChecklistItem:
    """按 item_id 取清单项（40401 兜底）。"""
    row = (
        await session.execute(select(ArchiveChecklistItem).where(ArchiveChecklistItem.item_id == item_id))
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"归档检查清单项不存在：{item_id}")
    return row


@log_calls
async def create_checklist_item(
    session: AsyncSession, *, payload: dict[str, Any], item_code: Optional[str] = None
) -> ArchiveChecklistItem:
    """Q5 新增清单项（item_code 缺省自动生成 ARC-XXX）。"""
    existing_codes = (
        await session.execute(select(ArchiveChecklistItem.item_code))
    ).scalars().all()
    code = item_code or _next_item_code(set(existing_codes))
    if code in set(existing_codes):
        raise BadRequestError(f"清单项编码已存在：{code}")
    row = ArchiveChecklistItem(
        item_id=new_uuid(),
        item_code=code,
        item_name=payload["item_name"],
        clause_no=payload.get("clause_no") or GBZ331_ARCHIVE_RULE_NO,
        is_required=bool(payload.get("is_required", True)),
        sort_no=int(payload.get("sort_no") or 0),
        match_type=payload.get("match_type") or "manual",
        match_rule=payload.get("match_rule") or {},
        is_active=bool(payload.get("is_active", True)),
    )
    session.add(row)
    await session.flush()
    logger.info("archive_checklist_item_created | item_code=%s", row.item_code)
    return row


def _next_item_code(existing: set[str]) -> str:
    """生成下一个 ARC-XX 编码。"""
    numbers = []
    for code in existing:
        if isinstance(code, str) and code.startswith("ARC-") and code[4:].isdigit():
            numbers.append(int(code[4:]))
    return f"ARC-{(max(numbers) + 1) if numbers else len(existing) + 1:02d}"


@log_calls
async def update_checklist_item(
    session: AsyncSession, item_id: str, *, payload: dict[str, Any]
) -> ArchiveChecklistItem:
    """Q6 更新清单项（名称/必填性/自动判定规则/启用）。"""
    row = await get_checklist_item(session, item_id)
    for field in ("item_name", "clause_no", "is_required", "sort_no", "match_type", "match_rule", "is_active"):
        if field in payload and payload[field] is not None:
            setattr(row, field, payload[field])
    await session.flush()
    return row


@log_calls
async def delete_checklist_item(session: AsyncSession, item_id: str) -> dict[str, Any]:
    """Q7 删除清单项（物理删除，配置类数据；已生成的检查记录不受影响）。"""
    row = await get_checklist_item(session, item_id)
    code = row.item_code
    await session.delete(row)
    await session.flush()
    return {"item_id": item_id, "item_code": code, "deleted": True}


# ---------------------------------------------------------------- GC-04 合规报告
@log_calls
async def create_compliance_report(
    session: AsyncSession,
    *,
    task_id: str,
    check_ids: Optional[list[str]] = None,
    report_title: Optional[str] = None,
    file_format: str = "pdf",
    generated_by: Optional[str] = None,
) -> dict[str, Any]:
    """Q8 生成合规检查报告（GC-04）：汇总检查结论 → ``reports.report_type=compliance_report``。

    检查快照固化到 ``reports.content``，检查记录后续删除不影响已生成报告。
    """
    task = (
        await session.execute(
            # MT-B1 S4：合规报告主体任务按租户过滤（跨租户 task_id 直连统一 404）
            apply_tenant_filter(select(DetectionTask).where(DetectionTask.task_id == task_id), DetectionTask)
        )
    ).scalar_one_or_none()
    if task is None:
        raise NotFoundError(f"检测任务不存在：{task_id}")

    if check_ids:
        checks: list[ComplianceCheck] = []
        for check_id in check_ids:
            row = await get_check(session, check_id)
            # G9：检查记录必须属于该任务，避免把其他任务的检查快照混入合规报告
            if row.task_id != task_id:
                raise BadRequestError(
                    f"检查记录 {check_id} 不属于任务 {task_id}",
                    data={"check_id": check_id, "check_task_id": row.task_id, "task_id": task_id},
                )
            checks.append(row)
    else:
        checks = await latest_checks_by_type(session, task_id)
    if not checks:
        raise BadRequestError(
            "该任务暂无合规检查记录，请先执行 Q1 检查（content/signature/archive）",
            data={"task_id": task_id},
        )

    items = [check_to_item(row) for row in checks]
    passed = all(item["passed"] for item in items)
    ratios = [item["complete_ratio"] for item in items if item["complete_ratio"] is not None]
    complete_ratio = round(sum(ratios) / len(ratios), 4) if ratios else None
    now = datetime.now(timezone.utc)
    snapshot = {
        "title": report_title or f"{task.client_name} 合规检查报告",
        "report_type": "compliance_report",
        "task_id": task_id,
        "task_no": task.task_no,
        "client_name": task.client_name,
        "checks": items,
        "passed": passed,
        "complete_ratio": complete_ratio,
        "summary": _compliance_summary(items, passed),
        "generated_at": now.isoformat(timespec="seconds"),
    }

    report = Report(
        report_id=new_uuid(),
        task_id=task_id,
        template_id=None,
        result_id=None,
        report_type="compliance_report",
        title=snapshot["title"],
        generation_status=GenerationStatus.PENDING.value,
        file_format=file_format if file_format in ("pdf", "docx") else "pdf",
        content=snapshot,
        generated_by=generated_by or "system",
        trace_id=get_trace_id() or new_trace_id(),
    )
    session.add(report)
    await session.flush()
    await generate_compliance_report_file(session, report)
    await session.flush()
    logger.info(
        "compliance_report_created | report_id=%s | task_id=%s | passed=%s | checks=%d",
        report.report_id, task_id, passed, len(items),
    )
    return {
        "report_id": report.report_id,
        "report_type": "compliance_report",
        "generation_status": report.generation_status,
        "source_check_ids": [row.check_id for row in checks],
        "passed": passed,
        "complete_ratio": complete_ratio,
        "download_url": f"/api/reports/{report.report_id}/download",
        "trace_id": report.trace_id,
    }


def _compliance_summary(items: list[dict[str, Any]], passed: bool) -> str:
    """合规结论摘要（规则式，供报告正文与审核侧引用）。"""
    failed_types = [item["check_type"] for item in items if not item["passed"]]
    ratio_text = "、".join(
        f"{item['check_type']} {int((item['complete_ratio'] or 0) * 100)}%"
        for item in items if item["complete_ratio"] is not None
    )
    if passed:
        return f"各项合规检查全部通过（{ratio_text}）。"
    return f"检查未通过项：{'、'.join(failed_types)}；各项齐全率/通过率：{ratio_text}。"


async def generate_compliance_report_file(session: AsyncSession, report: Report) -> Report:
    """渲染合规检查报告文件（pdf/docx；xlsx 不适用，自动回退 pdf）。"""
    from app.core.export_renderer import render_report_to_docx
    from app.core.pdf_renderer import render_html_to_pdf

    report.generation_status = GenerationStatus.GENERATING.value
    content = dict(report.content or {})
    try:
        from app.config import get_settings

        import os as _os

        settings_dir = get_settings().report_dir
        if report.file_format == "docx":
            output_path = _os.path.join(settings_dir, f"{report.report_id}.docx")
            rendered = await _to_thread(
                render_report_to_docx,
                title=report.title or "合规检查报告",
                report_type="compliance_report",
                task_no=content.get("task_no"),
                client_name=content.get("client_name"),
                filled_data={"sections": _compliance_sections(content)},
                compliance={"checks": []},
                output_path=output_path,
            )
        else:
            from app.core.export_renderer import render_report_html

            output_path = _os.path.join(settings_dir, f"{report.report_id}.pdf")
            html = render_report_html(
                title=report.title or "合规检查报告",
                report_type="compliance_report",
                task_no=content.get("task_no"),
                client_name=content.get("client_name"),
                filled_data={"sections": _compliance_sections(content)},
                compliance={"checks": []},
            )
            rendered = await _to_thread(render_html_to_pdf, html, output_path, report.title or "合规检查报告")
        report.file_path = rendered["file_path"]
        report.file_size = rendered["file_size"]
        object_storage.replicate(report.file_path)  # minio 模式：合规报告产物同步对象存储
        report.generation_status = GenerationStatus.GENERATED.value
        report.generated_at = datetime.now(timezone.utc)
        content["renderer"] = rendered["renderer"]
        report.content = content
    except Exception as exc:  # noqa: BLE001 - 渲染失败落库为 failed（检查结论仍在 content 中）
        report.generation_status = GenerationStatus.FAILED.value
        content["error_message"] = str(exc)[:1000]
        report.content = content
        logger.exception("compliance_report_render_failed | report_id=%s", report.report_id)
    return report


def _compliance_sections(content: dict[str, Any]) -> list[dict[str, Any]]:
    """把合规检查快照转换为与模板同构的章节结构（供 docx/pdf 渲染复用）。

    Note:
        ``fields`` 必须为 ``{key: value}`` 字典（导出/HTML 渲染按字典序遍历输出）。
    """
    sections: list[dict[str, Any]] = [{
        "key": "overview",
        "title": "一、检查结论概览",
        "fields": {
            "task_no": str(content.get("task_no") or "—"),
            "client_name": str(content.get("client_name") or "—"),
            "conclusion": "通过" if content.get("passed") else "未通过",
            "complete_ratio": f"{int((content.get('complete_ratio') or 0) * 100)}%",
            "checked_at": str(content.get("generated_at") or "—"),
        },
        "table": None,
    }]
    for index, check in enumerate(content.get("checks") or [], start=1):
        columns = [
            {"key": "item_code", "label": "检查项", "type": "string"},
            {"key": "item_name", "label": "名称", "type": "string"},
            {"key": "required", "label": "必备", "type": "string"},
            {"key": "present", "label": "结论", "type": "string"},
            {"key": "remark", "label": "备注", "type": "string"},
        ]
        rows = [
            {
                "item_code": str(entry.get("item_code")),
                "item_name": str(entry.get("item_name")),
                "required": "是" if entry.get("required") else "否",
                "present": {True: "齐备", False: "缺失", None: "待人工确认"}.get(entry.get("present"), "—"),
                "remark": str(entry.get("remark") or ""),
            }
            for entry in (check.get("result") or [])
        ]
        sections.append({
            "key": f"check_{index}",
            "title": f"第{index}项、{check.get('check_type')} 检查明细"
                     f"（{'通过' if check.get('passed') else '未通过'}）",
            "fields": {},
            "table": {"columns": columns, "rows": rows},
        })
    return sections


async def _to_thread(func: Any, **kwargs: Any) -> Any:
    """渲染调用统一放入线程池（同步阻塞 IO）。"""
    import asyncio

    return await asyncio.to_thread(func, **kwargs)
