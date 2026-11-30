"""Synchronous memory engine with TTL, LRU limits, counters, and fill leases."""

from __future__ import annotations

import base64
import json
import math
import secrets
from collections import OrderedDict
from dataclasses import dataclass

from pyscale.clock import Clock, SystemClock

MIN_INT64 = -(2**63)
MAX_INT64 = 2**63 - 1


class MemoryLimitError(Exception):
    """Raised when a write cannot fit under the configured no-eviction policy."""


class InvalidIntegerError(Exception):
    """Raised when a stored value is not a signed 64-bit integer."""


class IntegerOverflowError(Exception):
    """Raised when a counter would leave the signed 64-bit range."""


@dataclass
class Entry:
    value: bytes
    expires_at: float | None = None
    kind: str = "string"


@dataclass
class Lease:
    token: bytes
    generation: int
    expires_at: float


@dataclass(frozen=True)
class LeaseResult:
    status: str
    value: bytes | None = None
    token: bytes | None = None
    retry_ms: int | None = None


class MemoryStore:
    """Store binary-safe values; one event loop must own each instance."""

    def __init__(
        self,
        *,
        clock: Clock | None = None,
        max_items: int | None = None,
        max_memory_bytes: int | None = None,
        eviction_policy: str = "noeviction",
    ) -> None:
        if max_items is not None and max_items <= 0:
            raise ValueError("max_items must be positive")
        if max_memory_bytes is not None and max_memory_bytes <= 0:
            raise ValueError("max_memory_bytes must be positive")
        if eviction_policy not in {"noeviction", "allkeys-lru"}:
            raise ValueError("eviction_policy must be 'noeviction' or 'allkeys-lru'")
        self.clock = clock or SystemClock()
        self.max_items = max_items
        self.max_memory_bytes = max_memory_bytes
        self.eviction_policy = eviction_policy
        self._data: OrderedDict[bytes, Entry] = OrderedDict()
        self._memory_bytes = 0
        self._generations: dict[bytes, int] = {}
        self._leases: dict[bytes, Lease] = {}
        self._dirty_keys: dict[bytes, None] = {}
        self.stats: dict[str, int] = {
            "keyspace_hits": 0,
            "keyspace_misses": 0,
            "writes": 0,
            "deletes": 0,
            "expired_keys": 0,
            "evicted_keys": 0,
            "lease_grants": 0,
            "lease_retries": 0,
            "lease_stores": 0,
            "lease_rejections": 0,
        }

    @staticmethod
    def _entry_size(key: bytes, value: bytes) -> int:
        return len(key) + len(value)

    @property
    def memory_bytes(self) -> int:
        """Return accounted payload bytes (key bytes plus value bytes)."""
        return self._memory_bytes

    def _expired(self, entry: Entry) -> bool:
        return entry.expires_at is not None and entry.expires_at <= self.clock.time()

    def _remove(self, key: bytes, *, reason: str, advance_generation: bool = True) -> bool:
        entry = self._data.pop(key, None)
        if entry is None:
            return False
        self._memory_bytes -= self._entry_size(key, entry.value)
        if reason != "recovery":
            self._dirty_keys[key] = None
        if advance_generation:
            self._advance_generation(key)
        if reason == "expired":
            self.stats["expired_keys"] += 1
        elif reason == "evicted":
            self.stats["evicted_keys"] += 1
        elif reason == "deleted":
            self.stats["deletes"] += 1
        return True

    def _advance_generation(self, key: bytes) -> None:
        self._generations[key] = self._generations.get(key, 0) + 1
        self._leases.pop(key, None)

    def _entry(self, key: bytes, *, touch: bool = False) -> Entry | None:
        entry = self._data.get(key)
        if entry is not None and self._expired(entry):
            self._remove(key, reason="expired")
            return None
        if entry is not None and touch:
            self._data.move_to_end(key)
        return entry

    def get(self, key: bytes) -> bytes | None:
        """Return a value and update LRU order, or None for a miss/expired key."""
        entry = self._entry(key, touch=True)
        if entry is None:
            self.stats["keyspace_misses"] += 1
            return None
        if entry.kind != "string":
            raise TypeError("WRONGTYPE")
        self.stats["keyspace_hits"] += 1
        return entry.value

    def typed_get(self, key: bytes, kind: str) -> bytes | None:
        entry = self._entry(key, touch=True)
        if entry is None:
            self.stats["keyspace_misses"] += 1
            return None
        if entry.kind != kind:
            raise TypeError("WRONGTYPE")
        self.stats["keyspace_hits"] += 1
        return entry.value

    @staticmethod
    def _pack_collection(kind: str, values: object) -> bytes:
        def encode(value: object) -> object:
            if isinstance(value, bytes):
                return {"b": base64.b64encode(value).decode("ascii")}
            if isinstance(value, dict):
                return {"h": [[encode(key), encode(part)] for key, part in value.items()]}
            if isinstance(value, list):
                return [encode(item) for item in value]
            return value

        return json.dumps({"kind": kind, "values": encode(values)}, separators=(",", ":")).encode()

    @staticmethod
    def _unpack_collection(value: bytes, kind: str) -> object:
        def decode(item: object) -> object:
            if isinstance(item, dict) and set(item) == {"b"}:
                return base64.b64decode(item["b"], validate=True)
            if isinstance(item, dict) and set(item) == {"h"}:
                return {decode(key): decode(part) for key, part in item["h"]}
            if isinstance(item, list):
                return [decode(part) for part in item]
            return item

        parsed = json.loads(value)
        if parsed["kind"] != kind:
            raise ValueError("invalid stored collection")
        return decode(parsed["values"])

    def _collection(self, key: bytes, kind: str) -> tuple[Entry | None, object]:
        entry = self._entry(key, touch=True)
        if entry is None:
            return None, {} if kind == "hash" else []
        if entry.kind != kind:
            raise TypeError("WRONGTYPE")
        return entry, self._unpack_collection(entry.value, kind)

    def _store_collection(
        self, key: bytes, kind: str, data: object, expires_at: float | None
    ) -> None:
        encoded = self._pack_collection(kind, data)
        victims = self._capacity_evictions({key: encoded})
        for victim in victims:
            self._remove(victim, reason="evicted")
        self._write(key, encoded, expires_at, kind=kind)

    def hash_set(self, key: bytes, field: bytes, value: bytes) -> int:
        entry, data = self._collection(key, "hash")
        assert isinstance(data, dict)
        added = field not in data
        data[field] = value
        self._store_collection(key, "hash", data, None if entry is None else entry.expires_at)
        return int(added)

    def hash_get(self, key: bytes, field: bytes) -> bytes | None:
        _, data = self._collection(key, "hash")
        assert isinstance(data, dict)
        value = data.get(field)
        return value if isinstance(value, bytes) else None

    def hash_delete(self, key: bytes, *fields: bytes) -> int:
        entry, data = self._collection(key, "hash")
        assert isinstance(data, dict)
        removed = sum(data.pop(field, None) is not None for field in dict.fromkeys(fields))
        if removed and entry is not None:
            if data:
                self._store_collection(key, "hash", data, entry.expires_at)
            else:
                self._remove(key, reason="deleted")
        return removed

    def hash_items(self, key: bytes) -> list[bytes]:
        _, data = self._collection(key, "hash")
        assert isinstance(data, dict)
        return [item for pair in data.items() for item in pair]

    def list_push(self, key: bytes, values: tuple[bytes, ...], *, left: bool) -> int:
        entry, data = self._collection(key, "list")
        assert isinstance(data, list)
        data = list(reversed(values)) + data if left else data + list(values)
        self._store_collection(key, "list", data, None if entry is None else entry.expires_at)
        return len(data)

    def list_pop(self, key: bytes, *, left: bool) -> bytes | None:
        entry, data = self._collection(key, "list")
        assert isinstance(data, list)
        if not data:
            return None
        value = data.pop(0 if left else -1)
        assert isinstance(value, bytes)
        if entry is not None:
            if data:
                self._store_collection(key, "list", data, entry.expires_at)
            else:
                self._remove(key, reason="deleted")
        return value

    def list_range(self, key: bytes, start: int, stop: int) -> list[bytes]:
        _, data = self._collection(key, "list")
        assert isinstance(data, list)
        end = stop + 1 if stop >= 0 else len(data) + stop + 1
        begin = start if start >= 0 else len(data) + start
        return data[max(0, begin) : max(0, end)]

    def set_update(self, key: bytes, values: tuple[bytes, ...], *, add: bool) -> int:
        entry, data = self._collection(key, "set")
        assert isinstance(data, list)
        if add:
            updated = list(dict.fromkeys([*data, *values]))
            changed = len(updated) - len(data)
        else:
            updated = [value for value in data if value not in values]
            changed = len(data) - len(updated)
        if changed:
            if updated:
                self._store_collection(
                    key, "set", updated, None if entry is None else entry.expires_at
                )
            elif entry is not None:
                self._remove(key, reason="deleted")
        elif add and entry is None and values:
            self._store_collection(key, "set", list(dict.fromkeys(values)), None)
            changed = len(set(values))
        return changed

    def set_members(self, key: bytes) -> list[bytes]:
        _, data = self._collection(key, "set")
        assert isinstance(data, list)
        return sorted(data)

    def set_contains(self, key: bytes, value: bytes) -> bool:
        _, data = self._collection(key, "set")
        assert isinstance(data, list)
        return value in data

    def peek(self, key: bytes) -> bytes | None:
        """Read without hit/miss metrics; used by internal features."""
        entry = self._entry(key)
        return None if entry is None else entry.value

    def _capacity_evictions(self, replacements: dict[bytes, bytes]) -> list[bytes]:
        target_keys = set(replacements)
        existing_size = sum(
            self._entry_size(key, entry.value)
            for key in target_keys
            if (entry := self._entry(key)) is not None
        )
        new_size = sum(self._entry_size(key, value) for key, value in replacements.items())
        new_items = sum(1 for key in target_keys if self._entry(key) is None)
        projected_bytes = self._memory_bytes - existing_size + new_size
        projected_items = len(self._data) + new_items

        def over_limit() -> bool:
            return (
                self.max_items is not None
                and projected_items > self.max_items
                or self.max_memory_bytes is not None
                and projected_bytes > self.max_memory_bytes
            )

        if not over_limit():
            return []
        if self.eviction_policy == "noeviction":
            raise MemoryLimitError

        victims: list[bytes] = []
        for key, entry in self._data.items():
            if key in target_keys:
                continue
            victims.append(key)
            projected_items -= 1
            projected_bytes -= self._entry_size(key, entry.value)
            if not over_limit():
                return victims
        raise MemoryLimitError

    def _write(
        self, key: bytes, value: bytes, expires_at: float | None, *, kind: str = "string"
    ) -> None:
        old = self._data.pop(key, None)
        if old is not None:
            self._memory_bytes -= self._entry_size(key, old.value)
        self._data[key] = Entry(value, expires_at, kind)
        self._memory_bytes += self._entry_size(key, value)
        self._dirty_keys[key] = None
        self._advance_generation(key)
        self.stats["writes"] += 1

    def set(
        self,
        key: bytes,
        value: bytes,
        *,
        ex_seconds: int | None = None,
        nx: bool = False,
        xx: bool = False,
    ) -> bool:
        """Conditionally write a value and return whether it was stored."""
        existing = self._entry(key)
        if (nx and existing is not None) or (xx and existing is None):
            return False
        victims = self._capacity_evictions({key: value})
        for victim in victims:
            self._remove(victim, reason="evicted")
        expires_at = None if ex_seconds is None else self.clock.time() + ex_seconds
        self._write(key, value, expires_at)
        return True

    def mset(self, pairs: list[tuple[bytes, bytes]]) -> None:
        """Atomically store all final key/value pairs after one capacity check."""
        replacements = dict(pairs)
        victims = self._capacity_evictions(replacements)
        for victim in victims:
            self._remove(victim, reason="evicted")
        for key, value in replacements.items():
            self._write(key, value, None)

    def mget(self, keys: tuple[bytes, ...]) -> list[bytes | None]:
        return [self.get(key) for key in keys]

    def delete(self, *keys: bytes) -> int:
        """Remove each distinct key once and invalidate even an absent key's lease."""
        removed = 0
        for key in dict.fromkeys(keys):
            if self._remove(key, reason="deleted"):
                removed += 1
            else:
                self._advance_generation(key)
        return removed

    def exists(self, *keys: bytes) -> int:
        """Count present arguments; repeated existing keys count repeatedly."""
        return sum(self._entry(key) is not None for key in keys)

    def increment(self, key: bytes, amount: int) -> int:
        entry = self._entry(key)
        if entry is None:
            current = 0
            expires_at = None
        else:
            if entry.kind != "string":
                raise TypeError("WRONGTYPE")
            expires_at = entry.expires_at
            try:
                current = int(entry.value)
            except ValueError as exc:
                raise InvalidIntegerError from exc
            if str(current).encode() != entry.value and not (
                entry.value.startswith(b"+") and str(current).encode() == entry.value[1:]
            ):
                raise InvalidIntegerError
            if not MIN_INT64 <= current <= MAX_INT64:
                raise InvalidIntegerError
        result = current + amount
        if not MIN_INT64 <= result <= MAX_INT64:
            raise IntegerOverflowError
        value = str(result).encode()
        victims = self._capacity_evictions({key: value})
        for victim in victims:
            self._remove(victim, reason="evicted")
        self._write(key, value, expires_at)
        return result

    def expire(self, key: bytes, seconds: int) -> int:
        entry = self._entry(key)
        if entry is None:
            return 0
        if seconds <= 0:
            self._remove(key, reason="deleted")
        else:
            entry.expires_at = self.clock.time() + seconds
            self._dirty_keys[key] = None
            self._advance_generation(key)
            self.stats["writes"] += 1
        return 1

    def ttl(self, key: bytes) -> int:
        entry = self._entry(key)
        if entry is None:
            return -2
        if entry.expires_at is None:
            return -1
        return max(0, math.ceil(entry.expires_at - self.clock.time()))

    def persist(self, key: bytes) -> int:
        entry = self._entry(key)
        if entry is None or entry.expires_at is None:
            return 0
        entry.expires_at = None
        self._dirty_keys[key] = None
        self._advance_generation(key)
        self.stats["writes"] += 1
        return 1

    def cleanup_expired(self, limit: int = 100) -> int:
        removed = 0
        for key in list(self._data):
            if removed >= limit:
                break
            entry = self._data.get(key)
            if entry is not None and self._expired(entry):
                self._remove(key, reason="expired")
                removed += 1
        return removed

    def lease_get(self, key: bytes, milliseconds: int) -> LeaseResult:
        value = self.get(key)
        if value is not None:
            return LeaseResult("value", value=value)
        now = self.clock.monotonic()
        lease = self._leases.get(key)
        if lease is not None and lease.expires_at > now:
            self.stats["lease_retries"] += 1
            return LeaseResult("retry", retry_ms=max(1, math.ceil((lease.expires_at - now) * 1000)))
        token = secrets.token_urlsafe(24).encode("ascii")
        self._leases[key] = Lease(token, self._generations.get(key, 0), now + milliseconds / 1000)
        self.stats["lease_grants"] += 1
        return LeaseResult("lease", token=token)

    def lease_set(self, key: bytes, token: bytes, value: bytes, ex_seconds: int) -> bool:
        lease = self._leases.get(key)
        valid = (
            lease is not None
            and lease.token == token
            and lease.generation == self._generations.get(key, 0)
            and lease.expires_at > self.clock.monotonic()
        )
        if not valid:
            self.stats["lease_rejections"] += 1
            return False
        self._leases.pop(key, None)
        self.set(key, value, ex_seconds=ex_seconds)
        self.stats["lease_stores"] += 1
        return True

    def export_entries(self) -> list[tuple[bytes, bytes, float | None, str]]:
        """Return a stable live-state copy for persistence and compaction."""
        self.cleanup_expired(limit=max(1, len(self._data)))
        return [
            (key, entry.value, entry.expires_at, entry.kind) for key, entry in self._data.items()
        ]

    def export_key(self, key: bytes) -> tuple[bytes, bytes, float | None, str] | None:
        """Return one live entry without affecting hit/miss or LRU statistics."""
        entry = self._entry(key)
        if entry is None:
            return None
        return key, entry.value, entry.expires_at, entry.kind

    def clear_dirty_keys(self) -> None:
        self._dirty_keys.clear()

    def take_dirty_keys(self) -> tuple[bytes, ...]:
        keys = tuple(self._dirty_keys)
        self._dirty_keys.clear()
        return keys

    def restore(
        self, key: bytes, value: bytes, expires_at: float | None, kind: str = "string"
    ) -> None:
        """Restore an AOF entry without treating recovery as a client write."""
        if expires_at is not None and expires_at <= self.clock.time():
            return
        old = self._data.pop(key, None)
        if old is not None:
            self._memory_bytes -= self._entry_size(key, old.value)
        self._data[key] = Entry(value, expires_at, kind)
        self._memory_bytes += self._entry_size(key, value)

    def restore_delete(self, key: bytes) -> None:
        self._remove(key, reason="recovery", advance_generation=False)

    def __len__(self) -> int:
        self.cleanup_expired(limit=max(1, len(self._data)))
        return len(self._data)
