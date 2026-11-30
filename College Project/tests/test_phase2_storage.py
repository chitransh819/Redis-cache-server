"""Deterministic tests for advanced strings, expiry, limits, and leases."""

from pyscale.clock import FakeClock
from pyscale.commands import CommandDispatcher
from pyscale.protocol import ErrorReply, SimpleString
from pyscale.storage import MAX_INT64, MemoryStore


def test_set_conditions_and_expiration_use_fake_clock() -> None:
    clock = FakeClock(wall_time=100)
    store = MemoryStore(clock=clock)
    commands = CommandDispatcher(store)

    assert commands.execute([b"SET", b"profile:1", b"old", b"NX", b"EX", b"10"]) == SimpleString(
        b"OK"
    )
    assert commands.execute([b"SET", b"profile:1", b"wrong", b"NX"]) is None
    assert commands.execute([b"SET", b"missing", b"wrong", b"XX"]) is None
    assert commands.execute([b"SET", b"profile:1", b"new", b"XX"]) == SimpleString(b"OK")
    assert commands.execute([b"TTL", b"profile:1"]) == -1
    assert commands.execute([b"EXPIRE", b"profile:1", b"5"]) == 1
    assert commands.execute([b"TTL", b"profile:1"]) == 5
    clock.advance(5)
    assert commands.execute([b"GET", b"profile:1"]) is None
    assert commands.execute([b"TTL", b"profile:1"]) == -2


def test_persist_and_nonpositive_expire() -> None:
    clock = FakeClock()
    commands = CommandDispatcher(MemoryStore(clock=clock))
    commands.execute([b"SET", b"a", b"1", b"EX", b"10"])
    assert commands.execute([b"PERSIST", b"a"]) == 1
    assert commands.execute([b"TTL", b"a"]) == -1
    assert commands.execute([b"PERSIST", b"a"]) == 0
    assert commands.execute([b"EXPIRE", b"a", b"0"]) == 1
    assert commands.execute([b"GET", b"a"]) is None


def test_mset_mget_and_counter_boundaries_are_atomic() -> None:
    commands = CommandDispatcher(MemoryStore())
    assert commands.execute([b"MSET", b"a", b"1", b"b", b""]) == SimpleString(b"OK")
    assert commands.execute([b"MGET", b"a", b"missing", b"b"]) == [b"1", None, b""]
    assert commands.execute([b"INCR", b"a"]) == 2
    assert commands.execute([b"DECR", b"a"]) == 1
    assert commands.execute([b"INCRBY", b"a", b"41"]) == 42
    commands.execute([b"SET", b"max", str(MAX_INT64).encode()])
    assert commands.execute([b"INCR", b"max"]) == ErrorReply(
        "ERR increment or decrement would overflow"
    )
    assert commands.execute([b"GET", b"max"]) == str(MAX_INT64).encode()
    commands.execute([b"SET", b"text", b"1.0"])
    assert commands.execute([b"INCR", b"text"]) == ErrorReply(
        "ERR value is not an integer or out of range"
    )


def test_mset_rejects_odd_arguments_without_partial_write() -> None:
    commands = CommandDispatcher(MemoryStore())
    response = commands.execute([b"MSET", b"a", b"1", b"b"])
    assert isinstance(response, ErrorReply)
    assert commands.execute([b"MGET", b"a", b"b"]) == [None, None]


def test_noeviction_is_atomic_and_lru_evicts_oldest() -> None:
    noeviction = CommandDispatcher(MemoryStore(max_items=1))
    assert noeviction.execute([b"SET", b"a", b"1"]) == SimpleString(b"OK")
    assert isinstance(noeviction.execute([b"SET", b"b", b"2"]), ErrorReply)
    assert noeviction.execute([b"GET", b"a"]) == b"1"

    store = MemoryStore(max_items=2, eviction_policy="allkeys-lru")
    commands = CommandDispatcher(store)
    commands.execute([b"MSET", b"a", b"1", b"b", b"2"])
    commands.execute([b"GET", b"a"])
    commands.execute([b"SET", b"c", b"3"])
    assert commands.execute([b"MGET", b"a", b"b", b"c"]) == [b"1", None, b"3"]
    assert store.stats["evicted_keys"] == 1


def test_memory_limit_counts_key_and_value_payload_bytes() -> None:
    commands = CommandDispatcher(MemoryStore(max_memory_bytes=4))
    assert commands.execute([b"SET", b"a", b"123"]) == SimpleString(b"OK")
    assert isinstance(commands.execute([b"SET", b"a", b"1234"]), ErrorReply)
    assert commands.execute([b"GET", b"a"]) == b"123"


def test_lease_is_single_owner_single_use_and_generation_validated() -> None:
    clock = FakeClock()
    commands = CommandDispatcher(MemoryStore(clock=clock))
    granted = commands.execute([b"LEASE.GET", b"profile:1", b"1000"])
    assert isinstance(granted, list) and granted[0] == SimpleString(b"LEASE")
    token = granted[1]
    assert isinstance(token, bytes)
    retry = commands.execute([b"LEASE.GET", b"profile:1", b"1000"])
    assert isinstance(retry, list) and retry[0] == SimpleString(b"RETRY")
    assert commands.execute(
        [b"LEASE.SET", b"profile:1", token, b"Alice", b"EX", b"30"]
    ) == SimpleString(b"OK")
    assert commands.execute(
        [b"LEASE.SET", b"profile:1", token, b"wrong", b"EX", b"30"]
    ) == SimpleString(b"STALE")
    assert commands.execute([b"LEASE.GET", b"profile:1", b"1000"]) == [
        SimpleString(b"VALUE"),
        b"Alice",
    ]

    other = commands.execute([b"LEASE.GET", b"profile:2", b"1000"])
    assert isinstance(other, list) and isinstance(other[1], bytes)
    commands.execute([b"DEL", b"profile:2"])
    assert commands.execute(
        [b"LEASE.SET", b"profile:2", other[1], b"stale", b"EX", b"30"]
    ) == SimpleString(b"STALE")


def test_expired_lease_allows_new_loader() -> None:
    clock = FakeClock()
    commands = CommandDispatcher(MemoryStore(clock=clock))
    first = commands.execute([b"LEASE.GET", b"key", b"100"])
    clock.advance(0.101)
    second = commands.execute([b"LEASE.GET", b"key", b"100"])
    assert isinstance(first, list) and isinstance(second, list)
    assert first[1] != second[1]


def test_info_exposes_stable_numeric_metrics() -> None:
    commands = CommandDispatcher(MemoryStore())
    commands.execute([b"SET", b"a", b"1"])
    commands.execute([b"GET", b"a"])
    info = commands.execute([b"INFO"])
    assert isinstance(info, bytes)
    assert b"keys:1\r\n" in info
    assert b"keyspace_hits:1\r\n" in info
