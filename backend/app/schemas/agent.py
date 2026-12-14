# -*- coding: utf-8 -*-
"""Agent 对话填报请求模型（C1 / C5）。

说明（DEFECT-005）：批量数量校验只在 Harness 层执行（``validate_template_batch``），
使超限统一返回契约要求的 40002；Schema 层不做数量校验（否则 Pydantic 先行拦截会变成 40001）。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, model_validator


class AgentChatRequest(BaseModel):
    """C1 Agent 对话请求（SSE 流式）。"""

    message: str = Field(default="", max_length=8000, description="用户消息（已选模板或已挂资料时允许空文本，业务层校验）")
    session_id: Optional[str] = Field(default=None, description="会话 ID，缺省新建")
    template_id: Optional[str] = Field(default=None, description="主模板")
    template_ids: Optional[List[str]] = Field(default=None, description="批量填报模板清单（≤20）")
    task_id: Optional[str] = Field(default=None, description="关联检测任务")
    thinking: Optional[bool] = Field(default=None, description="思考过程开关，缺省取系统默认")
    files: Optional[List[str]] = Field(default=None, description="已上传资料 material_id 清单")
    llm_provider: Optional[str] = Field(default=None, description="LLM 供应商（deepseek / glm / qwen），缺省用系统默认")
    context: Optional[Dict[str, Any]] = Field(default=None, description="附加上下文（覆盖值等）")


class SessionSubmitRequest(BaseModel):
    """C5 提交填报结果（确认后触发审核）。"""

    result_id: str = Field(description="AI 结果 ID")
    filled_data: Dict[str, Any] = Field(description="与模板 Schema 同构的最终数据")
    confirm: bool = Field(description="必须为 true 才落库并触发审核")


class RefillRequest(BaseModel):
    """C9 补充资料/补充文本填报（合并进已有结果）。

    ``material_ids`` 与 ``additional_text`` 至少提供其一；跨字段条件校验必须用
    ``model_validator(mode="after")``（field_validator 不校验省略字段）。
    """

    material_ids: List[str] = Field(
        default_factory=list,
        description="补充资料 material_id 清单（0~10，须归属同一会话/任务；>10 返回 40002）",
    )
    additional_text: Optional[str] = Field(
        default=None, max_length=8000,
        description="补充文本描述（增量合并：仅覆盖原值为空的字段；"
                    "「覆盖/修改 XXX: 值」句式可显式覆盖对应字段）",
    )
    overrides: Optional[Dict[str, Any]] = Field(
        default=None, description="补充覆盖值（仅对空字段生效，人工编辑/已填字段不受影响）"
    )

    @model_validator(mode="after")
    def _require_material_or_text(self) -> "RefillRequest":
        """material_ids 与 additional_text 至少其一（否则 40001 由请求层统一返回）。"""
        has_materials = bool(self.material_ids)
        has_text = bool(self.additional_text and self.additional_text.strip())
        if not has_materials and not has_text:
            raise ValueError("material_ids 与 additional_text 至少提供其一")
        return self


class AiResultBatchDownloadPayload(BaseModel):
    """C10 批量打包下载 AI 结果（一键导出 zip，≤ settings.max_templates_per_batch）。"""

    result_ids: List[str] = Field(
        description="结果 ID 清单（按界面展示顺序；超限返回 40002，重复项按首次出现去重）",
    )
