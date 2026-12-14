"""P0 初始Schema：19 张表（与 backend/sql/schema.sql 对应）

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-08-30

说明：本迁移以 ORM 元数据自动生成（Base.metadata），字段、约束、索引名称与
backend/sql/schema.sql 一致；生产环境首次部署执行 ``alembic upgrade head``，
开发 / 测试环境可直接使用 ``Base.metadata.create_all``。
"""

from alembic import op

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 以 ORM 元数据建表（app.models 已与 schema.sql 严格对齐）
    from app.models import Base

    Base.metadata.create_all(bind=op.get_bind())


def downgrade() -> None:
    from app.models import Base

    Base.metadata.drop_all(bind=op.get_bind())
