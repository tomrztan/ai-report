# -*- coding: utf-8 -*-
"""语义坐标系服务（智能体架构对齐阶段 2 · 业务语义仓库，SC-01~SC-22）。

职责（对应《智能体架构设计说明》第 4 层数据与知识层 · 业务语义仓库）：
1. **维护**：领域语义条目 / 模板表单场景用途 / 字段填写规则 / 表单关联关系的 CRUD
   与状态管理（draft → confirmed → disabled；运行时只消费 confirmed）；
2. **嵌入**：confirmed 条目 upsert 进向量知识库（``sem_coord_terms`` /
   ``sem_coord_fields`` / ``sem_coord_forms`` 三集合，Chroma 或本地降级）；
3. **运行时（核心，减少概率性）**：
   - ``build_extra_terms``：把 confirmed 字段规则的 ``match_terms`` 作为**额外精确
     匹配别名**并入 ``key_values_to_structured`` 白名单 → 资料键值命中即直接填写
     （structured 路径，置信 1.0，即「语义置信度 ≥0.95 直接填写」的确定性实现——
     只有精确/归一化命中计 1.0，不引入模糊向量匹配）；
   - ``build_semantic_prompt_block``：低于阈值的字段（规则未命中），把「表单场景
     用途 + 字段填写规则 + 术语解析」扩充进 LLM 抽取提示词后发送大模型填报
     （即「语义置信度 <95% 则将提示词发送大模型进行填报」）；
4. **关联图谱**：confirmed 自定义关系与 GBZ 331 内置常量合并（跨表字段复用 +
   Neo4j 同步 + 合并查询），Neo4j 不可达自动降级内存合并视图。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from sqlalchemy import String as sa_string
from sqlalchemy import cast as sa_cast
from sqlalchemy import func as sa_func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.constants import ErrorCode
from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.template_engine import TemplateEngine, normalize_match_name
from app.core.tenant import apply_tenant_filter, ensure_tenant_owned_row, tenant_values
from app.models import SemanticFieldRule, SemanticFormProfile, SemanticFormRelation, SemanticTerm
from app.utils.logging import get_logger, log_calls
from app.utils.pagination import build_page_data, normalize_page, paginate

logger = get_logger(__name__)

STATUS_DRAFT = "draft"
STATUS_CONFIRMED = "confirmed"
STATUS_DISABLED = "disabled"
SEMANTIC_STATUSES: tuple[str, ...] = (STATUS_DRAFT, STATUS_CONFIRMED, STATUS_DISABLED)
SEMANTIC_DOMAINS: tuple[str, ...] = ("occupational_hygiene", "atmospheric_env", "general")
RELATION_TYPES: tuple[str, ...] = ("DEPENDS_ON", "SUMMARIZES", "REFERENCES")

#: 运行时单模板注入提示词的字段规则上限（防提示词膨胀；超出按 schema 字段顺序截断）
_MAX_PROMPT_RULES = 40
#: 术语解析注入提示词的条目上限
_MAX_PROMPT_TERMS = 12
#: 术语与资料/用户文本的确定性子串匹配窗口（各文本块截断长度）
_TERM_MATCH_WINDOW = 4000
#: 运行时加载 confirmed 术语的上限（B8：术语表增长后控制热路径开销；按 id 序取前 N）
_MAX_RUNTIME_TERMS = 200


def new_uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _require_status(status: str) -> str:
    if status not in SEMANTIC_STATUSES:
        raise BadRequestError(f"非法状态：{status}（允许 {'/'.join(SEMANTIC_STATUSES)}）")
    return status


def _require_domain(domain: str) -> str:
    if domain not in SEMANTIC_DOMAINS:
        raise BadRequestError(f"非法业务域：{domain}（允许 {'/'.join(SEMANTIC_DOMAINS)}）")
    return domain


def _require_rel_type(rel_type: str) -> str:
    if rel_type not in RELATION_TYPES:
        raise BadRequestError(f"非法关系类型：{rel_type}（允许 {'/'.join(RELATION_TYPES)}）")
    return rel_type


def _clean_str_list(values: Any) -> list[str]:
    """字符串列表清洗（去空白、去重保序、上限 32 项）。"""
    result: list[str] = []
    for value in values or []:
        text = str(value).strip()
        if text and text not in result:
            result.append(text)
    return result[:32]


def _norm_form_no(form_no: str) -> str:
    """表单编号归一化（与 form_graph_service 同口径）：C.1 / C1 / c.1 等价。"""
    return (form_no or "").replace(".", "").strip().upper()


# ============================================================================
# 领域语义条目（SC-01~SC-05）
# ============================================================================
def _term_brief(row: SemanticTerm) -> dict[str, Any]:
    return {
        "term_id": row.term_id,
        "domain": row.domain,
        "term": row.term,
        "aliases": row.aliases or [],
        "definition": row.definition,
        "usage_note": row.usage_note,
        "status": row.status,
        "match_count": row.match_count,
        "embedded_at": row.embedded_at,
        "created_by": row.created_by,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


@log_calls
async def list_terms(
    session: AsyncSession,
    *,
    domain: Optional[str] = None,
    status: Optional[str] = None,
    keyword: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """分页查询领域语义条目（SC-01；keyword 模糊命中 term/别名/定义）。

    MT-B2（R2）：混合归属租户过滤——平台内置种子行（tenant_id NULL）+ 本租户条目。
    """
    stmt = apply_tenant_filter(select(SemanticTerm), SemanticTerm, include_shared=True)
    if domain:
        stmt = stmt.where(SemanticTerm.domain == domain)
    if status:
        stmt = stmt.where(SemanticTerm.status == status)
    if keyword:
        # contains(autoescape=True)：转义用户输入中的 %/_ 通配符（对齐 B6 口径）
        stmt = stmt.where(
            SemanticTerm.term.contains(keyword, autoescape=True)
            | sa_cast(SemanticTerm.aliases, sa_string).contains(keyword, autoescape=True)
            | SemanticTerm.definition.contains(keyword, autoescape=True)
        )
    stmt = stmt.order_by(SemanticTerm.updated_at.desc())
    rows, total = await paginate(session, stmt, page=page, page_size=page_size)
    return build_page_data([_term_brief(row) for row in rows], *normalize_page(page, page_size), total)


@log_calls
async def create_term(
    session: AsyncSession,
    *,
    domain: str,
    term: str,
    definition: str,
    aliases: Optional[list[str]] = None,
    usage_note: Optional[str] = None,
    status: str = STATUS_DRAFT,
    created_by: Optional[str] = None,
) -> dict[str, Any]:
    """新建领域语义条目（SC-02；domain+term 唯一，冲突 40901）。

    MT-B2（R2）：写路径注入租户归属（auth-off 行为不变）；唯一性预检限定本租户
    范围（与部分唯一索引 uq_semantic_terms_*_tenant 对齐——平台内置同名术语允许
    租户覆盖式新建，互不冲突）。
    """
    domain = _require_domain(domain)
    status = _require_status(status)
    term = str(term or "").strip()
    definition = str(definition or "").strip()
    if not term or not definition:
        raise BadRequestError("term 与 definition 不能为空")
    exists = (
        await session.execute(
            apply_tenant_filter(
                select(SemanticTerm).where(SemanticTerm.domain == domain, SemanticTerm.term == term),
                SemanticTerm,
            ).limit(1)
        )
    ).scalar_one_or_none()
    if exists is not None:
        raise ConflictError(f"同业务域下术语已存在：{term}")
    row = SemanticTerm(
        **tenant_values(SemanticTerm),
        term_id=new_uuid(),
        domain=domain,
        term=term,
        aliases=_clean_str_list(aliases),
        definition=definition,
        usage_note=str(usage_note).strip() if usage_note else None,
        status=status,
        created_by=created_by,
    )
    session.add(row)
    await session.flush()
    logger.info("semantic_term_created | term_id=%s | domain=%s | term=%s", row.term_id, domain, term)
    return _term_brief(row)


async def _require_term(session: AsyncSession, term_id: str) -> SemanticTerm:
    """单行读取（MT-B2：租户过滤；平台种子行可读，改/删由 ensure_tenant_owned_row 拦截）。"""
    row = (
        await session.execute(
            apply_tenant_filter(
                select(SemanticTerm).where(SemanticTerm.term_id == term_id), SemanticTerm,
                include_shared=True,
            ).limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"语义条目不存在：{term_id}")
    return row


@log_calls
async def update_term(session: AsyncSession, term_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """更新语义条目（SC-03；内容变更后 embedded_at 置空待重新嵌入）。

    domain+term 变更时做唯一性预检（**先校验后赋值**，避免脏对象残留导致后续
    flush 抛 IntegrityError——G3 修复），冲突与 create 同口径抛 40901。
    MT-B2（R2）：平台内置种子行（tenant_id NULL）只读——租户改写 403。
    """
    row = await _require_term(session, term_id)
    ensure_tenant_owned_row(row, what="平台内置语义条目")
    new_domain = _require_domain(str(payload["domain"])) if payload.get("domain") else row.domain
    new_term = str(payload["term"]).strip() if str(payload.get("term") or "").strip() else row.term
    identity_changed = new_domain != row.domain or new_term != row.term
    if identity_changed:
        duplicate = (
            await session.execute(
                apply_tenant_filter(
                    select(SemanticTerm).where(
                        SemanticTerm.domain == new_domain,
                        SemanticTerm.term == new_term,
                        SemanticTerm.term_id != term_id,
                    ),
                    SemanticTerm,
                ).limit(1)
            )
        ).scalar_one_or_none()
        if duplicate is not None:
            raise ConflictError(f"同业务域下术语已存在：{new_term}")
        row.domain = new_domain
        row.term = new_term
    touched = identity_changed
    if "definition" in payload and str(payload["definition"] or "").strip():
        row.definition = str(payload["definition"]).strip()
        touched = True
    if "usage_note" in payload:
        row.usage_note = str(payload["usage_note"]).strip() if payload["usage_note"] else None
        touched = True
    if "aliases" in payload and payload["aliases"] is not None:
        row.aliases = _clean_str_list(payload["aliases"])
        touched = True
    if touched:
        # 嵌入内容已变化：置空嵌入标记（重新嵌入后由 embed 刷新）
        row.embedded_at = None
    if payload.get("status"):
        row.status = _require_status(str(payload["status"]))
    await session.flush()
    await session.refresh(row)
    logger.info("semantic_term_updated | term_id=%s", term_id)
    return _term_brief(row)


@log_calls
async def delete_term(session: AsyncSession, term_id: str) -> dict[str, Any]:
    """删除语义条目（SC-04；MT-B2：平台内置种子行只读，删除 403）。"""
    row = await _require_term(session, term_id)
    ensure_tenant_owned_row(row, what="平台内置语义条目")
    await session.delete(row)
    await session.flush()
    logger.info("semantic_term_deleted | term_id=%s", term_id)
    return {"term_id": term_id}


@log_calls
async def batch_update_term_status(session: AsyncSession, ids: list[str], status: str) -> dict[str, Any]:
    """批量确认/停用（SC-05；确认是把语义坐标落地到运行时链路的动作）。

    MT-B2（R2）：批量只作用于**本租户私有行**（严格过滤不含平台种子行——种子
    状态由平台通道维护，租户批量确认静默跳过平台行，updated 计数如实反映）。
    """
    status = _require_status(status)
    unique = list(dict.fromkeys(str(item) for item in (ids or []) if item))
    if not unique:
        raise BadRequestError("ids 不能为空")
    rows = (
        await session.execute(
            apply_tenant_filter(
                select(SemanticTerm).where(SemanticTerm.term_id.in_(unique)), SemanticTerm,
            )
        )
    ).scalars().all()
    for row in rows:
        row.status = status
        if status == STATUS_CONFIRMED:
            row.embedded_at = None  # 确认后待重新嵌入
    await session.flush()
    logger.info("semantic_terms_batch_status | status=%s | requested=%d | updated=%d",
                status, len(unique), len(rows))
    return {"updated": len(rows)}


# ============================================================================
# 模板表单语义（SC-06/SC-07）
# ============================================================================
def _profile_brief(row: SemanticFormProfile) -> dict[str, Any]:
    return {
        "profile_id": row.profile_id,
        "template_id": row.template_id,
        "scenario": row.scenario,
        "purpose": row.purpose,
        "keywords": row.keywords or [],
        "status": row.status,
        "embedded_at": row.embedded_at,
        "updated_at": row.updated_at,
    }


@log_calls
async def get_form_profile(session: AsyncSession, template_id: str) -> Optional[dict[str, Any]]:
    """查询模板表单语义（SC-06；不存在返回 None 不报 404；MT-B2：含平台种子行）。"""
    row = (
        await session.execute(
            apply_tenant_filter(
                select(SemanticFormProfile).where(SemanticFormProfile.template_id == template_id),
                SemanticFormProfile, include_shared=True,
            ).limit(1)
        )
    ).scalar_one_or_none()
    return _profile_brief(row) if row is not None else None


@log_calls
async def upsert_form_profile(
    session: AsyncSession,
    template_id: str,
    *,
    scenario: str,
    purpose: str,
    keywords: Optional[list[str]] = None,
    status: Optional[str] = None,
) -> dict[str, Any]:
    """维护模板表单语义（SC-07 upsert；确认态更新后置空嵌入标记待重嵌）。

    MT-B2（R2）：upsert 查找限定**本租户私有行**——平台内置模板的种子 profile
    （tenant_id NULL）不被租户改写，租户维护生成自己的 overlay 行（部分唯一索引
    允许同 template_id 平台行 + 租户行并存，运行时租户行优先）。
    """
    scenario = str(scenario or "").strip()
    purpose = str(purpose or "").strip()
    if not scenario or not purpose:
        raise BadRequestError("scenario 与 purpose 不能为空")
    normalized_status = _require_status(str(status)) if status else None
    row = (
        await session.execute(
            apply_tenant_filter(
                select(SemanticFormProfile).where(SemanticFormProfile.template_id == template_id),
                SemanticFormProfile,
            ).limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        row = SemanticFormProfile(
            **tenant_values(SemanticFormProfile),
            profile_id=new_uuid(),
            template_id=template_id,
            scenario=scenario,
            purpose=purpose,
            keywords=_clean_str_list(keywords),
            status=normalized_status or STATUS_DRAFT,
        )
        session.add(row)
    else:
        row.scenario = scenario
        row.purpose = purpose
        if keywords is not None:
            row.keywords = _clean_str_list(keywords)
        if normalized_status:
            row.status = normalized_status
        row.embedded_at = None
    await session.flush()
    await session.refresh(row)
    logger.info("semantic_form_profile_upserted | template_id=%s | status=%s", template_id, row.status)
    return _profile_brief(row)


# ============================================================================
# 字段填写规则（SC-08~SC-13）
# ============================================================================
def _rule_brief(row: SemanticFieldRule) -> dict[str, Any]:
    return {
        "rule_id": row.rule_id,
        "template_id": row.template_id,
        "field_key": row.field_key,
        "field_label": row.field_label,
        "rule_text": row.rule_text,
        "examples": row.examples,
        "unit": row.unit,
        "match_terms": row.match_terms or [],
        "status": row.status,
        "match_count": row.match_count,
        "embedded_at": row.embedded_at,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


@log_calls
async def list_field_rules(
    session: AsyncSession,
    *,
    template_id: str,
    status: Optional[str] = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    """分页查询模板字段填写规则（SC-08；template_id 必填；MT-B2：含平台种子行）。"""
    if not template_id:
        raise BadRequestError("template_id 不能为空")
    stmt = apply_tenant_filter(
        select(SemanticFieldRule).where(SemanticFieldRule.template_id == template_id),
        SemanticFieldRule, include_shared=True,
    )
    if status:
        stmt = stmt.where(SemanticFieldRule.status == status)
    stmt = stmt.order_by(SemanticFieldRule.id)
    rows, total = await paginate(session, stmt, page=page, page_size=page_size)
    return build_page_data([_rule_brief(row) for row in rows], *normalize_page(page, page_size), total)


@log_calls
async def create_field_rule(
    session: AsyncSession,
    *,
    template_id: str,
    field_key: str,
    field_label: str,
    rule_text: str,
    examples: Optional[str] = None,
    unit: Optional[str] = None,
    match_terms: Optional[list[str]] = None,
    status: str = STATUS_DRAFT,
) -> dict[str, Any]:
    """新建字段填写规则（SC-09；template_id+field_key 唯一，冲突 40901）。

    MT-B2（R2）：写路径注入租户归属；唯一预检限定本租户（平台内置模板的种子
    规则允许租户按同字段键覆盖式新建，部分唯一索引两轴并存）。
    """
    template_id = str(template_id or "").strip()
    field_key = str(field_key or "").strip()
    field_label = str(field_label or "").strip()
    rule_text = str(rule_text or "").strip()
    if not template_id or not field_key or not rule_text:
        raise BadRequestError("template_id / field_key / rule_text 不能为空")
    status = _require_status(status)
    exists = (
        await session.execute(
            apply_tenant_filter(
                select(SemanticFieldRule).where(
                    SemanticFieldRule.template_id == template_id,
                    SemanticFieldRule.field_key == field_key,
                ),
                SemanticFieldRule,
            ).limit(1)
        )
    ).scalar_one_or_none()
    if exists is not None:
        raise ConflictError(f"该模板下字段规则已存在：{field_key}")
    row = SemanticFieldRule(
        **tenant_values(SemanticFieldRule),
        rule_id=new_uuid(),
        template_id=template_id,
        field_key=field_key,
        field_label=field_label or field_key,
        rule_text=rule_text,
        examples=str(examples).strip() if examples else None,
        unit=str(unit).strip() if unit else None,
        match_terms=_clean_str_list(match_terms),
        status=status,
    )
    session.add(row)
    await session.flush()
    logger.info("semantic_field_rule_created | rule_id=%s | template=%s | field=%s",
                row.rule_id, template_id, field_key)
    return _rule_brief(row)


async def _require_field_rule(session: AsyncSession, rule_id: str) -> SemanticFieldRule:
    """单行读取（MT-B2：租户过滤；平台种子行可读，改/删由 ensure_tenant_owned_row 拦截）。"""
    row = (
        await session.execute(
            apply_tenant_filter(
                select(SemanticFieldRule).where(SemanticFieldRule.rule_id == rule_id),
                SemanticFieldRule, include_shared=True,
            ).limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"字段规则不存在：{rule_id}")
    return row


@log_calls
async def update_field_rule(session: AsyncSession, rule_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """更新字段规则（SC-10；内容变更后 embedded_at 置空待重嵌；MT-B2：平台种子行只读）。"""
    row = await _require_field_rule(session, rule_id)
    ensure_tenant_owned_row(row, what="平台内置字段规则")
    touched = False
    if payload.get("field_label"):
        row.field_label = str(payload["field_label"]).strip()
        touched = True
    if payload.get("rule_text"):
        row.rule_text = str(payload["rule_text"]).strip()
        touched = True
    if "examples" in payload:
        row.examples = str(payload["examples"]).strip() if payload["examples"] else None
        touched = True
    if "unit" in payload:
        row.unit = str(payload["unit"]).strip() if payload["unit"] else None
        touched = True
    if "match_terms" in payload and payload["match_terms"] is not None:
        row.match_terms = _clean_str_list(payload["match_terms"])
        touched = True
    if touched:
        row.embedded_at = None
    if payload.get("status"):
        row.status = _require_status(str(payload["status"]))
    await session.flush()
    await session.refresh(row)
    logger.info("semantic_field_rule_updated | rule_id=%s", rule_id)
    return _rule_brief(row)


@log_calls
async def delete_field_rule(session: AsyncSession, rule_id: str) -> dict[str, Any]:
    """删除字段规则（SC-11；MT-B2：平台种子行只读，删除 403）。"""
    row = await _require_field_rule(session, rule_id)
    ensure_tenant_owned_row(row, what="平台内置字段规则")
    await session.delete(row)
    await session.flush()
    logger.info("semantic_field_rule_deleted | rule_id=%s", rule_id)
    return {"rule_id": rule_id}


@log_calls
async def batch_update_field_rule_status(
    session: AsyncSession, ids: list[str], status: str
) -> dict[str, Any]:
    """批量确认/停用字段规则（SC-12；MT-B2：仅本租户私有行，平台种子行跳过）。"""
    status = _require_status(status)
    unique = list(dict.fromkeys(str(item) for item in (ids or []) if item))
    if not unique:
        raise BadRequestError("ids 不能为空")
    rows = (
        await session.execute(
            apply_tenant_filter(
                select(SemanticFieldRule).where(SemanticFieldRule.rule_id.in_(unique)),
                SemanticFieldRule,
            )
        )
    ).scalars().all()
    for row in rows:
        row.status = status
        if status == STATUS_CONFIRMED:
            row.embedded_at = None
    await session.flush()
    logger.info("semantic_field_rules_batch_status | status=%s | updated=%d", status, len(rows))
    return {"updated": len(rows)}


@log_calls
async def bootstrap_field_rules(session: AsyncSession, template_id: str) -> dict[str, Any]:
    """按模板 Schema 一键生成字段规则草稿（SC-13；已存在规则跳过）。

    field_label/type/required 预填自 Schema；match_terms 预填内置 FIELD_SYNONYMS
    （语义坐标系在此基础上由用户增补），rule_text 给出可编辑的骨架说明。

    MT-B2（R2）：模板读取含平台内置共享行（include_shared）；已有规则判定含可见
    种子行（平台模板的种子规则已覆盖字段则跳过）；新建规则落本租户归属。
    """
    from app.models import Template

    row = (
        await session.execute(
            apply_tenant_filter(
                select(Template).where(Template.template_id == template_id),
                Template, include_shared=True,
            ).limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"模板不存在：{template_id}")
    from app.core.template_engine import FIELD_SYNONYMS

    existing = {
        item.field_key
        for item in (
            await session.execute(
                apply_tenant_filter(
                    select(SemanticFieldRule).where(SemanticFieldRule.template_id == template_id),
                    SemanticFieldRule, include_shared=True,
                )
            )
        ).scalars().all()
    }
    created = skipped = 0
    for fld in TemplateEngine.flatten_fields(row.schema_json or {}):
        key = str(fld.get("key") or "")
        if not key or key in existing:
            skipped += 1
            continue
        label = str(fld.get("label") or key)
        required = "必填" if fld.get("required") else "选填"
        rule_text = f"{label}：按模板要求填写（{fld.get('type') or 'string'}，{required}）。"
        session.add(SemanticFieldRule(
            **tenant_values(SemanticFieldRule),
            rule_id=new_uuid(),
            template_id=template_id,
            field_key=key,
            field_label=label,
            rule_text=rule_text,
            unit=None,
            match_terms=list(FIELD_SYNONYMS.get(key, ())) or [],
            status=STATUS_DRAFT,
        ))
        created += 1
    await session.flush()
    logger.info("semantic_field_rules_bootstrap | template=%s | created=%d | skipped=%d",
                template_id, created, skipped)
    return {"created": created, "skipped": skipped}


# ============================================================================
# 运行时消费（语义匹配 + 提示词扩充）
# ============================================================================
@log_calls
async def load_runtime_semantics(
    session: AsyncSession, template_ids: list[str]
) -> dict[str, Any]:
    """加载运行时语义坐标（仅 confirmed；一次加载多模板共享，field_mapping 调用）。

    Returns:
        ``{
            "extra_terms": {template_id: {field_key: [别名...]}},   # 直接填写白名单扩充
            "profiles": {template_id: {scenario, purpose}},          # 表单场景/用途
            "rules": {template_id: [{field_key, field_label, rule_text, examples, unit}]},
            "terms": [{term, aliases, definition, usage_note}],      # 领域术语解析
            "rule_ids": {template_id: {field_key: rule_id}},         # 命中计数回写用
        }``；任何加载失败由调用方兜底（返回空结构不阻断填报主链路）。
    """
    wanted = [str(tid) for tid in dict.fromkeys(template_ids or []) if tid]
    if not wanted:
        return {"extra_terms": {}, "profiles": {}, "rules": {}, "terms": {}, "rule_ids": {}}

    # MT-B2（R2）：混合归属——平台种子行（NULL）+ 本租户行；排序保证租户行后置，
    # 同键覆盖时租户行优先（profiles/rule_ids 的 dict 覆盖语义）。
    rules_rows = (
        await session.execute(
            apply_tenant_filter(
                select(SemanticFieldRule).where(
                    SemanticFieldRule.template_id.in_(wanted),
                    SemanticFieldRule.status == STATUS_CONFIRMED,
                ),
                SemanticFieldRule, include_shared=True,
            ).order_by(SemanticFieldRule.tenant_id.is_not(None), SemanticFieldRule.id)
        )
    ).scalars().all()
    profile_rows = (
        await session.execute(
            apply_tenant_filter(
                select(SemanticFormProfile).where(
                    SemanticFormProfile.template_id.in_(wanted),
                    SemanticFormProfile.status == STATUS_CONFIRMED,
                ),
                SemanticFormProfile, include_shared=True,
            ).order_by(SemanticFormProfile.tenant_id.is_not(None))
        )
    ).scalars().all()
    term_rows = (
        await session.execute(
            apply_tenant_filter(
                select(SemanticTerm).where(SemanticTerm.status == STATUS_CONFIRMED),
                SemanticTerm, include_shared=True,
                # MT-B2 G-09：limit 截断前租户行前置——防止平台种子行（量大、id 靠前）
                # 把本租户自定义术语挤出运行时白名单（is_not(None) desc 即 False<True，
                # 租户行排前；次级 id 维护跨库确定性）
            ).order_by(SemanticTerm.tenant_id.is_not(None).desc(), SemanticTerm.id)
            .limit(_MAX_RUNTIME_TERMS)
        )
    ).scalars().all()

    extra_terms: dict[str, dict[str, list[str]]] = {tid: {} for tid in wanted}
    rules: dict[str, list[dict[str, Any]]] = {tid: [] for tid in wanted}
    rule_ids: dict[str, dict[str, str]] = {tid: {} for tid in wanted}
    for row in rules_rows:
        aliases = [str(term) for term in (row.match_terms or []) if str(term).strip()]
        if aliases:
            extra_terms.setdefault(row.template_id, {}).setdefault(row.field_key, []).extend(aliases)
        rules.setdefault(row.template_id, []).append({
            "field_key": row.field_key,
            "field_label": row.field_label,
            "rule_text": row.rule_text,
            "examples": row.examples,
            "unit": row.unit,
        })
        rule_ids.setdefault(row.template_id, {})[row.field_key] = row.rule_id
    profiles = {
        row.template_id: {"scenario": row.scenario, "purpose": row.purpose}
        for row in profile_rows
    }
    terms = [
        {
            "term": row.term,
            "aliases": [str(item) for item in (row.aliases or []) if str(item).strip()],
            "definition": row.definition,
            "usage_note": row.usage_note,
        }
        for row in term_rows
    ]
    logger.debug(
        "runtime_semantics_loaded | templates=%d | rules=%d | profiles=%d | terms=%d",
        len(wanted), len(rules_rows), len(profiles), len(terms),
    )
    return {
        "extra_terms": extra_terms,
        "profiles": profiles,
        "rules": rules,
        "terms": terms,
        "rule_ids": rule_ids,
    }


def build_semantic_prompt_block(
    runtime: dict[str, Any],
    *,
    template_id: Optional[str],
    pending_fields: list[dict[str, Any]],
    user_text: str = "",
    material_texts: Optional[list[str]] = None,
) -> str:
    """构造语义坐标系提示词扩充块（低于阈值字段 → 提示词发送大模型填报）。

    组成（全部确定性文本拼接，无 LLM 调用）：
    1. 表单场景/用途（confirmed profile）——整表语境；
    2. 待抽字段的填写规则/示例/单位（confirmed rules，按 Schema 字段顺序截断）；
    3. 命中的领域术语解析——术语或别名在用户输入/资料文本中**确定性子串命中**
       才注入（不做向量检索，保证可解释与零概率偏移）。

    Returns:
        多行文本块；无任何可注入内容时返回空字符串（调用方零改动）。
    """
    if not pending_fields:
        return ""
    tid = str(template_id or "")
    lines: list[str] = []
    profile = (runtime.get("profiles") or {}).get(tid)
    if profile:
        lines.append("### 表单场景与用途（语义坐标系）")
        lines.append(f"- 场景：{profile.get('scenario')}")
        lines.append(f"- 用途：{profile.get('purpose')}")

    pending_keys = {str(fld.get("key")) for fld in pending_fields if fld.get("key")}
    rule_lines: list[str] = []
    for rule in (runtime.get("rules") or {}).get(tid, [])[:_MAX_PROMPT_RULES]:
        if rule.get("field_key") not in pending_keys:
            continue
        parts = [f"- {rule.get('field_label') or rule.get('field_key')}（{rule.get('field_key')}）：{rule.get('rule_text')}"]
        if rule.get("unit"):
            parts.append(f"单位：{rule['unit']}")
        if rule.get("examples"):
            parts.append(f"示例：{rule['examples']}")
        rule_lines.append("；".join(parts))
    if rule_lines:
        lines.append("### 待抽字段填写规则（语义坐标系维护）")
        lines.extend(rule_lines)

    haystack_parts = [str(user_text or "")]
    haystack_parts += [str(text) for text in (material_texts or [])[:3]]
    haystack = "\n".join(haystack_parts)[:_TERM_MATCH_WINDOW * 4]
    term_lines: list[str] = []
    for term in (runtime.get("terms") or [])[:64]:
        names = [str(term.get("term") or "")] + [str(item) for item in (term.get("aliases") or [])]
        names = [name for name in names if name]
        if not names or not any(name in haystack for name in names):
            continue
        definition = str(term.get("definition") or "").strip()
        usage = str(term.get("usage_note") or "").strip()
        merged = "；".join(part for part in (definition, usage) if part)
        if merged:
            term_lines.append(f"- {'/'.join(names[:4])}：{merged}")
        if len(term_lines) >= _MAX_PROMPT_TERMS:
            break
    if term_lines:
        lines.append("### 相关术语解析（语义坐标系）")
        lines.extend(term_lines)

    block = "\n".join(lines)
    if block:
        logger.debug(
            "semantic_prompt_block_built | template=%s | pending=%d | rules=%d | terms=%d | chars=%d",
            tid, len(pending_fields), len(rule_lines), len(term_lines), len(block),
        )
    return block


@log_calls
async def record_rule_hits(session: AsyncSession, rule_ids: Iterable[str]) -> None:
    """直接填写命中计数回写（best-effort：失败只告警，不阻断填报主链路）。"""
    wanted = [str(item) for item in (rule_ids or []) if item]
    if not wanted:
        return
    try:
        rows = (
            await session.execute(
                apply_tenant_filter(
                    select(SemanticFieldRule).where(SemanticFieldRule.rule_id.in_(wanted)),
                    SemanticFieldRule, include_shared=True,
                )
            )
        ).scalars().all()
        for row in rows:
            # MT-B2 G-12 留痕：命中平台种子规则行（tenant_id NULL）时同样 +1——
            # 该计数为平台级统计（全租户共享读），租户写入的是共享行副本计数，
            # 不构成跨租户数据泄露（读路径 include_shared 白名单口径）。
            row.match_count = int(row.match_count or 0) + 1
        await session.flush()
        logger.debug("semantic_rule_hits_recorded | rules=%d", len(rows))
    except Exception as exc:  # noqa: BLE001 - 统计失败不影响主链路
        logger.warning("semantic_rule_hits_failed | error=%s", exc)


@log_calls
async def match_preview(
    session: AsyncSession,
    *,
    template_id: str,
    pairs: list[dict[str, Any]],
) -> dict[str, Any]:
    """匹配调试预览（SC-22）：给定键值对，返回逐字段「直接填写 / 转 LLM」判定。

    判定口径与填报链路一致：键与 字段key/label/内置同义词/语义坐标系 match_terms
    **精确或归一化命中** → 直接填写（置信 1.0 ≥ 阈值）；其余字段 → 低于阈值转 LLM
    （附维护的填写规则摘要）。MT-B2（R2）：模板读取含平台内置共享行。
    """
    from app.models import Template

    row = (
        await session.execute(
            apply_tenant_filter(
                select(Template).where(Template.template_id == template_id),
                Template, include_shared=True,
            ).limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"模板不存在：{template_id}")
    schema = row.schema_json or {}
    settings = get_settings()
    runtime = await load_runtime_semantics(session, [template_id])
    extra_terms = (runtime.get("extra_terms") or {}).get(template_id) or {}

    # 复用填报链路同一套确定性白名单匹配
    structured = key_values_to_structured_compat(schema, pairs, extra_terms)
    direct: list[dict[str, Any]] = []
    matched_keys: set[str] = set()
    fields = TemplateEngine.flatten_fields(schema)
    lookup_source: dict[str, list[str]] = {}
    for fld in fields:
        key = str(fld.get("key") or "")
        lookup_source[key] = [
            key, str(fld.get("label") or ""), *extra_terms.get(key, ()),
        ]
    for pair in pairs or []:
        raw_key = str((pair or {}).get("key") or "").strip()
        value = (pair or {}).get("value")
        if not raw_key or value in (None, ""):
            continue
        target = None
        for fld in fields:
            key = str(fld.get("key") or "")
            candidates = [key, str(fld.get("label") or ""), *extra_terms.get(key, ())]
            if raw_key in candidates or normalize_match_name(raw_key) in {
                normalize_match_name(name) for name in candidates if name
            }:
                target = key
                break
        if target is not None and target not in matched_keys:
            matched_keys.add(target)
            direct.append({
                "field_key": target,
                "field_label": next(
                    (str(f.get("label") or f.get("key")) for f in fields if str(f.get("key")) == target),
                    target,
                ),
                "value": structured.get(target, value),
                "matched_by": raw_key,
            })

    llm_pending = [
        {
            "field_key": str(fld.get("key")),
            "field_label": str(fld.get("label") or fld.get("key")),
            "rule_summary": _rule_summary_for(runtime, template_id, str(fld.get("key"))),
        }
        for fld in fields
        if str(fld.get("key")) not in matched_keys
    ]
    return {
        "direct": direct,
        "llm_pending": llm_pending,
        "threshold": settings.semantic_match_direct_threshold,
    }


def _rule_summary_for(runtime: dict[str, Any], template_id: str, field_key: str) -> str:
    """字段规则摘要（调试展示用，截断 80 字符）。"""
    for rule in (runtime.get("rules") or {}).get(template_id) or []:
        if rule.get("field_key") == field_key:
            text = str(rule.get("rule_text") or "")
            return text[:80] + ("…" if len(text) > 80 else "")
    return ""


def key_values_to_structured_compat(
    schema: dict[str, Any], pairs: list[dict[str, Any]], extra_terms: dict[str, list[str]]
) -> dict[str, Any]:
    """``key_values_to_structured`` 的运行时兼容封装（extra_terms 白名单扩充）。"""
    from app.core.template_engine import key_values_to_structured

    return key_values_to_structured(schema, list(pairs or []), extra_terms=extra_terms or None)


# ============================================================================
# 表单关联关系（SC-14~SC-19；与 form_graph_service 内置常量合并）
# ============================================================================
def _relation_brief(row: SemanticFormRelation) -> dict[str, Any]:
    return {
        "relation_id": row.relation_id,
        "source_form_no": row.source_form_no,
        "target_form_no": row.target_form_no,
        "rel_type": row.rel_type,
        "rationale": row.rationale,
        "status": row.status,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


@log_calls
async def list_relations(
    session: AsyncSession,
    *,
    status: Optional[str] = None,
    form_no: Optional[str] = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    """分页查询自定义表单关联（SC-14；form_no 命中 source 或 target；MT-B2：含平台种子行）。"""
    stmt = apply_tenant_filter(select(SemanticFormRelation), SemanticFormRelation, include_shared=True)
    if status:
        stmt = stmt.where(SemanticFormRelation.status == status)
    if form_no:
        # 归一化匹配（去点/空格后精确前缀）；contains(autoescape=True) 转义 %/_ 通配符（G4）
        normalized = _norm_form_no(form_no)
        source_norm = sa_func.replace(
            sa_func.replace(SemanticFormRelation.source_form_no, ".", ""), " ", "")
        target_norm = sa_func.replace(
            sa_func.replace(SemanticFormRelation.target_form_no, ".", ""), " ", "")
        stmt = stmt.where(source_norm.contains(normalized, autoescape=True)
                          | target_norm.contains(normalized, autoescape=True))
    stmt = stmt.order_by(SemanticFormRelation.updated_at.desc())
    rows, total = await paginate(session, stmt, page=page, page_size=page_size)
    return build_page_data([_relation_brief(row) for row in rows], *normalize_page(page, page_size), total)


@log_calls
async def create_relation(
    session: AsyncSession,
    *,
    source_form_no: str,
    target_form_no: str,
    rel_type: str = "DEPENDS_ON",
    rationale: Optional[str] = None,
    status: str = STATUS_DRAFT,
) -> dict[str, Any]:
    """新建表单关联（SC-15；source+target+rel_type 三元组唯一）。

    MT-B2（R2）：写路径注入租户归属；唯一预检限定本租户（与平台种子关系两轴并存）。
    """
    source = str(source_form_no or "").strip()
    target = str(target_form_no or "").strip()
    if not source or not target:
        raise NotFoundError("source_form_no 与 target_form_no 不能为空", code=ErrorCode.BAD_REQUEST)
    if _norm_form_no(source) == _norm_form_no(target):
        raise NotFoundError("表单不能与自身建立关联", code=ErrorCode.BAD_REQUEST)
    rel_type = _require_rel_type(rel_type)
    status = _require_status(status)
    existing = (
        await session.execute(
            apply_tenant_filter(
                select(SemanticFormRelation).where(
                    SemanticFormRelation.source_form_no == source,
                    SemanticFormRelation.target_form_no == target,
                    SemanticFormRelation.rel_type == rel_type,
                ),
                SemanticFormRelation,
            ).limit(1)
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError(f"关联关系已存在：{source} -[{rel_type}]-> {target}")
    row = SemanticFormRelation(
        **tenant_values(SemanticFormRelation),
        relation_id=new_uuid(),
        source_form_no=source,
        target_form_no=target,
        rel_type=rel_type,
        rationale=str(rationale).strip() if rationale else None,
        status=status,
    )
    session.add(row)
    await session.flush()
    logger.info("semantic_relation_created | relation_id=%s | %s -[%s]-> %s",
                row.relation_id, source, rel_type, target)
    return _relation_brief(row)


async def _require_relation(session: AsyncSession, relation_id: str) -> SemanticFormRelation:
    """单行读取（MT-B2：租户过滤；平台种子行可读，改/删由 ensure_tenant_owned_row 拦截）。"""
    row = (
        await session.execute(
            apply_tenant_filter(
                select(SemanticFormRelation).where(SemanticFormRelation.relation_id == relation_id),
                SemanticFormRelation, include_shared=True,
            ).limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"关联关系不存在：{relation_id}")
    return row


@log_calls
async def update_relation(session: AsyncSession, relation_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """更新表单关联（SC-16）。

    source/target/rel_type 变更时做三元组唯一与「不得自引用」预检（**先校验后
    赋值**防脏对象残留——G3 修复；与 create 同口径冲突抛 40901/40001）。
    MT-B2（R2）：平台内置种子关系只读——租户改写 403。
    """
    row = await _require_relation(session, relation_id)
    ensure_tenant_owned_row(row, what="平台内置表单关联")
    new_source = str(payload["source_form_no"]).strip() if payload.get("source_form_no") else row.source_form_no
    new_target = str(payload["target_form_no"]).strip() if payload.get("target_form_no") else row.target_form_no
    new_rel_type = _require_rel_type(str(payload["rel_type"])) if payload.get("rel_type") else row.rel_type
    triple_changed = (
        new_source != row.source_form_no
        or new_target != row.target_form_no
        or new_rel_type != row.rel_type
    )
    if triple_changed:
        if _norm_form_no(new_source) == _norm_form_no(new_target):
            raise BadRequestError("表单不能与自身建立关联")
        duplicate = (
            await session.execute(
                apply_tenant_filter(
                    select(SemanticFormRelation).where(
                        SemanticFormRelation.source_form_no == new_source,
                        SemanticFormRelation.target_form_no == new_target,
                        SemanticFormRelation.rel_type == new_rel_type,
                        SemanticFormRelation.relation_id != relation_id,
                    ),
                    SemanticFormRelation,
                ).limit(1)
            )
        ).scalar_one_or_none()
        if duplicate is not None:
            raise ConflictError(f"关联关系已存在：{new_source} -[{new_rel_type}]-> {new_target}")
        row.source_form_no = new_source
        row.target_form_no = new_target
        row.rel_type = new_rel_type
    if payload.get("rationale") is not None:
        row.rationale = str(payload["rationale"]).strip() or None
    if payload.get("status"):
        row.status = _require_status(str(payload["status"]))
    await session.flush()
    await session.refresh(row)
    logger.info("semantic_relation_updated | relation_id=%s", relation_id)
    return _relation_brief(row)


@log_calls
async def delete_relation(session: AsyncSession, relation_id: str) -> dict[str, Any]:
    """删除表单关联（SC-17；MT-B2：平台种子关系只读，删除 403）。"""
    row = await _require_relation(session, relation_id)
    ensure_tenant_owned_row(row, what="平台内置表单关联")
    await session.delete(row)
    await session.flush()
    logger.info("semantic_relation_deleted | relation_id=%s", relation_id)
    return {"relation_id": relation_id}


@log_calls
async def confirmed_relations(session: AsyncSession) -> list[dict[str, Any]]:
    """confirmed 自定义关联清单（跨表复用与 Neo4j 同步共用；MT-B2：含平台种子行）。"""
    rows = (
        await session.execute(
            apply_tenant_filter(
                select(SemanticFormRelation).where(SemanticFormRelation.status == STATUS_CONFIRMED),
                SemanticFormRelation, include_shared=True,
            )
        )
    ).scalars().all()
    return [_relation_brief(row) for row in rows]


@log_calls
async def upstream_form_nos_with_custom(session: AsyncSession, form_no: str) -> list[str]:
    """上游依赖表单清单（内置常量 + confirmed 自定义 DEPENDS_ON 合并；填报链路跨表复用）。

    返回**原带点形态**（与 FORM_NODES 的 form_no 一致；自定义关联按原样返回）。
    """
    from app.services import form_graph_service

    merged = list(form_graph_service.upstream_form_nos(form_no))
    normalized = _norm_form_no(form_no)
    seen = {_norm_form_no(item) for item in merged}
    rows = (
        await session.execute(
            apply_tenant_filter(
                select(SemanticFormRelation).where(
                    SemanticFormRelation.status == STATUS_CONFIRMED,
                    SemanticFormRelation.rel_type == "DEPENDS_ON",
                ),
                SemanticFormRelation, include_shared=True,
            )
        )
    ).scalars().all()
    for row in rows:
        if _norm_form_no(row.source_form_no) == normalized and _norm_form_no(row.target_form_no) not in seen:
            merged.append(row.target_form_no)
            seen.add(_norm_form_no(row.target_form_no))
    return merged


@log_calls
async def merged_related_forms(session: AsyncSession, form_no: str) -> dict[str, Any]:
    """合并视图查询（SC-19）：内置常量 + confirmed 自定义（source: builtin|custom）。

    Neo4j 可达时优先查图（图内含内置 + 已同步自定义），再与 DB confirmed 关系
    合并去重；不可达时降级内存合并，功能等价。
    """
    from app.services import form_graph_service

    base = await form_graph_service.related_forms(form_no)
    normalized = _norm_form_no(form_no)
    rows = (
        await session.execute(
            apply_tenant_filter(
                select(SemanticFormRelation).where(SemanticFormRelation.status == STATUS_CONFIRMED),
                SemanticFormRelation, include_shared=True,
            )
        )
    ).scalars().all()
    # 自定义关系键集（B2）：Neo4j 返回的关系若与 DB confirmed 命中同一键，标记为
    # custom（Neo4j 内含经 SC-18 同步过的自定义关系，不能一律标 builtin）
    custom_keys: set[tuple[str, str, str]] = set()
    for row in rows:
        source_norm = _norm_form_no(row.source_form_no)
        target_norm = _norm_form_no(row.target_form_no)
        if source_norm == normalized:
            custom_keys.add(("upstream", row.rel_type, target_norm))
        elif target_norm == normalized:
            custom_keys.add(("downstream", row.rel_type, source_norm))
    related: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for item in base.get("related") or []:
        key = (str(item.get("direction")), str(item.get("rel_type")), _norm_form_no(str(item.get("form_no"))))
        if key in seen:
            continue
        seen.add(key)
        related.append({**item, "source": "custom" if key in custom_keys else "builtin"})
    for row in rows:
        source_norm = _norm_form_no(row.source_form_no)
        target_norm = _norm_form_no(row.target_form_no)
        if source_norm == normalized:
            direction = "upstream"
            other = row.target_form_no
        elif target_norm == normalized:
            direction = "downstream"
            other = row.source_form_no
        else:
            continue
        key = (direction, row.rel_type, _norm_form_no(other))
        if key in seen:
            continue
        seen.add(key)
        related.append({
            "direction": direction,
            "rel_type": row.rel_type,
            "form_no": other,
            "title": None,
            "category": None,
            "rationale": row.rationale,
            "source": "custom",
        })
    return {"form_no": form_no, "backend": base.get("backend"), "related": related}


@log_calls
async def sync_relations(session: AsyncSession) -> dict[str, Any]:
    """同步「内置 + confirmed 自定义」关系到 Neo4j（SC-18；MERGE 幂等）。

    Neo4j 不可达时返回 ``backend=memory``（不报错——关系数据仍有内存合并视图兜底）。
    """
    from app.services import form_graph_service

    custom = await confirmed_relations(session)
    custom_edges = [
        {
            "dependency": item["source_form_no"],
            "dependency_on": item["target_form_no"],
            "rel_type": item["rel_type"],
            "rationale": item.get("rationale") or "语义坐标系自定义关联",
        }
        for item in custom
    ]
    result = await form_graph_service.sync_to_neo4j(extra_edges=custom_edges)
    result["custom_edges"] = len(custom_edges)
    logger.info("semantic_relations_synced | backend=%s | custom_edges=%d",
                result.get("backend"), len(custom_edges))
    return result


# ============================================================================
# 嵌入向量知识库（SC-20/SC-21）
# ============================================================================
def _embed_collection(kind: str) -> str:
    prefix = get_settings().semantic_embed_collection_prefix
    return f"{prefix}{kind}"


def _term_doc(row: SemanticTerm) -> str:
    aliases = "、".join(str(item) for item in (row.aliases or []))
    parts = [f"术语：{row.term}"]
    if aliases:
        parts.append(f"别名：{aliases}")
    parts.append(f"定义：{row.definition}")
    if row.usage_note:
        parts.append(f"用途：{row.usage_note}")
    return "\n".join(parts)


def _rule_doc(row: SemanticFieldRule, template_title: str) -> str:
    parts = [f"表单：{template_title}", f"字段：{row.field_label}（{row.field_key}）",
             f"填写规则：{row.rule_text}"]
    if row.unit:
        parts.append(f"单位：{row.unit}")
    if row.examples:
        parts.append(f"示例：{row.examples}")
    return "\n".join(parts)


def _profile_doc(row: SemanticFormProfile, template_title: str) -> str:
    keywords = "、".join(str(item) for item in (row.keywords or []))
    parts = [f"表单：{template_title}", f"场景：{row.scenario}", f"用途：{row.purpose}"]
    if keywords:
        parts.append(f"关键词：{keywords}")
    return "\n".join(parts)


@log_calls
async def embed_semantic_system(session: AsyncSession) -> dict[str, Any]:
    """把全部 confirmed 条目嵌入向量知识库（SC-20；upsert 幂等，刷新 embedded_at）。

    三集合：``sem_coord_terms``（领域术语）/ ``sem_coord_fields``（字段规则）/
    ``sem_coord_forms``（表单场景用途）。嵌入失败（向量库不可用）抛 50301——
    与 DR-01 标准导入同一口径（维护动作允许失败显式反馈，不影响填报主链路）。
    MT-B2（R2）：嵌入范围限定可见行（平台种子 + 本租户；模板标题同口径）。
    """
    from app.core.errors import AppException
    from app.core.vector_store import get_vector_store
    from app.models import Template

    try:
        store = get_vector_store()
    except Exception as exc:  # noqa: BLE001 - 向量库不可用显式报错（维护动作）
        raise AppException(
            f"向量知识库不可用，嵌入失败：{exc}", code=ErrorCode.VECTOR_DB_UNAVAILABLE
        ) from exc

    titles: dict[str, str] = {}
    template_rows = (
        await session.execute(
            apply_tenant_filter(select(Template), Template, include_shared=True)
        )
    ).scalars().all()
    for tpl in template_rows:
        schema = tpl.schema_json if isinstance(tpl.schema_json, dict) else {}
        titles[tpl.template_id] = str(schema.get("title") or tpl.name or tpl.template_id)

    term_rows = (
        await session.execute(
            apply_tenant_filter(
                select(SemanticTerm).where(SemanticTerm.status == STATUS_CONFIRMED),
                SemanticTerm, include_shared=True,
            )
        )
    ).scalars().all()
    rule_rows = (
        await session.execute(
            apply_tenant_filter(
                select(SemanticFieldRule).where(SemanticFieldRule.status == STATUS_CONFIRMED),
                SemanticFieldRule, include_shared=True,
            )
        )
    ).scalars().all()
    profile_rows = (
        await session.execute(
            apply_tenant_filter(
                select(SemanticFormProfile).where(SemanticFormProfile.status == STATUS_CONFIRMED),
                SemanticFormProfile, include_shared=True,
            )
        )
    ).scalars().all()

    # MT-B2 G-12 欠账留痕：向量集合暂不按租户分区（三集合共用，metadata 仅业务字段，
    # 无 tenant_id 键）——本函数把平台行与本租户行 upsert 进同一集合、共用同一 id 空间。
    # 当前向量库仅服务维护调试（检索主链路走确定性 DB 查询），跨租户可见为已知取舍；
    # **读路径（向量检索语义坐标）接通前必须完成租户分区**（metadata 增加 tenant_id
    # 过滤或按租户拆分集合），并登记于 docs/重构任务进度记录.md 待办。
    # 批量写入（每集合一次提交 + 一次 flush）：远端向量库（Milvus）逐条 flush 时每条
    # 数秒级，DB 会话闲置过久会被公网链路掐断（ConnectionDoesNotExistError 实测）。
    await store.upsert_many(
        _embed_collection("terms"),
        [(row.term_id, _term_doc(row),
          {"kind": "term", "term_id": row.term_id, "domain": row.domain})
         for row in term_rows],
    )
    await store.upsert_many(
        _embed_collection("fields"),
        [(row.rule_id, _rule_doc(row, titles.get(row.template_id, row.template_id)),
          {"kind": "field_rule", "template_id": row.template_id, "field_key": row.field_key})
         for row in rule_rows],
    )
    await store.upsert_many(
        _embed_collection("forms"),
        [(row.profile_id, _profile_doc(row, titles.get(row.template_id, row.template_id)),
          {"kind": "form_profile", "template_id": row.template_id})
         for row in profile_rows],
    )
    embedded_at = _now()
    for row in term_rows:
        row.embedded_at = embedded_at
    for row in rule_rows:
        row.embedded_at = embedded_at
    for row in profile_rows:
        row.embedded_at = embedded_at
    await session.flush()

    result = {
        "backend": getattr(store, "mode", "local"),
        "terms": len(term_rows),
        "field_rules": len(rule_rows),
        "form_profiles": len(profile_rows),
    }
    logger.info("semantic_system_embedded | backend=%s | terms=%d | rules=%d | profiles=%d",
                result["backend"], result["terms"], result["field_rules"], result["form_profiles"])
    return result


@log_calls
async def embed_status(session: AsyncSession) -> dict[str, Any]:
    """嵌入状态统计（SC-21：各类 confirmed 总数与已嵌入数 + 向量库后端）。"""
    from app.core.vector_store import get_vector_store

    async def _counts(model: Any, id_attr: str) -> dict[str, int]:
        confirmed = int((
            await session.execute(
                apply_tenant_filter(
                    select(sa_func.count()).select_from(model).where(model.status == STATUS_CONFIRMED),
                    model, include_shared=True,
                )
            )
        ).scalar_one())
        embedded = int((
            await session.execute(
                apply_tenant_filter(
                    select(sa_func.count()).select_from(model).where(
                        model.status == STATUS_CONFIRMED, getattr(model, id_attr).is_not(None)
                    ),
                    model, include_shared=True,
                )
            )
        ).scalar_one())
        return {"confirmed": confirmed, "embedded": embedded}

    try:
        backend = getattr(get_vector_store(), "mode", "local")
    except Exception:  # noqa: BLE001 - 状态查询不因向量库异常失败
        backend = "local"
    return {
        "backend": backend,
        "terms": await _counts(SemanticTerm, "embedded_at"),
        "field_rules": await _counts(SemanticFieldRule, "embedded_at"),
        "form_profiles": await _counts(SemanticFormProfile, "embedded_at"),
    }
