"""Tests for the follow-up decision: which follow-ups a successful scan queues (KTD7).

``followups.due`` is pure: open letters and the scan's start time in, steps out.
The dates follow AE4: a GDPR letter handed over on 31 August 2026 has its
deadline on 30 September and its reminder from 1 October.
"""

import unittest
from datetime import UTC, datetime, timedelta

from databroker_shield import approval, followups, scan
from databroker_shield.followups import Conclude, Followup, OpenLetter, Queue
from databroker_shield.metrics import Counter
from databroker_shield.outcomes import Standing
from databroker_shield.requests import FollowupKind, FollowupState, OutcomeState
from databroker_shield.settings import MailboxSettings, Secret
from tests.imap_fake import Behaviour, FakeFolder, FakeImapServer, FakeMail, plain_imap
from tests.smtp_fake import Script, Step
from tests.test_sender import NOW as LETTERS_SENT
from tests.test_sender import WORK, A, SenderTestCase

S = OutcomeState
K = FollowupKind
SENT = datetime(2026, 8, 31, 10, 0, tzinfo=UTC)
DEADLINE = datetime(2026, 9, 30, 10, 0, tzinfo=UTC)
"""Same day next month, clamped to September's end; a Wednesday."""
SCAN = datetime(2026, 10, 2, 9, 0, tzinfo=UTC)
"""AE4: the scan of the cycle on 2 October."""


def _letter(
    state: OutcomeState = S.WAITING,
    *,
    followups_: dict[FollowupKind, Followup] | None = None,
    bounced_at: datetime | None = None,
    demanded_at: datetime | None = None,
    **standing,
) -> OpenLetter:
    return OpenLetter(
        id=7,
        standing=Standing(state=state, deadline_at=DEADLINE, **standing),
        followups=followups_ or {},
        bounced_at=bounced_at,
        demanded_at=demanded_at,
    )


def _row(state: FollowupState, at: datetime = SENT) -> Followup:
    return Followup(state=state, created_at=at)


def _due(letter: OpenLetter, at: datetime = SCAN) -> tuple:
    return followups.due([letter], scan_started=at)


class ReminderTest(unittest.TestCase):
    """Covers R11 and AE4."""

    def test_a_scan_after_the_deadline_and_a_grace_day_queues_one_reminder(self) -> None:
        self.assertEqual(_due(_letter()), (Queue(letter_id=7, kind=K.REMINDER),))

    def test_the_reminder_waits_for_the_grace_day_after_the_deadline(self) -> None:
        grace_ends = DEADLINE + timedelta(days=1)

        self.assertEqual(_due(_letter(), grace_ends - timedelta(seconds=1)), ())
        self.assertEqual(_due(_letter(), grace_ends), (Queue(letter_id=7, kind=K.REMINDER),))

    def test_an_extended_deadline_in_force_moves_the_reminder(self) -> None:
        letter = OpenLetter(
            id=7,
            standing=Standing(
                state=S.EXTENDED, deadline_at=datetime(2026, 11, 30, 10, 0, tzinfo=UTC)
            ),
            followups={},
            bounced_at=None,
            demanded_at=None,
        )

        self.assertEqual(_due(letter), ())

    def test_each_open_state_but_a_bounce_gets_a_reminder(self) -> None:
        for state in (S.WAITING, S.RECEIPT, S.ANSWERED, S.EXTENDED):
            with self.subTest(state):
                self.assertEqual(_due(_letter(state)), (Queue(letter_id=7, kind=K.REMINDER),))
        self.assertEqual(_due(_letter(S.BOUNCED)), ())

    def test_a_success_or_a_final_outcome_gets_nothing(self) -> None:
        for state in (S.DELETED, S.NO_DATA, S.REFUSED, S.NO_RESULT, S.UNDELIVERABLE, S.CLOSED):
            with self.subTest(state):
                self.assertEqual(_due(_letter(state)), ())

    def test_a_reminder_in_any_state_is_never_queued_again(self) -> None:
        for state in FollowupState:
            with self.subTest(state):
                letter = _letter(followups_={K.REMINDER: _row(state)})
                self.assertNotIn(Queue(letter_id=7, kind=K.REMINDER), _due(letter))

    def test_a_rebuttal_still_queued_holds_the_reminder_back(self) -> None:
        for state in (FollowupState.QUEUED, FollowupState.SENDING):
            with self.subTest(state):
                letter = _letter(S.DEMAND, followups_={K.REBUTTAL: _row(state)})
                self.assertEqual(_due(letter), ())

    def test_a_rebuttal_holds_the_reminder_fourteen_days(self) -> None:
        rebutted = DEADLINE - timedelta(days=2)
        letter = _letter(
            S.REBUTTED,
            rebutted_at=rebutted,
            followups_={K.REBUTTAL: _row(FollowupState.SENT)},
        )

        self.assertEqual(_due(letter, rebutted + timedelta(days=14, seconds=-1)), ())
        self.assertEqual(
            _due(letter, rebutted + timedelta(days=14)), (Queue(letter_id=7, kind=K.REMINDER),)
        )

    def test_a_demand_whose_rebuttal_the_server_refused_stays_on_the_reminder_timer(self) -> None:
        letter = _letter(S.DEMAND, followups_={K.REBUTTAL: _row(FollowupState.REFUSED)})

        self.assertEqual(_due(letter), (Queue(letter_id=7, kind=K.REMINDER),))


class NoResultTest(unittest.TestCase):
    """Covers R11: fourteen days after the reminder without success, "ohne Ergebnis"."""

    def test_fourteen_days_after_the_reminder_the_outcome_is_no_result(self) -> None:
        reminded = SCAN
        letter = _letter(
            S.REMINDED,
            reminded_at=reminded,
            followups_={K.REMINDER: _row(FollowupState.SENT, SCAN)},
        )

        self.assertEqual(_due(letter, reminded + timedelta(days=14, seconds=-1)), ())
        self.assertEqual(
            _due(letter, reminded + timedelta(days=14)),
            (Conclude(letter_id=7, state=S.NO_RESULT),),
        )

    def test_a_refused_reminder_runs_out_from_when_it_was_queued(self) -> None:
        letter = _letter(followups_={K.REMINDER: _row(FollowupState.REFUSED, SCAN)})

        self.assertEqual(_due(letter, SCAN + timedelta(days=13)), ())
        self.assertEqual(
            _due(letter, SCAN + timedelta(days=14)), (Conclude(letter_id=7, state=S.NO_RESULT),)
        )

    def test_an_answer_after_the_reminder_does_not_stop_the_timer_but_success_does(self) -> None:
        later = SCAN + timedelta(days=15)
        reminder = {K.REMINDER: _row(FollowupState.SENT, SCAN)}

        self.assertEqual(
            _due(_letter(S.REMINDED, reminded_at=SCAN, followups_=reminder), later),
            (Conclude(letter_id=7, state=S.NO_RESULT),),
        )
        self.assertEqual(_due(_letter(S.DELETED, reminded_at=SCAN, followups_=reminder), later), ())


class RebuttalTest(unittest.TestCase):
    """Covers R12 and AE3."""

    def test_a_demand_queues_one_rebuttal_at_once(self) -> None:
        before_the_deadline = SENT + timedelta(days=3)

        self.assertEqual(
            _due(_letter(S.DEMAND), before_the_deadline), (Queue(letter_id=7, kind=K.REBUTTAL),)
        )

    def test_a_rebuttal_in_any_state_is_never_queued_again(self) -> None:
        early = SENT + timedelta(days=3)
        for state in FollowupState:
            with self.subTest(state):
                letter = _letter(S.DEMAND, followups_={K.REBUTTAL: _row(state)})
                self.assertEqual(_due(letter, early), ())

    def test_a_human_demand_a_day_after_the_rebuttal_is_a_refusal_once_the_deadline_passed(
        self,
    ) -> None:
        rebutted = SENT + timedelta(days=3)
        letter = _letter(
            S.REBUTTED,
            rebutted_at=rebutted,
            demanded_at=rebutted + timedelta(days=2),
            followups_={K.REBUTTAL: _row(FollowupState.SENT)},
        )

        self.assertEqual(_due(letter, DEADLINE - timedelta(seconds=1)), ())
        self.assertEqual(_due(letter, DEADLINE), (Conclude(letter_id=7, state=S.REFUSED),))
        self.assertEqual(_due(letter), (Conclude(letter_id=7, state=S.REFUSED),))

    def test_a_demand_within_a_day_of_the_rebuttal_is_no_refusal(self) -> None:
        """An auto-ack five minutes after the rebuttal; the reminder follows as usual."""
        rebutted = SENT + timedelta(days=3)
        letter = _letter(
            S.REBUTTED,
            rebutted_at=rebutted,
            demanded_at=rebutted + timedelta(hours=24, seconds=-1),
            followups_={K.REBUTTAL: _row(FollowupState.SENT)},
        )

        self.assertEqual(_due(letter), (Queue(letter_id=7, kind=K.REMINDER),))


class ResendTest(unittest.TestCase):
    """Covers R13 and AE5."""

    def test_a_bounce_that_may_pass_queues_one_resend_a_day_later(self) -> None:
        bounced = SENT + timedelta(hours=2)
        letter = _letter(S.BOUNCED, bounced_at=bounced)

        self.assertEqual(_due(letter, bounced + timedelta(hours=24, seconds=-1)), ())
        self.assertEqual(
            _due(letter, bounced + timedelta(hours=24)), (Queue(letter_id=7, kind=K.RESEND),)
        )

    def test_a_resend_in_any_state_is_never_queued_again(self) -> None:
        for state in FollowupState:
            with self.subTest(state):
                letter = _letter(S.BOUNCED, bounced_at=SENT, followups_={K.RESEND: _row(state)})
                self.assertEqual(_due(letter), ())


class ResendDueTest(unittest.TestCase):
    def test_a_day_after_the_bounce(self) -> None:
        self.assertEqual(followups.resend_due(SENT), SENT + timedelta(hours=24))


class SettleTest(unittest.TestCase):
    def test_a_refusal_or_undeliverable_raises_its_counter_and_no_result_none(self) -> None:
        waiting = Standing(state=S.WAITING, deadline_at=DEADLINE)

        self.assertEqual(followups.settle(waiting, S.REFUSED).counted, frozenset({Counter.REFUSED}))
        self.assertEqual(
            followups.settle(waiting, S.UNDELIVERABLE).counted, frozenset({Counter.UNDELIVERABLE})
        )
        self.assertEqual(followups.settle(waiting, S.NO_RESULT).counted, frozenset())
        self.assertEqual(followups.settle(waiting, S.NO_RESULT).state, S.NO_RESULT)

    def test_still_due_at_claim_only_while_the_outcome_still_asks_for_it(self) -> None:
        cases = {
            K.REMINDER: {
                *(S.WAITING, S.RECEIPT, S.ANSWERED, S.EXTENDED, S.DEMAND, S.REBUTTED),
                *(S.REDIRECT, S.REDIRECTED),
            },
            K.REBUTTAL: {S.DEMAND},
            K.RESEND: {S.BOUNCED},
            K.REDIRECT: {S.REDIRECT},
        }
        for kind, open_states in cases.items():
            for state in OutcomeState:
                with self.subTest(kind=kind, state=state):
                    self.assertEqual(followups.still_due(kind, state), state in open_states)


def _raw(*lines: str, body: str = "") -> bytes:
    return ("\r\n".join(lines) + "\r\n\r\n" + body).encode()


def _imap_date(moment: datetime) -> str:
    return moment.strftime("%d-%b-%Y %H:%M:%S +0000")


class FlowTest(SenderTestCase):
    """Covers AE3, AE5, R12-R14: scan, queue and sender together, as cycles run them.

    Erika's three letters are handed over on 17 December 2026; the one to
    ``ca-1000`` gets the replies. GDPR and CCPA put its deadline on Monday
    1 February 2027. Each step names its time; the mail server and the mailbox are
    loopback fakes.
    """

    def setUp(self) -> None:
        super().setUp()
        self.approve()
        sending = self.sender()
        for _ in range(3):
            self.run_pass(sending)
        self.server.messages.clear()
        self.letter_id, self.original_id = self.conn.execute(
            "SELECT id, message_id FROM letter WHERE broker_key = 'ca-1000'"
        ).fetchone()
        # The other two letters are out of the way: only this one needs follow-ups.
        self.conn.execute(
            "UPDATE outcome SET state = 'closed' WHERE letter_id <> ?", (self.letter_id,)
        )
        self.mail: list[FakeMail] = []
        self.imap = FakeImapServer(
            [
                FakeFolder('"[Gmail]/All Mail"', "\\All", self.mail),
                FakeFolder('"[Gmail]/Spam"', "\\Junk", []),
            ],
            Behaviour(),
        ).start()
        self.addCleanup(self.imap.stop)

    def cycle(self, at: datetime) -> int:
        """A cycle at ``at`` whose scan succeeded: scan, then queue; how many were queued."""
        settings = MailboxSettings(
            host="127.0.0.1", port=self.imap.port, user=WORK, password=Secret("x"), address=WORK
        )
        scan.run(self.conn, lambda: settings, factory=plain_imap)
        return followups.queue(self.conn, scan_started=at)

    def send(self, at: datetime, passes: int = 1) -> None:
        self.clock.now = at
        sending = self.sender()
        for _ in range(passes):
            self.run_pass(sending)

    def reply(self, at: datetime, *headers: str, text: str) -> None:
        uid = len(self.mail) + 1
        raw = _raw(
            f"Message-ID: <reply-{uid}@broker.example>",
            "From: Privacy <privacy@broker.example>",
            f"In-Reply-To: {self.original_id}",
            *headers,
            "Content-Type: text/plain; charset=utf-8",
            body=text,
        )
        self.mail.append(FakeMail(uid=uid, internaldate=_imap_date(at), sender="", raw=raw))

    def bounce(self, at: datetime, returned_id: str, status: str, *headers: str) -> None:
        uid = len(self.mail) + 1
        raw = _raw(
            "From: Mail Delivery Subsystem <mailer-daemon@relay.example.org>",
            f"Message-ID: <bounce-{uid}@relay.example.org>",
            "Subject: Delivery Status Notification (Failure)",
            *headers,
            'Content-Type: multipart/report; report-type=delivery-status; boundary="r1"',
            body="\r\n".join(
                [
                    "--r1",
                    "Content-Type: text/plain; charset=utf-8",
                    "",
                    "Your message could not be delivered.",
                    "--r1",
                    "Content-Type: message/delivery-status",
                    "",
                    "Reporting-MTA: dns; relay.example.org",
                    "",
                    "Final-Recipient: rfc822; privacy@broker.example",
                    "Action: failed",
                    f"Status: {status}",
                    "--r1",
                    "Content-Type: text/rfc822-headers",
                    "",
                    f"From: {WORK}",
                    f"Message-ID: {returned_id}",
                    f"References: {self.original_id}",
                    "",
                    "--r1--",
                ]
            ),
        )
        self.mail.append(FakeMail(uid=uid, internaldate=_imap_date(at), sender="", raw=raw))

    def outcome(self) -> str:
        (state,) = self.conn.execute(
            "SELECT state FROM outcome WHERE letter_id = ?", (self.letter_id,)
        ).fetchone()
        return state

    def followups(self) -> list[tuple]:
        return self.conn.execute(
            "SELECT kind, state FROM followup WHERE letter_id = ? ORDER BY id", (self.letter_id,)
        ).fetchall()

    def totals(self) -> dict[str, int]:
        return dict(self.conn.execute("SELECT name, value FROM metric_total"))

    def test_a_form_demand_gets_one_rebuttal_and_a_later_human_demand_is_a_refusal(self) -> None:
        """Covers AE3: an auto-ack five minutes after the rebuttal changes nothing."""
        demand_at = LETTERS_SENT + timedelta(days=1)
        self.reply(demand_at, text="Please use our web form to submit your request.")
        self.assertEqual(self.cycle(demand_at + timedelta(hours=1)), 1)
        rebutted_at = demand_at + timedelta(hours=2)
        self.send(rebutted_at)
        self.reply(
            rebutted_at + timedelta(minutes=5),
            "Auto-Submitted: auto-replied",
            text="Please use our portal.",
        )

        self.assertEqual(self.cycle(rebutted_at + timedelta(hours=1)), 0)
        self.send(rebutted_at + timedelta(hours=1))

        self.assertEqual(len(self.mails()), 1)
        self.assertEqual(self.outcome(), "rebutted")
        self.reply(rebutted_at + timedelta(days=2), text="Please use our web form.")
        self.assertEqual(self.cycle(datetime(2027, 1, 31, 9, 0, tzinfo=UTC)), 0)
        self.assertEqual(self.outcome(), "rebutted")
        self.assertEqual(self.cycle(datetime(2027, 2, 3, 9, 0, tzinfo=UTC)), 0)
        self.assertEqual(self.outcome(), "refused")
        self.assertEqual(self.followups(), [("rebuttal", "sent")])
        self.assertEqual(self.totals(), {"letters_sent": 3, "answered": 1, "refused": 1})

    def test_an_automatic_form_demand_queues_one_rebuttal_and_its_echo_nothing(self) -> None:
        """A broker system's automatic "use our form" gets the one rebuttal; the same
        automatic answer to the rebuttal queues nothing, so no loop starts."""
        demand_at = LETTERS_SENT + timedelta(days=1)
        self.reply(
            demand_at,
            "Auto-Submitted: auto-generated",
            text="Please use our web form to submit your request.",
        )

        self.assertEqual(self.cycle(demand_at + timedelta(hours=1)), 1)
        self.send(demand_at + timedelta(hours=2))
        self.reply(
            demand_at + timedelta(hours=2, minutes=5),
            "Auto-Submitted: auto-generated",
            text="Please use our web form to submit your request.",
        )
        self.assertEqual(self.cycle(demand_at + timedelta(hours=3)), 0)

        self.assertEqual(self.outcome(), "rebutted")
        self.assertEqual(self.followups(), [("rebuttal", "sent")])

    def redirect_to(self) -> str | None:
        (address,) = self.conn.execute(
            "SELECT redirect_to FROM letter WHERE id = ?", (self.letter_id,)
        ).fetchone()
        return address

    def learned(self) -> list[tuple]:
        return self.conn.execute("SELECT broker_key, address FROM broker_address").fetchall()

    def test_a_redirect_on_the_broker_domain_sends_the_letter_there_once(self) -> None:
        asked_at = LETTERS_SENT + timedelta(days=1)
        self.reply(asked_at, text="Please send your request to DSAR@01advertising.com.")

        self.assertEqual(self.cycle(asked_at + timedelta(hours=1)), 1)
        self.assertEqual(self.outcome(), "redirect")
        self.assertEqual(self.redirect_to(), "dsar@01advertising.com")
        self.assertEqual(self.learned(), [("ca-1000", "dsar@01advertising.com")])
        self.send(asked_at + timedelta(hours=2))

        (mail,) = self.mails()
        self.assertEqual(mail["To"], "dsar@01advertising.com")
        self.assertEqual(mail["In-Reply-To"], self.original_id)
        reference = self.conn.execute(
            "SELECT reference FROM letter WHERE id = ?", (self.letter_id,)
        ).fetchone()[0]
        self.assertIn(f"[DBS-{reference}]", mail["Subject"])
        body = mail.get_content()
        self.assertIn("As asked in your reply, I am sending my request to this address.", body)
        self.assertIn("Erika Muster", body)
        self.assertEqual(self.outcome(), "redirected")
        self.assertEqual(self.followups(), [("redirect", "sent")])

    def test_the_same_redirect_again_queues_nothing_more(self) -> None:
        asked_at = LETTERS_SENT + timedelta(days=1)
        text = "This mailbox is not monitored. Please send your request to dsar@01advertising.com."
        self.reply(asked_at, "Auto-Submitted: auto-generated", text=text)
        self.cycle(asked_at + timedelta(hours=1))
        self.send(asked_at + timedelta(hours=2))
        self.reply(asked_at + timedelta(hours=3), "Auto-Submitted: auto-replied", text=text)

        self.assertEqual(self.cycle(asked_at + timedelta(hours=4)), 0)
        self.assertEqual(self.outcome(), "redirected")
        self.assertEqual(self.followups(), [("redirect", "sent")])

    def test_later_mail_about_the_letter_goes_to_the_named_address(self) -> None:
        asked_at = LETTERS_SENT + timedelta(days=1)
        self.reply(asked_at, text="Please send your request to dsar@01advertising.com.")
        self.cycle(asked_at + timedelta(hours=1))
        self.send(asked_at + timedelta(hours=2))
        self.server.messages.clear()
        # The deadline of 1 February 2027 still counts from the first letter.
        late = datetime(2027, 2, 2, 10, tzinfo=UTC)

        self.assertEqual(self.cycle(late), 1)
        self.send(late + timedelta(hours=1))

        self.assertEqual(self.mailed_to(), ["dsar@01advertising.com"])
        self.assertEqual(self.followups(), [("redirect", "sent"), ("reminder", "sent")])

    def test_a_redirect_to_another_domain_waits_for_the_owner(self) -> None:
        asked_at = LETTERS_SENT + timedelta(days=1)
        self.reply(asked_at, text="Please send your request to privacy@other-company.example.")

        self.assertEqual(self.cycle(asked_at + timedelta(hours=1)), 0)

        self.assertEqual(self.outcome(), "redirect")
        self.assertIsNone(self.redirect_to())
        self.assertEqual(self.learned(), [])
        self.assertEqual(self.followups(), [])

    def test_a_form_demand_beside_an_address_on_another_domain_gets_the_rebuttal(self) -> None:
        asked_at = LETTERS_SENT + timedelta(days=1)
        self.reply(
            asked_at,
            text="Please use our web form or send your request to privacy@other-company.example.",
        )

        self.assertEqual(self.cycle(asked_at + timedelta(hours=1)), 1)

        self.assertEqual(self.outcome(), "demand")
        self.assertEqual(self.followups(), [("rebuttal", "queued")])

    def test_a_demand_after_a_redirect_the_owner_must_check_gets_the_rebuttal(self) -> None:
        asked_at = LETTERS_SENT + timedelta(days=1)
        self.reply(asked_at, text="Please send your request to privacy@other-company.example.")
        self.cycle(asked_at + timedelta(hours=1))
        self.reply(asked_at + timedelta(hours=2), text="Please use our web form.")

        self.assertEqual(self.cycle(asked_at + timedelta(hours=3)), 1)
        self.assertEqual(self.outcome(), "demand")

    def test_an_auto_reply_marked_bulk_that_asks_for_a_form_gets_the_rebuttal(self) -> None:
        asked_at = LETTERS_SENT + timedelta(days=1)
        self.reply(
            asked_at,
            "Auto-Submitted: auto-replied",
            "Precedence: bulk",
            text="Your email was not processed. Please use the form to file a request.",
        )

        self.assertEqual(self.cycle(asked_at + timedelta(hours=1)), 1)

        self.assertEqual(self.outcome(), "demand")
        self.assertEqual(self.followups(), [("rebuttal", "queued")])

    def test_a_newsletter_marked_bulk_that_asks_for_a_form_is_only_an_answer(self) -> None:
        asked_at = LETTERS_SENT + timedelta(days=1)
        self.reply(asked_at, "Precedence: bulk", text="Please use the form to file a request.")

        self.assertEqual(self.cycle(asked_at + timedelta(hours=1)), 0)

        self.assertEqual(self.outcome(), "answered")
        self.assertEqual(self.followups(), [])

    def test_a_redirect_in_bulk_mail_is_only_an_answer(self) -> None:
        asked_at = LETTERS_SENT + timedelta(days=1)
        self.reply(
            asked_at,
            "List-Unsubscribe: <mailto:leave@01advertising.com>",
            text="Please send your request to dsar@01advertising.com.",
        )

        self.assertEqual(self.cycle(asked_at + timedelta(hours=1)), 0)

        self.assertEqual(self.outcome(), "answered")
        self.assertIsNone(self.redirect_to())

    def test_a_named_address_that_bounces_is_forgotten(self) -> None:
        asked_at = LETTERS_SENT + timedelta(days=1)
        self.reply(asked_at, text="Please send your request to dsar@01advertising.com.")
        self.cycle(asked_at + timedelta(hours=1))
        self.send(asked_at + timedelta(hours=2))
        (redirect_id,) = self.conn.execute(
            "SELECT message_id FROM followup WHERE kind = 'redirect'"
        ).fetchone()
        self.bounce(asked_at + timedelta(hours=3), redirect_id, "5.1.1")

        self.cycle(asked_at + timedelta(hours=4))

        self.assertIsNone(self.redirect_to())
        self.assertEqual(self.learned(), [])
        self.server.messages.clear()
        late = datetime(2027, 2, 2, 10, tzinfo=UTC)
        self.assertEqual(self.cycle(late), 1)
        self.send(late + timedelta(hours=1))
        self.assertEqual(self.mailed_to(), [self.addresses["ca-1000"]])

    def test_a_demand_only_in_bulk_mail_queues_no_rebuttal(self) -> None:
        self.reply(
            LETTERS_SENT + timedelta(days=1),
            "List-Unsubscribe: <mailto:leave@broker.example>",
            text="Please use our web form to submit your request.",
        )

        self.assertEqual(self.cycle(LETTERS_SENT + timedelta(days=2)), 0)

        self.assertEqual(self.outcome(), "answered")
        self.assertEqual(self.followups(), [])

    def test_a_bounce_for_a_gone_address_ends_undeliverable_without_a_resend(self) -> None:
        """Covers AE5."""
        self.bounce(LETTERS_SENT + timedelta(hours=1), self.original_id, "5.1.1")

        self.assertEqual(self.cycle(LETTERS_SENT + timedelta(days=2)), 0)

        self.assertEqual(self.outcome(), "undeliverable")
        self.assertEqual(self.followups(), [])
        self.assertEqual(self.totals(), {"letters_sent": 3, "undeliverable": 1})

    def test_a_full_mailbox_gets_one_resend_a_day_later_and_its_bounce_ends_it(self) -> None:
        """Covers AE5: a second bounce ends undeliverable, and no third mail follows."""
        bounced_at = LETTERS_SENT + timedelta(hours=1)
        self.bounce(bounced_at, self.original_id, "5.2.2")

        self.assertEqual(self.cycle(bounced_at + timedelta(hours=23)), 0)
        self.assertEqual(self.cycle(bounced_at + timedelta(hours=24)), 1)
        self.send(bounced_at + timedelta(hours=25))

        [resend] = self.mails()
        self.assertEqual(self.outcome(), "waiting")
        self.bounce(bounced_at + timedelta(days=2), resend["Message-ID"], "5.2.2")
        self.cycle(bounced_at + timedelta(days=3))
        self.send(bounced_at + timedelta(days=3), passes=3)
        self.assertEqual(self.cycle(datetime(2027, 3, 1, 9, 0, tzinfo=UTC)), 0)

        self.assertEqual(self.outcome(), "undeliverable")
        self.assertEqual(self.followups(), [("resend", "sent")])
        self.assertEqual(len(self.mails()), 1)
        self.assertEqual(self.totals(), {"letters_sent": 3, "undeliverable": 1})

    def test_a_bounce_report_marked_auto_submitted_still_queues_the_resend(self) -> None:
        bounced_at = LETTERS_SENT + timedelta(hours=1)
        self.bounce(bounced_at, self.original_id, "5.2.2", "Auto-Submitted: auto-replied")

        self.assertEqual(self.cycle(bounced_at + timedelta(days=1)), 1)

        self.assertEqual(self.followups(), [("resend", "queued")])

    def test_a_deletion_between_queue_and_claim_cancels_the_reminder(self) -> None:
        due_at = datetime(2027, 2, 2, 10, 0, tzinfo=UTC)
        self.assertEqual(self.cycle(due_at), 1)
        self.reply(due_at + timedelta(hours=1), text="We have deleted your personal data.")
        self.cycle(due_at + timedelta(hours=2))

        self.send(due_at + timedelta(hours=3))

        self.assertEqual(self.server.messages, [])
        self.assertEqual(self.followups(), [])
        self.assertEqual(self.outcome(), "deleted")

    def test_a_withdrawn_approval_queues_no_follow_up_until_the_next_approval(self) -> None:
        """R16: withdrawing stops reminders, rebuttals and resends until the owner approves."""
        due_at = datetime(2027, 2, 2, 10, 0, tzinfo=UTC)
        approval.withdraw_owned(self.conn, A, self.erika)

        self.assertEqual(self.cycle(due_at), 0)
        self.assertEqual(self.followups(), [])

        # Nothing is left to approve, yet the owner's next approval switches follow-ups on.
        review = approval.review_owned(self.conn, A, self.erika, now=due_at, smtp=self.settings())
        approval.approve_owned(
            self.conn, A, self.erika, review.digest, now=due_at, work_mailbox=WORK
        )
        self.assertEqual(self.cycle(due_at + timedelta(hours=1)), 1)

    def test_a_person_is_paused_from_the_withdrawal_until_the_next_approval(self) -> None:
        """R16: the sender asks this for one person instead of reading every letter."""
        self.assertFalse(followups.person_paused(self.conn, self.erika))
        approval.withdraw_owned(self.conn, A, self.erika)

        self.assertTrue(followups.person_paused(self.conn, self.erika))
        self.assertFalse(followups.person_paused(self.conn, self.erika + 1000))

    def test_a_follow_up_queued_before_a_withdrawal_never_goes_out(self) -> None:
        due_at = datetime(2027, 2, 2, 10, 0, tzinfo=UTC)
        self.assertEqual(self.cycle(due_at), 1)
        approval.withdraw_owned(self.conn, A, self.erika)

        self.send(due_at + timedelta(hours=1))

        self.assertEqual(self.server.messages, [])
        self.assertEqual(self.followups(), [])

    def test_a_refused_reminder_is_never_retried_and_no_result_follows_on_its_timer(self) -> None:
        due_at = datetime(2027, 2, 2, 10, 0, tzinfo=UTC)
        self.assertEqual(self.cycle(due_at), 1)
        self.server.script = Script(replies={Step.CONTENT: "550 5.7.0"})
        self.send(due_at + timedelta(hours=1))
        self.server.script = Script()

        self.assertEqual(self.cycle(due_at + timedelta(days=13)), 0)
        self.send(due_at + timedelta(days=13), passes=3)
        self.assertEqual(self.outcome(), "waiting")
        self.cycle(due_at + timedelta(days=14))

        self.assertEqual(self.outcome(), "no_result")
        self.assertEqual(self.followups(), [("reminder", "refused")])
        self.assertEqual(self.server.messages, [])


if __name__ == "__main__":
    unittest.main()
