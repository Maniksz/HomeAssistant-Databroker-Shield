"""Tests for the publisher: its passes against an in-memory Core, and its thread.

Each test drives ``Publisher.run_pass`` directly, one call per wake, so no
test waits on a timer. ``FakeCore`` answers like Core's REST API: a post
answers 201 for an entity it did not hold and 200 for one it held, a read of
a missing entity answers 404, and ``restart`` drops every posted state, as a
Core restart does. The expected states come from ``ha_state`` over the same
database, because the publisher's contract is that Core holds exactly them.
"""

import contextlib
import io
import sqlite3
import tempfile
import threading
import time
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from databroker_shield import evidence, followups, metrics, people, store
from databroker_shield.core_api import (
    Done,
    Failed,
    Failure,
    NotFound,
    Posted,
    Refused,
    Rejected,
    StateRead,
    StatesListed,
    Unavailable,
    Unexpected,
)
from databroker_shield.ha_publisher import Publisher, PublisherThread
from databroker_shield.ha_state import WORK_MAILBOX_ENTITY, desired_states, next_cycle
from databroker_shield.ha_store import read_snapshot
from databroker_shield.matching import FolderRole, MatchKind
from databroker_shield.requests import Derived, derive_drafts
from databroker_shield.scan import ScanResult
from databroker_shield.service import CycleReport, ScanNotRun, StepFailed
from databroker_shield.settings import NotifyEntity
from tests.upstream_fixture import sync_fixture

NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
# Invented values only: no real mailbox, user or token belongs in the repository.
WORK_ADDRESS = "work.sentinel@example.org"
OWNER = "sentinel-user-a"
NOTIFY = NotifyEntity(entity_id="notify.mobile_app_example_phone")
STALE = "sensor.databroker_shield_person_0123456789ab"
OTHER = "sensor.other_thing"
CYCLE = CycleReport(
    started=NOW, sync=StepFailed("sync"), drafts=Derived(), scan=ScanResult(counts={}, rows=())
)
DOWN_LINE = "ha: Home Assistant does not answer (unavailable HTTP 502); sensors follow when it does"
AGAIN_LINE = "ha: Home Assistant answers again"
MISSING_LINE = "ha: notify entity not found or unavailable; notifications wait"
BLANKED = {
    "state": "unavailable",
    "attributes": {"friendly_name": "Databroker Shield: entfernte Person"},
}
"""What a person sensor shows when Core will not delete it: no name is left."""
METRIC_ENTITIES = tuple(map(metrics.entity_id, metrics.SPECS))
OVERDUE = "sensor.databroker_shield_overdue"
OLD_BODY = {"state": "3", "attributes": {"friendly_name": "Alte Person: zutreffende Broker"}}


class FakeCore:
    """Core's REST API in memory, with the transport's method names and outcomes."""

    def __init__(self) -> None:
        self.states: dict[str, str] = {}
        self.bodies: dict[str, dict[str, object]] = {}
        self.calls: list[tuple] = []
        self.down: Failure | None = None
        """Every call answers this while set."""
        self.notify_answer: Done | Failure = Done()
        self.raises: Exception | None = None
        self.failing: dict[tuple, Failure] = {}
        """Per call, e.g. ("delete",) for every delete or ("post", entity) for one entity."""

    def _answer(self, *call: object) -> Failure | None:
        self.calls.append(call)
        if self.raises is not None:
            raise self.raises
        return self.failing.get(call[:2]) or self.failing.get(call[:1]) or self.down

    def post_state(self, entity_id, state, attributes):
        if failure := self._answer("post", entity_id):
            return failure
        created = entity_id not in self.states
        self.states[entity_id] = state
        self.bodies[entity_id] = {"state": state, "attributes": dict(attributes)}
        return Posted(created=created)

    def get_state(self, entity_id):
        if failure := self._answer("get", entity_id):
            return failure
        if entity_id not in self.states:
            return NotFound()
        return StateRead(state=self.states[entity_id])

    def list_states(self):
        if failure := self._answer("list"):
            return failure
        return StatesListed(entity_ids=tuple(self.states))

    def delete_state(self, entity_id):
        if failure := self._answer("delete", entity_id):
            return failure
        if self.states.pop(entity_id, None) is None:
            return NotFound()
        self.bodies.pop(entity_id, None)
        return Done()

    def send_message(self, entity, title, message):
        if failure := self._answer("notify", entity.entity_id, title, message):
            return failure
        return self.notify_answer

    def restart(self) -> None:
        """Core restarts: every posted state is gone, real entities come back."""
        for entity_id in list(self.bodies):
            del self.states[entity_id]
        self.bodies.clear()

    def shield_bodies(self) -> dict[str, dict[str, object]]:
        return {key: body for key, body in self.bodies.items() if "databroker_shield" in key}

    def take_calls(self) -> list[tuple]:
        calls, self.calls = self.calls, []
        return calls


class PublisherTestCase(unittest.TestCase):
    """A synced database where owner A has Erika in ``eu``, and a Core without our sensors."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / "test.sqlite3"
        self.owner = people.parse_ha_user([OWNER])
        with self.database() as conn:
            sync_fixture(conn, now=NOW)
        self.erika = self.add_person("Erika Muster", "eu")
        self.core = FakeCore()
        self.core.states[OTHER] = "on"
        self.core.states[NOTIFY.entity_id] = "unknown"
        self.opened = 0
        self.busy_timeout_ms = 5000
        self.err = io.StringIO()
        self.cycle = None
        self.login_refused = threading.Event()
        self.now = NOW
        self.publisher = self.new_publisher()

    @contextlib.contextmanager
    def database(self):
        with contextlib.closing(store.connect(self.db)) as conn:
            yield conn

    def open_database(self) -> sqlite3.Connection:
        self.opened += 1
        conn = store.connect(self.db)
        conn.execute(f"PRAGMA busy_timeout = {self.busy_timeout_ms}")
        return conn

    def new_publisher(
        self, notify: NotifyEntity | None = NOTIFY, *, sending: bool = True
    ) -> Publisher:
        return Publisher(
            self.core,
            open_database=lambda: self.open_database(),
            mailbox_address=WORK_ADDRESS,
            notify_entity=notify,
            sending_configured=sending,
            login_refused=self.login_refused,
            clock=lambda: self.now,
            err=self.err,
        )

    def add_person(self, name: str, region: str) -> int:
        with self.database() as conn:
            email = people.parse_email(f"{name.split()[0].lower()}@example.org")
            person_id = people.add_owned_person(conn, self.owner, name, email, now=NOW)
            people.add_owned_region(
                conn, self.owner, person_id, people.parse_region_code(region), now=NOW
            )
        return person_id

    def entity(self, person_id: int) -> str:
        with self.database() as conn:
            (key,) = conn.execute("SELECT ha_key FROM person WHERE id = ?", (person_id,)).fetchone()
        return f"sensor.databroker_shield_person_{key}"

    def derive(self, person_id: int) -> int:
        with self.database() as conn:
            return derive_drafts(conn, now=NOW, person_id=person_id).added

    def observe(self, *broker_keys: str) -> None:
        with self.database() as conn, store.transaction(conn):
            for broker_key in broker_keys:
                seen = evidence.Observation(
                    broker_key=broker_key,
                    role=FolderRole.MAIN,
                    sender_domain="a.example.org",
                    kind=MatchKind.WEBSITE_DOMAIN,
                    received=NOW,
                )
                evidence.merge(conn, WORK_ADDRESS, [seen])

    def cycle_done(self, publisher: Publisher | None = None) -> None:
        self.cycle = next_cycle(self.cycle, CYCLE)
        (publisher or self.publisher).cycle_done(CYCLE)

    def ledger(self) -> list[tuple]:
        with self.database() as conn:
            return conn.execute(
                "SELECT person_id, broker_key FROM notified_broker ORDER BY 2"
            ).fetchall()

    def expected(self) -> dict[str, dict[str, object]]:
        with self.database() as conn:
            snapshot = read_snapshot(
                conn,
                mailbox_address=WORK_ADDRESS,
                last_cycle=self.cycle,
                now=NOW,
                sending_configured=True,
                login_refused=self.login_refused.is_set(),
            )
        return {key: state.body() for key, state in desired_states(snapshot).items()}

    def notify_calls(self, calls: list[tuple]) -> list[tuple]:
        return [call for call in calls if call[0] == "notify"]

    def lines(self) -> list[str]:
        return self.err.getvalue().splitlines()


class FirstPassTest(PublisherTestCase):
    def test_first_pass_deletes_stale_person_sensors_keeps_others_and_posts_every_state(
        self,
    ) -> None:
        """Covers AE2 and R6: a person deleted while the app was stopped leaves nothing behind."""
        self.core.states[STALE] = "3"
        max_id = self.add_person("Max Muster", "eu")

        self.publisher.run_pass()

        calls = self.core.take_calls()
        self.assertEqual(calls[:2], [("list",), ("delete", STALE)])
        self.assertEqual(
            sorted(calls[2:]),
            sorted(
                ("post", entity)
                for entity in (
                    self.entity(self.erika),
                    self.entity(max_id),
                    WORK_MAILBOX_ENTITY,
                    *METRIC_ENTITIES,
                )
            ),
        )
        self.assertNotIn(STALE, self.core.states)
        self.assertEqual(self.core.states[OTHER], "on")
        self.assertEqual(self.core.shield_bodies(), self.expected())
        self.assertEqual(self.err.getvalue(), "")

    def test_a_desired_sensor_core_still_holds_is_posted_not_deleted(self) -> None:
        self.core.states[self.entity(self.erika)] = "0"

        self.publisher.run_pass()

        self.assertNotIn(("delete", self.entity(self.erika)), self.core.calls)
        self.assertEqual(self.core.shield_bodies(), self.expected())

    def test_failed_listing_deletes_nothing_and_the_next_pass_cleans_up(self) -> None:
        self.core.states[STALE] = "3"
        self.core.down = Unavailable(status=502)
        self.publisher.run_pass()
        self.assertEqual(self.core.take_calls(), [("list",)])

        self.core.down = None
        self.publisher.run_pass()

        self.assertEqual(self.core.take_calls()[:2], [("list",), ("delete", STALE)])
        self.assertEqual(self.core.shield_bodies(), self.expected())

    def test_failed_stale_delete_sends_the_rest_and_each_tick_tries_it_again(self) -> None:
        """A 500 for one delete is that sensor's trouble: one line, no outage."""
        self.core.states[STALE] = "3"
        self.core.failing[("delete",)] = Failed(status=500)
        self.publisher.run_pass()
        self.publisher.run_pass()

        self.assertEqual(self.core.shield_bodies(), self.expected())
        self.assertIn(STALE, self.core.states)
        self.assertEqual(self.lines(), ["ha: could not remove a sensor (failed HTTP 500)"])

        del self.core.failing[("delete",)]
        self.publisher.run_pass()

        self.assertNotIn(STALE, self.core.states)
        self.assertEqual(self.core.calls.count(("list",)), 1)
        self.assertEqual(self.core.calls.count(("delete", STALE)), 3)
        self.assertEqual(len(self.lines()), 1)

    def test_stale_delete_without_an_answer_stops_the_pass_and_the_next_pass_removes_it(
        self,
    ) -> None:
        self.core.states[STALE] = "3"
        self.core.failing[("delete",)] = Unavailable(status=None)
        self.publisher.run_pass()
        self.assertEqual(self.core.take_calls(), [("list",), ("delete", STALE)])

        del self.core.failing[("delete",)]
        self.publisher.run_pass()

        self.assertEqual(self.core.take_calls()[0], ("delete", STALE))
        self.assertNotIn(STALE, self.core.states)
        self.assertEqual(self.core.shield_bodies(), self.expected())
        self.assertEqual(
            self.lines(),
            [
                "ha: Home Assistant does not answer (unavailable); sensors follow when it does",
                AGAIN_LINE,
            ],
        )


class DirtyPassTest(PublisherTestCase):
    def test_dirty_pass_after_a_derivation_posts_only_the_changed_person_sensor(self) -> None:
        """Covers AE1 for eu only, where every broker has one law: drafts equal the state."""
        max_id = self.add_person("Max Muster", "eu")
        self.publisher.run_pass()
        self.core.take_calls()
        self.assertEqual(self.core.bodies[self.entity(self.erika)]["attributes"]["drafts"], 0)

        drafted = self.derive(self.erika)
        self.publisher.changed()
        self.publisher.run_pass()

        self.assertEqual(self.core.take_calls(), [("post", self.entity(self.erika))])
        erika = self.core.bodies[self.entity(self.erika)]
        self.assertGreater(drafted, 0)
        self.assertEqual(erika["attributes"]["drafts"], drafted)
        self.assertEqual(erika["state"], str(drafted))
        self.assertEqual(self.core.bodies[self.entity(max_id)]["attributes"]["drafts"], 0)
        self.assertEqual(self.core.shield_bodies(), self.expected())

    def test_person_sensor_counts_at_the_publishers_clock(self) -> None:
        """A date-gated law counts at the instant the clock gives, as the derivation drafts."""
        with self.database() as conn:
            conn.execute(
                "UPDATE upstream_record SET fields = json_set(fields, '$.law', 'dpdp')"
                " WHERE kind = 'place' AND key = 'eu'"
            )

        drafted = self.derive(self.erika)

        self.publisher.run_pass()

        self.assertEqual(self.err.getvalue(), "")
        erika = self.core.bodies[self.entity(self.erika)]
        self.assertEqual((erika["state"], erika["attributes"]["drafts"]), (str(drafted), drafted))
        self.assertEqual(self.core.shield_bodies(), self.expected())

    def test_a_panel_write_and_a_cycle_between_two_passes_are_both_read(self) -> None:
        self.publisher.run_pass()
        drafted = self.derive(self.erika)

        self.publisher.changed()
        self.publisher.cycle_done(CYCLE)
        self.cycle = next_cycle(self.cycle, CYCLE)
        self.publisher.run_pass()

        self.assertEqual(self.core.bodies[self.entity(self.erika)]["attributes"]["drafts"], drafted)
        self.assertEqual(self.core.shield_bodies(), self.expected())

    def test_dirty_pass_without_a_change_sends_nothing(self) -> None:
        self.publisher.run_pass()
        self.core.take_calls()

        self.publisher.changed()
        self.publisher.run_pass()

        self.assertEqual(self.core.take_calls(), [])

    def test_deleted_person_sensor_is_deleted_at_the_next_dirty_pass(self) -> None:
        """Covers AE2: a panel delete shows in HA at the pass it wakes."""
        self.publisher.run_pass()
        erika = self.entity(self.erika)
        with self.database() as conn:
            people.delete_owned_person(conn, self.owner, self.erika)

        self.publisher.changed()
        self.publisher.run_pass()

        self.assertEqual(self.core.take_calls()[-1], ("delete", erika))
        self.assertNotIn(erika, self.core.states)

    def test_delete_of_a_sensor_core_no_longer_holds_counts_as_done(self) -> None:
        self.publisher.run_pass()
        erika = self.entity(self.erika)
        del self.core.states[erika]
        with self.database() as conn:
            people.delete_owned_person(conn, self.owner, self.erika)
        self.publisher.changed()
        self.publisher.run_pass()
        self.core.take_calls()

        self.publisher.changed()
        self.publisher.run_pass()

        self.assertEqual(self.core.take_calls(), [])
        self.assertEqual(self.err.getvalue(), "")

    def test_failed_delete_is_retried_at_the_next_pass(self) -> None:
        self.publisher.run_pass()
        erika = self.entity(self.erika)
        with self.database() as conn:
            people.delete_owned_person(conn, self.owner, self.erika)
        deleting = self.core.delete_state
        self.core.delete_state = lambda entity_id: Unavailable(status=None)
        self.publisher.changed()
        self.publisher.run_pass()
        self.assertIn(erika, self.core.states)

        self.core.delete_state = deleting
        self.publisher.run_pass()

        self.assertNotIn(erika, self.core.states)
        self.assertEqual(self.core.shield_bodies(), self.expected())

    def test_a_cycle_shows_its_outcome_on_the_work_mailbox_sensor(self) -> None:
        """Covers R6: a cycle's results show right after the cycle."""
        self.observe("ca-1000", "ca-1001")
        self.publisher.run_pass()
        self.assertEqual(self.core.states[WORK_MAILBOX_ENTITY], "unknown")
        self.core.take_calls()

        self.cycle_done()
        self.publisher.run_pass()

        self.assertEqual(self.core.take_calls()[0], ("post", WORK_MAILBOX_ENTITY))
        self.assertEqual(self.core.states[WORK_MAILBOX_ENTITY], "2")
        self.assertEqual(
            self.core.bodies[WORK_MAILBOX_ENTITY]["attributes"]["last_cycle"],
            "2026-12-17T09:00:00+00:00",
        )
        self.assertEqual(self.core.shield_bodies(), self.expected())

    def test_a_later_cycle_keeps_a_finished_scan_from_an_earlier_one(self) -> None:
        self.observe("ca-1000")
        self.cycle_done()
        later = CycleReport(
            started=NOW, sync=StepFailed("sync"), drafts=Derived(), scan=ScanNotRun.NO_SYNC
        )
        self.cycle = next_cycle(self.cycle, later)
        self.publisher.cycle_done(later)

        self.publisher.run_pass()

        self.assertEqual(self.core.states[WORK_MAILBOX_ENTITY], "1")
        self.assertEqual(self.core.bodies[WORK_MAILBOX_ENTITY]["attributes"]["scan"], "waiting")
        self.assertEqual(self.core.shield_bodies(), self.expected())

    def test_lost_states_found_by_a_201_are_all_posted_again(self) -> None:
        """Core cleared its states just before a dirty pass: the post answers 201."""
        self.observe("ca-1000")
        self.publisher.run_pass()
        self.core.restart()
        self.core.take_calls()

        self.cycle_done()
        self.publisher.run_pass()

        calls = self.core.take_calls()
        self.assertEqual(calls[0], ("post", WORK_MAILBOX_ENTITY))
        self.assertIn(("post", self.entity(self.erika)), calls)
        self.assertEqual(self.core.shield_bodies(), self.expected())
        self.assertEqual(self.err.getvalue(), "")

    def test_201_for_a_new_person_sensor_posts_only_that_sensor(self) -> None:
        self.publisher.run_pass()
        self.core.take_calls()

        max_id = self.add_person("Max Muster", "eu")
        self.publisher.changed()
        self.publisher.run_pass()

        self.assertEqual(self.core.take_calls(), [("post", self.entity(max_id))])

    def test_201s_inside_a_full_re_push_do_not_start_another(self) -> None:
        self.publisher.run_pass()
        self.core.restart()
        self.core.take_calls()

        self.publisher.run_pass()

        calls = self.core.take_calls()
        self.assertEqual(calls[0], ("get", WORK_MAILBOX_ENTITY))
        self.assertEqual(len(calls), 1 + len(self.expected()))


class SendingTest(PublisherTestCase):
    """Covers R20: the work mailbox sensor shows whether mail goes out and how much did."""

    def sending(self) -> tuple[object, object]:
        attributes = self.core.bodies[WORK_MAILBOX_ENTITY]["attributes"]
        assert isinstance(attributes, dict)
        return attributes["sending"], attributes["sent_24h"]

    def test_without_smtp_settings_the_work_mailbox_shows_sending_off(self) -> None:
        self.publisher = self.new_publisher(sending=False)

        self.publisher.run_pass()

        self.assertEqual(self.sending(), ("off", 0))

    def test_a_recorded_send_shows_after_the_senders_mark(self) -> None:
        self.publisher.run_pass()
        with self.database() as conn:
            conn.execute(
                "INSERT INTO send_log (kind, sent_at) VALUES ('letter', ?)", (store.utc_iso(NOW),)
            )

        self.publisher.changed()
        self.publisher.run_pass()

        self.assertEqual(self.sending(), ("ready", 1))
        self.assertEqual(self.core.shield_bodies(), self.expected())

    def test_a_login_refused_without_a_mark_shows_blocked_at_the_next_tick(self) -> None:
        """The connection test sets the block and wakes nobody; the sender sets it after a mark."""
        self.publisher.run_pass()
        self.assertEqual(self.sending(), ("ready", 0))
        self.core.take_calls()
        opened = self.opened

        self.login_refused.set()
        self.publisher.run_pass()

        self.assertEqual(self.core.take_calls(), [("post", WORK_MAILBOX_ENTITY)])
        self.assertEqual(self.sending(), ("blocked", 0))
        self.assertEqual(self.opened, opened + 1)
        self.assertEqual(self.core.shield_bodies(), self.expected())

        self.publisher.run_pass()

        self.assertEqual(self.core.take_calls(), [("get", WORK_MAILBOX_ENTITY)])
        self.assertEqual(self.opened, opened + 1)

    def test_a_pause_that_ends_shows_ready_at_the_next_tick_without_a_mark(self) -> None:
        with self.database() as conn:
            conn.execute(
                "INSERT INTO send_pause (id, until, reason) VALUES (1, ?, 'rate_limited')",
                (store.utc_iso(NOW + timedelta(hours=2)),),
            )
        self.publisher.run_pass()
        self.assertEqual(self.sending(), ("paused", 0))

        self.now = NOW + timedelta(hours=1)
        self.publisher.run_pass()
        self.assertEqual(self.sending(), ("paused", 0))
        self.now = NOW + timedelta(hours=2)
        self.publisher.run_pass()

        self.assertEqual(self.sending(), ("ready", 0))

    def test_mails_older_than_a_day_leave_sent_24h_at_the_next_tick_without_a_mark(self) -> None:
        with self.database() as conn:
            for age in (timedelta(hours=3), timedelta(hours=1)):
                conn.execute(
                    "INSERT INTO send_log (kind, sent_at) VALUES ('letter', ?)",
                    (store.utc_iso(NOW - age),),
                )
        self.publisher.run_pass()
        self.assertEqual(self.sending(), ("ready", 2))
        opened = self.opened

        self.now = NOW + timedelta(hours=20)
        self.publisher.run_pass()
        self.assertEqual((self.sending(), self.opened), (("ready", 2), opened))
        self.now = NOW + timedelta(hours=21)
        self.publisher.run_pass()
        self.assertEqual(self.sending(), ("ready", 1))
        self.now = NOW + timedelta(hours=23)
        self.publisher.run_pass()

        self.assertEqual(self.sending(), ("ready", 0))


class MetricSensorTest(PublisherTestCase):
    """Covers R19, R20 and KTD11: the metric sensors follow the clock and outlive a restart."""

    def hand_over(self) -> datetime:
        """Erika's letter goes out now; returns when its grace day ends."""
        with self.database() as conn, store.transaction(conn):
            letter_id = conn.execute(
                "INSERT INTO letter (person_id, broker_key, recipient, sender, laws, reference,"
                " message_id, state, created_at, sent_at)"
                " VALUES (?, 'ca-1000', 'privacy@broker.example', ?, '[\"gdpr\"]',"
                " 'DBS-SENTINEL', '<sentinel@mail.example.org>', 'sent', ?, ?)",
                (self.erika, WORK_ADDRESS, store.utc_iso(NOW), store.utc_iso(NOW)),
            ).lastrowid
            assert letter_id is not None
            followups.handed_over(conn, letter_id, store.load_current(conn))
            (deadline,) = conn.execute(
                "SELECT deadline_at FROM outcome WHERE letter_id = ?", (letter_id,)
            ).fetchone()
        return datetime.fromisoformat(deadline) + timedelta(days=1)

    def overdue(self) -> tuple[object, object]:
        """The app-wide overdue sensor's state and Erika's overdue count."""
        person = self.core.bodies[self.entity(self.erika)]["attributes"]
        assert isinstance(person, dict)
        return self.core.states[OVERDUE], person["overdue"]

    def test_a_deadline_passing_between_cycles_raises_overdue_at_the_next_pass(self) -> None:
        grace_ends = self.hand_over()
        self.publisher.run_pass()
        self.assertEqual(self.overdue(), ("0", 0))

        self.now = grace_ends - timedelta(seconds=1)
        self.publisher.run_pass()
        self.assertEqual(self.overdue(), ("0", 0))
        self.now = grace_ends
        self.publisher.run_pass()

        self.assertEqual(self.overdue(), ("1", 1))

    def test_metric_sensors_are_posted_again_after_a_core_restart(self) -> None:
        self.hand_over()
        self.publisher.run_pass()
        self.core.restart()

        self.publisher.run_pass()

        bodies = self.core.shield_bodies()
        self.assertEqual(
            {key: bodies[key] for key in METRIC_ENTITIES},
            {key: body for key, body in self.expected().items() if key in METRIC_ENTITIES},
        )
        self.assertEqual(self.core.states["sensor.databroker_shield_letters_sent"], "0")
        self.assertEqual(self.core.states[OVERDUE], "0")


class TickTest(PublisherTestCase):
    def test_tick_reads_one_sensor_and_posts_nothing(self) -> None:
        self.publisher.run_pass()
        self.core.take_calls()

        self.publisher.run_pass()

        self.assertEqual(self.core.take_calls(), [("get", WORK_MAILBOX_ENTITY)])

    def test_tick_that_finds_the_sensor_missing_posts_every_state_again(self) -> None:
        """Covers R7: sensors are back at the first tick after a Core restart."""
        self.publisher.run_pass()
        self.core.restart()
        self.core.take_calls()

        self.publisher.run_pass()

        calls = self.core.take_calls()
        self.assertEqual(calls[0], ("get", WORK_MAILBOX_ENTITY))
        self.assertEqual(sorted(calls[1:]), sorted(("post", entity) for entity in self.expected()))
        self.assertEqual(self.core.shield_bodies(), self.expected())
        self.assertEqual(self.err.getvalue(), "")

    def test_plain_tick_does_not_open_the_database(self) -> None:
        self.publisher.run_pass()
        opened = self.opened

        self.publisher.run_pass()
        self.core.restart()
        self.publisher.run_pass()

        self.assertEqual(self.opened, opened)

    def test_no_wal_file_remains_after_a_pass(self) -> None:
        wal = Path(f"{self.db}-wal")
        self.observe("ca-1000")
        self.cycle_done()

        self.publisher.run_pass()

        self.assertIn(("post", WORK_MAILBOX_ENTITY), self.core.calls)
        self.assertFalse(wal.exists())


class AvailabilityTest(PublisherTestCase):
    def test_502s_write_one_line_and_the_next_answer_one_line_and_every_state(self) -> None:
        """Covers AE3 and R16: one line when Core stops answering, one when it answers again."""
        self.publisher.run_pass()
        self.core.down = Unavailable(status=502)
        for _ in range(3):
            self.publisher.run_pass()
        self.assertEqual(self.lines(), [DOWN_LINE])

        self.core.restart()
        self.core.down = None
        self.core.take_calls()
        self.publisher.run_pass()

        self.assertEqual(self.lines(), [DOWN_LINE, AGAIN_LINE])
        self.assertEqual(self.core.shield_bodies(), self.expected())

    def test_a_restart_mixing_no_connection_502_and_503_still_writes_one_line(self) -> None:
        self.publisher.run_pass()
        for down in (Unavailable(status=None), Unavailable(status=502), Unavailable(status=503)):
            self.core.down = down
            self.publisher.run_pass()

        self.assertEqual(
            self.lines(),
            ["ha: Home Assistant does not answer (unavailable); sensors follow when it does"],
        )

    def test_core_away_at_start_writes_one_line_and_posts_once_it_answers(self) -> None:
        self.core.down = Unavailable(status=502)
        self.publisher.run_pass()
        self.publisher.run_pass()

        self.core.down = None
        self.publisher.run_pass()

        self.assertEqual(self.lines(), [DOWN_LINE, AGAIN_LINE])
        self.assertEqual(self.core.shield_bodies(), self.expected())

    def test_changes_made_while_core_is_away_arrive_when_it_answers(self) -> None:
        self.publisher.run_pass()
        erika = self.entity(self.erika)
        self.core.down = Unavailable(status=502)
        max_id = self.add_person("Max Muster", "eu")
        with self.database() as conn:
            people.delete_owned_person(conn, self.owner, self.erika)
        self.publisher.changed()
        self.publisher.run_pass()

        self.core.down = None
        self.publisher.run_pass()

        self.assertNotIn(erika, self.core.states)
        self.assertIn(self.entity(max_id), self.core.states)
        self.assertEqual(self.core.shield_bodies(), self.expected())

    def test_refused_token_writes_one_line_over_several_ticks(self) -> None:
        self.core.down = Refused(status=401)
        for _ in range(3):
            self.publisher.run_pass()

        self.assertEqual(self.lines(), ["ha: token refused (HTTP 401)"])

        self.core.down = None
        self.publisher.run_pass()

        self.assertEqual(self.lines(), ["ha: token refused (HTTP 401)", AGAIN_LINE])
        self.assertEqual(self.core.shield_bodies(), self.expected())

    def test_a_change_between_refused_and_no_answer_writes_each_line(self) -> None:
        for down in (Refused(status=401), Unavailable(status=502), Refused(status=403)):
            self.core.down = down
            self.publisher.run_pass()
            self.publisher.run_pass()

        self.assertEqual(
            self.lines(),
            ["ha: token refused (HTTP 401)", DOWN_LINE, "ha: token refused (HTTP 403)"],
        )

    def test_unexpected_error_writes_its_class_only_and_the_next_pass_runs(self) -> None:
        self.core.raises = RuntimeError(f"{WORK_ADDRESS} Erika Muster ca-1000")
        self.publisher.run_pass()
        self.publisher.run_pass()

        self.assertEqual(self.lines(), ["ha: unexpected RuntimeError"])

        self.core.raises = None
        self.publisher.run_pass()

        self.assertEqual(self.core.shield_bodies(), self.expected())
        self.core.raises = ValueError("x")
        self.publisher.run_pass()
        self.core.raises = RuntimeError("y")
        self.publisher.run_pass()
        self.assertEqual(
            self.lines(),
            [
                "ha: unexpected RuntimeError",
                "ha: unexpected ValueError",
                "ha: unexpected RuntimeError",
            ],
        )

    def test_unexpected_error_after_a_good_pass_writes_its_line_again(self) -> None:
        self.core.raises = RuntimeError()
        self.publisher.run_pass()
        self.core.raises = None
        self.publisher.run_pass()

        self.core.raises = RuntimeError()
        self.publisher.run_pass()

        self.assertEqual(self.lines(), ["ha: unexpected RuntimeError"] * 2)

    def test_locked_database_sends_nothing_stays_dirty_and_the_next_tick_sends(self) -> None:
        self.busy_timeout_ms = 0
        with self.database() as holder:
            holder.execute("BEGIN IMMEDIATE")
            self.publisher.run_pass()
            holder.execute("ROLLBACK")

        self.assertEqual(self.core.take_calls(), [])
        self.assertEqual(self.err.getvalue(), "")

        self.publisher.run_pass()

        self.assertEqual(self.core.take_calls()[0], ("list",))
        self.assertEqual(self.core.shield_bodies(), self.expected())

    def test_a_change_marked_during_a_read_is_read_at_the_next_pass(self) -> None:
        self.publisher.run_pass()
        opening = self.open_database

        def open_while_marked() -> sqlite3.Connection:
            self.open_database = opening
            self.publisher.changed()
            return opening()

        self.open_database = open_while_marked
        self.publisher.changed()
        self.publisher.run_pass()
        opened = self.opened

        self.publisher.run_pass()

        self.assertEqual(self.opened, opened + 1)
        self.publisher.run_pass()
        self.assertEqual(self.opened, opened + 1)

    def test_a_database_that_cannot_be_opened_writes_its_class_and_stays_dirty(self) -> None:
        """Only a busy database is quiet; any other database error is unexpected."""
        self.db = self.db.parent

        self.publisher.run_pass()
        self.publisher.run_pass()

        self.assertEqual(self.opened, 2)
        self.assertEqual(self.lines(), ["ha: unexpected OperationalError"])
        self.assertEqual(self.core.take_calls(), [])

    def test_a_damaged_database_writes_its_class_and_sends_nothing(self) -> None:
        def broken() -> sqlite3.Connection:
            raise sqlite3.DatabaseError("file is not a database")

        self.open_database = broken
        self.publisher.run_pass()

        self.assertEqual(self.lines(), ["ha: unexpected DatabaseError"])
        self.assertEqual(self.core.take_calls(), [])

    def test_no_line_names_a_person_broker_or_mailbox(self) -> None:
        self.observe("ca-1000")
        self.core.down = Unavailable(status=502)
        self.cycle_done()
        self.publisher.run_pass()
        self.core.down = None
        self.core.notify_answer = Failed(status=500)
        self.publisher.run_pass()

        for secret in (WORK_ADDRESS, "Erika", "ca-1000", OWNER):
            self.assertNotIn(secret, self.err.getvalue())


class EntityFailureTest(PublisherTestCase):
    """A call that fails for one entity stops neither the other sensors nor the notices."""

    REMOVE_405 = "ha: could not remove a sensor (rejected HTTP 405)"

    def test_core_that_rejects_every_delete_blanks_the_stale_sensor_and_sends_the_rest(
        self,
    ) -> None:
        """The proxy may not pass DELETE on: the old name leaves Core's state all the same."""
        self.core.states[STALE] = "3"
        self.core.bodies[STALE] = OLD_BODY
        self.core.failing[("delete",)] = Rejected(status=405)
        self.observe("ca-1000")
        self.cycle_done()

        self.publisher.run_pass()
        for _ in range(3):
            self.publisher.run_pass()
        self.publisher.changed()
        self.publisher.run_pass()

        self.assertEqual(self.core.bodies.pop(STALE), BLANKED)
        self.assertEqual(self.core.shield_bodies(), self.expected())
        self.assertEqual(self.core.calls.count(("post", STALE)), 1)
        self.assertEqual(len(self.notify_calls(self.core.calls)), 1)
        self.assertEqual(self.ledger(), [(None, "ca-1000")])
        self.assertEqual(self.lines(), [self.REMOVE_405])

    def test_persons_deleted_while_core_rejects_deletes_lose_their_names_with_one_line(
        self,
    ) -> None:
        max_id = self.add_person("Max Muster", "eu")
        self.publisher.run_pass()
        erika, max_entity = self.entity(self.erika), self.entity(max_id)
        self.assertIn("Erika", str(self.core.bodies[erika]))
        self.core.failing[("delete",)] = Rejected(status=405)

        for person_id in (self.erika, max_id):
            with self.database() as conn:
                people.delete_owned_person(conn, self.owner, person_id)
            self.publisher.changed()
            self.publisher.run_pass()
            self.publisher.run_pass()

        self.assertEqual(self.core.bodies.pop(erika), BLANKED)
        self.assertEqual(self.core.bodies.pop(max_entity), BLANKED)
        self.assertEqual(self.core.shield_bodies(), self.expected())
        self.assertEqual(self.core.calls.count(("post", erika)), 2)
        self.assertEqual(self.core.calls.count(("post", max_entity)), 2)
        self.assertEqual(self.lines(), [self.REMOVE_405])

    def test_blanking_that_fails_is_tried_again_at_the_next_tick(self) -> None:
        self.core.states[STALE] = "3"
        self.core.bodies[STALE] = OLD_BODY
        self.core.failing[("delete",)] = Rejected(status=405)
        self.core.failing[("post", STALE)] = Failed(status=500)
        self.publisher.run_pass()
        self.publisher.run_pass()
        self.assertEqual(self.core.bodies[STALE], OLD_BODY)

        del self.core.failing[("post", STALE)]
        self.publisher.run_pass()
        self.publisher.run_pass()

        self.assertEqual(self.core.bodies.pop(STALE), BLANKED)
        self.assertEqual(self.core.shield_bodies(), self.expected())
        self.assertEqual(self.core.calls.count(("post", STALE)), 3)
        self.assertEqual(
            self.lines(), ["ha: could not remove a sensor (failed HTTP 500)", self.REMOVE_405]
        )

    def test_blanked_sensor_is_not_blanked_again_when_a_late_listing_finds_it(self) -> None:
        self.core.failing[("list",)] = Unexpected(name="AnswerTooLarge")
        self.publisher.run_pass()
        erika = self.entity(self.erika)
        self.core.failing[("delete",)] = Rejected(status=405)
        with self.database() as conn:
            people.delete_owned_person(conn, self.owner, self.erika)
        self.publisher.changed()
        self.publisher.run_pass()
        self.assertEqual(self.core.bodies[erika], BLANKED)

        del self.core.failing[("list",)]
        self.publisher.changed()
        self.publisher.run_pass()

        self.assertEqual(self.core.calls.count(("list",)), 3)
        self.assertEqual(self.core.calls.count(("post", erika)), 2)

    def test_listing_over_the_size_cap_still_sends_the_sensors_and_the_notice(self) -> None:
        self.core.states[STALE] = "3"
        self.core.failing[("list",)] = Unexpected(name="AnswerTooLarge")
        self.observe("ca-1000")
        self.cycle_done()

        for _ in range(3):
            self.publisher.run_pass()

        self.assertEqual(self.core.shield_bodies(), self.expected())
        self.assertIn(STALE, self.core.states)
        self.assertEqual(self.core.calls.count(("list",)), 1)
        self.assertEqual(len(self.notify_calls(self.core.calls)), 1)
        self.assertEqual(self.ledger(), [(None, "ca-1000")])
        self.assertEqual(
            self.lines(), ["ha: could not list the sensors (unexpected AnswerTooLarge)"]
        )

        del self.core.failing[("list",)]
        self.publisher.changed()
        self.publisher.run_pass()

        self.assertNotIn(STALE, self.core.states)
        self.assertEqual(len(self.lines()), 1)

    def test_rejected_post_for_one_person_sends_the_others_and_a_tick_tries_it_again(
        self,
    ) -> None:
        max_id = self.add_person("Max Muster", "eu")
        erika = self.entity(self.erika)
        self.core.failing[("post", erika)] = Rejected(status=400)
        self.observe("ca-1000")
        self.cycle_done()

        self.publisher.run_pass()
        self.publisher.run_pass()

        expected = self.expected()
        self.assertNotIn(erika, self.core.states)
        self.assertEqual(self.core.bodies[self.entity(max_id)], expected[self.entity(max_id)])
        self.assertEqual(self.core.bodies[WORK_MAILBOX_ENTITY], expected[WORK_MAILBOX_ENTITY])
        self.assertEqual(self.core.calls.count(("post", erika)), 2)
        self.assertEqual(len(self.notify_calls(self.core.calls)), 1)
        self.assertEqual(self.lines(), ["ha: could not update a sensor (rejected HTTP 400)"])

        del self.core.failing[("post", erika)]
        self.publisher.run_pass()
        self.publisher.run_pass()

        self.assertEqual(self.core.shield_bodies(), expected)
        self.assertEqual(self.core.take_calls()[-1], ("get", WORK_MAILBOX_ENTITY))
        self.assertEqual(len(self.lines()), 1)

    def test_post_that_fails_again_after_a_success_writes_its_line_again(self) -> None:
        erika = self.entity(self.erika)
        self.core.failing[("post", erika)] = Rejected(status=400)
        self.publisher.run_pass()
        del self.core.failing[("post", erika)]
        self.publisher.run_pass()

        self.derive(self.erika)
        self.core.failing[("post", erika)] = Rejected(status=400)
        self.publisher.changed()
        self.publisher.run_pass()

        self.assertEqual(self.lines(), ["ha: could not update a sensor (rejected HTTP 400)"] * 2)

    def test_delete_that_fails_again_after_a_success_writes_its_line_again(self) -> None:
        self.core.states[STALE] = "3"
        self.core.failing[("delete",)] = Failed(status=500)
        self.publisher.run_pass()
        del self.core.failing[("delete",)]
        self.publisher.run_pass()

        self.core.failing[("delete",)] = Failed(status=500)
        with self.database() as conn:
            people.delete_owned_person(conn, self.owner, self.erika)
        self.publisher.changed()
        self.publisher.run_pass()

        self.assertEqual(self.lines(), ["ha: could not remove a sensor (failed HTTP 500)"] * 2)

    def test_failing_removals_and_posts_each_keep_their_one_line(self) -> None:
        self.core.states[STALE] = "3"
        self.core.failing[("delete",)] = Failed(status=500)
        self.core.failing[("post", self.entity(self.erika))] = Rejected(status=400)

        for _ in range(3):
            self.publisher.run_pass()

        self.assertEqual(
            self.lines(),
            [
                "ha: could not remove a sensor (failed HTTP 500)",
                "ha: could not update a sensor (rejected HTTP 400)",
            ],
        )

    def test_person_deleted_after_a_failed_update_still_loses_the_sensor(self) -> None:
        """Core still holds the older state with the name; the delete must reach it."""
        self.publisher.run_pass()
        erika = self.entity(self.erika)
        self.derive(self.erika)
        self.core.failing[("post", erika)] = Rejected(status=400)
        self.publisher.changed()
        self.publisher.run_pass()
        self.assertIn("Erika", str(self.core.bodies[erika]))

        with self.database() as conn:
            people.delete_owned_person(conn, self.owner, self.erika)
        self.publisher.changed()
        self.publisher.run_pass()

        self.assertNotIn(erika, self.core.states)
        self.assertEqual(self.core.shield_bodies(), self.expected())

    def test_core_restart_while_one_post_fails_brings_the_others_back_at_the_next_tick(
        self,
    ) -> None:
        max_id = self.add_person("Max Muster", "eu")
        erika = self.entity(self.erika)
        self.core.failing[("post", erika)] = Rejected(status=400)
        self.publisher.run_pass()
        self.publisher.run_pass()
        self.core.restart()

        self.publisher.run_pass()

        expected = self.expected()
        del expected[erika]
        self.assertEqual(self.core.shield_bodies(), expected)
        self.assertIn(self.entity(max_id), self.core.states)

    def test_failing_work_mailbox_post_is_retried_alone_not_with_every_sensor(self) -> None:
        """Its 404 at a tick is the failed post, not a Core that lost its states."""
        self.core.failing[("post", WORK_MAILBOX_ENTITY)] = Rejected(status=400)
        for _ in range(3):
            self.publisher.run_pass()

        self.assertEqual(self.core.calls.count(("post", self.entity(self.erika))), 1)
        self.assertEqual(self.core.calls.count(("post", WORK_MAILBOX_ENTITY)), 3)

    def test_failed_post_after_core_lost_its_states_is_sent_at_the_next_tick(self) -> None:
        self.publisher.run_pass()
        erika = self.entity(self.erika)
        self.core.restart()
        self.core.failing[("post", erika)] = Failed(status=500)
        self.publisher.run_pass()
        self.assertNotIn(erika, self.core.states)

        del self.core.failing[("post", erika)]
        self.publisher.run_pass()

        self.assertEqual(self.core.shield_bodies(), self.expected())

    def test_tick_whose_read_fails_in_core_writes_no_outage_line(self) -> None:
        self.publisher.run_pass()
        self.core.failing[("get", WORK_MAILBOX_ENTITY)] = Failed(status=500)
        self.publisher.run_pass()
        self.publisher.run_pass()
        del self.core.failing[("get", WORK_MAILBOX_ENTITY)]
        self.publisher.run_pass()

        self.assertEqual(self.core.take_calls()[-3:], [("get", WORK_MAILBOX_ENTITY)] * 3)
        self.assertEqual(self.err.getvalue(), "")

    def test_core_without_an_answer_still_stops_the_pass_with_one_line(self) -> None:
        """Reachability alone holds back sensors and notices."""
        self.core.states[STALE] = "3"
        self.observe("ca-1000")
        self.cycle_done()
        self.core.down = Unavailable(status=502)
        for _ in range(3):
            self.publisher.run_pass()

        self.assertEqual(self.notify_calls(self.core.calls), [])
        self.assertEqual(self.core.shield_bodies(), {})
        self.assertEqual(self.lines(), [DOWN_LINE])

        self.core.down = None
        self.publisher.run_pass()

        self.assertNotIn(STALE, self.core.states)
        self.assertEqual(self.core.shield_bodies(), self.expected())
        self.assertEqual(len(self.notify_calls(self.core.calls)), 1)
        self.assertEqual(self.lines(), [DOWN_LINE, AGAIN_LINE])


class NotificationTest(PublisherTestCase):
    def test_new_evidence_is_notified_once_and_recorded_across_a_restart(self) -> None:
        """Covers AE4 and R14."""
        self.observe("ca-1000", "ca-1001")
        self.cycle_done()

        self.publisher.run_pass()

        calls = self.core.take_calls()
        self.assertEqual(
            self.notify_calls(calls),
            [("notify", NOTIFY.entity_id, "Databroker Shield", "Arbeits-Postfach: 2 neue Broker")],
        )
        self.assertLess(
            calls.index(("get", NOTIFY.entity_id)), calls.index(self.notify_calls(calls)[0])
        )
        self.assertEqual(self.ledger(), [(None, "ca-1000"), (None, "ca-1001")])

        restarted = self.new_publisher()
        self.cycle_done(restarted)
        restarted.run_pass()

        self.assertEqual(self.notify_calls(self.core.take_calls()), [])

    def test_a_tick_without_a_cycle_sends_no_notification(self) -> None:
        self.observe("ca-1000")
        self.publisher.run_pass()

        self.publisher.run_pass()

        self.assertEqual(self.notify_calls(self.core.calls), [])
        self.assertEqual(self.ledger(), [])

    def test_a_cycle_without_new_evidence_makes_no_call(self) -> None:
        self.cycle_done()

        self.publisher.run_pass()

        self.assertNotIn(("get", NOTIFY.entity_id), self.core.calls)
        self.assertEqual(self.notify_calls(self.core.calls), [])

    def test_failed_notify_call_stays_pending_and_the_next_cycle_sends_it_once(self) -> None:
        """Covers AE5."""
        self.observe("ca-1000")
        self.core.notify_answer = Failed(status=500)
        self.cycle_done()
        self.publisher.run_pass()
        self.publisher.run_pass()
        self.assertEqual(len(self.notify_calls(self.core.take_calls())), 1)
        self.assertEqual(self.ledger(), [])

        self.core.notify_answer = Done()
        self.cycle_done()
        self.publisher.run_pass()
        self.cycle_done()
        self.publisher.run_pass()

        self.assertEqual(
            self.notify_calls(self.core.take_calls()),
            [("notify", NOTIFY.entity_id, "Databroker Shield", "Arbeits-Postfach: 1 neuer Broker")],
        )
        self.assertEqual(self.ledger(), [(None, "ca-1000")])
        self.assertEqual(
            self.lines(),
            ["ha: notification failed (failed HTTP 500); it is tried again after the next cycle"],
        )

    def test_repeated_notify_failures_write_one_line(self) -> None:
        self.observe("ca-1000")
        self.core.notify_answer = Failed(status=500)
        for _ in range(3):
            self.cycle_done()
            self.publisher.run_pass()

        self.assertEqual(len(self.lines()), 1)

    def test_notify_failure_after_a_success_writes_its_line_again(self) -> None:
        self.observe("ca-1000")
        self.core.notify_answer = Failed(status=500)
        self.cycle_done()
        self.publisher.run_pass()
        self.core.notify_answer = Done()
        self.cycle_done()
        self.publisher.run_pass()

        self.observe("ca-1001")
        self.core.notify_answer = Failed(status=500)
        self.cycle_done()
        self.publisher.run_pass()

        self.assertEqual(len(self.lines()), 2)

    def test_pending_notices_of_a_cycle_while_core_is_away_are_sent_once_it_answers(
        self,
    ) -> None:
        """Covers AE5: the change from unavailable to available sends pending notices."""
        self.publisher.run_pass()
        self.core.take_calls()
        self.observe("ca-1000")
        self.core.down = Unavailable(status=502)
        self.cycle_done()
        self.publisher.run_pass()
        self.assertEqual(self.ledger(), [])
        self.assertEqual(self.core.take_calls(), [("post", WORK_MAILBOX_ENTITY)])

        self.core.down = None
        self.publisher.run_pass()
        self.publisher.run_pass()

        self.assertEqual(len(self.notify_calls(self.core.take_calls())), 1)
        self.assertEqual(self.ledger(), [(None, "ca-1000")])
        self.assertEqual(self.lines(), [DOWN_LINE, AGAIN_LINE])

    def test_notify_call_without_an_answer_waits_for_the_next_cycle_without_flapping(
        self,
    ) -> None:
        """Only the notify call fails while states answer: one line, no retry per tick."""
        self.publisher.run_pass()
        self.observe("ca-1000")
        self.core.notify_answer = Unavailable(status=None)
        self.cycle_done()
        for _ in range(4):
            self.publisher.run_pass()

        calls = self.core.take_calls()
        self.assertEqual(len(self.notify_calls(calls)), 1)
        self.assertEqual(calls[-3:], [("get", WORK_MAILBOX_ENTITY)] * 3)
        self.assertEqual(
            self.lines(),
            ["ha: notification failed (unavailable); it is tried again after the next cycle"],
        )

        self.core.notify_answer = Done()
        self.cycle_done()
        self.publisher.run_pass()

        self.assertEqual(len(self.notify_calls(self.core.calls)), 1)
        self.assertEqual(self.ledger(), [(None, "ca-1000")])

    def test_a_failed_notification_is_sent_again_when_core_answers_after_a_failure(
        self,
    ) -> None:
        """Covers R14: tried again after the next cycle or when HA answers again."""
        self.observe("ca-1000")
        self.core.notify_answer = Failed(status=500)
        self.cycle_done()
        self.publisher.run_pass()
        self.core.notify_answer = Done()
        self.core.down = Unavailable(status=502)
        self.publisher.run_pass()
        self.assertEqual(self.ledger(), [])

        self.core.down = None
        self.publisher.run_pass()

        self.assertEqual(len(self.notify_calls(self.core.calls)), 2)
        self.assertEqual(self.ledger(), [(None, "ca-1000")])

    def test_refused_notify_call_is_a_failed_notification(self) -> None:
        self.observe("ca-1000")
        self.core.notify_answer = Refused(status=403)
        self.cycle_done()

        self.publisher.run_pass()
        self.publisher.run_pass()

        self.assertEqual(
            self.lines(),
            ["ha: notification failed (refused HTTP 403); it is tried again after the next cycle"],
        )
        self.assertEqual(self.ledger(), [])

    def test_failed_read_of_the_notify_entity_is_a_failed_notification(self) -> None:
        self.observe("ca-1000")
        self.core.get_state = lambda entity_id: Failed(status=500)
        self.cycle_done()

        self.publisher.run_pass()

        self.assertEqual(
            self.lines(),
            ["ha: notification failed (failed HTTP 500); it is tried again after the next cycle"],
        )
        self.assertEqual(self.notify_calls(self.core.calls), [])

    def test_without_a_notify_entity_no_call_is_made_and_the_ledger_stays_empty(self) -> None:
        """Covers R15."""
        publisher = self.new_publisher(notify=None)
        self.observe("ca-1000", "ca-1001")
        self.cycle_done(publisher)

        publisher.run_pass()

        self.assertNotIn(("get", NOTIFY.entity_id), self.core.calls)
        self.assertEqual(self.notify_calls(self.core.calls), [])
        self.assertEqual(self.ledger(), [])
        self.assertEqual(self.core.shield_bodies(), self.expected())

    def assert_waits_for_the_entity(self) -> None:
        self.observe("ca-1000")
        for _ in range(2):
            self.cycle_done()
            self.publisher.run_pass()

        self.assertEqual(self.notify_calls(self.core.calls), [])
        self.assertEqual(self.ledger(), [])
        self.assertEqual(self.lines(), [MISSING_LINE])

        self.core.states[NOTIFY.entity_id] = "unknown"
        for _ in range(2):
            self.cycle_done()
            self.publisher.run_pass()

        self.assertEqual(len(self.notify_calls(self.core.calls)), 1)
        self.assertEqual(self.ledger(), [(None, "ca-1000")])
        self.assertEqual(self.lines(), [MISSING_LINE])

    def test_absent_notify_entity_keeps_notices_logs_once_and_sends_once_it_exists(self) -> None:
        del self.core.states[NOTIFY.entity_id]
        self.assert_waits_for_the_entity()

    def test_unavailable_notify_entity_keeps_notices_and_sends_once_it_answers(self) -> None:
        self.core.states[NOTIFY.entity_id] = "unavailable"
        self.assert_waits_for_the_entity()

    def test_missing_entity_after_it_was_found_writes_its_line_again(self) -> None:
        self.observe("ca-1000")
        del self.core.states[NOTIFY.entity_id]
        self.cycle_done()
        self.publisher.run_pass()
        self.core.states[NOTIFY.entity_id] = "unknown"
        self.cycle_done()
        self.publisher.run_pass()

        self.observe("ca-1001")
        del self.core.states[NOTIFY.entity_id]
        self.cycle_done()
        self.publisher.run_pass()

        self.assertEqual(self.lines(), [MISSING_LINE, MISSING_LINE])

    def test_a_ledger_write_that_fails_after_sending_is_retried_without_a_second_call(
        self,
    ) -> None:
        self.observe("ca-1000")
        self.cycle_done()
        opening = self.open_database
        reads = []

        def locked_after_the_read() -> sqlite3.Connection:
            reads.append(1)
            if len(reads) == 2:
                raise sqlite3.OperationalError("database is locked")
            return opening()

        self.open_database = locked_after_the_read
        self.publisher.run_pass()
        self.assertEqual(len(self.notify_calls(self.core.calls)), 1)
        self.assertEqual(self.ledger(), [])

        self.cycle_done()
        self.publisher.run_pass()

        self.assertEqual(len(self.notify_calls(self.core.calls)), 1)
        self.assertEqual(self.ledger(), [(None, "ca-1000")])


class ThreadTest(PublisherTestCase):
    def wait_for(self, condition, timeout: float = 10.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if condition():
                return True
            time.sleep(0.01)
        return condition()

    def start_thread(self) -> PublisherThread:
        thread = PublisherThread(self.publisher)
        thread.start()
        self.addCleanup(thread.stop)
        return thread

    def test_thread_runs_a_first_pass_and_each_wake_runs_one_more(self) -> None:
        """The tick is 30 s, so a pass within the deadline is the wake's doing."""
        thread = self.start_thread()
        self.assertTrue(self.wait_for(lambda: WORK_MAILBOX_ENTITY in self.core.states))
        max_id = self.add_person("Max Muster", "eu")

        thread.changed()

        self.assertTrue(self.wait_for(lambda: self.entity(max_id) in self.core.states))
        self.observe("ca-1000")
        thread.cycle_done(CYCLE)
        self.assertTrue(self.wait_for(lambda: self.core.states[WORK_MAILBOX_ENTITY] == "1"))
        self.assertTrue(self.wait_for(lambda: self.ledger() == [(None, "ca-1000")]))

    def test_stop_ends_the_daemon_thread(self) -> None:
        thread = PublisherThread(self.publisher)
        thread.start()
        self.assertTrue(self.wait_for(lambda: WORK_MAILBOX_ENTITY in self.core.states))
        (running,) = [t for t in threading.enumerate() if t.name == "ha-publisher"]
        self.assertTrue(running.daemon)

        stopping = threading.Thread(target=thread.stop)
        stopping.start()
        stopping.join(10)

        self.assertFalse(stopping.is_alive())
        self.assertFalse(running.is_alive())
