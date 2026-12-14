# -*- coding: utf-8 -*-
"""ORM 基础：Declarative Base、JSON 类型、公共混入。

与 ``backend/sql/schema.sql`` 的对应关系：
- JSONB → ``JSONType``（PostgreSQL 编译为 JSONB，sqlite 编译为 JSON 文本，见 schema.sql 附录 A.1）；
- BIGINT IDENTITY → ``pk_type``（PG 为 BIGINT 自增，sqlite 退化为 INTEGER PRIMARY KEY，见 README 偏差说明）；
- TIMESTAMPTZ → ``DateTime(timezone=True)``，默认值与更新由 ``TimestampMixin`` 维护（schema.sql 头部约定不建触发器）；
- CHECK / UNIQUE / INDEX / FK 名称与 schema.sql 完全一致，保证生产 DDL 可对照。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Index, Integer, JSON, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# JSONB（PostgreSQL）/ JSON（sqlite）统一类型
JSONType = JSON().with_variant(JSONB(none_as_null=False), "postgresql")

# 主键类型：PG 为 BIGINT，sqlite 为 INTEGER（sqlite 不支持 IDENTITY 列语法）
pk_type = BigInteger().with_variant(Integer(), "sqlite")


class Base(DeclarativeBase):
    """全项目 ORM 基类。"""

    type_annotation_map = {dict[str, Any]: JSONType}


class IdMixin:
    """代理主键 ``id``（仅用于库内关联，对外一律使用 *_id 业务唯一键）。"""

    id: Mapped[int] = mapped_column(pk_type, primary_key=True, autoincrement=True)


class TimestampMixin:
    """created_at / updated_at（updated_at 由 ORM onupdate 维护）。"""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


def check_constraint(name: str, expression: str) -> CheckConstraint:
    """构造与 schema.sql 同名的 CHECK 约束。"""
    return CheckConstraint(expression, name=name)


def index(name: str, *columns: Any) -> Index:
    """构造与 schema.sql 同名的索引。"""
    return Index(name, *columns)


def json_default(value: str = "{}") -> Any:
    """JSON 列的 SQL 端默认值。

    使用字符串字面量（如 ``'{}'``）：PostgreSQL 会隐式转换为 jsonb，
    sqlite 直接存储文本，两端兼容，无需方言分支。
    """
    return text(f"'{value}'")
