"""A bounded, binary-safe subset of the Redis Serialization Protocol (RESP2).

Command frames must be nonempty arrays of non-null bulk strings. A frame budget
includes every header, payload byte, and CRLF. Line limits include their CRLF.
No reader call requests more bytes than remain in that budget.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass


class ProtocolError(ValueError):
    """A malformed, truncated, or oversized RESP frame."""


@dataclass(frozen=True, slots=True)
class SimpleString:
    value: bytes


@dataclass(frozen=True, slots=True)
class ErrorReply:
    message: str


type Response = bytes | int | None | SimpleString | ErrorReply | list[Response]


@dataclass(frozen=True, slots=True)
class Limits:
    max_bulk_bytes: int = 1_048_576
    max_frame_bytes: int = 4_194_304
    max_arguments: int = 1024
    max_line_bytes: int = 128

    def __post_init__(self) -> None:
        for name in self.__dataclass_fields__:
            value = getattr(self, name)
            if type(value) is not int or value <= 0:
                raise ValueError(f"{name} must be a positive integer")


DEFAULT_LIMITS = Limits()


class _FrameReader:
    def __init__(self, reader: asyncio.StreamReader, limits: Limits) -> None:
        self.reader = reader
        self.limits = limits
        self.used = 0
        self.response_items = 0

    async def take(self, size: int, *, clean_eof: bool = False) -> bytes:
        if size > self.limits.max_frame_bytes - self.used:
            raise ProtocolError("frame exceeds maximum size")
        try:
            result = await self.reader.readexactly(size)
        except asyncio.IncompleteReadError as exc:
            if clean_eof and not exc.partial:
                raise EOFError("connection closed") from exc
            raise ProtocolError("truncated frame") from exc
        self.used += size
        return result

    async def line(self, *, clean_eof: bool = False) -> bytes:
        # Bytewise headers bound allocation even when StreamReader's own limit
        # is much larger. Bulk payloads are read in one bounded operation.
        value = bytearray()
        while True:
            if len(value) >= self.limits.max_line_bytes:
                raise ProtocolError("line exceeds maximum size")
            byte = await self.take(1, clean_eof=clean_eof and not value)
            value.extend(byte)
            if byte == b"\n":
                if len(value) < 2 or value[-2] != 13:
                    raise ProtocolError("line must end with CRLF")
                return bytes(value[:-2])
            if len(value) > 1 and value[-2] == 13:
                raise ProtocolError("carriage return must be followed by LF")

    async def bulk(self, size: int) -> bytes:
        if size > self.limits.max_bulk_bytes:
            raise ProtocolError("bulk string exceeds maximum size")
        payload = await self.take(size + 2)
        if not payload.endswith(b"\r\n"):
            raise ProtocolError("bulk string must end with CRLF")
        return payload[:-2]


def _unsigned(value: bytes) -> int:
    if not value or not value.isdigit():
        raise ProtocolError("expected a nonnegative decimal length")
    try:
        return int(value)
    except ValueError as exc:
        raise ProtocolError("decimal length exceeds interpreter limit") from exc


async def read_command(
    reader: asyncio.StreamReader, limits: Limits = DEFAULT_LIMITS
) -> list[bytes]:
    """Read one command, preserving any following pipelined command.

    EOFError means the peer closed between frames. EOF partway through a frame
    is a ProtocolError; callers must close that connection after such an error.
    """
    frame = _FrameReader(reader, limits)
    header = await frame.line(clean_eof=True)
    if not header.startswith(b"*"):
        raise ProtocolError("command must be an array of bulk strings")
    count = _unsigned(header[1:])
    if not 1 <= count <= limits.max_arguments:
        raise ProtocolError("invalid argument count")
    if count * 6 > limits.max_frame_bytes - frame.used:
        raise ProtocolError("arguments exceed maximum frame size")
    arguments = []
    for _ in range(count):
        header = await frame.line()
        if not header.startswith(b"$"):
            raise ProtocolError("command arguments must be non-null bulk strings")
        arguments.append(await frame.bulk(_unsigned(header[1:])))
    return arguments


async def read_response(reader: asyncio.StreamReader, limits: Limits = DEFAULT_LIMITS) -> Response:
    """Decode one RESP2 reply with a depth cap and aggregate array-item budget.

    Every array's declared child count consumes max_arguments, including nested
    arrays. This prevents small nested frames from allocating oversized lists.
    """
    frame = _FrameReader(reader, limits)

    async def read(depth: int = 0) -> Response:
        if depth > 32:
            raise ProtocolError("response nesting exceeds maximum depth")
        header = await frame.line(clean_eof=depth == 0)
        if not header:
            raise ProtocolError("empty response header")
        kind, value = header[:1], header[1:]
        if kind == b"+":
            return SimpleString(value)
        if kind == b"-":
            try:
                return ErrorReply(value.decode("utf-8"))
            except UnicodeDecodeError as exc:
                raise ProtocolError("error response is not UTF-8") from exc
        if kind == b":":
            digits = value[1:] if value[:1] in (b"-", b"+") else value
            if not digits or not digits.isdigit():
                raise ProtocolError("invalid integer response")
            if len(digits) > 20:
                raise ProtocolError("integer response exceeds signed 64-bit range")
            number = int(value)
            if not -(2**63) <= number < 2**63:
                raise ProtocolError("integer response exceeds signed 64-bit range")
            return number
        if kind == b"$":
            return None if value == b"-1" else await frame.bulk(_unsigned(value))
        if kind == b"*":
            if value == b"-1":
                return None
            count = _unsigned(value)
            frame.response_items += count
            if frame.response_items > limits.max_arguments:
                raise ProtocolError("response exceeds maximum aggregate array items")
            if count * 3 > limits.max_frame_bytes - frame.used:
                raise ProtocolError("response array exceeds maximum frame size")
            return [await read(depth + 1) for _ in range(count)]
        raise ProtocolError("unknown response type")

    return await read()


def encode_command(arguments: Sequence[bytes]) -> bytes:
    """Encode a nonempty, binary-safe command array."""
    if not arguments:
        raise ValueError("a command requires at least one argument")
    chunks = [b"*" + str(len(arguments)).encode("ascii") + b"\r\n"]
    for argument in arguments:
        if not isinstance(argument, bytes):
            raise TypeError("command arguments must be bytes")
        chunks.extend((b"$" + str(len(argument)).encode("ascii") + b"\r\n", argument, b"\r\n"))
    return b"".join(chunks)


def encode_response(value: Response) -> bytes:
    """Encode supported reply values, rejecting line-break injection."""
    if value is None:
        return b"$-1\r\n"
    if isinstance(value, bytes):
        return b"$" + str(len(value)).encode("ascii") + b"\r\n" + value + b"\r\n"
    if type(value) is int:
        if not -(2**63) <= value < 2**63:
            raise ValueError("integer response exceeds signed 64-bit range")
        return b":" + str(value).encode("ascii") + b"\r\n"
    if isinstance(value, (SimpleString, ErrorReply)):
        payload = value.value if isinstance(value, SimpleString) else value.message.encode("utf-8")
        if not isinstance(payload, bytes):
            raise TypeError("simple strings must contain bytes")
        if b"\r" in payload or b"\n" in payload:
            raise ValueError("simple strings and errors cannot contain CR or LF")
        return (b"+" if isinstance(value, SimpleString) else b"-") + payload + b"\r\n"
    if isinstance(value, list):
        return (
            b"*"
            + str(len(value)).encode("ascii")
            + b"\r\n"
            + b"".join(encode_response(item) for item in value)
        )
    raise TypeError(f"unsupported response type: {type(value).__name__}")
