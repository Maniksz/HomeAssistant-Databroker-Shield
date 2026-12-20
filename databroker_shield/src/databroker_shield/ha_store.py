"""The database side of Home Assistant: the snapshot, pending notices and the notice ledger.

The snapshot counts each person's requests by status and what needs attention by
``approval``'s rule: the letters the person's page lists, plus each later round
that waits for approval, which the page shows among the drafts. The
sending word comes from the SMTP settings, the in-memory login block and the
stored pause; the mails of the last 24 hours from the send log.

A notification scope is the work mailbox or one person. Evidence reaches the
work mailbox scope through the configured mailbox address. It reaches a
person's scope only through a confirmed email address of that person, current
or former, and never through the work mailbox address. A scope's pending
notices are its brokers with evidence minus the ``notified_broker`` ledger.

A person also gets one notice per later round that waits for approval (R15):
its drafts past round 1 whose ``request.notified_at`` is empty. The ledger is
keyed by broker and filled from evidence, so it cannot track rounds; and the
notice names no broker (KTD9).

The metrics come from ``read_metrics``: the stored totals and the facts of every
letter with an outcome that is still handed over, sent or unknown; a letter the
owner queued again gave its requests back and waits for nothing. A letter's
answer time is its first reply a person wrote, which is any reply but a receipt
or a bounce, as the outcome's ``answered`` counter has it. Its grace day ends
one day after its deadline in force, unless its outcome is final.
"""

import sqlite3
from datetime import datetime

from databroker_shield import approval, metrics, people
from databroker_shield.applicability import Entry
from databroker_shield.ha_state import (
    WORK_MAILBOX,
    CycleOutcome,
    Digest,
    Notices,
    Pending,
    PersonFacts,
    PersonScope,
    RoundNotice,
    Snapshot,
    sending_word,
)
from databroker_shield.deadlines import GRACE
from databroker_shield.metrics import LetterCounts, LetterFacts, Readings
from databroker_shield.outcomes import FINAL, HUMAN
from databroker_shield.requests import (
    LetterState,
    NothingToDraft,
    OutcomeState,
    RequestStatus,
    applicable_brokers,
)
from databroker_shield.sending import DAY
from databroker_shield.store import load_current, transaction, utc_iso


def read_snapshot(
    conn: sqlite3.Connection,
    *,
    mailbox_address: str | None,
    last_cycle: CycleOutcome | None,
    now: datetime,
    sending_configured: bool,
    login_refused: bool,
) -> Snapshot:
    """Every person with its regions, applicable brokers and request counts, and the work mailbox.

    ``sending_configured`` tells whether the app has SMTP settings, ``login_refused``
    whether a mail server refused the login since the app started.
    """
    with transaction(conn):
        persons = people.list_persons(conn)
        records = load_current(conn)
        keys = dict(conn.execute("SELECT id, ha_key FROM person"))
        statuses = {
            (person_id, RequestStatus(status)): count
            for person_id, status, count in conn.execute(
                "SELECT person_id, status, count(*) FROM request GROUP BY 1, 2"
            )
        }
        attention = approval.attention_counts(conn)
        work_brokers = (
            None if mailbox_address is None else len(_work_mailbox_brokers(conn, mailbox_address))
        )
        paused = approval.active_pause(conn, now) is not None
        (sent_24h,) = conn.execute(
            "SELECT count(*) FROM send_log WHERE sent_at > ?", (utc_iso(now - DAY),)
        ).fetchone()
        found = _readings(conn, now)
    return Snapshot(
        persons=tuple(
            PersonFacts(
                ha_key=keys[person.id],
                name=person.display_name,
                regions=len(person.regions),
                applicable=_count(applicable_brokers(person.regions, records, now)),
                drafts=statuses.get((person.id, RequestStatus.DRAFT), 0),
                approved=statuses.get((person.id, RequestStatus.APPROVED), 0),
                sent=statuses.get((person.id, RequestStatus.SENT), 0),
                needs_attention=attention.get(person.id, 0),
                letters=found.persons.get(person.id, LetterCounts()),
            )
            for person in persons
        ),
        work_mailbox_brokers=work_brokers,
        last_cycle=last_cycle,
        sending=sending_word(configured=sending_configured, blocked=login_refused, paused=paused),
        sent_24h=sent_24h,
        metrics=found.values,
    )


def read_metrics(conn: sqlite3.Connection, now: datetime) -> Readings:
    """Every metric's value at ``now`` and each person's letter counts, in one transaction."""
    with transaction(conn):
        return _readings(conn, now)


def _readings(conn: sqlite3.Connection, now: datetime) -> Readings:
    totals = dict(conn.execute("SELECT name, value FROM metric_total"))
    return metrics.readings(_letter_facts(conn), totals, now)


_HANDED_OVER = (LetterState.SENT.value, LetterState.UNKNOWN.value)
"""Letters still out with their broker; one the owner queued again waits for nothing."""
_HUMAN = tuple(sorted(HUMAN))
"""Replies a person wrote, as the outcome fold counts them (``outcomes.HUMAN``)."""


def _letter_facts(conn: sqlite3.Connection) -> list[LetterFacts]:
    rows = conn.execute(
        "SELECT l.person_id, o.state, o.deadline_at, coalesce(l.sent_at, l.created_at),"
        " (SELECT min(r.received_at) FROM reply r WHERE r.letter_id = l.id"
        f"  AND r.class IN ({', '.join('?' * len(_HUMAN))}))"
        " FROM outcome o JOIN letter l ON l.id = o.letter_id"
        " WHERE l.state IN (?, ?) ORDER BY l.id",
        [*(reply_class.value for reply_class in _HUMAN), *_HANDED_OVER],
    )
    facts = []
    for person_id, state, deadline_at, handed_over_at, answered_at in rows:
        outcome = OutcomeState(state)
        deadline = datetime.fromisoformat(deadline_at)
        facts.append(
            LetterFacts(
                person_id=person_id,
                state=outcome,
                deadline_at=deadline,
                overdue_from=None if outcome in FINAL else deadline + GRACE,
                handed_over_at=datetime.fromisoformat(handed_over_at),
                answered_at=None if answered_at is None else datetime.fromisoformat(answered_at),
            )
        )
    return facts


def next_clock_change(conn: sqlite3.Connection, now: datetime) -> datetime | None:
    """When the sending state, ``sent_24h`` or a metric next changes with the clock alone.

    That is when the pause ends, the oldest mail of the last 24 hours leaves the
    window, or a letter's deadline or grace day ends; None when none will happen.
    """
    pause = approval.active_pause(conn, now)
    (oldest,) = conn.execute(
        "SELECT min(sent_at) FROM send_log WHERE sent_at > ?", (utc_iso(now - DAY),)
    ).fetchone()
    times = [] if pause is None else [pause.until]
    if oldest is not None:
        times.append(datetime.fromisoformat(oldest) + DAY)
    deadline = metrics.next_change(_letter_facts(conn), now)
    if deadline is not None:
        times.append(deadline)
    return min(times, default=None)


def _count(brokers: tuple[Entry, ...] | NothingToDraft) -> int:
    return 0 if isinstance(brokers, NothingToDraft) else len(brokers)


def _work_mailbox_brokers(conn: sqlite3.Connection, mailbox_address: str | None) -> list[str]:
    """The brokers with evidence for the work mailbox address, in key order; listed or not."""
    rows = conn.execute(
        "SELECT DISTINCT broker_key FROM evidence WHERE mailbox = ? ORDER BY 1", (mailbox_address,)
    )
    return [broker_key for (broker_key,) in rows]


def pending_notices(
    conn: sqlite3.Connection, *, mailbox_address: str | None
) -> tuple[Pending, ...]:
    """Per scope, the brokers with evidence never notified for it; then the waiting rounds.

    The work mailbox comes first, then persons in creation order; brokers in key order.
    The waiting rounds follow, by person in creation order and then by round.
    """
    with transaction(conn):
        notified = {
            broker_key
            for (broker_key,) in conn.execute(
                "SELECT broker_key FROM notified_broker WHERE person_id IS NULL"
            )
        }
        work = [key for key in _work_mailbox_brokers(conn, mailbox_address) if key not in notified]
        rows = conn.execute(
            "SELECT DISTINCT p.id, p.ha_key, p.display_name, e.broker_key"
            " FROM person p JOIN identity i ON i.person_id = p.id"
            " JOIN evidence e ON e.mailbox = i.normalized"
            # Only an email address can be confirmed; identity's CHECK enforces that.
            " WHERE i.verified_at IS NOT NULL AND e.mailbox IS NOT ?"
            " AND NOT EXISTS (SELECT 1 FROM notified_broker n"
            " WHERE n.person_id = p.id AND n.broker_key = e.broker_key)"
            " ORDER BY p.id, e.broker_key",
            (mailbox_address,),
        ).fetchall()
        waiting = conn.execute(
            "SELECT p.ha_key, p.display_name, r.round, r.id FROM request r"
            " JOIN person p ON p.id = r.person_id"
            " WHERE r.status = 'draft' AND r.round > 1 AND r.notified_at IS NULL"
            " ORDER BY p.id, r.round, r.id"
        ).fetchall()
    notices: list[Pending] = [Notices(scope=WORK_MAILBOX, broker_keys=tuple(work))] if work else []
    by_person: dict[int, tuple[PersonScope, list[str]]] = {}
    for person_id, ha_key, name, broker_key in rows:
        scope = PersonScope(ha_key=ha_key, name=name)
        by_person.setdefault(person_id, (scope, []))[1].append(broker_key)
    notices += [Notices(scope=scope, broker_keys=tuple(keys)) for scope, keys in by_person.values()]
    rounds: dict[tuple[str, int], tuple[PersonScope, list[int]]] = {}
    for ha_key, name, round, request_id in waiting:
        scope = PersonScope(ha_key=ha_key, name=name)
        rounds.setdefault((ha_key, round), (scope, []))[1].append(request_id)
    notices += [RoundNotice(scope=scope, request_ids=tuple(ids)) for scope, ids in rounds.values()]
    return tuple(notices)


def record_sent(conn: sqlite3.Connection, sent: Digest, *, now: datetime) -> None:
    """Mark every broker and waiting round of a sent digest as notified, in one transaction.

    Recording again changes nothing. A person deleted since the digest was read
    is skipped, so the rest is still recorded.
    """
    notified_at = utc_iso(now)
    with transaction(conn):
        for notices in sent.notices:
            if isinstance(notices, RoundNotice):
                conn.executemany(
                    "UPDATE request SET notified_at = ? WHERE id = ? AND notified_at IS NULL",
                    [(notified_at, request_id) for request_id in notices.request_ids],
                )
                continue
            for broker_key in notices.broker_keys:
                _record(conn, notices, broker_key, notified_at)


def _record(conn: sqlite3.Connection, notices: Notices, broker_key: str, notified_at: str) -> None:
    match notices.scope:
        case PersonScope(ha_key=ha_key):
            conn.execute(
                "INSERT INTO notified_broker (person_id, broker_key, notified_at)"
                " SELECT id, ?, ? FROM person WHERE ha_key = ? ON CONFLICT DO NOTHING",
                (broker_key, notified_at, ha_key),
            )
        case _:
            conn.execute(
                "INSERT INTO notified_broker (person_id, broker_key, notified_at)"
                " VALUES (NULL, ?, ?) ON CONFLICT DO NOTHING",
                (broker_key, notified_at),
            )
