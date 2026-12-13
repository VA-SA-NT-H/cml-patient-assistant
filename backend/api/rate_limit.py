"""In-process sliding-window rate limiter (no external dependencies).

State lives in this module, so limits are per-process. If the API is scaled
to multiple workers or replicas, enforce coarser limits at the gateway too.

Usage:
    from api.rate_limit import rate_limit

    @router.post("/thing")
    async def thing(request: Request, _rl=Depends(rate_limit(10, 60, "thing"))):
        ...
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from typing import Deque, Optional

from fastapi import HTTPException, Request

_lock = threading.Lock()
_buckets: dict[str, Deque[float]] = defaultdict(deque)


def client_key(request: Optional[Request], scope: str) -> str:
    """Identify the caller: first X-Forwarded-For hop (proxy-aware) else peer IP."""
    ip = "unknown"
    if request is not None:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            ip = forwarded.split(",")[0].strip()
        elif request.client and request.client.host:
            ip = request.client.host
    return f"{scope}:{ip}"


def check(key: str, limit: int, window_seconds: float) -> None:
    """Raise HTTP 429 when `key` has exceeded `limit` within the window."""
    now = time.monotonic()
    with _lock:
        queue = _buckets[key]
        while queue and now - queue[0] >= window_seconds:
            queue.popleft()
        if len(queue) >= limit:
            raise HTTPException(
                status_code=429,
                detail="Too many requests — please wait a moment and try again.",
            )
        queue.append(now)


def rate_limit(limit: int, window_seconds: float, scope: str):
    """FastAPI dependency factory.

    Example: ``_rl: None = Depends(rate_limit(10, 60.0, "upload"))``
    """

    def dependency(request: Request) -> None:
        check(client_key(request, scope), limit, window_seconds)

    return dependency


class ConnectionLimiter:
    """Per-WebSocket-connection throttle for inbound chat frames.

    Enforces both a minimum gap between messages and a max messages per
    window, so a single socket cannot drive unbounded LLM spend.
    """

    def __init__(
        self,
        max_per_window: int = 20,
        window_seconds: float = 60.0,
        min_interval_seconds: float = 1.5,
    ):
        self.max_per_window = max_per_window
        self.window_seconds = window_seconds
        self.min_interval_seconds = min_interval_seconds
        self._stamps: Deque[float] = deque()
        self._last: float = 0.0

    def allow(self) -> tuple[bool, float]:
        """Return (allowed, retry_after_seconds)."""
        now = time.monotonic()
        if now - self._last < self.min_interval_seconds:
            return False, self.min_interval_seconds - (now - self._last)
        while self._stamps and now - self._stamps[0] >= self.window_seconds:
            self._stamps.popleft()
        if len(self._stamps) >= self.max_per_window:
            return False, self.window_seconds - (now - self._stamps[0])
        self._stamps.append(now)
        self._last = now
        return True, 0.0
