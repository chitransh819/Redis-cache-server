"""Repeatable persistent-connection PyScale benchmark; reports measurements, not promises."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import platform
import sys
import time
from pathlib import Path

from pyscale.client import AsyncClient
from pyscale.protocol import ProtocolError


def machine_memory() -> str:
    try:
        import psutil

        return f"{psutil.virtual_memory().total // (1024**3)} GiB"
    except ImportError:
        return "unavailable (install psutil for RAM reporting)"


async def run(args: argparse.Namespace) -> dict[str, object]:
    clients = [
        AsyncClient(
            args.host, args.port, timeout=args.timeout, password=os.environ.get("PYSCALE_PASSWORD")
        )
        for _ in range(args.connections)
    ]
    latencies: list[float] = []
    errors = 0
    attempts = 0
    payload = b"x" * args.payload_bytes
    start_event = asyncio.Event()
    deadline = 0.0

    async def worker(client: AsyncClient, index: int) -> None:
        nonlocal errors, attempts
        key = f"bench:{index}".encode()
        try:
            await client.connect()
            await client.execute(b"SET", key, payload)
            await client.execute(b"GET", key)
        except (OSError, EOFError, ProtocolError, TimeoutError, RuntimeError):
            errors += 1
            return
        await start_event.wait()
        while time.perf_counter() < deadline:
            started = time.perf_counter()
            attempts += 1
            try:
                await client.execute(b"SET", key, payload)
                result = await client.execute(b"GET", key)
                if result != payload:
                    raise RuntimeError("response payload mismatch")
                latencies.append((time.perf_counter() - started) * 1000)
            except (OSError, EOFError, ProtocolError, TimeoutError, RuntimeError):
                errors += 1

    try:
        tasks = [asyncio.create_task(worker(client, index)) for index, client in enumerate(clients)]
        await asyncio.sleep(args.warmup)
        measured_start = time.perf_counter()
        deadline = measured_start + args.duration
        start_event.set()
        await asyncio.gather(*tasks)
        elapsed = time.perf_counter() - measured_start
    finally:
        await asyncio.gather(*(client.close() for client in clients), return_exceptions=True)
    ordered = sorted(latencies)

    def percentile(p: float) -> float | None:
        return (
            round(ordered[min(len(ordered) - 1, int((len(ordered) - 1) * p))], 3)
            if ordered
            else None
        )

    return {
        "host": args.host,
        "port": args.port,
        "os": platform.platform(),
        "python": sys.version.split()[0],
        "cpu_model": platform.processor() or "unavailable",
        "cpu_count": os.cpu_count(),
        "ram": machine_memory(),
        "connections": args.connections,
        "duration_seconds": round(elapsed, 3),
        "warmup_seconds": args.warmup,
        "payload_bytes": args.payload_bytes,
        "workload": "SET+GET pair; one operation means one SET or GET",
        "operations": len(latencies) * 2,
        "attempted_operations": attempts * 2,
        "requests_per_second": round(len(latencies) * 2 / elapsed, 2) if elapsed else 0,
        "p50_ms": percentile(0.50),
        "p95_ms": percentile(0.95),
        "p99_ms": percentile(0.99),
        "errors": errors,
        "error_percent": round(errors / attempts * 100, 3) if attempts else 0,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=6380)
    parser.add_argument("--connections", type=int, default=32)
    parser.add_argument("--duration", type=float, default=15)
    parser.add_argument("--warmup", type=float, default=2)
    parser.add_argument("--payload-bytes", type=int, default=128)
    parser.add_argument("--timeout", type=float, default=5)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if (
        args.connections <= 0
        or args.duration <= 0
        or args.warmup < 0
        or args.payload_bytes < 0
        or args.timeout <= 0
        or not all(math.isfinite(value) for value in (args.duration, args.warmup, args.timeout))
    ):
        parser.error(
            "connections and duration must be positive; warmup and payload must be nonnegative"
        )
    report = asyncio.run(run(args))
    encoded = json.dumps(report, indent=2)
    print(encoded)
    if args.output:
        args.output.write_text(encoded + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
