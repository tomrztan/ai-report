# -*- coding: utf-8 -*-
"""语义坐标系维护接口（智能体架构对齐阶段 2，SC-01~SC-22，契约见 docs/API契约-语义记忆.md）。

分组：领域语义条目（terms）/ 模板表单语义（forms）/ 字段填写规则（field-rules）/
表单关联关系（relations）/ 嵌入与运行时预览（embed、match-preview）。

MT-B2 require_menu 挂载清单：本路由组挂 require_menu("/semantic")。
"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.api.deps import AdminGuard, CurrentUser, DbSession, PageParams
from app.core.tenant import require_menu
from app.services import semantic_coordinate_service as scs

router = APIRouter(
    prefix="/api/semantic", tags=["semantic"],
    dependencies=[Depends(require_menu("/semantic"))],  # MT-B2 功能包门控
)


# ---------------------------------------------------------------- 请求模型
class TermCreateRequest(BaseModel):
    """SC-02 新建领域语义条目。"""

    domain: str = Field(..., description="业务域：occupational_hygiene/atmospheric_env/general")
    term: str = Field(..., max_length=128)
    aliases: Optional[list[str]] = None
    definition: str
    usage_note: Optional[str] = None
    status: str = Field(default="draft", description="draft/confirmed/disabled")


class TermUpdateRequest(BaseModel):
    """SC-03 更新领域语义条目（可选字段）。"""

    domain: Optional[str] = None
    term: Optional[str] = None
    aliases: Optional[list[str]] = None
    definition: Optional[str] = None
    usage_note: Optional[str] = None
    status: Optional[str] = None


class BatchStatusRequest(BaseModel):
    """SC-05/SC-12 批量状态变更（确认/停用）。"""

    ids: list[str]
    status: str = Field(..., description="draft/confirmed/disabled")


class FormProfileRequest(BaseModel):
    """SC-07 模板表单语义 upsert。"""

    scenario: str
    purpose: str
    keywords: Optional[list[str]] = None
    status: Optional[str] = None


class FieldRuleCreateRequest(BaseModel):
    """SC-09 新建字段填写规则。"""

    template_id: str
    field_key: str = Field(..., max_length=128)
    field_label: str = Field(default="", max_length=256)
    rule_text: str
    examples: Optional[str] = None
    unit: Optional[str] = Field(default=None, max_length=64)
    match_terms: Optional[list[str]] = None
    status: str = "draft"


class FieldRuleUpdateRequest(BaseModel):
    """SC-10 更新字段填写规则（可选字段）。"""

    field_label: Optional[str] = None
    rule_text: Optional[str] = None
    examples: Optional[str] = None
    unit: Optional[str] = None
    match_terms: Optional[list[str]] = None
    status: Optional[str] = None


class RelationCreateRequest(BaseModel):
    """SC-15 新建表单关联关系。"""

    source_form_no: str = Field(..., max_length=32)
    target_form_no: str = Field(..., max_length=32)
    rel_type: str = Field(default="DEPENDS_ON", description="DEPENDS_ON/SUMMARIZES/REFERENCES")
    rationale: Optional[str] = None
    status: str = "draft"


class RelationUpdateRequest(BaseModel):
    """SC-16 更新表单关联关系（可选字段，不含 status——状态走 SC-14 列表页签由确认动作统一处理）。"""

    source_form_no: Optional[str] = None
    target_form_no: Optional[str] = None
    rel_type: Optional[str] = None
    rationale: Optional[str] = None
    status: Optional[str] = None


class MatchPreviewRequest(BaseModel):
    """SC-22 匹配调试预览。"""

    template_id: str
    pairs: list[dict[str, Any]] = Field(default_factory=list, description='键值对 [{"key","value"}]')


class BootstrapRequest(BaseModel):
    """SC-13 按模板 Schema 一键生成字段规则草稿。"""

    template_id: str


def _ok(data: object) -> dict:
    return {"code": 0, "message": "success", "data": data}


# ---------------------------------------------------------------- 领域语义条目
@router.get("/terms", summary="SC-01 领域语义条目分页列表")
async def list_terms(
    session: DbSession,
    page: PageParams,
    domain: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    keyword: Optional[str] = Query(default=None, description="term/别名/定义模糊"),
) -> dict:
    return _ok(await scs.list_terms(session, domain=domain, status=status, keyword=keyword,
                                    page=page[0], page_size=page[1]))


@router.post("/terms", summary="SC-02 新建领域语义条目")
async def create_term(payload: TermCreateRequest, session: DbSession, user: CurrentUser) -> dict:
    data = await scs.create_term(
        session, domain=payload.domain, term=payload.term, definition=payload.definition,
        aliases=payload.aliases, usage_note=payload.usage_note, status=payload.status,
        created_by=user,
    )
    await session.commit()
    return _ok(data)


@router.put("/terms/{term_id}", summary="SC-03 更新领域语义条目")
async def update_term(term_id: str, payload: TermUpdateRequest, session: DbSession,
                      user: CurrentUser) -> dict:
    data = await scs.update_term(session, term_id, payload.model_dump(exclude_unset=True))
    await session.commit()
    return _ok(data)


@router.delete("/terms/{term_id}", summary="SC-04 删除领域语义条目")
async def delete_term(term_id: str, session: DbSession, user: CurrentUser) -> dict:
    data = await scs.delete_term(session, term_id)
    await session.commit()
    return _ok(data)


@router.post("/terms/batch-status", summary="SC-05 批量确认/停用领域语义条目")
async def batch_term_status(payload: BatchStatusRequest, session: DbSession,
                            user: CurrentUser) -> dict:
    data = await scs.batch_update_term_status(session, payload.ids, payload.status)
    await session.commit()
    return _ok(data)


# ---------------------------------------------------------------- 模板表单语义
@router.get("/forms/{template_id}/profile", summary="SC-06 查询模板表单语义")
async def get_form_profile(template_id: str, session: DbSession) -> dict:
    return _ok(await scs.get_form_profile(session, template_id))


@router.put("/forms/{template_id}/profile", summary="SC-07 维护模板表单语义（upsert）")
async def upsert_form_profile(template_id: str, payload: FormProfileRequest,
                              session: DbSession, user: CurrentUser) -> dict:
    data = await scs.upsert_form_profile(
        session, template_id, scenario=payload.scenario, purpose=payload.purpose,
        keywords=payload.keywords, status=payload.status,
    )
    await session.commit()
    return _ok(data)


# ---------------------------------------------------------------- 字段填写规则
@router.get("/field-rules", summary="SC-08 字段填写规则分页列表")
async def list_field_rules(
    session: DbSession,
    page: PageParams,
    template_id: str = Query(...),
    status: Optional[str] = Query(default=None),
) -> dict:
    return _ok(await scs.list_field_rules(session, template_id=template_id, status=status,
                                          page=page[0], page_size=page[1]))


@router.post("/field-rules", summary="SC-09 新建字段填写规则")
async def create_field_rule(payload: FieldRuleCreateRequest, session: DbSession,
                            user: CurrentUser) -> dict:
    data = await scs.create_field_rule(
        session, template_id=payload.template_id, field_key=payload.field_key,
        field_label=payload.field_label, rule_text=payload.rule_text,
        examples=payload.examples, unit=payload.unit,
        match_terms=payload.match_terms, status=payload.status,
    )
    await session.commit()
    return _ok(data)


@router.post("/field-rules/bootstrap", summary="SC-13 按模板 Schema 一键生成字段规则草稿")
async def bootstrap_field_rules(payload: BootstrapRequest, session: DbSession,
                                user: CurrentUser) -> dict:
    data = await scs.bootstrap_field_rules(session, payload.template_id)
    await session.commit()
    return _ok(data)


@router.put("/field-rules/{rule_id}", summary="SC-10 更新字段填写规则")
async def update_field_rule(rule_id: str, payload: FieldRuleUpdateRequest,
                            session: DbSession, user: CurrentUser) -> dict:
    data = await scs.update_field_rule(session, rule_id, payload.model_dump(exclude_unset=True))
    await session.commit()
    return _ok(data)


@router.delete("/field-rules/{rule_id}", summary="SC-11 删除字段填写规则")
async def delete_field_rule(rule_id: str, session: DbSession, user: CurrentUser) -> dict:
    data = await scs.delete_field_rule(session, rule_id)
    await session.commit()
    return _ok(data)


@router.post("/field-rules/batch-status", summary="SC-12 批量确认/停用字段填写规则")
async def batch_field_rule_status(payload: BatchStatusRequest, session: DbSession,
                                  user: CurrentUser) -> dict:
    data = await scs.batch_update_field_rule_status(session, payload.ids, payload.status)
    await session.commit()
    return _ok(data)


# ---------------------------------------------------------------- 表单关联关系
@router.get("/relations", summary="SC-14 表单关联关系分页列表")
async def list_relations(
    session: DbSession,
    page: PageParams,
    status: Optional[str] = Query(default=None),
    form_no: Optional[str] = Query(default=None, description="命中 source 或 target"),
) -> dict:
    return _ok(await scs.list_relations(session, status=status, form_no=form_no,
                                        page=page[0], page_size=page[1]))


@router.post("/relations", summary="SC-15 新建表单关联关系")
async def create_relation(payload: RelationCreateRequest, session: DbSession,
                          user: CurrentUser) -> dict:
    data = await scs.create_relation(
        session, source_form_no=payload.source_form_no, target_form_no=payload.target_form_no,
        rel_type=payload.rel_type, rationale=payload.rationale, status=payload.status,
    )
    await session.commit()
    return _ok(data)


@router.post("/relations/sync", summary="SC-18 同步「内置+自定义」关系到 Neo4j（MERGE 幂等）")
async def sync_relations(session: DbSession, admin: AdminGuard) -> dict:
    data = await scs.sync_relations(session)
    await session.commit()
    return _ok(data)


@router.get("/relations/graph/{form_no}", summary="SC-19 关联合并视图（内置常量+confirmed 自定义）")
async def merged_related_forms(form_no: str, session: DbSession) -> dict:
    return _ok(await scs.merged_related_forms(session, form_no))


@router.put("/relations/{relation_id}", summary="SC-16 更新表单关联关系")
async def update_relation(relation_id: str, payload: RelationUpdateRequest,
                          session: DbSession, user: CurrentUser) -> dict:
    data = await scs.update_relation(session, relation_id, payload.model_dump(exclude_unset=True))
    await session.commit()
    return _ok(data)


@router.delete("/relations/{relation_id}", summary="SC-17 删除表单关联关系")
async def delete_relation(relation_id: str, session: DbSession, user: CurrentUser) -> dict:
    data = await scs.delete_relation(session, relation_id)
    await session.commit()
    return _ok(data)


# ---------------------------------------------------------------- 嵌入与调试
@router.post("/embed", summary="SC-20 把 confirmed 语义坐标嵌入向量知识库")
async def embed_semantic_system(session: DbSession, user: CurrentUser) -> dict:
    data = await scs.embed_semantic_system(session)
    await session.commit()
    return _ok(data)


@router.get("/embed/status", summary="SC-21 嵌入状态统计")
async def embed_status(session: DbSession) -> dict:
    return _ok(await scs.embed_status(session))


@router.post("/match-preview", summary="SC-22 匹配调试预览（直接填写 vs 转 LLM）")
async def match_preview(payload: MatchPreviewRequest, session: DbSession,
                        user: CurrentUser) -> dict:
    return _ok(await scs.match_preview(
        session, template_id=payload.template_id, pairs=payload.pairs,
    ))
