# -*- coding: utf-8 -*-
"""业务异常体系与统一响应封装（契约 §1.2）。

所有业务错误抛出 ``AppException`` 子类，由 FastAPI 异常处理器统一转换为
``{code, message, data}`` 响应包，禁止裸 except 与吞异常。
"""

from __future__ import annotations

from typing import Any, Optional

from app.constants import ERROR_CODE_TO_HTTP, ErrorCode, HTTPStatus


class AppException(Exception):
    """业务异常基类。

    Attributes:
        code: 业务错误码（见 constants.ErrorCode）。
        message: 面向调用方的中文错误描述。
        data: 附加错误数据（如校验错误明细）。
        http_status: HTTP 状态码，默认由错误码映射表决定。
        headers: 附加响应头（如 429 的 ``Retry-After``，SUG-15）；None 表示无附加头。
    """

    code: int = ErrorCode.INTERNAL_ERROR
    message: str = "内部错误"
    http_status: int = HTTPStatus.INTERNAL_ERROR

    def __init__(
        self,
        message: Optional[str] = None,
        *,
        code: Optional[int] = None,
        data: Optional[Any] = None,
        http_status: Optional[int] = None,
        headers: Optional[dict[str, str]] = None,
    ) -> None:
        self.message = message or self.message
        self.code = int(code) if code is not None else int(self.code)
        self.data = data
        self.http_status = int(http_status) if http_status is not None else int(
            ERROR_CODE_TO_HTTP.get(self.code, self.http_status)
        )
        self.headers: Optional[dict[str, str]] = dict(headers) if headers else None
        super().__init__(self.message)

    def to_response(self) -> dict[str, Any]:
        """转换为统一响应包结构。"""
        return {"code": self.code, "message": self.message, "data": self.data}


class BadRequestError(AppException):
    """40001 参数错误。"""

    code = ErrorCode.BAD_REQUEST
    message = "参数错误"
    http_status = HTTPStatus.BAD_REQUEST


class BatchLimitExceededError(BadRequestError):
    """40002 超过批量限制（≤10 文件 / ≤20 模板 / ≤10 报告）。"""

    code = ErrorCode.BATCH_LIMIT_EXCEEDED
    message = "超过批量限制"
    http_status = HTTPStatus.BAD_REQUEST


class UnauthorizedError(AppException):
    """40101 未认证。"""

    code = ErrorCode.UNAUTHORIZED
    message = "未认证或凭证已过期"
    http_status = HTTPStatus.UNAUTHORIZED


class ForbiddenError(AppException):
    """40301 无权限。"""

    code = ErrorCode.FORBIDDEN
    message = "无权限访问该资源"
    http_status = HTTPStatus.FORBIDDEN


class NotFoundError(AppException):
    """40401 资源不存在。"""

    code = ErrorCode.NOT_FOUND
    message = "资源不存在"
    http_status = HTTPStatus.NOT_FOUND


class ConflictError(AppException):
    """40901 状态冲突。"""

    code = ErrorCode.CONFLICT
    message = "状态冲突"
    http_status = HTTPStatus.CONFLICT


class ValidationFailedError(AppException):
    """42201 校验失败（填充结果与模板 Schema 不一致等）。"""

    code = ErrorCode.VALIDATION_FAILED
    message = "校验失败"
    http_status = HTTPStatus.UNPROCESSABLE


class RateLimitedError(AppException):
    """42901 触发限流。"""

    code = ErrorCode.RATE_LIMITED
    message = "触发限流，请稍后重试"
    http_status = HTTPStatus.TOO_MANY_REQUESTS


class InternalError(AppException):
    """50001 内部错误。"""

    code = ErrorCode.INTERNAL_ERROR
    message = "内部错误"


class LLMUnavailableError(AppException):
    """50002 LLM 不可用（GLM 失败且 Ollama fallback 亦失败）。"""

    code = ErrorCode.LLM_UNAVAILABLE
    message = "LLM 服务不可用"
    http_status = HTTPStatus.SERVICE_UNAVAILABLE


class MaterialParseError(AppException):
    """50003 资料解析失败。"""

    code = ErrorCode.MATERIAL_PARSE_FAILED
    message = "资料解析失败"
    http_status = HTTPStatus.INTERNAL_ERROR


class VectorStoreUnavailableError(AppException):
    """50301 向量库不可用。"""

    code = ErrorCode.VECTOR_DB_UNAVAILABLE
    message = "向量库不可用"
    http_status = HTTPStatus.SERVICE_UNAVAILABLE


class ExportUnavailableError(AppException):
    """50302 导出依赖缺失（RO-02 docx/xlsx 渲染依赖未安装时的显式降级码）。

    契约 §3.2 RO-02：导入失败时返回降级码并给出缺失依赖说明，不允许 500 或静默失败。
    """

    code = ErrorCode.EXPORT_UNAVAILABLE
    message = "导出依赖缺失"
    http_status = HTTPStatus.SERVICE_UNAVAILABLE


class ChartDataInvalidError(AppException):
    """42202 图表数据源不足或类型不支持（RO-03）。"""

    code = ErrorCode.CHART_DATA_INVALID
    message = "图表数据源不足或类型不支持"
    http_status = HTTPStatus.UNPROCESSABLE


class ArchiveChecklistEmptyError(AppException):
    """42203 归档检查清单未配置（GC-03）。"""

    code = ErrorCode.ARCHIVE_CHECKLIST_EMPTY
    message = "归档检查清单未配置"
    http_status = HTTPStatus.UNPROCESSABLE


class CredentialVerifyFailedError(AppException):
    """40903 资质未通过核验或已过期（SP-01/SP-03 阻断场景）。"""

    code = ErrorCode.CREDENTIAL_VERIFY_FAILED
    message = "资质未通过核验或已过期"
    http_status = HTTPStatus.CONFLICT
