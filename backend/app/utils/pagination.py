# -*- coding: utf-8 -*-
"""分页工具（强制约束：列表分页 page/page_size/total）。

契约 §1.3：请求 page（默认 1）、page_size（默认 20，最大 100）；
响应 data = {items, page, page_size, total, total_pages}。
"""

from __future__ import annotations

import math
from typing import Any, Sequence

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings


def normalize_page(page: int, page_size: int) -> tuple[int, int]:
    """规范化分页参数：page>=1，1<=page_size<=max_page_size。"""
    settings = get_settings()
    page = max(1, int(page or 1))
    page_size = int(page_size or 20)
    page_size = max(1, min(page_size, settings.max_page_size))
    return page, page_size


def build_page_data(items: Sequence[Any], page: int, page_size: int, total: int) -> dict[str, Any]:
    """构造契约规定的分页响应 data 结构。"""
    return {
        "items": list(items),
        "page": page,
        "page_size": page_size,
        "total": total,
        "total_pages": int(math.ceil(total / page_size)) if page_size else 0,
    }


async def paginate(
    session: AsyncSession,
    stmt: Select,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[Any], int]:
    """执行分页查询，返回 (记录列表, 总数)。

    使用 count(*) 子查询避免加载全量数据；调用方自行 selectinload 防 N+1。
    """
    page, page_size = normalize_page(page, page_size)
    total_result = await session.execute(select(func.count()).select_from(stmt.order_by(None).subquery()))
    total = int(total_result.scalar_one())
    rows = await session.execute(stmt.limit(page_size).offset((page - 1) * page_size))
    return list(rows.scalars().unique().all()), total
