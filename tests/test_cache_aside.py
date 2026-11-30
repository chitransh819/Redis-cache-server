"""Cache-aside key isolation, stampede, authorization, and stale-fill tests."""

import asyncio

from pyscale.cache_aside import CacheAside, authoritative_checkout, entity_cache_key
from pyscale.commands import CommandDispatcher
from pyscale.protocol import Response
from pyscale.storage import MemoryStore


class LocalClient:
    def __init__(self) -> None:
        self.dispatcher = CommandDispatcher(MemoryStore())

    async def execute(self, *arguments: str | bytes) -> Response:
        encoded = [item.encode() if isinstance(item, str) else item for item in arguments]
        return self.dispatcher.execute(encoded)


def run(coroutine):
    return asyncio.run(coroutine)


def test_entity_keys_isolate_ids_views_and_colons() -> None:
    assert entity_cache_key("college", "profile", 1) == b"college:profile:1:public"
    assert entity_cache_key("college", "profile", 2) != entity_cache_key("college", "profile", 1)
    assert entity_cache_key("college", "profile", "a:b", view="admin") == (
        b"college:profile:a%3Ab:admin"
    )


def test_concurrent_misses_call_database_loader_once() -> None:
    async def scenario() -> None:
        cache = CacheAside(LocalClient())
        calls = 0

        async def loader() -> bytes:
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.01)
            return b'{"name":"Alice"}'

        key = entity_cache_key("college", "profile", 101)
        results = await asyncio.gather(*(cache.get(key, loader, ttl_seconds=60) for _ in range(20)))
        assert results == [b'{"name":"Alice"}'] * 20
        assert calls == 1

    run(scenario())


def test_invalidation_rejects_slow_stale_fill_and_reloads() -> None:
    async def scenario() -> None:
        client = LocalClient()
        cache = CacheAside(client)
        key = entity_cache_key("shop", "product", 55)
        loader_started = asyncio.Event()
        release_loader = asyncio.Event()
        database_value = b"100"
        calls = 0

        async def loader() -> bytes:
            nonlocal calls
            calls += 1
            captured = database_value
            if calls == 1:
                loader_started.set()
                await release_loader.wait()
            return captured

        task = asyncio.create_task(cache.get(key, loader, ttl_seconds=60))
        await loader_started.wait()
        database_value = b"200"
        await cache.invalidate(key)
        release_loader.set()
        assert await task == b"200"
        assert calls == 2

    run(scenario())


def test_authorization_runs_even_when_value_is_cached() -> None:
    async def scenario() -> None:
        cache = CacheAside(LocalClient())
        key = entity_cache_key("college", "profile", 101, view="private")
        authorizations = 0

        async def authorize() -> None:
            nonlocal authorizations
            authorizations += 1

        async def loader() -> bytes:
            return b"private"

        assert await cache.get(key, loader, ttl_seconds=60, authorize=authorize) == b"private"
        assert await cache.get(key, loader, ttl_seconds=60, authorize=authorize) == b"private"
        assert authorizations == 2

    run(scenario())


def test_database_write_precedes_invalidation_and_checkout_ignores_cache() -> None:
    async def scenario() -> None:
        client = LocalClient()
        cache = CacheAside(client)
        key = entity_cache_key("shop", "product", 55)
        events: list[str] = []

        async def write() -> None:
            events.append("database-committed")

        original_invalidate = cache.invalidate

        async def observed_invalidate(cache_key: bytes) -> None:
            events.append("cache-invalidated")
            await original_invalidate(cache_key)

        cache.invalidate = observed_invalidate  # type: ignore[method-assign]
        await cache.write_then_invalidate(write, key)
        assert events == ["database-committed", "cache-invalidated"]

        cached_display_price = 100

        async def database_checkout() -> int:
            return 200

        charged = await authoritative_checkout(database_checkout)
        assert charged == 200
        assert charged != cached_display_price

    run(scenario())
