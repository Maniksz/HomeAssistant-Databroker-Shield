"""Tests for the broker-domain index, sender matching and the strength of a match."""

import unittest
from pathlib import Path

from databroker_shield.matching import (
    DomainIndex,
    FolderRole,
    Match,
    MatchKind,
    Sender,
    Strength,
    build_index,
    parse_sender,
)
from databroker_shield.sync import PLATFORM_SOURCE, StoredRecord
from databroker_shield.upstream import RecordKind, parse_snapshot

UPSTREAM = Path(__file__).parent / "fixtures" / "upstream" / "new"
BROKER = RecordKind.BROKER
WEBSITE = MatchKind.WEBSITE_DOMAIN
CONTACT = MatchKind.CONTACT_ADDRESS
MAIN = FolderRole.MAIN
JUNK = FolderRole.JUNK
TRANSUNION = (
    "ca-1316",
    "ca-1353",
    "ca-1408",
    "ca-1409",
    "ca-1411",
    "ca-1412",
    "ca-1413",
    "ca-1494",
    "ca-1495",
    "ca-1496",
    "ca-1497",
)


def _fixture_records() -> dict:
    snapshot = parse_snapshot(
        (UPSTREAM / "brokers.json").read_bytes(), (UPSTREAM / "more_brokers.json").read_bytes()
    )
    return {
        record_key: StoredRecord(fields=record.fields(), removed=False)
        for record_key, record in snapshot.records.items()
    }


RECORDS = _fixture_records()
INDEX = build_index(RECORDS)


def _broker(name: str, **fields) -> StoredRecord:
    return StoredRecord(
        fields={"name": name, "website": None, "email": None, "source": None, "same_as": None}
        | fields,
        removed=False,
    )


def _matches(index: DomainIndex, address: str) -> tuple[Match, ...]:
    sender = parse_sender(address)
    assert sender is not None, address
    return index.match(sender)


def _website(*keys: str) -> tuple[Match, ...]:
    return tuple(Match(broker_key=key, kind=WEBSITE) for key in keys)


class ParseSenderTest(unittest.TestCase):
    def test_address_is_lowercased_and_domain_normalized(self) -> None:
        sender = parse_sender(" Anna@Sub.Example.COM ")

        self.assertEqual(sender, Sender(local="anna", domain="sub.example.com"))
        self.assertEqual(sender.address, "anna@sub.example.com")

    def test_unreadable_addresses_give_none(self) -> None:
        for text in ("anna", "a@b@c.example", "@c.example", "a b@c.example", "a@x\x1bc.example"):
            with self.subTest(text=text):
                self.assertIsNone(parse_sender(text))


class FixtureMatchTest(unittest.TestCase):
    def test_alias_host_under_a_platform_host_is_a_weak_match_for_the_canonical_entry(
        self,
    ) -> None:
        """Covers AE5: docs.google.com is or-data-00073's host, under app-google's google.com."""
        matches = _matches(INDEX, "forms-receipts@docs.google.com")

        self.assertEqual(matches, _website("ca-1276"))
        self.assertIs(INDEX.strength("ca-1276", WEBSITE, "docs.google.com", MAIN), Strength.WEAK)

    def test_freemail_sender_matches_only_as_an_exact_listed_contact(self) -> None:
        """Covers AE5."""
        listed = RECORDS[BROKER, "ca-1250"].fields["email"]
        left_out = RECORDS[BROKER, "tx-20260010"].fields["email"]

        self.assertEqual(_matches(INDEX, "someone.unlisted@gmail.com"), ())
        self.assertEqual(_matches(INDEX, listed), (Match(broker_key="ca-1250", kind=CONTACT),))
        self.assertEqual(_matches(INDEX, left_out), ())
        self.assertIs(INDEX.strength("ca-1250", CONTACT, "gmail.com", MAIN), Strength.WEAK)

    def test_shared_parent_host_gives_a_weak_match_to_every_canonical_claimant(self) -> None:
        """Covers AE5: service.transunion.com, claimed for ca-1410, is no parent here."""
        matches = _matches(INDEX, "alerts@mail.transunion.com")

        self.assertEqual(matches, _website(*TRANSUNION))
        for key in TRANSUNION:
            with self.subTest(key=key):
                self.assertIs(
                    INDEX.strength(key, WEBSITE, "mail.transunion.com", MAIN), Strength.WEAK
                )

    def test_unique_host_is_strong_in_main_and_weak_in_junk(self) -> None:
        self.assertEqual(_matches(INDEX, "news@mail.33mileradius.com"), _website("ca-1461"))
        self.assertIs(
            INDEX.strength("ca-1461", WEBSITE, "mail.33mileradius.com", MAIN), Strength.STRONG
        )
        self.assertIs(
            INDEX.strength("ca-1461", WEBSITE, "mail.33mileradius.com", JUNK), Strength.WEAK
        )

    def test_platform_host_alone_gives_nothing(self) -> None:
        self.assertEqual(_matches(INDEX, "no-reply@www.google.com"), ())
        self.assertEqual(_matches(INDEX, "no-reply@google.com"), ())

    def test_alias_host_counts_for_its_canonical_entry(self) -> None:
        self.assertEqual(_matches(INDEX, "info@drivershistory.com"), _website("ca-1412"))
        self.assertIs(
            INDEX.strength("ca-1412", WEBSITE, "drivershistory.com", MAIN), Strength.STRONG
        )

    def test_left_out_entry_and_its_aliases_give_nothing(self) -> None:
        for address in ("ads@pubmatic.com", "privacy@pubmatic.com", "pubmaticprivacy@pubmatic.com"):
            with self.subTest(address=address):
                self.assertEqual(_matches(INDEX, address), ())

    def test_left_out_entry_matches_again_once_left_out_is_removed(self) -> None:
        records = dict(RECORDS)
        left_out = records[RecordKind.LEFT_OUT, "ca-1350"]
        records[RecordKind.LEFT_OUT, "ca-1350"] = StoredRecord(fields=left_out.fields, removed=True)

        self.assertEqual(_matches(build_index(records), "ads@pubmatic.com"), _website("ca-1350"))

    def test_found_contact_matches_as_exact_address(self) -> None:
        found = RECORDS[RecordKind.FOUND_CONTACT, "ca-1461"].fields["email"]

        self.assertEqual(_matches(INDEX, found), (Match(broker_key="ca-1461", kind=CONTACT),))

    def test_contact_address_listed_by_several_brokers_matches_each(self) -> None:
        address = RECORDS[BROKER, "ca-1490"].fields["email"]

        self.assertEqual(
            _matches(INDEX, address),
            tuple(
                Match(broker_key=key, kind=CONTACT)
                for key in ("ca-1461", "ca-1490", "ca-1491", "ca-1492", "ca-1493")
            ),
        )

    def test_nested_hosts_of_one_company_are_shared(self) -> None:
        matches = _matches(INDEX, "optout@consumerprivacy.experian.com")

        self.assertEqual(matches, _website("ca-1094", "ca-1335", "ca-1340", "or-data-00018"))


class SyntheticMatchTest(unittest.TestCase):
    def test_parent_and_child_hosts_of_different_brokers_are_shared(self) -> None:
        index = build_index(
            {
                (BROKER, "one"): _broker("One", website="https://a.example.com"),
                (BROKER, "two"): _broker("Two", website="example.com"),
            }
        )

        self.assertEqual(_matches(index, "x@x.a.example.com"), _website("one", "two"))
        self.assertEqual(_matches(index, "x@b.example.com"), _website("two"))
        self.assertIs(index.strength("one", WEBSITE, "x.a.example.com", MAIN), Strength.WEAK)
        self.assertIs(index.strength("two", WEBSITE, "b.example.com", MAIN), Strength.STRONG)

    def test_host_shared_with_a_platform_is_weak(self) -> None:
        index = build_index(
            {
                (BROKER, "one"): _broker("One", website="shop.example.com"),
                (BROKER, "app-x"): _broker("X", website="example.com"),
            }
        )

        self.assertEqual(_matches(index, "x@shop.example.com"), _website("one"))
        self.assertIs(index.strength("one", WEBSITE, "shop.example.com", MAIN), Strength.WEAK)

    def test_platform_by_source_claims_but_gets_nothing(self) -> None:
        index = build_index(
            {
                (BROKER, "p"): _broker(
                    "P", website="example.com", email="privacy@p.example", source=PLATFORM_SOURCE
                ),
                (RecordKind.FOUND_CONTACT, "p"): StoredRecord(
                    fields={"email": "found@p.example"}, removed=False
                ),
            }
        )

        for address in ("x@example.com", "privacy@p.example", "found@p.example"):
            with self.subTest(address=address):
                self.assertEqual(_matches(index, address), ())

    def test_alias_of_a_removed_or_missing_entry_gives_nothing(self) -> None:
        records = {
            (BROKER, "gone"): StoredRecord(
                fields=_broker("Gone", website="gone.example").fields, removed=True
            ),
            (BROKER, "alias-gone"): _broker(
                "A", website="a.example", email="a@a.example", same_as="gone"
            ),
            (BROKER, "alias-missing"): _broker("B", website="b.example", same_as="missing"),
            (RecordKind.FOUND_CONTACT, "gone"): StoredRecord(
                fields={"email": "found@f.example"}, removed=False
            ),
        }
        index = build_index(records)

        for address in ("x@gone.example", "x@a.example", "a@a.example", "x@b.example"):
            with self.subTest(address=address):
                self.assertEqual(_matches(index, address), ())
        self.assertEqual(_matches(index, "found@f.example"), ())

    def test_removed_found_contact_and_unreadable_contacts_give_nothing(self) -> None:
        index = build_index(
            {
                (BROKER, "one"): _broker("One", email="not an address"),
                (RecordKind.FOUND_CONTACT, "one"): StoredRecord(
                    fields={"email": "found@f.example"}, removed=True
                ),
            }
        )

        self.assertEqual(_matches(index, "found@f.example"), ())

    def test_found_contact_of_an_alias_counts_for_the_canonical_entry(self) -> None:
        index = build_index(
            {
                (BROKER, "one"): _broker("One"),
                (BROKER, "alias"): _broker("Alias", same_as="one"),
                (RecordKind.FOUND_CONTACT, "alias"): StoredRecord(
                    fields={"email": "Found@F.example"}, removed=False
                ),
            }
        )

        self.assertEqual(
            _matches(index, "found@f.example"), (Match(broker_key="one", kind=CONTACT),)
        )

    def test_broker_and_alias_contact_addresses_match_exactly(self) -> None:
        index = build_index(
            {
                (BROKER, "one"): _broker("One", email="Privacy@One.example"),
                (BROKER, "alias"): _broker("Alias", email="dsr@alias.example", same_as="one"),
            }
        )

        for address in ("privacy@one.example", "dsr@alias.example"):
            with self.subTest(address=address):
                self.assertEqual(_matches(index, address), (Match(broker_key="one", kind=CONTACT),))
        self.assertEqual(_matches(index, "other@one.example"), ())

    def test_website_claim_wins_over_a_contact_address(self) -> None:
        index = build_index(
            {
                (BROKER, "one"): _broker("One", website="example.com"),
                (BROKER, "two"): _broker("Two", email="privacy@example.com"),
            }
        )

        self.assertEqual(_matches(index, "privacy@example.com"), _website("one"))

    def test_broker_not_claiming_the_domain_is_weak(self) -> None:
        index = build_index({(BROKER, "one"): _broker("One", website="example.com")})

        self.assertIs(index.strength("two", WEBSITE, "example.com", MAIN), Strength.WEAK)
        self.assertIs(index.strength("one", CONTACT, "example.com", MAIN), Strength.WEAK)


if __name__ == "__main__":
    unittest.main()
