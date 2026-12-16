"""Tests for the SQLite store: schema, migrations and atomic sync."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from databroker_shield import store
from databroker_shield.sync import Totals
from databroker_shield.upstream import ParseError

FIXTURES = Path(__file__).parent / "fixtures" / "upstream"
NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
TABLES = ("sync_run", "upstream_record", "change_log", "person", "identity")


def _bodies(folder: str) -> dict:
    base = FIXTURES / folder
    return {
        "brokers_body": (base / "brokers.json").read_bytes(),
        "more_body": (base / "more_brokers.json").read_bytes(),
        "source": f"dir:{base}",
        "commit_sha": None,
    }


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
    def test_fresh_database_has_version_one_and_foreign_keys(self) -> None:
        self.assertEqual(self.conn.execute("PRAGMA user_version").fetchone(), (1,))
        self.assertEqual(self.conn.execute("PRAGMA foreign_keys").fetchone(), (1,))
        self.assertEqual(self.conn.execute("PRAGMA journal_mode").fetchone(), ("wal",))

    def test_database_from_newer_code_is_refused_and_untouched(self) -> None:
        self.conn.execute("PRAGMA user_version = 99")
        self.conn.close()
        before = self.path.read_bytes()

        with self.assertRaises(store.SchemaTooNewError):
            store.connect(self.path)

        self.assertEqual(self.path.read_bytes(), before)

    def test_reopening_keeps_the_schema(self) -> None:
        self.sync("old")
        self.conn.close()

        with closing(store.connect(self.path)) as reopened:
            self.assertEqual(reopened.execute("PRAGMA user_version").fetchone(), (1,))
            self.assertEqual(reopened.execute("SELECT count(*) FROM sync_run").fetchone(), (1,))


class SyncTest(StoreTestCase):
    def test_first_sync_stores_everything_as_added(self) -> None:
        """Covers AE1."""
        result = self.sync("old")

        self.assertTrue(result.applied)
        expected = 1742 + 14 + 16 + 19
        stored = self.conn.execute("SELECT count(*) FROM upstream_record").fetchone()
        self.assertEqual(stored, (expected,))
        self.assertEqual(
            self.conn.execute("SELECT change, count(*) FROM change_log GROUP BY change").fetchall(),
            [("added", expected)],
        )
        self.assertEqual(self.conn.execute("SELECT count(*) FROM sync_run").fetchone(), (1,))
        self.assertEqual(result.totals, Totals(brokers=916, platforms=61, aliases=752))

    def test_second_sync_with_same_bodies_writes_nothing(self) -> None:
        """Covers AE3."""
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
            (1742 + 14 + 16 + 19,),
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
            "SELECT applied_at, source, commit_sha, brokers_sha256, more_sha256, parser_version"
            " FROM sync_run"
        ).fetchone()
        self.assertEqual(
            row,
            (
                "2026-12-17T09:00:00+00:00",
                "github:o/n@main",
                "a" * 40,
                "77acbc80ff112b10a300b78a0bcf20cab46a9c24745922810c2501491ca0da6f",
                "030154f5a1c6d29b352397c082afde850749707f33f4622dd87793cf3ddfe313",
                1,
            ),
        )

    def test_newer_parser_version_applies_the_same_bodies_again(self) -> None:
        self.sync("new")

        with mock.patch.object(store, "PARSER_VERSION", 2):
            result = self.sync("new")

        self.assertTrue(result.applied)
        self.assertEqual(result.changes, [])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM sync_run").fetchone(), (2,))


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
