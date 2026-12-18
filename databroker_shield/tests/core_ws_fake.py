"""A loopback fake of Home Assistant Core's WebSocket API, as the Supervisor proxies it.

Three layers, so the Docker smoke fake can reuse the lower two inside its own
HTTP handler on port 80:

- ``CoreModel``: what Core holds and how it answers one command, with no socket.
  It knows ``get_config``, ``lovelace/info`` and the four resource commands with
  the wire shapes of Core 2026.12.0: a missing, extra or mistyped field gets
  ``invalid_format``, an unknown command ``unknown_command``.
- ``FakeCoreWs``: one upgraded connection, given the socket and the client's
  ``Sec-WebSocket-Key``. It greets with ``auth_required``, checks the token,
  answers commands from the model or from the test's ``Script``, and records
  every message it receives, pongs included.
- ``FakeCoreWsServer``: a threaded loopback server that reads the upgrade
  request and hands the socket to ``FakeCoreWs``.

Standard library and ``ws_wire`` only, so scripts can import it as a plain module.
"""

import collections
import dataclasses
import json
import re
import socket
import socketserver
import threading

from databroker_shield.ws_wire import Close, Decoder, Message, Ping, Text, accept_key, encode

HA_VERSION = "2026.12.0"
PING_PAYLOAD = b"fake-ping"
RES_TYPES = ("css", "js", "module")

_KEY_HEADER = re.compile(rb"\r\nsec-websocket-key:[ \t]*([^\r\n]*?)[ \t]*\r\n", re.IGNORECASE)


def _is_string(value: object) -> bool:
    return isinstance(value, str)


def _is_res_type(value: object) -> bool:
    return value in RES_TYPES


_SHAPES = {
    "get_config": {},
    "lovelace/info": {},
    "lovelace/resources": {},
    "lovelace/resources/create": {"res_type": _is_res_type, "url": _is_string},
    "lovelace/resources/update": {
        "resource_id": _is_string,
        "res_type": _is_res_type,
        "url": _is_string,
    },
    "lovelace/resources/delete": {"resource_id": _is_string},
}
"""Each known command's fields besides ``id`` and ``type``, with a check per field."""


def result(number: object, value: object) -> dict:
    return {"id": number, "type": "result", "success": True, "result": value}


def error(number: object, code: str, message: str) -> dict:
    return {
        "id": number,
        "type": "result",
        "success": False,
        "error": {"code": code, "message": message},
    }


class CoreModel:
    """What Core holds for the dashboard card: resources, modes, and its answers.

    Thread-safe: a test or a control port may change it while a session runs.
    Resource IDs are strings, as Core's storage collection makes them.
    """

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.resources: list[dict[str, str]] = []
        """Items as ``lovelace/resources`` lists them: ``id``, ``type`` and ``url``."""
        self.safe_mode = False
        self.recovery_mode = False
        self.resource_mode = "storage"
        """``storage`` or ``yaml``, as ``lovelace/info`` reports it."""
        self._created = 0

    def add(self, res_type: str, url: str) -> dict[str, str]:
        """Store a new resource, as ``lovelace/resources/create`` does; also for seeding."""
        with self.lock:
            self._created += 1
            item = {"id": f"{self._created:032x}", "type": res_type, "url": url}
            self.resources.append(item)
            return dict(item)

    def answer(self, message: dict) -> dict:
        """Core's ``result`` message for one command message."""
        number, kind = message.get("id"), message.get("type")
        shape = _SHAPES.get(kind)
        if shape is None:
            return error(number, "unknown_command", "Unknown command.")
        fields = {name: value for name, value in message.items() if name not in ("id", "type")}
        if fields.keys() != shape.keys() or not all(
            check(fields[name]) for name, check in shape.items()
        ):
            return error(number, "invalid_format", "Message incorrectly formatted.")
        if kind == "lovelace/resources/create":
            return result(number, self.add(fields["res_type"], fields["url"]))
        with self.lock:
            return self._answer(number, kind, fields)

    def _answer(self, number: object, kind: str, fields: dict) -> dict:
        match kind:
            case "get_config":
                return result(
                    number, {"safe_mode": self.safe_mode, "recovery_mode": self.recovery_mode}
                )
            case "lovelace/info":
                return result(number, {"resource_mode": self.resource_mode})
            case "lovelace/resources":
                return result(number, [dict(item) for item in self.resources])
        item = next((i for i in self.resources if i["id"] == fields["resource_id"]), None)
        if item is None:
            return error(number, "not_found", f"Unable to find resource_id {fields['resource_id']}")
        if kind == "lovelace/resources/delete":
            self.resources.remove(item)
            return result(number, None)
        item.update(type=fields["res_type"], url=fields["url"])
        return result(number, dict(item))


@dataclasses.dataclass(frozen=True, slots=True)
class Raw:
    """Send this text frame instead of an answer, such as invalid JSON."""

    text: str


@dataclasses.dataclass(frozen=True, slots=True)
class Fail:
    """Answer ``success: false`` with this code and message."""

    code: str
    message: str = "Scripted failure."


@dataclasses.dataclass(frozen=True, slots=True)
class Silent:
    """Never answer; the client must give up on its own."""


@dataclasses.dataclass(frozen=True, slots=True)
class PingFirst:
    """Send a ping, read the client's next message (its pong), then answer from the model."""


@dataclasses.dataclass(frozen=True, slots=True)
class PingForever:
    """Never answer, but ping back to back until the client goes away."""


type Reply = Raw | Fail | Silent | PingFirst | PingForever


@dataclasses.dataclass(slots=True)
class Script:
    """How the fake departs from a well-behaved Core in one test."""

    upgrade_status: int = 101
    """Any other status is sent as the whole answer to the upgrade, such as 502."""
    accept: str | None = None
    """A ``Sec-WebSocket-Accept`` to send instead of the right one."""
    greeting: str | None = None
    """A text to send instead of ``auth_required``."""
    auth_reply: str | None = None
    """A text to send instead of ``auth_ok`` or ``auth_invalid``."""
    close_after_auth: bool = False
    """Send a close frame right after ``auth_ok``."""
    replies: dict[int | str, Reply] = dataclasses.field(default_factory=dict)
    """Replies by command ID, or by command type for every such command; IDs win."""


class _Peer:
    """The client end of one connection: masked frames in, unmasked frames out."""

    def __init__(self, sock: socket.socket, received: list[Message]) -> None:
        self._sock = sock
        self._received = received
        self._decoder = Decoder(masked=True)
        self._pending: collections.deque[Message] = collections.deque()

    def receive(self) -> Message | None:
        """The client's next message, recorded; ``None`` once it is gone."""
        while not self._pending:
            try:
                data = self._sock.recv(65536)
            except OSError:
                return None
            if not data:
                return None
            self._pending.extend(self._decoder.feed(data))
        message = self._pending.popleft()
        self._received.append(message)
        return message

    def send(self, message: Message) -> None:
        self._sock.sendall(encode(message, mask=None))

    def send_json(self, value: object) -> None:
        self.send(Text(json.dumps(value)))


class FakeCoreWs:
    """Answers upgraded connections for one ``token`` from one ``CoreModel``."""

    def __init__(self, token: str, model: CoreModel | None = None) -> None:
        self.token = token
        self.model = model or CoreModel()
        self.script = Script()
        self.heads: list[bytes] = []
        """Every upgrade request head, as the server half's caller recorded it."""
        self.received: list[Message] = []
        """Every message any client sent, in order."""
        self.disconnected = threading.Event()
        """Set whenever a connection ends."""

    def texts(self) -> list[str]:
        return [message.text for message in self.received if isinstance(message, Text)]

    def commands(self) -> list[dict]:
        """Every message after the ``auth`` message, parsed."""
        parsed = (json.loads(text) for text in self.texts())
        return [message for message in parsed if message.get("type") != "auth"]

    def serve(self, sock: socket.socket, key: str) -> None:
        """Answer one connection whose upgrade request carried ``key``; return when it ends."""
        try:
            self._serve(sock, key)
        except OSError:
            pass
        finally:
            self.disconnected.set()

    def _serve(self, sock: socket.socket, key: str) -> None:
        script = self.script
        if script.upgrade_status != 101:
            sock.sendall(
                b"HTTP/1.1 %d Scripted\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                % script.upgrade_status
            )
            return
        accept = script.accept or accept_key(key)
        greeting = script.greeting or json.dumps(
            {"type": "auth_required", "ha_version": HA_VERSION}
        )
        sock.sendall(
            b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            b"Sec-WebSocket-Accept: %s\r\n\r\n"
            % accept.encode()
            + encode(Text(greeting), mask=None)
        )
        peer = _Peer(sock, self.received)
        if not self._authenticate(peer, script):
            return
        while (message := peer.receive()) is not None:
            match message:
                case Text(text):
                    self._reply(peer, json.loads(text), script)
                case Close():
                    peer.send(Close(1000))
                    return

    def _authenticate(self, peer: _Peer, script: Script) -> bool:
        message = peer.receive()
        if script.auth_reply is not None:
            peer.send(Text(script.auth_reply))
            return True
        expected = {"type": "auth", "access_token": self.token}
        if not isinstance(message, Text) or json.loads(message.text) != expected:
            peer.send_json({"type": "auth_invalid", "message": "Invalid access token or password"})
            return False
        peer.send_json({"type": "auth_ok", "ha_version": HA_VERSION})
        if script.close_after_auth:
            peer.send(Close(1000))
            return False
        return True

    def _reply(self, peer: _Peer, message: dict, script: Script) -> None:
        reply = script.replies.get(message.get("id"), script.replies.get(message.get("type")))
        match reply:
            case Raw(text):
                peer.send(Text(text))
            case Fail(code, text):
                peer.send_json(error(message.get("id"), code, text))
            case Silent():
                pass
            case PingFirst():
                peer.send(Ping(PING_PAYLOAD))
                peer.receive()
                peer.send_json(self.model.answer(message))
            case PingForever():
                while True:
                    peer.send(Ping(PING_PAYLOAD))
            case None:
                peer.send_json(self.model.answer(message))


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = False
    """server_close joins every connection thread, so no test leaves one running."""


class FakeCoreWsServer:
    """A loopback server on 127.0.0.1 that answers every upgrade request with ``fake``."""

    def __init__(self, fake: FakeCoreWs) -> None:
        self.fake = fake
        self._open: set[socket.socket] = set()
        self._server = _Server(("127.0.0.1", 0), self._handler())
        self._thread = threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )

    @property
    def port(self) -> int:
        return self._server.server_address[1]

    @property
    def base(self) -> str:
        """The base URL a client is given, like ``http://supervisor/core``."""
        return f"http://127.0.0.1:{self.port}/core"

    def start(self) -> FakeCoreWsServer:
        self._thread.start()
        return self

    def stop(self) -> None:
        """Cut every open connection, then stop and join every thread."""
        for sock in list(self._open):
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self._server.shutdown()
        self._server.server_close()
        self._thread.join()

    def _handler(self) -> type[socketserver.BaseRequestHandler]:
        server = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                sock: socket.socket = self.request
                server._open.add(sock)
                try:
                    head = _read_head(sock)
                    if head is None:
                        return
                    server.fake.heads.append(head)
                    match = _KEY_HEADER.search(head)
                    server.fake.serve(sock, match.group(1).decode() if match else "")
                finally:
                    server._open.discard(sock)

        return Handler


def _read_head(sock: socket.socket) -> bytes | None:
    """The request head up to its blank line, or ``None`` if the client went away first.

    A client sends no frame before it has the 101, so nothing past the head is lost.
    """
    head = b""
    while b"\r\n\r\n" not in head:
        try:
            data = sock.recv(65536)
        except OSError:
            return None
        if not data:
            return None
        head += data
    return head
