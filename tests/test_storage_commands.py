"""Behavioral tests for byte storage, command semantics, and failed commands."""

from dataclasses import FrozenInstanceError

import pytest

from pyscale.commands import CommandDispatcher
from pyscale.protocol import ErrorReply, SimpleString
from pyscale.storage import MemoryStore


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def dispatcher(store: MemoryStore) -> CommandDispatcher:
    return CommandDispatcher(store)


def test_store_distinguishes_missing_and_empty_values(store: MemoryStore) -> None:
    assert store.get(b"key") is None
    store.set(b"key", b"")
    assert store.get(b"key") == b""
    assert store.exists(b"key") == 1
    assert len(store) == 1
    store.set(b"key", b"replacement")
    assert store.get(b"key") == b"replacement"
    assert len(store) == 1


def test_store_supports_empty_and_binary_keys(store: MemoryStore) -> None:
    store.set(b"", b"\x00\xff\r\n")
    store.set(b"\x00\xff\r\n", b"")
    assert store.get(b"") == b"\x00\xff\r\n"
    assert store.get(b"\x00\xff\r\n") == b""
    assert len(store) == 2


def test_storage_duplicate_key_counts(store: MemoryStore) -> None:
    store.set(b"a", b"1")
    store.set(b"b", b"2")
    assert store.exists(b"a", b"a", b"missing", b"b") == 3
    assert store.delete(b"a", b"a", b"missing", b"b") == 2
    assert len(store) == 0
    assert store.exists() == 0
    assert store.delete() == 0


def test_store_instances_are_independent() -> None:
    first, second = MemoryStore(), MemoryStore()
    first.set(b"key", b"value")
    assert second.get(b"key") is None


def test_ping_and_echo(dispatcher: CommandDispatcher) -> None:
    assert dispatcher.execute([b"PING"]) == SimpleString(b"PONG")
    assert dispatcher.execute([b"pInG", b"hello"]) == b"hello"
    assert dispatcher.execute([b"PING", b""]) == b""
    assert dispatcher.execute([b"PING", b"\x00\xff\r\n"]) == b"\x00\xff\r\n"


def test_set_get_and_key_case(dispatcher: CommandDispatcher) -> None:
    assert dispatcher.execute([b"sEt", b"Name", b"Chitransh"]) == SimpleString(b"OK")
    assert dispatcher.execute([b"gEt", b"Name"]) == b"Chitransh"
    assert dispatcher.execute([b"GET", b"name"]) is None
    assert dispatcher.execute([b"SET", b"Name", b"updated"]) == SimpleString(b"OK")
    assert dispatcher.execute([b"GET", b"Name"]) == b"updated"


@pytest.mark.parametrize("key", [b"", b"\x00\xff\r\n", b"key with spaces"])
@pytest.mark.parametrize("value", [b"", b"\x00\xff\r\n", b"SET other secret"])
def test_binary_round_trip(dispatcher: CommandDispatcher, key: bytes, value: bytes) -> None:
    assert dispatcher.execute([b"SET", key, value]) == SimpleString(b"OK")
    assert dispatcher.execute([b"GET", key]) == value
    assert dispatcher.execute([b"EXISTS", key]) == 1


@pytest.mark.parametrize("command", [b"DEL", b"DELETE", b"deL", b"deLEte"])
def test_delete_alias_and_duplicates(dispatcher: CommandDispatcher, command: bytes) -> None:
    dispatcher.execute([b"SET", b"a", b"1"])
    dispatcher.execute([b"SET", b"b", b"2"])
    assert dispatcher.execute([command, b"a", b"a", b"missing", b"b"]) == 2
    assert dispatcher.execute([b"GET", b"a"]) is None
    assert dispatcher.execute([command, b"missing"]) == 0


def test_exists_counts_each_present_argument(dispatcher: CommandDispatcher) -> None:
    dispatcher.execute([b"SET", b"a", b""])
    assert dispatcher.execute([b"eXiStS", b"a", b"missing", b"a"]) == 2
    assert dispatcher.execute([b"EXISTS", b"missing"]) == 0


@pytest.mark.parametrize(
    ("arguments", "canonical_name"),
    [
        ([b"PING", b"one", b"two"], "ping"),
        ([b"SET"], "set"),
        ([b"SET", b"key"], "set"),
        ([b"SET", b"key", b"new", b"EX", b"5", b"NX", b"extra", b"x"], "set"),
        ([b"GET"], "get"),
        ([b"GET", b"key", b"extra"], "get"),
        ([b"DEL"], "del"),
        ([b"DELETE"], "del"),
        ([b"EXISTS"], "exists"),
    ],
)
def test_bad_arity_does_not_mutate(
    dispatcher: CommandDispatcher,
    store: MemoryStore,
    arguments: list[bytes],
    canonical_name: str,
) -> None:
    store.set(b"key", b"original")
    store.set(b"other", b"untouched")
    assert dispatcher.execute(arguments) == ErrorReply(
        f"ERR wrong number of arguments for '{canonical_name}' command"
    )
    assert len(store) == 2
    assert store.get(b"key") == b"original"
    assert store.get(b"other") == b"untouched"


@pytest.mark.parametrize("name", [b"", b"UNKNOWN", b" secret-password ", b"SET\r\n", b"\xffSET"])
def test_unknown_commands_do_not_echo_input_or_mutate(
    dispatcher: CommandDispatcher, store: MemoryStore, name: bytes
) -> None:
    store.set(b"key", b"original")
    assert dispatcher.execute([name, b"key", b"new"]) == ErrorReply("ERR unknown command")
    assert len(store) == 1
    assert store.get(b"key") == b"original"


def test_empty_command_is_an_error(dispatcher: CommandDispatcher) -> None:
    assert dispatcher.execute([]) == ErrorReply("ERR empty command")


def test_multiple_dispatchers_can_share_store(store: MemoryStore) -> None:
    first, second = CommandDispatcher(store), CommandDispatcher(store)
    first.execute([b"SET", b"shared", b"value"])
    assert second.execute([b"GET", b"shared"]) == b"value"


def test_command_registry_records_arity_and_aliases(
    dispatcher: CommandDispatcher,
) -> None:
    assert dispatcher.registry[b"PING"].accepts(0)
    assert dispatcher.registry[b"PING"].accepts(1)
    assert not dispatcher.registry[b"PING"].accepts(2)
    assert dispatcher.registry[b"SET"].min_arguments == 2
    assert dispatcher.registry[b"SET"].max_arguments == 6
    assert dispatcher.registry[b"DEL"].max_arguments is None
    assert dispatcher.registry[b"DEL"] is dispatcher.registry[b"DELETE"]
    with pytest.raises(TypeError):
        dispatcher.registry[b"NEW"] = dispatcher.registry[b"GET"]  # type: ignore[index]
    with pytest.raises(FrozenInstanceError):
        dispatcher.registry[b"GET"].min_arguments = 0  # type: ignore[misc]
