"""Evidence that a broker holds a mailbox address: stored, merged and read graded.

One row per mailbox address, broker key, folder role, sender domain and
match kind, with the first and last receipt date seen. Merging is
idempotent and commutative: reading the same mail again changes nothing,
and other mail only widens the date range. Strength is never stored; it is
graded on read against the current broker list.
"""

import dataclasses
import sqlite3
from collections.abc import Iterable, Mapping
from datetime import datetime
from enum import StrEnum

from databroker_shield.matching import FolderRole, MatchKind, Strength, build_index
from databroker_shield.store import load_current, utc_iso
from databroker_shield.sync import EntryRole, StoredRecord, classify_entries
from databroker_shield.upstream import RecordKey, RecordKind


class Outcome(StrEnum):
    NEW = "new"
    WIDENED = "widened"
    UNCHANGED = "unchanged"


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Observation:
    """One mail's evidence for one broker."""

    broker_key: str
    role: FolderRole
    sender_domain: str
    kind: MatchKind
    received: datetime


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Evidence:
    mailbox: str
    broker_key: str
    role: FolderRole
    sender_domain: str
    kind: MatchKind
    first_received: datetime
    last_received: datetime


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Merged:
    evidence: Evidence
    outcome: Outcome


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class GradedEvidence:
    evidence: Evidence
    name: str | None
    """The broker's name as last synced; ``None`` for a key upstream never listed."""
    strength: Strength
    listed: bool
    """False when upstream no longer lists the key as a broker."""


type _RowKey = tuple[str, FolderRole, str, MatchKind]


def merge(
    conn: sqlite3.Connection, mailbox: str, observations: Iterable[Observation]
) -> tuple[Merged, ...]:
    """Merge observations into the evidence rows, inside the caller's transaction.

    Returns each affected row once, in key order, with whether it is new, widened
    or unchanged.
    """
    ranges: dict[_RowKey, tuple[str, str]] = {}
    for seen in observations:
        row_key = (seen.broker_key, seen.role, seen.sender_domain, seen.kind)
        received = utc_iso(seen.received)
        first, last = ranges.get(row_key, (received, received))
        ranges[row_key] = (min(first, received), max(last, received))
    return tuple(
        _merge_row(conn, mailbox, row_key, first, last)
        for row_key, (first, last) in sorted(ranges.items())
    )


def list_evidence(conn: sqlite3.Connection) -> tuple[GradedEvidence, ...]:
    """Every evidence row, graded against the current broker list, in key order."""
    rows = conn.execute(
        "SELECT mailbox, broker_key, folder_role, sender_domain, match_kind,"
        " first_received, last_received FROM evidence ORDER BY 2, 3, 4, 5, 1"
    )
    return grade([_evidence(*row) for row in rows], load_current(conn))


def grade(
    rows: Iterable[Evidence], records: Mapping[RecordKey, StoredRecord]
) -> tuple[GradedEvidence, ...]:
    """Grade evidence rows against stored upstream records."""
    index = build_index(records)
    roles = classify_entries(records)
    graded = []
    for row in rows:
        record = records.get((RecordKind.BROKER, row.broker_key))
        graded.append(
            GradedEvidence(
                evidence=row,
                name=None if record is None else record.fields["name"],
                strength=index.strength(row.broker_key, row.kind, row.sender_domain, row.role),
                listed=roles.get(row.broker_key) is EntryRole.BROKER,
            )
        )
    return tuple(graded)


def _merge_row(
    conn: sqlite3.Connection, mailbox: str, row_key: _RowKey, first: str, last: str
) -> Merged:
    broker_key, role, sender_domain, kind = row_key
    where = (mailbox, broker_key, role.value, sender_domain, kind.value)
    stored = conn.execute(
        "SELECT first_received, last_received FROM evidence WHERE mailbox = ?"
        " AND broker_key = ? AND folder_role = ? AND sender_domain = ? AND match_kind = ?",
        where,
    ).fetchone()
    if stored is None:
        outcome = Outcome.NEW
    else:
        first, last = min(first, stored[0]), max(last, stored[1])
        outcome = Outcome.UNCHANGED if (first, last) == stored else Outcome.WIDENED
    if outcome is not Outcome.UNCHANGED:
        conn.execute(
            "INSERT INTO evidence (mailbox, broker_key, folder_role, sender_domain, match_kind,"
            " first_received, last_received) VALUES (?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT DO UPDATE SET first_received = excluded.first_received,"
            " last_received = excluded.last_received",
            (*where, first, last),
        )
    return Merged(evidence=_evidence(*where, first, last), outcome=outcome)


def _evidence(
    mailbox: str, broker_key: str, role: str, domain: str, kind: str, first: str, last: str
) -> Evidence:
    return Evidence(
        mailbox=mailbox,
        broker_key=broker_key,
        role=FolderRole(role),
        sender_domain=domain,
        kind=MatchKind(kind),
        first_received=datetime.fromisoformat(first),
        last_received=datetime.fromisoformat(last),
    )
