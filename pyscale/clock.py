"""Clock abstractions used by deterministic expiration and lease tests."""

from __future__ import annotations

import time
from typing import Protocol


class Clock(Protocol):
    """Provide wall and monotonic time without coupling storage to real sleeps."""

    def time(self) -> float: ...

    def monotonic(self) -> float: ...


class SystemClock:
    """Production clock backed by the Python standard library."""

    def time(self) -> float:
        return time.time()

    def monotonic(self) -> float:
        return time.monotonic()


class FakeClock:
    """Manually advanced clock for unit tests and examples."""

    def __init__(self, wall_time: float = 0.0, monotonic_time: float = 0.0) -> None:
        self._wall_time = wall_time
        self._monotonic_time = monotonic_time

    def time(self) -> float:
        return self._wall_time

    def monotonic(self) -> float:
        return self._monotonic_time

    def advance(self, seconds: float) -> None:
        if seconds < 0:
            raise ValueError("seconds must not be negative")
        self._wall_time += seconds
        self._monotonic_time += seconds
