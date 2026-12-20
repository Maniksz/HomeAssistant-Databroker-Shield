"""Tests for the HA store: the snapshot, pending notices and the notice ledger.

Evidence reaches a person's notification scope only through a confirmed mail
address of that person, current or former, and never through the work mailbox
address (R2). Nothing in this slice confirms an address, so tests set
``verified_at`` directly.
"""

import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from databroker_shield import approval, evidence, followups, people, store
from databroker_shield.applicability import applicable_entries
from databroker_shield.ha_state import (
    WORK_MAILBOX,
    CycleOutcome,
    Notices,
    PersonFacts,
    PersonScope,
    RoundNotice,
    ScanWord,
    SendingWord,
    Snapshot,
    SyncWord,
    desired_states,
    diff,
    digest,
    person_entity_id,
)
from databroker_shield.ha_store import (
    next_clock_change,
    pending_notices,
    read_snapshot,
    record_sent,
)
from databroker_shield.matching import FolderRole, MatchKind
from databroker_shield.metrics import Counter, Gauge, LetterCounts
from databroker_shield.outcomes import Answer
from databroker_shield.people import IdentityStatus
from databroker_shield.requests import LetterState, ReplyClass, RequestStatus, derive_drafts
from tests.upstream_fixture import sync_fixture

NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
WORK_ADDRESS = "work.sentinel@example.org"
ERIKA_ADDRESS = "erika.sentinel@example.org"
OWNER = "sentinel-user-a"
DONE = CycleOutcome(started=NOW, sync=SyncWord.OK, scan=ScanWord.DONE, scan_finished=True)


class HaStoreTestCase(unittest.TestCase):
    """A synced database where owner A has Erika, with one unconfirmed address."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.conn = store.connect(Path(directory.name) / "test.sqlite3")
        self.addCleanup(self.conn.close)
        sync_fixture(self.conn, now=NOW)
        self.a = people.parse_ha_user([OWNER])
        self.erika = self.add_person("Erika Muster", ERIKA_ADDRESS)

    def add_person(self, name: str, address: str) -> int:
        email = people.parse_email(address)
        return people.add_owned_person(self.conn, self.a, name, email, now=NOW)

    def add_region(self, person_id: int, code: str) -> None:
        region = people.parse_region_code(code)
        people.add_owned_region(self.conn, self.a, person_id, region, now=NOW)

    def observe(
        self, mailbox: str, broker_key: str, *, sender: str = "a.example.org", day: int = 1
    ):
        seen = evidence.Observation(
            broker_key=broker_key,
            role=FolderRole.MAIN,
            sender_domain=sender,
            kind=MatchKind.WEBSITE_DOMAIN,
            received=datetime(2026, 12, day, tzinfo=UTC),
        )
        with store.transaction(self.conn):
            return evidence.merge(self.conn, mailbox, [seen])

    def confirm(self, person_id: int, address: str) -> None:
        cursor = self.conn.execute(
            "UPDATE identity SET verified_at = '2026-12-17T08:00:00+00:00'"
            " WHERE person_id = ? AND normalized = ?",
            (person_id, address),
        )
        self.assertEqual(cursor.rowcount, 1)

    def key(self, person_id: int) -> str:
        return self.conn.execute("SELECT ha_key FROM person WHERE id = ?", (person_id,)).fetchone()[
            0
        ]

    def snapshot(
        self,
        address: str | None = WORK_ADDRESS,
        *,
        configured: bool = True,
        blocked: bool = False,
        now: datetime = NOW,
    ) -> Snapshot:
        return read_snapshot(
            self.conn,
            mailbox_address=address,
            last_cycle=DONE,
            now=now,
            sending_configured=configured,
            login_refused=blocked,
        )

    def request(
        self,
        person_id: int,
        broker_key: str,
        status: RequestStatus = RequestStatus.DRAFT,
        letter_id: int | None = None,
    ) -> None:
        """One GDPR request to the broker, stamped like an approval unless it is a draft."""
        stamp = None if status is RequestStatus.DRAFT else store.utc_iso(NOW)
        self.conn.execute(
            "INSERT INTO request (person_id, broker_key, law, basis, regions, round, trigger,"
            " status, created_at, approved_at, approved_recipient, approved_text_sha,"
            " approved_broker_sha, letter_id)"
            " VALUES (?, ?, 'gdpr', 'statutory', '[\"eu\"]', 1, 'derived', ?, ?, ?, ?, ?, ?, ?)",
            (
                person_id,
                broker_key,
                status.value,
                store.utc_iso(NOW),
                stamp,
                stamp and "privacy.sentinel@broker.example",
                stamp and "a" * 64,
                stamp and "b" * 64,
                letter_id,
            ),
        )

    def letter(self, person_id: int, broker_key: str, state: LetterState) -> int:
        """A letter to the broker with an invented reference, recipient and Message-ID."""
        sent = state is LetterState.SENT
        cursor = self.conn.execute(
            "INSERT INTO letter (person_id, broker_key, recipient, sender, laws, reference,"
            " message_id, state, smtp_code, created_at, sent_at)"
            " VALUES (?, ?, 'privacy.sentinel@broker.example', ?, '[\"gdpr\"]', ?, ?, ?, ?, ?, ?)",
            (
                person_id,
                broker_key,
                WORK_ADDRESS,
                f"REF-SENTINEL-{person_id}-{broker_key}",
                f"<{person_id}.{broker_key}.sentinel@mail.example.org>",
                state.value,
                "550" if state is LetterState.REFUSED else None,
                store.utc_iso(NOW),
                store.utc_iso(NOW) if sent else None,
            ),
        )
        assert cursor.lastrowid is not None
        return cursor.lastrowid

    def handed_over(self, letter_id: int) -> datetime:
        """The letter's outcome waits for its deadline, which is returned."""
        with store.transaction(self.conn):
            followups.handed_over(self.conn, letter_id, store.load_current(self.conn))
        (deadline,) = self.conn.execute(
            "SELECT deadline_at FROM outcome WHERE letter_id = ?", (letter_id,)
        ).fetchone()
        return datetime.fromisoformat(deadline)

    def reply(self, letter_id: int, reply_class: ReplyClass, at: datetime) -> None:
        """A reply ledgered and folded into its letter's outcome, as the scan stores one."""
        with store.transaction(self.conn):
            (count,) = self.conn.execute("SELECT count(*) FROM reply").fetchone()
            self.conn.execute(
                "INSERT INTO reply (id_sha, letter_id, class, folder_role, received_at)"
                " VALUES (?, ?, ?, 'main', ?)",
                (f"{count + 1:064x}", letter_id, reply_class.value, store.utc_iso(at)),
            )
            followups.apply(
                self.conn,
                letter_id,
                [Answer(at=at, reply_class=reply_class)],
                store.load_current(self.conn),
            )

    def log_mail(self, kind: str, age: timedelta) -> None:
        code = kind == "code"
        self.conn.execute(
            "INSERT INTO send_log (kind, sent_at, owner_user_id, address_sha) VALUES (?, ?, ?, ?)",
            (kind, store.utc_iso(NOW - age), OWNER if code else None, "c" * 64 if code else None),
        )

    def pause(self, until: datetime) -> None:
        self.conn.execute(
            "INSERT INTO send_pause (id, until, reason) VALUES (1, ?, 'quota')",
            (store.utc_iso(until),),
        )

    def pending(self, address: str | None = WORK_ADDRESS) -> tuple[Notices, ...]:
        return pending_notices(self.conn, mailbox_address=address)

    def person_facts(self, person_id: int) -> PersonFacts:
        (facts,) = [p for p in self.snapshot().persons if p.ha_key == self.key(person_id)]
        return facts


class PersonScopeTest(HaStoreTestCase):
    """Covers R2."""

    def test_work_mailbox_evidence_enters_no_person_scope_even_through_a_confirmed_identity(
        self,
    ) -> None:
        people.add_owned_identity(
            self.conn,
            self.a,
            self.erika,
            people.parse_email(WORK_ADDRESS),
            IdentityStatus.CURRENT,
            now=NOW,
        )
        self.confirm(self.erika, WORK_ADDRESS)
        self.observe(WORK_ADDRESS, "ca-1000")

        self.assertEqual(self.pending(), (Notices(scope=WORK_MAILBOX, broker_keys=("ca-1000",)),))

    def test_evidence_for_an_address_counts_for_its_person_only_once_confirmed(self) -> None:
        self.observe(ERIKA_ADDRESS, "ca-1000")
        self.assertEqual(self.pending(), ())

        self.confirm(self.erika, ERIKA_ADDRESS)

        self.assertEqual(
            self.pending(),
            (
                Notices(
                    scope=PersonScope(ha_key=self.key(self.erika), name="Erika Muster"),
                    broker_keys=("ca-1000",),
                ),
            ),
        )

    def test_a_former_confirmed_address_still_counts(self) -> None:
        former = people.parse_email("old.sentinel@example.org")
        people.add_owned_identity(
            self.conn, self.a, self.erika, former, IdentityStatus.FORMER, now=NOW
        )
        self.confirm(self.erika, former.address)
        self.observe(former.address, "ca-1001")

        (notices,) = self.pending()

        self.assertEqual(
            (notices.scope.ha_key, notices.broker_keys), (self.key(self.erika), ("ca-1001",))
        )

    def test_without_a_work_mailbox_a_confirmed_address_reaches_its_person_and_nothing_else(
        self,
    ) -> None:
        self.confirm(self.erika, ERIKA_ADDRESS)
        self.observe(ERIKA_ADDRESS, "ca-1000")
        self.observe(WORK_ADDRESS, "ca-1001")

        (notices,) = self.pending(None)

        self.assertEqual((notices.scope.name, notices.broker_keys), ("Erika Muster", ("ca-1000",)))


class SnapshotTest(HaStoreTestCase):
    def test_person_state_counts_the_brokers_the_drafts_come_from(self) -> None:
        """Covers R1 and AE1: for eu only, the derivation drafts one GDPR draft per broker."""
        self.add_region(self.erika, "eu")
        before = self.person_facts(self.erika)

        created = derive_drafts(self.conn, now=NOW, person_id=self.erika).added

        after = self.person_facts(self.erika)
        self.assertGreater(created, 0)
        self.assertEqual((before.applicable, before.drafts), (created, 0))
        self.assertEqual((after.applicable, after.drafts), (created, created))
        self.assertEqual(after.name, "Erika Muster")

    def test_two_regions_count_each_broker_once_while_drafts_count_each_law(self) -> None:
        """A broker for eu and california gets two drafts but counts once (R1)."""
        self.add_region(self.erika, "eu")
        self.add_region(self.erika, "california")
        records = store.load_current(self.conn)
        expected = len(applicable_entries(["california", "eu"], records, NOW).brokers)

        derive_drafts(self.conn, now=NOW, person_id=self.erika)

        facts = self.person_facts(self.erika)
        self.assertEqual(facts.applicable, expected)
        self.assertGreater(facts.drafts, facts.applicable)

    def test_a_date_gated_law_counts_what_the_derivation_drafts_at_the_given_instant(self) -> None:
        """No first-build-out law is date-gated today; if one were, ``now`` would decide."""
        self.add_region(self.erika, "eu")
        self.conn.execute(
            "UPDATE upstream_record SET fields = json_set(fields, '$.law', 'dpdp')"
            " WHERE kind = 'place' AND key = 'eu'"
        )

        created = derive_drafts(self.conn, now=NOW, person_id=self.erika).added

        self.assertEqual(self.person_facts(self.erika).applicable, created)

    def test_no_region_or_only_regions_outside_the_first_buildout_count_zero(self) -> None:
        uk = self.add_person("Uma Muster", "uma@example.org")
        self.add_region(uk, "uk")
        cli = people.add_person(self.conn, "Cli Person", now=NOW)

        counts = {
            person_id: self.person_facts(person_id).applicable
            for person_id in (self.erika, uk, cli)
        }

        self.assertEqual(counts, {self.erika: 0, uk: 0, cli: 0})

    def test_a_person_sensor_counts_the_persons_regions(self) -> None:
        """Covers R13: a count, never a region name."""
        self.add_region(self.erika, "eu")
        self.add_region(self.erika, "california")
        max_id = self.add_person("Max Muster", "max@example.org")

        states = desired_states(self.snapshot())
        counts = {
            person_id: states[person_entity_id(self.key(person_id))].attributes["regions"]
            for person_id in (self.erika, max_id)
        }

        self.assertEqual(counts, {self.erika: 2, max_id: 0})
        self.assertTrue(all(type(count) is int for count in counts.values()))

    def test_adding_a_region_posts_the_person_sensor_again(self) -> None:
        """Covers R13: uk adds no applicable broker, so only the region count changes."""
        sent = desired_states(self.snapshot())

        self.add_region(self.erika, "uk")

        desired = desired_states(self.snapshot())
        entity_id = person_entity_id(self.key(self.erika))
        self.assertEqual(diff(desired, sent).posts, (desired[entity_id],))
        self.assertEqual(desired[entity_id].attributes["regions"], 1)

    def test_persons_come_in_creation_order_each_with_its_own_key(self) -> None:
        max_id = self.add_person("Max Muster", "max@example.org")

        persons = self.snapshot().persons

        self.assertEqual(
            [(p.ha_key, p.name) for p in persons],
            [(self.key(self.erika), "Erika Muster"), (self.key(max_id), "Max Muster")],
        )

    def test_work_mailbox_counts_distinct_brokers_with_evidence_for_its_address(self) -> None:
        """Covers R3."""
        self.observe(WORK_ADDRESS, "ca-1000")
        self.observe(WORK_ADDRESS, "ca-1000", sender="b.example.org")
        self.observe(WORK_ADDRESS, "ca-1001")
        self.observe("elsewhere@example.org", "ca-1002")

        snapshot = self.snapshot()

        self.assertEqual(snapshot.work_mailbox_brokers, 2)
        self.assertEqual(snapshot.last_cycle, DONE)

    def test_without_a_mailbox_the_work_mailbox_count_is_unknown(self) -> None:
        self.observe(WORK_ADDRESS, "ca-1000")

        self.assertIsNone(self.snapshot(None).work_mailbox_brokers)

    def test_a_configured_mailbox_without_evidence_counts_zero(self) -> None:
        self.assertEqual(self.snapshot().work_mailbox_brokers, 0)


class RequestCountsTest(HaStoreTestCase):
    """Covers R20 and Q9: the person sensor counts requests by status and troubled letters."""

    def progress(self) -> None:
        """Erika: 3 approved requests, one of them in an unknown letter, and 2 sent ones."""
        unknown = self.letter(self.erika, "ca-1000", LetterState.UNKNOWN)
        self.request(self.erika, "ca-1000", RequestStatus.APPROVED, unknown)
        self.request(self.erika, "ca-1001", RequestStatus.APPROVED)
        self.request(self.erika, "ca-1002", RequestStatus.APPROVED)
        for key in ("ca-1003", "ca-1004"):
            self.request(
                self.erika, key, RequestStatus.SENT, self.letter(self.erika, key, LetterState.SENT)
            )

    def counts(self) -> tuple[int, int, int, int]:
        facts = self.person_facts(self.erika)
        return facts.drafts, facts.approved, facts.sent, facts.needs_attention

    def test_approved_sent_and_an_unknown_letter_with_requests_are_counted(self) -> None:
        self.add_region(self.erika, "eu")
        before = self.person_facts(self.erika).applicable
        self.progress()

        self.assertEqual(self.counts(), (0, 3, 2, 1))
        self.assertEqual(self.person_facts(self.erika).applicable, before)

    def test_after_the_owner_withdraws_the_unknown_letter_needs_no_attention(self) -> None:
        self.progress()

        approval.withdraw_owned(self.conn, self.a, self.erika)

        self.assertEqual(self.counts(), (3, 0, 2, 0))
        self.assertEqual(
            self.conn.execute("SELECT state FROM letter WHERE broker_key = 'ca-1000'").fetchone(),
            ("unknown",),
        )

    def test_drafts_count_only_drafts_next_to_approved_and_sent_requests(self) -> None:
        self.progress()
        for key in ("ca-1005", "ca-1006", "ca-1007", "ca-1008", "ca-1009"):
            self.request(self.erika, key)

        self.assertEqual(self.counts(), (5, 3, 2, 1))

    def test_a_refused_letter_counts_and_letters_without_requests_do_not(self) -> None:
        """The panel's rule: unknown or refused, and still holding a request (KTD10)."""
        refused = self.letter(self.erika, "ca-1000", LetterState.REFUSED)
        self.request(self.erika, "ca-1000", RequestStatus.APPROVED, refused)
        self.letter(self.erika, "ca-1001", LetterState.UNKNOWN)
        self.letter(self.erika, "ca-1002", LetterState.REFUSED)
        superseded = self.letter(self.erika, "ca-1003", LetterState.SUPERSEDED)
        self.request(self.erika, "ca-1003", RequestStatus.APPROVED, superseded)

        self.assertEqual(self.counts(), (0, 2, 0, 1))

    def test_each_person_counts_only_their_own_requests_and_letters(self) -> None:
        self.progress()
        max_id = self.add_person("Max Muster", "max@example.org")
        refused = self.letter(max_id, "ca-1000", LetterState.REFUSED)
        self.request(max_id, "ca-1000", RequestStatus.APPROVED, refused)
        self.request(max_id, "ca-1001")

        facts = self.person_facts(max_id)

        self.assertEqual(
            (facts.drafts, facts.approved, facts.sent, facts.needs_attention), (1, 1, 0, 1)
        )
        self.assertEqual(self.counts(), (0, 3, 2, 1))


class SendingTest(HaStoreTestCase):
    """Covers R20: the work mailbox sensor's sending word and its mails of the last 24 hours."""

    def test_without_smtp_settings_sending_is_off(self) -> None:
        self.pause(NOW + timedelta(hours=1))

        self.assertIs(self.snapshot(configured=False, blocked=True).sending, SendingWord.OFF)

    def test_idle_sending_is_ready(self) -> None:
        self.assertIs(self.snapshot().sending, SendingWord.READY)

    def test_a_lasting_pause_shows_paused_and_an_ended_one_ready(self) -> None:
        self.pause(NOW + timedelta(hours=1))

        self.assertIs(self.snapshot().sending, SendingWord.PAUSED)
        self.assertIs(self.snapshot(now=NOW + timedelta(hours=1)).sending, SendingWord.READY)

    def test_a_refused_login_shows_blocked_even_during_a_pause(self) -> None:
        self.pause(NOW + timedelta(hours=1))

        self.assertIs(self.snapshot(blocked=True).sending, SendingWord.BLOCKED)

    def test_codes_and_letters_of_the_last_24_hours_are_counted(self) -> None:
        self.log_mail("code", timedelta(minutes=1))
        self.log_mail("letter", timedelta(hours=2))
        self.log_mail("letter", timedelta(hours=24) - timedelta(seconds=1))
        self.log_mail("letter", timedelta(hours=24))
        self.log_mail("code", timedelta(hours=30))

        self.assertEqual(self.snapshot().sent_24h, 3)

    def test_nothing_sent_counts_zero(self) -> None:
        self.assertEqual(self.snapshot().sent_24h, 0)


class MetricsTest(HaStoreTestCase):
    """Covers R19 and R20: the snapshot carries the metrics and each person's letter counts."""

    def test_the_snapshot_counts_each_persons_letters_and_carries_the_metrics(self) -> None:
        max_id = self.add_person("Max Muster", "max.sentinel@example.org")
        deleted = self.letter(self.erika, "ca-1000", LetterState.SENT)
        self.handed_over(deleted)
        self.handed_over(self.letter(self.erika, "ca-1002", LetterState.UNKNOWN))
        self.reply(deleted, ReplyClass.DELETED, NOW + timedelta(days=3))

        snapshot = self.snapshot()

        self.assertEqual(
            [person.letters for person in snapshot.persons],
            [LetterCounts(answered=1, deleted=1), LetterCounts()],
        )
        self.assertEqual(self.person_facts(max_id).letters, LetterCounts())
        self.assertEqual(
            [snapshot.metrics[metric] for metric in (Counter.DELETED, Gauge.ANSWER_RATE)],
            [1, 100],
        )

    def test_overdue_moves_at_the_next_deadline_or_end_of_a_grace_day(self) -> None:
        deadline = self.handed_over(self.letter(self.erika, "ca-1000", LetterState.SENT))
        grace_ends = deadline + timedelta(days=1)

        self.assertEqual(next_clock_change(self.conn, NOW), deadline)
        self.assertEqual(next_clock_change(self.conn, deadline), grace_ends)
        self.assertIsNone(next_clock_change(self.conn, grace_ends))
        self.assertEqual(self.person_facts_at(grace_ends).letters, LetterCounts(overdue=1))

    def test_a_letter_queued_again_by_the_owner_leaves_every_gauge_and_count(self) -> None:
        """Its requests went back to the queue, so the letter waits for nothing any more."""
        letter_id = self.letter(self.erika, "ca-1000", LetterState.UNKNOWN)
        self.request(self.erika, "ca-1000", RequestStatus.APPROVED, letter_id)
        grace_ends = self.handed_over(letter_id) + timedelta(days=1)
        approval.requeue_owned(self.conn, self.a, self.erika, letter_id)

        self.assertIsNone(next_clock_change(self.conn, NOW))
        self.assertEqual(self.person_facts_at(grace_ends).letters, LetterCounts())
        self.assertIsNone(self.snapshot(now=grace_ends).metrics[Gauge.OVERDUE])

    def test_a_pause_ending_first_comes_before_the_deadline(self) -> None:
        self.handed_over(self.letter(self.erika, "ca-1000", LetterState.SENT))
        self.pause(NOW + timedelta(hours=1))

        self.assertEqual(next_clock_change(self.conn, NOW), NOW + timedelta(hours=1))

    def person_facts_at(self, now: datetime) -> PersonFacts:
        (facts,) = self.snapshot(now=now).persons
        return facts


class NoLeakTest(HaStoreTestCase):
    """Covers R4: states, attributes and the digest hold no address, region, broker or user."""

    def test_nothing_sent_to_ha_names_an_address_region_broker_or_user(self) -> None:
        self.add_region(self.erika, "california")
        derive_drafts(self.conn, now=NOW, person_id=self.erika)
        self.confirm(self.erika, ERIKA_ADDRESS)
        self.observe(ERIKA_ADDRESS, "ca-1000")
        self.observe(WORK_ADDRESS, "ca-1001")
        for key, state in (("ca-1002", LetterState.UNKNOWN), ("ca-1003", LetterState.SENT)):
            status = RequestStatus.SENT if state is LetterState.SENT else RequestStatus.APPROVED
            letter_id = self.letter(self.erika, key, state)
            self.request(self.erika, key, status, letter_id)
            self.handed_over(letter_id)
            self.reply(letter_id, ReplyClass.REFUSED, NOW + timedelta(days=2))
        self.log_mail("code", timedelta(minutes=1))
        self.pause(NOW + timedelta(hours=1))

        states = desired_states(self.snapshot())
        sent = digest(self.pending())
        shown = json.dumps(
            [state.body() for state in states.values()]
            + [sorted(states), sent.title, sent.message],
            ensure_ascii=False,
        )

        self.assertEqual(len(sent.message.splitlines()), 2)
        sentinels = (
            WORK_ADDRESS,
            ERIKA_ADDRESS,
            "sentinel",
            "example.org",
            "california",
            OWNER,
            "ca-1000",
            "ca-1001",
            "ca-1002",
            "ca-1003",
            "REF-SENTINEL",
            "broker.example",
            "quota",
            "01Advertising",
            "Swarm Holdings",
        )
        for sentinel in sentinels:
            with self.subTest(sentinel=sentinel):
                self.assertNotIn(sentinel, shown)


class PendingNoticesTest(HaStoreTestCase):
    def test_two_new_brokers_in_the_work_mailbox_give_one_scope_with_two(self) -> None:
        for broker_key in ("ca-1001", "ca-1000"):
            self.observe(WORK_ADDRESS, broker_key)

        self.assertEqual(
            self.pending(), (Notices(scope=WORK_MAILBOX, broker_keys=("ca-1000", "ca-1001")),)
        )

    def test_a_recorded_broker_is_not_pending_and_a_widened_row_adds_nothing(self) -> None:
        self.observe(WORK_ADDRESS, "ca-1000")
        record_sent(self.conn, digest(self.pending()), now=NOW)

        (merged,) = self.observe(WORK_ADDRESS, "ca-1000", day=9)

        self.assertEqual(merged.outcome, evidence.Outcome.WIDENED)
        self.assertEqual(self.pending(), ())

    def test_work_mailbox_comes_first_then_persons_in_creation_order(self) -> None:
        max_id = self.add_person("Max Muster", "max@example.org")
        for person_id, address in ((max_id, "max@example.org"), (self.erika, ERIKA_ADDRESS)):
            self.confirm(person_id, address)
            self.observe(address, "ca-1002")
        self.observe(WORK_ADDRESS, "ca-1002")

        self.assertEqual(
            [notices.scope for notices in self.pending()],
            [
                WORK_MAILBOX,
                PersonScope(ha_key=self.key(self.erika), name="Erika Muster"),
                PersonScope(ha_key=self.key(max_id), name="Max Muster"),
            ],
        )

    def test_a_broker_notified_for_one_scope_is_still_pending_for_another(self) -> None:
        self.confirm(self.erika, ERIKA_ADDRESS)
        self.observe(WORK_ADDRESS, "ca-1000")
        record_sent(self.conn, digest(self.pending()), now=NOW)

        self.observe(ERIKA_ADDRESS, "ca-1000")

        (notices,) = self.pending()
        self.assertEqual((notices.scope.name, notices.broker_keys), ("Erika Muster", ("ca-1000",)))

    def test_a_broker_notified_for_a_person_is_still_pending_for_the_work_mailbox(self) -> None:
        self.confirm(self.erika, ERIKA_ADDRESS)
        self.observe(ERIKA_ADDRESS, "ca-1000")
        record_sent(self.conn, digest(self.pending()), now=NOW)

        self.observe(WORK_ADDRESS, "ca-1000")

        self.assertEqual(self.pending(), (Notices(scope=WORK_MAILBOX, broker_keys=("ca-1000",)),))


class RecordSentTest(HaStoreTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.confirm(self.erika, ERIKA_ADDRESS)
        self.observe(WORK_ADDRESS, "ca-1000")
        self.observe(WORK_ADDRESS, "ca-1001")
        self.observe(ERIKA_ADDRESS, "ca-1002")
        self.sent = digest(self.pending())

    def ledger(self) -> list[tuple]:
        return self.conn.execute(
            "SELECT person_id, broker_key, notified_at FROM notified_broker ORDER BY 1, 2"
        ).fetchall()

    def test_recording_makes_every_sent_broker_non_pending(self) -> None:
        """Covers R14."""
        record_sent(self.conn, self.sent, now=NOW)

        self.assertEqual(self.pending(), ())
        notified = store.utc_iso(NOW)
        self.assertEqual(
            self.ledger(),
            [
                (None, "ca-1000", notified),
                (None, "ca-1001", notified),
                (self.erika, "ca-1002", notified),
            ],
        )

    def test_recording_twice_changes_nothing(self) -> None:
        record_sent(self.conn, self.sent, now=NOW)
        before = self.ledger()

        record_sent(self.conn, self.sent, now=datetime(2026, 12, 18, tzinfo=UTC))

        self.assertEqual(self.ledger(), before)

    def test_deleting_a_person_removes_their_ledger_rows(self) -> None:
        record_sent(self.conn, self.sent, now=NOW)

        people.delete_owned_person(self.conn, self.a, self.erika)

        self.assertEqual([row[:2] for row in self.ledger()], [(None, "ca-1000"), (None, "ca-1001")])

    def test_a_person_deleted_before_recording_is_skipped_and_the_rest_recorded(self) -> None:
        people.delete_owned_person(self.conn, self.a, self.erika)

        record_sent(self.conn, self.sent, now=NOW)

        self.assertEqual([row[:2] for row in self.ledger()], [(None, "ca-1000"), (None, "ca-1001")])


class RoundNoticeTest(HaStoreTestCase):
    """Covers R15 and AE6: a later round that waits needs attention and gets one notice."""

    def round_draft(self, person_id: int, broker_key: str, round: int) -> int:
        """A draft of ``round`` after sent letters of every round before it; the draft's ID."""
        previous = None
        for earlier in range(1, round):
            letter_id = self.conn.execute(
                "INSERT INTO letter (person_id, broker_key, recipient, sender, laws, reference,"
                " message_id, state, created_at, sent_at) VALUES (?, ?,"
                " 'privacy.sentinel@broker.example', ?, '[\"gdpr\"]', ?, ?, 'sent', ?, ?)",
                (
                    person_id,
                    broker_key,
                    WORK_ADDRESS,
                    f"REF-SENTINEL-{person_id}-{broker_key}-{earlier}",
                    f"<{person_id}.{broker_key}.{earlier}.sentinel@mail.example.org>",
                    store.utc_iso(NOW),
                    store.utc_iso(NOW),
                ),
            ).lastrowid
            previous = self.insert_request(person_id, broker_key, earlier, previous, letter_id)
        return self.insert_request(person_id, broker_key, round, previous, None)

    def insert_request(
        self,
        person_id: int,
        broker_key: str,
        round: int,
        previous: int | None,
        letter_id: int | None,
    ) -> int:
        """A sent request of a letter, or a draft without one."""
        stamp = None if letter_id is None else store.utc_iso(NOW)
        return self.conn.execute(
            "INSERT INTO request (person_id, broker_key, law, basis, regions, round,"
            " previous_id, trigger, status, created_at, approved_at, approved_recipient,"
            " approved_text_sha, approved_broker_sha, letter_id)"
            " VALUES (?, ?, 'gdpr', 'statutory', '[\"eu\"]', ?, ?, 'derived', ?, ?, ?, ?, ?, ?, ?)",
            (
                person_id,
                broker_key,
                round,
                previous,
                "draft" if letter_id is None else "sent",
                store.utc_iso(NOW),
                stamp,
                stamp and "privacy.sentinel@broker.example",
                stamp and "a" * 64,
                stamp and "b" * 64,
                letter_id,
            ),
        ).lastrowid

    def scope(self) -> PersonScope:
        return PersonScope(ha_key=self.key(self.erika), name="Erika Muster")

    def notified_at(self, request_id: int) -> str | None:
        return self.conn.execute(
            "SELECT notified_at FROM request WHERE id = ?", (request_id,)
        ).fetchone()[0]

    def test_a_waiting_round_needs_attention_and_gives_one_notice_naming_no_broker(self) -> None:
        draft = self.round_draft(self.erika, "ca-1000", 2)

        pending = self.pending()

        self.assertEqual(pending, (RoundNotice(scope=self.scope(), request_ids=(draft,)),))
        self.assertEqual(self.person_facts(self.erika).needs_attention, 1)
        message = digest(pending).message
        self.assertEqual(message, "Erika Muster: Eine neue Runde wartet im Panel auf Freigabe.")

    def test_the_rounds_of_two_brokers_wait_as_one_round(self) -> None:
        drafts = tuple(self.round_draft(self.erika, key, 2) for key in ("ca-1000", "ca-1001"))

        self.assertEqual(self.pending(), (RoundNotice(scope=self.scope(), request_ids=drafts),))
        self.assertEqual(self.person_facts(self.erika).needs_attention, 1)

    def test_a_person_notified_about_evidence_from_the_broker_still_gets_the_notice(self) -> None:
        self.confirm(self.erika, ERIKA_ADDRESS)
        self.observe(ERIKA_ADDRESS, "ca-1000")
        record_sent(self.conn, digest(self.pending()), now=NOW)

        draft = self.round_draft(self.erika, "ca-1000", 2)

        self.assertEqual(self.pending(), (RoundNotice(scope=self.scope(), request_ids=(draft,)),))

    def test_recording_marks_the_round_notified_and_a_round_three_gets_its_own(self) -> None:
        second = self.round_draft(self.erika, "ca-1000", 2)
        record_sent(self.conn, digest(self.pending()), now=NOW)
        record_sent(
            self.conn,
            digest((RoundNotice(scope=self.scope(), request_ids=(second,)),)),
            now=NOW + timedelta(days=1),
        )

        third = self.round_draft(self.erika, "ca-1001", 3)

        self.assertEqual(self.notified_at(second), store.utc_iso(NOW))
        self.assertEqual(self.conn.execute("SELECT count(*) FROM notified_broker").fetchone(), (0,))
        self.assertEqual(self.pending(), (RoundNotice(scope=self.scope(), request_ids=(third,)),))
        self.assertEqual(self.person_facts(self.erika).needs_attention, 2)

    def test_round_notices_follow_the_broker_notices_and_persons_in_creation_order(self) -> None:
        max_id = self.add_person("Max Muster", "max@example.org")
        max_draft = self.round_draft(max_id, "ca-1000", 2)
        erika_draft = self.round_draft(self.erika, "ca-1000", 2)
        self.observe(WORK_ADDRESS, "ca-1000")

        self.assertEqual(
            self.pending(),
            (
                Notices(scope=WORK_MAILBOX, broker_keys=("ca-1000",)),
                RoundNotice(scope=self.scope(), request_ids=(erika_draft,)),
                RoundNotice(
                    scope=PersonScope(ha_key=self.key(max_id), name="Max Muster"),
                    request_ids=(max_draft,),
                ),
            ),
        )

    def test_a_first_round_or_an_approved_later_round_gives_no_notice(self) -> None:
        draft = self.round_draft(self.erika, "ca-1000", 2)
        self.conn.execute(
            "UPDATE request SET status = 'approved', approved_at = ?, approved_recipient = 'x',"
            " approved_text_sha = 'y', approved_broker_sha = 'z' WHERE id = ?",
            (store.utc_iso(NOW), draft),
        )
        self.request(self.erika, "ca-1001")

        self.assertEqual(self.pending(), ())
        self.assertEqual(self.person_facts(self.erika).needs_attention, 0)
