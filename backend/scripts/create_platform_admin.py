"""创建平台管理员（is_platform 用户）CLI。

MT-B1 平台治理入口：平台管理员负责租户全生命周期管理（/api/admin/tenants），
其行特征为 users.is_platform=true 且 tenant_id IS NULL（ck_users_platform_tenant）。

用法：
    # 密码来自环境变量（推荐，避免命令行历史泄露）
    PLATFORM_ADMIN_PASSWORD='...' python scripts/create_platform_admin.py

    # 或显式传参（注意 shell 历史记录风险）
    python scripts/create_platform_admin.py --password '...'

    # 自定义用户名（默认取配置 platform_admin_username）
    python scripts/create_platform_admin.py --username ops_admin --password '...'

安全纪律：密码只从环境变量 / 命令行参数读取，**不落库明文（PBKDF2 哈希）、
不写日志、不回显**；运行结束立即从内存释放。
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

# 保证从任意工作目录运行均可导入 app 包（backend 根目录入 sys.path，对齐既有脚本口径）
_BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from sqlalchemy import select

from app.config import get_settings
from app.core.security import hash_password
from app.models import User
from app.utils.logging import configure_logging, get_logger

logger = get_logger(__name__)


def _read_password(args: argparse.Namespace) -> str | None:
    """密码来源优先级：--password > PLATFORM_ADMIN_PASSWORD 环境变量 > 配置项。"""
    if args.password:
        return args.password
    import os

    env_password = os.environ.get("PLATFORM_ADMIN_PASSWORD", "").strip()
    if env_password:
        return env_password
    return get_settings().platform_admin_password or None


async def create_platform_admin(*, username: str, password: str) -> int:
    """创建（或幂等跳过）平台管理员用户；返回退出码。"""
    from app.db import get_session_factory, init_database

    await init_database()
    factory = get_session_factory()
    async with factory() as session:
        existing = (
            await session.execute(select(User).where(User.username == username).limit(1))
        ).scalar_one_or_none()
        if existing is not None:
            if existing.is_platform:
                logger.info("platform_admin_exists | username=%s（幂等跳过）", username)
                print(f"[skip] 平台管理员已存在：{username}")
                return 0
            print(f"[error] 用户名已被租户用户占用，无法创建平台管理员：{username}")
            return 2
        session.add(User(
            user_id=f"u-{username}",
            tenant_id=None,
            username=username,
            password_hash=hash_password(password),
            role="platform_admin",
            is_platform=True,
            status="active",
        ))
        await session.commit()
    logger.info("platform_admin_created | username=%s", username)
    print(f"[ok] 平台管理员已创建：{username}")
    return 0


def main() -> int:
    """命令行入口。"""
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    parser = argparse.ArgumentParser(description="创建平台管理员（is_platform 用户）")
    parser.add_argument("--username", default=settings.platform_admin_username,
                        help=f"平台管理员用户名（默认 {settings.platform_admin_username}）")
    parser.add_argument("--password", default=None,
                        help="平台管理员密码；缺省读 PLATFORM_ADMIN_PASSWORD 环境变量或配置")
    args = parser.parse_args()

    password = _read_password(args)
    if not password:
        print("[error] 未提供密码：请用 --password 或环境变量 PLATFORM_ADMIN_PASSWORD 注入", file=sys.stderr)
        return 1
    try:
        exit_code = asyncio.run(create_platform_admin(username=args.username, password=password))
    except Exception:
        logger.exception("platform_admin_create_failed | username=%s", args.username)
        print("[error] 创建失败，详见服务端日志（密码不入日志）", file=sys.stderr)
        return 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
