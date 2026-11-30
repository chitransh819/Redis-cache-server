import asyncio
import unittest

from pyscale.protocol import (
    ErrorReply,
    Limits,
    ProtocolError,
    SimpleString,
    encode_command,
    encode_response,
    read_command,
    read_response,
)


def stream(payload: bytes, *, eof: bool = True) -> asyncio.StreamReader:
    reader = asyncio.StreamReader()
    reader.feed_data(payload)
    if eof:
        reader.feed_eof()
    return reader


class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_binary_command_and_empty_argument_round_trip(self):
        arguments = [b"SET", b"\x00\xff key", b"\r\n*2\r\n$3\r\nGET\x00", b""]
        self.assertEqual(await read_command(stream(encode_command(arguments))), arguments)

    async def test_fragmented_frame(self):
        reader = asyncio.StreamReader()
        arguments = [b"SET", b"name", b"hello\x00world"]

        async def feed():
            for byte in encode_command(arguments):
                reader.feed_data(bytes([byte]))
                await asyncio.sleep(0)
            reader.feed_eof()

        feeder = asyncio.create_task(feed())
        self.assertEqual(await read_command(reader), arguments)
        await feeder

    async def test_pipelining_preserves_next_frame(self):
        reader = stream(encode_command([b"PING"]) + encode_command([b"GET", b"key"]))
        self.assertEqual(await read_command(reader), [b"PING"])
        self.assertEqual(await read_command(reader), [b"GET", b"key"])
        with self.assertRaises(EOFError):
            await read_command(reader)

    async def test_every_truncated_prefix_is_protocol_error(self):
        payload = encode_command([b"SET", b"key", b"value"])
        with self.assertRaises(EOFError):
            await read_command(stream(b""))
        for end in range(1, len(payload)):
            with self.subTest(end=end), self.assertRaises(ProtocolError):
                await read_command(stream(payload[:end]))

    async def test_malformed_commands(self):
        cases = [
            b"PING\r\n",
            b"+PING\r\n",
            b"*0\r\n",
            b"*-1\r\n",
            b"*+1\r\n",
            b"* 1\r\n",
            b"*x\r\n",
            b"*1\n",
            b"*1\rx\n",
            b"*1\r\n+PING\r\n",
            b"*1\r\n*-1\r\n",
            b"*1\r\n$-1\r\n",
            b"*1\r\n$+4\r\nPING\r\n",
            b"*1\r\n$4\r\nPINGxx",
            b"*1\r\n$0\r\n\n\n",
        ]
        for payload in cases:
            with self.subTest(payload=payload), self.assertRaises(ProtocolError):
                await read_command(stream(payload))

    async def test_declared_bulk_rejected_before_waiting_for_payload(self):
        reader = stream(b"*1\r\n$11\r\n", eof=False)
        with self.assertRaisesRegex(ProtocolError, "bulk string exceeds"):
            await asyncio.wait_for(read_command(reader, Limits(max_bulk_bytes=10)), 0.1)

    async def test_frame_budget_rejected_before_waiting_for_payload(self):
        reader = stream(b"*1\r\n$10\r\n", eof=False)
        with self.assertRaisesRegex(ProtocolError, "frame exceeds"):
            await asyncio.wait_for(read_command(reader, Limits(max_frame_bytes=15)), 0.1)

    async def test_exact_frame_and_bulk_boundaries(self):
        payload = encode_command([b"PING"])
        limits = Limits(max_frame_bytes=len(payload), max_bulk_bytes=4)
        self.assertEqual(await read_command(stream(payload), limits), [b"PING"])
        with self.assertRaises(ProtocolError):
            await read_command(stream(payload), Limits(max_frame_bytes=len(payload) - 1))

    async def test_line_limit_bounds_unterminated_header(self):
        reader = stream(b"*1234567", eof=False)
        with self.assertRaisesRegex(ProtocolError, "line exceeds"):
            await asyncio.wait_for(read_command(reader, Limits(max_line_bytes=8)), 0.1)

    async def test_argument_limits(self):
        with self.assertRaisesRegex(ProtocolError, "argument count"):
            await read_command(stream(b"*3\r\n", eof=False), Limits(max_arguments=2))
        with self.assertRaisesRegex(ProtocolError, "frame size"):
            await read_command(stream(b"*3\r\n", eof=False), Limits(max_frame_bytes=20))

    async def test_response_round_trips(self):
        replies = [
            None,
            b"",
            b"\xff\x00\r\n",
            0,
            -1,
            2**63 - 1,
            -(2**63),
            SimpleString(b"OK"),
            ErrorReply("ERR unknown command"),
            [],
            [b"one", None, [1, SimpleString(b"OK")]],
        ]
        for reply in replies:
            with self.subTest(reply=reply):
                self.assertEqual(await read_response(stream(encode_response(reply))), reply)

    async def test_response_pipelining(self):
        reader = stream(b"+PONG\r\n$-1\r\n:42\r\n")
        self.assertEqual(await read_response(reader), SimpleString(b"PONG"))
        self.assertIsNone(await read_response(reader))
        self.assertEqual(await read_response(reader), 42)
        with self.assertRaises(EOFError):
            await read_response(reader)

    async def test_malformed_response(self):
        for payload in [
            b":\r\n",
            b":1 2\r\n",
            b":+\r\n",
            b":9223372036854775808\r\n",
            b"$-2\r\n",
            b"?what\r\n",
            b"-\xff\r\n",
            b"*1\r\n",
            b"+OK\n",
        ]:
            with self.subTest(payload=payload), self.assertRaises(ProtocolError):
                await read_response(stream(payload))

    async def test_response_depth_and_aggregate_item_limits(self):
        with self.assertRaisesRegex(ProtocolError, "depth"):
            await read_response(stream(b"*1\r\n" * 34 + b"+OK\r\n"))
        with self.assertRaisesRegex(ProtocolError, "aggregate"):
            await read_response(stream(b"*2\r\n*2\r\n+1\r\n+2\r\n+3\r\n"), Limits(max_arguments=3))
        self.assertIsNone(await read_response(stream(b"*-1\r\n")))
        self.assertEqual(await read_response(stream(b":+42\r\n")), 42)

    def test_encoders_reject_bad_types_and_header_injection(self):
        with self.assertRaises(ValueError):
            encode_command([])
        with self.assertRaises(TypeError):
            encode_command(["PING"])
        for value in [SimpleString(b"OK\r\n+BAD"), ErrorReply("ERR\nBAD"), 2**63]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                encode_response(value)
        for value in [True, "hello", object()]:
            with self.subTest(value=value), self.assertRaises(TypeError):
                encode_response(value)

    def test_invalid_limit_configuration(self):
        for value in [0, -1, True, 1.5]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                Limits(max_arguments=value)
