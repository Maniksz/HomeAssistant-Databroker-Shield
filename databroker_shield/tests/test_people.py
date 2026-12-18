"""Tests for persons, their identities (email, postal address, phone) and legal regions."""

import sqlite3
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from databroker_shield import people, store
from databroker_shield.people import (
    Email,
    HaUser,
    IdentityKind,
    IdentityStatus,
    InvalidValue,
    LastCurrentEmail,
    ListedPlace,
    NotFound,
    Person,
    PersonRegion,
    StoredIdentity,
    UnlistedRegion,
)

NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
ADDRESS = {
    "street": "Musterweg 1",
    "postal_code": "12345",
    "city": "Musterstadt",
    "country": "DE",
}
UPSTREAM = Path(__file__).parent / "fixtures" / "upstream" / "new"
NAME_RULE = "a name may contain only letters, spaces, hyphens, apostrophes and periods"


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


class UsableNameTest(unittest.TestCase):
    """R10's name rule: a letter names the person, so nothing but a name goes in."""

    def test_names_of_letters_marks_spaces_hyphens_periods_and_apostrophes_are_usable(
        self,
    ) -> None:
        names = {
            "plain": "Erika Muster",
            "hyphen and straight apostrophe": "Jean-Luc O'Neil",
            "typographic apostrophe": "O\u2019Neil",
            "initials": "J. R. Ewing",
            "precomposed": "Zo\u00eb \u00c5nstr\u00f6m",
            "decomposed": "Zoe\u0308 A\u030anstro\u0308m",
            "devanagari with vowel signs and virama": "\u0905\u0928\u0940\u0924\u093e"
            " \u0936\u0930\u094d\u092e\u093e",
            "mark after a mark": "Q\u0303\u0301uentin",
            "one letter": "X",
        }
        for case, name in names.items():
            with self.subTest(case):
                self.assertTrue(people.usable_name(name))

    def test_names_with_anything_else_are_not_usable(self) -> None:
        names = {
            "combining mark first": "\u0301Erika",
            "combining mark after a space": "Erika \u0301Muster",
            "digit": "Erika 2",
            "markup": "<b>Ruf an</b>",
            "phone number in brackets": "Erika (call +49 170 1234567)",
            "mail address": "x@example.org",
            "only spaces": "   ",
            "only periods": "...",
            "only spaces, periods and hyphens": ". - '",
            "empty": "",
            "tab": "Erika\tMuster",
            "line break": "Erika\nMuster",
            "no-break space": "Erika\u00a0Muster",
            "backtick": "O`Neil",
            "underscore": "Erika_Muster",
        }
        for case, name in names.items():
            with self.subTest(case):
                self.assertFalse(people.usable_name(name))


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

    def ha_key(self, person_id: int) -> str:
        return self.conn.execute("SELECT ha_key FROM person WHERE id = ?", (person_id,)).fetchone()[
            0
        ]


class PersonTest(PeopleStoreTestCase):
    def test_blank_name_is_rejected(self) -> None:
        with self.assertRaisesRegex(InvalidValue, "^a person needs a name$"):
            self.add_person("   ")

        self.assertEqual(self.count("person"), 0)

    def test_a_name_a_letter_cannot_use_is_refused_without_repeating_it(self) -> None:
        """Covers R29: the CLI's add refuses the name and names the rule, not the value."""
        for name in ("Erika 2", "Erika (alt)", "<b>Ruf an</b>", "a@example.org"):
            with self.subTest(name), self.assertRaises(InvalidValue) as raised:
                self.add_person(name)
            self.assertEqual(str(raised.exception), NAME_RULE)
            self.assertNotIn(name, str(raised.exception))

        self.assertEqual(self.count("person"), 0)

    def test_person_with_only_a_name_is_listed(self) -> None:
        person_id = self.add_person("  Anna Beispiel ")

        [person] = people.list_persons(self.conn)

        self.assertEqual(
            (person.id, person.display_name, person.identities), (person_id, "Anna Beispiel", ())
        )

    def test_every_new_person_gets_its_own_random_key(self) -> None:
        """Covers R5: the key is not made of the name or the row ID."""
        first = self.add_person("Anna Beispiel")
        second = self.add_person("Anna Beispiel")

        keys = [self.ha_key(first), self.ha_key(second)]

        for key in keys:
            self.assertRegex(key, "^[0-9a-f]{12}$")
        self.assertNotEqual(keys[0], keys[1])

    def test_a_person_deleted_and_added_again_gets_a_different_key(self) -> None:
        person_id = self.add_person("Anna Beispiel")
        old_key = self.ha_key(person_id)
        people.delete_person(self.conn, person_id)

        again = self.add_person("Anna Beispiel")

        self.assertEqual(again, person_id)  # SQLite hands out the freed row ID again
        self.assertNotEqual(self.ha_key(again), old_key)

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


class RegionStoreTestCase(PeopleStoreTestCase):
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


class RegionTest(RegionStoreTestCase):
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
                PersonRegion(code="california", listed=True, first_buildout=True),
                PersonRegion(code="eu", listed=True, first_buildout=True),
                PersonRegion(code="uk", listed=False, first_buildout=False),
            ),
        )
        self.assertEqual(ben.regions, ())


USER_A = "0123456789abcdef0123456789abcdef"
USER_B = "fedcba9876543210fedcba9876543210"
HEADER = "X-Remote-User-Id"


class HaUserTest(unittest.TestCase):
    def test_one_well_formed_value_is_accepted_as_given(self) -> None:
        for text in (USER_A, "a", "Ab-9_z", "x" * 64):
            with self.subTest(text):
                self.assertEqual(people.parse_ha_user([text]), HaUser(id=text))

    def test_malformed_value_is_refused_without_echoing_it(self) -> None:
        for text in ("", "x" * 65, "a b", "a/b", "é", "abc\n", " abc", "ａbc"):
            with self.subTest(text=text), self.assertRaises(InvalidValue) as raised:
                people.parse_ha_user([text])
            self.assertEqual(str(raised.exception), f"{HEADER} is not a valid HA user ID")

    def test_header_must_occur_exactly_once(self) -> None:
        for values in ([], [USER_A, USER_A], [USER_A, USER_B]):
            with self.subTest(values=values), self.assertRaises(InvalidValue) as raised:
                people.parse_ha_user(values)
            self.assertEqual(str(raised.exception), f"{HEADER} must occur exactly once")


class OwnedPersonsTestCase(RegionStoreTestCase):
    """A database with two owners, each with one person, and one owner-less CLI person."""

    def setUp(self) -> None:
        super().setUp()
        self.sync()
        self.a = people.parse_ha_user([USER_A])
        self.b = people.parse_ha_user([USER_B])
        self.erika = people.add_owned_person(
            self.conn, self.a, " Erika Muster ", people.parse_email("erika@example.org"), now=NOW
        )
        self.max = people.add_owned_person(
            self.conn, self.b, "Max Muster", people.parse_email("max@example.org"), now=NOW
        )
        self.cli = self.add_person("Cli Person")
        self.cli_email = self.add(self.cli, people.parse_email("cli@example.org")).id
        (self.erika_email,) = self.identity_ids(self.erika)

    def identity_ids(self, person_id: int) -> tuple[int, ...]:
        rows = self.conn.execute(
            "SELECT id FROM identity WHERE person_id = ? ORDER BY id", (person_id,)
        )
        return tuple(identity_id for (identity_id,) in rows)

    def dump(self) -> dict:
        return {
            table: self.conn.execute(f"SELECT * FROM {table} ORDER BY 1, 2").fetchall()
            for table in ("person", "identity", "person_region")
        }

    def add_owned(
        self, person_id: int, value, status: IdentityStatus = IdentityStatus.CURRENT
    ) -> bool:
        return people.add_owned_identity(self.conn, self.a, person_id, value, status, now=NOW)

    def owned_region(self, text: str) -> bool:
        return people.add_owned_region(
            self.conn, self.a, self.erika, people.parse_region_code(text), now=NOW
        )

    def statuses(self, person_id: int) -> list[tuple[int, str]]:
        return self.conn.execute(
            "SELECT id, status FROM identity WHERE person_id = ? ORDER BY id", (person_id,)
        ).fetchall()


class CrossOwnerTest(OwnedPersonsTestCase):
    def test_each_owner_lists_only_their_own_persons(self) -> None:
        """Covers AE1 and R4: the owner-less person appears in no list."""
        c = people.parse_ha_user(["c"])

        lists = {
            user.id: people.list_owned_persons(self.conn, user) for user in (self.a, self.b, c)
        }

        self.assertEqual(
            {user: [person.id for person in persons] for user, persons in lists.items()},
            {USER_A: [self.erika], USER_B: [self.max], "c": []},
        )

    def test_owner_reads_their_person_with_identities_and_regions(self) -> None:
        self.owned_region("eu")
        self.owned_region("uk")

        expected = Person(
            id=self.erika,
            display_name="Erika Muster",
            owner=self.a,
            identities=(
                StoredIdentity(
                    id=self.erika_email,
                    value=Email(address="erika@example.org"),
                    status=IdentityStatus.CURRENT,
                    verified_at=None,
                ),
            ),
            regions=(
                PersonRegion(code="eu", listed=True, first_buildout=True),
                PersonRegion(code="uk", listed=True, first_buildout=False),
            ),
        )
        self.assertEqual(people.owned_person(self.conn, self.a, self.erika), expected)
        self.assertEqual(people.list_owned_persons(self.conn, self.a), [expected])

    def test_foreign_owner_less_and_missing_ids_all_raise_the_same_not_found(self) -> None:
        """Covers AE1: B's every call on A's or the CLI person's IDs equals a missing ID."""
        self.owned_region("eu")
        b = self.b
        email = people.parse_email("erika@example.org")
        eu = people.parse_region_code("eu")
        uk = people.parse_region_code("uk")
        unlisted = people.parse_region_code("atlantis")
        on_person = {
            "read": lambda pid: people.owned_person(self.conn, b, pid),
            "add identity": lambda pid: people.add_owned_identity(
                self.conn, b, pid, email, IdentityStatus.CURRENT, now=NOW
            ),
            "add region": lambda pid: people.add_owned_region(self.conn, b, pid, uk, now=NOW),
            "add unlisted region": lambda pid: people.add_owned_region(
                self.conn, b, pid, unlisted, now=NOW
            ),
            "remove region": lambda pid: people.remove_owned_region(self.conn, b, pid, eu),
            "remove absent region": lambda pid: people.remove_owned_region(self.conn, b, pid, uk),
            "delete person": lambda pid: people.delete_owned_person(self.conn, b, pid),
        }
        on_identity = {
            "retire": lambda iid: people.set_owned_identity_status(
                self.conn, b, iid, IdentityStatus.FORMER
            ),
            "set current": lambda iid: people.set_owned_identity_status(
                self.conn, b, iid, IdentityStatus.CURRENT
            ),
            "delete identity": lambda iid: people.delete_owned_identity(self.conn, b, iid),
        }
        targets = {
            "A's": (self.erika, self.erika_email),
            "owner-less": (self.cli, self.cli_email),
            "missing": (99, 99),
        }
        before = self.dump()
        for target, (person_id, identity_id) in targets.items():
            calls = [(name, call, person_id) for name, call in on_person.items()]
            calls += [(name, call, identity_id) for name, call in on_identity.items()]
            for name, call, row_id in calls:
                with self.subTest(target=target, call=name), self.assertRaises(NotFound) as raised:
                    call(row_id)
                self.assertEqual(str(raised.exception), "not found")

        self.assertEqual(self.dump(), before)


class OwnedPersonTest(OwnedPersonsTestCase):
    def test_adding_a_person_stores_one_current_unconfirmed_email(self) -> None:
        """Covers R5 and R8."""
        created = store.utc_iso(NOW)

        person = self.conn.execute(
            "SELECT display_name, created_at, owner_user_id FROM person WHERE id = ?",
            (self.erika,),
        ).fetchone()
        identities = self.conn.execute(
            "SELECT kind, value, normalized, status, verified_at, created_at FROM identity"
            " WHERE person_id = ?",
            (self.erika,),
        ).fetchall()

        self.assertEqual(person, ("Erika Muster", created, USER_A))
        self.assertEqual(
            identities,
            [
                (
                    "email",
                    '{"address":"erika@example.org"}',
                    "erika@example.org",
                    "current",
                    None,
                    created,
                )
            ],
        )

    def test_an_owned_person_gets_its_own_random_key(self) -> None:
        keys = [self.ha_key(person_id) for person_id in (self.erika, self.max, self.cli)]

        for key in keys:
            self.assertRegex(key, "^[0-9a-f]{12}$")
        self.assertEqual(len(set(keys)), 3)

    def test_an_owned_person_deleted_and_added_again_gets_a_different_key(self) -> None:
        old_key = self.ha_key(self.erika)
        people.delete_owned_person(self.conn, self.a, self.erika)

        again = people.add_owned_person(
            self.conn, self.a, "Erika Muster", people.parse_email("erika@example.org"), now=NOW
        )

        self.assertNotEqual(self.ha_key(again), old_key)

    def test_blank_name_stores_neither_person_nor_email(self) -> None:
        before = self.dump()

        with self.assertRaisesRegex(InvalidValue, "^a person needs a name$"):
            people.add_owned_person(
                self.conn, self.a, "  ", people.parse_email("new@example.org"), now=NOW
            )

        self.assertEqual(self.dump(), before)

    def test_a_name_a_letter_cannot_use_stores_neither_person_nor_email(self) -> None:
        """Covers R29 and AE10 for the panel's add."""
        before = self.dump()

        with self.assertRaisesRegex(InvalidValue, f"^{NAME_RULE}$"):
            people.add_owned_person(
                self.conn, self.a, "Erika 2", people.parse_email("new@example.org"), now=NOW
            )

        self.assertEqual(self.dump(), before)

    def test_failing_email_insert_leaves_no_person(self) -> None:
        """Person and first email are one transaction."""
        before = self.dump()
        self.conn.execute(
            "CREATE TEMP TRIGGER fail_email BEFORE INSERT ON identity"
            " BEGIN SELECT RAISE(ABORT, 'injected failure'); END"
        )

        with self.assertRaises(sqlite3.IntegrityError):
            people.add_owned_person(
                self.conn, self.a, "New Person", people.parse_email("new@example.org"), now=NOW
            )

        self.assertEqual(self.dump(), before)

    def test_deleting_a_person_removes_their_identities_and_regions(self) -> None:
        """Covers R10."""
        self.owned_region("eu")

        people.delete_owned_person(self.conn, self.a, self.erika)

        rows = self.dump()
        self.assertEqual([row[0] for row in rows["person"]], [self.max, self.cli])
        self.assertNotIn(self.erika, [row[1] for row in rows["identity"]])
        self.assertEqual(rows["person_region"], [])


class RenameTest(OwnedPersonsTestCase):
    def name_of(self, person_id: int) -> str:
        return self.conn.execute(
            "SELECT display_name FROM person WHERE id = ?", (person_id,)
        ).fetchone()[0]

    def test_the_owner_renames_a_person_and_nothing_else_changes(self) -> None:
        """Covers R29 and Q12: the name is trimmed like at add."""
        self.conn.execute(
            "UPDATE person SET display_name = 'Erika (alt)' WHERE id = ?", (self.erika,)
        )
        before = self.dump()

        people.rename_owned_person(self.conn, self.a, self.erika, "  Erika Muster ")

        after = self.dump()
        self.assertEqual(self.name_of(self.erika), "Erika Muster")
        self.assertEqual(after["identity"], before["identity"])
        self.assertEqual(
            [row for row in after["person"] if row[0] != self.erika],
            [row for row in before["person"] if row[0] != self.erika],
        )

    def test_a_name_a_letter_cannot_use_or_a_blank_one_changes_nothing(self) -> None:
        before = self.dump()
        for name, message in (("Erika 2", NAME_RULE), ("   ", "a person needs a name")):
            with self.subTest(name), self.assertRaisesRegex(InvalidValue, f"^{message}$"):
                people.rename_owned_person(self.conn, self.a, self.erika, name)

        self.assertEqual(self.dump(), before)

    def test_a_foreign_owner_less_or_missing_person_raises_the_same_not_found(self) -> None:
        """Covers the isolation gate for the rename."""
        before = self.dump()
        for person_id in (self.erika, self.cli, 99):
            with self.subTest(person_id), self.assertRaises(NotFound) as raised:
                people.rename_owned_person(self.conn, self.b, person_id, "Max Beispiel")
            self.assertEqual(str(raised.exception), "not found")

        self.assertEqual(self.dump(), before)


class OwnedIdentityTest(OwnedPersonsTestCase):
    def test_adding_a_former_postal_address_stores_former_in_one_step(self) -> None:
        added = self.add_owned(
            self.erika, people.parse_postal_address(**ADDRESS), IdentityStatus.FORMER
        )

        self.assertIs(added, True)
        self.assertEqual(
            self.conn.execute(
                "SELECT kind, status, created_at FROM identity WHERE person_id = ? ORDER BY id",
                (self.erika,),
            ).fetchall(),
            [
                ("email", "current", store.utc_iso(NOW)),
                ("postal_address", "former", store.utc_iso(NOW)),
            ],
        )

    def test_adding_a_value_the_person_has_changes_nothing(self) -> None:
        before = self.dump()

        added = self.add_owned(
            self.erika, people.parse_email(" ERIKA@example.org"), IdentityStatus.FORMER
        )

        self.assertIs(added, False)
        self.assertEqual(self.dump(), before)

    def test_adding_an_address_another_person_holds_returns_no_warning(self) -> None:
        """The panel's add tells nothing about other owners' persons."""
        self.assertIs(self.add_owned(self.erika, people.parse_email("max@example.org")), True)

    def test_retiring_or_deleting_the_only_current_email_is_refused(self) -> None:
        """Covers AE4 and R7."""
        self.add_owned(self.erika, people.parse_email("old@example.org"), IdentityStatus.FORMER)
        self.add_owned(self.erika, people.parse_phone("+49 30 1234567"))
        before = self.dump()
        calls = {
            "retire": lambda: people.set_owned_identity_status(
                self.conn, self.a, self.erika_email, IdentityStatus.FORMER
            ),
            "delete": lambda: people.delete_owned_identity(self.conn, self.a, self.erika_email),
        }
        for name, call in calls.items():
            with self.subTest(name), self.assertRaises(LastCurrentEmail) as raised:
                call()
            self.assertEqual(
                str(raised.exception),
                "a person keeps at least one current email address; delete the person instead",
            )

        self.assertEqual(self.dump(), before)

    def test_with_a_second_current_email_retiring_and_deleting_succeed(self) -> None:
        self.add_owned(self.erika, people.parse_email("second@example.org"))
        first, second = self.identity_ids(self.erika)

        people.set_owned_identity_status(self.conn, self.a, first, IdentityStatus.FORMER)
        people.delete_owned_identity(self.conn, self.a, first)

        self.assertEqual(self.statuses(self.erika), [(second, "current")])

    def test_other_identities_than_the_last_current_email_change_freely(self) -> None:
        self.add_owned(self.erika, people.parse_email("old@example.org"), IdentityStatus.FORMER)
        self.add_owned(self.erika, people.parse_phone("+49 30 1234567"))
        email, old, phone = self.identity_ids(self.erika)

        people.set_owned_identity_status(self.conn, self.a, email, IdentityStatus.CURRENT)
        people.set_owned_identity_status(self.conn, self.a, old, IdentityStatus.FORMER)
        people.set_owned_identity_status(self.conn, self.a, phone, IdentityStatus.FORMER)
        after_status = self.statuses(self.erika)
        people.delete_owned_identity(self.conn, self.a, old)
        people.delete_owned_identity(self.conn, self.a, phone)

        self.assertEqual(after_status, [(email, "current"), (old, "former"), (phone, "former")])
        self.assertEqual(self.statuses(self.erika), [(email, "current")])

    def test_a_former_email_comes_back_as_current(self) -> None:
        self.add_owned(self.erika, people.parse_email("old@example.org"), IdentityStatus.FORMER)
        _, old = self.identity_ids(self.erika)

        people.set_owned_identity_status(self.conn, self.a, old, IdentityStatus.CURRENT)
        people.set_owned_identity_status(self.conn, self.a, self.erika_email, IdentityStatus.FORMER)

        self.assertEqual(
            self.statuses(self.erika), [(self.erika_email, "former"), (old, "current")]
        )


class OwnedRegionTest(OwnedPersonsTestCase):
    def regions_of(self, person_id: int) -> list[tuple[str, str]]:
        return self.conn.execute(
            "SELECT code, added_at FROM person_region WHERE person_id = ? ORDER BY code",
            (person_id,),
        ).fetchall()

    def test_adding_a_region_twice_stores_it_once(self) -> None:
        first = self.owned_region("eu")
        again = people.add_owned_region(
            self.conn,
            self.a,
            self.erika,
            people.parse_region_code("eu"),
            now=NOW + timedelta(days=1),
        )

        self.assertEqual((first, again), (True, False))
        self.assertEqual(self.regions_of(self.erika), [("eu", store.utc_iso(NOW))])

    def test_adding_a_region_upstream_does_not_list_is_refused(self) -> None:
        self.sync(without="uk")
        for code in ("uk", "atlantis"):
            with self.subTest(code), self.assertRaises(UnlistedRegion) as raised:
                self.owned_region(code)
            self.assertEqual(str(raised.exception), f"region {code!r} is not listed upstream")

        self.assertEqual(self.regions_of(self.erika), [])

    def test_removing_a_held_region_also_one_no_longer_listed(self) -> None:
        self.owned_region("eu")
        self.owned_region("uk")
        self.sync(without="uk")

        for code in ("eu", "uk"):
            people.remove_owned_region(
                self.conn, self.a, self.erika, people.parse_region_code(code)
            )

        self.assertEqual(self.regions_of(self.erika), [])

    def test_removing_a_region_the_person_does_not_hold_changes_nothing(self) -> None:
        self.owned_region("eu")
        before = self.dump()

        people.remove_owned_region(self.conn, self.a, self.erika, people.parse_region_code("uk"))

        self.assertEqual(self.dump(), before)


class ListedPlacesTest(RegionStoreTestCase):
    def test_no_places_before_the_first_sync(self) -> None:
        self.assertEqual(people.listed_places(self.conn), ())

    def test_listed_places_carry_label_and_first_buildout_in_code_order(self) -> None:
        self.sync(without="belize")

        places = people.listed_places(self.conn)

        by_code = {place.code: place for place in places}
        self.assertEqual([place.code for place in places], sorted(by_code))
        self.assertEqual(len(places), 68)
        self.assertNotIn("belize", by_code)
        self.assertEqual(
            [by_code[code] for code in ("california", "eu", "uk", "us_other")],
            [
                ListedPlace(code="california", label="California", first_buildout=True),
                ListedPlace(
                    code="eu",
                    label="European Union, Norway, Iceland or Liechtenstein",
                    first_buildout=True,
                ),
                ListedPlace(code="uk", label="United Kingdom", first_buildout=False),
                ListedPlace(code="us_other", label="Another US state", first_buildout=True),
            ],
        )

    def test_place_stored_before_the_field_existed_is_not_first_buildout(self) -> None:
        """Until the first sync after the update, a stored place lacks first_buildout."""
        self.sync()
        self.conn.execute(
            "UPDATE upstream_record SET fields = json_remove(fields, '$.first_buildout')"
            " WHERE kind = 'place'"
        )
        person_id = self.add_person()
        self.add_region(person_id, "eu")

        places = {place.code: place for place in people.listed_places(self.conn)}
        [person] = people.list_persons(self.conn)

        self.assertIs(places["eu"].first_buildout, False)
        self.assertEqual(
            person.regions, (PersonRegion(code="eu", listed=True, first_buildout=False),)
        )


if __name__ == "__main__":
    unittest.main()


class PendingCodeTest(OwnedPersonsTestCase):
    """Covers R3: a pending code dies with its address's current status or its row."""

    def setUp(self) -> None:
        super().setUp()
        self.add_owned(self.erika, people.parse_email("second@example.org"))
        _, self.second = self.identity_ids(self.erika)
        for identity_id in (self.erika_email, self.second, self.cli_email):
            self.conn.execute(
                "INSERT INTO email_code (identity_id, state, attempts_left, created_at)"
                " VALUES (?, 'queued', 5, ?)",
                (identity_id, store.utc_iso(NOW)),
            )

    def codes(self) -> list[int]:
        rows = self.conn.execute("SELECT identity_id FROM email_code ORDER BY 1")
        return [identity_id for (identity_id,) in rows]

    def test_marking_an_address_former_deletes_its_code(self) -> None:
        people.set_owned_identity_status(
            self.conn, self.a, self.erika_email, IdentityStatus.CURRENT
        )
        people.set_identity_status(self.conn, self.cli_email, IdentityStatus.CURRENT)
        self.assertEqual(self.codes(), sorted([self.erika_email, self.second, self.cli_email]))

        people.set_owned_identity_status(self.conn, self.a, self.second, IdentityStatus.FORMER)
        people.set_identity_status(self.conn, self.cli_email, IdentityStatus.FORMER)

        self.assertEqual(self.codes(), [self.erika_email])

    def test_deleting_an_address_deletes_its_code(self) -> None:
        people.delete_owned_identity(self.conn, self.a, self.second)
        people.delete_identity(self.conn, self.cli_email)

        self.assertEqual(self.codes(), [self.erika_email])
