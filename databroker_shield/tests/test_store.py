"""Tests for the SQLite store: schema, migrations and atomic sync."""

import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from databroker_shield import ha_store, people, store
from databroker_shield.ha_state import Notices, PersonScope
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
    def test_fresh_database_has_version_six_and_foreign_keys(self) -> None:
        self.assertEqual(self.conn.execute("PRAGMA user_version").fetchone(), (6,))
        self.assertEqual(self.conn.execute("PRAGMA foreign_keys").fetchone(), (1,))
        self.assertEqual(self.conn.execute("PRAGMA journal_mode").fetchone(), ("wal",))

    def test_database_from_newer_code_is_refused_and_untouched(self) -> None:
        self.conn.execute("PRAGMA user_version = 7")
        self.conn.close()
        before = self.path.read_bytes()

        with self.assertRaises(store.SchemaTooNewError):
            store.connect(self.path)

        self.assertEqual(self.path.read_bytes(), before)

    def test_reopening_keeps_the_schema(self) -> None:
        self.sync("old")
        self.conn.close()

        with closing(store.connect(self.path)) as reopened:
            self.assertEqual(reopened.execute("PRAGMA user_version").fetchone(), (6,))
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
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (6,))
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            rows = {
                table: conn.execute(f"SELECT * FROM {table}").fetchall() for table in TABLES[:5]
            }
            # The added sync_run and person columns are NULL on rows from before the upgrade,
            # except the person's ha_key, which migration 6 fills.
            self.assertEqual([row[-1] for row in rows["sync_run"]], [None])
            self.assertEqual([row[-2] for row in rows["person"]], [None])
            self.assertRegex(rows["person"][0][-1], "^[0-9a-f]{12}$")
            rows["sync_run"] = [row[:-1] for row in rows["sync_run"]]
            rows["person"] = [row[:-2] for row in rows["person"]]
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
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (6,))
                after = {
                    table: conn.execute(f"SELECT * FROM {table}").fetchall() for table in TABLES[:6]
                }
                after["person"] = [row[:-2] for row in after["person"]]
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
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (6,))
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
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (6,))
                after = {
                    table: conn.execute(f"SELECT * FROM {table}").fetchall()
                    for table in ("person", "identity", "person_region")
                }
                after["person"] = [row[:-1] for row in after["person"]]
                self.assertEqual(after, before)
                self.assertEqual(conn.execute("SELECT * FROM request").fetchall(), [])


class RequestTableTest(StoreTestCase):
    """The request table holds only manual first-round drafts (Slice 5 KTD8)."""

    VALID = {
        "broker_key": "ca-1000",
        "law": "gdpr",
        "basis": "statutory",
        "regions": '["eu"]',
        "round": 1,
        "previous_id": None,
        "trigger": "manual",
        "status": "draft",
        "created_at": "2026-12-17T09:00:00+00:00",
    }

    def setUp(self) -> None:
        super().setUp()
        self.person_id = people.add_person(self.conn, "Erika Muster", now=NOW)

    def insert(self, **changes) -> int:
        row = {"person_id": self.person_id} | self.VALID | changes
        columns = ", ".join(row)
        marks = ", ".join(f":{name}" for name in row)
        return self.conn.execute(f"INSERT INTO request ({columns}) VALUES ({marks})", row).lastrowid

    def test_a_manual_first_round_draft_is_stored(self) -> None:
        request_id = self.insert()

        self.assertEqual(
            self.conn.execute("SELECT * FROM request").fetchall(),
            [(request_id, self.person_id, *list(self.VALID.values()))],
        )

    def test_rows_this_slice_cannot_create_fail_on_the_checks(self) -> None:
        earlier = self.insert()
        cases = {
            "status sent": {"status": "sent"},
            "trigger evidence": {"trigger": "evidence"},
            "basis unknown_region": {"basis": "unknown_region"},
            "round 2 without previous_id": {"round": 2},
            "round 1 with previous_id": {"previous_id": earlier},
        }
        for name, changes in cases.items():
            with (
                self.subTest(name),
                self.assertRaisesRegex(sqlite3.IntegrityError, "^CHECK constraint failed"),
            ):
                self.insert(broker_key=f"other-{name}", **changes)

        self.assertEqual(self.conn.execute("SELECT count(*) FROM request").fetchone(), (1,))

    def test_a_later_round_names_its_previous_request(self) -> None:
        earlier = self.insert()

        self.insert(broker_key="ca-1001", round=2, previous_id=earlier)

        self.assertEqual(self.conn.execute("SELECT count(*) FROM request").fetchone(), (2,))

    def test_a_second_open_draft_for_the_same_broker_and_law_is_refused(self) -> None:
        self.insert()

        with self.assertRaisesRegex(sqlite3.IntegrityError, "^UNIQUE constraint failed"):
            self.insert(regions='["eu","uk"]')
        self.insert(law="ccpa", regions='["california"]')

    def test_deleting_the_person_deletes_their_requests(self) -> None:
        self.insert()

        people.delete_person(self.conn, self.person_id)

        self.assertEqual(self.conn.execute("SELECT count(*) FROM request").fetchone(), (0,))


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
            self.before = {
                table: v5.execute(f"SELECT * FROM {table}").fetchall()
                for table in ("person", "identity", "person_region", "request", "evidence")
            }

    def test_rows_survive_and_each_person_gets_a_distinct_key(self) -> None:
        with closing(store.connect(self.path)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (6,))
            after = {
                table: conn.execute(f"SELECT * FROM {table}").fetchall() for table in self.before
            }
            keys = [row[-1] for row in after["person"]]
            after["person"] = [row[:-1] for row in after["person"]]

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


if __name__ == "__main__":
    unittest.main()
