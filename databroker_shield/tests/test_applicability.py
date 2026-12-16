"""Tests for which broker-list entries apply to a person, and on which legal basis."""

import unittest
from datetime import UTC, datetime

from databroker_shield.applicability import (
    Applicability,
    Basis,
    BasisKind,
    Entry,
    Reason,
    applicable_entries,
)
from databroker_shield.sync import PLATFORM_SOURCE, StoredRecord
from databroker_shield.upstream import RecordKind

BROKER = RecordKind.BROKER
STATUTORY = BasisKind.STATUTORY
VOLUNTARY = BasisKind.VOLUNTARY
UNKNOWN = BasisKind.UNKNOWN_REGION
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)

# Place code -> (label, law key), as in the fixture's laws.py PLACES.
PLACES = {
    "belize": ("Belize", "policy"),
    "california": ("California", "ccpa"),
    "eu": ("European Union, Norway, Iceland or Liechtenstein", "gdpr"),
    "india": ("India", "dpdp"),
    "montenegro": ("Montenegro", "me_pdpl"),
    "other": ("Anywhere else", "policy"),
    "paraguay": ("Paraguay", "ley_7593"),
    "uk": ("United Kingdom", "uk_gdpr"),
    "us_other": ("Another US state", "us_other"),
}
# Law key -> name, as in the fixture's laws.py LAW_NAME.
LAW_NAMES = {
    "ccpa": "California Consumer Privacy Act deletion and opt-out request",
    "dpdp": "Personal data deletion request (India)",
    "gdpr": "GDPR Article 17 erasure and Article 21 objection",
    "ley_7593": "Paraguay Law 7593/2025 deletion and direct marketing objection",
    "me_pdpl": "Montenegro objection to direct marketing and deletion request",
    "policy": "Deletion request under your privacy policy",
    "uk_gdpr": "UK GDPR Article 17 erasure and Article 21 objection",
    "us_other": "State privacy law deletion and opt-out request",
}


def _active(fields: dict) -> StoredRecord:
    return StoredRecord(fields=fields, removed=False)


def _removed(fields: dict) -> StoredRecord:
    return StoredRecord(fields=fields, removed=True)


def _broker(name: str, **fields) -> dict:
    return {
        "name": name,
        "email": None,
        "source": None,
        "same_as": None,
        "only": [],
        "business": False,
    } | fields


def _laws(*, without: frozenset = frozenset()) -> dict:
    records = {
        (RecordKind.PLACE, code): _active({"label": label, "law": law})
        for code, (label, law) in PLACES.items()
        if code not in without
    }
    records |= {
        (RecordKind.LAW, key): _active(
            {
                "name": name,
                "text": "text",
                "regulator_name": None,
                "regulator_route": "route",
                "deadline_days": 30,
            }
        )
        for key, name in LAW_NAMES.items()
    }
    return records


def _records(brokers: dict, *, without: frozenset = frozenset(), extra: dict | None = None):
    return (
        _laws(without=without)
        | {(BROKER, key): _active(fields) for key, fields in brokers.items()}
        | (extra or {})
    )


def _basis(kind: BasisKind, law: str, *regions: str) -> Basis:
    return Basis(kind=kind, law=law, law_name=LAW_NAMES[law], regions=regions)


def _unknown(code: str) -> Basis:
    return Basis(kind=UNKNOWN, law=None, law_name=None, regions=(code,))


def _only(name: str, key: str, *bases: Basis) -> Applicability:
    return Applicability(
        brokers=(Entry(key=key, name=name, bases=bases),), platforms=(), business=()
    )


class EntrySelectionTest(unittest.TestCase):
    def test_only_decides_and_bases_follow_the_covered_regions(self) -> None:
        """Covers AE2."""
        records = _records(
            {
                "ca-2": _broker("EU only", only=["eu"]),
                "ca-1": _broker("Everywhere"),
                "ca-3": _broker("UK only", only=["uk"]),
            }
        )

        result = applicable_entries(["eu", "california", "eu"], records, NOW)

        self.assertEqual(
            result,
            Applicability(
                brokers=(
                    Entry(
                        key="ca-1",
                        name="Everywhere",
                        bases=(
                            _basis(STATUTORY, "ccpa", "california"),
                            _basis(STATUTORY, "gdpr", "eu"),
                        ),
                    ),
                    Entry(key="ca-2", name="EU only", bases=(_basis(STATUTORY, "gdpr", "eu"),)),
                ),
                platforms=(),
                business=(),
            ),
        )

    def test_alias_never_appears_and_its_canonical_entry_applies_once(self) -> None:
        """Covers AE3."""
        records = _records(
            {
                "ca-1175": _broker("Acxiom LLC"),
                "more-acxiom": _broker("Acxiom Limited", only=["uk"], same_as="ca-1175"),
            }
        )

        result = applicable_entries(["uk"], records, NOW)

        self.assertEqual(result, _only("Acxiom LLC", "ca-1175", _basis(STATUTORY, "uk_gdpr", "uk")))

    def test_removed_and_left_out_entries(self) -> None:
        left_out = {"name": "Left out", "checked": None, "why": None}
        cases = [
            ("removed broker", {(BROKER, "ca-1"): _removed(_broker("Broker"))}, False),
            ("active left_out", {(RecordKind.LEFT_OUT, "ca-1"): _active(left_out)}, False),
            ("removed left_out", {(RecordKind.LEFT_OUT, "ca-1"): _removed(left_out)}, True),
        ]
        for label, extra, applies in cases:
            with self.subTest(label):
                records = _records({"ca-1": _broker("Broker")}) | extra

                result = applicable_entries(["uk"], records, NOW)

                expected = (
                    _only("Broker", "ca-1", _basis(STATUTORY, "uk_gdpr", "uk"))
                    if applies
                    else Applicability(brokers=(), platforms=(), business=())
                )
                self.assertEqual(result, expected)

    def test_corrections_never_change_applicability(self) -> None:
        dead = {(RecordKind.DEAD_ADDRESS, "privacy@broker.invalid"): _active({"note": "bounced"})}
        found = {
            (RecordKind.FOUND_CONTACT, "ca-1"): _active(
                {
                    "name": None,
                    "email": "new@broker.invalid",
                    "rights_url": None,
                    "request_subject": None,
                    "checked": None,
                    "why": None,
                    "preferred": True,
                }
            )
        }
        broker = {"ca-1": _broker("Broker", email="privacy@broker.invalid", only=["uk"])}
        expected = _only("Broker", "ca-1", _basis(STATUTORY, "uk_gdpr", "uk"))
        for label, extra in [("dead address", dead), ("found contact", found)]:
            with self.subTest(label):
                result = applicable_entries(["uk"], _records(broker, extra=extra), NOW)

                self.assertEqual(result, expected)

    def test_platforms_and_business_entries_have_their_own_lists(self) -> None:
        records = _records(
            {
                "ca-1": _broker("Broker"),
                "ca-2": _broker("Business data", business=True),
                "ca-3": _broker("Business, elsewhere", business=True, only=["eu"]),
                "app-x": _broker("Platform by id", business=True),
                "more-y": _broker("Platform by source", source=PLATFORM_SOURCE),
                "more-z": _broker("Platform, elsewhere", source=PLATFORM_SOURCE, only=["eu"]),
            }
        )

        result = applicable_entries(["uk"], records, NOW)

        uk = (_basis(STATUTORY, "uk_gdpr", "uk"),)
        self.assertEqual(
            result,
            Applicability(
                brokers=(Entry(key="ca-1", name="Broker", bases=uk),),
                platforms=(
                    Entry(key="app-x", name="Platform by id", bases=uk),
                    Entry(key="more-y", name="Platform by source", bases=uk),
                ),
                business=(Entry(key="ca-2", name="Business data", bases=uk),),
            ),
        )


class BasisTest(unittest.TestCase):
    def test_basis_per_region_set_and_instant(self) -> None:
        def at(month: int, day: int, hour: int, minute: int) -> datetime:
            return datetime(2027, month, day, hour, minute, tzinfo=UTC)

        cases = [
            (
                "policy places merge",
                ["other", "belize"],
                NOW,
                [(VOLUNTARY, "policy", "belize", "other")],
            ),
            ("us_other", ["us_other"], NOW, [(VOLUNTARY, "us_other", "us_other")]),
            (
                "paraguay before",
                ["paraguay"],
                at(11, 27, 2, 59),
                [(VOLUNTARY, "policy", "paraguay")],
            ),
            (
                "paraguay from",
                ["paraguay"],
                at(11, 27, 3, 0),
                [(STATUTORY, "ley_7593", "paraguay")],
            ),
            (
                "paraguay merges with policy before",
                ["paraguay", "other"],
                at(11, 27, 2, 59),
                [(VOLUNTARY, "policy", "other", "paraguay")],
            ),
            ("india before", ["india"], at(5, 12, 18, 29), [(VOLUNTARY, "dpdp", "india")]),
            ("india from", ["india"], at(5, 12, 18, 30), [(STATUTORY, "dpdp", "india")]),
            (
                "montenegro before",
                ["montenegro"],
                at(3, 18, 22, 59),
                [(STATUTORY, "me_pdpl", "montenegro")],
            ),
            (
                "montenegro from",
                ["montenegro"],
                at(3, 18, 23, 0),
                [(VOLUNTARY, "me_pdpl", "montenegro")],
            ),
        ]
        records = _records({"ca-1": _broker("Broker")})
        for label, regions, now, bases in cases:
            with self.subTest(label):
                result = applicable_entries(regions, records, now)

                expected = tuple(_basis(kind, law, *codes) for kind, law, *codes in bases)
                self.assertEqual(result, _only("Broker", "ca-1", *expected))

    def test_region_no_longer_listed_is_unknown_and_never_merges(self) -> None:
        """Covers AE5, for a person who still holds a listed region."""
        records = _records({"ca-1": _broker("Broker")}, without=frozenset({"eu", "us_other"}))

        result = applicable_entries(["us_other", "uk", "eu"], records, NOW)

        self.assertEqual(
            result,
            _only(
                "Broker",
                "ca-1",
                _unknown("eu"),
                _basis(STATUTORY, "uk_gdpr", "uk"),
                _unknown("us_other"),
            ),
        )


class ReasonTest(unittest.TestCase):
    def test_reason_when_nothing_can_apply(self) -> None:
        broker = {"ca-1": _broker("Broker")}
        cases = [
            ("no regions", [], _records(broker), Reason.NO_REGIONS),
            (
                "no regions before no places",
                [],
                _records(broker, without=frozenset(PLACES)),
                Reason.NO_REGIONS,
            ),
            ("no places", ["eu"], _records(broker, without=frozenset(PLACES)), Reason.NO_PLACES),
        ]
        for label, regions, records, reason in cases:
            with self.subTest(label):
                self.assertIs(applicable_entries(regions, records, NOW), reason)

    def test_a_person_whose_only_region_was_dropped_gets_unknown_region_bases(self) -> None:
        """Covers Slice 1b AE5: no guessed law, but no silent empty result either."""
        records = _records({"ca-1": _broker("Broker")}) | {
            (RecordKind.PLACE, "eu"): _removed({"label": "EU", "law": "gdpr"})
        }

        result = applicable_entries(["eu"], records, NOW)

        self.assertEqual(
            [(entry.key, entry.bases) for entry in result.brokers],
            [
                (
                    "ca-1",
                    (
                        Basis(
                            kind=BasisKind.UNKNOWN_REGION, law=None, law_name=None, regions=("eu",)
                        ),
                    ),
                )
            ],
        )


if __name__ == "__main__":
    unittest.main()
