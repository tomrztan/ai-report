# -*- coding: utf-8 -*-
"""工作日计算工具（SP-03 归档时限）。

规则（契约 T13 / 需求 v6.0 §6.10）：
- ``archive_deadline = report_issued_at + ARCHIVE_WORKDAY_LIMIT（默认 20）个工作日``；
- 周六 / 周日不计入工作日；
- 节假日通过配置 ``HOLIDAYS``（逗号分隔 ``YYYY-MM-DD``）人工维护——**P1 不内置法定节假日表**，
  法定节假日以国务院年度通知为准，需运维按年更新配置（此处注释即为说明，不做自动获取）。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Iterable, Optional

from app.config import get_settings


def parse_holidays(holidays: Optional[Iterable[str]] = None) -> set[date]:
    """解析节假日配置为日期集合（非法项忽略，解析失败不影响业务）。"""
    settings = get_settings()
    raw = list(holidays) if holidays is not None else settings.holiday_dates
    result: set[date] = set()
    for item in raw:
        text = str(item).strip()[:10]
        if not text:
            continue
        try:
            result.add(datetime.strptime(text, "%Y-%m-%d").date())
        except ValueError:
            continue
    return result


def is_workday(day: date, holidays: Optional[set[date]] = None) -> bool:
    """判断某日是否为工作日（周一~周五 且 不在节假日配置内）。"""
    if holidays and day in holidays:
        return False
    return day.weekday() < 5  # 0=Monday


def add_workdays(start: date, workdays: int, holidays: Optional[set[date]] = None) -> date:
    """从 ``start`` 起加 ``workdays`` 个工作日，返回截止日期。

    说明：起算日本身不计入（报告签发当日不算第 1 个工作日，与「签发后 20 个工作日」语义一致）。
    """
    if workdays <= 0:
        return start
    remaining = workdays
    current = start
    guard = 0
    while remaining > 0:
        current = current + timedelta(days=1)
        guard += 1
        if guard > 3650:  # 防御：配置异常（节假日覆盖全部日期）时兜底返回，避免死循环
            break
        if is_workday(current, holidays):
            remaining -= 1
    return current


def workdays_between(start: date, end: date, holidays: Optional[set[date]] = None) -> int:
    """统计 ``start``（含）到 ``end``（不含）之间的工作日数量（end < start 时为负数语义由调用方处理）。"""
    if end <= start:
        return 0
    holidays = holidays if holidays is not None else parse_holidays()
    count, current = 0, start
    while current < end:
        if is_workday(current, holidays):
            count += 1
        current = current + timedelta(days=1)
    return count


def overdue_days(deadline: Optional[date], finished: date, holidays: Optional[set[date]] = None) -> int:
    """超期天数快照：实际归档日晚于截止日的自然日天数（至少 1，未超期为 0）。"""
    if deadline is None or finished <= deadline:
        return 0
    return (finished - deadline).days
