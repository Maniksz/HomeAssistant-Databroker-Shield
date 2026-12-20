"""Tests for the sender: codes and letters go out paced, under the budget, and never twice.

Every mail goes to a loopback fake SMTP server with implicit TLS and a throwaway
certificate. Upstream is the ``new`` fixture cut down to four registry brokers
that apply under both GDPR and CCPA; ``ca-1001`` has no mail address. Erika
lives in ``eu`` and ``california``, so each of the other three gets one letter
covering both laws.
"""

import base64
import contextlib
import email
import email.policy
import functools
import io
import json
import os
import random
import shutil
import sqlite3
import tempfile
import threading
import unittest
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from unittest import mock

from databroker_shield import (
    approval,
    confirmation,
    contacts,
    deadlines,
    followups,
    ha_state,
    ha_store,
    people,
    requests,
    sender,
    smtp_client,
    store,
)
from databroker_shield.confirmation import Code, Entry
from databroker_shield.people import IdentityStatus
from databroker_shield.sender import Sender, SenderThread
from databroker_shield.settings import Secret, SmtpSecurity, SmtpSettings
from databroker_shield.smtp_client import (
    ConnectFailed,
    LoginRefused,
    Quota,
    RateLimited,
    Refused,
    Sent,
    Spam,
    TlsFailed,
    Transient,
    Unknown,
)
from tests.smtp_fake import FakeSmtpServer, Script, Step, Tls, throwaway_certificate

UPSTREAM = Path(__file__).parent / "fixtures" / "upstream" / "new"
NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
LATER = timedelta(minutes=3)
"""Past the spacing and the random gap between two mails."""
WORK = "shield@mail.example.org"
PASSWORD = "Sentinel-Pw-3f8a!"
"""An invented app password: it may travel only in the fake's login exchange."""
TOKEN = "Sentinel-Token-5d02"
"""An invented SUPERVISOR_TOKEN: the sender never reads it."""
CODE = "482915"
CODE_KEY = b"k" * 32
ERIKA = "erika@example.org"
ERIKA_FORMER = "erika.old@example.org"
"""Confirmed and former: a letter names it."""
ERIKA_NEW = "erika.new@example.org"
"""Current and unconfirmed: no letter names it."""
MAX = "max@example.org"
BROKERS = ("ca-1000", "ca-1001", "ca-1002", "ca-1003")
GDPR_HEADING = "Request under the General Data Protection Regulation (GDPR)"
CCPA_HEADING = "Request under the California Consumer Privacy Act (CCPA)"
A = people.parse_ha_user(["user-a"])
B = people.parse_ha_user(["user-b"])


class Crash(BaseException):
    """The process dies in the middle of a pass."""


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, by: timedelta) -> datetime:
        self.now += by
        return self.now


def _sync_four_brokers(conn: sqlite3.Connection) -> None:
    brokers = json.loads((UPSTREAM / "brokers.json").read_bytes())
    brokers["brokers"] = {key: brokers["brokers"][key] for key in BROKERS}
    more = json.loads((UPSTREAM / "more_brokers.json").read_bytes())
    more |= {"brokers": [], "looked_at": {}, "found": {}, "same": {}, "left_out": {}}
    store.sync_upstream(
        conn,
        brokers_body=json.dumps(brokers).encode(),
        more_body=json.dumps(more).encode(),
        laws_body=(UPSTREAM / "laws.py").read_bytes(),
        source="dir:fixture",
        commit_sha=None,
        now=NOW,
    )


def _add_person(
    conn: sqlite3.Connection, owner: people.HaUser, name: str, address: str, regions: tuple
) -> int:
    """A person with a confirmed address in ``regions``, and their drafts."""
    person_id = people.add_owned_person(conn, owner, name, people.parse_email(address), now=NOW)
    for region in regions:
        people.add_owned_region(conn, owner, person_id, people.parse_region_code(region), now=NOW)
    conn.execute(
        "UPDATE identity SET verified_at = ? WHERE person_id = ?", (store.utc_iso(NOW), person_id)
    )
    requests.derive_drafts(conn, now=NOW, person_id=person_id)
    return person_id


def _add_identity(
    conn: sqlite3.Connection, person_id: int, address: str, status: IdentityStatus
) -> int:
    people.add_owned_identity(
        conn, A, person_id, people.parse_email(address), IdentityStatus.CURRENT, now=NOW
    )
    (identity_id,) = conn.execute(
        "SELECT id FROM identity WHERE normalized = ?", (address,)
    ).fetchone()
    if status is IdentityStatus.FORMER:
        people.set_owned_identity_status(conn, A, identity_id, status)
    return identity_id


class SenderTestCase(unittest.TestCase):
    """A synced database where owner A has Erika and owner B has Max, both confirmed.

    Nothing is approved yet. Each test works on its own copy of one database built
    once, and with its own fake server.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.folder = tempfile.TemporaryDirectory()
        folder = Path(cls.folder.name)
        cls.certificate = throwaway_certificate(folder)
        path = folder / "template.sqlite3"
        with contextlib.closing(store.connect(path)) as conn:
            _sync_four_brokers(conn)
            cls.erika = _add_person(conn, A, "Erika Muster", ERIKA, ("eu", "california"))
            former = _add_identity(conn, cls.erika, ERIKA_FORMER, IdentityStatus.FORMER)
            conn.execute(
                "UPDATE identity SET verified_at = ? WHERE id = ?", (store.utc_iso(NOW), former)
            )
            cls.erika_new = _add_identity(conn, cls.erika, ERIKA_NEW, IdentityStatus.CURRENT)
            cls.max = _add_person(conn, B, "Max Muster", MAX, ("eu",))
            records = store.load_current(conn)
            cls.addresses = {
                key: contacts.resolve(records, key, set())
                for key in ("ca-1000", "ca-1002", "ca-1003")
            }
            """Where the letters to the brokers with a mail address go, as upstream lists them."""
        cls.template = path

    @classmethod
    def tearDownClass(cls) -> None:
        cls.folder.cleanup()

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "test.sqlite3"
        shutil.copyfile(self.template, self.path)
        self.conn = store.connect(self.path)
        self.addCleanup(self.conn.close)
        self.addCleanup(self.assert_invariants)
        self.clock = Clock(NOW)
        self.server = FakeSmtpServer(
            Tls.IMPLICIT, user=WORK, password=PASSWORD, certificate=self.certificate
        ).start()
        self.addCleanup(self.server.stop)
        self.err = io.StringIO()
        self.woken: list[None] = []
        self.refused = threading.Event()
        self.random = random.Random(7)
        """Shared by every sender of a test, so no two letters share a reference."""

    def settings(self, *, limit: int = 100, password: str = PASSWORD) -> SmtpSettings:
        return SmtpSettings(
            host="127.0.0.1",
            port=self.server.port,
            security=SmtpSecurity.IMPLICIT_TLS,
            user=WORK,
            password=Secret(password),
            address=WORK,
            daily_limit=limit,
        )

    def real_send(self):
        return functools.partial(smtp_client.send, tls=self.certificate.trusting_context)

    def sender(
        self,
        *,
        limit: int = 100,
        password: str = PASSWORD,
        send=None,
        open_database=None,
        refused: threading.Event | None = None,
        err: io.StringIO | None = None,
    ) -> Sender:
        return Sender(
            self.settings(limit=limit, password=password),
            open_database=open_database or functools.partial(store.connect, self.path),
            send=send or self.real_send(),
            code_key=CODE_KEY,
            clock=self.clock,
            login_refused=self.refused if refused is None else refused,
            on_change=lambda: self.woken.append(None),
            err=self.err if err is None else err,
            randbytes=self.random.randbytes,
            new_code=lambda: Code(CODE),
        )

    def run_pass(self, sender_: Sender, *, after: timedelta = LATER) -> None:
        self.clock.advance(after)
        sender_.run_pass()

    def approve(self, person_id: int | None = None) -> None:
        person_id = self.erika if person_id is None else person_id
        owner = A if person_id == self.erika else B
        review = approval.review_owned(
            self.conn, owner, person_id, now=self.clock(), smtp=self.settings()
        )
        outcome = approval.approve_owned(
            self.conn, owner, person_id, review.digest, now=self.clock(), work_mailbox=WORK
        )
        self.assertIs(outcome, approval.Approval.APPROVED)

    def queue_code(self, identity_id: int | None = None) -> None:
        confirmation.request_code_owned(
            self.conn,
            A,
            self.erika_new if identity_id is None else identity_id,
            work_mailbox=WORK,
            now=self.clock(),
        )

    def mails(self) -> list[EmailMessage]:
        return [
            email.message_from_bytes(raw, policy=email.policy.default)
            for raw in self.server.messages
        ]

    def mailed_to(self) -> list[str]:
        return [mail["To"] for mail in self.mails()]

    def statuses(self, broker_key: str, person_id: int | None = None) -> dict[str, tuple]:
        """Law to status and letter ID of the person's requests to the broker."""
        rows = self.conn.execute(
            "SELECT law, status, letter_id FROM request WHERE person_id = ? AND broker_key = ?",
            (self.erika if person_id is None else person_id, broker_key),
        )
        return {law: (status, letter_id) for law, status, letter_id in rows}

    def letters(self) -> list[tuple]:
        return self.conn.execute(
            "SELECT broker_key, state, laws FROM letter ORDER BY id"
        ).fetchall()

    def count(self, table: str) -> int:
        (count,) = self.conn.execute(f"SELECT count(*) FROM {table}").fetchone()
        return count

    def assert_waits_from_its_creation(self) -> None:
        """An unknown letter waits for its deadline, counted from its creation (KTD6)."""
        [(created_at, state, deadline_at)] = self.conn.execute(
            "SELECT l.created_at, o.state, o.deadline_at FROM letter l"
            " JOIN outcome o ON o.letter_id = l.id"
        ).fetchall()
        # GDPR and CCPA: the 45 CCPA days end on Sunday 31 January, so Monday 1 February.
        expected = datetime.fromisoformat(created_at).replace(year=2027, month=2, day=1)
        self.assertEqual((state, deadline_at), ("waiting", store.utc_iso(expected)))

    def contacted(self) -> dict[str, str]:
        return dict(self.conn.execute("SELECT broker_key, first_sent_at FROM contacted_broker"))

    def assert_invariants(self) -> None:
        """No sent request whose letter is not sent, and no link across persons or brokers."""
        (unsent,) = self.conn.execute(
            "SELECT count(*) FROM request r LEFT JOIN letter l ON l.id = r.letter_id"
            " WHERE r.status = 'sent' AND (l.id IS NULL OR l.state <> 'sent')"
        ).fetchone()
        (crossed,) = self.conn.execute(
            "SELECT count(*) FROM request r JOIN letter l ON l.id = r.letter_id"
            " WHERE l.person_id <> r.person_id OR l.broker_key <> r.broker_key"
        ).fetchone()
        self.assertEqual((unsent, crossed), (0, 0))


class CodeTest(SenderTestCase):
    def test_a_queued_code_goes_before_an_older_approved_letter(self) -> None:
        self.approve()
        self.clock.advance(timedelta(minutes=1))
        self.queue_code()
        sending = self.sender()

        self.run_pass(sending)
        self.run_pass(sending)

        first, second = self.mails()
        self.assertEqual((first["To"], first["Subject"]), (ERIKA_NEW, "Dein Bestätigungscode"))
        self.assertEqual(second["To"], self.addresses["ca-1000"])
        self.assertEqual(self.woken, [None, None])

    def test_a_code_that_fails_before_data_stays_queued_and_goes_out_on_a_later_pass(self) -> None:
        self.queue_code()
        self.server.script = Script(replies={Step.MAIL: "451 4.3.0"})
        sending = self.sender()

        self.run_pass(sending)

        self.assertEqual(self.server.messages, [])
        self.assertEqual(self.count("send_log"), 0)
        self.assertEqual(
            self.conn.execute("SELECT state FROM email_code").fetchall(), [("queued",)]
        )
        self.server.script = Script()
        self.run_pass(sending)

        self.assertEqual(self.mailed_to(), [ERIKA_NEW])
        self.assertEqual(self.conn.execute("SELECT state FROM email_code").fetchall(), [("sent",)])
        self.assertEqual(self.conn.execute("SELECT kind FROM send_log").fetchall(), [("code",)])

    def test_a_code_refused_at_rcpt_leaves_no_code_row_and_one_log_row(self) -> None:
        self.queue_code()
        self.server.script = Script(replies={Step.RCPT: "550 5.1.1"})

        self.run_pass(self.sender())

        self.assertEqual(self.count("email_code"), 0)
        self.assertEqual(self.conn.execute("SELECT kind FROM send_log").fetchall(), [("code",)])

    def test_a_code_the_server_calls_spam_is_dropped_like_a_refused_one(self) -> None:
        self.queue_code()
        self.server.script = Script(replies={Step.CONTENT: "550 5.7.1"})

        self.run_pass(self.sender())

        self.assertEqual(self.count("email_code"), 0)
        self.assertEqual(self.conn.execute("SELECT kind FROM send_log").fetchall(), [("code",)])
        self.assertEqual(self.count("send_pause"), 1)

    def test_a_refused_code_asked_for_again_meanwhile_keeps_the_new_request(self) -> None:
        self.queue_code()

        def ask_again_then_refuse(settings, message, *, recipient):
            self.clock.advance(timedelta(minutes=11))
            self.queue_code()
            return Refused(code=550)

        self.run_pass(self.sender(send=ask_again_then_refuse))

        self.assertEqual(
            self.conn.execute("SELECT state, created_at FROM email_code").fetchall(),
            [("queued", store.utc_iso(self.clock()))],
        )

    def test_a_fixed_code_appears_in_its_mail_only_and_confirms_the_address(self) -> None:
        self.queue_code()

        self.run_pass(self.sender())

        [mail] = self.mails()
        self.assertIn(CODE, mail.get_content())
        self.assertNotIn(CODE, self.err.getvalue())
        rows = [
            self.conn.execute(f"SELECT * FROM {table}").fetchall()
            for table in ("letter", "email_code", "send_log")
        ]
        self.assertNotIn(CODE, repr(rows))
        snapshot = ha_store.read_snapshot(
            self.conn,
            mailbox_address=WORK,
            last_cycle=None,
            now=NOW,
            sending_configured=True,
            login_refused=False,
        )
        self.assertEqual(snapshot.sent_24h, 1)
        self.assertNotIn(CODE, repr(ha_state.desired_states(snapshot)))
        self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        for path in self.path.parent.glob("test.sqlite3*"):
            with self.subTest(path=path.name):
                self.assertNotIn(CODE.encode(), path.read_bytes())
        entry = confirmation.confirm_code_owned(
            self.conn, A, self.erika_new, Code(CODE), key=CODE_KEY, now=self.clock()
        )
        self.assertIs(entry, Entry.CONFIRMED)


class LetterTest(SenderTestCase):
    def test_requests_under_two_laws_make_one_letter_with_both_sections(self) -> None:
        """Covers AE4."""
        self.approve()
        claimed_at = self.clock.advance(LATER)

        self.sender().run_pass()

        [mail] = self.mails()
        [(reference, message_id, created_at)] = self.conn.execute(
            "SELECT reference, message_id, created_at FROM letter"
        ).fetchall()
        body = mail.get_content()
        self.assertEqual(mail["To"], self.addresses["ca-1000"])
        self.assertEqual(mail["From"], WORK)
        self.assertEqual(mail["Message-ID"], message_id)
        self.assertIsNotNone(mail["Date"])
        self.assertTrue(mail["Subject"].endswith(f"[DBS-{reference}]"))
        self.assertIn(f"[DBS-{reference}]", body)
        for text in (GDPR_HEADING, CCPA_HEADING, "Erika Muster", ERIKA, ERIKA_FORMER):
            self.assertIn(text, body)
        for text in (ERIKA_NEW, MAX, PASSWORD):
            self.assertNotIn(text, body)
        self.assertIn(f"mail from:<{WORK}>".encode(), self.server.log)
        self.assertEqual(self.letters(), [("ca-1000", "sent", '["ccpa","gdpr"]')])
        letter_id = self.statuses("ca-1000")["gdpr"][1]
        self.assertEqual(
            self.statuses("ca-1000"), {"gdpr": ("sent", letter_id), "ccpa": ("sent", letter_id)}
        )
        self.assertEqual(created_at, store.utc_iso(claimed_at))
        self.assertEqual(self.contacted(), {"ca-1000": store.utc_iso(claimed_at)})
        self.assertEqual(self.conn.execute("SELECT kind FROM send_log").fetchall(), [("letter",)])
        self.assertEqual(self.woken, [None])

    def test_a_later_round_names_the_earlier_letter_to_the_broker(self) -> None:
        self.approve()
        sending = self.sender()
        for _ in range(3):
            self.run_pass(sending)
        [(reference, sent_at)] = self.conn.execute(
            "SELECT reference, sent_at FROM letter WHERE broker_key = 'ca-1000'"
        ).fetchall()
        self.clock.advance(timedelta(days=184))
        requests.derive_drafts(self.conn, now=self.clock(), person_id=self.erika)
        self.approve()

        self.run_pass(sending)

        body = self.mails()[-1].get_content()
        self.assertEqual(self.mails()[-1]["To"], self.addresses["ca-1000"])
        earlier = datetime.fromisoformat(sent_at).date().isoformat()
        self.assertIn(
            f"This request follows my earlier request of {earlier}, reference DBS-{reference}.",
            body,
        )

    def test_no_mail_goes_out_while_a_database_transaction_is_open(self) -> None:
        self.approve()
        self.queue_code()
        locks: list[str] = []

        def take_write_lock() -> None:
            conn = sqlite3.connect(self.path, timeout=0, autocommit=True)
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("ROLLBACK")
                locks.append("free")
            except sqlite3.OperationalError as error:
                locks.append(str(error))
            finally:
                conn.close()

        self.server.script = Script(on_data=take_write_lock)
        sending = self.sender()

        self.run_pass(sending)
        self.run_pass(sending)

        self.assertEqual(locks, ["free", "free"])
        self.assertEqual(self.mailed_to(), [ERIKA_NEW, self.addresses["ca-1000"]])

    def test_with_a_limit_of_3_the_third_letter_waits_until_the_first_is_a_day_old(self) -> None:
        self.approve()
        sending = self.sender(limit=3)
        self.run_pass(sending)
        first = self.clock()
        self.run_pass(sending)
        self.run_pass(sending)

        self.assertEqual(len(self.server.messages), 2)
        self.clock.now = first + timedelta(hours=24) - timedelta(seconds=1)
        sending.run_pass()
        self.assertEqual(len(self.server.messages), 2)
        self.clock.now = first + timedelta(hours=24)
        sending.run_pass()

        self.assertEqual(
            self.mailed_to(), [self.addresses[key] for key in ("ca-1000", "ca-1002", "ca-1003")]
        )

    def test_two_passes_within_a_minute_send_at_most_one_mail(self) -> None:
        self.approve()
        sending = self.sender()

        self.run_pass(sending)
        self.run_pass(sending, after=timedelta(seconds=59))
        self.run_pass(self.sender(), after=timedelta(seconds=0))

        self.assertEqual(len(self.server.messages), 1)

    def test_quota_pauses_a_day_frees_the_requests_and_a_new_sender_stays_paused(self) -> None:
        """Covers AE5."""
        self.approve()
        self.server.script = Script(replies={Step.RCPT: "550 5.4.5"})
        at = self.clock.advance(LATER)

        self.sender().run_pass()

        until = at + timedelta(hours=24)
        self.assertEqual(self.count("letter"), 0)
        self.assertEqual(self.count("send_log"), 0)
        self.assertEqual(
            self.statuses("ca-1000"), {"gdpr": ("approved", None), "ccpa": ("approved", None)}
        )
        self.assertEqual(approval.active_pause(self.conn, at).until, until)
        self.assertIn(f"send: paused until {until.isoformat()} (quota)\n", self.err.getvalue())
        self.server.script = Script()
        restarted = io.StringIO()
        again = self.sender(err=restarted)
        self.run_pass(again, after=timedelta(hours=1))
        self.assertEqual(self.server.messages, [])
        self.assertEqual(restarted.getvalue(), f"send: paused until {until.isoformat()} (quota)\n")
        self.clock.now = until
        again.run_pass()

        self.assertEqual(self.mailed_to(), [self.addresses["ca-1000"]])
        self.assertTrue(restarted.getvalue().endswith("send: on, at most 100 mails a day\n"))

    def test_a_drop_after_data_leaves_the_letter_unknown_and_it_is_never_sent_again(self) -> None:
        """Covers AE5."""
        self.approve()
        self.server.script = Script(drop=Step.CONTENT)
        sending = self.sender()

        self.run_pass(sending)

        self.assertEqual(self.letters(), [("ca-1000", "unknown", '["ccpa","gdpr"]')])
        self.assertEqual(list(self.contacted()), ["ca-1000"])
        self.assertEqual(self.count("send_log"), 1)
        self.assert_waits_from_its_creation()
        self.server.script = Script()
        for _ in range(4):
            self.run_pass(sending)
        self.assertEqual(self.mailed_to(), [self.addresses["ca-1002"], self.addresses["ca-1003"]])
        review = approval.review_owned(self.conn, A, self.erika, now=self.clock(), smtp=None)
        self.assertEqual([letter.state for letter in review.attention], ["unknown"])

    def test_a_letter_refused_at_rcpt_waits_for_the_owner_and_counts_for_the_budget(
        self,
    ) -> None:
        self.approve()
        self.server.script = Script(replies={Step.RCPT: "550 5.1.1"})
        sending = self.sender()

        self.run_pass(sending)
        self.server.script = Script()
        self.run_pass(sending)

        [(smtp_code,)] = self.conn.execute(
            "SELECT smtp_code FROM letter WHERE state = 'refused'"
        ).fetchall()
        self.assertEqual(smtp_code, "550")
        self.assertEqual({status for status, _ in self.statuses("ca-1000").values()}, {"approved"})
        self.assertEqual(self.contacted().keys(), {"ca-1002"})
        self.assertEqual(self.mailed_to(), [self.addresses["ca-1002"]])
        self.assertEqual(self.count("send_log"), 2)
        self.assertNotIn("could not reach", self.err.getvalue())

    def test_a_letter_the_server_calls_spam_at_rcpt_is_refused_and_sending_pauses(self) -> None:
        self.assert_spam_refuses_the_letter(Step.RCPT)

    def test_a_letter_the_server_calls_spam_after_the_content_is_refused_too(self) -> None:
        self.assert_spam_refuses_the_letter(Step.CONTENT)

    def assert_spam_refuses_the_letter(self, step: Step) -> None:
        """A 5.7.1 about this mail stops this letter, not every letter after each pause."""
        self.approve()
        self.server.script = Script(replies={step: "550 5.7.1"})
        sending = self.sender()

        self.run_pass(sending)
        paused = self.conn.execute("SELECT reason FROM send_pause").fetchall()
        self.server.script = Script()
        self.run_pass(sending, after=timedelta(hours=25))

        self.assertEqual(paused, [("spam",)])
        self.assertEqual(
            self.conn.execute(
                "SELECT broker_key, smtp_code FROM letter WHERE state = 'refused'"
            ).fetchall(),
            [("ca-1000", "550")],
        )
        self.assertEqual({status for status, _ in self.statuses("ca-1000").values()}, {"approved"})
        self.assertEqual(self.mailed_to(), [self.addresses["ca-1002"]])
        self.assertEqual(self.contacted().keys(), {"ca-1002"})

    def test_an_unexpected_smtp_error_leaves_the_letter_unknown(self) -> None:
        self.approve()

        def send(settings, message, *, recipient):
            raise smtp_client.UnexpectedError("ValueError")

        self.run_pass(self.sender(send=send))

        self.assertEqual(self.letters(), [("ca-1000", "unknown", '["ccpa","gdpr"]')])
        self.assertIn("send: unexpected ValueError\n", self.err.getvalue())

    def test_any_error_while_handing_over_leaves_the_letter_unknown_and_sending_goes_on(
        self,
    ) -> None:
        self.approve()
        real = self.real_send()
        calls: list[str] = []

        def fail_once(settings, message, *, recipient):
            calls.append(recipient)
            if len(calls) == 1:
                raise RuntimeError(f"{PASSWORD} {recipient}")
            return real(settings, message, recipient=recipient)

        sending = self.sender(send=fail_once)
        for _ in range(3):
            self.run_pass(sending)

        self.assertEqual(
            [(key, state) for key, state, _ in self.letters()],
            [("ca-1000", "unknown"), ("ca-1002", "sent"), ("ca-1003", "sent")],
        )
        self.assertEqual(
            self.err.getvalue(),
            "send: on, at most 100 mails a day\nsend: unexpected RuntimeError\n",
        )

    def test_a_letter_left_sending_by_a_crash_is_unknown_after_the_start_time_recovery(
        self,
    ) -> None:
        self.approve()
        self.queue_code()

        def crash(settings, message, *, recipient):
            if recipient != ERIKA_NEW:
                raise Crash
            return Sent()

        sending = self.sender(send=crash)
        self.run_pass(sending)
        with self.assertRaises(Crash):
            self.run_pass(sending)
        self.assertEqual(self.letters(), [("ca-1000", "sending", '["ccpa","gdpr"]')])

        recovered = sender.recover(self.conn)

        self.assertEqual(recovered, 1)
        self.assertEqual(
            sender.recovered_line(recovered), "send: 1 letters left as unknown after a restart"
        )
        self.assertEqual(self.letters(), [("ca-1000", "unknown", '["ccpa","gdpr"]')])
        self.assertEqual(list(self.contacted()), ["ca-1000"])
        self.assertEqual(self.count("email_code"), 0)
        self.assert_waits_from_its_creation()
        for _ in range(3):
            self.run_pass(self.sender())
        self.assertEqual(self.mailed_to(), [self.addresses["ca-1002"], self.addresses["ca-1003"]])

    def test_a_refused_login_stops_all_sending_until_a_new_process_starts(self) -> None:
        self.approve()
        sending = self.sender(password="Wrong-Pw-0000")

        self.run_pass(sending)
        connections = self.server.connections
        self.run_pass(sending, after=timedelta(days=1))

        self.assertTrue(self.refused.is_set())
        self.assertEqual(self.server.connections, connections)
        self.assertEqual(
            self.err.getvalue(),
            "send: on, at most 100 mails a day\n"
            "send: login refused; sending stops until the app restarts\n",
        )
        self.assertEqual((self.count("letter"), self.count("send_log")), (0, 0))
        self.assertEqual(
            self.statuses("ca-1000"), {"gdpr": ("approved", None), "ccpa": ("approved", None)}
        )
        self.run_pass(self.sender(refused=threading.Event()))
        self.assertEqual(self.mailed_to(), [self.addresses["ca-1000"]])

    def test_a_person_deleted_between_claim_and_record_still_counts_the_broker_as_contacted(
        self,
    ) -> None:
        self.approve()

        def delete_erika() -> None:
            with contextlib.closing(store.connect(self.path)) as conn:
                conn.execute("DELETE FROM person WHERE id = ?", (self.erika,))

        self.server.script = Script(on_data=delete_erika)

        self.run_pass(self.sender())

        self.assertEqual(list(self.contacted()), ["ca-1000"])
        self.assertEqual(self.count("letter"), 0)
        self.assertEqual(self.err.getvalue(), "send: on, at most 100 mails a day\n")

    def test_every_outcome_before_data_leaves_no_letter_no_log_row_and_free_requests(
        self,
    ) -> None:
        pauses = {
            Transient(code=451): None,
            Quota(): ("quota", timedelta(hours=24)),
            RateLimited(): ("rate_limited", timedelta(hours=2)),
            Spam(): ("spam", timedelta(hours=24)),
            LoginRefused(): None,
            ConnectFailed(): None,
            TlsFailed(): None,
        }
        self.approve()
        for outcome, pause in pauses.items():
            with self.subTest(outcome=outcome):
                self.conn.execute("DELETE FROM send_pause")
                self.refused.clear()
                at = self.clock.advance(LATER)

                self.sender(
                    send=lambda settings, message, *, recipient, answer=outcome: answer
                ).run_pass()

                self.assertEqual((self.count("letter"), self.count("send_log")), (0, 0))
                self.assertEqual(
                    self.statuses("ca-1000"),
                    {"gdpr": ("approved", None), "ccpa": ("approved", None)},
                )
                found = self.conn.execute("SELECT reason, until FROM send_pause").fetchone()
                expected = None if pause is None else (pause[0], store.utc_iso(at + pause[1]))
                self.assertEqual(found, expected)
                self.assertEqual(self.refused.is_set(), isinstance(outcome, LoginRefused))

    def test_a_letter_withdrawn_in_transit_that_fails_before_data_is_never_sent(self) -> None:
        """R8, R11: a withdraw during the handover holds also when the handover fails."""
        self.approve()

        def withdraw_then_fail(settings, message, *, recipient):
            approval.withdraw_owned(self.conn, A, self.erika)
            return Transient(code=451)

        self.run_pass(self.sender(send=withdraw_then_fail))
        for _ in range(3):
            self.run_pass(self.sender())

        self.assertEqual(self.server.messages, [])
        self.assertEqual(
            self.statuses("ca-1000"), {"gdpr": ("draft", None), "ccpa": ("draft", None)}
        )

    def test_a_letter_withdrawn_in_transit_and_paused_before_data_is_a_draft_at_once(
        self,
    ) -> None:
        """The page and the sensor show the withdraw at once, not after the pause."""
        self.approve()

        def withdraw_then_quota(settings, message, *, recipient):
            approval.withdraw_owned(self.conn, A, self.erika)
            return Quota()

        self.run_pass(self.sender(send=withdraw_then_quota))

        self.assertEqual(
            self.statuses("ca-1000"), {"gdpr": ("draft", None), "ccpa": ("draft", None)}
        )
        self.assertEqual(self.count("letter"), 0)

    def test_a_letter_withdrawn_in_transit_and_dropped_after_data_is_never_sent_again(
        self,
    ) -> None:
        self.assert_withdrawn_in_transit_is_never_sent_again(Script(drop=Step.CONTENT))

    def test_a_letter_withdrawn_in_transit_and_refused_at_rcpt_is_never_sent_again(self) -> None:
        self.assert_withdrawn_in_transit_is_never_sent_again(
            Script(replies={Step.RCPT: "550 5.1.1"})
        )

    def test_a_letter_withdrawn_in_transit_and_refused_after_data_is_never_sent_again(
        self,
    ) -> None:
        self.assert_withdrawn_in_transit_is_never_sent_again(
            Script(replies={Step.CONTENT: "550 5.1.1"})
        )

    def test_a_letter_withdrawn_in_transit_and_called_spam_at_rcpt_is_never_sent_again(
        self,
    ) -> None:
        self.assert_withdrawn_in_transit_is_never_sent_again(
            Script(replies={Step.RCPT: "550 5.7.1"})
        )

    def test_a_letter_withdrawn_in_transit_and_called_spam_after_data_is_never_sent_again(
        self,
    ) -> None:
        self.assert_withdrawn_in_transit_is_never_sent_again(
            Script(replies={Step.CONTENT: "554 5.7.1"})
        )

    def assert_withdrawn_in_transit_is_never_sent_again(self, script: Script) -> None:
        """R8, R11: a withdraw during the handover holds after the owner's requeue too."""
        self.approve()
        self.server.script = script
        real = self.real_send()

        def withdraw_then_send(settings, message, *, recipient):
            approval.withdraw_owned(self.conn, A, self.erika)
            return real(settings, message, recipient=recipient)

        self.run_pass(self.sender(send=withdraw_then_send))
        [(letter_id, state)] = self.conn.execute("SELECT id, state FROM letter").fetchall()
        self.assertIn(state, ("unknown", "refused"))
        self.server.script = Script()

        approval.requeue_owned(self.conn, A, self.erika, letter_id)
        sending = self.sender()
        for _ in range(3):
            self.run_pass(sending, after=timedelta(hours=25))

        self.assertEqual(self.server.messages, [])
        self.assertEqual(
            self.statuses("ca-1000"), {"gdpr": ("draft", None), "ccpa": ("draft", None)}
        )

    def test_a_busy_record_after_sent_is_retried_on_the_next_pass_before_any_new_claim(
        self,
    ) -> None:
        self.approve()
        locker = sqlite3.connect(self.path, autocommit=True)
        self.addCleanup(locker.close)
        real = self.real_send()

        def send_then_lock(settings, message, *, recipient):
            outcome = real(settings, message, recipient=recipient)
            locker.execute("BEGIN IMMEDIATE")
            return outcome

        def impatient() -> sqlite3.Connection:
            conn = store.connect(self.path)
            conn.execute("PRAGMA busy_timeout = 0")
            return conn

        sending = self.sender(send=send_then_lock, open_database=impatient)
        self.run_pass(sending)
        self.assertEqual(self.letters(), [("ca-1000", "sending", '["ccpa","gdpr"]')])
        locker.execute("ROLLBACK")

        self.run_pass(sending)

        self.assertEqual(self.letters(), [("ca-1000", "sent", '["ccpa","gdpr"]')])
        self.assertEqual(len(self.server.messages), 1)
        self.assertNotIn("unexpected", self.err.getvalue())

    def test_first_sent_at_is_the_first_claim_time_and_never_moves_later(self) -> None:
        self.approve()
        outcomes = [Unknown(), Sent()]

        def slow(settings, message, *, recipient):
            self.clock.advance(timedelta(seconds=10))
            return outcomes.pop(0)

        sending = self.sender(send=slow)
        first = self.clock.advance(LATER)
        sending.run_pass()
        [(letter_id,)] = self.conn.execute("SELECT id FROM letter").fetchall()
        approval.requeue_owned(self.conn, A, self.erika, letter_id)
        self.run_pass(sending)

        self.assertEqual(
            self.letters(),
            [("ca-1000", "superseded", '["ccpa","gdpr"]'), ("ca-1000", "sent", '["ccpa","gdpr"]')],
        )
        self.assertEqual(self.contacted(), {"ca-1000": store.utc_iso(first)})

    def test_an_unexpected_error_in_a_pass_logs_its_class_only_and_the_next_pass_runs(
        self,
    ) -> None:
        self.approve()
        opened: list[None] = []

        def open_once_failing() -> sqlite3.Connection:
            opened.append(None)
            if len(opened) == 1:
                raise RuntimeError(f"{PASSWORD} {ERIKA}")
            return store.connect(self.path)

        sending = self.sender(open_database=open_once_failing)
        self.run_pass(sending)
        self.run_pass(sending)

        self.assertEqual(
            self.err.getvalue(),
            "send: unexpected RuntimeError\nsend: on, at most 100 mails a day\n",
        )
        self.assertEqual(self.mailed_to(), [self.addresses["ca-1000"]])

    def test_a_database_error_other_than_busy_is_unexpected(self) -> None:
        def broken() -> sqlite3.Connection:
            raise sqlite3.OperationalError("disk I/O error")

        self.run_pass(self.sender(open_database=broken))

        self.assertEqual(self.err.getvalue(), "send: unexpected OperationalError\n")

    def test_the_mail_server_unreachable_is_said_once_until_a_mail_goes_through(self) -> None:
        self.approve()
        outcomes = [ConnectFailed(), ConnectFailed(), Transient(code=421), Sent(), TlsFailed()]
        sending = self.sender(send=lambda settings, message, *, recipient: outcomes.pop(0))

        for _ in range(5):
            self.run_pass(sending)

        self.assertEqual(
            self.err.getvalue(),
            "send: on, at most 100 mails a day\n"
            "send: could not reach the mail server (ConnectFailed)\n"
            "send: could not reach the mail server (Transient 421)\n"
            "send: could not reach the mail server (TlsFailed)\n",
        )

    def test_the_passes_wait_a_random_60_to_120_seconds_between_two_mails(self) -> None:
        self.approve()
        sending = self.sender()

        self.clock.advance(LATER)
        waits = [sending.run_pass()]
        gap = timedelta(seconds=waits[0])
        self.clock.advance(gap - timedelta(seconds=1))
        waits.append(sending.run_pass())
        self.clock.advance(timedelta(seconds=1))
        waits.append(sending.run_pass())

        self.assertTrue(60 <= waits[0] <= 120, waits)
        self.assertEqual(waits[1], 1)
        self.assertEqual(len(self.server.messages), 2)
        self.assertEqual(sending.run_pass(), waits[2])

    def test_sentinel_password_and_token_reach_no_log_mail_row_or_database_file(self) -> None:
        """Covers AE8 for the sender."""
        self.approve()
        self.queue_code()
        with mock.patch.dict(os.environ, {"SUPERVISOR_TOKEN": TOKEN}):
            sending = self.sender()
            for _ in range(4):
                self.run_pass(sending)
            self.queue_code()
            self.run_pass(self.sender(password="Wrong-Pw-0000", refused=threading.Event()))

        self.assertEqual(len(self.server.messages), 4)
        self.assertIn("send: login refused", self.err.getvalue())
        login = base64.b64encode(f"\0{WORK}\0{PASSWORD}".encode())
        self.assertIn(b"AUTH PLAIN " + login, self.server.log)
        texts = [
            self.err.getvalue(),
            *(mail.get_content() for mail in self.mails()),
            *(f"{name}: {value}" for mail in self.mails() for name, value in mail.items()),
            repr(self.conn.execute("SELECT * FROM letter").fetchall()),
            repr(self.conn.execute("SELECT * FROM send_log").fetchall()),
        ]
        for secret in (PASSWORD, TOKEN):
            for text in texts:
                self.assertNotIn(secret, text)
            for path in self.path.parent.glob("test.sqlite3*"):
                with self.subTest(secret=secret, path=path.name):
                    self.assertNotIn(secret.encode(), path.read_bytes())


class ClaimCheckTest(SenderTestCase):
    """The claim checks every approved request again; a stale one returns to draft (R10, Q13)."""

    def test_a_draft_is_never_claimed_even_one_derived_after_the_last_approval(self) -> None:
        california = people.parse_region_code("california")
        people.remove_owned_region(self.conn, A, self.erika, california)
        requests.derive_drafts(self.conn, now=NOW, person_id=self.erika)
        self.approve()
        people.add_owned_region(self.conn, A, self.erika, california, now=NOW)
        requests.derive_drafts(self.conn, now=NOW, person_id=self.erika)
        sending = self.sender()

        for _ in range(5):
            self.run_pass(sending)

        self.assertEqual(
            self.mailed_to(), [self.addresses[key] for key in ("ca-1000", "ca-1002", "ca-1003")]
        )
        for mail in self.mails():
            self.assertNotIn(CCPA_HEADING, mail.get_content())
        self.assertEqual(self.statuses("ca-1000")["ccpa"], ("draft", None))
        self.assertEqual(
            {
                status
                for (status,) in self.conn.execute(
                    "SELECT status FROM request WHERE person_id = ?", (self.max,)
                )
            },
            {"draft"},
        )

    def test_a_request_whose_person_lost_the_region_returns_to_draft_alone(self) -> None:
        self.approve()
        people.remove_owned_region(self.conn, A, self.erika, people.parse_region_code("eu"))

        self.run_pass(self.sender())

        [mail] = self.mails()
        self.assertIn(CCPA_HEADING, mail.get_content())
        self.assertNotIn(GDPR_HEADING, mail.get_content())
        self.assertEqual(self.statuses("ca-1000")["gdpr"], ("draft", None))
        self.assertEqual(self.statuses("ca-1000")["ccpa"][0], "sent")
        self.assertEqual(self.statuses("ca-1002")["gdpr"], ("draft", None))

    def test_a_person_who_lost_every_region_gets_nothing_and_every_request_is_a_draft(
        self,
    ) -> None:
        self.approve(self.max)
        people.remove_owned_region(self.conn, B, self.max, people.parse_region_code("eu"))

        self.run_pass(self.sender())

        self.assertEqual(self.server.messages, [])
        self.assertEqual(
            self.conn.execute(
                "SELECT DISTINCT status FROM request WHERE person_id = ?", (self.max,)
            ).fetchall(),
            [("draft",)],
        )
        self.assertEqual(len(self.woken), 1, "the sensors follow the requests back to draft")

    def test_a_changed_recipient_returns_the_brokers_requests_and_the_next_broker_goes(
        self,
    ) -> None:
        self.approve()
        self.set_broker_field("ca-1000", "email", "privacy@new-broker.example.org")

        self.run_pass(self.sender())

        self.assertEqual(self.mailed_to(), [self.addresses["ca-1002"]])
        self.assertEqual(
            self.statuses("ca-1000"), {"gdpr": ("draft", None), "ccpa": ("draft", None)}
        )
        self.assertEqual(self.statuses("ca-1003")["gdpr"], ("approved", None))

    def test_a_kept_gdpr_request_goes_to_the_reapproved_address_not_the_dropped_ccpas(
        self,
    ) -> None:
        self.assert_kept_law_goes_to_the_new_address(lost="california", kept="gdpr")

    def test_a_kept_ccpa_request_goes_to_the_reapproved_address_not_the_dropped_gdprs(
        self,
    ) -> None:
        self.assert_kept_law_goes_to_the_new_address(lost="eu", kept="ccpa")

    def assert_kept_law_goes_to_the_new_address(self, *, lost: str, kept: str) -> None:
        """A request dropped at the claim never lends its stamped address to the letter."""
        new = "privacy@new-broker.example.org"
        self.approve()
        people.remove_owned_region(self.conn, A, self.erika, people.parse_region_code(lost))
        requests.derive_drafts(self.conn, now=NOW, person_id=self.erika)
        self.set_broker_field("ca-1000", "email", new)
        self.approve()

        self.run_pass(self.sender())

        self.assertEqual(self.mailed_to(), [new])
        self.assertEqual(self.statuses("ca-1000")[kept][0], "sent")

    def test_a_changed_broker_name_returns_that_brokers_requests_to_draft(self) -> None:
        self.approve()
        self.set_broker_field("ca-1000", "name", "Renamed Advertising Ltd")

        self.run_pass(self.sender())

        self.assertEqual(self.mailed_to(), [self.addresses["ca-1002"]])
        self.assertEqual(
            self.statuses("ca-1000"), {"gdpr": ("draft", None), "ccpa": ("draft", None)}
        )

    def test_a_rename_or_a_newly_confirmed_address_after_approval_stops_every_letter(
        self,
    ) -> None:
        changes = {
            "rename": lambda: people.rename_owned_person(
                self.conn, A, self.erika, "Erika Beispiel"
            ),
            "confirm": lambda: self.conn.execute(
                "UPDATE identity SET verified_at = ? WHERE id = ?",
                (store.utc_iso(NOW), self.erika_new),
            ),
        }
        for name, change in changes.items():
            with self.subTest(change=name):
                self.approve()
                change()

                self.run_pass(self.sender())

                self.assertEqual(self.server.messages, [])
                self.assertEqual(
                    self.conn.execute(
                        "SELECT DISTINCT status FROM request WHERE person_id = ?", (self.erika,)
                    ).fetchall(),
                    [("draft",)],
                )

    def test_a_gdpr_text_change_returns_the_gdpr_and_ccpa_requests_of_each_broker(self) -> None:
        self.approve()
        self.conn.execute(
            "UPDATE upstream_record SET fields = json_set(fields, '$.text', 'Changed upstream.')"
            " WHERE kind = 'law' AND key = 'gdpr'"
        )

        self.run_pass(self.sender())

        self.assertEqual(self.server.messages, [])
        self.assertEqual(
            self.statuses("ca-1000"), {"gdpr": ("draft", None), "ccpa": ("draft", None)}
        )

    def test_only_the_approved_requests_of_the_oldest_approval_go_first(self) -> None:
        self.approve(self.max)
        self.clock.advance(timedelta(minutes=1))
        self.approve()
        sending = self.sender()

        self.run_pass(sending)

        [mail] = self.mails()
        self.assertIn("Max Muster", mail.get_content())
        self.assertEqual(self.statuses("ca-1000", self.max)["gdpr"][0], "sent")
        self.assertEqual(self.statuses("ca-1000")["gdpr"], ("approved", None))

    def set_broker_field(self, broker_key: str, field: str, value: object) -> None:
        self.conn.execute(
            "UPDATE upstream_record SET fields = json_set(fields, ?, json(?))"
            " WHERE kind = 'broker' AND key = ?",
            (f"$.{field}", json.dumps(value), broker_key),
        )


class HandedOverCountTest(SenderTestCase):
    """Covers R20: each letter handed over raises ``letters_sent`` once, confirmed or not."""

    def letters_sent(self) -> int:
        row = self.conn.execute(
            "SELECT value FROM metric_total WHERE name = 'letters_sent'"
        ).fetchone()
        return 0 if row is None else row[0]

    def test_a_confirmed_and_an_unconfirmed_letter_each_count_once(self) -> None:
        self.approve()
        self.server.script = Script(drop=Step.CONTENT)
        sending = self.sender()
        self.run_pass(sending)
        self.server.script = Script()

        for _ in range(4):
            self.run_pass(sending)

        self.assertEqual([state for _, state, _ in self.letters()], ["unknown", "sent", "sent"])
        self.assertEqual(self.letters_sent(), 3)

    def test_a_letter_refused_or_failing_before_data_counts_nothing(self) -> None:
        self.approve()
        for script in (
            Script(replies={Step.MAIL: "451 4.3.0"}),
            Script(replies={Step.RCPT: "550"}),
        ):
            self.server.script = script
            self.run_pass(self.sender())

        self.assertEqual(self.letters(), [("ca-1000", "refused", '["ccpa","gdpr"]')])
        self.assertEqual(self.letters_sent(), 0)

    def test_a_letter_left_sending_by_a_crash_counts_once_at_recovery(self) -> None:
        self.approve()

        def crash(settings, message, *, recipient):
            raise Crash

        with self.assertRaises(Crash):
            self.run_pass(self.sender(send=crash))
        self.assertEqual(self.letters_sent(), 0)

        sender.recover(self.conn)
        sender.recover(self.conn)

        self.assertEqual(self.letters_sent(), 1)

    def test_a_letter_its_person_took_along_counts_nothing(self) -> None:
        self.approve()

        def delete_erika() -> None:
            with contextlib.closing(store.connect(self.path)) as conn:
                conn.execute("DELETE FROM person WHERE id = ?", (self.erika,))

        self.server.script = Script(on_data=delete_erika)

        self.run_pass(self.sender())

        self.assertEqual(self.letters_sent(), 0)


class RecoveryTest(SenderTestCase):
    def test_recovery_without_letters_or_codes_changes_nothing(self) -> None:
        self.assertEqual(sender.recover(self.conn), 0)
        self.assertEqual(self.contacted(), {})


class FollowupSendTest(SenderTestCase):
    """Covers R11-R14 and KTD7: queued follow-ups go out once each, before new letters.

    Erika's three letters are handed over first. A test then queues a follow-up the
    way a cycle would, as a ``queued`` row next to the outcome that asks for it.
    """

    def setUp(self) -> None:
        super().setUp()
        self.approve()
        sending = self.sender()
        for _ in range(3):
            self.run_pass(sending)
        self.server.messages.clear()
        (self.letter_id,) = self.conn.execute(
            "SELECT id FROM letter WHERE broker_key = 'ca-1000'"
        ).fetchone()

    def queue(self, kind: str, *, outcome: str | None = None, letter_id: int | None = None) -> int:
        letter_id = self.letter_id if letter_id is None else letter_id
        with store.transaction(self.conn):
            if outcome is not None:
                self.conn.execute(
                    "UPDATE outcome SET state = ? WHERE letter_id = ?", (outcome, letter_id)
                )
            return self.conn.execute(
                "INSERT INTO followup (letter_id, kind, state, message_id, created_at)"
                " VALUES (?, ?, 'queued', ?, ?)",
                (letter_id, kind, f"<{kind}{letter_id}@mail.example.org>", store.utc_iso(NOW)),
            ).lastrowid

    def followups(self) -> list[tuple]:
        return self.conn.execute(
            "SELECT letter_id, kind, state, sent_at IS NOT NULL FROM followup ORDER BY id"
        ).fetchall()

    def outcome(self, letter_id: int | None = None) -> tuple:
        return self.conn.execute(
            "SELECT state, rebutted_at, reminded_at FROM outcome WHERE letter_id = ?",
            (self.letter_id if letter_id is None else letter_id,),
        ).fetchone()

    def totals(self) -> dict[str, int]:
        return dict(self.conn.execute("SELECT name, value FROM metric_total"))

    def original(self) -> tuple[str, str]:
        return self.conn.execute(
            "SELECT message_id, recipient FROM letter WHERE id = ?", (self.letter_id,)
        ).fetchone()

    def test_a_handed_over_letter_waits_for_its_deadline_at_once(self) -> None:
        """GDPR and CCPA: the CCPA 45 days end on Sunday 31 January, so Monday 1 February."""
        rows = self.conn.execute(
            "SELECT l.broker_key, o.state, o.deadline_at FROM letter l"
            " JOIN outcome o ON o.letter_id = l.id ORDER BY l.id"
        ).fetchall()

        self.assertEqual(
            [row[:2] for row in rows], [(key, "waiting") for key in BROKERS if key != "ca-1001"]
        )
        self.assertTrue(all(row[2].startswith("2027-02-01T09:") for row in rows))

    def test_a_reminder_goes_out_threaded_to_its_letter_and_the_outcome_is_reminded(self) -> None:
        self.queue("reminder")

        self.run_pass(self.sender())

        [mail] = self.mails()
        message_id, recipient = self.original()
        self.assertEqual((mail["To"], mail["From"]), (recipient, WORK))
        self.assertEqual((mail["In-Reply-To"], mail["References"]), (message_id, message_id))
        self.assertEqual(mail["Message-ID"], f"<reminder{self.letter_id}@mail.example.org>")
        self.assertTrue(mail["Subject"].startswith("Re: "))
        self.assertEqual(self.followups(), [(self.letter_id, "reminder", "sent", 1)])
        self.assertEqual(self.outcome(), ("reminded", None, store.utc_iso(self.clock())))
        self.assertEqual(self.count("send_log"), 4)

    def test_a_rebuttal_goes_out_and_the_outcome_is_rebutted(self) -> None:
        self.queue("rebuttal", outcome="demand")

        self.run_pass(self.sender())

        self.assertEqual(len(self.mails()), 1)
        self.assertEqual(self.outcome(), ("rebutted", store.utc_iso(self.clock()), None))

    def test_a_resend_repeats_the_letter_under_its_own_message_id(self) -> None:
        """Covers AE5: the resend waits for the broker again."""
        self.queue("resend", outcome="bounced")

        self.run_pass(self.sender())

        [mail] = self.mails()
        message_id, recipient = self.original()
        self.assertEqual(mail["To"], recipient)
        self.assertEqual(mail["Message-ID"], f"<resend{self.letter_id}@mail.example.org>")
        self.assertEqual(mail["In-Reply-To"], message_id)
        for text in (GDPR_HEADING, CCPA_HEADING, "Erika Muster", ERIKA, ERIKA_FORMER):
            self.assertIn(text, mail.get_content())
        self.assertEqual(self.outcome()[0], "waiting")
        self.assertEqual(self.totals(), {"letters_sent": 3})

    def test_follow_ups_go_before_approved_letters_and_count_for_the_daily_limit(self) -> None:
        """A limit of 10 keeps 5 for codes: 3 letters, the reminder and one more letter."""
        self.queue("reminder")
        self.approve(self.max)
        sending = self.sender(limit=10)

        for _ in range(3):
            self.run_pass(sending)

        message_id, recipient = self.original()
        mails = self.mails()
        self.assertEqual([mail["In-Reply-To"] for mail in mails], [message_id, None])
        self.assertEqual([mail["To"] for mail in mails], [recipient, self.addresses["ca-1000"]])
        self.assertEqual(
            self.conn.execute("SELECT kind, count(*) FROM send_log GROUP BY kind").fetchall(),
            [("letter", 5)],
        )

    def test_no_follow_up_goes_out_while_a_database_transaction_is_open(self) -> None:
        self.queue("reminder")
        locks: list[str] = []

        def take_write_lock() -> None:
            conn = sqlite3.connect(self.path, timeout=0, autocommit=True)
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("ROLLBACK")
                locks.append("free")
            except sqlite3.OperationalError as error:
                locks.append(str(error))
            finally:
                conn.close()

        self.server.script = Script(on_data=take_write_lock)

        self.run_pass(self.sender())

        self.assertEqual(locks, ["free"])
        self.assertEqual(len(self.mails()), 1)

    def test_a_follow_up_is_claimed_with_its_send_log_row_before_any_network(self) -> None:
        self.queue("reminder")
        seen: list[tuple] = []

        def look(settings, message, *, recipient):
            with contextlib.closing(store.connect(self.path)) as conn:
                seen.append(
                    (
                        conn.execute("SELECT state FROM followup").fetchone(),
                        conn.execute("SELECT count(*) FROM send_log").fetchone(),
                    )
                )
            return Sent()

        self.run_pass(self.sender(send=look))

        self.assertEqual(seen, [(("sending",), (4,))])

    def test_a_reminder_refused_by_the_mail_server_is_never_sent_again(self) -> None:
        self.queue("reminder")
        self.server.script = Script(replies={Step.CONTENT: "550 5.1.1"})
        sending = self.sender()

        self.run_pass(sending)
        self.server.script = Script()
        for _ in range(3):
            self.run_pass(sending)

        self.assertEqual(len(self.server.messages), 0)
        self.assertEqual(self.followups(), [(self.letter_id, "reminder", "refused", 0)])
        self.assertEqual(self.outcome(), ("waiting", None, None))
        self.assertEqual(self.count("send_log"), 4)

    def test_a_resend_refused_by_the_mail_server_makes_the_letter_undeliverable(self) -> None:
        self.queue("resend", outcome="bounced")
        self.server.script = Script(replies={Step.RCPT: "550 5.1.1"})

        self.run_pass(self.sender())

        self.assertEqual(self.followups(), [(self.letter_id, "resend", "refused", 0)])
        self.assertEqual(self.outcome()[0], "undeliverable")
        self.assertEqual(self.totals(), {"letters_sent": 3, "undeliverable": 1})

    def test_a_follow_up_dropped_after_data_is_unknown_handed_over_and_never_retried(self) -> None:
        self.queue("reminder")
        self.server.script = Script(drop=Step.CONTENT)
        sending = self.sender()

        self.run_pass(sending)
        dropped_at = store.utc_iso(self.clock())
        self.server.script = Script()
        for _ in range(3):
            self.run_pass(sending)

        self.assertEqual(self.server.messages, [])
        self.assertEqual(self.followups(), [(self.letter_id, "reminder", "unknown", 0)])
        self.assertEqual(self.outcome(), ("reminded", None, dropped_at))

    def test_a_follow_up_that_fails_before_data_stays_queued_and_goes_later(self) -> None:
        self.queue("reminder")
        self.server.script = Script(replies={Step.MAIL: "451 4.3.0"})
        sending = self.sender()

        self.run_pass(sending)

        self.assertEqual(self.followups(), [(self.letter_id, "reminder", "queued", 0)])
        self.assertEqual(self.count("send_log"), 3)
        self.server.script = Script()
        self.run_pass(sending)
        self.assertEqual(self.followups(), [(self.letter_id, "reminder", "sent", 1)])

    def test_a_crash_between_hand_over_and_record_leaves_the_reminder_unknown(self) -> None:
        """No second reminder follows after the restart."""
        self.queue("reminder")

        def crash(settings, message, *, recipient):
            raise Crash

        with self.assertRaises(Crash):
            self.run_pass(self.sender(send=crash))
        self.assertEqual(self.followups(), [(self.letter_id, "reminder", "sending", 0)])

        self.assertEqual(sender.recover(self.conn), 0)

        self.assertEqual(self.followups(), [(self.letter_id, "reminder", "unknown", 0)])
        self.assertEqual(self.outcome(), ("reminded", None, store.utc_iso(NOW)))
        sending = self.sender()
        for _ in range(3):
            self.run_pass(sending)
        self.assertEqual(self.server.messages, [])

    def test_a_success_between_queue_and_claim_cancels_the_follow_up(self) -> None:
        self.queue("reminder", outcome="deleted")
        self.approve(self.max)

        self.run_pass(self.sender())

        self.assertEqual(self.followups(), [])
        self.assertEqual(self.mailed_to(), [self.addresses["ca-1000"]])

    def test_a_follow_up_that_cannot_be_written_is_refused_and_the_letter_ends_on_its_timer(
        self,
    ) -> None:
        """No confirmed address left: the reminder is refused, never queued again, and ends."""
        self.queue("reminder")
        for address in (ERIKA, ERIKA_FORMER):  # the unconfirmed current ERIKA_NEW stays
            (identity_id,) = self.conn.execute(
                "SELECT id FROM identity WHERE normalized = ?", (address,)
            ).fetchone()
            people.delete_owned_identity(self.conn, A, identity_id)
        self.approve(self.max)

        self.run_pass(self.sender())

        self.assertEqual(self.mailed_to(), [self.addresses["ca-1000"]])
        self.assertEqual(self.followups(), [(self.letter_id, "reminder", "refused", 0)])
        self.assertEqual(self.outcome(), ("waiting", None, None))
        ends = deadlines.no_result_due(NOW)
        self.assertEqual(followups.queue(self.conn, scan_started=ends - timedelta(seconds=1)), 0)
        self.assertEqual(self.outcome()[0], "waiting")
        followups.queue(self.conn, scan_started=ends)
        self.assertEqual(self.outcome()[0], "no_result")
        self.assertEqual(self.followups(), [(self.letter_id, "reminder", "refused", 0)])

    def test_a_resend_after_a_rename_is_not_sent_and_the_letter_is_undeliverable(self) -> None:
        """Covers R13: the resend needs the approval stamp unchanged."""
        self.assert_resend_dropped_after(
            lambda: people.rename_owned_person(self.conn, A, self.erika, "Erika Beispiel")
        )

    def test_a_resend_after_a_newly_confirmed_address_is_not_sent(self) -> None:
        self.assert_resend_dropped_after(
            lambda: self.conn.execute(
                "UPDATE identity SET verified_at = ? WHERE id = ?",
                (store.utc_iso(NOW), self.erika_new),
            )
        )

    def test_a_resend_after_the_brokers_address_changed_is_not_sent(self) -> None:
        self.assert_resend_dropped_after(
            lambda: self.conn.execute(
                "UPDATE upstream_record SET fields = json_set(fields, '$.email', ?)"
                " WHERE kind = 'broker' AND key = 'ca-1000'",
                ("privacy@new-broker.example.org",),
            )
        )

    def test_a_resend_after_only_the_brokers_name_changed_is_not_sent(self) -> None:
        """The address stays; the letter would name the broker differently than approved."""
        self.assert_resend_dropped_after(
            lambda: self.conn.execute(
                "UPDATE upstream_record SET fields = json_set(fields, '$.name', ?)"
                " WHERE kind = 'broker' AND key = 'ca-1000'",
                ("Renamed Broker Example",),
            )
        )

    def test_a_resend_of_a_letter_withdrawn_in_transit_is_not_sent(self) -> None:
        self.assert_resend_dropped_after(
            lambda: self.conn.execute(
                "UPDATE request SET approved_text_sha = 'withdrawn' WHERE letter_id = ?",
                (self.letter_id,),
            )
        )

    def assert_resend_dropped_after(self, change) -> None:
        self.queue("resend", outcome="bounced")
        change()

        self.run_pass(self.sender())

        self.assertEqual(self.server.messages, [])
        self.assertEqual(self.followups(), [])
        self.assertEqual(self.outcome()[0], "undeliverable")
        self.assertEqual(self.totals(), {"letters_sent": 3, "undeliverable": 1})

    def test_a_reminder_handed_over_counts_once_and_other_follow_ups_do_not(self) -> None:
        """Covers R20: confirmed or not, each reminder raises ``reminders_sent`` once."""
        others = self.conn.execute(
            "SELECT id FROM letter WHERE id <> ? ORDER BY id", (self.letter_id,)
        ).fetchall()
        self.queue("reminder")
        self.queue("reminder", letter_id=others[0][0])
        self.queue("rebuttal", outcome="demand", letter_id=others[1][0])
        self.server.script = Script(drop=Step.CONTENT)
        sending = self.sender()
        self.run_pass(sending)
        self.server.script = Script()

        for _ in range(4):
            self.run_pass(sending)

        self.assertEqual(
            sorted(state for _, kind, state, _ in self.followups()), ["sent", "sent", "unknown"]
        )
        self.assertEqual(
            sorted(state for _, kind, state, _ in self.followups() if kind == "reminder"),
            ["sent", "unknown"],
        )
        self.assertEqual(self.totals(), {"letters_sent": 3, "reminders_sent": 2})

    def test_a_reminder_refused_by_the_mail_server_counts_nothing(self) -> None:
        self.queue("reminder")
        self.server.script = Script(replies={Step.CONTENT: "550 5.7.0"})

        self.run_pass(self.sender())

        self.assertEqual(self.totals(), {"letters_sent": 3})

    def test_a_reminder_left_sending_by_a_crash_counts_once_at_recovery(self) -> None:
        self.queue("reminder")

        def crash(settings, message, *, recipient):
            raise Crash

        with self.assertRaises(Crash):
            self.run_pass(self.sender(send=crash))

        sender.recover(self.conn)
        sender.recover(self.conn)

        self.assertEqual(self.totals(), {"letters_sent": 3, "reminders_sent": 1})

    def test_handing_over_round_two_closes_round_one_and_deletes_its_queued_follow_up(
        self,
    ) -> None:
        """Covers KTD13: a success of round one stays, every other outcome closes."""
        others = dict(
            self.conn.execute("SELECT broker_key, id FROM letter WHERE broker_key <> 'ca-1000'")
        )
        self.conn.execute(
            "UPDATE outcome SET state = 'reminded' WHERE letter_id = ?", (self.letter_id,)
        )
        self.conn.execute(
            "UPDATE outcome SET state = 'deleted' WHERE letter_id = ?", (others["ca-1002"],)
        )
        self.clock.advance(timedelta(days=184))
        requests.derive_drafts(self.conn, now=self.clock(), person_id=self.erika)
        self.approve()
        queued: list[int] = []

        def queue_meanwhile(settings, message, *, recipient):
            if not queued:
                queued.append(self.queue("rebuttal"))
            return Sent()

        self.run_pass(self.sender(send=queue_meanwhile))

        self.assertEqual(self.followups(), [])
        self.assertEqual(
            [
                self.outcome(letter_id)[0]
                for letter_id in (self.letter_id, others["ca-1002"], others["ca-1003"])
            ],
            ["closed", "deleted", "waiting"],
        )
        (round_two,) = self.conn.execute(
            "SELECT o.state FROM letter l JOIN outcome o ON o.letter_id = l.id"
            " WHERE l.broker_key = 'ca-1000' AND l.id <> ?",
            (self.letter_id,),
        ).fetchone()
        self.assertEqual(round_two, "waiting")


class _Passes:
    """Stands in for a sender: counts its passes."""

    def __init__(self) -> None:
        self.passes = threading.Semaphore(0)

    def run_pass(self) -> float:
        self.passes.release()
        return sender.TICK_SECONDS


class SenderThreadTest(unittest.TestCase):
    def test_runs_a_pass_at_start_and_at_each_wake_and_stops(self) -> None:
        passes = _Passes()
        thread = SenderThread(passes)

        thread.start()
        self.assertTrue(passes.passes.acquire(timeout=5))
        thread.wake()
        self.assertTrue(passes.passes.acquire(timeout=5))
        thread.stop()

        self.assertNotIn("sender", [t.name for t in threading.enumerate()])
