# -*- coding: utf-8 -*-
"""规则未命中字段的 LLM 结构化补抽（混合抽取：规则先行，LLM 补漏）。

- 标量字段与表格行抽取；Mock 模式天然降级：``MockLLMClient`` 对 field_mapping 返回空映射
- 智能填报优化（AG-02/05）：支持消费资料 ``split_results`` 结构化片段——
  * ``key_values``：键值片段注入抽取上下文（规则 structured 路径置信 1.0 在模板引擎侧完成，
    此处仅作为高可信上下文辅助 LLM）；
  * ``table_fragments``：表格片段按「表头+行」结构化序列化**单独**注入 LLM 抽取上下文
    （不与纯文本混块截断），并按批分批调用（行数上限 ``LLM_EXTRACT_TABLE_ROWS_PER_BATCH``
    与单元格预算 ``LLM_EXTRACT_TABLE_MAX_CELLS_PER_BATCH`` 双约束——思考型模型推理与
    正文共享 max_tokens，宽表大批次仅思考即耗尽预算致空正文/截断，须限制单批输出规模），
    失败带 1 次重试，长表格不再丢行；
  * 纯标量模板（无表格 section）同样注入表格片段摘要——标量字段值常藏在资料表格
    （如 C.1 基本信息表），有片段即走结构化路径，不再要求 Schema 含表格 section；
- 未提供表格片段时保留原纯文本兜底路径（单次调用，行为与历史版本一致）；
- 只依据用户描述与资料摘录取值，找不到一律 null，禁止编造；
- 字段级证据引文（QL-01，反幻觉核心）：LLM 可为每个标量值附带逐字证据 quote，
  服务端做确定性校验（``verify_evidence``）：quote 宽容归一化后确出自资料**且与值
  核心串绑定**才 verified（字段级置信 0.9）；quote 疑编造或退化（过短/纯标点）→
  unverified（0.75 + 重抽候选）；quote 可信但与值无从属、或未给 quote → 维持现状
  口径（0.85，no_evidence，不抬不降）；
- 结构化输出契约强化（QL-02，反格式漂移/反惰性）：LLM 返回先过本地结构校验器
  （``validate_extraction_structure``：字段值类型 / 枚举可选值 / 日期粗格式、表格未知
  section / 未知列 / 非 dict 行、顶层 values/tables 键残缺；类型判定复用
  ``cast_value`` 收口——QL02-2/3 口径已随 QL-04 批次收敛），发现违规时
  **追加一次**定向修复调用（原提示词 + 违规清单，要求只返回修正后的完整 JSON）；
  修复结果再次校验，仍违规则回退现状路径（容忍、不阻断）。每个抽取调用点至多 1 次
  修复（总调用数 = 既有重试 + 1），无违规零额外调用；
- 显式可空协议与待补清单（QL-03，反惰性）：带证据提示词末尾明确「null=未找到，
  禁止用推测、默认值或"无"字样填充」（仅证据开启路径）；返回 extras 恒带
  ``pending_fields``/``pending_count``——对值为 null/缺失的标量字段做纯确定性空值
  原因分类（``classify_missing_fields``：not_found / weak_signal / invalid_type /
  unverified / unknown，零 LLM），让「没填」可解释、可追问；跟随证据开关门控，
  关闭态零新增键；
- 任何异常兜底返回空结果，不阻断填报主流程。
"""

from __future__ import annotations

import asyncio
import re
import time
import unicodedata
from collections.abc import Iterable
from typing import Any, Awaitable, Callable, Optional

from app.config import get_settings
from app.core.template_engine import FIELD_SYNONYMS as MAP_FIELD_SYNONYMS
from app.core.template_engine import TemplateEngine, is_lazy_literal, loose_number
from app.utils.logging import get_logger
from app.utils.masking import mask_text

logger = get_logger(__name__)

#: cast 收口复用实例（QL02-2 口径收敛：结构校验判定与归一化/填充共用同一 cast 语义；
#: TemplateEngine 无状态，模块级单例即可）
_CAST_ENGINE = TemplateEngine()

#: 工具级步骤上报回调（入参 dict 含 tool/input/output/status/duration_ms；None 表示不上报）
StepReporter = Optional[Callable[[dict[str, Any]], Awaitable[None]]]

_NULL_STRINGS = {"null", "none", "无", "未填", "未知", "——", "-", "/"}
_MAX_ROWS_PER_TABLE = 50               # 纯文本兜底路径单表行数上限
_MAX_ROWS_PER_TABLE_STRUCTURED = 1000  # 结构化片段路径安全上限（表格行按实际数据动态生成，不截断）
_MAX_MATERIAL_BLOCKS = 6
_PER_MATERIAL_CHARS = 2400
_USER_TEXT_CHARS = 3000
_MAX_KEY_VALUES = 100                  # 注入上下文的结构化键值对上限
_SCALAR_TABLE_FRAGMENT_ROWS = 30       # 标量抽取上下文：单表格片段注入行数上限
_SCALAR_TABLE_CONTEXT_CHARS = 6000     # 标量抽取上下文：表格摘要总字符上限

_SYSTEM_PROMPT = (
    "你是职业卫生调查表的字段抽取引擎。严格依据用户消息中的资料各小节（用户描述、"
    "资料摘录、结构化键值、资料表格片段）提取字段值；"
    "找不到对应信息一律输出 null，禁止编造、推测或凑数；枚举字段只能取可选值之一；"
    "只输出 JSON，不要输出任何解释文字。"
)


def _compose_system_prompt(custom: Optional[str]) -> str:
    """合成 system prompt：自定义内容在前、内置约束固定拼接在末尾。

    防编造硬约束（找不到输出 null / 禁止编造）不可被会话自定义提示词意外解除，
    故任何注入内容都只能作为前缀补充，末尾恒为内置 ``_SYSTEM_PROMPT`` 原文。
    """
    text = str(custom or "").strip()
    if not text:
        return _SYSTEM_PROMPT
    return f"{text}\n\n{_SYSTEM_PROMPT}"

_RESULT_TEMPLATE = (
    '返回 JSON：{"values": {"字段key": "值或null"}, '
    '"tables": {"表格section_key": [{"列key": "值"}]}}'
)

# QL-01：带证据引文的扩展结果模板（quote 必须逐字摘自资料原文；无依据不给 evidence 且值为 null）
# QL-03：显式可空协议——末尾追加「null=未找到」语义，杜绝用推测/默认值/“无”字样惰性填充
_RESULT_TEMPLATE_EVIDENCE = (
    '返回 JSON：{"values": {"字段key": "值或null"}, '
    '"evidence": {"字段key": {"quote": "支撑该值的原文摘录(≤200字, 逐字摘自资料原文)", '
    '"fragment": 资料片段序号}}, '
    '"tables": {"表格section_key": [{"列key": "值"}]}}；'
    "quote 必须逐字摘自所给资料各小节原文，禁止编造或改写；"
    "资料中确无依据的字段不要给 evidence，值返回 null；"
    "资料中确实不存在的字段，值必须为 null（表示“未找到”），"
    "禁止用推测、默认值或“无”字样填充"
)

# LLM 命中字段级置信口径（QL-01）：
_LLM_BASE_CONFIDENCE = 0.85             # 无证据 LLM 命中（现状口径，不变 → 抽样审核带）
_EVIDENCE_VERIFIED_CONFIDENCE = 0.9     # quote 确定性校验命中 → 抽样审核带
_EVIDENCE_UNVERIFIED_CONFIDENCE = 0.75  # quote 不命中（疑编造）→ 强制人工 + 重抽候选
_EVIDENCE_SNIPPET_CHARS = 50            # verified 字段 evidence 摘录入库截断长度（先脱敏后截断）

# ---------------------------------------------------------------- 字段级置信度分档（QL-05）
# 与三级审核带（CF-02 ≥0.95 auto / [0.85,0.95) sampling / <0.85 manual）的关系约束：
# **任何字段级分档分数（含类型加分后）一律 < 0.95，不得进入自动通过带**——
# verified 三档（0.88/0.90/0.92）全部落在抽样审核带内；unverified 两细分（0.72/0.75）
# 均保持 < 0.85 强制人工带；no_evidence 维持现状基线 0.85。structured 1.0 为规则
# 精确命中的既有确定性档（key_values_to_structured），不在 QL-05 分档范围。
FIELD_CONF_VERIFIED_STRONG = 0.92        # 强证据：quote 归一化长度 ≥30 且值核心串包含
FIELD_CONF_VERIFIED_MID = 0.90           # 中证据：quote 归一化长度 20~30
FIELD_CONF_VERIFIED_WEAK = 0.88          # 弱证据：其余 verified（弱证据档，仍属抽样带）
FIELD_CONF_UNVERIFIED_REWRITE = 0.72     # quote 存在但校验不命中（疑改写/编造）
FIELD_CONF_UNVERIFIED_DEGENERATE = 0.75  # quote 退化（归一化后过短/纯标点）
_FIELD_CONF_STRONG_QUOTE_CHARS = 30      # 强证据 quote 归一化长度下限
_FIELD_CONF_MID_QUOTE_CHARS = 20         # 中证据 quote 归一化长度下限
FIELD_CONFIDENCE_TYPE_BONUS = 0.02       # cast_value 类型校验通过加分（confidence_service 施加）
FIELD_CONFIDENCE_CAP = 0.94              # 字段级分数封顶（绝不进入自动通过带）


def _result_template() -> str:
    """结果模板行（QL-01 开关，仅标量路径使用）：开启返回带 evidence 的扩展模板，关闭回退旧模板。

    表格批次固定使用旧模板 ``_RESULT_TEMPLATE``（不带 evidence 指引），见
    ``_extract_tables_from_fragments``（G2：表格列 evidence 无消费方，fragment
    序号在单批上下文亦无意义）。
    """
    if get_settings().extract_evidence_enabled:
        return _RESULT_TEMPLATE_EVIDENCE
    return _RESULT_TEMPLATE


def _field_catalog(schema: dict[str, Any], skip_keys: set[str]) -> list[dict[str, Any]]:
    """待抽标量字段清单（跳过规则已命中与 image 字段）。"""
    targets: list[dict[str, Any]] = []
    for section in schema.get("sections", []) or []:
        for fld in section.get("fields", []) or []:
            key = fld.get("key")
            if not key or key in skip_keys or fld.get("type") == "image":
                continue
            targets.append(fld)
    return targets


def _table_targets(schema: dict[str, Any]) -> list[dict[str, Any]]:
    """待抽表格清单（section_key + 列定义，跳过 image 列）。"""
    targets: list[dict[str, Any]] = []
    for section in schema.get("sections", []) or []:
        table = section.get("table")
        if not table:
            continue
        columns = [col for col in (table.get("columns") or []) if col.get("type") != "image"]
        if columns:
            targets.append({"section_key": section.get("key"), "columns": columns})
    return targets


def _format_field(fld: dict[str, Any]) -> str:
    parts = [str(fld.get("key")), str(fld.get("label") or fld.get("key")), str(fld.get("type") or "string")]
    # 无可选值时以 "-" 占位，保证「必填」固定落在说明列（列位与表头对齐）
    if fld.get("options"):
        parts.append("可选值：" + "、".join(str(opt) for opt in fld["options"]))
    else:
        parts.append("-")
    if fld.get("hint"):
        parts.append(f"说明：{fld['hint']}")
    if fld.get("required"):
        parts.append("必填")
    return " | ".join(parts)


def _normalize_payload_values(payload: dict[str, Any]) -> dict[str, Any]:
    """兼容两种返回形态：{"values": {}} 或 Mock 的 {"mappings": [{key,value}]}。"""
    values = payload.get("values")
    if not isinstance(values, dict) and isinstance(payload.get("mappings"), list):
        values = {
            item.get("key"): item.get("value")
            for item in payload["mappings"]
            if isinstance(item, dict) and item.get("key")
        }
    return values if isinstance(values, dict) else {}


def _clean_value(raw: Any) -> Any:
    if raw is None:
        return None
    if isinstance(raw, str) and raw.strip().lower() in _NULL_STRINGS:
        return None
    return raw


def _format_key_values(key_values: list[dict[str, Any]]) -> list[str]:
    """结构化键值片段序列化（注入上下文的「结构化键值」小节）。"""
    lines: list[str] = []
    for pair in key_values[:_MAX_KEY_VALUES]:
        value = pair.get("value")
        if isinstance(value, dict):
            # Excel 行记录展开形态（防御：正常应在 load_material_fragments 展开）
            lines.extend(f"{k}: {v}" for k, v in value.items() if v not in (None, ""))
        else:
            lines.append(f"{pair.get('key')}: {value}")
    return lines


def _serialize_table_context(table_fragments: list[dict[str, Any]]) -> list[str]:
    """表格片段紧凑摘要（注入标量字段抽取上下文；单片段限行、总量限字符）。

    纯标量模板（无表格 section）的字段值常藏在资料的表格里（如 C.1 基本信息表），
    本摘要保证这类值对 LLM 可见；标题取片段 title，缺省时回退首行首格文本。
    """
    blocks: list[str] = []
    used = 0
    for fragment in table_fragments:
        headers = [str(h or "") for h in (fragment.get("headers") or [])]
        rows = [row for row in (fragment.get("rows") or []) if isinstance(row, list)]
        if not rows:
            continue
        title = str(fragment.get("title") or "").strip()
        if not title:
            first_cell = "".join(str(cell or "") for cell in rows[0][:1]).strip()
            title = first_cell[:30] or "资料表格"
        shown = rows[:_SCALAR_TABLE_FRAGMENT_ROWS]
        lines = [f"### {title}（共 {len(rows)} 行）"]
        if headers:
            lines.append("表头: " + " | ".join(headers))
        for offset, row in enumerate(shown, start=1):
            cells = [("" if cell is None else str(cell)) for cell in row]
            lines.append(f"行{offset}: " + " | ".join(cells))
        if len(rows) > len(shown):
            lines.append(f"（其余 {len(rows) - len(shown)} 行略）")
        block = "\n".join(lines)
        if used + len(block) > _SCALAR_TABLE_CONTEXT_CHARS:
            logger.debug(
                "llm_extract_table_context_truncated | blocks=%d | used_chars=%d", len(blocks), used,
            )
            break
        blocks.append(block)
        used += len(block)
    return blocks


def _build_prompt_lines(
    *,
    fields: list[dict[str, Any]],
    tables: list[dict[str, Any]],
    user_text: str,
    material_texts: Optional[list[str]],
    key_values: list[dict[str, Any]],
    table_context: Optional[list[str]] = None,
    semantic_context: Optional[str] = None,
) -> list[str]:
    """组装抽取上下文（标量字段 + 待填表格 + 结构化键值 + 表格摘要 + 语义扩充 + 用户描述 + 资料文本块）。

    ``semantic_context``：语义坐标系扩充块（表单场景/用途 + 待抽字段填写规则 +
    术语解析，语义协调器产出）；置于字段清单之后、资料摘录之前，只增不改既有小节。
    """
    lines = [_result_template(), "", "## 待填标量字段（key | label | 类型 | 可选值 | 说明）"]
    lines += [_format_field(fld) for fld in fields] or ["（无）"]
    if semantic_context and str(semantic_context).strip():
        lines += ["", "## 字段填写规则（语义坐标系维护，优先按此口径取值）", str(semantic_context).strip()]
    if tables:
        lines.append("")
        lines.append(
            "## 待填表格（tables；每行为 {列key: 值}，按资料行数产出多行；"
            "值为 null 或空的列省略不写、只输出有值列；输出紧凑 JSON，禁止缩进与换行）"
        )
        for table in tables:
            lines.append(f"[{table['section_key']}]")
            lines += [f"  {_format_field(col)}" for col in table["columns"]]
    if key_values:
        lines += ["", "## 结构化键值（资料拆分片段，可信度高）"] + (_format_key_values(key_values) or ["（无）"])
    if table_context:
        lines += ["", "## 资料表格片段（结构化，表头+行；标量字段可从中取值）"] + list(table_context)
    lines += ["", "## 用户描述", (user_text or "（无）").strip()[:_USER_TEXT_CHARS]]
    blocks = [
        str(text).strip()[:_PER_MATERIAL_CHARS]
        for text in (material_texts or [])[:_MAX_MATERIAL_BLOCKS]
    ]
    lines += ["", "## 资料摘录"] + ([block for block in blocks if block] or ["（无）"])
    return lines


async def _report_step(step_reporter: StepReporter, **payload: Any) -> None:
    """向 step_reporter 上报一条工具级步骤（回调异常只告警，不阻断抽取主流程）。"""
    if step_reporter is None:
        return
    try:
        await step_reporter(payload)
    except Exception:  # noqa: BLE001 - 埋点失败不影响主链路
        logger.warning("llm_extract_step_report_failed | tool=%s", payload.get("tool"), exc_info=True)


def _field_names_summary(items: list[dict[str, Any]], limit: int = 8) -> str:
    """字段名摘要（思考链步骤 content 用）：label 优先、key 兜底，超限截断加省略号。

    2026-10-25 用户需求：字段映射思考步骤要能看出具体在抽哪些字段，不再千篇一律。
    """
    names = [str(item.get("label") or item.get("key") or "") for item in items]
    names = [name for name in names if name]
    if not names:
        return ""
    shown = "、".join(names[:limit])
    return f"{shown}…" if len(names) > limit else shown


async def _call_llm_json(messages: list[dict[str, str]], provider: Optional[str]) -> dict[str, Any]:
    """单次 LLM JSON 调用（异常上抛，由调用方决定重试/兜底）。"""
    from app.core.llm_client import get_llm_client

    return await get_llm_client().chat_json(messages, task="field_mapping", provider=provider)


async def _call_with_retry(
    messages: list[dict[str, str]], provider: Optional[str], batch_no: int
) -> dict[str, Any]:
    """表格批次调用：失败带 1 次重试（共 2 次尝试），仍失败返回空 payload（不阻断主流程）。

    空 payload（LLM 返回空正文/不可解析内容 → ``parse_json`` 得 ``{}``）同样视为失败
    触发重试：否则思考型模型「思考耗尽输出预算」的空响应会静默丢整批抽取结果。
    """
    last_error: Optional[Exception] = None
    for attempt in (1, 2):
        try:
            payload = await _call_llm_json(messages, provider)
            if payload:
                return payload
            last_error = RuntimeError("LLM 返回空正文或不可解析内容（parse_json 得空对象）")
            logger.warning(
                "llm_extract_table_batch_empty_payload | batch=%d | attempt=%d | trace_id=%s",
                batch_no, attempt, _trace_id(),
            )
        except Exception as exc:  # noqa: BLE001 —— 批次失败重试一次
            last_error = exc
            logger.warning(
                "llm_extract_table_batch_failed | batch=%d | attempt=%d | error=%s | trace_id=%s",
                batch_no, attempt, exc, _trace_id(),
            )
    logger.error(
        "llm_extract_table_batch_give_up | batch=%d | error=%s | trace_id=%s",
        batch_no, last_error, _trace_id(),
    )
    return {}


def _normalize_tables(
    payload: dict[str, Any],
    tables: list[dict[str, Any]],
    engine: TemplateEngine,
    *,
    row_cap: int,
) -> dict[str, list[dict[str, Any]]]:
    """按列定义归一化 LLM 返回的表格行（未知列丢弃、类型转换失败丢列、整行无有效列丢弃）。"""
    tables_out: dict[str, list[dict[str, Any]]] = {}
    raw_tables = payload.get("tables") if isinstance(payload, dict) else None
    if not isinstance(raw_tables, dict):
        return tables_out
    for table in tables:
        rows_raw = raw_tables.get(str(table["section_key"]))
        if not isinstance(rows_raw, list):
            continue
        col_defs = {col.get("key"): col for col in table["columns"]}
        rows: list[dict[str, Any]] = []
        for row_raw in rows_raw[:row_cap]:
            if not isinstance(row_raw, dict):
                continue
            row: dict[str, Any] = {}
            for col_key, cell_raw in row_raw.items():
                definition = col_defs.get(str(col_key))
                value = _clean_value(cell_raw)
                if definition is None or value in (None, ""):
                    continue
                normalized, error = engine.cast_value(value, definition)
                if error:
                    continue
                row[str(col_key)] = normalized
            if row:
                rows.append(row)
        if rows:
            tables_out[str(table["section_key"])] = rows
    return tables_out


_MAX_FRAGMENTS_PER_BATCH = 4  # 单批次合并的片段数上限（防单批结构过多导致混淆）


def _serialize_table_batches(
    table_fragments: list[dict[str, Any]], rows_per_batch: int
) -> list[str]:
    """把结构化表格片段合并分批序列化（表头+行；独立小节，不参与纯文本块截断）。

    小片段（调查表单张表通常 3~11 行）合并进同一批次（每批 ≤ ``rows_per_batch``
    行且 ≤ ``_MAX_FRAGMENTS_PER_BATCH`` 个片段，批内以「### 片段：标题」分隔），
    批次数从「每片段一批」降为个位数，配合并行调用把字段映射耗时压到分钟级；
    超长单片段仍按行数切多批，不截断丢行。
    """
    batches: list[str] = []
    current: list[str] = []
    current_rows = 0

    def _flush() -> None:
        nonlocal current, current_rows
        if current:
            batches.append("\n".join(current))
            current = []
            current_rows = 0

    for fragment in table_fragments:
        headers = [str(h) for h in (fragment.get("headers") or [])]
        rows = [row for row in (fragment.get("rows") or []) if isinstance(row, list)]
        if not rows:
            continue
        title = str(fragment.get("title") or "资料表格")
        for start in range(0, len(rows), rows_per_batch):
            chunk = rows[start:start + rows_per_batch]
            lines = [f"### 片段：{title}（本批第 {start + 1}~{start + len(chunk)} 行，共 {len(rows)} 行）"]
            if headers:
                lines.append("表头: " + " | ".join(headers))
            for offset, row in enumerate(chunk, start=start + 1):
                cells = [("" if cell is None else str(cell)) for cell in row]
                lines.append(f"行{offset}: " + " | ".join(cells))
            block = "\n".join(lines)
            # 超长片段的后续批次独立成批；当前批已满（行数或片段数）则先落盘
            if current and (current_rows + len(chunk) > rows_per_batch
                            or len(current) >= _MAX_FRAGMENTS_PER_BATCH):
                _flush()
            if len(chunk) >= rows_per_batch:
                batches.append(block)
            else:
                current.append(block)
                current_rows += len(chunk)
    _flush()
    return batches


def _normalize_dedupe_text(value: Any) -> str:
    """单元格文本归一化（NFKC + 去全部空白），供行覆盖比较使用。"""
    if value is None:
        return ""
    return "".join(unicodedata.normalize("NFKC", str(value)).split())


def _row_covers(kept_row: dict[str, Any], cand_row: dict[str, Any]) -> bool:
    """kept 行是否「覆盖」候选行：候选每个非空格在 kept 同名列非空，且值相等或
    归一化后互为子串（「固晶机」vs「固晶机1#」、「固晶、焊线车间」vs
    「固晶、焊线车间/固晶机」视为同一身份信息）。短串（<2 字符）不做子串判定，
    防单字符误命中（「1」in「21」类假覆盖）。"""
    for key, value in cand_row.items():
        if value in (None, ""):
            continue
        kept_value = kept_row.get(key)
        if kept_value in (None, ""):
            return False
        if str(kept_value) == str(value):
            continue
        cand_text = _normalize_dedupe_text(value)
        kept_text = _normalize_dedupe_text(kept_value)
        if not cand_text or not kept_text:
            return False
        if cand_text == kept_text:
            continue
        if len(cand_text) >= 2 and len(kept_text) >= 2 and (
            cand_text in kept_text or kept_text in cand_text
        ):
            continue
        return False
    return True


def dedupe_table_rows(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """表格跨批覆盖去重（session e3310336 表 C.8 行重复修复）。

    多批次（每片段一批）行合并时，无关片段（岗位表/检测结果表等仅命中「工种/
    车间」通用词）产出的半空行与真实数据行大量重叠。判定：候选行每个非空格被某
    已保留行覆盖（``_row_covers``）即丢弃。保留基准按**信息量（非空格数）降序、
    出现序稳定**选择——噪音片段批次常先于真实数据片段到达（按文档序），不能让
    先到的稀疏行挡住后到的完整行；最终输出按原行序返回，行内键序不变。

    Returns:
        ``(kept_rows, dropped_count)``。
    """
    if len(rows) <= 1:
        return list(rows), 0
    richness = [
        sum(1 for v in row.values() if v not in (None, "")) for row in rows
    ]
    order = sorted(range(len(rows)), key=lambda i: (-richness[i], i))
    kept_indexes: list[int] = []
    for i in order:
        row = rows[i]
        if any(_row_covers(rows[j], row) for j in kept_indexes):
            continue
        kept_indexes.append(i)
    kept_indexes.sort()
    return [rows[i] for i in kept_indexes], len(rows) - len(kept_indexes)


def drop_rows_missing_required(
    rows: list[dict[str, Any]], columns: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], int]:
    """表格必填列闸门：动态表格行缺失任一 ``required`` 列时整行丢弃。

    **默认关闭（``llm_extract_table_required_gate_enabled=false``，2026-12-03 会话
    9dd6d879 实证反转）**：真实调查资料的 required 列（单元/工作场所等）常为合并
    单元格分组列，片段逐行无值属常态，LLM 按防编造约束如实返回 null → 本闸门会把
    真实数据行整行系统性消灭（三模板零填充事故）。函数保留供显式开启（opt-in），
    仅供测试与个别确无合并单元格语料的部署使用。列为空（无 required 声明）时原样返回。

    Returns:
        ``(kept_rows, dropped_count)``。
    """
    required_keys = [
        str(col["key"])
        for col in columns or ()
        if col.get("required") and col.get("key")
    ]
    if not required_keys or len(rows) <= 0:
        return list(rows), 0
    kept: list[dict[str, Any]] = []
    dropped = 0
    for row in rows:
        if any(row.get(key) in (None, "") for key in required_keys):
            dropped += 1
            continue
        kept.append(row)
    return kept, dropped


def _fragment_column_names(fragment: dict[str, Any]) -> str:
    """片段可判定文本：标题 + 表头 + 全部数据行拼接（供相关性过滤）。

    docx 表片段的 ``headers`` 实为表名行（合并单元格首行），真正的数据表头在
    body 首行，且目标列名常出现在**中后部数据行**（如「原（辅）材料」表的原料列），
    判定文本必须覆盖全部数据行，否则目标片段会被误跳过（session 6a783ddc 实证：
    C.2 最相关的原辅材料表因前 3 行无列名交集被过滤，批次只剩无关封面片段）。
    """
    parts = [str(fragment.get("title") or "")]
    parts += [str(h or "") for h in (fragment.get("headers") or [])]
    for row in (fragment.get("rows") or []):
        if isinstance(row, list):
            parts += [str(cell or "")[:200] for cell in row]
    return " ".join(parts)


def _fragment_column_needles(tables: list[dict[str, Any]]) -> dict[str, list[str]]:
    """按模板列归并 needle（label + 同义词，去重），返回 ``列名 → needle 列表``。"""
    per_column: dict[str, list[str]] = {}
    for table in tables:
        for col in table["columns"]:
            key = str(col.get("key") or "")
            labels = [str(col.get("label") or ""), *MAP_FIELD_SYNONYMS.get(key, ())]
            needles = [item.strip() for item in labels if item and item.strip()]
            if needles:
                per_column.setdefault(key, [])
                for item in needles:
                    if item not in per_column[key]:
                        per_column[key].append(item)
    return per_column


def _filter_relevant_fragments_legacy(
    tables: list[dict[str, Any]], table_fragments: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """既有保守过滤（片段精选开关关闭态的回退路径，行为与 2026-12-03 前逐字节一致）。

    片段标题/表头与待填表格的列 label/同义词完全无交集时跳过；无标题/纯数字标题
    片段不参与过滤直接保留（宁多勿漏）；全部被判无关时回退不过滤。
    """
    if not tables:
        return table_fragments
    needles: list[str] = []
    for column_needles in _fragment_column_needles(tables).values():
        needles += column_needles
    kept: list[dict[str, Any]] = []
    skipped: list[str] = []
    for fragment in table_fragments:
        title = str(fragment.get("title") or "").strip()
        if not title or title.isdigit():
            # 标题缺失/无意义（「1」「2」…）：判定不可靠，保留（宁多勿漏）
            kept.append(fragment)
            continue
        text = _fragment_column_names(fragment)
        if not text.strip() or any(needle in text for needle in needles):
            kept.append(fragment)
        else:
            skipped.append(title)
    if skipped and not kept:
        # 全部被判无关：判定文本覆盖有限，回退不过滤防整模板漏抽
        logger.warning(
            "llm_extract_irrelevant_fragments_all_skipped | fallback_no_filter | "
            "fragments=%d | titles=%s",
            len(table_fragments), skipped[:8],
        )
        return table_fragments
    if skipped:
        logger.info(
            "llm_extract_irrelevant_fragments_skipped | skipped=%d | titles=%s",
            len(skipped), skipped[:8],
        )
    return kept


def _filter_relevant_fragments(
    tables: list[dict[str, Any]], table_fragments: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """片段精选（2026-12-03 填报提速，用户裁定路线）：按命中模板列数评分取最高分档。

    一份调查报告含十几张表（检测范围/岗位工种/原辅材料/职业病/检测结果…），旧保守
    过滤对无标题片段不设防（session e3310336：7 个无关片段全部进入表 C.8 抽取，14 个
    无效 LLM 批次占总耗时大头，且噪音行污染结果——行去重/必填闸门为此补设）。精选把
    无关片段挡在 LLM 之前：每片段按「命中模板列数」（label/同义词全行子串命中计 1 列）
    评分，仅保留最高分档片段（同分并列全留——同表跨页片段表头相同天然同分）。

    安全阀（宁多勿漏，任何情况不弱于现状）：
    - 最高分 < ``llm_extract_fragment_min_top_score``（默认 2）：全库弱信号，判据
      不可靠，**回退既有保守过滤**（有交集即保留 + 无标题不设防），不会比现状更激进；
    - 保留集为空：回退既有保守过滤。
    开关关闭（``llm_extract_fragment_select_enabled=false``）恒走既有保守过滤
    （``_filter_relevant_fragments_legacy``，行为与现状一致）。
    """
    if not tables:
        return table_fragments
    settings = get_settings()
    if not settings.llm_extract_fragment_select_enabled:
        return _filter_relevant_fragments_legacy(tables, table_fragments)
    per_column = _fragment_column_needles(tables)
    if not per_column:
        return table_fragments
    scored: list[tuple[dict[str, Any], int, str]] = []
    for fragment in table_fragments:
        text = _fragment_column_names(fragment)
        title = str(fragment.get("title") or "").strip() or "(无标题)"
        score = sum(
            1
            for needles in per_column.values()
            if text and any(needle in text for needle in needles)
        )
        scored.append((fragment, score, title))
    max_score = max(score for _f, score, _t in scored)
    if max_score < max(int(settings.llm_extract_fragment_min_top_score), 1):
        logger.info(
            "llm_extract_fragment_select | fallback_weak_signal | fragments=%d | max_score=%d",
            len(table_fragments), max_score,
        )
        return _filter_relevant_fragments_legacy(tables, table_fragments)
    kept = [fragment for fragment, score, _t in scored if score == max_score]
    if not kept:  # 防御性兜底（max_score 存在时理论不可达）
        return _filter_relevant_fragments_legacy(tables, table_fragments)
    skipped = [title for fragment, score, title in scored if score < max_score]
    logger.info(
        "llm_extract_fragment_select | fragments=%d | kept=%d | max_score=%d | skipped=%s",
        len(table_fragments), len(kept), max_score, skipped[:8],
    )
    return kept


async def _extract_tables_from_fragments(
    engine: TemplateEngine,
    tables: list[dict[str, Any]],
    table_fragments: list[dict[str, Any]],
    provider: Optional[str],
    step_reporter: StepReporter = None,
    system_prompt: Optional[str] = None,
    schema: Optional[dict[str, Any]] = None,
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    """结构化表格行抽取：片段按批（默认 40 行/批）并行调用 LLM，失败带 1 次重试。

    长表格不因单次上下文截断丢行；批次经 ``llm_extract_max_concurrency``（默认 4）
    限并发并行执行（llm_client 内置 QPS 限速兜底），结果按 section_key 稳定合并；
    无关片段（标题/表头与模板列无交集）先过滤，不产生无效调用。
    ``step_reporter`` 上报 ``filter_fragments`` 与 ``llm_extract_table_batch`` 工具步骤
    （批次并发执行时由回调实现保证顺序 append，事件循环内无并行写冲突）。
    QL-02：每批返回先过本地结构校验（未知 section / 未知列 / 缺列 / 非 dict 行），
    违规时追加一次定向修复调用，仍违规回退该批原 payload（现状路径）。

    Args:
        schema: 模板 Schema（QL-02 结构校验契约来源；None 时跳过校验与修复）。

    Returns:
        ``(merged, batch_repairs)``：按 section_key 合并的表格行；``batch_repairs``
        为触发过结构修复批次的留痕清单（每批至多 1 次修复，无违规批次不产生条目）。
    """
    rows_per_batch = max(int(get_settings().llm_extract_table_rows_per_batch), 1)
    # 单元格预算拆批（2026-12-03 会话 9dd6d879 二次实证）：思考型模型推理与正文共享
    # max_tokens（默认 8192）——宽表大批次（如 31 行×15 列）仅思考就把预算耗尽，正文
    # 为空（finish_reason=length）→ 重试同败 → 整批零行。紧凑协议只减小正文体积，
    # 思考量随批次规模增长，须按「行数×列数」限制单批输出规模：每批行数上限 =
    # min(行数配置, 单元格预算 ÷ 模板最大列数)，窄表不受影响（预算折算行数 ≥ 行数配置）
    max_columns = max(
        (len(table.get("columns") or []) for table in tables), default=1
    ) or 1
    cells_budget = max(int(get_settings().llm_extract_table_max_cells_per_batch), 1)
    rows_per_batch = min(rows_per_batch, max(1, cells_budget // max_columns))
    max_concurrency = max(int(get_settings().llm_extract_max_concurrency), 1)
    fragments = _filter_relevant_fragments(tables, table_fragments)
    # 工具级留痕：无关片段过滤（输入片段数 → 保留/跳过数）
    await _report_step(
        step_reporter, tool="filter_fragments",
        input_data={"fragments": len(table_fragments)},
        output_data={"kept": len(fragments), "skipped": len(table_fragments) - len(fragments)},
    )
    batches = _serialize_table_batches(fragments, rows_per_batch)
    if not batches:
        logger.info("llm_extract_tables_from_fragments | batches=0 | no_relevant_fragments")
        return {}, []

    semaphore = asyncio.Semaphore(max_concurrency)
    # QL-02：本函数调用点的表格 section key 集合（结构校验契约范围）
    section_keys = [str(table["section_key"]) for table in tables]
    batch_repairs: list[dict[str, Any]] = []

    async def _run_batch(index: int, batch_text: str) -> dict[str, list[dict[str, Any]]]:
        # G2：表格批次固定使用旧模板（不受 evidence 开关影响）——表格列 evidence
        # 无消费方（_normalize_tables 只按列定义归一），且 fragment 序号在单批
        # 上下文无意义，带 evidence 指引只会徒增思考开销
        # 紧凑输出协议（2026-12-03 会话 9dd6d879 实证）：宽表（15 列）逐行输出全键
        # pretty JSON 顶满 max_tokens（completion=8192, finish_reason=length）→ JSON
        # 截断解析失败 ×2 → 整批零行。null/空列省略 + 紧凑输出把行体积压到有值列级别
        # （行缺键=空值规范形态，``_normalize_tables`` 本就丢弃空格、下游按缺键消费）
        lines = [
            _RESULT_TEMPLATE,
            "",
            "## 待填表格（tables；每行为 {列key: 值}；"
            "值为 null 或空的列省略不写、只输出有值列；"
            "输出紧凑 JSON，禁止缩进与换行）",
        ]
        for table in tables:
            lines.append(f"[{table['section_key']}]")
            lines += [f"  {_format_field(col)}" for col in table["columns"]]
        lines += ["", "## 资料表格片段（结构化，表头+行）", batch_text]
        messages = [
            {"role": "system", "content": _compose_system_prompt(system_prompt)},
            {"role": "user", "content": "\n".join(lines)},
        ]
        batch_rows = sum(1 for line in batch_text.splitlines() if line.startswith("行"))
        batch_fragments = sum(1 for line in batch_text.splitlines() if line.startswith("### 片段："))
        started = time.perf_counter()
        async with semaphore:
            payload = await _call_with_retry(messages, provider, index)
        # QL-02：批次结构校验 + 至多 1 次定向修复（无违规零额外调用；schema 未传时跳过）
        payload, repair_info = await _repair_structure_once(
            payload=payload, messages=messages, schema=schema or {},
            table_section_keys=section_keys if schema else (),
            provider=provider,
        )
        if repair_info:
            batch_repairs.append({"batch": index, **repair_info})
        normalized = _normalize_tables(
            payload, tables, engine, row_cap=_MAX_ROWS_PER_TABLE_STRUCTURED
        )
        # 工具级留痕：逐批 LLM 调用（含重试结果；重试后仍失败记 failed）
        step_output: dict[str, Any] = (
            {"rows": sum(len(rows) for rows in normalized.values()),
             "section_keys": sorted(normalized)}
            if payload else {"error": "批次调用重试后仍失败"}
        )
        if repair_info:
            step_output["schema_repair"] = repair_info
        batch_columns = [col for table in tables for col in (table.get("columns") or [])]
        await _report_step(
            step_reporter, tool="llm_extract_table_batch",
            content=f"表格批次 {index}（{_field_names_summary(batch_columns, limit=6)}）",
            input_data={"batch": index, "rows": batch_rows, "fragments": batch_fragments,
                        "chars": len(batch_text)},
            output_data=step_output,
            status="completed" if payload else "failed",
            duration_ms=int((time.perf_counter() - started) * 1000),
        )
        return normalized

    batch_results = await asyncio.gather(
        *[_run_batch(index, batch_text) for index, batch_text in enumerate(batches, start=1)]
    )
    merged: dict[str, list[dict[str, Any]]] = {}
    for batch_rows in batch_results:
        for section_key, rows in batch_rows.items():
            merged.setdefault(section_key, []).extend(rows)
    # 跨批行清理（2026-12-02，session e3310336 表 C.8 行重复修复）：覆盖去重 +
    # 必填列闸门；两开关关闭时此段零效果（与现状逐字节一致）
    settings = get_settings()
    cleanup_stats: dict[str, Any] = {}
    if settings.llm_extract_table_dedupe_enabled or settings.llm_extract_table_required_gate_enabled:
        for table in tables:
            key = str(table["section_key"])
            rows = merged.get(key)
            if not rows:
                continue
            before = len(rows)
            dup_dropped = required_dropped = 0
            if settings.llm_extract_table_dedupe_enabled:
                rows, dup_dropped = dedupe_table_rows(rows)
            if settings.llm_extract_table_required_gate_enabled:
                rows, required_dropped = drop_rows_missing_required(
                    rows, table.get("columns") or []
                )
            merged[key] = rows
            if dup_dropped or required_dropped:
                cleanup_stats[key] = {
                    "before": before,
                    "after": len(rows),
                    "deduped": dup_dropped,
                    "missing_required": required_dropped,
                }
                logger.warning(
                    "llm_extract_table_row_cleanup | section=%s | before=%d | after=%d | "
                    "dup_dropped=%d | missing_required_dropped=%d",
                    key, before, len(rows), dup_dropped, required_dropped,
                )
        if cleanup_stats:
            await _report_step(
                step_reporter, tool="table_row_cleanup",
                input_data={"sections": len(cleanup_stats)},
                output_data=cleanup_stats,
            )
    batch_repairs.sort(key=lambda item: int(item.get("batch", 0)))  # 并发完成序 → 批次稳定序
    # QL02-1：开关关闭时日志格式与现状逐字节一致（repairs 后缀条件拼接）
    repair_log_suffix = f" | repairs={len(batch_repairs)}" if get_settings().extract_schema_repair_enabled else ""
    logger.info(
        "llm_extract_tables_from_fragments | batches=%d | concurrency=%d | tables=%d | rows=%s" + repair_log_suffix,
        len(batches), max_concurrency, len(merged), {key: len(rows) for key, rows in merged.items()},
    )
    return merged, batch_repairs


def _schema_for_field_keys(schema: dict[str, Any], keys: Iterable[str]) -> dict[str, Any]:
    """构造仅含指定标量字段的 Schema 副本（分字段并行抽取的分块载体的）。

    - 仅保留 ``sections[].fields`` 中 key 命中的字段，全部命不中的 section 剔除；
    - **剥离全部表格 section**（``section.table``）——表格行抽取由分块调用方统一
      执行一次，避免每个分块重复抽表格；
    - Schema 其余顶层键（render_mode/source_xlsx 等）原样保留。
    """
    key_set = {str(key) for key in keys}
    sections: list[dict[str, Any]] = []
    for section in (schema or {}).get("sections") or []:
        if section.get("table"):
            continue
        fields = [fld for fld in (section.get("fields") or []) if str(fld.get("key") or "") in key_set]
        if fields:
            sections.append({**section, "fields": fields})
    return {**(schema or {}), "sections": sections}


def _merge_chunk_results(results: list[dict[str, Any]], provider: Optional[str]) -> dict[str, Any]:
    """合并分字段并行抽取的各分块结果（键语义与单次抽取完全一致）。

    - values：按分块顺序 update（后块不覆盖前块已有值——分块间字段不相交，防御性兜底）；
    - evidence_states/evidence_quotes：dict update；
    - reextract_candidates：保序拼接去重；
    - verified_count/unverified_count/pending_count：求和；
    - pending_fields：拼接；
    - schema_repair：仅当任一分块触发修复时存在（scalar 逐块列表并入 table_batches 恒空，
      repair_calls 求和），无违规时零新增键（与现状兼容）。
    """
    merged: dict[str, Any] = {"values": {}, "tables": {}, "provider": provider or "default"}
    candidates: list[str] = []
    pending_fields: list[dict[str, Any]] = []
    verified = unverified = pending_count = 0
    scalar_repairs: list[dict[str, Any]] = []
    for result in results:
        merged["values"].update(result.get("values") or {})
        states = result.get("evidence_states") or {}
        quotes = result.get("evidence_quotes") or {}
        if states:
            merged.setdefault("evidence_states", {}).update(states)
        if quotes:
            merged.setdefault("evidence_quotes", {}).update(quotes)
        candidates.extend(result.get("reextract_candidates") or [])
        verified += int(result.get("verified_count") or 0)
        unverified += int(result.get("unverified_count") or 0)
        chunk_pending = result.get("pending_fields") or []
        if chunk_pending:
            merged.setdefault("pending_fields", []).extend(chunk_pending)
        pending_count += int(result.get("pending_count") or 0)
        repair = result.get("schema_repair") or {}
        if isinstance(repair, dict) and repair.get("scalar"):
            scalar_repairs.append(repair["scalar"])
    if candidates:
        merged["reextract_candidates"] = list(dict.fromkeys(candidates))
    if verified or merged.get("evidence_states"):
        merged["verified_count"] = verified
        merged["unverified_count"] = unverified
    if merged.get("pending_fields"):
        merged["pending_count"] = pending_count
    if scalar_repairs:
        merged["schema_repair"] = {
            "scalar": scalar_repairs if len(scalar_repairs) > 1 else scalar_repairs[0],
            "table_batches": [],
            "repair_calls": len(scalar_repairs),
        }
    return merged


async def _extract_fields_chunked(
    *,
    schema: dict[str, Any],
    fields: list[dict[str, Any]],
    tables: list[dict[str, Any]],
    chunk_size: int,
    max_concurrency: int,
    skip_keys: set[str],
    user_text: str,
    material_texts: Optional[list[str]],
    key_values: Optional[list[dict[str, Any]]],
    table_fragments: Optional[list[dict[str, Any]]],
    provider: Optional[str],
    step_reporter: StepReporter,
    system_prompt: Optional[str],
    semantic_context: Optional[str],
) -> dict[str, Any]:
    """分字段并行抽取：标量字段按 chunk 分组并行调用后合并；表格由本函数统一抽取一次。

    分块子调用复用 :func:`extract_missing_fields` 全部既有能力（QL-01 证据链 /
    QL-02 结构修复 / QL-03 待补清单 / 语义坐标扩充），仅载入该分块的 Schema；
    ``table_fragments`` 原样传入作标量上下文（子 Schema 无表格 section，不会触发表格
    行抽取）。并发受 ``max_concurrency`` 信号量约束（与表格批次并发同源配置）；
    任一分块失败不影响其余分块（失败分块按空结果合并，与单次调用失败降级语义一致）。
    """
    chunks = [fields[index:index + chunk_size] for index in range(0, len(fields), chunk_size)]
    semaphore = asyncio.Semaphore(max_concurrency)

    async def _run_chunk(chunk: list[dict[str, Any]]) -> dict[str, Any]:
        keys = [str(fld.get("key")) for fld in chunk]
        async with semaphore:
            return await extract_missing_fields(
                schema=_schema_for_field_keys(schema, keys),
                skip_keys=None,
                user_text=user_text,
                material_texts=material_texts,
                key_values=key_values,
                table_fragments=table_fragments,
                provider=provider,
                step_reporter=step_reporter,
                system_prompt=system_prompt,
                semantic_context=semantic_context,
            )

    results = await asyncio.gather(*[_run_chunk(chunk) for chunk in chunks], return_exceptions=True)
    ok_results: list[dict[str, Any]] = []
    failed = 0
    for item in results:
        if isinstance(item, BaseException):
            failed += 1
            logger.warning("llm_extract_chunk_failed | error=%s", item)
            continue
        ok_results.append(item)
    merged = _merge_chunk_results(ok_results, provider)

    # 表格行抽取：不分块，统一执行一次（与单次抽取路径同一实现）
    if tables:
        engine = TemplateEngine()
        tables_out, batch_repairs = await _extract_tables_from_fragments(
            engine, tables, table_fragments or [], provider, step_reporter,
            system_prompt=system_prompt, schema=schema,
        )
        merged["tables"] = tables_out
        if batch_repairs:
            repair = merged.get("schema_repair") or {}
            repair["table_batches"] = batch_repairs
            repair["repair_calls"] = int(repair.get("repair_calls") or 0) + len(batch_repairs)
            merged["schema_repair"] = repair
    logger.info(
        "llm_extract_chunked_done | fields=%d | chunks=%d | failed_chunks=%d | values=%d | tables=%d",
        len(fields), len(chunks), failed, len(merged.get("values") or {}), len(merged.get("tables") or {}),
    )
    return merged


async def extract_missing_fields(
    *,
    schema: dict[str, Any],
    skip_keys: Optional[set[str]] = None,
    user_text: str = "",
    material_texts: Optional[list[str]] = None,
    key_values: Optional[list[dict[str, Any]]] = None,
    table_fragments: Optional[list[dict[str, Any]]] = None,
    provider: Optional[str] = None,
    step_reporter: StepReporter = None,
    system_prompt: Optional[str] = None,
    semantic_context: Optional[str] = None,
) -> dict[str, Any]:
    """LLM 补抽规则未命中的标量字段与表格行。

    Args:
        schema: 模板 Schema。
        skip_keys: 规则已命中、无需 LLM 补抽的字段 key。
        user_text: 用户描述。
        material_texts: 资料纯文本块（兜底路径输入）。
        key_values: 资料 key_value 拆分片段（``[{"key","value"}]``，结构化上下文）。
        table_fragments: 资料表格拆分片段（``[{"headers","rows",...}]``）；提供时表格行
            走分批结构化路径，否则保留纯文本兜底路径。
        provider: LLM 供应商覆盖。
        step_reporter: 可选异步回调（入参 dict 含 tool/input/output/status/duration_ms），
            用于思考链工具级留痕（llm_extract_scalar / llm_extract_table_batch /
            filter_fragments）；回调异常由 ``_report_step`` 兜底，不影响抽取主流程。
        system_prompt: 会话生效的自定义系统提示词（H7 提示词会话绑定；None 用内置默认）。
            作为前缀注入，内置防编造约束恒拼接在末尾（见 ``_compose_system_prompt``）。
        semantic_context: 语义坐标系扩充块（表单场景/用途 + 待抽字段填写规则 + 术语
            解析，语义协调器产出；None 表示无语义坐标）。注入为独立小节，
            内置防编造约束不受影响。

    Returns:
        ``{"values": {key: value}, "tables": {section_key: [row]}, "provider": str}``；
        证据开关（``extract_evidence_enabled``）开启且抽到值时额外携带
        ``evidence_states``（key → verified/unverified/no_evidence）、
        ``evidence_quotes``（key → 原文摘录，仅 verified 字段回传）、
        ``reextract_candidates``
        （unverified 且非 null 的字段 key 清单，供 field_refine 下游消费）、
        ``verified_count`` / ``unverified_count``；结构修复开关
        （``extract_schema_repair_enabled``，QL-02）开启且发现结构违规时额外携带
        ``schema_repair``（标量/表格批次违规清单（已脱敏截断）、违规数、修复后违规数、
        是否回退、修复调用数；无违规时零新增键，向后兼容）；
        待补清单（QL-03）跟随证据开关：``extract_evidence_enabled`` 开启时恒携带
        ``pending_fields``（值为 null/缺失标量字段的空值原因分类
        ``[{key, label, reason}]``，reason ∈ not_found / weak_signal / invalid_type /
        unverified / unknown，纯确定性零 LLM）与 ``pending_count``（无空值字段为
        空列表，键仍在）；关闭时零新增键（与现状逐字节一致）。
        失败/降级时 values 与 tables
        均为空 dict（调用方无感合并）。
    """
    engine = TemplateEngine()
    fields = _field_catalog(schema, skip_keys or set())
    tables = _table_targets(schema)
    key_values = [pair for pair in (key_values or []) if isinstance(pair, dict) and pair.get("key")]
    table_fragments = [
        frag for frag in (table_fragments or [])
        if isinstance(frag, dict) and frag.get("rows")
    ]
    if not fields and not tables:
        return {"values": {}, "tables": {}, "provider": "skip"}

    # 分字段并行抽取（2026-10-09 P0）：长 schema 按字段分块并行调用后合并——
    # 单次全量抽取 30+ 字段时指令稀释是长尾字段漏抽主因之一；表格 section 不参与
    # 分块（由本函数尾部既有表格分支统一抽取一次），分块仅作用于标量字段。
    # 关闭时与现状单次全量抽取一致（逐字节兼容）。
    _chunk_settings = get_settings()
    _chunk_size = max(int(_chunk_settings.extract_field_chunk_size), 1)
    if _chunk_settings.extract_field_chunk_enabled and len(fields) > _chunk_size:
        return await _extract_fields_chunked(
            schema=schema,
            fields=fields,
            tables=tables,
            chunk_size=_chunk_size,
            max_concurrency=max(int(_chunk_settings.llm_extract_max_concurrency), 1),
            skip_keys=skip_keys or set(),
            user_text=user_text,
            material_texts=material_texts,
            key_values=key_values,
            table_fragments=table_fragments,
            provider=provider,
            step_reporter=step_reporter,
            system_prompt=system_prompt,
            semantic_context=semantic_context,
        )

    # 仅表格快速路径（FILL_LOOP 表格恢复调用：skip 全部标量字段）——跳过标量 LLM 调用，
    # 直接走表格行分批抽取（省一次空字段的无意义调用）
    if not fields and tables and table_fragments:
        engine = TemplateEngine()
        tables_out, batch_repairs = await _extract_tables_from_fragments(
            engine, tables, table_fragments, provider, step_reporter,
            system_prompt=system_prompt, schema=schema,
        )
        result: dict[str, Any] = {"values": {}, "tables": tables_out, "provider": provider or "default"}
        if batch_repairs:
            result["schema_repair"] = {
                "scalar": None,
                "table_batches": batch_repairs,
                "repair_calls": len(batch_repairs),
            }
        logger.info(
            "llm_extract_tables_only | tables=%d | provider=%s", len(tables_out), provider or "default",
        )
        return result

    # 结构化路径：有表格片段即启用——标量调用注入表格摘要（纯标量模板的字段值
    # 常藏在资料表格里，如 C.1 基本信息表）；Schema 另有表格 section 时表格行
    # 仍走分批结构化抽取（长表格不截断）
    if table_fragments:
        table_context = _serialize_table_context(table_fragments)
        lines = _build_prompt_lines(
            fields=fields, tables=[], user_text=user_text, material_texts=material_texts,
            key_values=key_values, table_context=table_context,
            semantic_context=semantic_context,
        )
        messages = [
            {"role": "system", "content": _compose_system_prompt(system_prompt)},
            {"role": "user", "content": "\n".join(lines)},
        ]
        try:
            payload = await _call_llm_json(messages, provider)
        except Exception as exc:  # noqa: BLE001 —— 标量补抽失败不阻断主流程
            logger.warning("llm_extract_failed | error=%s | trace_id=%s", exc, _trace_id())
            # 工具级留痕：标量补抽失败（failed 子步骤）
            await _report_step(
                step_reporter, tool="llm_extract_scalar",
                content=f"标量字段：{_field_names_summary(fields)}",
                input_data={"fields": len(fields), "key_values": len(key_values),
                            "table_context": len(table_context)},
                output_data={"error": str(exc)[:300]}, status="failed",
            )
            return {"values": {}, "tables": {}, "provider": "error"}
        # QL-02：标量返回结构校验 + 至多 1 次定向修复（本调用不含表格 → tables 层跳过）
        payload, scalar_repair = await _repair_structure_once(
            payload=payload, messages=messages, schema=schema,
            table_section_keys=(), provider=provider,
        )
        values_out = _normalize_values(payload, fields, engine)
        # 字段级证据引文（QL-01）+ 待补清单（QL-03）：空值原因分类，零 LLM；
        # 跟随 evidence 开关门控；证据上下文只构造一次、两 extras 共享（S2 收敛）
        evidence_context: Optional[list[str]] = None
        if get_settings().extract_evidence_enabled:
            evidence_context = _evidence_context_texts(
                user_text=user_text, material_texts=material_texts,
                key_values=key_values, table_fragments=table_fragments,
            )
        evidence_extras = _evidence_result_extras(
            payload=payload, values_out=values_out, context_texts=evidence_context,
        )
        pending_extras = _pending_fields_result_extras(
            fields=fields, values_out=values_out, context_texts=evidence_context,
            evidence_states=evidence_extras.get("evidence_states") or {},
            scalar_repair=scalar_repair,
        )
        step_output: dict[str, Any] = {"values": len(values_out)}
        if evidence_extras:
            step_output["evidence_verified"] = evidence_extras["verified_count"]
            step_output["evidence_unverified"] = evidence_extras["unverified_count"]
        if pending_extras:
            step_output["pending_count"] = pending_extras["pending_count"]
        if scalar_repair:
            step_output["schema_repair"] = scalar_repair
        # 工具级留痕：标量补抽成功（content 携带具体字段名，2026-10-25 用户需求）
        await _report_step(
            step_reporter, tool="llm_extract_scalar",
            content=f"标量字段：{_field_names_summary(fields)}",
            input_data={"fields": len(fields), "key_values": len(key_values),
                        "table_context": len(table_context)},
            output_data=step_output,
        )
        tables_out: dict[str, list[dict[str, Any]]] = {}
        batch_repairs: list[dict[str, Any]] = []
        if tables:
            tables_out, batch_repairs = await _extract_tables_from_fragments(
                engine, tables, table_fragments, provider, step_reporter,
                system_prompt=system_prompt, schema=schema,
            )
        repair_suffix = (
            f" | schema_repairs={(1 if scalar_repair else 0) + len(batch_repairs)}"
            if (scalar_repair or batch_repairs) else ""
        )
        logger.info(
            "llm_extract_done | values=%d | tables=%d | provider=%s | mode=structured%s%s",
            len(values_out), len(tables_out), provider or "default",
            _evidence_log_suffix(evidence_extras), repair_suffix,
        )
        result = {"values": values_out, "tables": tables_out, "provider": provider or "default"}
        if evidence_extras:
            result.update(evidence_extras)
        if pending_extras:
            result.update(pending_extras)
        repair_extras = _schema_repair_result_extras(scalar_repair, batch_repairs)
        if repair_extras:
            result["schema_repair"] = repair_extras
        return result

    # 纯文本兜底路径（保留历史行为）：标量 + 表格一次调用完成
    lines = _build_prompt_lines(
        fields=fields, tables=tables, user_text=user_text, material_texts=material_texts,
        key_values=key_values, semantic_context=semantic_context,
    )
    messages = [
        {"role": "system", "content": _compose_system_prompt(system_prompt)},
        {"role": "user", "content": "\n".join(lines)},
    ]
    try:
        payload = await _call_llm_json(messages, provider)
    except Exception as exc:  # noqa: BLE001 —— 补抽失败不阻断主流程
        logger.warning("llm_extract_failed | error=%s | trace_id=%s", exc, _trace_id())
        await _report_step(
            step_reporter, tool="llm_extract_scalar",
            content=f"标量字段：{_field_names_summary(fields)}",
            input_data={"fields": len(fields), "key_values": len(key_values),
                        "table_context": 0},
            output_data={"error": str(exc)[:300]}, status="failed",
        )
        return {"values": {}, "tables": {}, "provider": "error"}

    # QL-02：返回结构校验 + 至多 1 次定向修复（本调用点含待填表格 → tables 层全量校验）
    payload, scalar_repair = await _repair_structure_once(
        payload=payload, messages=messages, schema=schema,
        table_section_keys=[str(table["section_key"]) for table in tables],
        provider=provider,
    )
    values_out = _normalize_values(payload, fields, engine)
    tables_out = _normalize_tables(payload, tables, engine, row_cap=_MAX_ROWS_PER_TABLE)
    # 字段级证据引文（QL-01）+ 待补清单（QL-03）：空值原因分类，零 LLM；
    # 跟随 evidence 开关门控；证据上下文只构造一次、两 extras 共享（S2 收敛）
    evidence_context: Optional[list[str]] = None
    if get_settings().extract_evidence_enabled:
        evidence_context = _evidence_context_texts(
            user_text=user_text, material_texts=material_texts,
            key_values=key_values, table_fragments=table_fragments,
        )
    evidence_extras = _evidence_result_extras(
        payload=payload, values_out=values_out, context_texts=evidence_context,
    )
    pending_extras = _pending_fields_result_extras(
        fields=fields, values_out=values_out, context_texts=evidence_context,
        evidence_states=evidence_extras.get("evidence_states") or {},
        scalar_repair=scalar_repair,
    )
    step_output = {"values": len(values_out)}
    if evidence_extras:
        step_output["evidence_verified"] = evidence_extras["verified_count"]
        step_output["evidence_unverified"] = evidence_extras["unverified_count"]
    if pending_extras:
        step_output["pending_count"] = pending_extras["pending_count"]
    if scalar_repair:
        step_output["schema_repair"] = scalar_repair
    await _report_step(
        step_reporter, tool="llm_extract_scalar",
        content=f"标量字段：{_field_names_summary(fields)}",
        input_data={"fields": len(fields), "key_values": len(key_values), "table_context": 0},
        output_data=step_output,
    )

    repair_suffix = f" | schema_repairs={1 if scalar_repair else 0}" if scalar_repair else ""
    logger.info(
        "llm_extract_done | values=%d | tables=%d | provider=%s | mode=text%s%s",
        len(values_out), len(tables_out), provider or "default",
        _evidence_log_suffix(evidence_extras), repair_suffix,
    )
    result = {"values": values_out, "tables": tables_out, "provider": provider or "default"}
    if evidence_extras:
        result.update(evidence_extras)
    if pending_extras:
        result.update(pending_extras)
    repair_extras = _schema_repair_result_extras(scalar_repair, [])
    if repair_extras:
        result["schema_repair"] = repair_extras
    return result


def _normalize_values(
    payload: dict[str, Any], fields: list[dict[str, Any]], engine: TemplateEngine
) -> dict[str, Any]:
    """按字段定义清洗/归一化 LLM 返回的标量值（null 串、未知 key、cast 失败丢弃）。

    QL02-3 口径收敛（QL-04 批次）：integer/number 字段的「数字+单位」混写字符串
    （「12人」「约 350」）在直接 cast 失败时以 ``loose_number`` 预提取数值重试一次
    （与规则路径 ``key_values_to_structured`` 同口径）；仍失败才丢弃（值置 null，
    类型违规由结构校验器记 violation → 修复/invalid_type 归因，penalty 语义不变）。
    直接 cast 可收口的值（如「1e5」）不走 loose 降级，避免精度倒退。
    """
    values_out: dict[str, Any] = {}
    field_defs = {fld.get("key"): fld for fld in fields}
    for key, raw in _normalize_payload_values(payload).items():
        definition = field_defs.get(str(key))
        value = _clean_value(raw)
        if definition is None or value in (None, ""):
            continue
        normalized, error = engine.cast_value(value, definition)
        if error and str(definition.get("type") or "string") in ("integer", "number") \
                and isinstance(value, str):
            loosened = loose_number(value)
            if loosened is not None:
                normalized, error = engine.cast_value(loosened, definition)
        if error or normalized in (None, ""):
            logger.debug("llm_extract_value_dropped | key=%s | error=%s", key, error)
            continue
        values_out[str(key)] = normalized
    return values_out


# ---------------------------------------------------------------- 结构化输出契约强化（QL-02）

#: 单次结构校验违规描述条数上限（超大表格逐行违规时截断，防修复提示词 / 日志 / extras 膨胀）
_MAX_STRUCTURE_VIOLATIONS = 20

#: 违规描述单条截断长度（先脱敏后截断，入 extras / 日志 / 思考链前统一口径，R6）
_VIOLATION_TEXT_CHARS = 200


def _schema_scalar_fields(schema: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """schema 全部标量字段定义（key → 定义；跳过 image 字段，与抽取目标同口径）。"""
    fields: dict[str, dict[str, Any]] = {}
    for section in schema.get("sections", []) or []:
        for fld in section.get("fields", []) or []:
            key = fld.get("key")
            if not key or fld.get("type") == "image":
                continue
            fields[str(key)] = fld
    return fields


def _schema_table_columns(schema: dict[str, Any], section_key: str) -> list[dict[str, Any]]:
    """schema 指定表格 section 的列定义（跳过 image 列，与 ``_table_targets`` 同口径）。"""
    for section in schema.get("sections", []) or []:
        if str(section.get("key")) != section_key:
            continue
        table = section.get("table")
        if not table:
            return []
        return [col for col in (table.get("columns") or []) if col.get("type") != "image"]
    return []


def _value_type_violations(key: str, value: Any, definition: dict[str, Any]) -> list[str]:
    """单字段值与 Schema 类型契约检查（QL-02；null/空值跳过——未抽到不算违规）。

    QL02-2/3 口径收敛（QL-04 批次）：判定复用 ``TemplateEngine.cast_value``——
    cast 成功 = 无违规；cast 失败 = 违规。消除旧版「校验器严于 cast 收口」造成的
    有界无效修复：枚举继承双向子串兜底（「委托」命中可选值「委托检测」）、日期继承
    ``[:10]`` 截断与分隔符宽容（"2026-08-05 10:00:00" 可收口）、integer/number 继承
    ``loose_number`` 混写收口（「12人」不算违规）。违规描述后缀（值类型不符 /
    日期格式不符 / 取值不在枚举）保持稳定——``_repair_violation_keys`` 解析与
    ``classify_missing_fields`` invalid_type 归因依赖该模式。
    """
    ftype = str(definition.get("type") or "string")
    if ftype in ("string", "text", "boolean"):
        # string/text 任意标量均可 str 收口；boolean 由 cast_value 语义收口（是/true/1...）
        return []
    if ftype in ("integer", "number") and isinstance(value, bool):
        # bool 是 int 子类，cast 会误收口（True→1）——显式拦截语义漂移
        return [f"字段 {key} 值类型不符：期望 {ftype}，实际为布尔值"]
    _, error = _CAST_ENGINE.cast_value(value, definition)
    if error is None:
        return []
    if ftype in ("integer", "number") and isinstance(value, str) \
            and loose_number(value) is not None:
        return []  # 「12人」等数字混写由 _normalize_values loose_number 预提取收口
    if ftype == "date":
        return [f"字段 {key} 日期格式不符：期望 YYYY-MM-DD 或 YYYY/M/D"]
    if ftype == "enum":
        options = [str(opt) for opt in (definition.get("options") or [])]
        shown = "、".join(options[:8]) + ("…" if len(options) > 8 else "")
        return [f"字段 {key} 取值不在枚举可选值中（可选：{shown}）"]
    return [f"字段 {key} 值类型不符：期望 {ftype}"]


def validate_extraction_structure(
    schema: dict[str, Any],
    parsed: Any,
    *,
    table_section_keys: Iterable[str] = (),
) -> list[str]:
    """本地结构校验器（QL-02，纯函数）：LLM 抽取返回与模板 Schema 的契约检查。

    检查项（反格式漂移 / 反惰性）：
    - values 层：非 dict 违规；字段值为 dict/list 违规；其余类型判定**复用
      ``cast_value`` 收口**（QL02-2/3 口径收敛，QL-04 批次）：cast 失败 = 违规，
      cast 成功 = 无违规——integer/number「12人」等混写（loose_number 可收口）、
      枚举双向子串命中（「委托」↔「委托检测」）、日期 ``[:10]`` 截断与分隔符宽容
      （"2026-08-05 10:00:00"）均不算违规；未知字段 key 由现状归一化路径丢弃，
      不计违规；
    - tables 层（仅 ``table_section_keys`` 非空时检查）：缺 tables 键或非 dict 违规；
      section key 不在集合违规；rows 非数组违规；行非 dict 违规；行含 schema 列之外的
      未知列违规；**行缺失 schema 列不违规**（2026-12-03 紧凑输出协议：表格行 null/
      空列省略键是规范形态，``_normalize_tables`` 本就丢弃空格、下游按缺键消费；
      缺必填信息由 pending/required_missing 与 G4 封顶如实反映，不再触发修复调用）；
    - 顶层：缺 values/tables 键（json_object 模式 parse 成 dict 但结构残缺）违规；
      ``{"mappings": [...]}`` 为 Mock 已知降级形态（既有归一化可消费），不算残缺；
      声明了表格的调用点（``table_section_keys`` 非空）payload 已带 tables dict 时
      values 缺失可容忍（表格批次调用点只要求 tables，不容忍会每批必然误修复）。

    Args:
        schema: 模板 Schema（字段/列类型契约来源）。
        parsed: LLM 返回的 JSON 对象。
        table_section_keys: 本次调用点要求返回的表格 section key 集合（空表示本调用
            不涉及表格——如结构化路径的标量调用，tables 层整体跳过）。

    Returns:
        违规描述列表（含字段/列 key，供修复调用与日志）；超 ``_MAX_STRUCTURE_VIOLATIONS``
        条截断并附省略说明。
    """
    violations: list[str] = []
    field_defs = _schema_scalar_fields(schema)
    section_keys = {str(key) for key in (table_section_keys or ())}
    if not isinstance(parsed, dict):
        return [f"顶层结构残缺：期望 JSON 对象，实际为 {type(parsed).__name__}"]
    # Mock 已知降级形态（{"mappings": [...]}，_normalize_payload_values 可消费）：不视为结构残缺
    values = parsed.get("values")
    if not isinstance(values, dict) and isinstance(parsed.get("mappings"), list):
        return []
    raw_tables = parsed.get("tables") if section_keys else None
    tables_present = isinstance(raw_tables, dict)
    if not isinstance(values, dict):
        # 表格批次调用点只要求 tables（payload 带 tables dict 而 values 缺失属正常形态，
        # 不容忍会造成每批必然误修复）；values 与 tables 皆缺才算结构残缺
        if field_defs and (not section_keys or not tables_present):
            violations.append("顶层缺 values 键或 values 非对象（结构残缺）")
    else:
        for key, raw in values.items():
            definition = field_defs.get(str(key))
            if definition is None:
                continue
            cleaned = _clean_value(raw)
            if cleaned is None:
                continue
            if isinstance(cleaned, (dict, list)):
                violations.append(
                    f"字段 {key} 值类型不符：期望标量，实际为 {type(cleaned).__name__}"
                )
                continue
            violations.extend(_value_type_violations(str(key), cleaned, definition))
    if section_keys and not tables_present:
        violations.append("顶层缺 tables 键或 tables 非对象（结构残缺）")
    elif tables_present:
        for section_key, rows_raw in raw_tables.items():
            section_key = str(section_key)
            if section_key not in section_keys:
                violations.append(f"表格 section {section_key} 不在模板表格清单中（未知 section）")
                continue
            col_defs = _schema_table_columns(schema, section_key)
            col_keys = [str(col.get("key")) for col in col_defs if col.get("key")]
            if not isinstance(rows_raw, list):
                violations.append(f"表格 {section_key} 的 rows 非数组（结构残缺）")
                continue
            for offset, row in enumerate(rows_raw, start=1):
                if not isinstance(row, dict):
                    violations.append(f"表格 {section_key} 第 {offset} 行非对象（行结构违规）")
                    continue
                unknown = [str(col) for col in row if str(col) not in col_keys]
                if unknown:
                    violations.append(
                        f"表格 {section_key} 第 {offset} 行含未知列：{'、'.join(unknown[:6])}"
                    )
                # 行缺失列不违规（2026-12-03 紧凑输出协议：null/空列省略键是规范形态，
                # 行缺键=空值；缺列不再触发修复调用——修复只是补 null，归一化后与
                # 不修复终态相同，徒增一次全 prompt 调用）
    if len(violations) > _MAX_STRUCTURE_VIOLATIONS:
        omitted = len(violations) - _MAX_STRUCTURE_VIOLATIONS
        violations = violations[:_MAX_STRUCTURE_VIOLATIONS]
        violations.append(f"（其余 {omitted} 条违规略）")
    return violations


def _safe_violations(violations: list[str]) -> list[str]:
    """违规描述脱敏 + 截断（入 extras / 日志 / 思考链前统一口径，R6）。"""
    return [mask_text(str(item))[:_VIOLATION_TEXT_CHARS] for item in violations]


def _repair_user_suffix(violations: list[str]) -> str:
    """修复调用的用户侧违规说明（原提示词之后追加，要求只返回修正后的完整 JSON）。"""
    lines = ["## 上次输出结构违规（必须修正）"]
    lines += [f"- {item}" for item in violations]
    lines.append(
        "上次输出存在如下结构违规：请只返回修正后的完整 JSON，遵守字段类型与表格列定义；"
        "其余输出要求不变，找不到的信息一律 null，禁止编造。"
    )
    return "\n".join(lines)


def _repair_messages(
    messages: list[dict[str, str]], violations: list[str]
) -> list[dict[str, str]]:
    """构造修复调用消息：system prompt 原样（内置防编造约束恒在末尾），user 侧附违规清单。"""
    repaired = [dict(message) for message in messages]
    repaired[-1]["content"] = f"{repaired[-1]['content']}\n\n{_repair_user_suffix(violations)}"
    return repaired


def _merge_evidence_on_repair(
    original: dict[str, Any], repaired: dict[str, Any]
) -> dict[str, Any]:
    """修复接管时保全 QL-01 证据链：值未变化的字段透传原 evidence（证据开关关闭时原样返回）。

    修复调用按原提示词重出完整 JSON，但可能省略 evidence 小节——直接接管会让未变化
    字段的证据状态退化为 no_evidence（0.85）。此处仅对「修复前后原始值完全一致」的
    字段合并原 evidence 条目（确定性、无副作用）；值有变化的字段不合并（原引文对
    新值不再可信，交由 QL-01 校验按新 payload 口径判定）。
    """
    if not get_settings().extract_evidence_enabled:
        return repaired
    original_evidence = original.get("evidence")
    original_values = original.get("values")
    if not isinstance(original_evidence, dict) or not original_evidence:
        return repaired
    if not isinstance(original_values, dict):
        return repaired
    repaired_values = repaired.get("values") if isinstance(repaired.get("values"), dict) else {}
    repaired_evidence = repaired.get("evidence") if isinstance(repaired.get("evidence"), dict) else {}
    merged = dict(repaired_evidence)
    for key, entry in original_evidence.items():
        if key in merged:
            continue
        if key in original_values and key in repaired_values \
                and original_values[key] == repaired_values[key]:
            merged[key] = entry
    if merged == repaired_evidence:
        return repaired
    return {**repaired, "evidence": merged}


def _repair_info(
    violations_safe: list[str],
    *,
    repaired: bool,
    reverted: bool,
    post_violations_count: Optional[int] = None,
    error: Optional[str] = None,
) -> dict[str, Any]:
    """修复结果留痕块（违规数 / 修复后违规数 / 是否回退；违规描述已脱敏截断）。"""
    info: dict[str, Any] = {
        "violations": violations_safe,
        "violations_count": len(violations_safe),
        "repaired": repaired,
        "reverted": reverted,
        "post_violations_count": len(violations_safe) if post_violations_count is None else post_violations_count,
    }
    if error:
        info["error"] = mask_text(str(error))[:200]
    return info


async def _repair_structure_once(
    *,
    payload: Any,
    messages: list[dict[str, str]],
    schema: dict[str, Any],
    table_section_keys: Iterable[str],
    provider: Optional[str],
) -> tuple[Any, dict[str, Any]]:
    """QL-02：结构违规定向修复（每个调用点至多 1 次；无违规零额外调用，happy path 不变）。

    开关关闭 / 空 payload（parse 失败已由既有重试兜底，无结构可修）/ 校验零违规时
    原样返回（留痕为空 dict = 现状路径逐字节一致）。违规时追加一次修复调用：
    system prompt 原样、user 侧附违规清单；修复结果再次校验——零违规则接管修复
    payload（QL-01 证据对值未变化字段透传保全），仍违规 / 调用失败则回退原 payload
    （现状路径）并 WARNING 留痕（违规清单先脱敏后截断）。

    Returns:
        ``(payload, info)``：info 为空 dict 表示未触发修复；否则
        ``{"violations", "violations_count", "repaired", "reverted",
        "post_violations_count"}``。
    """
    if not get_settings().extract_schema_repair_enabled:
        return payload, {}
    if not payload or not isinstance(payload, dict):
        return payload, {}
    violations = validate_extraction_structure(
        schema, payload, table_section_keys=table_section_keys
    )
    if not violations:
        return payload, {}
    violations_safe = _safe_violations(violations)
    logger.warning(
        "llm_extract_schema_violations | count=%d | items=%s | trace_id=%s",
        len(violations), violations_safe[:8], _trace_id(),
    )
    try:
        repaired = await _call_llm_json(
            _repair_messages(messages, violations), provider
        )
    except Exception as exc:  # noqa: BLE001 —— 修复调用失败回退现状路径，不阻断抽取
        logger.warning(
            "llm_extract_schema_repair_failed | error=%s | trace_id=%s",
            mask_text(str(exc))[:200], _trace_id(),
        )
        return payload, _repair_info(
            violations_safe, repaired=False, reverted=True, error=str(exc)
        )
    post_violations = validate_extraction_structure(
        schema, repaired, table_section_keys=table_section_keys
    )
    if repaired and not post_violations:
        logger.info(
            "llm_extract_schema_repair_ok | violations=%d | trace_id=%s",
            len(violations), _trace_id(),
        )
        merged = _merge_evidence_on_repair(payload, repaired)
        return merged, _repair_info(
            violations_safe, repaired=True, reverted=False, post_violations_count=0
        )
    logger.warning(
        "llm_extract_schema_repair_reverted | violations=%d | post_violations=%d "
        "| items=%s | trace_id=%s",
        len(violations), len(post_violations), _safe_violations(post_violations)[:8],
        _trace_id(),
    )
    return payload, _repair_info(
        violations_safe, repaired=False, reverted=True,
        post_violations_count=len(post_violations),
    )


def _schema_repair_result_extras(
    scalar_info: dict[str, Any], batch_infos: list[dict[str, Any]]
) -> dict[str, Any]:
    """schema_repair extras（QL-02）：仅在有结构违规时存在（无违规零新增键，向后兼容）。"""
    if not scalar_info and not batch_infos:
        return {}
    return {
        "scalar": scalar_info or None,
        "table_batches": batch_infos,
        "repair_calls": (1 if scalar_info else 0) + len(batch_infos),
    }


# ---------------------------------------------------------------- 字段级证据引文（QL-01）

#: 宽容归一化的常见标点统一表（NFKC 已覆盖全角 ASCII 变体，此处补充中文标点变体；
#: 两侧同变换，仅用于子串判定，不改变原始值）
_EVIDENCE_PUNCT_TRANS = str.maketrans({
    "、": ",",    # 、
    "。": ".",    # 。
    "“": '"', "”": '"',   # “ ”
    "‘": "'", "’": "'",   # ‘ ’
    "《": "<", "》": ">",   # 《 》
    "〈": "<", "〉": ">",   # 〈 〉
    "【": "[", "】": "]",   # 【 】
    "—": "-", "–": "-", "−": "-", "‐": "-", "‑": "-",  # 各类破折/连字
    "·": ".", "・": ".",   # · ・
})


def normalize_evidence_text(text: str) -> str:
    """证据校验宽容归一化：NFKC 折叠全角/兼容字符 → 统一常见标点 → 去所有空白 → 小写折叠。

    两侧（quote 与资料文本）使用同一变换，再做子串判定；全半角混写、多空白、
    标点差异不影响命中，但改写/编造的表述无法通过。
    """
    normalized = unicodedata.normalize("NFKC", str(text or ""))
    normalized = normalized.translate(_EVIDENCE_PUNCT_TRANS)
    normalized = "".join(normalized.split())
    return normalized.lower()


#: 值绑定核心串提取时显式剥除的日期/数值单位字（属 CJK 汉字，须在 CJK 保留前剔除）
_EVIDENCE_CORE_STRIP = frozenset("年月日时分秒")

#: 日期折叠（S1 值绑定前置）：「2024-01-05」「2024/1/5」「2024 年 1 月 5 日」统一
#: 折叠为零填充 ``YYYYMMDD``——仅剥分隔符/单位字无法对齐补零差异（1 vs 01），
#: 格式不同的同一日期将无法绑定。匹配放在 ``normalize_evidence_text`` 之后
#: （空白已去除、全角已折叠、常见标点已统一）。
_EVIDENCE_DATE_RE = re.compile(r"(\d{4})[年/.-](\d{1,2})[月/.-](\d{1,2})日?")


def _has_content_char(normalized: str) -> bool:
    """归一化文本是否含任何 CJK 汉字或 ASCII 字母数字（退化 quote 准入判定，G1）。

    纯标点/纯符号（如「、」归一化后仅剩 ``,``）不含任何可校验内容，进入子串
    判定只会产生噪音命中，须直接拦截。CJK 取基本区 U+4E00~U+9FFF。
    """
    return any(
        (ch.isascii() and ch.isalnum()) or ("一" <= ch <= "鿿")
        for ch in normalized
    )


def _is_degenerate_quote(quote_norm: str) -> bool:
    """退化 quote 判定（G1/QL-05 unverified 细分共用）：归一化后过短或纯标点。

    ``quote_norm`` 须为已经 ``normalize_evidence_text`` 归一化的文本。
    """
    return len(quote_norm) < 4 or not _has_content_char(quote_norm)


def _evidence_core_text(text: Any) -> str:
    """提取值/引文的「字母数字核心串」（S1 quote↔值绑定判定用）。

    先经 ``normalize_evidence_text`` 宽容归一化并做日期零填充折叠
    （``_EVIDENCE_DATE_RE``），再仅保留 ``[a-z0-9]`` 与 CJK 汉字（基本区
    U+4E00~U+9FFF）：日期/数值分隔符（``-`` ``/`` ``.`` ``:`` ``%`` ``,``
    等非字母数字字符）随过滤剥除，日期单位字（年月日时分秒）显式剥除——
    「2024-01-05」「2024/1/5」与「2024 年 1 月 5 日」折叠为同一核心串
    ``20240105``，格式差异不影响绑定判定。
    """
    normalized = _EVIDENCE_DATE_RE.sub(
        lambda m: f"{m.group(1)}{int(m.group(2)):02d}{int(m.group(3)):02d}",
        normalize_evidence_text(str(text or "")),
    )
    return "".join(
        ch for ch in normalized
        if (ch.isascii() and ch.isalnum())
        or ("一" <= ch <= "鿿" and ch not in _EVIDENCE_CORE_STRIP)
    )


def _fragment_index(raw: Any, count: int) -> Optional[int]:
    """LLM 给的片段序号 → 上下文索引（1 起优先、0 起兼容；越界/非法返回 None 退化为全文本）。"""
    if raw is None:
        return None
    try:
        number = int(raw)
    except (TypeError, ValueError):
        return None
    if 1 <= number <= count:
        return number - 1
    if 0 <= number < count:
        return number
    return None


def _evidence_context_texts(
    *,
    user_text: str,
    material_texts: Optional[list[str]],
    key_values: list[dict[str, Any]],
    table_fragments: list[dict[str, Any]],
) -> list[str]:
    """构造证据校验上下文（LLM 可见资料的**超集**：原文不截断，防止截断差异误判未验证）。

    片段顺序：用户描述 → 资料纯文本块 → 结构化键值 → 表格片段（标题+表头+全部数据行）。
    """
    texts: list[str] = []
    if user_text and str(user_text).strip():
        texts.append(str(user_text))
    texts += [str(text) for text in (material_texts or []) if text]
    for pair in key_values or []:
        if not isinstance(pair, dict):
            continue
        value = pair.get("value")
        if isinstance(value, dict):
            texts.extend(f"{k}: {v}" for k, v in value.items() if v not in (None, ""))
        else:
            # B5：None/空值跳过，不产 "key: None" 噪音行（与 dict 分支口径一致；
            # 该行同时是子串判定上下文，None 行可能造成伪命中）
            if value in (None, ""):
                continue
            texts.append(f"{pair.get('key')}: {value}")
    for fragment in table_fragments or []:
        if not isinstance(fragment, dict):
            continue
        parts = [str(fragment.get("title") or "")]
        parts += [str(h or "") for h in (fragment.get("headers") or [])]
        for row in fragment.get("rows") or []:
            if isinstance(row, list):
                parts += ["" if cell is None else str(cell) for cell in row]
        texts.append(" ".join(parts))
    return [text for text in texts if text.strip()]


def verify_evidence(
    *,
    values: dict[str, Any],
    evidence_raw: Any,
    context_texts: list[str],
) -> tuple[dict[str, str], dict[str, str]]:
    """确定性证据校验（纯 Python，不调 LLM）：宽容归一化子串判定 + quote↔值绑定（S1）。

    verified 须同时满足两条：
    - ① quote 存在性：quote 归一化后命中对应片段（或片段序号失配时退化的全量拼接文本）；
    - ② 值绑定：值核心串（``_evidence_core_text``）非空且长度 >2 时，必须作为子串
      出现在 quote 核心串中——防止「引文真实但与该值无从属关系」的张冠李戴；
      短值（核心串长度 ≤2，单字/两位数字）无法可靠子串匹配，豁免绑定。

    状态区分：
    - ①+② 同时满足 → ``verified``（字段级置信 0.9）；
    - ① 不满足（quote 疑编造）或退化 quote（归一化后过短/不含任何 CJK 与字母数字
      字符，G1）→ ``unverified``（WARNING 留痕，先脱敏后截断）；
    - ① 满足但 ② 不满足（引文可信、与值无从属）→ ``no_evidence``（维持现状 0.85，
      不抬不降）；evidence 缺失/非法（非 dict、quote 非字符串/空白）同样 →
      ``no_evidence``。

    Args:
        values: 已归一化的填充值（只校验有值字段）。
        evidence_raw: LLM 返回的 ``evidence`` 结构。
        context_texts: 资料上下文文本清单（见 ``_evidence_context_texts``）。

    Returns:
        ``(states, quotes)``：``states`` 为 ``{key: verified|unverified|no_evidence}``；
        ``quotes`` 为给出了合法 quote 的字段原文（extras 层仅回传 verified 子集）。
    """
    states: dict[str, str] = {}
    quotes: dict[str, str] = {}
    evidence_map = evidence_raw if isinstance(evidence_raw, dict) else {}
    norm_texts = [normalize_evidence_text(text) for text in context_texts]
    norm_all = "".join(norm_texts)
    for key, value in values.items():
        if value in (None, ""):
            continue
        entry = evidence_map.get(key)
        quote = entry.get("quote") if isinstance(entry, dict) else None
        if not isinstance(quote, str) or not quote.strip():
            states[str(key)] = "no_evidence"
            continue
        quotes[str(key)] = quote
        quote_norm = normalize_evidence_text(quote)
        # 退化 quote 准入（G1）：过短或不含任何 CJK/字母数字字符（纯标点）直接不验，
        # 不进入子串判定
        if _is_degenerate_quote(quote_norm):
            states[str(key)] = "unverified"
            logger.warning(
                "extract_evidence_unverified | key=%s | reason=degenerate_quote | quote=%s",
                key, mask_text(quote)[:80],
            )
            continue
        index = _fragment_index(
            entry.get("fragment") if isinstance(entry, dict) else None, len(norm_texts),
        )
        hit = quote_norm in (norm_texts[index] if index is not None else norm_all)
        if not hit and index is not None:
            # 片段序号对不上（LLM 编号不可靠）：退化为全部片段拼接文本校验
            hit = quote_norm in norm_all
        if not hit:
            states[str(key)] = "unverified"
            logger.warning(
                "extract_evidence_unverified | key=%s | reason=quote_not_in_material "
                "| quote=%s | trace_id=%s",
                key, mask_text(quote)[:80], _trace_id(),
            )
            continue
        # 值绑定（S1）：quote ∈ 资料但值核心串不在 quote 核心串中——引文可信、
        # 与值无从属（张冠李戴），判 no_evidence 维持现状口径，不误降为 unverified
        value_core = _evidence_core_text(value)
        if value_core and len(value_core) > 2:
            quote_core = _evidence_core_text(quote)
            if value_core not in quote_core:
                states[str(key)] = "no_evidence"
                logger.warning(
                    "extract_evidence_value_unbound | key=%s | reason=value_not_in_quote "
                    "| value_core=%s | quote=%s | trace_id=%s",
                    key, value_core[:32], mask_text(quote)[:80], _trace_id(),
                )
                continue
        states[str(key)] = "verified"
    return states, quotes


def evidence_field_confidence(
    values: dict[str, Any],
    states: dict[str, str],
    quotes: dict[str, str],
) -> dict[str, float]:
    """字段级置信度分档（QL-05，纯确定性、零 LLM；跟随 evidence 开关门控）。

    在 QL-01 三状态基线上细分（档位常量见模块头「字段级置信度分档」注释块，
    与三级审核带的关系约束一并写明）：

    - ``verified``：quote 归一化长度 ≥ ``_FIELD_CONF_STRONG_QUOTE_CHARS`` 且值核心串
      完全包含于 quote 核心串 → 强证据 0.92；长度 ≥ ``_FIELD_CONF_MID_QUOTE_CHARS``
      → 中证据 0.90；其余 → 弱证据 0.88（三档全部落在 [0.85, 0.95) 抽样审核带）；
    - ``unverified``：quote 存在但校验不命中（疑改写）→ 0.72；quote 退化（过短/
      纯标点）→ 0.75（两档均 < 0.85，强制人工带不变）；
    - ``no_evidence``：维持现状基线 0.85（不抬不降）。

    Args:
        values: 已归一化的填充值（与 ``verify_evidence`` 入参同源）。
        states: ``verify_evidence`` 产出的字段状态映射。
        quotes: 字段原文摘录（**含 unverified 的 quote**——细分 0.72/0.75 需按原文
            重判退化性；调用点 ``_evidence_result_extras`` 传入的是回传过滤前的全量
            ``quotes``，与 extras 仅回传 verified 子集的 ``evidence_quotes`` 不同）。

    Returns:
        ``{key: score}``；分数不含类型加分（cast_value 校验通过 +0.02、封顶 0.94，
        由 ``confidence_service`` 统一施加——该处是唯一同时掌握 ``type_errors`` 的点）。
    """
    result: dict[str, float] = {}
    for key, state in states.items():
        if state == "verified":
            quote = quotes.get(key) or ""
            quote_norm = normalize_evidence_text(quote)
            if len(quote_norm) >= _FIELD_CONF_STRONG_QUOTE_CHARS:
                # 强证据须满足值绑定（与 verify_evidence 同口径：短值核心串 ≤2 豁免）
                value_core = _evidence_core_text(values.get(key))
                quote_core = _evidence_core_text(quote)
                if not value_core or len(value_core) <= 2 or value_core in quote_core:
                    result[key] = FIELD_CONF_VERIFIED_STRONG
                else:
                    result[key] = FIELD_CONF_VERIFIED_MID
            elif len(quote_norm) >= _FIELD_CONF_MID_QUOTE_CHARS:
                result[key] = FIELD_CONF_VERIFIED_MID
            else:
                result[key] = FIELD_CONF_VERIFIED_WEAK
        elif state == "unverified":
            # B2 口径：unverified 的 quote 不进返回结构，但本函数入参含全量 quotes，
            # 可按退化性重判 0.72（疑改写）/ 0.75（退化）两细分
            quote_norm = normalize_evidence_text(quotes.get(key) or "")
            result[key] = (
                FIELD_CONF_UNVERIFIED_DEGENERATE
                if _is_degenerate_quote(quote_norm)
                else FIELD_CONF_UNVERIFIED_REWRITE
            )
        else:
            result[key] = _LLM_BASE_CONFIDENCE
    return result


def _evidence_result_extras(
    *,
    payload: dict[str, Any],
    values_out: dict[str, Any],
    context_texts: Optional[list[str]],
) -> dict[str, Any]:
    """证据校验结果块（开关关闭或无填充值时返回空 dict = 现状行为，零新增键）。

    Args:
        context_texts: 证据校验上下文（调用方经 ``_evidence_context_texts`` 构造**一次**
            并与待补清单 extras 共享——S2 收敛：原实现两处各构造一遍，同一资料被重复
            展开两次；开关关闭时传 None 即可，本函数先于使用前短路）。

    Returns:
        ``{"evidence_states", "evidence_quotes", "reextract_candidates",
        "unverified_count", "verified_count", "field_confidence"}``；调用方
        ``result.update`` 并入 extract_missing_fields 返回结构（供置信度明细与
        field_refine 下游消费）。
    """
    if not get_settings().extract_evidence_enabled or not values_out:
        return {}
    states, quotes = verify_evidence(
        values=values_out,
        evidence_raw=payload.get("evidence"),
        context_texts=context_texts or [],
    )
    unverified = sorted(key for key, state in states.items() if state == "unverified")
    # B2：只回传 verified 字段的 quotes——unverified（疑编造）与绑定失败（no_evidence）
    # 的原文不进返回结构与 AgentState；映射明细对非 verified 状态本就不展示 quote
    verified_keys = {key for key, state in states.items() if state == "verified"}
    extras: dict[str, Any] = {
        "evidence_states": states,
        "evidence_quotes": {key: q for key, q in quotes.items() if key in verified_keys},
        "reextract_candidates": unverified,
        "unverified_count": len(unverified),
        "verified_count": len(verified_keys),
        # QL-05：字段级分档分数（no_evidence 落基线 0.85；类型加分由
        # confidence_service 消费 type_errors 统一施加后落 evidence[].field_confidence）
        "field_confidence": evidence_field_confidence(values_out, states, quotes),
    }
    logger.info(
        "extract_evidence_checked | values=%d | verified=%d | unverified=%d | candidates=%s",
        len(values_out), extras["verified_count"], extras["unverified_count"], unverified,
    )
    return extras


def _evidence_log_suffix(extras: dict[str, Any]) -> str:
    """llm_extract_done 日志的证据计数后缀（开关关闭时为空串，日志格式不变）。"""
    if not extras:
        return ""
    return (f" | evidence_verified={extras['verified_count']}"
            f" | evidence_unverified={extras['unverified_count']}")


# ---------------------------------------------------------------- 显式可空协议与待补清单（QL-03）

#: weak_signal 判定：命中行原始文本长度上限（超过视为超长行/整表拼接行，取值可靠性低）
_WEAK_SIGNAL_LINE_CHARS = 200

#: invalid_type 违规描述解析：QL-02 标量违规首段「字段 <key> 值类型不符 / 日期格式不符 /
#: 取值不在枚举」（违规清单入 extras 前已脱敏截断，字段 key 位于段首不受截断影响）
_REPAIR_FIELD_RE = re.compile(r"字段\s*(\S+?)\s*(?:值类型不符|日期格式不符|取值不在枚举)")

#: 标题行判定（片段标题 / Markdown 标题行，如「### 片段：原辅材料表」）
_TITLE_LINE_RE = re.compile(r"^#{1,6}\s?")


def _repair_violation_keys(schema_repair: Optional[dict[str, Any]]) -> set[str]:
    """从 QL-02 schema_repair 留痕解析「曾有值因类型违规被丢弃」的标量字段 key 集合。

    兼容两种入参形态：单次修复留痕（``{"violations": [...]}``，标量调用点的
    ``scalar_repair``）与聚合 extras（``{"scalar": {...}, "table_batches": [...]}``，
    ``result["schema_repair"]``）。表格批次违规为「表格 section …」描述，不含
    「字段」前缀，天然不产生标量 key。
    """
    keys: set[str] = set()
    if not isinstance(schema_repair, dict):
        return keys
    infos: list[Any] = [schema_repair.get("scalar")]
    infos.extend(schema_repair.get("table_batches") or [])
    infos.append(schema_repair)  # 直接传单次留痕形态（自带 violations）
    for info in infos:
        if not isinstance(info, dict):
            continue
        for violation in info.get("violations") or []:
            match = _REPAIR_FIELD_RE.match(str(violation))
            if match:
                keys.add(match.group(1))
    return keys


def schema_repair_reverted_keys(schema_repair: Optional[dict[str, Any]]) -> list[str]:
    """QL-02 修复后仍违规（``reverted=True``）的**标量**字段 key 清单（QL-04 扩展触发源）。

    只认标量调用点的留痕（聚合 extras 的 ``scalar`` 块或单次留痕形态）；表格批次
    违规为「表格 section …」描述、不含「字段」前缀，天然不产生标量 key，且表格列
    不属 field_refine 目标（只补标量红线）。修复成功（reverted=False）或无留痕
    返回空 list——修复已纠正的字段无需重抽。
    """
    keys: set[str] = set()
    if not isinstance(schema_repair, dict):
        return keys
    scalar = schema_repair.get("scalar")
    infos: list[Any] = []
    if isinstance(scalar, dict):
        infos.append(scalar)
    elif schema_repair.get("violations") is not None:
        infos.append(schema_repair)  # 单次留痕形态（直接来自 scalar_repair 入参）
    for info in infos:
        if not info.get("reverted"):
            continue
        keys |= _repair_violation_keys({"scalar": info})
    return sorted(keys)


def classify_missing_fields(
    schema_fields: Iterable[dict[str, Any]],
    filled_values: Optional[dict[str, Any]],
    fragment_texts: Optional[Iterable[str]],
    evidence_states: Optional[dict[str, str]] = None,
    *,
    key_synonyms: dict[str, tuple[str, ...]] = MAP_FIELD_SYNONYMS,
    schema_repair: Optional[dict[str, Any]] = None,
) -> list[dict[str, Any]]:
    """空值原因分类（QL-03，纯确定性，零 LLM）：对值为 null/缺失的标量字段逐个归因。

    反惰性核心：让「没填」变得可解释、可追问——待补清单随 confidence_details 落库，
    人工审核与补充填报可按原因定向追问（not_found 补资料 / invalid_type 修类型 /
    weak_signal 定位原行确认）。

    归因优先级（高 → 低）：
    - ``invalid_type``：QL-02 结构校验中该字段曾有值、因类型违规被丢弃（从
      ``schema_repair`` violations 解析字段 key，见 ``_repair_violation_keys``）；
    - ``unverified``：QL-01 证据校验为 unverified 且值最终为 null（罕见防御分支——
      正常链路 unverified 字段必有值）；
    - ``not_found``（S3 直判）：已填值为占位性空值字面（「无」「N/A」等，见
      ``is_lazy_literal``；字段 options 含该字面时豁免）——字面即「未找到」的显式
      表达，先于命中判定；
    - ``not_found``：字段 key/label/同义词（``normalize_evidence_text`` 宽容归一化后）
      在全部资料片段文本中零命中（确定性子串判定）；
    - ``weak_signal``：命中但无可靠取值——命中行原始文本长度 > 200 字符（超长行/
      整表拼接行）或命中仅为标题行（``#`` 开头），信号弱、未被结构化候选采纳；
    - ``unknown``：短行命中却未被填充等不可确定性归因的兜底。

    Args:
        schema_fields: 参与归因的标量字段定义清单（调用方决定范围——抽取链路传本次
            LLM 补抽目标字段，规则已命中的字段不进清单）。
        filled_values: 已填充值（``{key: value}``；值非空的字段不进清单）。
        fragment_texts: 全部资料片段文本（行级切分后做命中判定；建议传 QL-01 证据
            校验同源上下文 ``_evidence_context_texts`` 产出，口径一致）。
        evidence_states: QL-01 字段级证据状态（``{key: verified|unverified|no_evidence}``）。
        key_synonyms: 字段同义词表（默认 ``FIELD_SYNONYMS``；归一化后参与命中判定）。
        schema_repair: QL-02 修复留痕（单次留痕或聚合 extras 形态均可，见上）。

    Returns:
        ``[{"key", "label", "reason"}, ...]``（保持 schema 字段顺序）。
    """
    lines: list[tuple[str, str]] = []  # (原始行, 归一化行)
    for text in fragment_texts or []:
        for raw_line in str(text or "").splitlines():
            if raw_line.strip():
                lines.append((raw_line, normalize_evidence_text(raw_line)))
    norm_all = "".join(norm for _, norm in lines)
    states = evidence_states or {}
    repair_keys = _repair_violation_keys(schema_repair)
    values = filled_values or {}
    pending: list[dict[str, Any]] = []
    for fld in schema_fields or []:
        if not isinstance(fld, dict):
            continue
        key = str(fld.get("key") or "")
        if not key:
            continue
        # 已填值（含 0/False 等合法假值）不进待补清单；例外（S3 收口）：占位性空值
        # 字面（「无」「N/A」等，``is_lazy_literal`` 归一化全等判定）视同缺失——
        # 字段声明 options 且含该字面时属合法枚举取值，不视缺失
        raw_value = values.get(key)
        lazy_literal = False
        if raw_value not in (None, ""):
            options = [str(opt) for opt in (fld.get("options") or [])]
            if is_lazy_literal(raw_value) and (not options or str(raw_value) not in options):
                lazy_literal = True
            else:
                continue
        label = str(fld.get("label") or key)
        reason = "unknown"
        if key in repair_keys:
            reason = "invalid_type"
        elif states.get(key) == "unverified":
            reason = "unverified"
        elif lazy_literal:
            # S3：字面「无」即「未找到」的显式表达 → not_found（定向追问补资料）
            reason = "not_found"
        else:
            needles = [
                normalize_evidence_text(item)
                for item in (key, label, *key_synonyms.get(key, ()))
                if str(item or "").strip()
            ]
            needles = [item for item in needles if item]
            hit_lines = [
                (raw, norm) for raw, norm in lines if any(needle in norm for needle in needles)
            ]
            if hit_lines:
                weak = all(
                    len(raw) > _WEAK_SIGNAL_LINE_CHARS or _TITLE_LINE_RE.match(raw.strip())
                    for raw, _ in hit_lines
                )
                reason = "weak_signal" if weak else "unknown"
            elif needles and not any(needle in norm_all for needle in needles):
                # 行级零命中且拼接文本亦零命中 → 资料中确实不存在（跨行拼接命中
                # 无法定位归属行，归 unknown 兜底而非误判 not_found）
                reason = "not_found"
        pending.append({"key": key, "label": label, "reason": reason})
    return pending


def still_pending_fields(
    pending_fields: Optional[Iterable[dict[str, Any]]],
    filled_data: Optional[dict[str, Any]],
) -> list[dict[str, Any]]:
    """待补清单按最终填充结果过滤（QL-03 接线用，纯确定性）。

    抽取时点的空值字段，可能被后续规则填充 / 用户覆盖 / 任务信息并上（fill 晚于
    抽取）；接线点在写入 confidence_details 前按最终 ``filled_data`` 扁平值过滤，
    保证清单与落库内容一致（本轮补上的字段自动移出清单）。
    """
    if not pending_fields:
        return []
    values = TemplateEngine.extract_field_values(filled_data or {})
    return [
        item for item in pending_fields
        if isinstance(item, dict) and values.get(str(item.get("key"))) in (None, "")
    ]


def _pending_fields_result_extras(
    *,
    fields: list[dict[str, Any]],
    values_out: dict[str, Any],
    context_texts: Optional[list[str]],
    evidence_states: dict[str, str],
    scalar_repair: Optional[dict[str, Any]],
) -> dict[str, Any]:
    """QL-03 待补清单 extras（零 LLM，纯确定性分类；跟随 QL-01 evidence 开关门控）。

    开关关闭时返回空 dict（零新增键，关闭态返回结构与现状逐字节一致——QL-01
    ``TestSwitchOffByteIdentity`` 同口径）；开启时恒带 ``pending_fields``（无空值
    字段为空列表）与 ``pending_count``。资料上下文复用 QL-01 证据校验同源超集
    （``context_texts``，调用方构造一次共享——S2 收敛），归一化口径一致，
    不重复截断资料原文。
    """
    if not get_settings().extract_evidence_enabled:
        return {}
    pending = classify_missing_fields(
        fields,
        values_out,
        context_texts or [],
        evidence_states,
        schema_repair=scalar_repair,
    )
    if pending:
        logger.info(
            "extract_pending_fields | count=%d | reasons=%s",
            len(pending), {item["key"]: item["reason"] for item in pending},
        )
    return {"pending_fields": pending, "pending_count": len(pending)}


def llm_mapping_detail(
    key: str,
    label: str,
    value: Any,
    *,
    evidence_state: Optional[str] = None,
    quote: Optional[str] = None,
    field_confidence: Optional[float] = None,
) -> dict[str, Any]:
    """LLM 补抽值的映射明细条目（进入置信度 evidence 链）。

    Args:
        evidence_state: 字段级证据状态（QL-01）——``"verified"``：quote 经确定性校验命中
            资料原文，source=llm_verified、confidence 取 ``field_confidence`` 分档分数、
            evidence=quote 先脱敏后截断前 50 字；``"unverified"``：给了 quote 但校验不
            命中（疑编造），source=llm_unverified、confidence 取分档细分（0.72/0.75）；
            ``None``/``"no_evidence"``：无证据，维持现状口径（source=llm、0.85、
            evidence=llm_extract），保证关闭态与旧格式（无 evidence 键）逐字节兼容。
        quote: LLM 给出的原文摘录（仅 verified 用于 evidence 摘录展示；先脱敏后截断）。
        field_confidence: QL-05 字段级分档分数（``evidence_field_confidence`` 产出）。
            ``None`` 时回退既有档位常量（0.9/0.75/0.85）——保证直接构造
            ``evidence_states`` 的测试替身与旧调用方（未经分档链路）行为不变。
    """
    confidence = None if field_confidence is None else round(float(field_confidence), 4)
    if evidence_state == "verified":
        return {"key": key, "label": label, "value": value,
                "confidence": (_EVIDENCE_VERIFIED_CONFIDENCE if confidence is None
                               else confidence),
                "source": "llm_verified",
                "evidence": mask_text(str(quote or ""))[:_EVIDENCE_SNIPPET_CHARS],
                "evidence_state": "verified"}
    if evidence_state == "unverified":
        return {"key": key, "label": label, "value": value,
                "confidence": (_EVIDENCE_UNVERIFIED_CONFIDENCE if confidence is None
                               else confidence),
                "source": "llm_unverified",
                "evidence": "llm_unverified", "evidence_state": "unverified"}
    return {"key": key, "label": label, "value": value,
            "confidence": (_LLM_BASE_CONFIDENCE if confidence is None else confidence),
            "source": "llm", "evidence": "llm_extract"}


def _trace_id() -> str:
    try:
        from app.utils.trace import get_trace_id

        return get_trace_id() or "-"
    except Exception:  # noqa: BLE001
        return "-"
