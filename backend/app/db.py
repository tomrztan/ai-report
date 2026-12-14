# -*- coding: utf-8 -*-
"""数据库引擎与会话管理（SQLAlchemy 2.x async 风格）。

- 生产：PostgreSQL（asyncpg），JSON 字段编译为 JSONB（见 models/base.py 的 JSONType）；
- 开发 / 集成测试：sqlite（aiosqlite），符合 CLAUDE.md 关键决策记录；
- ``init_database()`` 在开发模式下以 ``Base.metadata.create_all`` 建表，
  生产环境以 Alembic 迁移为准（backend/sql/schema.sql 为权威 DDL 基线）。
"""

from __future__ import annotations

from typing import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.utils.logging import get_logger

logger = get_logger(__name__)

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def build_engine_kwargs(*, is_sqlite: bool, db_echo: bool,
                        command_timeout: int, pool_recycle: int) -> dict[str, object]:
    """按方言构造 create_async_engine 参数（纯函数，便于单测锁定防护配置）。

    公网 PG 链路：闲置连接会被中间网络设备静默丢弃（无 RST，pre_ping 拦不住），
    请求曾在死连接上永久挂起（15 分钟才被 TCP 层放弃，事务僵尸）。
    - ``command_timeout`` 让单条 SQL 等待有界（超时快速报错→error 帧，不再永久挂起）；
    - ``pool_recycle`` 主动重建旧连接，赶在防火墙/NAT 空闲回收之前。
    """
    kwargs: dict[str, object] = {"echo": db_echo}
    if is_sqlite:
        kwargs["poolclass"] = NullPool  # aiosqlite 文件库跨连接共享，避免锁竞争
        # sqlite 写锁默认仅等待 5s：批量报告（≤10 份并发后台生成）等场景下，
        # 浏览器渲染拉长任务间隔，短暂写竞争易升级为 database is locked；
        # 放宽等待到 30s（仅影响 sqlite，生产 PG 连接参数不受影响）
        kwargs["connect_args"] = {"timeout": 30}
    else:
        kwargs["pool_size"] = 10
        kwargs["max_overflow"] = 20
        kwargs["pool_pre_ping"] = True
        kwargs["pool_recycle"] = pool_recycle
        kwargs["connect_args"] = {
            "timeout": 15,  # 建连（TCP+认证）超时
            "command_timeout": command_timeout,
        }
    return kwargs


def get_engine() -> AsyncEngine:
    """获取（惰性创建的）全局异步引擎。"""
    global _engine, _session_factory
    if _engine is None:
        settings = get_settings()
        url = settings.database_url
        kwargs = build_engine_kwargs(
            is_sqlite=url.startswith("sqlite"),
            db_echo=settings.db_echo,
            command_timeout=settings.db_command_timeout_seconds,
            pool_recycle=settings.db_pool_recycle_seconds,
        )
        _engine = create_async_engine(url, **kwargs)
        _session_factory = async_sessionmaker(_engine, expire_on_commit=False, autoflush=False)
        logger.info("database_engine_created | dialect=%s", _engine.dialect.name)
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """获取会话工厂（后台任务需自建会话时使用）。"""
    get_engine()
    assert _session_factory is not None
    return _session_factory


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI 依赖：每请求一个会话，异常时回滚。"""
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


async def init_database() -> None:
    """开发模式建表（create_all）；生产请使用 Alembic。"""
    from app.models import Base  # 局部导入避免循环依赖

    engine = get_engine()
    if engine.dialect.name == "sqlite":
        # sqlite 集成测试需显式开启外键约束（schema.sql 附录 A）
        from sqlalchemy import event

        @event.listens_for(engine.sync_engine, "connect")
        def _enable_sqlite_fk(dbapi_connection, connection_record) -> None:  # noqa: ANN001
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("database_schema_ready | dialect=%s", engine.dialect.name)


async def check_database() -> bool:
    """健康检查：执行 SELECT 1 验证数据库连通性。"""
    from sqlalchemy import text

    try:
        engine = get_engine()
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except Exception as exc:  # noqa: BLE001 - 健康检查需吞掉具体异常并降级上报
        logger.warning("database_check_failed | error=%s", exc)
        return False


async def dispose_engine() -> None:
    """应用关闭时释放连接池。"""
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
        _engine = None
        _session_factory = None
        logger.info("database_engine_disposed")
