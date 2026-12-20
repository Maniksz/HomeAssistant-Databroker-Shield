"""A loopback SMTP server for tests: speaks just enough ESMTP to take one mail.

It listens on 127.0.0.1 only, with implicit TLS, with STARTTLS or without TLS,
and logs every command line and stores every message it accepts. AUTH PLAIN
and LOGIN are offered only inside TLS and accept one invented user and password. Each
step can be scripted to answer a fixed reply or to drop the connection without
one. Reply texts carry an invented address, so tests can prove that no server
text reaches the app.
"""

import base64
import dataclasses
import socket
import socketserver
import ssl
import subprocess
import sys
import threading
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path

REPLY_SENTINEL = "reply-sentinel-5e1d@broker.example.org"
"""In every scripted reply text; it must never reach an outcome."""


class Tls(StrEnum):
    IMPLICIT = "implicit"
    """TLS from the first byte, as on port 465."""
    STARTTLS = "starttls"
    """Plain at first; offers STARTTLS."""
    NONE = "none"
    """Plain throughout; offers no STARTTLS."""


class Step(StrEnum):
    """Where a script can answer or drop: each command, and the end of the content."""

    EHLO = "EHLO"
    STARTTLS = "STARTTLS"
    AUTH = "AUTH"
    MAIL = "MAIL"
    RCPT = "RCPT"
    DATA = "DATA"
    CONTENT = "CONTENT"
    """The answer after the content's final dot."""
    QUIT = "QUIT"


@dataclasses.dataclass(slots=True)
class Script:
    replies: dict[Step, str] = dataclasses.field(default_factory=dict)
    """A reply line per step, such as ``550 5.1.1``; the reply sentinel is appended."""
    drop: Step | None = None
    """Close the connection at this step instead of answering."""
    auth: bool = True
    """Offer AUTH inside TLS."""
    mechanisms: str = "PLAIN"
    """The AUTH mechanisms offered; PLAIN and LOGIN can succeed, any other is refused."""
    on_data: Callable[[], None] | None = None
    """Called in the server thread when DATA arrives, before the answer, while the client waits."""


@dataclasses.dataclass(frozen=True, slots=True)
class Certificate:
    cert: Path
    key: Path

    def server_context(self) -> ssl.SSLContext:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(self.cert, self.key)
        return context

    def trusting_context(self) -> ssl.SSLContext:
        """A client context that trusts this certificate and still checks the host."""
        return ssl.create_default_context(cafile=self.cert)


def throwaway_certificate(folder: Path) -> Certificate:
    """A self-signed certificate for 127.0.0.1, made per test and never committed."""
    cert, key = folder / "smtp-cert.pem", folder / "smtp-key.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:P-256",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=fake smtp",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
    )
    return Certificate(cert=cert, key=key)


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address) -> None:
        # A client that rejects the certificate is a test outcome, not a server fault.
        if not isinstance(sys.exc_info()[1], ssl.SSLError | ConnectionError):
            super().handle_error(request, client_address)


class _Dropped(Exception):
    """The script drops the connection here."""


class FakeSmtpServer:
    def __init__(
        self,
        tls: Tls,
        *,
        user: str,
        password: str,
        certificate: Certificate | None = None,
        script: Script | None = None,
    ) -> None:
        self.tls = tls
        self.script = script or Script()
        self.log: list[bytes] = []
        """Every command line, AUTH included; the content is in ``messages``."""
        self.messages: list[bytes] = []
        self.connections = 0
        self._credentials = base64.b64encode(f"\0{user}\0{password}".encode())
        self._login = [base64.b64encode(user.encode()), base64.b64encode(password.encode())]
        self._context = None if certificate is None else certificate.server_context()
        self._server = _Server(("127.0.0.1", 0), self._handler())
        self._thread = threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )

    @property
    def port(self) -> int:
        return self._server.server_address[1]

    def start(self) -> FakeSmtpServer:
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join()

    def commands(self) -> list[str]:
        """The command words sent, upper case, without arguments."""
        return [line.split(b" ", 1)[0].decode().upper() for line in self.log]

    def _handler(self) -> type[socketserver.BaseRequestHandler]:
        server = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                server.connections += 1
                server._session(self.request)

        return Handler

    def _session(self, sock: socket.socket) -> None:
        conn = _Connection(sock)
        try:
            if self.tls is Tls.IMPLICIT:
                conn.secure_with(self._context)
            self._serve(conn)
        except _Dropped:
            pass
        finally:
            conn.close()

    def _serve(self, conn: _Connection) -> None:
        conn.write(b"220 fake.test ESMTP ready")
        while (line := conn.readline()) is not None:
            self.log.append(line)
            verb = line.split(b" ", 1)[0].upper().decode(errors="replace")
            if verb == "QUIT":
                self._answer(conn, Step.QUIT, b"221 2.0.0 bye")
                return
            if verb == "STARTTLS" and self._offers_starttls(conn.secure):
                self._answer(conn, Step.STARTTLS, b"220 go ahead")
                conn.secure_with(self._context)
                continue
            self._command(conn, verb, line)

    def _command(self, conn: _Connection, verb: str, line: bytes) -> None:
        if verb == "EHLO":
            self._answer(conn, Step.EHLO, self._extensions(conn.secure))
        elif verb == "AUTH" and conn.secure:
            accepted = self._accepts(conn, *line.split(b" ")[1:])
            self._answer(conn, Step.AUTH, b"235 2.7.0 accepted" if accepted else b"535 5.7.8")
        elif verb == "MAIL":
            self._answer(conn, Step.MAIL, b"250 2.1.0 ok")
        elif verb == "RCPT":
            self._answer(conn, Step.RCPT, b"250 2.1.5 ok")
        elif verb == "DATA":
            if self.script.on_data is not None:
                self.script.on_data()
            self._answer(conn, Step.DATA, b"354 go ahead")
            if self.script.replies.get(Step.DATA) is None:
                content = conn.read_content()
                self._answer(conn, Step.CONTENT, b"250 2.0.0 queued", stored=content)
        else:
            conn.write(b"502 5.5.1 not implemented")

    def _accepts(self, conn: _Connection, mechanism: bytes, *given: bytes) -> bool:
        """Whether the login is right; LOGIN asks for what the client did not send at once."""
        match mechanism.upper():
            case b"PLAIN":
                return list(given) == [self._credentials]
            case b"LOGIN":
                answers = list(given)
                # The challenges are base64 of "Username:" and "Password:".
                for challenge in (b"334 VXNlcm5hbWU6", b"334 UGFzc3dvcmQ6")[len(answers) :]:
                    conn.write(challenge)
                    answers.append(conn.readline() or b"")
                return answers == self._login
        return False

    def _offers_starttls(self, secure: bool) -> bool:
        return self.tls is Tls.STARTTLS and not secure

    def _extensions(self, secure: bool) -> bytes:
        lines = [b"fake.test"]
        if self._offers_starttls(secure):
            lines.append(b"STARTTLS")
        if secure and self.script.auth:
            lines.append(b"AUTH " + self.script.mechanisms.encode())
        lines.append(b"8BITMIME")
        return b"\r\n".join(b"250-" + item for item in lines[:-1]) + b"\r\n250 " + lines[-1]

    def _answer(
        self, conn: _Connection, step: Step, default: bytes, *, stored: bytes | None = None
    ) -> None:
        if self.script.drop is step:
            raise _Dropped
        scripted = self.script.replies.get(step)
        if scripted is not None:
            conn.write(f"{scripted} {REPLY_SENTINEL}".encode())
            return
        if stored is not None:
            self.messages.append(stored)
        conn.write(default)


class _Connection:
    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock
        self._file = sock.makefile("rb")
        self.secure = False

    def secure_with(self, context: ssl.SSLContext) -> None:
        """Run the server-side TLS handshake; everything after it is encrypted."""
        self._file.close()
        self._sock = context.wrap_socket(
            self._sock, server_side=True, do_handshake_on_connect=False
        )
        self._file = self._sock.makefile("rb")
        self._sock.do_handshake()
        self.secure = True

    def close(self) -> None:
        self._file.close()
        self._sock.close()

    def readline(self) -> bytes | None:
        line = self._file.readline()
        return line.rstrip(b"\r\n") if line else None

    def read_content(self) -> bytes:
        """The content up to the final dot, with dot-stuffing undone."""
        lines = []
        while (line := self._file.readline()) not in (b".\r\n", b""):
            lines.append(line[1:] if line.startswith(b"..") else line)
        return b"".join(lines)

    def write(self, reply: bytes) -> None:
        self._sock.sendall(reply + b"\r\n")
