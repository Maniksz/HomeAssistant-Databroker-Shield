"""The read-only inbox scan: find mail from brokers and store it as evidence.

Every scan reads all mail of the main and the junk folder against the
current broker list, in batches. Each batch's evidence is saved in its own
transaction, with no IMAP traffic inside it, so an interrupted scan keeps
every finished batch, and the merge makes a rerun converge.
"""

import dataclasses
import itertools
import sqlite3
from collections.abc import Callable, Mapping

from databroker_shield import evidence
from databroker_shield.evidence import Evidence, GradedEvidence, Observation, Outcome, RowKey
from databroker_shield.imap_client import Factory, Mailbox, open_mailbox, tls_connection
from databroker_shield.imap_wire import Folder, choose_folders
from databroker_shield.matching import DomainIndex, FolderRole, build_index
from databroker_shield.settings import MailboxSettings
from databroker_shield.store import load_current, transaction
from databroker_shield.sync import EntryRole, classify_entries

BATCH_SIZE = 500
NO_BROKERS = "no brokers known yet; run sync first"


class NoBrokersError(LookupError):
    """No sync has stored a broker yet, so there is nothing to match mail against."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class RoleCounts:
    read: int
    """Mails read, skipped ones included."""
    matched: int
    """Mails that gave evidence for at least one broker."""
    skipped: int


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Reported:
    """An evidence row this scan created or widened."""

    graded: GradedEvidence
    outcome: Outcome


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ScanResult:
    counts: Mapping[FolderRole, RoleCounts]
    """Per folder role the server has, main first."""
    rows: tuple[Reported, ...]


def run(
    conn: sqlite3.Connection,
    load_settings: Callable[[], MailboxSettings],
    *,
    factory: Factory = tls_connection,
) -> ScanResult:
    """Scan the mailbox. Refuses before reading settings when no broker is synced."""
    records = load_current(conn)
    if EntryRole.BROKER not in classify_entries(records).values():
        raise NoBrokersError(NO_BROKERS)
    index = build_index(records)
    settings = load_settings()
    changed: dict[RowKey, tuple[Evidence, Outcome]] = {}
    counts = {}
    with open_mailbox(settings, factory) as mailbox:
        for role, folder in choose_folders(mailbox.folders()).items():
            counts[role] = _scan_folder(
                conn, mailbox, folder, role, index, settings.address, changed
            )
    rows = [row for row, _ in changed.values()]
    outcomes = [outcome for _, outcome in changed.values()]
    graded = evidence.grade(rows, records)
    return ScanResult(
        counts=counts,
        rows=tuple(
            Reported(graded=item, outcome=outcome)
            for item, outcome in zip(graded, outcomes, strict=True)
        ),
    )


def _scan_folder(
    conn: sqlite3.Connection,
    mailbox: Mailbox,
    folder: Folder,
    role: FolderRole,
    index: DomainIndex,
    mailbox_address: str,
    changed: dict[RowKey, tuple[Evidence, Outcome]],
) -> RoleCounts:
    read = matched = skipped = 0
    for uids in itertools.batched(mailbox.uids(folder), BATCH_SIZE, strict=False):
        batch = mailbox.fetch(uids)
        observations = []
        for mail in batch.mails:
            matches = index.match(mail.sender)
            matched += bool(matches)
            observations += [
                Observation(
                    broker_key=match.broker_key,
                    role=role,
                    sender_domain=mail.sender.domain,
                    kind=match.kind,
                    received=mail.received,
                )
                for match in matches
            ]
        if observations:
            with transaction(conn):
                merged = evidence.merge(conn, mailbox_address, observations)
            _remember(changed, merged)
        read += len(batch.mails) + batch.skipped
        skipped += batch.skipped
    return RoleCounts(read=read, matched=matched, skipped=skipped)


def _remember(
    changed: dict[RowKey, tuple[Evidence, Outcome]], merged: tuple[evidence.Merged, ...]
) -> None:
    """Keep the latest state of each row this scan changed; a row new in any batch stays new."""
    for item in merged:
        if item.outcome is Outcome.UNCHANGED:
            continue
        row = item.evidence
        row_key = (row.broker_key, row.role, row.sender_domain, row.kind)
        earlier = changed.get(row_key)
        new = item.outcome is Outcome.NEW or (earlier is not None and earlier[1] is Outcome.NEW)
        changed[row_key] = (row, Outcome.NEW if new else Outcome.WIDENED)
