"""SQLite database: connection, schema migrations, shared write helpers and the upstream sync.

The schema holds every table, including ``person``, ``identity`` and
``person_region`` whose rules live in ``people``. One sync is one
``BEGIN IMMEDIATE`` transaction: it applies completely or leaves the database
untouched. The decision what to change lives in the pure ``sync.diff``; this
module only writes it.
"""

import contextlib
import dataclasses
import hashlib
import json
import os
import sqlite3
from collections.abc import Iterable, Iterator, Mapping
from datetime import UTC, datetime

from databroker_shield.fetch import FetchedFiles
from databroker_shield.lawtable import parse_laws
from databroker_shield.sync import Change, ChangeType, StoredRecord, Totals, count_totals, diff
from databroker_shield.upstream import (
    PARSER_VERSION,
    RecordKey,
    RecordKind,
    Snapshot,
    parse_snapshot,
)

# Migrations are history: each keeps the kind list it was written with.
_KINDS = "'broker', 'dead_address', 'found_contact', 'left_out'"
_KINDS_WITH_LAWS = f"{_KINDS}, 'place', 'law'"

# Index n holds the script that raises the schema from version n to n + 1.
_MIGRATIONS = (
    f"""
    CREATE TABLE sync_run (
        id INTEGER PRIMARY KEY,
        applied_at TEXT NOT NULL,
        source TEXT NOT NULL,
        commit_sha TEXT,
        brokers_sha256 TEXT NOT NULL,
        more_sha256 TEXT NOT NULL,
        parser_version INTEGER NOT NULL
    ) STRICT;

    CREATE TABLE upstream_record (
        kind TEXT NOT NULL CHECK (kind IN ({_KINDS})),
        key TEXT NOT NULL,
        fields TEXT NOT NULL,
        first_seen_run INTEGER NOT NULL REFERENCES sync_run (id),
        last_changed_run INTEGER NOT NULL REFERENCES sync_run (id),
        removed_run INTEGER REFERENCES sync_run (id),
        PRIMARY KEY (kind, key)
    ) STRICT;

    CREATE TABLE change_log (
        id INTEGER PRIMARY KEY,
        run_id INTEGER NOT NULL REFERENCES sync_run (id),
        kind TEXT NOT NULL CHECK (kind IN ({_KINDS})),
        key TEXT NOT NULL,
        change TEXT NOT NULL CHECK (change IN ('added', 'removed', 'readded', 'changed')),
        fields TEXT NOT NULL
    ) STRICT;

    CREATE TABLE person (
        id INTEGER PRIMARY KEY,
        display_name TEXT NOT NULL CHECK (length(trim(display_name)) > 0),
        created_at TEXT NOT NULL
    ) STRICT;

    CREATE TABLE identity (
        id INTEGER PRIMARY KEY,
        person_id INTEGER NOT NULL REFERENCES person (id) ON DELETE CASCADE,
        kind TEXT NOT NULL CHECK (kind IN ('email', 'postal_address', 'phone')),
        value TEXT NOT NULL,
        normalized TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('current', 'former')),
        verified_at TEXT CHECK (verified_at IS NULL OR kind = 'email'),
        created_at TEXT NOT NULL,
        UNIQUE (person_id, kind, normalized)
    ) STRICT;

    CREATE INDEX identity_by_value ON identity (kind, normalized);
    """,
    # SQLite cannot alter a CHECK, so the two tables with a kind list are rebuilt.
    # Nothing references them, so dropping the old table keeps every foreign key valid.
    f"""
    CREATE TABLE upstream_record_v2 (
        kind TEXT NOT NULL CHECK (kind IN ({_KINDS_WITH_LAWS})),
        key TEXT NOT NULL,
        fields TEXT NOT NULL,
        first_seen_run INTEGER NOT NULL REFERENCES sync_run (id),
        last_changed_run INTEGER NOT NULL REFERENCES sync_run (id),
        removed_run INTEGER REFERENCES sync_run (id),
        PRIMARY KEY (kind, key)
    ) STRICT;
    INSERT INTO upstream_record_v2
        (kind, key, fields, first_seen_run, last_changed_run, removed_run)
        SELECT kind, key, fields, first_seen_run, last_changed_run, removed_run
        FROM upstream_record;
    DROP TABLE upstream_record;
    ALTER TABLE upstream_record_v2 RENAME TO upstream_record;

    CREATE TABLE change_log_v2 (
        id INTEGER PRIMARY KEY,
        run_id INTEGER NOT NULL REFERENCES sync_run (id),
        kind TEXT NOT NULL CHECK (kind IN ({_KINDS_WITH_LAWS})),
        key TEXT NOT NULL,
        change TEXT NOT NULL CHECK (change IN ('added', 'removed', 'readded', 'changed')),
        fields TEXT NOT NULL
    ) STRICT;
    INSERT INTO change_log_v2 (id, run_id, kind, key, change, fields)
        SELECT id, run_id, kind, key, change, fields FROM change_log;
    DROP TABLE change_log;
    ALTER TABLE change_log_v2 RENAME TO change_log;

    -- NULL on runs from before laws.py was synced, so no such run matches a new one.
    ALTER TABLE sync_run ADD COLUMN laws_sha256 TEXT;

    -- code is no foreign key: an assignment outlives its place being removed upstream.
    CREATE TABLE person_region (
        person_id INTEGER NOT NULL REFERENCES person (id) ON DELETE CASCADE,
        code TEXT NOT NULL,
        added_at TEXT NOT NULL,
        PRIMARY KEY (person_id, code)
    ) STRICT;
    """,
    # broker_key is no foreign key: evidence outlives its broker being removed upstream.
    """
    CREATE TABLE evidence (
        mailbox TEXT NOT NULL,
        broker_key TEXT NOT NULL,
        folder_role TEXT NOT NULL CHECK (folder_role IN ('main', 'junk')),
        sender_domain TEXT NOT NULL,
        match_kind TEXT NOT NULL CHECK (match_kind IN ('website_domain', 'contact_address')),
        first_received TEXT NOT NULL,
        last_received TEXT NOT NULL CHECK (first_received <= last_received),
        PRIMARY KEY (mailbox, broker_key, folder_role, sender_domain, match_kind)
    ) STRICT;
    """,
    # The HA user who owns a person. NULL for persons from before the panel or from
    # the CLI; no panel query matches NULL, so such persons show to nobody there.
    """
    ALTER TABLE person ADD COLUMN owner_user_id TEXT
        CHECK (owner_user_id IS NULL OR length(trim(owner_user_id)) > 0);
    """,
    # Requests to brokers. The lists allow only what Slice 5 creates, a manual draft;
    # Slice 6 rebuilds the table to widen them. broker_key is no foreign key, as in
    # evidence. person is left alone: rebuilding it here would cascade-delete its rows.
    """
    CREATE TABLE request (
        id INTEGER PRIMARY KEY,
        person_id INTEGER NOT NULL REFERENCES person (id) ON DELETE CASCADE,
        broker_key TEXT NOT NULL,
        law TEXT NOT NULL,
        basis TEXT NOT NULL CHECK (basis IN ('statutory', 'voluntary')),
        regions TEXT NOT NULL,
        round INTEGER NOT NULL,
        previous_id INTEGER REFERENCES request (id),
        trigger TEXT NOT NULL CHECK (trigger IN ('manual')),
        status TEXT NOT NULL CHECK (status IN ('draft')),
        created_at TEXT NOT NULL,
        CHECK ((round = 1) = (previous_id IS NULL))
    ) STRICT;

    -- One open draft per person, broker and law: a second press inserts nothing.
    CREATE UNIQUE INDEX request_open_draft ON request (person_id, broker_key, law)
        WHERE status = 'draft';
    """,
    # The random key of a person's HA entity ID, and the ledger of sent notices.
    # person is altered, never rebuilt: dropping it would cascade-delete its rows.
    # SQLite checks an added CHECK against existing rows, so the column stays
    # nullable and people's inserts set every new key.
    """
    ALTER TABLE person ADD COLUMN ha_key TEXT
        CHECK (length(ha_key) = 12 AND ha_key NOT GLOB '*[^0-9a-f]*');
    UPDATE person SET ha_key = lower(hex(randomblob(6)));
    CREATE UNIQUE INDEX person_ha_key ON person (ha_key);

    -- One row per scope and broker; person_id is NULL for the work mailbox scope.
    CREATE TABLE notified_broker (
        person_id INTEGER REFERENCES person (id) ON DELETE CASCADE,
        broker_key TEXT NOT NULL,
        notified_at TEXT NOT NULL
    ) STRICT;
    CREATE UNIQUE INDEX notified_broker_scope
        ON notified_broker (coalesce(person_id, 0), broker_key);

    -- Evidence from before this version counts as notified, so an upgrade announces nothing.
    INSERT INTO notified_broker (person_id, broker_key, notified_at)
        SELECT DISTINCT NULL, broker_key, strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')
        FROM evidence;
    """,
    # Approval, letters and the send ledgers. request is rebuilt to widen its lists;
    # person is left alone. Nothing references request but request itself, whose
    # previous_id names request_v2, so the rename rewrites it and the drop trips over
    # nothing. _migrate checks references and row counts before the version is set.
    """
    CREATE TABLE letter (
        id INTEGER PRIMARY KEY,
        person_id INTEGER NOT NULL REFERENCES person (id) ON DELETE CASCADE,
        broker_key TEXT NOT NULL,
        recipient TEXT NOT NULL,
        sender TEXT NOT NULL,
        laws TEXT NOT NULL,
        reference TEXT NOT NULL UNIQUE,
        message_id TEXT NOT NULL UNIQUE,
        state TEXT NOT NULL
            CHECK (state IN ('sending', 'sent', 'unknown', 'refused', 'superseded')),
        smtp_code TEXT,
        created_at TEXT NOT NULL,
        sent_at TEXT,
        CHECK ((state = 'sent') = (sent_at IS NOT NULL)),
        CHECK (state <> 'refused' OR smtp_code IS NOT NULL),
        -- The target of request's composite key: a request links only to its own
        -- person's letter to its own broker.
        UNIQUE (id, person_id, broker_key)
    ) STRICT;

    -- The sender hands one letter at a time to the mail server.
    CREATE UNIQUE INDEX letter_one_sending ON letter (state) WHERE state = 'sending';

    -- Every broker ever written to, kept after its person is deleted.
    CREATE TABLE contacted_broker (
        broker_key TEXT NOT NULL PRIMARY KEY,
        first_sent_at TEXT NOT NULL
    ) STRICT;

    -- The MAC and expiry exist only once the code is mailed.
    CREATE TABLE email_code (
        identity_id INTEGER NOT NULL PRIMARY KEY
            REFERENCES identity (id) ON DELETE CASCADE,
        state TEXT NOT NULL CHECK (state IN ('queued', 'sent')),
        mac TEXT,
        expires_at TEXT,
        attempts_left INTEGER NOT NULL CHECK (attempts_left BETWEEN 0 AND 5),
        created_at TEXT NOT NULL,
        CHECK ((state = 'sent') = (mac IS NOT NULL)),
        CHECK ((state = 'sent') = (expires_at IS NOT NULL))
    ) STRICT;

    -- Every mail handed over, for the daily budget. No person and no address in clear.
    CREATE TABLE send_log (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL CHECK (kind IN ('code', 'letter')),
        sent_at TEXT NOT NULL,
        owner_user_id TEXT,
        address_sha TEXT,
        CHECK ((kind = 'code') = (owner_user_id IS NOT NULL)),
        CHECK ((kind = 'code') = (address_sha IS NOT NULL))
    ) STRICT;

    CREATE TABLE send_pause (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        until TEXT NOT NULL,
        reason TEXT NOT NULL CHECK (reason IN ('quota', 'rate_limited', 'spam'))
    ) STRICT;

    -- No ON DELETE action on the letter key: a person delete removes both sides in
    -- one statement, and a letter a request still links to cannot go alone.
    CREATE TABLE request_v2 (
        id INTEGER PRIMARY KEY,
        person_id INTEGER NOT NULL REFERENCES person (id) ON DELETE CASCADE,
        broker_key TEXT NOT NULL,
        law TEXT NOT NULL,
        basis TEXT NOT NULL CHECK (basis IN ('statutory', 'voluntary')),
        regions TEXT NOT NULL,
        round INTEGER NOT NULL,
        previous_id INTEGER REFERENCES request_v2 (id),
        trigger TEXT NOT NULL CHECK (trigger IN ('derived')),
        status TEXT NOT NULL CHECK (status IN ('draft', 'approved', 'sent')),
        created_at TEXT NOT NULL,
        approved_at TEXT,
        approved_recipient TEXT,
        approved_text_sha TEXT,
        approved_broker_sha TEXT,
        letter_id INTEGER,
        CHECK ((round = 1) = (previous_id IS NULL)),
        CHECK ((status = 'draft') = (approved_at IS NULL)),
        CHECK ((status = 'draft') = (approved_recipient IS NULL)),
        CHECK ((status = 'draft') = (approved_text_sha IS NULL)),
        CHECK ((status = 'draft') = (approved_broker_sha IS NULL)),
        CHECK (status <> 'draft' OR letter_id IS NULL),
        CHECK (status <> 'sent' OR letter_id IS NOT NULL),
        FOREIGN KEY (letter_id, person_id, broker_key)
            REFERENCES letter (id, person_id, broker_key)
    ) STRICT;
    INSERT INTO request_v2 (id, person_id, broker_key, law, basis, regions, round,
            previous_id, trigger, status, created_at)
        SELECT id, person_id, broker_key, law, basis, regions, round,
            previous_id, 'derived', 'draft', created_at
        FROM request;
    DROP TABLE request;
    ALTER TABLE request_v2 RENAME TO request;

    -- One open request per person, broker and law; a sent one leaves room for the next.
    CREATE UNIQUE INDEX request_open ON request (person_id, broker_key, law)
        WHERE status IN ('draft', 'approved');
    CREATE INDEX request_letter ON request (letter_id);
    """,
    # Broker replies, outcomes, follow-ups and metric counters, in tables keyed by
    # letter.id. letter is left alone: its 'refused' means the mail server refused and
    # frees the 183-day hold, so a broker's refusal must not reuse it, and rebuilding
    # letter would mean rebuilding request, which references it. person and request
    # are altered, never rebuilt. Nothing is backfilled here; outcome rows come from
    # the cycle.
    """
    ALTER TABLE person ADD COLUMN continue_approval INTEGER NOT NULL DEFAULT 1
        CHECK (continue_approval IN (0, 1));
    -- 1 marks a request approved by continuing the round before it, not by the owner.
    ALTER TABLE request ADD COLUMN continued INTEGER NOT NULL DEFAULT 0
        CHECK (continued IN (0, 1));
    -- When the owner was told a next round waits for approval.
    ALTER TABLE request ADD COLUMN notified_at TEXT;

    CREATE TABLE followup (
        id INTEGER PRIMARY KEY,
        letter_id INTEGER NOT NULL REFERENCES letter (id) ON DELETE CASCADE,
        kind TEXT NOT NULL CHECK (kind IN ('reminder', 'rebuttal', 'resend')),
        state TEXT NOT NULL
            CHECK (state IN ('queued', 'sending', 'sent', 'unknown', 'refused')),
        message_id TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL,
        sent_at TEXT,
        CHECK ((state = 'sent') = (sent_at IS NOT NULL)),
        -- Each kind goes out at most once per letter.
        UNIQUE (letter_id, kind),
        -- The target of reply's composite key: a reply names only its own letter's follow-up.
        UNIQUE (id, letter_id)
    ) STRICT;

    CREATE INDEX followup_queued ON followup (created_at) WHERE state = 'queued';
    -- The sender hands one follow-up at a time to the mail server, as for letters.
    CREATE UNIQUE INDEX followup_one_sending ON followup (state) WHERE state = 'sending';

    -- The key is the SHA-256 of the Message-ID, or of folder role, UIDVALIDITY and UID
    -- when there is none; no subject, text or sender is stored. followup_id is set when
    -- the mail threads to or a DSN names a follow-up.
    CREATE TABLE reply (
        id_sha TEXT NOT NULL PRIMARY KEY
            CHECK (length(id_sha) = 64 AND id_sha NOT GLOB '*[^0-9a-f]*'),
        letter_id INTEGER NOT NULL REFERENCES letter (id) ON DELETE CASCADE,
        followup_id INTEGER,
        class TEXT NOT NULL CHECK (class IN ('receipt', 'deleted', 'no_data', 'demand',
            'extension', 'refused', 'bounce_gone', 'bounce_other', 'answered')),
        folder_role TEXT NOT NULL CHECK (folder_role IN ('main', 'junk')),
        received_at TEXT NOT NULL,
        FOREIGN KEY (followup_id, letter_id)
            REFERENCES followup (id, letter_id) ON DELETE CASCADE
    ) STRICT;
    CREATE INDEX reply_letter ON reply (letter_id);

    -- Broker mail the sender-only rule could not attribute because two or more letters to
    -- that broker were open. It stays ignored, so it never lands on whichever letter is
    -- left once the others ended. Keyed like reply; no letter, no person.
    CREATE TABLE skipped_mail (
        id_sha TEXT NOT NULL PRIMARY KEY
            CHECK (length(id_sha) = 64 AND id_sha NOT GLOB '*[^0-9a-f]*'),
        seen_at TEXT NOT NULL
    ) STRICT;

    -- One per handed-over letter, beside its delivery state. The counted_ flags mark that
    -- the letter already raised that metric_total counter, so no counter rises twice.
    CREATE TABLE outcome (
        letter_id INTEGER NOT NULL PRIMARY KEY REFERENCES letter (id) ON DELETE CASCADE,
        state TEXT NOT NULL CHECK (state IN ('waiting', 'receipt', 'answered', 'extended',
            'demand', 'rebutted', 'reminded', 'bounced', 'deleted', 'no_data', 'refused',
            'no_result', 'undeliverable', 'closed')),
        deadline_at TEXT NOT NULL,
        extended INTEGER NOT NULL DEFAULT 0 CHECK (extended IN (0, 1)),
        rebutted_at TEXT,
        reminded_at TEXT,
        counted_answered INTEGER NOT NULL DEFAULT 0 CHECK (counted_answered IN (0, 1)),
        counted_deleted INTEGER NOT NULL DEFAULT 0 CHECK (counted_deleted IN (0, 1)),
        counted_no_data INTEGER NOT NULL DEFAULT 0 CHECK (counted_no_data IN (0, 1)),
        counted_refused INTEGER NOT NULL DEFAULT 0 CHECK (counted_refused IN (0, 1)),
        counted_undeliverable INTEGER NOT NULL DEFAULT 0
            CHECK (counted_undeliverable IN (0, 1))
    ) STRICT;

    -- App-wide counters; no person and no letter, so a person delete keeps them.
    CREATE TABLE metric_total (
        name TEXT NOT NULL PRIMARY KEY,
        value INTEGER NOT NULL CHECK (value >= 0)
    ) STRICT;
    """,
    # A broker that names another address for requests. followup, reply and outcome are
    # rebuilt for their CHECK lists. The new reply references the new followup, so
    # dropping the old followup cascades into no reply; renaming followup_v2 rewrites
    # that reference. letter only gains a column, so request stays untouched.
    """
    CREATE TABLE followup_v2 (
        id INTEGER PRIMARY KEY,
        letter_id INTEGER NOT NULL REFERENCES letter (id) ON DELETE CASCADE,
        kind TEXT NOT NULL CHECK (kind IN ('reminder', 'rebuttal', 'resend', 'redirect')),
        state TEXT NOT NULL
            CHECK (state IN ('queued', 'sending', 'sent', 'unknown', 'refused')),
        message_id TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL,
        sent_at TEXT,
        CHECK ((state = 'sent') = (sent_at IS NOT NULL)),
        -- Each kind goes out at most once per letter.
        UNIQUE (letter_id, kind),
        -- The target of reply's composite key: a reply names only its own letter's follow-up.
        UNIQUE (id, letter_id)
    ) STRICT;
    INSERT INTO followup_v2 SELECT id, letter_id, kind, state, message_id, created_at, sent_at
        FROM followup;

    CREATE TABLE reply_v2 (
        id_sha TEXT NOT NULL PRIMARY KEY
            CHECK (length(id_sha) = 64 AND id_sha NOT GLOB '*[^0-9a-f]*'),
        letter_id INTEGER NOT NULL REFERENCES letter (id) ON DELETE CASCADE,
        followup_id INTEGER,
        class TEXT NOT NULL CHECK (class IN ('receipt', 'deleted', 'no_data', 'demand',
            'redirect', 'extension', 'refused', 'bounce_gone', 'bounce_other', 'answered')),
        folder_role TEXT NOT NULL CHECK (folder_role IN ('main', 'junk')),
        received_at TEXT NOT NULL,
        FOREIGN KEY (followup_id, letter_id)
            REFERENCES followup_v2 (id, letter_id) ON DELETE CASCADE
    ) STRICT;
    INSERT INTO reply_v2 SELECT id_sha, letter_id, followup_id, class, folder_role, received_at
        FROM reply;

    CREATE TABLE outcome_v2 (
        letter_id INTEGER NOT NULL PRIMARY KEY REFERENCES letter (id) ON DELETE CASCADE,
        state TEXT NOT NULL CHECK (state IN ('waiting', 'receipt', 'answered', 'extended',
            'demand', 'rebutted', 'redirect', 'redirected', 'reminded', 'bounced', 'deleted',
            'no_data', 'refused', 'no_result', 'undeliverable', 'closed')),
        deadline_at TEXT NOT NULL,
        extended INTEGER NOT NULL DEFAULT 0 CHECK (extended IN (0, 1)),
        rebutted_at TEXT,
        redirected_at TEXT,
        reminded_at TEXT,
        counted_answered INTEGER NOT NULL DEFAULT 0 CHECK (counted_answered IN (0, 1)),
        counted_deleted INTEGER NOT NULL DEFAULT 0 CHECK (counted_deleted IN (0, 1)),
        counted_no_data INTEGER NOT NULL DEFAULT 0 CHECK (counted_no_data IN (0, 1)),
        counted_refused INTEGER NOT NULL DEFAULT 0 CHECK (counted_refused IN (0, 1)),
        counted_undeliverable INTEGER NOT NULL DEFAULT 0
            CHECK (counted_undeliverable IN (0, 1))
    ) STRICT;
    INSERT INTO outcome_v2 (letter_id, state, deadline_at, extended, rebutted_at, reminded_at,
            counted_answered, counted_deleted, counted_no_data, counted_refused,
            counted_undeliverable)
        SELECT letter_id, state, deadline_at, extended, rebutted_at, reminded_at,
            counted_answered, counted_deleted, counted_no_data, counted_refused,
            counted_undeliverable
        FROM outcome;

    DROP TABLE reply;
    DROP TABLE followup;
    DROP TABLE outcome;
    ALTER TABLE followup_v2 RENAME TO followup;
    ALTER TABLE reply_v2 RENAME TO reply;
    ALTER TABLE outcome_v2 RENAME TO outcome;
    CREATE INDEX followup_queued ON followup (created_at) WHERE state = 'queued';
    CREATE UNIQUE INDEX followup_one_sending ON followup (state) WHERE state = 'sending';
    CREATE INDEX reply_letter ON reply (letter_id);

    -- The address the broker named for this letter, when it lies on the broker's website
    -- domain; later mail about the letter goes there. No other mail text is stored.
    ALTER TABLE letter ADD COLUMN redirect_to TEXT;

    -- The address a broker named for requests, learned from a reply; later letters to the
    -- broker go there. Its own table, so an upstream sync never overwrites it.
    CREATE TABLE broker_address (
        broker_key TEXT NOT NULL PRIMARY KEY,
        address TEXT NOT NULL,
        learned_at TEXT NOT NULL
    ) STRICT;
    """,
)

# Tables a migration rebuilds, by the version it raises the schema to. Each must
# come out of it with as many rows as it went in with.
_REBUILT_TABLES = {7: ("request",), 9: ("followup", "reply", "outcome")}

_RECORD_WRITES = {
    ChangeType.ADDED: "INSERT INTO upstream_record"
    " (kind, key, fields, first_seen_run, last_changed_run)"
    " VALUES (:kind, :key, :fields, :run, :run)",
    ChangeType.REMOVED: "UPDATE upstream_record SET removed_run = :run, last_changed_run = :run"
    " WHERE kind = :kind AND key = :key",
    ChangeType.READDED: "UPDATE upstream_record"
    " SET fields = :fields, removed_run = NULL, last_changed_run = :run"
    " WHERE kind = :kind AND key = :key",
    ChangeType.CHANGED: "UPDATE upstream_record SET fields = :fields, last_changed_run = :run"
    " WHERE kind = :kind AND key = :key",
}


class SchemaTooNewError(Exception):
    """The database was written by a newer version of this app."""


class MigrationError(sqlite3.DatabaseError):
    """A migration left broken references or lost rows; none of it was committed.

    A database error, so the app stops with its message like with any other.
    """


@dataclasses.dataclass(frozen=True, slots=True)
class OrphanedRegion:
    """A person's region whose place upstream no longer lists."""

    person_id: int
    code: str


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class SyncResult:
    applied: bool
    """False when the bodies and parser version equal the last applied run."""
    changes: list[Change]
    totals: Totals
    warnings: tuple[str, ...]
    invalid: Mapping[RecordKey, str]
    orphaned: tuple[OrphanedRegion, ...]
    """Person regions without an active place once this sync is done, by person and code."""


def connect(path: str | os.PathLike) -> sqlite3.Connection:
    """Open the database, refuse a newer schema, and migrate an older one."""
    conn = sqlite3.connect(path, autocommit=True)
    try:
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA foreign_keys = ON")
        # The AppArmor profile grants no temp directory; keep SQLite's temporary
        # tables, indexes and sorts in memory, or a migration cannot open its temp file.
        conn.execute("PRAGMA temp_store = MEMORY")
        _refuse_newer_schema(conn)
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA secure_delete = ON")
        _migrate(conn)
    except BaseException:
        conn.close()
        raise
    return conn


def sync_upstream(
    conn: sqlite3.Connection,
    *,
    brokers_body: bytes,
    more_body: bytes,
    laws_body: bytes,
    source: str,
    commit_sha: str | None,
    now: datetime,
) -> SyncResult:
    """Apply one upstream snapshot. Raises before writing anything on bad input."""
    applied_at = utc_iso(now)
    run_key = (_sha256(brokers_body), _sha256(more_body), _sha256(laws_body), PARSER_VERSION)
    snapshot = _with_laws(parse_snapshot(brokers_body, more_body), laws_body)
    with transaction(conn):
        if _last_run_key(conn) == run_key:
            return _result(conn, snapshot, applied=False, changes=[])
        changes = diff(load_current(conn), snapshot)
        run_id = conn.execute(
            "INSERT INTO sync_run (applied_at, source, commit_sha,"
            " brokers_sha256, more_sha256, laws_sha256, parser_version)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (applied_at, source, commit_sha, *run_key),
        ).lastrowid
        for change in changes:
            _write_change(conn, run_id, change, snapshot)
        return _result(conn, snapshot, applied=True, changes=changes)


def sync_fetched(conn: sqlite3.Connection, files: FetchedFiles, *, now: datetime) -> SyncResult:
    """Apply the snapshot ``fetch`` returned, recording where it came from."""
    return sync_upstream(
        conn,
        brokers_body=files.brokers_body,
        more_body=files.more_body,
        laws_body=files.laws_body,
        source=files.source,
        commit_sha=files.commit_sha,
        now=now,
    )


@contextlib.contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[None]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


@contextlib.contextmanager
def reading(conn: sqlite3.Connection) -> Iterator[None]:
    """One consistent read that never waits for a writer (WAL), and never writes."""
    conn.execute("BEGIN")
    try:
        yield
    finally:
        if conn.in_transaction:
            conn.execute("ROLLBACK")


def _user_version(conn: sqlite3.Connection) -> int:
    (version,) = conn.execute("PRAGMA user_version").fetchone()
    return version


def _refuse_newer_schema(conn: sqlite3.Connection) -> None:
    version = _user_version(conn)
    if version > len(_MIGRATIONS):
        raise SchemaTooNewError(
            f"database schema version {version} is newer than this app supports"
            f" ({len(_MIGRATIONS)}); update the app"
        )


def _migrate(conn: sqlite3.Connection) -> None:
    if _user_version(conn) == len(_MIGRATIONS):
        return
    with transaction(conn):
        version = _user_version(conn)
        for number, script in enumerate(_MIGRATIONS[version:], start=version + 1):
            counts = _row_counts(conn, _REBUILT_TABLES.get(number, ()))
            conn.executescript(script)
            _verify_migration(conn, number, counts)
            conn.execute(f"PRAGMA user_version = {number}")


def _row_counts(conn: sqlite3.Connection, tables: Iterable[str]) -> dict[str, int]:
    return {table: conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in tables}


def _verify_migration(conn: sqlite3.Connection, number: int, counts: dict[str, int]) -> None:
    """Raise inside the migration's transaction, so nothing of it is committed.

    ``executescript`` drops a pragma's result rows, so the reference check runs here.
    """
    if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise MigrationError(f"the database has a broken reference after migration {number}")
    after = _row_counts(conn, counts)
    if after != counts:
        raise MigrationError(f"migration {number} changed the row counts {counts} to {after}")


def utc_iso(now: datetime) -> str:
    if now.utcoffset() is None:
        raise ValueError("the clock must return a timezone-aware datetime")
    return now.astimezone(UTC).isoformat()


def parse_utc(value: str | None) -> datetime | None:
    """A time ``utc_iso`` stored, or None for an empty column."""
    return None if value is None else datetime.fromisoformat(value)


def _sha256(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _with_laws(snapshot: Snapshot, laws_body: bytes) -> Snapshot:
    """Join the law table's place and law records to the broker snapshot."""
    laws = parse_laws(laws_body)
    return Snapshot(
        records={**snapshot.records, **laws.records},
        invalid=snapshot.invalid,
        warnings=snapshot.warnings + laws.warnings,
    )


def _last_run_key(conn: sqlite3.Connection) -> tuple[str, str, str | None, int] | None:
    return conn.execute(
        "SELECT brokers_sha256, more_sha256, laws_sha256, parser_version"
        " FROM sync_run ORDER BY id DESC LIMIT 1"
    ).fetchone()


def load_current(conn: sqlite3.Connection) -> dict[RecordKey, StoredRecord]:
    """Return every stored upstream record by kind and key, removed ones included."""
    rows = conn.execute("SELECT kind, key, fields, removed_run FROM upstream_record")
    return {
        (RecordKind(kind), key): StoredRecord(
            fields=json.loads(fields), removed=removed_run is not None
        )
        for kind, key, fields, removed_run in rows
    }


def _totals(conn: sqlite3.Connection) -> Totals:
    return count_totals(load_current(conn))


def _write_change(
    conn: sqlite3.Connection, run_id: int, change: Change, snapshot: Snapshot
) -> None:
    record = snapshot.records.get((change.kind, change.key))
    params = {
        "kind": change.kind.value,
        "key": change.key,
        "run": run_id,
        "fields": None if record is None else canonical_json(record.fields()),
    }
    conn.execute(_RECORD_WRITES[change.type], params)
    conn.execute(
        "INSERT INTO change_log (run_id, kind, key, change, fields) VALUES (?, ?, ?, ?, ?)",
        (run_id, change.kind.value, change.key, change.type.value, canonical_json(change.fields)),
    )


def _orphaned(conn: sqlite3.Connection) -> tuple[OrphanedRegion, ...]:
    rows = conn.execute(
        "SELECT person_id, code FROM person_region WHERE NOT EXISTS"
        " (SELECT 1 FROM upstream_record"
        " WHERE kind = 'place' AND key = code AND removed_run IS NULL)"
        " ORDER BY person_id, code"
    )
    return tuple(OrphanedRegion(person_id, code) for person_id, code in rows)


def _result(
    conn: sqlite3.Connection, snapshot: Snapshot, *, applied: bool, changes: list[Change]
) -> SyncResult:
    return SyncResult(
        applied=applied,
        changes=changes,
        totals=_totals(conn),
        warnings=snapshot.warnings,
        invalid=snapshot.invalid,
        orphaned=_orphaned(conn),
    )
