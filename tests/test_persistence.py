"""Append-only durability, corruption, recovery, and compaction tests."""

import asyncio
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import pytest

from pyscale.client import AsyncClient
from pyscale.clock import FakeClock
from pyscale.commands import CommandDispatcher
from pyscale.persistence import AppendOnlyFile, PersistenceError
from pyscale.protocol import SimpleString
from pyscale.server import PyScaleServer, ServerConfig
from pyscale.storage import MemoryStore


def run(coroutine):
    return asyncio.run(coroutine)


@contextmanager
def temporary_aof():
    path = Path.cwd() / f".test-{uuid4().hex}.aof"
    try:
        yield path
    finally:
        path.unlink(missing_ok=True)
        path.with_name(f".{path.name}.compact.tmp").unlink(missing_ok=True)


def test_aof_replays_set_delete_and_absolute_ttl() -> None:
    async def scenario() -> None:
        with temporary_aof() as path:
            clock = FakeClock(wall_time=100)
            source = MemoryStore(clock=clock)
            aof = AppendOnlyFile(path, "always")
            source.set(b"live", b"value", ex_seconds=10)
            source.set(b"deleted", b"gone")
            await aof.record_keys(source, (b"live", b"deleted"))
            source.delete(b"deleted")
            await aof.record_keys(source, (b"deleted",))
            await aof.close()

            clock.advance(4)
            restored = MemoryStore(clock=clock)
            assert await AppendOnlyFile(path).recover(restored) == 3
            assert restored.get(b"live") == b"value"
            assert restored.ttl(b"live") == 6
            assert restored.get(b"deleted") is None

            clock.advance(6)
            expired = MemoryStore(clock=clock)
            await AppendOnlyFile(path).recover(expired)
            assert expired.get(b"live") is None

    run(scenario())


def test_partial_trailing_record_is_removed_before_future_appends() -> None:
    async def scenario() -> None:
        with temporary_aof() as path:
            first = MemoryStore()
            first.set(b"a", b"1")
            writer = AppendOnlyFile(path, "always")
            await writer.record_keys(first, (b"a",))
            await writer.close()
            with path.open("ab") as file:
                file.write(b'{"record":')

            recovered = MemoryStore()
            resumed = AppendOnlyFile(path, "always")
            assert await resumed.recover(recovered) == 1
            recovered.set(b"b", b"2")
            await resumed.record_keys(recovered, (b"b",))
            await resumed.close()

            final = MemoryStore()
            assert await AppendOnlyFile(path).recover(final) == 2
            assert final.get(b"a") == b"1"
            assert final.get(b"b") == b"2"

    run(scenario())


def test_checksum_corruption_is_detected() -> None:
    async def scenario() -> None:
        with temporary_aof() as path:
            store = MemoryStore()
            store.set(b"a", b"1")
            aof = AppendOnlyFile(path, "always")
            await aof.record_keys(store, (b"a",))
            await aof.close()
            data = path.read_bytes().replace(b'"sha256":"', b'"sha256":"0', 1)
            path.write_bytes(data)
            with pytest.raises(PersistenceError):
                await AppendOnlyFile(path).recover(MemoryStore())

    run(scenario())


def test_compaction_preserves_only_current_live_state() -> None:
    async def scenario() -> None:
        with temporary_aof() as path:
            store = MemoryStore()
            aof = AppendOnlyFile(path, "always")
            for value in (b"1", b"2", b"3"):
                store.set(b"key", value)
                await aof.record_keys(store, (b"key",))
            old_size = path.stat().st_size
            await aof.compact(store)
            await aof.close()
            assert path.stat().st_size < old_size
            restored = MemoryStore()
            assert await AppendOnlyFile(path).recover(restored) == 1
            assert restored.get(b"key") == b"3"

    run(scenario())


def test_server_recovers_aof_across_restart() -> None:
    async def scenario() -> None:
        with temporary_aof() as path:
            first = PyScaleServer(ServerConfig(port=0, aof_path=str(path), durability="always"))
            await first.start()
            async with AsyncClient(port=first.port) as client:
                assert await client.execute("SET", "profile:101", "Alice") == SimpleString(b"OK")
            await first.close()

            second = PyScaleServer(ServerConfig(port=0, aof_path=str(path), durability="always"))
            await second.start()
            try:
                async with AsyncClient(port=second.port) as client:
                    assert await client.execute("GET", "profile:101") == b"Alice"
            finally:
                await second.close()

    run(scenario())


def test_aof_records_lru_eviction_side_effects() -> None:
    async def scenario() -> None:
        with temporary_aof() as path:
            store = MemoryStore(max_items=1, eviction_policy="allkeys-lru")
            commands = CommandDispatcher(store)
            aof = AppendOnlyFile(path, "always")
            for arguments in ([b"SET", b"a", b"1"], [b"SET", b"b", b"2"]):
                response = commands.execute(arguments)
                await aof.record_keys(store, commands.mutated_keys(arguments, response))
            await aof.close()
            restored = MemoryStore()
            await AppendOnlyFile(path).recover(restored)
            assert restored.get(b"a") is None
            assert restored.get(b"b") == b"2"

    run(scenario())
