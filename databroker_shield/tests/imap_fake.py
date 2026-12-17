"""A loopback IMAP server for tests: answers only the commands the scan may send.

It speaks plain IMAP on 127.0.0.1 by default, or IMAP over TLS on any
address when given a server-side TLS context, and logs every command line. Anything
outside CAPABILITY, LOGIN, LIST, EXAMINE, UID SEARCH ALL, UID FETCH of the
scan's fetch items, and LOGOUT gets BAD. Every mail carries a subject and a
body, so tests can prove that neither reaches the app.
"""

import dataclasses
import imaplib
import re
import socketserver
import ssl
import sys
import threading

FETCH_ITEMS = b"(UID INTERNALDATE BODY.PEEK[HEADER.FIELDS (FROM)])"
SUBJECT_SENTINEL = "Subject-Sentinel-41c9"
BODY_SENTINEL = "Body-Sentinel-8d2e"
BROKER_MAIL = "News <news@mail.33mileradius.com>"

_COMMAND = re.compile(rb"([A-Za-z0-9]+) ((?i:UID )?[A-Za-z]+)(?: (.*))?")


@dataclasses.dataclass(slots=True)
class FakeMail:
    uid: int
    internaldate: str
    """As IMAP shows it, e.g. ``17-Dec-2026 09:00:00 +0100``."""
    sender: str
    """The raw ``From`` header value."""

    def message(self) -> bytes:
        return (
            f"From: {self.sender}\r\nSubject: {SUBJECT_SENTINEL}\r\n\r\n{BODY_SENTINEL}\r\n"
        ).encode()

    def from_header(self) -> bytes:
        return f"From: {self.sender}\r\n\r\n".encode()


@dataclasses.dataclass(slots=True)
class FakeFolder:
    token: str
    """The name exactly as LIST sends it, e.g. ``"[Gmail]/All Mail"`` or ``INBOX``."""
    flags: str
    mails: list[FakeMail]
    uidvalidity: int = 1
    literal_name: bool = False
    """Send the name in LIST as a literal; ``token`` is then its content."""


@dataclasses.dataclass(slots=True)
class Behaviour:
    refuse_login: bool = False
    drop_on_fetch: int | None = None
    """Close the connection on this UID FETCH command, counted from 1."""
    unsolicited: bool = False
    """Send an unsolicited FLAGS update inside every FETCH answer."""
    uid_after_literal: bool = False
    refuse_examine: bool = False


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler, ssl_context: ssl.SSLContext | None) -> None:
        self.ssl_context = ssl_context
        super().__init__(address, handler)

    def get_request(self):
        sock, address = super().get_request()
        if self.ssl_context is not None:
            sock = self.ssl_context.wrap_socket(
                sock, server_side=True, do_handshake_on_connect=False
            )
        return sock, address

    def handle_error(self, request, client_address) -> None:
        # A client that rejects the certificate is a test outcome, not a server fault.
        if not isinstance(sys.exc_info()[1], ssl.SSLError):
            super().handle_error(request, client_address)


class FakeImapServer:
    def __init__(
        self,
        folders: list[FakeFolder],
        behaviour: Behaviour | None = None,
        *,
        ssl_context: ssl.SSLContext | None = None,
        address: tuple[str, int] = ("127.0.0.1", 0),
    ) -> None:
        self.folders = folders
        self.behaviour = behaviour or Behaviour()
        self.log: list[bytes] = []
        self.fetches = 0
        self._server = _Server(address, self._handler(), ssl_context)
        self._thread = threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )

    @property
    def port(self) -> int:
        return self._server.server_address[1]

    def start(self) -> FakeImapServer:
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join()

    def renumber(self, offset: int) -> None:
        """Give every mail a new UID under a new UIDVALIDITY, as after a server rebuild."""
        for folder in self.folders:
            folder.uidvalidity += 1
            for mail in folder.mails:
                mail.uid += offset

    def commands(self) -> list[bytes]:
        """The command names sent, without tags and arguments."""
        return [_COMMAND.fullmatch(line).group(2).upper() for line in self.log]

    def _handler(self) -> type[socketserver.StreamRequestHandler]:
        server = self

        class Handler(socketserver.StreamRequestHandler):
            def setup(self) -> None:
                if isinstance(self.request, ssl.SSLSocket):
                    self.request.do_handshake()
                super().setup()

            def handle(self) -> None:
                server._session(self.rfile, self.wfile)

        return Handler

    def _session(self, rfile, wfile) -> None:
        wfile.write(b"* OK fake IMAP ready\r\n")
        selected: FakeFolder | None = None
        for raw in rfile:
            line = raw.rstrip(b"\r\n")
            self.log.append(line)
            parsed = _COMMAND.fullmatch(line)
            if parsed is None:
                wfile.write(b"* BAD unreadable\r\n")
                continue
            tag, command, argument = parsed.group(1), parsed.group(2).upper(), parsed.group(3)
            if command == b"UID FETCH":
                self.fetches += 1
                if self.fetches == self.behaviour.drop_on_fetch:
                    return
            answer, selected = self._answer(command, argument or b"", selected)
            if answer is None:
                wfile.write(tag + b" BAD command not allowed\r\n")
                continue
            wfile.write(answer.replace(b"<tag>", tag))
            if command == b"LOGOUT":
                return

    def _answer(
        self, command: bytes, argument: bytes, selected: FakeFolder | None
    ) -> tuple[bytes | None, FakeFolder | None]:
        if command == b"EXAMINE":
            if self.behaviour.refuse_examine:
                return b"<tag> NO folder is gone\r\n", None
            return self._examine(argument)
        if command in (b"UID SEARCH", b"UID FETCH"):
            return self._in_folder(command, argument, selected), selected
        if command == b"LOGOUT":
            return b"* BYE\r\n<tag> OK bye\r\n", None
        return self._session_command(command, argument), selected

    def _session_command(self, command: bytes, argument: bytes) -> bytes | None:
        if command == b"CAPABILITY":
            return b"* CAPABILITY IMAP4rev1\r\n<tag> OK done\r\n"
        if command == b"LOGIN" and self.behaviour.refuse_login:
            return b"<tag> NO [AUTHENTICATIONFAILED] Invalid credentials\r\n"
        if command == b"LOGIN":
            return b"<tag> OK logged in\r\n"
        if command == b"LIST" and argument == b'"" *':
            return self._list() + b"<tag> OK done\r\n"
        return None

    def _in_folder(
        self, command: bytes, argument: bytes, selected: FakeFolder | None
    ) -> bytes | None:
        if selected is None:
            return None
        if command == b"UID SEARCH" and argument == b"ALL":
            uids = b"".join(b" %d" % mail.uid for mail in selected.mails)
            return b"* SEARCH" + uids + b"\r\n<tag> OK done\r\n"
        uid_set, _, items = argument.partition(b" ")
        if command == b"UID FETCH" and items == FETCH_ITEMS:
            return self._fetch(selected, uid_set) + b"<tag> OK done\r\n"
        return None

    def _list(self) -> bytes:
        lines = []
        for folder in self.folders:
            head = f'* LIST ({folder.flags}) "/" '.encode()
            name = folder.token.encode()
            if folder.literal_name:
                lines.append(head + b"{%d}\r\n" % len(name) + name + b"\r\n")
            else:
                lines.append(head + name + b"\r\n")
        return b"".join(lines)

    def _examine(self, argument: bytes) -> tuple[bytes, FakeFolder | None]:
        for folder in self.folders:
            if argument == _wire_name(folder):
                answer = (
                    b"* %d EXISTS\r\n* OK [UIDVALIDITY %d] ok\r\n<tag> OK [READ-ONLY] done\r\n"
                    % (len(folder.mails), folder.uidvalidity)
                )
                return answer, folder
        return b"<tag> NO no such folder\r\n", None

    def _fetch(self, folder: FakeFolder, uid_set: bytes) -> bytes:
        wanted = {int(uid) for uid in uid_set.split(b",")}
        parts = []
        for number, mail in enumerate(folder.mails, start=1):
            if mail.uid not in wanted:
                continue
            header = mail.from_header()
            meta = b'UID %d INTERNALDATE "%s"' % (mail.uid, mail.internaldate.encode())
            literal = b"BODY[HEADER.FIELDS (FROM)] {%d}\r\n" % len(header) + header
            if self.behaviour.uid_after_literal:
                parts.append(b"* %d FETCH (" % number + literal + b" " + meta + b")\r\n")
            else:
                parts.append(b"* %d FETCH (" % number + meta + b" " + literal + b")\r\n")
            if self.behaviour.unsolicited:
                parts.append(b"* %d FETCH (FLAGS (\\Seen))\r\n" % number)
        return b"".join(parts)


def _wire_name(folder: FakeFolder) -> bytes:
    """The name as the client must send it back: literals come back quoted."""
    if folder.literal_name:
        escaped = folder.token.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'.encode()
    return folder.token.encode()


def mail(uid: int, sender: str = BROKER_MAIL, day: int = 1) -> FakeMail:
    return FakeMail(uid=uid, internaldate=f"{day:02d}-Dec-2026 09:00:00 +0100", sender=sender)


def plain_imap(host: str, port: int) -> imaplib.IMAP4:
    """An IMAP factory without TLS, for the loopback server's default mode."""
    return imaplib.IMAP4(host, port, timeout=2)
