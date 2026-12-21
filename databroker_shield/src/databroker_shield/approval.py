"""Approval: what a person's page shows before anything is sent, and the owner's writes.

The page and an approval read one snapshot of the person's open requests: the
drafts, and the approved requests no letter has claimed yet. For each it holds
the address its letter goes to now, the SHA-256 of its law's preview and of its
broker part (``letters.text_sha``, ``letters.broker_sha``), and whether it may go
out (``sending.sendable``). The page shows the snapshot and puts its ``digest``
into the approval form. ``approve_owned`` derives the person's drafts, takes the
snapshot again in the same transaction and approves only when the digest still
matches, so an approval covers exactly what the owner saw (R8, R28).

Approving stamps every sendable draft with its address and both hashes, and
stamps again each approved, unclaimed request whose address or hashes changed,
such as after a rename or a newly confirmed address (Q13). Withdrawing returns
every approved request that is not being handed to the mail server to draft.
Queuing again frees the requests of one unknown or refused letter, so the sender
claims them anew (R11, Q11).

One approval also carries into the person's later rounds (KTD9, R15): after each
derivation the cycle's ``continue_rounds`` approves a next-round draft whose stamp
equals the stamp of the sent request it follows, unless the owner withdrew since
or that letter ended undeliverable. Withdrawing switches this off for the person,
and the owner's next approval switches it on again (R16). A round-1 draft is only
ever approved by the owner.

This module and not ``requests`` holds approval, because ``sending`` builds on
``requests``. Every function carries the owner inside its SQL, like ``people``'s
owned functions: a person or letter the owner does not own raises the same
``NotFound`` as a missing one.
"""

import collections
import dataclasses
import hashlib
import sqlite3
from collections.abc import Iterable, Mapping
from datetime import datetime
from enum import StrEnum

from databroker_shield import contacts, letters, people, requests
from databroker_shield.applicability import active_fields
from databroker_shield.people import HaUser, NotFound, Person
from databroker_shield.requests import LetterState, OutcomeState, RequestStatus, StoredRequest
from databroker_shield.sending import (
    Context,
    Held,
    Hold,
    Pause,
    PauseReason,
    Sendable,
    days_for,
    sendable,
)
from databroker_shield.settings import SmtpSettings
from databroker_shield.store import canonical_json, load_current, transaction, utc_iso
from databroker_shield.sync import StoredRecord
from databroker_shield.upstream import RecordKey, RecordKind

type DigestLine = tuple[str, str | None, str | None, str, str]
"""Broker key, recipient, broker-part hash, law and preview hash of one open request."""
_TO_DRAFT = (
    "UPDATE request SET status = 'draft', approved_at = NULL, approved_recipient = NULL,"
    " approved_text_sha = NULL, approved_broker_sha = NULL, letter_id = NULL, continued = 0"
)
"""Returns requests to draft; the caller adds the WHERE clause."""
_VOIDED = "withdrawn"
"""The text hash of a withdrawn stamp; no preview hashes to it, so it is never current."""
_NEEDS_ATTENTION = (
    f"l.state IN ('{LetterState.UNKNOWN.value}', '{LetterState.REFUSED.value}')"
    " AND EXISTS (SELECT 1 FROM request r WHERE r.letter_id = l.id)"
)
"""A letter ``l`` whose delivery is unknown or refused and that still holds requests."""
_WAITING_ROUND = "status = 'draft' AND round > 1"
"""A ``request`` of a round past the first that waits for approval (R15)."""


class Approval(StrEnum):
    """What one approval did."""

    APPROVED = "approved"
    """At least one request was approved or stamped again."""
    UNCHANGED = "unchanged"
    """Everything the page showed was approved already."""
    CHANGED = "changed"
    """The page no longer matches; nothing was approved, the derivation was kept."""


class Requeued(StrEnum):
    """What sending one letter again did."""

    QUEUED = "queued"
    """Its requests are claimed anew under their approval."""
    NEEDS_APPROVAL = "needs-approval"
    """Its approval was withdrawn during the handover; its requests are drafts again."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Withdrawn:
    returned: int
    """Approved requests that became drafts again."""
    in_transit: bool
    """Whether a letter is being handed to the mail server; its requests stay approved."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class BrokerRow:
    key: str
    name: str
    """As upstream names the broker, else its key."""
    recipient: str | None
    """The address its letter goes to; None without a usable one, so by form only."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class LawLetter:
    """The letter of one law, as every broker it goes to would get it."""

    key: str
    name: str
    """Upstream's name of the law."""
    preview: str
    brokers: tuple[BrokerRow, ...]
    """Every broker with an open request under this law, by name."""
    sendable: int
    """The drafts under this law that may go out now."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class AttentionLetter:
    """A letter whose delivery is unknown or refused and that still holds requests."""

    id: int
    broker: str
    state: LetterState
    created_at: datetime


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Review:
    """Everything the person's page shows about requests and letters."""

    drafts: int
    approved: int
    sent: int
    laws: tuple[LawLetter, ...]
    """One letter per law of the open requests, in law key order."""
    holds: Mapping[Hold, int]
    """Why drafts may not go out, by reason in R10's order; only reasons that occur."""
    letters: int
    """Letters the sendable open requests make: one per broker."""
    days: int | None
    """How many days those letters take at the daily limit; None without SMTP settings."""
    approvable: bool
    """Whether an approval would approve or stamp anything; never without SMTP settings."""
    digest: str
    attention: tuple[AttentionLetter, ...]
    """Oldest first."""
    sent_letters: int
    continuation: bool
    """Whether the person's approval carries into later rounds; off after a withdrawal."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Claimable:
    """A person's approved, unclaimed requests that may still go out as the owner approved them."""

    person: Person
    records: Mapping[RecordKey, StoredRecord]
    brokers: Mapping[str, tuple[StoredRequest, ...]]
    """By broker key: the requests one letter covers."""
    recipients: Mapping[str, str]
    """By broker key: the address the owner approved, which still resolves."""
    dropped: int
    """How many approved requests the check returned to draft."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _Stamp:
    """What an approval stores on a request: the address and the hashes the owner saw."""

    recipient: str
    text_sha: str
    broker_sha: str


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _Line:
    """One open request as the page shows it now."""

    request: StoredRequest
    check: Sendable | Held
    recipient: str | None
    text_sha: str
    broker_sha: str | None
    stored: _Stamp | None
    """The stamp an approved request carries; None for a draft."""

    def digest_line(self) -> DigestLine:
        request = self.request
        return request.broker_key, self.recipient, self.broker_sha, request.law, self.text_sha

    def due(self) -> _Stamp | None:
        """The stamp to store: for a sendable draft, or an approved request whose stamp is old."""
        if not isinstance(self.check, Sendable) or self.broker_sha is None:
            return None
        stamp = _Stamp(
            recipient=self.check.recipient, text_sha=self.text_sha, broker_sha=self.broker_sha
        )
        return None if stamp == self.stored else stamp

    def current(self) -> bool:
        """Whether the request may go out with the stamp it carries."""
        return isinstance(self.check, Sendable) and self.due() is None


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _Snapshot:
    records: Mapping[RecordKey, StoredRecord]
    requests: tuple[StoredRequest, ...]
    """Every request of the person."""
    lines: tuple[_Line, ...]
    """The open ones: drafts, and approved requests no letter has claimed."""
    previews: Mapping[str, str]
    """The preview of each law of the open requests."""

    @property
    def digest(self) -> str:
        return digest(line.digest_line() for line in self.lines)


def digest(lines: Iterable[DigestLine]) -> str:
    """SHA-256 over the sorted lines a page shows; the approval form carries it (KTD10)."""
    rows = sorted(
        [key, recipient or "", broker_sha or "", law, text_sha]
        for key, recipient, broker_sha, law, text_sha in lines
    )
    return hashlib.sha256(canonical_json(rows).encode()).hexdigest()


def review_owned(
    conn: sqlite3.Connection,
    owner: HaUser,
    person_id: int,
    *,
    now: datetime,
    smtp: SmtpSettings | None,
) -> Review:
    """What the person's page shows: counts, letters per law, reasons, estimate and digest."""
    person = people.owned_person(conn, owner, person_id)
    snapshot = _snapshot(conn, person, now, None if smtp is None else smtp.address)
    statuses = collections.Counter(request.status for request in snapshot.requests)
    holds = collections.Counter(
        line.check.reason
        for line in snapshot.lines
        if line.request.status is RequestStatus.DRAFT and isinstance(line.check, Held)
    )
    names = _broker_names(snapshot.records)
    letter_count = len(
        {line.request.broker_key for line in snapshot.lines if isinstance(line.check, Sendable)}
    )
    return Review(
        drafts=statuses[RequestStatus.DRAFT],
        approved=statuses[RequestStatus.APPROVED],
        sent=statuses[RequestStatus.SENT],
        laws=_law_letters(snapshot, names),
        holds={hold: holds[hold] for hold in Hold if holds[hold]},
        letters=letter_count,
        days=None if smtp is None else days_for(letter_count, smtp.daily_limit),
        approvable=smtp is not None and any(line.due() for line in snapshot.lines),
        digest=snapshot.digest,
        attention=_attention(conn, person_id, names),
        sent_letters=_sent_letters(conn, person_id),
        continuation=_continuation(conn, person_id),
    )


def approve_owned(
    conn: sqlite3.Connection,
    owner: HaUser,
    person_id: int,
    page_digest: str,
    *,
    now: datetime,
    work_mailbox: str,
) -> Approval:
    """Approve what the page with ``page_digest`` showed, if the person's data still match it.

    One transaction derives the drafts first and keeps that derivation also when
    the digest no longer matches. An approval that matched switches the person's
    continuation on (R16).
    """
    with transaction(conn):
        person = people.owned_person(conn, owner, person_id)
        requests.derive_person(conn, person_id, now)
        snapshot = _snapshot(conn, person, now, work_mailbox)
        if snapshot.digest != page_digest:
            return Approval.CHANGED
        stamps = [(line.request.id, stamp) for line in snapshot.lines if (stamp := line.due())]
        conn.execute("UPDATE person SET continue_approval = 1 WHERE id = ?", (person_id,))
        conn.executemany(
            "UPDATE request SET status = 'approved', approved_at = :at,"
            " approved_recipient = :recipient, approved_text_sha = :text_sha,"
            " approved_broker_sha = :broker_sha, continued = 0"
            " WHERE id = :id AND status IN ('draft', 'approved') AND letter_id IS NULL",
            [
                {"id": request_id, "at": utc_iso(now)} | dataclasses.asdict(stamp)
                for request_id, stamp in stamps
            ],
        )
    return Approval.APPROVED if stamps else Approval.UNCHANGED


def withdraw_owned(conn: sqlite3.Connection, owner: HaUser, person_id: int) -> Withdrawn:
    """Return every approved request to draft, except those of a letter being handed over.

    A letter keeps its state, so an unknown one still holds its broker (KTD2). The
    requests of a letter being handed over keep their link, but their stamp is voided:
    should the handover fail before DATA, the claim check returns them to draft
    instead of sending them later (R11). Later rounds wait for the owner's next
    approval (R16).
    """
    params = {"person": person_id, "sending": LetterState.SENDING.value}
    with transaction(conn):
        people.owned_person(conn, owner, person_id)
        conn.execute("UPDATE person SET continue_approval = 0 WHERE id = ?", (person_id,))
        returned = conn.execute(
            f"{_TO_DRAFT} WHERE person_id = :person AND status = 'approved' AND NOT EXISTS"
            " (SELECT 1 FROM letter l WHERE l.id = request.letter_id AND l.state = :sending)",
            params,
        ).rowcount
        in_transit = conn.execute(
            f"UPDATE request SET approved_text_sha = '{_VOIDED}'"
            " WHERE person_id = :person AND status = 'approved' AND EXISTS"
            " (SELECT 1 FROM letter l WHERE l.id = request.letter_id AND l.state = :sending)",
            params,
        ).rowcount
    return Withdrawn(returned=returned, in_transit=bool(in_transit))


def continue_rounds(conn: sqlite3.Connection, now: datetime, work_mailbox: str) -> int:
    """Approve every next-round draft the person's last approval still covers; how many.

    Each person with such a draft gets one short ``BEGIN IMMEDIATE`` transaction,
    so the caller must not hold one. A draft continues when the person's
    continuation is on, its stamp now equals the stamp of the sent request it
    follows, and that request's letter did not end undeliverable. A broker's
    drafts continue together or not at all, so no letter goes out with one law
    while another law's round waits (as ``recheck`` keeps a broker whole).
    """
    person_ids = [
        person_id
        for (person_id,) in conn.execute(
            "SELECT DISTINCT person_id FROM request WHERE status = 'draft' AND round > 1 ORDER BY 1"
        )
    ]
    continued = 0
    for person_id in person_ids:
        with transaction(conn):
            continued += _continue_person(conn, person_id, now, work_mailbox)
    return continued


def _continue_person(
    conn: sqlite3.Connection, person_id: int, now: datetime, work_mailbox: str
) -> int:
    covered = _covered_rounds(conn, person_id)
    person = people.find_person(conn, person_id)
    if not covered or person is None:
        return 0
    snapshot = _snapshot(conn, person, now, work_mailbox)
    by_broker: dict[str, list[_Line]] = {}
    for line in snapshot.lines:
        if line.request.status is RequestStatus.DRAFT and line.request.round > 1:
            by_broker.setdefault(line.request.broker_key, []).append(line)
    stamps = [
        (line.request.id, covered[line.request.id])
        for lines in by_broker.values()
        if all(_carries(line, covered) for line in lines)
        for line in lines
    ]
    return conn.executemany(
        "UPDATE request SET status = 'approved', approved_at = :at,"
        " approved_recipient = :recipient, approved_text_sha = :text_sha,"
        " approved_broker_sha = :broker_sha, continued = 1"
        " WHERE id = :id AND status = 'draft' AND round > 1 AND letter_id IS NULL",
        [
            {"id": request_id, "at": utc_iso(now)} | dataclasses.asdict(stamp)
            for request_id, stamp in stamps
        ],
    ).rowcount


def _carries(line: _Line, covered: Mapping[int, _Stamp]) -> bool:
    """Whether the draft may go out now with the stamp of the request it follows."""
    stamp = line.due()
    return stamp is not None and stamp == covered.get(line.request.id)


def _covered_rounds(conn: sqlite3.Connection, person_id: int) -> dict[int, _Stamp]:
    """By next-round draft ID, the stamp of the sent request it follows, where one may carry.

    Only while the person's continuation is on, and never after a letter that ended
    undeliverable.
    """
    rows = conn.execute(
        "SELECT d.id, prev.approved_recipient, prev.approved_text_sha, prev.approved_broker_sha"
        " FROM request d JOIN person p ON p.id = d.person_id"
        " JOIN request prev ON prev.id = d.previous_id"
        " AND prev.person_id = d.person_id AND prev.broker_key = d.broker_key"
        " WHERE d.person_id = ? AND d.status = 'draft' AND d.round > 1"
        " AND p.continue_approval = 1 AND prev.status = 'sent'"
        " AND NOT EXISTS (SELECT 1 FROM outcome o"
        " WHERE o.letter_id = prev.letter_id AND o.state = ?)",
        (person_id, OutcomeState.UNDELIVERABLE.value),
    )
    return {
        draft_id: _Stamp(recipient=recipient, text_sha=text, broker_sha=broker)
        for draft_id, recipient, text, broker in rows
    }


def free_requests(conn: sqlite3.Connection, letter_id: int) -> int:
    """Unlink a letter's requests; returns how many became drafts.

    They are approved and claimable again, except those withdrawn while in transit,
    which become drafts. Runs inside the caller's transaction.
    """
    drafted = conn.execute(
        f"{_TO_DRAFT} WHERE letter_id = ? AND approved_text_sha = '{_VOIDED}'", (letter_id,)
    ).rowcount
    conn.execute("UPDATE request SET letter_id = NULL WHERE letter_id = ?", (letter_id,))
    return drafted


def requeue_owned(
    conn: sqlite3.Connection, owner: HaUser, person_id: int, letter_id: int
) -> Requeued:
    """Supersede one unknown or refused letter of the person; its requests are claimed anew.

    Only a letter that still holds requests can be queued again. Requests withdrawn
    while the letter was handed over become drafts here, so nothing goes out
    without a new approval and the owner learns it now, not at the claim check.
    """
    with transaction(conn):
        row = conn.execute(
            "SELECT 1 FROM letter l JOIN person p ON p.id = l.person_id"
            " WHERE l.id = ? AND l.person_id = ? AND p.owner_user_id = ?"
            " AND l.state IN (?, ?) AND EXISTS (SELECT 1 FROM request r WHERE r.letter_id = l.id)",
            (
                letter_id,
                person_id,
                owner.id,
                LetterState.UNKNOWN.value,
                LetterState.REFUSED.value,
            ),
        ).fetchone()
        if row is None:
            raise NotFound()
        drafted = free_requests(conn, letter_id)
        conn.execute(
            "UPDATE letter SET state = ? WHERE id = ?",
            (LetterState.SUPERSEDED.value, letter_id),
        )
    return Requeued.NEEDS_APPROVAL if drafted else Requeued.QUEUED


def recheck(
    conn: sqlite3.Connection, person_id: int, *, now: datetime, work_mailbox: str
) -> Claimable:
    """Check a person's approved, unclaimed requests again right before sending (R10, Q13).

    A request that no longer applies returns to draft alone. Any other hold, or a
    stamp that differs from what the page would show now, returns every such request
    of that broker to draft, so a broker never gets one law alone because another
    law's text changed. Runs inside the caller's transaction; not owner-scoped,
    because only the sender calls it, for a person that exists.
    """
    person = people.find_person(conn, person_id)
    if person is None:
        raise NotFound()
    snapshot = _snapshot(conn, person, now, work_mailbox)
    by_broker: dict[str, list[_Line]] = {}
    for line in snapshot.lines:
        if line.stored is not None:
            by_broker.setdefault(line.request.broker_key, []).append(line)
    keep: dict[str, tuple[StoredRequest, ...]] = {}
    recipients: dict[str, str] = {}
    drop: list[int] = []
    for key, lines in by_broker.items():
        gone = [line for line in lines if _no_longer_applies(line)]
        kept = [line for line in lines if line not in gone]
        if all(line.current() for line in kept):
            drop += [line.request.id for line in gone]
            if kept:
                keep[key] = tuple(line.request for line in kept)
                # Only a kept line's stamp is current; a dropped one may name an old address.
                recipients[key] = kept[0].stored.recipient
        else:
            drop += [line.request.id for line in lines]
    dropped = conn.executemany(
        f"{_TO_DRAFT} WHERE id = ? AND status = 'approved' AND letter_id IS NULL",
        [(request_id,) for request_id in drop],
    ).rowcount
    return Claimable(
        person=person,
        records=snapshot.records,
        brokers=keep,
        recipients=recipients,
        dropped=max(dropped, 0),
    )


def _no_longer_applies(line: _Line) -> bool:
    return isinstance(line.check, Held) and line.check.reason is Hold.NO_LONGER_APPLIES


def active_pause(conn: sqlite3.Connection, now: datetime) -> Pause | None:
    """The pause of all sending while it lasts; None once it ended or when there is none."""
    row = conn.execute("SELECT until, reason FROM send_pause").fetchone()
    if row is None:
        return None
    pause = Pause(until=datetime.fromisoformat(row[0]), reason=PauseReason(row[1]))
    return pause if now < pause.until else None


def _snapshot(
    conn: sqlite3.Connection, person: Person, now: datetime, work_mailbox: str | None
) -> _Snapshot:
    records = load_current(conn)
    stored = requests.stored_requests(conn, person.id)
    approved = _approved(conn, person.id)
    open_requests = [
        request
        for request in stored
        if request.status is RequestStatus.DRAFT
        or (request.status is RequestStatus.APPROVED and approved[request.id][0] is None)
    ]
    context = Context(
        person=person,
        person_addresses=_every_address(conn),
        work_mailbox=work_mailbox,
        records=records,
        letters=requests.stored_letters(conn, person.id),
        now=now,
        learned=contacts.learned_addresses(conn),
    )
    checks = sendable(open_requests, context)
    subject = letters.data_subject(person)
    parts = {law: letters.law_part(records, law) for law in {r.law for r in open_requests}}
    text_shas = {law: letters.text_sha(subject, part) for law, part in parts.items()}
    recipients = _recipients(
        records, {r.broker_key for r in open_requests}, context.own_addresses, context.learned
    )
    lines = tuple(
        _Line(
            request=request,
            check=checks[request],
            recipient=recipients[request.broker_key][0],
            text_sha=text_shas[request.law],
            broker_sha=recipients[request.broker_key][1],
            stored=approved.get(request.id, (None, None))[1],
        )
        for request in open_requests
    )
    return _Snapshot(
        records=records,
        requests=stored,
        lines=lines,
        previews={law: letters.preview(subject, part) for law, part in parts.items()},
    )


def _recipients(
    records: Mapping[RecordKey, StoredRecord],
    broker_keys: Iterable[str],
    own: frozenset[str],
    learned: Mapping[str, str],
) -> dict[str, tuple[str | None, str | None]]:
    """Each broker's address now, with the hash of its broker part; both None without one."""
    found: dict[str, tuple[str | None, str | None]] = {}
    for key in broker_keys:
        address = contacts.resolve(records, key, own, learned=learned)
        if isinstance(address, contacts.NoContact):
            found[key] = (None, None)
        else:
            found[key] = (address, letters.broker_sha(contacts.recipient(records, key, address)))
    return found


def _approved(conn: sqlite3.Connection, person_id: int) -> dict[int, tuple[int | None, _Stamp]]:
    """The person's approved requests: the letter that claimed each, and its stamp."""
    rows = conn.execute(
        "SELECT id, letter_id, approved_recipient, approved_text_sha, approved_broker_sha"
        " FROM request WHERE person_id = ? AND status = 'approved'",
        (person_id,),
    )
    return {
        request_id: (letter_id, _Stamp(recipient=recipient, text_sha=text, broker_sha=broker))
        for request_id, letter_id, recipient, text, broker in rows
    }


def _every_address(conn: sqlite3.Connection) -> frozenset[str]:
    """Every person's email addresses, of any status, confirmed or not."""
    rows = conn.execute("SELECT normalized FROM identity WHERE kind = 'email'")
    return frozenset(address for (address,) in rows)


def _broker_names(records: Mapping[RecordKey, StoredRecord]) -> dict[str, str]:
    return {
        key: fields["name"] for key, fields in active_fields(records, RecordKind.BROKER).items()
    }


def _law_letters(snapshot: _Snapshot, names: Mapping[str, str]) -> tuple[LawLetter, ...]:
    by_law: dict[str, list[_Line]] = {}
    for line in snapshot.lines:
        by_law.setdefault(line.request.law, []).append(line)
    return tuple(
        LawLetter(
            key=law,
            name=snapshot.records[(RecordKind.LAW, law)].fields["name"],
            preview=snapshot.previews[law],
            brokers=tuple(
                sorted(
                    (
                        BrokerRow(
                            key=line.request.broker_key,
                            name=names.get(line.request.broker_key, line.request.broker_key),
                            recipient=line.recipient,
                        )
                        for line in lines
                    ),
                    key=lambda row: (row.name.casefold(), row.key),
                )
            ),
            sendable=sum(
                line.request.status is RequestStatus.DRAFT and isinstance(line.check, Sendable)
                for line in lines
            ),
        )
        for law, lines in sorted(by_law.items())
    )


def _attention(
    conn: sqlite3.Connection, person_id: int, names: Mapping[str, str]
) -> tuple[AttentionLetter, ...]:
    rows = conn.execute(
        "SELECT l.id, l.broker_key, l.state, l.created_at FROM letter l"
        f" WHERE l.person_id = ? AND {_NEEDS_ATTENTION} ORDER BY l.created_at, l.id",
        (person_id,),
    )
    return tuple(
        AttentionLetter(
            id=letter_id,
            broker=names.get(broker_key, broker_key),
            state=LetterState(state),
            created_at=datetime.fromisoformat(created_at),
        )
        for letter_id, broker_key, state, created_at in rows
    )


def attention_counts(conn: sqlite3.Connection) -> dict[int, int]:
    """Per person ID, what needs the owner; none leaves the person out.

    That is the letters ``Review.attention`` lists, plus each round past the first
    that waits for approval (R15); a round counts once, however many brokers it holds.
    """
    counts: collections.Counter[int] = collections.Counter()
    for query in (
        f"SELECT l.person_id, count(*) FROM letter l WHERE {_NEEDS_ATTENTION} GROUP BY 1",
        f"SELECT person_id, count(DISTINCT round) FROM request WHERE {_WAITING_ROUND} GROUP BY 1",
    ):
        counts.update(dict(conn.execute(query).fetchall()))
    return dict(counts)


def waiting_rounds(conn: sqlite3.Connection, person_id: int) -> int:
    """The person's later rounds waiting for approval; a round counts once (R15)."""
    (count,) = conn.execute(
        f"SELECT count(DISTINCT round) FROM request WHERE person_id = ? AND {_WAITING_ROUND}",
        (person_id,),
    ).fetchone()
    return count


def _continuation(conn: sqlite3.Connection, person_id: int) -> bool:
    (on,) = conn.execute(
        "SELECT continue_approval FROM person WHERE id = ?", (person_id,)
    ).fetchone()
    return bool(on)


def _sent_letters(conn: sqlite3.Connection, person_id: int) -> int:
    (count,) = conn.execute(
        "SELECT count(*) FROM letter WHERE person_id = ? AND state = ?",
        (person_id, LetterState.SENT.value),
    ).fetchone()
    return count
