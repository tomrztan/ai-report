# -*- coding: utf-8 -*-
"""通用响应模型：统一响应包与分页结构（契约 §1.2 / §1.3）。"""

from __future__ import annotations

from typing import Any, Generic, List, Optional, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class UnifiedResponse(BaseModel):
    """统一响应包 ``{code, message, data}``。"""

    code: int = Field(default=0, description="业务码，0 为成功")
    message: str = Field(default="success", description="提示信息")
    data: Any = Field(default=None, description="业务数据")


class PageData(BaseModel):
    """分页数据结构。"""

    items: List[Any] = Field(default_factory=list, description="当前页数据")
    page: int = Field(default=1, description="页码，从 1 开始")
    page_size: int = Field(default=20, description="每页条数")
    total: int = Field(default=0, description="总条数")
    total_pages: int = Field(default=0, description="总页数")


class PageQuery(BaseModel):
    """分页与排序查询参数。"""

    page: int = Field(default=1, ge=1, description="页码")
    page_size: int = Field(default=20, ge=1, le=100, description="每页条数（最大 100）")
    order_by: str = Field(default="created_at", description="排序字段")
    order: str = Field(default="desc", pattern="^(asc|desc)$", description="排序方向")


class BatchLimitInfo(BaseModel):
    """批量限制说明（40002 错误返回体）。"""

    limit: int = Field(description="允许上限")
    actual: int = Field(description="实际数量")
    message: str = Field(description="拒绝原因")
