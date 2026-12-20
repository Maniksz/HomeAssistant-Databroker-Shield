"""Tests for the HA state model: sensors, their difference and the notification digest.

Pure module: a snapshot in, entity states and a digest out. Every expected
value here is written out by hand.
"""

import dataclasses
import json
import unittest
from datetime import datetime, timedelta, timezone

from databroker_shield import scan, store
from databroker_shield.ha_state import (
    WORK_MAILBOX,
    Changes,
    CycleOutcome,
    Digest,
    EntityState,
    Notices,
    PersonFacts,
    PersonScope,
    RoundNotice,
    ScanWord,
    SendingWord,
    Snapshot,
    SyncWord,
    clean_name,
    desired_states,
    diff,
    digest,
    next_cycle,
    sending_word,
)
from databroker_shield.matching import FolderRole
from databroker_shield.metrics import NOTHING, Counter, Gauge, LetterCounts, Metric, Tally, Value
from databroker_shield.requests import Derived
from databroker_shield.service import CycleReport, ScanNotRun, StepFailed, SyncDone
from databroker_shield.sync import Totals

STARTED = datetime(2026, 12, 17, 10, 30, 5, 123456, tzinfo=timezone(timedelta(hours=1)))
WORK = "sensor.databroker_shield_work_mailbox"
METRIC_ENTITIES = (
    "sensor.databroker_shield_answer_rate",
    "sensor.databroker_shield_answered",
    "sensor.databroker_shield_deleted",
    "sensor.databroker_shield_letters_sent",
    "sensor.databroker_shield_median_days_to_answer",
    "sensor.databroker_shield_no_data",
    "sensor.databroker_shield_overdue",
    "sensor.databroker_shield_refused",
    "sensor.databroker_shield_reminders_sent",
    "sensor.databroker_shield_undeliverable",
)
"""Every metric sensor, in entity order."""
ERIKA = PersonFacts(
    ha_key="0a1b2c3d4e5f",
    name="Erika Muster",
    regions=2,
    applicable=42,
    drafts=0,
    approved=3,
    sent=2,
    needs_attention=1,
    letters=LetterCounts(
        answered=4, deleted=1, no_data=2, refused=1, undeliverable=1, no_result=1, overdue=3
    ),
)
MAX = PersonFacts(
    ha_key="f5e4d3c2b1a0",
    name="Max Muster",
    regions=0,
    applicable=0,
    drafts=3,
    approved=0,
    sent=0,
    needs_attention=0,
)
DONE = CycleOutcome(started=STARTED, sync=SyncWord.OK, scan=ScanWord.DONE, scan_finished=True)

SYNC_DONE = SyncDone(
    source="dir:fixture",
    commit_sha=None,
    result=store.SyncResult(
        applied=False,
        changes=[],
        totals=Totals(brokers=0, platforms=0, aliases=0),
        warnings=(),
        invalid={},
        orphaned=(),
    ),
)
SCAN_DONE = scan.ScanResult(
    counts={FolderRole.MAIN: scan.RoleCounts(read=1, matched=0, skipped=0)}, rows=()
)
SECRET_LINE = StepFailed("imap: login failed for sentinel-user@example.org (pw sentinel-pw)")


def _snapshot(
    *persons: PersonFacts,
    work: int | None = 2,
    cycle=DONE,
    sending: SendingWord = SendingWord.READY,
    sent_24h: int = 4,
    metrics: dict[Metric, Value] | None = None,
) -> Snapshot:
    return Snapshot(
        persons=persons,
        work_mailbox_brokers=work,
        last_cycle=cycle,
        sending=sending,
        sent_24h=sent_24h,
        metrics={**NOTHING.values, **(metrics or {})},
    )


def _report(sync, scanned) -> CycleReport:
    return CycleReport(started=STARTED, sync=sync, drafts=Derived(), scan=scanned)


class PersonSensorTest(unittest.TestCase):
    def test_person_sensor_shows_applicable_brokers_with_its_request_counts(self) -> None:
        """Covers R1, R13, R20 and KTD3: random-key entity ID, German name, no state_class.

        The state, ``friendly_name``, ``regions`` and ``drafts`` keep their 0.5.0 meaning (Q9).
        """
        states = desired_states(_snapshot(ERIKA))

        self.assertEqual(
            states["sensor.databroker_shield_person_0a1b2c3d4e5f"],
            EntityState(
                entity_id="sensor.databroker_shield_person_0a1b2c3d4e5f",
                state="42",
                attributes={
                    "friendly_name": "Erika Muster: zutreffende Broker",
                    "unit_of_measurement": "Broker",
                    "icon": "mdi:account-search",
                    "regions": 2,
                    "drafts": 0,
                    "approved": 3,
                    "sent": 2,
                    "needs_attention": 1,
                    "answered": 4,
                    "deleted": 1,
                    "no_data": 2,
                    "refused": 1,
                    "undeliverable": 1,
                    "no_result": 1,
                    "overdue": 3,
                },
            ),
        )

    def test_every_person_has_exactly_one_sensor_next_to_the_work_mailbox(self) -> None:
        states = desired_states(_snapshot(ERIKA, MAX))

        self.assertEqual(
            sorted(states),
            sorted(
                [
                    "sensor.databroker_shield_person_0a1b2c3d4e5f",
                    "sensor.databroker_shield_person_f5e4d3c2b1a0",
                    WORK,
                    *METRIC_ENTITIES,
                ]
            ),
        )
        self.assertEqual(
            [
                (states[entity_id].state, states[entity_id].attributes["drafts"])
                for entity_id in (
                    "sensor.databroker_shield_person_0a1b2c3d4e5f",
                    "sensor.databroker_shield_person_f5e4d3c2b1a0",
                )
            ],
            [("42", 0), ("0", 3)],
        )

    def test_body_is_what_core_receives_for_the_entity(self) -> None:
        state = desired_states(_snapshot(MAX))["sensor.databroker_shield_person_f5e4d3c2b1a0"]

        self.assertEqual(
            state.body(),
            {
                "state": "0",
                "attributes": {
                    "friendly_name": "Max Muster: zutreffende Broker",
                    "unit_of_measurement": "Broker",
                    "icon": "mdi:account-search",
                    "regions": 0,
                    "drafts": 3,
                    "approved": 0,
                    "sent": 0,
                    "needs_attention": 0,
                    "answered": 0,
                    "deleted": 0,
                    "no_data": 0,
                    "refused": 0,
                    "undeliverable": 0,
                    "no_result": 0,
                    "overdue": 0,
                },
            },
        )


class CleanNameTest(unittest.TestCase):
    def test_control_characters_go_and_the_name_is_cut_to_120_characters(self) -> None:
        name = "Erika\x00 Muster\x1b[31m " + "x" * 200

        cleaned = clean_name(name)

        self.assertEqual(cleaned, ("Erika Muster[31m " + "x" * 200)[:120])
        self.assertEqual(len(cleaned), 120)

    def test_line_breaks_of_every_kind_become_one_space(self) -> None:
        for separator in ("\n", "\r\n", " ", " ", "\x85", "\t \v"):
            with self.subTest(separator=repr(separator)):
                self.assertEqual(clean_name(f"Erika{separator}Muster"), "Erika Muster")

    def test_a_cut_does_not_end_in_a_space(self) -> None:
        self.assertEqual(clean_name("x" * 119 + " yz"), "x" * 119)

    def test_a_long_name_is_cut_in_the_display_name(self) -> None:
        person = dataclasses.replace(ERIKA, name="E" * 200)

        state = desired_states(_snapshot(person))["sensor.databroker_shield_person_0a1b2c3d4e5f"]

        self.assertEqual(state.attributes["friendly_name"], "E" * 120 + ": zutreffende Broker")


class WorkMailboxSensorTest(unittest.TestCase):
    def test_work_mailbox_counts_brokers_with_the_last_cycle_as_fixed_words(self) -> None:
        """Covers R3, R20 and KTD13: only this sensor has state_class measurement."""
        self.assertEqual(
            desired_states(_snapshot(work=2))[WORK],
            EntityState(
                entity_id=WORK,
                state="2",
                attributes={
                    "friendly_name": "Arbeits-Postfach: Broker mit Nachweis",
                    "unit_of_measurement": "Broker",
                    "icon": "mdi:email-search",
                    "state_class": "measurement",
                    "sending": "ready",
                    "sent_24h": 4,
                    "last_cycle": "2026-12-17T09:30:05+00:00",
                    "sync": "ok",
                    "scan": "done",
                },
            ),
        )

    def test_without_a_mailbox_the_state_is_unknown(self) -> None:
        skipped = CycleOutcome(
            started=STARTED, sync=SyncWord.OK, scan=ScanWord.SKIPPED, scan_finished=False
        )

        state = desired_states(_snapshot(work=None, cycle=skipped))[WORK]

        self.assertEqual((state.state, state.attributes["scan"]), ("unknown", "skipped"))

    def test_before_the_first_cycle_the_state_is_unknown_without_cycle_attributes(self) -> None:
        """Sending does not wait for a cycle: its word and count show from the start."""
        state = desired_states(_snapshot(work=2, cycle=None, sending=SendingWord.OFF))[WORK]

        self.assertEqual(state.state, "unknown")
        self.assertEqual(
            state.attributes,
            {
                "friendly_name": "Arbeits-Postfach: Broker mit Nachweis",
                "unit_of_measurement": "Broker",
                "icon": "mdi:email-search",
                "state_class": "measurement",
                "sending": "off",
                "sent_24h": 4,
            },
        )

    def test_each_sending_word_and_count_reaches_the_work_mailbox_sensor(self) -> None:
        for word in SendingWord:
            with self.subTest(word=word):
                attributes = desired_states(_snapshot(sending=word, sent_24h=0))[WORK].attributes
                self.assertEqual((attributes["sending"], attributes["sent_24h"]), (word.value, 0))

    def test_until_a_scan_has_finished_the_state_is_unknown(self) -> None:
        waiting = CycleOutcome(
            started=STARTED, sync=SyncWord.FAILED, scan=ScanWord.WAITING, scan_finished=False
        )

        state = desired_states(_snapshot(work=0, cycle=waiting))[WORK]

        self.assertEqual(
            (state.state, state.attributes["sync"], state.attributes["scan"]),
            ("unknown", "failed", "waiting"),
        )

    def test_a_finished_scan_without_evidence_shows_zero(self) -> None:
        self.assertEqual(desired_states(_snapshot(work=0))[WORK].state, "0")

    def test_a_failed_scan_after_a_finished_one_keeps_the_count(self) -> None:
        failed = CycleOutcome(
            started=STARTED, sync=SyncWord.OK, scan=ScanWord.FAILED, scan_finished=True
        )

        state = desired_states(_snapshot(work=5, cycle=failed))[WORK]

        self.assertEqual((state.state, state.attributes["scan"]), ("5", "failed"))


class NextCycleTest(unittest.TestCase):
    """The cycle report becomes fixed words; a failure's text never reaches HA."""

    def test_each_outcome_maps_to_its_fixed_word(self) -> None:
        cases = {
            "done": (SYNC_DONE, SCAN_DONE, SyncWord.OK, ScanWord.DONE),
            "skipped": (SYNC_DONE, ScanNotRun.NO_MAILBOX, SyncWord.OK, ScanWord.SKIPPED),
            "waiting": (SECRET_LINE, ScanNotRun.NO_SYNC, SyncWord.FAILED, ScanWord.WAITING),
            "failed": (SECRET_LINE, SECRET_LINE, SyncWord.FAILED, ScanWord.FAILED),
        }
        for name, (synced, scanned, sync_word, scan_word) in cases.items():
            with self.subTest(name):
                outcome = next_cycle(None, _report(synced, scanned))

                self.assertEqual(
                    outcome,
                    CycleOutcome(
                        started=STARTED,
                        sync=sync_word,
                        scan=scan_word,
                        scan_finished=scan_word is ScanWord.DONE,
                    ),
                )

    def test_a_finished_scan_stays_finished_through_later_cycles(self) -> None:
        first = next_cycle(None, _report(SYNC_DONE, SCAN_DONE))
        later = STARTED + timedelta(hours=6)

        failed = CycleReport(started=later, sync=SECRET_LINE, drafts=SECRET_LINE, scan=SECRET_LINE)
        second = next_cycle(first, failed)

        self.assertEqual(
            second,
            CycleOutcome(
                started=later, sync=SyncWord.FAILED, scan=ScanWord.FAILED, scan_finished=True
            ),
        )

    def test_unfinished_scans_do_not_count_as_finished(self) -> None:
        first = next_cycle(None, _report(SYNC_DONE, ScanNotRun.NO_SYNC))

        self.assertFalse(next_cycle(first, _report(SYNC_DONE, SECRET_LINE)).scan_finished)

    def test_a_failure_text_reaches_no_attribute(self) -> None:
        outcome = next_cycle(None, _report(SECRET_LINE, SECRET_LINE))

        shown = json.dumps(desired_states(_snapshot(cycle=outcome))[WORK].body())

        for sentinel in ("sentinel-user", "sentinel-pw", "login failed", "imap"):
            self.assertNotIn(sentinel, shown)


class SendingWordTest(unittest.TestCase):
    """Covers R20 in the panel's order: off, then a refused login, then a pause, else ready."""

    def test_without_smtp_settings_sending_is_off_whatever_else_holds(self) -> None:
        for blocked in (False, True):
            for paused in (False, True):
                with self.subTest(blocked=blocked, paused=paused):
                    self.assertIs(
                        sending_word(configured=False, blocked=blocked, paused=paused),
                        SendingWord.OFF,
                    )

    def test_a_refused_login_outlasts_a_pause(self) -> None:
        for paused in (False, True):
            with self.subTest(paused=paused):
                self.assertIs(
                    sending_word(configured=True, blocked=True, paused=paused),
                    SendingWord.BLOCKED,
                )

    def test_a_pause_shows_paused_and_otherwise_sending_is_ready(self) -> None:
        self.assertIs(sending_word(configured=True, blocked=False, paused=True), SendingWord.PAUSED)
        self.assertIs(sending_word(configured=True, blocked=False, paused=False), SendingWord.READY)

    def test_the_words_are_the_four_the_card_knows(self) -> None:
        self.assertEqual(
            [word.value for word in SendingWord], ["off", "ready", "paused", "blocked"]
        )


class DiffTest(unittest.TestCase):
    def setUp(self) -> None:
        self.sent = desired_states(_snapshot(ERIKA, MAX))

    def test_identical_sets_give_no_change(self) -> None:
        self.assertEqual(diff(desired_states(_snapshot(ERIKA, MAX)), self.sent), Changes((), ()))

    def test_a_changed_draft_count_posts_only_that_sensor(self) -> None:
        drafted = dataclasses.replace(ERIKA, drafts=42)
        desired = desired_states(_snapshot(drafted, MAX))

        self.assertEqual(
            diff(desired, self.sent),
            Changes(posts=(desired["sensor.databroker_shield_person_0a1b2c3d4e5f"],), deletes=()),
        )

    def test_a_changed_region_count_posts_only_that_sensor(self) -> None:
        """Covers R13."""
        added = dataclasses.replace(MAX, regions=1)
        desired = desired_states(_snapshot(ERIKA, added))

        self.assertEqual(
            diff(desired, self.sent),
            Changes(posts=(desired["sensor.databroker_shield_person_f5e4d3c2b1a0"],), deletes=()),
        )

    def test_a_changed_request_count_posts_only_that_sensor(self) -> None:
        """Covers R20: approving, sending and a letter's trouble each reach the sensor."""
        for change in ({"approved": 4}, {"sent": 3}, {"needs_attention": 0}):
            with self.subTest(change=change):
                desired = desired_states(_snapshot(dataclasses.replace(ERIKA, **change), MAX))

                self.assertEqual(
                    diff(desired, self.sent).posts,
                    (desired["sensor.databroker_shield_person_0a1b2c3d4e5f"],),
                )

    def test_a_changed_sending_word_or_count_posts_only_the_work_mailbox(self) -> None:
        for snapshot in (
            _snapshot(ERIKA, MAX, sending=SendingWord.PAUSED),
            _snapshot(ERIKA, MAX, sent_24h=5),
        ):
            with self.subTest(snapshot=snapshot):
                desired = desired_states(snapshot)

                self.assertEqual(diff(desired, self.sent).posts, (desired[WORK],))

    def test_a_removed_person_deletes_only_that_sensor(self) -> None:
        self.assertEqual(
            diff(desired_states(_snapshot(ERIKA)), self.sent),
            Changes(posts=(), deletes=("sensor.databroker_shield_person_f5e4d3c2b1a0",)),
        )

    def test_a_full_push_against_nothing_sent_posts_every_state_in_entity_order(self) -> None:
        desired = desired_states(_snapshot(MAX, ERIKA))

        self.assertEqual(
            diff(desired, {}),
            Changes(
                posts=(
                    *(desired[key] for key in METRIC_ENTITIES[:7]),
                    desired["sensor.databroker_shield_person_0a1b2c3d4e5f"],
                    desired["sensor.databroker_shield_person_f5e4d3c2b1a0"],
                    *(desired[key] for key in METRIC_ENTITIES[7:]),
                    desired[WORK],
                ),
                deletes=(),
            ),
        )

    def test_deletes_come_in_entity_order(self) -> None:
        self.assertEqual(
            diff({}, self.sent).deletes,
            (
                *METRIC_ENTITIES[:7],
                "sensor.databroker_shield_person_0a1b2c3d4e5f",
                "sensor.databroker_shield_person_f5e4d3c2b1a0",
                *METRIC_ENTITIES[7:],
                WORK,
            ),
        )


class MetricSensorTest(unittest.TestCase):
    """Covers R20 and KTD11: each metric is its own sensor with history."""

    def test_a_counter_rises_only_and_carries_its_unit(self) -> None:
        state = desired_states(_snapshot(metrics={Tally.LETTERS_SENT: 12}))[
            "sensor.databroker_shield_letters_sent"
        ]

        self.assertEqual(
            state,
            EntityState(
                entity_id="sensor.databroker_shield_letters_sent",
                state="12",
                attributes={
                    "friendly_name": "Databroker Shield: Briefe gesendet",
                    "unit_of_measurement": "Briefe",
                    "state_class": "total_increasing",
                },
            ),
        )

    def test_a_gauge_is_a_measurement_and_unknown_with_nothing_to_measure(self) -> None:
        rate = "sensor.databroker_shield_answer_rate"

        self.assertEqual(
            desired_states(_snapshot())[rate],
            EntityState(
                entity_id=rate,
                state="unknown",
                attributes={
                    "friendly_name": "Databroker Shield: Antwortquote",
                    "unit_of_measurement": "%",
                    "state_class": "measurement",
                },
            ),
        )

    def test_counters_are_total_increasing_and_gauges_measurements_each_with_a_unit(
        self,
    ) -> None:
        states = desired_states(_snapshot(ERIKA))
        classes = {
            key: (
                states[key].attributes["state_class"],
                states[key].attributes["unit_of_measurement"],
            )
            for key in METRIC_ENTITIES
        }

        self.assertEqual(
            classes,
            {
                "sensor.databroker_shield_answer_rate": ("measurement", "%"),
                "sensor.databroker_shield_answered": ("total_increasing", "Briefe"),
                "sensor.databroker_shield_deleted": ("total_increasing", "Briefe"),
                "sensor.databroker_shield_letters_sent": ("total_increasing", "Briefe"),
                "sensor.databroker_shield_median_days_to_answer": ("measurement", "Tage"),
                "sensor.databroker_shield_no_data": ("total_increasing", "Briefe"),
                "sensor.databroker_shield_overdue": ("measurement", "Briefe"),
                "sensor.databroker_shield_refused": ("total_increasing", "Briefe"),
                "sensor.databroker_shield_reminders_sent": ("total_increasing", "Erinnerungen"),
                "sensor.databroker_shield_undeliverable": ("total_increasing", "Briefe"),
            },
        )

    def test_no_sensor_carries_a_device_class_and_no_person_a_state_class(self) -> None:
        states = desired_states(_snapshot(ERIKA, MAX))

        for key, state in states.items():
            with self.subTest(key):
                self.assertNotIn("device_class", state.attributes)
        self.assertNotIn(
            "state_class", states["sensor.databroker_shield_person_0a1b2c3d4e5f"].attributes
        )

    def test_a_whole_number_shows_without_a_decimal_and_any_other_with_one(self) -> None:
        values = {Gauge.ANSWER_RATE: 50.0, Gauge.MEDIAN_DAYS_TO_ANSWER: 1.5, Gauge.OVERDUE: 0}

        states = desired_states(_snapshot(metrics=values))

        self.assertEqual(
            [
                states[f"sensor.databroker_shield_{name}"].state
                for name in ("answer_rate", "median_days_to_answer", "overdue")
            ],
            ["50", "1.5", "0"],
        )

    def test_a_changed_metric_posts_only_its_sensor(self) -> None:
        sent = desired_states(_snapshot(ERIKA))
        desired = desired_states(_snapshot(ERIKA, metrics={Counter.DELETED: 1}))

        self.assertEqual(diff(desired, sent).posts, (desired["sensor.databroker_shield_deleted"],))

    def test_a_changed_letter_count_posts_only_that_person_sensor(self) -> None:
        """Covers R19."""
        sent = desired_states(_snapshot(ERIKA, MAX))
        answered = dataclasses.replace(MAX, letters=LetterCounts(answered=1))
        desired = desired_states(_snapshot(ERIKA, answered))

        self.assertEqual(
            diff(desired, sent).posts, (desired["sensor.databroker_shield_person_f5e4d3c2b1a0"],)
        )


ERIKA_SCOPE = PersonScope(ha_key="0a1b2c3d4e5f", name="Erika Muster")


class DigestTest(unittest.TestCase):
    def test_one_title_and_one_line_per_scope_without_broker_names(self) -> None:
        """Covers R13, AE4 and KTD6."""
        notices = (
            Notices(scope=WORK_MAILBOX, broker_keys=("ca-1000", "ca-2000")),
            Notices(scope=ERIKA_SCOPE, broker_keys=("ca-3000",)),
        )

        self.assertEqual(
            digest(notices),
            Digest(
                title="Databroker Shield",
                message="Arbeits-Postfach: 2 neue Broker\nErika Muster: 1 neuer Broker",
                notices=notices,
            ),
        )

    def test_a_line_break_in_a_name_cannot_add_a_line(self) -> None:
        intruder = PersonScope(ha_key="0a1b2c3d4e5f", name="Eve\nArbeits-Postfach: 9 neue Broker")
        notices = (
            Notices(scope=intruder, broker_keys=("ca-1000",)),
            Notices(scope=WORK_MAILBOX, broker_keys=("ca-2000",)),
        )

        message = digest(notices).message

        self.assertEqual(
            message.splitlines(),
            [
                "Eve Arbeits-Postfach: 9 neue Broker: 1 neuer Broker",
                "Arbeits-Postfach: 1 neuer Broker",
            ],
        )

    def test_a_person_name_is_cleaned_like_the_display_name(self) -> None:
        scope = PersonScope(ha_key="0a1b2c3d4e5f", name=" " + "E" * 200)

        message = digest((Notices(scope=scope, broker_keys=("ca-1000",)),)).message

        self.assertEqual(message, "E" * 120 + ": 1 neuer Broker")

    def test_a_waiting_round_is_its_own_line_naming_the_person_and_no_broker(self) -> None:
        """Covers R15 and AE6: one line per waiting round, beside the broker notices."""
        notices = (
            Notices(scope=ERIKA_SCOPE, broker_keys=("ca-3000",)),
            RoundNotice(scope=ERIKA_SCOPE, request_ids=(41, 42)),
            RoundNotice(scope=dataclasses.replace(ERIKA_SCOPE, name="Eve\nX"), request_ids=(43,)),
        )

        self.assertEqual(
            digest(notices),
            Digest(
                title="Databroker Shield",
                message="Erika Muster: 1 neuer Broker\n"
                "Erika Muster: Eine neue Runde wartet im Panel auf Freigabe.\n"
                "Eve X: Eine neue Runde wartet im Panel auf Freigabe.",
                notices=notices,
            ),
        )

    def test_a_round_notice_needs_at_least_one_draft(self) -> None:
        with self.assertRaisesRegex(ValueError, "^a round notice needs at least one draft$"):
            RoundNotice(scope=ERIKA_SCOPE, request_ids=())

    def test_no_notices_give_no_digest(self) -> None:
        self.assertIsNone(digest(()))

    def test_notices_need_at_least_one_broker(self) -> None:
        with self.assertRaisesRegex(ValueError, "^notices need at least one broker$"):
            Notices(scope=WORK_MAILBOX, broker_keys=())
