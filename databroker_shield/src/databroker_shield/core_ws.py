"""One short WebSocket session to Home Assistant Core, through the Supervisor's proxy.

The session connects, upgrades ``/core/websocket``, answers ``auth_required``
with the token, then runs numbered commands one after another, answering pings
while it waits, and closes when its block ends. Every command answers with one
outcome from a closed set and never raises: result, command error, unavailable,
refused or unexpected. Unavailable, refused and unexpected end the session: the
socket closes and every later command gets the same outcome without sending.

The token is revealed only to build the ``auth`` message. No outcome holds the
token, a frame or a message body: a command error keeps Core's error code, an
unexpected error its class name.
"""

import base64
import collections
import contextlib
import dataclasses
import json
import os
import re
import socket
import time
import urllib.parse
from collections.abc import Callable, Iterator
from typing import Literal

from databroker_shield.settings import Secret
from databroker_shield.ws_wire import (
    Close,
    Decoder,
    Message,
    Ping,
    Pong,
    Text,
    UpgradeRefused,
    check_upgrade,
    encode,
    upgrade_request,
)

DEFAULT_BASE = "http://supervisor/core"
TIMEOUT_SECONDS = 10
"""For connecting through authentication, and again for each command."""
_PATH = "/websocket"
_CHUNK = 65536
_HEAD_END = b"\r\n\r\n"
_CODE = re.compile(r"[a-z0-9_]{1,64}")
"""Core's error codes, such as ``unknown_command``; anything else is no answer from Core."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Result:
    """Core ran the command; ``value`` is its parsed ``result``, kept out of ``repr``."""

    value: object = dataclasses.field(repr=False)

    def __str__(self) -> str:
        return "done"


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class CommandError:
    """Core answered ``success: false``; only its error code."""

    code: str

    def __str__(self) -> str:
        return f"command error {self.code}"


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Unavailable:
    """No connection, a timeout, a close, or the proxy says Core is away (502)."""

    status: Literal[502] | None

    def __str__(self) -> str:
        return "unavailable" if self.status is None else f"unavailable HTTP {self.status}"


@dataclasses.dataclass(frozen=True, slots=True)
class Refused:
    """Core answered ``auth_invalid``."""

    def __str__(self) -> str:
        return "refused auth_invalid"


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Unexpected:
    """Anything else; only the class name of what went wrong."""

    name: str

    def __str__(self) -> str:
        return f"unexpected {self.name}"


type Failure = CommandError | Unavailable | Refused | Unexpected
type Connect = Callable[..., socket.socket]


def base_beside_rest(rest_base: str) -> str:
    """Core's WebSocket base for its REST base: the same proxy path without ``/api``."""
    return rest_base.rstrip("/").removesuffix("/api")


class MalformedAnswer(Exception):
    """A message is not the JSON shape Core sends at this point."""


class _Closed(ConnectionError):
    """Core closed the connection or sent a close frame."""


class CoreWs:
    """Opens sessions to Core's WebSocket API; see ``session``."""

    __slots__ = ("_address", "_connect", "_host", "_path", "_random", "_timeout", "_token")

    def __init__(
        self,
        token: Secret,
        *,
        base: str = DEFAULT_BASE,
        timeout: float = TIMEOUT_SECONDS,
        random: Callable[[int], bytes] = os.urandom,
        connect: Connect = socket.create_connection,
    ) -> None:
        """``random`` gives the handshake key and every frame mask."""
        parts = urllib.parse.urlsplit(base)
        self._token = token
        self._host = parts.netloc
        self._address = (parts.hostname, parts.port or 80)
        self._path = parts.path.rstrip("/") + _PATH
        self._timeout = timeout
        self._random = random
        self._connect = connect

    def __repr__(self) -> str:
        return f"CoreWs(host={self._host!r})"

    @contextlib.contextmanager
    def session(self) -> Iterator[Session]:
        """Connect and authenticate, yield the session, and close it when the block ends."""
        session = Session(self)
        session._open()
        try:
            yield session
        finally:
            session._close()


class Session:
    """One authenticated connection; create with ``CoreWs.session``."""

    __slots__ = ("_api", "_deadline", "_decoder", "_failure", "_number", "_pending", "_sock")

    def __init__(self, api: CoreWs) -> None:
        self._api = api
        self._sock: socket.socket | None = None
        self._failure: Unavailable | Refused | Unexpected | None = None
        self._decoder = Decoder(masked=False)
        self._pending: collections.deque[Message] = collections.deque()
        self._number = 0
        self._deadline = 0.0

    def __repr__(self) -> str:
        return f"Session(host={self._api._host!r}, commands={self._number})"

    def command(self, kind: str, /, **fields: object) -> Result | Failure:
        """Send ``{"id": n, "type": kind, **fields}`` and wait for its result."""
        if self._failure is not None:
            return self._failure
        self._number += 1
        message = {**fields, "id": self._number, "type": kind}
        return self._guarded(lambda: self._exchange(message))

    def _open(self) -> None:
        if isinstance(outcome := self._guarded(self._handshake), Refused):
            self._spend(outcome)

    def _close(self) -> None:
        """Say goodbye if still connected; any later command is then unavailable."""
        if self._sock is not None:
            self._start(self._api._timeout)
            with contextlib.suppress(OSError):
                self._send(Close(1000))
        self._spend(self._failure or Unavailable(status=None))

    def _handshake(self) -> Refused | None:
        api = self._api
        self._start(api._timeout)
        key = base64.b64encode(api._random(16)).decode()
        self._sock = api._connect(api._address, timeout=self._remaining())
        self._sock.sendall(upgrade_request(api._host, api._path, key))
        head, rest = self._read_head()
        check_upgrade(head, key)
        self._pending.extend(self._decoder.feed(rest))
        if self._receive().get("type") != "auth_required":
            raise MalformedAnswer
        self._send(Text(json.dumps({"type": "auth", "access_token": api._token.reveal()})))
        match self._receive().get("type"):
            case "auth_ok":
                return None
            case "auth_invalid":
                return Refused()
        raise MalformedAnswer

    def _exchange(self, message: dict) -> Result | CommandError:
        self._start(self._api._timeout)
        self._send(Text(json.dumps(message)))
        answer = self._receive()
        if answer.get("id") != message["id"] or answer.get("type") != "result":
            raise MalformedAnswer
        match answer:
            case {"success": True, "result": value}:
                return Result(value=value)
            case {"success": False, "error": {"code": str(code)}} if _CODE.fullmatch(code):
                return CommandError(code=code)
        raise MalformedAnswer

    def _guarded[T](self, step: Callable[[], T]) -> T | Unavailable | Unexpected:
        """Run ``step``; on failure end the session and return its outcome."""
        failure: Unavailable | Unexpected
        try:
            return step()
        except UpgradeRefused as error:
            failure = (
                Unavailable(status=502)
                if error.status == 502
                else Unexpected(name="UpgradeRefused")
            )
        except OSError:
            failure = Unavailable(status=None)
        except Exception as error:  # one odd answer must not stop the caller
            failure = Unexpected(name=type(error).__name__)
        self._spend(failure)
        return failure

    def _spend(self, failure: Unavailable | Refused | Unexpected) -> None:
        self._failure = failure
        if self._sock is not None:
            self._sock.close()
            self._sock = None

    def _start(self, seconds: float) -> None:
        self._deadline = time.monotonic() + seconds

    def _remaining(self) -> float:
        """Seconds left of the current step; a peer that only pings cannot hold it longer."""
        left = self._deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError
        return left

    def _send(self, message: Message) -> None:
        self._sock.settimeout(self._remaining())
        self._sock.sendall(encode(message, mask=self._api._random(4)))

    def _recv(self) -> bytes:
        self._sock.settimeout(self._remaining())
        data = self._sock.recv(_CHUNK)
        if not data:
            raise _Closed
        return data

    def _read_head(self) -> tuple[bytes, bytes]:
        """The upgrade answer's head, blank line included, and the bytes after it."""
        buffer = b""
        while _HEAD_END not in buffer:
            buffer += self._recv()
        head, _, rest = buffer.partition(_HEAD_END)
        return head + _HEAD_END, rest

    def _receive(self) -> dict:
        """The next text message as a JSON object, answering pings on the way."""
        while True:
            while not self._pending:
                self._pending.extend(self._decoder.feed(self._recv()))
            match self._pending.popleft():
                case Text(text):
                    return _json_object(text)
                case Ping(payload):
                    self._send(Pong(payload))
                case Close():
                    raise _Closed


def _json_object(text: str) -> dict:
    try:
        value = json.loads(text)
    except ValueError:
        raise MalformedAnswer from None
    if not isinstance(value, dict):
        raise MalformedAnswer
    return value
