"""Request drafts: which drafts a person should have, and the owner-scoped draft writes.

A draft is a request in status draft, with the trigger ``derived``, to one
broker under the one law it will cite. It holds no letter text; only an approved
request goes out, as part of a letter. ``drafts_for`` is the rule: every entry on
the ``brokers`` list that applies to one of the person's listed regions inside
the first build-out (EU and US), once per law, unless an approved request is open
for it or a letter to the broker may have gone out in the last 183 days. A stored
draft stays whatever the interval. A broker written to before gets the next
round, which names a sent request of the round before.
Platforms and business data get none: a request to them is an account or company
matter. ``applicable_brokers`` is that selection, so whatever counts the brokers
that apply to a person counts exactly what the drafts come from.

The write functions carry the owner inside their SQL, like ``people``'s owned
functions: a person the user does not own raises the same ``NotFound`` as one
that does not exist.
"""

import dataclasses
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from enum import StrEnum

from databroker_shield import people
from databroker_shield.applicability import Entry, Reason, active_fields, applicable_entries
from databroker_shield.people import HaUser, NotFound, PersonRegion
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


class CodeState(StrEnum):
    """Where one address confirmation code stands; ``email_code.state`` holds the same list."""

    QUEUED = "queued"
    SENT = "sent"


class DraftBasis(StrEnum):
    """Whether the cited law binds the broker or the request asks under its own policy."""

    STATUTORY = "statutory"
    VOLUNTARY = "voluntary"


class NothingToDraft(StrEnum):
    """Why a press can draft nothing for a person."""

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


def create_owned_drafts(
    conn: sqlite3.Connection, owner: HaUser, person_id: int, *, now: datetime
) -> int | NothingToDraft:
    """Draft every applicable broker and law the person lacks an open draft for.

    Returns the number of new drafts, 0 when every one exists already, or why
    nothing can be drafted.
    """
    created_at = utc_iso(now)
    with transaction(conn):
        person = people.owned_person(conn, owner, person_id)
        # Letters and sent requests exist only from the sender on, which comes after
        # this function is gone; ON CONFLICT keeps open requests as they are.
        drafts = drafts_for(person.regions, load_current(conn), now, requests=(), letters=())
        if isinstance(drafts, NothingToDraft):
            return drafts
        cursor = conn.executemany(
            "INSERT INTO request (person_id, broker_key, law, basis, regions, round,"
            " previous_id, trigger, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT DO NOTHING",
            [
                (
                    person_id,
                    draft.broker_key,
                    draft.law,
                    draft.basis.value,
                    canonical_json([region.code for region in draft.regions]),
                    draft.round,
                    draft.previous_id,
                    Trigger.DERIVED.value,
                    RequestStatus.DRAFT.value,
                    created_at,
                )
                for draft in drafts
            ],
        )
        return cursor.rowcount


def discard_owned_drafts(conn: sqlite3.Connection, owner: HaUser, person_id: int) -> int:
    """Delete every draft of the person; returns how many there were."""
    with transaction(conn):
        count_owned_drafts(conn, owner, person_id)
        cursor = conn.execute(
            "DELETE FROM request WHERE person_id = ? AND status = ?",
            (person_id, RequestStatus.DRAFT.value),
        )
        return cursor.rowcount


def count_owned_drafts(conn: sqlite3.Connection, owner: HaUser, person_id: int) -> int:
    """The number of the person's drafts."""
    row = conn.execute(
        "SELECT (SELECT count(*) FROM request r WHERE r.person_id = p.id AND r.status = ?)"
        " FROM person p WHERE p.id = ? AND p.owner_user_id = ?",
        (RequestStatus.DRAFT.value, person_id, owner.id),
    ).fetchone()
    if row is None:
        raise NotFound()
    return row[0]
