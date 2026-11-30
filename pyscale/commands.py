"""Small command registry with validation before any storage mutation."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType

from pyscale.protocol import ErrorReply, Response, SimpleString
from pyscale.ratelimit import TokenBucketLimiter
from pyscale.storage import (
    MAX_INT64,
    MIN_INT64,
    IntegerOverflowError,
    InvalidIntegerError,
    MemoryLimitError,
    MemoryStore,
)


@dataclass(frozen=True)
class CommandSpec:
    """Command metadata. Arity counts operands, excluding the command name."""

    name: str
    min_arguments: int
    max_arguments: int | None
    handler: Callable[[Sequence[bytes]], Response] = field(repr=False)

    def accepts(self, count: int) -> bool:
        return count >= self.min_arguments and (
            self.max_arguments is None or count <= self.max_arguments
        )


class CommandDispatcher:
    """Execute one complete command synchronously on a shared store.

    Command names are ASCII case insensitive. Key and value bytes are never
    normalized, decoded, or reflected in errors. DEL is the canonical command;
    DELETE is a project convenience alias with identical behavior.
    """

    def __init__(
        self,
        store: MemoryStore,
        metrics_snapshot: Callable[[], Mapping[str, int | float]] | None = None,
        limiter: TokenBucketLimiter | None = None,
        publish: Callable[[bytes, bytes], int] | None = None,
    ) -> None:
        self.store = store
        self.metrics_snapshot = metrics_snapshot or (lambda: {})
        self.commands_processed = 0
        self.command_errors = 0
        self.limiter = limiter or TokenBucketLimiter()
        self.publish = publish or (lambda _channel, _message: 0)
        commands = {
            b"PING": CommandSpec("ping", 0, 1, self._ping),
            b"SET": CommandSpec("set", 2, 6, self._set),
            b"GET": CommandSpec("get", 1, 1, self._get),
            b"DEL": CommandSpec("del", 1, None, self._delete),
            b"EXISTS": CommandSpec("exists", 1, None, self._exists),
            b"MSET": CommandSpec("mset", 2, None, self._mset),
            b"MGET": CommandSpec("mget", 1, None, self._mget),
            b"INCR": CommandSpec("incr", 1, 1, self._incr),
            b"DECR": CommandSpec("decr", 1, 1, self._decr),
            b"INCRBY": CommandSpec("incrby", 2, 2, self._incrby),
            b"EXPIRE": CommandSpec("expire", 2, 2, self._expire),
            b"TTL": CommandSpec("ttl", 1, 1, self._ttl),
            b"PERSIST": CommandSpec("persist", 1, 1, self._persist),
            b"LEASE.GET": CommandSpec("lease.get", 2, 2, self._lease_get),
            b"LEASE.SET": CommandSpec("lease.set", 5, 5, self._lease_set),
            b"INFO": CommandSpec("info", 0, 0, self._info),
            b"HSET": CommandSpec("hset", 3, 3, self._hset),
            b"HGET": CommandSpec("hget", 2, 2, self._hget),
            b"HDEL": CommandSpec("hdel", 2, None, self._hdel),
            b"HGETALL": CommandSpec("hgetall", 1, 1, lambda args: self.store.hash_items(args[0])),
            b"HLEN": CommandSpec(
                "hlen", 1, 1, lambda args: len(self.store.hash_items(args[0])) // 2
            ),
            b"LPUSH": CommandSpec(
                "lpush",
                2,
                None,
                lambda args: self.store.list_push(args[0], tuple(args[1:]), left=True),
            ),
            b"RPUSH": CommandSpec(
                "rpush",
                2,
                None,
                lambda args: self.store.list_push(args[0], tuple(args[1:]), left=False),
            ),
            b"LPOP": CommandSpec(
                "lpop", 1, 1, lambda args: self.store.list_pop(args[0], left=True)
            ),
            b"RPOP": CommandSpec(
                "rpop", 1, 1, lambda args: self.store.list_pop(args[0], left=False)
            ),
            b"LRANGE": CommandSpec("lrange", 3, 3, self._lrange),
            b"LLEN": CommandSpec(
                "llen", 1, 1, lambda args: len(self.store.list_range(args[0], 0, -1))
            ),
            b"SADD": CommandSpec(
                "sadd",
                2,
                None,
                lambda args: self.store.set_update(args[0], tuple(args[1:]), add=True),
            ),
            b"SREM": CommandSpec(
                "srem",
                2,
                None,
                lambda args: self.store.set_update(args[0], tuple(args[1:]), add=False),
            ),
            b"SMEMBERS": CommandSpec(
                "smembers", 1, 1, lambda args: self.store.set_members(args[0])
            ),
            b"SCARD": CommandSpec("scard", 1, 1, lambda args: len(self.store.set_members(args[0]))),
            b"SISMEMBER": CommandSpec(
                "sismember", 2, 2, lambda args: int(self.store.set_contains(args[0], args[1]))
            ),
            b"RATE.LIMIT": CommandSpec("rate.limit", 3, 4, self._rate_limit),
            b"PUBLISH": CommandSpec("publish", 2, 2, lambda args: self.publish(args[0], args[1])),
            b"SUBSCRIBE": CommandSpec(
                "subscribe",
                1,
                None,
                lambda _args: ErrorReply("ERR SUBSCRIBE must be used on a TCP connection"),
            ),
            b"UNSUBSCRIBE": CommandSpec(
                "unsubscribe",
                0,
                None,
                lambda _args: ErrorReply("ERR UNSUBSCRIBE must be used on a TCP connection"),
            ),
        }
        commands[b"DELETE"] = commands[b"DEL"]
        self.registry: Mapping[bytes, CommandSpec] = MappingProxyType(commands)

    def execute(self, arguments: list[bytes]) -> Response:
        """Validate and execute a parsed command, returning a protocol value."""
        self.store.clear_dirty_keys()
        if not arguments:
            self.command_errors += 1
            return ErrorReply("ERR empty command")

        # bytes.upper changes only ASCII letters, leaving non-ASCII names
        # unrecognized. No decoding or interpolation of untrusted input occurs.
        command = self.registry.get(arguments[0].upper())
        if command is None:
            self.command_errors += 1
            return ErrorReply("ERR unknown command")

        operands = arguments[1:]
        if not command.accepts(len(operands)):
            self.command_errors += 1
            return ErrorReply(f"ERR wrong number of arguments for '{command.name}' command")
        self.commands_processed += 1
        try:
            response = command.handler(operands)
        except MemoryLimitError:
            response = ErrorReply("OOM command not allowed under configured memory limit")
        except TypeError:
            response = ErrorReply(
                "WRONGTYPE operation against a key holding the wrong kind of value"
            )
        if isinstance(response, ErrorReply):
            self.command_errors += 1
        return response

    def _ping(self, operands: Sequence[bytes]) -> Response:
        return operands[0] if operands else SimpleString(b"PONG")

    def _set(self, operands: Sequence[bytes]) -> Response:
        ex_seconds: int | None = None
        nx = False
        xx = False
        index = 2
        while index < len(operands):
            option = operands[index].upper()
            if option == b"EX" and ex_seconds is None and index + 1 < len(operands):
                parsed = self._parse_int(operands[index + 1])
                if parsed is None or parsed <= 0:
                    return ErrorReply("ERR invalid expire time in 'set' command")
                ex_seconds = parsed
                index += 2
            elif option == b"NX" and not nx:
                nx = True
                index += 1
            elif option == b"XX" and not xx:
                xx = True
                index += 1
            else:
                return ErrorReply("ERR syntax error")
        if nx and xx:
            return ErrorReply("ERR NX and XX options are mutually exclusive")
        stored = self.store.set(operands[0], operands[1], ex_seconds=ex_seconds, nx=nx, xx=xx)
        return SimpleString(b"OK") if stored else None

    def _get(self, operands: Sequence[bytes]) -> Response:
        try:
            return self.store.typed_get(operands[0], "string")
        except TypeError:
            return ErrorReply("WRONGTYPE operation against a key holding the wrong kind of value")

    def _hset(self, operands: Sequence[bytes]) -> Response:
        return self.store.hash_set(*operands)

    def _hget(self, operands: Sequence[bytes]) -> Response:
        return self.store.hash_get(*operands)

    def _hdel(self, operands: Sequence[bytes]) -> Response:
        return self.store.hash_delete(operands[0], *operands[1:])

    def _lrange(self, operands: Sequence[bytes]) -> Response:
        start, stop = (self._parse_int(value) for value in operands[1:])
        if start is None or stop is None:
            return ErrorReply("ERR value is not an integer or out of range")
        return self.store.list_range(operands[0], start, stop)

    def _rate_limit(self, operands: Sequence[bytes]) -> Response:
        capacity = self._parse_int(operands[1])
        try:
            refill = float(operands[2])
            cost = 1 if len(operands) == 3 else self._parse_int(operands[3])
            if capacity is None or cost is None:
                raise ValueError
            allowed, remaining_milli, retry_ms = self.limiter.check(
                operands[0], capacity, refill, cost
            )
        except (ValueError, OverflowError):
            return ErrorReply("ERR invalid rate limit parameters")
        return [SimpleString(b"ALLOWED" if allowed else b"DENIED"), remaining_milli, retry_ms]

    def _delete(self, operands: Sequence[bytes]) -> Response:
        return self.store.delete(*operands)

    def _exists(self, operands: Sequence[bytes]) -> Response:
        return self.store.exists(*operands)

    def _mset(self, operands: Sequence[bytes]) -> Response:
        if len(operands) % 2:
            return ErrorReply("ERR wrong number of arguments for 'mset' command")
        pairs = list(zip(operands[::2], operands[1::2], strict=True))
        self.store.mset(pairs)
        return SimpleString(b"OK")

    def _mget(self, operands: Sequence[bytes]) -> Response:
        return self.store.mget(tuple(operands))

    @staticmethod
    def _parse_int(value: bytes) -> int | None:
        try:
            parsed = int(value)
        except ValueError:
            return None
        canonical = str(parsed).encode()
        if value != canonical and not (value.startswith(b"+") and value[1:] == canonical):
            return None
        if not MIN_INT64 <= parsed <= MAX_INT64:
            return None
        return parsed

    def _counter(self, key: bytes, amount: int) -> Response:
        try:
            return self.store.increment(key, amount)
        except InvalidIntegerError:
            return ErrorReply("ERR value is not an integer or out of range")
        except IntegerOverflowError:
            return ErrorReply("ERR increment or decrement would overflow")

    def _incr(self, operands: Sequence[bytes]) -> Response:
        return self._counter(operands[0], 1)

    def _decr(self, operands: Sequence[bytes]) -> Response:
        return self._counter(operands[0], -1)

    def _incrby(self, operands: Sequence[bytes]) -> Response:
        amount = self._parse_int(operands[1])
        if amount is None:
            return ErrorReply("ERR value is not an integer or out of range")
        return self._counter(operands[0], amount)

    def _expire(self, operands: Sequence[bytes]) -> Response:
        seconds = self._parse_int(operands[1])
        if seconds is None:
            return ErrorReply("ERR value is not an integer or out of range")
        return self.store.expire(operands[0], seconds)

    def _ttl(self, operands: Sequence[bytes]) -> Response:
        return self.store.ttl(operands[0])

    def _persist(self, operands: Sequence[bytes]) -> Response:
        return self.store.persist(operands[0])

    def _lease_get(self, operands: Sequence[bytes]) -> Response:
        milliseconds = self._parse_int(operands[1])
        if milliseconds is None or not 1 <= milliseconds <= 60_000:
            return ErrorReply("ERR lease milliseconds must be between 1 and 60000")
        result = self.store.lease_get(operands[0], milliseconds)
        if result.status == "value":
            return [SimpleString(b"VALUE"), result.value]
        if result.status == "lease":
            return [SimpleString(b"LEASE"), result.token]
        return [SimpleString(b"RETRY"), result.retry_ms]

    def _lease_set(self, operands: Sequence[bytes]) -> Response:
        if operands[3].upper() != b"EX":
            return ErrorReply("ERR syntax error")
        seconds = self._parse_int(operands[4])
        if seconds is None or seconds <= 0:
            return ErrorReply("ERR invalid expire time in 'lease.set' command")
        stored = self.store.lease_set(operands[0], operands[1], operands[2], seconds)
        return SimpleString(b"OK" if stored else b"STALE")

    def _info(self, operands: Sequence[bytes]) -> Response:
        metrics = {
            "keys": len(self.store),
            "memory_bytes": self.store.memory_bytes,
            "commands_processed": self.commands_processed,
            "command_errors": self.command_errors,
            **self.store.stats,
            **self.metrics_snapshot(),
        }
        return "\r\n".join(f"{key}:{value}" for key, value in metrics.items()).encode()

    def mutated_keys(self, arguments: list[bytes], response: Response) -> tuple[bytes, ...]:
        """Return keys whose final state should be appended to persistence."""
        return self.store.take_dirty_keys()
