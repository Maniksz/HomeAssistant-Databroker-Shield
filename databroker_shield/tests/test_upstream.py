"""Tests for parsing the upstream broker list and its corrections."""

import json
import unittest
from pathlib import Path

from databroker_shield.upstream import (
    BrokerEntry,
    ParseError,
    RecordKind,
    parse_snapshot,
)

FIXTURES = Path(__file__).parent / "fixtures" / "upstream"


def _read(folder: str) -> tuple[bytes, bytes]:
    base = FIXTURES / folder
    return (base / "brokers.json").read_bytes(), (base / "more_brokers.json").read_bytes()


def _bodies(brokers: dict, *, dead=None, found=None, left_out=None) -> tuple[bytes, bytes]:
    more = {
        "dead": dead or {},
        "found": found or {},
        "left_out": left_out or {},
    }
    return json.dumps({"brokers": brokers}).encode(), json.dumps(more).encode()


def _count(snapshot, kind: RecordKind) -> int:
    return sum(1 for record_kind, _ in snapshot.records if record_kind is kind)


class RealFixtureTest(unittest.TestCase):
    def test_new_fixture_parses_every_record(self) -> None:
        snapshot = parse_snapshot(*_read("new"))

        self.assertEqual(_count(snapshot, RecordKind.BROKER), 1773)
        self.assertEqual(_count(snapshot, RecordKind.DEAD_ADDRESS), 16)
        self.assertEqual(_count(snapshot, RecordKind.FOUND_CONTACT), 19)
        self.assertEqual(_count(snapshot, RecordKind.LEFT_OUT), 20)
        self.assertEqual(snapshot.invalid, {})

    def test_old_fixture_parses_every_record(self) -> None:
        snapshot = parse_snapshot(*_read("old"))

        self.assertEqual(_count(snapshot, RecordKind.BROKER), 1742)
        self.assertEqual(_count(snapshot, RecordKind.DEAD_ADDRESS), 14)
        self.assertEqual(_count(snapshot, RecordKind.FOUND_CONTACT), 16)
        self.assertEqual(_count(snapshot, RecordKind.LEFT_OUT), 19)
        self.assertEqual(snapshot.invalid, {})


class NormalFormTest(unittest.TestCase):
    def _broker(self, entry: dict) -> BrokerEntry:
        snapshot = parse_snapshot(*_bodies({"ca-1": entry}))
        return snapshot.records[(RecordKind.BROKER, "ca-1")]

    def test_empty_string_and_missing_key_are_the_same(self) -> None:
        with_empty = self._broker({"name": "Acme", "email": "", "delete_url": ""})
        without = self._broker({"name": "Acme"})

        self.assertEqual(with_empty, without)
        self.assertIsNone(with_empty.email)

    def test_strings_are_trimmed(self) -> None:
        broker = self._broker({"name": "  Acme  ", "email": " privacy@acme.example "})

        self.assertEqual(broker.name, "Acme")
        self.assertEqual(broker.email, "privacy@acme.example")

    def test_regions_are_sorted_without_duplicates(self) -> None:
        broker = self._broker({"name": "Acme", "only": ["uk", "eu", "uk"]})

        self.assertEqual(broker.only, ("eu", "uk"))

    def test_missing_business_means_false(self) -> None:
        self.assertIs(self._broker({"name": "Acme"}).business, False)
        self.assertEqual(
            self._broker({"name": "Acme"}),
            self._broker({"name": "Acme", "business": False}),
        )

    def test_stored_fields_are_plain_json_values(self) -> None:
        broker = self._broker({"name": "Acme", "only": ["eu"], "business": True})

        fields = broker.fields()

        self.assertEqual(fields["only"], ["eu"])
        self.assertIs(fields["business"], True)
        self.assertEqual(json.loads(json.dumps(fields)), fields)


class WarningsAndInvalidEntriesTest(unittest.TestCase):
    def test_unknown_field_is_counted_in_a_warning(self) -> None:
        snapshot = parse_snapshot(
            *_bodies(
                {
                    "ca-1": {"name": "Acme", "checked": "2026-12-01"},
                    "ca-2": {"name": "Beta", "checked": "2026-12-02"},
                }
            )
        )

        self.assertIn((RecordKind.BROKER, "ca-1"), snapshot.records)
        self.assertIn("unknown broker field 'checked' in 2 entries", snapshot.warnings)

    def test_malformed_entries_are_invalid_and_the_rest_parses(self) -> None:
        snapshot = parse_snapshot(
            *_bodies(
                {
                    "ca-1": {"name": "   "},
                    "ca-2": {"name": "Beta", "only": "eu"},
                    "ca-3": {"name": "Gamma"},
                    "ca-4": "just text",
                    "ca-5": {"name": 5},
                    "ca-6": {"name": "Zeta", "business": "yes"},
                    "ca-7": {"name": "Eta", "only": []},
                    "ca-8": {"name": "Theta", "only": ["  "]},
                }
            )
        )

        self.assertEqual(
            {key: reason for (_, key), reason in snapshot.invalid.items()},
            {
                "ca-1": "field 'name' is required",
                "ca-2": "field 'only' must be a list of text",
                "ca-4": "entry is not an object",
                "ca-5": "field 'name' must be text",
                "ca-6": "field 'business' must be true or false",
                "ca-7": "field 'only' lists no region",
                "ca-8": "field 'only' lists no region",
            },
        )
        self.assertEqual(list(snapshot.records), [(RecordKind.BROKER, "ca-3")])

    def test_null_flag_means_false_and_blank_regions_are_dropped(self) -> None:
        snapshot = parse_snapshot(
            *_bodies({"ca-1": {"name": "Acme", "business": None, "only": ["eu", " "]}})
        )

        broker = snapshot.records[(RecordKind.BROKER, "ca-1")]
        self.assertEqual((broker.business, broker.only), (False, ("eu",)))

    def test_alias_to_missing_broker_is_kept_with_a_warning(self) -> None:
        snapshot = parse_snapshot(*_bodies({"tx-1": {"name": "Acme", "same_as": "ca-404"}}))

        self.assertEqual(snapshot.records[(RecordKind.BROKER, "tx-1")].same_as, "ca-404")
        self.assertIn("broker 'tx-1' is an alias of missing 'ca-404'", snapshot.warnings)

    def test_dead_address_is_keyed_lowercased(self) -> None:
        snapshot = parse_snapshot(*_bodies({}, dead={" Privacy@Acme.EXAMPLE ": "Bounced."}))

        record = snapshot.records[(RecordKind.DEAD_ADDRESS, "privacy@acme.example")]
        self.assertEqual(record.note, "Bounced.")


class StructuralErrorTest(unittest.TestCase):
    def test_broken_top_level_structures_raise(self) -> None:
        _, more = _bodies({})
        empty = b'{"brokers": {}}'
        cases = [
            (b"{}", more, "brokers.json must hold an object named 'brokers'"),
            (b'{"brokers": []}', more, "brokers.json must hold an object named 'brokers'"),
            (b"<html>rate limited</html>", more, "brokers.json is not valid JSON"),
            (b'{"brokers": {"ca-1": {"name": "Ac', more, "brokers.json is not valid JSON"),
            (b"[]", more, "brokers.json must hold a JSON object at the top level"),
            (empty, b"[]", "more_brokers.json must hold a JSON object at the top level"),
            (
                empty,
                b'{"found": {}, "left_out": {}}',
                "more_brokers.json must hold an object named 'dead'",
            ),
            (
                empty,
                b'{"dead": {}, "left_out": {}}',
                "more_brokers.json must hold an object named 'found'",
            ),
            (
                empty,
                b'{"dead": {}, "found": {}}',
                "more_brokers.json must hold an object named 'left_out'",
            ),
        ]
        for brokers_body, more_body, message in cases:
            with self.subTest(message, brokers_body=brokers_body, more_body=more_body):
                with self.assertRaises(ParseError) as raised:
                    parse_snapshot(brokers_body, more_body)
                self.assertTrue(str(raised.exception).startswith(message), raised.exception)


if __name__ == "__main__":
    unittest.main()
