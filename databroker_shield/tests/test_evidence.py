"""Tests for storing evidence rows, merging rescans, and reading them graded."""

import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from databroker_shield import evidence, store
from databroker_shield.evidence import Evidence, Merged, Observation, Outcome
from databroker_shield.matching import FolderRole, MatchKind, Strength

FIXTURES = Path(__file__).parent / "fixtures" / "upstream"
NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
MAILBOX = "shield@mail.example.org"
MAIN = FolderRole.MAIN
JUNK = FolderRole.JUNK
WEBSITE = MatchKind.WEBSITE_DOMAIN
CONTACT = MatchKind.CONTACT_ADDRESS
DAY_1 = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
DAY_2 = datetime(2026, 12, 2, 8, 0, tzinfo=UTC)
DAY_3 = datetime(2026, 12, 3, 8, 0, tzinfo=UTC)


def _seen(
    received: datetime, *, key="ca-1461", role=MAIN, domain="mail.33mileradius.com", kind=WEBSITE
):
    return Observation(
        broker_key=key, role=role, sender_domain=domain, kind=kind, received=received
    )


def _row(
    first: datetime,
    last: datetime,
    *,
    key="ca-1461",
    role=MAIN,
    domain="mail.33mileradius.com",
    kind=WEBSITE,
    mailbox=MAILBOX,
):
    return Evidence(
        mailbox=mailbox,
        broker_key=key,
        role=role,
        sender_domain=domain,
        kind=kind,
        first_received=first,
        last_received=last,
    )


class EvidenceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.conn = store.connect(Path(directory.name) / "test.sqlite3")
        self.addCleanup(self.conn.close)

    def sync(self, folder: str) -> None:
        base = FIXTURES / folder
        store.sync_upstream(
            self.conn,
            brokers_body=(base / "brokers.json").read_bytes(),
            more_body=(base / "more_brokers.json").read_bytes(),
            laws_body=(base / "laws.py").read_bytes(),
            source=f"dir:{base}",
            commit_sha=None,
            now=NOW,
        )

    def merge(self, *observations: Observation, mailbox: str = MAILBOX) -> tuple[Merged, ...]:
        with store.transaction(self.conn):
            return evidence.merge(self.conn, mailbox, observations)

    def stored(self) -> list[tuple]:
        return self.conn.execute("SELECT * FROM evidence ORDER BY 1, 2, 3, 4, 5").fetchall()


class MergeTest(EvidenceTestCase):
    def test_same_observation_twice_is_one_row_new_then_unchanged(self) -> None:
        first = self.merge(_seen(DAY_2))
        second = self.merge(_seen(DAY_2))

        self.assertEqual(first, (Merged(evidence=_row(DAY_2, DAY_2), outcome=Outcome.NEW),))
        self.assertEqual(second, (Merged(evidence=_row(DAY_2, DAY_2), outcome=Outcome.UNCHANGED),))
        self.assertEqual(
            self.stored(),
            [
                (
                    MAILBOX,
                    "ca-1461",
                    "main",
                    "mail.33mileradius.com",
                    "website_domain",
                    "2026-12-02T08:00:00+00:00",
                    "2026-12-02T08:00:00+00:00",
                )
            ],
        )

    def test_older_mail_widens_the_first_date_and_newer_the_last(self) -> None:
        self.merge(_seen(DAY_2))

        older = self.merge(_seen(DAY_1))
        newer = self.merge(_seen(DAY_3))

        self.assertEqual(older, (Merged(evidence=_row(DAY_1, DAY_2), outcome=Outcome.WIDENED),))
        self.assertEqual(newer, (Merged(evidence=_row(DAY_1, DAY_3), outcome=Outcome.WIDENED),))
        self.assertEqual(len(self.stored()), 1)

    def test_mail_inside_the_range_changes_nothing(self) -> None:
        self.merge(_seen(DAY_1), _seen(DAY_3))

        self.assertEqual(
            self.merge(_seen(DAY_2)),
            (Merged(evidence=_row(DAY_1, DAY_3), outcome=Outcome.UNCHANGED),),
        )

    def test_observations_of_one_row_in_a_batch_fold_into_one_new_row(self) -> None:
        merged = self.merge(_seen(DAY_3), _seen(DAY_1), _seen(DAY_2))

        self.assertEqual(merged, (Merged(evidence=_row(DAY_1, DAY_3), outcome=Outcome.NEW),))

    def test_each_part_of_the_key_makes_its_own_row(self) -> None:
        merged = self.merge(
            _seen(DAY_1),
            _seen(DAY_1, role=JUNK),
            _seen(DAY_1, key="ca-1490"),
            _seen(DAY_1, domain="33mileradius.com"),
            _seen(DAY_1, kind=CONTACT),
        )
        self.merge(_seen(DAY_1), mailbox="other@mail.example.org")

        self.assertEqual(len(merged), 5)
        self.assertEqual({item.outcome for item in merged}, {Outcome.NEW})
        self.assertEqual(len(self.stored()), 6)

    def test_merged_rows_come_in_key_order(self) -> None:
        merged = self.merge(_seen(DAY_1, key="z-last"), _seen(DAY_1, key="a-first"))

        self.assertEqual([item.evidence.broker_key for item in merged], ["a-first", "z-last"])

    def test_failure_inside_the_batch_transaction_leaves_evidence_unchanged(self) -> None:
        self.merge(_seen(DAY_2))
        before = self.stored()

        with self.assertRaises(RuntimeError), store.transaction(self.conn):
            evidence.merge(self.conn, MAILBOX, [_seen(DAY_1), _seen(DAY_1, key="ca-1490")])
            raise RuntimeError("batch failed")

        self.assertEqual(self.stored(), before)

    def test_clock_without_timezone_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            self.merge(_seen(datetime(2026, 12, 1, 8, 0)))


class ListTest(EvidenceTestCase):
    def test_rows_are_graded_against_the_current_broker_list(self) -> None:
        self.sync("new")
        self.merge(
            _seen(DAY_1),
            _seen(DAY_2, role=JUNK),
            _seen(DAY_1, key="ca-1276", domain="docs.google.com"),
            _seen(DAY_1, key="ca-1461", domain="ignitevisibility.com", kind=CONTACT),
        )

        rows = evidence.list_evidence(self.conn)

        self.assertEqual(
            [(row.evidence.broker_key, row.evidence.role, row.strength) for row in rows],
            [
                ("ca-1276", MAIN, Strength.WEAK),
                ("ca-1461", JUNK, Strength.WEAK),
                ("ca-1461", MAIN, Strength.WEAK),
                ("ca-1461", MAIN, Strength.STRONG),
            ],
        )
        self.assertEqual(rows[2].evidence.kind, CONTACT)
        self.assertEqual(rows[3].evidence, _row(DAY_1, DAY_1))
        self.assertEqual(rows[3].name, "33 Mile Radius LLC")
        self.assertTrue(all(row.listed for row in rows))

    def test_broker_removed_upstream_keeps_its_rows_shown_as_not_listed(self) -> None:
        """Covers R15."""
        self.sync("old")
        self.merge(_seen(DAY_1, key="more-reworld-media-unify-group", domain="reworld.example"))
        self.sync("new")

        [row] = evidence.list_evidence(self.conn)

        self.assertFalse(row.listed)
        self.assertEqual(row.name, "Reworld Media (Unify Group)")
        self.assertIs(row.strength, Strength.WEAK)

    def test_row_for_a_key_upstream_never_listed_has_no_name(self) -> None:
        self.merge(_seen(DAY_1, key="unknown-key"))

        [row] = evidence.list_evidence(self.conn)

        self.assertEqual((row.name, row.listed), (None, False))

    def test_no_rows_give_an_empty_list(self) -> None:
        self.assertEqual(evidence.list_evidence(self.conn), ())


if __name__ == "__main__":
    unittest.main()
