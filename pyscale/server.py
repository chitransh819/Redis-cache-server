"""Async TCP transport; command handlers own synchronous storage operations."""

from __future__ import annotations

import argparse
import asyncio
import hmac
import logging
import math
import os
import signal
import sys
import time
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass, field

from pyscale.commands import CommandDispatcher
from pyscale.metrics import ServerMetrics
from pyscale.persistence import AppendOnlyFile, PersistenceError
from pyscale.protocol import (
    ErrorReply,
    Limits,
    ProtocolError,
    SimpleString,
    encode_response,
    read_command,
)
from pyscale.storage import MemoryStore

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 6380
    max_clients: int = 128
    request_timeout: float = 30.0
    write_timeout: float = 30.0
    limits: Limits = field(default_factory=Limits)
    max_items: int | None = None
    max_memory_bytes: int | None = None
    eviction_policy: str = "noeviction"
    expiry_cleanup_interval: float = 1.0
    expiry_cleanup_batch: int = 100
    aof_path: str | None = None
    durability: str = "everysec"
    aof_compact_bytes: int = 64 * 1024 * 1024
    password: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.host, str) or not self.host:
            raise ValueError("host must be a nonempty string")
        if type(self.port) is not int or not 0 <= self.port <= 65535:
            raise ValueError("port must be between 0 and 65535")
        if type(self.max_clients) is not int or self.max_clients <= 0:
            raise ValueError("max_clients must be positive")
        for name in ("request_timeout", "write_timeout"):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be positive and finite")
        for name in ("max_items", "max_memory_bytes"):
            value = getattr(self, name)
            if value is not None and (type(value) is not int or value <= 0):
                raise ValueError(f"{name} must be positive")
        if self.eviction_policy not in {"noeviction", "allkeys-lru"}:
            raise ValueError("eviction_policy must be 'noeviction' or 'allkeys-lru'")
        if not math.isfinite(self.expiry_cleanup_interval) or self.expiry_cleanup_interval <= 0:
            raise ValueError("expiry_cleanup_interval must be positive and finite")
        if type(self.expiry_cleanup_batch) is not int or self.expiry_cleanup_batch <= 0:
            raise ValueError("expiry_cleanup_batch must be positive")
        if self.durability not in {"always", "everysec", "os"}:
            raise ValueError("durability must be 'always', 'everysec', or 'os'")
        if type(self.aof_compact_bytes) is not int or self.aof_compact_bytes <= 0:
            raise ValueError("aof_compact_bytes must be positive")
        if self.password is not None and (not self.password or len(self.password) < 16):
            raise ValueError("password must contain at least 16 characters")


class PyScaleServer:
    """One event loop owns one authoritative store and its client connections."""

    def __init__(self, config: ServerConfig | None = None) -> None:
        self.config = config or ServerConfig()
        self.store = MemoryStore(
            max_items=self.config.max_items,
            max_memory_bytes=self.config.max_memory_bytes,
            eviction_policy=self.config.eviction_policy,
        )
        self.metrics = ServerMetrics()
        self._subscriptions: dict[bytes, set[asyncio.Queue[bytes]]] = {}
        self.dispatcher = CommandDispatcher(
            self.store, lambda: self.metrics.snapshot(self.active_clients), publish=self._publish
        )
        self.persistence = (
            AppendOnlyFile(self.config.aof_path, self.config.durability)
            if self.config.aof_path is not None
            else None
        )
        self._persistence_lock = asyncio.Lock()
        self._server: asyncio.Server | None = None
        self._writers: set[asyncio.StreamWriter] = set()
        self._tasks: set[asyncio.Task[None]] = set()
        self._active_clients = 0
        self._closing = False
        self._maintenance_task: asyncio.Task[None] | None = None

    @property
    def active_clients(self) -> int:
        return self._active_clients

    @property
    def port(self) -> int:
        if self._server is None or not self._server.sockets:
            raise RuntimeError("server is not listening")
        return int(self._server.sockets[0].getsockname()[1])

    async def start(self) -> None:
        if self._server is not None:
            raise RuntimeError("server is already started")
        if self._closing:
            raise RuntimeError("a closed server instance cannot be restarted")
        if self.persistence is not None:
            await self.persistence.recover(self.store)
        self._server = await asyncio.start_server(
            self._accept,
            self.config.host,
            self.config.port,
            limit=max(self.config.limits.max_line_bytes + 2, 4096),
            backlog=self.config.max_clients,
        )
        self._maintenance_task = asyncio.create_task(self._maintenance_loop())

    async def _maintenance_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(self.config.expiry_cleanup_interval)
                self.store.cleanup_expired(self.config.expiry_cleanup_batch)
                if self.persistence is not None and self.config.durability == "everysec":
                    async with self._persistence_lock:
                        await self.persistence.flush()
        except asyncio.CancelledError:
            raise
        except PersistenceError:
            logger.error("Persistence maintenance failed")

    def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        # The callback contains no await: admission cannot race with another callback.
        if self._closing or self._active_clients >= self.config.max_clients:
            self.metrics.connection_rejected()
            writer.write(encode_response(ErrorReply("ERR maximum number of clients reached")))
            writer.close()
            return
        self._active_clients += 1
        self.metrics.connection_opened()
        self._writers.add(writer)
        writer.transport.set_write_buffer_limits(high=65536, low=16384)
        task = asyncio.create_task(self._handle_client(reader, writer))
        self._tasks.add(task)
        task.add_done_callback(lambda finished: self._client_finished(finished, writer))

    def _client_finished(self, task: asyncio.Task[None], writer: asyncio.StreamWriter) -> None:
        # Also runs when shutdown cancels a task before its coroutine starts.
        self._tasks.discard(task)
        if writer in self._writers:
            self._writers.discard(writer)
            self._active_clients -= 1
        writer.close()

    async def _send_error(self, writer: asyncio.StreamWriter, message: str) -> None:
        with suppress(ConnectionError, OSError, TimeoutError):
            writer.write(encode_response(ErrorReply(message)))
            await asyncio.wait_for(writer.drain(), self.config.write_timeout)

    def _publish(self, channel: bytes, message: bytes) -> int:
        subscribers = tuple(self._subscriptions.get(channel, ()))
        for queue in subscribers:
            try:
                queue.put_nowait(encode_response([b"message", channel, message]))
            except asyncio.QueueFull:
                self.metrics.pubsub_dropped += 1
        return len(subscribers)

    async def _pubsub_sender(
        self, queue: asyncio.Queue[bytes], writer: asyncio.StreamWriter
    ) -> None:
        while True:
            frame = await queue.get()
            writer.write(frame)
            await asyncio.wait_for(writer.drain(), self.config.write_timeout)

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=256)
        channels: set[bytes] = set()
        sender: asyncio.Task[None] | None = None
        authenticated = self.config.password is None
        try:
            while not self._closing:
                try:
                    # Deadline covers the whole request, including idle time and slow fragments.
                    arguments = await asyncio.wait_for(
                        read_command(reader, self.config.limits), self.config.request_timeout
                    )
                except EOFError:
                    break
                except ProtocolError:
                    await self._send_error(
                        writer, "ERR Protocol error: invalid or oversized request"
                    )
                    break
                except TimeoutError:
                    await self._send_error(writer, "ERR request timeout")
                    break
                started = time.perf_counter()
                command_name_bytes = arguments[0].upper() if arguments else b""
                suppress_response = False
                if command_name_bytes == b"AUTH":
                    valid = (
                        len(arguments) == 2
                        and self.config.password is not None
                        and hmac.compare_digest(arguments[1], self.config.password.encode())
                    )
                    authenticated = valid
                    response = SimpleString(b"OK") if valid else ErrorReply("ERR invalid password")
                elif not authenticated:
                    response = ErrorReply("NOAUTH authentication required")
                elif command_name_bytes in {b"SUBSCRIBE", b"UNSUBSCRIBE"}:
                    if command_name_bytes == b"SUBSCRIBE" and len(arguments) < 2:
                        response = ErrorReply(
                            "ERR wrong number of arguments for 'subscribe' command"
                        )
                    else:
                        if sender is None:
                            sender = asyncio.create_task(self._pubsub_sender(queue, writer))
                        if command_name_bytes == b"SUBSCRIBE":
                            for channel in arguments[1:]:
                                channels.add(channel)
                                self._subscriptions.setdefault(channel, set()).add(queue)
                                writer.write(
                                    encode_response([b"subscribe", channel, len(channels)])
                                )
                            response = None
                            suppress_response = True
                        else:
                            selected = arguments[1:] if len(arguments) > 1 else tuple(channels)
                            for channel in selected:
                                channels.discard(channel)
                                members = self._subscriptions.get(channel)
                                if members is not None:
                                    members.discard(queue)
                                    if not members:
                                        self._subscriptions.pop(channel, None)
                                writer.write(
                                    encode_response([b"unsubscribe", channel, len(channels)])
                                )
                            response = None
                            suppress_response = True
                else:
                    response = self.dispatcher.execute(arguments)
                command_spec = self.dispatcher.registry.get(arguments[0].upper())
                command_name = "unknown" if command_spec is None else command_spec.name
                if command_name_bytes != b"AUTH":
                    self.metrics.observe_command(
                        command_name, (time.perf_counter() - started) * 1000
                    )
                keys = self.dispatcher.mutated_keys(arguments, response)
                if self.persistence is not None and keys:
                    try:
                        async with self._persistence_lock:
                            await self.persistence.record_keys(self.store, keys)
                            if self.persistence.size_bytes >= self.config.aof_compact_bytes:
                                await self.persistence.compact(self.store)
                    except PersistenceError:
                        logger.error("Persistence write failed")
                        response = ErrorReply("ERR persistence write failed")
                if not suppress_response:
                    writer.write(encode_response(response))
                    await asyncio.wait_for(writer.drain(), self.config.write_timeout)
        except (ConnectionError, OSError, TimeoutError):
            pass
        except Exception:
            # Do not log command arguments or values, including exception contents.
            logger.error("Unexpected connection failure; closing client")
            await self._send_error(writer, "ERR internal server error")
        finally:
            for channel in channels:
                members = self._subscriptions.get(channel)
                if members is not None:
                    members.discard(queue)
                    if not members:
                        self._subscriptions.pop(channel, None)
            if sender is not None:
                sender.cancel()
                await asyncio.gather(sender, return_exceptions=True)
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), self.config.write_timeout)
            except (ConnectionError, OSError, TimeoutError):
                writer.transport.abort()

    async def close(self) -> None:
        self._closing = True
        if self._maintenance_task is not None:
            self._maintenance_task.cancel()
            await asyncio.gather(self._maintenance_task, return_exceptions=True)
            self._maintenance_task = None
        if self._server is not None:
            self._server.close()
        # Cancel idle/partial readers; successful synchronous mutations already finished.
        tasks = tuple(self._tasks)
        for writer in tuple(self._writers):
            writer.close()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if self._server is not None:
            await self._server.wait_closed()
            self._server = None
        if self.persistence is not None:
            try:
                async with self._persistence_lock:
                    await self.persistence.close()
            except PersistenceError:
                logger.error("Unable to close persistence log cleanly")

    async def __aenter__(self) -> PyScaleServer:
        await self.start()
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()


async def serve(config: ServerConfig) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    installed: list[signal.Signals] = []
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
            installed.append(sig)
        except (NotImplementedError, RuntimeError):
            # On Windows asyncio.run handles Ctrl+C by cancelling the main task.
            pass
    try:
        async with PyScaleServer(config) as server:
            print(f"PyScale running on {config.host}:{server.port}", flush=True)
            await stop.wait()
    finally:
        for sig in installed:
            loop.remove_signal_handler(sig)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the PyScale in-memory TCP server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=6380)
    parser.add_argument("--max-clients", type=int, default=128)
    parser.add_argument("--request-timeout", type=float, default=30.0)
    parser.add_argument("--write-timeout", type=float, default=30.0)
    parser.add_argument("--max-bulk-bytes", type=int, default=1_048_576)
    parser.add_argument("--max-frame-bytes", type=int, default=4_194_304)
    parser.add_argument("--max-arguments", type=int, default=1024)
    parser.add_argument("--max-line-bytes", type=int, default=128)
    parser.add_argument("--max-items", type=int)
    parser.add_argument("--max-memory-bytes", type=int)
    parser.add_argument(
        "--eviction-policy", choices=("noeviction", "allkeys-lru"), default="noeviction"
    )
    parser.add_argument("--expiry-cleanup-interval", type=float, default=1.0)
    parser.add_argument("--expiry-cleanup-batch", type=int, default=100)
    parser.add_argument("--aof-path")
    parser.add_argument("--durability", choices=("always", "everysec", "os"), default="everysec")
    parser.add_argument("--aof-compact-bytes", type=int, default=64 * 1024 * 1024)
    parser.add_argument("--password-env", default="PYSCALE_PASSWORD")
    args = parser.parse_args(argv)
    try:
        limits = Limits(
            max_bulk_bytes=args.max_bulk_bytes,
            max_frame_bytes=args.max_frame_bytes,
            max_arguments=args.max_arguments,
            max_line_bytes=args.max_line_bytes,
        )
        config = ServerConfig(
            host=args.host,
            port=args.port,
            max_clients=args.max_clients,
            request_timeout=args.request_timeout,
            write_timeout=args.write_timeout,
            limits=limits,
            max_items=args.max_items,
            max_memory_bytes=args.max_memory_bytes,
            eviction_policy=args.eviction_policy,
            expiry_cleanup_interval=args.expiry_cleanup_interval,
            expiry_cleanup_batch=args.expiry_cleanup_batch,
            aof_path=args.aof_path,
            durability=args.durability,
            aof_compact_bytes=args.aof_compact_bytes,
            password=os.environ.get(args.password_env),
        )
    except ValueError as exc:
        parser.error(str(exc))
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    try:
        asyncio.run(serve(config))
    except KeyboardInterrupt:
        return 0
    except OSError as exc:
        print(f"Unable to start PyScale: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
