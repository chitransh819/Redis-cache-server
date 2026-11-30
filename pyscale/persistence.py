"""Checksummed JSON-lines append-only persistence kept off the event loop."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import threading
from pathlib import Path
from typing import BinaryIO

from pyscale.storage import MemoryStore


class PersistenceError(Exception):
    """Raised for an invalid AOF or an operating-system persistence failure."""


class AppendOnlyFile:
    """Persist final per-key states in a versioned, checksummed JSON-lines log."""

    VERSION = 2

    def __init__(self, path: str | Path, durability: str = "everysec") -> None:
        if durability not in {"always", "everysec", "os"}:
            raise ValueError("durability must be 'always', 'everysec', or 'os'")
        self.path = Path(path)
        self.durability = durability
        self._file: BinaryIO | None = None
        self._lock = threading.Lock()
        self.size_bytes = 0

    @staticmethod
    def _b64(value: bytes) -> str:
        return base64.b64encode(value).decode("ascii")

    @staticmethod
    def _unb64(value: object) -> bytes:
        if not isinstance(value, str):
            raise PersistenceError("invalid base64 field")
        try:
            return base64.b64decode(value, validate=True)
        except (ValueError, TypeError) as exc:
            raise PersistenceError("invalid base64 field") from exc

    @classmethod
    def _encode_record(cls, record: dict[str, object]) -> bytes:
        payload = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
        envelope = {"record": record, "sha256": hashlib.sha256(payload).hexdigest()}
        return json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode() + b"\n"

    @classmethod
    def _set_record(
        cls, key: bytes, value: bytes, expires_at: float | None, kind: str = "string"
    ) -> bytes:
        return cls._encode_record(
            {
                "expires_at": expires_at,
                "key": cls._b64(key),
                "kind": kind,
                "op": "set",
                "v": cls.VERSION,
                "value": cls._b64(value),
            }
        )

    @classmethod
    def _delete_record(cls, key: bytes) -> bytes:
        return cls._encode_record({"key": cls._b64(key), "op": "delete", "v": cls.VERSION})

    def _ensure_open(self) -> BinaryIO:
        if self._file is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._file = self.path.open("ab", buffering=0)
            self.size_bytes = self._file.tell()
        return self._file

    def _append(self, records: list[bytes]) -> None:
        with self._lock:
            file = self._ensure_open()
            payload = b"".join(records)
            file.write(payload)
            self.size_bytes += len(payload)
            if self.durability == "always":
                file.flush()
                os.fsync(file.fileno())

    async def record_keys(self, store: MemoryStore, keys: tuple[bytes, ...]) -> None:
        records: list[bytes] = []
        for key in keys:
            state = store.export_key(key)
            if state is None:
                records.append(self._delete_record(key))
            else:
                _, value, expires_at, kind = state
                records.append(self._set_record(key, value, expires_at, kind))
        if not records:
            return
        try:
            await asyncio.to_thread(self._append, records)
        except OSError as exc:
            raise PersistenceError("unable to append persistence record") from exc

    def _flush(self) -> None:
        with self._lock:
            if self._file is not None:
                self._file.flush()
                os.fsync(self._file.fileno())

    async def flush(self) -> None:
        try:
            await asyncio.to_thread(self._flush)
        except OSError as exc:
            raise PersistenceError("unable to flush persistence log") from exc

    @classmethod
    def _decode_line(cls, line: bytes) -> dict[str, object]:
        try:
            envelope = json.loads(line)
            record = envelope["record"]
            checksum = envelope["sha256"]
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            raise PersistenceError("invalid persistence record") from exc
        if not isinstance(record, dict) or not isinstance(checksum, str):
            raise PersistenceError("invalid persistence record")
        payload = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
        expected = hashlib.sha256(payload).hexdigest()
        if not hmac.compare_digest(expected, checksum):
            raise PersistenceError("persistence checksum mismatch")
        if record.get("v") not in {1, cls.VERSION}:
            raise PersistenceError("unsupported persistence version")
        return record

    def _recover(self) -> list[dict[str, object]]:
        if not self.path.exists():
            return []
        data = self.path.read_bytes()
        complete_length = data.rfind(b"\n") + 1
        if complete_length != len(data):
            with self.path.open("r+b") as file:
                file.truncate(complete_length)
            data = data[:complete_length]
        lines = data.splitlines(keepends=True)
        return [self._decode_line(line) for line in lines if line.strip()]

    async def recover(self, store: MemoryStore) -> int:
        try:
            records = await asyncio.to_thread(self._recover)
        except OSError as exc:
            raise PersistenceError("unable to read persistence log") from exc
        for record in records:
            op = record.get("op")
            key = self._unb64(record.get("key"))
            if op == "delete":
                store.restore_delete(key)
            elif op == "set":
                value = self._unb64(record.get("value"))
                expires_at = record.get("expires_at")
                if expires_at is not None and not isinstance(expires_at, (int, float)):
                    raise PersistenceError("invalid expiration timestamp")
                kind = record.get("kind", "string")
                if kind not in {"string", "hash", "list", "set"}:
                    raise PersistenceError("invalid stored data type")
                store.restore(key, value, expires_at, kind)
            else:
                raise PersistenceError("invalid persistence operation")
        return len(records)

    def _compact(self, entries: list[tuple[bytes, bytes, float | None, str]]) -> None:
        temporary = self.path.with_name(f".{self.path.name}.compact.tmp")
        records = [
            self._set_record(key, value, expires_at, kind)
            for key, value, expires_at, kind in entries
        ]
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with temporary.open("wb") as file:
                for record in records:
                    file.write(record)
                file.flush()
                os.fsync(file.fileno())
            if self._file is not None:
                self._file.close()
                self._file = None
            os.replace(temporary, self.path)
            self.size_bytes = self.path.stat().st_size

    async def compact(self, store: MemoryStore) -> None:
        entries = store.export_entries()
        try:
            await asyncio.to_thread(self._compact, entries)
        except OSError as exc:
            raise PersistenceError("unable to compact persistence log") from exc

    def _close(self) -> None:
        with self._lock:
            if self._file is not None:
                self._file.flush()
                os.fsync(self._file.fileno())
                self._file.close()
                self._file = None

    async def close(self) -> None:
        try:
            await asyncio.to_thread(self._close)
        except OSError as exc:
            raise PersistenceError("unable to close persistence log") from exc
