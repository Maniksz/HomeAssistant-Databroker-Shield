"""Tests for the unattended cycle and its status block, on a temporary database.

Upstream comes from an injected opener serving a fixture folder, the mailbox
from the loopback fake IMAP server; nothing touches the network.
"""

import contextlib
import io
import shutil
import sqlite3
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from databroker_shield import approval, people, requests, scan, service, store
from databroker_shield.evidence import Evidence, GradedEvidence, Outcome
from databroker_shield.matching import FolderRole, MatchKind, Strength
from databroker_shield.settings import (
    AppOptions,
    MailboxSettings,
    Secret,
    SmtpSecurity,
    SmtpSettings,
    Upstream,
)
from databroker_shield.sync import Change, ChangeType, Totals
from databroker_shield.upstream import RecordKind
from tests.imap_fake import (
    Behaviour,
    FakeFolder,
    FakeImapServer,
    FakeMail,
    mail,
    plain_imap,
)

FIXTURES = Path(__file__).parent / "fixtures" / "upstream"
NEW_SHA = "e75fc42a943f09aa49124b6d1567dce327319e15"
START = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
# Invented values only: no real mailbox or password belongs in the repository.
SENTINEL = "Sentinel-Pw-7f3a!"
USER = "scan.worker@mail.example.org"
MAILBOX = "shield@mail.example.org"
UPSTREAM = Upstream(repo="gary23w/f-ck_data_brokers", ref="main")
SOURCE_LINE = "Sync: applied from github:gary23w/f-ck_data_brokers@main (commit e75fc42)"
COUNT_LINES = [
    "broker: 1773 added",
    "dead_address: 16 added",
    "found_contact: 19 added",
    "left_out: 20 added",
    "place: 69 added",
    "law: 63 added",
    "Active: 947 brokers, 61 platforms, 752 aliases",
    "Upstream: 0 invalid entries kept as stored, 0 warnings",
]
AE1_MAIN = (
    'new  ca-1461  "33 Mile Radius LLC"  strong  mail.33mileradius.com  main'
    "  2026-12-01T08:00:00+00:00 .. 2026-12-01T08:00:00+00:00"
)
AE1_JUNK = (
    'new  ca-1461  "33 Mile Radius LLC"  weak  mail.33mileradius.com  junk'
    "  2026-12-02T08:00:00+00:00 .. 2026-12-02T08:00:00+00:00"
)


class Stop(Exception):
    """Raised by the fake sleep to end the otherwise endless loop."""


class FakeClock:
    """Advances one second per reading and by the slept time on each sleep."""

    def __init__(self, cycles: int = 1) -> None:
        self.now = START
        self.readings: list[datetime] = []
        self.slept: list[float] = []
        self.last_before_sleep: list[datetime] = []
        self._cycles = cycles

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        self.readings.append(self.now)
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.last_before_sleep.append(self.readings[-1])
        if len(self.slept) == self._cycles:
            raise Stop
        self.now += timedelta(seconds=seconds)


def serve_folder(folder: Path):
    """An opener that answers like GitHub, from a folder with the three upstream files."""

    def opener(request, timeout):
        url = request.full_url
        if url.startswith("https://api.github.com/"):
            body = NEW_SHA.encode()
        else:
            body = (folder / url.rsplit("/", 1)[1]).read_bytes()
        return contextlib.nullcontext(io.BytesIO(body))

    return opener


def failing_opener(error: BaseException):
    def opener(request, timeout):
        raise error

    return opener


def never_called(*args):
    raise AssertionError("must not be called")


def gmail(all_mail: list[FakeMail], spam: list[FakeMail]) -> list[FakeFolder]:
    return [
        FakeFolder('"[Gmail]/All Mail"', "\\All", all_mail),
        FakeFolder('"[Gmail]/Spam"', "\\Junk", spam),
    ]


class ServiceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        self.db = self.tmp / "app.sqlite3"

    def serve_imap(self, folders: list[FakeFolder], **behaviour) -> FakeImapServer:
        server = FakeImapServer(folders, Behaviour(**behaviour)).start()
        self.addCleanup(server.stop)
        return server

    def options(
        self,
        port: int | None = None,
        *,
        interval_hours: int = 24,
        smtp: SmtpSettings | None = None,
    ) -> AppOptions:
        mailbox = None
        if port is not None:
            mailbox = MailboxSettings(
                host="127.0.0.1", port=port, user=USER, password=Secret(SENTINEL), address=MAILBOX
            )
        return AppOptions(
            interval_hours=interval_hours, upstream=UPSTREAM, mailbox=mailbox, smtp=smtp
        )

    def run_serve(
        self,
        options: AppOptions,
        *,
        opener=None,
        imap_factory=plain_imap,
        cycles: int = 1,
        db: Path | None = None,
    ) -> tuple[str, FakeClock]:
        out = io.StringIO()
        clock = FakeClock(cycles)
        with self.assertRaises(Stop):
            service.serve(
                db or self.db,
                options,
                out=out,
                opener=opener or serve_folder(FIXTURES / "new"),
                imap_factory=imap_factory,
                clock=clock,
                sleep=clock.sleep,
            )
        text = out.getvalue()
        self.assert_nothing_leaks(text)
        return text, clock

    def assert_nothing_leaks(self, text: str) -> None:
        """Covers R11 and R12 on one path: no password, mailbox address or user."""
        for secret in (SENTINEL, USER, MAILBOX):
            self.assertNotIn(secret, text)
        for path in self.tmp.glob("app.sqlite3*"):
            with self.subTest(path=path.name):
                self.assertNotIn(SENTINEL.encode(), path.read_bytes())

    def blocks(self, text: str) -> list[list[str]]:
        """The status blocks, each as its lines without the start and next-cycle lines."""
        blocks = []
        for line in text.splitlines():
            if line.startswith("Cycle started "):
                blocks.append([])
            elif not line.startswith("Next cycle: "):
                blocks[-1].append(line)
        return blocks


class CycleTest(ServiceTestCase):
    def test_first_cycle_syncs_scans_and_prints_counts_not_changes(self) -> None:
        """Covers AE1."""
        server = self.serve_imap(
            gmail([mail(5), mail(6, sender="friend@unrelated.example")], [mail(7, day=2)])
        )

        text, clock = self.run_serve(self.options(server.port))

        lines = text.splitlines()
        self.assertEqual(lines[0], "Cycle started 2026-12-17T09:00:01+00:00")
        self.assertEqual(
            lines[1:],
            [
                SOURCE_LINE,
                *COUNT_LINES,
                "Scan: done",
                "main: 2 read, 1 matched, 0 skipped",
                "junk: 1 read, 1 matched, 0 skipped",
                AE1_MAIN,
                AE1_JUNK,
                f"Next cycle: {(clock.last_before_sleep[0] + timedelta(hours=24)).isoformat()}",
            ],
        )

    def test_each_cycle_report_goes_to_the_callback_after_its_status_block(self) -> None:
        """The publisher learns of each cycle right after its status block, before the sleep."""
        server = self.serve_imap(gmail([mail(5)], []))
        out = io.StringIO()
        clock = FakeClock(cycles=2)
        seen = []

        def on_cycle(report: service.CycleReport) -> None:
            seen.append((report, out.getvalue().count("Next cycle: "), len(clock.slept)))

        with self.assertRaises(Stop):
            service.serve(
                self.db,
                self.options(server.port),
                out=out,
                opener=serve_folder(FIXTURES / "new"),
                imap_factory=plain_imap,
                clock=clock,
                sleep=clock.sleep,
                on_cycle=on_cycle,
            )

        (first, printed_first, slept_first), (second, printed_second, slept_second) = seen
        self.assertEqual((printed_first, slept_first), (1, 0))
        self.assertEqual((printed_second, slept_second), (2, 1))
        started = [line for line in out.getvalue().splitlines() if line.startswith("Cycle ")]
        self.assertEqual(
            started,
            [f"Cycle started {report.started.isoformat()}" for report in (first, second)],
        )
        self.assertTrue(first.sync.result.applied)
        self.assertFalse(second.sync.result.applied)
        self.assertEqual(second.scan.counts[FolderRole.MAIN].read, 1)

    def test_sync_reads_the_configured_repository_and_ref(self) -> None:
        options = AppOptions(
            interval_hours=24,
            upstream=Upstream(repo="someone/fork", ref="release/v1"),
            mailbox=None,
        )
        requested = []
        fixture = serve_folder(FIXTURES / "new")

        def opener(request, timeout):
            requested.append(request.full_url)
            return fixture(request, timeout)

        text, _ = self.run_serve(options, opener=opener)

        self.assertEqual(
            self.blocks(text)[0][0],
            "Sync: applied from github:someone/fork@release/v1 (commit e75fc42)",
        )
        self.assertEqual(
            requested[0], "https://api.github.com/repos/someone/fork/commits/release/v1"
        )

    def test_second_cycle_is_up_to_date_without_rows_or_warning_text(self) -> None:
        server = self.serve_imap(gmail([mail(5)], []))

        text, _ = self.run_serve(self.options(server.port), cycles=2)

        self.assertEqual(
            self.blocks(text)[1],
            [
                "Sync: up to date with github:gary23w/f-ck_data_brokers@main (commit e75fc42)",
                "Active: 947 brokers, 61 platforms, 752 aliases",
                "Upstream: 0 invalid entries kept as stored, 0 warnings",
                "Scan: done",
                "main: 1 read, 1 matched, 0 skipped",
                "junk: 0 read, 0 matched, 0 skipped",
            ],
        )

    def test_without_mailbox_a_failed_sync_skips_the_scan(self) -> None:
        """Covers AE2."""
        opener = failing_opener(OSError("Network is unreachable"))

        text, _ = self.run_serve(self.options(), opener=opener, imap_factory=never_called)

        self.assertEqual(
            self.blocks(text),
            [
                [
                    "Sync failed: request to https://api.github.com/repos/gary23w/f-ck_data_brokers"
                    "/commits/main failed: Network is unreachable",
                    "Scan skipped: no mailbox is configured",
                ]
            ],
        )

    def test_mailbox_without_any_synced_broker_waits_for_the_first_sync(self) -> None:
        """Covers AE2."""
        opener = failing_opener(OSError("Network is unreachable"))

        text, _ = self.run_serve(self.options(1), opener=opener, imap_factory=never_called)

        self.assertEqual(
            self.blocks(text)[0][1],
            "Scan waiting: no broker list yet; it runs after the first sync",
        )

    def test_a_later_cycle_with_a_reachable_upstream_applies_the_sync(self) -> None:
        """Covers AE2: the loop recovers on its own once upstream answers."""
        server = self.serve_imap(gmail([mail(5)], []))
        fixture = serve_folder(FIXTURES / "new")
        calls = []

        def opener(request, timeout):
            calls.append(request.full_url)
            if len(calls) == 1:
                raise OSError("Network is unreachable")
            return fixture(request, timeout)

        text, _ = self.run_serve(self.options(server.port), opener=opener, cycles=2)

        first, second = self.blocks(text)
        self.assertTrue(first[0].startswith("Sync failed: "))
        self.assertEqual(first[1], "Scan waiting: no broker list yet; it runs after the first sync")
        self.assertEqual(second[0], SOURCE_LINE)
        self.assertIn("Scan: done", second)

    def test_failed_sync_still_scans_against_the_stored_broker_list(self) -> None:
        """Covers AE2."""
        server = self.serve_imap(gmail([mail(5)], []))
        self.run_serve(self.options(server.port))

        text, _ = self.run_serve(
            self.options(server.port), opener=failing_opener(OSError("Network is unreachable"))
        )

        block = self.blocks(text)[0]
        self.assertTrue(block[0].startswith("Sync failed: "))
        self.assertEqual(
            block[1:],
            [
                "Scan: done",
                "main: 1 read, 1 matched, 0 skipped",
                "junk: 0 read, 0 matched, 0 skipped",
            ],
        )

    def test_refused_login_fails_the_scan_and_the_loop_continues(self) -> None:
        server = self.serve_imap(gmail([mail(5)], []), refuse_login=True)

        text, clock = self.run_serve(self.options(server.port), cycles=2)

        blocks = self.blocks(text)
        self.assertEqual(len(blocks), 2)
        self.assertEqual(blocks[0][-1], "Scan failed: login refused by the mail server")
        self.assertEqual(blocks[1][-1], "Scan failed: login refused by the mail server")
        self.assertEqual(len(clock.slept), 2)

    def test_unexpected_error_fails_its_step_by_class_only_and_the_loop_continues(self) -> None:
        """Covers the narrowed R10: one odd answer cannot halt the app."""
        server = self.serve_imap(gmail([mail(5)], []))
        self.run_serve(self.options(server.port))
        for error in (RuntimeError, ValueError, KeyError):
            with self.subTest(error=error):

                def factory(host, port, error=error):
                    raise error(f"{SENTINEL} {MAILBOX}")

                text, clock = self.run_serve(
                    self.options(server.port), imap_factory=factory, cycles=2
                )

                for block in self.blocks(text):
                    self.assertEqual(block[-1], f"Scan failed: unexpected {error.__name__}")
                self.assertEqual(len(clock.slept), 2)

    def test_unexpected_error_in_the_sync_fails_only_the_sync(self) -> None:
        server = self.serve_imap(gmail([mail(5)], []))
        self.run_serve(self.options(server.port))

        text, _ = self.run_serve(
            self.options(server.port), opener=failing_opener(RuntimeError(SENTINEL))
        )

        block = self.blocks(text)[0]
        self.assertEqual(block[0], "Sync failed: unexpected RuntimeError")
        self.assertEqual(block[1], "Scan: done")

    def test_database_that_cannot_be_opened_fails_every_step_and_the_loop_continues(self) -> None:
        folder = self.tmp / "not-a-file.sqlite3"
        folder.mkdir()

        text, clock = self.run_serve(
            self.options(1), imap_factory=never_called, cycles=2, db=folder
        )

        line = "unable to open database file"
        for block in self.blocks(text):
            self.assertEqual(
                block, [f"Sync failed: {line}", f"Drafts failed: {line}", f"Scan failed: {line}"]
            )
        self.assertEqual(len(clock.slept), 2)

    def test_sleep_and_next_cycle_follow_the_interval_after_the_cycle_ends(self) -> None:
        text, clock = self.run_serve(self.options(interval_hours=6), cycles=2)

        self.assertEqual(clock.slept, [6 * 3600, 6 * 3600])
        next_lines = [line for line in text.splitlines() if line.startswith("Next cycle: ")]
        self.assertEqual(
            next_lines,
            [
                f"Next cycle: {(end + timedelta(hours=6)).isoformat()}"
                for end in clock.last_before_sleep
            ],
        )
        started = clock.readings[0]
        self.assertGreater(clock.last_before_sleep[0], started)

    def test_no_wal_file_remains_after_a_cycle(self) -> None:
        server = self.serve_imap(gmail([mail(5)], []))

        self.run_serve(self.options(server.port))

        self.assertTrue(self.db.exists())
        self.assertFalse(Path(f"{self.db}-wal").exists())

    def test_broker_name_with_a_control_character_prints_escaped(self) -> None:
        folder = self.tmp / "evil"
        folder.mkdir()
        (folder / "brokers.json").write_text(
            '{"brokers": {"ca-1": {"name": "Evil\\u001b[2J", "website": "evil.example"}}}'
        )
        (folder / "more_brokers.json").write_text('{"dead": {}, "found": {}, "left_out": {}}')
        shutil.copyfile(FIXTURES / "new" / "laws.py", folder / "laws.py")
        server = self.serve_imap(gmail([mail(1, sender="x@evil.example")], []))

        text, _ = self.run_serve(self.options(server.port), opener=serve_folder(folder))

        self.assertIn('new  ca-1  "Evil\\x1b[2J"  strong  evil.example  main', text)
        self.assertNotIn("\x1b", text)

    def test_fetch_failure_with_control_characters_prints_on_one_escaped_line(self) -> None:
        opener = failing_opener(OSError("refused\n\x1b[2Jfake line"))

        text, _ = self.run_serve(self.options(), opener=opener)

        sync_line = self.blocks(text)[0][0]
        self.assertTrue(sync_line.startswith("Sync failed: "))
        self.assertNotIn("\x1b", text)
        self.assertEqual(len(self.blocks(text)[0]), 2)


def _person_in(conn: sqlite3.Connection, *codes: str) -> int:
    """A CLI person holding ``codes``; written by SQL, so also before the first sync."""
    person_id = people.add_person(conn, "Erika Muster", now=START)
    for code in codes:
        conn.execute(
            "INSERT INTO person_region (person_id, code, added_at) VALUES (?, ?, ?)",
            (person_id, code, store.utc_iso(START)),
        )
    return person_id


def _approve_all(conn: sqlite3.Connection) -> None:
    """What a later approval writes; here plain SQL, since approval is not built yet."""
    conn.execute(
        "UPDATE request SET status = 'approved', approved_at = ?,"
        " approved_recipient = 'privacy@broker.example', approved_text_sha = ?,"
        " approved_broker_sha = ? WHERE status = 'draft'",
        (store.utc_iso(START), "0" * 64, "1" * 64),
    )


class DraftCycleTest(ServiceTestCase):
    """KTD15: every cycle derives every person's drafts after the sync step."""

    def connect(self) -> sqlite3.Connection:
        conn = store.connect(self.db)
        self.addCleanup(conn.close)
        return conn

    def count(self, status: str) -> int:
        with contextlib.closing(store.connect(self.db)) as conn:
            sql = "SELECT count(*) FROM request WHERE status = ?"
            return conn.execute(sql, (status,)).fetchone()[0]

    def test_a_cycle_derives_every_persons_drafts_after_the_sync(self) -> None:
        """Covers R27."""
        with contextlib.closing(store.connect(self.db)) as conn:
            _person_in(conn, "eu")
            _person_in(conn, "california")

        text, _ = self.run_serve(self.options(), cycles=2)

        drafts = self.count("draft")
        self.assertGreater(drafts, 0)
        first, second = self.blocks(text)
        self.assertEqual(
            first[len(COUNT_LINES) + 1 :],
            [
                f"Drafts: {drafts} added, 0 changed, 0 removed",
                "Scan skipped: no mailbox is configured",
            ],
        )
        self.assertNotIn("Drafts", "\n".join(second))

    def test_a_cycle_whose_sync_fails_still_derives(self) -> None:
        self.run_serve(self.options())
        with contextlib.closing(store.connect(self.db)) as conn:
            _person_in(conn, "eu")

        text, _ = self.run_serve(
            self.options(), opener=failing_opener(OSError("Network is unreachable"))
        )

        (block,) = self.blocks(text)
        self.assertTrue(block[0].startswith("Sync failed: "))
        self.assertEqual(block[1], f"Drafts: {self.count('draft')} added, 0 changed, 0 removed")
        self.assertGreater(self.count("draft"), 0)

    def test_a_busy_database_fails_the_step_with_one_line_and_the_next_cycle_derives(self) -> None:
        self.run_serve(self.options())
        with contextlib.closing(store.connect(self.db)) as conn:
            _person_in(conn, "eu")
        real = requests.derive_drafts
        calls = []

        def busy_once(conn, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                raise sqlite3.OperationalError("database is locked")
            return real(conn, **kwargs)

        with mock.patch.object(requests, "derive_drafts", busy_once):
            text, _ = self.run_serve(self.options(), cycles=2)

        first, second = self.blocks(text)
        self.assertEqual(
            [line for line in first if line.startswith("Drafts")],
            ["Drafts failed: database is locked"],
        )
        self.assertIn(f"Drafts: {self.count('draft')} added, 0 changed, 0 removed", second)
        self.assertEqual([call.get("person_id") for call in calls], [None, None])

    def test_a_sync_adding_a_broker_drafts_it_and_approves_nothing(self) -> None:
        """Covers AE9: after the owner approved every draft, a new broker gets a draft only."""
        with contextlib.closing(store.connect(self.db)) as conn:
            _person_in(conn, "eu")
        self.run_serve(self.options(), opener=serve_folder(FIXTURES / "old"))
        with contextlib.closing(store.connect(self.db)) as conn:
            _approve_all(conn)
            approved = conn.execute(
                "SELECT * FROM request WHERE status = 'approved' ORDER BY id"
            ).fetchall()
            old = applicable_keys(conn)

        text, _ = self.run_serve(self.options(), opener=serve_folder(FIXTURES / "new"))

        with contextlib.closing(store.connect(self.db)) as conn:
            added = applicable_keys(conn) - old
            drafts = conn.execute(
                "SELECT broker_key FROM request WHERE status = 'draft' ORDER BY broker_key"
            ).fetchall()
            self.assertEqual(
                conn.execute(
                    "SELECT * FROM request WHERE status = 'approved' ORDER BY id"
                ).fetchall(),
                approved,
            )
        self.assertGreater(len(added), 0)
        self.assertEqual({key for (key,) in drafts}, added)
        self.assertEqual(len(drafts), len(added))
        self.assertIn(f"Drafts: {len(added)} added, 0 changed, 0 removed", self.blocks(text)[0])

    def test_a_cycle_past_a_date_gate_updates_the_drafts_basis_and_no_approved_request(
        self,
    ) -> None:
        """No first-build-out law is date-gated today; if one were, the cycle's clock decides."""
        self.run_serve(self.options())
        with contextlib.closing(store.connect(self.db)) as conn:
            _person_in(conn, "eu")
            conn.execute(
                "UPDATE upstream_record SET fields = json_set(fields, '$.law', 'dpdp')"
                " WHERE kind = 'place' AND key = 'eu'"
            )
        # dpdp comes into force on 2027-05-13 in India (UTC+05:30).
        day_before = datetime(2027, 5, 12, 12, 0, tzinfo=UTC)
        day_after = datetime(2027, 5, 14, 12, 0, tzinfo=UTC)
        opener = failing_opener(OSError("Network is unreachable"))
        cycle = service.run_cycle(
            str(self.db),
            self.options(),
            opener=opener,
            imap_factory=never_called,
            clock=lambda: day_before,
        )
        with contextlib.closing(store.connect(self.db)) as conn:
            conn.execute(
                "UPDATE request SET status = 'approved', approved_at = ?,"
                " approved_recipient = 'privacy@broker.example', approved_text_sha = ?,"
                " approved_broker_sha = ? WHERE broker_key = 'ca-1000'",
                (store.utc_iso(START), "0" * 64, "1" * 64),
            )
            approved = conn.execute("SELECT * FROM request WHERE status = 'approved'").fetchall()

        later = service.run_cycle(
            str(self.db),
            self.options(),
            opener=opener,
            imap_factory=never_called,
            clock=lambda: day_after,
        )

        self.assertEqual(later.drafts, requests.Derived(changed=cycle.drafts.added - 1))
        with contextlib.closing(store.connect(self.db)) as conn:
            self.assertEqual(
                conn.execute("SELECT * FROM request WHERE status = 'approved'").fetchall(),
                approved,
            )
            bases = conn.execute(
                "SELECT DISTINCT basis FROM request WHERE status = 'draft'"
            ).fetchall()
        self.assertEqual(bases, [("statutory",)])
        self.assertEqual(approved[0][4], "voluntary")


SMTP = SmtpSettings(
    host="smtp.test",
    port=465,
    security=SmtpSecurity.IMPLICIT_TLS,
    user=USER,
    password=Secret(SENTINEL),
    address=MAILBOX,
    daily_limit=100,
)
OWNER = people.parse_ha_user(["sentinel-owner"])


class ContinueCycleTest(ServiceTestCase):
    """KTD9: right after deriving, a cycle continues next rounds the approval still covers."""

    def test_a_cycle_with_smtp_settings_continues_a_round_whose_stamp_holds(self) -> None:
        """Covers AE6; without SMTP settings there is no work address to stamp with."""
        self.run_serve(self.options())
        with contextlib.closing(store.connect(self.db)) as conn:
            person_id = people.add_owned_person(
                conn, OWNER, "Erika Muster", people.parse_email("erika@example.org"), now=START
            )
            people.add_owned_region(
                conn, OWNER, person_id, people.parse_region_code("eu"), now=START
            )
            conn.execute("UPDATE identity SET verified_at = ?", (store.utc_iso(START),))
            requests.derive_drafts(conn, now=START, person_id=person_id)
            review = approval.review_owned(conn, OWNER, person_id, now=START, smtp=SMTP)
            approval.approve_owned(
                conn, OWNER, person_id, review.digest, now=START, work_mailbox=MAILBOX
            )
            (broker,) = conn.execute(
                "SELECT broker_key FROM request WHERE status = 'approved' ORDER BY id LIMIT 1"
            ).fetchone()
            _send_long_ago(conn, person_id, broker)

        rounds = []
        for smtp in (None, SMTP):
            cycle = service.run_cycle(
                str(self.db),
                self.options(smtp=smtp),
                opener=failing_opener(OSError("Network is unreachable")),
                imap_factory=never_called,
                clock=lambda: START,
            )
            self.assertIsInstance(cycle.drafts, requests.Derived)
            with contextlib.closing(store.connect(self.db)) as conn:
                rounds += conn.execute(
                    "SELECT status, continued FROM request WHERE round = 2"
                ).fetchall()

        self.assertEqual(rounds, [("draft", 0), ("approved", 1)])


AUGUST_31 = datetime(2026, 8, 31, 10, 0, tzinfo=UTC)
OCTOBER_2 = datetime(2026, 10, 2, 9, 0, tzinfo=UTC)


class FollowupCycleTest(ServiceTestCase):
    """Covers AE4 and KTD7: only a cycle whose scan succeeded queues follow-ups."""

    def setUp(self) -> None:
        super().setUp()
        self.run_serve(self.options())
        with contextlib.closing(store.connect(self.db)) as conn:
            person_id = people.add_person(conn, "Erika Muster", now=START)
            created_at = store.utc_iso(AUGUST_31)
            conn.execute(
                "INSERT INTO letter (person_id, broker_key, recipient, sender, laws, reference,"
                " message_id, state, created_at, sent_at)"
                " VALUES (?, 'ca-1461', 'privacy@broker.example', ?, '[\"gdpr\"]',"
                " 'ABCDEFGHJK', '<1@mail.example.org>', 'sent', ?, ?)",
                (person_id, MAILBOX, created_at, created_at),
            )

    def cycle(self, server, at: datetime = OCTOBER_2) -> service.CycleReport:
        return service.run_cycle(
            str(self.db),
            self.options(server.port),
            opener=failing_opener(OSError("Network is unreachable")),
            imap_factory=plain_imap,
            clock=lambda: at,
        )

    def followups(self) -> list[tuple]:
        with contextlib.closing(store.connect(self.db)) as conn:
            return conn.execute("SELECT kind, state, created_at FROM followup").fetchall()

    def test_a_gdpr_letter_of_31_august_gets_one_reminder_in_the_cycle_of_2_october(self) -> None:
        server = self.serve_imap(gmail([], []))

        first = self.cycle(server)
        second = self.cycle(server)

        self.assertIsInstance(first.scan, scan.ScanResult)
        self.assertIsInstance(second.scan, scan.ScanResult)
        self.assertEqual(self.followups(), [("reminder", "queued", store.utc_iso(OCTOBER_2))])

    def test_the_cycle_before_the_grace_day_ends_queues_nothing(self) -> None:
        server = self.serve_imap(gmail([], []))

        self.cycle(server, datetime(2026, 10, 1, 9, 59, tzinfo=UTC))

        self.assertEqual(self.followups(), [])

    def test_a_cycle_whose_scan_fails_queues_nothing(self) -> None:
        server = self.serve_imap(gmail([], []), refuse_login=True)

        cycle = self.cycle(server)

        self.assertEqual(cycle.scan, service.StepFailed("login refused by the mail server"))
        self.assertEqual(self.followups(), [])


def _send_long_ago(conn: sqlite3.Connection, person_id: int, broker_key: str) -> None:
    """What the sender records for a letter handed over 200 days ago, past the interval."""
    created_at = store.utc_iso(START - timedelta(days=200))
    letter_id = conn.execute(
        "INSERT INTO letter (person_id, broker_key, recipient, sender, laws, reference,"
        " message_id, state, created_at, sent_at)"
        " VALUES (?, ?, 'privacy@broker.example', ?, '[\"gdpr\"]', 'REF0000001',"
        " '<1@mail.example.org>', 'sent', ?, ?)",
        (person_id, broker_key, MAILBOX, created_at, created_at),
    ).lastrowid
    conn.execute(
        "UPDATE request SET status = 'sent', letter_id = ? WHERE broker_key = ?",
        (letter_id, broker_key),
    )


def applicable_keys(conn: sqlite3.Connection) -> set[str]:
    regions = (people.PersonRegion(code="eu", listed=True, first_buildout=True),)
    entries = requests.applicable_brokers(regions, store.load_current(conn), START)
    return {entry.key for entry in entries}


def _sync_result(warnings: tuple[str, ...] = (), **changes) -> store.SyncResult:
    return store.SyncResult(
        **{
            "applied": True,
            "changes": [],
            "totals": Totals(brokers=1, platforms=0, aliases=0),
            "warnings": warnings,
            "invalid": {},
            "orphaned": (),
        }
        | changes
    )


def _change(key: str, change_type: ChangeType) -> Change:
    return Change(kind=RecordKind.BROKER, key=key, type=change_type, name=None, fields={})


def _reported(*, name: str | None, listed: bool) -> scan.Reported:
    day = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    row = Evidence(
        mailbox=MAILBOX,
        broker_key="ca-9",
        role=FolderRole.JUNK,
        sender_domain="gone.example",
        kind=MatchKind.WEBSITE_DOMAIN,
        first_received=day,
        last_received=day,
    )
    graded = GradedEvidence(evidence=row, name=name, strength=Strength.WEAK, listed=listed)
    return scan.Reported(graded=graded, outcome=Outcome.WIDENED)


class StatusTextTest(unittest.TestCase):
    def report(self, warnings: tuple[str, ...] = (), **changes) -> service.CycleReport:
        result = _sync_result(warnings, **changes)
        return service.CycleReport(
            started=START,
            sync=service.SyncDone(source="dir:/up", commit_sha=None, result=result),
            drafts=requests.Derived(),
            scan=service.ScanNotRun.NO_MAILBOX,
        )

    def lines(self, cycle: service.CycleReport) -> list[str]:
        return service.status_text(cycle, START + timedelta(hours=1)).splitlines()

    def test_sync_without_commit_and_with_mixed_changes(self) -> None:
        changes = [
            _change("a", ChangeType.ADDED),
            _change("b", ChangeType.ADDED),
            _change("c", ChangeType.CHANGED),
        ]

        self.assertEqual(
            self.lines(self.report(changes=changes)),
            [
                "Cycle started 2026-12-17T09:00:00+00:00",
                "Sync: applied from dir:/up",
                "broker: 2 added, 1 changed",
                "Active: 1 brokers, 0 platforms, 0 aliases",
                "Upstream: 0 invalid entries kept as stored, 0 warnings",
                "Scan skipped: no mailbox is configured",
                "Next cycle: 2026-12-17T10:00:00+00:00",
            ],
        )

    def test_invalid_entries_and_orphaned_regions_print_as_warnings(self) -> None:
        cycle = self.report(
            ("unknown key x",),
            invalid={(RecordKind.BROKER, "ca-2"): "website is not text"},
            orphaned=(store.OrphanedRegion(7, "xx"),),
        )

        self.assertEqual(
            self.lines(cycle)[3:7],
            [
                "Upstream: 1 invalid entries kept as stored, 1 warnings",
                "warning: invalid broker entry 'ca-2' kept as stored: website is not text",
                "warning: unknown key x",
                "warning: person 7 holds region 'xx', which upstream no longer lists",
            ],
        )

    def test_warnings_are_not_repeated_when_the_sync_is_up_to_date(self) -> None:
        lines = self.lines(self.report(("unknown key x",), applied=False))

        self.assertEqual(lines[1], "Sync: up to date with dir:/up")
        self.assertNotIn("warning: unknown key x", lines)

    def test_twenty_warnings_print_in_full(self) -> None:
        warnings = tuple(f"unknown key k{number}" for number in range(20))

        lines = self.lines(self.report(warnings))

        self.assertEqual(len([line for line in lines if line.startswith("warning: ")]), 20)
        self.assertFalse(any(line.startswith("... and") for line in lines))

    def test_twenty_one_warnings_print_twenty_and_count_one(self) -> None:
        warnings = tuple(f"unknown key k{number}" for number in range(21))

        self.assertIn("... and 1 more warnings", self.lines(self.report(warnings)))

    def test_printable_text_beyond_ascii_is_kept(self) -> None:
        self.assertIn("warning: Müller Œuvre", self.lines(self.report(("Müller Œuvre",))))

    def test_unnamed_and_unlisted_evidence_is_marked(self) -> None:
        result = scan.ScanResult(counts={}, rows=(_reported(name=None, listed=False),))
        cycle = service.CycleReport(
            started=START, sync=service.StepFailed("x"), drafts=requests.Derived(), scan=result
        )

        self.assertEqual(
            self.lines(cycle)[2:4],
            [
                "Scan: done",
                "widened  ca-9  (unknown)  weak  gone.example  junk"
                "  2026-12-01T08:00:00+00:00 .. 2026-12-01T08:00:00+00:00"
                "  (no longer listed upstream)",
            ],
        )

    def test_applied_sync_prints_at_most_twenty_warnings_and_counts_the_rest(self) -> None:
        warnings = tuple(f"unknown key k{number}" for number in range(25))

        lines = service.status_text(self.report(warnings), START).splitlines()

        shown = [line for line in lines if line.startswith("warning: ")]
        self.assertEqual(shown, [f"warning: unknown key k{number}" for number in range(20)])
        self.assertIn("... and 5 more warnings", lines)
        self.assertIn("Upstream: 0 invalid entries kept as stored, 25 warnings", lines)

    def test_warning_with_control_characters_prints_escaped_on_one_line(self) -> None:
        text = service.status_text(self.report(("bad\nkey\x1b[2J",)), START)

        self.assertIn("warning: bad\\nkey\\x1b[2J\n", text)
        self.assertNotIn("\x1b", text)

    def test_drafts_print_one_line_when_they_changed_or_failed_and_none_otherwise(self) -> None:
        failed = service.StepFailed("database is locked")
        cases = {
            "unchanged": (requests.Derived(), []),
            "added": (requests.Derived(added=3), ["Drafts: 3 added, 0 changed, 0 removed"]),
            "changed": (requests.Derived(changed=2), ["Drafts: 0 added, 2 changed, 0 removed"]),
            "removed": (requests.Derived(removed=1), ["Drafts: 0 added, 0 changed, 1 removed"]),
            "failed": (failed, ["Drafts failed: database is locked"]),
        }
        for name, (drafts, expected) in cases.items():
            with self.subTest(name):
                cycle = service.CycleReport(
                    started=START,
                    sync=service.StepFailed("x"),
                    drafts=drafts,
                    scan=service.ScanNotRun.NO_MAILBOX,
                )
                self.assertEqual(
                    self.lines(cycle)[1:-1],
                    ["Sync failed: x", *expected, "Scan skipped: no mailbox is configured"],
                )


if __name__ == "__main__":
    unittest.main()
