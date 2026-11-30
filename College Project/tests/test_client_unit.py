import argparse
import asyncio
import contextlib
import io
import unittest
from unittest.mock import AsyncMock, Mock, patch

from pyscale.client import AsyncClient, parse_input, render_response, run_cli
from pyscale.protocol import ErrorReply, ProtocolError, SimpleString, encode_command


def fake_connection(payload=b"", *, eof=False):
    reader = asyncio.StreamReader()
    if payload:
        reader.feed_data(payload)
    if eof:
        reader.feed_eof()
    writer = Mock()
    writer.drain = AsyncMock()
    writer.wait_closed = AsyncMock()
    return reader, writer


class ClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_persistent_connection_and_binary_arguments(self):
        reader, writer = fake_connection(b"+OK\r\n$2\r\n\xff\x00\r\n")
        with patch(
            "pyscale.client.asyncio.open_connection", AsyncMock(return_value=(reader, writer))
        ) as connect:
            async with AsyncClient() as client:
                self.assertEqual(
                    await client.execute("SET", "name", b"\xff\x00"), SimpleString(b"OK")
                )
                self.assertEqual(await client.execute("GET", "name"), b"\xff\x00")
            connect.assert_awaited_once_with("127.0.0.1", 6380)
        writer.write.assert_any_call(encode_command([b"SET", b"name", b"\xff\x00"]))
        writer.close.assert_called_once()

    async def test_concurrent_calls_are_serialized(self):
        reader, writer = fake_connection(b":1\r\n:2\r\n:3\r\n")
        with patch(
            "pyscale.client.asyncio.open_connection", AsyncMock(return_value=(reader, writer))
        ):
            async with AsyncClient() as client:
                results = await asyncio.gather(*(client.execute("INCR", "count") for _ in range(3)))
        self.assertEqual(results, [1, 2, 3])
        self.assertEqual(writer.write.call_count, 3)

    async def test_error_reply_keeps_connection_usable(self):
        reader, writer = fake_connection(b"-ERR bad command\r\n+PONG\r\n")
        with patch(
            "pyscale.client.asyncio.open_connection", AsyncMock(return_value=(reader, writer))
        ):
            async with AsyncClient() as client:
                self.assertEqual(await client.execute("BAD"), ErrorReply("ERR bad command"))
                self.assertEqual(await client.execute("PING"), SimpleString(b"PONG"))
                writer.close.assert_not_called()

    async def test_timeout_closes_without_replaying(self):
        reader, writer = fake_connection()
        with patch(
            "pyscale.client.asyncio.open_connection", AsyncMock(return_value=(reader, writer))
        ) as connect:
            client = AsyncClient(timeout=0.01)
            with self.assertRaises(TimeoutError):
                await client.execute("SET", "key", "value")
            self.assertIsNone(client._writer)
            writer.close.assert_called_once()
            writer.write.assert_called_once()
            connect.assert_awaited_once()

    async def test_protocol_failure_closes_connection(self):
        reader, writer = fake_connection(b"?BAD\r\n")
        with patch(
            "pyscale.client.asyncio.open_connection", AsyncMock(return_value=(reader, writer))
        ):
            client = AsyncClient()
            with self.assertRaises(ProtocolError):
                await client.execute("PING")
            writer.close.assert_called_once()

    async def test_eof_closes_connection(self):
        reader, writer = fake_connection(eof=True)
        with patch(
            "pyscale.client.asyncio.open_connection", AsyncMock(return_value=(reader, writer))
        ):
            client = AsyncClient()
            with self.assertRaises(EOFError):
                await client.execute("PING")
            writer.close.assert_called_once()

    async def test_write_failure_closes_without_retry(self):
        reader, writer = fake_connection()
        writer.drain.side_effect = ConnectionResetError("reset")
        with patch(
            "pyscale.client.asyncio.open_connection", AsyncMock(return_value=(reader, writer))
        ) as connect:
            client = AsyncClient()
            with self.assertRaises(ConnectionResetError):
                await client.execute("SET", "key", "value")
            writer.write.assert_called_once()
            writer.close.assert_called_once()
            connect.assert_awaited_once()

    async def test_cancelled_exchange_closes_connection(self):
        reader, writer = fake_connection()
        with patch(
            "pyscale.client.asyncio.open_connection", AsyncMock(return_value=(reader, writer))
        ):
            client = AsyncClient()
            pending = asyncio.create_task(client.execute("PING"))
            for _ in range(20):
                if writer.write.called:
                    break
                await asyncio.sleep(0)
            self.assertTrue(writer.write.called)
            pending.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await pending
            writer.close.assert_called_once()

    async def test_invalid_command_does_not_connect(self):
        with patch("pyscale.client.asyncio.open_connection", AsyncMock()) as connect:
            client = AsyncClient()
            with self.assertRaises(ValueError):
                await client.execute()
            with self.assertRaises(TypeError):
                await client.execute("SET", 1)
            connect.assert_not_called()

    def test_invalid_configuration(self):
        for options in [
            dict(port=0),
            dict(port=65536),
            dict(port=True),
            dict(timeout=0),
            dict(timeout=float("nan")),
            dict(timeout=float("inf")),
            dict(host=""),
        ]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                AsyncClient(**options)


class CliTests(unittest.IsolatedAsyncioTestCase):
    def test_quoted_input_and_empty_value(self):
        self.assertEqual(
            parse_input('SET "user name" "hello world"'), ["SET", "user name", "hello world"]
        )
        self.assertEqual(parse_input('SET key ""'), ["SET", "key", ""])
        self.assertEqual(parse_input("SET key '#tag'"), ["SET", "key", "#tag"])
        self.assertEqual(parse_input("   "), [])
        with self.assertRaises(ValueError):
            parse_input('SET key "unfinished')

    def test_binary_output_is_escaped(self):
        self.assertEqual(render_response(b'a\x00\xff\n\r\t"\\'), '"a\\x00\\xff\\n\\r\\t\\"\\\\"')
        self.assertEqual(render_response(SimpleString(b"PONG")), "PONG")
        self.assertEqual(render_response(None), "(nil)")
        self.assertEqual(render_response(2), "(integer) 2")
        self.assertEqual(render_response(ErrorReply("ERR failed")), "(error) ERR failed")
        self.assertEqual(render_response([]), "(empty array)")
        self.assertEqual(render_response([b"a", None]), '1) "a"\n2) (nil)')

    async def test_one_shot_exit_statuses(self):
        for reply, status in [(SimpleString(b"PONG"), 0), (ErrorReply("ERR unknown"), 1)]:
            mocked = AsyncMock()
            mocked.__aenter__.return_value = mocked
            mocked.execute.return_value = reply
            with (
                self.subTest(reply=reply),
                patch("pyscale.client.AsyncClient", return_value=mocked),
                contextlib.redirect_stdout(io.StringIO()) as output,
            ):
                result = await run_cli(
                    argparse.Namespace(host="127.0.0.1", port=6380, timeout=5.0, command=["PING"])
                )
                self.assertEqual(result, status)
                self.assertIn(render_response(reply), output.getvalue())

    async def test_interactive_quit_is_local_and_quotes_are_preserved(self):
        mocked = AsyncMock()
        mocked.__aenter__.return_value = mocked
        mocked.execute.return_value = SimpleString(b"OK")
        with (
            patch("pyscale.client.AsyncClient", return_value=mocked),
            patch("builtins.input", side_effect=['SET "user name" "hello world"', "QUIT"]),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            status = await run_cli(
                argparse.Namespace(host="127.0.0.1", port=6380, timeout=5.0, command=[])
            )
        self.assertEqual(status, 0)
        mocked.execute.assert_awaited_once_with("SET", "user name", "hello world")

    async def test_input_errors_return_two_and_do_not_send(self):
        mocked = AsyncMock()
        mocked.__aenter__.return_value = mocked
        with (
            patch("pyscale.client.AsyncClient", return_value=mocked),
            patch("builtins.input", side_effect=['SET "unterminated', "EXIT"]),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            status = await run_cli(
                argparse.Namespace(host="127.0.0.1", port=6380, timeout=5.0, command=[])
            )
        self.assertEqual(status, 2)
        mocked.execute.assert_not_called()

    async def test_connection_error_returns_two(self):
        with (
            patch("pyscale.client.AsyncClient", side_effect=ConnectionRefusedError("refused")),
            contextlib.redirect_stderr(io.StringIO()) as output,
        ):
            status = await run_cli(
                argparse.Namespace(host="127.0.0.1", port=6380, timeout=5.0, command=["PING"])
            )
        self.assertEqual(status, 2)
        self.assertIn("refused", output.getvalue())
