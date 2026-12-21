"""Tests for the SQLite store: schema, migrations and atomic sync."""

import hashlib
import json
import re
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from databroker_shield import ha_store, people, store
from databroker_shield.ha_state import Notices, PersonScope
from databroker_shield.matching import FolderRole
from databroker_shield.requests import (
    CodeState,
    FollowupKind,
    FollowupState,
    LetterState,
    OutcomeState,
    ReplyClass,
    RequestStatus,
    Trigger,
)
from databroker_shield.sync import ChangeType, Totals
from databroker_shield.upstream import ParseError, RecordKind

FIXTURES = Path(__file__).parent / "fixtures" / "upstream"
NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
TABLES = (
    "sync_run",
    "upstream_record",
    "change_log",
    "person",
    "identity",
    "person_region",
    "evidence",
    "request",
    "notified_broker",
    "letter",
    "contacted_broker",
    "email_code",
    "send_log",
    "send_pause",
    "followup",
    "reply",
    "outcome",
    "metric_total",
    "skipped_mail",
)

# Every request column of schema version 6 but the trigger, which migration 7 rewrites.
SLICE_5_REQUEST_COLUMNS = (
    "id, person_id, broker_key, law, basis, regions, round, previous_id, status, created_at"
)


def _bodies(folder: str) -> dict:
    base = FIXTURES / folder
    return {
        "brokers_body": (base / "brokers.json").read_bytes(),
        "more_body": (base / "more_brokers.json").read_bytes(),
        "laws_body": (base / "laws.py").read_bytes(),
        "source": f"dir:{base}",
        "commit_sha": None,
    }


def _without_place(laws_body: bytes, code: str) -> bytes:
    """The law table with the ``PLACES`` line of ``code`` dropped."""
    lines = laws_body.splitlines(keepends=True)
    kept = [line for line in lines if not line.startswith(f"    '{code}': ".encode())]
    assert len(kept) == len(lines) - 1, f"exactly one PLACES line for {code!r}"
    return b"".join(kept)


class StoreTestCase(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "test.sqlite3"
        self.conn = store.connect(self.path)
        self.addCleanup(self.conn.close)

    def sync(self, folder: str) -> store.SyncResult:
        return store.sync_upstream(self.conn, now=NOW, **_bodies(folder))

    def dump(self) -> dict:
        """Every row of every table, for before/after comparisons."""
        return {
            table: self.conn.execute(f"SELECT * FROM {table} ORDER BY 1, 2").fetchall()
            for table in TABLES
        }

    def log(self, key: str) -> list[str]:
        rows = self.conn.execute(
            "SELECT change FROM change_log WHERE key = ? ORDER BY id", (key,)
        ).fetchall()
        return [change for (change,) in rows]


class SchemaTest(StoreTestCase):
    def test_fresh_database_has_version_eight_and_foreign_keys(self) -> None:
        self.assertEqual(self.conn.execute("PRAGMA user_version").fetchone(), (9,))
        self.assertEqual(self.conn.execute("PRAGMA foreign_keys").fetchone(), (1,))
        self.assertEqual(self.conn.execute("PRAGMA journal_mode").fetchone(), ("wal",))

    def test_temporary_storage_stays_in_memory(self) -> None:
        # The app's AppArmor profile leaves Python no writable temp directory, so a
        # migration that needs a temporary file fails with "unable to open database file".
        self.assertEqual(self.conn.execute("PRAGMA temp_store").fetchone(), (2,))

    def test_database_from_newer_code_is_refused_and_untouched(self) -> None:
        self.conn.execute("PRAGMA user_version = 10")
        self.conn.close()
        before = self.path.read_bytes()

        with self.assertRaises(store.SchemaTooNewError):
            store.connect(self.path)

        self.assertEqual(self.path.read_bytes(), before)

    def test_reopening_keeps_the_schema(self) -> None:
        self.sync("old")
        self.conn.close()

        with closing(store.connect(self.path)) as reopened:
            self.assertEqual(reopened.execute("PRAGMA user_version").fetchone(), (9,))
            self.assertEqual(reopened.execute("SELECT count(*) FROM sync_run").fetchone(), (1,))


class UpgradeTest(unittest.TestCase):
    """A database written by Slice 1 (schema version 1) moves to the current version."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "slice1.sqlite3"
        old = _bodies("old")
        with closing(sqlite3.connect(self.path, autocommit=True)) as v1:
            v1.executescript(store._MIGRATIONS[0])
            v1.execute("PRAGMA user_version = 1")
            v1.executescript(
                f"""
                INSERT INTO sync_run VALUES (1, '2026-12-01T09:00:00+00:00', 'dir:old', NULL,
                    '{hashlib.sha256(old["brokers_body"]).hexdigest()}',
                    '{hashlib.sha256(old["more_body"]).hexdigest()}', 1);
                INSERT INTO upstream_record
                    VALUES ('broker', 'ca-1', '{{"name":"Acme"}}', 1, 1, NULL);
                INSERT INTO change_log VALUES (1, 1, 'broker', 'ca-1', 'added', '{{}}');
                INSERT INTO person VALUES (1, 'Alex Example', '2026-12-01T09:00:00+00:00');
                INSERT INTO identity VALUES (1, 1, 'email', 'alex@example.org', 'alex@example.org',
                    'current', NULL, '2026-12-01T09:00:00+00:00');
                """
            )
            self.v1_rows = {
                table: v1.execute(f"SELECT * FROM {table}").fetchall() for table in TABLES[:5]
            }

    def test_slice_one_database_is_migrated_and_keeps_its_rows(self) -> None:
        with closing(store.connect(self.path)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (9,))
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            rows = {
                table: conn.execute(f"SELECT * FROM {table}").fetchall() for table in TABLES[:5]
            }
            # The added sync_run and person columns are NULL on rows from before the upgrade,
            # except the person's ha_key, which migration 6 fills, and continue_approval,
            # which migration 8 sets to 1.
            self.assertEqual([row[-1] for row in rows["sync_run"]], [None])
            self.assertEqual([(row[-3], row[-1]) for row in rows["person"]], [(None, 1)])
            self.assertRegex(rows["person"][0][-2], "^[0-9a-f]{12}$")
            rows["sync_run"] = [row[:-1] for row in rows["sync_run"]]
            rows["person"] = [row[:-3] for row in rows["person"]]
            self.assertEqual(rows, self.v1_rows)
            self.assertEqual(conn.execute("SELECT laws_sha256 FROM sync_run").fetchall(), [(None,)])
            self.assertEqual(conn.execute("SELECT * FROM person_region").fetchall(), [])

    def test_first_sync_after_the_upgrade_is_applied_with_unchanged_broker_files(self) -> None:
        """Covers Slice 1b R4."""
        with closing(store.connect(self.path)) as conn:
            result = store.sync_upstream(conn, now=NOW, **_bodies("old"))

            self.assertTrue(result.applied)
            self.assertEqual(conn.execute("SELECT count(*) FROM sync_run").fetchone(), (2,))


class UpgradeFromTwoTest(unittest.TestCase):
    """A database written by Slice 1b (schema version 2) gains the evidence table."""

    def test_version_two_database_is_migrated_and_keeps_its_rows(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "slice1b.sqlite3"
            with closing(sqlite3.connect(path, autocommit=True)) as v2:
                v2.executescript(store._MIGRATIONS[0] + store._MIGRATIONS[1])
                v2.execute("PRAGMA user_version = 2")
                v2.executescript(
                    """
                    INSERT INTO sync_run VALUES (1, '2026-12-01T09:00:00+00:00', 'dir:x', NULL,
                        'b', 'm', 1, 'l');
                    INSERT INTO upstream_record
                        VALUES ('broker', 'ca-1', '{"name":"Acme"}', 1, 1, NULL);
                    INSERT INTO change_log VALUES (1, 1, 'broker', 'ca-1', 'added', '{}');
                    INSERT INTO person VALUES (1, 'Alex Example', '2026-12-01T09:00:00+00:00');
                    INSERT INTO identity VALUES (1, 1, 'email', 'alex@example.org',
                        'alex@example.org', 'current', NULL, '2026-12-01T09:00:00+00:00');
                    INSERT INTO person_region VALUES (1, 'eu', '2026-12-01T09:00:00+00:00');
                    """
                )
                before = {
                    table: v2.execute(f"SELECT * FROM {table}").fetchall() for table in TABLES[:6]
                }

            with closing(store.connect(path)) as conn:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (9,))
                after = {
                    table: conn.execute(f"SELECT * FROM {table}").fetchall() for table in TABLES[:6]
                }
                after["person"] = [row[:-3] for row in after["person"]]
                self.assertEqual(after, before)
                self.assertEqual(conn.execute("SELECT * FROM evidence").fetchall(), [])


class UpgradeFromThreeTest(unittest.TestCase):
    """A database written by Slice 3 (schema version 3) gains the person's owner."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "slice3.sqlite3"
        with closing(sqlite3.connect(self.path, autocommit=True)) as v3:
            v3.executescript("".join(store._MIGRATIONS[:3]))
            v3.execute("PRAGMA user_version = 3")
            v3.execute("INSERT INTO person VALUES (1, 'Alex Example', '2026-12-01T09:00:00+00:00')")

    def test_person_keeps_its_row_and_has_no_owner(self) -> None:
        with closing(store.connect(self.path)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (9,))
            self.assertEqual(
                conn.execute(
                    "SELECT id, display_name, created_at, owner_user_id FROM person"
                ).fetchall(),
                [(1, "Alex Example", "2026-12-01T09:00:00+00:00", None)],
            )

    def test_a_set_owner_must_not_be_blank(self) -> None:
        with closing(store.connect(self.path)) as conn:
            for blank in ("", "   "):
                with self.subTest(owner=blank), self.assertRaises(sqlite3.IntegrityError):
                    conn.execute("UPDATE person SET owner_user_id = ?", (blank,))
            conn.execute("UPDATE person SET owner_user_id = 'a'")
            self.assertEqual(conn.execute("SELECT owner_user_id FROM person").fetchone(), ("a",))


class UpgradeFromFourTest(unittest.TestCase):
    """A database written by Slice 4 (schema version 4) gains an empty request table."""

    def test_persons_identities_and_regions_survive_and_no_request_exists(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "slice4.sqlite3"
            with closing(sqlite3.connect(path, autocommit=True)) as v4:
                v4.executescript("".join(store._MIGRATIONS[:4]))
                v4.execute("PRAGMA user_version = 4")
                v4.executescript(
                    """
                    INSERT INTO person VALUES (1, 'Erika Muster', '2026-12-01T09:00:00+00:00',
                        'user-a');
                    INSERT INTO identity VALUES (1, 1, 'email', 'erika@example.org',
                        'erika@example.org', 'current', NULL, '2026-12-01T09:00:00+00:00');
                    INSERT INTO person_region VALUES (1, 'eu', '2026-12-01T09:00:00+00:00');
                    """
                )
                before = {
                    table: v4.execute(f"SELECT * FROM {table}").fetchall()
                    for table in ("person", "identity", "person_region")
                }

            with closing(store.connect(path)) as conn:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (9,))
                after = {
                    table: conn.execute(f"SELECT * FROM {table}").fetchall()
                    for table in ("person", "identity", "person_region")
                }
                after["person"] = [row[:-2] for row in after["person"]]
                self.assertEqual(after, before)
                self.assertEqual(conn.execute("SELECT * FROM request").fetchall(), [])


def _insert(conn: sqlite3.Connection, table: str, row: dict) -> int:
    columns = ", ".join(row)
    marks = ", ".join(f":{name}" for name in row)
    return conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})", row).lastrowid


DRAFT = {
    "broker_key": "ca-1000",
    "law": "gdpr",
    "basis": "statutory",
    "regions": '["eu"]',
    "round": 1,
    "previous_id": None,
    "trigger": "derived",
    "status": "draft",
    "created_at": "2026-12-17T09:00:00+00:00",
}
APPROVAL = {
    "approved_at": "2026-12-17T10:00:00+00:00",
    "approved_recipient": "privacy@broker.example.org",
    "approved_text_sha": "a" * 64,
    "approved_broker_sha": "b" * 64,
}
LETTER = {
    "broker_key": "ca-1000",
    "recipient": "privacy@broker.example.org",
    "sender": "work@example.org",
    "laws": '["gdpr"]',
    "reference": "DBS-0001",
    "message_id": "<0001@example.org>",
    "state": "sent",
    "smtp_code": None,
    "created_at": "2026-12-17T10:05:00+00:00",
    "sent_at": "2026-12-17T10:06:00+00:00",
}
CODE = {
    "state": "sent",
    "mac": "c" * 64,
    "expires_at": "2026-12-18T10:00:00+00:00",
    "attempts_left": 5,
    "created_at": "2026-12-17T10:00:00+00:00",
}
CODE_LOG = {
    "kind": "code",
    "sent_at": "2026-12-17T10:00:00+00:00",
    "owner_user_id": "user-a",
    "address_sha": "d" * 64,
}
LETTER_LOG = {"kind": "letter", "sent_at": "2026-12-17T10:05:00+00:00"}


class LedgerTestCase(StoreTestCase):
    """A fresh database with Erika, who has one address."""

    def setUp(self) -> None:
        super().setUp()
        self.person_id = people.add_person(self.conn, "Erika Muster", now=NOW)

    def request(self, person_id: int | None = None, **changes) -> int:
        row = {"person_id": person_id or self.person_id} | DRAFT | changes
        return _insert(self.conn, "request", row)

    def approved(self, **changes) -> int:
        return self.request(**({"status": "approved"} | APPROVAL | changes))

    def letter(self, person_id: int | None = None, **changes) -> int:
        row = {"person_id": person_id or self.person_id} | LETTER | changes
        return _insert(self.conn, "letter", row)

    def count(self, table: str) -> int:
        (count,) = self.conn.execute(f"SELECT count(*) FROM {table}").fetchone()
        return count


class RequestTableTest(LedgerTestCase):
    """A request is a derived draft, an approved request or a sent one (KTD1)."""

    def test_each_status_is_stored_with_the_columns_it_needs(self) -> None:
        letter_id = self.letter()
        rows = {
            RequestStatus.DRAFT: DRAFT,
            RequestStatus.APPROVED: DRAFT | {"status": "approved"} | APPROVAL,
            RequestStatus.SENT: DRAFT | {"status": "sent", "letter_id": letter_id} | APPROVAL,
        }
        for status, row in rows.items():
            with self.subTest(status):
                # One law per status, so the three rows are no second open request.
                request_id = self.request(**(row | {"law": status}))

                stored = self.conn.execute(
                    "SELECT trigger, status, approved_at, letter_id FROM request WHERE id = ?",
                    (request_id,),
                ).fetchone()
                self.assertEqual(
                    stored,
                    (Trigger.DERIVED, status, row.get("approved_at"), row.get("letter_id")),
                )

    def test_an_approved_request_may_link_to_its_letter_while_it_is_sent(self) -> None:
        self.approved(letter_id=self.letter(state="sending", sent_at=None))

        self.assertEqual(self.count("request"), 1)

    def test_a_trigger_or_status_outside_the_lists_fails(self) -> None:
        cases = {
            "trigger manual": {"trigger": "manual"},
            "trigger evidence": {"trigger": "evidence"},
            "status withdrawn": {"status": "withdrawn"},
            "basis unknown_region": {"basis": "unknown_region"},
        }
        for name, changes in cases.items():
            with (
                self.subTest(name),
                self.assertRaisesRegex(sqlite3.IntegrityError, "^CHECK constraint failed"),
            ):
                self.request(**changes)

        self.assertEqual(self.count("request"), 0)

    def test_a_draft_with_any_approval_column_or_a_letter_fails(self) -> None:
        letter_id = self.letter()
        for column, value in (APPROVAL | {"letter_id": letter_id}).items():
            with (
                self.subTest(column),
                self.assertRaisesRegex(sqlite3.IntegrityError, "^CHECK constraint failed"),
            ):
                self.request(**{column: value})

        self.assertEqual(self.count("request"), 0)

    def test_an_approved_or_sent_request_missing_any_approval_column_fails(self) -> None:
        letter_id = self.letter()
        for status in ("approved", "sent"):
            for column in APPROVAL:
                with (
                    self.subTest(status=status, missing=column),
                    self.assertRaisesRegex(sqlite3.IntegrityError, "^CHECK constraint failed"),
                ):
                    self.approved(status=status, letter_id=letter_id, **{column: None})

        self.assertEqual(self.count("request"), 0)

    def test_a_sent_request_without_a_letter_fails(self) -> None:
        with self.assertRaisesRegex(sqlite3.IntegrityError, "^CHECK constraint failed"):
            self.approved(status="sent")

    def test_rounds_and_previous_requests_go_together(self) -> None:
        earlier = self.request()
        cases = {
            "round 2 without previous_id": {"round": 2},
            "round 1 with previous_id": {"previous_id": earlier},
        }
        for name, changes in cases.items():
            with (
                self.subTest(name),
                self.assertRaisesRegex(sqlite3.IntegrityError, "^CHECK constraint failed"),
            ):
                self.request(broker_key=f"other-{name}", **changes)

        self.request(broker_key="ca-1001", round=2, previous_id=earlier)
        self.assertEqual(self.count("request"), 2)

    def test_a_second_open_request_for_the_same_broker_and_law_fails(self) -> None:
        open_rows = {"draft": {}, "approved": {"status": "approved"} | APPROVAL}
        for first, first_row in open_rows.items():
            for second, second_row in open_rows.items():
                with self.subTest(first=first, second=second):
                    self.conn.execute("DELETE FROM request")
                    self.request(**first_row)

                    with self.assertRaisesRegex(sqlite3.IntegrityError, "^UNIQUE constraint"):
                        self.request(**(second_row | {"regions": '["eu","uk"]'}))
                    self.request(**(second_row | {"law": "ccpa"}))

    def test_a_sent_request_leaves_room_for_the_next_draft(self) -> None:
        sent = self.approved(status="sent", letter_id=self.letter())

        self.request(round=2, previous_id=sent)
        self.approved(broker_key="ca-1001")
        self.request(broker_key="ca-1001", law="ccpa")

        self.assertEqual(self.count("request"), 4)

    def test_a_request_cannot_link_to_a_letter_of_another_person_or_broker(self) -> None:
        max_id = people.add_person(self.conn, "Max Muster", now=NOW)
        letters = {
            "another person": self.letter(max_id),
            "another broker": self.letter(
                broker_key="ca-1001", reference="DBS-0002", message_id="<0002@example.org>"
            ),
        }
        for name, letter_id in letters.items():
            with (
                self.subTest(name),
                self.assertRaisesRegex(sqlite3.IntegrityError, "^FOREIGN KEY constraint failed"),
            ):
                self.approved(letter_id=letter_id)

        self.assertEqual(self.count("request"), 0)

    def test_a_linked_letter_cannot_be_deleted_until_the_link_is_cleared(self) -> None:
        letter_id = self.letter(state="sending", sent_at=None)
        request_id = self.approved(letter_id=letter_id)

        with self.assertRaisesRegex(sqlite3.IntegrityError, "^FOREIGN KEY constraint failed"):
            self.conn.execute("DELETE FROM letter WHERE id = ?", (letter_id,))
        self.conn.execute("UPDATE request SET letter_id = NULL WHERE id = ?", (request_id,))
        self.conn.execute("DELETE FROM letter WHERE id = ?", (letter_id,))

        self.assertEqual((self.count("letter"), self.count("request")), (0, 1))


class LetterTableTest(LedgerTestCase):
    """A letter keeps what went out and in which state (KTD1, R17, R18)."""

    STATE_COLUMNS = {
        LetterState.SENDING: {"sent_at": None},
        LetterState.SENT: {},
        LetterState.UNKNOWN: {"sent_at": None},
        LetterState.REFUSED: {"sent_at": None, "smtp_code": "550"},
        LetterState.SUPERSEDED: {"sent_at": None},
    }

    def test_every_state_is_stored(self) -> None:
        for number, state in enumerate(LetterState):
            self.letter(
                state=state,
                reference=f"DBS-{number}",
                message_id=f"<{number}@example.org>",
                **self.STATE_COLUMNS[state],
            )

        self.assertEqual(
            self.conn.execute("SELECT state FROM letter ORDER BY id").fetchall(),
            [(state.value,) for state in LetterState],
        )

    def test_a_state_outside_the_list_fails(self) -> None:
        with self.assertRaisesRegex(sqlite3.IntegrityError, "^CHECK constraint failed"):
            self.letter(state="bounced", sent_at=None)

    def test_sent_at_is_set_exactly_for_a_sent_letter(self) -> None:
        cases = {"sent without sent_at": {"sent_at": None}} | {
            f"{state} with sent_at": columns | {"state": state, "sent_at": LETTER["sent_at"]}
            for state, columns in self.STATE_COLUMNS.items()
            if state is not LetterState.SENT
        }
        for name, changes in cases.items():
            with (
                self.subTest(name),
                self.assertRaisesRegex(sqlite3.IntegrityError, "^CHECK constraint failed"),
            ):
                self.letter(**changes)

        self.assertEqual(self.count("letter"), 0)

    def test_a_refused_letter_without_smtp_code_fails(self) -> None:
        with self.assertRaisesRegex(sqlite3.IntegrityError, "^CHECK constraint failed"):
            self.letter(state="refused", sent_at=None)

    def test_two_letters_with_the_same_reference_or_message_id_fail(self) -> None:
        self.letter()
        for column in ("reference", "message_id"):
            with (
                self.subTest(column),
                self.assertRaisesRegex(sqlite3.IntegrityError, "^UNIQUE constraint failed"),
            ):
                self.letter(
                    **{"reference": "DBS-0002", "message_id": "<0002@example.org>"}
                    | {column: LETTER[column]}
                )

        self.assertEqual(self.count("letter"), 1)

    def test_a_second_letter_in_sending_fails(self) -> None:
        self.letter(state="sending", sent_at=None)

        with self.assertRaisesRegex(sqlite3.IntegrityError, "^UNIQUE constraint failed"):
            self.letter(
                state="sending",
                sent_at=None,
                broker_key="ca-1001",
                reference="DBS-0002",
                message_id="<0002@example.org>",
            )


class EmailCodeTableTest(LedgerTestCase):
    """One code per address, its MAC and expiry only once it is sent (KTD1, KTD8)."""

    def setUp(self) -> None:
        super().setUp()
        address = people.parse_email("erika@example.org")
        self.identity_id = people.add_identity(self.conn, self.person_id, address, now=NOW).id

    def code(self, **changes) -> None:
        _insert(self.conn, "email_code", {"identity_id": self.identity_id} | CODE | changes)

    def test_every_state_is_stored(self) -> None:
        columns = {
            CodeState.QUEUED: {"mac": None, "expires_at": None},
            CodeState.SENT: {},
        }
        for state in CodeState:
            with self.subTest(state):
                self.conn.execute("DELETE FROM email_code")
                self.code(state=state, **columns[state])

                self.assertEqual(self.count("email_code"), 1)

    def test_rows_outside_the_rules_fail(self) -> None:
        cases = {
            "attempts_left 6": {"attempts_left": 6},
            "attempts_left -1": {"attempts_left": -1},
            "sent without mac": {"mac": None},
            "sent without expiry": {"expires_at": None},
            "queued with mac": {"state": "queued", "expires_at": None},
            "queued with expiry": {"state": "queued", "mac": None},
            "state confirmed": {"state": "confirmed"},
        }
        for name, changes in cases.items():
            with (
                self.subTest(name),
                self.assertRaisesRegex(sqlite3.IntegrityError, "^CHECK constraint failed"),
            ):
                self.code(**changes)

        self.assertEqual(self.count("email_code"), 0)

    def test_attempts_run_from_five_to_zero(self) -> None:
        self.code(attempts_left=5)

        self.conn.execute("UPDATE email_code SET attempts_left = 0")

        self.assertEqual(self.conn.execute("SELECT attempts_left FROM email_code").fetchone(), (0,))

    def test_one_code_per_address(self) -> None:
        self.code()

        with self.assertRaisesRegex(sqlite3.IntegrityError, "^UNIQUE constraint failed"):
            self.code(state="queued", mac=None, expires_at=None)

    def test_deleting_the_address_deletes_its_code(self) -> None:
        self.code()

        self.conn.execute("DELETE FROM identity WHERE id = ?", (self.identity_id,))

        self.assertEqual(self.count("email_code"), 0)


class SendLedgerTest(LedgerTestCase):
    """The send budget, the pause and the brokers ever written to carry no person (KTD1)."""

    def test_a_log_row_names_owner_and_address_hash_exactly_for_codes(self) -> None:
        cases = {
            "code without owner": CODE_LOG | {"owner_user_id": None},
            "code without address hash": CODE_LOG | {"address_sha": None},
            "letter with owner": LETTER_LOG | {"owner_user_id": "user-a"},
            "letter with address hash": LETTER_LOG | {"address_sha": "d" * 64},
            "kind notice": LETTER_LOG | {"kind": "notice"},
        }
        for name, row in cases.items():
            with (
                self.subTest(name),
                self.assertRaisesRegex(sqlite3.IntegrityError, "^CHECK constraint failed"),
            ):
                _insert(self.conn, "send_log", row)

        _insert(self.conn, "send_log", CODE_LOG)
        _insert(self.conn, "send_log", LETTER_LOG)
        self.assertEqual(self.count("send_log"), 2)

    def test_there_is_at_most_one_pause_and_it_is_replaced_in_place(self) -> None:
        pause = {"until": "2026-12-18T10:00:00+00:00", "reason": "quota"}
        _insert(self.conn, "send_pause", pause)

        with self.assertRaisesRegex(sqlite3.IntegrityError, "^CHECK constraint failed"):
            _insert(self.conn, "send_pause", pause | {"reason": "spam"})
        self.conn.execute(
            "INSERT INTO send_pause (id, until, reason) VALUES (1, 'x', 'spam')"
            " ON CONFLICT (id) DO UPDATE SET until = excluded.until, reason = excluded.reason"
        )
        self.assertEqual(
            self.conn.execute("SELECT * FROM send_pause").fetchall(), [(1, "x", "spam")]
        )

    def test_a_pause_reason_outside_the_list_fails(self) -> None:
        for reason in ("quota", "rate_limited", "spam"):
            self.conn.execute("DELETE FROM send_pause")
            _insert(self.conn, "send_pause", {"until": "x", "reason": reason})

        with self.assertRaisesRegex(sqlite3.IntegrityError, "^CHECK constraint failed"):
            self.conn.execute("UPDATE send_pause SET reason = 'login_refused'")

    def test_one_contacted_row_per_broker(self) -> None:
        _insert(self.conn, "contacted_broker", {"broker_key": "ca-1000", "first_sent_at": "x"})

        with self.assertRaisesRegex(sqlite3.IntegrityError, "^UNIQUE constraint failed"):
            _insert(self.conn, "contacted_broker", {"broker_key": "ca-1000", "first_sent_at": "y"})


def _fill_ledger(conn: sqlite3.Connection, person_id: int) -> dict[str, list[tuple]]:
    """Give the person a sent request with its letter, a draft and a code.

    Also writes the ledgers that carry no person. Returns every row of the ledger
    tables a person delete must leave alone.
    """
    address = people.parse_email("erika.sent@example.org")
    identity_id = people.add_identity(conn, person_id, address, now=NOW).id
    _insert(conn, "email_code", {"identity_id": identity_id} | CODE)
    letter_id = _insert(conn, "letter", {"person_id": person_id} | LETTER)
    sent = {"status": "sent", "letter_id": letter_id}
    _insert(conn, "request", {"person_id": person_id} | DRAFT | sent | APPROVAL)
    _insert(conn, "request", {"person_id": person_id} | DRAFT | {"law": "ccpa"})
    _insert(conn, "contacted_broker", {"broker_key": "ca-1000", "first_sent_at": "x"})
    _insert(conn, "send_log", CODE_LOG)
    _insert(conn, "send_log", LETTER_LOG)
    return {
        table: conn.execute(f"SELECT * FROM {table}").fetchall()
        for table in ("contacted_broker", "send_log")
    }


class DeletePersonTest(LedgerTestCase):
    """Covers R18: a person's letters go with them, the broker ledger stays."""

    def test_deleting_a_person_with_a_sent_letter_keeps_the_ledgers(self) -> None:
        ledgers = _fill_ledger(self.conn, self.person_id)

        people.delete_person(self.conn, self.person_id)

        for table in ("request", "letter", "email_code"):
            with self.subTest(table):
                self.assertEqual(self.count(table), 0)
        for table, rows in ledgers.items():
            with self.subTest(table):
                self.assertEqual(self.conn.execute(f"SELECT * FROM {table}").fetchall(), rows)


FOLLOWUP = {
    "kind": "reminder",
    "state": "queued",
    "message_id": "<f0001@example.org>",
    "created_at": "2027-01-20T09:00:00+00:00",
    "sent_at": None,
}
REPLY = {
    "id_sha": "e" * 64,
    "followup_id": None,
    "class": "receipt",
    "folder_role": "main",
    "received_at": "2026-12-18T09:00:00+00:00",
}
OUTCOME = {"state": "waiting", "deadline_at": "2027-01-18T00:00:00+00:00"}


class ReplyLedgerTestCase(LedgerTestCase):
    """Erika with one sent letter, for the reply, outcome and follow-up tables (KTD3)."""

    def setUp(self) -> None:
        super().setUp()
        self.letter_id = self.letter()

    def followup(self, letter_id: int | None = None, **changes) -> int:
        row = {"letter_id": letter_id or self.letter_id} | FOLLOWUP | changes
        return _insert(self.conn, "followup", row)

    def reply(self, letter_id: int | None = None, **changes) -> None:
        _insert(self.conn, "reply", {"letter_id": letter_id or self.letter_id} | REPLY | changes)

    def outcome(self, letter_id: int | None = None, **changes) -> None:
        row = {"letter_id": letter_id or self.letter_id} | OUTCOME | changes
        _insert(self.conn, "outcome", row)

    def other_letter(self) -> int:
        return self.letter(
            broker_key="ca-1001", reference="DBS-0002", message_id="<0002@example.org>"
        )


class FollowupTableTest(ReplyLedgerTestCase):
    """Each follow-up kind exists at most once per letter, and one is sent at a time (R14)."""

    def test_every_kind_and_state_is_stored(self) -> None:
        for kind in FollowupKind:
            self.followup(kind=kind, message_id=f"<{kind}@example.org>")
        self.assertEqual(self.count("followup"), len(FollowupKind))
        for state in FollowupState:
            with self.subTest(state):
                self.conn.execute("DELETE FROM followup")
                sent_at = "2027-01-20T09:05:00+00:00" if state is FollowupState.SENT else None
                self.followup(state=state, sent_at=sent_at)

                self.assertEqual(self.count("followup"), 1)

    def test_a_kind_or_state_outside_the_lists_fails(self) -> None:
        cases = {
            "kind letter": {"kind": "letter"},
            "kind notice": {"kind": "notice"},
            "state superseded": {"state": "superseded"},
            "state bounced": {"state": "bounced"},
        }
        for name, changes in cases.items():
            with (
                self.subTest(name),
                self.assertRaisesRegex(sqlite3.IntegrityError, "^CHECK constraint failed"),
            ):
                self.followup(**changes)

        self.assertEqual(self.count("followup"), 0)

    def test_sent_at_is_set_exactly_for_a_sent_followup(self) -> None:
        cases = {"sent without sent_at": {"state": "sent"}} | {
            f"{state} with sent_at": {"state": state, "sent_at": "2027-01-20T09:05:00+00:00"}
            for state in FollowupState
            if state is not FollowupState.SENT
        }
        for name, changes in cases.items():
            with (
                self.subTest(name),
                self.assertRaisesRegex(sqlite3.IntegrityError, "^CHECK constraint failed"),
            ):
                self.followup(**changes)

        self.assertEqual(self.count("followup"), 0)

    def test_a_second_followup_of_the_same_kind_for_one_letter_fails(self) -> None:
        self.followup(state="refused")

        with self.assertRaisesRegex(sqlite3.IntegrityError, "^UNIQUE constraint failed"):
            self.followup(message_id="<f0002@example.org>")
        self.followup(kind="rebuttal", message_id="<f0002@example.org>")
        self.followup(self.other_letter(), message_id="<f0003@example.org>")

        self.assertEqual(self.count("followup"), 3)

    def test_two_followups_with_the_same_message_id_fail(self) -> None:
        self.followup()

        with self.assertRaisesRegex(sqlite3.IntegrityError, "^UNIQUE constraint failed"):
            self.followup(kind="rebuttal")

    def test_a_second_followup_in_sending_fails(self) -> None:
        self.followup(state="sending")

        with self.assertRaisesRegex(sqlite3.IntegrityError, "^UNIQUE constraint failed"):
            self.followup(self.other_letter(), state="sending", message_id="<f0002@example.org>")

    def test_queued_followups_have_an_index(self) -> None:
        plan = self.conn.execute(
            "EXPLAIN QUERY PLAN SELECT id FROM followup WHERE state = 'queued'"
        ).fetchall()

        self.assertIn("INDEX followup_queued", " ".join(row[-1] for row in plan))


class ReplyTableTest(ReplyLedgerTestCase):
    """A reply is a hashed key, its letter, class, folder and time, and nothing else (R4, R6)."""

    def test_every_class_and_folder_role_is_stored(self) -> None:
        for number, reply_class in enumerate(ReplyClass):
            self.reply(id_sha=f"{number:064x}", **{"class": reply_class})
        self.reply(id_sha="f" * 64, folder_role=FolderRole.JUNK)

        self.assertEqual(
            self.conn.execute("SELECT class FROM reply ORDER BY id_sha").fetchall(),
            [(reply_class.value,) for reply_class in ReplyClass] + [("receipt",)],
        )

    def test_a_class_folder_or_key_outside_the_rules_fails(self) -> None:
        cases = {
            "class bounce": {"class": "bounce"},
            "class auto_reply": {"class": "auto_reply"},
            "folder sent": {"folder_role": "sent"},
            "raw message id as key": {"id_sha": "<reply-1@broker.example.org>"},
            "upper-case hash": {"id_sha": "E" * 64},
            "short hash": {"id_sha": "e" * 63},
        }
        for name, changes in cases.items():
            with (
                self.subTest(name),
                self.assertRaisesRegex(sqlite3.IntegrityError, "^CHECK constraint failed"),
            ):
                self.reply(**changes)

        self.assertEqual(self.count("reply"), 0)

    def test_the_same_mail_is_ledgered_once(self) -> None:
        self.reply()

        with self.assertRaisesRegex(sqlite3.IntegrityError, "^UNIQUE constraint failed"):
            self.reply(**{"class": "deleted"})

    def test_a_reply_names_only_a_followup_of_its_own_letter(self) -> None:
        own = self.followup(kind="resend")
        foreign = self.followup(self.other_letter(), kind="resend", message_id="<f2@example.org>")

        with self.assertRaisesRegex(sqlite3.IntegrityError, "^FOREIGN KEY constraint failed"):
            self.reply(followup_id=foreign, **{"class": "bounce_gone"})
        self.reply(followup_id=own, **{"class": "bounce_gone"})

        self.assertEqual(self.conn.execute("SELECT followup_id FROM reply").fetchall(), [(own,)])


class OutcomeTableTest(ReplyLedgerTestCase):
    """One outcome per letter, with its deadline and 0/1 flags (R9, R20)."""

    FLAGS = (
        "extended",
        "counted_answered",
        "counted_deleted",
        "counted_no_data",
        "counted_refused",
        "counted_undeliverable",
    )

    def test_every_state_is_stored_and_flags_start_at_zero(self) -> None:
        for state in OutcomeState:
            with self.subTest(state):
                self.conn.execute("DELETE FROM outcome")
                self.outcome(state=state)

                row = self.conn.execute(
                    f"SELECT state, rebutted_at, reminded_at, {', '.join(self.FLAGS)} FROM outcome"
                ).fetchone()
                self.assertEqual(row, (state.value, None, None, *[0] * len(self.FLAGS)))

    def test_rows_outside_the_rules_fail(self) -> None:
        cases = {"state success": {"state": "success"}, "state sent": {"state": "sent"}} | {
            f"{flag} 2": {flag: 2} for flag in self.FLAGS
        }
        for name, changes in cases.items():
            with (
                self.subTest(name),
                self.assertRaisesRegex(sqlite3.IntegrityError, "^CHECK constraint failed"),
            ):
                self.outcome(**changes)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "^NOT NULL constraint failed"):
            self.outcome(deadline_at=None)

        self.assertEqual(self.count("outcome"), 0)

    def test_one_outcome_per_letter(self) -> None:
        self.outcome()

        with self.assertRaisesRegex(sqlite3.IntegrityError, "^UNIQUE constraint failed"):
            self.outcome(state="receipt")


class MetricTotalTableTest(StoreTestCase):
    """A counter is one row per name and never below zero (R20)."""

    def test_one_row_per_name_and_never_negative(self) -> None:
        _insert(self.conn, "metric_total", {"name": "letters_sent", "value": 0})

        with self.assertRaisesRegex(sqlite3.IntegrityError, "^UNIQUE constraint failed"):
            _insert(self.conn, "metric_total", {"name": "letters_sent", "value": 1})
        with self.assertRaisesRegex(sqlite3.IntegrityError, "^CHECK constraint failed"):
            self.conn.execute("UPDATE metric_total SET value = value - 1")
        self.conn.execute("UPDATE metric_total SET value = value + 1")

        self.assertEqual(
            self.conn.execute("SELECT * FROM metric_total").fetchall(), [("letters_sent", 1)]
        )


class SkippedMailTableTest(StoreTestCase):
    """An ambiguous broker mail is a hashed key and a time, once each (AE8)."""

    def insert(self, id_sha: str) -> None:
        _insert(self.conn, "skipped_mail", {"id_sha": id_sha, "seen_at": "2026-12-18T09:00:00"})

    def test_a_key_of_another_shape_fails_and_a_key_is_stored_once(self) -> None:
        for bad in ("<mail-1@broker.example>", "E" * 64, "e" * 63):
            with (
                self.subTest(bad),
                self.assertRaisesRegex(sqlite3.IntegrityError, "^CHECK constraint failed"),
            ):
                self.insert(bad)
        self.insert("e" * 64)

        with self.assertRaisesRegex(sqlite3.IntegrityError, "^UNIQUE constraint failed"):
            self.insert("e" * 64)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM skipped_mail").fetchone(), (1,))


class EnumMatchesCheckTest(StoreTestCase):
    """Each StrEnum of migration 8 lists exactly what its column's CHECK allows."""

    def check_list(self, table: str, column: str) -> set[str]:
        (sql,) = self.conn.execute(
            "SELECT sql FROM sqlite_schema WHERE type = 'table' AND name = ?", (table,)
        ).fetchone()
        match = re.search(rf"\b{column} TEXT NOT NULL\s+CHECK \({column} IN \(([^)]*)\)\)", sql)
        assert match is not None, f"no CHECK list for {table}.{column}"
        return {item.strip().strip("'") for item in match.group(1).split(",")}

    def test_every_enum_equals_its_check_list(self) -> None:
        cases = {
            ("reply", "class"): ReplyClass,
            ("reply", "folder_role"): FolderRole,
            ("outcome", "state"): OutcomeState,
            ("followup", "kind"): FollowupKind,
            ("followup", "state"): FollowupState,
        }
        for (table, column), enum in cases.items():
            with self.subTest(f"{table}.{column}"):
                self.assertEqual(self.check_list(table, column), {member.value for member in enum})


class DeletePersonRepliesTest(ReplyLedgerTestCase):
    """Covers R20: a person's replies, outcomes and follow-ups go, the counters stay."""

    def test_deleting_a_person_removes_their_reply_rows_and_keeps_metric_totals(self) -> None:
        max_id = people.add_person(self.conn, "Max Muster", now=NOW)
        max_letter = self.letter(
            max_id, broker_key="ca-1001", reference="DBS-0002", message_id="<0002@example.org>"
        )
        for letter_id, number in ((self.letter_id, 1), (max_letter, 2)):
            resend = self.followup(letter_id, kind="resend", message_id=f"<f{number}@example.org>")
            self.reply(letter_id, id_sha=f"{number:064x}")
            self.reply(letter_id, id_sha=f"{number + 10:064x}", followup_id=resend)
            self.outcome(letter_id)
        _insert(self.conn, "metric_total", {"name": "letters_sent", "value": 2})
        _insert(self.conn, "metric_total", {"name": "letters_answered", "value": 2})
        totals = self.conn.execute("SELECT * FROM metric_total ORDER BY name").fetchall()

        people.delete_person(self.conn, self.person_id)

        for table, expected in (("followup", 1), ("reply", 2), ("outcome", 1)):
            with self.subTest(table):
                self.assertEqual(
                    self.conn.execute(f"SELECT DISTINCT letter_id FROM {table}").fetchall(),
                    [(max_letter,)],
                )
                self.assertEqual(self.count(table), expected)
        self.assertEqual(
            self.conn.execute("SELECT * FROM metric_total ORDER BY name").fetchall(), totals
        )
        self.assertEqual(self.conn.execute("PRAGMA foreign_key_check").fetchall(), [])


class UpgradeFromSevenTest(unittest.TestCase):
    """A database written by Slice 6a (schema version 7) gains replies, outcomes and follow-ups."""

    SENT = "'2026-12-10T09:01:00+00:00'"
    APPROVED = "'2026-12-09T09:00:00+00:00', 'privacy@a.example.org', 'aa', 'bb'"
    ROWS = f"""
        INSERT INTO person VALUES (1, 'Erika Muster', '2026-12-01T09:00:00+00:00', 'a',
            '0123456789ab');
        INSERT INTO person VALUES (2, 'Max Muster', '2026-12-01T09:00:00+00:00', NULL,
            'abcdef012345');
        INSERT INTO letter VALUES (1, 1, 'ca-1000', 'privacy@a.example.org', 'work@example.org',
            '["gdpr"]', 'DBS-0001', '<0001@example.org>', 'sent', NULL,
            '2026-12-10T09:00:00+00:00', {SENT});
        INSERT INTO letter VALUES (2, 1, 'ca-1001', 'privacy@b.example.org', 'work@example.org',
            '["gdpr"]', 'DBS-0002', '<0002@example.org>', 'sending', NULL,
            '2026-12-10T09:00:00+00:00', NULL);
        INSERT INTO letter VALUES (3, 1, 'ca-1002', 'privacy@c.example.org', 'work@example.org',
            '["gdpr"]', 'DBS-0003', '<0003@example.org>', 'unknown', NULL,
            '2026-12-10T09:00:00+00:00', NULL);
        INSERT INTO letter VALUES (4, 2, 'ca-1000', 'privacy@a.example.org', 'work@example.org',
            '["ccpa"]', 'DBS-0004', '<0004@example.org>', 'refused', '550',
            '2026-12-10T09:00:00+00:00', NULL);
        INSERT INTO letter VALUES (5, 2, 'ca-1001', 'privacy@b.example.org', 'work@example.org',
            '["ccpa"]', 'DBS-0005', '<0005@example.org>', 'superseded', NULL,
            '2026-12-10T09:00:00+00:00', NULL);
        INSERT INTO request VALUES (1, 1, 'ca-1000', 'gdpr', 'statutory', '["eu"]', 1, NULL,
            'derived', 'sent', '2026-12-08T09:00:00+00:00', {APPROVED}, 1);
        INSERT INTO request VALUES (2, 1, 'ca-1000', 'gdpr', 'statutory', '["eu"]', 2, 1,
            'derived', 'draft', '2026-12-11T09:00:00+00:00', NULL, NULL, NULL, NULL, NULL);
        INSERT INTO request VALUES (3, 1, 'ca-1001', 'gdpr', 'statutory', '["eu"]', 1, NULL,
            'derived', 'approved', '2026-12-08T09:00:00+00:00', {APPROVED}, 2);
        INSERT INTO request VALUES (4, 1, 'ca-1002', 'gdpr', 'statutory', '["eu"]', 1, NULL,
            'derived', 'approved', '2026-12-08T09:00:00+00:00', {APPROVED}, 3);
        INSERT INTO request VALUES (5, 2, 'ca-1000', 'ccpa', 'voluntary', '["california"]', 1,
            NULL, 'derived', 'approved', '2026-12-08T09:00:00+00:00', {APPROVED}, NULL);
        INSERT INTO send_log VALUES (1, 'letter', {SENT}, NULL, NULL);
        INSERT INTO contacted_broker VALUES ('ca-1000', {SENT});
    """
    KEPT = ("letter", "send_log", "contacted_broker")

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "slice6a.sqlite3"
        with closing(sqlite3.connect(path, autocommit=True)) as v7:
            v7.executescript("".join(store._MIGRATIONS[:7]))
            v7.execute("PRAGMA user_version = 7")
            v7.executescript(self.ROWS)
            self.before = {
                table: v7.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
                for table in (*self.KEPT, "person", "request")
            }
        self.conn = store.connect(path)
        self.addCleanup(self.conn.close)

    def rows(self, table: str) -> list[tuple]:
        return self.conn.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()

    def test_every_row_survives_and_references_stay_intact(self) -> None:
        self.assertEqual(self.conn.execute("PRAGMA user_version").fetchone(), (9,))
        self.assertEqual(self.conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(
            {state for (state,) in self.conn.execute("SELECT state FROM letter")}, set(LetterState)
        )
        for table in self.KEPT:
            with self.subTest(table):
                after = self.rows(table)
                if table == "letter":
                    # Migration 9 adds redirect_to, empty for every letter.
                    self.assertEqual({row[-1] for row in after}, {None})
                    after = [row[:-1] for row in after]
                self.assertEqual(after, self.before[table])

    def test_people_continue_and_no_request_counts_as_continued_or_notified(self) -> None:
        person = self.rows("person")
        request = self.rows("request")

        self.assertEqual([row[:-1] for row in person], self.before["person"])
        self.assertEqual({row[-1] for row in person}, {1})
        self.assertEqual([row[:-2] for row in request], self.before["request"])
        self.assertEqual({row[-2:] for row in request}, {(0, None)})

    def test_the_new_tables_start_empty(self) -> None:
        for table in ("reply", "outcome", "followup", "metric_total"):
            with self.subTest(table):
                self.assertEqual(self.rows(table), [])

    def test_the_new_flags_accept_only_zero_and_one(self) -> None:
        for statement in (
            "UPDATE person SET continue_approval = 2",
            "UPDATE request SET continued = -1",
        ):
            with (
                self.subTest(statement),
                self.assertRaisesRegex(sqlite3.IntegrityError, "^CHECK constraint failed"),
            ):
                self.conn.execute(statement)
        self.conn.execute("UPDATE person SET continue_approval = 0 WHERE id = 2")
        self.conn.execute("UPDATE request SET continued = 1 WHERE id = 5")


class UpgradeFromEightTest(unittest.TestCase):
    """A database written by Slice 6b (schema version 8) learns redirects, keeping every reply."""

    ROWS = """
        INSERT INTO followup VALUES (1, 1, 'rebuttal', 'sent', '<f1@example.org>',
            '2026-12-11T09:00:00+00:00', '2026-12-11T09:01:00+00:00');
        INSERT INTO followup VALUES (2, 1, 'reminder', 'queued', '<f2@example.org>',
            '2026-12-12T09:00:00+00:00', NULL);
        INSERT INTO reply VALUES (printf('%064d', 1), 1, NULL, 'demand', 'main',
            '2026-12-10T18:00:00+00:00');
        INSERT INTO reply VALUES (printf('%064d', 2), 1, 1, 'answered', 'junk',
            '2026-12-11T18:00:00+00:00');
        INSERT INTO outcome VALUES (1, 'rebutted', '2027-01-10T09:01:00+00:00', 0,
            '2026-12-11T09:01:00+00:00', NULL, 1, 0, 0, 0, 0);
        INSERT INTO metric_total VALUES ('answered', 1);
    """

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "slice6b.sqlite3"
        with closing(sqlite3.connect(path, autocommit=True)) as v8:
            v8.execute("PRAGMA foreign_keys = ON")
            v8.executescript("".join(store._MIGRATIONS[:7]))
            v8.executescript(UpgradeFromSevenTest.ROWS)
            v8.executescript(store._MIGRATIONS[7])
            v8.execute("PRAGMA user_version = 8")
            v8.executescript(self.ROWS)
            self.before = {
                table: v8.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
                for table in ("followup", "reply", "outcome", "letter", "metric_total")
            }
        self.conn = store.connect(path)
        self.addCleanup(self.conn.close)

    def rows(self, table: str) -> list[tuple]:
        return self.conn.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()

    def test_every_reply_follow_up_and_outcome_survives(self) -> None:
        self.assertEqual(self.conn.execute("PRAGMA user_version").fetchone(), (9,))
        self.assertEqual(self.conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(self.rows("followup"), self.before["followup"])
        self.assertEqual(self.rows("reply"), self.before["reply"])
        self.assertEqual(self.rows("metric_total"), self.before["metric_total"])
        (outcome,) = self.rows("outcome")
        # redirected_at comes in after rebutted_at, empty.
        self.assertEqual(outcome[:5] + outcome[6:], self.before["outcome"][0])
        self.assertIsNone(outcome[5])
        self.assertEqual([row[:-1] for row in self.rows("letter")], self.before["letter"])
        self.assertEqual({row[-1] for row in self.rows("letter")}, {None})
        self.assertEqual(self.rows("broker_address"), [])

    def test_a_reply_still_goes_with_its_follow_up(self) -> None:
        """The rebuilt reply references the renamed followup, not the dropped one."""
        self.conn.execute("DELETE FROM followup WHERE id = 1")

        self.assertEqual([row[2] for row in self.rows("reply")], [None])

    def test_a_redirect_can_be_stored(self) -> None:
        self.conn.execute(
            "INSERT INTO followup VALUES (3, 1, 'redirect', 'queued', '<f3@example.org>',"
            " '2026-12-13T09:00:00+00:00', NULL)"
        )
        self.conn.execute(
            "INSERT INTO reply VALUES (printf('%064d', 3), 1, NULL, 'redirect', 'main',"
            " '2026-12-13T08:00:00+00:00')"
        )
        self.conn.execute(
            "UPDATE outcome SET state = 'redirected', redirected_at = '2026-12-13T09:01:00+00:00'"
        )
        self.conn.execute("UPDATE letter SET redirect_to = 'dsar@a.example.org' WHERE id = 1")
        self.conn.execute(
            "INSERT INTO broker_address VALUES ('ca-1000', 'dsar@a.example.org',"
            " '2026-12-13T09:00:00+00:00')"
        )
        for statement in (
            "UPDATE followup SET kind = 'forward' WHERE id = 3",
            "UPDATE reply SET class = 'forward'",
            "UPDATE outcome SET state = 'forwarded'",
        ):
            with (
                self.subTest(statement),
                self.assertRaisesRegex(sqlite3.IntegrityError, "^CHECK constraint failed"),
            ):
                self.conn.execute(statement)


class UpgradeFromFiveTest(unittest.TestCase):
    """A database written by Slice 5's first units (schema version 5) gains keys and a ledger."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "slice5.sqlite3"
        with closing(sqlite3.connect(self.path, autocommit=True)) as v5:
            v5.executescript("".join(store._MIGRATIONS[:5]))
            v5.execute("PRAGMA user_version = 5")
            v5.executescript(
                """
                INSERT INTO person VALUES (1, 'Erika Muster', '2026-12-01T09:00:00+00:00', 'a');
                INSERT INTO person VALUES (2, 'Max Muster', '2026-12-01T09:00:00+00:00', 'b');
                INSERT INTO person VALUES (3, 'Cli Person', '2026-12-01T09:00:00+00:00', NULL);
                INSERT INTO identity VALUES (1, 1, 'email', 'erika@example.org',
                    'erika@example.org', 'current', '2026-12-02T09:00:00+00:00',
                    '2026-12-01T09:00:00+00:00');
                INSERT INTO identity VALUES (2, 2, 'email', 'max@example.org',
                    'max@example.org', 'current', NULL, '2026-12-01T09:00:00+00:00');
                INSERT INTO person_region VALUES (1, 'eu', '2026-12-01T09:00:00+00:00');
                INSERT INTO person_region VALUES (3, 'uk', '2026-12-01T09:00:00+00:00');
                INSERT INTO request VALUES (1, 1, 'ca-1000', 'gdpr', 'statutory', '["eu"]', 1,
                    NULL, 'manual', 'draft', '2026-12-01T09:00:00+00:00');
                INSERT INTO evidence VALUES ('work@example.org', 'ca-1000', 'main', 'a.example',
                    'website_domain', '2026-11-01T00:00:00+00:00', '2026-11-02T00:00:00+00:00');
                INSERT INTO evidence VALUES ('work@example.org', 'ca-1000', 'junk', 'a.example',
                    'website_domain', '2026-11-01T00:00:00+00:00', '2026-11-01T00:00:00+00:00');
                INSERT INTO evidence VALUES ('erika@example.org', 'ca-1001', 'main', 'b.example',
                    'contact_address', '2026-11-01T00:00:00+00:00', '2026-11-01T00:00:00+00:00');
                """
            )
            self.before = {table: v5.execute(query).fetchall() for table, query in self.QUERIES}

    # Migration 7 widens request and sets its trigger; UpgradeFromSixTest checks those.
    QUERIES = (
        *((table, f"SELECT * FROM {table}") for table in ("person", "identity", "person_region")),
        ("request", f"SELECT {SLICE_5_REQUEST_COLUMNS} FROM request"),
        ("evidence", "SELECT * FROM evidence"),
    )

    def test_rows_survive_and_each_person_gets_a_distinct_key(self) -> None:
        with closing(store.connect(self.path)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (9,))
            after = {table: conn.execute(query).fetchall() for table, query in self.QUERIES}
            keys = [row[-2] for row in after["person"]]
            after["person"] = [row[:-2] for row in after["person"]]

            self.assertEqual(after, self.before)
            self.assertEqual(len(set(keys)), 3)
            for key in keys:
                self.assertRegex(key, "^[0-9a-f]{12}$")
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_every_broker_with_evidence_is_already_notified_for_the_work_mailbox(self) -> None:
        """Covers R14: an upgrade announces no old finding."""
        before = datetime.now(UTC).replace(microsecond=0)
        with closing(store.connect(self.path)) as conn:
            rows = conn.execute(
                "SELECT person_id, broker_key, notified_at FROM notified_broker ORDER BY 2"
            ).fetchall()
        after = datetime.now(UTC)

        self.assertEqual([row[:2] for row in rows], [(None, "ca-1000"), (None, "ca-1001")])
        for *_, notified_at in rows:
            self.assertRegex(notified_at, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00$")
            self.assertTrue(before <= datetime.fromisoformat(notified_at) <= after)

    def test_a_confirmed_persons_old_evidence_is_still_pending_after_the_upgrade(self) -> None:
        """Pins today's behaviour: the upgrade baselines the work mailbox only.

        Erika's address was confirmed before the upgrade and old evidence (ca-1001) lies
        under it, so her first digest would announce it. This version has no evidence per
        person, so nothing reaches a phone yet. Slice 6 must baseline a person's scope when
        the address is confirmed (review RR3); this test then changes with it.
        """
        with closing(store.connect(self.path)) as conn:
            (ha_key,) = conn.execute("SELECT ha_key FROM person WHERE id = 1").fetchone()
            pending = ha_store.pending_notices(conn, mailbox_address="work@example.org")

        erika = PersonScope(ha_key=ha_key, name="Erika Muster")
        self.assertEqual(pending, (Notices(scope=erika, broker_keys=("ca-1001",)),))


class UpgradeFromSixTest(unittest.TestCase):
    """A database written by Slice 5 (schema version 6) gains approval, letters and ledgers."""

    KEPT = ("person", "identity", "person_region", "evidence", "notified_broker")
    ROWS = """
        INSERT INTO person VALUES (1, 'Erika Muster', '2026-12-01T09:00:00+00:00', 'a',
            '0123456789ab');
        INSERT INTO person VALUES (2, 'Max Muster', '2026-12-01T09:00:00+00:00', 'b',
            'abcdef012345');
        INSERT INTO identity VALUES (1, 1, 'email', 'erika@example.org', 'erika@example.org',
            'current', '2026-12-02T09:00:00+00:00', '2026-12-01T09:00:00+00:00');
        INSERT INTO identity VALUES (2, 2, 'email', 'max@example.org', 'max@example.org',
            'current', NULL, '2026-12-01T09:00:00+00:00');
        INSERT INTO person_region VALUES (1, 'eu', '2026-12-01T09:00:00+00:00');
        INSERT INTO person_region VALUES (1, 'california', '2026-12-01T09:00:00+00:00');
        INSERT INTO person_region VALUES (2, 'eu', '2026-12-01T09:00:00+00:00');
        INSERT INTO request VALUES (1, 1, 'ca-1000', 'gdpr', 'statutory', '["eu"]', 1, NULL,
            'manual', 'draft', '2026-12-03T09:00:00+00:00');
        INSERT INTO request VALUES (2, 1, 'ca-1000', 'ccpa', 'voluntary', '["california"]', 1,
            NULL, 'manual', 'draft', '2026-12-03T09:00:00+00:00');
        INSERT INTO request VALUES (3, 1, 'ca-1001', 'gdpr', 'statutory', '["eu"]', 2, 1,
            'manual', 'draft', '2026-12-04T09:00:00+00:00');
        INSERT INTO request VALUES (4, 2, 'ca-1000', 'gdpr', 'statutory', '["eu"]', 1, NULL,
            'manual', 'draft', '2026-12-05T09:00:00+00:00');
        INSERT INTO evidence VALUES ('erika@example.org', 'ca-1000', 'main', 'a.example',
            'website_domain', '2026-11-01T00:00:00+00:00', '2026-11-02T00:00:00+00:00');
        INSERT INTO evidence VALUES ('work@example.org', 'ca-1001', 'junk', 'b.example',
            'contact_address', '2026-11-01T00:00:00+00:00', '2026-11-01T00:00:00+00:00');
        INSERT INTO notified_broker VALUES (NULL, 'ca-1001', '2026-12-01T09:00:00+00:00');
        INSERT INTO notified_broker VALUES (1, 'ca-1000', '2026-12-02T09:00:00+00:00');
    """

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "slice5.sqlite3"

    def write_version_six(self, rows: str = ROWS) -> None:
        with closing(sqlite3.connect(self.path, autocommit=True)) as v6:
            v6.executescript("".join(store._MIGRATIONS[:6]))
            v6.execute("PRAGMA user_version = 6")
            v6.executescript(rows)
            self.before = {
                table: v6.execute(f"SELECT * FROM {table} ORDER BY 1, 2").fetchall()
                for table in (*self.KEPT, "request")
            }

    def upgraded(self) -> sqlite3.Connection:
        self.write_version_six()
        conn = store.connect(self.path)
        self.addCleanup(conn.close)
        return conn

    def test_every_draft_survives_as_a_derived_draft(self) -> None:
        conn = self.upgraded()

        self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (9,))
        self.assertEqual(
            conn.execute("SELECT * FROM request ORDER BY id").fetchall(),
            [
                (*row[:8], Trigger.DERIVED, RequestStatus.DRAFT, row[10], *[None] * 5, 0, None)
                for row in self.before["request"]
            ],
        )

    def test_persons_identities_regions_and_evidence_stay_intact(self) -> None:
        conn = self.upgraded()

        for table in self.KEPT:
            with self.subTest(table):
                after = conn.execute(f"SELECT * FROM {table} ORDER BY 1, 2").fetchall()
                if table == "person":
                    # Migration 8 adds continue_approval, on for every person.
                    self.assertEqual({row[-1] for row in after}, {1})
                    after = [row[:-1] for row in after]
                self.assertEqual(after, self.before[table])
        for table in ("letter", "contacted_broker", "email_code", "send_log", "send_pause"):
            with self.subTest(table):
                self.assertEqual(conn.execute(f"SELECT count(*) FROM {table}").fetchone(), (0,))

    def test_references_are_intact_and_name_the_renamed_table(self) -> None:
        conn = self.upgraded()

        self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        (sql,) = conn.execute("SELECT sql FROM sqlite_schema WHERE name = 'request'").fetchone()
        self.assertIn('REFERENCES "request" (id)', sql)
        self.assertNotIn("request_v2", sql)
        self.assertEqual(
            conn.execute(
                "SELECT name FROM sqlite_schema WHERE type = 'index' AND tbl_name = 'request'"
                " AND sql IS NOT NULL ORDER BY name"
            ).fetchall(),
            [("request_letter",), ("request_open",)],
        )

    def test_deleting_a_person_with_a_sent_letter_keeps_the_ledgers(self) -> None:
        conn = self.upgraded()
        person_id = people.add_person(conn, "Lena Muster", now=NOW)
        ledgers = _fill_ledger(conn, person_id)

        people.delete_person(conn, person_id)
        people.delete_person(conn, 1)

        self.assertEqual(conn.execute("SELECT id FROM request").fetchall(), [(4,)])
        self.assertEqual(conn.execute("SELECT count(*) FROM letter").fetchone(), (0,))
        self.assertEqual(conn.execute("SELECT count(*) FROM email_code").fetchone(), (0,))
        for table, rows in ledgers.items():
            with self.subTest(table):
                self.assertEqual(conn.execute(f"SELECT * FROM {table}").fetchall(), rows)

    def test_a_broken_reference_refuses_the_upgrade_and_keeps_version_six(self) -> None:
        # Written with foreign keys off, as a damaged file could be.
        orphan = """
            INSERT INTO identity VALUES (3, 99, 'email', 'ghost@example.org', 'ghost@example.org',
                'current', NULL, '2026-12-01T09:00:00+00:00');
        """
        self.write_version_six(self.ROWS + orphan)

        with self.assertRaisesRegex(store.MigrationError, "broken reference") as caught:
            store.connect(self.path)

        # serve stops with the message of any database error at start.
        self.assertIsInstance(caught.exception, sqlite3.DatabaseError)
        self.assert_still_version_six()

    def test_a_rebuild_that_loses_a_row_is_refused(self) -> None:
        self.write_version_six()
        losing = (
            *store._MIGRATIONS[:6],
            store._MIGRATIONS[6] + "DELETE FROM request WHERE id = 4;",
        )

        with (
            mock.patch.object(store, "_MIGRATIONS", losing),
            self.assertRaisesRegex(store.MigrationError, "request"),
        ):
            store.connect(self.path)

        self.assert_still_version_six()

    def assert_still_version_six(self) -> None:
        with closing(sqlite3.connect(self.path, autocommit=True)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (6,))
            self.assertEqual(
                conn.execute("SELECT * FROM request ORDER BY 1, 2").fetchall(),
                self.before["request"],
            )
            self.assertEqual(
                conn.execute("SELECT count(*) FROM sqlite_schema WHERE name = 'letter'").fetchone(),
                (0,),
            )


class HaKeyColumnTest(StoreTestCase):
    """person.ha_key is 12 lowercase hex characters and unique (Slice 5 KTD3)."""

    def insert(self, ha_key: str) -> None:
        self.conn.execute(
            "INSERT INTO person (display_name, created_at, ha_key) VALUES ('P', 'now', ?)",
            (ha_key,),
        )

    def test_a_key_of_another_shape_is_refused(self) -> None:
        for bad in ("0a1b2c3d4e5", "0a1b2c3d4e5f0", "0A1B2C3D4E5F", "0a1b2c3d4e5g", "0a1b2c 3d4e5"):
            with (
                self.subTest(bad),
                self.assertRaisesRegex(sqlite3.IntegrityError, "^CHECK constraint failed"),
            ):
                self.insert(bad)
        self.insert("0a1b2c3d4e5f")

    def test_a_key_is_unique(self) -> None:
        self.insert("0a1b2c3d4e5f")

        with self.assertRaisesRegex(sqlite3.IntegrityError, "^UNIQUE constraint failed"):
            self.insert("0a1b2c3d4e5f")


class NotifiedBrokerTableTest(StoreTestCase):
    """One ledger row per scope and broker; a person's rows go with the person (KTD7)."""

    def setUp(self) -> None:
        super().setUp()
        self.person_id = people.add_person(self.conn, "Erika Muster", now=NOW)

    def insert(self, person_id: int | None, broker_key: str = "ca-1000") -> None:
        self.conn.execute(
            "INSERT INTO notified_broker (person_id, broker_key, notified_at) VALUES (?, ?, 'x')",
            (person_id, broker_key),
        )

    def test_one_row_per_scope_and_broker(self) -> None:
        self.insert(None)
        self.insert(self.person_id)
        self.insert(None, "ca-1001")

        for person_id in (None, self.person_id):
            with (
                self.subTest(person_id=person_id),
                self.assertRaisesRegex(sqlite3.IntegrityError, "^UNIQUE constraint failed"),
            ):
                self.insert(person_id)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM notified_broker").fetchone(), (3,))

    def test_deleting_the_person_deletes_their_rows_only(self) -> None:
        self.insert(None)
        self.insert(self.person_id)

        people.delete_person(self.conn, self.person_id)

        self.assertEqual(
            self.conn.execute("SELECT person_id, broker_key FROM notified_broker").fetchall(),
            [(None, "ca-1000")],
        )


class SyncTest(StoreTestCase):
    def test_first_sync_stores_everything_as_added(self) -> None:
        """Covers AE1."""
        result = self.sync("old")

        self.assertTrue(result.applied)
        expected = 1742 + 14 + 16 + 19 + 68 + 62
        stored = self.conn.execute("SELECT count(*) FROM upstream_record").fetchone()
        self.assertEqual(stored, (expected,))
        self.assertEqual(
            self.conn.execute("SELECT change, count(*) FROM change_log GROUP BY change").fetchall(),
            [("added", expected)],
        )
        self.assertEqual(self.conn.execute("SELECT count(*) FROM sync_run").fetchone(), (1,))
        self.assertEqual(result.totals, Totals(brokers=916, platforms=61, aliases=752))

    def test_second_sync_with_same_three_files_writes_nothing(self) -> None:
        """Covers AE3 and Slice 1b R4."""
        self.sync("new")
        before = self.dump()

        result = self.sync("new")

        self.assertFalse(result.applied)
        self.assertEqual(result.changes, [])
        self.assertEqual(self.dump(), before)

    def test_new_fixture_after_old_one(self) -> None:
        """Covers AE2."""
        self.sync("old")

        result = self.sync("new")

        self.assertEqual(result.totals, Totals(brokers=947, platforms=61, aliases=752))
        # The broker entry is removed and, in the same run, a left-out correction appears.
        self.assertEqual(self.log("more-reworld-media-unify-group"), ["added", "removed", "added"])
        removed_run = self.conn.execute(
            "SELECT removed_run FROM upstream_record WHERE kind = 'broker' AND key = ?",
            ("more-reworld-media-unify-group",),
        ).fetchone()
        self.assertEqual(removed_run, (2,))

    def test_broker_that_returns_is_logged_readded(self) -> None:
        """Covers AE4."""
        self.sync("old")
        self.sync("new")

        self.sync("old")

        reworld = self.conn.execute(
            "SELECT change FROM change_log WHERE kind = 'broker' AND key = ? ORDER BY id",
            ("more-reworld-media-unify-group",),
        ).fetchall()
        self.assertEqual(reworld, [("added",), ("removed",), ("readded",)])
        self.assertEqual(
            self.conn.execute(
                "SELECT count(*) FROM upstream_record WHERE removed_run IS NULL"
            ).fetchone(),
            (1742 + 14 + 16 + 19 + 68 + 62,),
        )

    def test_change_log_holds_old_and_new_values(self) -> None:
        self.sync("old")
        self.sync("new")

        (fields,) = self.conn.execute(
            "SELECT fields FROM change_log WHERE change = 'removed' AND kind = 'broker'"
        ).fetchone()

        self.assertEqual(json.loads(fields)["name"][1], None)
        self.assertTrue(json.loads(fields)["name"][0])

    def test_run_records_provenance(self) -> None:
        bodies = _bodies("new")
        bodies.update(source="github:o/n@main", commit_sha="a" * 40)

        store.sync_upstream(self.conn, now=NOW, **bodies)

        row = self.conn.execute(
            "SELECT applied_at, source, commit_sha,"
            " brokers_sha256, more_sha256, laws_sha256, parser_version FROM sync_run"
        ).fetchone()
        self.assertEqual(
            row,
            (
                "2026-12-17T09:00:00+00:00",
                "github:o/n@main",
                "a" * 40,
                "77acbc80ff112b10a300b78a0bcf20cab46a9c24745922810c2501491ca0da6f",
                "030154f5a1c6d29b352397c082afde850749707f33f4622dd87793cf3ddfe313",
                "bb8606d784600e3398dee82a93edbd26348e6b9e597f5f22ac8da03addac7b2e",
                2,
            ),
        )

    def test_newer_parser_version_applies_the_same_bodies_again(self) -> None:
        self.sync("new")

        with mock.patch.object(store, "PARSER_VERSION", store.PARSER_VERSION + 1):
            result = self.sync("new")

        self.assertTrue(result.applied)
        self.assertEqual(result.changes, [])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM sync_run").fetchone(), (2,))


class LawSyncTest(StoreTestCase):
    def test_sync_where_only_laws_changed_is_applied(self) -> None:
        """Covers Slice 1b AE1."""
        self.sync("old")
        bodies = _bodies("old")
        bodies["laws_body"] = _bodies("new")["laws_body"]

        result = store.sync_upstream(self.conn, now=NOW, **bodies)

        self.assertTrue(result.applied)
        self.assertEqual([c for c in result.changes if c.kind is RecordKind.BROKER], [])
        added = {(c.kind, c.key) for c in result.changes if c.type is ChangeType.ADDED}
        self.assertEqual(added, {(RecordKind.PLACE, "philippines"), (RecordKind.LAW, "ph_dpa")})
        self.assertEqual(self.log("philippines"), ["added"])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM sync_run").fetchone(), (2,))

    def test_place_removed_upstream_is_marked_and_later_readded(self) -> None:
        """Covers Slice 1b R3."""
        self.sync("old")
        bodies = _bodies("old")
        bodies["laws_body"] = _without_place(bodies["laws_body"], "belize")

        removed = store.sync_upstream(self.conn, now=NOW, **bodies)
        marked = self.belize()
        readded = self.sync("old")

        self.assertEqual(
            [(c.kind, c.key, c.type) for c in removed.changes],
            [(RecordKind.PLACE, "belize", ChangeType.REMOVED)],
        )
        self.assertEqual(marked, ("Belize", 2))
        self.assertEqual(
            [(c.kind, c.key, c.type) for c in readded.changes],
            [(RecordKind.PLACE, "belize", ChangeType.READDED)],
        )
        self.assertEqual(self.belize(), ("Belize", None))
        self.assertEqual(self.log("belize"), ["added", "removed", "readded"])

    def test_places_stored_before_first_buildout_existed_change_once(self) -> None:
        """A parser-1 database shows every place as changed in its next sync, then nothing."""
        self.sync("new")
        self.conn.execute(
            "UPDATE upstream_record SET fields = json_remove(fields, '$.first_buildout')"
            " WHERE kind = 'place'"
        )
        self.conn.execute("UPDATE sync_run SET parser_version = 1")

        upgraded = self.sync("new")
        again = self.sync("new")

        self.assertTrue(upgraded.applied)
        self.assertEqual(
            {(c.kind, c.type) for c in upgraded.changes},
            {(RecordKind.PLACE, ChangeType.CHANGED)},
        )
        self.assertEqual(len(upgraded.changes), 69)
        self.assertEqual(self.first_buildout("eu"), (1,))
        self.assertEqual(self.first_buildout("uk"), (0,))
        self.assertEqual((again.applied, again.changes), (False, []))

    def first_buildout(self, code: str) -> tuple:
        return self.conn.execute(
            "SELECT json_extract(fields, '$.first_buildout') FROM upstream_record"
            " WHERE kind = 'place' AND key = ?",
            (code,),
        ).fetchone()

    def belize(self) -> tuple:
        return self.conn.execute(
            "SELECT json_extract(fields, '$.label'), removed_run FROM upstream_record"
            " WHERE kind = 'place' AND key = 'belize'"
        ).fetchone()

    def test_law_table_warnings_join_the_broker_warnings(self) -> None:
        laws = _bodies("new")["laws_body"]
        changed_date_logic = laws.replace(b"return 'policy'", b"return 'ley_7593'")
        self.assertNotEqual(changed_date_logic, laws)

        result = store.sync_upstream(
            self.conn,
            now=NOW,
            brokers_body=b'{"brokers": {"ca-1": {"name": "Acme", "same_as": "ca-2"}}}',
            more_body=b'{"dead": {}, "found": {}, "left_out": {}}',
            laws_body=changed_date_logic,
            source="dir:invented",
            commit_sha=None,
        )

        broker_warning, laws_warning = result.warnings
        self.assertIn("alias of missing 'ca-2'", broker_warning)
        self.assertIn("date logic", laws_warning)


class RegionTest(StoreTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.person_id = people.add_person(self.conn, "Alex Example", now=NOW)
        self.conn.execute(
            "INSERT INTO person_region (person_id, code, added_at) VALUES (?, 'eu', ?)",
            (self.person_id, store.utc_iso(NOW)),
        )

    def test_region_whose_place_is_listed_is_not_orphaned(self) -> None:
        result = self.sync("old")

        self.assertEqual(result.orphaned, ())

    def test_sync_without_the_place_lists_the_orphaned_region(self) -> None:
        """Covers Slice 1b AE5."""
        self.sync("old")
        bodies = _bodies("old")
        bodies["laws_body"] = _without_place(bodies["laws_body"], "eu")

        result = store.sync_upstream(self.conn, now=NOW, **bodies)

        self.assertTrue(result.applied)
        self.assertEqual(result.orphaned, (store.OrphanedRegion(self.person_id, "eu"),))
        self.assertEqual(
            self.conn.execute("SELECT person_id, code FROM person_region").fetchall(),
            [(self.person_id, "eu")],
        )

    def test_up_to_date_sync_still_lists_the_orphaned_region(self) -> None:
        bodies = _bodies("old")
        bodies["laws_body"] = _without_place(bodies["laws_body"], "eu")
        store.sync_upstream(self.conn, now=NOW, **bodies)

        result = store.sync_upstream(self.conn, now=NOW, **bodies)

        self.assertFalse(result.applied)
        self.assertEqual(result.orphaned, (store.OrphanedRegion(self.person_id, "eu"),))

    def test_deleting_a_person_deletes_their_regions(self) -> None:
        """Covers Slice 1b R9."""
        people.delete_person(self.conn, self.person_id)

        self.assertEqual(self.conn.execute("SELECT count(*) FROM person_region").fetchone(), (0,))


class AtomicityTest(StoreTestCase):
    def test_clock_without_timezone_is_refused_before_writing(self) -> None:
        with self.assertRaises(ValueError):
            store.sync_upstream(self.conn, now=datetime(2026, 12, 17, 9, 0), **_bodies("new"))

        self.assertEqual(self.conn.execute("SELECT count(*) FROM sync_run").fetchone(), (0,))

    def test_parse_error_writes_nothing(self) -> None:
        self.sync("old")
        before = self.dump()
        bodies = _bodies("new")
        bodies["brokers_body"] = b'{"brokers": {"ca-1": {"name": "Tru'

        with self.assertRaises(ParseError):
            store.sync_upstream(self.conn, now=NOW, **bodies)

        self.assertEqual(self.dump(), before)
        self.assertFalse(self.conn.in_transaction)

    def test_laws_parse_error_writes_nothing(self) -> None:
        """Covers Slice 1b R2."""
        self.sync("old")
        before = self.dump()
        bodies = _bodies("new")
        bodies["laws_body"] = b"PLACES = 1"

        with self.assertRaises(ParseError):
            store.sync_upstream(self.conn, now=NOW, **bodies)

        self.assertEqual(self.dump(), before)
        self.assertFalse(self.conn.in_transaction)

    def test_failure_while_writing_rolls_everything_back(self) -> None:
        self.sync("old")
        before = self.dump()
        self.conn.execute(
            "CREATE TEMP TRIGGER fail_late BEFORE INSERT ON change_log"
            " WHEN NEW.key = 'more-reworld-media-unify-group'"
            " BEGIN SELECT RAISE(ABORT, 'injected failure'); END"
        )

        with self.assertRaises(sqlite3.IntegrityError):
            self.sync("new")

        self.assertEqual(self.dump(), before)

    def test_second_connection_sees_up_to_date(self) -> None:
        self.sync("new")

        with closing(store.connect(self.path)) as other:
            result = store.sync_upstream(other, now=NOW, **_bodies("new"))

        self.assertFalse(result.applied)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM sync_run").fetchone(), (1,))


class ParseUtcTest(unittest.TestCase):
    def test_a_stored_time_reads_back_and_none_stays_none(self) -> None:
        moment = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
        self.assertEqual(store.parse_utc(store.utc_iso(moment)), moment)
        self.assertIsNone(store.parse_utc(None))


if __name__ == "__main__":
    unittest.main()
