"""Tests for the address a letter to a broker goes to, from the upstream records."""

import unittest

from databroker_shield.contacts import NoContact, recipient, resolve
from databroker_shield.letters import Recipient
from databroker_shield.sync import StoredRecord
from databroker_shield.upstream import RecordKind, parse_snapshot
from tests.upstream_fixture import UPSTREAM

WORK_MAILBOX = "shield@example.net"
PERSON_ADDRESS = "erika@example.com"
OWN = frozenset({WORK_MAILBOX, PERSON_ADDRESS})


def _record(fields: dict, *, removed: bool = False) -> StoredRecord:
    return StoredRecord(fields=fields, removed=removed)


def _broker(key: str, email: str | None, *, same_as: str | None = None, removed: bool = False):
    fields = {"name": key, "email": email, "same_as": same_as, "only": [], "business": False}
    return (RecordKind.BROKER, key), _record(fields, removed=removed)


def _found(key: str, email: str | None, *, preferred: bool = False, removed: bool = False):
    fields = {"name": key, "email": email, "rights_url": None, "preferred": preferred}
    return (RecordKind.FOUND_CONTACT, key), _record(fields, removed=removed)


def _dead(address: str, *, removed: bool = False):
    return (RecordKind.DEAD_ADDRESS, address), _record({"note": None}, removed=removed)


def _resolve(*records, key: str = "b", own: frozenset[str] = OWN) -> str | NoContact:
    return resolve(dict(records), key, own)


class ContactRuleTest(unittest.TestCase):
    """KTD3's order: a preferred found contact, the registry email, a found email, none."""

    def test_a_registry_email_that_is_not_dead_is_the_contact(self) -> None:
        self.assertEqual(
            _resolve(_broker("b", "privacy@example.org"), _dead("other@example.org")),
            "privacy@example.org",
        )

    def test_a_dead_registry_email_gives_way_to_the_found_email(self) -> None:
        self.assertEqual(
            _resolve(
                _broker("b", "privacy@example.org"),
                _dead("privacy@example.org"),
                _found("b", "found@example.org"),
            ),
            "found@example.org",
        )

    def test_a_dead_registry_email_without_a_found_email_gives_no_contact(self) -> None:
        cases = {
            "no found record": (),
            "found record with a form only": (_found("b", None),),
        }
        for case, found in cases.items():
            with self.subTest(case):
                self.assertIs(
                    _resolve(
                        _broker("b", "privacy@example.org"), _dead("privacy@example.org"), *found
                    ),
                    NoContact.NO_ADDRESS,
                )

    def test_a_dead_address_matches_a_registry_email_in_any_case(self) -> None:
        """Upstream keys dead addresses lowercased."""
        self.assertIs(
            _resolve(_broker("b", "Privacy@Example.ORG"), _dead("privacy@example.org")),
            NoContact.NO_ADDRESS,
        )

    def test_a_preferred_found_contact_beats_a_working_registry_email(self) -> None:
        self.assertEqual(
            _resolve(
                _broker("b", "privacy@example.org"),
                _found("b", "found@example.org", preferred=True),
            ),
            "found@example.org",
        )

    def test_a_preferred_found_contact_without_email_makes_the_broker_form_only(self) -> None:
        """Upstream marks a form as the preferred route this way (fixture ca-1247)."""
        self.assertIs(
            _resolve(_broker("b", "privacy@example.org"), _found("b", None, preferred=True)),
            NoContact.NO_ADDRESS,
        )

    def test_a_working_registry_email_beats_a_found_email_not_preferred(self) -> None:
        self.assertEqual(
            _resolve(_broker("b", "privacy@example.org"), _found("b", "found@example.org")),
            "privacy@example.org",
        )

    def test_a_broker_without_registry_email_takes_the_found_email(self) -> None:
        self.assertEqual(
            _resolve(_broker("b", None), _found("b", "found@example.org")), "found@example.org"
        )

    def test_a_broker_with_no_email_anywhere_gives_no_contact(self) -> None:
        self.assertIs(_resolve(_broker("b", None)), NoContact.NO_ADDRESS)

    def test_an_alias_resolves_through_its_main_entry(self) -> None:
        records = (
            _broker("b", "main@example.org"),
            _broker("alias", "alias@example.org", same_as="b"),
            _found("alias", "alias-found@example.org", preferred=True),
        )

        self.assertEqual(_resolve(*records, key="alias"), "main@example.org")

    def test_an_alias_of_a_missing_main_entry_gives_no_contact(self) -> None:
        self.assertIs(
            _resolve(_broker("alias", "alias@example.org", same_as="gone"), key="alias"),
            NoContact.NO_ADDRESS,
        )

    def test_removed_records_do_not_count(self) -> None:
        cases = {
            "removed broker": ((_broker("b", "privacy@example.org", removed=True),), None),
            "unknown broker": ((), None),
            "removed dead address": (
                (_broker("b", "privacy@example.org"), _dead("privacy@example.org", removed=True)),
                "privacy@example.org",
            ),
            "removed preferred found contact": (
                (
                    _broker("b", "privacy@example.org"),
                    _found("b", "found@example.org", preferred=True, removed=True),
                ),
                "privacy@example.org",
            ),
            "removed found contact behind a dead address": (
                (
                    _broker("b", "privacy@example.org"),
                    _dead("privacy@example.org"),
                    _found("b", "found@example.org", removed=True),
                ),
                None,
            ),
        }
        for case, (records, contact) in cases.items():
            with self.subTest(case):
                self.assertEqual(_resolve(*records), contact or NoContact.NO_ADDRESS)


class LearnedAddressTest(unittest.TestCase):
    """An address a broker named in a reply beats upstream's, for later letters."""

    def test_a_learned_address_wins_over_every_upstream_rule(self) -> None:
        records = dict(
            (_broker("b", "privacy@example.org"), _found("b", "f@example.org", preferred=True))
        )

        self.assertEqual(
            resolve(records, "b", OWN, learned={"b": "dsar@example.org"}), "dsar@example.org"
        )

    def test_an_alias_takes_its_main_entry_s_learned_address(self) -> None:
        records = dict((_broker("b", "main@example.org"), _broker("alias", None, same_as="b")))

        self.assertEqual(
            resolve(records, "alias", OWN, learned={"b": "dsar@example.org"}), "dsar@example.org"
        )

    def test_a_learned_own_or_unusable_address_falls_back_to_upstream(self) -> None:
        records = dict((_broker("b", "privacy@example.org"),))
        for learned in (PERSON_ADDRESS, "two words@example.org"):
            with self.subTest(learned=learned):
                self.assertEqual(
                    resolve(records, "b", OWN, learned={"b": learned}), "privacy@example.org"
                )

    def test_a_broker_upstream_no_longer_lists_gets_no_letter_however_learned(self) -> None:
        records = dict((_broker("b", "privacy@example.org", removed=True),))

        self.assertIs(
            resolve(records, "b", OWN, learned={"b": "dsar@example.org"}), NoContact.NO_ADDRESS
        )


class RecipientTest(unittest.TestCase):
    """The broker as a letter names it; approval and the sender build it alike (KTD2)."""

    def entry(self, key: str = "b", **fields):
        base = {"name": "Acme Data", "email": "privacy@example.org", "same_as": None}
        return (RecordKind.BROKER, key), _record(base | {"request_subject": None} | fields)

    def found(self, **fields):
        base = {"name": "Acme Privacy Desk", "email": "found@example.org", "preferred": True}
        return (RecordKind.FOUND_CONTACT, "b"), _record(base | fields)

    def test_the_entry_gives_name_and_subject(self) -> None:
        records = dict([self.entry(request_subject="Privacy request")])

        self.assertEqual(
            recipient(records, "b", "privacy@example.org"),
            Recipient(
                key="b",
                name="Acme Data",
                address="privacy@example.org",
                request_subject="Privacy request",
            ),
        )

    def test_a_found_contacts_subject_corrects_the_entrys_and_its_name_does_not(self) -> None:
        records = dict(
            [self.entry(request_subject="Old subject"), self.found(request_subject="New subject")]
        )

        self.assertEqual(
            recipient(records, "b", "found@example.org"),
            Recipient(
                key="b",
                name="Acme Data",
                address="found@example.org",
                request_subject="New subject",
            ),
        )

    def test_a_found_contact_without_a_subject_keeps_the_entrys(self) -> None:
        records = dict(
            [self.entry(request_subject="Old subject"), self.found(request_subject=None)]
        )

        self.assertEqual(recipient(records, "b", "x@example.org").request_subject, "Old subject")

    def test_an_alias_reads_its_main_entry_and_keeps_its_own_key(self) -> None:
        records = dict(
            [
                self.entry("b", name="Acme Data", request_subject="Main subject"),
                self.entry("alias", name="Acme Typo", same_as="b"),
            ]
        )

        self.assertEqual(
            recipient(records, "alias", "privacy@example.org"),
            Recipient(
                key="alias",
                name="Acme Data",
                address="privacy@example.org",
                request_subject="Main subject",
            ),
        )

    def test_a_broker_upstream_no_longer_lists_has_neither_name_nor_subject(self) -> None:
        key, record = self.entry(request_subject="Old subject")
        records = {key: _record(record.fields, removed=True)}

        self.assertEqual(
            recipient(records, "b", "privacy@example.org"),
            Recipient(key="b", name=None, address="privacy@example.org", request_subject=None),
        )


class StrictAddressTest(unittest.TestCase):
    """Upstream is third-party text: only one plain ASCII address counts."""

    def test_anything_but_one_plain_address_gives_no_contact(self) -> None:
        candidates = {
            "two addresses": "a@example.org, b@example.org",
            "display name": "Name <a@example.org>",
            "angle brackets": "<a@example.org>",
            "line break": "a@example.org\nBcc: x@example.org",
            "carriage return": "a@example.org\rx",
            "tab": "a@\texample.org",
            "space": "a b@example.org",
            "comma": "a,b@example.org",
            "no at sign": "privacy.example.org",
            "two at signs": "a@b@example.org",
            "nothing before the at sign": "@example.org",
            "nothing after the at sign": "a@",
            "domain without a dot": "a@example",
            "domain with an empty label": "a@example..org",
            "non-ASCII local part": "j\u00fcrgen@example.org",
            "non-ASCII domain": "a@b\u00fccher.example",
            "control character": "a\x00@example.org",
            "delete character": "a\x7f@example.org",
            "trailing semicolon": "privacy@example.org;",
            "mailto prefix": "mailto:privacy@example.org",
            "address literal": "a@[192.0.2.1]",
            "trailing dot": "a@example.org.",
            "comment": "a(b)@example.org",
            "quoted local part": '"a b"@example.org',
            "leading dot": ".a@example.org",
            "two dots in a row": "a..b@example.org",
            "underscore in the domain": "a@exa_mple.org",
            "label longer than 63": f"a@{'x' * 64}.org",
        }
        for case, candidate in candidates.items():
            with self.subTest(case):
                self.assertIs(_resolve(_broker("b", candidate)), NoContact.UNUSABLE)

    def test_a_failing_candidate_does_not_fall_through_to_the_next_rule(self) -> None:
        self.assertIs(
            _resolve(
                _broker("b", "privacy@example.org"),
                _found("b", "Name <found@example.org>", preferred=True),
            ),
            NoContact.UNUSABLE,
        )

    def test_plain_ascii_addresses_with_punctuation_and_xn_domains_count(self) -> None:
        candidates = (
            "first.last+tag@example.org",
            "a_b-c@xn--bcher-kva.example",
            "x@a.io",
            "A!#$%&'*=?^`{|}~b@Example.ORG",
        )
        for candidate in candidates:
            with self.subTest(candidate):
                self.assertEqual(_resolve(_broker("b", candidate)), candidate)


class OwnAddressTest(unittest.TestCase):
    def test_the_work_mailbox_or_a_persons_address_gives_no_contact(self) -> None:
        for candidate in (WORK_MAILBOX, PERSON_ADDRESS, "Erika@Example.COM", "SHIELD@example.net"):
            with self.subTest(candidate):
                self.assertIs(_resolve(_broker("b", candidate)), NoContact.OWN_ADDRESS)

    def test_own_addresses_compare_in_any_case(self) -> None:
        self.assertIs(
            _resolve(_broker("b", "erika@example.com"), own=frozenset({"Erika@Example.com"})),
            NoContact.OWN_ADDRESS,
        )

    def test_a_found_email_equal_to_an_own_address_gives_no_contact(self) -> None:
        self.assertIs(
            _resolve(_broker("b", None), _found("b", PERSON_ADDRESS)), NoContact.OWN_ADDRESS
        )


class FixtureContactTest(unittest.TestCase):
    """Against the fixture upstream (``tests/fixtures/upstream/new``)."""

    @classmethod
    def setUpClass(cls) -> None:
        snapshot = parse_snapshot(
            (UPSTREAM / "brokers.json").read_bytes(), (UPSTREAM / "more_brokers.json").read_bytes()
        )
        cls.records = {
            key: StoredRecord(fields=record.fields(), removed=False)
            for key, record in snapshot.records.items()
        }

    def test_each_rule_on_real_entries(self) -> None:
        cases = {
            "preferred found contact": ("ca-1396", "support@peoplesearcher.com"),
            "preferred form only": ("ca-1247", NoContact.NO_ADDRESS),
            "dead registry email, found email": (
                "tx-20260070",
                "contact@americantreasurytaxsolutions.com",
            ),
            "dead registry email, found form only": ("ca-1248", NoContact.NO_ADDRESS),
        }
        for case, (key, contact) in cases.items():
            with self.subTest(case):
                self.assertEqual(resolve(self.records, key, OWN), contact)
