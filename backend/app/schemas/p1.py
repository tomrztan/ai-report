# -*- coding: utf-8 -*-
"""P1 阶段请求模型（docs/API契约-P1.md §2 N~T 分组）。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.constants import (
    ArchiveMatchType,
    ChartType,
    ComplianceCheckType,
    FeedbackStatus,
    FeedbackType,
    HazardCategory,
    LimitType,
    OptimizationType,
    PersonType,
    StandardSystem,
)

DEFAULT_COMPARE_SYSTEMS = ["GBZ", "NIOSH", "OSHA", "ACGIH", "EN"]


# ---------------------------------------------------------------- N 多标准对比
class StandardCompareRequest(BaseModel):
    """N1 多标准限值对比（DR-05，确定性查表）。"""

    substance: str = Field(min_length=1, max_length=128, description="危害因素中文名/英文名/CAS 号")
    systems: List[str] = Field(default_factory=lambda: list(DEFAULT_COMPARE_SYSTEMS), max_length=5)
    scenario: Optional[str] = Field(default=None, max_length=256, description="接触场景/工种")
    exposure_value: Optional[float] = Field(default=None, ge=0, description="实测接触浓度")
    exposure_unit: Optional[str] = Field(default=None, max_length=32)
    task_id: Optional[str] = Field(default=None, description="关联检测任务")

    @field_validator("systems")
    @classmethod
    def _check_systems(cls, value: List[str]) -> List[str]:
        allowed = set(StandardSystem.values())
        unknown = [item for item in value if str(item).upper() not in allowed]
        if unknown:
            raise ValueError(f"standard_system 取值非法：{unknown}")
        return [str(item).upper() for item in value]


class StandardLimitImportItem(BaseModel):
    """N3 单条限值数据（枚举/必填校验由 service 层逐条执行，失败进入 errors[index]）。"""

    standard_system: str = Field(default="", max_length=16)
    standard_no: str = Field(default="", max_length=64)
    substance: str = Field(default="", max_length=256)
    substance_name_en: Optional[str] = Field(default=None, max_length=256)
    cas_no: Optional[str] = Field(default=None, max_length=32)
    hazard_category: Optional[str] = Field(default=None, max_length=16)
    limit_type: str = Field(default="", max_length=16)
    limit_value: Optional[float] = None
    limit_unit: Optional[str] = Field(default=None, max_length=32)
    limit_text: Optional[str] = Field(default=None, max_length=128)
    limit_note: Optional[str] = Field(default=None, max_length=256)
    version: Optional[str] = Field(default=None, max_length=32)
    effective_date: Optional[str] = None
    source_type: Optional[str] = Field(default=None, max_length=16)


class StandardLimitImportRequest(BaseModel):
    """N3 批量限值导入（上限 MAX_LIMITS_PER_IMPORT=100 由 service 层校验并返回 40002）。"""

    items: List[StandardLimitImportItem] = Field(min_length=1)


# ---------------------------------------------------------------- O 模板版本
class TemplateRollbackRequest(BaseModel):
    """O3 回滚到指定版本（以新版本写回）。"""

    version: int = Field(ge=1, description="目标历史版本号")
    changelog: Optional[str] = Field(default=None, max_length=512)


class TemplateVersionCompareRequest(BaseModel):
    """O4 两版本 Schema 差异对比。"""

    source_version: str = Field(min_length=1, description="基准版本（支持 latest）")
    target_version: str = Field(min_length=1, description="对比版本（支持 latest）")


class TemplateUpdateP1(BaseModel):
    """D4 P1 扩展字段：``base_version`` 乐观锁（并发编辑冲突返回 40901）。"""

    base_version: Optional[int] = Field(default=None, ge=1)


# ---------------------------------------------------------------- P 报告图表
class ChartConfig(BaseModel):
    """图表配置（数据源必填，形如 ai_results/field_path 或 dataset/metric/group_by）。"""

    data_source: Dict[str, Any] = Field(description='{"kind":"ai_results","result_id":"...","field_path":"results"} '
                                                   '或 {"kind":"dataset","task_id":"...","metric":"concentration",'
                                                   '"group_by":"sample_point"}')
    x_field: Optional[str] = None
    y_field: Optional[str] = None
    series_field: Optional[str] = Field(default=None, description="系列分组字段（>4 系列自动合并为「其他」）")
    limit_value: Optional[float] = Field(default=None, description="限值参考线（mg/m3）")
    limit_label: Optional[str] = Field(default=None, max_length=64, description="限值名称直标")
    image_format: str = Field(default="png", description="png / svg / jpg")

    @field_validator("image_format")
    @classmethod
    def _check_format(cls, value: str) -> str:
        if value not in ("png", "svg", "jpg"):
            raise ValueError("image_format 取值非法")
        return value


class ChartCreateItem(BaseModel):
    """P2 单张图表配置。"""

    chart_type: str = Field(description="bar / line / pie / box / scatter / other")
    title: Optional[str] = Field(default=None, max_length=256)
    chart_config: ChartConfig
    chart_seq: Optional[int] = None

    @field_validator("chart_type")
    @classmethod
    def _check_type(cls, value: str) -> str:
        if value not in ChartType.values():
            raise ValueError(f"chart_type 必须为 {ChartType.values()} 之一")
        return value


class ChartCreateRequest(BaseModel):
    """P2 生成图表（items 批量 或 auto 自动选型；上限 MAX_CHARTS_PER_REPORT 由 service 校验 → 40002）。"""

    items: Optional[List[ChartCreateItem]] = Field(default=None)
    auto: bool = Field(default=False, description="自动按报告数据特征选型生成")

    @model_validator(mode="after")
    def _check_payload(self) -> "ChartCreateRequest":
        if not self.auto and not self.items:
            raise ValueError("items 与 auto 至少提供其一")
        return self


class ChartUpdateRequest(BaseModel):
    """P4 更新图表配置并重绘。"""

    title: Optional[str] = Field(default=None, max_length=256)
    chart_config: Optional[ChartConfig] = None
    chart_seq: Optional[int] = None
    regenerate: bool = Field(default=True, description="配置变更即重绘")


# ---------------------------------------------------------------- Q 合规检查
class ComplianceCheckRequestP1(BaseModel):
    """Q1 执行合规检查并持久化（content/signature/archive）。

    ``task_id`` 可省略：content/signature 从 ``report_id`` 回溯任务；``archive``
    检查必须能解析到任务（显式传入或由报告回溯），否则 40001。
    """

    report_id: Optional[str] = Field(default=None, description="content/signature 必填其一")
    task_id: Optional[str] = Field(default=None, description="检测任务 ID（archive 主体；缺省由报告回溯）")
    check_types: List[str] = Field(min_length=1)

    @field_validator("check_types")
    @classmethod
    def _check_types(cls, value: List[str]) -> List[str]:
        allowed = set(ComplianceCheckType.values())
        unknown = set(value) - allowed
        if unknown:
            raise ValueError(f"不支持的检查类型：{sorted(unknown)}")
        return value

    @model_validator(mode="after")
    def _check_target(self) -> "ComplianceCheckRequestP1":
        if "archive" not in self.check_types and not self.report_id:
            raise ValueError("content/signature 检查必须提供 report_id")
        return self


class ArchiveChecklistItemCreate(BaseModel):
    """Q5/Q6 清单项新增/更新。"""

    item_name: str = Field(min_length=1, max_length=256)
    clause_no: Optional[str] = Field(default=None, max_length=32)
    is_required: bool = True
    sort_no: int = 0
    match_type: str = Field(default=ArchiveMatchType.MANUAL.value)
    match_rule: Optional[Dict[str, Any]] = None
    is_active: bool = True

    @field_validator("match_type")
    @classmethod
    def _check_match_type(cls, value: str) -> str:
        if value not in ArchiveMatchType.values():
            raise ValueError(f"match_type 必须为 {ArchiveMatchType.values()} 之一")
        return value


class ComplianceReportRequest(BaseModel):
    """Q8 生成合规检查报告（GC-04）。"""

    task_id: str
    check_ids: Optional[List[str]] = Field(default=None, description="缺省取该任务最近一次各类检查")
    report_title: Optional[str] = Field(default=None, max_length=256)
    file_format: str = Field(default="pdf", description="pdf / docx")

    @field_validator("file_format")
    @classmethod
    def _check_format(cls, value: str) -> str:
        if value not in ("pdf", "docx"):
            raise ValueError("file_format 仅支持 pdf/docx")
        return value


# ---------------------------------------------------------------- R 标注质量
class AnnotationSpecCheckRequest(BaseModel):
    """R1 标注规范检查 / 质量评分。"""

    check_type: str = Field(description="spec_check / quality_score")
    sample_size: Optional[int] = Field(default=None, ge=1, description="默认全量")

    @field_validator("check_type")
    @classmethod
    def _check_type(cls, value: str) -> str:
        if value not in ("spec_check", "quality_score"):
            raise ValueError("check_type 必须为 spec_check / quality_score")
        return value


class AnnotationConsistencyRequest(BaseModel):
    """R2 一致性验证。"""

    method: Optional[str] = Field(default=None, description="cohen_kappa / fleiss_kappa / cross_annotation")
    reference_annotation_ids: Optional[List[str]] = None
    sample_size: Optional[int] = Field(default=None, ge=1)

    @field_validator("method")
    @classmethod
    def _check_method(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        if value not in ("cohen_kappa", "fleiss_kappa", "cross_annotation"):
            raise ValueError("method 取值非法")
        return value


# ---------------------------------------------------------------- S 审核反馈
class FeedbackCreateRequest(BaseModel):
    """S1 提交审核反馈。"""

    feedback_type: str = Field(description="field_error / missing_content / ... / suggestion / other")
    error_field: Optional[str] = Field(default=None, max_length=128)
    error_severity: str = Field(default="error", max_length=16)
    original_value: Optional[Any] = None
    corrected_value: Optional[Any] = None
    error_tags: Optional[List[str]] = Field(default=None, max_length=20)
    feedback_comment: Optional[str] = Field(default=None, max_length=2000)
    optimization_suggestion: Optional[str] = Field(default=None, max_length=2000)

    @field_validator("feedback_type")
    @classmethod
    def _check_type(cls, value: str) -> str:
        if value not in FeedbackType.values():
            raise ValueError(f"feedback_type 必须为 {FeedbackType.values()} 之一")
        return value

    @field_validator("error_severity")
    @classmethod
    def _check_severity(cls, value: str) -> str:
        if value not in ("error", "warning", "info"):
            raise ValueError("error_severity 取值非法")
        return value


class FeedbackUpdateRequest(BaseModel):
    """S5 反馈闭环处理（applied / dismissed）。"""

    status: str = Field(description="applied / dismissed")
    handled_note: Optional[str] = Field(default=None, max_length=1000)

    @field_validator("status")
    @classmethod
    def _check_status(cls, value: str) -> str:
        if value not in (FeedbackStatus.APPLIED.value, FeedbackStatus.DISMISSED.value):
            raise ValueError("status 仅允许 applied / dismissed")
        return value


class OptimizationTaskCreateRequest(BaseModel):
    """S6 创建模型优化任务。"""

    title: str = Field(min_length=1, max_length=256)
    optimization_type: str = Field(description="feedback_analysis / dataset_export / prompt_tuning / retrain / ...")
    feedback_from: Optional[str] = Field(default=None, description="YYYY-MM-DD")
    feedback_to: Optional[str] = Field(default=None, description="YYYY-MM-DD")
    prompt_id: Optional[str] = Field(default=None, description="prompt_tuning 目标提示词")
    notes: Optional[str] = Field(default=None, max_length=2000)

    @field_validator("optimization_type")
    @classmethod
    def _check_type(cls, value: str) -> str:
        if value not in OptimizationType.values():
            raise ValueError(f"optimization_type 必须为 {OptimizationType.values()} 之一")
        return value


class TrainingDatasetExportRequest(BaseModel):
    """S12 训练数据集导出（JSONL，脱敏后）。

    契约 S12：``from*`` / ``to*`` 必填（反馈窗口，``YYYY-MM-DD`` 或 ISO8601）。
    ``from`` 为 Python 保留字，字段名用 ``from_`` 并以 alias ``from`` 接收
    （``populate_by_name=True`` 同时兼容 ``from_``），JSON 载荷与契约字段名完全一致。
    """

    model_config = ConfigDict(populate_by_name=True)

    sources: List[str] = Field(min_length=1, description="annotations / feedbacks / ai_results_corrections")
    from_: str = Field(
        alias="from", description="反馈窗口起始（YYYY-MM-DD 或 ISO8601，契约 S12 from*）"
    )
    to: str = Field(description="反馈窗口截止（契约 S12 to*）")
    include_annotator: bool = Field(default=False, description="含标注人信息（默认脱敏）")
    format: str = Field(default="jsonl")

    @field_validator("sources")
    @classmethod
    def _check_sources(cls, value: List[str]) -> List[str]:
        allowed = {"annotations", "feedbacks", "ai_results_corrections"}
        unknown = set(value) - allowed
        if unknown:
            raise ValueError(f"sources 取值非法：{sorted(unknown)}")
        return value

    @field_validator("format")
    @classmethod
    def _check_format(cls, value: str) -> str:
        if value != "jsonl":
            raise ValueError("当前仅支持 format=jsonl")
        return value


# ---------------------------------------------------------------- T 资质管理
class OrgCredentialCreateRequest(BaseModel):
    """T1 登记机构资质。"""

    org_name: str = Field(min_length=1, max_length=256)
    org_code: Optional[str] = Field(default=None, max_length=32, description="统一社会信用代码")
    qualification_no: Optional[str] = Field(default=None, max_length=64)
    qualification_level: Optional[str] = Field(default=None, max_length=16)
    business_scope: Optional[List[str]] = Field(default=None, max_length=20)
    issued_by: Optional[str] = Field(default=None, max_length=256)
    issue_date: Optional[str] = None
    expiry_date: Optional[str] = None
    legal_rep: Optional[str] = Field(default=None, max_length=64)
    cert_file_path: Optional[str] = Field(default=None, max_length=1024)
    remark: Optional[str] = Field(default=None, max_length=512)

    @field_validator("qualification_level")
    @classmethod
    def _check_level(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        if value not in ("grade_a", "grade_b", "grade_c", "other"):
            raise ValueError("qualification_level 取值非法")
        return value


class OrgCredentialUpdateRequest(OrgCredentialCreateRequest):
    """T4 更新机构资质（全部字段可选）。"""

    org_name: Optional[str] = Field(default=None, max_length=256)  # type: ignore[assignment]


class OrgVerifyRequest(BaseModel):
    """T6 机构资质核验（规则核验 + 人工确认）。"""

    credential_id: str
    check_items: Optional[List[str]] = None
    source: str = Field(default="manual", description="manual / external（P2 预留）")

    @field_validator("check_items")
    @classmethod
    def _check_items(cls, value: Optional[List[str]]) -> Optional[List[str]]:
        if value is None:
            return value
        allowed = {"qualification_valid", "scope_covered", "personnel_qualified", "no_record_suspension"}
        unknown = set(value) - allowed
        if unknown:
            raise ValueError(f"check_items 取值非法：{sorted(unknown)}")
        return value

    @field_validator("source")
    @classmethod
    def _check_source(cls, value: str) -> str:
        if value not in ("manual", "external"):
            raise ValueError("source 取值非法")
        return value


class PersonnelCredentialCreateRequest(BaseModel):
    """T7 新增人员资质（身份证号仅用于请求，服务端脱敏入库）。"""

    org_credential_id: Optional[str] = None
    person_name: str = Field(min_length=1, max_length=64)
    id_card_no: Optional[str] = Field(default=None, max_length=32, description="明文仅用于请求，不落库不入日志")
    person_type: str = Field(description="sampler / analyst / authorized_signer / ...")
    cert_name: Optional[str] = Field(default=None, max_length=128)
    cert_no: Optional[str] = Field(default=None, max_length=64)
    cert_level: Optional[str] = Field(default=None, max_length=64)
    specialty: Optional[str] = Field(default=None, max_length=128)
    issue_date: Optional[str] = None
    expiry_date: Optional[str] = None
    cert_file_path: Optional[str] = Field(default=None, max_length=1024)
    remark: Optional[str] = Field(default=None, max_length=512)

    @field_validator("person_type")
    @classmethod
    def _check_person_type(cls, value: str) -> str:
        if value not in PersonType.values():
            raise ValueError(f"person_type 必须为 {PersonType.values()} 之一")
        return value


class PersonnelCredentialUpdateRequest(PersonnelCredentialCreateRequest):
    """T10 更新人员资质（全部字段可选）。"""

    person_name: Optional[str] = Field(default=None, max_length=64)  # type: ignore[assignment]
    person_type: Optional[str] = None  # type: ignore[assignment]

    @field_validator("person_type")
    @classmethod
    def _check_person_type(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        if value not in PersonType.values():
            raise ValueError(f"person_type 必须为 {PersonType.values()} 之一")
        return value


class PersonnelVerifyRequest(BaseModel):
    """T12 人员资质核验。"""

    check_items: Optional[List[str]] = None
    source: str = Field(default="manual")

    @field_validator("check_items")
    @classmethod
    def _check_items(cls, value: Optional[List[str]]) -> Optional[List[str]]:
        if value is None:
            return value
        allowed = {"cert_valid", "cert_authentic", "scope_match"}
        unknown = set(value) - allowed
        if unknown:
            raise ValueError(f"check_items 取值非法：{sorted(unknown)}")
        return value


class ServiceRecordCreateRequest(BaseModel):
    """T13 登记技术服务记录。"""

    service_no: Optional[str] = Field(default=None, max_length=64, description="缺省自动生成 FW+yyyyMMdd+4 位流水")
    task_id: Optional[str] = None
    org_credential_id: Optional[str] = None
    service_type: str = Field(default="commission")
    client_name: str = Field(min_length=1, max_length=256)
    service_date: Optional[str] = None
    report_issued_at: Optional[str] = Field(default=None, description="报告签发时间（ISO8601），归档时限起算点")
    archive_location: Optional[str] = Field(default=None, max_length=256)
    materials_count: Optional[int] = Field(default=None, ge=0)
    remark: Optional[str] = Field(default=None, max_length=512)

    @field_validator("service_type")
    @classmethod
    def _check_type(cls, value: str) -> str:
        if value not in ("commission", "periodic", "evaluation", "other"):
            raise ValueError("service_type 取值非法")
        return value


class ServiceRecordUpdateRequest(ServiceRecordCreateRequest):
    """T16 更新服务记录（含归档登记；archive_status 仅允许 pending_archiving→archived）。"""

    client_name: Optional[str] = Field(default=None, max_length=256)  # type: ignore[assignment]
    service_type: Optional[str] = None  # type: ignore[assignment]
    archive_status: Optional[str] = None
    archived_at: Optional[str] = None

    @field_validator("service_type")
    @classmethod
    def _check_type(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        if value not in ("commission", "periodic", "evaluation", "other"):
            raise ValueError("service_type 取值非法")
        return value

    @field_validator("archive_status")
    @classmethod
    def _check_archive_status(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        if value not in ("pending_archiving", "archived", "overdue"):
            raise ValueError("archive_status 取值非法")
        return value
