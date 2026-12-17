"""Tests for persons, their identities (email, postal address, phone) and legal regions."""

import sqlite3
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from databroker_shield import people, store
from databroker_shield.people import IdentityKind, IdentityStatus, InvalidValue, PersonRegion

NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
ADDRESS = {
    "street": "Musterweg 1",
    "postal_code": "12345",
    "city": "Musterstadt",
    "country": "DE",
}
UPSTREAM = Path(__file__).parent / "fixtures" / "upstream" / "new"


class EmailTest(unittest.TestCase):
    def test_address_is_trimmed_and_lowercased(self) -> None:
        self.assertEqual(people.parse_email(" Anna@Example.COM ").address, "anna@example.com")

    def test_malformed_addresses_are_rejected(self) -> None:
        cases = {
            "a@b": "needs a dot",
            "a@@b.example": "exactly one @",
            "@b.example": "nothing before the @",
            "anna@": "needs a dot",
            "an na@example.com": "no spaces",
            "a@.example": "not a valid domain name",
        }
        for text, reason in cases.items():
            with self.subTest(text), self.assertRaisesRegex(InvalidValue, reason):
                people.parse_email(text)

    def test_internationalized_domain_is_stored_idna_encoded(self) -> None:
        email = people.parse_email("jürgen@bücher.example")

        self.assertEqual(email.address, "jürgen@xn--bcher-kva.example")

    def test_domain_that_idna_encoding_would_change_is_rejected(self) -> None:
        with self.assertRaisesRegex(
            InvalidValue, "'straße.example'.*; enter the domain in its xn-- form$"
        ):
            people.parse_email("a@straße.example")

    def test_domain_that_encoding_would_change_names_its_encoded_form(self) -> None:
        with self.assertRaises(InvalidValue) as caught:
            people.parse_email("a@straße.example")

        self.assertEqual(
            str(caught.exception),
            "email domain 'straße.example' would become 'strasse.example' when encoded;"
            " enter the domain in its xn-- form",
        )

    def test_domain_already_in_xn_form_is_accepted_as_given(self) -> None:
        for text, address in (
            ("a@XN--bcher-kva.example", "a@xn--bcher-kva.example"),
            ("a@xn--strae-oqa.example", "a@xn--strae-oqa.example"),
        ):
            with self.subTest(text=text):
                self.assertEqual(people.parse_email(text).address, address)

    def test_xn_form_and_unicode_form_are_the_same_value(self) -> None:
        self.assertEqual(
            people.parse_email("a@xn--bcher-kva.example"),
            people.parse_email("a@bücher.example"),
        )


class PhoneTest(unittest.TestCase):
    def test_international_numbers_are_normalized(self) -> None:
        cases = {
            "+49 (0)30 1234567": "+49301234567",
            "+1 (555) 010-0000": "+15550100000",
            "+49 30 1234567": "+49301234567",
            "+44.20/7946.0000": "+442079460000",
        }
        for text, expected in cases.items():
            with self.subTest(text):
                self.assertEqual(people.parse_phone(text).number, expected)

    def test_numbers_that_are_not_international_e164_are_rejected(self) -> None:
        cases = {
            "030 1234567": "international",
            "+1234567": "8 to 15",
            "+1234567890123456": "8 to 15",
            "+49 30 12x4567": "only digits",
        }
        for text, reason in cases.items():
            with self.subTest(text), self.assertRaisesRegex(InvalidValue, reason):
                people.parse_phone(text)

    def test_shortest_and_longest_numbers_are_accepted(self) -> None:
        for text in ("+12345678", "+123456789012345"):
            with self.subTest(text):
                self.assertEqual(people.parse_phone(text).number, text)


class PostalAddressTest(unittest.TestCase):
    def test_parts_are_trimmed_and_country_uppercased(self) -> None:
        address = people.parse_postal_address(
            **{**ADDRESS, "street": " Musterweg 1 ", "country": "de"}
        )

        self.assertEqual((address.street, address.country), ("Musterweg 1", "DE"))

    def test_incomplete_address_or_bad_country_is_rejected(self) -> None:
        cases = [
            ({"city": "  "}, "missing: city$"),
            ({"street": "", "city": ""}, "missing: street, city$"),
            ({"country": "DEU"}, "'DEU' must be a two-letter code"),
            ({"country": "D1"}, "'D1' must be a two-letter code"),
        ]
        for change, reason in cases:
            with self.subTest(reason), self.assertRaisesRegex(InvalidValue, reason):
                people.parse_postal_address(**{**ADDRESS, **change})

    def test_normalized_form_ignores_case_and_spacing(self) -> None:
        a = people.parse_postal_address(**{**ADDRESS, "street": "Musterweg  1"})
        b = people.parse_postal_address(
            **{**ADDRESS, "street": "musterweg 1", "city": "MUSTERSTADT"}
        )

        self.assertEqual(a.normalized, b.normalized)


class PeopleStoreTestCase(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.conn = store.connect(Path(directory.name) / "test.sqlite3")
        self.addCleanup(self.conn.close)

    def add_person(self, name: str = "Anna Beispiel") -> int:
        return people.add_person(self.conn, name, now=NOW)

    def add(self, person_id: int, value) -> people.AddedIdentity:
        return people.add_identity(self.conn, person_id, value, now=NOW)

    def count(self, table: str) -> int:
        return self.conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


class PersonTest(PeopleStoreTestCase):
    def test_blank_name_is_rejected(self) -> None:
        with self.assertRaisesRegex(InvalidValue, "^a person needs a name$"):
            self.add_person("   ")

        self.assertEqual(self.count("person"), 0)

    def test_person_with_only_a_name_is_listed(self) -> None:
        person_id = self.add_person("  Anna Beispiel ")

        [person] = people.list_persons(self.conn)

        self.assertEqual(
            (person.id, person.display_name, person.identities), (person_id, "Anna Beispiel", ())
        )

    def test_deleting_a_person_removes_their_identities(self) -> None:
        person_id = self.add_person()
        self.add(person_id, people.parse_email("anna@example.com"))

        people.delete_person(self.conn, person_id)

        self.assertEqual((self.count("person"), self.count("identity")), (0, 0))


class IdentityTest(PeopleStoreTestCase):
    def test_only_three_identity_kinds_exist(self) -> None:
        self.assertEqual(
            {kind.value for kind in IdentityKind}, {"email", "postal_address", "phone"}
        )
        person_id = self.add_person()
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "INSERT INTO identity (person_id, kind, value, normalized, status, created_at)"
                " VALUES (?, 'birth_date', '{}', 'x', 'current', 'now')",
                (person_id,),
            )

    def test_same_email_twice_returns_the_same_identity(self) -> None:
        person_id = self.add_person()

        first = self.add(person_id, people.parse_email("anna@example.com"))
        second = self.add(person_id, people.parse_email(" ANNA@example.com"))

        self.assertEqual((first.id, first.created, second.created), (second.id, True, False))
        self.assertEqual(self.count("identity"), 1)

    def test_shared_postal_address_is_stored_twice_without_warning(self) -> None:
        address = people.parse_postal_address(**ADDRESS)

        results = [self.add(self.add_person(name), address) for name in ("Anna", "Ben")]

        self.assertEqual([result.warnings for result in results], [(), ()])
        self.assertEqual(self.count("identity"), 2)

    def test_shared_email_is_stored_with_a_warning(self) -> None:
        email = people.parse_email("family@example.org")
        self.add(self.add_person("Anna"), email)

        second = self.add(self.add_person("Ben"), email)

        self.assertTrue(second.created)
        [warning] = second.warnings
        self.assertIn("family@example.org", warning)

    def test_listing_returns_values_with_status(self) -> None:
        person_id = self.add_person()
        phone = people.parse_phone("+49 30 1234567")
        address = people.parse_postal_address(**ADDRESS)
        self.add(person_id, phone)
        self.add(person_id, address)

        [person] = people.list_persons(self.conn)

        self.assertEqual(
            [(identity.value, identity.status) for identity in person.identities],
            [(phone, IdentityStatus.CURRENT), (address, IdentityStatus.CURRENT)],
        )

    def test_status_moves_between_current_and_former(self) -> None:
        identity = self.add(self.add_person(), people.parse_email("anna@example.com"))

        seen = []
        for status in (IdentityStatus.FORMER, IdentityStatus.FORMER, IdentityStatus.CURRENT):
            people.set_identity_status(self.conn, identity.id, status)
            [person] = people.list_persons(self.conn)
            seen.append(person.identities[0].status)

        self.assertEqual(seen, ["former", "former", "current"])

    def test_email_starts_unverified_and_only_email_can_be_verified(self) -> None:
        person_id = self.add_person()
        email = self.add(person_id, people.parse_email("anna@example.com"))
        phone = self.add(person_id, people.parse_phone("+49 30 1234567"))
        [before] = people.list_persons(self.conn)
        self.conn.execute(
            "UPDATE identity SET verified_at = '2026-12-17T09:00:00+00:00' WHERE id = ?",
            (email.id,),
        )

        [after] = people.list_persons(self.conn)

        self.assertEqual([identity.id for identity in after.identities], [email.id, phone.id])
        self.assertIsNone(before.identities[0].verified_at)
        self.assertEqual(after.identities[0].verified_at, "2026-12-17T09:00:00+00:00")
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "UPDATE identity SET verified_at = '2026-12-17T09:00:00+00:00' WHERE id = ?",
                (phone.id,),
            )

    def test_deleting_an_identity(self) -> None:
        identity = self.add(self.add_person(), people.parse_email("anna@example.com"))

        people.delete_identity(self.conn, identity.id)

        self.assertEqual(self.count("identity"), 0)

    def test_unknown_ids_raise_lookup_error(self) -> None:
        email = people.parse_email("anna@example.com")
        calls = [
            (lambda: people.set_identity_status(self.conn, 99, IdentityStatus.FORMER), "identity"),
            (lambda: people.delete_identity(self.conn, 99), "identity"),
            (lambda: people.delete_person(self.conn, 99), "person"),
            (lambda: self.add(99, email), "person"),
        ]
        for call, what in calls:
            with self.subTest(what), self.assertRaises(LookupError) as raised:
                call()
            self.assertEqual(str(raised.exception), f"{what} 99 does not exist")


class RegionCodeTest(unittest.TestCase):
    def test_code_is_trimmed_and_lowercased(self) -> None:
        for text, code in ((" EU ", "eu"), ("US_Other", "us_other")):
            with self.subTest(text):
                self.assertEqual(people.parse_region_code(text).code, code)

    def test_code_that_is_not_letters_and_underscores_is_rejected(self) -> None:
        for text in ("New-Jersey", "", "  ", "7x", "_eu", "eu1", "é"):
            with self.subTest(text):
                with self.assertRaises(InvalidValue) as raised:
                    people.parse_region_code(text)
                self.assertEqual(
                    str(raised.exception),
                    f"region code {text.strip()!r} may contain only letters and underscores,"
                    " starting with a letter",
                )


class RegionTest(PeopleStoreTestCase):
    def sync(self, *, without: str | None = None) -> None:
        laws = (UPSTREAM / "laws.py").read_bytes()
        if without is not None:
            lines = laws.splitlines(keepends=True)
            kept = [line for line in lines if not line.startswith(f"    '{without}': ".encode())]
            self.assertEqual(len(kept), len(lines) - 1)
            laws = b"".join(kept)
        store.sync_upstream(
            self.conn,
            brokers_body=(UPSTREAM / "brokers.json").read_bytes(),
            more_body=(UPSTREAM / "more_brokers.json").read_bytes(),
            laws_body=laws,
            source="dir:fixture",
            commit_sha=None,
            now=NOW,
        )

    def add_region(self, person_id: int, text: str, *, now: datetime = NOW) -> bool:
        return people.add_region(self.conn, person_id, text, now=now)

    def regions(self) -> list[tuple]:
        return self.conn.execute(
            "SELECT person_id, code, added_at FROM person_region ORDER BY 1, 2"
        ).fetchall()

    def test_code_is_stored_normalized(self) -> None:
        self.sync()
        person_id = self.add_person()

        added = self.add_region(person_id, " EU ")

        self.assertTrue(added)
        self.assertEqual(self.regions(), [(person_id, "eu", store.utc_iso(NOW))])

    def test_adding_a_held_region_again_changes_nothing(self) -> None:
        self.sync()
        person_id = self.add_person()
        self.add_region(person_id, "eu")

        again = self.add_region(person_id, "EU", now=NOW + timedelta(days=1))

        self.assertFalse(again)
        self.assertEqual(self.regions(), [(person_id, "eu", store.utc_iso(NOW))])

    def test_adding_before_any_sync_asks_for_a_sync(self) -> None:
        person_id = self.add_person()

        with self.assertRaisesRegex(LookupError, "^no legal regions known yet; run sync first$"):
            self.add_region(person_id, "eu")

        self.assertEqual(self.regions(), [])

    def test_adding_an_unknown_or_removed_code_names_it(self) -> None:
        self.sync(without="belize")
        person_id = self.add_person()

        for code in ("germany", "belize"):
            with (
                self.subTest(code),
                self.assertRaisesRegex(
                    LookupError, f"^unknown legal region '{code}'; see 'region list'$"
                ),
            ):
                self.add_region(person_id, code)

        self.assertEqual(self.regions(), [])

    def test_unknown_person_is_reported_before_any_region_check(self) -> None:
        for synced in (False, True):
            if synced:
                self.sync()
            with self.subTest(synced=synced), self.assertRaises(LookupError) as raised:
                self.add_region(99, "germany")
            self.assertEqual(str(raised.exception), "person 99 does not exist")

    def test_removing_a_region(self) -> None:
        self.sync()
        person_id = self.add_person()
        self.add_region(person_id, "eu")
        self.add_region(person_id, "california")

        people.remove_region(self.conn, person_id, " EU")

        self.assertEqual(self.regions(), [(person_id, "california", store.utc_iso(NOW))])

    def test_removing_a_region_upstream_no_longer_lists(self) -> None:
        self.sync()
        person_id = self.add_person()
        self.add_region(person_id, "eu")
        self.sync(without="eu")

        people.remove_region(self.conn, person_id, "eu")

        self.assertEqual(self.regions(), [])

    def test_removing_fails_for_a_region_not_held_or_an_unknown_person(self) -> None:
        person_id = self.add_person()
        cases = [
            (person_id, f"person {person_id} has no region 'eu'"),
            (99, "person 99 does not exist"),
        ]
        for target, message in cases:
            with self.subTest(message), self.assertRaises(LookupError) as raised:
                people.remove_region(self.conn, target, "eu")
            self.assertEqual(str(raised.exception), message)

    def test_removing_rejects_a_malformed_code(self) -> None:
        with self.assertRaisesRegex(InvalidValue, "^region code 'New-Jersey'"):
            people.remove_region(self.conn, self.add_person(), "New-Jersey")

    def test_listing_shows_regions_in_code_order_and_marks_unlisted_ones(self) -> None:
        self.sync()
        person_id = self.add_person("Anna")
        self.add_person("Ben")
        for code in ("eu", "uk", "california"):
            self.add_region(person_id, code)
        self.sync(without="uk")

        anna, ben = people.list_persons(self.conn)

        self.assertEqual(
            anna.regions,
            (
                PersonRegion(code="california", listed=True),
                PersonRegion(code="eu", listed=True),
                PersonRegion(code="uk", listed=False),
            ),
        )
        self.assertEqual(ben.regions, ())


if __name__ == "__main__":
    unittest.main()
