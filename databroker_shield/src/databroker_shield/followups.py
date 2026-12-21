"""Follow-ups: which reminder, rebuttal or resend a letter needs, and its outcome on the way (KTD7).

The decision is pure: ``due`` takes the open letters and the time the cycle's
scan started, never "now", and returns the steps to take. Right after a scan of
both folders succeeded, ``queue`` reads the open letters, asks ``due`` and
writes its steps in one transaction; the sender hands the queued rows over. A
failed scan queues nothing, so an IMAP outage never fires reminders blind.

The rules, per letter whose outcome is neither a success nor final:

- A redirect to an address on the broker's own domain gets the letter there
  once, at once; later mail about the letter goes there too.
- A demand gets one rebuttal at once. A demand stored here came from a human:
  the scan stores a demand in automated or bulk mail as an answer.
- A bounce that may pass (``bounced``) gets one resend 24 hours after it came.
- From one grace day past the deadline in force, and at least 14 days after a
  rebuttal, the letter gets one reminder; not while it is bounced or another of
  its follow-ups waits to go out, so a rebuttal always comes first.
- A human demand at least 24 hours after the rebuttal makes the outcome
  refused once the deadline passed, instead of the reminder.
- 14 days after the reminder without success, the outcome is "ohne Ergebnis".
  A reminder that was refused, by the mail server or because it could no
  longer be written, runs out 14 days after it was queued, so the letter
  still ends on the timer.

Each kind goes out at most once per letter: a follow-up row of any state
blocks its kind for good. The shell part also keeps a letter's outcome row:
reading and writing a standing, folding events into it with the counters it
earns, the row of a newly handed-over letter, and closing earlier rounds
(KTD13). The resend's approval check lives here too, as the sender asks it.
"""

import dataclasses
import json
import secrets
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta

from databroker_shield import contacts, letters, metrics, outcomes
from databroker_shield.deadlines import no_result_due, reminder_due
from databroker_shield.letters import RandomBytes
from databroker_shield.metrics import Counter
from databroker_shield.outcomes import FINAL, Standing
from databroker_shield.people import Person
from databroker_shield.requests import (
    HANDED_OVER,
    FollowupKind,
    FollowupState,
    OutcomeState,
    ReplyClass,
    sql_list,
)
from databroker_shield.store import load_current, parse_utc, transaction, utc_iso
from databroker_shield.sync import StoredRecord
from databroker_shield.upstream import RecordKey, RecordKind

REPEAT_AFTER = timedelta(hours=24)
"""How long after the rebuttal a demand counts as a refusal, and a bounce waits for its resend."""

_S = OutcomeState
_K = FollowupKind
_PENDING = frozenset({FollowupState.QUEUED, FollowupState.SENDING})
_STILL_DUE = {
    _K.REMINDER: frozenset(
        {
            *(_S.WAITING, _S.RECEIPT, _S.ANSWERED, _S.EXTENDED, _S.DEMAND, _S.REBUTTED),
            *(_S.REDIRECT, _S.REDIRECTED),
        }
    ),
    _K.REBUTTAL: frozenset({_S.DEMAND}),
    _K.RESEND: frozenset({_S.BOUNCED}),
    _K.REDIRECT: frozenset({_S.REDIRECT}),
}
"""Kind -> the outcomes that still ask for it when the sender claims it."""
_SETTLED_COUNTERS = {_S.REFUSED: Counter.REFUSED, _S.UNDELIVERABLE: Counter.UNDELIVERABLE}


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Followup:
    """A letter's follow-up row as the decision reads it."""

    state: FollowupState
    created_at: datetime
    """When it was queued."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class OpenLetter:
    """A handed-over letter whose outcome is neither a success nor final."""

    id: int
    standing: Standing
    followups: Mapping[FollowupKind, Followup]
    bounced_at: datetime | None
    """When the first bounce of the original that may pass arrived."""
    demanded_at: datetime | None
    """When the latest demand arrived."""
    redirect_to: str | None = None
    """The address on the broker's domain the broker named, which later mail goes to."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Queue:
    """Queue a follow-up of ``kind`` for the letter."""

    letter_id: int
    kind: FollowupKind


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Conclude:
    """End the letter on a timer: refused or no result."""

    letter_id: int
    state: OutcomeState


type Step = Queue | Conclude


def due(letters_: Iterable[OpenLetter], *, scan_started: datetime) -> tuple[Step, ...]:
    """What the open letters need now that a scan started at ``scan_started`` succeeded."""
    return tuple(step for letter in letters_ for step in _steps(letter, scan_started))


def _steps(letter: OpenLetter, at: datetime) -> list[Step]:
    standing = letter.standing
    if standing.state in FINAL:
        return []
    if _refused(letter, at):
        return [Conclude(letter_id=letter.id, state=_S.REFUSED)]
    tried = _reminded(letter)
    if tried is not None and at >= no_result_due(tried):
        return [Conclude(letter_id=letter.id, state=_S.NO_RESULT)]
    rows = letter.followups
    if standing.state is _S.DEMAND and _K.REBUTTAL not in rows:
        return [Queue(letter_id=letter.id, kind=_K.REBUTTAL)]
    if standing.state is _S.REDIRECT and letter.redirect_to is not None and _K.REDIRECT not in rows:
        return [Queue(letter_id=letter.id, kind=_K.REDIRECT)]
    if standing.state is _S.BOUNCED:
        bounced = letter.bounced_at
        if _K.RESEND not in rows and bounced is not None and at >= resend_due(bounced):
            return [Queue(letter_id=letter.id, kind=_K.RESEND)]
        return []
    pending = any(row.state in _PENDING for row in rows.values())
    due_at = reminder_due(standing.deadline_at, _last_sent(standing))
    if _K.REMINDER not in rows and not pending and at >= due_at:
        return [Queue(letter_id=letter.id, kind=_K.REMINDER)]
    return []


def _last_sent(standing: Standing) -> datetime | None:
    """The later of the rebuttal and the redirect: the reminder waits 14 days after it."""
    return max(
        (at for at in (standing.rebutted_at, standing.redirected_at) if at is not None),
        default=None,
    )


def _refused(letter: OpenLetter, at: datetime) -> bool:
    """A human demand a day or more after the rebuttal, once the deadline passed (R12)."""
    rebutted = letter.standing.rebutted_at
    demanded = letter.demanded_at
    return (
        rebutted is not None
        and demanded is not None
        and demanded >= rebutted + REPEAT_AFTER
        and at >= letter.standing.deadline_at
    )


def _reminded(letter: OpenLetter) -> datetime | None:
    """When the reminder went out, or was queued when it was refused."""
    if letter.standing.reminded_at is not None:
        return letter.standing.reminded_at
    row = letter.followups.get(_K.REMINDER)
    if row is not None and row.state is FollowupState.REFUSED:
        return row.created_at
    return None


def resend_due(bounced_at: datetime) -> datetime:
    """When the resend of an original that bounced at ``bounced_at`` is due."""
    return bounced_at + REPEAT_AFTER


def settle(standing: Standing, state: OutcomeState) -> Standing:
    """``standing`` ended on a timer or a check, with the counter that end earns."""
    counter = _SETTLED_COUNTERS.get(state)
    counted = standing.counted if counter is None else standing.counted | {counter}
    return dataclasses.replace(standing, state=state, counted=counted)


def still_due(kind: FollowupKind, state: OutcomeState) -> bool:
    """Whether a letter in ``state`` still needs its queued follow-up of ``kind``."""
    return state in _STILL_DUE[kind]


# The shell: outcome rows ------------------------------------------------------

_HANDED_OVER = sql_list(HANDED_OVER)
_FINAL = sql_list(FINAL)
FOLLOWUP_OUT = sql_list({FollowupState.SENDING, FollowupState.SENT, FollowupState.UNKNOWN})
"""Follow-up states that may have reached the broker."""
ORIGINAL_BOUNCE = f"class = '{ReplyClass.BOUNCE_OTHER.value}' AND followup_id IS NULL"
"""SQL condition on ``reply``: a bounce of the original that may pass; the first times a resend."""
_PAUSED = "continue_approval = 0"
"""SQL condition on ``person``: the owner withdrew the approval (R16)."""
_COUNTED = ", ".join(f"{counter.flag}" for counter in Counter)
_UPDATE_COUNTED = ", ".join(f"{counter.flag} = ?" for counter in Counter)


def laws_stored(records: Mapping[RecordKey, StoredRecord], laws: str) -> bool:
    """Whether every law of a letter's stored ``laws`` JSON has its law-table entry.

    A letter is written only from stored laws, and sync keeps them, so this fails
    only before the first sync of a fresh start: its outcome then waits for a scan.
    """
    return all((RecordKind.LAW, key) in records for key in json.loads(laws))


def letter_terms(
    records: Mapping[RecordKey, StoredRecord], laws: str, start: str
) -> outcomes.Terms:
    """The terms of a letter from its stored ``laws`` JSON and its start."""
    parts = [letters.law_part(records, key) for key in json.loads(laws)]
    return outcomes.terms(parts, datetime.fromisoformat(start))


def load_standing(conn: sqlite3.Connection, letter_id: int) -> Standing | None:
    """The letter's stored outcome; None without an outcome row."""
    row = conn.execute(
        "SELECT state, deadline_at, extended, rebutted_at, redirected_at, reminded_at,"
        f" {_COUNTED}, EXISTS (SELECT 1 FROM followup f WHERE f.letter_id = o.letter_id"
        f" AND f.kind = '{_K.RESEND.value}' AND f.state IN {FOLLOWUP_OUT})"
        " FROM outcome o WHERE letter_id = ?",
        (letter_id,),
    ).fetchone()
    return None if row is None else _standing(row)


def _standing(stored: Sequence) -> Standing:
    state, deadline_at, extended, rebutted_at, redirected_at, reminded_at, *flags, resent = stored
    return Standing(
        state=OutcomeState(state),
        deadline_at=datetime.fromisoformat(deadline_at),
        extended=bool(extended),
        rebutted_at=parse_utc(rebutted_at),
        redirected_at=parse_utc(redirected_at),
        reminded_at=parse_utc(reminded_at),
        resent=bool(resent),
        counted=frozenset(counter for counter, flag in zip(Counter, flags, strict=True) if flag),
    )


def save_standing(
    conn: sqlite3.Connection, letter_id: int, before: Standing, after: Standing
) -> None:
    """Store ``after`` and raise each counter it earned beyond ``before``.

    Runs inside the caller's transaction, so a counter rises with its event.
    """
    conn.execute(
        "UPDATE outcome SET state = ?, deadline_at = ?, extended = ?, rebutted_at = ?,"
        f" redirected_at = ?, reminded_at = ?, {_UPDATE_COUNTED} WHERE letter_id = ?",
        (
            after.state.value,
            utc_iso(after.deadline_at),
            int(after.extended),
            None if after.rebutted_at is None else utc_iso(after.rebutted_at),
            None if after.redirected_at is None else utc_iso(after.redirected_at),
            None if after.reminded_at is None else utc_iso(after.reminded_at),
            *(int(counter in after.counted) for counter in Counter),
            letter_id,
        ),
    )
    for counter in sorted(after.counted - before.counted):
        metrics.bump(conn, counter)


def apply(
    conn: sqlite3.Connection,
    letter_id: int,
    events: Iterable[outcomes.Event],
    records: Mapping[RecordKey, StoredRecord],
) -> None:
    """Fold ``events`` into the letter's outcome; a letter without one changes nothing."""
    row = conn.execute(
        "SELECT laws, coalesce(sent_at, created_at) FROM letter WHERE id = ?", (letter_id,)
    ).fetchone()
    before = load_standing(conn, letter_id)
    if row is None or before is None:
        return
    after = outcomes.fold(before, events, terms=letter_terms(records, *row))
    save_standing(conn, letter_id, before, after)


def ensure_outcome(
    conn: sqlite3.Connection,
    letter_id: int,
    laws: str,
    start: str,
    records: Mapping[RecordKey, StoredRecord],
) -> None:
    """Give a handed-over letter its waiting outcome with its deadline, unless it has one.

    ``start`` is when the letter went out, else when it was created. Without its
    laws stored the row waits for a later call (see ``laws_stored``).
    """
    if not laws_stored(records, laws):
        return
    conn.execute(
        "INSERT INTO outcome (letter_id, state, deadline_at) VALUES (?, ?, ?)"
        " ON CONFLICT (letter_id) DO NOTHING",
        (letter_id, _S.WAITING.value, utc_iso(letter_terms(records, laws, start).deadline)),
    )


def handed_over(
    conn: sqlite3.Connection, letter_id: int, records: Mapping[RecordKey, StoredRecord]
) -> None:
    """A letter just went out: it waits for its deadline, and its earlier rounds close (KTD13).

    Every other letter of the person to the broker whose outcome is not final
    becomes closed, and its queued follow-ups are deleted. A late success may still
    upgrade a closed outcome, but nothing is sent for it again.
    """
    row = conn.execute(
        "SELECT person_id, broker_key, laws, coalesce(sent_at, created_at) FROM letter"
        " WHERE id = ?",
        (letter_id,),
    ).fetchone()
    if row is None:
        return  # its person was deleted meanwhile
    person_id, broker_key, laws, start = row
    ensure_outcome(conn, letter_id, laws, start, records)
    earlier = "SELECT id FROM letter WHERE person_id = ? AND broker_key = ? AND id <> ?"
    conn.execute(
        f"UPDATE outcome SET state = ? WHERE letter_id IN ({earlier}) AND state NOT IN {_FINAL}",
        (_S.CLOSED.value, person_id, broker_key, letter_id),
    )
    conn.execute(
        f"DELETE FROM followup WHERE state = 'queued' AND letter_id IN ({earlier})",
        (person_id, broker_key, letter_id),
    )


def recovered(
    conn: sqlite3.Connection, records: Mapping[RecordKey, StoredRecord] | None = None
) -> int:
    """Every follow-up left sending becomes unknown and counts as handed over when queued.

    Runs inside the caller's transaction. The claim time is not stored, so the
    queue time stands for it. Returns how many follow-ups became unknown.
    """
    rows = conn.execute(
        "SELECT letter_id, kind, created_at FROM followup WHERE state = 'sending'"
    ).fetchall()
    if not rows:
        return 0
    conn.execute("UPDATE followup SET state = 'unknown' WHERE state = 'sending'")
    records = load_current(conn) if records is None else records
    for letter_id, kind, created_at in rows:
        sent = outcomes.FollowupSent(at=datetime.fromisoformat(created_at), kind=_K(kind))
        apply(conn, letter_id, [sent], records)
    return len(rows)


# The shell: queueing ----------------------------------------------------------


def queue(
    conn: sqlite3.Connection,
    *,
    scan_started: datetime,
    randbytes: RandomBytes = secrets.token_bytes,
) -> int:
    """Queue the follow-ups and end the outcomes ``due`` asks for; returns how many were queued.

    Call only right after a scan of both folders succeeded. Each follow-up gets its
    Message-ID now, at the domain its letter went from.
    """
    with transaction(conn):
        open_letters, senders = _open_letters(conn)
        paused = paused_letters(conn)
        queued = 0
        for step in due(open_letters, scan_started=scan_started):
            match step:
                case Queue(letter_id=letter_id) if letter_id in paused:
                    continue
                case Queue(letter_id=letter_id, kind=kind):
                    queued += conn.execute(
                        "INSERT INTO followup (letter_id, kind, state, message_id, created_at)"
                        " VALUES (?, ?, 'queued', ?, ?) ON CONFLICT DO NOTHING",
                        (
                            letter_id,
                            kind.value,
                            letters.new_message_id(senders[letter_id], randbytes),
                            utc_iso(scan_started),
                        ),
                    ).rowcount
                case Conclude(letter_id=letter_id, state=state):
                    before = next(o.standing for o in open_letters if o.id == letter_id)
                    save_standing(conn, letter_id, before, settle(before, state))
    return queued


def paused_letters(conn: sqlite3.Connection) -> frozenset[int]:
    """Letters of persons whose owner withdrew the approval: they get no follow-up (R16).

    Outcomes still move on their timers; only mail waits for the next approval.
    """
    return frozenset(
        letter_id
        for (letter_id,) in conn.execute(
            f"SELECT l.id FROM letter l JOIN person p ON p.id = l.person_id WHERE p.{_PAUSED}"
        )
    )


def person_paused(conn: sqlite3.Connection, person_id: int) -> bool:
    """Whether the person's owner withdrew the approval, so their letters get no follow-up (R16)."""
    found = conn.execute(f"SELECT 1 FROM person WHERE id = ? AND {_PAUSED}", (person_id,))
    return found.fetchone() is not None


def _open_letters(conn: sqlite3.Connection) -> tuple[list[OpenLetter], dict[int, str]]:
    rows = conn.execute(
        f"SELECT l.id, l.sender, l.redirect_to, o.state, o.deadline_at, o.extended,"
        " o.rebutted_at, o.redirected_at, o.reminded_at,"
        f" {', '.join(f'o.{c.flag}' for c in Counter)},"
        " EXISTS (SELECT 1 FROM followup f WHERE f.letter_id = o.letter_id"
        f" AND f.kind = '{_K.RESEND.value}' AND f.state IN {FOLLOWUP_OUT})"
        " FROM letter l JOIN outcome o ON o.letter_id = l.id"
        f" WHERE l.state IN {_HANDED_OVER} AND o.state NOT IN {_FINAL} ORDER BY l.id"
    ).fetchall()
    rows_by_letter: dict[int, dict[FollowupKind, Followup]] = {}
    for letter_id, kind, state, created_at in conn.execute(
        "SELECT letter_id, kind, state, created_at FROM followup"
    ):
        rows_by_letter.setdefault(letter_id, {})[_K(kind)] = Followup(
            state=FollowupState(state), created_at=datetime.fromisoformat(created_at)
        )
    bounced = dict(
        conn.execute(
            f"SELECT letter_id, min(received_at) FROM reply WHERE {ORIGINAL_BOUNCE}"
            " GROUP BY letter_id"
        )
    )
    demanded = dict(
        conn.execute(
            "SELECT letter_id, max(received_at) FROM reply WHERE class = ? GROUP BY letter_id",
            (ReplyClass.DEMAND.value,),
        )
    )
    found = [
        OpenLetter(
            id=letter_id,
            standing=_standing(stored),
            followups=rows_by_letter.get(letter_id, {}),
            bounced_at=parse_utc(bounced.get(letter_id)),
            demanded_at=parse_utc(demanded.get(letter_id)),
            redirect_to=redirect_to,
        )
        for letter_id, _, redirect_to, *stored in rows
    ]
    return found, {letter_id: sender for letter_id, sender, *_ in rows}


# The shell: the resend's approval ---------------------------------------------


def stamp_holds(
    conn: sqlite3.Connection,
    letter_id: int,
    person: Person,
    records: Mapping[RecordKey, StoredRecord],
    work_mailbox: str,
) -> bool:
    """Whether the letter's requests would still be approved as stamped (R13).

    Computes recipient, broker part and text hash as approval's check does, for
    the requests the letter covers. Any difference, an owner gone, a withdrawn
    stamp or no request left, counts as changed.
    """
    rows = conn.execute(
        "SELECT broker_key, law, approved_recipient, approved_text_sha, approved_broker_sha"
        " FROM request WHERE letter_id = ?",
        (letter_id,),
    ).fetchall()
    if not rows or person.owner is None:
        return False
    every = conn.execute("SELECT normalized FROM identity WHERE kind = 'email'")
    own = {address for (address,) in every}
    own.add(work_mailbox)
    subject = letters.data_subject(person)
    learned = contacts.learned_addresses(conn)
    for broker_key, law, recipient, text_sha, broker_sha in rows:
        now = contacts.resolve(records, broker_key, own, learned=learned)
        if isinstance(now, contacts.NoContact) or now != recipient:
            return False
        if letters.broker_sha(contacts.recipient(records, broker_key, now)) != broker_sha:
            return False
        if letters.text_sha(subject, letters.law_part(records, law)) != text_sha:
            return False
    return True
