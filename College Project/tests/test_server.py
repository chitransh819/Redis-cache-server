"""Real TCP integration tests; golden RESP frames are independent of the codec."""

from __future__ import annotations

import asyncio
import math
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from pyscale.client import AsyncClient
from pyscale.protocol import ErrorReply, Limits, SimpleString, encode_command, read_response
from pyscale.server import PyScaleServer, ServerConfig

PROJECT = Path(__file__).resolve().parents[1]


class ServerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.server = PyScaleServer(ServerConfig(port=0))
        await self.server.start()
        self.addAsyncCleanup(self.server.close)

    async def connection(self, server: PyScaleServer | None = None):
        reader, writer = await asyncio.open_connection("127.0.0.1", (server or self.server).port)

        async def cleanup() -> None:
            writer.close()
            try:
                await writer.wait_closed()
            except (ConnectionError, OSError):
                pass

        self.addAsyncCleanup(cleanup)
        return reader, writer

    async def test_golden_wire_lifecycle_and_pipeline(self) -> None:
        reader, writer = await self.connection()
        writer.write(
            b"*1\r\n$4\r\nPING\r\n"
            b"*3\r\n$3\r\nSET\r\n$4\r\nname\r\n$5\r\nA\x00B\r\n\r\n"
            b"*2\r\n$3\r\nGET\r\n$4\r\nname\r\n"
            b"*2\r\n$6\r\nEXISTS\r\n$4\r\nname\r\n"
            b"*2\r\n$6\r\nDELETE\r\n$4\r\nname\r\n"
            b"*2\r\n$3\r\nGET\r\n$4\r\nname\r\n"
        )
        await writer.drain()
        expected = b"+PONG\r\n+OK\r\n$5\r\nA\x00B\r\n\r\n:1\r\n:1\r\n$-1\r\n"
        assert await asyncio.wait_for(reader.readexactly(len(expected)), 5) == expected

    async def test_fragmented_request(self) -> None:
        reader, writer = await self.connection()
        for byte in b"*2\r\n$4\r\nPING\r\n$6\r\nhello!\r\n":
            writer.write(bytes([byte]))
            await writer.drain()
            await asyncio.sleep(0)  # Yield to the real network; no timer assumption.
        assert await asyncio.wait_for(reader.readexactly(12), 5) == b"$6\r\nhello!\r\n"

    async def test_command_error_keeps_connection_and_preserves_data(self) -> None:
        async with AsyncClient(port=self.server.port) as client:
            assert await client.execute("SET", "name", "original") == SimpleString(b"OK")
            result = await client.execute("SET", "name", "replacement", "NX", "XX")
            assert isinstance(result, ErrorReply)
            assert await client.execute("GET", "name") == b"original"
            result = await client.execute(b"bad\r\nsecret")
            assert isinstance(result, ErrorReply)
            assert "secret" not in result.message
            assert await client.execute("PING") == SimpleString(b"PONG")

    async def test_100_simultaneous_clients_and_atomic_delete(self) -> None:
        # IsolatedAsyncioTestCase enables debug instrumentation by default.
        # Use the server's normal loop mode for this bounded concurrency check.
        asyncio.get_running_loop().set_debug(False)
        gate = asyncio.Event()
        connected = 0
        all_connected = asyncio.Event()

        async def worker(index: int) -> int:
            nonlocal connected
            async with AsyncClient(port=self.server.port, timeout=10) as client:
                assert await client.execute("PING") == SimpleString(b"PONG")
                connected += 1
                if connected == 100:
                    all_connected.set()
                await gate.wait()
                for turn in range(5):
                    key = f"client:{index}"
                    value = f"value:{turn}"
                    assert await client.execute("SET", key, value) == SimpleString(b"OK")
                    assert await client.execute("GET", key) == value.encode()
                result = await client.execute("DEL", "shared")
                assert isinstance(result, int)
                return result

        self.server.store.set(b"shared", b"one winner")
        tasks = [asyncio.create_task(worker(index)) for index in range(100)]
        try:
            await asyncio.wait_for(all_connected.wait(), 10)
            assert self.server.active_clients == 100
            gate.set()
            deletions = await asyncio.wait_for(asyncio.gather(*tasks), 20)
            assert sum(deletions) == 1
            assert len(self.server.store) == 100
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def test_malformed_connection_does_not_affect_other_clients(self) -> None:
        for payload in (b"*1\r\n:4\r\n", b"*-1\r\n", b"*1\r\n$-1\r\n", b"PING\r\n"):
            reader, writer = await self.connection()
            writer.write(payload)
            await writer.drain()
            response = await asyncio.wait_for(reader.readline(), 5)
            assert response.startswith(b"-ERR Protocol error")
            assert await asyncio.wait_for(reader.read(), 5) == b""
        async with AsyncClient(port=self.server.port) as client:
            assert await client.execute("PING") == SimpleString(b"PONG")

    async def test_partial_disconnect_does_not_execute_write(self) -> None:
        _, writer = await self.connection()
        writer.write(b"*3\r\n$3\r\nSET\r\n$1\r\nx\r\n$5\r\nab")
        await writer.drain()
        writer.close()
        await writer.wait_closed()
        async with AsyncClient(port=self.server.port) as client:
            assert await client.execute("GET", "x") is None

    async def test_shutdown_closes_partial_and_idle_connections(self) -> None:
        reader, writer = await self.connection()
        idle_reader, _ = await self.connection()
        writer.write(b"*3\r\n$3\r\nSET\r\n")
        await writer.drain()
        await asyncio.wait_for(self.server.close(), 3)
        assert await asyncio.wait_for(reader.read(), 3) == b""
        assert await asyncio.wait_for(idle_reader.read(), 3) == b""
        assert self.server.active_clients == 0
        await self.server.close()  # Idempotent cleanup.

    async def test_limits_and_client_slot_recovery(self) -> None:
        async with PyScaleServer(ServerConfig(port=0, max_clients=1)) as server:
            reader, writer = await self.connection(server)
            writer.write(encode_command([b"PING"]))
            await writer.drain()
            assert await read_response(reader) == SimpleString(b"PONG")
            rejected, _ = await self.connection(server)
            assert (await rejected.readline()).startswith(b"-ERR maximum number of clients")
            assert await rejected.read() == b""
            writer.close()
            await writer.wait_closed()

            async def slot_released() -> None:
                while server.active_clients:  # noqa: ASYNC110 - observe OS close callback, no timer
                    await asyncio.sleep(0)

            await asyncio.wait_for(slot_released(), 3)
            async with AsyncClient(port=server.port) as client:
                assert await client.execute("PING") == SimpleString(b"PONG")

    async def test_bulk_size_rejected_from_header_before_body(self) -> None:
        async with PyScaleServer(ServerConfig(port=0, limits=Limits(max_bulk_bytes=8))) as server:
            reader, writer = await self.connection(server)
            writer.write(b"*3\r\n$3\r\nSET\r\n$1\r\nx\r\n$9\r\n")
            await writer.drain()
            assert (await asyncio.wait_for(reader.readline(), 3)).startswith(b"-ERR Protocol")
            assert len(server.store) == 0

    async def test_partial_request_deadline(self) -> None:
        async with PyScaleServer(ServerConfig(port=0, request_timeout=0.1)) as server:
            reader, writer = await self.connection(server)
            writer.write(b"*1\r\n$4\r\nPI")
            await writer.drain()
            assert await asyncio.wait_for(reader.readline(), 3) == b"-ERR request timeout\r\n"
            assert await asyncio.wait_for(reader.read(), 3) == b""

    async def test_client_serializes_shared_connection(self) -> None:
        async with AsyncClient(port=self.server.port) as client:
            results = await asyncio.gather(
                *(client.execute("PING", str(index)) for index in range(30))
            )
            assert results == [str(index).encode() for index in range(30)]

    async def test_advanced_commands_and_leases_over_tcp(self) -> None:
        async with AsyncClient(port=self.server.port) as client:
            assert await client.execute("SET", "session", "active", "EX", "30", "NX") == (
                SimpleString(b"OK")
            )
            assert await client.execute("SET", "session", "wrong", "NX") is None
            ttl = await client.execute("TTL", "session")
            assert isinstance(ttl, int) and 1 <= ttl <= 30
            assert await client.execute("PERSIST", "session") == 1
            assert await client.execute("MSET", "a", "1", "b", "2") == SimpleString(b"OK")
            assert await client.execute("MGET", "a", "missing", "b") == [
                b"1",
                None,
                b"2",
            ]
            assert await client.execute("INCRBY", "a", "41") == 42
            lease = await client.execute("LEASE.GET", "profile:1", "1000")
            assert isinstance(lease, list) and lease[0] == SimpleString(b"LEASE")
            assert isinstance(lease[1], bytes)
            assert await client.execute(
                "LEASE.SET", "profile:1", lease[1], "Alice", "EX", "60"
            ) == SimpleString(b"OK")
            info = await client.execute("INFO")
            assert isinstance(info, bytes) and b"commands_processed:" in info

    async def test_concurrent_increments_are_atomic(self) -> None:
        async def worker() -> None:
            async with AsyncClient(port=self.server.port) as client:
                for _ in range(25):
                    assert isinstance(await client.execute("INCR", "counter"), int)

        await asyncio.gather(*(worker() for _ in range(20)))
        async with AsyncClient(port=self.server.port) as client:
            assert await client.execute("GET", "counter") == b"500"

    async def test_slow_reader_drain_timeout_closes_connection(self) -> None:
        server = PyScaleServer(ServerConfig(write_timeout=0.01))
        reader = asyncio.StreamReader()
        reader.feed_data(b"*1\r\n$4\r\nPING\r\n")
        reader.feed_eof()
        writer = Mock()
        writer.wait_closed = AsyncMock()
        blocked = asyncio.Event()
        writer.drain = blocked.wait
        await asyncio.wait_for(server._handle_client(reader, writer), 2)
        writer.write.assert_called_once_with(b"+PONG\r\n")
        writer.close.assert_called_once()
        writer.wait_closed.assert_awaited_once()

    async def test_shutdown_before_connection_task_starts(self) -> None:
        server = PyScaleServer()
        reader = asyncio.StreamReader()
        writer = Mock()
        writer.wait_closed = AsyncMock()
        server._accept(reader, writer)
        assert server.active_clients == 1
        await server.close()
        assert server.active_clients == 0
        assert not server._tasks
        assert not server._writers
        writer.close.assert_called()

    async def test_server_module_starts_and_serves_requests(self) -> None:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "pyscale.server",
            "--port",
            "0",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=PROJECT,
        )
        try:
            assert process.stdout is not None
            line = await asyncio.wait_for(process.stdout.readline(), 5)
            assert line.startswith(b"PyScale running on 127.0.0.1:")
            port = int(line.decode().strip().rsplit(":", 1)[1])
            async with AsyncClient(port=port) as client:
                assert await client.execute("PING") == SimpleString(b"PONG")
                assert await client.execute("SET", "student", "backend") == SimpleString(b"OK")
                assert await client.execute("GET", "student") == b"backend"
        finally:
            if process.returncode is None:
                process.terminate()
            await asyncio.wait_for(process.communicate(), 5)

    async def cli(self, *arguments: str, stdin: bytes | None = None):
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "pyscale.client",
            "--port",
            str(self.server.port),
            *arguments,
            stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=PROJECT,
        )
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(stdin), 10)
            return process.returncode, stdout, stderr
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()

    async def test_cli_one_shot_and_errors(self) -> None:
        code, stdout, stderr = await self.cli("SET", "name", "Chitransh")
        assert code == 0 and b"OK" in stdout and stderr == b""
        code, stdout, stderr = await self.cli("GET", "name")
        assert code == 0 and b"Chitransh" in stdout and stderr == b""
        code, stdout, stderr = await self.cli("BOGUS")
        assert code == 1
        assert b"ERR" in stdout + stderr
        assert b"Traceback" not in stdout + stderr

    async def test_cli_interactive_quoted_values(self) -> None:
        code, stdout, stderr = await self.cli(
            stdin=b'SET greeting "hello world"\nGET greeting\nQUIT\n'
        )
        assert code == 0 and b"hello world" in stdout and stderr == b""


@pytest.mark.parametrize(
    "kwargs",
    [
        {"port": -1},
        {"port": 65536},
        {"port": True},
        {"host": ""},
        {"max_clients": 0},
        {"max_clients": 1.5},
        {"request_timeout": 0},
        {"request_timeout": math.nan},
        {"write_timeout": math.inf},
        {"max_items": 0},
        {"max_memory_bytes": -1},
        {"eviction_policy": "random"},
        {"expiry_cleanup_interval": 0},
        {"expiry_cleanup_batch": 0},
        {"durability": "never"},
        {"aof_compact_bytes": 0},
    ],
)
def test_config_rejects_invalid_values(kwargs) -> None:
    with pytest.raises(ValueError):
        ServerConfig(**kwargs)
