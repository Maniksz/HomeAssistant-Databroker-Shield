"""Request drafts: which drafts a person should have, and the derivation that keeps them so.

A draft is a request in status draft, with the trigger ``derived``, to one
broker under the one law it will cite. It holds no letter text; only an approved
request goes out, as part of a letter. Nobody creates or discards a draft by
hand: ``derive_drafts`` keeps the stored drafts equal to the rule after every
change to a person, every sync and every cycle, and touches no request past
draft.

``drafts_for`` is the rule: every entry on the ``brokers`` list that applies to
one of the person's listed regions inside
the first build-out (EU and US), once per law, unless an approved request is open
for it or a letter to the broker may have gone out in the last 183 days. A stored
draft stays whatever the interval. A broker written to before gets the next
round, which names a sent request of the round before.
Platforms and business data get none: a request to them is an account or company
matter. ``applicable_brokers`` is that selection, so whatever counts the brokers
that apply to a person counts exactly what the drafts come from.

The derivation is not owner-scoped: it writes only what the rule derives from
a person's own data. ``approval`` holds the owner's approval writes.
"""

import dataclasses
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from enum import StrEnum

from databroker_shield import people
from databroker_shield.applicability import Entry, Reason, active_fields, applicable_entries
from databroker_shield.people import PersonRegion
from databroker_shield.store import canonical_json, load_current, transaction, utc_iso
from databroker_shield.sync import StoredRecord
from databroker_shield.upstream import RecordKey, RecordKind


class RequestStatus(StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"
    SENT = "sent"


class Trigger(StrEnum):
    DERIVED = "derived"
    """Drafted by the rule that keeps a person's drafts equal to their inputs."""


class LetterState(StrEnum):
    """Where one letter to a broker stands; ``letter.state`` holds the same list."""

    SENDING = "sending"
    """Claimed by the sender; at most one letter is in this state."""
    SENT = "sent"
    UNKNOWN = "unknown"
    """Handed to the mail server without its confirmation; waits for the owner."""
    REFUSED = "refused"
    SUPERSEDED = "superseded"


INTERVAL = timedelta(days=183)
"""How long a letter that may have gone out holds its broker for the person, across laws."""

_HOLDING = frozenset({LetterState.SENDING, LetterState.SENT, LetterState.UNKNOWN})
HANDED_OVER = frozenset({LetterState.SENT, LetterState.UNKNOWN})
"""Letters still out with their broker; one the owner queued again waits for nothing."""


class CodeState(StrEnum):
    """Where one address confirmation code stands; ``email_code.state`` holds the same list."""

    QUEUED = "queued"
    SENT = "sent"


class ReplyClass(StrEnum):
    """What a broker's reply or a bounce says; ``reply.class`` holds the same list."""

    RECEIPT = "receipt"
    DELETED = "deleted"
    NO_DATA = "no_data"
    DEMAND = "demand"
    """A form or an ID asked for; both get the same rebuttal."""
    REDIRECT = "redirect"
    """The broker names another address for requests; the letter goes there once."""
    EXTENSION = "extension"
    REFUSED = "refused"
    """Refused by the broker, unlike ``LetterState.REFUSED``, which the mail server sets."""
    BOUNCE_GONE = "bounce_gone"
    """A hard bounce with DSN status 5.1.x: the address does not exist, so no resend."""
    BOUNCE_OTHER = "bounce_other"
    """Any other hard bounce; it may pass on one resend."""
    ANSWERED = "answered"
    """A human answer that fits no other class, including one that hands out data."""


class OutcomeState(StrEnum):
    """Where a handed-over letter stands with its broker; ``outcome.state`` holds the same list."""

    WAITING = "waiting"
    RECEIPT = "receipt"
    ANSWERED = "answered"
    EXTENDED = "extended"
    DEMAND = "demand"
    REBUTTED = "rebutted"
    REDIRECT = "redirect"
    """The broker named another address; the resend there waits, or the owner checks it."""
    REDIRECTED = "redirected"
    """The letter went again to the address the broker named."""
    REMINDED = "reminded"
    BOUNCED = "bounced"
    """A hard bounce came back; the resend is pending."""
    DELETED = "deleted"
    NO_DATA = "no_data"
    REFUSED = "refused"
    NO_RESULT = "no_result"
    UNDELIVERABLE = "undeliverable"
    CLOSED = "closed"
    """The next round was handed over."""


class FollowupKind(StrEnum):
    """What a follow-up mail does; ``followup.kind`` holds the same list."""

    REMINDER = "reminder"
    REBUTTAL = "rebuttal"
    RESEND = "resend"
    REDIRECT = "redirect"
    """The letter again, to the address the broker named."""


class FollowupState(StrEnum):
    """Where one follow-up mail stands; ``followup.state`` holds the same list."""

    QUEUED = "queued"
    SENDING = "sending"
    """Claimed by the sender; at most one follow-up is in this state."""
    SENT = "sent"
    UNKNOWN = "unknown"
    """Handed to the mail server without its confirmation; counts as handed over."""
    REFUSED = "refused"
    """Refused by the mail server after DATA; never retried."""


def sql_list(values: Iterable[StrEnum]) -> str:
    """The values as an SQL list literal, ``('a', 'b')``, in value order for a stable text.

    Only for the enums above: their values are fixed words without quotes.
    """
    return "(" + ", ".join(f"'{value.value}'" for value in sorted(values)) + ")"


class DraftBasis(StrEnum):
    """Whether the cited law binds the broker or the request asks under its own policy."""

    STATUTORY = "statutory"
    VOLUNTARY = "voluntary"


class NothingToDraft(StrEnum):
    """Why a person gets no draft now."""

    NO_BROKER_LIST = "no_broker_list"
    """No upstream sync has stored the broker list and its law table yet."""
    NO_REGION = "no_region"
    OUTSIDE_FIRST_BUILDOUT = "outside_first_buildout"
    """No region of the person is listed upstream and inside the first build-out."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Draft:
    """One draft a person should have.

    Raises ``ValueError`` without a first-build-out region, and when round 1
    names a previous request or a later round names none.
    """

    broker_key: str
    law: str
    """The law key the request will cite."""
    basis: DraftBasis
    regions: tuple[PersonRegion, ...]
    """The person's regions this law covers for this broker, all inside the first build-out."""
    round: int = 1
    previous_id: int | None = None
    """A sent request of the round before, for a broker written to before."""

    def __post_init__(self) -> None:
        if not self.regions or not all(region.first_buildout for region in self.regions):
            raise ValueError("a draft needs regions inside the first build-out")
        if self.round < 1 or (self.round == 1) != (self.previous_id is None):
            raise ValueError("round 1 has no previous request, and a later round names one")


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class StoredRequest:
    """One of the person's requests as stored, in any status."""

    id: int
    broker_key: str
    law: str
    status: RequestStatus
    round: int
    previous_id: int | None


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class StoredLetter:
    """One of the person's letters, as far as the interval reads it."""

    broker_key: str
    state: LetterState
    created_at: datetime


def interval_ends(letters: Iterable[StoredLetter], now: datetime) -> dict[str, datetime]:
    """The brokers an interval holds at ``now``, each with the time its interval ends.

    ``letters`` are the person's. A letter in ``sending``, ``sent`` or
    ``unknown`` holds its broker for 183 days from its creation, across laws; a
    refused or superseded one never left.
    """
    ends: dict[str, datetime] = {}
    for letter in letters:
        end = letter.created_at + INTERVAL
        # Starting from ``now`` keeps an interval that already ended out.
        if letter.state in _HOLDING and end > ends.get(letter.broker_key, now):
            ends[letter.broker_key] = end
    return ends


def applicable_brokers(
    regions: Sequence[PersonRegion], records: Mapping[RecordKey, StoredRecord], now: datetime
) -> tuple[Entry, ...] | NothingToDraft:
    """The ``brokers`` list entries that apply to the person's first-build-out regions."""
    if not active_fields(records, RecordKind.PLACE):
        return NothingToDraft.NO_BROKER_LIST
    if not regions:
        return NothingToDraft.NO_REGION
    codes = [region.code for region in regions if region.first_buildout]
    entries = applicable_entries(codes, records, now)
    # Places are listed, so the only reason left is an empty list of codes.
    if isinstance(entries, Reason):
        return NothingToDraft.OUTSIDE_FIRST_BUILDOUT
    return entries.brokers


def drafts_for(
    regions: Sequence[PersonRegion],
    records: Mapping[RecordKey, StoredRecord],
    now: datetime,
    *,
    requests: Iterable[StoredRequest],
    letters: Iterable[StoredLetter],
) -> tuple[Draft, ...] | NothingToDraft:
    """The drafts the person should have, one per applicable broker and law, in key order.

    ``requests`` and ``letters`` are the person's. A stored draft stays with its
    round; a broker and law without an open request gets a draft only outside
    the interval.
    """
    brokers = applicable_brokers(regions, records, now)
    if isinstance(brokers, NothingToDraft):
        return brokers
    by_code = {region.code: region for region in regions}
    open_requests: dict[tuple[str, str], StoredRequest] = {}
    sent: dict[str, list[StoredRequest]] = {}
    for request in requests:
        if request.status is RequestStatus.SENT:
            sent.setdefault(request.broker_key, []).append(request)
        else:
            open_requests[request.broker_key, request.law] = request
    held = interval_ends(letters, now)
    drafts = []
    for entry in brokers:
        for basis in entry.bases:
            stored = open_requests.get((entry.key, basis.law))
            if stored is None and entry.key not in held:
                round, previous_id = _next_round(sent.get(entry.key, ()), basis.law)
            elif stored is not None and stored.status is RequestStatus.DRAFT:
                round, previous_id = stored.round, stored.previous_id
            else:
                continue  # approved, or a new pair inside the interval
            drafts.append(
                Draft(
                    broker_key=entry.key,
                    law=basis.law,
                    basis=DraftBasis(basis.kind),
                    regions=tuple(by_code[code] for code in basis.regions),
                    round=round,
                    previous_id=previous_id,
                )
            )
    return tuple(drafts)


def _next_round(sent: Sequence[StoredRequest], law: str) -> tuple[int, int | None]:
    """Round and previous request after the broker's latest round; the same law first."""
    if not sent:
        return 1, None
    previous = max(sent, key=lambda request: (request.round, request.law == law, request.id))
    return previous.round + 1, previous.id


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Derived:
    """How many drafts one derivation added, changed and removed."""

    added: int = 0
    changed: int = 0
    """Drafts whose basis or regions it updated."""
    removed: int = 0

    def __add__(self, other: Derived) -> Derived:
        return Derived(
            added=self.added + other.added,
            changed=self.changed + other.changed,
            removed=self.removed + other.removed,
        )


def derive_drafts(
    conn: sqlite3.Connection, *, now: datetime, person_id: int | None = None
) -> Derived:
    """Make the stored drafts of one person, or of every person when None, equal ``drafts_for``.

    Each person gets one short ``BEGIN IMMEDIATE`` transaction, so the caller
    must not hold one. A person that does not exist derives nothing.
    """
    if person_id is None:
        person_ids = [row_id for (row_id,) in conn.execute("SELECT id FROM person ORDER BY id")]
    else:
        person_ids = [person_id]
    derived = Derived()
    for row_id in person_ids:
        with transaction(conn):
            derived += derive_person(conn, row_id, now)
    return derived


def derive_person(conn: sqlite3.Connection, person_id: int, now: datetime) -> Derived:
    """Insert missing drafts, update changed ones and delete gone ones; never a non-draft.

    Runs inside the caller's transaction, such as an approval's.
    """
    person = people.find_person(conn, person_id)
    if person is None:
        return Derived()
    stored = stored_requests(conn, person_id)
    target = drafts_for(
        person.regions,
        load_current(conn),
        now,
        requests=stored,
        letters=stored_letters(conn, person_id),
    )
    # Nothing to draft leaves no draft standing.
    wanted = {} if isinstance(target, NothingToDraft) else {_pair(d): d for d in target}
    drafts = {_pair(r): r.id for r in stored if r.status is RequestStatus.DRAFT}
    created_at = utc_iso(now)
    # ON CONFLICT keeps an open request as it is, should one be there after all.
    added = conn.executemany(
        "INSERT INTO request (person_id, broker_key, law, basis, regions, round,"
        " previous_id, trigger, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT DO NOTHING",
        [
            (
                person_id,
                draft.broker_key,
                draft.law,
                draft.basis.value,
                _regions_json(draft),
                draft.round,
                draft.previous_id,
                Trigger.DERIVED.value,
                RequestStatus.DRAFT.value,
                created_at,
            )
            for pair, draft in wanted.items()
            if pair not in drafts
        ],
    )
    changed = conn.executemany(
        "UPDATE request SET basis = :basis, regions = :regions"
        " WHERE id = :id AND status = 'draft' AND (basis <> :basis OR regions <> :regions)",
        [
            {"id": drafts[pair], "basis": draft.basis.value, "regions": _regions_json(draft)}
            for pair, draft in wanted.items()
            if pair in drafts
        ],
    )
    removed = conn.executemany(
        "DELETE FROM request WHERE id = ? AND status = 'draft'",
        [(request_id,) for pair, request_id in drafts.items() if pair not in wanted],
    )
    return Derived(added=added.rowcount, changed=changed.rowcount, removed=removed.rowcount)


def _pair(request: Draft | StoredRequest) -> tuple[str, str]:
    return request.broker_key, request.law


def _regions_json(draft: Draft) -> str:
    return canonical_json([region.code for region in draft.regions])


def stored_requests(conn: sqlite3.Connection, person_id: int) -> tuple[StoredRequest, ...]:
    """The person's requests in every status, in ID order."""
    rows = conn.execute(
        "SELECT id, broker_key, law, status, round, previous_id FROM request"
        " WHERE person_id = ? ORDER BY id",
        (person_id,),
    )
    return tuple(
        StoredRequest(
            id=request_id,
            broker_key=broker_key,
            law=law,
            status=RequestStatus(status),
            round=round,
            previous_id=previous_id,
        )
        for request_id, broker_key, law, status, round, previous_id in rows
    )


def stored_letters(conn: sqlite3.Connection, person_id: int) -> tuple[StoredLetter, ...]:
    """The person's letters in every state, as the interval reads them."""
    rows = conn.execute(
        "SELECT broker_key, state, created_at FROM letter WHERE person_id = ?", (person_id,)
    )
    return tuple(
        StoredLetter(
            broker_key=broker_key,
            state=LetterState(state),
            created_at=datetime.fromisoformat(created_at),
        )
        for broker_key, state, created_at in rows
    )
