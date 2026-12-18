"""Confirming a person's mail address with a mailed code (KTD8).

Codes are fixed here, through ``new_code``; the sender (U7) is not involved, so
the tests claim and record a code as the sender will.
"""

import hashlib
import hmac
import tempfile
import threading
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from databroker_shield import confirmation, evidence, people, store
from databroker_shield.confirmation import Code, Entry
from databroker_shield.ha_state import Notices, PersonScope
from databroker_shield.ha_store import pending_notices
from databroker_shield.matching import FolderRole, MatchKind
from databroker_shield.people import IdentityStatus
from databroker_shield.requests import CodeState

NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
KEY = b"c" * 32
CODE = "246810"
# Invented values only: no real mailbox belongs in the repository.
WORK_ADDRESS = "shield.worker@example.org"
ERIKA_ADDRESS = "erika@example.org"


class ConfirmationTestCase(unittest.TestCase):
    """Owner A has Erika with one current, unconfirmed address."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "test.sqlite3"
        self.conn = store.connect(self.path)
        self.addCleanup(self.conn.close)
        self.a = people.parse_ha_user(["owner-a"])
        self.b = people.parse_ha_user(["owner-b"])
        self.erika = people.add_owned_person(
            self.conn, self.a, "Erika Muster", people.parse_email(ERIKA_ADDRESS), now=NOW
        )
        self.address = self.identity(self.erika, ERIKA_ADDRESS)

    def identity(self, person_id: int, address: str) -> int:
        (identity_id,) = self.conn.execute(
            "SELECT id FROM identity WHERE person_id = ? AND normalized = ?",
            (person_id, address),
        ).fetchone()
        return identity_id

    def request(self, identity_id: int | None = None, *, owner=None, now: datetime = NOW) -> None:
        confirmation.request_code_owned(
            self.conn,
            owner or self.a,
            self.address if identity_id is None else identity_id,
            work_mailbox=WORK_ADDRESS,
            now=now,
        )

    def send(self, code: str = CODE, *, now: datetime = NOW) -> confirmation.CodeMail:
        """Claim the oldest queued code and record it as sent, as the sender will."""
        with store.transaction(self.conn):
            mail = confirmation.code_to_send(self.conn, now=now, new_code=lambda: Code(code))
            self.assertIsNotNone(mail)
            self.assertTrue(confirmation.record_code_sent(self.conn, mail, key=KEY, now=now))
        return mail

    def enter(
        self, code: str, identity_id: int | None = None, *, owner=None, now: datetime = NOW
    ) -> Entry:
        return confirmation.confirm_code_owned(
            self.conn,
            owner or self.a,
            self.address if identity_id is None else identity_id,
            Code(code),
            key=KEY,
            now=now,
        )

    def observe(self, mailbox: str, broker_key: str) -> None:
        seen = evidence.Observation(
            broker_key=broker_key,
            role=FolderRole.MAIN,
            sender_domain="a.example.org",
            kind=MatchKind.WEBSITE_DOMAIN,
            received=datetime(2026, 12, 1, tzinfo=UTC),
        )
        with store.transaction(self.conn):
            evidence.merge(self.conn, mailbox, [seen])

    def verified_at(self, identity_id: int | None = None) -> str | None:
        (verified_at,) = self.conn.execute(
            "SELECT verified_at FROM identity WHERE id = ?",
            (self.address if identity_id is None else identity_id,),
        ).fetchone()
        return verified_at

    def pending(self) -> tuple[Notices, ...]:
        return pending_notices(self.conn, mailbox_address=WORK_ADDRESS)

    def scope(self) -> PersonScope:
        (ha_key,) = self.conn.execute(
            "SELECT ha_key FROM person WHERE id = ?", (self.erika,)
        ).fetchone()
        return PersonScope(ha_key=ha_key, name="Erika Muster")


class BaselineTest(ConfirmationTestCase):
    """Covers AE1, R6: confirming announces no evidence stored before it (RR3)."""

    def test_confirming_announces_no_evidence_stored_before_confirmation(self) -> None:
        self.observe(ERIKA_ADDRESS, "ca-1000")
        self.observe(ERIKA_ADDRESS, "ca-1001")

        self.request()
        self.send()
        self.assertIs(self.enter(CODE), Entry.CONFIRMED)

        self.assertEqual(self.verified_at(), NOW.isoformat())
        self.assertEqual(self.pending(), ())

    def test_evidence_for_a_new_broker_after_confirmation_is_announced_once(self) -> None:
        self.observe(ERIKA_ADDRESS, "ca-1000")
        self.request()
        self.send()
        self.enter(CODE)

        self.observe(ERIKA_ADDRESS, "ca-1002")

        self.assertEqual(self.pending(), (Notices(scope=self.scope(), broker_keys=("ca-1002",)),))


class RequestTest(ConfirmationTestCase):
    """Covers R1, R3: asking for a code queues it; the sender claims and records it."""

    def code_rows(self) -> list[tuple]:
        return self.conn.execute(
            "SELECT identity_id, state, mac, expires_at, attempts_left, created_at"
            " FROM email_code ORDER BY identity_id"
        ).fetchall()

    def test_asking_for_a_code_queues_one_row_without_a_code(self) -> None:
        self.request()

        self.assertEqual(
            self.code_rows(), [(self.address, "queued", None, None, 5, NOW.isoformat())]
        )
        self.assertEqual(self.conn.execute("SELECT count(*) FROM send_log").fetchone(), (0,))

    def test_claiming_logs_the_owner_and_the_address_hash_and_keeps_the_row_queued(self) -> None:
        self.request()
        later = NOW + timedelta(minutes=1)
        with store.transaction(self.conn):
            mail = confirmation.code_to_send(self.conn, now=later, new_code=lambda: Code(CODE))

        self.assertEqual(
            (mail.identity_id, mail.recipient, mail.code, mail.queued_at),
            (self.address, ERIKA_ADDRESS, Code(CODE), NOW.isoformat()),
        )
        self.assertEqual(
            self.conn.execute(
                "SELECT id, kind, sent_at, owner_user_id, address_sha FROM send_log"
            ).fetchall(),
            [
                (
                    mail.log_id,
                    "code",
                    later.isoformat(),
                    "owner-a",
                    confirmation.address_sha(ERIKA_ADDRESS),
                )
            ],
        )
        self.assertEqual(self.code_rows()[0][1], "queued")
        self.assertNotIn(CODE, repr(mail))

    def test_the_oldest_queued_code_goes_first_and_nothing_queued_claims_nothing(self) -> None:
        later = self.add_email("erika.alt@example.org")
        self.request(later, now=NOW + timedelta(minutes=1))
        self.request(now=NOW + timedelta(minutes=2))

        self.assertEqual(self.send(now=NOW + timedelta(minutes=3)).identity_id, later)
        self.assertEqual(self.send(now=NOW + timedelta(minutes=4)).identity_id, self.address)
        with store.transaction(self.conn):
            self.assertIsNone(confirmation.code_to_send(self.conn, now=NOW))

    def test_recording_stores_only_the_mac_and_the_expiry(self) -> None:
        self.request()
        self.send(now=NOW + timedelta(minutes=1))

        ((_, state, mac, expires_at, attempts, _),) = self.code_rows()
        self.assertEqual((state, attempts), ("sent", 5))
        self.assertEqual(expires_at, (NOW + timedelta(hours=24, minutes=1)).isoformat())
        message = f"{self.address}:{CODE}".encode()
        self.assertEqual(mac, hmac.new(KEY, message, hashlib.sha256).hexdigest())

    def test_recording_a_code_whose_row_was_replaced_changes_nothing(self) -> None:
        self.request()
        with store.transaction(self.conn):
            mail = confirmation.code_to_send(self.conn, now=NOW, new_code=lambda: Code(CODE))
        self.request(now=NOW + timedelta(minutes=10))

        with store.transaction(self.conn):
            recorded = confirmation.record_code_sent(self.conn, mail, key=KEY, now=NOW)

        self.assertFalse(recorded)
        self.assertEqual(self.code_rows()[0][1:4], ("queued", None, None))

    def test_a_second_request_within_ten_minutes_is_refused_and_one_after_replaces_the_row(
        self,
    ) -> None:
        self.request()
        self.send()

        with self.assertRaises(confirmation.CodeRefused) as refused:
            self.request(now=NOW + timedelta(minutes=10, seconds=-1))
        self.assertIs(refused.exception.reason, confirmation.Refusal.TOO_SOON)
        self.assertEqual(str(refused.exception), "no code queued: too_soon")

        again = NOW + timedelta(minutes=10)
        self.request(now=again)
        self.assertEqual(
            self.code_rows(), [(self.address, "queued", None, None, 5, again.isoformat())]
        )

    def test_former_confirmed_foreign_and_non_email_identities_answer_like_missing_ones(
        self,
    ) -> None:
        former = self.add_email("old@example.org", IdentityStatus.FORMER)
        confirmed = self.add_email("sure@example.org")
        self.conn.execute(
            "UPDATE identity SET verified_at = ? WHERE id = ?", (NOW.isoformat(), confirmed)
        )
        people.add_owned_identity(
            self.conn,
            self.a,
            self.erika,
            people.parse_phone("+49 30 1234567"),
            IdentityStatus.CURRENT,
            now=NOW,
        )
        (phone,) = self.conn.execute("SELECT id FROM identity WHERE kind = 'phone'").fetchone()
        cases = {
            "former": (former, self.a),
            "confirmed": (confirmed, self.a),
            "phone": (phone, self.a),
            "foreign": (self.address, self.b),
            "missing": (999999, self.a),
        }
        for name, (identity_id, owner) in cases.items():
            with self.subTest(name), self.assertRaises(people.NotFound):
                self.request(identity_id, owner=owner)
        self.assertEqual(self.code_rows(), [])

    def add_email(self, address: str, status: IdentityStatus = IdentityStatus.CURRENT) -> int:
        email = people.parse_email(address)
        people.add_owned_identity(self.conn, self.a, self.erika, email, status, now=NOW)
        return self.identity(self.erika, address)


class WorkMailboxTest(ConfirmationTestCase):
    """Covers AE2, R5: the work mailbox can never be confirmed, in any spelling that reaches it."""

    # An underscore cannot occur in a Gmail address, so this is nobody's real mailbox.
    GMAIL_WORK = "invented_shield@gmail.com"

    def test_spellings_that_deliver_to_the_work_mailbox_are_refused_before_anything_is_queued(
        self,
    ) -> None:
        cases = {
            "same": (WORK_ADDRESS, WORK_ADDRESS),
            "gmail": (self.GMAIL_WORK, self.GMAIL_WORK),
            "dotted": ("in.vented_shi.eld@gmail.com", self.GMAIL_WORK),
            "tag": ("invented_shield+codes@gmail.com", self.GMAIL_WORK),
            "googlemail": ("invented_shield@googlemail.com", self.GMAIL_WORK),
            "work googlemail": (self.GMAIL_WORK, "in.vented_shield+x@googlemail.com"),
        }
        for name, (address, work) in cases.items():
            with self.subTest(name):
                email = people.parse_email(address)
                people.add_owned_identity(
                    self.conn, self.a, self.erika, email, IdentityStatus.CURRENT, now=NOW
                )
                with self.assertRaises(confirmation.CodeRefused) as refused:
                    confirmation.request_code_owned(
                        self.conn,
                        self.a,
                        self.identity(self.erika, email.address),
                        work_mailbox=work,
                        now=NOW,
                    )
                self.assertIs(refused.exception.reason, confirmation.Refusal.WORK_MAILBOX)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM email_code").fetchone(), (0,))

    def test_dots_and_tags_count_only_at_gmail(self) -> None:
        self.assertEqual(confirmation.canonical_address("a.b+c@googlemail.com"), "ab@gmail.com")
        self.assertEqual(confirmation.canonical_address("a.b+c@example.org"), "a.b+c@example.org")
        self.assertEqual(
            confirmation.canonical_address("a.b+c@mail.gmail.com"), "a.b+c@mail.gmail.com"
        )

    def test_a_dotted_spelling_of_a_work_mailbox_outside_gmail_is_another_address(self) -> None:
        email = people.parse_email("shieldworker@example.org")
        people.add_owned_identity(
            self.conn, self.a, self.erika, email, IdentityStatus.CURRENT, now=NOW
        )

        self.request(self.identity(self.erika, email.address))

        self.assertEqual(self.conn.execute("SELECT count(*) FROM email_code").fetchone(), (1,))


class LimitTest(ConfirmationTestCase):
    """Covers R3: 3 codes a day per address and per owner, counted when asked for."""

    ALT = "erika.alt@example.org"

    def add_email(self, address: str, *, owner=None, person_id: int | None = None) -> int:
        owner = owner or self.a
        person_id = self.erika if person_id is None else person_id
        email = people.parse_email(address)
        people.add_owned_identity(
            self.conn, owner, person_id, email, IdentityStatus.CURRENT, now=NOW
        )
        return self.identity(person_id, address)

    def send_three(self, identity_id: int) -> None:
        for minutes in (0, 10, 20):
            at = NOW + timedelta(minutes=minutes)
            self.request(identity_id, now=at)
            self.send(now=at)

    def refusal(self, identity_id: int, *, owner=None, now: datetime) -> confirmation.Refusal:
        with self.assertRaises(confirmation.CodeRefused) as refused:
            self.request(identity_id, owner=owner, now=now)
        return refused.exception.reason

    def test_deleting_and_adding_an_address_again_does_not_reset_its_limit(self) -> None:
        alt = self.add_email(self.ALT)
        self.send_three(alt)
        people.delete_owned_identity(self.conn, self.a, alt)
        alt = self.add_email(self.ALT)
        later = NOW + timedelta(hours=1)

        self.assertIs(self.refusal(alt, now=later), confirmation.Refusal.OWNER_LIMIT)
        self.assertIs(self.refusal(self.address, now=later), confirmation.Refusal.OWNER_LIMIT)
        bob = people.add_owned_person(
            self.conn, self.b, "Bob Beispiel", people.parse_email(self.ALT), now=NOW
        )
        self.assertIs(
            self.refusal(self.identity(bob, self.ALT), owner=self.b, now=later),
            confirmation.Refusal.ADDRESS_LIMIT,
        )

    def test_the_address_limit_counts_every_spelling_of_a_gmail_address(self) -> None:
        # Underscores cannot occur in Gmail addresses: nobody's real mailbox.
        alt = self.add_email("erika_x@gmail.com")
        self.send_three(alt)
        bob = people.add_owned_person(
            self.conn,
            self.b,
            "Bob Beispiel",
            people.parse_email("eri.ka_x+b@googlemail.com"),
            now=NOW,
        )
        bobs = self.identity(bob, "eri.ka_x+b@googlemail.com")

        self.assertIs(
            self.refusal(bobs, owner=self.b, now=NOW + timedelta(hours=1)),
            confirmation.Refusal.ADDRESS_LIMIT,
        )

    def test_the_limits_count_a_rolling_day(self) -> None:
        alt = self.add_email(self.ALT)
        self.send_three(alt)
        first_sent = NOW

        self.assertIs(
            self.refusal(alt, now=first_sent + timedelta(hours=24, seconds=-1)),
            confirmation.Refusal.OWNER_LIMIT,
        )
        self.request(alt, now=first_sent + timedelta(hours=24))

    def test_queued_codes_count_before_the_sender_runs(self) -> None:
        others = [self.add_email(f"erika.{n}@example.org") for n in range(3)]
        for identity_id in others[:2]:
            self.request(identity_id)
        self.request()

        self.assertIs(self.refusal(others[2], now=NOW), confirmation.Refusal.OWNER_LIMIT)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM email_code").fetchone(), (3,))

    def test_queued_codes_of_every_owner_count_for_the_address(self) -> None:
        self.request()
        self.send()
        bob = people.add_owned_person(
            self.conn, self.b, "Bob Beispiel", people.parse_email(ERIKA_ADDRESS), now=NOW
        )
        self.request(self.identity(bob, ERIKA_ADDRESS), owner=self.b)
        self.request(now=NOW + timedelta(minutes=10))
        bert = people.add_owned_person(
            self.conn, self.b, "Bert Beispiel", people.parse_email(ERIKA_ADDRESS), now=NOW
        )

        self.assertIs(
            self.refusal(self.identity(bert, ERIKA_ADDRESS), owner=self.b, now=NOW),
            confirmation.Refusal.ADDRESS_LIMIT,
        )

    def test_asking_again_for_a_queued_code_does_not_count_it_twice_for_its_address(
        self,
    ) -> None:
        for minutes in (0, 10):
            self.request(now=NOW + timedelta(minutes=minutes))
            self.send(now=NOW + timedelta(minutes=minutes))
        self.request(now=NOW + timedelta(minutes=20))

        self.request(now=NOW + timedelta(minutes=30))

        self.assertEqual(
            self.conn.execute("SELECT state, created_at FROM email_code").fetchall(),
            [("queued", (NOW + timedelta(minutes=30)).isoformat())],
        )

    def test_asking_again_for_a_queued_code_does_not_count_it_twice(self) -> None:
        others = [self.add_email(f"erika.{n}@example.org") for n in range(2)]
        for identity_id in others:
            self.request(identity_id)
        self.request()

        self.request(now=NOW + timedelta(minutes=10))

        self.assertEqual(self.conn.execute("SELECT count(*) FROM email_code").fetchone(), (3,))


class EntryTest(ConfirmationTestCase):
    """Covers AE1, R2, R3: a right code confirms once; wrong ones use up five attempts."""

    WRONG = "135791"

    def setUp(self) -> None:
        super().setUp()
        self.request()
        self.send()

    def attempts_left(self) -> int | None:
        row = self.conn.execute("SELECT attempts_left FROM email_code").fetchone()
        return None if row is None else row[0]

    def test_a_right_code_confirms_the_address_once(self) -> None:
        self.assertIs(self.enter(CODE), Entry.CONFIRMED)

        self.assertEqual(self.conn.execute("SELECT count(*) FROM email_code").fetchone(), (0,))
        with self.assertRaises(people.NotFound):
            self.enter(CODE)

    def test_five_wrong_codes_use_up_the_code(self) -> None:
        for left in (4, 3, 2, 1):
            self.assertIs(self.enter(self.WRONG), Entry.WRONG)
            self.assertEqual(self.attempts_left(), left)
        self.assertIs(self.enter(self.WRONG), Entry.WRONG)

        self.assertIsNone(self.attempts_left())
        self.assertIs(self.enter(CODE), Entry.NO_CODE)
        self.assertIsNone(self.verified_at())

    def test_ten_parallel_wrong_entries_use_up_at_most_five_attempts(self) -> None:
        barrier = threading.Barrier(10)
        entries: list[Entry] = []

        def enter() -> None:
            conn = store.connect(self.path)
            try:
                barrier.wait()
                entries.append(
                    confirmation.confirm_code_owned(
                        conn, self.a, self.address, Code(self.WRONG), key=KEY, now=NOW
                    )
                )
            finally:
                conn.close()

        threads = [threading.Thread(target=enter) for _ in range(10)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(sorted(entries), sorted([Entry.WRONG] * 5 + [Entry.NO_CODE] * 5))
        self.assertIs(self.enter(CODE), Entry.NO_CODE)

    def test_a_code_is_valid_for_24_hours_from_sending(self) -> None:
        self.assertIs(self.enter(CODE, now=NOW + timedelta(hours=24, seconds=-1)), Entry.CONFIRMED)

    def test_a_code_24_hours_after_sending_is_expired_and_gone(self) -> None:
        for late in (timedelta(hours=24), timedelta(hours=24, seconds=1)):
            with self.subTest(late):
                self.request(now=NOW + late)
                self.send(now=NOW)
                self.assertIs(self.enter(CODE, now=NOW + late), Entry.EXPIRED)
                self.assertIsNone(self.attempts_left())

    def test_a_queued_code_cannot_be_entered(self) -> None:
        self.request(now=NOW + timedelta(minutes=10))

        self.assertIs(self.enter(CODE), Entry.NO_CODE)
        self.assertEqual(self.attempts_left(), 5)

    def test_another_owner_entering_a_code_finds_nothing_and_uses_no_attempt(self) -> None:
        with self.assertRaises(people.NotFound):
            self.enter(CODE, owner=self.b)

        self.assertEqual(self.attempts_left(), 5)
        self.assertIsNone(self.verified_at())

    def test_another_process_key_refuses_the_right_code_as_after_a_restart(self) -> None:
        entry = confirmation.confirm_code_owned(
            self.conn, self.a, self.address, Code(CODE), key=b"r" * 32, now=NOW
        )

        self.assertIs(entry, Entry.WRONG)
        self.assertIsNone(self.verified_at())

    def test_a_code_is_six_ascii_digits(self) -> None:
        for text in ("12345", "1234567", "１２３４５６", "12345a", " 123456", "٣٣٣٣٣٣"):
            with self.subTest(text), self.assertRaises(ValueError):
                Code(text)
        self.assertNotIn("123456", repr(Code("123456")))

    def test_random_codes_are_six_digits_drawn_from_secrets(self) -> None:
        with mock.patch("secrets.randbelow", return_value=42) as randbelow:
            code = confirmation.random_code()

        self.assertEqual(code, Code("000042"))
        randbelow.assert_called_once_with(1_000_000)

    def test_a_malformed_code_names_the_rule_but_not_the_text(self) -> None:
        with self.assertRaises(ValueError) as raised:
            Code("98765x")

        self.assertEqual(str(raised.exception), "a confirmation code is six ASCII digits")


class LiveCodesTest(ConfirmationTestCase):
    """What the person's page shows per address: a code being sent, or one to enter."""

    def test_live_codes_show_queued_and_sent_codes_until_they_expire(self) -> None:
        email = people.parse_email("erika.alt@example.org")
        people.add_owned_identity(
            self.conn, self.a, self.erika, email, IdentityStatus.CURRENT, now=NOW
        )
        alt = self.identity(self.erika, email.address)
        self.request()
        self.send()
        self.request(alt)

        def live(owner, now: datetime) -> dict:
            return confirmation.live_codes(self.conn, owner, self.erika, now=now)

        self.assertEqual(live(self.a, NOW), {self.address: CodeState.SENT, alt: CodeState.QUEUED})
        self.assertEqual(live(self.a, NOW + timedelta(hours=24)), {alt: CodeState.QUEUED})
        self.assertEqual(live(self.b, NOW), {})


class FixedValuesTest(unittest.TestCase):
    def test_refusals_and_entries_have_fixed_values(self) -> None:
        self.assertEqual(
            [refusal.value for refusal in confirmation.Refusal],
            ["work_mailbox", "too_soon", "owner_limit", "address_limit"],
        )
        self.assertEqual(
            [entry.value for entry in Entry], ["confirmed", "wrong", "expired", "no_code"]
        )
        self.assertEqual(
            (
                confirmation.LIFETIME,
                confirmation.RESEND_AFTER,
                confirmation.ATTEMPTS,
                confirmation.LIMIT_A_DAY,
            ),
            (timedelta(hours=24), timedelta(minutes=10), 5, 3),
        )
