from __future__ import annotations

import asyncio
import random
import time
from urllib.parse import urlparse

from app.core.config import get_settings
from app.core.errors import AppError


class DomainThrottle:
    """Polite per-domain pacing. Jitter spreads load; it is not anti-detection."""

    def __init__(self) -> None:
        self._last: dict[str, float] = {}
        self._blocked_until: dict[str, float] = {}
        self._counts: dict[str, int] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._lock = asyncio.Lock()

    def reset_budget(self) -> None:
        self._counts.clear()

    def _host(self, url: str) -> str:
        return (urlparse(url).hostname or "").lower()

    async def _lock_for(self, host: str) -> asyncio.Lock:
        async with self._lock:
            if host not in self._locks:
                self._locks[host] = asyncio.Lock()
            return self._locks[host]

    async def wait(self, url: str) -> None:
        settings = get_settings()
        host = self._host(url)
        if not host:
            return
        limit = max(1, int(settings.discovery_max_requests_per_domain or 30))
        lock = await self._lock_for(host)
        async with lock:
            self._counts[host] = self._counts.get(host, 0) + 1
            if self._counts[host] > limit:
                raise AppError(
                    f"Per-domain request budget reached for {host} ({limit}). Stopping politely."
                )
            now = time.monotonic()
            blocked = self._blocked_until.get(host, 0)
            if blocked > now:
                await asyncio.sleep(min(blocked - now, 60))
                now = time.monotonic()
            interval = max(0.0, float(settings.discovery_min_interval))
            jitter = max(0.0, float(settings.discovery_jitter))
            delay = max(0.0, self._last.get(host, 0) + interval - now)
            if jitter:
                delay += random.uniform(0, jitter)
            if delay:
                await asyncio.sleep(delay)
            self._last[host] = time.monotonic()

    def note_retry_after(self, url: str, seconds: float) -> None:
        host = self._host(url)
        if not host:
            return
        seconds = max(0.0, min(float(seconds), 3600))
        self._blocked_until[host] = time.monotonic() + seconds

    def blocked_for(self, url: str) -> float:
        host = self._host(url)
        return max(0.0, self._blocked_until.get(host, 0) - time.monotonic())


throttle = DomainThrottle()


def parse_retry_after(headers) -> float | None:
    value = headers.get("retry-after") if headers else None
    if not value:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
