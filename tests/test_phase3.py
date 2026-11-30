"""Acceptance coverage for Phase 3 rate limiting, structures, and operations."""

from __future__ import annotations

import asyncio
from argparse import Namespace
from pathlib import Path
from uuid import uuid4

import pytest

from load_test import run as run_load_test
from pyscale.client import AsyncClient
from pyscale.clock import FakeClock
from pyscale.commands import CommandDispatcher
from pyscale.management import create_app
from pyscale.persistence import AppendOnlyFile
from pyscale.protocol import ErrorReply, SimpleString, encode_response
from pyscale.ratelimit import TokenBucketLimiter
from pyscale.server import PyScaleServer, ServerConfig
from pyscale.storage import MemoryStore


def test_hash_list_set_commands_and_wrong_type_errors() -> None:
    commands = CommandDispatcher(MemoryStore())
    assert commands.execute([b"HSET", b"user:1", b"name", b"A\x00B"]) == 1
    assert commands.execute([b"HSET", b"user:1", b"\x00field", b"\xffvalue"]) == 1
    assert commands.execute([b"HSET", b"user:1", b"role", b"admin"]) == 1
    assert commands.execute([b"HSET", b"user:1", b"name", b"Anya"]) == 0
    assert commands.execute([b"HGET", b"user:1", b"name"]) == b"Anya"
    assert commands.execute([b"HGET", b"user:1", b"\x00field"]) == b"\xffvalue"
    assert commands.execute([b"HLEN", b"user:1"]) == 3
    assert commands.execute([b"HDEL", b"user:1", b"role", b"role"]) == 1
    assert commands.execute([b"RPUSH", b"jobs", b"one", b"two"]) == 2
    assert commands.execute([b"LPUSH", b"jobs", b"zero"]) == 3
    assert commands.execute([b"LRANGE", b"jobs", b"0", b"-1"]) == [b"zero", b"one", b"two"]
    assert commands.execute([b"LPOP", b"jobs"]) == b"zero"
    assert commands.execute([b"RPOP", b"jobs"]) == b"two"
    assert commands.execute([b"LLEN", b"jobs"]) == 1
    assert commands.execute([b"SADD", b"tags", b"python", b"backend", b"python"]) == 2
    assert commands.execute([b"SISMEMBER", b"tags", b"python"]) == 1
    assert commands.execute([b"SMEMBERS", b"tags"]) == [b"backend", b"python"]
    assert commands.execute([b"SREM", b"tags", b"backend"]) == 1
    assert commands.execute([b"SCARD", b"tags"]) == 1
    assert isinstance(commands.execute([b"GET", b"user:1"]), ErrorReply)
    assert isinstance(commands.execute([b"HGET", b"jobs", b"field"]), ErrorReply)


def test_collection_expiry_memory_limits_and_atomic_oom() -> None:
    clock = FakeClock(wall_time=10)
    store = MemoryStore(clock=clock, max_items=1)
    commands = CommandDispatcher(store)
    assert commands.execute([b"SADD", b"tags", b"python"]) == 1
    assert commands.execute([b"EXPIRE", b"tags", b"2"]) == 1
    assert commands.execute([b"TTL", b"tags"]) == 2
    assert isinstance(commands.execute([b"RPUSH", b"too-many", b"large"]), ErrorReply)
    assert commands.execute([b"SMEMBERS", b"tags"]) == [b"python"]
    clock.advance(2)
    assert commands.execute([b"SCARD", b"tags"]) == 0


def test_token_bucket_refill_retry_validation_and_bound() -> None:
    clock = FakeClock(monotonic_time=0)
    limiter = TokenBucketLimiter(clock=clock, max_buckets=2)
    assert limiter.check(b"u1", 1, 1) == (True, 0, 0)
    assert limiter.check(b"u1", 1, 1) == (False, 0, 1000)
    clock.advance(0.5)
    assert limiter.check(b"u1", 1, 1) == (False, 500, 500)
    clock.advance(0.5)
    assert limiter.check(b"u1", 1, 1) == (True, 0, 0)
    with pytest.raises(ValueError):
        limiter.check(b"u2", 1, float("inf"))
    limiter.check(b"u2", 1, 1)
    limiter.check(b"u3", 1, 1)
    assert len(limiter._buckets) == 2
    assert limiter.allowed == 4
    assert limiter.denied == 2


def test_rate_limit_command_response_shape_and_validation() -> None:
    commands = CommandDispatcher(MemoryStore())
    assert commands.execute([b"RATE.LIMIT", b"user", b"1", b"5"]) == [
        SimpleString(b"ALLOWED"),
        0,
        0,
    ]
    assert commands.execute([b"RATE.LIMIT", b"user", b"1", b"5"]) == [
        SimpleString(b"DENIED"),
        0,
        200,
    ]
    assert isinstance(commands.execute([b"RATE.LIMIT", b"user", b"-1", b"5"]), ErrorReply)


def test_typed_values_survive_aof_recovery_and_compaction() -> None:
    async def scenario() -> None:
        path = Path.cwd() / f".test-phase3-{uuid4().hex}.aof"
        source = MemoryStore()
        commands = CommandDispatcher(source)
        commands.execute([b"HSET", b"h", b"field", b"value"])
        commands.execute([b"RPUSH", b"l", b"x", b"y"])
        commands.execute([b"SADD", b"s", b"red", b"blue"])
        dirty = tuple(key for key in (b"h", b"l", b"s") if source.export_key(key))
        aof = AppendOnlyFile(path, "always")
        try:
            await aof.record_keys(source, dirty)
            await aof.compact(source)
            await aof.close()

            restored = MemoryStore()
            assert await AppendOnlyFile(path).recover(restored) == 3
            recovered = CommandDispatcher(restored)
            assert recovered.execute([b"HGET", b"h", b"field"]) == b"value"
            assert recovered.execute([b"LRANGE", b"l", b"0", b"-1"]) == [b"x", b"y"]
            assert recovered.execute([b"SMEMBERS", b"s"]) == [b"blue", b"red"]
        finally:
            path.unlink(missing_ok=True)
            path.with_name(f".{path.name}.compact.tmp").unlink(missing_ok=True)

    asyncio.run(scenario())


def test_version_one_string_aof_record_remains_readable() -> None:
    async def scenario() -> None:
        path = Path.cwd() / f".test-phase3-v1-{uuid4().hex}.aof"
        key, value = b"old-key", b"old-value"
        record = AppendOnlyFile._encode_record(
            {
                "expires_at": None,
                "key": AppendOnlyFile._b64(key),
                "op": "set",
                "v": 1,
                "value": AppendOnlyFile._b64(value),
            }
        )
        try:
            path.write_bytes(record)
            restored = MemoryStore()
            assert await AppendOnlyFile(path).recover(restored) == 1
            assert CommandDispatcher(restored).execute([b"GET", key]) == value
        finally:
            path.unlink(missing_ok=True)

    asyncio.run(scenario())


def test_pubsub_queue_overflow_drops_messages_without_blocking_publisher() -> None:
    async def scenario() -> None:
        server = PyScaleServer(ServerConfig(port=0))
        queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=1)
        server._subscriptions[b"updates"] = {queue}
        assert server._publish(b"updates", b"first") == 1
        assert server._publish(b"updates", b"second") == 1
        assert queue.get_nowait() == encode_response([b"message", b"updates", b"first"])
        assert server.metrics.pubsub_dropped == 1

    asyncio.run(scenario())


def test_pubsub_auth_subscribe_publish_unsubscribe_and_cleanup() -> None:
    async def scenario() -> None:
        server = PyScaleServer(ServerConfig(port=0, password="college-project-secret"))
        await server.start()
        try:
            with pytest.raises(PermissionError):
                async with AsyncClient(port=server.port, password="wrong-password"):
                    pass
            async with AsyncClient(port=server.port) as unauthenticated:
                assert isinstance(await unauthenticated.execute("PING"), ErrorReply)

            subscriber = AsyncClient(port=server.port, password="college-project-secret")
            await subscriber.connect()
            assert await subscriber.subscribe("updates", "other") == [
                [b"subscribe", b"updates", 1],
                [b"subscribe", b"other", 2],
            ]
            async with AsyncClient(
                port=server.port, password="college-project-secret"
            ) as publisher:
                assert await publisher.execute("PUBLISH", "updates", "hello") == 1
            assert await subscriber.read_pubsub_message() == [b"message", b"updates", b"hello"]
            assert await subscriber.unsubscribe("updates") == [[b"unsubscribe", b"updates", 1]]
            async with AsyncClient(
                port=server.port, password="college-project-secret"
            ) as publisher:
                assert await publisher.execute("PUBLISH", "updates", "after-unsubscribe") == 0
            assert server.metrics.pubsub_dropped == 0
            await subscriber.close()
        finally:
            await server.close()

    asyncio.run(scenario())


def test_management_api_health_stats_redaction_and_dashboard() -> None:
    testclient = pytest.importorskip("fastapi.testclient")
    TestClient = testclient.TestClient
    config = ServerConfig(port=0, password="never-return-this-secret")
    with TestClient(create_app(config)) as client:
        assert client.get("/health/live").json() == {"status": "alive"}
        assert client.get("/health/ready").json() == {"status": "ready"}
        assert client.get("/stats").status_code == 200
        assert "pyscale_connections_active_connections" in client.get("/metrics").text
        visible_config = client.get("/config").json()
        assert visible_config["authentication_enabled"] is True
        assert "never-return-this-secret" not in str(visible_config)
        assert "PyScale" in client.get("/").text


def test_benchmark_generates_metadata_and_percentile_fields() -> None:
    async def scenario() -> None:
        server = PyScaleServer(ServerConfig(port=0))
        await server.start()
        try:
            report = await run_load_test(
                Namespace(
                    host="127.0.0.1",
                    port=server.port,
                    timeout=2.0,
                    connections=2,
                    warmup=0.02,
                    duration=0.08,
                    payload_bytes=8,
                )
            )
            assert report["operations"] > 0
            assert report["attempted_operations"] >= report["operations"]
            assert report["payload_bytes"] == 8
            assert report["connections"] == 2
            assert report["p50_ms"] is not None
            assert report["p95_ms"] is not None
            assert report["p99_ms"] is not None
            assert report["errors"] == 0
        finally:
            await server.close()

    asyncio.run(scenario())


def test_docker_deployment_config_has_local_ports_secret_and_persistent_aof() -> None:
    project = Path(__file__).resolve().parents[1]
    dockerfile = (project / "Dockerfile").read_text(encoding="utf-8")
    compose = (project / "docker-compose.yml").read_text(encoding="utf-8")
    assert "FROM python:3.12-slim" in dockerfile
    assert "USER pyscale" in dockerfile
    assert '"/data/pyscale.aof"' in dockerfile
    assert '"127.0.0.1:6380:6380"' in compose
    assert '"127.0.0.1:8000:8000"' in compose
    assert "PYSCALE_PASSWORD:?" in compose
    assert "pyscale-data:/data" in compose
