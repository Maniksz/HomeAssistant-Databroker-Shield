"""The read-only inbox scan: evidence from broker mail, and the replies to the app's letters.

Every scan reads the ``From`` of all mail of the main and the junk folder against
the current broker list, in batches. Each batch's evidence is saved in its own
transaction, with no IMAP traffic inside it, so an interrupted scan keeps every
finished batch, and the merge makes a rerun converge.

A broker's mail that arrived at or after the first letter to that broker is a
reply, never evidence (R19). Replies are read instead as candidates of the open
letters: every letter handed over whose outcome is not yet a success. Before
reading, the scan gives each handed-over letter without an outcome a waiting
one, so letters from before outcomes existed are read too. A candidate is a mail
the server finds by one of the app's Message-IDs or references, and, in the main
folder only, a mail whose sender points to the one broker with exactly one
unanswered letter (R5). The app's own mails are never candidates (R2).

A candidate is read in two steps (KTD2). Its headers and structure come first;
a mail already in the reply ledger stops there. It then belongs to a letter by
threading, by reference (a superseded letter's reference belongs to the letter
that took over its requests), by the Message-ID a bounce returns, or by the
sender-only rule, in that order. Only a mail that belongs to a letter has a
capped piece of its text fetched, and a bounce only its status and returned
headers. Text and subject live in memory only: the ledger keeps the SHA-256 of
the Message-ID, the letter, the class, the folder role and the arrival time
(R4). A candidate that cannot be read never stops the scan: it is answered when
it belongs to a letter and skipped otherwise.

Each reply is stored with its letter's new outcome and metric counters in one
short transaction, with no IMAP traffic inside it. The ledger row is written
first and the outcome folded only when it was new, so reading the same mail
again, in another folder or after a crash, changes nothing (R6). A reply to a
letter whose delivery was unknown proves it went out: the letter becomes sent
and its requests too, so the next round can follow (KTD12).
"""

import dataclasses
import hashlib
import itertools
import json
import re
import sqlite3
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime

from databroker_shield import evidence, letters, metrics, outcomes, replies
from databroker_shield.evidence import Evidence, GradedEvidence, Observation, Outcome, RowKey
from databroker_shield.imap_client import Factory, Mailbox, open_mailbox, tls_connection
from databroker_shield.imap_wire import (
    CandidateParseError,
    DsnParts,
    Fetched,
    Folder,
    Head,
    Part,
    candidate_searches,
    choose_folders,
    dsn_parts,
    parse_dsn,
    parse_head,
    read_text,
    text_part,
)
from databroker_shield.matching import DomainIndex, FolderRole, Match, build_index
from databroker_shield.metrics import Counter
from databroker_shield.requests import FollowupKind, LetterState, OutcomeState, ReplyClass
from databroker_shield.settings import MailboxSettings
from databroker_shield.store import load_current, transaction, utc_iso
from databroker_shield.sync import EntryRole, StoredRecord, classify_entries
from databroker_shield.upstream import RecordKey

BATCH_SIZE = 500
NO_BROKERS = "no brokers known yet; run sync first"


class NoBrokersError(LookupError):
    """No sync has stored a broker yet, so there is nothing to match mail against."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class RoleCounts:
    read: int
    """Mails whose sender was read, skipped ones included."""
    matched: int
    """Mails that gave evidence for at least one broker."""
    skipped: int
    """Mails whose sender could not be read, and candidates that could not be read or
    ledgered and belong to no letter."""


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


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _Target:
    """The letter a mail belongs to, and the follow-up it threads to or a bounce names."""

    letter_id: int
    followup_id: int | None = None
    followup_kind: FollowupKind | None = None


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _Unanswered:
    """A letter with an outcome that is not final, as the sender-only rule reads it."""

    id: int
    created_at: datetime


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _Book:
    """The app's own mail, against which replies are found and attributed."""

    by_id: Mapping[str, _Target]
    """Message-IDs of open letters, their follow-ups and their superseded predecessors."""
    by_reference: Mapping[str, int]
    """References of open letters and their superseded predecessors, to the open letter."""
    own_ids: frozenset[str]
    """Every Message-ID the app ever used."""
    all_references: frozenset[str]
    """Every reference the app ever used."""
    work_addresses: frozenset[str]
    """Lowercased addresses the app sends from."""
    unanswered: Mapping[str, tuple[_Unanswered, ...]]
    """Broker key -> its letters with an outcome that is not final."""
    message_ids: tuple[str, ...]
    """The searchable values of ``by_id``."""
    references: tuple[str, ...]
    """The searchable values of ``by_reference``."""
    since: datetime | None
    """The creation of the oldest letter searched for; ``None`` searches nothing."""

    def sender_letter(self, found: Iterable[Match], received: datetime) -> int | None:
        """The letter a mail from these brokers belongs to by sender alone (R5), if any."""
        candidates = {
            letter for match in found for letter in self.unanswered.get(match.broker_key, ())
        }
        if len(candidates) != 1:
            return None
        (letter,) = candidates
        return letter.id if received >= letter.created_at else None

    def attribute(self, head: Head) -> _Target | None:
        """The letter a mail belongs to by threading, then by the reference in its subject."""
        for message_id in _thread(head):
            if message_id in self.by_id:
                return self.by_id[message_id]
        for reference in _references(head):
            if reference in self.by_reference:
                return _Target(letter_id=self.by_reference[reference])
        return None

    def refers(self, head: Head) -> bool:
        """Whether a mail threads to or quotes any of the app's letters, open or not."""
        return any(message_id in self.own_ids for message_id in _thread(head)) or any(
            reference in self.all_references for reference in _references(head)
        )

    def own(self, head: Head) -> bool:
        sender = head.sender
        return (sender is not None and sender.address in self.work_addresses) or (
            head.message_id in self.own_ids
        )


def _thread(head: Head) -> tuple[str, ...]:
    """The Message-IDs a mail replies to, the direct parent first."""
    return (*head.in_reply_to, *reversed(head.references))


def _references(head: Head) -> list[str]:
    return _REFERENCE.findall(head.subject.upper())


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _Candidate:
    head: Head
    readable: bool
    """Whether the structure could be read; without it no part is fetched."""
    searched: bool
    """Found by the server-side search, not only by its sender."""
    sender_letter: int | None
    """The letter the sender-only rule gives it, before the bulk check."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _Found:
    """A reply ready to be stored; no subject, text or sender."""

    id_sha: str
    target: _Target
    reply_class: ReplyClass
    received: datetime
    role: FolderRole


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _Context:
    """What every folder of one scan reads against."""

    index: DomainIndex
    first_letters: Mapping[str, datetime]
    mailbox_address: str
    book: _Book
    records: Mapping[RecordKey, StoredRecord]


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
    _backfill(conn, records)
    settings = load_settings()
    context = _Context(
        index=build_index(records),
        first_letters=_first_letters(conn),
        mailbox_address=settings.address,
        book=_book(conn, settings.address),
        records=records,
    )
    changed: dict[RowKey, tuple[Evidence, Outcome]] = {}
    counts = {}
    with open_mailbox(settings, factory) as mailbox:
        for role, folder in choose_folders(mailbox.folders()).items():
            counts[role] = _scan_folder(conn, mailbox, folder, role, context, changed)
    rows = [row for row, _ in changed.values()]
    found = [outcome for _, outcome in changed.values()]
    graded = evidence.grade(rows, records)
    return ScanResult(
        counts=counts,
        rows=tuple(
            Reported(graded=item, outcome=outcome)
            for item, outcome in zip(graded, found, strict=True)
        ),
    )


def _scan_folder(
    conn: sqlite3.Connection,
    mailbox: Mailbox,
    folder: Folder,
    role: FolderRole,
    context: _Context,
    changed: dict[RowKey, tuple[Evidence, Outcome]],
) -> RoleCounts:
    read = matched = skipped = 0
    by_sender: dict[int, int] = {}
    own: set[int] = set()
    for uids in itertools.batched(mailbox.uids(folder), BATCH_SIZE, strict=False):
        batch = mailbox.fetch(uids)
        observations = []
        for mail in batch.mails:
            found = context.index.match(mail.sender)
            first_letters = context.first_letters
            matches = [
                match
                for match in found
                if match.broker_key not in first_letters
                or mail.received < first_letters[match.broker_key]
            ]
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
            # The sender-only rule reads the main folder only (R5).
            letter_id = context.book.sender_letter(found, mail.received)
            if role is FolderRole.MAIN and letter_id is not None:
                by_sender[mail.uid] = letter_id
            if mail.sender.address in context.book.work_addresses:
                own.add(mail.uid)
        if observations:
            with transaction(conn):
                merged = evidence.merge(conn, context.mailbox_address, observations)
            _remember(changed, merged)
        read += len(batch.mails) + batch.skipped
        skipped += batch.skipped
    skipped += _read_replies(conn, mailbox, role, context, by_sender, frozenset(own))
    return RoleCounts(read=read, matched=matched, skipped=skipped)


def _first_letters(conn: sqlite3.Connection) -> dict[str, datetime]:
    """When each broker ever written to got its first letter."""
    rows = conn.execute("SELECT broker_key, first_sent_at FROM contacted_broker")
    return {broker_key: datetime.fromisoformat(sent) for broker_key, sent in rows}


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


# Outcomes and the book of open letters ----------------------------------------

_HANDED_OVER = f"('{LetterState.SENT.value}', '{LetterState.UNKNOWN.value}')"
_SUCCESS = ", ".join(f"'{state.value}'" for state in sorted(outcomes.SUCCESS))
_FOLLOWUP_OUT = "('sending', 'sent', 'unknown')"
"""Follow-up states that may have reached the broker."""
_REFERENCE = re.compile(r"DBS-([A-Z0-9]+)")
_BULK = frozenset({"bulk", "list"})
_SEARCH_PROBE = datetime(2000, 1, 1, tzinfo=UTC)


def _backfill(conn: sqlite3.Connection, records: Mapping[RecordKey, StoredRecord]) -> None:
    """Give every handed-over letter without an outcome a waiting one with its deadline."""
    with transaction(conn):
        rows = conn.execute(
            "SELECT id, laws, created_at, sent_at FROM letter l"
            f" WHERE state IN {_HANDED_OVER}"
            " AND NOT EXISTS (SELECT 1 FROM outcome o WHERE o.letter_id = l.id)"
        ).fetchall()
        conn.executemany(
            "INSERT INTO outcome (letter_id, state, deadline_at) VALUES (?, ?, ?)",
            [
                (
                    letter_id,
                    OutcomeState.WAITING.value,
                    utc_iso(_terms(records, laws, sent_at or created_at).deadline),
                )
                for letter_id, laws, created_at, sent_at in rows
            ],
        )


def _terms(records: Mapping[RecordKey, StoredRecord], laws: str, start: str) -> outcomes.Terms:
    parts = [letters.law_part(records, key) for key in json.loads(laws)]
    return outcomes.terms(parts, datetime.fromisoformat(start))


def _book(conn: sqlite3.Connection, mailbox_address: str) -> _Book:
    open_rows = conn.execute(
        "SELECT l.id, l.broker_key, l.reference, l.message_id, l.created_at, o.state"
        " FROM letter l JOIN outcome o ON o.letter_id = l.id"
        f" WHERE l.state IN {_HANDED_OVER} AND o.state NOT IN ({_SUCCESS})"
    ).fetchall()
    by_id: dict[str, _Target] = {}
    by_reference: dict[str, int] = {}
    unanswered: dict[str, list[_Unanswered]] = {}
    created: dict[int, datetime] = {}
    for letter_id, broker_key, reference, message_id, created_at, state in open_rows:
        by_id[message_id] = _Target(letter_id=letter_id)
        by_reference[reference] = letter_id
        created[letter_id] = datetime.fromisoformat(created_at)
        if state not in outcomes.FINAL:
            unanswered.setdefault(broker_key, []).append(
                _Unanswered(id=letter_id, created_at=created[letter_id])
            )
    for followup_id, letter_id, kind, message_id in conn.execute(
        f"SELECT id, letter_id, kind, message_id FROM followup WHERE state IN {_FOLLOWUP_OUT}"
    ):
        if letter_id in created:
            by_id[message_id] = _Target(
                letter_id=letter_id, followup_id=followup_id, followup_kind=FollowupKind(kind)
            )
    oldest = list(created.values())
    for successor, reference, message_id, created_at in _superseded(conn):
        if successor in created:
            by_id[message_id] = _Target(letter_id=successor)
            by_reference[reference] = successor
            oldest.append(datetime.fromisoformat(created_at))
    own = conn.execute("SELECT message_id FROM letter UNION SELECT message_id FROM followup")
    references = conn.execute("SELECT reference FROM letter")
    senders = conn.execute("SELECT DISTINCT sender FROM letter")
    return _Book(
        by_id=by_id,
        by_reference=by_reference,
        own_ids=frozenset(message_id for (message_id,) in own),
        all_references=frozenset(reference for (reference,) in references),
        work_addresses=frozenset({mailbox_address.lower(), *(s.lower() for (s,) in senders)}),
        unanswered={key: tuple(rows) for key, rows in unanswered.items()},
        message_ids=tuple(v for v in by_id if _searchable(message_ids=[v], references=[])),
        references=tuple(v for v in by_reference if _searchable(message_ids=[], references=[v])),
        since=min(oldest, default=None),
    )


def _superseded(conn: sqlite3.Connection) -> list[tuple[int | None, str, str, str]]:
    """Each superseded letter with the next letter of its person to its broker.

    Superseding unlinks a letter's requests, so the letter that took them over is
    the next one written to the same broker for the same person.
    """
    return conn.execute(
        "SELECT (SELECT n.id FROM letter n WHERE n.person_id = s.person_id"
        " AND n.broker_key = s.broker_key AND n.id > s.id"
        f" AND n.state <> '{LetterState.SUPERSEDED.value}' ORDER BY n.id LIMIT 1),"
        " s.reference, s.message_id, s.created_at"
        f" FROM letter s WHERE s.state = '{LetterState.SUPERSEDED.value}'"
    ).fetchall()


def _searchable(*, message_ids: Sequence[str], references: Sequence[str]) -> bool:
    """Whether a stored value has the app's own format, so a search may carry it."""
    try:
        candidate_searches(message_ids=message_ids, references=references, since=_SEARCH_PROBE)
    except ValueError:
        return False
    return True


# Reading replies --------------------------------------------------------------


def _read_replies(
    conn: sqlite3.Connection,
    mailbox: Mailbox,
    role: FolderRole,
    context: _Context,
    by_sender: Mapping[int, int],
    own: frozenset[int],
) -> int:
    """Find, read and store the folder's replies; returns how many candidates were skipped.

    ``own`` are the UIDs of mail sent from the work address, never a candidate (R2).
    """
    book = context.book
    searched: frozenset[int] = frozenset()
    if book.since is not None and (book.message_ids or book.references):
        searched = (
            frozenset(
                mailbox.candidates(
                    message_ids=book.message_ids, references=book.references, since=book.since
                )
            )
            - own
        )
    skipped = 0
    for uids in itertools.batched(sorted(searched | by_sender.keys()), BATCH_SIZE, strict=False):
        candidates, unread = _heads(conn, mailbox, uids, searched, by_sender, book)
        found, unattributed = _replies(mailbox, candidates, role, book)
        skipped += unread + unattributed
        # Within one batch the replies fold in arrival order.
        for reply in sorted(found, key=lambda reply: reply.received):
            _store(conn, reply, context.records)
    return skipped


def _heads(
    conn: sqlite3.Connection,
    mailbox: Mailbox,
    uids: Sequence[int],
    searched: frozenset[int],
    by_sender: Mapping[int, int],
    book: _Book,
) -> tuple[list[_Candidate], int]:
    """Step 1: the candidates not yet ledgered, and how many could not be read or ledgered.

    A mail without a Message-ID has no ledger key: the folder's UIDVALIDITY is not
    known here, so it is skipped rather than read again and again.
    """
    fetched = {item.uid: item for item in mailbox.heads(uids)}
    candidates = []
    unread = 0
    for uid in uids:
        read = _head(fetched.get(uid))
        if read is not None and book.own(read[0]):
            continue
        if read is None or read[0].message_id is None:
            unread += 1
            continue
        head, readable = read
        candidates.append(
            _Candidate(
                head=head,
                readable=readable,
                searched=uid in searched,
                sender_letter=by_sender.get(uid),
            )
        )
    ledgered = _ledgered(conn, [_id_sha(c.head) for c in candidates])
    return [c for c in candidates if _id_sha(c.head) not in ledgered], unread


def _head(fetched: Fetched | None) -> tuple[Head, bool] | None:
    """The head and whether its structure could be read, or ``None`` when its headers cannot."""
    if fetched is None:
        return None
    try:
        return parse_head(fetched), True
    except CandidateParseError:
        pass
    # Attribution needs only the headers; read them once more with a plain structure.
    items = {**fetched.items, "BODYSTRUCTURE": _PLAIN_STRUCTURE}
    try:
        return parse_head(Fetched(uid=fetched.uid, items=items)), False
    except CandidateParseError:
        return None


_PLAIN_STRUCTURE = (b"TEXT", b"PLAIN", None, None, None, b"7BIT", b"0")
"""A stand-in ``BODYSTRUCTURE`` for a mail whose own one cannot be read."""


def _ledgered(conn: sqlite3.Connection, id_shas: Sequence[str]) -> frozenset[str]:
    rows = conn.execute(
        "SELECT id_sha FROM reply WHERE id_sha IN (SELECT value FROM json_each(?))",
        (json.dumps(id_shas),),
    )
    return frozenset(id_sha for (id_sha,) in rows)


def _id_sha(head: Head) -> str:
    return hashlib.sha256(str(head.message_id).encode()).hexdigest()


def _replies(
    mailbox: Mailbox, candidates: Sequence[_Candidate], role: FolderRole, book: _Book
) -> tuple[list[_Found], int]:
    """Step 2 and the classes: the replies found, and how many unreadable ones belong nowhere."""
    reports = {
        c.head.uid: parts
        for c in candidates
        if c.readable and c.searched and (parts := dsn_parts(c.head.structure)) is not None
    }
    report_items = _sections(mailbox, {uid: parts.sections for uid, parts in reports.items()})
    found: list[_Found] = []
    texts: list[tuple[_Candidate, _Target]] = []
    unattributed = 0
    for candidate in candidates:
        uid = candidate.head.uid
        if uid in reports:
            reply, unread = _report(candidate, reports[uid], report_items.get(uid), role, book)
            found += reply
            unattributed += unread
        elif (target := _target(candidate, book)) is not None:
            texts.append((candidate, target))
        else:
            unattributed += not candidate.readable
    parts = {
        c.head.uid: part for c, _ in texts if c.readable and (part := text_part(c.head.structure))
    }
    text_items = _sections(mailbox, {uid: (part.section,) for uid, part in parts.items()})
    for candidate, target in texts:
        uid = candidate.head.uid
        reply_class = _text_class(candidate, parts.get(uid), text_items.get(uid))
        found.append(_found(candidate, target, reply_class, role))
    return found, unattributed


def _target(candidate: _Candidate, book: _Book) -> _Target | None:
    """Threading, then reference, then the sender-only rule of R5.

    The sender alone counts only for mail that is not bulk and refers to no letter
    at all: a mail about a letter that is no longer open belongs to that letter.
    """
    head = candidate.head
    target = book.attribute(head)
    if target is not None:
        return target
    if candidate.sender_letter is None or _bulk(head) or book.refers(head):
        return None
    return _Target(letter_id=candidate.sender_letter)


def _report(
    candidate: _Candidate,
    parts: DsnParts,
    fetched: Fetched | None,
    role: FolderRole,
    book: _Book,
) -> tuple[list[_Found], int]:
    """A delivery-status report: its returned Message-ID names the mail that bounced."""
    head = candidate.head
    try:
        if fetched is None:
            raise CandidateParseError("missing answer")
        report = parse_dsn(fetched, parts)
    except CandidateParseError:
        target = book.attribute(head)
        if target is None:
            return [], 1
        return [_found(candidate, target, ReplyClass.ANSWERED, role)], 0
    returned = report.returned_message_id
    target = book.by_id.get(returned) if returned is not None else None
    target = target or book.attribute(head)
    reply_class = next(
        (
            reply_class
            for dsn in report.recipients
            if (reply_class := _classify(head, dsn=dsn, text="")) is not None
        ),
        None,
    )
    if target is None or reply_class is None:
        return [], 0
    return [_found(candidate, target, reply_class, role)], 0


def _text_class(candidate: _Candidate, part: Part | None, fetched: Fetched | None) -> ReplyClass:
    """The class of a reply from its capped text; an unreadable one is answered."""
    if not candidate.readable:
        return ReplyClass.ANSWERED
    if part is None:
        text = ""
    elif fetched is None:
        return ReplyClass.ANSWERED
    else:
        try:
            text = read_text(fetched, part)
        except CandidateParseError:
            return ReplyClass.ANSWERED
    # Only a report yields no class, and a report never comes here.
    return _classify(candidate.head, dsn=None, text=text) or ReplyClass.ANSWERED


def _classify(head: Head, *, dsn: replies.Dsn | None, text: str) -> ReplyClass | None:
    """The reply's class; a demand in automated or bulk mail is only an answer.

    A demand is the one class that makes the app write back (the rebuttal), and
    nothing answers automated or bulk mail (R14). The ledger keeps no such flag, so
    the cap happens here, before the class is stored for good.
    """
    bulk = _bulk(head)
    reply = replies.Reply(auto_submitted=head.auto_submitted, bulk=bulk, dsn=dsn, text=text)
    reply_class = replies.classify(reply, templates=letters.TEMPLATE_SENTENCES)
    if reply_class is ReplyClass.DEMAND and (bulk or _automated(head)):
        return ReplyClass.ANSWERED
    return reply_class


def _automated(head: Head) -> bool:
    """Whether ``Auto-Submitted`` marks the mail as sent by a machine, whatever its kind."""
    token = (head.auto_submitted or "no").partition(";")[0].strip().lower()
    return token != "no"


def _bulk(head: Head) -> bool:
    precedence = (head.precedence or "").strip().lower()
    return head.list_unsubscribe or precedence in _BULK


def _found(
    candidate: _Candidate, target: _Target, reply_class: ReplyClass, role: FolderRole
) -> _Found:
    return _Found(
        id_sha=_id_sha(candidate.head),
        target=target,
        reply_class=reply_class,
        received=candidate.head.received,
        role=role,
    )


def _sections(mailbox: Mailbox, wanted: Mapping[int, tuple[str, ...]]) -> dict[int, Fetched]:
    """Fetch each UID's sections, one command per set of sections; a missing UID is absent."""
    groups: dict[tuple[str, ...], list[int]] = {}
    for uid, sections in wanted.items():
        groups.setdefault(sections, []).append(uid)
    return {
        item.uid: item
        for sections, uids in groups.items()
        for item in mailbox.sections(uids, sections)
    }


# Storing a reply --------------------------------------------------------------

_COUNTED = ", ".join(f"o.{counter.flag}" for counter in Counter)
_UPDATE_COUNTED = ", ".join(f"{counter.flag} = ?" for counter in Counter)


def _store(
    conn: sqlite3.Connection, found: _Found, records: Mapping[RecordKey, StoredRecord]
) -> None:
    """Ledger one reply and fold it into its letter's outcome, in one transaction."""
    letter_id = found.target.letter_id
    with transaction(conn):
        row = conn.execute(
            "SELECT l.state, l.laws, l.created_at, l.sent_at, o.state, o.deadline_at,"
            f" o.extended, o.rebutted_at, o.reminded_at, {_COUNTED},"
            " EXISTS (SELECT 1 FROM followup f WHERE f.letter_id = l.id"
            f" AND f.kind = '{FollowupKind.RESEND.value}' AND f.state IN {_FOLLOWUP_OUT})"
            " FROM letter l JOIN outcome o ON o.letter_id = l.id WHERE l.id = ?",
            (letter_id,),
        ).fetchone()
        if row is None:
            return  # the person was deleted during the scan
        inserted = conn.execute(
            "INSERT INTO reply (id_sha, letter_id, followup_id, class, folder_role, received_at)"
            " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
            (
                found.id_sha,
                letter_id,
                found.target.followup_id,
                found.reply_class.value,
                found.role.value,
                utc_iso(found.received),
            ),
        ).rowcount
        if not inserted:
            return
        letter_state, laws, created_at, sent_at, *stored = row
        standing = _standing(stored)
        answer = outcomes.Answer(
            at=found.received, reply_class=found.reply_class, followup=found.target.followup_kind
        )
        terms = _terms(records, laws, sent_at or created_at)
        folded = outcomes.fold(standing, [answer], terms=terms)
        _write_outcome(conn, letter_id, folded)
        for counter in sorted(folded.counted - standing.counted):
            metrics.bump(conn, counter)
        if letter_state == LetterState.UNKNOWN:
            _settle(conn, letter_id, created_at)


def _standing(stored: Sequence) -> outcomes.Standing:
    state, deadline_at, extended, rebutted_at, reminded_at, *flags, resent = stored
    return outcomes.Standing(
        state=OutcomeState(state),
        deadline_at=datetime.fromisoformat(deadline_at),
        extended=bool(extended),
        rebutted_at=_time(rebutted_at),
        reminded_at=_time(reminded_at),
        resent=bool(resent),
        counted=frozenset(counter for counter, flag in zip(Counter, flags, strict=True) if flag),
    )


def _time(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


def _write_outcome(conn: sqlite3.Connection, letter_id: int, standing: outcomes.Standing) -> None:
    conn.execute(
        "UPDATE outcome SET state = ?, deadline_at = ?, extended = ?, rebutted_at = ?,"
        f" reminded_at = ?, {_UPDATE_COUNTED} WHERE letter_id = ?",
        (
            standing.state.value,
            utc_iso(standing.deadline_at),
            int(standing.extended),
            None if standing.rebutted_at is None else utc_iso(standing.rebutted_at),
            None if standing.reminded_at is None else utc_iso(standing.reminded_at),
            *(int(counter in standing.counted) for counter in Counter),
            letter_id,
        ),
    )


def _settle(conn: sqlite3.Connection, letter_id: int, created_at: str) -> None:
    """An unknown letter that got a reply went out at its creation, as the sender's Sent does."""
    conn.execute(
        "UPDATE letter SET state = ?, sent_at = ? WHERE id = ?",
        (LetterState.SENT.value, created_at, letter_id),
    )
    conn.execute("UPDATE request SET status = 'sent' WHERE letter_id = ?", (letter_id,))
