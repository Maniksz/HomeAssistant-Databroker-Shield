"""Tests for the RFC 6455 codec, built on the RFC's worked examples."""

import unittest

from databroker_shield.ws_wire import (
    Close,
    Decoder,
    Ping,
    Pong,
    ProtocolError,
    Text,
    UpgradeRefused,
    accept_key,
    check_upgrade,
    encode,
    upgrade_request,
)

# RFC 6455 section 1.3: the sample nonce and the accept key the server derives from it.
RFC_KEY = "dGhlIHNhbXBsZSBub25jZQ=="
RFC_ACCEPT = "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="
# RFC 6455 section 5.7: the masking key of the masked examples.
RFC_MASK = bytes.fromhex("37fa213d")
MIB = 1_048_576


def _head(status_line: bytes, *headers: bytes) -> bytes:
    return b"\r\n".join((status_line, *headers)) + b"\r\n\r\n"


class HandshakeTest(unittest.TestCase):
    def test_accept_key_matches_the_rfc_example(self) -> None:
        self.assertEqual(accept_key(RFC_KEY), RFC_ACCEPT)

    def test_upgrade_request_asks_for_websocket_version_13(self) -> None:
        self.assertEqual(
            upgrade_request("supervisor", "/core/websocket", RFC_KEY),
            b"GET /core/websocket HTTP/1.1\r\n"
            b"Host: supervisor\r\n"
            b"Upgrade: websocket\r\n"
            b"Connection: Upgrade\r\n"
            b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
            b"Sec-WebSocket-Version: 13\r\n"
            b"\r\n",
        )

    def test_a_101_with_the_matching_accept_key_passes(self) -> None:
        for header in (
            b"Sec-WebSocket-Accept: " + RFC_ACCEPT.encode(),
            b"sec-websocket-accept:" + RFC_ACCEPT.encode() + b"  ",
        ):
            with self.subTest(header=header):
                head = _head(
                    b"HTTP/1.1 101 Switching Protocols",
                    b"Upgrade: websocket",
                    b"Connection: Upgrade",
                    header,
                )
                self.assertIsNone(check_upgrade(head, RFC_KEY))

    def test_a_101_without_the_matching_accept_key_is_a_protocol_error(self) -> None:
        for headers in (
            (b"Sec-WebSocket-Accept: " + accept_key("b3RoZXIgbm9uY2UgaGVyZQ==").encode(),),
            (b"Upgrade: websocket",),
            (),
        ):
            with self.subTest(headers=headers):
                head = _head(b"HTTP/1.1 101 Switching Protocols", *headers)
                with self.assertRaisesRegex(ProtocolError, "^wrong or missing accept key$"):
                    check_upgrade(head, RFC_KEY)

    def test_another_status_is_refused_with_that_status(self) -> None:
        for status_line, status in (
            (b"HTTP/1.1 502 Bad Gateway", 502),
            (b"HTTP/1.1 200 OK", 200),
            (b"HTTP/1.1 401", 401),
        ):
            with self.subTest(status=status):
                head = _head(status_line, b"Sec-WebSocket-Accept: " + RFC_ACCEPT.encode())
                with self.assertRaises(UpgradeRefused) as caught:
                    check_upgrade(head, RFC_KEY)
                self.assertEqual(caught.exception.status, status)

    def test_a_head_without_a_status_is_a_protocol_error(self) -> None:
        for status_line in (b"HTTP/1.1", b"HTTP/1.1 ok Fine", b""):
            with self.subTest(status_line=status_line):
                # A number in a later line is no status.
                head = _head(status_line, b"Content-Length: 502")
                with self.assertRaisesRegex(ProtocolError, "^no status in the status line$"):
                    check_upgrade(head, RFC_KEY)


class EncodeTest(unittest.TestCase):
    def test_hello_frames_match_the_rfc_examples(self) -> None:
        for message, mask, frame in (
            (Text("Hello"), None, "81 05 48 65 6c 6c 6f"),
            (Text("Hello"), RFC_MASK, "81 85 37 fa 21 3d 7f 9f 4d 51 58"),
            (Ping(b"Hello"), None, "89 05 48 65 6c 6c 6f"),
            (Pong(b"Hello"), RFC_MASK, "8a 85 37 fa 21 3d 7f 9f 4d 51 58"),
        ):
            with self.subTest(message=message, mask=mask):
                self.assertEqual(encode(message, mask=mask), bytes.fromhex(frame))

    def test_text_is_sent_as_utf_8(self) -> None:
        self.assertEqual(encode(Text("Grüße"), mask=None), b"\x81\x07Gr\xc3\xbc\xc3\x9fe")

    def test_close_carries_its_code_or_nothing(self) -> None:
        for message, mask, frame in (
            (Close(1000), None, "88 02 03 e8"),
            (Close(None), None, "88 00"),
            (Close(1000), RFC_MASK, "88 82 37 fa 21 3d 34 12"),
        ):
            with self.subTest(message=message, mask=mask):
                self.assertEqual(encode(message, mask=mask), bytes.fromhex(frame))

    def test_lengths_use_the_7_16_and_64_bit_forms(self) -> None:
        for size, length in (
            (125, "7d"),
            (126, "7e 00 7e"),
            (256, "7e 01 00"),
            (65_535, "7e ff ff"),
            (65_536, "7f 00 00 00 00 00 01 00 00"),
        ):
            with self.subTest(size=size):
                text = "a" * size
                lengths = bytes.fromhex(length)
                self.assertEqual(encode(Text(text), mask=None), b"\x81" + lengths + text.encode())

                masked = encode(Text(text), mask=RFC_MASK)
                # The mask bit sits in the first length byte; the key follows the length.
                head = b"\x81" + bytes([0x80 | lengths[0]]) + lengths[1:] + RFC_MASK
                self.assertEqual(masked[: len(head)], head)
                self.assertEqual(len(masked), len(head) + size)

    def test_a_masked_payload_is_xored_with_the_repeating_key(self) -> None:
        frame = encode(Pong(bytes(9)), mask=RFC_MASK)

        self.assertEqual(frame[2:6], RFC_MASK)
        self.assertEqual(frame[6:], RFC_MASK * 2 + RFC_MASK[:1])

    def test_a_text_message_hides_its_text_in_repr(self) -> None:
        self.assertNotIn(
            "sentinel-token-7f3a", repr(Text('{"access_token": "sentinel-token-7f3a"}'))
        )


def _client() -> Decoder:
    """The client's decoder: it reads unmasked server frames."""
    return Decoder(masked=False)


def _server() -> Decoder:
    """A server's decoder: it reads masked client frames."""
    return Decoder(masked=True)


def _hex(text: str) -> bytes:
    return bytes.fromhex(text)


class DecodeTest(unittest.TestCase):
    def test_hello_frames_from_the_rfc_decode_on_their_side(self) -> None:
        self.assertEqual(_client().feed(_hex("81 05 48 65 6c 6c 6f")), [Text("Hello")])
        self.assertEqual(_server().feed(_hex("81 85 37 fa 21 3d 7f 9f 4d 51 58")), [Text("Hello")])
        self.assertEqual(_server().feed(_hex("8a 85 37 fa 21 3d 7f 9f 4d 51 58")), [Pong(b"Hello")])

    def test_continuation_frames_join_into_one_message(self) -> None:
        for frames in (
            ("01 03 48 65 6c", "80 02 6c 6f"),
            ("01 02 48 65", "00 01 6c", "80 02 6c 6f"),
            ("01 00", "00 05 48 65 6c 6c 6f", "80 00"),
        ):
            with self.subTest(frames=frames):
                decoder = _client()
                *firsts, last = frames
                self.assertEqual(
                    [decoder.feed(_hex(frame)) for frame in firsts], [[]] * len(firsts)
                )
                self.assertEqual(decoder.feed(_hex(last)), [Text("Hello")])

    def test_utf_8_is_decoded_after_reassembly(self) -> None:
        # "ü" is c3 bc; the split falls between its two bytes.
        frames = _hex("01 03 47 72 c3") + _hex("80 04 bc c3 9f 65")

        self.assertEqual(_client().feed(frames), [Text("Grüße")])

    def test_frames_split_and_joined_anyhow_give_the_same_messages(self) -> None:
        stream = (
            encode(Text("a" * 70_000), mask=RFC_MASK)
            + encode(Ping(b"hi"), mask=RFC_MASK)
            + encode(Text("b" * 300), mask=RFC_MASK)
        )
        decoder = _server()

        messages = [message for byte in stream for message in decoder.feed(bytes([byte]))]

        self.assertEqual(messages, [Text("a" * 70_000), Ping(b"hi"), Text("b" * 300)])
        self.assertEqual(_server().feed(stream), messages)

    def test_every_length_form_round_trips_in_both_directions(self) -> None:
        for size in (0, 125, 126, 65_535, 65_536):
            with self.subTest(size=size):
                text = "x" * size
                self.assertEqual(_client().feed(encode(Text(text), mask=None)), [Text(text)])
                self.assertEqual(_server().feed(encode(Text(text), mask=RFC_MASK)), [Text(text)])

    def test_a_ping_mid_message_comes_out_first(self) -> None:
        frames = _hex("01 03 48 65 6c") + _hex("89 02 68 69") + _hex("80 02 6c 6f")

        self.assertEqual(_client().feed(frames), [Ping(b"hi"), Text("Hello")])

    def test_a_ping_is_answered_by_a_pong_with_the_same_payload(self) -> None:
        [ping] = _client().feed(_hex("89 05 48 65 6c 6c 6f"))
        self.assertEqual(ping, Ping(b"Hello"))

        pong = encode(Pong(ping.payload), mask=RFC_MASK)

        self.assertEqual(pong, _hex("8a 85 37 fa 21 3d 7f 9f 4d 51 58"))
        self.assertEqual(_server().feed(pong), [Pong(b"Hello")])

    def test_a_close_frame_yields_its_code(self) -> None:
        for frame, close in (
            ("88 02 03 e8", Close(1000)),
            ("88 05 03 e9 62 79 65", Close(1001)),
            ("88 00", Close(None)),
        ):
            with self.subTest(frame=frame):
                self.assertEqual(_client().feed(_hex(frame)), [close])
        self.assertEqual(_server().feed(encode(Close(1000), mask=RFC_MASK)), [Close(1000)])

    def test_a_message_of_exactly_1_mib_is_accepted(self) -> None:
        text = "m" * MIB
        self.assertEqual(_client().feed(encode(Text(text), mask=None)), [Text(text)])

        decoder = _client()
        first = b"\x01\x7f" + (MIB - 1).to_bytes(8) + b"m" * (MIB - 1)
        self.assertEqual(decoder.feed(first), [])
        self.assertEqual(decoder.feed(_hex("80 01 6d")), [Text(text)])

    def test_a_message_over_1_mib_is_refused_from_its_header(self) -> None:
        with self.assertRaisesRegex(ProtocolError, "^message over 1 MiB$"):
            _client().feed(b"\x81\x7f" + (MIB + 1).to_bytes(8))
        with self.assertRaisesRegex(ProtocolError, "^message over 1 MiB$"):
            _client().feed(b"\x89\x7f" + (MIB + 1).to_bytes(8))

        decoder = _client()
        decoder.feed(b"\x01\x7f" + MIB.to_bytes(8) + b"m" * MIB)
        with self.assertRaisesRegex(ProtocolError, "^message over 1 MiB$"):
            decoder.feed(_hex("80 01"))

    def test_a_64_bit_length_is_read_in_all_eight_bytes(self) -> None:
        with self.assertRaisesRegex(ProtocolError, "^message over 1 MiB$"):
            _client().feed(b"\x81\x7f" + ((1 << 56) + 5).to_bytes(8) + b"Hello")

    def test_a_reserved_bit_is_a_protocol_error(self) -> None:
        for first in (0xC1, 0xA1, 0x91):
            with self.subTest(first=first):
                with self.assertRaisesRegex(ProtocolError, "^reserved bit set$"):
                    _client().feed(bytes([first, 0x00]))

    def test_an_opcode_outside_the_text_session_is_a_protocol_error(self) -> None:
        for first in (0x82, 0x83, 0x87, 0x8B, 0x8F):
            with self.subTest(first=first):
                with self.assertRaisesRegex(ProtocolError, "^unknown opcode$"):
                    _client().feed(bytes([first, 0x00]))

    def test_a_frame_masked_the_wrong_way_is_a_protocol_error(self) -> None:
        with self.assertRaisesRegex(ProtocolError, "^mask bit wrong for this direction$"):
            _client().feed(_hex("81 85 37 fa 21 3d 7f 9f 4d 51 58"))
        with self.assertRaisesRegex(ProtocolError, "^mask bit wrong for this direction$"):
            _server().feed(_hex("81 05 48 65 6c 6c 6f"))

    def test_continuation_out_of_sequence_is_a_protocol_error(self) -> None:
        with self.assertRaisesRegex(ProtocolError, "^continuation frame out of sequence$"):
            _client().feed(_hex("80 02 6c 6f"))
        decoder = _client()
        decoder.feed(_hex("01 03 48 65 6c"))
        with self.assertRaisesRegex(ProtocolError, "^continuation frame out of sequence$"):
            decoder.feed(_hex("81 02 6c 6f"))

    def test_a_close_mid_message_ends_nothing_but_the_session(self) -> None:
        decoder = _client()
        decoder.feed(_hex("01 03 48 65 6c"))

        self.assertEqual(decoder.feed(_hex("88 02 03 e8")), [Close(1000)])
        self.assertEqual(decoder.feed(_hex("80 02 6c 6f")), [Text("Hello")])

    def test_text_that_is_not_utf_8_is_a_protocol_error_without_its_bytes(self) -> None:
        with self.assertRaisesRegex(ProtocolError, "^text is not UTF-8$") as caught:
            _client().feed(_hex("81 03 61 ff 62"))

        self.assertIsNone(caught.exception.__context__)


if __name__ == "__main__":
    unittest.main()
