"""Confirming a person's mail address with a code mailed to it (KTD8).

The owner asks for a code on the panel, which queues one ``email_code`` row.
The sender claims it with ``code_to_send``, mails the code and records it with
``record_code_sent``; only then does the row hold the code's HMAC and expiry.
The plain code lives only in memory and in the mail. The HMAC key lives only
in the process, so a restart leaves every stored MAC useless.

A code is valid for 24 hours from sending and works once; five wrong entries
use it up. A new code can be asked for 10 minutes after the last one, and at
most 3 codes a day go to one address and are asked for by one owner. Both
limits count the send log and the queued rows; the send log keeps only a hash
of the address, so deleting and adding an address again resets nothing.

The owned functions carry the owner inside their SQL, like ``people``'s: an
identity the owner does not own, that is no current, unconfirmed mail
address, or that does not exist, raises the same ``NotFound``.
"""

import dataclasses
import hashlib
import hmac
import re
import secrets
import sqlite3
from collections.abc import Callable
from datetime import datetime, timedelta
from enum import StrEnum

from databroker_shield.people import HaUser, NotFound
from databroker_shield.requests import CodeState
from databroker_shield.sending import DAY, MailKind
from databroker_shield.store import transaction, utc_iso

LIFETIME = timedelta(hours=24)
"""How long a code is valid after it was sent."""
RESEND_AFTER = timedelta(minutes=10)
"""How long after one code the next one can be asked for."""
ATTEMPTS = 5
LIMIT_A_DAY = 3
"""Codes a day per owner and per address, queued or sent."""

_DIGITS = re.compile(r"[0-9]{6}")
_GMAIL = frozenset({"gmail.com", "googlemail.com"})


@dataclasses.dataclass(frozen=True, slots=True)
class Code:
    """Six ASCII digits. Raises ``ValueError`` for anything else; never shown in a repr."""

    digits: str = dataclasses.field(repr=False)

    def __post_init__(self) -> None:
        if not _DIGITS.fullmatch(self.digits):
            raise ValueError("a confirmation code is six ASCII digits")


def random_code() -> Code:
    return Code(f"{secrets.randbelow(10**6):06d}")


class Refusal(StrEnum):
    """Why a code was not queued; nothing was written."""

    WORK_MAILBOX = "work_mailbox"
    """The address delivers to the work mailbox itself (R5)."""
    TOO_SOON = "too_soon"
    OWNER_LIMIT = "owner_limit"
    ADDRESS_LIMIT = "address_limit"


class CodeRefused(Exception):
    def __init__(self, reason: Refusal) -> None:
        super().__init__(f"no code queued: {reason}")
        self.reason = reason


class Entry(StrEnum):
    """What entering a code did."""

    CONFIRMED = "confirmed"
    WRONG = "wrong"
    """One attempt used up; the fifth wrong one also deletes the code."""
    EXPIRED = "expired"
    NO_CODE = "no_code"
    """No code was sent for the address, or it is used up."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class CodeMail:
    """A claimed code: whom it goes to, the code itself, and its send log row."""

    identity_id: int
    recipient: str
    code: Code
    queued_at: str
    """The row's ``created_at``; a code asked for again later replaces the row."""
    log_id: int


def canonical_address(address: str) -> str:
    """The mailbox a normalised address delivers to.

    For ``gmail.com`` and ``googlemail.com`` dots and a ``+tag`` in the local
    part do not count, and ``googlemail.com`` is ``gmail.com``.
    """
    local, _, domain = address.rpartition("@")
    if domain not in _GMAIL:
        return address
    return f"{local.partition('+')[0].replace('.', '')}@gmail.com"


def address_sha(address: str) -> str:
    """What the send log keeps of an address: the hash of its canonical form."""
    return hashlib.sha256(canonical_address(address).encode()).hexdigest()


def request_code_owned(
    conn: sqlite3.Connection,
    owner: HaUser,
    identity_id: int,
    *,
    work_mailbox: str,
    now: datetime,
) -> None:
    """Queue a code for the address, replacing an older code; ``CodeRefused`` writes nothing."""
    with transaction(conn):
        address, last = _open_address(conn, owner, identity_id)
        canonical = canonical_address(address)
        if canonical == canonical_address(work_mailbox):
            raise CodeRefused(Refusal.WORK_MAILBOX)
        if last is not None and now < datetime.fromisoformat(last) + RESEND_AFTER:
            raise CodeRefused(Refusal.TOO_SOON)
        if _owner_codes(conn, owner, identity_id, now) >= LIMIT_A_DAY:
            raise CodeRefused(Refusal.OWNER_LIMIT)
        if _address_codes(conn, canonical, identity_id, now) >= LIMIT_A_DAY:
            raise CodeRefused(Refusal.ADDRESS_LIMIT)
        conn.execute(
            "INSERT INTO email_code (identity_id, state, attempts_left, created_at)"
            " VALUES (:id, :queued, :attempts, :at) ON CONFLICT (identity_id) DO UPDATE"
            " SET state = :queued, mac = NULL, expires_at = NULL,"
            " attempts_left = :attempts, created_at = :at",
            {
                "id": identity_id,
                "queued": CodeState.QUEUED,
                "attempts": ATTEMPTS,
                "at": utc_iso(now),
            },
        )


def _open_address(
    conn: sqlite3.Connection, owner: HaUser, identity_id: int
) -> tuple[str, str | None]:
    """The address and its code's ``created_at``, if any; ``NotFound`` unless open and owned."""
    row = conn.execute(
        "SELECT i.normalized, c.created_at FROM identity i JOIN person p ON p.id = i.person_id"
        " LEFT JOIN email_code c ON c.identity_id = i.id"
        " WHERE i.id = ? AND p.owner_user_id = ? AND i.kind = 'email'"
        " AND i.status = 'current' AND i.verified_at IS NULL",
        (identity_id, owner.id),
    ).fetchone()
    if row is None:
        raise NotFound()
    return row


def _owner_codes(conn: sqlite3.Connection, owner: HaUser, identity_id: int, now: datetime) -> int:
    """Codes the owner had sent in the last 24 hours, and has queued for other addresses."""
    sent = conn.execute(
        "SELECT sent_at FROM send_log WHERE kind = ? AND owner_user_id = ?",
        (MailKind.CODE, owner.id),
    )
    (queued,) = conn.execute(
        "SELECT count(*) FROM email_code c JOIN identity i ON i.id = c.identity_id"
        " JOIN person p ON p.id = i.person_id"
        " WHERE c.state = ? AND p.owner_user_id = ? AND c.identity_id != ?",
        (CodeState.QUEUED, owner.id, identity_id),
    ).fetchone()
    return _within_day(sent, now) + queued


def _address_codes(
    conn: sqlite3.Connection, canonical: str, identity_id: int, now: datetime
) -> int:
    """Codes sent to the address in the last 24 hours, and queued for it under other identities."""
    sent = conn.execute(
        "SELECT sent_at FROM send_log WHERE kind = ? AND address_sha = ?",
        (MailKind.CODE, address_sha(canonical)),
    )
    queued = conn.execute(
        "SELECT i.normalized FROM email_code c JOIN identity i ON i.id = c.identity_id"
        " WHERE c.state = ? AND c.identity_id != ?",
        (CodeState.QUEUED, identity_id),
    )
    others = sum(canonical_address(address) == canonical for (address,) in queued)
    return _within_day(sent, now) + others


def _within_day(rows: sqlite3.Cursor, now: datetime) -> int:
    return sum(now - datetime.fromisoformat(sent_at) < DAY for (sent_at,) in rows)


def code_to_send(
    conn: sqlite3.Connection, *, now: datetime, new_code: Callable[[], Code] = random_code
) -> CodeMail | None:
    """Claim the oldest queued code with a new random code and a send log row; None if none.

    Runs inside the sender's transaction. The row stays queued until
    ``record_code_sent``, so a pass that fails before handing the mail over can
    claim it again.
    """
    row = conn.execute(
        "SELECT c.identity_id, i.normalized, c.created_at, p.owner_user_id FROM email_code c"
        " JOIN identity i ON i.id = c.identity_id JOIN person p ON p.id = i.person_id"
        " WHERE c.state = ? ORDER BY c.created_at, c.identity_id LIMIT 1",
        (CodeState.QUEUED,),
    ).fetchone()
    if row is None:
        return None
    identity_id, address, queued_at, owner_id = row
    log_id = conn.execute(
        "INSERT INTO send_log (kind, sent_at, owner_user_id, address_sha) VALUES (?, ?, ?, ?)",
        (MailKind.CODE, utc_iso(now), owner_id, address_sha(address)),
    ).lastrowid
    return CodeMail(
        identity_id=identity_id,
        recipient=address,
        code=new_code(),
        queued_at=queued_at,
        log_id=log_id,
    )


def record_code_sent(
    conn: sqlite3.Connection, mail: CodeMail, *, key: bytes, now: datetime
) -> bool:
    """Store the sent code's MAC and expiry; False when its row was replaced or deleted meanwhile.

    Runs inside the sender's transaction.
    """
    cursor = conn.execute(
        "UPDATE email_code SET state = ?, mac = ?, expires_at = ?"
        " WHERE identity_id = ? AND state = ? AND created_at = ?",
        (
            CodeState.SENT,
            _mac(key, mail.identity_id, mail.code),
            utc_iso(now + LIFETIME),
            mail.identity_id,
            CodeState.QUEUED,
            mail.queued_at,
        ),
    )
    return cursor.rowcount == 1


def drop_refused_code(conn: sqlite3.Connection, mail: CodeMail) -> None:
    """Delete a code the mail server refused, unless it was asked for again meanwhile.

    Its send log row stays, so the refused mail counts for the limits. Runs inside
    the sender's transaction.
    """
    conn.execute(
        "DELETE FROM email_code WHERE identity_id = ? AND state = ? AND created_at = ?",
        (mail.identity_id, CodeState.QUEUED, mail.queued_at),
    )


def drop_every_code(conn: sqlite3.Connection) -> None:
    """At a start every code dies: the key of its MAC lived only in the process before."""
    conn.execute("DELETE FROM email_code")


def confirm_code_owned(
    conn: sqlite3.Connection,
    owner: HaUser,
    identity_id: int,
    code: Code,
    *,
    key: bytes,
    now: datetime,
) -> Entry:
    """Check an entered code in one transaction; a wrong one is never rolled back.

    A right one confirms the address, deletes the code, and marks every broker
    with evidence already stored under the address as notified for the person,
    so confirming announces nothing old (R6).
    """
    with transaction(conn):
        _open_address(conn, owner, identity_id)
        row = conn.execute(
            "SELECT mac, expires_at, attempts_left FROM email_code"
            " WHERE identity_id = ? AND state = ?",
            (identity_id, CodeState.SENT),
        ).fetchone()
        if row is None:
            return Entry.NO_CODE
        mac, expires_at, attempts_left = row
        if now >= datetime.fromisoformat(expires_at):
            _delete_code(conn, identity_id)
            return Entry.EXPIRED
        if not hmac.compare_digest(mac, _mac(key, identity_id, code)):
            if attempts_left == 1:
                _delete_code(conn, identity_id)
            else:
                conn.execute(
                    "UPDATE email_code SET attempts_left = attempts_left - 1 WHERE identity_id = ?",
                    (identity_id,),
                )
            return Entry.WRONG
        _delete_code(conn, identity_id)
        confirmed_at = utc_iso(now)
        conn.execute(
            "UPDATE identity SET verified_at = ? WHERE id = ?", (confirmed_at, identity_id)
        )
        # Every folder role: the join ignores it, as pending_notices does.
        conn.execute(
            "INSERT INTO notified_broker (person_id, broker_key, notified_at)"
            " SELECT DISTINCT i.person_id, e.broker_key, ? FROM identity i"
            " JOIN evidence e ON e.mailbox = i.normalized WHERE i.id = ?"
            " ON CONFLICT DO NOTHING",
            (confirmed_at, identity_id),
        )
        return Entry.CONFIRMED


def live_codes(
    conn: sqlite3.Connection, owner: HaUser, person_id: int, *, now: datetime
) -> dict[int, CodeState]:
    """The state of each code of the person's addresses that can still be sent or entered."""
    rows = conn.execute(
        "SELECT c.identity_id, c.state, c.expires_at FROM email_code c"
        " JOIN identity i ON i.id = c.identity_id JOIN person p ON p.id = i.person_id"
        " WHERE p.id = ? AND p.owner_user_id = ?",
        (person_id, owner.id),
    )
    return {
        identity_id: CodeState(state)
        for identity_id, state, expires_at in rows
        if expires_at is None or now < datetime.fromisoformat(expires_at)
    }


def _delete_code(conn: sqlite3.Connection, identity_id: int) -> None:
    conn.execute("DELETE FROM email_code WHERE identity_id = ?", (identity_id,))


def _mac(key: bytes, identity_id: int, code: Code) -> str:
    message = f"{identity_id}:{code.digits}".encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()
