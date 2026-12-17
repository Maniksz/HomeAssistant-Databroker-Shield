"""Tests for request drafts: what one press drafts, and the owner-scoped draft writes.

The relation every press keeps: it creates one draft per applicable broker and law,
so its number of drafts is the sum over the applicable brokers of their laws. For a
person in ``eu`` only that equals the number of applicable brokers.
"""

import sqlite3
import tempfile
import threading
import unittest
from datetime import UTC, datetime
from pathlib import Path

from databroker_shield import people, store
from databroker_shield.applicability import Entry, applicable_entries
from databroker_shield.people import NotFound, PersonRegion
from databroker_shield.requests import (
    Draft,
    DraftBasis,
    NothingToDraft,
    RequestStatus,
    Trigger,
    applicable_brokers,
    count_owned_drafts,
    create_owned_drafts,
    discard_owned_drafts,
    drafts_for,
)
from databroker_shield.sync import PLATFORM_SOURCE, StoredRecord
from databroker_shield.upstream import RecordKind

NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
UPSTREAM = Path(__file__).parent / "fixtures" / "upstream" / "new"
STATUTORY = DraftBasis.STATUTORY
VOLUNTARY = DraftBasis.VOLUNTARY

# Place code -> law key and whether the place lies in the first build-out.
PLACES = {
    "california": ("ccpa", True),
    "eu": ("gdpr", True),
    "uk": ("uk_gdpr", False),
    "us_other": ("us_other", True),
}
EU = PersonRegion(code="eu", listed=True, first_buildout=True)
CALIFORNIA = PersonRegion(code="california", listed=True, first_buildout=True)
US_OTHER = PersonRegion(code="us_other", listed=True, first_buildout=True)
UK = PersonRegion(code="uk", listed=True, first_buildout=False)
UNLISTED = PersonRegion(code="texas", listed=False, first_buildout=False)
NORWAY = PersonRegion(code="norway", listed=True, first_buildout=True)
BY_CODE = {region.code: region for region in (EU, CALIFORNIA, US_OTHER, NORWAY)}


def _active(fields: dict) -> StoredRecord:
    return StoredRecord(fields=fields, removed=False)


def _broker(name: str, **fields) -> StoredRecord:
    base = {"name": name, "email": None, "source": None, "same_as": None, "only": []}
    return _active(base | {"business": False} | fields)


def _laws() -> dict:
    records = {
        (RecordKind.PLACE, code): _active(
            {"label": code, "law": law, "first_buildout": first_buildout}
        )
        for code, (law, first_buildout) in PLACES.items()
    }
    return records | {
        (RecordKind.LAW, law): _active({"name": f"{law} request"}) for law, _ in PLACES.values()
    }


def _brokers() -> dict:
    """One entry of each kind a press must tell apart."""
    entries = {
        "b-all": _broker("Everywhere"),
        "b-eu": _broker("EU only", only=["eu"]),
        "b-uk": _broker("UK only", only=["uk"]),
        "b-business": _broker("Business data", business=True),
        "b-platform": _broker("Platform", source=PLATFORM_SOURCE),
    }
    return {(RecordKind.BROKER, key): record for key, record in entries.items()}


RECORDS = _laws() | _brokers()


def _draft(broker_key: str, law: str, basis: DraftBasis, *codes: str) -> Draft:
    regions = tuple(BY_CODE[code] for code in codes)
    return Draft(broker_key=broker_key, law=law, basis=basis, regions=regions)


class DraftsForTest(unittest.TestCase):
    def test_eu_person_gets_one_gdpr_draft_per_applicable_broker_list_entry(self) -> None:
        """Covers R9: no draft for platforms, business data or a broker for UK only."""
        self.assertEqual(
            drafts_for([EU], RECORDS, NOW),
            (_draft("b-all", "gdpr", STATUTORY, "eu"), _draft("b-eu", "gdpr", STATUTORY, "eu")),
        )

    def test_eu_and_california_give_a_broker_without_only_one_draft_per_law(self) -> None:
        self.assertEqual(
            drafts_for([EU, CALIFORNIA], RECORDS, NOW),
            (
                _draft("b-all", "ccpa", STATUTORY, "california"),
                _draft("b-all", "gdpr", STATUTORY, "eu"),
                _draft("b-eu", "gdpr", STATUTORY, "eu"),
            ),
        )

    def test_regions_sharing_a_law_give_one_draft_listing_both(self) -> None:
        records = RECORDS | {(RecordKind.PLACE, "norway"): _active({"label": "n", "law": "gdpr"})}

        drafts = drafts_for([EU, NORWAY], records, NOW)

        self.assertEqual(drafts[0], _draft("b-all", "gdpr", STATUTORY, "eu", "norway"))

    def test_us_other_person_gets_voluntary_drafts_only(self) -> None:
        self.assertEqual(
            drafts_for([US_OTHER], RECORDS, NOW),
            (_draft("b-all", "us_other", VOLUNTARY, "us_other"),),
        )

    def test_regions_outside_the_first_buildout_or_no_longer_listed_give_no_draft(self) -> None:
        self.assertEqual(
            drafts_for([EU, UK, UNLISTED], RECORDS, NOW),
            (_draft("b-all", "gdpr", STATUTORY, "eu"), _draft("b-eu", "gdpr", STATUTORY, "eu")),
        )

    def test_nothing_to_draft_says_why(self) -> None:
        """Covers R11: the broker list counts first, then a region, then the build-out."""
        laws_only = _laws()
        brokers_only = _brokers()
        cases = {
            "no region": ([], RECORDS, NothingToDraft.NO_REGION),
            "only uk": ([UK], RECORDS, NothingToDraft.OUTSIDE_FIRST_BUILDOUT),
            "only unlisted": ([UNLISTED], RECORDS, NothingToDraft.OUTSIDE_FIRST_BUILDOUT),
            "before the first sync": ([EU], {}, NothingToDraft.NO_BROKER_LIST),
            "no region before the first sync": ([], {}, NothingToDraft.NO_BROKER_LIST),
            "brokers without the law table": ([EU], brokers_only, NothingToDraft.NO_BROKER_LIST),
        }
        for name, (regions, records, reason) in cases.items():
            with self.subTest(name):
                self.assertIs(drafts_for(regions, records, NOW), reason)
                self.assertIs(applicable_brokers(regions, records, NOW), reason)
        self.assertEqual(drafts_for([EU], laws_only, NOW), ())

    def test_basis_of_a_date_gated_law_follows_the_given_instant(self) -> None:
        """No first-build-out law is date-gated today; if one were, ``now`` would decide."""
        records = RECORDS | {
            (RecordKind.PLACE, "eu"): _active({"label": "eu", "law": "dpdp"}),
            (RecordKind.LAW, "dpdp"): _active({"name": "dpdp request"}),
        }
        in_force = datetime(2027, 5, 13, 12, 0, tzinfo=UTC)

        before = drafts_for([EU], records, NOW)
        after = drafts_for([EU], records, in_force)

        self.assertEqual(before[0], _draft("b-all", "dpdp", VOLUNTARY, "eu"))
        self.assertEqual(after[0], _draft("b-all", "dpdp", STATUTORY, "eu"))

    def test_a_draft_cannot_be_built_without_a_first_buildout_region(self) -> None:
        for regions in ((), (UK,), (EU, UNLISTED)):
            with (
                self.subTest(regions),
                self.assertRaisesRegex(ValueError, "^a draft needs regions inside the first"),
            ):
                Draft(broker_key="b-all", law="gdpr", basis=STATUTORY, regions=regions)

    def test_applicable_brokers_are_the_entries_the_drafts_come_from(self) -> None:
        """The person sensor counts these; a press drafts each of their laws."""
        brokers = applicable_brokers([EU, CALIFORNIA, UK], RECORDS, NOW)

        self.assertIsInstance(brokers, tuple)
        self.assertEqual([entry.key for entry in brokers], ["b-all", "b-eu"])
        self.assertTrue(all(isinstance(entry, Entry) for entry in brokers))
        self.assertEqual(
            [[basis.regions for basis in entry.bases] for entry in brokers],
            [[("california",), ("eu",)], [("eu",)]],
        )


class FixtureDraftsTest(unittest.TestCase):
    """Against the synced fixture upstream (``tests/fixtures/upstream/new``)."""

    ABSENT = ("app-adobe", "more-adresskontor", "more-acxiom")
    """A platform, a business-data entry and a broker for the UK only."""

    @classmethod
    def setUpClass(cls) -> None:
        with tempfile.TemporaryDirectory() as folder:
            conn = store.connect(Path(folder) / "fixture.sqlite3")
            try:
                _sync(conn)
                cls.records = store.load_current(conn)
            finally:
                conn.close()

    def drafts(self, *regions: PersonRegion) -> dict[str, list[Draft]]:
        by_broker: dict[str, list[Draft]] = {}
        for draft in drafts_for(regions, self.records, NOW):
            by_broker.setdefault(draft.broker_key, []).append(draft)
        return by_broker

    def test_eu_person_gets_gdpr_drafts_for_brokers_but_not_platforms_or_business(self) -> None:
        drafts = self.drafts(EU)

        self.assertEqual(drafts["ca-1000"], [_draft("ca-1000", "gdpr", STATUTORY, "eu")])
        self.assertEqual(
            drafts["more-acxiom-deutschland"],
            [_draft("more-acxiom-deutschland", "gdpr", STATUTORY, "eu")],
        )
        brokers = {key: self.records[(RecordKind.BROKER, key)].fields for key in self.ABSENT}
        self.assertEqual(brokers["app-adobe"]["source"], PLATFORM_SOURCE)
        self.assertTrue(brokers["more-adresskontor"]["business"])
        self.assertEqual(brokers["more-acxiom"]["only"], ["uk"])
        for key in self.ABSENT:
            with self.subTest(key):
                self.assertNotIn(key, drafts)
        self.assertEqual({draft.basis for group in drafts.values() for draft in group}, {STATUTORY})

    def test_eu_only_drafts_equal_the_number_of_applicable_brokers(self) -> None:
        """Covers AE1: the press drafts as many as the person sensor shows."""
        drafts = drafts_for([EU], self.records, NOW)
        brokers = applicable_brokers([EU], self.records, NOW)

        self.assertEqual(len(drafts), len(brokers))
        self.assertGreater(len(drafts), 0)

    def test_eu_and_california_drafts_sum_the_laws_of_each_applicable_broker(self) -> None:
        drafts = self.drafts(EU, CALIFORNIA)
        brokers = applicable_brokers([EU, CALIFORNIA], self.records, NOW)

        self.assertEqual(
            drafts["ca-1000"],
            [
                _draft("ca-1000", "ccpa", STATUTORY, "california"),
                _draft("ca-1000", "gdpr", STATUTORY, "eu"),
            ],
        )
        self.assertEqual(len(drafts["more-acxiom-deutschland"]), 1)
        self.assertEqual(
            sum(len(group) for group in drafts.values()),
            sum(len(entry.bases) for entry in brokers),
        )

    def test_us_other_person_gets_voluntary_drafts_only(self) -> None:
        drafts = self.drafts(US_OTHER)

        self.assertEqual(drafts["ca-1000"], [_draft("ca-1000", "us_other", VOLUNTARY, "us_other")])
        self.assertEqual({draft.basis for group in drafts.values() for draft in group}, {VOLUNTARY})


def _sync(conn: sqlite3.Connection, *, without: str | None = None) -> None:
    laws = (UPSTREAM / "laws.py").read_bytes()
    if without is not None:
        laws = b"".join(
            line
            for line in laws.splitlines(keepends=True)
            if not line.startswith(f"    '{without}': ".encode())
        )
    store.sync_upstream(
        conn,
        brokers_body=(UPSTREAM / "brokers.json").read_bytes(),
        more_body=(UPSTREAM / "more_brokers.json").read_bytes(),
        laws_body=laws,
        source="dir:fixture",
        commit_sha=None,
        now=NOW,
    )


class DraftStoreTestCase(unittest.TestCase):
    """A synced database where owner A has Erika and owner B has Max."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "test.sqlite3"
        self.conn = store.connect(self.path)
        self.addCleanup(self.conn.close)
        _sync(self.conn)
        self.records = store.load_current(self.conn)
        self.a = people.parse_ha_user(["user-a"])
        self.b = people.parse_ha_user(["user-b"])
        self.erika = self.add_person(self.a, "Erika Muster", "erika@example.org")
        self.max = self.add_person(self.b, "Max Muster", "max@example.org")

    def add_person(self, owner: people.HaUser, name: str, email: str) -> int:
        return people.add_owned_person(self.conn, owner, name, people.parse_email(email), now=NOW)

    def add_region(self, owner: people.HaUser, person_id: int, code: str) -> None:
        region = people.parse_region_code(code)
        people.add_owned_region(self.conn, owner, person_id, region, now=NOW)

    def press(self, person_id: int | None = None) -> int | NothingToDraft:
        return create_owned_drafts(self.conn, self.a, person_id or self.erika, now=NOW)

    def rows(self, person_id: int) -> list[tuple]:
        return self.conn.execute(
            "SELECT broker_key, law, basis, regions, round, previous_id, trigger, status,"
            " created_at FROM request WHERE person_id = ? ORDER BY broker_key, law",
            (person_id,),
        ).fetchall()

    def all_rows(self) -> list[tuple]:
        return self.conn.execute("SELECT * FROM request ORDER BY id").fetchall()


class CreateDraftsTest(DraftStoreTestCase):
    def test_press_stores_one_manual_first_round_draft_per_broker_and_law(self) -> None:
        """Covers R8 and AE1."""
        self.add_region(self.a, self.erika, "eu")
        expected = len(applicable_entries(["eu"], self.records, NOW).brokers)

        created = self.press()

        self.assertEqual(created, expected)
        self.assertEqual(count_owned_drafts(self.conn, self.a, self.erika), expected)
        rows = self.rows(self.erika)
        self.assertEqual(len(rows), expected)
        self.assertIn(
            (
                "ca-1000",
                "gdpr",
                "statutory",
                '["eu"]',
                1,
                None,
                "manual",
                "draft",
                store.utc_iso(NOW),
            ),
            rows,
        )
        self.assertEqual(
            {row[2:] for row in rows},
            {
                (
                    "statutory",
                    '["eu"]',
                    1,
                    None,
                    Trigger.MANUAL.value,
                    RequestStatus.DRAFT.value,
                    "2026-12-17T09:00:00+00:00",
                )
            },
        )

    def test_second_press_creates_nothing(self) -> None:
        """Covers R10 and AE1."""
        self.add_region(self.a, self.erika, "eu")
        first = self.press()
        before = self.all_rows()

        second = self.press()

        self.assertGreater(first, 0)
        self.assertEqual(second, 0)
        self.assertEqual(self.all_rows(), before)

    def test_press_after_a_new_region_adds_only_the_missing_drafts(self) -> None:
        self.add_region(self.a, self.erika, "eu")
        self.press()
        self.add_region(self.a, self.erika, "california")
        california_brokers = applicable_entries(["california"], self.records, NOW).brokers

        created = self.press()

        self.assertEqual(created, len(california_brokers))
        self.assertEqual({law for _, law, *_ in self.rows(self.erika)}, {"gdpr", "ccpa"})

    def test_press_with_nothing_to_draft_says_why_and_writes_nothing(self) -> None:
        """Covers R11."""
        self.assertIs(self.press(), NothingToDraft.NO_REGION)
        self.add_region(self.a, self.erika, "uk")
        self.assertIs(self.press(), NothingToDraft.OUTSIDE_FIRST_BUILDOUT)
        self.assertEqual(self.all_rows(), [])

    def test_press_cites_a_date_gated_law_as_it_stands_at_the_given_instant(self) -> None:
        """No first-build-out law is date-gated today; if one were, ``now`` would decide."""
        self.add_region(self.a, self.erika, "eu")
        self.conn.execute(
            "UPDATE upstream_record SET fields = json_set(fields, '$.law', 'dpdp')"
            " WHERE kind = 'place' AND key = 'eu'"
        )

        self.press()

        self.assertIn(("ca-1000", "dpdp", "voluntary"), [row[:3] for row in self.rows(self.erika)])

    def test_region_upstream_no_longer_lists_gives_no_draft(self) -> None:
        """Covers R9."""
        self.add_region(self.a, self.erika, "eu")
        self.add_region(self.a, self.erika, "california")
        _sync(self.conn, without="eu")

        self.press()

        self.assertEqual({law for _, law, *_ in self.rows(self.erika)}, {"ccpa"})

    def test_before_the_first_sync_the_reason_is_no_broker_list(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            conn = store.connect(Path(folder) / "fresh.sqlite3")
            try:
                person_id = people.add_owned_person(
                    conn, self.a, "Erika Muster", people.parse_email("erika@example.org"), now=NOW
                )
                conn.execute(
                    "INSERT INTO person_region (person_id, code, added_at) VALUES (?, 'eu', ?)",
                    (person_id, store.utc_iso(NOW)),
                )

                reason = create_owned_drafts(conn, self.a, person_id, now=NOW)

                self.assertIs(reason, NothingToDraft.NO_BROKER_LIST)
                self.assertEqual(conn.execute("SELECT count(*) FROM request").fetchone(), (0,))
            finally:
                conn.close()

    def test_two_connections_pressing_at_once_create_each_draft_once(self) -> None:
        """Covers R10 for a double press."""
        self.add_region(self.a, self.erika, "eu")
        expected = len(applicable_entries(["eu"], self.records, NOW).brokers)
        barrier = threading.Barrier(2)
        results: list[int | NothingToDraft] = []

        def press() -> None:
            conn = store.connect(self.path)
            try:
                barrier.wait()
                results.append(create_owned_drafts(conn, self.a, self.erika, now=NOW))
            finally:
                conn.close()

        threads = [threading.Thread(target=press) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(sorted(results), [0, expected])
        self.assertEqual(count_owned_drafts(self.conn, self.a, self.erika), expected)


class DiscardDraftsTest(DraftStoreTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.add_region(self.a, self.erika, "eu")
        self.add_region(self.b, self.max, "eu")
        self.drafted = self.press()
        create_owned_drafts(self.conn, self.b, self.max, now=NOW)

    def test_discard_removes_all_of_the_persons_drafts_and_no_others(self) -> None:
        """Covers R12."""
        max_rows = self.rows(self.max)

        discarded = discard_owned_drafts(self.conn, self.a, self.erika)

        self.assertEqual(discarded, self.drafted)
        self.assertEqual(count_owned_drafts(self.conn, self.a, self.erika), 0)
        self.assertEqual(self.rows(self.erika), [])
        self.assertEqual(self.rows(self.max), max_rows)

    def test_press_after_discard_drafts_again(self) -> None:
        discard_owned_drafts(self.conn, self.a, self.erika)

        self.assertEqual(self.press(), self.drafted)

    def test_deleting_the_person_deletes_their_drafts(self) -> None:
        """Covers R12."""
        people.delete_owned_person(self.conn, self.a, self.erika)

        self.assertEqual(self.rows(self.erika), [])
        self.assertEqual(len(self.rows(self.max)), self.drafted)


class CrossOwnerDraftsTest(DraftStoreTestCase):
    def test_foreign_owner_less_and_missing_ids_raise_the_same_not_found(self) -> None:
        """Covers the isolation gate: B's calls on A's person equal a missing ID."""
        self.add_region(self.a, self.erika, "eu")
        self.press()
        cli = people.add_person(self.conn, "Cli Person", now=NOW)
        self.conn.execute(
            "INSERT INTO person_region (person_id, code, added_at) VALUES (?, 'eu', ?)",
            (cli, store.utc_iso(NOW)),
        )
        before = self.all_rows()
        calls = {
            "create": lambda person_id: create_owned_drafts(self.conn, self.b, person_id, now=NOW),
            "discard": lambda person_id: discard_owned_drafts(self.conn, self.b, person_id),
            "count": lambda person_id: count_owned_drafts(self.conn, self.b, person_id),
        }
        messages = set()
        for name, call in calls.items():
            for person_id in (self.erika, cli, 999):
                with (
                    self.subTest(call=name, person=person_id),
                    self.assertRaises(NotFound) as raised,
                ):
                    call(person_id)
                messages.add(str(raised.exception))

        self.assertEqual(messages, {str(NotFound())})
        self.assertEqual(self.all_rows(), before)
        self.assertEqual(count_owned_drafts(self.conn, self.b, self.max), 0)


if __name__ == "__main__":
    unittest.main()
