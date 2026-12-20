"""Build the IMAP searches and parse the responses the scan uses, in ``imaplib``'s shapes.

Pure module: response data in, folders, UIDs and mails out. Folders are
chosen by special-use flag, never by name, and a folder's name token is kept
as the server sent it so it can be sent back unchanged. A mail whose sender
or receipt date cannot be read is counted as skipped, never raised.

Replies are found by server-side search, so the app never reads a header of a
mail that does not refer to one of its letters. The searches carry only the
app's own Message-IDs and references, checked against their own format, so no
value can leave its quotes. A candidate is read in two steps: its headers and
structure, then a capped piece of one part. Everything about a candidate that
comes from a broker or a mail system is read leniently, and what still cannot
be read raises ``CandidateParseError`` and nothing else, so the caller's
per-candidate guard can skip the one mail and go on.
"""

import binascii
import dataclasses
import email.errors
import email.header
import email.parser
import email.policy
import email.utils
import itertools
import re
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta, timezone

from databroker_shield.matching import FolderRole, Sender, parse_sender
from databroker_shield.replies import Dsn

type ResponseItem = bytes | tuple[bytes, bytes] | None
type Value = bytes | None | tuple[Value, ...]
"""One parsed FETCH value: an atom or string, ``None`` for NIL, or a list."""

SEARCH_LIMIT = 8000
"""Octets of search criteria per command.

RFC 7162 section 4 asks clients to keep a command line to about 8192 octets;
the rest is room for the tag, ``UID SEARCH`` and CRLF.
"""
SEARCH_KEYS = 50
"""Keys joined by ``OR`` per command.

Gmail answered a chain of 100 keys and refused one of 127 with ``BAD Could not
parse command`` (read-only probe against Gmail, 2026-12-20); half of what it
accepted leaves room for other servers.
"""

_LIST_LINE = re.compile(rb'\(([^)]*)\) (?:"(?:[^"\\]|\\.)*"|NIL) (.+)')
_MESSAGE_START = re.compile(rb"\d+ \(")
_UID = re.compile(rb"\bUID (\d+)")
_INTERNALDATE = re.compile(rb'\bINTERNALDATE "([^"]*)"')
_DATE = re.compile(rb"([ \d]\d)-([A-Za-z]{3})-(\d{4}) (\d\d):(\d\d):(\d\d) ([+-])(\d\d)(\d\d)")
_MONTH_NAMES = ("Jan", "Feb", "Mar", "Apr", "May", "Jun")
_MONTH_NAMES += ("Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_MONTHS = {name.lower().encode(): number for number, name in enumerate(_MONTH_NAMES, start=1)}
_HEADER_PARSER = email.parser.HeaderParser(policy=email.policy.compat32)
_INBOX = frozenset({b"INBOX", b'"INBOX"'})


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Folder:
    token: bytes
    """The name as an IMAP astring, ready to send back to the server."""
    flags: frozenset[str]
    """Lowercased, such as ``\\all`` or ``\\junk``."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Mail:
    uid: int
    received: datetime
    """The server's receipt time, in UTC."""
    sender: Sender


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class FetchBatch:
    mails: tuple[Mail, ...]
    skipped: int
    """Mails whose sender or receipt date could not be read."""


def parse_list(data: Sequence[ResponseItem]) -> tuple[Folder, ...]:
    """Read ``LIST`` lines; a name sent as a literal comes back quoted."""
    folders = []
    for item in data:
        line, literal = item if isinstance(item, tuple) else (item, None)
        match = _LIST_LINE.fullmatch(line or b"")
        if match is None:
            continue
        # imaplib returns a tuple only when the line ends in a literal: the name.
        token = match.group(2) if literal is None else _quoted(literal)
        flags = frozenset(
            flag.decode("ascii", "replace").lower() for flag in match.group(1).split()
        )
        folders.append(Folder(token=token, flags=flags))
    return tuple(folders)


def choose_folders(folders: Sequence[Folder]) -> dict[FolderRole, Folder]:
    """Main is the ``\\All`` folder, else INBOX; junk is the ``\\Junk`` folder, if any."""
    main = _first(folders, lambda folder: "\\all" in folder.flags) or _first(
        folders, lambda folder: folder.token.upper() in _INBOX
    )
    junk = _first(folders, lambda folder: "\\junk" in folder.flags)
    roles = {FolderRole.MAIN: main, FolderRole.JUNK: junk}
    return {role: folder for role, folder in roles.items() if folder is not None}


def parse_search(data: Sequence[ResponseItem]) -> tuple[int, ...]:
    """Read the UIDs of a ``UID SEARCH`` answer."""
    return tuple(int(uid) for item in data if isinstance(item, bytes) for uid in item.split())


def parse_fetch(data: Sequence[ResponseItem]) -> FetchBatch:
    """Read a ``UID FETCH`` answer; groups without a UID are unsolicited and dropped."""
    mails = []
    skipped = 0
    for text, header in _messages(data):
        uid = _UID.search(text)
        if uid is None:
            continue
        date = _INTERNALDATE.search(text)
        received = parse_internaldate(date.group(1)) if date else None
        sender = parse_from(header)
        if received is None or sender is None:
            skipped += 1
        else:
            mails.append(Mail(uid=int(uid.group(1)), received=received, sender=sender))
    return FetchBatch(mails=tuple(mails), skipped=skipped)


def parse_internaldate(text: bytes) -> datetime | None:
    """Read an IMAP date-time, such as ``17-Dec-2026 09:00:00 +0100``, into UTC."""
    match = _DATE.fullmatch(text)
    if match is None:
        return None
    day, month_name, year, hour, minute, second, sign, offset_h, offset_m = match.groups()
    month = _MONTHS.get(month_name.lower())
    if month is None:
        return None
    offset = timedelta(hours=int(offset_h), minutes=int(offset_m))
    try:
        zone = timezone(-offset if sign == b"-" else offset)
        local = datetime(int(year), month, int(day), int(hour), int(minute), int(second), 0, zone)
        return local.astimezone(UTC)
    except ValueError, OverflowError:
        # OverflowError: the UTC instant lies outside datetime's years 1 to 9999.
        return None


def parse_from(header: bytes) -> Sender | None:
    """Read the one address in a ``From`` header block, or ``None``."""
    text = header.decode("utf-8", "replace")
    values = _HEADER_PARSER.parsestr(text).get_all("From", [])
    if len(values) != 1:
        return None
    addresses = email.utils.getaddresses([str(values[0])], strict=True)
    if len(addresses) != 1 or not addresses[0][1]:
        return None
    return parse_sender(addresses[0][1])


def _messages(data: Sequence[ResponseItem]) -> Iterator[tuple[bytes, bytes]]:
    """Group FETCH items per message: (text outside the literal, the literal)."""
    text = header = None
    for item in data:
        if item is None:
            continue
        if isinstance(item, tuple):
            starts, part, literal = True, item[0], item[1]
        else:
            part, literal = item, b""
            starts = _MESSAGE_START.match(part) is not None
        if starts:
            if text is not None:
                yield text, header
            text, header = part, literal
        elif text is not None:
            text += part
    if text is not None:
        yield text, header


def _quoted(name: bytes) -> bytes:
    return b'"' + name.replace(b"\\", b"\\\\").replace(b'"', b'\\"') + b'"'


def _first(folders: Sequence[Folder], wanted) -> Folder | None:
    return next((folder for folder in folders if wanted(folder)), None)


class CandidateParseError(Exception):
    """A candidate's answer, structure, part or report cannot be read.

    The message is fixed and names no mail content.
    """


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Fetched:
    """One message of a ``UID FETCH`` answer, its items by upper-case name."""

    uid: int
    items: Mapping[str, Value] = dataclasses.field(repr=False)


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Part:
    """A leaf of a mail's structure; an attached mail is one leaf, never opened."""

    section: str
    """The IMAP part number, such as ``1`` or ``1.2``."""
    mime_type: str
    """Lowercased, such as ``text/plain``."""
    charset: str | None
    encoding: str
    """The transfer encoding, lowercased, such as ``quoted-printable``."""
    attachment: bool


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Structure:
    mime_type: str
    """The mail's own type, lowercased, such as ``multipart/report``."""
    parts: tuple[Part, ...]
    """The leaves in order."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Head:
    """What step 1 reads of a candidate: the attribution headers and the structure.

    The ``Content-Type`` header is fetched too, but the type comes from the structure.
    Addresses, Message-IDs and the subject stay out of the repr, so a log never shows them.
    """

    uid: int
    received: datetime
    """The server's receipt time, in UTC."""
    sender: Sender | None = dataclasses.field(repr=False)
    """``None`` when the ``From`` header holds not exactly one readable address."""
    message_id: str | None = dataclasses.field(repr=False)
    in_reply_to: tuple[str, ...] = dataclasses.field(repr=False)
    references: tuple[str, ...] = dataclasses.field(repr=False)
    subject: str = dataclasses.field(repr=False)
    """Decoded; it carries the letter's reference."""
    auto_submitted: str | None
    precedence: str | None
    list_unsubscribe: bool
    structure: Structure


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class DsnParts:
    """The parts of a delivery-status report that step 2 reads."""

    status: Part
    returned: Part | None
    """The returned mail or its headers, if the report carries either."""

    @property
    def sections(self) -> tuple[str, ...]:
        """The sections to fetch: the status, then the returned headers only."""
        if self.returned is None:
            return (self.status.section,)
        return (self.status.section, _returned_section(self.returned))


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class DsnReport:
    recipients: tuple[Dsn, ...]
    returned_message_id: str | None
    """The returned mail's own Message-ID. A follow-up names the original letter
    in its References, so only this field tells which of the app's mails bounced."""


def candidate_searches(
    *, message_ids: Sequence[str], references: Sequence[str], since: datetime
) -> tuple[str, ...]:
    """``UID SEARCH`` criteria for mail that refers to one of the app's letters.

    Replies are found by threading header or by the reference in the subject;
    delivery-status reports only from a mailer daemon that quotes one of the
    app's Message-IDs, so a report on mail the app never sent is not found.
    Each criteria string stays within ``SEARCH_LIMIT`` and ``SEARCH_KEYS`` and carries ``SINCE``.
    ``SINCE`` compares dates in the server's zone, so it starts a day before
    ``since``. A value that is not in the app's own format raises ``ValueError``.
    """
    ids = [_checked(_OWN_MESSAGE_ID, message_id) for message_id in message_ids]
    refs = [_checked(_OWN_REFERENCE, reference) for reference in references]
    day = (since.astimezone(UTC) - timedelta(days=1)).date()
    threads = [f'HEADER {name} "{id_}"' for id_ in ids for name in ("In-Reply-To", "References")]
    threads += [f'SUBJECT "DBS-{reference}"' for reference in refs]
    reports = [f'BODY "{id_}"' for id_ in ids]
    since_key = f"SINCE {_imap_date(day)}"
    return (
        *_chunks(since_key, threads),
        *_chunks(f'{since_key} FROM "mailer-daemon"', reports),
    )


def parse_fetch_items(data: Sequence[ResponseItem]) -> tuple[Fetched, ...]:
    """Read a ``UID FETCH`` answer with any number of literals per message.

    A message without a UID is unsolicited and dropped; so is one whose answer
    cannot be read. The caller compares the UIDs it asked for with those it got.
    """
    fetched = []
    for segments in _responses(data):
        try:
            message = _fetched(segments)
        except CandidateParseError:
            continue
        if message is not None:
            fetched.append(message)
    return tuple(fetched)


def parse_head(fetched: Fetched) -> Head:
    """Read step 1: receipt date, the header fields and ``BODYSTRUCTURE``."""
    date_value = fetched.items.get("INTERNALDATE")
    received = parse_internaldate(date_value) if isinstance(date_value, bytes) else None
    if received is None:
        raise CandidateParseError("unreadable receipt date")
    header = next(
        (value for name, value in fetched.items.items() if name.startswith(_HEAD_FIELDS)), None
    )
    if not isinstance(header, bytes):
        raise CandidateParseError("missing header fields")
    fields = _HEADER_PARSER.parsestr(header.decode("utf-8", "replace"))
    return Head(
        uid=fetched.uid,
        received=received,
        sender=parse_from(header),
        message_id=next(iter(_ids(fields.get("Message-ID"))), None),
        in_reply_to=_ids(fields.get("In-Reply-To")),
        references=_ids(fields.get("References")),
        subject=_decoded(_unfolded(fields.get("Subject", ""))),
        auto_submitted=_stripped(fields.get("Auto-Submitted")),
        precedence=_stripped(fields.get("Precedence")),
        list_unsubscribe="List-Unsubscribe" in fields,
        structure=_structure(fetched.items.get("BODYSTRUCTURE")),
    )


def text_part(structure: Structure) -> Part | None:
    """The first ``text/plain`` part, else the first ``text/html`` part, never an attachment."""
    for wanted in ("text/plain", "text/html"):
        for part in structure.parts:
            if part.mime_type == wanted and not part.attachment:
                return part
    return None


def dsn_parts(structure: Structure) -> DsnParts | None:
    """The status and returned-headers parts of a delivery-status report, or ``None``."""
    if structure.mime_type != "multipart/report":
        return None
    status = _first_of(structure, ("message/delivery-status",))
    if status is None:
        return None
    return DsnParts(
        status=status, returned=_first_of(structure, ("text/rfc822-headers", "message/rfc822"))
    )


def read_text(fetched: Fetched, part: Part) -> str:
    """Decode the fetched, possibly capped piece of ``part``."""
    return _charset_decoded(_section_decoded(fetched, part), part.charset)


def parse_dsn(fetched: Fetched, parts: DsnParts) -> DsnReport:
    """Read each recipient's ``Action`` and ``Status`` and the returned mail's Message-ID."""
    recipients = _recipients(_section_decoded(fetched, parts.status).decode("utf-8", "replace"))
    returned_id = None
    if parts.returned is not None:
        if parts.returned.mime_type == "message/rfc822":
            # The ``n.HEADER`` section is the attached mail's raw header block.
            header = _section(fetched, _returned_section(parts.returned))
        else:
            header = _section_decoded(fetched, parts.returned)
        fields = _HEADER_PARSER.parsestr(header.decode("utf-8", "replace"))
        returned_id = next(iter(_ids(fields.get("Message-ID"))), None)
    return DsnReport(recipients=recipients, returned_message_id=returned_id)


_ID_CHAR = r"[!#-;=?A-\[\]-~]"
"""Printable ASCII without space, quote, backslash, angle brackets and ``@``."""
_OWN_MESSAGE_ID = re.compile(rf"<{_ID_CHAR}+@{_ID_CHAR}+>", re.ASCII)
_OWN_REFERENCE = re.compile(r"[A-Z2-7]{10}")
_HEAD_FIELDS = "BODY[HEADER.FIELDS"
_MESSAGE_ID_TOKEN = re.compile(r"<[^<>\s]+>")
_LITERAL_MARK = re.compile(rb"\{\d+\}")
_ATOM_END = frozenset(b' ()"')
_MAX_NESTING = 20
_NOT_BASE64 = re.compile(rb"[^A-Za-z0-9+/=]")
_PARTIAL_ESCAPE = re.compile(rb"=(?:[0-9A-Fa-f]|\r)?\Z")
_BLANK_LINE = re.compile(r"\r?\n[ \t]*\r?\n")
_FOLD = re.compile(r"\r?\n(?=[ \t])")
_STATUS_CODE = re.compile(r"[245]\.\d{1,3}\.\d{1,3}(?!\d)")


def _checked(pattern: re.Pattern[str], value: str) -> str:
    if pattern.fullmatch(value) is None:
        raise ValueError("not a value in the app's own format")
    return value


def _imap_date(day: date) -> str:
    return f"{day.day}-{_MONTH_NAMES[day.month - 1]}-{day.year}"


def _chunks(prefix: str, keys: Sequence[str]) -> Iterator[str]:
    """``prefix`` and ``OR`` chains of ``keys``, within ``SEARCH_KEYS`` and ``SEARCH_LIMIT``."""
    chunk: list[str] = []
    length = len(prefix)
    for key in keys:
        # " key", and "OR " for every key after the first.
        added = len(key) + 1 + (3 if chunk else 0)
        if chunk and (length + added > SEARCH_LIMIT or len(chunk) == SEARCH_KEYS):
            yield _or_chain(prefix, chunk)
            chunk, length, added = [], len(prefix), len(key) + 1
        chunk.append(key)
        length += added
    if chunk:
        yield _or_chain(prefix, chunk)


def _or_chain(prefix: str, keys: Sequence[str]) -> str:
    return f"{prefix} {'OR ' * (len(keys) - 1)}{' '.join(keys)}"


def _responses(data: Sequence[ResponseItem]) -> Iterator[list[tuple[bytes, bytes | None]]]:
    """Group FETCH items per message as (text, literal after it) segments."""
    current: list[tuple[bytes, bytes | None]] | None = None
    for item in data:
        if item is None:
            continue
        text, literal = item if isinstance(item, tuple) else (item, None)
        if _MESSAGE_START.match(text):
            if current is not None:
                yield current
            current = [(text, literal)]
        elif current is not None:
            current.append((text, literal))
    if current is not None:
        yield current


def _fetched(segments: list[tuple[bytes, bytes | None]]) -> Fetched | None:
    tree = _tree(segments)
    if len(tree) != 2 or not isinstance(tree[1], tuple) or len(tree[1]) % 2:
        raise CandidateParseError("unreadable answer")
    items: dict[str, Value] = {}
    for name, value in itertools.batched(tree[1], 2, strict=True):
        if not isinstance(name, bytes):
            raise CandidateParseError("unreadable answer")
        items[name.decode("ascii", "replace").upper()] = value
    uid = items.get("UID")
    if not isinstance(uid, bytes) or not uid.isdigit():
        return None
    return Fetched(uid=int(uid), items=items)


def _tree(segments: list[tuple[bytes, bytes | None]]) -> tuple[Value, ...]:
    """Tokenize one message's answer into nested tuples, without recursion."""
    stack: list[list[Value]] = [[]]
    for text, literal in segments:
        if _tokens(text, literal, stack) is not None:
            raise CandidateParseError("unreadable answer")
    if len(stack) != 1:
        raise CandidateParseError("unreadable answer")
    return tuple(stack[0])


def _tokens(text: bytes, literal: bytes | None, stack: list[list[Value]]) -> bytes | None:
    """Add the values of ``text`` to ``stack``; return ``literal`` if nothing used it."""
    index = 0
    while index < len(text):
        char = text[index]
        if char == 0x20:
            index += 1
        elif char == 0x28:
            stack.append([])
            index += 1
        elif char == 0x29:
            if len(stack) == 1:
                raise CandidateParseError("unreadable answer")
            done = tuple(stack.pop())
            stack[-1].append(done)
            index += 1
        elif char == 0x7B:
            if literal is None or _LITERAL_MARK.fullmatch(text, index) is None:
                raise CandidateParseError("unreadable answer")
            stack[-1].append(literal)
            index, literal = len(text), None
        else:
            value, index = _string(text, index) if char == 0x22 else _atom(text, index)
            stack[-1].append(value)
    return literal


def _string(text: bytes, index: int) -> tuple[bytes, int]:
    """Read the quoted string at ``text[index]``; return it and the index after it."""
    value = bytearray()
    index += 1
    while index < len(text):
        char = text[index]
        if char == 0x22:
            return bytes(value), index + 1
        if char == 0x5C:
            index += 1
            if index == len(text):
                break
            char = text[index]
        value.append(char)
        index += 1
    raise CandidateParseError("unreadable answer")


def _atom(text: bytes, index: int) -> tuple[bytes | None, int]:
    """Read an atom, a bracketed section such as ``BODY[HEADER.FIELDS (FROM)]`` included."""
    start = index
    while index < len(text) and text[index] not in _ATOM_END:
        if text[index] == 0x5B:
            index = text.find(b"]", index)
            if index < 0:
                raise CandidateParseError("unreadable answer")
        index += 1
    atom = text[start:index]
    return (None if atom.upper() == b"NIL" else atom), index


def _structure(value: Value) -> Structure:
    if not isinstance(value, tuple):
        raise CandidateParseError("unreadable structure")
    mime_type, parts = _body(value, "", 0)
    return Structure(mime_type=mime_type, parts=tuple(parts))


def _body(node: tuple[Value, ...], section: str, depth: int) -> tuple[str, list[Part]]:
    if depth > _MAX_NESTING:
        raise CandidateParseError("unreadable structure")
    if node and isinstance(node[0], tuple):
        return _multipart(node, section, depth)
    part = _single(node, section or "1")
    return part.mime_type, [part]


def _multipart(node: tuple[Value, ...], section: str, depth: int) -> tuple[str, list[Part]]:
    children = list(itertools.takewhile(lambda value: isinstance(value, tuple), node))
    rest = node[len(children) :]
    if not rest or not isinstance(rest[0], bytes):
        raise CandidateParseError("unreadable structure")
    parts = []
    for number, child in enumerate(children, start=1):
        _, leaves = _body(child, f"{section}.{number}" if section else str(number), depth + 1)
        parts += leaves
    return "multipart/" + _ascii(rest[0]).lower(), parts


def _single(node: tuple[Value, ...], section: str) -> Part:
    """Read a non-multipart body: type, subtype, parameters, id, description, encoding, size."""
    if len(node) < 7:
        raise CandidateParseError("unreadable structure")
    main, sub, params, _, _, encoding, _ = node[:7]
    if not all(isinstance(value, bytes) for value in (main, sub, encoding)):
        raise CandidateParseError("unreadable structure")
    mime_type = f"{_ascii(main)}/{_ascii(sub)}".lower()
    # Extension data follows the type's own fields: MD5, then the disposition.
    disposition_at = _extension_start(mime_type) + 1
    disposition = node[disposition_at] if len(node) > disposition_at else None
    return Part(
        section=section,
        mime_type=mime_type,
        charset=_params(params).get("charset"),
        encoding=_ascii(encoding).lower(),
        attachment=isinstance(disposition, tuple)
        and bool(disposition)
        and isinstance(disposition[0], bytes)
        and disposition[0].lower() == b"attachment",
    )


def _extension_start(mime_type: str) -> int:
    """Text adds a line count, an attached mail its envelope, structure and line count."""
    if mime_type == "message/rfc822":
        return 10
    return 8 if mime_type.startswith("text/") else 7


def _params(value: Value) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, tuple) or len(value) % 2:
        raise CandidateParseError("unreadable structure")
    if not all(isinstance(item, bytes) for item in value):
        raise CandidateParseError("unreadable structure")
    return {
        _ascii(name).lower(): _ascii(param)
        for name, param in itertools.batched(value, 2, strict=True)
    }


def _ascii(value: bytes) -> str:
    return value.decode("ascii", "replace")


def _first_of(structure: Structure, mime_types: tuple[str, ...]) -> Part | None:
    return next((part for part in structure.parts if part.mime_type in mime_types), None)


def _returned_section(part: Part) -> str:
    return f"{part.section}.HEADER" if part.mime_type == "message/rfc822" else part.section


def _section(fetched: Fetched, section: str) -> bytes:
    for name in (f"BODY[{section}]<0>", f"BODY[{section}]"):
        if name in fetched.items:
            value = fetched.items[name]
            if value is None:
                return b""
            if isinstance(value, bytes):
                return value
    raise CandidateParseError("missing part")


def _section_decoded(fetched: Fetched, part: Part) -> bytes:
    """The part's bytes without transfer encoding; a cut at the cap is tolerated."""
    data = _section(fetched, part.section)
    match part.encoding.lower():
        case "base64":
            clean = _NOT_BASE64.sub(b"", data)
            try:
                return binascii.a2b_base64(clean[: len(clean) - len(clean) % 4])
            except binascii.Error:
                raise CandidateParseError("unreadable part") from None
        case "quoted-printable":
            return binascii.a2b_qp(_PARTIAL_ESCAPE.sub(b"", data))
        case _:
            return data


def _charset_decoded(data: bytes, charset: str | None) -> str:
    try:
        return data.decode(charset or "utf-8", "replace")
    except LookupError, ValueError:
        # Unknown, not a text codec, or a codec without "replace", such as idna.
        return data.decode("utf-8", "replace")


def _recipients(text: str) -> tuple[Dsn, ...]:
    """Read the per-recipient groups that follow the per-message group."""
    recipients = []
    for block in _BLANK_LINE.split(text.strip())[1:]:
        fields: dict[str, str] = {}
        for line in _FOLD.sub("", block).splitlines():
            name, colon, value = line.partition(":")
            if colon:
                fields.setdefault(name.strip().lower(), value.strip())
        status = _STATUS_CODE.match(fields.get("status", ""))
        if "action" not in fields or status is None:
            raise CandidateParseError("unreadable report")
        recipients.append(Dsn(action=fields["action"], status=status.group(0)))
    if not recipients:
        raise CandidateParseError("unreadable report")
    return tuple(recipients)


def _ids(value: object) -> tuple[str, ...]:
    return tuple(_MESSAGE_ID_TOKEN.findall(str(value))) if value is not None else ()


def _unfolded(value: object) -> str:
    return _FOLD.sub("", str(value))


def _stripped(value: object) -> str | None:
    return str(value).strip() if value is not None else None


def _decoded(value: str) -> str:
    """Decode encoded words; a header that cannot be decoded stays as sent.

    ``MessageError`` covers both a malformed header and a charset name that is
    not ASCII, which ``make_header`` refuses with ``CharsetError``.
    """
    try:
        return str(email.header.make_header(email.header.decode_header(value)))
    except email.errors.MessageError, LookupError, ValueError:
        return value
