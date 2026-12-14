# -*- coding: utf-8 -*-
"""数据库数据清空 + 初始化脚本（数据重置，不动表结构）。

功能：
1. 清空全部业务表数据（表结构保留，由 ORM metadata 动态取表名，不硬编码）；
2. 重新执行种子数据初始化（``seeds.runner.seed_all``：GBZ 331 内置模板、C.1~C.11/D.1
   占位原表模板、默认提示词、AgentTeam、职业接触限值、归档清单、模板 v1 快照、
   提示词基线版本、语义坐标系种子——全部幂等，空库即全新初始化）。

安全红线（对齐项目裁定「PG 多系统共库，禁读写其他系统库」）：
- 目标库从 ``app.config.get_settings().database_url`` 读取（``backend/.env``），
  脚本自身不接受 ``--dsn`` 覆盖，避免误连；
- PostgreSQL 库名必须在白名单 ``ai_report`` / ``ai_report_test`` 内，否则直接拒绝执行；
- 交互确认展示目标库与表清单，``--yes`` 才跳过。

用法（工作目录 ``backend/``）::

    python scripts/reset_database.py             # 交互确认后 清空 + 种子初始化
    python scripts/reset_database.py --yes       # 跳过确认（CI/自动化）
    python scripts/reset_database.py --no-seed   # 仅清空，不灌种子数据
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from urllib.parse import urlsplit

# 保证从任意工作目录运行均可导入 app 包（backend 根目录入 sys.path）
_BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND_ROOT not in sys.path:
    sys.path.insert(0, _BACKEND_ROOT)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.sql.util import sort_tables  # noqa: E402

from app.config import get_settings  # noqa: E402

#: PostgreSQL 允许清空的库名白名单（多系统共库服务器上的防呆；sqlite 不受限）
PG_DATABASE_WHITELIST = {"ai_report", "ai_report_test"}


def describe_target(database_url: str) -> str:
    """脱敏展示目标库（密码替换为 ***）。"""
    parts = urlsplit(database_url)
    if parts.scheme.startswith("sqlite"):
        return f"sqlite: {parts.path or database_url}"
    host = parts.hostname or "?"
    port = f":{parts.port}" if parts.port else ""
    return f"{parts.scheme}://{parts.username or '?'}:***@{host}{port}/{parts.path.lstrip('/')}"


def guard_target(database_url: str) -> None:
    """PG 库名白名单防呆：非白名单库直接拒绝（防误清其他系统库）。"""
    parts = urlsplit(database_url)
    if not parts.scheme.startswith("postgresql"):
        return
    dbname = parts.path.lstrip("/").split("?", 1)[0]
    if dbname not in PG_DATABASE_WHITELIST:
        raise SystemExit(
            f"[拒绝执行] 目标库 「{dbname}」 不在白名单 {sorted(PG_DATABASE_WHITELIST)} 内。\n"
            "本服务器为多系统共库（ohs_report / factory_erp / finance 等），仅允许清空 "
            "ai_report / ai_report_test。请检查 backend/.env 的 DATABASE_URL。"
        )


def _collect_tables() -> list[str]:
    """按 FK 依赖拓扑序取全部业务表名（ORM metadata 单一来源，不硬编码）。"""
    from app.models import Base  # noqa: PLC0415 —— 延迟导入避免未初始化告警

    return [table.name for table in sort_tables(Base.metadata.tables.values())]


async def clear_data() -> int:
    """清空全部业务表数据。返回清空的表数量。

    先执行幂等建表（``init_database``，空库即可直接完成初始化），再清数据：
    - PostgreSQL：单条 ``TRUNCATE ... CASCADE``（级联处理 FK，速度最快）；
    - SQLite：按拓扑序逆序逐表 ``DELETE FROM``（sqlite 无 TRUNCATE）。
    """
    from app.db import get_session_factory, init_database  # noqa: PLC0415

    await init_database()
    tables = _collect_tables()
    parts = urlsplit(get_settings().database_url)
    is_pg = parts.scheme.startswith("postgresql")
    factory = get_session_factory()
    async with factory() as session:
        if is_pg:
            quoted = ", ".join(f'"{name}"' for name in tables)
            await session.execute(text(f"TRUNCATE TABLE {quoted} CASCADE"))
        else:
            for name in reversed(tables):
                await session.execute(text(f'DELETE FROM "{name}"'))
        await session.commit()
    return len(tables)


async def seed_baseline() -> dict[str, object]:
    """重新灌入基线种子数据（复用 seeds.runner，幂等）。"""
    from seeds.runner import ensure_seed_team, seed_all  # noqa: PLC0415

    result: dict[str, object] = dict(await seed_all())
    from app.db import get_session_factory  # noqa: PLC0415

    factory = get_session_factory()
    async with factory() as session:
        await ensure_seed_team(session)
        await session.commit()
    return result


async def main_async(args: argparse.Namespace) -> None:
    settings = get_settings()
    target = describe_target(settings.database_url)
    tables = _collect_tables()

    print("=" * 64)
    print("数据库数据重置（清空 + 初始化）")
    print(f"目标库：{target}")
    print(f"涉及表（{len(tables)} 张，仅清数据不动结构）：")
    for index in range(0, len(tables), 6):
        print("  " + ", ".join(tables[index:index + 6]))
    if args.no_seed:
        print("初始化：--no-seed，仅清空不灌种子数据")
    else:
        print("初始化：清空后重灌基线种子数据（内置模板/提示词/限值/归档清单/语义坐标系等）")
    print("=" * 64)

    if not args.yes:
        answer = input("确认清空上述全部表数据？该操作不可恢复（输入 yes 继续）：").strip().lower()
        if answer != "yes":
            print("已取消。")
            return

    cleared = await clear_data()
    print(f"[1/2] 已清空 {cleared} 张表。")
    if not args.no_seed:
        result = await seed_baseline()
        print("[2/2] 种子数据初始化完成：")
        for key, value in result.items():
            print(f"      {key}: {value}")
    else:
        print("[2/2] 跳过种子数据（--no-seed）。")
    print("完成。")


def main() -> None:
    # Windows 控制台默认 GBK：中文输出统一强制 UTF-8，避免乱码
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="清空数据库数据并重新初始化（不动表结构）")
    parser.add_argument("--yes", action="store_true", help="跳过交互确认（自动化场景）")
    parser.add_argument("--no-seed", action="store_true", help="仅清空数据，不灌种子数据")
    args = parser.parse_args()

    settings = get_settings()
    guard_target(settings.database_url)
    asyncio.run(main_async(args))


if __name__ == "__main__":
    main()
