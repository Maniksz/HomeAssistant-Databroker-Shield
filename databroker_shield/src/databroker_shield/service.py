"""The unattended app: a cycle of broker sync, draft derivation and inbox scan, repeated forever.

A cycle opens the database, syncs the broker list from upstream, derives every
person's drafts whether the sync worked or not, continues the next rounds an
approval still covers when sending is set up, scans the mailbox when one is
configured, queues the follow-ups due when that scan succeeded, and closes the
database again, so no WAL file remains during the sleep. The follow-ups are
decided against the time the scan started, so a reminder never goes out for a
deadline the scan did not see pass (KTD7); queueing is part of the scan step,
so a failed scan queues nothing and a failed queueing fails the step. Each
step ends in exactly one outcome, and a failed step never stops the loop: an
expected error keeps its one-line message, any other error is named by its
class only, because its text could carry a secret. ``status_text`` turns a
cycle's report into the status block.
"""

import dataclasses
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import NoReturn, TextIO

from databroker_shield import approval, fetch, followups, report, requests, scan, store
from databroker_shield.imap_client import Factory, MailboxError
from databroker_shield.settings import AppOptions, MailboxSettings, SmtpSettings, Upstream
from databroker_shield.upstream import ParseError

MAX_WARNINGS = 20

_DATABASE_ERRORS = (sqlite3.Error, store.SchemaTooNewError)
_SYNC_ERRORS = (fetch.FetchError, ParseError, sqlite3.Error)
_SCAN_ERRORS = (MailboxError, sqlite3.Error)
_DRAFT_ERRORS = (sqlite3.Error,)


@dataclasses.dataclass(frozen=True, slots=True)
class StepFailed:
    line: str
    """One line naming the failure; never an unexpected error's message."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class SyncDone:
    """The sync applied upstream's files or found them unchanged."""

    source: str
    commit_sha: str | None
    result: store.SyncResult


class ScanNotRun(Enum):
    NO_MAILBOX = "skipped: no mailbox is configured"
    NO_SYNC = "waiting: no broker list yet; it runs after the first sync"


type SyncOutcome = SyncDone | StepFailed
type DraftsOutcome = requests.Derived | StepFailed
type ScanOutcome = scan.ScanResult | ScanNotRun | StepFailed


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class CycleReport:
    started: datetime
    sync: SyncOutcome
    drafts: DraftsOutcome
    scan: ScanOutcome


def _ignore(report: CycleReport) -> None:
    """The default ``on_cycle``: nobody listens."""


def serve(
    db_path: str,
    options: AppOptions,
    *,
    out: TextIO,
    opener: Callable,
    imap_factory: Factory,
    clock: Callable[[], datetime],
    sleep: Callable[[float], None],
    on_cycle: Callable[[CycleReport], None] = _ignore,
) -> NoReturn:
    """Run a cycle, print its status block, hand its report on, sleep the interval, repeat."""
    interval = timedelta(hours=options.interval_hours)
    while True:
        cycle = run_cycle(db_path, options, opener=opener, imap_factory=imap_factory, clock=clock)
        print(status_text(cycle, clock() + interval), end="", file=out)
        on_cycle(cycle)
        sleep(interval.total_seconds())


def run_cycle(
    db_path: str,
    options: AppOptions,
    *,
    opener: Callable,
    imap_factory: Factory,
    clock: Callable[[], datetime],
) -> CycleReport:
    started = clock()
    opened = _guarded(lambda: store.connect(db_path), _DATABASE_ERRORS)
    if isinstance(opened, StepFailed):
        return CycleReport(started=started, sync=opened, drafts=opened, scan=opened)
    with closing(opened) as conn:
        synced = _guarded(lambda: _sync(conn, options.upstream, opener, clock), _SYNC_ERRORS)
        # After the sync whatever its outcome: a date gate or an ended interval counts too.
        drafted = _guarded(lambda: _derive(conn, options.smtp, clock()), _DRAFT_ERRORS)
        scanned = _scan(conn, options.mailbox, imap_factory, clock())
    return CycleReport(started=started, sync=synced, drafts=drafted, scan=scanned)


def _sync(
    conn: sqlite3.Connection, upstream: Upstream, opener: Callable, clock: Callable[[], datetime]
) -> SyncDone:
    files = fetch.fetch_from_github(upstream.repo, upstream.ref, opener=opener)
    result = store.sync_fetched(conn, files, now=clock())
    return SyncDone(source=files.source, commit_sha=files.commit_sha, result=result)


def _derive(conn: sqlite3.Connection, smtp: SmtpSettings | None, now: datetime) -> requests.Derived:
    """Derive every person's drafts, then continue next rounds; only the derivation is reported.

    The stamp needs the work address, so without SMTP settings nothing continues (KTD9).
    """
    derived = requests.derive_drafts(conn, now=now)
    if smtp is not None:
        approval.continue_rounds(conn, now, smtp.address)
    return derived


def _scan(
    conn: sqlite3.Connection,
    mailbox: MailboxSettings | None,
    imap_factory: Factory,
    started: datetime,
) -> ScanOutcome:
    # Checked first, so the scan only ever receives real settings.
    if mailbox is None:
        return ScanNotRun.NO_MAILBOX
    return _guarded(lambda: _scan_or_wait(conn, mailbox, imap_factory, started), _SCAN_ERRORS)


def _scan_or_wait(
    conn: sqlite3.Connection, mailbox: MailboxSettings, imap_factory: Factory, started: datetime
) -> scan.ScanResult | ScanNotRun:
    """Scan, then queue the follow-ups due at ``started``, the scan's start."""
    try:
        result = scan.run(conn, lambda: mailbox, factory=imap_factory)
    except scan.NoBrokersError:
        return ScanNotRun.NO_SYNC
    followups.queue(conn, scan_started=started)
    return result


def _guarded[T](action: Callable[[], T], expected: tuple[type[Exception], ...]) -> T | StepFailed:
    try:
        return action()
    except expected as error:
        return StepFailed(str(error))
    except Exception as error:  # one odd answer must not stop the loop (R10)
        return StepFailed(f"unexpected {type(error).__name__}")


def status_text(cycle: CycleReport, next_cycle: datetime) -> str:
    """The status block of one cycle; every line is escaped."""
    lines = [
        f"Cycle started {_time(cycle.started)}",
        *_sync_lines(cycle.sync),
        *_drafts_lines(cycle.drafts),
        *_scan_lines(cycle.scan),
        f"Next cycle: {_time(next_cycle)}",
    ]
    return "".join(f"{report.shown(line)}\n" for line in lines)


def _time(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds")


def _sync_lines(outcome: SyncOutcome) -> list[str]:
    if isinstance(outcome, StepFailed):
        return [f"Sync failed: {outcome.line}"]
    result = outcome.result
    state = "applied from" if result.applied else "up to date with"
    lines = [
        f"Sync: {state} {outcome.source}{report.commit_suffix(outcome.commit_sha)}",
        *report.count_lines(result.changes),
        report.totals_line(result.totals),
        f"Upstream: {len(result.invalid)} invalid entries kept as stored,"
        f" {len(result.warnings)} warnings",
    ]
    if result.applied:
        lines += _capped(
            [
                *(report.invalid_line(key, reason) for key, reason in result.invalid.items()),
                *map(report.warning_line, result.warnings),
                *map(report.orphan_line, result.orphaned),
            ]
        )
    return lines


def _capped(warnings: list[str]) -> list[str]:
    rest = len(warnings) - MAX_WARNINGS
    if rest <= 0:
        return warnings
    return [*warnings[:MAX_WARNINGS], f"... and {rest} more warnings"]


def _drafts_lines(outcome: DraftsOutcome) -> list[str]:
    """One line when drafts changed or the step failed; none when nothing changed."""
    if isinstance(outcome, StepFailed):
        return [f"Drafts failed: {outcome.line}"]
    if outcome == requests.Derived():
        return []
    return [f"Drafts: {outcome.added} added, {outcome.changed} changed, {outcome.removed} removed"]


def _scan_lines(outcome: ScanOutcome) -> list[str]:
    if isinstance(outcome, StepFailed):
        return [f"Scan failed: {outcome.line}"]
    if isinstance(outcome, ScanNotRun):
        return [f"Scan {outcome.value}"]
    return [
        "Scan: done",
        *(report.role_counts_line(role, counts) for role, counts in outcome.counts.items()),
        *map(report.reported_line, outcome.rows),
    ]
