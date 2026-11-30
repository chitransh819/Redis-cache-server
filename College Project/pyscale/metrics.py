"""Bounded command-latency histogram and connection counters."""

from __future__ import annotations

from collections import Counter


class ServerMetrics:
    """Aggregate operational measurements without retaining request samples."""

    LATENCY_BUCKETS_MS = (0.1, 0.5, 1.0, 2.5, 5.0, 10.0, 25.0, 50.0, 100.0, 500.0)

    def __init__(self) -> None:
        self.total_connections = 0
        self.rejected_connections = 0
        self.pubsub_dropped = 0
        self.commands = Counter()
        self.command_latency_counts: Counter[str] = Counter()
        self.command_latency_sum_ms: Counter[str] = Counter()
        self.command_latency_max_ms: Counter[str] = Counter()
        self.command_latency_buckets: dict[str, Counter[str]] = {}

    def connection_opened(self) -> None:
        self.total_connections += 1

    def connection_rejected(self) -> None:
        self.rejected_connections += 1

    def observe_command(self, command: str, elapsed_ms: float) -> None:
        self.commands[command] += 1
        self.command_latency_counts[command] += 1
        self.command_latency_sum_ms[command] += elapsed_ms
        self.command_latency_max_ms[command] = max(self.command_latency_max_ms[command], elapsed_ms)
        buckets = self.command_latency_buckets.setdefault(command, Counter())
        for boundary in self.LATENCY_BUCKETS_MS:
            if elapsed_ms <= boundary:
                buckets[f"le_{boundary:g}ms"] += 1
        buckets["le_inf"] += 1

    def snapshot(self, active_connections: int) -> dict[str, int | float]:
        result: dict[str, int | float] = {
            "active_connections": active_connections,
            "total_connections": self.total_connections,
            "rejected_connections": self.rejected_connections,
            "pubsub_dropped_messages": self.pubsub_dropped,
        }
        for command in sorted(self.command_latency_counts):
            prefix = f"latency_{command}"
            count = self.command_latency_counts[command]
            result[f"{prefix}_count"] = count
            result[f"{prefix}_sum_ms"] = round(self.command_latency_sum_ms[command], 3)
            result[f"{prefix}_max_ms"] = round(self.command_latency_max_ms[command], 3)
            for bucket, bucket_count in sorted(self.command_latency_buckets[command].items()):
                result[f"{prefix}_{bucket}"] = bucket_count
        return result
