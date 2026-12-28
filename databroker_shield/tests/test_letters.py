"""Tests for the letter, its preview and the code mail, rendered from fixed templates."""

import email
import email.policy
import hashlib
import unittest
from datetime import date
from email.message import EmailMessage

from databroker_shield.lawtable import parse_laws
from databroker_shield.letters import (
    FIXED_SUBJECT,
    PLACEHOLDER_ADDRESSES,
    PLACEHOLDER_BROKER,
    PLACEHOLDER_PREVIOUS,
    PLACEHOLDER_REFERENCE,
    FORMER_SENTENCES,
    TEMPLATE_SENTENCES,
    DataSubject,
    LawPart,
    Letter,
    PreviousRound,
    Recipient,
    broker_sha,
    code_message,
    data_subject,
    law_part,
    letter_message,
    new_message_id,
    new_reference,
    preview,
    rebuttal_message,
    reminder_message,
    redirect_message,
    resend_message,
    text_sha,
)
from databroker_shield.people import (
    Email,
    IdentityStatus,
    Person,
    Phone,
    PostalAddress,
    StoredIdentity,
)
from databroker_shield.sync import StoredRecord
from databroker_shield.upstream import Law, RecordKind
from tests.upstream_fixture import UPSTREAM

WORK = "shield@example.net"
REFERENCE = "ABCDEFGHJK"
MESSAGE_ID = "<token@example.net>"
FOLLOW_UP_ID = "<follow@example.net>"
CONFIRMED = "erika@example.org"
FORMER = "erika.alt@example.org"
UNCONFIRMED = "unbestaetigt@example.org"
PHONE = "+4930123456"
STREET = "Musterweg 7"
POSTAL_CODE = "12345"
CITY = "Musterstadt"

_TABLE = parse_laws((UPSTREAM / "laws.py").read_bytes()).records


def _law(key: str) -> LawPart:
    law = _TABLE[(RecordKind.LAW, key)]
    assert isinstance(law, Law)
    return LawPart(key=key, law=law)


GDPR = _law("gdpr")
CCPA = _law("ccpa")
TEST_LAW = LawPart(
    key="test",
    law=Law(
        name="Test law request",
        text="I ask you to delete my data.",
        regulator_name=None,
        regulator_route="",
        deadline_days=45,
    ),
)


def _identity(value, *, status=IdentityStatus.CURRENT, confirmed=True) -> StoredIdentity:
    return StoredIdentity(
        id=1, value=value, status=status, verified_at="2026-12-01T00:00:00Z" if confirmed else None
    )


def _person(name: str = "Erika Muster", *identities: StoredIdentity) -> Person:
    return Person(id=1, display_name=name, owner=None, identities=identities, regions=())


def _erika(name: str = "Erika Muster") -> DataSubject:
    """Erika with every kind of identity: only the two confirmed addresses may reach a letter."""
    return data_subject(
        _person(
            name,
            _identity(Email(address=CONFIRMED)),
            _identity(Email(address=FORMER), status=IdentityStatus.FORMER),
            _identity(Email(address=UNCONFIRMED), confirmed=False),
            _identity(Phone(number=PHONE)),
            _identity(
                PostalAddress(street=STREET, postal_code=POSTAL_CODE, city=CITY, country="DE")
            ),
        )
    )


def _recipient(*, name: str | None = "Acme Data", subject: str | None = None) -> Recipient:
    return Recipient(
        key="acme", name=name, address="privacy@acme.example.org", request_subject=subject
    )


def _letter(
    *laws: LawPart,
    person: DataSubject | None = None,
    recipient: Recipient | None = None,
    previous: PreviousRound | None = None,
) -> Letter:
    return Letter(
        person=_erika() if person is None else person,
        recipient=_recipient() if recipient is None else recipient,
        laws=laws or (GDPR,),
        reference=REFERENCE,
        previous=previous,
        work_address=WORK,
        message_id=MESSAGE_ID,
    )


def _body(message: EmailMessage) -> str:
    return message.get_content()


def _code_mail(code: str) -> EmailMessage:
    return code_message(code, recipient="ruf@example.org", work_address=WORK, message_id=MESSAGE_ID)


def _sent(message: EmailMessage) -> EmailMessage:
    """The message as a mail server hands it on: serialised to bytes and parsed again."""
    return email.message_from_bytes(message.as_bytes(), policy=email.policy.default)


class LetterNeverContainsTest(unittest.TestCase):
    """R14: a letter names the person and confirmed addresses, nothing else about them."""

    def test_the_letter_names_no_phone_postal_address_or_unconfirmed_address(self) -> None:
        message = letter_message(_letter(GDPR, CCPA))
        body = _body(message)
        self.assertIn(CONFIRMED, body)
        for stored in (PHONE, STREET, POSTAL_CODE, CITY, UNCONFIRMED):
            with self.subTest(stored=stored):
                self.assertNotIn(stored, body)
                self.assertNotIn(stored, str(message["Subject"]))

    def test_the_letter_names_every_confirmed_address_current_and_former(self) -> None:
        body = _body(letter_message(_letter()))
        self.assertIn(f"email addresses:\n- {FORMER}\n- {CONFIRMED}\n\n", body)

    def test_a_person_keeps_only_confirmed_addresses_sorted(self) -> None:
        self.assertEqual(_erika().addresses, (FORMER, CONFIRMED))

    def test_a_display_name_with_a_line_break_or_control_character_adds_no_line(self) -> None:
        message = letter_message(_letter(person=_erika("Erika\r\nBcc: x@example.org\x07 Muster")))
        body = _body(message)
        self.assertIn("\nMy name is Erika Bcc: x@example.org Muster. You may", body)
        self.assertNotIn("\x07", body)
        self.assertFalse(any(line.startswith("Bcc:") for line in body.splitlines()))
        self.assertEqual(
            sorted(message.keys()),
            sorted(
                [
                    "From",
                    "To",
                    "Subject",
                    "Message-ID",
                    "MIME-Version",
                    "Content-Type",
                    "Content-Transfer-Encoding",
                ]
            ),
        )


class CodeMailNeverContainsTest(unittest.TestCase):
    """R4: the code mail holds fixed text and the code only."""

    def test_the_code_mail_leaves_out_the_name_and_address_except_the_recipient(self) -> None:
        message = _code_mail("123456")
        self.assertEqual(message["To"], "ruf@example.org")
        everything_else = [_body(message)] + [
            str(value) for key, value in message.items() if key != "To"
        ]
        self.assertIn("123456", _body(message))
        for text in everything_else:
            self.assertNotIn("ruf@example.org", text)
            self.assertNotIn("<b>Ruf an</b>", text)
            self.assertNotIn("Ruf an", text)

    def test_the_code_mail_refuses_anything_but_six_digits(self) -> None:
        for code in ("12345", "1234567", "12345a", "<b>Ruf an</b>", "١٢٣٤٥٦", "123456\n"):
            with self.subTest(code=code), self.assertRaises(ValueError):
                _code_mail(code)

    def test_the_code_mail_text_is_fixed(self) -> None:
        message = _code_mail("042317")
        self.assertEqual(message["From"], WORK)
        self.assertEqual(message["Subject"], "Dein Bestätigungscode")
        self.assertEqual(message["Message-ID"], MESSAGE_ID)
        self.assertEqual(message.get_content_type(), "text/plain")
        self.assertEqual(message.get_content_charset(), "utf-8")
        self.assertEqual(
            _body(message),
            "Hallo,\n"
            "\n"
            "dein Bestätigungscode lautet:\n"
            "\n"
            "042317\n"
            "\n"
            "Mit diesem Code bestätigst du, dass diese Mail-Adresse dir gehört. Danach"
            " schickt das Arbeitspostfach deines Haushalts in deinem Namen"
            " Datenschutzanfragen an Datenhändler: Auskunft, Löschung und Widerspruch."
            " Wenn du den Code an die Person weitergibst, die ihn angefordert hat,"
            " stimmst du dem zu.\n"
            "\n"
            "Der Code gilt 24 Stunden und nur einmal. Hast du keinen Code erwartet, gib"
            " ihn nicht weiter und lösche diese Mail.\n",
        )


class LetterTest(unittest.TestCase):
    def test_gdpr_and_ccpa_go_to_one_broker_in_one_message(self) -> None:
        message = letter_message(_letter(GDPR, CCPA))
        body = _body(message)
        self.assertEqual(message["From"], WORK)
        self.assertEqual(message["To"], "privacy@acme.example.org")
        self.assertEqual(message["Subject"], f"Data protection request [DBS-{REFERENCE}]")
        self.assertIn(f"Reference: [DBS-{REFERENCE}]", body)
        gdpr = body.index("Request under the General Data Protection Regulation (GDPR)")
        ccpa = body.index("Request under the California Consumer Privacy Act (CCPA)")
        self.assertLess(ccpa, gdpr, "sections follow the law keys in order")
        self.assertIn("respond within 30 days", body[gdpr:])
        self.assertIn("respond within 45 days", body[ccpa:gdpr])

    def test_the_gdpr_section_asks_for_access_quotes_upstream_then_grounds_and_restriction(
        self,
    ) -> None:
        body = _body(letter_message(_letter(GDPR)))
        access = body.index("Under Article 15 of the General Data Protection Regulation")
        source = body.index("Under Article 15(1)(g)")
        upstream = body.index(GDPR.law.text)
        self.assertLess(access, source)
        self.assertLess(source, upstream)
        self.assertIn("Article 17(1)", GDPR.law.text)
        self.assertIn("Article 21(1) and 21(2)", GDPR.law.text)
        self.assertIn(
            "\nRequest under the General Data Protection Regulation (GDPR)\n"
            "\n"
            "Under Article 15 of the General Data Protection Regulation, I request access to"
            " the personal data you process about me: a copy of the data, the purposes of the"
            " processing, the categories of data, the recipients to whom the data have been or"
            " will be disclosed, and the period for which the data will be stored. Under"
            " Article 15(1)(g), I also request all available information about the source from"
            " which you obtained my data.\n"
            f"\n{GDPR.law.text}\n"
            "\n"
            "Unless you can show a lawful basis under Article 6(1) for processing my personal "
            "data, it has been processed unlawfully and must be erased under Article 17(1)(d). "
            "Under Article 18(1)(d), I request that you restrict the processing of my personal "
            "data while you verify my objection; under Article 18(2), you may then only store it,"
            " so do not disclose, sell or share it.\n"
            "\n"
            "Please respond within 30 days of receiving this request.\n",
            body,
        )

    def test_the_ccpa_section_asks_to_know_delete_and_opt_out(self) -> None:
        body = _body(letter_message(_letter(CCPA)))
        self.assertIn("I request to know", body)
        self.assertIn("I request that you delete", body)
        self.assertIn("I opt out of the sale and sharing", body)
        self.assertNotIn(CCPA.law.text, body)

    def test_other_laws_use_upstreams_text(self) -> None:
        for key in ("us_other", "vcdpa"):
            with self.subTest(law=key):
                part = _law(key)
                body = _body(letter_message(_letter(part)))
                self.assertIn(f"{part.law.name}\n\n{part.law.text}\n", body)

    def test_a_broker_subject_is_kept_with_the_reference_appended(self) -> None:
        message = letter_message(_letter(recipient=_recipient(subject="Privacy request – EU")))
        self.assertEqual(message["Subject"], f"Privacy request – EU [DBS-{REFERENCE}]")

    def test_an_unusable_broker_subject_gives_the_fixed_subject(self) -> None:
        for subject in ("Privacy\nBcc: x@example.org", "x" * 121, "Re [DBS-AAAAAAAAAA]", "a\tb"):
            with self.subTest(subject=subject):
                message = letter_message(_letter(recipient=_recipient(subject=subject)))
                self.assertEqual(message["Subject"], f"{FIXED_SUBJECT} [DBS-{REFERENCE}]")

    def test_a_subject_of_120_characters_is_kept(self) -> None:
        message = letter_message(_letter(recipient=_recipient(subject="x" * 120)))
        self.assertEqual(message["Subject"], f"{'x' * 120} [DBS-{REFERENCE}]")

    def test_an_unusable_broker_name_gives_the_broker_key(self) -> None:
        for name in ("Acme\nData", "x" * 121, None):
            with self.subTest(name=name):
                body = _body(letter_message(_letter(recipient=_recipient(name=name))))
                self.assertTrue(body.startswith("To acme,\n"))

    def test_a_broker_name_of_120_characters_is_kept(self) -> None:
        body = _body(letter_message(_letter(recipient=_recipient(name="x" * 120))))
        self.assertTrue(body.startswith(f"To {'x' * 120},\n"))

    def test_a_later_round_names_the_previous_reference_and_date(self) -> None:
        previous = PreviousRound(reference="ZZZZZZZZ22", sent_on=date(2026, 6, 1))
        body = _body(letter_message(_letter(previous=previous)))
        self.assertIn(
            "\nThis request follows my earlier request of 2026-06-01, reference DBS-ZZZZZZZZ22.\n",
            body,
        )

    def test_a_first_round_names_no_earlier_request(self) -> None:
        self.assertNotIn("earlier request", _body(letter_message(_letter())))

    def test_the_text_of_a_minimal_letter_is_fixed(self) -> None:
        person = data_subject(_person("Erika Muster", _identity(Email(address=CONFIRMED))))
        message = letter_message(_letter(TEST_LAW, person=person))
        self.assertEqual(message.get_content_type(), "text/plain")
        self.assertEqual(message.get_content_charset(), "utf-8")
        self.assertEqual(message["Message-ID"], MESSAGE_ID)
        self.assertEqual(
            _body(message),
            "To Acme Data,\n"
            "\n"
            "I am writing to you about the personal data you hold about me. I chose the"
            " address this email comes from for this correspondence; please send your"
            " reply there.\n"
            "\n"
            "My name is Erika Muster. You may hold personal data about me under these"
            " email addresses:\n"
            "- erika@example.org\n"
            "\n"
            "Test law request\n"
            "\n"
            "I ask you to delete my data.\n"
            "\n"
            "Please respond within 45 days of receiving this request.\n"
            "\n"
            "Please send every message about this request only to the address this email"
            " comes from. Please do not write to the email addresses listed in my request;"
            " they are there only so that you can find my data. Please handle this request"
            " by email: I will not fill in a form, confirm through a link or send an"
            " identity document. If you cannot handle it, please tell me the reason in your"
            " answer.\n"
            "\n"
            "Reference: [DBS-ABCDEFGHJK]. Please quote it in your reply.\n"
            "\n"
            "Kind regards,\n"
            "Erika Muster\n",
        )


class LawPartTest(unittest.TestCase):
    def test_a_stored_law_record_gives_the_part_its_letter_section_needs(self) -> None:
        """Approval and the sender build the part alike, so their hashes agree (KTD2)."""
        records = {
            key: StoredRecord(fields=record.fields(), removed=False)
            for key, record in _TABLE.items()
        }

        self.assertEqual(law_part(records, "gdpr"), GDPR)
        self.assertEqual(law_part(records, "ccpa"), CCPA)

    def test_a_law_upstream_no_longer_lists_still_gives_its_part(self) -> None:
        """An approved request outlives its law's removal until the sender returns it."""
        key = (RecordKind.LAW, "gdpr")
        records = {key: StoredRecord(fields=_TABLE[key].fields(), removed=True)}

        self.assertEqual(law_part(records, "gdpr"), GDPR)


class WireTest(unittest.TestCase):
    """What a mail server receives decodes to what was rendered."""

    def test_a_letter_survives_serialisation(self) -> None:
        subject = "Demande de données personnelles – " + "é" * 86
        recipient = Recipient(
            key="acme",
            name="Acmé Données",
            address="privacy@acme.example.org",
            request_subject=subject,
        )
        message = letter_message(_letter(GDPR, _law("vcdpa"), recipient=recipient))
        received = _sent(message)
        self.assertEqual(len(subject), 120)
        self.assertEqual(received["Subject"], f"{subject} [DBS-{REFERENCE}]")
        self.assertEqual(received["Message-ID"], MESSAGE_ID)
        self.assertEqual(_body(received), _body(message))
        self.assertTrue(_body(received).startswith("To Acmé Données,\n"))

    def test_the_code_mail_survives_serialisation(self) -> None:
        message = _code_mail("042317")
        received = _sent(message)
        self.assertEqual(received["Subject"], message["Subject"])
        self.assertEqual(_body(received), _body(message))


class LetterShapeTest(unittest.TestCase):
    """A letter that could not go out cannot be built."""

    def test_a_letter_needs_a_law_and_each_law_once(self) -> None:
        for laws in ((), (GDPR, GDPR)):
            with self.subTest(laws=len(laws)), self.assertRaises(ValueError):
                Letter(
                    person=_erika(),
                    recipient=_recipient(),
                    laws=laws,
                    reference=REFERENCE,
                    previous=None,
                    work_address=WORK,
                    message_id=MESSAGE_ID,
                )

    def test_a_letter_needs_a_confirmed_address(self) -> None:
        with self.assertRaises(ValueError):
            _letter(person=DataSubject(name="Erika Muster", addresses=()))

    def test_a_letter_needs_well_formed_references(self) -> None:
        for reference in ("ABCDEFGHJ", "ABCDEFGHJKL", "abcdefghjk", "ABCDEFGH18", "ABCDE]\nFGH"):
            with self.subTest(reference=reference):
                with self.assertRaises(ValueError):
                    Letter(
                        person=_erika(),
                        recipient=_recipient(),
                        laws=(GDPR,),
                        reference=reference,
                        previous=None,
                        work_address=WORK,
                        message_id=MESSAGE_ID,
                    )
                with self.assertRaises(ValueError):
                    PreviousRound(reference=reference, sent_on=date(2026, 6, 1))


class RandomValuesTest(unittest.TestCase):
    def test_the_message_id_is_a_random_token_at_the_work_domain(self) -> None:
        self.assertEqual(
            new_message_id(WORK, randbytes=lambda size: bytes(range(size))),
            "<aaaqeayeaudaocajbifqydiob4@example.net>",
        )

    def test_two_message_ids_differ(self) -> None:
        first, second = new_message_id(WORK), new_message_id(WORK)
        self.assertNotEqual(first, second)
        self.assertTrue(first.endswith("@example.net>"))

    def test_a_rendered_letter_carries_the_given_message_id(self) -> None:
        first = letter_message(_letter())
        self.assertEqual(first["Message-ID"], MESSAGE_ID)

    def test_a_reference_is_ten_base32_characters(self) -> None:
        self.assertEqual(
            new_reference(randbytes=lambda size: bytes(range(31, 31 + size))), "7ABCDEFGHI"
        )

    def test_two_references_differ(self) -> None:
        first, second = new_reference(), new_reference()
        self.assertNotEqual(first, second)
        PreviousRound(reference=first, sent_on=date(2026, 6, 1))


class PreviewTest(unittest.TestCase):
    """The preview is the letter of one law with placeholders for the broker part."""

    def test_the_preview_is_a_later_rounds_letter_with_placeholders(self) -> None:
        previous = PreviousRound(reference="ZZZZZZZZ22", sent_on=date(2026, 6, 1))
        body = _body(letter_message(_letter(GDPR, previous=previous)))
        expected = (
            body.replace("To Acme Data,", f"To {PLACEHOLDER_BROKER},")
            .replace(f"[DBS-{REFERENCE}]", f"[DBS-{PLACEHOLDER_REFERENCE}]")
            .replace(
                "This request follows my earlier request of 2026-06-01, reference DBS-ZZZZZZZZ22.",
                PLACEHOLDER_PREVIOUS,
            )
        )
        self.assertEqual(preview(_erika(), GDPR), expected)

    def test_the_preview_of_a_first_round_differs_only_by_the_placeholders(self) -> None:
        body = _body(letter_message(_letter(CCPA)))
        expected = body.replace("To Acme Data,", f"To {PLACEHOLDER_BROKER},").replace(
            f"[DBS-{REFERENCE}]", f"[DBS-{PLACEHOLDER_REFERENCE}]"
        )
        self.assertEqual(
            preview(_erika(), CCPA).replace(f"\n{PLACEHOLDER_PREVIOUS}\n", ""), expected
        )

    def test_the_preview_names_the_person_and_every_confirmed_address(self) -> None:
        text = preview(_erika(), GDPR)
        self.assertIn("My name is Erika Muster.", text)
        self.assertIn(f"- {CONFIRMED}\n", text)
        self.assertIn(f"- {FORMER}\n", text)
        self.assertNotIn(UNCONFIRMED, text)
        self.assertNotIn(PLACEHOLDER_ADDRESSES, text)

    def test_without_a_confirmed_address_the_preview_shows_the_marked_line(self) -> None:
        person = data_subject(
            _person("Erika Muster", _identity(Email(address=UNCONFIRMED), confirmed=False))
        )
        text = preview(person, GDPR)
        self.assertIn(f"email addresses:\n- {PLACEHOLDER_ADDRESSES}\n", text)
        self.assertNotIn(UNCONFIRMED, text)

    def test_the_text_of_a_preview_is_fixed(self) -> None:
        self.assertEqual(
            preview(DataSubject(name="Erika Muster", addresses=()), CCPA),
            "To <broker name>,\n"
            "\n"
            "I am writing to you about the personal data you hold about me. I chose the"
            " address this email comes from for this correspondence; please send your"
            " reply there.\n"
            "\n"
            "My name is Erika Muster. You may hold personal data about me under these"
            " email addresses:\n"
            "- <no confirmed address yet>\n"
            "\n"
            "<earlier request: its date and reference, for a broker written to before>\n"
            "\n"
            "Request under the California Consumer Privacy Act (CCPA)\n"
            "\n"
            "Under the California Consumer Privacy Act, Cal. Civ. Code sections 1798.110 and"
            " 1798.115, I request to know the categories and specific pieces of personal"
            " information you have collected about me, the categories of sources from which"
            " you collected it, the business or commercial purpose for collecting, selling or"
            " sharing it, and the categories of third parties to whom you disclosed it. Under"
            " section 1798.105, I request that you delete the personal information you hold"
            " about me and direct your service providers and contractors to do the same."
            " Under sections 1798.120 and 1798.135, I opt out of the sale and sharing of my"
            " personal information.\n"
            "\n"
            "Please respond within 45 days of receiving this request.\n"
            "\n"
            "Please send every message about this request only to the address this email"
            " comes from. Please do not write to the email addresses listed in my request;"
            " they are there only so that you can find my data. Please handle this request"
            " by email: I will not fill in a form, confirm through a link or send an"
            " identity document. If you cannot handle it, please tell me the reason in your"
            " answer.\n"
            "\n"
            "Reference: [DBS-<reference>]. Please quote it in your reply.\n"
            "\n"
            "Kind regards,\n"
            "Erika Muster\n",
        )


class HashTest(unittest.TestCase):
    def test_the_text_hash_is_the_sha256_of_the_preview(self) -> None:
        self.assertEqual(
            text_sha(_erika(), GDPR), hashlib.sha256(preview(_erika(), GDPR).encode()).hexdigest()
        )

    def test_the_text_hash_follows_the_name_and_the_confirmed_addresses(self) -> None:
        base = text_sha(_erika(), GDPR)
        fewer = DataSubject(name="Erika Muster", addresses=(CONFIRMED,))
        self.assertNotEqual(text_sha(_erika("Erika Mustermann"), GDPR), base)
        self.assertNotEqual(text_sha(fewer, GDPR), base)
        self.assertNotEqual(text_sha(_erika(), CCPA), base)

    def test_the_text_hash_ignores_unconfirmed_identities(self) -> None:
        only_confirmed = data_subject(
            _person(
                "Erika Muster",
                _identity(Email(address=FORMER), status=IdentityStatus.FORMER),
                _identity(Email(address=CONFIRMED)),
            )
        )
        self.assertEqual(text_sha(only_confirmed, GDPR), text_sha(_erika(), GDPR))

    def test_the_text_hash_of_the_letter_with_the_reply_address_closing_is_pinned(self) -> None:
        """KTD10: a changed closing needs one new approval per person; last in 0.8.3.

        The law is invented, so only the app's own template moves this value. A
        change here means every stored approval stops matching: change it only on
        purpose.
        """
        person = DataSubject(name="Erika Muster", addresses=(CONFIRMED,))
        self.assertEqual(
            text_sha(person, TEST_LAW),
            "f2835e4cdf0ea4c00275bb342f9ff9025d5689313615fa5389ce468492ec45f9",
        )

    def test_every_law_preview_carries_the_reply_address_closing(self) -> None:
        old = "you may send a confirmation email"
        new = "Please do not write to the email addresses listed in my request"
        laws = [key for kind, key in _TABLE if kind is RecordKind.LAW]
        self.assertIn("gdpr", laws)
        for key in laws:
            with self.subTest(law=key):
                text = preview(_erika(), _law(key))
                self.assertIn(new, text)
                self.assertNotIn(old, text)

    def test_the_broker_hash_covers_name_and_subject_as_rendered(self) -> None:
        base = broker_sha(_recipient())
        self.assertEqual(base, hashlib.sha256(f"Acme Data\n{FIXED_SUBJECT}".encode()).hexdigest())
        self.assertNotEqual(broker_sha(_recipient(name="Acme Inc")), base)
        self.assertNotEqual(broker_sha(_recipient(subject="Privacy request")), base)
        moved = Recipient(
            key="acme", name="Acme Data", address="other@acme.example.org", request_subject=None
        )
        self.assertEqual(broker_sha(moved), base)
        self.assertEqual(
            broker_sha(_recipient(name="Acme\nData")), broker_sha(_recipient(name="acme"))
        )
        self.assertEqual(
            broker_sha(_recipient(subject="a\nb")), broker_sha(_recipient(subject=FIXED_SUBJECT))
        )


def _minimal(*laws: LawPart) -> Letter:
    """The letter as the sender stored it: one confirmed address, the original Message-ID."""
    person = data_subject(_person("Erika Muster", _identity(Email(address=CONFIRMED))))
    return _letter(*laws, person=person)


ORIGINAL_SUBJECT = f"Data protection request [DBS-{REFERENCE}]"
GDPR_REBUTTAL = (
    "Under Article 12(2) GDPR, you must facilitate the exercise of my rights. Under"
    " Article 12(6) GDPR, you may request additional information only where you have"
    " reasonable doubts about my identity, and only the information necessary to confirm"
    " it. The European Data Protection Board's Guidelines 01/2022 on the right of access"
    " add that asking for a copy of an identity document is in general disproportionate.\n"
)
CCPA_REBUTTAL = (
    "Under section 7060 of the CCPA regulations (Cal. Code Regs. tit. 11), you may not"
    " require me to verify my identity to opt out of the sale or sharing of my personal"
    " information, and you must generally avoid requesting additional information for"
    " verification.\n"
)


class PrivateAddressTest(unittest.TestCase):
    """The owner reads one mailbox: no mail to a broker invites one to a private address."""

    def test_no_mail_offers_a_confirmation_at_a_listed_address(self) -> None:
        letter = _letter(GDPR, CCPA)
        for render in (reminder_message, rebuttal_message, resend_message, redirect_message):
            with self.subTest(render=render.__name__):
                body = _body(render(letter, message_id=FOLLOW_UP_ID))
                self.assertIn("Please do not write to the email addresses listed", body)
                for invitation in ("confirmation email", "from there", "directly with you"):
                    self.assertNotIn(invitation, body)

    def test_the_sentences_of_letters_already_sent_stay_known(self) -> None:
        """A broker may quote a letter sent before the text changed."""
        self.assertIn(
            "If you need to verify my identity, you may send a confirmation email to one of the"
            " addresses listed above; I will confirm this request from there.",
            FORMER_SENTENCES,
        )
        self.assertLessEqual(set(FORMER_SENTENCES), set(TEMPLATE_SENTENCES))


class FollowUpThreadingTest(unittest.TestCase):
    """KTD8: every follow-up threads to the original letter."""

    def test_reminder_and_rebuttal_reply_to_the_original_letter(self) -> None:
        letter = _letter(GDPR, CCPA)
        for render in (reminder_message, rebuttal_message):
            with self.subTest(render=render.__name__):
                message = render(letter, message_id=FOLLOW_UP_ID)
                self.assertEqual(message["From"], WORK)
                self.assertEqual(message["To"], "privacy@acme.example.org")
                self.assertEqual(message["Subject"], f"Re: {ORIGINAL_SUBJECT}")
                self.assertEqual(message["Message-ID"], FOLLOW_UP_ID)
                self.assertEqual(message["In-Reply-To"], MESSAGE_ID)
                self.assertEqual(message["References"], MESSAGE_ID)

    def test_a_follow_up_keeps_the_brokers_own_subject(self) -> None:
        letter = _letter(recipient=_recipient(subject="Privacy request – EU"))
        message = reminder_message(letter, message_id=FOLLOW_UP_ID)
        self.assertEqual(message["Subject"], f"Re: Privacy request – EU [DBS-{REFERENCE}]")

    def test_a_resend_repeats_the_original_letter_with_a_new_message_id(self) -> None:
        previous = PreviousRound(reference="ZZZZZZZZ22", sent_on=date(2026, 6, 1))
        letter = _letter(GDPR, CCPA, previous=previous)
        original = letter_message(letter)
        resend = resend_message(letter, message_id=FOLLOW_UP_ID)
        self.assertEqual(_body(resend), _body(original))
        self.assertEqual(resend["Subject"], ORIGINAL_SUBJECT)
        self.assertEqual(resend["To"], original["To"])
        self.assertEqual(resend["From"], WORK)
        self.assertEqual(resend["Message-ID"], FOLLOW_UP_ID)
        self.assertEqual(resend["In-Reply-To"], MESSAGE_ID)
        self.assertEqual(resend["References"], MESSAGE_ID)

    def test_follow_ups_survive_serialisation(self) -> None:
        letter = _letter(GDPR, CCPA, recipient=_recipient(subject="Demande – données"))
        for render in (reminder_message, rebuttal_message, resend_message):
            with self.subTest(render=render.__name__):
                message = render(letter, message_id=FOLLOW_UP_ID)
                received = _sent(message)
                self.assertEqual(received["Subject"], message["Subject"])
                self.assertEqual(received["In-Reply-To"], MESSAGE_ID)
                self.assertEqual(received["References"], MESSAGE_ID)
                self.assertEqual(_body(received), _body(message))


class ReminderTest(unittest.TestCase):
    def test_the_text_of_a_reminder_is_fixed(self) -> None:
        message = reminder_message(_minimal(GDPR), message_id=FOLLOW_UP_ID)
        self.assertEqual(message.get_content_type(), "text/plain")
        self.assertEqual(message.get_content_charset(), "utf-8")
        self.assertEqual(
            _body(message),
            "To Acme Data,\n"
            "\n"
            "I am writing again about my data protection request, sent to you from this"
            " address. The request has not been completed. I have received neither a"
            " confirmation that you have erased my personal data nor a confirmation that you"
            " hold no personal data about me.\n"
            "\n"
            "Please do not write to the email addresses listed in my request; they are there"
            " only so that you can find my data.\n"
            "\n"
            "Please complete the request and send your answer to the address this email"
            " comes from.\n"
            "\n"
            "Reference: [DBS-ABCDEFGHJK]. Please quote it in your reply.\n"
            "\n"
            "Kind regards,\n"
            "Erika Muster\n",
        )


class RebuttalTest(unittest.TestCase):
    """R12: no form, no ID, no mail to the listed addresses, with the law cited."""

    def test_the_text_of_a_gdpr_rebuttal_is_fixed(self) -> None:
        message = rebuttal_message(_minimal(GDPR), message_id=FOLLOW_UP_ID)
        self.assertEqual(
            _body(message),
            "To Acme Data,\n"
            "\n"
            "Thank you for your answer to my data protection request. This request does not"
            " require a form, and I will not send an identity document.\n"
            "\n"
            "Please do not write to the email addresses listed in my request; they are there"
            " only so that you can find my data.\n"
            "\n" + GDPR_REBUTTAL + "\n"
            "Please complete the request and send your answer to the address this email"
            " comes from.\n"
            "\n"
            "Reference: [DBS-ABCDEFGHJK]. Please quote it in your reply.\n"
            "\n"
            "Kind regards,\n"
            "Erika Muster\n",
        )

    def test_the_rebuttal_names_no_address_but_points_to_the_request(self) -> None:
        """Only the approved letter names addresses; one confirmed later never reaches a broker."""
        body = _body(rebuttal_message(_letter(GDPR, CCPA), message_id=FOLLOW_UP_ID))
        self.assertNotIn(CONFIRMED, body)
        self.assertNotIn(FORMER, body)
        self.assertEqual(body.count("the email addresses listed in my request"), 1)

    def test_the_rebuttal_cites_the_law_of_the_letter(self) -> None:
        cases = {
            "gdpr": ((GDPR,), (GDPR_REBUTTAL,)),
            "ccpa": ((CCPA,), (CCPA_REBUTTAL,)),
            "gdpr and ccpa": ((GDPR, CCPA), (GDPR_REBUTTAL, CCPA_REBUTTAL)),
            "another law": ((_law("vcdpa"),), (GDPR_REBUTTAL,)),
        }
        for case, (laws, cited) in cases.items():
            with self.subTest(case=case):
                body = _body(rebuttal_message(_letter(*laws), message_id=FOLLOW_UP_ID))
                for paragraph in (GDPR_REBUTTAL, CCPA_REBUTTAL):
                    self.assertEqual(paragraph in body, paragraph in cited)
                self.assertEqual(
                    body.count("Under "), sum(paragraph.count("Under ") for paragraph in cited)
                )


class FollowUpNeverContainsTest(unittest.TestCase):
    """A follow-up carries no postal address, no birth date and no attachment."""

    def test_no_follow_up_carries_more_than_the_letter_did(self) -> None:
        letter = _letter(GDPR, CCPA)
        for render in (reminder_message, rebuttal_message, resend_message):
            with self.subTest(render=render.__name__):
                message = render(letter, message_id=FOLLOW_UP_ID)
                self.assertFalse(message.is_multipart())
                self.assertEqual(list(message.iter_attachments()), [])
                self.assertEqual(
                    sorted(message.keys()),
                    sorted(
                        [
                            "From",
                            "To",
                            "Subject",
                            "Message-ID",
                            "In-Reply-To",
                            "References",
                            "MIME-Version",
                            "Content-Type",
                            "Content-Transfer-Encoding",
                        ]
                    ),
                )
                text = _body(message) + "".join(str(value) for value in message.values())
                for stored in (PHONE, STREET, POSTAL_CODE, CITY, UNCONFIRMED):
                    self.assertNotIn(stored, text)
                self.assertNotIn("birth", text.lower())


class TemplateSentencesTest(unittest.TestCase):
    """U2 cuts these from a reply, so a quoted copy of the app's own mail classifies nothing."""

    @staticmethod
    def _rest(text: str) -> str:
        for sentence in TEMPLATE_SENTENCES:
            text = text.replace(sentence, "")
        return " ".join(text.split())

    def test_each_sentence_is_fixed_text_the_app_sends(self) -> None:
        letter = _letter(GDPR, CCPA)
        sent = "".join(
            _body(render(letter, message_id=FOLLOW_UP_ID))
            for render in (reminder_message, rebuttal_message, resend_message, redirect_message)
        )
        for sentence in TEMPLATE_SENTENCES:
            with self.subTest(sentence=sentence):
                if sentence in FORMER_SENTENCES:
                    self.assertNotIn(sentence, sent)
                else:
                    self.assertIn(sentence, sent)
                self.assertNotIn("{", sentence)
                self.assertNotIn("<", sentence)
                self.assertEqual(sentence, " ".join(sentence.split()))

    def test_cutting_the_sentences_leaves_only_the_variable_parts_of_a_follow_up(self) -> None:
        letter = _minimal(GDPR, CCPA)
        tail = f"Reference: [DBS-{REFERENCE}]. Kind regards, Erika Muster"
        self.assertEqual(
            self._rest(_body(reminder_message(letter, message_id=FOLLOW_UP_ID))),
            f"To Acme Data, {tail}",
        )
        self.assertEqual(
            self._rest(_body(rebuttal_message(letter, message_id=FOLLOW_UP_ID))),
            f"To Acme Data, {tail}",
        )

    def test_cutting_the_sentences_leaves_no_request_wording_of_a_ccpa_letter(self) -> None:
        body = _body(letter_message(_minimal(CCPA)))
        self.assertEqual(
            self._rest(body),
            f"To Acme Data, My name is Erika Muster. - {CONFIRMED}"
            " Request under the California Consumer Privacy Act (CCPA)"
            " Please respond within 45 days of receiving this request."
            f" Reference: [DBS-{REFERENCE}]. Kind regards, Erika Muster",
        )

    def test_the_gdpr_access_request_is_cut_but_upstreams_text_is_not(self) -> None:
        """Upstream's law text is data, not a constant, so U2 cannot take it from here."""
        rest = self._rest(_body(letter_message(_minimal(GDPR))))
        self.assertNotIn("Article 15", rest)
        self.assertNotIn("Article 17(1)(d)", rest)
        self.assertNotIn("Article 18(1)(d)", rest)
        self.assertIn(" ".join(GDPR.law.text.split()), rest)


if __name__ == "__main__":
    unittest.main()
