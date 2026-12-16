"""Tests for the pure diff between stored upstream records and a new snapshot."""

import json
import unittest
from collections import Counter
from pathlib import Path

from databroker_shield.sync import ChangeType, StoredRecord, Totals, count_totals, diff
from databroker_shield.upstream import RecordKind, parse_snapshot

FIXTURES = Path(__file__).parent / "fixtures" / "upstream"
BROKER = RecordKind.BROKER


def _fixture(folder: str):
    base = FIXTURES / folder
    return parse_snapshot(
        (base / "brokers.json").read_bytes(), (base / "more_brokers.json").read_bytes()
    )


def _snapshot(brokers: dict):
    more = {"dead": {}, "found": {}, "left_out": {}}
    return parse_snapshot(json.dumps({"brokers": brokers}).encode(), json.dumps(more).encode())


def _stored(snapshot, *, removed: frozenset = frozenset()):
    return {
        key: StoredRecord(fields=record.fields(), removed=key in removed)
        for key, record in snapshot.records.items()
    }


def _tally(changes) -> Counter:
    return Counter((change.kind, change.type) for change in changes)


class FixtureDiffTest(unittest.TestCase):
    def test_old_to_new_fixture(self) -> None:
        """Covers AE2."""
        changes = diff(_stored(_fixture("old")), _fixture("new"))

        self.assertEqual(
            _tally(changes),
            Counter(
                {
                    (BROKER, ChangeType.ADDED): 32,
                    (BROKER, ChangeType.REMOVED): 1,
                    (RecordKind.DEAD_ADDRESS, ChangeType.ADDED): 2,
                    (RecordKind.FOUND_CONTACT, ChangeType.ADDED): 3,
                    (RecordKind.LEFT_OUT, ChangeType.ADDED): 1,
                }
            ),
        )
        removed = [change.key for change in changes if change.type is ChangeType.REMOVED]
        self.assertEqual(removed, ["more-reworld-media-unify-group"])

    def test_same_snapshot_yields_nothing(self) -> None:
        snapshot = _fixture("new")

        self.assertEqual(diff(_stored(snapshot), snapshot), [])


class FieldChangeTest(unittest.TestCase):
    def test_changed_email_lists_only_that_field(self) -> None:
        before = _stored(_snapshot({"ca-1": {"name": "Acme", "email": "old@acme.example"}}))
        after = _snapshot({"ca-1": {"name": "Acme", "email": "new@acme.example"}})

        [change] = diff(before, after)

        self.assertEqual(change.type, ChangeType.CHANGED)
        self.assertEqual(change.fields, {"email": ("old@acme.example", "new@acme.example")})

    def test_becoming_an_alias_is_a_change(self) -> None:
        before = _stored(_snapshot({"tx-1": {"name": "Acme"}, "ca-1": {"name": "Acme"}}))
        after = _snapshot({"tx-1": {"name": "Acme", "same_as": "ca-1"}, "ca-1": {"name": "Acme"}})

        [change] = diff(before, after)

        self.assertEqual((change.key, change.type), ("tx-1", ChangeType.CHANGED))
        self.assertEqual(change.fields, {"same_as": (None, "ca-1")})

    def test_added_and_removed_carry_their_values(self) -> None:
        before = _stored(_snapshot({"ca-1": {"name": "Gone"}}))
        after = _snapshot({"ca-2": {"name": "New", "only": ["eu"]}})

        removed, added = diff(before, after)  # ordered by kind, then key

        self.assertEqual((added.key, added.type), ("ca-2", ChangeType.ADDED))
        self.assertEqual(added.fields["name"], (None, "New"))
        self.assertEqual(added.fields["only"], (None, ["eu"]))
        self.assertEqual((removed.key, removed.type), ("ca-1", ChangeType.REMOVED))
        self.assertEqual(removed.fields["name"], ("Gone", None))


class LifecycleTest(unittest.TestCase):
    def test_removed_record_that_returns_is_readded_with_its_field_changes(self) -> None:
        key = (BROKER, "ca-1")
        before = _stored(
            _snapshot({"ca-1": {"name": "Serasa", "email": "old@serasa.example"}}),
            removed=frozenset({key}),
        )
        after = _snapshot({"ca-1": {"name": "Serasa", "email": "new@serasa.example"}})

        [change] = diff(before, after)

        self.assertEqual(change.type, ChangeType.READDED)
        self.assertEqual(change.fields, {"email": ("old@serasa.example", "new@serasa.example")})

    def test_removed_record_that_stays_absent_yields_nothing(self) -> None:
        gone = _snapshot({"ca-1": {"name": "Gone"}})
        before = _stored(gone, removed=frozenset({(BROKER, "ca-1")}))

        self.assertEqual(diff(before, _snapshot({})), [])

    def test_invalid_entry_is_never_removed(self) -> None:
        before = _stored(_snapshot({"ca-1": {"name": "Acme"}}))
        after = _snapshot({"ca-1": {"name": ""}, "ca-2": {"name": "Beta"}})

        self.assertIn((BROKER, "ca-1"), after.invalid)
        self.assertEqual(
            [(change.key, change.type) for change in diff(before, after)],
            [("ca-2", ChangeType.ADDED)],
        )

    def test_empty_snapshot_removes_every_active_record(self) -> None:
        before = _stored(_snapshot({f"ca-{n}": {"name": f"Broker {n}"} for n in range(1000)}))

        changes = diff(before, _snapshot({}))

        self.assertEqual(_tally(changes), Counter({(BROKER, ChangeType.REMOVED): 1000}))


class TotalsTest(unittest.TestCase):
    def test_counting_rules(self) -> None:
        more = {
            "dead": {},
            "found": {},
            "left_out": {"ca-3": {"name": "Gone"}},
        }
        brokers = {
            "ca-1": {"name": "Broker"},
            "ca-2": {"name": "Removed broker"},
            "ca-3": {"name": "Left out"},
            "tx-1": {"name": "Alias", "same_as": "ca-1"},
            "app-x": {"name": "Platform by id"},
            "more-y": {"name": "Platform by source", "source": "platform, read on its own pages"},
        }
        snapshot = parse_snapshot(
            json.dumps({"brokers": brokers}).encode(), json.dumps(more).encode()
        )

        totals = count_totals(_stored(snapshot, removed=frozenset({(BROKER, "ca-2")})))

        self.assertEqual(totals, Totals(brokers=1, platforms=2, aliases=1))


if __name__ == "__main__":
    unittest.main()
