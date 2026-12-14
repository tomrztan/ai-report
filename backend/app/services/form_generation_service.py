# -*- coding: utf-8 -*-
"""表单/结果生成服务（RT-05 模板选择 / AG-05 精准填充 / FG-01~05 / AI-01~04 落库）。"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import (
    AuditOperation,
    ErrorCode,
    GenerationType,
    LogResult,
    ReviewStatus,
    ReviewStrategy,
    TriggerType,
)
from app.core.errors import AppException, BatchLimitExceededError, NotFoundError
from app.core.template_engine import FIELD_SYNONYMS, FieldMappingItem, TemplateEngine, key_values_to_structured
from app.core.tenant import apply_tenant_filter, tenant_values
from app.models import AiResult, AuditLog, DetectionTask, Template
from app.services import detection_task_service as task_service
from app.services.confidence_service import ConfidenceService
from app.services.llm_extract_service import (
    extract_missing_fields,
    llm_mapping_detail,
    still_pending_fields,
)
from app.services.llm_log_service import log_tenant_id
from app.utils.logging import get_logger, log_calls
from app.utils.trace import get_trace_id, new_trace_id

logger = get_logger(__name__)

_ENGINE = TemplateEngine()
_CONFIDENCE = ConfidenceService()

# G4：必填字段缺失时的置信度上限（低于 0.85 → 强制人工审核；与 AuditorWorker 保持一致）
_REQUIRED_MISSING_SCORE_CAP = 0.84

# fill_stats 低置信字段口径：对齐置信度分级审核阈值（<0.85 需人工关注）
LOW_CONFIDENCE_THRESHOLD = 0.85


def new_uuid() -> str:
    import uuid

    return str(uuid.uuid4())


@log_calls
async def get_template(session: AsyncSession, template_id: str, *, include_inactive: bool = False) -> Template:
    """获取模板（默认排除软删除），不存在抛 40401。

    MT-B1（MT-04 混合归属）：``include_shared=True`` 租户过滤——平台内置共享模板
    （tenant_id NULL，GBZ 331 种子）全租户可读；租户自定义模板仅本租户可见
    （跨租户 id 猜测直连统一 404）。
    """
    stmt = apply_tenant_filter(
        select(Template).where(Template.template_id == template_id), Template, include_shared=True,
    )
    if not include_inactive:
        stmt = stmt.where(Template.is_active.is_(True))
    template = (await session.execute(stmt)).scalar_one_or_none()
    if template is None:
        raise NotFoundError(f"模板不存在或已停用：{template_id}", code=ErrorCode.NOT_FOUND)
    return template


@log_calls
async def fill_template(
    session: AsyncSession,
    *,
    template: Template,
    task: Optional[DetectionTask],
    source_data: dict[str, Any],
    material_texts: Optional[list[str]] = None,
    generation_type: str = GenerationType.FORM.value,
    session_id: Optional[str] = None,
    trace_id: Optional[str] = None,
) -> dict[str, Any]:
    """按模板 Schema 精准填充并生成 ``ai_results`` 记录（含置信度与三级路由）。

    Returns:
        C7 结构（result_id / filled_data / confidence_* / review_* / validation_result）。
    """
    resolved_trace = trace_id or get_trace_id() or new_trace_id()
    overrides = dict(source_data.get("overrides") or {})
    # 任务基础信息自动并入（降低用户输入负担）
    if task is not None:
        overrides.setdefault("client_name", task.client_name)
        overrides.setdefault("industry_type", task.industry_type)
        overrides.setdefault("process_desc", task.process_desc)
        overrides.setdefault("detection_type", task.detection_type)
        overrides.setdefault("task_no", task.task_no)

    # 混合抽取：规则先行预判，LLM 结构化补抽未命中字段与表格行（Mock 模式自动降级为空）
    probe = _ENGINE.map_fields(template.schema_json, source_data, material_texts)
    probe_missing = [item for item in probe if item.value in (None, "")]
    has_tables = any(sec.get("table") for sec in template.schema_json.get("sections", []) or [])
    extraction: dict[str, Any] = {}
    if probe_missing or has_tables:
        extraction = await extract_missing_fields(
            schema=template.schema_json,
            skip_keys={item.key for item in probe if item.value not in (None, "")},
            user_text=str(source_data.get("text") or ""),
            material_texts=material_texts,
        )
        for key, value in (extraction.get("values") or {}).items():
            overrides.setdefault(key, value)
        for key, rows in (extraction.get("tables") or {}).items():
            overrides.setdefault(key, rows)

    fill_result = _ENGINE.fill(template.schema_json, source_data, material_texts, overrides)
    # LLM 命中条目回写映射明细，保持 per-field 置信度 evidence 链完整
    llm_values = extraction.get("values") or {}
    if llm_values:
        # 字段级证据引文（QL-01）：开关关闭时 extraction 无证据键 → None 入参 → 现状明细
        evidence_states = extraction.get("evidence_states") or {}
        evidence_quotes = extraction.get("evidence_quotes") or {}
        # 字段级置信度分档（QL-05）：开关关闭时无该键 → None 入参 → 既有常量口径
        field_confidence_map = extraction.get("field_confidence") or {}
        for entry in fill_result.mapping_details:
            if entry.get("key") in llm_values:
                entry.update(llm_mapping_detail(
                    entry["key"], entry.get("label") or entry["key"], llm_values[entry["key"]],
                    evidence_state=evidence_states.get(entry["key"]),
                    quote=evidence_quotes.get(entry["key"]),
                    field_confidence=field_confidence_map.get(entry["key"]),
                ))
    validation = _ENGINE.validate_fill(template.schema_json, fill_result.filled_data)
    score, details = _CONFIDENCE.compute(
        template.schema_json,
        fill_result.filled_data,
        mapping_items=[FieldMappingItem(**item) for item in fill_result.mapping_details],
        type_errors=fill_result.type_errors,
        # 待补清单（QL-03）：随抽取 extras 接线，按最终填充值过滤（开关关闭时抽取
        # 无该键 → 空清单 → confidence_details 不写该块）
        pending_fields=still_pending_fields(
            extraction.get("pending_fields"), fill_result.filled_data),
    )
    # G4：必填字段缺失计入失败信号 —— 分数封顶，杜绝缺必填自动通过（与 AuditorWorker 同规则）
    missing_required = list(validation.get("missing_required_fields") or [])
    if missing_required:
        details["missing_required_fields"] = missing_required
        details["required_missing_penalty"] = True
        score = round(min(score, _REQUIRED_MISSING_SCORE_CAP), 4)
        details["confidence_score"] = score
        logger.warning(
            "fill_required_missing | template_id=%s | missing=%d", template.template_id, len(missing_required)
        )
    strategy = _CONFIDENCE.route(score)
    review_status = (
        ReviewStatus.AUTO_APPROVED.value
        if strategy == ReviewStrategy.AUTO_APPROVE.value
        else ReviewStatus.PENDING.value
    )
    details["missing_fields"] = fill_result.missing_fields
    details["schema_validation"] = validation
    details["template_id"] = template.template_id
    details["template_name"] = template.name

    result = AiResult(
        result_id=new_uuid(),
        task_id=task.task_id if task else None,
        session_id=session_id,
        template_id=template.template_id,
        generation_type=generation_type,
        content=fill_result.filled_data,
        confidence_score=score,
        confidence_details=details,
        review_strategy=strategy,
        review_status=review_status,
        trace_id=resolved_trace,
        **tenant_values(AiResult),  # MT-B1：结果归属租户（fill_template 直连路径）
    )
    session.add(result)
    await session.flush()

    if strategy == ReviewStrategy.AUTO_APPROVE.value:
        session.add(
            AuditLog(
                audit_id=new_uuid(),
                tenant_id=log_tenant_id(),  # MT-B2 R3：审核留痕随租户（K4 等值过滤可命中）
                result_id=result.result_id,
                form_id=template.template_id,
                bill_no=task.task_no if task else None,
                operation=AuditOperation.AUTO_APPROVE.value,
                trigger_type=TriggerType.AUTO.value,
                operator_id="system",
                result=LogResult.SUCCESS.value,
                trace_id=resolved_trace,
            )
        )
    else:
        session.add(
            AuditLog(
                audit_id=new_uuid(),
                tenant_id=log_tenant_id(),
                result_id=result.result_id,
                form_id=template.template_id,
                bill_no=task.task_no if task else None,
                operation=AuditOperation.SUBMIT_REVIEW.value,
                trigger_type=TriggerType.AUTO.value,
                operator_id="system",
                result=LogResult.PENDING.value,
                trace_id=resolved_trace,
            )
        )
    if task is not None:
        await task_service.transition_to_filled(session, task.task_id)
    await session.flush()

    logger.info(
        "template_filled | template_id=%s | result_id=%s | confidence=%s | strategy=%s",
        template.template_id, result.result_id, score, strategy,
    )
    return {
        "result_id": result.result_id,
        "task_id": result.task_id,
        "session_id": result.session_id,
        "template_id": template.template_id,
        "generation_type": generation_type,
        "content": fill_result.filled_data,
        "filled_data": fill_result.filled_data,
        "missing_fields": fill_result.missing_fields,
        "confidence_score": score,
        "confidence_details": details,
        "review_strategy": strategy,
        "review_status": review_status,
        "trace_id": resolved_trace,
        "validation_result": validation,
    }


def _template_form_no(template: Template) -> str:
    """模板 Schema ``template_no`` → 表单编号（去 GBZ331 前缀，形如 C.1 / D1）。

    提取口径与 agent chat 通道（form_filler._collect_related_form_fields）一致：
    ``GBZ331-C1`` → ``C1``；比较时统一 ``replace('.', '').upper()`` 归一（D.1 与 D1 等价）。
    """
    schema = template.schema_json if isinstance(template.schema_json, dict) else {}
    return (
        str((schema or {}).get("template_no") or "").upper().replace("GBZ331", "").lstrip("-").strip()
    )


def _norm_form_no(form_no: str) -> str:
    """表单编号归一（去点大写；与 form_graph_service._norm_form_no 同口径）。"""
    return (form_no or "").replace(".", "").strip().upper()


def _collect_filled_fields(filled_data: Any) -> dict[str, Any]:
    """从已填结果提取非空标量字段值（首个命中优先；与 chat 通道同口径）。

    只取 ``sections[].fields``（表格行不参与跨表复用——行结构随模板而异，
    复用语义由字段 key 白名单决定，与 form_filler._collect_related_form_fields 一致）。
    """
    values: dict[str, Any] = {}
    for section in (filled_data or {}).get("sections") or []:
        if not isinstance(section, dict):
            continue
        for key, value in (section.get("fields") or {}).items():
            if key not in values and value not in (None, ""):
                values[key] = value
    return values


async def _batch_upstream_form_nos(session: AsyncSession, form_no: str) -> set[str]:
    """批量填报通道的上游表单编号集合（内置图谱 + 语义坐标系 confirmed 自定义关系）。

    语义坐标系主开关开启时合并自定义 DEPENDS_ON（失败回退内置常量，对齐 chat 通道
    form_filler._collect_related_form_fields 语义）；内置 ``upstream_form_nos`` 为
    纯内存常量查询（无 Neo4j 依赖），任何情况下可用。
    """
    from app.services import form_graph_service

    merged: list[str] = list(form_graph_service.upstream_form_nos(form_no))
    from app.config import get_settings

    if get_settings().semantic_coordinate_enabled:
        try:
            from app.services import semantic_coordinate_service

            merged = await semantic_coordinate_service.upstream_form_nos_with_custom(session, form_no)
        except Exception as exc:  # noqa: BLE001 - 自定义关系查询失败不影响既有内置图谱
            logger.warning("fill_batch_upstream_custom_degraded | form_no=%s | error=%s", form_no, exc)
            merged = list(form_graph_service.upstream_form_nos(form_no))
    return {_norm_form_no(item) for item in merged if item}


async def _merge_batch_upstream_values(
    session: AsyncSession,
    template: Template,
    filled_values: dict[str, dict[str, Any]],
    source_data: dict[str, Any],
) -> dict[str, Any]:
    """FG-05 跨表字段复用：批内已填模板（当前模板的上游）字段值并入 source_data。

    优先级语义对齐 chat 通道（form_filler._build_source）：上游值为**最低优先级**——
    只 ``setdefault`` 进 ``fields``，同名 key 不覆盖本地资料键值 / 用户显式值；
    ``overrides``（任务信息自动并入 / LLM 抽取值）与 ``text`` 完全不受影响。
    无图谱上游值时**原样返回 source_data**（同一对象），与现状逐字节一致。
    """
    if not filled_values:
        return source_data
    form_no = _template_form_no(template)
    if not form_no:
        return source_data
    upstream: set[str] = set()
    try:
        upstream = await _batch_upstream_form_nos(session, form_no)
    except Exception as exc:  # noqa: BLE001 - 图谱查询异常降级为无复用（不阻断整批）
        logger.warning("fill_batch_upstream_query_failed | template_id=%s | error=%s",
                       template.template_id, exc)
    if not upstream:
        return source_data
    values: dict[str, Any] = {}
    for filled_no, filled in filled_values.items():
        if filled_no in upstream:
            for key, value in filled.items():
                values.setdefault(key, value)
    if not values:
        return source_data
    merged = dict(source_data)
    fields = dict(source_data.get("fields") or {})
    for key, value in values.items():
        fields.setdefault(key, value)  # 最低优先级：本地键值优先，同名不覆盖
    merged["fields"] = fields
    logger.info(
        "fill_batch_upstream_reuse | template_id=%s | form_no=%s | upstream=%s | keys=%d",
        template.template_id, form_no, sorted(upstream), len(values),
    )
    return merged


@log_calls
async def fill_batch(
    session: AsyncSession,
    *,
    template_ids: list[str],
    task: Optional[DetectionTask],
    source_data: dict[str, Any],
    material_texts: Optional[list[str]] = None,
    session_id: Optional[str] = None,
    trace_id: Optional[str] = None,
) -> dict[str, Any]:
    """一键批量填充全套表单（FG-05 / LIM-02：≤ ``MAX_TEMPLATES_PER_BATCH``，超限 40002）。

    跨表字段复用（FG-05 规格明示行为，2026-12-04 缺陷修正）：循环内把已填模板的
    ``filled_data`` 经表单关联图谱**上游关系**以最低优先级并入后续模板的
    ``source_data``（对齐 agent chat 通道 ``_collect_related_form_fields`` 语义）；
    无图谱 / 无上游值时行为与现状逐字节一致。

    部分失败不阻断其余模板，失败明细随 ``failed`` 返回。
    """
    from app.config import get_settings

    settings = get_settings()
    limit = settings.max_templates_per_batch
    unique_ids = list(dict.fromkeys(template_ids))
    if len(unique_ids) > limit:
        raise BatchLimitExceededError(
            f"单次填报模板数超过限制（≤{limit}），实际 {len(unique_ids)}",
            data={"limit": limit, "actual": len(unique_ids), "message": "模板填报单次最多 20 个模板"},
        )
    items: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    # 已填模板 form_no（归一）→ 非空标量字段值（供后续模板跨表复用）
    filled_values: dict[str, dict[str, Any]] = {}
    for template_id in unique_ids:
        try:
            template = await get_template(session, template_id)
            batch_source = await _merge_batch_upstream_values(
                session, template, filled_values, source_data,
            )
            item = await fill_template(
                session,
                template=template,
                task=task,
                source_data=batch_source,
                material_texts=material_texts,
                session_id=session_id,
                trace_id=trace_id,
            )
            items.append(item)
            form_no = _template_form_no(template)
            if form_no:
                filled_values[_norm_form_no(form_no)] = _collect_filled_fields(item.get("filled_data"))
        except AppException as exc:
            # 单个模板失败（40401 / 42201 / 其他业务码）不阻断整批（FG-05）
            failed.append({"template_id": template_id, "code": int(exc.code), "message": exc.message})
            logger.warning("fill_batch_item_failed | template_id=%s | code=%s | error=%s",
                           template_id, exc.code, exc.message)
    logger.info("fill_batch_done | total=%d | ok=%d | failed=%d", len(unique_ids), len(items), len(failed))
    return {"items": items, "failed": failed}


@log_calls
async def persist_state_result(
    session: AsyncSession,
    *,
    state: Any,
    ctx: Any,
    template_row: Optional[Template],
    task_row: Optional[DetectionTask],
    result_overrides: Optional[dict[str, Any]] = None,
    append_message: bool = True,
    include_thinking: bool = True,
) -> dict[str, Any]:
    """Agent 图 ``finalize`` 节点使用：把状态机产出落库为 ``ai_results`` 并组装 result 帧。

    说明：置信度与审核策略由 ``AuditorWorker`` 在图中计算，此处只负责持久化与事件组装。
    多模板批量（AG-02）：``result_overrides`` 提供该模板的独立产出（filled_data /
    confidence_* / review_*）；``append_message`` / ``include_thinking`` 仅首个模板为 True，
    避免会话消息与思考记录重复写入。
    """
    trace = ctx.trace_id or get_trace_id() or new_trace_id()
    values: dict[str, Any] = {
        "confidence_score": state.get("confidence_score"),
        "confidence_details": state.get("confidence_details"),
        "review_strategy": state.get("review_strategy"),
        "review_status": state.get("review_status"),
        "filled_data": state.get("filled_data"),
        "empty_fields": state.get("empty_fields"),
    }
    if result_overrides:
        values.update({key: value for key, value in result_overrides.items() if value is not None})
    score = float(values.get("confidence_score") or 0.0)
    strategy = values.get("review_strategy") or _CONFIDENCE.route(score)
    review_status = values.get("review_status") or (
        ReviewStatus.AUTO_APPROVED.value if strategy == ReviewStrategy.AUTO_APPROVE.value
        else ReviewStatus.PENDING.value
    )
    details = dict(values.get("confidence_details") or {})
    details.setdefault("missing_fields", values.get("empty_fields") or [])
    # 模板标识与 fill_template 口径对齐（便于按模板联查与排查）
    if template_row is not None:
        details.setdefault("template_id", template_row.template_id)
        details.setdefault("template_name", template_row.name)
    details["agent_mode"] = state.get("agent_mode", "multi")
    details["thinking_steps"] = len(state.get("thinking_steps") or [])
    # 填报来源统计（历史填报复用批次）：data_filling 确定性产出的计数（多模板经
    # result_overrides 逐模板透传）；开关关闭/无统计时不写键（关闭态逐字节一致）
    fill_sources = values.get("fill_sources") or state.get("fill_sources")
    if fill_sources:
        details["fill_sources"] = fill_sources

    generation_type = state.get("generation_type") or GenerationType.FORM.value
    content = (
        values.get("filled_data") if generation_type == GenerationType.FORM.value
        else (state.get("generated_payload") or {})
    ) or {}

    result = AiResult(
        result_id=new_uuid(),
        task_id=task_row.task_id if task_row else None,
        session_id=ctx.session_id,
        template_id=template_row.template_id if template_row else None,
        generation_type=generation_type,
        content=content,
        confidence_score=score,
        confidence_details=details,
        review_strategy=strategy,
        review_status=review_status,
        trace_id=trace,
        **tenant_values(AiResult),  # MT-B1：结果归属租户（Agent 图链路；上下文经请求任务继承）
    )
    session.add(result)
    await session.flush()

    # 审核留痕（DEFECT-008）：对话/Agent 链路与 fill_template 保持同等留痕，
    # auto_approve 写 operation=auto_approve，其余写 submit_review（K4 / SYS-07 可联查）
    bill_no = None
    if task_row is not None:
        bill_no = task_row.task_no
    session.add(
        AuditLog(
            audit_id=new_uuid(),
            tenant_id=log_tenant_id(),  # MT-B2 R3：与上方 AiResult 的 tenant_values 同通道
            result_id=result.result_id,
            form_id=template_row.template_id if template_row else None,
            bill_no=bill_no,
            operation=(
                AuditOperation.AUTO_APPROVE.value
                if strategy == ReviewStrategy.AUTO_APPROVE.value
                else AuditOperation.SUBMIT_REVIEW.value
            ),
            trigger_type=TriggerType.AUTO.value,
            operator_id="system",
            result=(
                LogResult.SUCCESS.value
                if strategy == ReviewStrategy.AUTO_APPROVE.value
                else LogResult.PENDING.value
            ),
            trace_id=trace,
        )
    )

    # 思考记录持久化（thinking_enabled=true 时；多模板批量仅首个结果写入，避免重复）
    if include_thinking and state.get("thinking_enabled"):
        from app.models import ThinkingRecord

        for step in state.get("thinking_steps") or []:
            session.add(
                ThinkingRecord(
                    record_id=step.get("record_id") or new_uuid(),
                    tenant_id=log_tenant_id(),  # MT-B2 R3：思考记录随租户（K1 等值过滤可命中）
                    session_id=ctx.session_id,
                    result_id=result.result_id,
                    trace_id=trace,
                    step_seq=int(step.get("step_seq") or 0),
                    step_phase=step.get("step_phase") or "other",
                    step_content=(step.get("step_content") or "")[:500],
                    detail=step.get("detail"),
                    metadata_={
                        # 工具级子步骤优先取步骤自带 agent（缺省回退路由 Worker），并携带 tool 标识
                        "agent_type": (step.get("agent") or state.get("routed_worker") or "form_filler"),
                        "tool": step.get("tool"),
                        "request_payload": {"user_text": (state.get("user_text") or "")[:500]},
                        "response_payload": {"step": step.get("step_content", "")[:500]},
                    },
                    status=step.get("status") or "completed",
                    duration_ms=step.get("duration_ms"),
                )
            )

    # 会话消息追加（多模板批量仅首个结果追加，正文为各模板合并预览）
    from app.models import Conversation

    conversation = (
        await session.execute(select(Conversation).where(Conversation.session_id == ctx.session_id))
    ).scalar_one_or_none()
    if append_message and conversation is not None:
        messages = list(conversation.messages or [])
        messages.append({"role": "assistant", "content": state.get("assistant_message") or "",
                         "result_id": result.result_id, "created_at": now_iso()})
        conversation.messages = messages
        if task_row is not None:
            conversation.task_id = task_row.task_id
        await session.flush()

    if task_row is not None:
        await task_service.transition_to_filled(session, task_row.task_id)
    await session.flush()

    event = {
        "result_id": result.result_id,
        "template_id": result.template_id,
        "generation_type": generation_type,
        # 渲染模式（国标附录 C 模板为 xlsx_placeholder，前端据此展示「原格式 Excel」导出）
        "render_mode": (template_row.schema_json or {}).get("render_mode") if template_row else None,
        "template_name": template_row.name if template_row else None,
    }
    # 填报来源统计顶层加法键（对齐 render_mode/template_name 先例；仅历史复用开关
    # 开启时产出，缺失不加键保证关闭态 result 帧结构不变）
    if details.get("fill_sources"):
        event["fill_sources"] = details["fill_sources"]
    event.update({
        "filled_data": content,
        "missing_fields": details.get("missing_fields", []),
        "confidence_score": score,
        "confidence_details": details,
        "review_strategy": strategy,
        "review_status": review_status,
        "preview_url": f"/api/ai-results/{result.result_id}",
        "download_url": f"/api/ai-results/{result.result_id}/download?format=pdf",
    })
    logger.info("state_result_persisted | result_id=%s | strategy=%s | score=%s",
                result.result_id, strategy, score)
    return {"result_id": result.result_id, "event": event}


def result_to_brief(
    result: AiResult,
    template: Optional[Template] = None,
    *,
    include_filled: bool = True,
) -> dict[str, Any]:
    """C3 会话详情恢复用结果摘要（键与 C7 详情一致但**不含 template_schema**）。

    相比 :func:`result_to_detail` 补充 ``render_mode``（模板 schema_json 顶层声明）与
    ``template_name``（templates 表），供前端在会话详情中直接恢复结果卡片与导出菜单；
    模板行缺失时 template_name 回退 confidence_details 内冗余、render_mode 为 None。

    Args:
        include_filled: 是否携带 ``filled_data`` 全量填充内容（G4 payload 裁剪）。
            消息级 ``result`` 保持全量（含 filled_data，首模板即时渲染）；
            ``results[]`` 兄弟项传 ``False`` **省略 filled_data 键**——裁剪多模板
            批量会话的响应体积，卡片字段（template_name / render_mode / 置信度 /
            审核状态 / trace_id 等）全部保留，前端展开对应模板时按 result_id
            懒拉 C7 详情（queryKey 共享，不产生重复请求）。
    """
    schema = (template.schema_json if template is not None else None) or {}
    details = result.confidence_details or {}
    brief: dict[str, Any] = {
        "result_id": result.result_id,
        "task_id": result.task_id,
        "session_id": result.session_id,
        "template_id": result.template_id,
        "template_name": template.name if template is not None else details.get("template_name"),
        "generation_type": result.generation_type,
        "render_mode": schema.get("render_mode"),
        "filled_data": result.content,
        "missing_fields": details.get("missing_fields", []),
        "confidence_score": result.confidence_score,
        "confidence_details": details,
        "review_strategy": result.review_strategy,
        "review_status": result.review_status,
        "trace_id": result.trace_id,
        "created_at": result.created_at,
    }
    # 填报来源统计顶层加法键（details 内冗余同源；缺失不加键，关闭态输出不变）
    if details.get("fill_sources"):
        brief["fill_sources"] = details["fill_sources"]
    if not include_filled:
        # G4：兄弟项裁剪——直接省略键（而非置 null），前端据键存在性区分懒拉语义
        brief.pop("filled_data")
    return brief


def result_to_detail(result: AiResult, template_schema: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """将 ``ai_results`` 行转换为契约 C7 / G2 响应结构。"""
    details = result.confidence_details or {}
    return {
        "audit_id": result.result_id,  # 契约 G2：审核对象 ID 即 result_id（DEFECT-009）
        "result_id": result.result_id,
        "task_id": result.task_id,
        "session_id": result.session_id,
        "template_id": result.template_id,
        "generation_type": result.generation_type,
        "content": result.content,
        "filled_data": result.content,
        "missing_fields": details.get("missing_fields", []),
        "confidence_score": result.confidence_score,
        "confidence_details": details,
        "review_strategy": result.review_strategy,
        "review_status": result.review_status,
        "reviewer_id": result.reviewer_id,
        "review_comment": result.review_comment,
        "reviewed_at": result.reviewed_at,
        "trace_id": result.trace_id,
        "created_at": result.created_at,
        "template_schema": template_schema,
    }


def compute_fill_stats(
    content: Any,
    confidence_details: Any,
    template_schema: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """填报结果统计：总字段 / 已填 / 低置信 / 未填，并给出字段名单。

    标量字段与表格单元格均计入总数：空/占位单元格进未填名单（label 定位到
    「章节·列名（第 N 行）」），保证表格型模板的统计与预览一致。

    低置信口径为 per-field ``< 0.85``（对齐审核分级阈值）：优先取 evidence 明细，
    无 evidence 时降级用旧 low_confidence_fields（<0.7 子集）。无模板 schema 时
    从 content.sections 推导字段清单（label 降级为 key）。
    """
    content = content if isinstance(content, dict) else {}
    details = confidence_details if isinstance(confidence_details, dict) else {}
    placeholder = content.get("placeholder")
    values = _ENGINE.extract_field_values(content)

    if template_schema:
        fields = _ENGINE.flatten_fields(template_schema)
    else:
        fields = [
            {"key": key, "label": key, "required": False}
            for section in content.get("sections") or []
            for key in (section.get("fields") or {})
        ]
    ordered_keys = list(dict.fromkeys(str(item.get("key")) for item in fields))
    labels = {str(item.get("key")): str(item.get("label") or item.get("key")) for item in fields}
    required_map = {str(item.get("key")): bool(item.get("required")) for item in fields}

    def _empty(key: str) -> bool:
        value = values.get(key)
        return value is None or value == "" or (placeholder is not None and value == placeholder)

    missing_keys = [key for key in ordered_keys if _empty(key)]
    missing_items = [
        {"field": key, "label": labels.get(key, key), "required": required_map.get(key, False)}
        for key in missing_keys
    ]
    # 与计算期 missing_fields 并集去重（模板后来变更等场景不丢名单）
    for key in details.get("missing_fields") or []:
        if key not in missing_keys:
            missing_items.append(
                {"field": key, "label": labels.get(key, key), "required": required_map.get(key, False)}
            )

    low_items: list[dict[str, Any]] = []
    evidence = details.get("evidence") or []
    for item in evidence:
        key = item.get("field")
        try:
            item_score = float(item.get("confidence") or 0.0)
        except (TypeError, ValueError):
            continue
        if key and item_score < LOW_CONFIDENCE_THRESHOLD and not _empty(key):
            low_items.append({
                "field": key,
                "label": labels.get(key, key),
                "confidence": round(item_score, 4),
                "source": item.get("source"),
            })
    if not evidence:
        for item in details.get("low_confidence_fields") or []:
            key = item.get("field")
            if key and not _empty(key):
                low_items.append({
                    "field": key,
                    "label": labels.get(key, key),
                    "confidence": float(item.get("confidence") or 0.0),
                    "source": item.get("source"),
                })

    table_summary = []
    # 表格单元格计入统计（2026-10-24 修复）：此前「表格不计入字段总数」导致纯表格
    # 模板（如 GBZ 331 附录 C 调查记录表）在单元格全部待填时显示「总字段 0 / 未填 0」，
    # 与预览中整表「待填写」自相矛盾。现逐格计入：空/占位单元格进未填名单
    #（field 形如 ``{section_key}.{col_key}[{行号}]``，label 带「章节·列名（第 N 行）」）。
    cell_total = 0
    cell_filled = 0
    for section in content.get("sections") or []:
        table = section.get("table")
        if not isinstance(table, dict):
            continue
        columns = [col for col in (table.get("columns") or []) if col.get("key")]
        rows = table.get("rows") or []
        row_count = table.get("row_count")
        table_summary.append({
            "section_key": section.get("key"),
            "row_count": len(rows) if row_count is None else row_count,
        })
        section_title = str(section.get("title") or section.get("key") or "")
        for r_idx, row in enumerate(rows):
            if not isinstance(row, dict):
                cell_total += len(columns)
                continue
            for col in columns:
                key = str(col.get("key"))
                cell_total += 1
                if _is_fill_empty(row.get(key), placeholder):
                    missing_items.append({
                        "field": f"{section.get('key')}.{key}[{r_idx}]",
                        "label": f"{section_title}·{col.get('label') or key}（第 {r_idx + 1} 行）",
                        "required": bool(col.get("required")),
                    })
                else:
                    cell_filled += 1

    return {
        "total_fields": len(ordered_keys) + cell_total,
        "filled_count": sum(1 for key in ordered_keys if not _empty(key)) + cell_filled,
        "low_confidence_fields": low_items,
        "missing_fields": missing_items,
        "table_summary": table_summary,
    }


def _is_fill_empty(value: Any, placeholder: Any = None) -> bool:
    """填充值判空（None / 空串 / 占位符均视为未填）。"""
    return value is None or value == "" or (placeholder is not None and value == placeholder)


def _row_signature(row: Any) -> tuple:
    """表格行去重签名（键序无关；None 归一为空串便于跨批次比对）。"""
    if not isinstance(row, dict):
        return (repr(row),)
    return tuple(sorted((str(k), "" if v is None else str(v)) for k, v in row.items()))


def _merge_table_rows(
    old_table: Optional[dict[str, Any]],
    new_table: Optional[dict[str, Any]],
    placeholder: Any,
) -> tuple[dict[str, Any], int]:
    """表格合并：保留旧行（人工编辑天然不被覆盖），追加新抽取的非占位且不重复的行。"""
    old_rows = list((old_table or {}).get("rows") or [])
    seen = {_row_signature(row) for row in old_rows}
    appended = 0
    for row in (new_table or {}).get("rows") or []:
        signature = _row_signature(row)
        if signature in seen:
            continue
        if isinstance(row, dict) and all(_is_fill_empty(value, placeholder) for value in row.values()):
            continue  # 跳过新抽取产生的整行占位（min_rows 生成）
        seen.add(signature)
        old_rows.append(row)
        appended += 1
    base = new_table or old_table or {}
    return {**base, "rows": old_rows, "row_count": len(old_rows)}, appended


def conservative_merge(
    old_content: dict[str, Any],
    fresh_content: dict[str, Any],
    edited_fields: Optional[list[str]] = None,
    edited_tables: Optional[dict[str, Any]] = None,
    force_overwrite_fields: Optional[set[str]] = None,
) -> tuple[dict[str, Any], list[str], int, list[str]]:
    """以旧内容为基线保守合并新抽取内容（补充填报核心）。

    字段优先级：人工编辑 > 已填非空 > 新抽取 > 占位；表格保留旧行仅追加。
    例外：``force_overwrite_fields`` 为用户文本中显式「覆盖/修改 XXX」语义命中的字段，
    新抽取非空值可覆盖旧值（最新显式指令优先）。
    结构以新抽取（当前模板 Schema 契约）为准。

    Returns:
        (合并后 content, 本次新回填的字段 key, 追加行数, 因保护未覆盖的字段 key)
    """
    placeholder = (fresh_content or {}).get("placeholder")
    edited_fields = set(edited_fields or [])
    force_fields = set(force_overwrite_fields or [])
    old_sections = {
        section.get("key"): section for section in (old_content or {}).get("sections") or []
        if isinstance(section, dict) and section.get("key")
    }
    filled_keys: list[str] = []
    skipped: list[str] = []
    appended_total = 0

    sections_out: list[dict[str, Any]] = []
    for new_section in (fresh_content or {}).get("sections") or []:
        if not isinstance(new_section, dict):
            continue
        section_key = new_section.get("key")
        old_section = old_sections.get(section_key) or {}
        old_fields = old_section.get("fields") or {}

        new_fields = dict(new_section.get("fields") or {})
        for field_key, fresh_value in new_fields.items():
            old_value = old_fields.get(field_key)
            fresh_empty = _is_fill_empty(fresh_value, placeholder)
            old_empty = _is_fill_empty(old_value, placeholder)
            if field_key in force_fields and not fresh_empty:
                # 显式「覆盖/修改」语义：新值生效（含覆盖旧的非空值），计入本次生效字段
                if not old_empty and fresh_value != old_value:
                    logger.info("conservative_merge_force_overwrite | field=%s | old=%s | new=%s",
                                field_key, str(old_value)[:50], str(fresh_value)[:50])
                new_fields[field_key] = fresh_value
                filled_keys.append(field_key)
                continue
            if field_key in edited_fields or not old_empty:
                # 人工编辑过或已有非空值：一律保留旧值（合并从不覆盖既有数据）
                if not fresh_empty and not old_empty and fresh_value != old_value:
                    skipped.append(field_key)
                elif field_key in edited_fields and not fresh_empty and _is_fill_empty(old_value, placeholder):
                    # 人工编辑后又清空的字段：尊重清空意图，不回填
                    skipped.append(field_key)
                    new_fields[field_key] = old_value
                    continue
                new_fields[field_key] = old_value
            elif not fresh_empty:
                filled_keys.append(field_key)
        section_out = {**new_section}
        if new_section.get("fields") is not None:
            section_out["fields"] = new_fields

        if new_section.get("table") is not None or old_section.get("table") is not None:
            merged_table, appended = _merge_table_rows(
                old_section.get("table"), new_section.get("table"), placeholder
            )
            section_out["table"] = merged_table
            appended_total += appended
        sections_out.append(section_out)

    merged = {
        "template_no": (fresh_content or {}).get("template_no", (old_content or {}).get("template_no")),
        "title": (fresh_content or {}).get("title", (old_content or {}).get("title")),
        "schema_version": (fresh_content or {}).get("schema_version", "1.0"),
        "placeholder": (fresh_content or {}).get("placeholder", (old_content or {}).get("placeholder")),
        "sections": sections_out,
    }
    return merged, filled_keys, appended_total, skipped


# 显式覆盖意图的两种句式（C9）：「覆盖/修改/更新/替换 字段: 值」与「(把/将)字段 覆盖为/修改为/... 值」
_OVERRIDE_COLON_PATTERN = re.compile(
    r"^(?:覆盖|修改|更新|替换)\s*[:：]?\s*(?P<field>[^，。；\n:：]{1,30}?)\s*[:：]\s*(?P<value>.+)$"
)
_OVERRIDE_VERB_PATTERN = re.compile(
    r"^(?:把|将)?\s*(?P<field>[^，。；\n:：]{1,30}?)\s*"
    r"(?:覆盖为|修改为|更新为|替换为|改为|设置为|设置成)\s*(?P<value>.+)$"
)
_OVERRIDE_VALUE_STRIP_CHARS = "。；;，, "


def _resolve_override_field(name: str, schema: dict[str, Any]) -> Optional[str]:
    """覆盖意图字段名 → 模板字段 key（key/label/同义词精确匹配 → 包含回退）。"""
    fields = _ENGINE.flatten_fields(schema)
    for fld in fields:
        if name in (str(fld.get("key")), str(fld.get("label") or fld.get("key"))):
            return str(fld["key"])
    for fld in fields:
        synonyms = FIELD_SYNONYMS.get(str(fld.get("key"))) or ()
        if name in synonyms:
            return str(fld["key"])
    for fld in fields:  # 包含回退（双向：用户称呼可能比 label 更长或更短，
        # 如「请将采样人员…」解析出的「请将采样人员」包含 label「采样人」）
        label = str(fld.get("label") or fld.get("key"))
        synonyms = FIELD_SYNONYMS.get(str(fld.get("key"))) or ()
        if name and (
            name in label or label in name
            or any(name in synonym or synonym in name for synonym in synonyms)
        ):
            return str(fld["key"])
    return None


def parse_override_intents(text: str, schema: dict[str, Any]) -> dict[str, Any]:
    """解析补充文本中的显式覆盖/修改语义（C9）→ ``{field_key: value}``。

    仅命中「覆盖/修改/更新/替换」类动词句式的字段才可覆盖既有非空值；
    未命中任何模板字段（含同义词）的行忽略。找不到返回空 dict。
    """
    overrides: dict[str, Any] = {}
    if not text or not text.strip():
        return overrides
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        match = _OVERRIDE_COLON_PATTERN.match(line) or _OVERRIDE_VERB_PATTERN.match(line)
        if match is None:
            continue
        field_name = match.group("field").strip()
        value = match.group("value").strip().strip(_OVERRIDE_VALUE_STRIP_CHARS)
        if not field_name or not value:
            continue
        field_key = _resolve_override_field(field_name, schema)
        if field_key is None:
            logger.debug("override_intent_unresolved | field=%s", field_name)
            continue
        overrides[field_key] = value
    if overrides:
        logger.info("override_intents_parsed | fields=%s", sorted(overrides))
    return overrides


def recompute_confidence_for_content(
    schema: dict[str, Any],
    filled_data: dict[str, Any],
    old_details: dict[str, Any],
    edited_fields: list[str],
    validation: Optional[dict[str, Any]] = None,
) -> tuple[float, dict[str, Any], str]:
    """人工编辑后的最终内容置信度重算（C5 submit 链路）。

    以旧 ``confidence_details.evidence`` 重建映射证据链（保留原 per-field 置信），
    人工编辑字段计为 source=manual / confidence=1.0 / evidence=manual_edit，
    无证据的已填字段保守计 0.5（source=retained）。G4 必填缺失仍封顶 0.84。
    返回 (score, details, strategy)；review_status 由调用方维持不变。
    """
    values = _ENGINE.extract_field_values(filled_data if isinstance(filled_data, dict) else {})
    evidence_map = {
        str(item.get("field")): item
        for item in (old_details.get("evidence") or [])
        if isinstance(item, dict) and item.get("field")
    }
    edited_set = {str(key) for key in edited_fields or []}
    mapping_items: list[FieldMappingItem] = []
    labels = {str(fld.get("key")): str(fld.get("label") or fld.get("key"))
              for fld in _ENGINE.flatten_fields(schema)}
    for key, value in values.items():
        if value in (None, ""):
            continue
        if key in edited_set:
            # 人工编辑：用户确认值，置信最高
            mapping_items.append(FieldMappingItem(
                key=key, label=labels.get(key, key), value=value,
                confidence=1.0, source="manual", evidence="manual_edit",
            ))
        elif key in evidence_map:
            item = evidence_map[key]
            mapping_items.append(FieldMappingItem(
                key=key, label=labels.get(key, key), value=value,
                confidence=float(item.get("confidence") or 0.0),
                source=str(item.get("source") or "unknown"),
                evidence=str(item.get("evidence") or ""),
                # 字段级证据引文（QL-01）：跨次重算保留 verified/unverified 状态
                evidence_state=str(item.get("evidence_state") or ""),
            ))
        else:
            # 既有内容无证据链（历史数据等）：保守中值
            mapping_items.append(FieldMappingItem(
                key=key, label=labels.get(key, key), value=value,
                confidence=0.5, source="retained", evidence="no_evidence",
            ))

    score, details = _CONFIDENCE.compute(
        schema, filled_data if isinstance(filled_data, dict) else {},
        mapping_items=mapping_items,
        type_errors=list((validation or {}).get("errors") or []),
        # 待补清单（QL-03）跨次保留并按当前值过滤：人工编辑补上的字段自动移出清单
        pending_fields=still_pending_fields(
            (old_details.get("pending_fields") or {}).get("fields"),
            filled_data if isinstance(filled_data, dict) else {},
        ),
    )
    missing_required = list((validation or {}).get("missing_required_fields") or [])
    if missing_required:
        details["missing_required_fields"] = missing_required
        details["required_missing_penalty"] = True
        score = round(min(score, _REQUIRED_MISSING_SCORE_CAP), 4)
        details["confidence_score"] = score
    # 人工痕迹与流程标记跨次保留（与 refill 链路口径一致）
    for key in ("refill_history", "manual_edited_fields", "manual_edited_tables", "submitted"):
        if old_details.get(key) is not None:
            details[key] = old_details[key]
    if validation is not None:
        details["schema_validation"] = validation
    details["confidence_source"] = "post_edit_recompute"
    details["manual_edited_recalibrated"] = sorted(edited_set)
    strategy = _CONFIDENCE.route(score)
    logger.info(
        "confidence_recomputed_after_edit | edited=%d | score=%s | strategy=%s",
        len(edited_set), score, strategy,
    )
    return score, details, strategy


@log_calls
async def refill_result(
    session: AsyncSession,
    *,
    result: AiResult,
    template: Template,
    material_texts: list[str],
    material_ids: list[str],
    overrides: Optional[dict[str, Any]] = None,
    operator_id: Optional[str] = None,
    additional_text: str = "",
    force_overrides: Optional[dict[str, Any]] = None,
    key_values: Optional[list[dict[str, Any]]] = None,
    table_fragments: Optional[list[dict[str, Any]]] = None,
    table_key_candidates: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """补充填报：用补充资料/补充文本重新抽取并以保守合并写回 ``ai_results``（CF/AG 补充链路）。

    人工编辑过的字段/表格永不覆盖；已填非空字段不覆盖；表格仅追加非占位新行。
    例外：``force_overrides``（用户补充文本中显式「覆盖/修改 XXX」语义命中）可覆盖旧值。
    合并后重算 Schema 一致性、置信度与审核路由，refill 历史写入 confidence_details。
    ``table_key_candidates``（表格行内 label-value 候选）仅参与 structured 精确匹配，
    不进入 LLM 抽取上下文。
    """
    trace = get_trace_id() or new_trace_id()
    old_content = result.content if isinstance(result.content, dict) else {}
    old_details = dict(result.confidence_details or {})

    # 纯文本补充（C9）：与资料文本一起进入规则映射与 LLM 补抽上下文
    extraction_texts = [text for text in (material_texts or []) if text]
    if additional_text and additional_text.strip():
        extraction_texts.append(additional_text.strip())

    merged_overrides = dict(overrides or {})
    # 资料 key_value 拆分片段结构化命中（structured 路径，置信 1.0；含表格行内候选）
    structured = key_values_to_structured(
        template.schema_json, list(key_values or []) + list(table_key_candidates or []),
    )
    for key, value in structured.items():
        merged_overrides.setdefault(key, value)
    # 用户显式覆盖语义优先级最高（覆盖普通抽取值与旧值）
    merged_overrides.update(force_overrides or {})
    # 混合抽取：补充资料先经规则映射，未命中字段由 LLM 补抽（Mock 模式自动降级）
    probe = _ENGINE.map_fields(template.schema_json, {}, extraction_texts)
    extraction = await extract_missing_fields(
        schema=template.schema_json,
        skip_keys={item.key for item in probe if item.value not in (None, "")},
        user_text=additional_text or "",
        material_texts=extraction_texts,
        key_values=key_values or [],
        table_fragments=table_fragments or [],
    )
    for key, value in (extraction.get("values") or {}).items():
        merged_overrides.setdefault(key, value)
    for key, rows in (extraction.get("tables") or {}).items():
        merged_overrides.setdefault(key, rows)

    fresh = _ENGINE.fill(template.schema_json, {}, material_texts=extraction_texts,
                         overrides=merged_overrides)
    llm_values = extraction.get("values") or {}
    if llm_values:
        # 字段级证据引文（QL-01）：开关关闭时 extraction 无证据键 → None 入参 → 现状明细
        evidence_states = extraction.get("evidence_states") or {}
        evidence_quotes = extraction.get("evidence_quotes") or {}
        # 字段级置信度分档（QL-05）：开关关闭时无该键 → None 入参 → 既有常量口径
        field_confidence_map = extraction.get("field_confidence") or {}
        for entry in fresh.mapping_details:
            if entry.get("key") in llm_values:
                entry.update(llm_mapping_detail(
                    entry["key"], entry.get("label") or entry["key"], llm_values[entry["key"]],
                    evidence_state=evidence_states.get(entry["key"]),
                    quote=evidence_quotes.get(entry["key"]),
                    field_confidence=field_confidence_map.get(entry["key"]),
                ))
    merged, filled_keys, appended_rows, skipped = conservative_merge(
        old_content,
        fresh.filled_data,
        edited_fields=old_details.get("manual_edited_fields"),
        edited_tables=old_details.get("manual_edited_tables"),
        force_overwrite_fields=set(force_overrides or {}),
    )

    validation = _ENGINE.validate_fill(template.schema_json, merged)
    score, details = _CONFIDENCE.compute(
        template.schema_json,
        merged,
        mapping_items=[FieldMappingItem(**item) for item in fresh.mapping_details],
        type_errors=fresh.type_errors,
        # 待补清单（QL-03）：按本次合并后内容过滤（补充资料补上的字段移出清单）
        pending_fields=still_pending_fields(extraction.get("pending_fields"), merged),
    )
    # 人工痕迹与提交标记跨次保留（evidence/missing_fields 以本次合并结果为准）
    for key in ("manual_edited_fields", "manual_edited_tables", "submitted"):
        if old_details.get(key) is not None:
            details[key] = old_details[key]
    missing_required = list(validation.get("missing_required_fields") or [])
    if missing_required:
        details["missing_required_fields"] = missing_required
        details["required_missing_penalty"] = True
        score = round(min(score, _REQUIRED_MISSING_SCORE_CAP), 4)
        details["confidence_score"] = score
    details["schema_validation"] = validation
    details["template_id"] = template.template_id
    details["template_name"] = template.name

    history = list(details.get("refill_history") or [])
    history.append({
        "at": now_iso(),
        "material_ids": list(material_ids),
        "additional_text": (additional_text or "")[:200],
        "filled_fields": filled_keys,
        "forced_overwrite_fields": sorted(force_overrides or {}),
        "appended_rows": appended_rows,
        "skipped_protected": skipped,
        "trace_id": trace,
    })
    details["refill_history"] = history

    strategy = _CONFIDENCE.route(score)
    review_status = (
        ReviewStatus.AUTO_APPROVED.value
        if strategy == ReviewStrategy.AUTO_APPROVE.value
        else ReviewStatus.PENDING.value
    )
    result.content = merged
    result.confidence_score = score
    result.confidence_details = details
    result.review_strategy = strategy
    result.review_status = review_status
    session.add(
        AuditLog(
            audit_id=new_uuid(),
            tenant_id=log_tenant_id(),  # MT-B2 R3：补充填报留痕随租户（请求上下文直取）
            result_id=result.result_id,
            form_id=template.template_id,
            operation=(
                AuditOperation.AUTO_APPROVE.value
                if strategy == ReviewStrategy.AUTO_APPROVE.value
                else AuditOperation.SUBMIT_REVIEW.value
            ),
            trigger_type=TriggerType.AUTO.value,
            operator_id=operator_id or "system",
            result=(
                LogResult.SUCCESS.value
                if strategy == ReviewStrategy.AUTO_APPROVE.value
                else LogResult.PENDING.value
            ),
            trace_id=trace,
        )
    )
    await session.flush()
    logger.info(
        "result_refilled | result_id=%s | filled=%d | appended_rows=%d | skipped=%d | "
        "confidence=%s | strategy=%s | trace_id=%s",
        result.result_id, len(filled_keys), appended_rows, len(skipped), score, strategy, trace,
    )
    return {
        "filled_fields": filled_keys,
        "appended_rows": appended_rows,
        "skipped_protected": skipped,
    }


def now_iso() -> str:
    """当前 UTC 时间 ISO 字符串。"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
