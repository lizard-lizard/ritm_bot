"""Lightweight in-memory sliding-window rate limiter for anti-spam protection."""

from __future__ import annotations

from collections import defaultdict, deque
import math
import time


class SlidingWindowLimiter:
    """Tracks per-(action, actor_id) request timestamps inside rolling time windows."""

    def __init__(self) -> None:
        self._buckets: dict[tuple[str, int], deque[float]] = defaultdict(deque)

    def check_and_hit(
        self,
        action: str,
        actor_id: int,
        *,
        limit: int,
        window_sec: int,
        now_ts: float | None = None,
    ) -> tuple[bool, int]:
        """Record an attempt if allowed; return (allowed, retry_after_seconds)."""
        now = time.monotonic() if now_ts is None else now_ts
        key = (action, actor_id)
        bucket = self._buckets[key]
        cutoff = now - window_sec
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            retry_after = max(1, math.ceil(window_sec - (now - bucket[0])))
            return False, retry_after
        bucket.append(now)
        return True, 0
