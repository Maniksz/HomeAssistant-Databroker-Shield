"""Encode and decode RFC 6455 WebSocket frames for one text-only session.

Pure module: bytes in, messages out, and back. It holds no socket, clock or
randomness; the caller supplies the handshake key and every frame mask. The
client side builds the upgrade request, checks the server's accept key, sends
masked frames and reads unmasked ones; the server side a test fake needs is
the same codec the other way round. Errors name what was wrong and never hold
a header, frame or payload byte, because client frames carry the token.
"""

import base64
import dataclasses
import hashlib
import re
from enum import IntEnum

_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_MAX_MESSAGE = 1 << 20
_ACCEPT_HEADER = re.compile(rb"\r\nsec-websocket-accept:[ \t]*([^\r\n]*?)[ \t]*\r\n", re.IGNORECASE)


class Opcode(IntEnum):
    """The frame types a text-only session uses; any other opcode is a protocol error."""

    CONTINUATION = 0x0
    TEXT = 0x1
    CLOSE = 0x8
    PING = 0x9
    PONG = 0xA


_DATA = frozenset({Opcode.CONTINUATION, Opcode.TEXT})


class ProtocolError(Exception):
    """The peer broke RFC 6455; the session cannot go on."""


class UpgradeRefused(Exception):
    """The server answered the upgrade with an HTTP status other than 101."""

    def __init__(self, status: int) -> None:
        self.status = status


def accept_key(key: str) -> str:
    """Return the ``Sec-WebSocket-Accept`` value a server derives from ``key``."""
    digest = hashlib.sha1((key + _GUID).encode()).digest()
    return base64.b64encode(digest).decode()


def upgrade_request(host: str, path: str, key: str) -> bytes:
    """Return the HTTP request that asks ``host`` to upgrade ``path`` to a WebSocket."""
    return (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: {host}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        "\r\n"
    ).encode()


def check_upgrade(head: bytes, key: str) -> None:
    """Accept a response head, blank line included, only as a 101 with the right accept key."""
    try:
        status = int(head.split(b"\r\n")[0].split()[1])
    except IndexError, ValueError:
        raise ProtocolError("no status in the status line") from None
    if status != 101:
        raise UpgradeRefused(status)
    match = _ACCEPT_HEADER.search(head)
    if match is None or match.group(1) != accept_key(key).encode():
        raise ProtocolError("wrong or missing accept key")


@dataclasses.dataclass(frozen=True, slots=True)
class Text:
    """A whole text message; client messages carry the token, so ``repr`` hides the text."""

    text: str = dataclasses.field(repr=False)


@dataclasses.dataclass(frozen=True, slots=True)
class Ping:
    payload: bytes


@dataclasses.dataclass(frozen=True, slots=True)
class Pong:
    payload: bytes


@dataclasses.dataclass(frozen=True, slots=True)
class Close:
    code: int | None
    """The status code, or ``None`` when the close frame has no payload."""


type Message = Text | Ping | Pong | Close


def encode(message: Message, *, mask: bytes | None) -> bytes:
    """Return ``message`` as one final frame, masked with ``mask`` if given.

    A client masks every frame with four fresh random bytes; a server passes ``None``.
    """
    opcode, payload = _wire(message)
    size = len(payload)
    mask_bit = 0 if mask is None else 0x80
    if size < 126:
        length, extended = size, b""
    elif size < 0x10000:
        length, extended = 126, size.to_bytes(2)
    else:
        length, extended = 127, size.to_bytes(8)
    head = bytes([0x80 | opcode, mask_bit | length]) + extended
    if mask is None:
        return head + payload
    return head + mask + _unmask(payload, mask)


def _wire(message: Message) -> tuple[Opcode, bytes]:
    match message:
        case Text(text):
            return Opcode.TEXT, text.encode()
        case Ping(payload):
            return Opcode.PING, payload
        case Pong(payload):
            return Opcode.PONG, payload
        case Close(None):
            return Opcode.CLOSE, b""
        case Close(code):
            return Opcode.CLOSE, code.to_bytes(2)


def _unmask(payload: bytes, mask: bytes) -> bytes:
    """XOR ``payload`` with the repeating four-byte ``mask``; masking and unmasking are the same."""
    size = len(payload)
    key = mask * (size // 4) + mask[: size % 4]
    return (int.from_bytes(payload) ^ int.from_bytes(key)).to_bytes(size)


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _Frame:
    opcode: Opcode
    fin: bool
    payload: bytes


class Decoder:
    """Read one peer's byte stream and return its whole messages.

    A client's decoder reads unmasked server frames (``masked=False``); a
    server's reads masked client frames (``masked=True``). After a
    ``ProtocolError`` the decoder is spent and the connection must close.
    """

    def __init__(self, *, masked: bool) -> None:
        self._masked = masked
        self._buffer = bytearray()
        self._partial: bytes | None = None
        """The text frames so far of an unfinished message, or ``None``."""

    def feed(self, data: bytes) -> list[Message]:
        """Take the next received bytes; return the messages they complete, in order."""
        self._buffer += data
        messages = []
        while (frame := self._next_frame()) is not None:
            message = self._assemble(frame)
            if message is not None:
                messages.append(message)
        return messages

    def _next_frame(self) -> _Frame | None:
        """Cut the first whole frame off the buffer; reject a bad one from its header alone."""
        buffer = self._buffer
        if len(buffer) < 2:
            return None
        opcode = self._check_header(buffer[0], buffer[1])
        size, start = buffer[1] & 0x7F, 2
        if size == 126:
            size, start = int.from_bytes(buffer[2:4]), 4
        elif size == 127:
            size, start = int.from_bytes(buffer[2:10]), 10
        if len(buffer) < start:
            return None
        before = len(self._partial) if opcode is Opcode.CONTINUATION else 0
        if before + size > _MAX_MESSAGE:
            raise ProtocolError("message over 1 MiB")
        key_end = start + 4 if self._masked else start
        end = key_end + size
        if len(buffer) < end:
            return None
        fin = bool(buffer[0] & 0x80)
        payload = bytes(buffer[key_end:end])
        if self._masked:
            payload = _unmask(payload, bytes(buffer[start:key_end]))
        del buffer[:end]
        return _Frame(opcode=opcode, fin=fin, payload=payload)

    def _check_header(self, first: int, second: int) -> Opcode:
        if first & 0x70:
            raise ProtocolError("reserved bit set")
        try:
            opcode = Opcode(first & 0x0F)
        except ValueError:
            raise ProtocolError("unknown opcode") from None
        if bool(second & 0x80) != self._masked:
            raise ProtocolError("mask bit wrong for this direction")
        if opcode in _DATA and (opcode is Opcode.CONTINUATION) != (self._partial is not None):
            raise ProtocolError("continuation frame out of sequence")
        return opcode

    def _assemble(self, frame: _Frame) -> Message | None:
        match frame.opcode:
            case Opcode.PING:
                return Ping(frame.payload)
            case Opcode.PONG:
                return Pong(frame.payload)
            case Opcode.CLOSE:
                return Close(int.from_bytes(frame.payload[:2]) if frame.payload else None)
        text = (self._partial or b"") + frame.payload
        if not frame.fin:
            self._partial = text
            return None
        self._partial = None
        return Text(_utf8(text))


def _utf8(payload: bytes) -> str:
    try:
        return payload.decode()
    except UnicodeDecodeError:
        pass
    # Raised outside the handler, so the error holds no reference to the payload.
    raise ProtocolError("text is not UTF-8")
