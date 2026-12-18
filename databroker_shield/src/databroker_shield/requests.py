"""Request drafts: what one press drafts for a person, and the owner-scoped draft writes.

A draft is a request in status draft, round 1, with the trigger ``derived``, to
one broker under the one law it will cite. It holds no letter text; only an
approved request goes out, as part of a letter. A press drafts every entry on the
``brokers`` list that applies to one of the person's listed regions inside the
first build-out (EU and US), once per law.
Platforms and business data get none: a request to them is an account or company
matter. ``applicable_brokers`` is that selection, so whatever counts the brokers
that apply to a person counts exactly what a press drafts from.

The write functions carry the owner inside their SQL, like ``people``'s owned
functions: a person the user does not own raises the same ``NotFound`` as one
that does not exist.
"""

import dataclasses
import sqlite3
from collections.abc import Mapping, Sequence
from datetime import datetime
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
    """One request a press creates. Raises ``ValueError`` without a first-build-out region."""

    broker_key: str
    law: str
    """The law key the request will cite."""
    basis: DraftBasis
    regions: tuple[PersonRegion, ...]
    """The person's regions this law covers for this broker, all inside the first build-out."""

    def __post_init__(self) -> None:
        if not self.regions or not all(region.first_buildout for region in self.regions):
            raise ValueError("a draft needs regions inside the first build-out")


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
    regions: Sequence[PersonRegion], records: Mapping[RecordKey, StoredRecord], now: datetime
) -> tuple[Draft, ...] | NothingToDraft:
    """What one press drafts: one draft per applicable broker and law, in key order."""
    brokers = applicable_brokers(regions, records, now)
    if isinstance(brokers, NothingToDraft):
        return brokers
    by_code = {region.code: region for region in regions}
    return tuple(
        Draft(
            broker_key=entry.key,
            law=basis.law,
            basis=DraftBasis(basis.kind),
            regions=tuple(by_code[code] for code in basis.regions),
        )
        for entry in brokers
        for basis in entry.bases
    )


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
        drafts = drafts_for(person.regions, load_current(conn), now)
        if isinstance(drafts, NothingToDraft):
            return drafts
        cursor = conn.executemany(
            "INSERT INTO request (person_id, broker_key, law, basis, regions, round,"
            " trigger, status, created_at) VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)"
            " ON CONFLICT DO NOTHING",
            [
                (
                    person_id,
                    draft.broker_key,
                    draft.law,
                    draft.basis.value,
                    canonical_json([region.code for region in draft.regions]),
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
