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
unanswered letter (R5). A mail that only the sender could attribute, while
several letters are open, belongs to the one letter that went to the sender's
address, else to the one whose broker its text names, as a privacy desk shared
by several brokers does. Otherwise it is noted in ``skipped_mail`` and never
attributed later, when one letter is left. The app's own mails are never
candidates (R2).

A candidate is read in two steps (KTD2). Its headers and structure come first;
a mail already in the reply ledger stops there. It then belongs to a letter by
threading, by reference (a superseded letter's reference belongs to the letter
that took over its requests), by the Message-ID a bounce returns, or by the
sender-only rule, in that order. Only a mail that belongs to a letter, or to one
of several by its sender, has a capped piece of its text fetched, and a bounce
only its status and returned headers. Text and subject live in memory only: the
ledger keeps the SHA-256 of the Message-ID, the letter, the class, the folder
role and the arrival time (R4). A candidate that cannot be read never stops the
scan: it is answered when it belongs to a letter and skipped otherwise.

Each reply is stored with its letter's new outcome and metric counters in one
short transaction, with no IMAP traffic inside it. The ledger row is written
first and the outcome folded only when it was new, so reading the same mail
again, in another folder or after a crash, changes nothing (R6). A reply to a
letter whose delivery was unknown proves it went out: the letter becomes sent
and its requests too, so the next round can follow (KTD12).
"""

import contextlib
import dataclasses
import hashlib
import itertools
import json
import re
import sqlite3
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime

from databroker_shield import evidence, followups, letters, outcomes, replies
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
from databroker_shield.requests import (
    HANDED_OVER,
    FollowupKind,
    LetterState,
    ReplyClass,
    sql_list,
)
from databroker_shield.settings import MailboxSettings
from databroker_shield.store import load_current, transaction, utc_iso
from databroker_shield.sync import EntryRole, StoredRecord, classify_entries
from databroker_shield.domains import website_hosts
from databroker_shield.upstream import RecordKey, RecordKind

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
    recipient: str = ""
    """The lowercased address the letter went to."""
    broker_name: str = ""
    """The broker's name, folded as ``_named`` compares it; empty when unknown."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Ambiguous:
    """A broker mail the sender alone cannot give to one letter."""

    letters: tuple[_Unanswered, ...]
    """The letters it may answer, all handed over before it arrived."""

    def named(self, text: str) -> int | None:
        """The one letter whose broker the mail names, as a shared privacy desk signs."""
        folded = f" {_folded(text)} "
        found = [
            letter.id
            for letter in self.letters
            if letter.broker_name and f" {letter.broker_name} " in folded
        ]
        return found[0] if len(found) == 1 else None


def _folded(text: str) -> str:
    """The words of ``text`` in lower case with single spaces, without punctuation."""
    return " ".join(re.findall(r"\w+", text.lower()))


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
    own_addresses: Mapping[int, frozenset[str]] = dataclasses.field(default_factory=dict)
    """Open letter -> lowercased addresses naming which redirects nothing: the letter's
    own, the work mailbox's, every person's."""
    hosts: Mapping[int, frozenset[str]] = dataclasses.field(default_factory=dict)
    """Open letter -> its broker's website hosts, the domains a redirect may go to."""

    def sender_letter(
        self, found: Iterable[Match], received: datetime, address: str
    ) -> int | Ambiguous | None:
        """The letter a mail from ``address`` of these brokers belongs to by sender alone (R5).

        With two or more such letters, the one that went to ``address`` gets the mail.
        Without exactly one, a mail that arrived after at least one letter is
        ambiguous: only its text can decide, and only in this scan. A later scan, once
        one letter is left, could otherwise give it to a letter it is not about.
        """
        candidates = {
            letter for match in found for letter in self.unanswered.get(match.broker_key, ())
        }
        if len(candidates) > 1:
            asked = sorted(
                (c for c in candidates if received >= c.created_at), key=lambda letter: letter.id
            )
            written_to = [c.id for c in asked if c.recipient == address.lower()]
            if len(written_to) == 1:
                return written_to[0]
            return Ambiguous(letters=tuple(asked)) if asked else None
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
    sender_letter: int | Ambiguous | None
    """The letter the sender-only rule gives it, before the bulk check."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _Found:
    """A reply ready to be stored; no subject, text or sender."""

    id_sha: str
    target: _Target
    reply_class: ReplyClass
    received: datetime
    role: FolderRole
    redirect_to: str | None = None
    """For a redirect: the one address named, when it lies on the broker's website domain."""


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
        book=_book(conn, settings.address, records),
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
    by_sender: dict[int, int | Ambiguous] = {}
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
            letter_id = context.book.sender_letter(found, mail.received, mail.sender.address)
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

_HANDED_OVER = sql_list(HANDED_OVER)
_SUCCESS = sql_list(outcomes.SUCCESS)
_REFERENCE = re.compile(r"DBS-([A-Z0-9]+)")
_BULK = frozenset({"bulk", "list"})
_SEARCH_PROBE = datetime(2000, 1, 1, tzinfo=UTC)


def _backfill(conn: sqlite3.Connection, records: Mapping[RecordKey, StoredRecord]) -> None:
    """Give every handed-over letter without an outcome a waiting one with its deadline."""
    with transaction(conn):
        rows = conn.execute(
            "SELECT id, laws, coalesce(sent_at, created_at) FROM letter l"
            f" WHERE state IN {_HANDED_OVER}"
            " AND NOT EXISTS (SELECT 1 FROM outcome o WHERE o.letter_id = l.id)"
        ).fetchall()
        for letter_id, laws, start in rows:
            followups.ensure_outcome(conn, letter_id, laws, start, records)


def _book(
    conn: sqlite3.Connection, mailbox_address: str, records: Mapping[RecordKey, StoredRecord]
) -> _Book:
    open_rows = conn.execute(
        "SELECT l.id, l.broker_key, l.reference, l.message_id, l.created_at, o.state,"
        " l.recipient, l.redirect_to"
        " FROM letter l JOIN outcome o ON o.letter_id = l.id"
        f" WHERE l.state IN {_HANDED_OVER} AND o.state NOT IN {_SUCCESS}"
    ).fetchall()
    by_id: dict[str, _Target] = {}
    by_reference: dict[str, int] = {}
    unanswered: dict[str, list[_Unanswered]] = {}
    created: dict[int, datetime] = {}
    senders_seen = [s for (s,) in conn.execute("SELECT DISTINCT sender FROM letter")]
    persons = conn.execute("SELECT normalized FROM identity WHERE kind = 'email'")
    shared = frozenset(
        address.lower() for address in (mailbox_address, *senders_seen, *(a for (a,) in persons))
    )
    own_addresses: dict[int, frozenset[str]] = {}
    hosts: dict[int, frozenset[str]] = {}
    for letter_id, broker_key, reference, message_id, created_at, state, *addresses in open_rows:
        own_addresses[letter_id] = shared | {a.lower() for a in addresses if a is not None}
        hosts[letter_id] = _broker_hosts(records, broker_key)
        by_id[message_id] = _Target(letter_id=letter_id)
        by_reference[reference] = letter_id
        created[letter_id] = datetime.fromisoformat(created_at)
        if state not in outcomes.FINAL:
            unanswered.setdefault(broker_key, []).append(
                _Unanswered(
                    id=letter_id,
                    created_at=created[letter_id],
                    recipient=addresses[0].lower(),
                    broker_name=_broker_name(records, broker_key),
                )
            )
    out = followups.FOLLOWUP_OUT
    for followup_id, letter_id, kind, message_id in conn.execute(
        f"SELECT id, letter_id, kind, message_id FROM followup WHERE state IN {out}"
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
    return _Book(
        by_id=by_id,
        by_reference=by_reference,
        own_ids=frozenset(message_id for (message_id,) in own),
        all_references=frozenset(reference for (reference,) in references),
        work_addresses=frozenset({mailbox_address.lower(), *(s.lower() for s in senders_seen)}),
        unanswered={key: tuple(rows) for key, rows in unanswered.items()},
        message_ids=tuple(v for v in by_id if _searchable(message_ids=[v], references=[])),
        references=tuple(v for v in by_reference if _searchable(message_ids=[], references=[v])),
        since=min(oldest, default=None),
        own_addresses=own_addresses,
        hosts=hosts,
    )


def _broker_hosts(records: Mapping[RecordKey, StoredRecord], broker_key: str) -> frozenset[str]:
    """The website hosts of the broker, read through an alias to its main entry."""
    record = records.get((RecordKind.BROKER, broker_key))
    if record is None:
        return frozenset()
    main = record.fields.get("same_as") or broker_key
    entry = records.get((RecordKind.BROKER, main))
    if entry is None or entry.removed:
        return frozenset()
    return website_hosts(entry.fields.get("website") or "")


def _broker_name(records: Mapping[RecordKey, StoredRecord], broker_key: str) -> str:
    record = records.get((RecordKind.BROKER, broker_key))
    return _folded(record.fields.get("name") or "") if record is not None else ""


def _on_hosts(address: str, hosts: frozenset[str]) -> bool:
    """Whether the address's domain is one of ``hosts`` or below one, at a dot."""
    domain = address.rpartition("@")[2]
    return any(domain == host or domain.endswith(f".{host}") for host in hosts)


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
    by_sender: Mapping[int, int | Ambiguous],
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
        found, unattributed, ambiguous = _replies(mailbox, candidates, role, book)
        skipped += unread + unattributed
        _skip(conn, ambiguous)
        # Within one batch the replies fold in arrival order.
        for reply in sorted(found, key=lambda reply: reply.received):
            _store(conn, reply, context.records)
    return skipped


def _heads(
    conn: sqlite3.Connection,
    mailbox: Mailbox,
    uids: Sequence[int],
    searched: frozenset[int],
    by_sender: Mapping[int, int | Ambiguous],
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
    """The mails already stored as replies, or once found ambiguous by sender alone."""
    rows = conn.execute(
        "SELECT id_sha FROM reply WHERE id_sha IN (SELECT value FROM json_each(?1))"
        " UNION SELECT id_sha FROM skipped_mail WHERE id_sha IN (SELECT value FROM json_each(?1))",
        (json.dumps(id_shas),),
    )
    return frozenset(id_sha for (id_sha,) in rows)


def _skip(conn: sqlite3.Connection, ambiguous: Sequence[_Candidate]) -> None:
    """Note ambiguous mail for good, with its arrival time; no subject, text or sender."""
    if not ambiguous:
        return
    with transaction(conn):
        conn.executemany(
            "INSERT INTO skipped_mail (id_sha, seen_at) VALUES (?, ?) ON CONFLICT DO NOTHING",
            [(_id_sha(c.head), utc_iso(c.head.received)) for c in ambiguous],
        )


def _id_sha(head: Head) -> str:
    return hashlib.sha256(str(head.message_id).encode()).hexdigest()


def _replies(
    mailbox: Mailbox, candidates: Sequence[_Candidate], role: FolderRole, book: _Book
) -> tuple[list[_Found], int, list[_Candidate]]:
    """Step 2 and the classes.

    Returns the replies found, how many unreadable ones belong nowhere, and the
    mails only the sender-only rule could have taken but for several open letters.
    Such a mail's text is read too: a privacy desk that answers for several brokers
    names the one it writes for.
    """
    reports = {
        c.head.uid: parts
        for c in candidates
        if c.readable and c.searched and (parts := dsn_parts(c.head.structure)) is not None
    }
    report_items = _sections(mailbox, {uid: parts.sections for uid, parts in reports.items()})
    found: list[_Found] = []
    texts: list[tuple[_Candidate, _Target | Ambiguous]] = []
    ambiguous: list[_Candidate] = []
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
        if isinstance(target, Ambiguous):
            named = target.named(_mail_text(candidate, parts.get(uid), text_items.get(uid)))
            if named is None:
                ambiguous.append(candidate)
                continue
            target = _Target(letter_id=named)
        letter = target.letter_id
        reply_class, allowed = _text_class(
            candidate,
            parts.get(uid),
            text_items.get(uid),
            book.own_addresses.get(letter, frozenset()),
            book.hosts.get(letter, frozenset()),
        )
        found.append(
            dataclasses.replace(_found(candidate, target, reply_class, role), redirect_to=allowed)
        )
    return found, unattributed, ambiguous


def _target(candidate: _Candidate, book: _Book) -> _Target | Ambiguous | None:
    """Threading, then reference, then the sender-only rule of R5.

    The sender alone counts only for mail that is not bulk and refers to no letter
    at all: a mail about a letter that is no longer open belongs to that letter.
    """
    head = candidate.head
    target = book.attribute(head)
    if target is not None:
        return target
    letter = candidate.sender_letter
    if letter is None or _bulk(head) or book.refers(head):
        return None
    return letter if isinstance(letter, Ambiguous) else _Target(letter_id=letter)


def _mail_text(candidate: _Candidate, part: Part | None, fetched: Fetched | None) -> str:
    """The subject and the capped text, for the name of a broker; never stored."""
    text = ""
    if part is not None and fetched is not None:
        with contextlib.suppress(CandidateParseError):
            text = read_text(fetched, part)
    return f"{candidate.head.subject}\n{text}"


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


def _text_class(
    candidate: _Candidate,
    part: Part | None,
    fetched: Fetched | None,
    excluded: frozenset[str],
    hosts: frozenset[str],
) -> tuple[ReplyClass, str | None]:
    """The class of a reply from its capped text, and for a redirect the address to write to.

    An unreadable reply is answered. ``excluded`` are the addresses the app already
    uses for the letter; naming one is no redirect. The address counts only when it
    is the one named and lies on ``hosts``, the broker's website hosts; otherwise a
    form demand beside it stays a demand, and anything else waits for the owner.
    """
    if not candidate.readable:
        return ReplyClass.ANSWERED, None
    if part is None:
        text = ""
    elif fetched is None:
        return ReplyClass.ANSWERED, None
    else:
        try:
            text = read_text(fetched, part)
        except CandidateParseError:
            return ReplyClass.ANSWERED, None
    # Only a report yields no class, and a report never comes here.
    reply_class = (
        _classify(candidate.head, dsn=None, text=text, excluded=excluded) or ReplyClass.ANSWERED
    )
    if reply_class is not ReplyClass.REDIRECT:
        return reply_class, None
    reply = replies.Reply(auto_submitted=None, bulk=False, dsn=None, text=text)
    templates = letters.TEMPLATE_SENTENCES
    address = replies.redirect_address(reply, templates=templates, excluded=excluded)
    if address is not None and _on_hosts(address, hosts):
        return reply_class, address
    if _without_redirect(candidate.head, text, excluded) is ReplyClass.DEMAND:
        return ReplyClass.DEMAND, None
    return reply_class, None


def _without_redirect(head: Head, text: str, excluded: frozenset[str]) -> ReplyClass:
    """The class a reply has without its redirect: a form demand beside it still counts."""
    return (
        _classify(head, dsn=None, text=text, excluded=excluded, redirects=False)
        or ReplyClass.ANSWERED
    )


def _classify(
    head: Head,
    *,
    dsn: replies.Dsn | None,
    text: str,
    excluded: frozenset[str] = frozenset(),
    redirects: bool = True,
) -> ReplyClass | None:
    """The reply's class; a demand or redirect in bulk mail is only an answer.

    A demand and a redirect are the classes that make the app write back (the
    rebuttal, the letter again), and nothing answers bulk mail (R14). A machine
    answer to the letter that sends the request to a form or another address does
    get its mail: brokers' mail systems send exactly that, marked ``auto-replied``
    or, by Outlook and Exchange, ``auto-generated``, and each kind going out once
    per letter keeps it from looping. The ledger keeps no bulk flag, so
    the cap happens here, before the class is stored for good.
    """
    bulk = _bulk(head)
    reply = replies.Reply(auto_submitted=head.auto_submitted, bulk=bulk, dsn=dsn, text=text)
    reply_class = replies.classify(
        reply, templates=letters.TEMPLATE_SENTENCES, excluded=excluded, redirects=redirects
    )
    if reply_class in _WRITES_BACK and bulk:
        return ReplyClass.ANSWERED
    return reply_class


_WRITES_BACK = frozenset({ReplyClass.DEMAND, ReplyClass.REDIRECT})
"""Classes that make the app write to the broker: a rebuttal, or the letter again."""


def _bulk(head: Head) -> bool:
    """Newsletter or list mail: ``List-Unsubscribe`` or a bulk ``Precedence``.

    An auto-responder marks its answer ``Precedence: bulk`` too, to keep other
    responders quiet; with ``Auto-Submitted`` set that is a machine answer to the
    letter, not a newsletter, unless it is list mail.
    """
    precedence = (head.precedence or "").strip().lower()
    if head.list_unsubscribe or precedence == "list":
        return True
    automatic = replies.header_token(head.auto_submitted or "") not in {"", "no"}
    return precedence in _BULK and not automatic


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


def _store(
    conn: sqlite3.Connection, found: _Found, records: Mapping[RecordKey, StoredRecord]
) -> None:
    """Ledger one reply and fold it into its letter's outcome, in one transaction."""
    letter_id = found.target.letter_id
    with transaction(conn):
        row = conn.execute(
            "SELECT l.state, l.created_at FROM letter l JOIN outcome o ON o.letter_id = l.id"
            " WHERE l.id = ?",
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
        answer = outcomes.Answer(
            at=found.received, reply_class=found.reply_class, followup=found.target.followup_kind
        )
        followups.apply(conn, letter_id, [answer], records)
        _redirect(conn, letter_id, found)
        letter_state, created_at = row
        if letter_state == LetterState.UNKNOWN:
            _settle(conn, letter_id, created_at)


def _redirect(conn: sqlite3.Connection, letter_id: int, found: _Found) -> None:
    """Note a named address on the letter and for its broker; forget one that bounced.

    The letter takes the first allowed address only, as it goes there once. The
    broker learns it for later letters; a hard bounce of the mail to it forgets it
    on both, so later mail goes to upstream's address again.
    """
    if found.redirect_to is not None:
        if conn.execute(
            "UPDATE letter SET redirect_to = ? WHERE id = ? AND redirect_to IS NULL",
            (found.redirect_to, letter_id),
        ).rowcount:
            conn.execute(
                "INSERT INTO broker_address (broker_key, address, learned_at)"
                " SELECT broker_key, ?, ? FROM letter WHERE id = ?"
                " ON CONFLICT (broker_key) DO UPDATE"
                " SET address = excluded.address, learned_at = excluded.learned_at",
                (found.redirect_to, utc_iso(found.received), letter_id),
            )
    elif found.target.followup_kind is FollowupKind.REDIRECT and found.reply_class in _BOUNCES:
        conn.execute(
            "DELETE FROM broker_address WHERE (broker_key, address) IN"
            " (SELECT broker_key, redirect_to FROM letter WHERE id = ?)",
            (letter_id,),
        )
        conn.execute("UPDATE letter SET redirect_to = NULL WHERE id = ?", (letter_id,))


_BOUNCES = frozenset({ReplyClass.BOUNCE_GONE, ReplyClass.BOUNCE_OTHER})


def _settle(conn: sqlite3.Connection, letter_id: int, created_at: str) -> None:
    """An unknown letter that got a reply went out at its creation, as the sender's Sent does."""
    conn.execute(
        "UPDATE letter SET state = ?, sent_at = ? WHERE id = ?",
        (LetterState.SENT.value, created_at, letter_id),
    )
    conn.execute("UPDATE request SET status = 'sent' WHERE letter_id = ?", (letter_id,))
