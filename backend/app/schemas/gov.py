# -*- coding: utf-8 -*-
"""审核 / 提示词 / 标准 / 标注 / 偏好请求模型。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from app.config import get_settings
from app.constants import AnnotationType, PromptCategory


class ReviewDecisionRequest(BaseModel):
    """G3 提交人工审核结论。"""

    approved: bool = Field(description="true=通过 / false=驳回")
    comment: Optional[str] = Field(default=None, description="审核意见（驳回时必填）")
    corrected_data: Optional[Dict[str, Any]] = Field(default=None, description="人工修正后的填充数据")

    @model_validator(mode="after")
    def _require_comment_on_reject(self) -> "ReviewDecisionRequest":
        # model_validator 而非 field_validator：comment 省略时不触发字段校验，会绕过驳回必填检查
        if self.approved is False and not (self.comment and self.comment.strip()):
            raise ValueError("驳回时 comment 必填")
        return self


class PromptCreateRequest(BaseModel):
    """H3 创建提示词（自动建 v1.0.0）。"""

    name: str = Field(min_length=1, max_length=256)
    category: str = Field(description="intent / form_fill / report_generate / audit / knowledge_retrieval / other")
    content: str = Field(min_length=1)
    description: Optional[str] = None

    @field_validator("category")
    @classmethod
    def _check_category(cls, value: str) -> str:
        if value not in PromptCategory.values():
            raise ValueError(f"category 必须为 {PromptCategory.values()} 之一")
        return value


class PromptUpdateRequest(BaseModel):
    """H4 保存修改（每次保存自动新建版本）。"""

    content: str = Field(min_length=1)
    changelog: Optional[str] = Field(default=None, max_length=512)
    name: Optional[str] = None
    description: Optional[str] = None


class PromptLoadRequest(BaseModel):
    """H7 加载指定版本到会话（加载即锁定）。"""

    session_id: str = Field(min_length=1)


class PromptRollbackRequest(BaseModel):
    """H8 回滚到指定版本（以新版本形式生效）。"""

    version: str = Field(min_length=1)


class StandardImportRequest(BaseModel):
    """I1 导入单个标准（DR-01）。"""

    standard_no: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=512)
    content: Optional[str] = None
    effective_date: Optional[str] = Field(default=None, description="YYYY-MM-DD")
    standard_system: str = Field(default="GBZ")
    category: Optional[str] = Field(default=None, max_length=64)

    @field_validator("standard_system")
    @classmethod
    def _check_system(cls, value: str) -> str:
        if value not in ("GBZ", "GB", "NIOSH", "OSHA", "ACGIH", "EN", "OTHER"):
            raise ValueError("standard_system 取值非法")
        return value


class AnnotationCreateRequest(BaseModel):
    """J1 创建标注任务。"""

    task_id: Optional[str] = None
    annotation_type: str = Field(description="ner / relation / classification / bbox / transcription / other")
    material_ids: List[str] = Field(min_length=1)
    assigned_to: Optional[str] = None
    due_date: Optional[str] = None

    @field_validator("annotation_type")
    @classmethod
    def _check_type(cls, value: str) -> str:
        if value not in AnnotationType.values():
            raise ValueError(f"annotation_type 必须为 {AnnotationType.values()} 之一")
        return value

    @field_validator("material_ids")
    @classmethod
    def _check_batch(cls, value: List[str]) -> List[str]:
        if len(value) > get_settings().max_upload_files_per_batch:
            raise ValueError(f"单次标注资料数超过限制（≤{get_settings().max_upload_files_per_batch}）")
        return value


class AnnotationSubmitRequest(BaseModel):
    """J4 提交标注结果。"""

    annotation_data: Dict[str, Any] = Field(description="Label Studio result 结构")
    confidence: Optional[float] = Field(default=None, ge=0, le=1)


class PreferenceUpdateRequest(BaseModel):
    """M2 更新用户偏好（upsert）。"""

    user_id: str = Field(min_length=1)
    preferences_json: Optional[Dict[str, Any]] = None
    default_template_id: Optional[str] = None


class FieldLabelItem(BaseModel):
    """字段级人工标注条目（准确率真值闭环）。"""

    field_key: str = Field(min_length=1, max_length=255, description="字段 key（标量 key 或 section.col）")
    label: str = Field(
        min_length=1, max_length=16, pattern="^(correct|wrong|unknown)$",
        description="correct=正确 / wrong=错误 / unknown=无法判断",
    )
    note: Optional[str] = Field(default=None, max_length=512, description="备注（如正确值）")


class FieldLabelsRequest(BaseModel):
    """整结果替换字段标注（一次提交全量 upsert，幂等）。"""

    labels: list[FieldLabelItem] = Field(default_factory=list, max_length=200)
