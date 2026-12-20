"""A loopback IMAP server for tests: answers only the commands the scan may send.

It speaks plain IMAP on 127.0.0.1 by default, or IMAP over TLS on any
address when given a server-side TLS context, and logs every command line. Anything
outside CAPABILITY, LOGIN, LIST, EXAMINE, UID SEARCH, UID FETCH of the
reader's fetch items, and LOGOUT gets BAD, and so does a line over 8192 octets.
UID SEARCH knows ALL, OR, HEADER, SUBJECT, FROM, BODY and SINCE; like Gmail, it
answers BAD to more than ``OR_KEYS_ACCEPTED`` keys joined by ``OR``. UID FETCH
knows exactly the sender fetch, exactly the candidate header fetch, and capped
``BODY.PEEK`` sections; a fetch without ``PEEK`` gets BAD. A mail is either a
sender with a fixed subject and body, so tests can prove that neither reaches
the app, or a raw RFC 822 message with CRLF line ends.
"""

import dataclasses
import email.message
import email.parser
import email.policy
import imaplib
import re
import socketserver
import ssl
import sys
import threading
from collections.abc import Callable, Iterator
from datetime import date, datetime

FETCH_ITEMS = b"(UID INTERNALDATE BODY.PEEK[HEADER.FIELDS (FROM)])"
HEAD_ITEMS = (
    b"(UID INTERNALDATE BODY.PEEK[HEADER.FIELDS (FROM MESSAGE-ID IN-REPLY-TO REFERENCES SUBJECT"
    b" AUTO-SUBMITTED PRECEDENCE LIST-UNSUBSCRIBE CONTENT-TYPE)] BODYSTRUCTURE)"
)
LINE_LIMIT = 8192
SUBJECT_SENTINEL = "Subject-Sentinel-41c9"
BODY_SENTINEL = "Body-Sentinel-8d2e"
BROKER_MAIL = "News <news@mail.33mileradius.com>"

_COMMAND = re.compile(rb"([A-Za-z0-9]+) ((?i:UID )?[A-Za-z]+)(?: (.*))?")
_PART_ITEMS = re.compile(rb"\(UID((?: BODY\.PEEK\[\d+(?:\.\d+)*(?:\.HEADER)?\]<0\.\d+>)+)\)")
_PART_ITEM = re.compile(rb"BODY\.PEEK\[([^\]]+)\]<0\.(\d+)>")
OR_KEYS_ACCEPTED = 100
"""Gmail answered 100 keys joined by OR and refused 127 with BAD (probe, 2026-12-20)."""
_SEARCH_TOKEN = re.compile(rb'"((?:[^"\\]|\\.)*)"|([^ "]+)')
_HEADERS = email.parser.HeaderParser(policy=email.policy.compat32)


@dataclasses.dataclass(slots=True)
class FakeMail:
    uid: int
    internaldate: str
    """As IMAP shows it, e.g. ``17-Dec-2026 09:00:00 +0100``."""
    sender: str
    """The raw ``From`` header value; unused when ``raw`` is set."""
    raw: bytes | None = None
    """The whole message, if the test gives one."""

    def message(self) -> bytes:
        if self.raw is not None:
            return self.raw
        return (
            f"From: {self.sender}\r\nSubject: {SUBJECT_SENTINEL}\r\n\r\n{BODY_SENTINEL}\r\n"
        ).encode()

    def from_header(self) -> bytes:
        if self.raw is not None:
            return _header_fields(_node(self.raw).header, {b"FROM"})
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
            if len(raw) > LINE_LIMIT:
                wfile.write(tag + b" BAD line too long\r\n")
                continue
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
        if command == b"UID SEARCH":
            return _search(selected, argument)
        uid_set, _, items = argument.partition(b" ")
        if items == FETCH_ITEMS:
            return self._fetch(selected, uid_set) + b"<tag> OK done\r\n"
        if items == HEAD_ITEMS:
            return _fetch_heads(selected, uid_set) + b"<tag> OK done\r\n"
        if _PART_ITEMS.fullmatch(items):
            return _fetch_parts(selected, uid_set, items) + b"<tag> OK done\r\n"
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


@dataclasses.dataclass(slots=True)
class _Node:
    """A message or MIME part, split as the server sees it."""

    header: bytes
    """The header block with the blank line that ends it."""
    body: bytes
    fields: email.message.Message
    children: list[_Node]
    inner: _Node | None
    """The attached mail of a ``message/rfc822`` part."""


def _node(raw: bytes) -> _Node:
    header, blank, body = raw.partition(b"\r\n\r\n")
    header += blank
    fields = _HEADERS.parsestr(header.decode("latin-1"))
    children, inner = [], None
    if fields.get_content_maintype() == "multipart":
        for piece in body.split(b"--" + fields.get_boundary().encode())[1:]:
            if piece.startswith(b"--"):
                break
            children.append(_node(piece.removeprefix(b"\r\n").removesuffix(b"\r\n")))
    elif fields.get_content_type() == "message/rfc822":
        inner = _node(body)
    return _Node(header, body, fields, children, inner)


def _header_fields(header: bytes, names: set[bytes]) -> bytes:
    """The named fields of a header block, folded lines kept, and the blank line."""
    fields: list[list[bytes]] = []
    for line in header.split(b"\r\n"):
        if line[:1] in (b" ", b"\t") and fields:
            fields[-1].append(line)
        elif line:
            fields.append([line])
    kept = [field for field in fields if field[0].partition(b":")[0].strip().upper() in names]
    return b"".join(b"\r\n".join(field) + b"\r\n" for field in kept) + b"\r\n"


def _bodystructure(node: _Node) -> bytes:
    fields = node.fields
    if node.children:
        children = b"".join(_bodystructure(child) for child in node.children)
        subtype = fields.get_content_subtype().upper().encode()
        boundary = fields.get_boundary().encode()
        return b'(%s "%s" ("BOUNDARY" "%s") NIL NIL NIL)' % (children, subtype, boundary)
    main = fields.get_content_maintype().upper().encode()
    subtype = fields.get_content_subtype().upper().encode()
    charset = fields.get_param("charset")
    params = b'("CHARSET" "%s")' % charset.encode() if charset else b"NIL"
    encoding = fields.get("Content-Transfer-Encoding", "7bit").strip().upper().encode()
    own = b'"%s" "%s" %s NIL NIL "%s" %d' % (main, subtype, params, encoding, len(node.body))
    lines = node.body.count(b"\n")
    if main == b"TEXT":
        own += b" %d" % lines
    if node.inner is not None:
        envelope = b"(NIL NIL NIL NIL NIL NIL NIL NIL NIL NIL)"
        own += b" %s %s %d" % (envelope, _bodystructure(node.inner), lines)
    disposition = fields.get_content_disposition()
    dsp = b'("%s" NIL)' % disposition.upper().encode() if disposition else b"NIL"
    return b"(%s NIL %s NIL NIL)" % (own, dsp)


def _section(node: _Node, section: str) -> bytes | None:
    """The bytes of an IMAP section such as ``1``, ``1.2`` or ``3.HEADER``, or ``None``."""
    *numbers, last = section.split(".")
    try:
        if last == "HEADER":
            return _descend(node, numbers).inner.header
        return _descend(node, [*numbers, last]).body
    except IndexError, AttributeError:
        return None


def _descend(node: _Node, numbers: list[str]) -> _Node:
    for number in numbers:
        if node.inner is not None:
            node = node.inner
        if node.children:
            node = node.children[int(number) - 1]
        elif number != "1":
            raise IndexError(number)
    return node


def _literal(data: bytes | None) -> bytes:
    return b"NIL" if data is None else b"{%d}\r\n" % len(data) + data


def _chosen(folder: FakeFolder, uid_set: bytes) -> Iterator[tuple[int, FakeMail]]:
    wanted = {int(uid) for uid in uid_set.split(b",")}
    for number, mail in enumerate(folder.mails, start=1):
        if mail.uid in wanted:
            yield number, mail


def _fetch_heads(folder: FakeFolder, uid_set: bytes) -> bytes:
    section = re.search(rb"HEADER\.FIELDS \(([^)]*)\)", HEAD_ITEMS)
    names = set(section.group(1).split())
    answer = []
    for number, mail in _chosen(folder, uid_set):
        node = _node(mail.message())
        answer.append(
            b'* %d FETCH (UID %d INTERNALDATE "%s" BODY[%s] %s BODYSTRUCTURE %s)\r\n'
            % (
                number,
                mail.uid,
                mail.internaldate.encode(),
                section.group(0),
                _literal(_header_fields(node.header, names)),
                _bodystructure(node),
            )
        )
    return b"".join(answer)


def _fetch_parts(folder: FakeFolder, uid_set: bytes, items: bytes) -> bytes:
    answer = []
    for number, mail in _chosen(folder, uid_set):
        node = _node(mail.message())
        parts = []
        for section, cap in _PART_ITEM.findall(items):
            data = _section(node, section.decode())
            capped = None if data is None else data[: int(cap)]
            parts.append(b"BODY[%s]<0> %s" % (section, _literal(capped)))
        answer.append(b"* %d FETCH (UID %d %s)\r\n" % (number, mail.uid, b" ".join(parts)))
    return b"".join(answer)


def _search(folder: FakeFolder, argument: bytes) -> bytes | None:
    """Answer ``UID SEARCH``, or ``None`` for a key the fake does not know."""
    tokens = iter(
        quoted.replace(b'\\"', b'"').replace(b"\\\\", b"\\") if atom == b"" else atom
        for quoted, atom in _SEARCH_TOKEN.findall(argument)
    )
    if _SEARCH_TOKEN.findall(argument).count((b"", b"OR")) >= OR_KEYS_ACCEPTED:
        return None
    try:
        keys = [_key(word, tokens) for word in tokens]
    except ValueError, StopIteration:
        return None
    uids = b"".join(b" %d" % mail.uid for mail in folder.mails if all(key(mail) for key in keys))
    return b"* SEARCH" + uids + b"\r\n<tag> OK done\r\n"


def _key(word: bytes, tokens: Iterator[bytes]) -> Callable[[FakeMail], bool]:
    """One search key; matching is a case-insensitive substring test, as in RFC 3501."""
    match word.upper():
        case b"ALL":
            return lambda mail: True
        case b"OR":
            first, second = _key(next(tokens), tokens), _key(next(tokens), tokens)
            return lambda mail: first(mail) or second(mail)
        case b"HEADER":
            name, value = next(tokens), next(tokens)
            return lambda mail: _header_has(mail, name, value)
        case b"SUBJECT" | b"FROM":
            value = next(tokens)
            return lambda mail: _header_has(mail, word, value)
        case b"BODY":
            value = next(tokens).lower()
            return lambda mail: value in _node(mail.message()).body.lower()
        case b"SINCE":
            day = datetime.strptime(next(tokens).decode(), "%d-%b-%Y").date()
            return lambda mail: _received_day(mail) >= day
    raise ValueError(word)


def _header_has(mail: FakeMail, name: bytes, value: bytes) -> bool:
    values = _node(mail.message()).fields.get_all(name.decode(), [])
    wanted = value.decode("latin-1").lower()
    return any(wanted in re.sub(r"\r\n(?=[ \t])", "", str(v)).lower() for v in values)


def _received_day(mail: FakeMail) -> date:
    return datetime.strptime(mail.internaldate[:11], "%d-%b-%Y").date()


def _wire_name(folder: FakeFolder) -> bytes:
    """The name as the client must send it back: literals come back quoted."""
    if folder.literal_name:
        escaped = folder.token.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'.encode()
    return folder.token.encode()


def mail(uid: int, sender: str = BROKER_MAIL, day: int = 1) -> FakeMail:
    return FakeMail(uid=uid, internaldate=f"{day:02d}-Dec-2026 09:00:00 +0100", sender=sender)


def raw_mail(uid: int, raw: bytes, day: int = 1, month: str = "Dec") -> FakeMail:
    return FakeMail(
        uid=uid, internaldate=f"{day:02d}-{month}-2026 09:00:00 +0100", sender="", raw=raw
    )


def plain_imap(host: str, port: int) -> imaplib.IMAP4:
    """An IMAP factory without TLS, for the loopback server's default mode."""
    return imaplib.IMAP4(host, port, timeout=2)
