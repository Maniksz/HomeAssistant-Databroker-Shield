"""Tests for request drafts: the rule which drafts a person should have, and its derivation.

The relation every derivation keeps: a person has one draft per applicable broker
and law without an open request, so the number of drafts is at most the sum over
the applicable brokers of their laws. For a person in ``eu`` only, with no request
yet, that equals the number of applicable brokers.
"""

import sqlite3
import tempfile
import threading
import time
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from databroker_shield import people, store
from databroker_shield.applicability import Entry, applicable_entries
from databroker_shield.people import NotFound, PersonRegion
from databroker_shield.requests import (
    Derived,
    Draft,
    DraftBasis,
    LetterState,
    NothingToDraft,
    RequestStatus,
    StoredLetter,
    StoredRequest,
    Trigger,
    applicable_brokers,
    count_owned_drafts,
    derive_drafts,
    drafts_for,
    interval_ends,
)
from databroker_shield.sync import PLATFORM_SOURCE, StoredRecord
from databroker_shield.upstream import RecordKind
from tests.upstream_fixture import sync_fixture

NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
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
    """One entry of each kind the draft rule must tell apart."""
    entries = {
        "b-all": _broker("Everywhere"),
        "b-eu": _broker("EU only", only=["eu"]),
        "b-uk": _broker("UK only", only=["uk"]),
        "b-business": _broker("Business data", business=True),
        "b-platform": _broker("Platform", source=PLATFORM_SOURCE),
    }
    return {(RecordKind.BROKER, key): record for key, record in entries.items()}


RECORDS = _laws() | _brokers()
NO_HISTORY = {"requests": (), "letters": ()}


def _draft(broker_key: str, law: str, basis: DraftBasis, *codes: str) -> Draft:
    regions = tuple(BY_CODE[code] for code in codes)
    return Draft(broker_key=broker_key, law=law, basis=basis, regions=regions)


class DraftsForTest(unittest.TestCase):
    def test_eu_person_gets_one_gdpr_draft_per_applicable_broker_list_entry(self) -> None:
        """Covers R9: no draft for platforms, business data or a broker for UK only."""
        self.assertEqual(
            drafts_for([EU], RECORDS, NOW, **NO_HISTORY),
            (_draft("b-all", "gdpr", STATUTORY, "eu"), _draft("b-eu", "gdpr", STATUTORY, "eu")),
        )

    def test_eu_and_california_give_a_broker_without_only_one_draft_per_law(self) -> None:
        self.assertEqual(
            drafts_for([EU, CALIFORNIA], RECORDS, NOW, **NO_HISTORY),
            (
                _draft("b-all", "ccpa", STATUTORY, "california"),
                _draft("b-all", "gdpr", STATUTORY, "eu"),
                _draft("b-eu", "gdpr", STATUTORY, "eu"),
            ),
        )

    def test_regions_sharing_a_law_give_one_draft_listing_both(self) -> None:
        records = RECORDS | {(RecordKind.PLACE, "norway"): _active({"label": "n", "law": "gdpr"})}

        drafts = drafts_for([EU, NORWAY], records, NOW, **NO_HISTORY)

        self.assertEqual(drafts[0], _draft("b-all", "gdpr", STATUTORY, "eu", "norway"))

    def test_us_other_person_gets_voluntary_drafts_only(self) -> None:
        self.assertEqual(
            drafts_for([US_OTHER], RECORDS, NOW, **NO_HISTORY),
            (_draft("b-all", "us_other", VOLUNTARY, "us_other"),),
        )

    def test_regions_outside_the_first_buildout_or_no_longer_listed_give_no_draft(self) -> None:
        self.assertEqual(
            drafts_for([EU, UK, UNLISTED], RECORDS, NOW, **NO_HISTORY),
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
                self.assertIs(drafts_for(regions, records, NOW, **NO_HISTORY), reason)
                self.assertIs(applicable_brokers(regions, records, NOW), reason)
        self.assertEqual(drafts_for([EU], laws_only, NOW, **NO_HISTORY), ())

    def test_basis_of_a_date_gated_law_follows_the_given_instant(self) -> None:
        """No first-build-out law is date-gated today; if one were, ``now`` would decide."""
        records = RECORDS | {
            (RecordKind.PLACE, "eu"): _active({"label": "eu", "law": "dpdp"}),
            (RecordKind.LAW, "dpdp"): _active({"name": "dpdp request"}),
        }
        # dpdp comes into force on 2027-05-13 in India (UTC+05:30).
        day_before = datetime(2027, 5, 12, 12, 0, tzinfo=UTC)
        day_after = datetime(2027, 5, 14, 12, 0, tzinfo=UTC)

        before = drafts_for([EU], records, day_before, **NO_HISTORY)
        after = drafts_for([EU], records, day_after, **NO_HISTORY)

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
        """The person sensor counts these; each of their laws gets a draft."""
        brokers = applicable_brokers([EU, CALIFORNIA, UK], RECORDS, NOW)

        self.assertIsInstance(brokers, tuple)
        self.assertEqual([entry.key for entry in brokers], ["b-all", "b-eu"])
        self.assertTrue(all(isinstance(entry, Entry) for entry in brokers))
        self.assertEqual(
            [[basis.regions for basis in entry.bases] for entry in brokers],
            [[("california",), ("eu",)], [("eu",)]],
        )


DRAFT = RequestStatus.DRAFT
APPROVED = RequestStatus.APPROVED
SENT = RequestStatus.SENT


def _stored(
    request_id: int,
    broker_key: str,
    law: str,
    status: RequestStatus,
    *,
    round: int = 1,
    previous_id: int | None = None,
) -> StoredRequest:
    return StoredRequest(
        id=request_id,
        broker_key=broker_key,
        law=law,
        status=status,
        round=round,
        previous_id=previous_id,
    )


def _letter(broker_key: str, age: timedelta, state: LetterState = LetterState.SENT) -> StoredLetter:
    return StoredLetter(broker_key=broker_key, state=state, created_at=NOW - age)


def _next(draft: Draft, previous_id: int | None, round: int = 2) -> Draft:
    return Draft(
        broker_key=draft.broker_key,
        law=draft.law,
        basis=draft.basis,
        regions=draft.regions,
        round=round,
        previous_id=previous_id,
    )


DAYS = timedelta(days=1)
B_ALL_CCPA = _draft("b-all", "ccpa", STATUTORY, "california")
B_ALL_GDPR = _draft("b-all", "gdpr", STATUTORY, "eu")
B_EU_GDPR = _draft("b-eu", "gdpr", STATUTORY, "eu")


class DraftRuleTest(unittest.TestCase):
    """KTD15's target draft set from the person's requests and letters."""

    def derive(self, *, requests=(), letters=(), regions=(EU, CALIFORNIA), now=NOW):
        return drafts_for(regions, RECORDS, now, requests=requests, letters=letters)

    def test_an_approved_request_gets_no_draft_next_to_it(self) -> None:
        approved = (_stored(1, "b-all", "gdpr", APPROVED), _stored(2, "b-eu", "gdpr", APPROVED))

        self.assertEqual(self.derive(requests=approved), (B_ALL_CCPA,))

    def test_a_stored_draft_stays_in_the_target_set(self) -> None:
        stored = (_stored(1, "b-all", "gdpr", DRAFT),)

        self.assertEqual(self.derive(requests=stored), (B_ALL_CCPA, B_ALL_GDPR, B_EU_GDPR))

    def test_a_broker_mailed_200_days_ago_gets_round_2_naming_the_sent_request(self) -> None:
        sent = (_stored(7, "b-eu", "gdpr", SENT),)
        letters = (_letter("b-eu", 200 * DAYS),)

        drafts = self.derive(requests=sent, letters=letters)

        self.assertEqual(drafts, (B_ALL_CCPA, B_ALL_GDPR, _next(B_EU_GDPR, 7)))

    def test_a_broker_mailed_10_days_ago_gets_no_new_draft(self) -> None:
        sent = (_stored(7, "b-all", "gdpr", SENT),)
        letters = (_letter("b-all", 10 * DAYS),)

        self.assertEqual(self.derive(requests=sent, letters=letters), (B_EU_GDPR,))

    def test_the_interval_ends_after_183_days(self) -> None:
        sent = (_stored(7, "b-eu", "gdpr", SENT),)
        cases = {
            "one second before": (183 * DAYS - timedelta(seconds=1), (B_ALL_GDPR,)),
            "exactly 183 days": (183 * DAYS, (B_ALL_GDPR, _next(B_EU_GDPR, 7))),
        }
        for case, (age, drafts) in cases.items():
            with self.subTest(case):
                letters = (_letter("b-eu", age),)
                self.assertEqual(self.derive(requests=sent, letters=letters, regions=(EU,)), drafts)

    def test_the_latest_letter_to_the_broker_sets_the_interval(self) -> None:
        sent = (_stored(7, "b-eu", "gdpr", SENT),)
        letters = (_letter("b-eu", 400 * DAYS), _letter("b-eu", 10 * DAYS))

        self.assertEqual(self.derive(requests=sent, letters=letters, regions=(EU,)), (B_ALL_GDPR,))

    def test_letters_that_may_have_gone_out_hold_and_others_do_not(self) -> None:
        held = {LetterState.SENDING, LetterState.SENT, LetterState.UNKNOWN}
        for state in LetterState:
            with self.subTest(state):
                letters = (_letter("b-eu", 10 * DAYS, state),)
                drafts = self.derive(letters=letters, regions=(EU,))
                expected = (B_ALL_GDPR,) if state in held else (B_ALL_GDPR, B_EU_GDPR)
                self.assertEqual(drafts, expected)

    def test_a_stored_draft_stays_inside_the_interval_and_no_other_law_is_added(self) -> None:
        """A letter under one law holds the broker for every law that has no draft yet."""
        requests = (_stored(3, "b-all", "ccpa", SENT), _stored(4, "b-all", "gdpr", DRAFT))
        letters = (_letter("b-all", 10 * DAYS),)

        drafts = self.derive(requests=requests, letters=letters)

        self.assertEqual(drafts, (B_ALL_GDPR, B_EU_GDPR))

    def test_a_stored_draft_keeps_its_round_and_previous_request(self) -> None:
        requests = (
            _stored(7, "b-eu", "gdpr", SENT),
            _stored(8, "b-eu", "gdpr", SENT, round=2, previous_id=7),
            _stored(9, "b-eu", "gdpr", DRAFT, round=2, previous_id=7),
        )

        drafts = self.derive(requests=requests, regions=(EU,))

        self.assertEqual(drafts, (B_ALL_GDPR, _next(B_EU_GDPR, 7)))

    def test_the_previous_request_is_a_sent_one_of_the_latest_round(self) -> None:
        """Rounds count per broker; within a round the same law is named first."""
        requests = (
            _stored(1, "b-all", "gdpr", SENT),
            _stored(2, "b-all", "ccpa", SENT, round=2, previous_id=1),
            _stored(3, "b-all", "gdpr", SENT, round=2, previous_id=1),
            _stored(4, "b-all", "ccpa", DRAFT, round=3, previous_id=2),
            _stored(5, "b-eu", "gdpr", SENT),
            _stored(6, "b-eu", "gdpr", SENT, round=2, previous_id=5),
        )

        drafts = self.derive(requests=requests)

        self.assertEqual(
            drafts, (_next(B_ALL_CCPA, 2, 3), _next(B_ALL_GDPR, 3, 3), _next(B_EU_GDPR, 6, 3))
        )

    def test_the_same_law_comes_first_also_with_a_lower_id(self) -> None:
        requests = (
            _stored(1, "b-eu", "ccpa", SENT),
            _stored(2, "b-eu", "gdpr", SENT),
            _stored(3, "b-eu", "ccpa", SENT),
        )

        drafts = self.derive(requests=requests, regions=(EU,))

        self.assertEqual(drafts, (B_ALL_GDPR, _next(B_EU_GDPR, 2)))

    def test_the_previous_request_of_another_law_counts_when_the_law_was_never_sent(
        self,
    ) -> None:
        requests = (_stored(1, "b-all", "gdpr", SENT), _stored(2, "b-all", "gdpr", SENT))

        drafts = self.derive(requests=requests)

        self.assertEqual(drafts[0], _next(B_ALL_CCPA, 2))

    def test_a_round_2_draft_never_names_a_draft_or_an_approved_request(self) -> None:
        requests = (
            _stored(1, "b-all", "gdpr", SENT),
            _stored(5, "b-all", "ccpa", APPROVED),
            _stored(9, "b-all", "gdpr", DRAFT),
        )

        drafts = self.derive(requests=requests, regions=(EU, CALIFORNIA))

        self.assertEqual(drafts, (B_ALL_GDPR, B_EU_GDPR))
        sent_ids = {request.id for request in requests if request.status is SENT}
        self.assertEqual(
            {draft.previous_id for draft in drafts if draft.previous_id is not None} - sent_ids,
            set(),
        )

    def test_another_brokers_letter_does_not_hold(self) -> None:
        letters = (_letter("b-other", 10 * DAYS),)

        self.assertEqual(self.derive(letters=letters, regions=(EU,)), (B_ALL_GDPR, B_EU_GDPR))

    def test_nothing_to_draft_ignores_the_history(self) -> None:
        requests = (_stored(1, "b-all", "gdpr", SENT),)
        letters = (_letter("b-all", 10 * DAYS),)

        self.assertIs(
            self.derive(requests=requests, letters=letters, regions=()), NothingToDraft.NO_REGION
        )
        self.assertIs(
            self.derive(requests=requests, letters=letters, regions=(UK,)),
            NothingToDraft.OUTSIDE_FIRST_BUILDOUT,
        )

    def test_round_and_previous_request_go_together(self) -> None:
        for round, previous_id in ((1, 7), (2, None), (0, None)):
            with (
                self.subTest(round=round, previous_id=previous_id),
                self.assertRaisesRegex(ValueError, "^round 1 has no previous request"),
            ):
                _next(B_ALL_GDPR, previous_id, round)


class FixtureDraftsTest(unittest.TestCase):
    """Against the synced fixture upstream (``tests/fixtures/upstream/new``)."""

    ABSENT = ("app-adobe", "more-adresskontor", "more-acxiom")
    """A platform, a business-data entry and a broker for the UK only."""

    @classmethod
    def setUpClass(cls) -> None:
        with tempfile.TemporaryDirectory() as folder:
            conn = store.connect(Path(folder) / "fixture.sqlite3")
            try:
                sync_fixture(conn, now=NOW)
                cls.records = store.load_current(conn)
            finally:
                conn.close()

    def drafts(self, *regions: PersonRegion) -> dict[str, list[Draft]]:
        by_broker: dict[str, list[Draft]] = {}
        for draft in drafts_for(regions, self.records, NOW, **NO_HISTORY):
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
        """Covers AE1: a person in eu only gets as many drafts as the person sensor shows."""
        drafts = drafts_for([EU], self.records, NOW, **NO_HISTORY)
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


class DraftStoreTestCase(unittest.TestCase):
    """A synced database where owner A has Erika and owner B has Max."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "test.sqlite3"
        self.conn = store.connect(self.path)
        self.addCleanup(self.conn.close)
        sync_fixture(self.conn, now=NOW)
        self.records = store.load_current(self.conn)
        self.a = people.parse_ha_user(["user-a"])
        self.b = people.parse_ha_user(["user-b"])
        self.erika = self.add_person(self.a, "Erika Muster", "erika@example.org")
        self.max = self.add_person(self.b, "Max Muster", "max@example.org")
        self.letters = 0

    def add_person(self, owner: people.HaUser, name: str, email: str) -> int:
        return people.add_owned_person(self.conn, owner, name, people.parse_email(email), now=NOW)

    def add_region(self, owner: people.HaUser, person_id: int, code: str) -> None:
        region = people.parse_region_code(code)
        people.add_owned_region(self.conn, owner, person_id, region, now=NOW)

    def remove_region(self, owner: people.HaUser, person_id: int, code: str) -> None:
        people.remove_owned_region(self.conn, owner, person_id, people.parse_region_code(code))

    def derive(self, person_id: int | None = None, now: datetime = NOW) -> Derived:
        return derive_drafts(self.conn, now=now, person_id=person_id)

    def rows(self, person_id: int) -> list[tuple]:
        return self.conn.execute(
            "SELECT broker_key, law, basis, regions, round, previous_id, trigger, status,"
            " created_at FROM request WHERE person_id = ? ORDER BY broker_key, law",
            (person_id,),
        ).fetchall()

    def all_rows(self) -> list[tuple]:
        return self.conn.execute("SELECT * FROM request ORDER BY id").fetchall()

    def non_drafts(self) -> list[tuple]:
        return self.conn.execute(
            "SELECT * FROM request WHERE status <> 'draft' ORDER BY id"
        ).fetchall()

    def request_id(self, person_id: int, broker_key: str, law: str, status: str = "draft") -> int:
        (request_id,) = self.conn.execute(
            "SELECT id FROM request WHERE person_id = ? AND broker_key = ? AND law = ?"
            " AND status = ?",
            (person_id, broker_key, law, status),
        ).fetchone()
        return request_id

    def approve(self, person_id: int, broker_key: str | None = None) -> None:
        """What a later approval writes; here plain SQL, since approval is not built yet."""
        self.conn.execute(
            "UPDATE request SET status = 'approved', approved_at = ?,"
            " approved_recipient = 'privacy@broker.example', approved_text_sha = ?,"
            " approved_broker_sha = ? WHERE person_id = ? AND status = 'draft'"
            " AND (? IS NULL OR broker_key = ?)",
            (store.utc_iso(NOW), "0" * 64, "1" * 64, person_id, broker_key, broker_key),
        )

    def send(self, request_id: int, *, age: timedelta) -> None:
        """Approve the request if needed and link it to a sent letter created ``age`` before NOW."""
        person_id, broker_key = self.conn.execute(
            "SELECT person_id, broker_key FROM request WHERE id = ?", (request_id,)
        ).fetchone()
        self.conn.execute(
            "UPDATE request SET status = 'approved', approved_at = ?,"
            " approved_recipient = 'privacy@broker.example', approved_text_sha = ?,"
            " approved_broker_sha = ? WHERE id = ? AND status = 'draft'",
            (store.utc_iso(NOW), "0" * 64, "1" * 64, request_id),
        )
        self.letters += 1
        created_at = store.utc_iso(NOW - age)
        letter_id = self.conn.execute(
            "INSERT INTO letter (person_id, broker_key, recipient, sender, laws, reference,"
            " message_id, state, created_at, sent_at) VALUES (?, ?, 'privacy@broker.example',"
            " 'shield@mail.example.org', '[]', ?, ?, 'sent', ?, ?)",
            (
                person_id,
                broker_key,
                f"ref-{self.letters}",
                f"<{self.letters}@mail.example.org>",
                created_at,
                created_at,
            ),
        ).lastrowid
        self.conn.execute(
            "UPDATE request SET status = 'sent', letter_id = ? WHERE id = ?",
            (letter_id, request_id),
        )

    def stored_letters(self, person_id: int) -> list[StoredLetter]:
        rows = self.conn.execute(
            "SELECT broker_key, state, created_at FROM letter WHERE person_id = ?", (person_id,)
        )
        return [
            StoredLetter(
                broker_key=broker_key,
                state=LetterState(state),
                created_at=datetime.fromisoformat(created_at),
            )
            for broker_key, state, created_at in rows
        ]


class DeriveDraftsTest(DraftStoreTestCase):
    def test_deriving_twice_with_unchanged_inputs_changes_nothing_the_second_time(self) -> None:
        """Covers R12: the derivation is idempotent."""
        self.add_region(self.a, self.erika, "eu")
        self.add_region(self.a, self.erika, "california")
        first = self.derive(self.erika)
        before = self.all_rows()

        second = self.derive(self.erika)

        self.assertGreater(first.added, 0)
        self.assertEqual((first.changed, first.removed), (0, 0))
        self.assertEqual(second, Derived())
        self.assertEqual(self.all_rows(), before)

    def test_derivation_never_touches_an_approved_or_sent_request(self) -> None:
        """Covers R12: every statement is limited to drafts, whatever the inputs do."""
        self.add_region(self.a, self.erika, "eu")
        self.derive(self.erika)
        self.approve(self.erika, "ca-1000")
        self.send(self.request_id(self.erika, "ca-1001", "gdpr"), age=10 * DAYS)
        self.conn.execute(
            "UPDATE upstream_record SET removed_run = 1"
            " WHERE kind = 'broker' AND key IN ('ca-1000', 'ca-1001')"
        )
        non_drafts = self.non_drafts()
        self.assertEqual(len(non_drafts), 2)

        derived = self.derive(self.erika)
        self.remove_region(self.a, self.erika, "eu")
        emptied = self.derive(self.erika)

        self.assertEqual(derived, Derived())
        self.assertGreater(emptied.removed, 0)
        self.assertEqual(self.all_rows(), non_drafts)

    def test_derivation_stores_one_derived_first_round_draft_per_broker_and_law(self) -> None:
        """Covers R12 and AE1."""
        self.add_region(self.a, self.erika, "eu")
        expected = len(applicable_entries(["eu"], self.records, NOW).brokers)

        derived = self.derive(self.erika)

        self.assertEqual(derived, Derived(added=expected))
        self.assertEqual(count_owned_drafts(self.conn, self.a, self.erika), expected)
        rows = self.rows(self.erika)
        self.assertEqual(len(rows), expected)
        self.assertEqual(
            {row[2:] for row in rows},
            {
                (
                    "statutory",
                    '["eu"]',
                    1,
                    None,
                    Trigger.DERIVED.value,
                    RequestStatus.DRAFT.value,
                    "2026-12-17T09:00:00+00:00",
                )
            },
        )
        self.assertIn("ca-1000", {row[0] for row in rows})

    def test_adding_a_region_adds_only_the_missing_drafts(self) -> None:
        self.add_region(self.a, self.erika, "eu")
        self.derive(self.erika)
        self.add_region(self.a, self.erika, "california")
        california_brokers = applicable_entries(["california"], self.records, NOW).brokers

        derived = self.derive(self.erika)

        self.assertEqual(derived, Derived(added=len(california_brokers)))
        self.assertEqual({law for _, law, *_ in self.rows(self.erika)}, {"gdpr", "ccpa"})

    def test_removing_eu_deletes_the_gdpr_drafts_and_keeps_approved_and_sent_ones(self) -> None:
        """Covers AE9: the GDPR drafts disappear at once; nothing past draft changes."""
        self.add_region(self.a, self.erika, "eu")
        self.add_region(self.a, self.erika, "california")
        self.derive(self.erika)
        self.approve(self.erika, "ca-1000")
        self.send(self.request_id(self.erika, "ca-1001", "gdpr"), age=10 * DAYS)
        gdpr_drafts = self.conn.execute(
            "SELECT count(*) FROM request WHERE law = 'gdpr' AND status = 'draft'"
        ).fetchone()[0]
        non_drafts = self.non_drafts()
        ccpa = [row for row in self.rows(self.erika) if row[1] == "ccpa" and row[7] == "draft"]

        self.remove_region(self.a, self.erika, "eu")
        derived = self.derive(self.erika)

        self.assertEqual(derived, Derived(removed=gdpr_drafts))
        self.assertEqual(self.non_drafts(), non_drafts)
        self.assertEqual(
            [row for row in self.rows(self.erika) if row[7] == "draft"],
            ccpa,
        )

    def test_removing_the_last_region_deletes_every_draft(self) -> None:
        """Nothing to draft is an empty target set, so no stale draft stays."""
        self.add_region(self.a, self.erika, "eu")
        drafted = self.derive(self.erika).added
        self.remove_region(self.a, self.erika, "eu")

        self.assertEqual(self.derive(self.erika), Derived(removed=drafted))
        self.assertEqual(self.rows(self.erika), [])

    def test_a_broker_removed_upstream_loses_its_draft_and_one_added_gains_one(self) -> None:
        self.add_region(self.a, self.erika, "eu")
        self.derive(self.erika)
        self.conn.execute(
            "UPDATE upstream_record SET removed_run = 1 WHERE kind = 'broker' AND key = 'ca-1000'"
        )
        self.conn.execute(
            "INSERT INTO upstream_record (kind, key, fields, first_seen_run, last_changed_run)"
            " SELECT kind, 'newco', json_set(fields, '$.name', 'Newco'), first_seen_run,"
            " last_changed_run FROM upstream_record WHERE kind = 'broker' AND key = 'ca-1001'"
        )

        derived = self.derive(self.erika)

        self.assertEqual(derived, Derived(added=1, removed=1))
        brokers = {row[0] for row in self.rows(self.erika)}
        self.assertIn("newco", brokers)
        self.assertNotIn("ca-1000", brokers)

    def test_a_date_gate_passing_updates_the_basis_of_drafts_and_no_approved_request(self) -> None:
        """No first-build-out law is date-gated today; if one were, ``now`` would decide."""
        self.add_region(self.a, self.erika, "eu")
        self.conn.execute(
            "UPDATE upstream_record SET fields = json_set(fields, '$.law', 'dpdp')"
            " WHERE kind = 'place' AND key = 'eu'"
        )
        # dpdp comes into force on 2027-05-13 in India (UTC+05:30).
        day_before = datetime(2027, 5, 12, 12, 0, tzinfo=UTC)
        day_after = datetime(2027, 5, 14, 12, 0, tzinfo=UTC)
        drafted = self.derive(self.erika, now=day_before).added
        self.approve(self.erika, "ca-1000")
        approved = self.non_drafts()

        derived = self.derive(self.erika, now=day_after)

        self.assertEqual(derived, Derived(changed=drafted - 1))
        self.assertEqual(self.non_drafts(), approved)
        self.assertEqual(approved[0][4], "voluntary")
        self.assertEqual(
            {row[2] for row in self.rows(self.erika) if row[7] == "draft"}, {"statutory"}
        )
        self.assertEqual(self.derive(self.erika, now=day_after), Derived())

    def test_a_letter_sent_183_days_ago_brings_a_round_2_draft(self) -> None:
        self.add_region(self.a, self.erika, "eu")
        self.derive(self.erika)
        sent_id = self.request_id(self.erika, "ca-1000", "gdpr")
        self.send(sent_id, age=183 * DAYS)

        held = self.derive(self.erika, now=NOW - DAYS)
        derived = self.derive(self.erika)

        self.assertEqual(held, Derived())
        self.assertEqual(derived, Derived(added=1))
        (row,) = [row for row in self.rows(self.erika) if row[0] == "ca-1000" and row[7] == "draft"]
        self.assertEqual(row[4:6], (2, sent_id))
        self.assertEqual(self.derive(self.erika), Derived())

    def test_a_draft_a_withdraw_left_inside_the_interval_survives(self) -> None:
        """Covers AE6 and KTD2: a stored draft stays whatever the interval."""
        self.add_region(self.a, self.erika, "eu")
        self.add_region(self.a, self.erika, "california")
        self.derive(self.erika)
        self.send(self.request_id(self.erika, "ca-1000", "ccpa"), age=10 * DAYS)
        self.approve(self.erika, "ca-1000")
        # A withdraw returns the approved, unsent request to draft.
        self.conn.execute(
            "UPDATE request SET status = 'draft', approved_at = NULL, approved_recipient = NULL,"
            " approved_text_sha = NULL, approved_broker_sha = NULL WHERE status = 'approved'"
        )
        before = self.all_rows()

        self.assertEqual(self.derive(self.erika), Derived())
        self.assertEqual(self.all_rows(), before)
        withdrawn = self.request_id(self.erika, "ca-1000", "gdpr")
        self.assertIn(withdrawn, [row[0] for row in before])

    def test_a_new_regions_draft_stays_after_the_queued_letter_to_its_broker_goes_out(
        self,
    ) -> None:
        """A letter under GDPR leaves the broker's CCPA draft in place, held by the interval."""
        self.add_region(self.a, self.erika, "eu")
        self.derive(self.erika)
        self.approve(self.erika)
        self.add_region(self.a, self.erika, "california")
        self.assertGreater(self.derive(self.erika).added, 0)
        ccpa = self.request_id(self.erika, "ca-1000", "ccpa")

        self.send(self.request_id(self.erika, "ca-1000", "gdpr", "approved"), age=timedelta())
        later = [self.derive(self.erika), self.derive(self.erika, now=NOW + 30 * DAYS)]

        self.assertEqual(later, [Derived(), Derived()])
        self.assertEqual(self.request_id(self.erika, "ca-1000", "ccpa"), ccpa)
        self.assertIn("ca-1000", interval_ends(self.stored_letters(self.erika), NOW + 30 * DAYS))

    def test_an_approved_request_and_a_draft_never_share_a_broker_and_law(self) -> None:
        """Covers R12: the open-request index refuses a draft next to an approved request."""
        self.add_region(self.a, self.erika, "eu")
        self.derive(self.erika)
        self.approve(self.erika, "ca-1000")

        self.assertEqual(self.derive(self.erika), Derived())
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "INSERT INTO request (person_id, broker_key, law, basis, regions, round,"
                " trigger, status, created_at) VALUES (?, 'ca-1000', 'gdpr', 'statutory',"
                " '[\"eu\"]', 1, 'derived', 'draft', ?)",
                (self.erika, store.utc_iso(NOW)),
            )

    def test_derivation_while_an_approval_commits_leaves_one_open_request_per_pair(self) -> None:
        """Covers R12: the derivation waits for the approval and keeps what it wrote."""
        self.add_region(self.a, self.erika, "eu")
        self.add_region(self.a, self.erika, "california")
        self.derive(self.erika)
        approval = store.connect(self.path)
        self.addCleanup(approval.close)
        approval.execute("BEGIN IMMEDIATE")
        approval.execute(
            "UPDATE request SET status = 'approved', approved_at = ?,"
            " approved_recipient = 'privacy@broker.example', approved_text_sha = ?,"
            " approved_broker_sha = ? WHERE person_id = ?",
            (store.utc_iso(NOW), "0" * 64, "1" * 64, self.erika),
        )
        results: list[Derived] = []
        started = threading.Event()

        def derive() -> None:
            conn = store.connect(self.path)
            try:
                started.set()
                results.append(derive_drafts(conn, now=NOW, person_id=self.erika))
            finally:
                conn.close()

        thread = threading.Thread(target=derive)
        thread.start()
        started.wait()
        time.sleep(0.1)
        approval.execute("COMMIT")
        thread.join()

        self.assertEqual(results, [Derived()])
        self.assertEqual(count_owned_drafts(self.conn, self.a, self.erika), 0)
        pairs = self.conn.execute(
            "SELECT broker_key, law, count(*) FROM request WHERE person_id = ?"
            " AND status IN ('draft', 'approved') GROUP BY broker_key, law HAVING count(*) > 1",
            (self.erika,),
        ).fetchall()
        self.assertEqual(pairs, [])

    def test_a_region_change_for_one_person_leaves_every_other_person_as_they_were(self) -> None:
        self.add_region(self.a, self.erika, "eu")
        self.add_region(self.b, self.max, "eu")
        self.derive()
        max_rows = self.rows(self.max)
        self.add_region(self.a, self.erika, "california")

        self.derive(self.erika)
        self.remove_region(self.a, self.erika, "eu")
        self.derive(self.erika)

        self.assertEqual(self.rows(self.max), max_rows)
        self.assertEqual({row[1] for row in self.rows(self.erika)}, {"ccpa"})

    def test_an_interval_for_another_person_does_not_block(self) -> None:
        self.add_region(self.a, self.erika, "eu")
        self.add_region(self.b, self.max, "eu")
        self.derive(self.max)
        self.send(self.request_id(self.max, "ca-1000", "gdpr"), age=10 * DAYS)

        self.derive(self.erika)

        self.assertIn("ca-1000", {row[0] for row in self.rows(self.erika)})

    def test_every_person_is_derived_with_or_without_an_owner(self) -> None:
        cli = people.add_person(self.conn, "Cli Person", now=NOW)
        people.add_region(self.conn, cli, "eu", now=NOW)
        self.add_region(self.a, self.erika, "eu")
        self.add_region(self.b, self.max, "california")

        derived = self.derive()

        counts = [len(self.rows(person_id)) for person_id in (self.erika, self.max, cli)]
        self.assertTrue(all(counts), counts)
        self.assertEqual(derived, Derived(added=sum(counts)))
        self.assertEqual(self.derive(), Derived())

    def test_a_missing_person_derives_nothing(self) -> None:
        self.assertEqual(self.derive(999), Derived())

    def test_a_region_upstream_no_longer_lists_gives_no_draft(self) -> None:
        """Covers R9."""
        self.add_region(self.a, self.erika, "eu")
        self.add_region(self.a, self.erika, "california")
        sync_fixture(self.conn, now=NOW, without="eu")

        self.derive(self.erika)

        self.assertEqual({law for _, law, *_ in self.rows(self.erika)}, {"ccpa"})

    def test_before_the_first_sync_nothing_is_drafted(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            conn = store.connect(Path(folder) / "fresh.sqlite3")
            try:
                person_id = people.add_person(conn, "Erika Muster", now=NOW)
                conn.execute(
                    "INSERT INTO person_region (person_id, code, added_at) VALUES (?, 'eu', ?)",
                    (person_id, store.utc_iso(NOW)),
                )

                self.assertEqual(derive_drafts(conn, now=NOW), Derived())
                self.assertEqual(conn.execute("SELECT count(*) FROM request").fetchone(), (0,))
            finally:
                conn.close()

    def test_two_connections_deriving_at_once_create_each_draft_once(self) -> None:
        """Covers R12 for two writes deriving at the same moment."""
        self.add_region(self.a, self.erika, "eu")
        expected = len(applicable_entries(["eu"], self.records, NOW).brokers)
        barrier = threading.Barrier(2)
        results: list[Derived] = []

        def derive() -> None:
            conn = store.connect(self.path)
            try:
                barrier.wait()
                results.append(derive_drafts(conn, now=NOW, person_id=self.erika))
            finally:
                conn.close()

        threads = [threading.Thread(target=derive) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(
            sorted(results, key=lambda derived: derived.added), [Derived(), Derived(added=expected)]
        )
        self.assertEqual(count_owned_drafts(self.conn, self.a, self.erika), expected)

    def test_deleting_the_person_deletes_their_drafts(self) -> None:
        """Covers R12."""
        self.add_region(self.a, self.erika, "eu")
        self.add_region(self.b, self.max, "eu")
        self.derive()
        drafted = len(self.rows(self.max))

        people.delete_owned_person(self.conn, self.a, self.erika)

        self.assertEqual(self.rows(self.erika), [])
        self.assertEqual(len(self.rows(self.max)), drafted)


class CrossOwnerDraftsTest(DraftStoreTestCase):
    def test_foreign_owner_less_and_missing_ids_count_with_the_same_not_found(self) -> None:
        """Covers the isolation gate: B's count of A's person equals a missing ID."""
        self.add_region(self.a, self.erika, "eu")
        cli = people.add_person(self.conn, "Cli Person", now=NOW)
        people.add_region(self.conn, cli, "eu", now=NOW)
        self.derive()
        messages = set()
        for person_id in (self.erika, cli, 999):
            with self.subTest(person=person_id), self.assertRaises(NotFound) as raised:
                count_owned_drafts(self.conn, self.b, person_id)
            messages.add(str(raised.exception))

        self.assertEqual(messages, {str(NotFound())})
        self.assertEqual(count_owned_drafts(self.conn, self.b, self.max), 0)


if __name__ == "__main__":
    unittest.main()
