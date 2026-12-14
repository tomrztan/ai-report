# -*- coding: utf-8 -*-
"""Agent Harness 约束引擎（需求文档 §8：Prompt 决定 Agent 如何对话，Harness 决定 Agent 如何行动）。

约束系统：
- 输入校验：消息长度、模板数量（≤20）、资料 ID 有效性、文件类型/大小；
- 工具验证：模板/资料/任务存在性，风险操作（批量、删除）阈值；
- 输出约束：强制与模板 Schema 100% 一致（校验失败抛 42201，禁止「看起来像」的输出）。

上下文管理：按需加载知识片段（RAG top-k=5）、用户偏好、已锁定提示词版本。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.constants import ErrorCode
from app.core.errors import BadRequestError, BatchLimitExceededError, NotFoundError
from app.core.tenant import apply_tenant_filter
from app.models import Conversation, RawMaterial, Template
from app.utils.logging import get_logger, log_calls

logger = get_logger(__name__)

ALLOWED_EXTENSIONS = (
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".csv", ".png", ".jpg", ".jpeg", ".bmp",
    ".txt", ".md", ".json", ".mp3", ".wav", ".mp4", ".mov",
)
MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 单文件 ≤50MB


@dataclass
class HarnessContext:
    """一次 Agent 运行的 Harness 上下文（依赖注入容器）。"""

    session: AsyncSession
    session_id: str
    user_id: str
    task_id: Optional[str] = None
    trace_id: str = ""
    enable_thinking: bool = False
    source_overrides: dict[str, Any] = field(default_factory=dict)
    cached_schemas: dict[str, dict[str, Any]] = field(default_factory=dict)


class Harness:
    """Agent 行动约束引擎（所有节点执行前后均经由此类校验）。"""

    # ---------------------------------------------------------------- 输入校验
    @log_calls
    def validate_message(self, message: str, *, allow_empty: bool = False) -> str:
        """校验用户消息（非空、长度 ≤8000）。

        ``allow_empty``：已选模板或已挂资料时允许空文本填报（意图识别在显式
        template_ids 时短路为 form_fill，资料即取证上下文，文本非必需）。
        """
        text = (message or "").strip()
        if not text:
            if allow_empty:
                return ""
            raise BadRequestError("消息内容不能为空")
        if len(text) > 8000:
            raise BadRequestError(f"消息长度超限（≤8000 字符），实际 {len(text)}")
        return text

    @log_calls
    def validate_template_batch(self, template_ids: Optional[list[str]]) -> list[str]:
        """校验批量填报模板数量（LIM-02：≤20，超限 40002）。"""
        if not template_ids:
            return []
        settings = get_settings()
        unique = list(dict.fromkeys(template_ids))
        if len(unique) > settings.max_templates_per_batch:
            raise BatchLimitExceededError(
                f"单次填报模板数超过限制（≤{settings.max_templates_per_batch}），实际 {len(unique)}",
                data={"limit": settings.max_templates_per_batch, "actual": len(unique),
                      "message": "模板填报单次最多 20 个模板，请分批提交"},
            )
        return unique

    @log_calls
    def validate_material_ids(self, material_ids: Optional[list[str]]) -> list[str]:
        """校验资料引用（数量 ≤ 单次上传上限）。"""
        if not material_ids:
            return []
        settings = get_settings()
        unique = list(dict.fromkeys(material_ids))
        if len(unique) > settings.max_upload_files_per_batch:
            raise BatchLimitExceededError(
                f"单次引用资料数超过限制（≤{settings.max_upload_files_per_batch}），实际 {len(unique)}",
                data={"limit": settings.max_upload_files_per_batch, "actual": len(unique)},
            )
        return unique

    @log_calls
    def validate_upload_name(self, filename: str) -> str:
        """上传前校验文件名与扩展名（S7：无扩展名默认拒绝，返回安全化文件名）。"""
        safe_name = os.path.basename(filename or "")
        if not safe_name or not safe_name.strip("."):
            raise BadRequestError("文件名不能为空")
        extension = os.path.splitext(safe_name)[1].lower()
        if not extension:
            # S7：无扩展名无法进行类型白名单校验，默认拒绝
            raise BadRequestError("文件缺少扩展名，无法识别类型，已拒绝")
        if extension not in ALLOWED_EXTENSIONS:
            raise BadRequestError(f"不支持的文件类型：{extension}")
        return safe_name

    @log_calls
    def validate_upload_file(self, filename: str, size: int) -> str:
        """上传前校验文件名、类型与大小（返回安全化文件名）。"""
        safe_name = self.validate_upload_name(filename)
        if size > MAX_UPLOAD_BYTES:
            raise BadRequestError(f"文件过大（≤50MB），实际 {size / 1024 / 1024:.1f}MB")
        return safe_name

    # ---------------------------------------------------------------- 工具验证
    @log_calls
    async def load_templates(self, ctx: HarnessContext, template_ids: list[str]) -> list[Template]:
        """模板加载与有效性验证（工具：template_matching）。

        MT-B1 S2：include_shared 语义过滤——平台内置共享模板（tenant_id NULL）+
        本租户模板可读，他租户私有模板按「不存在」404（文案与现状一致，不泄露存在性）。
        """
        if not template_ids:
            return []
        stmt = apply_tenant_filter(
            select(Template).where(
                Template.template_id.in_(template_ids), Template.is_active.is_(True)
            ),
            Template,
            include_shared=True,  # MT-04 混合归属：内置 NULL 行全租户可读
        )
        rows = (await ctx.session.execute(stmt)).scalars().all()
        found = {row.template_id: row for row in rows}
        missing = [tid for tid in template_ids if tid not in found]
        if missing:
            raise NotFoundError(f"模板不存在或已停用：{'、'.join(missing)}", code=ErrorCode.NOT_FOUND)
        ordered = [found[tid] for tid in template_ids]
        ctx.cached_schemas.update({row.template_id: row.schema_json for row in ordered})
        logger.debug("harness_templates_loaded | count=%d", len(ordered))
        return ordered

    @log_calls
    async def load_materials(self, ctx: HarnessContext, material_ids: list[str]) -> list[RawMaterial]:
        """资料引用有效性验证（工具：file_parsing）。

        MT-B1 S2：严格等值租户过滤，他租户资料按「不存在」404（文案与现状一致）。
        """
        if not material_ids:
            return []
        stmt = apply_tenant_filter(
            select(RawMaterial).where(RawMaterial.material_id.in_(material_ids)), RawMaterial,
        )
        rows = (await ctx.session.execute(stmt)).scalars().all()
        found = {row.material_id: row for row in rows}
        missing = [mid for mid in material_ids if mid not in found]
        if missing:
            raise NotFoundError(f"资料不存在：{'、'.join(missing)}", code=ErrorCode.NOT_FOUND)
        return [found[mid] for mid in material_ids]

    @log_calls
    async def ensure_conversation(self, ctx: HarnessContext, *, create: bool = False) -> Optional[Conversation]:
        """会话存在性验证（create=True 时在调用方负责新建）。"""
        row = (
            await ctx.session.execute(
                select(Conversation).where(Conversation.session_id == ctx.session_id)
            )
        ).scalar_one_or_none()
        if row is None and not create:
            raise NotFoundError(f"会话不存在：{ctx.session_id}", code=ErrorCode.NOT_FOUND)
        return row

    # ---------------------------------------------------------------- 输出约束
    @log_calls
    def enforce_schema_conformance(
        self, schema: dict[str, Any], filled_data: dict[str, Any]
    ) -> dict[str, Any]:
        """输出约束：填充结果必须与模板 Schema 100% 同构，否则抛 42201。

        说明：C5 提交数据可能来自历史结果（``ai_results.content`` 为 JSONB 列，
        经库往返后对象键序被 PostgreSQL 重排），故字段/行只校验键集合一致，
        键序偏差降级为 warning（``strict_order=False``）；键缺失/多键仍硬失败。
        """
        from app.core.template_engine import TemplateEngine

        validation = TemplateEngine().validate_fill(schema, filled_data, strict_order=False)
        if not validation["schema_ok"]:
            logger.error("harness_schema_conformance_failed | errors=%s", validation["errors"])
            raise BadRequestError(
                "填充结果与模板 Schema 不一致",
                code=ErrorCode.VALIDATION_FAILED,
                data={"errors": validation["errors"], "warnings": validation["warnings"]},
            )
        return validation

    # ---------------------------------------------------------------- 上下文管理
    @log_calls
    async def build_context(
        self,
        ctx: HarnessContext,
        *,
        message: str,
        material_texts: list[str],
        template_schema: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """按需组装上下文：资料片段（截断）+ 标准 RAG 片段（top-k=5）+ 锁定提示词。"""
        settings = get_settings()
        context: dict[str, Any] = {
            "material_snippets": [text[:1500] for text in material_texts[:5]],
            "retrieved_knowledge": [],
            "locked_prompt": None,
        }
        try:
            from app.services.standard_service import load_standard_context

            hits = await load_standard_context(ctx.session, message[:200], top_k=settings.vector_top_k)
            context["retrieved_knowledge"] = [
                {"text": hit["text"], "score": hit["score"], "standard_no": hit.get("standard_no")}
                for hit in hits
            ]
        except Exception as exc:  # noqa: BLE001 - 知识检索失败不阻断主链路
            logger.warning("harness_knowledge_retrieval_failed | error=%s", exc)
        try:
            from app.services.prompt_service import get_locked_prompt_content

            context["locked_prompt"] = await get_locked_prompt_content(
                ctx.session, ctx.session_id, "form_fill"
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("harness_locked_prompt_skipped | error=%s", exc)
        if template_schema:
            context["template_no"] = template_schema.get("template_no")
        logger.debug(
            "harness_context_built | materials=%d | knowledge=%d",
            len(context["material_snippets"]), len(context["retrieved_knowledge"]),
        )
        return context


HARNESS = Harness()
