"""Tests for the metrics: counters that never go down and gauges over current letters.

``metrics.readings`` is pure: letter facts, the stored totals and an instant in,
every metric value and each person's counts out. ``ha_store.read_metrics``
reads the facts from the database, and the sensors come from
``ha_state.desired_states`` over the snapshot, so the database tests run the
whole way from rows to sensor states.
"""

import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from databroker_shield import followups, metrics, people, store
from databroker_shield.ha_state import desired_states
from databroker_shield.ha_store import read_metrics, read_snapshot
from databroker_shield.metrics import Counter, Gauge, LetterCounts, LetterFacts, Tally
from databroker_shield.outcomes import Answer
from databroker_shield.requests import OutcomeState, ReplyClass
from tests.upstream_fixture import sync_fixture

S = OutcomeState
SENT = datetime(2027, 3, 5, 9, 0, tzinfo=UTC)
DEADLINE = datetime(2027, 4, 5, 9, 0, tzinfo=UTC)
"""GDPR: same day next month; a Monday."""
OVERDUE_FROM = DEADLINE + timedelta(days=1)
"""One grace day after the deadline."""
BEFORE = DEADLINE - timedelta(days=1)
AFTER = OVERDUE_FROM + timedelta(days=1)
NO_TOTALS: dict[str, int] = {}


def _letter(
    *,
    person_id: int = 1,
    state: OutcomeState = S.WAITING,
    deadline: datetime = DEADLINE,
    answered_after: timedelta | None = None,
    final: bool = False,
) -> LetterFacts:
    return LetterFacts(
        person_id=person_id,
        state=state,
        deadline_at=deadline,
        overdue_from=None if final else deadline + timedelta(days=1),
        handed_over_at=SENT,
        answered_at=None if answered_after is None else SENT + answered_after,
    )


def _values(*letters: LetterFacts, now: datetime = BEFORE, totals=NO_TOTALS):
    return metrics.readings(letters, totals, now).values


class AnswerRateTest(unittest.TestCase):
    """Covers R20 and KTD11: answered letters over letters answered or past their deadline."""

    def test_the_rate_is_unknown_without_a_letter_answered_or_past_its_deadline(self) -> None:
        self.assertIsNone(_values()[Gauge.ANSWER_RATE])
        self.assertIsNone(_values(_letter(), _letter())[Gauge.ANSWER_RATE])

    def test_one_answered_of_two_past_their_deadline_is_fifty(self) -> None:
        answered = _letter(answered_after=timedelta(days=3))

        self.assertEqual(_values(answered, _letter(), now=AFTER)[Gauge.ANSWER_RATE], 50)

    def test_three_answered_before_their_deadline_are_a_hundred_at_once(self) -> None:
        letters = [_letter(answered_after=timedelta(days=days)) for days in (1, 2, 3)]

        self.assertEqual(_values(*letters, _letter())[Gauge.ANSWER_RATE], 100)

    def test_a_letter_counts_as_past_its_deadline_from_the_deadline_itself(self) -> None:
        answered = _letter(answered_after=timedelta(days=3))
        late = _letter()

        self.assertEqual(
            _values(answered, late, now=DEADLINE - timedelta(seconds=1))[Gauge.ANSWER_RATE], 100
        )
        self.assertEqual(_values(answered, late, now=DEADLINE)[Gauge.ANSWER_RATE], 50)

    def test_the_rate_keeps_one_decimal(self) -> None:
        answered = _letter(answered_after=timedelta(days=3))

        self.assertEqual(
            _values(answered, _letter(), _letter(), now=AFTER)[Gauge.ANSWER_RATE], 33.3
        )


class MedianTest(unittest.TestCase):
    def test_the_median_of_answers_after_3_10_and_40_days_is_10(self) -> None:
        letters = [_letter(answered_after=timedelta(days=days)) for days in (40, 3, 10)]

        self.assertEqual(_values(*letters, _letter())[Gauge.MEDIAN_DAYS_TO_ANSWER], 10)

    def test_the_median_is_unknown_without_an_answer(self) -> None:
        self.assertIsNone(_values(_letter(), now=AFTER)[Gauge.MEDIAN_DAYS_TO_ANSWER])

    def test_the_median_keeps_one_decimal_of_a_day(self) -> None:
        letters = [_letter(answered_after=timedelta(hours=hours)) for hours in (30, 44)]

        self.assertEqual(_values(*letters)[Gauge.MEDIAN_DAYS_TO_ANSWER], 1.5)


class OverdueTest(unittest.TestCase):
    def test_overdue_is_unknown_without_letters_and_zero_while_none_is_late(self) -> None:
        self.assertIsNone(_values(now=AFTER)[Gauge.OVERDUE])
        self.assertEqual(_values(_letter(), now=DEADLINE)[Gauge.OVERDUE], 0)

    def test_a_letter_is_overdue_from_the_end_of_its_grace_day(self) -> None:
        letter = _letter()

        self.assertEqual(_values(letter, now=OVERDUE_FROM - timedelta(seconds=1))[Gauge.OVERDUE], 0)
        self.assertEqual(_values(letter, now=OVERDUE_FROM)[Gauge.OVERDUE], 1)

    def test_a_final_letter_is_never_overdue(self) -> None:
        self.assertEqual(_values(_letter(state=S.DELETED, final=True), now=AFTER)[Gauge.OVERDUE], 0)


class NextChangeTest(unittest.TestCase):
    """The gauges move with the clock at a deadline and at the end of a grace day."""

    def test_the_next_change_is_the_next_deadline_or_end_of_a_grace_day(self) -> None:
        early = _letter(deadline=DEADLINE - timedelta(days=5))
        final = _letter(deadline=DEADLINE, final=True)
        letters = (early, final)

        self.assertIsNone(metrics.next_change((), BEFORE))
        self.assertEqual(metrics.next_change(letters, SENT), early.deadline_at)
        self.assertEqual(metrics.next_change(letters, early.deadline_at), early.overdue_from)
        self.assertEqual(metrics.next_change(letters, early.overdue_from), DEADLINE)
        self.assertIsNone(metrics.next_change(letters, DEADLINE))


class CounterTest(unittest.TestCase):
    def test_counters_come_from_the_stored_totals_and_a_missing_one_is_zero(self) -> None:
        values = _values(totals={"letters_sent": 7, "deleted": 2})

        self.assertEqual(
            [values[counter] for counter in (Tally.LETTERS_SENT, Counter.DELETED)], [7, 2]
        )
        self.assertEqual(values[Counter.ANSWERED], 0)
        self.assertEqual(values[Tally.REMINDERS_SENT], 0)

    def test_every_metric_has_a_value(self) -> None:
        self.assertEqual(set(_values()), set(metrics.SPECS))


class PersonCountsTest(unittest.TestCase):
    """Covers R19: the person sensor's counts over that person's current letters."""

    def test_each_person_counts_its_own_letters(self) -> None:
        letters = (
            _letter(state=S.DELETED, answered_after=timedelta(days=2), final=True),
            _letter(state=S.NO_DATA, answered_after=timedelta(days=2), final=True),
            _letter(state=S.REFUSED, answered_after=timedelta(days=2), final=True),
            _letter(state=S.UNDELIVERABLE, final=True),
            _letter(state=S.NO_RESULT, final=True),
            _letter(state=S.REMINDED),
            _letter(person_id=2, state=S.ANSWERED, answered_after=timedelta(days=1)),
        )

        persons = metrics.readings(letters, NO_TOTALS, AFTER).persons

        self.assertEqual(
            persons,
            {
                1: LetterCounts(
                    answered=3,
                    deleted=1,
                    no_data=1,
                    refused=1,
                    undeliverable=1,
                    no_result=1,
                    overdue=1,
                ),
                2: LetterCounts(answered=1, overdue=1),
            },
        )


class StoredLettersTestCase(unittest.TestCase):
    """A synced database where owner A has Erika and nothing was sent yet."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.conn = store.connect(Path(directory.name) / "test.sqlite3")
        self.addCleanup(self.conn.close)
        sync_fixture(self.conn, now=SENT)
        self.records = store.load_current(self.conn)
        self.owner = people.parse_ha_user(["sentinel-user-a"])
        self.erika = people.add_owned_person(
            self.conn, self.owner, "Erika Muster", people.parse_email("erika@example.org"), now=SENT
        )

    def letter(self, broker_key: str) -> int:
        """A GDPR letter handed over at ``SENT``, waiting for its deadline."""
        with store.transaction(self.conn):
            letter_id = self.conn.execute(
                "INSERT INTO letter (person_id, broker_key, recipient, sender, laws, reference,"
                " message_id, state, created_at, sent_at)"
                " VALUES (?, ?, 'privacy@broker.example', 'shield@mail.example.org',"
                " '[\"gdpr\"]', ?, ?, 'sent', ?, ?)",
                (
                    self.erika,
                    broker_key,
                    f"DBS-SENTINEL-{broker_key}",
                    f"<{broker_key}.sentinel@mail.example.org>",
                    store.utc_iso(SENT),
                    store.utc_iso(SENT),
                ),
            ).lastrowid
            assert letter_id is not None
            followups.handed_over(self.conn, letter_id, self.records)
        return letter_id

    def reply(self, letter_id: int, reply_class: ReplyClass, at: datetime) -> None:
        """A reply ledgered and folded into its letter's outcome, as the scan stores one."""
        with store.transaction(self.conn):
            (count,) = self.conn.execute("SELECT count(*) FROM reply").fetchone()
            self.conn.execute(
                "INSERT INTO reply (id_sha, letter_id, class, folder_role, received_at)"
                " VALUES (?, ?, ?, 'main', ?)",
                (f"{count + 1:064x}", letter_id, reply_class.value, store.utc_iso(at)),
            )
            answer = Answer(at=at, reply_class=reply_class)
            followups.apply(self.conn, letter_id, [answer], self.records)

    def sensors(self, now: datetime = AFTER) -> dict[str, str]:
        snapshot = read_snapshot(
            self.conn,
            mailbox_address=None,
            last_cycle=None,
            now=now,
            sending_configured=True,
            login_refused=False,
        )
        return {key: state.state for key, state in desired_states(snapshot).items()}


class StoredLettersTest(StoredLettersTestCase):
    def test_deleting_a_person_leaves_every_counter_sensor_unchanged(self) -> None:
        """Covers AE7."""
        for broker_key in ("ca-1000", "ca-1002"):
            metrics.bump(self.conn, Tally.LETTERS_SENT)
            self.reply(self.letter(broker_key), ReplyClass.DELETED, SENT + timedelta(days=2))
        counters = [metrics.entity_id(m) for m in metrics.SPECS if not isinstance(m, Gauge)]
        before = self.sensors()

        people.delete_owned_person(self.conn, self.owner, self.erika)

        after = self.sensors()
        self.assertEqual(
            {key: before[key] for key in counters},
            {
                "sensor.databroker_shield_letters_sent": "2",
                "sensor.databroker_shield_answered": "2",
                "sensor.databroker_shield_deleted": "2",
                "sensor.databroker_shield_no_data": "0",
                "sensor.databroker_shield_refused": "0",
                "sensor.databroker_shield_undeliverable": "0",
                "sensor.databroker_shield_reminders_sent": "0",
            },
        )
        self.assertEqual({key: after[key] for key in counters}, {k: before[k] for k in counters})
        self.assertEqual(after["sensor.databroker_shield_answer_rate"], "unknown")

    def test_a_letter_counts_as_answered_exactly_when_its_outcome_counts_it(self) -> None:
        """The gauges and the ``answered`` counter agree on which replies a person wrote."""
        for reply_class in ReplyClass:
            with self.subTest(reply_class):
                letter_id = self.letter("ca-1000")
                self.reply(letter_id, reply_class, SENT + timedelta(days=4))
                (counted,) = self.conn.execute(
                    "SELECT counted_answered FROM outcome WHERE letter_id = ?", (letter_id,)
                ).fetchone()

                found = read_metrics(self.conn, BEFORE)

                self.assertEqual(found.persons[self.erika].answered, counted)
                median = found.values[Gauge.MEDIAN_DAYS_TO_ANSWER]
                self.assertEqual(median, 4 if counted else None)
                self.conn.execute("DELETE FROM letter WHERE id = ?", (letter_id,))

    def test_the_first_human_reply_sets_the_answer_time(self) -> None:
        letter_id = self.letter("ca-1000")
        self.reply(letter_id, ReplyClass.RECEIPT, SENT + timedelta(days=1))
        self.reply(letter_id, ReplyClass.EXTENSION, SENT + timedelta(days=6))
        self.reply(letter_id, ReplyClass.DELETED, SENT + timedelta(days=20))

        self.assertEqual(read_metrics(self.conn, AFTER).values[Gauge.MEDIAN_DAYS_TO_ANSWER], 6)

    def test_a_stored_letter_is_overdue_after_its_grace_day_until_it_ends(self) -> None:
        late = self.letter("ca-1000")
        self.letter("ca-1002")
        (deadline,) = self.conn.execute(
            "SELECT deadline_at FROM outcome WHERE letter_id = ?", (late,)
        ).fetchone()
        overdue_from = datetime.fromisoformat(deadline) + timedelta(days=1)

        self.assertEqual(read_metrics(self.conn, overdue_from).values[Gauge.OVERDUE], 2)
        self.reply(late, ReplyClass.NO_DATA, overdue_from)
        self.assertEqual(read_metrics(self.conn, overdue_from).values[Gauge.OVERDUE], 1)
        self.assertEqual(
            read_metrics(self.conn, overdue_from).persons[self.erika],
            LetterCounts(answered=1, no_data=1, overdue=1),
        )


if __name__ == "__main__":
    unittest.main()
