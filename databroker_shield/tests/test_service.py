"""Tests for the unattended cycle and its status block, on a temporary database.

Upstream comes from an injected opener serving a fixture folder, the mailbox
from the loopback fake IMAP server; nothing touches the network.
"""

import contextlib
import io
import shutil
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from databroker_shield import scan, service, store
from databroker_shield.evidence import Evidence, GradedEvidence, Outcome
from databroker_shield.matching import FolderRole, MatchKind, Strength
from databroker_shield.settings import AppOptions, MailboxSettings, Secret, Upstream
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

    def options(self, port: int | None = None, *, interval_hours: int = 24) -> AppOptions:
        mailbox = None
        if port is not None:
            mailbox = MailboxSettings(
                host="127.0.0.1", port=port, user=USER, password=Secret(SENTINEL), address=MAILBOX
            )
        return AppOptions(interval_hours=interval_hours, upstream=UPSTREAM, mailbox=mailbox)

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

    def test_database_that_cannot_be_opened_fails_both_steps_and_the_loop_continues(self) -> None:
        folder = self.tmp / "not-a-file.sqlite3"
        folder.mkdir()

        text, clock = self.run_serve(
            self.options(1), imap_factory=never_called, cycles=2, db=folder
        )

        line = "unable to open database file"
        for block in self.blocks(text):
            self.assertEqual(block, [f"Sync failed: {line}", f"Scan failed: {line}"])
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
        cycle = service.CycleReport(started=START, sync=service.StepFailed("x"), scan=result)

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


if __name__ == "__main__":
    unittest.main()
