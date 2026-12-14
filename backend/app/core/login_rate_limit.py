"""登录限流（MT-B2 G3）：IP + 用户名 维度的失败计数与锁定（进程内存实现）。

策略（默认配置，均可经环境变量覆盖）：
- 同一 ``(client_ip, username)`` 在 :data:`~app.config.Settings.login_rate_limit_window_seconds`
  秒窗口内连续失败达 ``login_rate_limit_max_failures`` 次 → 锁定一个窗口期
  （锁定自第 N 次失败起算，至第 N 次失败时间戳 + 窗口秒数）；
- 锁定期内 ``check`` 直接拒绝（不再消耗 PBKDF2 认证计算，兼防暴力破解与 DoS）；
- 成功登录调用 :meth:`LoginRateLimiter.clear` 清零该键计数；
- ``/metrics`` 暴露 ``login_failures_total`` 失败计数（见 :mod:`app.core.metrics`）。

实现说明：进程内存实现（threading.Lock + 时间戳滑窗），单实例部署够用；
SaaS 多实例演进项为 Redis 集中计数器（INCR + EXPIRE，接口形态不变）——
迁移时仅需替换本模块内部存储，调用方（auth 路由）无感。
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from app.config import get_settings
from app.core.metrics import registry
from app.utils.logging import get_logger

logger = get_logger(__name__)

#: 失败键数全局上限（MT-B2 G-08）：散布式攻击（海量不同 (ip, username) 组合各失败
#: 一两次，单键剪枝永远触发不了）时防内存无界增长；超限全表剪枝。
GLOBAL_MAX_FAILURE_KEYS = 10_000


@dataclass(frozen=True)
class RateLimitState:
    """限流判定结果。

    Attributes:
        locked: 是否处于锁定期（True 时登录端点直接 401/429 拒绝）。
        remaining_seconds: 锁定剩余秒数（未锁定时为 0）。
        failures: 当前窗口内的失败次数（供日志与观测）。
    """

    locked: bool
    remaining_seconds: int = 0
    failures: int = 0


class LoginRateLimiter:
    """IP + 用户名 失败计数限流器（线程安全；进程内存实现）。

    键归一：用户名 ``strip().lower()``（大小写不敏感），IP 原样（取自
    ``request.client.host``，反代部署经 X-Forwarded-For 的取舍由调用方裁定）。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # 键 → 窗口内失败时间戳列表（升序；滑窗剪枝在每次读写时执行）
        self._failures: dict[tuple[str, str], list[float]] = {}
        # 键数全局上限（实例属性，测试可注入小值；MT-B2 G-08）
        self.max_failure_keys: int = GLOBAL_MAX_FAILURE_KEYS

    # ---------------------------------------------------------------- 对外判定
    def check(self, client_ip: str, username: str) -> RateLimitState:
        """判定该 (ip, username) 是否处于锁定期（不产生任何状态变更）。"""
        settings = get_settings()
        key = _normalize_key(client_ip, username)
        now = time.monotonic()
        window = float(settings.login_rate_limit_window_seconds)
        max_failures = settings.login_rate_limit_max_failures
        with self._lock:
            stamps = self._prune(key, now, window)
            if len(stamps) >= max_failures:
                remaining = int(stamps[0] + window - now) + 1
                return RateLimitState(locked=True, remaining_seconds=max(remaining, 1), failures=len(stamps))
            return RateLimitState(locked=False, failures=len(stamps))

    def record_failure(self, client_ip: str, username: str) -> RateLimitState:
        """记录一次登录失败并返回最新判定（达到阈值即进入锁定期）。

        同时累加 ``login_failures_total{result,}`` 指标（/metrics 失败计数口径）。
        """
        settings = get_settings()
        key = _normalize_key(client_ip, username)
        now = time.monotonic()
        window = float(settings.login_rate_limit_window_seconds)
        max_failures = settings.login_rate_limit_max_failures
        with self._lock:
            stamps = self._prune(key, now, window)
            stamps.append(now)
            self._failures[key] = stamps  # 剪枝空路径不回写，必须显式存回（首次失败即丢失的修复）
            if len(self._failures) > self.max_failure_keys:
                # MT-B2 G-08：键数超上限 → 全表剪枝（清掉窗口外/空键），防御散布式
                # 攻击下的内存无界增长；正常单键攻击不会触及（单键剪枝先行）
                self._prune_all(now, window)
                if len(self._failures) > self.max_failure_keys:
                    logger.warning(
                        "login_rate_limit_key_cap_exceeded | keys=%d | cap=%d",
                        len(self._failures), self.max_failure_keys,
                    )
            locked = len(stamps) >= max_failures
        registry.inc("login_failures_total", {"result": "failure"})
        if locked:
            logger.warning(
                "login_rate_limit_locked | ip=%s | username=%s | failures=%d | window_s=%d",
                client_ip, username, len(stamps), settings.login_rate_limit_window_seconds,
            )
        else:
            logger.info(
                "login_rate_limit_failure | ip=%s | username=%s | failures=%d/%d",
                client_ip, username, len(stamps), max_failures,
            )
        return self.check(client_ip, username)

    def clear(self, client_ip: str, username: str) -> None:
        """登录成功后清零该键计数（G3：成功清零）。"""
        key = _normalize_key(client_ip, username)
        with self._lock:
            self._failures.pop(key, None)

    def active_failure_count(self) -> int:
        """当前窗口内的失败键次总数（运维观测/测试断言用）。"""
        now = time.monotonic()
        window = float(get_settings().login_rate_limit_window_seconds)
        with self._lock:
            total = 0
            for key in list(self._failures):
                total += len(self._prune(key, now, window))
            return total

    def reset_all(self) -> None:
        """清空全部计数（测试隔离用；生产禁用）。"""
        with self._lock:
            self._failures.clear()

    # ---------------------------------------------------------------- 内部
    def _prune(self, key: tuple[str, str], now: float, window: float) -> list[float]:
        """剪枝并返回该键窗口内的时间戳列表（调用方必须已持有 ``self._lock``）。"""
        stamps = [ts for ts in self._failures.get(key, []) if now - ts < window]
        if stamps:
            self._failures[key] = stamps
        else:
            self._failures.pop(key, None)
        return stamps

    def _prune_all(self, now: float, window: float) -> None:
        """全表剪枝（G-08 键数超限时触发；调用方必须已持有 ``self._lock``）。"""
        for stale_key in list(self._failures):
            self._prune(stale_key, now, window)


def _normalize_key(client_ip: str, username: str) -> tuple[str, str]:
    """限流键归一（用户名大小写不敏感；空 IP 归 "unknown"）。"""
    return (client_ip or "unknown", (username or "").strip().lower())


#: 模块级单例（auth 路由与 /metrics 共享同一实例）
login_rate_limiter = LoginRateLimiter()
