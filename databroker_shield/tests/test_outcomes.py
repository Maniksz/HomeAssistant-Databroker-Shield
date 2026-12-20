"""Tests for the outcome fold: a letter's stored standing plus new events, in arrival order."""

import unittest
from datetime import UTC, datetime, timedelta

from databroker_shield import outcomes
from databroker_shield.letters import LawPart
from databroker_shield.metrics import Counter
from databroker_shield.outcomes import Answer, FollowupRefused, FollowupSent, Standing, Terms
from databroker_shield.requests import FollowupKind, OutcomeState, ReplyClass
from databroker_shield.upstream import Law

SENT = datetime(2027, 3, 5, 9, 0, tzinfo=UTC)
TERMS = Terms(
    deadline=datetime(2027, 4, 5, 9, 0, tzinfo=UTC), extended=datetime(2027, 6, 7, 9, 0, tzinfo=UTC)
)
S = OutcomeState
C = ReplyClass


def _day(days: int) -> datetime:
    return SENT + timedelta(days=days)


def _in(state: OutcomeState, **fields) -> Standing:
    return Standing(state=state, deadline_at=TERMS.deadline, **fields)


def _fold(standing: Standing, *events: outcomes.Event) -> Standing:
    return outcomes.fold(standing, events, terms=TERMS)


def _reply(reply_class: ReplyClass, day: int = 1, about: FollowupKind | None = None) -> Answer:
    return Answer(at=_day(day), reply_class=reply_class, followup=about)


class TermsTest(unittest.TestCase):
    def test_terms_are_the_legal_deadline_and_the_one_an_extension_moves_it_to(self) -> None:
        law = Law(
            name="GDPR request",
            text="I ask you to delete my data.",
            regulator_name=None,
            regulator_route="",
            deadline_days=30,
        )

        terms = outcomes.terms([LawPart(key="gdpr", law=law)], SENT)

        self.assertEqual(terms, TERMS)

    def test_a_new_letter_waits_for_its_legal_deadline(self) -> None:
        self.assertEqual(
            outcomes.waiting(TERMS),
            Standing(state=S.WAITING, deadline_at=TERMS.deadline),
        )


class OverdueFromTest(unittest.TestCase):
    def test_from_the_end_of_the_grace_day_unless_final(self) -> None:
        for state in S:
            with self.subTest(state=state):
                expected = None if state in outcomes.FINAL else TERMS.deadline + timedelta(days=1)
                self.assertEqual(outcomes.overdue_from(state, TERMS.deadline), expected)


class ReplyTest(unittest.TestCase):
    """Covers R9 and KTD4: class to outcome, following the plan's state diagram."""

    def test_each_class_moves_a_waiting_letter(self) -> None:
        expected = {
            C.RECEIPT: S.RECEIPT,
            C.ANSWERED: S.ANSWERED,
            C.EXTENSION: S.EXTENDED,
            C.DEMAND: S.DEMAND,
            C.REFUSED: S.REFUSED,
            C.DELETED: S.DELETED,
            C.NO_DATA: S.NO_DATA,
            C.BOUNCE_GONE: S.UNDELIVERABLE,
            C.BOUNCE_OTHER: S.BOUNCED,
        }
        for reply_class, state in expected.items():
            with self.subTest(reply_class):
                self.assertEqual(_fold(_in(S.WAITING), _reply(reply_class)).state, state)

    def test_a_human_answer_and_each_final_kind_raise_their_counter_once(self) -> None:
        expected = {
            C.RECEIPT: set(),
            C.ANSWERED: {Counter.ANSWERED},
            C.EXTENSION: {Counter.ANSWERED},
            C.DEMAND: {Counter.ANSWERED},
            C.REFUSED: {Counter.ANSWERED, Counter.REFUSED},
            C.DELETED: {Counter.ANSWERED, Counter.DELETED},
            C.NO_DATA: {Counter.ANSWERED, Counter.NO_DATA},
            C.BOUNCE_GONE: {Counter.UNDELIVERABLE},
            C.BOUNCE_OTHER: set(),
        }
        for reply_class, counters in expected.items():
            with self.subTest(reply_class):
                self.assertEqual(_fold(_in(S.WAITING), _reply(reply_class)).counted, counters)

    def test_counted_flags_are_kept_and_never_raised_twice(self) -> None:
        counted = frozenset({Counter.ANSWERED, Counter.DELETED})

        folded = _fold(_in(S.ANSWERED, counted=frozenset({Counter.ANSWERED})), _reply(C.DELETED))
        again = _fold(folded, _reply(C.DELETED, day=3), _reply(C.ANSWERED, day=4))

        self.assertEqual(folded.counted, counted)
        self.assertEqual(again.counted, counted)

    def test_deleted_then_receipt_stays_deleted(self) -> None:
        self.assertEqual(
            _fold(_in(S.WAITING), _reply(C.DELETED, 1), _reply(C.RECEIPT, 2)).state, S.DELETED
        )

    def test_events_fold_in_arrival_order_whatever_order_they_come_in(self) -> None:
        self.assertEqual(
            _fold(_in(S.WAITING), _reply(C.ANSWERED, 3), _reply(C.RECEIPT, 2)).state, S.ANSWERED
        )

    def test_the_first_success_stays(self) -> None:
        self.assertEqual(
            _fold(_in(S.WAITING), _reply(C.NO_DATA, 1), _reply(C.DELETED, 2)).state, S.NO_DATA
        )

    def test_a_late_success_upgrades_every_other_state(self) -> None:
        for state in set(S) - {S.DELETED, S.NO_DATA}:
            with self.subTest(state):
                self.assertEqual(_fold(_in(state), _reply(C.DELETED)).state, S.DELETED)

    def test_a_final_state_keeps_every_other_class(self) -> None:
        final = (S.REFUSED, S.NO_RESULT, S.UNDELIVERABLE, S.CLOSED)
        for state in final:
            for reply_class in set(C) - {C.DELETED, C.NO_DATA}:
                with self.subTest(state=state, reply_class=reply_class):
                    self.assertEqual(_fold(_in(state), _reply(reply_class)).state, state)

    def test_closed_with_a_late_receipt_stays_closed_and_a_late_deleted_upgrades(self) -> None:
        self.assertEqual(_fold(_in(S.CLOSED), _reply(C.RECEIPT)).state, S.CLOSED)
        self.assertEqual(_fold(_in(S.CLOSED), _reply(C.DELETED)).state, S.DELETED)

    def test_a_receipt_never_takes_back_an_answer(self) -> None:
        for state in (S.ANSWERED, S.EXTENDED, S.DEMAND, S.REBUTTED, S.REMINDED, S.BOUNCED):
            with self.subTest(state):
                self.assertEqual(_fold(_in(state), _reply(C.RECEIPT)).state, state)

    def test_an_unsure_answer_follows_only_waiting_or_a_receipt(self) -> None:
        for state in (S.WAITING, S.RECEIPT):
            with self.subTest(state):
                self.assertEqual(_fold(_in(state), _reply(C.ANSWERED)).state, S.ANSWERED)
        for state in (S.EXTENDED, S.DEMAND, S.REBUTTED, S.REMINDED):
            with self.subTest(state):
                self.assertEqual(_fold(_in(state), _reply(C.ANSWERED)).state, state)

    def test_a_demand_follows_an_answer_or_an_extension_and_waits_for_the_rebuttal(self) -> None:
        for state in (S.WAITING, S.RECEIPT, S.ANSWERED, S.EXTENDED):
            with self.subTest(state):
                self.assertEqual(_fold(_in(state), _reply(C.DEMAND)).state, S.DEMAND)
        # A demand after the rebuttal is U7's deadline rule, not an instant change.
        self.assertEqual(_fold(_in(S.REBUTTED), _reply(C.DEMAND)).state, S.REBUTTED)

    def test_a_refusal_ends_a_letter_before_any_demand_or_reminder(self) -> None:
        for state in (S.WAITING, S.RECEIPT, S.ANSWERED, S.EXTENDED):
            with self.subTest(state):
                self.assertEqual(_fold(_in(state), _reply(C.REFUSED)).state, S.REFUSED)
        for state in (S.DEMAND, S.REBUTTED, S.REMINDED):
            with self.subTest(state):
                self.assertEqual(_fold(_in(state), _reply(C.REFUSED)).state, state)


class ExtensionTest(unittest.TestCase):
    """Covers R10: an extension before the deadline moves it once."""

    def test_an_extension_before_the_deadline_moves_it(self) -> None:
        folded = _fold(_in(S.RECEIPT), _reply(C.EXTENSION, day=20))

        self.assertEqual(
            folded,
            Standing(
                state=S.EXTENDED,
                deadline_at=TERMS.extended,
                extended=True,
                counted=frozenset({Counter.ANSWERED}),
            ),
        )

    def test_an_extension_at_or_after_the_deadline_is_only_an_answer(self) -> None:
        late = Answer(at=TERMS.deadline, reply_class=C.EXTENSION)

        folded = _fold(_in(S.WAITING), late)

        self.assertEqual(
            (folded.state, folded.deadline_at, folded.extended), (S.ANSWERED, TERMS.deadline, False)
        )

    def test_a_second_extension_changes_nothing(self) -> None:
        extended = _fold(_in(S.WAITING), _reply(C.EXTENSION, day=2))

        self.assertEqual(_fold(extended, _reply(C.EXTENSION, day=3)), extended)


class BounceTest(unittest.TestCase):
    """Covers R13 and KTD4: a bounce of the original, of the resend, and of other follow-ups."""

    def test_a_second_hard_bounce_before_the_resend_keeps_it_bounced_or_ends_it(self) -> None:
        self.assertEqual(_fold(_in(S.BOUNCED), _reply(C.BOUNCE_OTHER)).state, S.BOUNCED)
        self.assertEqual(_fold(_in(S.BOUNCED), _reply(C.BOUNCE_GONE)).state, S.UNDELIVERABLE)

    def test_a_bounce_of_the_resend_is_undeliverable(self) -> None:
        for reply_class in (C.BOUNCE_OTHER, C.BOUNCE_GONE):
            with self.subTest(reply_class):
                folded = _fold(
                    _in(S.WAITING, resent=True), _reply(reply_class, about=FollowupKind.RESEND)
                )
                self.assertEqual(folded.state, S.UNDELIVERABLE)
                self.assertEqual(folded.counted, {Counter.UNDELIVERABLE})

    def test_a_late_bounce_of_the_original_after_the_resend_changes_nothing(self) -> None:
        for reply_class in (C.BOUNCE_OTHER, C.BOUNCE_GONE):
            with self.subTest(reply_class):
                resent = _in(S.WAITING, resent=True)
                self.assertEqual(_fold(resent, _reply(reply_class)), resent)

    def test_the_resend_event_then_a_late_original_bounce_stays_waiting(self) -> None:
        folded = _fold(
            _in(S.WAITING),
            _reply(C.BOUNCE_OTHER, day=1),
            FollowupSent(at=_day(2), kind=FollowupKind.RESEND),
            _reply(C.BOUNCE_OTHER, day=3),
        )

        self.assertEqual((folded.state, folded.resent), (S.WAITING, True))

    def test_a_bounce_of_a_reminder_or_rebuttal_changes_nothing(self) -> None:
        for kind in (FollowupKind.REMINDER, FollowupKind.REBUTTAL):
            with self.subTest(kind):
                self.assertEqual(
                    _fold(_in(S.REMINDED), _reply(C.BOUNCE_GONE, about=kind)).state, S.REMINDED
                )

    def test_a_bounce_after_the_broker_answered_changes_nothing(self) -> None:
        for state in (S.RECEIPT, S.ANSWERED, S.DEMAND):
            with self.subTest(state):
                self.assertEqual(_fold(_in(state), _reply(C.BOUNCE_GONE)).state, state)


class FollowupEventTest(unittest.TestCase):
    """The events U7 feeds in when a follow-up is handed over or refused."""

    def test_a_handed_over_rebuttal_rebuts_a_demand(self) -> None:
        folded = _fold(_in(S.DEMAND), FollowupSent(at=_day(5), kind=FollowupKind.REBUTTAL))

        self.assertEqual((folded.state, folded.rebutted_at), (S.REBUTTED, _day(5)))

    def test_a_handed_over_reminder_reminds_an_open_letter(self) -> None:
        for state in (S.WAITING, S.RECEIPT, S.ANSWERED, S.EXTENDED, S.REBUTTED):
            with self.subTest(state):
                folded = _fold(_in(state), FollowupSent(at=_day(40), kind=FollowupKind.REMINDER))
                self.assertEqual((folded.state, folded.reminded_at), (S.REMINDED, _day(40)))

    def test_a_reminder_after_a_success_keeps_the_success_and_records_the_time(self) -> None:
        folded = _fold(_in(S.DELETED), FollowupSent(at=_day(40), kind=FollowupKind.REMINDER))

        self.assertEqual((folded.state, folded.reminded_at), (S.DELETED, _day(40)))

    def test_a_handed_over_resend_waits_again(self) -> None:
        folded = _fold(_in(S.BOUNCED), FollowupSent(at=_day(2), kind=FollowupKind.RESEND))

        self.assertEqual((folded.state, folded.resent), (S.WAITING, True))

    def test_a_refused_resend_is_undeliverable_and_other_refusals_keep_the_timer(self) -> None:
        refused = _fold(_in(S.BOUNCED), FollowupRefused(at=_day(2), kind=FollowupKind.RESEND))
        reminder = _fold(_in(S.ANSWERED), FollowupRefused(at=_day(40), kind=FollowupKind.REMINDER))

        self.assertEqual(
            (refused.state, refused.counted), (S.UNDELIVERABLE, {Counter.UNDELIVERABLE})
        )
        self.assertEqual(reminder, _in(S.ANSWERED))


if __name__ == "__main__":
    unittest.main()
