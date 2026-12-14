# -*- coding: utf-8 -*-
"""检测任务 / 模板 / 报告 / 合规请求模型。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator

from app.constants import DetectionType, ReportType, TaskStatus


class DetectionTaskCreate(BaseModel):
    """A1 创建检测任务。"""

    client_name: str = Field(min_length=1, max_length=256, description="用人单位（委托方）名称")
    detection_type: str = Field(default=DetectionType.COMMISSION, description="检测类型")
    industry_type: Optional[str] = Field(default=None, max_length=64, description="行业类型")
    process_desc: Optional[str] = Field(default=None, description="生产工艺描述")

    @field_validator("detection_type")
    @classmethod
    def _check_type(cls, value: str) -> str:
        if value not in DetectionType.values():
            raise ValueError(f"detection_type 必须为 {DetectionType.values()} 之一")
        return value


class DetectionTaskUpdate(BaseModel):
    """A4 更新检测任务（任意子集 + 合法状态流转）。"""

    client_name: Optional[str] = Field(default=None, min_length=1, max_length=256)
    detection_type: Optional[str] = None
    industry_type: Optional[str] = Field(default=None, max_length=64)
    process_desc: Optional[str] = None
    task_status: Optional[str] = None

    @field_validator("task_status")
    @classmethod
    def _check_status(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and value not in TaskStatus.values():
            raise ValueError(f"task_status 必须为 {TaskStatus.values()} 之一")
        return value


class MaterialTaskBind(BaseModel):
    """B6 资料绑定/解绑检测任务（任务详情「关联资料」）。

    ``task_id`` 传目标任务 id 绑定；显式传 ``null`` 解绑（缺省与 null 同义，均为解绑）。
    """

    task_id: Optional[str] = Field(default=None, max_length=36, description="目标检测任务 id；null 解绑")


class TemplateCreate(BaseModel):
    """D3 创建模板（schema_json 完整性服务端强制校验）。"""

    name: str = Field(min_length=1, max_length=256)
    standard_type: str = Field(description="gbz331 / national_special / custom")
    category: Optional[str] = Field(default=None, max_length=64)
    schema_json: Dict[str, Any] = Field(description="模板 Schema")
    description: Optional[str] = None
    is_public: bool = True

    @field_validator("standard_type")
    @classmethod
    def _check_standard_type(cls, value: str) -> str:
        if value not in ("gbz331", "national_special", "custom"):
            raise ValueError("standard_type 取值非法")
        return value


class TemplateUpdate(BaseModel):
    """D4 更新模板（P1 起支持 base_version 乐观锁与版本快照写入）。"""

    name: Optional[str] = Field(default=None, min_length=1, max_length=256)
    standard_type: Optional[str] = None
    category: Optional[str] = None
    schema_json: Optional[Dict[str, Any]] = None
    description: Optional[str] = None
    is_public: Optional[bool] = None
    is_active: Optional[bool] = None
    # ---- P1 扩展（契约 §3.2 D4，新增可选参数，P0 客户端不传不受影响）----
    base_version: Optional[int] = Field(
        default=None, ge=1, description="编辑基准版本（乐观锁：与当前版本不一致返回 40901）"
    )
    changelog: Optional[str] = Field(default=None, max_length=512, description="本次编辑说明（写入版本历史）")


class TemplateFillRequest(BaseModel):
    """D7 模板精准填充（非对话方式）。"""

    task_id: str = Field(description="检测任务 ID")
    source_data: Dict[str, Any] = Field(
        description="多源输入：{text?: str, fields?: {...}, tables?: {...}, material_ids?: [...], overrides?: {...}}"
    )
    overrides: Optional[Dict[str, Any]] = Field(default=None, description="显式指定值（优先级最高）")


class TemplateFillBatchRequest(BaseModel):
    """D8 一键批量填充全套表单（≤20 模板，超限 40002）。"""

    task_id: str
    template_ids: List[str] = Field(min_length=1, description="模板 ID 清单")
    source_data: Dict[str, Any] = Field(description="多源输入")


class CustomRuleCreate(BaseModel):
    """D10 新增/更新自定义校验规则。"""

    name: str = Field(min_length=1, max_length=256)
    expression: str = Field(min_length=1)
    severity: str = Field(default="error", description="error / warning / info")
    message: Optional[str] = None
    is_active: bool = True

    @field_validator("severity")
    @classmethod
    def _check_severity(cls, value: str) -> str:
        if value not in ("error", "warning", "info"):
            raise ValueError("severity 取值非法")
        return value


class ReportCreateRequest(BaseModel):
    """E1 生成报告（P1 起 file_format 支持 pdf/docx/xlsx；单次 1 份，批量属 P2 RO-04）。

    P1 扩展（契约 §3.2 E1，均为可选参数，P0 客户端不传不受影响）：
    ``source_report_id`` 以既有报告内容换格式重渲染；``chart_ids`` 指定嵌入图表。
    """

    task_id: str
    template_id: Optional[str] = Field(default=None, description="模板 ID（与 result_id/source_report_id 至少其一）")
    report_type: str = Field(description="detection_report / sampling_plan / ...")
    file_format: str = Field(default="pdf", description="pdf / docx / xlsx")
    result_id: Optional[str] = Field(default=None, description="来源 AI 结果")
    title: Optional[str] = Field(default=None, max_length=256)
    source_report_id: Optional[str] = Field(default=None, description="来源报告（换格式重渲染）")
    chart_ids: Optional[List[str]] = Field(default=None, max_length=10, description="指定嵌入图表（缺省取全部已生成图表）")
    # DEFECT-018：显式暴露批量字段（P0/P1 均不支持批量），由路由层统一返回 40002
    task_ids: Optional[List[str]] = Field(default=None, description="批量字段：不支持批量生成")
    template_ids: Optional[List[str]] = Field(default=None, description="批量字段：不支持批量生成")

    @field_validator("file_format")
    @classmethod
    def _check_format(cls, value: str) -> str:
        if value not in ("pdf", "docx", "xlsx"):
            raise ValueError("file_format 取值非法")
        return value


class ReportBatchCreateRequest(BaseModel):
    """E7 批量生成报告（P2 RO-04 / LIM-03：每任务一份，≤ ``max_reports_per_batch``=10，超限 40002）。

    字段命名与 E1（:class:`ReportCreateRequest`）同风格：批量内所有报告共用
    ``template_id`` / ``report_type`` / ``file_format``；``task_ids`` 为空列表或缺失
    由 Pydantic 校验拒绝（40001），超限由服务层拒绝（40002）。
    """

    task_ids: List[str] = Field(min_length=1, description="检测任务 ID 清单（每任务生成一份报告，1~10 个）")
    template_id: str = Field(min_length=1, description="模板 ID（批量内所有报告共用）")
    report_type: str = Field(
        default=ReportType.DETECTION_REPORT.value,
        description="报告类型（批量内统一）：detection_report / sampling_plan / ...",
    )
    file_format: str = Field(default="pdf", description="pdf / docx / xlsx（批量内统一）")

    @field_validator("file_format")
    @classmethod
    def _check_format(cls, value: str) -> str:
        if value not in ("pdf", "docx", "xlsx"):
            raise ValueError("file_format 取值非法")
        return value

    @field_validator("report_type")
    @classmethod
    def _check_report_type(cls, value: str) -> str:
        if value not in ReportType.values():
            raise ValueError(f"report_type 必须为 {ReportType.values()} 之一")
        return value


class ComplianceCheckRequest(BaseModel):
    """F1 合规检查（GC-01 内容 / GC-02 签名盖章）。"""

    report_id: str
    check_types: List[str] = Field(min_length=1, description="content / signature（P0）")

    @field_validator("check_types")
    @classmethod
    def _check_types(cls, value: List[str]) -> List[str]:
        allowed = {"content", "signature", "archive"}
        unknown = set(value) - allowed
        if unknown:
            raise ValueError(f"不支持的检查类型：{sorted(unknown)}")
        return value
