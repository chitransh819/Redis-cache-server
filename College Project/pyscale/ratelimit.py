"""Bounded in-process token-bucket rate limiter."""

from __future__ import annotations

import math
from collections import OrderedDict
from dataclasses import dataclass

from pyscale.clock import Clock, SystemClock


@dataclass
class Bucket:
    tokens: float
    updated_at: float


class TokenBucketLimiter:
    """Per-identity buckets with bounded LRU state and monotonic refill."""

    def __init__(self, *, clock: Clock | None = None, max_buckets: int = 100_000) -> None:
        if max_buckets <= 0:
            raise ValueError("max_buckets must be positive")
        self.clock = clock or SystemClock()
        self.max_buckets = max_buckets
        self._buckets: OrderedDict[bytes, Bucket] = OrderedDict()
        self.allowed = 0
        self.denied = 0

    def check(
        self, identity: bytes, capacity: int, refill_per_second: float, cost: int = 1
    ) -> tuple[bool, int, int]:
        if capacity <= 0 or cost <= 0 or cost > capacity:
            raise ValueError("capacity and cost must be positive; cost cannot exceed capacity")
        if not math.isfinite(refill_per_second) or refill_per_second <= 0:
            raise ValueError("refill rate must be positive and finite")
        now = self.clock.monotonic()
        bucket = self._buckets.get(identity)
        if bucket is None:
            bucket = Bucket(float(capacity), now)
            self._buckets[identity] = bucket
        else:
            bucket.tokens = min(
                float(capacity),
                bucket.tokens + max(0.0, now - bucket.updated_at) * refill_per_second,
            )
            bucket.updated_at = now
            self._buckets.move_to_end(identity)
        allowed = bucket.tokens >= cost
        if allowed:
            bucket.tokens -= cost
            self.allowed += 1
            retry_ms = 0
        else:
            self.denied += 1
            retry_ms = math.ceil((cost - bucket.tokens) / refill_per_second * 1000)
        if len(self._buckets) > self.max_buckets:
            self._buckets.popitem(last=False)
        return allowed, max(0, math.floor(bucket.tokens * 1000)), retry_ms
