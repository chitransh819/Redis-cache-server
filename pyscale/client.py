"""Persistent async client and a small interactive/one-shot PyScale CLI."""

from __future__ import annotations

import argparse
import asyncio
import math
import os
import shlex
import sys

from pyscale.protocol import (
    ErrorReply,
    ProtocolError,
    Response,
    SimpleString,
    encode_command,
    read_response,
)


class AsyncClient:
    """Serialize exchanges on one connection; never replay a failed command.

    A failed exchange closes the connection because its reply position is
    uncertain. A later explicit execute() call can establish a new connection.
    """

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 6380,
        timeout: float = 5.0,
        password: str | None = None,
    ) -> None:
        if not isinstance(host, str) or not host:
            raise ValueError("host must be a nonempty string")
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("port must be between 1 and 65535")
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout)
            or timeout <= 0
        ):
            raise ValueError("timeout must be a positive finite number")
        self.host = host
        self.port = port
        self.timeout = timeout
        self.password = password
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._lock = asyncio.Lock()

    async def __aenter__(self) -> AsyncClient:
        await self.connect()
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.close()

    async def connect(self) -> None:
        async with self._lock:
            await self._connect()

    async def _connect(self) -> None:
        if self._writer is None:
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port), self.timeout
            )
            if self.password is not None:
                self._writer.write(encode_command([b"AUTH", self.password.encode()]))
                await self._writer.drain()
                response = await asyncio.wait_for(read_response(self._reader), self.timeout)
                if isinstance(response, ErrorReply):
                    await self._disconnect()
                    raise PermissionError("PyScale authentication failed")

    async def close(self) -> None:
        async with self._lock:
            await self._disconnect()

    async def _disconnect(self) -> None:
        writer, self._writer, self._reader = self._writer, None, None
        if writer is not None:
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), min(self.timeout, 1.0))
            except (OSError, TimeoutError):
                writer.transport.abort()

    async def execute(self, *args: bytes | str) -> Response:
        arguments = []
        for arg in args:
            if not isinstance(arg, (bytes, str)):
                raise TypeError("command arguments must be bytes or strings")
            arguments.append(arg.encode("utf-8") if isinstance(arg, str) else arg)
        payload = encode_command(arguments)
        async with self._lock:
            await self._connect()
            try:
                return await asyncio.wait_for(self._exchange(payload), self.timeout)
            except (OSError, EOFError, ProtocolError, TimeoutError, asyncio.CancelledError):
                await self._disconnect()
                raise

    async def subscribe(self, *channels: bytes | str) -> list[Response]:
        """Subscribe this connection; use read_pubsub_message for later pushes."""
        if not channels:
            raise ValueError("at least one channel is required")
        encoded = [
            channel.encode() if isinstance(channel, str) else channel for channel in channels
        ]
        async with self._lock:
            await self._connect()
            assert self._writer is not None and self._reader is not None
            self._writer.write(encode_command([b"SUBSCRIBE", *encoded]))
            await self._writer.drain()
            try:
                return [
                    await asyncio.wait_for(read_response(self._reader), self.timeout)
                    for _ in encoded
                ]
            except (OSError, EOFError, ProtocolError, TimeoutError, asyncio.CancelledError):
                await self._disconnect()
                raise

    async def read_pubsub_message(self) -> Response:
        """Read the next unsolicited Pub/Sub frame from a subscribed connection."""
        async with self._lock:
            if self._reader is None or self._writer is None:
                raise RuntimeError("connect and subscribe before reading Pub/Sub messages")
            try:
                return await asyncio.wait_for(read_response(self._reader), self.timeout)
            except (OSError, EOFError, ProtocolError, TimeoutError, asyncio.CancelledError):
                await self._disconnect()
                raise

    async def unsubscribe(self, *channels: bytes | str) -> list[Response]:
        """Unsubscribe named channels on an active subscribed connection."""
        if not channels:
            raise ValueError("at least one channel is required")
        encoded = [
            channel.encode() if isinstance(channel, str) else channel for channel in channels
        ]
        async with self._lock:
            if self._reader is None or self._writer is None:
                raise RuntimeError("connect and subscribe before unsubscribing")
            self._writer.write(encode_command([b"UNSUBSCRIBE", *encoded]))
            await self._writer.drain()
            try:
                return [
                    await asyncio.wait_for(read_response(self._reader), self.timeout)
                    for _ in encoded
                ]
            except (OSError, EOFError, ProtocolError, TimeoutError, asyncio.CancelledError):
                await self._disconnect()
                raise

    async def _exchange(self, payload: bytes) -> Response:
        assert self._writer is not None and self._reader is not None
        self._writer.write(payload)
        await self._writer.drain()
        return await read_response(self._reader)


def parse_input(line: str) -> list[str]:
    """Parse shell-like quoting, retaining empty quoted arguments."""
    return shlex.split(line, comments=False, posix=True)


def _escape(value: bytes) -> str:
    escaped = []
    special = {9: "\\t", 10: "\\n", 13: "\\r", 34: '\\"', 92: "\\\\"}
    for byte in value:
        escaped.append(special.get(byte, chr(byte) if 32 <= byte < 127 else f"\\x{byte:02x}"))
    return "".join(escaped)


def render_response(value: Response) -> str:
    if value is None:
        return "(nil)"
    if isinstance(value, SimpleString):
        return _escape(value.value)
    if isinstance(value, ErrorReply):
        return "(error) " + _escape(value.message.encode("utf-8"))
    if isinstance(value, bytes):
        return '"' + _escape(value) + '"'
    if type(value) is int:
        return f"(integer) {value}"
    if isinstance(value, list):
        if not value:
            return "(empty array)"
        return "\n".join(
            f"{index}) " + render_response(item).replace("\n", "\n   ")
            for index, item in enumerate(value, 1)
        )
    raise TypeError("unsupported response type")


async def run_cli(options: argparse.Namespace) -> int:
    try:
        async with AsyncClient(
            options.host,
            options.port,
            options.timeout,
            getattr(options, "password", None),
        ) as client:
            if options.command:
                reply = await client.execute(*options.command)
                print(render_response(reply))
                return 1 if isinstance(reply, ErrorReply) else 0
            status = 0
            while True:
                try:
                    # input() remains on the main thread so Ctrl+C/EOF closes
                    # the connection without leaving a blocked executor thread.
                    line = input(f"{options.host}:{options.port}> ")  # noqa: ASYNC250
                except EOFError:
                    print()
                    return status
                try:
                    command = parse_input(line)
                except ValueError as exc:
                    print(f"Input error: {exc}", file=sys.stderr)
                    status = 2
                    continue
                if not command:
                    continue
                if len(command) == 1 and command[0].upper() in ("QUIT", "EXIT"):
                    return status
                reply = await client.execute(*command)
                print(render_response(reply))
                if isinstance(reply, ErrorReply) and status == 0:
                    status = 1
    except (OSError, EOFError, ProtocolError, TimeoutError, ValueError) as exc:
        detail = str(exc) or type(exc).__name__
        print(f"Connection/input error: {detail}", file=sys.stderr)
        return 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Connect to a PyScale server (RESP2).")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=6380)
    parser.add_argument("--password-env", default="PYSCALE_PASSWORD")
    parser.add_argument(
        "--timeout", type=float, default=5.0, help="connect/exchange timeout in seconds"
    )
    parser.add_argument(
        "command", nargs=argparse.REMAINDER, help="command and arguments; omit for interactive mode"
    )
    options = parser.parse_args(argv)
    options.password = os.environ.get(options.password_env)
    if options.command[:1] == ["--"]:
        options.command = options.command[1:]
    try:
        return asyncio.run(run_cli(options))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
