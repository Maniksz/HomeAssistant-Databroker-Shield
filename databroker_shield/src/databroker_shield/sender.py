"""The sender: one daemon thread hands every outgoing mail to the mail server (KTD6).

One ``Sender.run_pass`` per wake. A pass first records an outcome an earlier
pass could not record, and then claims nothing new. Otherwise it reads its plan
in one short transaction: the pause, the 24-hour budget and the next item. A
queued code goes first, then the oldest queued follow-up its letter still needs
(``followups``), under the letters' budget; else the person and broker of the
oldest approval, with every approved, unclaimed request of that person and
broker, checked again as the person's page would show them now
(``approval.recheck``). The claim stores the
letter in state ``sending`` with reference, Message-ID and recipient, adds a send
log row, and commits before any network traffic. The mail goes out with no
transaction open; a second short transaction records the outcome. A follow-up
is claimed the same way, as ``sending`` with a send log row; recording it folds
it into its letter's outcome, and a handed-over letter gets its waiting outcome
and closes the outcomes of the person's earlier letters to that broker (KTD13).
Each letter and each reminder raises its ``metrics`` tally once, when it leaves
``sending`` handed over, confirmed or not, here or at the start-time recovery.

An outcome before DATA frees the requests and deletes the letter and its log
row, so the budget counts only mail handed over. A quota, rate or spam answer
also pauses all sending, also across a restart; a refused login stops it until
the app restarts, shared with the panel's connection test. A letter whose
handover is unknown is never sent again on its own (R17). Between two mails the
sender waits 60 to 120 seconds, chosen at random.

Log lines are fixed and written only when what they say changes (KTD13). None
names a person, an address, a broker or a reference, and an unexpected error is
named by its class only. A pass never raises. ``SenderThread`` runs the passes
in a daemon thread, at each wake and at least once a minute.
"""

import dataclasses
import enum
import json
import secrets
import sqlite3
import threading
from collections.abc import Callable, Mapping
from contextlib import closing
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from email.utils import format_datetime
from typing import Protocol, TextIO

from databroker_shield import (
    approval,
    confirmation,
    contacts,
    followups,
    letters,
    metrics,
    people,
)
from databroker_shield.approval import Claimable
from databroker_shield.confirmation import Code, CodeMail, random_code
from databroker_shield.letters import Letter, PreviousRound, RandomBytes
from databroker_shield.metrics import Tally
from databroker_shield.outcomes import FollowupRefused, FollowupSent
from databroker_shield.pass_thread import PassThread
from databroker_shield.requests import HANDED_OVER, FollowupKind, LetterState, OutcomeState
from databroker_shield.sending import (
    SPACING,
    Ledger,
    MailKind,
    Pause,
    PauseReason,
    SentMail,
    budget,
)
from databroker_shield.settings import SmtpSettings
from databroker_shield.smtp_client import (
    LoginRefused,
    Quota,
    RateLimited,
    Refused,
    SendOutcome,
    Sent,
    Spam,
    Transient,
    UnexpectedError,
    Unknown,
)
from databroker_shield.store import canonical_json, load_current, transaction, utc_iso
from databroker_shield.sync import StoredRecord
from databroker_shield.upstream import RecordKey

TICK_SECONDS = 60.0
"""The longest wait between two passes."""
LOG_KEPT = timedelta(days=7)
"""How long a send log row is kept; the budget reads only the last 24 hours."""
LOGIN_REFUSED_LINE = "send: login refused; sending stops until the app restarts"
_SPREAD = timedelta(seconds=60)
"""The random part of the wait between two mails, on top of the spacing."""
_PAUSES: Mapping[type, tuple[PauseReason, timedelta]] = {
    Quota: (PauseReason.QUOTA, timedelta(hours=24)),
    Spam: (PauseReason.SPAM, timedelta(hours=24)),
    RateLimited: (PauseReason.RATE_LIMITED, timedelta(hours=2)),
}
_BUSY = (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
_OLDEST_FOLLOWUP = (
    "SELECT f.id, f.kind, f.message_id, l.id, l.person_id, l.broker_key,"
    " coalesce(l.redirect_to, l.recipient), l.laws,"
    " l.reference, l.message_id, l.state"
    " FROM followup f JOIN letter l ON l.id = f.letter_id WHERE f.state = 'queued'"
    " ORDER BY f.created_at, f.id LIMIT 1"
)
_MESSAGES = {
    FollowupKind.REMINDER: letters.reminder_message,
    FollowupKind.REBUTTAL: letters.rebuttal_message,
    FollowupKind.RESEND: letters.resend_message,
    FollowupKind.REDIRECT: letters.redirect_message,
}
_OLDEST_APPROVAL = (
    "SELECT person_id, broker_key FROM request WHERE status = 'approved' AND letter_id IS NULL"
    " ORDER BY approved_at, id LIMIT 1"
)


class Send(Protocol):
    """Hands one mail over; ``smtp_client.send`` in production."""

    def __call__(
        self, settings: SmtpSettings, message: EmailMessage, *, recipient: str
    ) -> SendOutcome: ...


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _CodeClaim:
    mail: CodeMail
    message: EmailMessage

    @property
    def recipient(self) -> str:
        return self.mail.recipient


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _LetterClaim:
    """A claimed letter, with what its record needs also after its person was deleted."""

    id: int
    broker_key: str
    recipient: str
    created_at: str
    log_id: int
    message: EmailMessage


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _FollowupClaim:
    """A claimed follow-up of a handed-over letter."""

    id: int
    letter_id: int
    kind: FollowupKind
    recipient: str
    log_id: int
    message: EmailMessage


type _Claim = _CodeClaim | _LetterClaim | _FollowupClaim


class _NoMail(enum.Enum):
    """Why a queued follow-up gets no mail at its claim."""

    DROP = enum.auto()
    """It may not go out now; a later cycle queues it again if its letter still needs it."""
    UNWRITABLE = enum.auto()
    """Its mail can no longer be written, such as with no confirmed address left; never again."""


class Topic(enum.Enum):
    """A kind of log line that is written once per change of its text."""

    STATE = enum.auto()
    """On, paused or stopped by a refused login."""
    REACH = enum.auto()
    """The mail server could not be reached or answered with a passing error."""
    UNEXPECTED = enum.auto()


class Sender:
    """Every outgoing mail, one pass per wake; ``wake`` may come from any thread."""

    def __init__(
        self,
        smtp: SmtpSettings,
        *,
        open_database: Callable[[], sqlite3.Connection],
        send: Send,
        code_key: bytes,
        clock: Callable[[], datetime],
        login_refused: threading.Event,
        on_change: Callable[[], None],
        err: TextIO,
        randbytes: RandomBytes = secrets.token_bytes,
        new_code: Callable[[], Code] = random_code,
    ) -> None:
        self._smtp = smtp
        self._open_database = open_database
        self._send = send
        self._code_key = code_key
        self._clock = clock
        self._login_refused = login_refused
        """Set once a mail server refused the login; shared with the panel's connection test."""
        self._on_change = on_change
        """Called after each recorded outcome and each claim check that drafted requests."""
        self._err = err
        self._randbytes = randbytes
        self._new_code = new_code
        self._quiet_until: datetime | None = None
        """No mail goes before this time: the random wait after the last one."""
        self._returned_to_draft = False
        """Set by a claim whose check returned requests to draft; the sensors follow."""
        self._unrecorded: tuple[_Claim, SendOutcome] | None = None
        """A handed-over claim whose outcome is not recorded yet; recorded before any claim."""
        self._said: dict[Topic, str | None] = {}

    def run_pass(self) -> float:
        """One wake; never raises. Returns the seconds the next pass may wait."""
        try:
            self._pass()
        except Exception as error:  # the thread must never die
            self._say(Topic.UNEXPECTED, f"send: unexpected {type(error).__name__}")
        else:
            self._say(Topic.UNEXPECTED, None)
        return self._wait()

    def _pass(self) -> None:
        if self._unrecorded is not None:
            self._record(*self._unrecorded)
            return
        if self._login_refused.is_set():
            self._say(Topic.STATE, LOGIN_REFUSED_LINE)
            return
        now = self._clock()
        if self._quiet_until is not None and now < self._quiet_until:
            return
        self._returned_to_draft = False
        claim = self._with_database(lambda conn: self._claim(conn, now))
        if self._returned_to_draft:
            self._on_change()
        if claim is None:
            return
        self._quiet_until = now + SPACING + _SPREAD * (self._randbytes(1)[0] / 255)
        outcome = self._hand_over(claim)
        self._unrecorded = claim, outcome
        self._record(claim, outcome)

    def _wait(self) -> float:
        if self._quiet_until is not None:
            left = (self._quiet_until - self._clock()).total_seconds()
            if left > 0:
                return left
        return TICK_SECONDS

    def _claim(self, conn: sqlite3.Connection, now: datetime) -> _Claim | None:
        """Plan and claim the next mail in one transaction; None when nothing may go now."""
        with transaction(conn):
            conn.execute("DELETE FROM send_log WHERE sent_at < ?", (utc_iso(now - LOG_KEPT),))
            pause = approval.active_pause(conn, now)
            self._say(Topic.STATE, self._state_line(pause))
            ledger = Ledger(
                daily_limit=self._smtp.daily_limit,
                sent=_send_log(conn),
                pause_until=None if pause is None else pause.until,
            )
            allowed = budget(ledger, now)
            if allowed.code:
                mail = confirmation.code_to_send(conn, now=now, new_code=self._new_code)
                if mail is not None:
                    return _CodeClaim(mail=mail, message=self._code_message(mail))
            if allowed.letter:
                return self._claim_followup(conn, now) or self._claim_letter(conn, now)
        return None

    def _code_message(self, mail: CodeMail) -> EmailMessage:
        address = self._smtp.address
        return letters.code_message(
            mail.code.digits,
            recipient=mail.recipient,
            work_address=address,
            message_id=letters.new_message_id(address, self._randbytes),
        )

    def _claim_followup(self, conn: sqlite3.Connection, now: datetime) -> _FollowupClaim | None:
        """Claim the oldest queued follow-up its letter still needs; drop the others on the way.

        A follow-up is dropped when its letter's outcome no longer asks for it, when
        its person's approval was withdrawn (R16), or, for a resend, when the letter's
        approval stamp changed; the last ends the letter undeliverable (R13). One whose
        letter can no longer be written is refused like one the mail server refused,
        so its kind is blocked for good and the outcome still ends on its timer.
        """
        records: Mapping[RecordKey, StoredRecord] | None = None
        while (row := conn.execute(_OLDEST_FOLLOWUP).fetchone()) is not None:
            followup_id, kind, message_id, letter_id, *_ = row
            kind = FollowupKind(kind)
            records = load_current(conn) if records is None else records
            message = self._followup_message(conn, row, records)
            match message:
                case _NoMail.DROP:
                    conn.execute("DELETE FROM followup WHERE id = ?", (followup_id,))
                    continue
                case _NoMail.UNWRITABLE:
                    _refuse_followup(conn, followup_id, letter_id, kind, now, records)
                    continue
            conn.execute("UPDATE followup SET state = 'sending' WHERE id = ?", (followup_id,))
            log_id = conn.execute(
                "INSERT INTO send_log (kind, sent_at) VALUES (?, ?)",
                (MailKind.LETTER, utc_iso(now)),
            ).lastrowid
            return _FollowupClaim(
                id=followup_id,
                letter_id=letter_id,
                kind=kind,
                recipient=row[6],
                log_id=log_id,
                message=message,
            )
        return None

    def _followup_message(
        self, conn: sqlite3.Connection, row: tuple, records: Mapping[RecordKey, StoredRecord]
    ) -> EmailMessage | _NoMail:
        """The follow-up's mail, or why it gets none."""
        _, kind, message_id, letter_id, person_id, broker_key, recipient, laws, *rest = row
        reference, original_id, letter_state = rest
        kind = FollowupKind(kind)
        standing = followups.load_standing(conn, letter_id)
        person = people.find_person(conn, person_id)
        if (
            standing is None
            or person is None
            or letter_state not in HANDED_OVER
            or not followups.still_due(kind, standing.state)
            or followups.person_paused(conn, person_id)
        ):
            return _NoMail.DROP
        address = self._smtp.address
        if kind is FollowupKind.RESEND and not followups.stamp_holds(
            conn, letter_id, person, records, address
        ):
            undeliverable = followups.settle(standing, OutcomeState.UNDELIVERABLE)
            followups.save_standing(conn, letter_id, standing, undeliverable)
            return _NoMail.DROP
        previous = [
            previous_id
            for (previous_id,) in conn.execute(
                "SELECT previous_id FROM request WHERE letter_id = ? AND previous_id IS NOT NULL",
                (letter_id,),
            )
        ]
        try:
            letter = Letter(
                person=letters.data_subject(person),
                recipient=contacts.recipient(records, broker_key, recipient),
                laws=tuple(letters.law_part(records, law) for law in json.loads(laws)),
                reference=reference,
                previous=_previous_round(conn, previous),
                work_address=address,
                message_id=original_id,
            )
        except ValueError:  # such as no confirmed address left: it can no longer be written
            return _NoMail.UNWRITABLE
        return _MESSAGES[kind](letter, message_id=message_id)

    def _claim_letter(self, conn: sqlite3.Connection, now: datetime) -> _LetterClaim | None:
        """Claim the letter of the oldest approval whose requests may still go out.

        Each person is checked once; the check returns the stale requests to draft,
        so every request of a checked person that is still claimable may go out.
        """
        checked: dict[int, Claimable] = {}
        while (row := conn.execute(_OLDEST_APPROVAL).fetchone()) is not None:
            person_id, broker_key = row
            if person_id in checked:
                return self._insert_letter(conn, checked[person_id], broker_key, now)
            checked[person_id] = approval.recheck(
                conn, person_id, now=now, work_mailbox=self._smtp.address
            )
            self._returned_to_draft |= checked[person_id].dropped > 0
        return None

    def _insert_letter(
        self, conn: sqlite3.Connection, claimable: Claimable, broker_key: str, now: datetime
    ) -> _LetterClaim:
        covered = claimable.brokers[broker_key]
        recipient = claimable.recipients[broker_key]
        records = claimable.records
        address = self._smtp.address
        laws = sorted(request.law for request in covered)
        letter = Letter(
            person=letters.data_subject(claimable.person),
            recipient=contacts.recipient(records, broker_key, recipient),
            laws=tuple(letters.law_part(records, law) for law in laws),
            reference=letters.new_reference(self._randbytes),
            previous=_previous_round(
                conn, [r.previous_id for r in covered if r.previous_id is not None]
            ),
            work_address=address,
            message_id=letters.new_message_id(address, self._randbytes),
        )
        created_at = utc_iso(now)
        letter_id = conn.execute(
            "INSERT INTO letter (person_id, broker_key, recipient, sender, laws, reference,"
            " message_id, state, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                claimable.person.id,
                broker_key,
                recipient,
                address,
                canonical_json(laws),
                letter.reference,
                letter.message_id,
                LetterState.SENDING,
                created_at,
            ),
        ).lastrowid
        conn.executemany(
            "UPDATE request SET letter_id = ? WHERE id = ?",
            [(letter_id, request.id) for request in covered],
        )
        log_id = conn.execute(
            "INSERT INTO send_log (kind, sent_at) VALUES (?, ?)", (MailKind.LETTER, created_at)
        ).lastrowid
        return _LetterClaim(
            id=letter_id,
            broker_key=broker_key,
            recipient=recipient,
            created_at=created_at,
            log_id=log_id,
            message=letters.letter_message(letter),
        )

    def _hand_over(self, claim: _Claim) -> SendOutcome:
        """Send with no transaction open; any error counts as maybe sent, so nothing jams."""
        try:
            claim.message["Date"] = format_datetime(self._clock())
            return self._send(self._smtp, claim.message, recipient=claim.recipient)
        except UnexpectedError as error:
            name = error.name
        except Exception as error:  # the claim is committed: it must be recorded
            name = type(error).__name__
        self._say(Topic.UNEXPECTED, f"send: unexpected {name}")
        return Unknown()

    def _record(self, claim: _Claim, outcome: SendOutcome) -> None:
        """Record the outcome in one transaction; a busy database leaves it for the next pass."""
        now = self._clock()
        found = _PAUSES.get(type(outcome))
        pause = None if found is None else Pause(until=now + found[1], reason=found[0])
        recorded = self._with_database(lambda conn: self._write(conn, claim, outcome, pause, now))
        if recorded is None:
            return
        self._unrecorded = None
        self._on_change()
        match outcome:
            case Sent() | Unknown() | Refused():
                self._say(Topic.REACH, None)
            case LoginRefused():
                self._login_refused.set()
                self._say(Topic.STATE, LOGIN_REFUSED_LINE)
            case Quota() | Spam() | RateLimited():
                self._say(Topic.STATE, self._state_line(pause))
            case Transient(code=code):
                self._say(Topic.REACH, f"send: could not reach the mail server (Transient {code})")
            case _:
                name = type(outcome).__name__
                self._say(Topic.REACH, f"send: could not reach the mail server ({name})")

    def _write(
        self,
        conn: sqlite3.Connection,
        claim: _Claim,
        outcome: SendOutcome,
        pause: Pause | None,
        now: datetime,
    ) -> bool:
        with transaction(conn):
            match claim:
                case _CodeClaim():
                    self._write_code(conn, claim.mail, outcome, now)
                case _LetterClaim():
                    _write_letter(conn, claim, outcome, now)
                case _FollowupClaim():
                    _write_followup(conn, claim, outcome, now)
            if pause is not None:
                conn.execute(
                    "INSERT INTO send_pause (id, until, reason) VALUES (1, ?, ?) ON CONFLICT (id)"
                    " DO UPDATE SET until = excluded.until, reason = excluded.reason",
                    (utc_iso(pause.until), pause.reason),
                )
        return True

    def _write_code(
        self, conn: sqlite3.Connection, mail: CodeMail, outcome: SendOutcome, now: datetime
    ) -> None:
        match outcome:
            case Sent() | Unknown():
                confirmation.record_code_sent(conn, mail, key=self._code_key, now=now)
            case Refused() | Spam(code=int()):
                confirmation.drop_refused_code(conn, mail)
            case _:  # before DATA: the code stays queued for a later pass
                conn.execute("DELETE FROM send_log WHERE id = ?", (mail.log_id,))

    def _with_database[T](self, action: Callable[[sqlite3.Connection], T]) -> T | None:
        """``action``'s result on a fresh connection; None when the database is busy."""
        try:
            with closing(self._open_database()) as conn:
                return action(conn)
        except sqlite3.OperationalError as error:
            # Only errors raised by SQLite carry the code; one raised in Python has none.
            if getattr(error, "sqlite_errorcode", 0) & 0xFF in _BUSY:
                return None
            raise

    def _state_line(self, pause: Pause | None) -> str:
        if pause is None:
            return f"send: on, at most {self._smtp.daily_limit} mails a day"
        until = pause.until.astimezone(UTC).isoformat(timespec="seconds")
        return f"send: paused until {until} ({pause.reason})"

    def _say(self, topic: Topic, line: str | None) -> None:
        """Write ``line`` unless it was the topic's last; None makes the topic quiet."""
        if line is not None and line != self._said.get(topic):
            print(line, file=self._err)
        self._said[topic] = line


def _send_log(conn: sqlite3.Connection) -> tuple[SentMail, ...]:
    rows = conn.execute("SELECT kind, sent_at FROM send_log")
    return tuple(
        SentMail(kind=MailKind(kind), sent_at=datetime.fromisoformat(sent_at))
        for kind, sent_at in rows
    )


def _previous_round(conn: sqlite3.Connection, previous: list[int]) -> PreviousRound | None:
    """The latest letter of the round before, which the ``previous`` requests went in."""
    if not previous:
        return None
    reference, sent_at = conn.execute(
        "SELECT l.reference, l.sent_at FROM request r JOIN letter l ON l.id = r.letter_id"
        " WHERE r.id IN (SELECT value FROM json_each(?)) ORDER BY l.created_at DESC LIMIT 1",
        (json.dumps(previous),),
    ).fetchone()
    return PreviousRound(reference=reference, sent_on=datetime.fromisoformat(sent_at).date())


def _write_letter(
    conn: sqlite3.Connection, claim: _LetterClaim, outcome: SendOutcome, now: datetime
) -> None:
    """Record a letter's outcome; a letter its person took along when deleted changes nothing."""
    match outcome:
        case Sent():
            recorded = conn.execute(
                "UPDATE letter SET state = ?, sent_at = ? WHERE id = ?",
                (LetterState.SENT, utc_iso(now), claim.id),
            ).rowcount
            conn.execute("UPDATE request SET status = 'sent' WHERE letter_id = ?", (claim.id,))
            _contacted(conn, claim.broker_key, claim.created_at)
            if recorded:
                _letter_handed_over(conn, claim.id, load_current(conn))
        case Unknown():
            recorded = conn.execute(
                "UPDATE letter SET state = ? WHERE id = ?", (LetterState.UNKNOWN, claim.id)
            ).rowcount
            _contacted(conn, claim.broker_key, claim.created_at)
            if recorded:
                _letter_handed_over(conn, claim.id, load_current(conn))
        case Refused(code=code) | Spam(code=int(code)):
            # A spam verdict about this mail refuses it, so it waits for the owner instead
            # of being claimed again first after every pause.
            conn.execute(
                "UPDATE letter SET state = ?, smtp_code = ? WHERE id = ?",
                (LetterState.REFUSED, str(code), claim.id),
            )
        case _:  # before DATA: nothing was handed over
            approval.free_requests(conn, claim.id)
            conn.execute("DELETE FROM letter WHERE id = ?", (claim.id,))
            conn.execute("DELETE FROM send_log WHERE id = ?", (claim.log_id,))


def _write_followup(
    conn: sqlite3.Connection, claim: _FollowupClaim, outcome: SendOutcome, now: datetime
) -> None:
    """Record a follow-up's outcome and fold it into its letter's outcome.

    Handed over, confirmed or not, it never goes again; refused after DATA it never
    goes again either. Before DATA it waits in the queue for a later pass.
    """
    match outcome:
        case Sent():
            if conn.execute(
                "UPDATE followup SET state = 'sent', sent_at = ? WHERE id = ?",
                (utc_iso(now), claim.id),
            ).rowcount:
                _followup_handed_over(conn, claim.kind)
            event = FollowupSent(at=now, kind=claim.kind)
        case Unknown():
            if conn.execute(
                "UPDATE followup SET state = 'unknown' WHERE id = ?", (claim.id,)
            ).rowcount:
                _followup_handed_over(conn, claim.kind)
            event = FollowupSent(at=now, kind=claim.kind)
        case Refused() | Spam(code=int()):
            _refuse_followup(conn, claim.id, claim.letter_id, claim.kind, now, load_current(conn))
            return
        case _:  # before DATA: nothing was handed over
            conn.execute("UPDATE followup SET state = 'queued' WHERE id = ?", (claim.id,))
            conn.execute("DELETE FROM send_log WHERE id = ?", (claim.log_id,))
            return
    followups.apply(conn, claim.letter_id, [event], load_current(conn))


def _refuse_followup(
    conn: sqlite3.Connection,
    followup_id: int,
    letter_id: int,
    kind: FollowupKind,
    now: datetime,
    records: Mapping[RecordKey, StoredRecord],
) -> None:
    """The follow-up never goes out: its row blocks its kind and its letter's outcome learns it."""
    conn.execute("UPDATE followup SET state = 'refused' WHERE id = ?", (followup_id,))
    followups.apply(conn, letter_id, [FollowupRefused(at=now, kind=kind)], records)


def _letter_handed_over(
    conn: sqlite3.Connection, letter_id: int, records: Mapping[RecordKey, StoredRecord]
) -> None:
    """A letter just left ``sending`` handed over: it counts once and waits for its deadline.

    Call it only when the letter's row changed; a letter its person took along
    counts nothing.
    """
    metrics.bump(conn, Tally.LETTERS_SENT)
    followups.handed_over(conn, letter_id, records)


def _followup_handed_over(conn: sqlite3.Connection, kind: FollowupKind) -> None:
    """A follow-up just left ``sending`` handed over; only a reminder counts."""
    if kind is FollowupKind.REMINDER:
        metrics.bump(conn, Tally.REMINDERS_SENT)


def _contacted(conn: sqlite3.Connection, broker_key: str, created_at: str) -> None:
    """Note the broker as written to; its first time never moves later."""
    conn.execute(
        "INSERT INTO contacted_broker (broker_key, first_sent_at) VALUES (?, ?)"
        " ON CONFLICT (broker_key) DO UPDATE"
        " SET first_sent_at = min(first_sent_at, excluded.first_sent_at)",
        (broker_key, created_at),
    )


def recover(conn: sqlite3.Connection) -> int:
    """At start, before the panel and the sender: every letter left sending becomes unknown.

    Each such letter notes its broker as written to, because its mail may have gone
    out, and waits for its deadline. A follow-up left sending becomes unknown too and
    counts as handed over. Every confirmation code dies, because its MAC's key lived
    in the process before. Returns how many letters became unknown.
    """
    with transaction(conn):
        rows = conn.execute(
            "SELECT broker_key, created_at FROM letter WHERE state = ?", (LetterState.SENDING,)
        ).fetchall()
        for broker_key, created_at in rows:
            _contacted(conn, broker_key, created_at)
        letter_ids = [
            letter_id
            for (letter_id,) in conn.execute(
                "UPDATE letter SET state = ? WHERE state = ? RETURNING id",
                (LetterState.UNKNOWN, LetterState.SENDING),
            ).fetchall()
        ]
        records = load_current(conn) if letter_ids else None
        for letter_id in letter_ids:
            _letter_handed_over(conn, letter_id, records)
        for (kind,) in conn.execute("SELECT kind FROM followup WHERE state = 'sending'").fetchall():
            _followup_handed_over(conn, FollowupKind(kind))
        followups.recovered(conn, records)
        confirmation.drop_every_code(conn)
    return len(rows)


def recovered_line(count: int) -> str:
    return f"send: {count} letters left as unknown after a restart"


class Passes(Protocol):
    def run_pass(self) -> float: ...


class SenderThread:  # pragma: no mutate block
    """Runs a sender's passes in a daemon thread: one now, then at each wake or when due."""

    def __init__(self, sender: Passes) -> None:
        self._loop = PassThread("sender", sender.run_pass, join_seconds=TICK_SECONDS)

    def start(self) -> None:
        self._loop.start()

    def wake(self) -> None:
        """The panel's ``on_change``: something may wait to be sent."""
        self._loop.wake()

    def stop(self) -> None:
        """End the thread after its current pass; a pass stuck longer than a tick is left behind."""
        self._loop.stop()
