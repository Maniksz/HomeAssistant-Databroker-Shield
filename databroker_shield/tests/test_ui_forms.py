"""Tests for the panel's form parsing: body decoding, commands, field errors and CSRF tokens."""

import hashlib
import hmac
import unittest
from unittest import mock

from databroker_shield import people, ui_forms
from databroker_shield.confirmation import Code
from databroker_shield.people import HaUser, IdentityStatus, Phone, PostalAddress, RegionCode
from databroker_shield.ui_forms import (
    AddIdentity,
    AddPerson,
    AddRegion,
    ApproveAll,
    BadForm,
    ConfirmCode,
    DeleteIdentity,
    DeletePerson,
    Field,
    FieldError,
    Form,
    FormErrors,
    Problem,
    RemoveRegion,
    RenamePerson,
    RequestCode,
    Requeue,
    SetIdentityStatus,
    WithdrawApproval,
)


class DecodeBodyTest(unittest.TestCase):
    def test_urlencoded_fields_are_decoded(self) -> None:
        body = "name=Anna+M%C3%BCller&city=Köln&email=anna%40example.org&csrf=abc".encode()

        self.assertEqual(
            ui_forms.decode_body(body),
            {"name": "Anna Müller", "city": "Köln", "email": "anna@example.org", "csrf": "abc"},
        )

    def test_empty_body_has_no_fields(self) -> None:
        self.assertEqual(ui_forms.decode_body(b""), {})

    def test_blank_value_is_kept(self) -> None:
        self.assertEqual(ui_forms.decode_body(b"name=&email=x"), {"name": "", "email": "x"})

    def test_body_of_16_kib_is_accepted(self) -> None:
        self.assertEqual(ui_forms.MAX_BODY_BYTES, 16384)
        body = b"name=" + b"a" * (ui_forms.MAX_BODY_BYTES - 5)

        self.assertEqual(len(ui_forms.decode_body(body)["name"]), ui_forms.MAX_BODY_BYTES - 5)

    def test_malformed_bodies_are_refused_without_their_content(self) -> None:
        too_long = "form body is too long"
        repeated = "form body repeats a field"
        malformed = "form body is not valid urlencoded UTF-8"
        cases = {
            "longer than 16 KiB": (b"name=" + b"a" * (ui_forms.MAX_BODY_BYTES - 4), too_long),
            "repeated field": (b"name=Anna&name=secret", repeated),
            "repeated blank field": (b"name=&name=secret", repeated),
            "repeated token": (b"csrf=a&csrf=secret", repeated),
            "raw invalid UTF-8": (b"name=secret\xff", malformed),
            "percent-encoded invalid UTF-8": (b"name=secret%FF", malformed),
            "field without equals sign": (b"secret", malformed),
            "empty field": (b"name=secret&&email=x", malformed),
        }
        for label, (body, message) in cases.items():
            with self.subTest(label), self.assertRaises(BadForm) as caught:
                ui_forms.decode_body(body)
            self.assertEqual(str(caught.exception), message)
            self.assertIsNone(caught.exception.__context__)


KEY = bytes(range(32))
OTHER_KEY = bytes(range(1, 33))
ANNA = HaUser(id="0123456789abcdef0123456789abcdef")
BERT = HaUser(id="fedcba9876543210fedcba9876543210")


class TokenTest(unittest.TestCase):
    def test_token_checks_for_its_key_user_and_form_only(self) -> None:
        token = ui_forms.mint_token(KEY, ANNA, Form.ADD_PERSON)

        self.assertTrue(ui_forms.check_token(KEY, ANNA, Form.ADD_PERSON, token))
        cases = {
            "another user": (KEY, BERT, Form.ADD_PERSON),
            "another form": (KEY, ANNA, Form.DELETE_PERSON),
            "another key": (OTHER_KEY, ANNA, Form.ADD_PERSON),
        }
        for label, (key, user, form) in cases.items():
            with self.subTest(label):
                self.assertFalse(ui_forms.check_token(key, user, form, token))

    def test_token_is_stable_for_the_same_inputs(self) -> None:
        self.assertEqual(
            ui_forms.mint_token(KEY, ANNA, Form.ADD_PERSON),
            ui_forms.mint_token(KEY, ANNA, Form.ADD_PERSON),
        )

    def test_user_and_form_are_encoded_unambiguously(self) -> None:
        pairs = {
            "joined with '-'": (("a-b", "c"), ("a", "b-c")),
            "joined without separator": (("ab", "c"), ("a", "bc")),
        }
        for label, ((first_user, first_form), (second_user, second_form)) in pairs.items():
            with self.subTest(label):
                self.assertNotEqual(
                    ui_forms.mint_token(KEY, HaUser(id=first_user), first_form),
                    ui_forms.mint_token(KEY, HaUser(id=second_user), second_form),
                )

    def test_token_is_the_hmac_of_length_prefixed_user_and_form(self) -> None:
        message = b"\x00\x00\x00\x03a-b" + b"\x00\x00\x00\x0aadd-person"
        expected = hmac.new(KEY, message, hashlib.sha256).hexdigest()

        self.assertEqual(ui_forms.mint_token(KEY, HaUser(id="a-b"), Form.ADD_PERSON), expected)

    def test_missing_malformed_and_foreign_tokens_are_refused_alike(self) -> None:
        valid = ui_forms.mint_token(KEY, ANNA, Form.ADD_PERSON)
        cases = {
            "missing": None,
            "empty": "",
            "malformed": "not-a-token",
            "non-ASCII": "ü" * len(valid),
            "truncated": valid[:-1],
            "upper case": valid.upper(),
            "from another key": ui_forms.mint_token(OTHER_KEY, ANNA, Form.ADD_PERSON),
        }
        for label, token in cases.items():
            with self.subTest(label):
                self.assertIs(ui_forms.check_token(KEY, ANNA, Form.ADD_PERSON, token), False)

    def test_comparison_is_constant_time(self) -> None:
        token = ui_forms.mint_token(KEY, ANNA, Form.ADD_PERSON)

        with mock.patch("hmac.compare_digest", wraps=hmac.compare_digest) as compare:
            ui_forms.check_token(KEY, ANNA, Form.ADD_PERSON, token)

        compare.assert_called_once()


LISTED = frozenset({"eu", "california", "us_other", "japan"})


def parse(form: Form, **fields: str) -> ui_forms.Command | FormErrors:
    return ui_forms.parse_command(form, fields, listed=LISTED)


def field_error(problem: Problem, detail: str = "") -> FieldError:
    return FieldError(problem=problem, detail=detail)


class AddPersonTest(unittest.TestCase):
    def test_name_and_address_yield_the_command(self) -> None:
        command = parse(Form.ADD_PERSON, name="  Anna Muster ", email="Anna@Example.org")

        self.assertEqual(
            command,
            AddPerson(name="Anna Muster", email=people.parse_email("anna@example.org")),
        )

    def test_empty_name_and_address_without_at_yield_two_field_errors(self) -> None:
        result = parse(Form.ADD_PERSON, name=" ", email="anna.example.org", csrf="t")

        self.assertEqual(
            result,
            FormErrors(
                form=Form.ADD_PERSON,
                person_id=None,
                values={"name": " ", "email": "anna.example.org"},
                errors={
                    Field.NAME: FieldError(problem=Problem.REQUIRED),
                    Field.EMAIL: FieldError(
                        problem=Problem.INVALID,
                        detail="email address 'anna.example.org' needs exactly one @ and no spaces",
                    ),
                },
            ),
        )

    def test_missing_fields_read_like_empty_ones(self) -> None:
        result = parse(Form.ADD_PERSON)

        self.assertEqual(
            result.errors,
            {Field.NAME: field_error(Problem.REQUIRED), Field.EMAIL: field_error(Problem.REQUIRED)},
        )

    def test_name_of_120_characters_passes_and_121_is_refused(self) -> None:
        self.assertEqual(ui_forms.FIELD_LIMITS[Field.NAME], 120)
        self.assertEqual(
            parse(Form.ADD_PERSON, name=" " + "a" * 120 + " ", email="a@example.org").name,
            "a" * 120,
        )
        result = parse(Form.ADD_PERSON, name="a" * 121, email="a@example.org")
        self.assertEqual(result.errors, {Field.NAME: field_error(Problem.TOO_LONG)})

    def test_a_name_a_letter_cannot_use_is_a_field_error_of_its_own(self) -> None:
        """Covers R29 and AE10: digits, brackets or an @ in the name are refused."""
        for name in ("Erika 2", "Erika (alt)", "<b>Ruf an</b>", "erika@example.org"):
            with self.subTest(name):
                self.assertEqual(
                    parse(Form.ADD_PERSON, name=name, email="a@example.org"),
                    FormErrors(
                        form=Form.ADD_PERSON,
                        person_id=None,
                        values={"name": name, "email": "a@example.org"},
                        errors={Field.NAME: field_error(Problem.NAME_NOT_USABLE)},
                    ),
                )

    def test_a_name_too_long_is_refused_for_its_length_alone(self) -> None:
        result = parse(Form.ADD_PERSON, name="1" * 121, email="a@example.org")

        self.assertEqual(result.errors, {Field.NAME: field_error(Problem.TOO_LONG)})

    def test_unknown_fields_are_ignored(self) -> None:
        command = parse(Form.ADD_PERSON, name="Anna", email="anna@example.org", extra="x")

        self.assertIsInstance(command, AddPerson)


POSTAL = {
    "street": "Musterweg 1",
    "postal_code": "12345",
    "city": "Musterstadt",
    "country": "de",
}


class AddIdentityTest(unittest.TestCase):
    def test_postal_address_carries_the_chosen_status(self) -> None:
        command = parse(
            Form.ADD_IDENTITY, person="7", kind="postal_address", status="former", **POSTAL
        )

        self.assertEqual(
            command,
            AddIdentity(
                person_id=7,
                value=PostalAddress(
                    street="Musterweg 1", postal_code="12345", city="Musterstadt", country="DE"
                ),
                status=IdentityStatus.FORMER,
            ),
        )

    def test_postal_address_requires_every_part(self) -> None:
        blank = dict.fromkeys(POSTAL, " ")
        result = parse(
            Form.ADD_IDENTITY, person="7", kind="postal_address", status="current", **blank
        )

        self.assertEqual(
            result,
            FormErrors(
                form=Form.ADD_IDENTITY,
                person_id=7,
                values={"person": "7", "kind": "postal_address", "status": "current", **blank},
                errors={
                    Field.STREET: field_error(Problem.REQUIRED),
                    Field.POSTAL_CODE: field_error(Problem.REQUIRED),
                    Field.CITY: field_error(Problem.REQUIRED),
                    Field.COUNTRY: field_error(Problem.REQUIRED),
                },
            ),
        )

    def test_country_must_be_a_two_letter_code(self) -> None:
        result = parse(
            Form.ADD_IDENTITY,
            person="7",
            kind="postal_address",
            status="current",
            **{**POSTAL, "country": "DEU"},
        )

        self.assertEqual(
            result.errors,
            {
                Field.COUNTRY: field_error(
                    Problem.INVALID, "country 'DEU' must be a two-letter code such as DE"
                )
            },
        )

    def test_country_is_judged_once_the_other_parts_pass(self) -> None:
        result = parse(
            Form.ADD_IDENTITY,
            person="7",
            kind="postal_address",
            status="current",
            **{**POSTAL, "street": "", "country": "DEU"},
        )

        self.assertEqual(result.errors, {Field.STREET: field_error(Problem.REQUIRED)})

    def test_postal_parts_have_length_limits(self) -> None:
        for field, limit in ((Field.STREET, 200), (Field.POSTAL_CODE, 20), (Field.CITY, 200)):
            with self.subTest(field):
                self.assertEqual(ui_forms.FIELD_LIMITS[field], limit)
                at_limit = {**POSTAL, field: "1" * limit}
                command = parse(
                    Form.ADD_IDENTITY,
                    person="7",
                    kind="postal_address",
                    status="current",
                    **at_limit,
                )
                self.assertEqual(getattr(command.value, field), "1" * limit)
                over = {**POSTAL, field: "1" * (limit + 1)}
                result = parse(
                    Form.ADD_IDENTITY, person="7", kind="postal_address", status="current", **over
                )
                self.assertEqual(result.errors, {field: field_error(Problem.TOO_LONG)})

    def test_email_and_phone_use_their_own_field(self) -> None:
        cases = {
            "email": ("email", "Anna@Example.org", people.parse_email("anna@example.org")),
            "phone": ("phone", "+49 30 1234567", Phone(number="+49301234567")),
        }
        for kind, (field, text, value) in cases.items():
            with self.subTest(kind):
                command = parse(
                    Form.ADD_IDENTITY, person="7", kind=kind, status="current", **{field: text}
                )
                self.assertEqual(
                    command,
                    AddIdentity(person_id=7, value=value, status=IdentityStatus.CURRENT),
                )

    def test_email_and_phone_errors_sit_next_to_their_field(self) -> None:
        cases = {
            "email": (
                Field.EMAIL,
                "anna",
                "email address 'anna' needs exactly one @ and no spaces",
            ),
            "phone": (
                Field.PHONE,
                "030 1234",
                "phone number '030 1234' must be international, starting with +",
            ),
        }
        for kind, (field, text, message) in cases.items():
            with self.subTest(kind):
                result = parse(
                    Form.ADD_IDENTITY, person="7", kind=kind, status="current", **{field: text}
                )
                self.assertEqual(result.errors, {field: field_error(Problem.INVALID, message)})

    def test_kind_and_status_outside_their_choices_are_bad_forms(self) -> None:
        cases = {
            "unknown kind": {"kind": "birth_date", "status": "current"},
            "missing kind": {"status": "current"},
            "unknown status": {"kind": "email", "status": "old"},
            "missing status": {"kind": "email"},
        }
        for label, fields in cases.items():
            with self.subTest(label), self.assertRaises(BadForm):
                parse(Form.ADD_IDENTITY, person="7", email="anna@example.org", **fields)

    def test_bad_form_names_the_field_but_not_its_value(self) -> None:
        with self.assertRaises(BadForm) as caught:
            parse(Form.ADD_IDENTITY, person="7", kind="secret", status="current")

        self.assertEqual(str(caught.exception), "form field kind is missing or malformed")
        self.assertIsNone(caught.exception.__context__)


class RowIdTest(unittest.TestCase):
    def test_only_a_positive_decimal_id_is_accepted(self) -> None:
        self.assertEqual(
            parse(Form.DELETE_PERSON, person="1", confirm="yes"), DeletePerson(person_id=1)
        )
        self.assertEqual(
            parse(Form.DELETE_PERSON, person="9" * 18, confirm="yes"),
            DeletePerson(person_id=int("9" * 18)),
        )
        for text in (
            "",
            "0",
            "-1",
            "+1",
            " 1",
            "1 ",
            "01",
            "1.5",
            "1_0",
            "abc",
            "\u00b2",
            "\u0661",
            "1" + "0" * 18,
        ):
            with self.subTest(text), self.assertRaises(BadForm):
                parse(Form.DELETE_PERSON, person=text, confirm="yes")

    def test_row_id_of_a_query_reads_like_a_posted_one(self) -> None:
        self.assertEqual(ui_forms.parse_row_id("12"), 12)
        for text in (None, "", "0", "x"):
            with self.subTest(text):
                self.assertIsNone(ui_forms.parse_row_id(text))

    def test_missing_ids_are_bad_forms(self) -> None:
        cases = {
            Form.DELETE_PERSON: {"confirm": "yes"},
            Form.ADD_REGION: {"region": "eu"},
            Form.SET_IDENTITY_STATUS: {"person": "1", "status": "former"},
            Form.DELETE_IDENTITY: {"person": "1"},
        }
        for form, fields in cases.items():
            with self.subTest(form), self.assertRaises(BadForm):
                parse(form, **fields)

    def test_bad_identity_id_is_a_bad_form(self) -> None:
        with self.assertRaises(BadForm):
            parse(Form.DELETE_IDENTITY, person="1", identity="0")


class IdentityActionTest(unittest.TestCase):
    def test_set_status_and_delete_carry_person_and_identity(self) -> None:
        self.assertEqual(
            parse(Form.SET_IDENTITY_STATUS, person="3", identity="12", status="former"),
            SetIdentityStatus(person_id=3, identity_id=12, status=IdentityStatus.FORMER),
        )
        self.assertEqual(
            parse(Form.DELETE_IDENTITY, person="3", identity="12"),
            DeleteIdentity(person_id=3, identity_id=12),
        )

    def test_status_outside_its_choices_is_a_bad_form(self) -> None:
        for status in ("", "deleted"):
            with self.subTest(status), self.assertRaises(BadForm):
                parse(Form.SET_IDENTITY_STATUS, person="3", identity="12", status=status)


class RegionTest(unittest.TestCase):
    def test_listed_region_is_added(self) -> None:
        self.assertEqual(
            parse(Form.ADD_REGION, person="3", region="japan"),
            AddRegion(person_id=3, region=RegionCode(code="japan")),
        )

    def test_missing_or_unlisted_region_is_a_field_error_at_the_picker(self) -> None:
        cases = {
            "missing": ({}, Problem.REQUIRED),
            "empty": ({"region": ""}, Problem.REQUIRED),
            "unlisted": ({"region": "atlantis"}, Problem.NOT_LISTED),
            "no region code": ({"region": "<b>x</b>"}, Problem.NOT_LISTED),
        }
        for label, (fields, problem) in cases.items():
            with self.subTest(label):
                self.assertEqual(
                    parse(Form.ADD_REGION, person="3", **fields),
                    FormErrors(
                        form=Form.ADD_REGION,
                        person_id=3,
                        values={"person": "3", **fields},
                        errors={Field.REGION: field_error(problem)},
                    ),
                )

    def test_region_no_longer_listed_can_be_removed(self) -> None:
        self.assertEqual(
            parse(Form.REMOVE_REGION, person="3", region="atlantis"),
            RemoveRegion(person_id=3, region=RegionCode(code="atlantis")),
        )

    def test_removing_no_region_code_is_a_bad_form(self) -> None:
        for fields in ({}, {"region": ""}, {"region": "<b>x</b>"}):
            with self.subTest(fields), self.assertRaises(BadForm):
                parse(Form.REMOVE_REGION, person="3", **fields)


class DeletePersonTest(unittest.TestCase):
    def test_confirmed_deletion_yields_the_command(self) -> None:
        self.assertEqual(
            parse(Form.DELETE_PERSON, person="3", confirm="yes"), DeletePerson(person_id=3)
        )

    def test_deletion_without_confirmation_is_a_field_error(self) -> None:
        for fields in ({}, {"confirm": ""}):
            with self.subTest(fields):
                self.assertEqual(
                    parse(Form.DELETE_PERSON, person="3", **fields),
                    FormErrors(
                        form=Form.DELETE_PERSON,
                        person_id=3,
                        values={"person": "3", **fields},
                        errors={Field.CONFIRM: field_error(Problem.REQUIRED)},
                    ),
                )


class RenamePersonTest(unittest.TestCase):
    def test_a_usable_name_yields_the_command_trimmed(self) -> None:
        self.assertEqual(
            parse(Form.RENAME_PERSON, person="3", name=" Erika Muster "),
            RenamePerson(person_id=3, name="Erika Muster"),
        )

    def test_the_name_follows_the_rule_of_the_add_form(self) -> None:
        """Covers R29 and AE10."""
        cases = {
            "Erika 2": Problem.NAME_NOT_USABLE,
            " ": Problem.REQUIRED,
            "a" * 121: Problem.TOO_LONG,
        }
        for name, problem in cases.items():
            with self.subTest(name):
                self.assertEqual(
                    parse(Form.RENAME_PERSON, person="3", name=name),
                    FormErrors(
                        form=Form.RENAME_PERSON,
                        person_id=3,
                        values={"person": "3", "name": name},
                        errors={Field.NAME: field_error(problem)},
                    ),
                )

    def test_without_a_person_it_is_a_bad_form(self) -> None:
        with self.assertRaises(BadForm):
            parse(Form.RENAME_PERSON, name="Erika Muster")


DIGEST = "0123456789abcdef" * 4


class ApprovalFormTest(unittest.TestCase):
    """Covers R8, R11: approving needs the tick and the digest of the page shown."""

    def test_a_ticked_approval_carries_person_and_digest(self) -> None:
        self.assertEqual(
            parse(Form.APPROVE_ALL, person="3", digest=DIGEST, confirm="yes"),
            ApproveAll(person_id=3, digest=DIGEST),
        )

    def test_an_approval_without_the_tick_is_a_field_error(self) -> None:
        for fields in ({}, {"confirm": ""}):
            with self.subTest(fields):
                self.assertEqual(
                    parse(Form.APPROVE_ALL, person="3", digest=DIGEST, **fields),
                    FormErrors(
                        form=Form.APPROVE_ALL,
                        person_id=3,
                        values={"person": "3", "digest": DIGEST, **fields},
                        errors={Field.CONFIRM: field_error(Problem.REQUIRED)},
                    ),
                )

    def test_a_missing_or_malformed_digest_is_a_bad_form(self) -> None:
        for digest in (None, "", DIGEST[:-1], DIGEST.upper(), DIGEST + "0", "g" * 64):
            fields = {} if digest is None else {"digest": digest}
            with self.subTest(digest), self.assertRaises(BadForm) as caught:
                parse(Form.APPROVE_ALL, person="3", confirm="yes", **fields)
            self.assertEqual(str(caught.exception), "form field digest is missing or malformed")

    def test_withdraw_carries_the_person(self) -> None:
        self.assertEqual(parse(Form.WITHDRAW_APPROVAL, person="3"), WithdrawApproval(person_id=3))
        with self.assertRaises(BadForm):
            parse(Form.WITHDRAW_APPROVAL)

    def test_requeue_carries_person_and_letter(self) -> None:
        self.assertEqual(
            parse(Form.REQUEUE, person="3", letter="41"), Requeue(person_id=3, letter_id=41)
        )
        for fields in ({"person": "3"}, {"person": "3", "letter": "041"}, {"letter": "41"}):
            with self.subTest(fields), self.assertRaises(BadForm):
                parse(Form.REQUEUE, **fields)


class CodeFormTest(unittest.TestCase):
    """Covers R1, R2: asking for a code and entering it name one address."""

    def test_asking_for_a_code_carries_person_and_identity(self) -> None:
        self.assertEqual(
            parse(Form.REQUEST_CODE, person="3", identity="12"),
            RequestCode(person_id=3, identity_id=12),
        )
        with self.assertRaises(BadForm):
            parse(Form.REQUEST_CODE, person="3")

    def test_six_ascii_digits_are_a_code_around_spaces(self) -> None:
        self.assertEqual(
            parse(Form.CONFIRM_CODE, person="3", identity="12", code=" 024680 "),
            ConfirmCode(person_id=3, identity_id=12, code=Code("024680")),
        )

    def test_anything_else_is_a_field_error_that_keeps_no_posted_code(self) -> None:
        cases = {
            "missing": (None, Problem.REQUIRED),
            "empty": ("", Problem.REQUIRED),
            "five digits": ("12345", Problem.NOT_A_CODE),
            "seven digits": ("1234567", Problem.NOT_A_CODE),
            "full-width digits": ("\uff11\uff12\uff13\uff14\uff15\uff16", Problem.NOT_A_CODE),
            "inner space": ("123 456", Problem.NOT_A_CODE),
        }
        for label, (code, problem) in cases.items():
            fields = {} if code is None else {"code": code}
            with self.subTest(label):
                self.assertEqual(
                    parse(Form.CONFIRM_CODE, person="3", identity="12", **fields),
                    FormErrors(
                        form=Form.CONFIRM_CODE,
                        person_id=3,
                        values={"person": "3", "identity": "12"},
                        errors={Field.CODE: field_error(problem)},
                    ),
                )

    def test_a_posted_code_is_never_kept_to_show_again(self) -> None:
        self.assertEqual(
            ui_forms.posted_values({"csrf": "t", "code": "123456", "identity": "12"}),
            {"identity": "12"},
        )

    def test_a_command_never_shows_its_code(self) -> None:
        command = parse(Form.CONFIRM_CODE, person="3", identity="12", code="975318")

        self.assertNotIn("975318", repr(command))


class MailboxTestFormTest(unittest.TestCase):
    def test_mailbox_test_has_no_command_to_parse(self) -> None:
        """The shell runs the test itself; a mailbox test reaching the parser is refused."""
        with self.assertRaises(BadForm) as caught:
            parse(Form.MAILBOX_TEST, csrf="t")

        self.assertEqual(str(caught.exception), "form mailbox-test carries no command")


class FormPathTest(unittest.TestCase):
    def test_every_form_posts_to_its_own_flat_path(self) -> None:
        paths = {
            "add-person": Form.ADD_PERSON,
            "add-identity": Form.ADD_IDENTITY,
            "set-identity-status": Form.SET_IDENTITY_STATUS,
            "delete-identity": Form.DELETE_IDENTITY,
            "add-region": Form.ADD_REGION,
            "remove-region": Form.REMOVE_REGION,
            "delete-person": Form.DELETE_PERSON,
            "mailbox-test": Form.MAILBOX_TEST,
            "request-code": Form.REQUEST_CODE,
            "confirm-code": Form.CONFIRM_CODE,
            "rename-person": Form.RENAME_PERSON,
            "approve-all": Form.APPROVE_ALL,
            "withdraw-approval": Form.WITHDRAW_APPROVAL,
            "requeue-letter": Form.REQUEUE,
        }
        self.assertEqual(len(paths), len(Form))
        for path, form in paths.items():
            with self.subTest(path):
                self.assertIs(ui_forms.form_for_path(path), form)

    def test_other_paths_have_no_form(self) -> None:
        others = ("", "./", "person", "/add-person", "add-person/", "ADD-PERSON", "add_person")
        # The draft buttons went away: drafts follow their inputs (R27).
        for path in (*others, "create-drafts", "discard-drafts"):
            with self.subTest(path):
                self.assertIsNone(ui_forms.form_for_path(path))


if __name__ == "__main__":
    unittest.main()
