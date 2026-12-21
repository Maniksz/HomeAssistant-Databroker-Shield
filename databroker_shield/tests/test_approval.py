"""Tests for approval: what the person's page shows, and the owner's approve, withdraw and requeue.

Against the synced fixture upstream, where every one of the 807 brokers that apply
in ``eu`` has a mail address, so a person in ``eu`` with a confirmed address has
807 sendable drafts, one letter each.
"""

import contextlib
import hashlib
import json
import shutil
import sqlite3
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from databroker_shield import approval, contacts, letters, people, store
from databroker_shield.approval import Approval, AttentionLetter, Requeued, Withdrawn
from databroker_shield.people import IdentityStatus, NotFound
from databroker_shield.requests import LetterState, derive_drafts
from databroker_shield.sending import Hold, Pause, PauseReason
from databroker_shield.settings import Secret, SmtpSecurity, SmtpSettings
from databroker_shield.upstream import RecordKind
from tests.upstream_fixture import sync_fixture

NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
LATER = NOW + timedelta(hours=1)
WORK = "shield@mail.example.org"
SMTP = SmtpSettings(
    host="smtp.test",
    port=465,
    security=SmtpSecurity.IMPLICIT_TLS,
    user=WORK,
    password=Secret("Sentinel-Pw-71d2!"),
    address=WORK,
    daily_limit=100,
)
EU_BROKERS = 807
"""The brokers the fixture upstream applies in ``eu``: one GDPR draft each."""
FORM_ONLY = 25
"""Those without a mail address a letter can go to."""
SENDABLE = EU_BROKERS - FORM_ONLY


def _address(records, broker_key: str) -> str | None:
    address = contacts.resolve(records, broker_key, set())
    return None if isinstance(address, contacts.NoContact) else address


def _add_person(conn: sqlite3.Connection, owner: people.HaUser, name: str, email: str) -> int:
    """A person in ``eu`` with an unconfirmed address, and their drafts."""
    person_id = people.add_owned_person(conn, owner, name, people.parse_email(email), now=NOW)
    region = people.parse_region_code("eu")
    people.add_owned_region(conn, owner, person_id, region, now=NOW)
    derive_drafts(conn, now=NOW, person_id=person_id)
    return person_id


class ApprovalTestCase(unittest.TestCase):
    """A synced database where owner A has Erika and owner B has Max, both in ``eu``.

    Nobody's address is confirmed yet. Each test works on its own copy of one
    database built once.
    """

    A = people.parse_ha_user(["user-a"])
    B = people.parse_ha_user(["user-b"])

    @classmethod
    def setUpClass(cls) -> None:
        cls.template = tempfile.TemporaryDirectory()
        path = Path(cls.template.name) / "template.sqlite3"
        with contextlib.closing(store.connect(path)) as conn:
            sync_fixture(conn, now=NOW)
            cls.erika = _add_person(conn, cls.A, "Erika Muster", "erika@example.org")
            cls.max = _add_person(conn, cls.B, "Max Muster", "max@example.org")
        cls.template_path = path

    @classmethod
    def tearDownClass(cls) -> None:
        cls.template.cleanup()

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "test.sqlite3"
        shutil.copyfile(self.template_path, path)
        self.conn = store.connect(path)
        self.addCleanup(self.conn.close)
        self.a, self.b = self.A, self.B
        self.letters = 0

    def add_person(self, owner: people.HaUser, name: str, email: str) -> int:
        return _add_person(self.conn, owner, name, email)

    def confirm(self, person_id: int, address: str | None = None) -> None:
        """Confirm the person's address, adding it first when it is new."""
        if address is not None:
            people.add_owned_identity(
                self.conn,
                self.owner_of(person_id),
                person_id,
                people.parse_email(address),
                IdentityStatus.CURRENT,
                now=NOW,
            )
        self.conn.execute(
            "UPDATE identity SET verified_at = ? WHERE person_id = ? AND verified_at IS NULL",
            (store.utc_iso(NOW), person_id),
        )

    def owner_of(self, person_id: int) -> people.HaUser:
        return self.a if person_id == self.erika else self.b

    def review(self, person_id: int | None = None, *, now=NOW, smtp=SMTP) -> approval.Review:
        person_id = self.erika if person_id is None else person_id
        return approval.review_owned(
            self.conn, self.owner_of(person_id), person_id, now=now, smtp=smtp
        )

    def approve(self, digest: str | None = None, *, now=NOW) -> Approval:
        digest = self.review(now=now).digest if digest is None else digest
        return approval.approve_owned(
            self.conn, self.a, self.erika, digest, now=now, work_mailbox=WORK
        )

    def statuses(self, person_id: int | None = None) -> dict[str, int]:
        rows = self.conn.execute(
            "SELECT status, count(*) FROM request WHERE person_id = ? GROUP BY status",
            (self.erika if person_id is None else person_id,),
        )
        return dict(rows.fetchall())

    def requests(self) -> list[tuple]:
        return self.conn.execute(
            "SELECT * FROM request WHERE person_id = ? ORDER BY id", (self.erika,)
        ).fetchall()

    def request_ids(self, broker_key: str) -> list[int]:
        rows = self.conn.execute(
            "SELECT id FROM request WHERE person_id = ? AND broker_key = ?",
            (self.erika, broker_key),
        )
        return [request_id for (request_id,) in rows]

    def brokers(self, count: int) -> list[str]:
        """The first ``count`` broker keys of Erika's requests that have a mail address."""
        records = store.load_current(self.conn)
        rows = self.conn.execute(
            "SELECT DISTINCT broker_key FROM request WHERE person_id = ? ORDER BY broker_key",
            (self.erika,),
        )
        keys = [key for (key,) in rows if _address(records, key) is not None]
        return keys[:count]

    def letter(
        self,
        broker_key: str,
        state: LetterState,
        *,
        age=timedelta(days=1),
        link: bool = True,
        person_id: int | None = None,
    ) -> int:
        """A letter to the broker, ``age`` before NOW; linking moves its approved requests to it."""
        person_id = self.erika if person_id is None else person_id
        self.letters += 1
        created_at = store.utc_iso(NOW - age)
        letter_id = self.conn.execute(
            "INSERT INTO letter (person_id, broker_key, recipient, sender, laws, reference,"
            " message_id, state, smtp_code, created_at, sent_at)"
            " VALUES (?, ?, 'privacy@broker.example', ?, '[\"gdpr\"]', ?, ?, ?, ?, ?, ?)",
            (
                person_id,
                broker_key,
                WORK,
                f"REF{self.letters:07d}",
                f"<{self.letters}@mail.example.org>",
                state.value,
                "550" if state is LetterState.REFUSED else None,
                created_at,
                created_at if state is LetterState.SENT else None,
            ),
        ).lastrowid
        if link:
            status = "sent" if state is LetterState.SENT else "approved"
            self.conn.execute(
                "UPDATE request SET status = ?, letter_id = ? WHERE person_id = ?"
                " AND broker_key = ? AND status = 'approved'",
                (status, letter_id, person_id, broker_key),
            )
        return letter_id

    def set_broker_field(self, broker_key: str, field: str, value: object) -> None:
        self.conn.execute(
            "UPDATE upstream_record SET fields = json_set(fields, ?, json(?))"
            " WHERE kind = 'broker' AND key = ?",
            (f"$.{field}", json.dumps(value), broker_key),
        )

    def stamps(self, request_id: int) -> tuple:
        return self.conn.execute(
            "SELECT approved_at, approved_recipient, approved_text_sha, approved_broker_sha"
            " FROM request WHERE id = ?",
            (request_id,),
        ).fetchone()

    def expected_stamps(self, request_id: int, at: datetime = NOW) -> tuple:
        """What approval stores for the request: the address, and the hashes the page shows."""
        broker_key, law = self.conn.execute(
            "SELECT broker_key, law FROM request WHERE id = ?", (request_id,)
        ).fetchone()
        records = store.load_current(self.conn)
        person = people.find_person(self.conn, self.erika)
        address = contacts.resolve(records, broker_key, set())
        part = letters.law_part(records, law)
        return (
            store.utc_iso(at),
            address,
            letters.text_sha(letters.data_subject(person), part),
            letters.broker_sha(contacts.recipient(records, broker_key, address)),
        )


class ReviewTest(ApprovalTestCase):
    def test_a_confirmed_person_sees_the_gdpr_letter_every_broker_and_the_estimate(self) -> None:
        """Covers AE3, R9: the letter as a broker gets it, and nothing handed to the sender."""
        self.confirm(self.erika)

        review = self.review()

        self.assertEqual((review.drafts, review.approved, review.sent), (EU_BROKERS, 0, 0))
        (law,) = review.laws
        self.assertEqual((law.key, law.sendable), ("gdpr", SENDABLE))
        self.assertIn("My name is Erika Muster.", law.preview)
        self.assertIn("- erika@example.org\n", law.preview)
        self.assertNotIn(letters.PLACEHOLDER_ADDRESSES, law.preview)
        self.assertEqual(len(law.brokers), EU_BROKERS)
        records = store.load_current(self.conn)
        for row in law.brokers:
            self.assertEqual(row.recipient, _address(records, row.key))
        names = [row.name.casefold() for row in law.brokers]
        self.assertEqual(names, sorted(names))
        self.assertEqual(dict(review.holds), {Hold.NO_MAIL_CONTACT: FORM_ONLY})
        self.assertEqual((review.letters, review.days, review.approvable), (SENDABLE, 9, True))
        for table in ("letter", "send_log", "email_code"):
            self.assertEqual(self.conn.execute(f"SELECT count(*) FROM {table}").fetchone(), (0,))

    def test_a_person_without_a_confirmed_address_sees_the_placeholder_and_the_reason(
        self,
    ) -> None:
        review = self.review()

        (law,) = review.laws
        self.assertIn(letters.PLACEHOLDER_ADDRESSES, law.preview)
        self.assertNotIn("erika@example.org", law.preview)
        self.assertEqual(law.sendable, 0)
        self.assertEqual(dict(review.holds), {Hold.NO_CONFIRMED_ADDRESS: EU_BROKERS})
        self.assertFalse(review.approvable)

    def test_without_smtp_settings_the_letter_shows_and_nothing_can_be_approved(self) -> None:
        """Covers R21."""
        self.confirm(self.erika)

        review = self.review(smtp=None)

        (law,) = review.laws
        self.assertEqual(len(law.brokers), EU_BROKERS)
        self.assertIn("erika@example.org", law.preview)
        self.assertEqual((review.approvable, review.days), (False, None))

    def test_a_person_without_drafts_shows_no_letter(self) -> None:
        people.remove_owned_region(self.conn, self.a, self.erika, people.parse_region_code("eu"))
        derive_drafts(self.conn, now=NOW, person_id=self.erika)

        review = self.review()

        self.assertEqual((review.laws, review.drafts, review.approvable), ((), 0, False))

    def test_a_broker_without_a_usable_address_is_listed_without_one(self) -> None:
        self.confirm(self.erika)
        (broker,) = self.brokers(1)
        self.set_broker_field(broker, "email", None)

        review = self.review()

        (law,) = review.laws
        (row,) = [row for row in law.brokers if row.key == broker]
        self.assertIsNone(row.recipient)
        self.assertEqual(dict(review.holds), {Hold.NO_MAIL_CONTACT: FORM_ONLY + 1})
        self.assertEqual((law.sendable, review.letters), (SENDABLE - 1, SENDABLE - 1))

    def test_a_name_a_letter_cannot_use_holds_every_draft_until_renamed(self) -> None:
        """Covers AE10: a person stored before 0.6.0 keeps the name until renamed."""
        self.confirm(self.erika)
        self.conn.execute(
            "UPDATE person SET display_name = 'Erika (alt)' WHERE id = ?", (self.erika,)
        )
        before = self.requests()

        held = self.review()
        people.rename_owned_person(self.conn, self.a, self.erika, "Erika Muster")
        derive_drafts(self.conn, now=NOW, person_id=self.erika)
        renamed = self.review()

        self.assertEqual(dict(held.holds), {Hold.NAME_NOT_USABLE: EU_BROKERS})
        self.assertFalse(held.approvable)
        self.assertIn("My name is Erika (alt).", held.laws[0].preview)
        self.assertIn("My name is Erika Muster.", renamed.laws[0].preview)
        self.assertTrue(renamed.approvable)
        self.assertEqual(self.requests(), before)

    def test_letters_that_need_attention_are_listed_while_they_hold_requests(self) -> None:
        self.confirm(self.erika)
        self.approve()
        unknown, refused, sent, alone = self.brokers(4)
        unknown_id = self.letter(unknown, LetterState.UNKNOWN, age=timedelta(days=2))
        refused_id = self.letter(refused, LetterState.REFUSED, age=timedelta(days=1))
        self.letter(sent, LetterState.SENT)
        self.letter(alone, LetterState.UNKNOWN, link=False)
        records = store.load_current(self.conn)

        review = self.review()

        def name(key: str) -> str:
            return records[(RecordKind.BROKER, key)].fields["name"]

        self.assertEqual(
            review.attention,
            (
                AttentionLetter(
                    id=unknown_id,
                    broker=name(unknown),
                    state=LetterState.UNKNOWN,
                    created_at=NOW - timedelta(days=2),
                ),
                AttentionLetter(
                    id=refused_id,
                    broker=name(refused),
                    state=LetterState.REFUSED,
                    created_at=NOW - timedelta(days=1),
                ),
            ),
        )
        self.assertEqual((review.approved, review.sent, review.sent_letters), (SENDABLE - 1, 1, 1))


class ApproveTest(ApprovalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.confirm(self.erika)

    def test_approving_approves_exactly_the_sendable_drafts_with_their_stamps(self) -> None:
        """Covers R8, R10: a draft with a reason stays a draft."""
        held, *_ = self.brokers(1)
        self.letter(held, LetterState.SENT, age=timedelta(days=10), link=False)

        outcome = self.approve()

        self.assertIs(outcome, Approval.APPROVED)
        self.assertEqual(self.statuses(), {"approved": SENDABLE - 1, "draft": FORM_ONLY + 1})
        (draft,) = self.request_ids(held)
        self.assertEqual(self.stamps(draft), (None, None, None, None))
        (approved,) = self.request_ids(self.brokers(2)[1])
        self.assertEqual(self.stamps(approved), self.expected_stamps(approved))
        self.assertEqual(self.statuses(self.max), {"draft": EU_BROKERS})

    def test_a_second_approval_changes_nothing(self) -> None:
        self.approve()
        before = self.requests()

        outcome = self.approve(now=LATER)

        self.assertIs(outcome, Approval.UNCHANGED)
        self.assertEqual(self.requests(), before)

    def test_an_upstream_address_changed_after_the_page_approves_nothing(self) -> None:
        digest = self.review().digest
        broker, *_ = self.brokers(1)
        self.set_broker_field(broker, "email", "new-privacy@example.org")

        outcome = self.approve(digest)

        self.assertIs(outcome, Approval.CHANGED)
        self.assertEqual(self.statuses(), {"draft": EU_BROKERS})

    def test_an_address_confirmed_after_the_page_approves_nothing(self) -> None:
        digest = self.review().digest
        self.confirm(self.erika, "erika.neu@example.org")

        self.assertIs(self.approve(digest), Approval.CHANGED)
        self.assertEqual(self.statuses(), {"draft": EU_BROKERS})

    def test_a_broker_name_or_subject_changed_after_the_page_approves_nothing(self) -> None:
        for field, value in (("name", "Renamed Data"), ("request_subject", "Privacy request")):
            with self.subTest(field):
                digest = self.review().digest
                self.set_broker_field(self.brokers(1)[0], field, value)

                self.assertIs(self.approve(digest), Approval.CHANGED)
                self.assertEqual(self.statuses(), {"draft": EU_BROKERS})

    def test_a_refused_approval_keeps_the_derivation_and_the_new_page_approves(self) -> None:
        """Covers AE9 at approval: a draft derived after the page waits for the next look."""
        (broker,) = self.brokers(1)
        self.conn.execute(
            "DELETE FROM request WHERE person_id = ? AND broker_key = ?", (self.erika, broker)
        )
        digest = self.review().digest

        refused = self.approve(digest)
        derived = self.statuses()
        again = self.approve(self.review().digest)

        self.assertIs(refused, Approval.CHANGED)
        self.assertEqual(derived, {"draft": EU_BROKERS})
        self.assertIs(again, Approval.APPROVED)
        self.assertEqual(self.statuses(), {"approved": SENDABLE, "draft": FORM_ONLY})

    def test_a_draft_derived_after_an_approval_waits_for_the_next_one(self) -> None:
        """Covers AE9 and R28."""
        self.approve()
        (broker,) = self.brokers(1)
        (request_id,) = self.request_ids(broker)
        self.conn.execute("DELETE FROM request WHERE id = ?", (request_id,))
        derive_drafts(self.conn, now=LATER, person_id=self.erika)

        review = self.review(now=LATER)

        self.assertEqual(self.statuses(), {"approved": SENDABLE - 1, "draft": FORM_ONLY + 1})
        self.assertEqual(
            (review.drafts, review.laws[0].sendable, review.approvable), (FORM_ONLY + 1, 1, True)
        )
        self.assertIs(self.approve(now=LATER), Approval.APPROVED)
        self.assertEqual(self.statuses(), {"approved": SENDABLE, "draft": FORM_ONLY})

    def test_one_approval_restamps_every_unclaimed_request_after_a_new_address(self) -> None:
        """Covers Q13: with 300 letters claimed, one click re-stamps the other 482 at once."""
        self.approve()
        claimed = self.brokers(300)
        for broker in claimed:
            self.letter(broker, LetterState.SENT)
        before = {rid: self.stamps(rid) for b in claimed for rid in self.request_ids(b)}
        self.confirm(self.erika, "erika.neu@example.org")

        review = self.review(now=LATER)
        outcome = self.approve(review.digest, now=LATER)

        self.assertTrue(review.approvable)
        self.assertEqual((review.drafts, review.laws[0].sendable), (FORM_ONLY, 0))
        self.assertIs(outcome, Approval.APPROVED)
        unclaimed = self.conn.execute(
            "SELECT id FROM request WHERE person_id = ? AND status = 'approved'", (self.erika,)
        ).fetchall()
        self.assertEqual(len(unclaimed), SENDABLE - 300)
        for (request_id,) in unclaimed:
            self.assertEqual(self.stamps(request_id), self.expected_stamps(request_id, LATER))
        self.assertEqual({rid: self.stamps(rid) for rid in before}, before)
        self.assertFalse(self.review(now=LATER).approvable)

    def test_a_rename_with_approved_requests_offers_approval_and_one_click_restamps(self) -> None:
        """Covers Q12, Q13: approved, unclaimed requests take the new name."""
        self.approve()
        self.assertFalse(self.review().approvable)

        people.rename_owned_person(self.conn, self.a, self.erika, "Erika Beispiel")
        offered = self.review(now=LATER)
        outcome = self.approve(offered.digest, now=LATER)

        self.assertTrue(offered.approvable)
        self.assertIs(outcome, Approval.APPROVED)
        for broker in self.brokers(3):
            (request_id,) = self.request_ids(broker)
            self.assertEqual(self.stamps(request_id), self.expected_stamps(request_id, LATER))

    def test_approving_an_unknown_letters_requests_again_is_held_by_the_interval(self) -> None:
        """Covers R11 and Q11: a withdrawn unknown letter still holds its broker."""
        self.approve()
        (broker,) = self.brokers(1)
        self.letter(broker, LetterState.UNKNOWN)
        approval.withdraw_owned(self.conn, self.a, self.erika)
        derive_drafts(self.conn, now=NOW, person_id=self.erika)

        review = self.review()
        self.approve(review.digest)

        self.assertEqual(dict(review.holds), {Hold.NO_MAIL_CONTACT: FORM_ONLY, Hold.INTERVAL: 1})
        self.assertEqual(review.attention, ())
        (request_id,) = self.request_ids(broker)
        self.assertEqual(self.stamps(request_id), (None, None, None, None))
        self.assertEqual(self.statuses(), {"approved": SENDABLE - 1, "draft": FORM_ONLY + 1})


class WithdrawTest(ApprovalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.confirm(self.erika)
        self.approve()

    def test_withdrawing_after_two_letters_returns_the_rest_to_draft(self) -> None:
        """Covers AE6 and R11."""
        first, second = self.brokers(2)
        for broker in (first, second):
            self.letter(broker, LetterState.SENT)

        withdrawn = approval.withdraw_owned(self.conn, self.a, self.erika)

        self.assertEqual(withdrawn, Withdrawn(returned=SENDABLE - 2, in_transit=False))
        self.assertEqual(self.statuses(), {"draft": EU_BROKERS - 2, "sent": 2})
        drafts = self.conn.execute(
            "SELECT DISTINCT approved_at, approved_recipient, approved_text_sha,"
            " approved_broker_sha, letter_id FROM request WHERE status = 'draft'"
        ).fetchall()
        self.assertEqual(drafts, [(None,) * 5])

    def test_a_letter_being_handed_over_keeps_its_requests_until_its_outcome(self) -> None:
        (broker,) = self.brokers(1)
        letter_id = self.letter(broker, LetterState.SENDING)

        withdrawn = approval.withdraw_owned(self.conn, self.a, self.erika)
        linked = self.conn.execute(
            "SELECT status, letter_id FROM request WHERE person_id = ? AND broker_key = ?",
            (self.erika, broker),
        ).fetchall()
        # What the sender records for a Sent outcome.
        self.conn.execute(
            "UPDATE letter SET state = 'sent', sent_at = created_at WHERE id = ?", (letter_id,)
        )
        self.conn.execute("UPDATE request SET status = 'sent' WHERE letter_id = ?", (letter_id,))

        self.assertEqual(withdrawn, Withdrawn(returned=SENDABLE - 1, in_transit=True))
        self.assertEqual(linked, [("approved", letter_id)])
        self.assertEqual(self.statuses(), {"draft": EU_BROKERS - 1, "sent": 1})

    def test_withdrawing_an_unknown_letters_requests_leaves_the_letter_counting(self) -> None:
        unknown, refused = self.brokers(2)
        unknown_id = self.letter(unknown, LetterState.UNKNOWN)
        self.letter(refused, LetterState.REFUSED)

        approval.withdraw_owned(self.conn, self.a, self.erika)

        self.assertEqual(self.statuses(), {"draft": EU_BROKERS})
        self.assertEqual(
            self.conn.execute(
                "SELECT id, state FROM letter WHERE id = ?", (unknown_id,)
            ).fetchall(),
            [(unknown_id, "unknown")],
        )
        self.assertEqual(self.review().attention, ())

    def test_withdrawing_nothing_approved_returns_nothing(self) -> None:
        approval.withdraw_owned(self.conn, self.a, self.erika)

        self.assertEqual(
            approval.withdraw_owned(self.conn, self.a, self.erika),
            Withdrawn(returned=0, in_transit=False),
        )


class RequeueTest(ApprovalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.confirm(self.erika)
        self.approve()

    def letter_state(self, letter_id: int) -> str:
        return self.conn.execute("SELECT state FROM letter WHERE id = ?", (letter_id,)).fetchone()[
            0
        ]

    def test_an_unknown_or_refused_letter_is_superseded_and_frees_its_requests(self) -> None:
        """Covers R11 and Q11: the requests stay approved, so the sender claims them again."""
        for state, broker in zip(
            (LetterState.UNKNOWN, LetterState.REFUSED), self.brokers(2), strict=True
        ):
            with self.subTest(state):
                letter_id = self.letter(broker, state)

                requeued = approval.requeue_owned(self.conn, self.a, self.erika, letter_id)

                self.assertIs(requeued, Requeued.QUEUED)
                self.assertEqual(self.letter_state(letter_id), "superseded")
                rows = self.conn.execute(
                    "SELECT status, letter_id FROM request WHERE person_id = ? AND broker_key = ?",
                    (self.erika, broker),
                ).fetchall()
                self.assertEqual(rows, [("approved", None)])
        self.assertEqual(self.review().attention, ())

    def test_a_letter_withdrawn_in_transit_returns_to_draft_and_needs_a_new_approval(
        self,
    ) -> None:
        """R8, R11: the requeue says what the claim check would do later."""
        (broker,) = self.brokers(1)
        letter_id = self.letter(broker, LetterState.SENDING)
        approval.withdraw_owned(self.conn, self.a, self.erika)
        # What the sender records for an Unknown outcome.
        self.conn.execute("UPDATE letter SET state = 'unknown' WHERE id = ?", (letter_id,))

        requeued = approval.requeue_owned(self.conn, self.a, self.erika, letter_id)

        self.assertIs(requeued, Requeued.NEEDS_APPROVAL)
        self.assertEqual(self.letter_state(letter_id), "superseded")
        self.assertEqual(self.statuses(), {"draft": EU_BROKERS})
        (request_id,) = self.request_ids(broker)
        self.assertEqual(self.stamps(request_id), (None, None, None, None))

    def test_a_sent_sending_superseded_or_withdrawn_letter_reads_like_a_missing_one(self) -> None:
        brokers = self.brokers(4)
        letters_ = {
            "sent": self.letter(brokers[0], LetterState.SENT),
            "sending": self.letter(brokers[1], LetterState.SENDING),
            "superseded": self.letter(brokers[2], LetterState.SUPERSEDED, link=False),
            "unknown without requests": self.letter(brokers[3], LetterState.UNKNOWN, link=False),
        }
        before = self.conn.execute("SELECT * FROM letter ORDER BY id").fetchall()
        requests_before = self.requests()
        for name, letter_id in letters_.items():
            with self.subTest(name), self.assertRaises(NotFound):
                approval.requeue_owned(self.conn, self.a, self.erika, letter_id)

        self.assertEqual(self.conn.execute("SELECT * FROM letter ORDER BY id").fetchall(), before)
        self.assertEqual(self.requests(), requests_before)


class PauseTest(ApprovalTestCase):
    def test_a_pause_shows_until_it_ends(self) -> None:
        until = NOW + timedelta(hours=2)
        self.conn.execute(
            "INSERT INTO send_pause (id, until, reason) VALUES (1, ?, 'rate_limited')",
            (store.utc_iso(until),),
        )

        self.assertEqual(
            approval.active_pause(self.conn, NOW),
            Pause(until=until, reason=PauseReason.RATE_LIMITED),
        )
        self.assertIsNone(approval.active_pause(self.conn, until))

    def test_no_pause_row_is_no_pause(self) -> None:
        self.assertIsNone(approval.active_pause(self.conn, NOW))


PAST_INTERVAL = timedelta(days=183)
"""A letter this old no longer holds its broker, so the next round is drafted (AE6)."""


class ContinueRoundsTest(ApprovalTestCase):
    """Covers R15, R16 and AE6: one approval carries into later rounds while the stamp holds."""

    def setUp(self) -> None:
        super().setUp()
        self.confirm(self.erika)
        self.approve()

    def next_round(self, broker_key: str, person_id: int | None = None) -> int:
        """Send the broker's open requests long ago and derive the next round; its draft's ID."""
        person_id = self.erika if person_id is None else person_id
        self.letter(broker_key, LetterState.SENT, age=PAST_INTERVAL, person_id=person_id)
        derive_drafts(self.conn, now=NOW, person_id=person_id)
        (request_id,) = [
            request_id
            for (request_id,) in self.conn.execute(
                "SELECT id FROM request WHERE person_id = ? AND broker_key = ?"
                " AND status = 'draft' AND round > 1",
                (person_id, broker_key),
            )
        ]
        return request_id

    def continue_rounds(self) -> int:
        return approval.continue_rounds(self.conn, NOW, WORK)

    def state(self, request_id: int) -> tuple[str, int, int]:
        return self.conn.execute(
            "SELECT status, round, continued FROM request WHERE id = ?", (request_id,)
        ).fetchone()

    def continuation(self, person_id: int) -> int:
        return self.conn.execute(
            "SELECT continue_approval FROM person WHERE id = ?", (person_id,)
        ).fetchone()[0]

    def test_an_equal_stamp_continues_the_round_and_the_sender_picks_it_up(self) -> None:
        """Covers AE6: round 2, 183 days after round 1, goes out without the owner."""
        (broker,) = self.brokers(1)
        draft = self.next_round(broker)

        continued = self.continue_rounds()

        self.assertEqual(continued, 1)
        self.assertEqual(self.state(draft), ("approved", 2, 1))
        self.assertEqual(self.stamps(draft), self.expected_stamps(draft))
        claimable = approval.recheck(self.conn, self.erika, now=NOW, work_mailbox=WORK)
        self.assertEqual([r.id for r in claimable.brokers[broker]], [draft])
        self.assertEqual(claimable.dropped, 0)
        owner_approved = self.conn.execute(
            "SELECT DISTINCT continued FROM request WHERE status = 'approved' AND round = 1"
        ).fetchall()
        self.assertEqual(owner_approved, [(0,)])

    def test_waiting_rounds_count_each_later_round_once(self) -> None:
        """R15: two brokers in round 2 are one waiting round, as the attention count has it."""
        for broker in self.brokers(2):
            self.next_round(broker)

        self.assertEqual(approval.waiting_rounds(self.conn, self.erika), 1)
        self.assertEqual(approval.waiting_rounds(self.conn, self.max), 0)

    def test_continuing_twice_changes_nothing(self) -> None:
        draft = self.next_round(self.brokers(1)[0])
        self.continue_rounds()
        before = self.requests()

        self.assertEqual(self.continue_rounds(), 0)
        self.assertEqual(self.requests(), before)
        self.assertEqual(self.state(draft), ("approved", 2, 1))

    def test_after_a_rename_the_round_waits_for_the_owner(self) -> None:
        """Covers AE6: the new name changes the letter text, so the stamp differs."""
        draft = self.next_round(self.brokers(1)[0])
        people.rename_owned_person(self.conn, self.a, self.erika, "Erika Beispiel")

        self.assertEqual(self.continue_rounds(), 0)
        self.assertEqual(self.state(draft), ("draft", 2, 0))
        self.assertEqual(self.stamps(draft), (None, None, None, None))

    def test_a_changed_upstream_recipient_leaves_the_draft_waiting(self) -> None:
        (broker,) = self.brokers(1)
        draft = self.next_round(broker)
        self.set_broker_field(broker, "email", "new-privacy@example.org")

        self.continue_rounds()

        self.assertEqual(self.state(draft), ("draft", 2, 0))

    def test_an_address_the_broker_named_waits_for_the_owner_then_is_stamped(self) -> None:
        """A learned address changes the recipient, so the next round needs the owner once."""
        (broker,) = self.brokers(1)
        draft = self.next_round(broker)
        self.conn.execute(
            "INSERT INTO broker_address VALUES (?, 'dsar@example.org', ?)",
            (broker, store.utc_iso(NOW)),
        )

        self.continue_rounds()
        self.assertEqual(self.state(draft), ("draft", 2, 0))
        self.approve()

        self.assertEqual(self.state(draft)[0], "approved")
        self.assertEqual(self.stamps(draft)[1], "dsar@example.org")

    def test_after_a_withdrawal_rounds_wait_and_after_the_next_approval_they_continue(
        self,
    ) -> None:
        """Covers R16."""
        first, second = self.brokers(2)
        self.letter(first, LetterState.SENT, age=PAST_INTERVAL)
        approval.withdraw_owned(self.conn, self.a, self.erika)
        derive_drafts(self.conn, now=NOW, person_id=self.erika)
        (waiting,) = self.request_ids(first)[1:]

        self.continue_rounds()

        self.assertEqual(self.continuation(self.erika), 0)
        self.assertEqual(self.state(waiting), ("draft", 2, 0))

        self.approve()
        self.assertEqual(self.continuation(self.erika), 1)
        self.assertEqual(self.state(waiting), ("approved", 2, 0))
        later = self.next_round(second)

        self.continue_rounds()

        self.assertEqual(self.state(later), ("approved", 2, 1))

    def test_a_withdrawal_returns_a_continued_request_to_a_plain_draft(self) -> None:
        draft = self.next_round(self.brokers(1)[0])
        self.continue_rounds()

        approval.withdraw_owned(self.conn, self.a, self.erika)

        self.assertEqual(self.state(draft), ("draft", 2, 0))

    def test_an_approval_whose_page_changed_does_not_switch_continuation_on(self) -> None:
        approval.withdraw_owned(self.conn, self.a, self.erika)
        digest = self.review().digest
        self.set_broker_field(self.brokers(1)[0], "email", "new-privacy@example.org")

        self.assertIs(self.approve(digest), Approval.CHANGED)
        self.assertEqual(self.continuation(self.erika), 0)

    def test_a_new_round_one_broker_always_waits(self) -> None:
        """Only ``approve_owned`` approves a round-1 draft."""
        new, sent = self.brokers(2)
        self.conn.execute(
            "DELETE FROM request WHERE person_id = ? AND broker_key = ?", (self.erika, new)
        )
        derive_drafts(self.conn, now=NOW, person_id=self.erika)
        draft = self.next_round(sent)

        self.continue_rounds()

        (fresh,) = self.request_ids(new)
        self.assertEqual(self.state(fresh), ("draft", 1, 0))
        self.assertEqual(self.state(draft), ("approved", 2, 1))

    def test_a_broker_whose_previous_letter_ended_undeliverable_gets_no_automatic_round(
        self,
    ) -> None:
        cases = dict(zip(("undeliverable", "no_result"), self.brokers(2), strict=True))
        drafts = {}
        for state, broker in cases.items():
            drafts[state] = self.next_round(broker)
            self.conn.execute(
                "INSERT INTO outcome (letter_id, state, deadline_at)"
                " SELECT letter_id, ?, ? FROM request WHERE id ="
                " (SELECT previous_id FROM request WHERE id = ?)",
                (state, store.utc_iso(NOW), drafts[state]),
            )

        self.continue_rounds()

        self.assertEqual(self.state(drafts["undeliverable"]), ("draft", 2, 0))
        self.assertEqual(self.state(drafts["no_result"]), ("approved", 2, 1))

    def test_a_broker_with_two_laws_continues_both_rounds_or_neither(self) -> None:
        """A letter never goes out with one law while the other law's round waits."""
        people.add_owned_region(
            self.conn, self.a, self.erika, people.parse_region_code("california"), now=NOW
        )
        derive_drafts(self.conn, now=NOW, person_id=self.erika)
        self.approve()
        (changed, kept, *_) = [
            key
            for (key,) in self.conn.execute(
                "SELECT broker_key FROM request WHERE person_id = ? AND status = 'approved'"
                " GROUP BY broker_key HAVING count(*) = 2 ORDER BY broker_key",
                (self.erika,),
            )
        ]
        for broker in (changed, kept):
            self.letter(broker, LetterState.SENT, age=PAST_INTERVAL)
        derive_drafts(self.conn, now=NOW, person_id=self.erika)
        drafts = {broker: self.request_ids(broker)[2:] for broker in (changed, kept)}
        self.assertEqual([len(ids) for ids in drafts.values()], [2, 2])
        # One law's text changed since round 1; the other's did not.
        self.conn.execute(
            "UPDATE request SET approved_text_sha = ? WHERE id ="
            " (SELECT previous_id FROM request WHERE id = ?)",
            ("f" * 64, drafts[changed][0]),
        )

        self.continue_rounds()

        self.assertEqual([self.state(d) for d in drafts[changed]], [("draft", 2, 0)] * 2)
        self.assertEqual([self.state(d) for d in drafts[kept]], [("approved", 2, 1)] * 2)

    def test_owner_a_approving_never_continues_a_person_of_owner_b(self) -> None:
        self.confirm(self.max)
        approval.approve_owned(
            self.conn, self.b, self.max, self.review(self.max).digest, now=NOW, work_mailbox=WORK
        )
        broker = self.brokers(1)[0]
        max_draft = self.next_round(broker, self.max)
        approval.withdraw_owned(self.conn, self.b, self.max)
        approval.withdraw_owned(self.conn, self.a, self.erika)

        self.approve()
        erika_draft = self.next_round(broker)
        self.continue_rounds()

        self.assertEqual(self.continuation(self.max), 0)
        self.assertEqual(self.state(max_draft), ("draft", 2, 0))
        self.assertEqual(self.state(erika_draft), ("approved", 2, 1))


class CrossOwnerTest(ApprovalTestCase):
    """Covers the isolation gate: every foreign ID answers like a missing one."""

    def test_b_reviews_approves_withdraws_and_requeues_nothing_of_a(self) -> None:
        self.confirm(self.erika)
        self.approve()
        (broker,) = self.brokers(1)
        letter_id = self.letter(broker, LetterState.UNKNOWN)
        cli = people.add_person(self.conn, "Cli Person", now=NOW)
        b = self.b
        digest = self.review().digest
        calls = {
            "review": lambda pid: approval.review_owned(self.conn, b, pid, now=NOW, smtp=SMTP),
            "approve": lambda pid: approval.approve_owned(
                self.conn, b, pid, digest, now=NOW, work_mailbox=WORK
            ),
            "withdraw": lambda pid: approval.withdraw_owned(self.conn, b, pid),
            "requeue": lambda pid: approval.requeue_owned(self.conn, b, pid, letter_id),
        }
        before = self.conn.execute("SELECT * FROM request ORDER BY id").fetchall()
        letters_before = self.conn.execute("SELECT * FROM letter ORDER BY id").fetchall()
        for person_id in (self.erika, cli, 999):
            for name, call in calls.items():
                with (
                    self.subTest(person=person_id, call=name),
                    self.assertRaises(NotFound) as raised,
                ):
                    call(person_id)
                self.assertEqual(str(raised.exception), "not found")
        with self.assertRaises(NotFound):
            approval.requeue_owned(self.conn, b, self.max, letter_id)

        self.assertEqual(self.conn.execute("SELECT * FROM request ORDER BY id").fetchall(), before)
        self.assertEqual(
            self.conn.execute("SELECT * FROM letter ORDER BY id").fetchall(), letters_before
        )

    def test_a_letter_of_another_person_of_the_same_owner_is_not_requeued_from_this_one(
        self,
    ) -> None:
        self.confirm(self.erika)
        self.approve()
        (broker,) = self.brokers(1)
        letter_id = self.letter(broker, LetterState.REFUSED)
        other = self.add_person(self.a, "Otto Normalverbraucher", "otto@example.org")

        with self.assertRaises(NotFound):
            approval.requeue_owned(self.conn, self.a, other, letter_id)

        self.assertEqual(
            self.conn.execute("SELECT state FROM letter WHERE id = ?", (letter_id,)).fetchone(),
            ("refused",),
        )


class DigestTest(unittest.TestCase):
    def test_the_digest_is_sha256_over_the_sorted_tuples_the_page_shows(self) -> None:
        """KTD10: broker key, recipient, broker-part hash, law and preview hash."""
        lines = [
            ("b", "b@example.org", "2" * 64, "gdpr", "3" * 64),
            ("a", None, None, "ccpa", "4" * 64),
        ]

        digest = approval.digest(lines)

        expected = json.dumps(
            [["a", "", "", "ccpa", "4" * 64], ["b", "b@example.org", "2" * 64, "gdpr", "3" * 64]],
            separators=(",", ":"),
        )
        self.assertEqual(digest, hashlib.sha256(expected.encode()).hexdigest())
        self.assertEqual(digest, approval.digest(list(reversed(lines))))


if __name__ == "__main__":
    unittest.main()
