# -*- coding: utf-8 -*-
"""内置轻量定时任务（DR-02 标准更新追踪 / 日志保留策略清理 / SP-03 服务记录逾期扫描）。

说明：P0 使用 asyncio 周期任务（间隔 ``STANDARD_CHECK_INTERVAL_SECONDS``，0 = 不启用），
避免引入 APScheduler 依赖；``SYNC_SCHEDULE`` 的 cron 表达式由外部调度器（crontab /
Docker Compose 定时调用 ``POST /api/standards/updates/run`` 或脚本）触发时同样可用。
P1 新增 SP-03 每日逾期扫描（``ARCHIVE_SCAN_INTERVAL_SECONDS``，默认 86400 秒）。
"""

from __future__ import annotations

import asyncio
from typing import Optional

from app.utils.logging import get_logger

logger = get_logger(__name__)

_task: Optional[asyncio.Task] = None
_overdue_task: Optional[asyncio.Task] = None


async def _standard_update_loop() -> None:
    """周期执行标准更新检查与日志清理。"""
    from app.config import get_settings
    from app.db import get_session_factory
    from app.services.llm_log_service import purge_expired_logs
    from app.services.standard_service import check_updates

    settings = get_settings()
    interval = max(settings.standard_check_interval_seconds, 60)
    while True:
        try:
            await asyncio.sleep(interval)
            factory = get_session_factory()
            async with factory() as session:
                await check_updates(session)
                await session.commit()
            await purge_expired_logs()
        except asyncio.CancelledError:
            logger.info("scheduler_stopped")
            raise
        except Exception as exc:  # noqa: BLE001 - 定时任务失败只告警
            logger.error("scheduler_tick_failed | error=%s", exc)


async def _service_record_overdue_loop() -> None:
    """SP-03 每日逾期扫描：pending_archiving 且已过 archive_deadline → overdue。"""
    from app.core.tenant import tenant_system_scope
    from app.db import get_session_factory
    from app.services.service_record_service import update_overdue_records

    from app.config import get_settings

    settings = get_settings()
    interval = max(settings.archive_scan_interval_seconds, 300)
    # 启动后延迟 5 分钟再首轮扫描，避免与启动期种子/迁移争抢连接
    await asyncio.sleep(300)
    while True:
        try:
            factory = get_session_factory()
            async with factory() as session:
                # MT-B2 G-13：调度器属平台内部任务，声明系统作用域豁免租户过滤，
                # 逾期扫描才能覆盖全部租户的 pending 记录（update_overdue_records
                # 本身按请求上下文严格租户过滤，auth-off 行为不变）。
                with tenant_system_scope():
                    result = await update_overdue_records(session)
                await session.commit()
            logger.info(
                "overdue_scan_done | scanned=%d | marked=%d", result["scanned"], result["marked"]
            )
        except asyncio.CancelledError:
            logger.info("overdue_scan_stopped")
            raise
        except Exception as exc:  # noqa: BLE001 - 定时任务失败只告警
            logger.error("overdue_scan_failed | error=%s", exc)
        await asyncio.sleep(interval)


def start_scheduler() -> None:
    """启动内置定时任务（应用启动时调用）。"""
    global _task, _overdue_task
    if _task is None or _task.done():
        _task = asyncio.create_task(_standard_update_loop())
    if _overdue_task is None or _overdue_task.done():
        _overdue_task = asyncio.create_task(_service_record_overdue_loop())
    logger.info("scheduler_started")


def stop_scheduler() -> None:
    """停止定时任务。"""
    global _task, _overdue_task
    if _task is not None:
        _task.cancel()
        _task = None
    if _overdue_task is not None:
        _overdue_task.cancel()
        _overdue_task = None
