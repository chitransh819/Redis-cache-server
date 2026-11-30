"""Database-agnostic cache-aside helper for PyScale's lease commands."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Protocol
from urllib.parse import quote

from pyscale.protocol import ErrorReply, Response, SimpleString


class CommandClient(Protocol):
    async def execute(self, *arguments: str | bytes) -> Response: ...


class CacheFillTimeout(TimeoutError):
    """Raised when no cache value or usable fill lease arrives in time."""


def entity_cache_key(
    namespace: str, entity: str, identifier: str | int, *, view: str = "public"
) -> bytes:
    """Build an unambiguous identity key such as college:profile:101:public."""
    parts = (namespace, entity, str(identifier), view)
    if any(not part for part in parts):
        raise ValueError("cache-key components must be nonempty")
    return ":".join(quote(part, safe="") for part in parts).encode("ascii")


class CacheAside:
    """Coordinate cache hits, one database loader, and stale-fill rejection."""

    def __init__(
        self,
        client: CommandClient,
        *,
        max_attempts: int = 20,
        max_backoff_seconds: float = 0.05,
    ) -> None:
        if max_attempts <= 0 or max_backoff_seconds <= 0:
            raise ValueError("retry settings must be positive")
        self.client = client
        self.max_attempts = max_attempts
        self.max_backoff_seconds = max_backoff_seconds

    @staticmethod
    def _tag(response: Response) -> bytes | None:
        if isinstance(response, list) and response and isinstance(response[0], SimpleString):
            return response[0].value
        return None

    async def get(
        self,
        key: bytes,
        loader: Callable[[], Awaitable[bytes | None]],
        *,
        ttl_seconds: int,
        lease_ms: int = 1000,
        authorize: Callable[[], Awaitable[None]] | None = None,
    ) -> bytes | None:
        """Authorize first, then return a hit or coordinate one database load."""
        if ttl_seconds <= 0 or not 1 <= lease_ms <= 60_000:
            raise ValueError("ttl_seconds and lease_ms must be positive and bounded")
        if authorize is not None:
            await authorize()
        for _ in range(self.max_attempts):
            response = await self.client.execute(b"LEASE.GET", key, str(lease_ms).encode())
            if isinstance(response, ErrorReply):
                raise RuntimeError(response.message)
            tag = self._tag(response)
            if tag == b"VALUE" and isinstance(response, list) and isinstance(response[1], bytes):
                return response[1]
            if tag == b"LEASE" and isinstance(response, list) and isinstance(response[1], bytes):
                token = response[1]
                try:
                    value = await loader()
                except BaseException:
                    await self.client.execute(b"DEL", key)
                    raise
                if value is None:
                    await self.client.execute(b"DEL", key)
                    return None
                stored = await self.client.execute(
                    b"LEASE.SET",
                    key,
                    token,
                    value,
                    b"EX",
                    str(ttl_seconds).encode(),
                )
                if stored == SimpleString(b"OK"):
                    return value
                continue
            if tag == b"RETRY" and isinstance(response, list) and isinstance(response[1], int):
                delay = min(max(response[1], 1) / 1000, self.max_backoff_seconds)
                await asyncio.sleep(delay)
                continue
            raise RuntimeError("invalid LEASE.GET response")
        raise CacheFillTimeout("cache fill did not complete within the retry budget")

    async def invalidate(self, key: bytes) -> None:
        await self.client.execute(b"DEL", key)

    async def write_then_invalidate(
        self, database_write: Callable[[], Awaitable[None]], key: bytes
    ) -> None:
        """Commit the authoritative database change before cache invalidation."""
        await database_write()
        await self.invalidate(key)


async def authoritative_checkout[T](
    database_transaction: Callable[[], Awaitable[T]],
) -> T:
    """Run checkout entirely in the database transaction; cached prices are not inputs."""
    return await database_transaction()
