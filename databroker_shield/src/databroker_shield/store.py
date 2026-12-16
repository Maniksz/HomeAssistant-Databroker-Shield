"""SQLite database: connection, schema migrations, shared write helpers and the upstream sync.

The schema holds every table, including ``person`` and ``identity`` whose rules
live in ``people``. One sync is one ``BEGIN IMMEDIATE`` transaction: it applies
completely or leaves the database untouched. The decision what to change lives
in the pure ``sync.diff``; this module only writes it.
"""

import contextlib
import dataclasses
import hashlib
import json
import os
import sqlite3
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime

from databroker_shield.sync import Change, ChangeType, StoredRecord, Totals, count_totals, diff
from databroker_shield.upstream import (
    PARSER_VERSION,
    RecordKey,
    RecordKind,
    Snapshot,
    parse_snapshot,
)

_KINDS = "'broker', 'dead_address', 'found_contact', 'left_out'"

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
)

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


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class SyncResult:
    applied: bool
    """False when the bodies and parser version equal the last applied run."""
    changes: list[Change]
    totals: Totals
    warnings: tuple[str, ...]
    invalid: Mapping[RecordKey, str]


def connect(path: str | os.PathLike) -> sqlite3.Connection:
    """Open the database, refuse a newer schema, and migrate an older one."""
    conn = sqlite3.connect(path, autocommit=True)
    try:
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA foreign_keys = ON")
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
    source: str,
    commit_sha: str | None,
    now: datetime,
) -> SyncResult:
    """Apply one upstream snapshot. Raises before writing anything on bad input."""
    applied_at = utc_iso(now)
    run_key = (_sha256(brokers_body), _sha256(more_body), PARSER_VERSION)
    snapshot = parse_snapshot(brokers_body, more_body)
    with transaction(conn):
        if _last_run_key(conn) == run_key:
            return _result(snapshot, applied=False, changes=[], totals=_totals(conn))
        changes = diff(_load_current(conn), snapshot)
        run_id = conn.execute(
            "INSERT INTO sync_run"
            " (applied_at, source, commit_sha, brokers_sha256, more_sha256, parser_version)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (applied_at, source, commit_sha, *run_key),
        ).lastrowid
        for change in changes:
            _write_change(conn, run_id, change, snapshot)
        return _result(snapshot, applied=True, changes=changes, totals=_totals(conn))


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
            conn.executescript(script)
            conn.execute(f"PRAGMA user_version = {number}")


def utc_iso(now: datetime) -> str:
    if now.utcoffset() is None:
        raise ValueError("the clock must return a timezone-aware datetime")
    return now.astimezone(UTC).isoformat()


def _sha256(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _last_run_key(conn: sqlite3.Connection) -> tuple[str, str, int] | None:
    return conn.execute(
        "SELECT brokers_sha256, more_sha256, parser_version FROM sync_run ORDER BY id DESC LIMIT 1"
    ).fetchone()


def _load_current(conn: sqlite3.Connection) -> dict[RecordKey, StoredRecord]:
    rows = conn.execute("SELECT kind, key, fields, removed_run FROM upstream_record")
    return {
        (RecordKind(kind), key): StoredRecord(
            fields=json.loads(fields), removed=removed_run is not None
        )
        for kind, key, fields, removed_run in rows
    }


def _totals(conn: sqlite3.Connection) -> Totals:
    return count_totals(_load_current(conn))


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


def _result(
    snapshot: Snapshot, *, applied: bool, changes: list[Change], totals: Totals
) -> SyncResult:
    return SyncResult(
        applied=applied,
        changes=changes,
        totals=totals,
        warnings=snapshot.warnings,
        invalid=snapshot.invalid,
    )
