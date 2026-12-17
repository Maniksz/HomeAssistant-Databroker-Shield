"""Parse the IMAP responses the scan uses, in the shapes ``imaplib`` returns.

Pure module: response data in, folders, UIDs and mails out. Folders are
chosen by special-use flag, never by name, and a folder's name token is kept
as the server sent it so it can be sent back unchanged. A mail whose sender
or receipt date cannot be read is counted as skipped, never raised.
"""

import dataclasses
import email.parser
import email.policy
import email.utils
import re
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta, timezone

from databroker_shield.matching import FolderRole, Sender, parse_sender

type ResponseItem = bytes | tuple[bytes, bytes] | None

_LIST_LINE = re.compile(rb'\(([^)]*)\) (?:"(?:[^"\\]|\\.)*"|NIL) (.+)')
_MESSAGE_START = re.compile(rb"\d+ \(")
_UID = re.compile(rb"\bUID (\d+)")
_INTERNALDATE = re.compile(rb'\bINTERNALDATE "([^"]*)"')
_DATE = re.compile(rb"([ \d]\d)-([A-Za-z]{3})-(\d{4}) (\d\d):(\d\d):(\d\d) ([+-])(\d\d)(\d\d)")
_MONTHS = {
    name: number
    for number, name in enumerate(
        b"jan feb mar apr may jun jul aug sep oct nov dec".split(), start=1
    )
}
_FROM_PARSER = email.parser.HeaderParser(policy=email.policy.compat32)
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
    values = _FROM_PARSER.parsestr(text).get_all("From", [])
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
