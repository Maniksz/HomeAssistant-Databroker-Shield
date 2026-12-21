"""End-to-end tests for the command line, on a temporary database."""

import contextlib
import dataclasses
import http.client
import http.server
import io
import json
import queue
import re
import shutil
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.parse
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from databroker_shield import __version__, people, requests, store, ui_text
from databroker_shield.card_install import NO_TOKEN_LINE as CARD_NO_TOKEN_LINE
from databroker_shield.card_install import THREAD_NAME as CARD_THREAD
from databroker_shield.card_resource import DATA_HEADER, OWN_PREFIX
from databroker_shield.cli import main
from databroker_shield.ha_publisher import NO_TOKEN_LINE
from databroker_shield.smtp_client import ConnectFailed, Sent
from tests.imap_fake import (
    Behaviour,
    FakeFolder,
    FakeImapServer,
    FakeMail,
    mail,
    plain_imap,
)
from tests.core_ws_fake import FakeCoreWs
from tests.test_ui_pages import Parsed

FIXTURES = Path(__file__).parent / "fixtures" / "upstream"
NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
NEW_SHA = "e75fc42a943f09aa49124b6d1567dce327319e15"


def _copy_laws(folder: Path) -> None:
    """Every --from-dir directory needs laws.py; copy the upstream one unchanged."""
    shutil.copyfile(FIXTURES / "new" / "laws.py", folder / "laws.py")


def _no_network(request, timeout):
    raise AssertionError(f"unexpected network request to {request.full_url}")


def _no_imap(host, port):
    raise AssertionError("unexpected mail server connection")


def _serve_fixture(folder: str):
    """An opener that answers like GitHub, from a fixture folder."""

    def opener(request, timeout):
        url = request.full_url
        if url.startswith("https://api.github.com/"):
            body = NEW_SHA.encode()
        else:
            body = (FIXTURES / folder / url.rsplit("/", 1)[1]).read_bytes()
        return contextlib.nullcontext(io.BytesIO(body))

    return opener


class CliTestCase(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        self.db = str(self.tmp / "test.sqlite3")

    def run_cli(
        self, *args: str, opener=_no_network, imap_factory=_no_imap
    ) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        code = main(
            ["--db", self.db, *args],
            out=out,
            err=err,
            opener=opener,
            clock=lambda: NOW,
            imap_factory=imap_factory,
        )
        return code, out.getvalue(), err.getvalue()

    def sync(self, folder: str) -> tuple[int, str, str]:
        return self.run_cli("sync", "--from-dir", str(FIXTURES / folder))


class SyncCommandTest(CliTestCase):
    def test_old_new_new_old(self) -> None:
        """Covers AE1, AE2, AE3 and AE4."""
        runs = [self.sync(folder) for folder in ("old", "new", "new", "old")]

        self.assertEqual([code for code, _, _ in runs], [0, 0, 0, 0])
        first, second, third, fourth = (out for _, out, _ in runs)
        self.assertIn("broker: 1742 added", first)
        self.assertIn("Active: 916 brokers, 61 platforms, 752 aliases", first)
        for expected in (
            "broker: 32 added, 1 removed",
            "dead_address: 2 added",
            "found_contact: 3 added",
            "left_out: 1 added",
            "Active: 947 brokers, 61 platforms, 752 aliases",
        ):
            self.assertIn(expected, second)
        [removed] = [line for line in second.splitlines() if line.startswith("removed")]
        self.assertIn("more-reworld-media-unify-group", removed)
        self.assertIn('"Reworld Media (Unify Group)"', removed)
        self.assertIn("Up to date", third)
        self.assertIn("broker: 32 removed, 1 readded", fourth)

    def test_changed_entry_lists_its_changed_fields(self) -> None:
        for name, email in (("one", "old@acme.example"), ("two", "new@acme.example")):
            folder = self.tmp / name
            folder.mkdir()
            (folder / "brokers.json").write_text(
                f'{{"brokers": {{"ca-1": {{"name": "Acme", "email": "{email}"}}}}}}'
            )
            (folder / "more_brokers.json").write_text('{"dead": {}, "found": {}, "left_out": {}}')
            _copy_laws(folder)
            code, out, _ = self.run_cli("sync", "--from-dir", str(folder))

        self.assertEqual(code, 0)
        self.assertIn('changed  broker  ca-1  "Acme"  fields: email', out)

    def test_entry_that_turns_invalid_is_kept_as_stored(self) -> None:
        for folder_name, entry in (("valid", '{"name": "Acme"}'), ("invalid", '{"name": 7}')):
            folder = self.tmp / folder_name
            folder.mkdir()
            (folder / "brokers.json").write_text(f'{{"brokers": {{"ca-1": {entry}}}}}')
            (folder / "more_brokers.json").write_text('{"dead": {}, "found": {}, "left_out": {}}')
            _copy_laws(folder)
            code, out, err = self.run_cli("sync", "--from-dir", str(folder))

        self.assertEqual(code, 0)
        self.assertIn("warning: invalid broker entry 'ca-1' kept as stored: ", err)
        self.assertNotIn("removed", out)
        self.assertIn("Active: 1 brokers", out)

    def test_control_characters_from_upstream_are_shown_escaped(self) -> None:
        folder = self.tmp / "hostile"
        folder.mkdir()
        (folder / "brokers.json").write_text(
            '{"brokers": {"a\\u001b[2K\\rb":'
            ' {"name": "x\\u001b]0;t\\u0007", "same_as": "z\\u001b"}}}'
        )
        (folder / "more_brokers.json").write_text('{"dead": {}, "found": {}, "left_out": {}}')
        _copy_laws(folder)

        code, out, err = self.run_cli("sync", "--from-dir", str(folder))

        self.assertEqual(code, 0)
        self.assertIn('added  broker  a\\x1b[2K\\rb  "x\\x1b]0;t\\x07"', out)
        self.assertIn("missing 'z\\x1b'", err)
        for stream in (out, err):
            self.assertFalse(any(char in stream for char in "\x1b\r\x07"))

    def test_truncated_file_exits_1_and_keeps_the_previous_state(self) -> None:
        """Covers R5."""
        self.sync("old")
        broken = self.tmp / "broken"
        broken.mkdir()
        (broken / "brokers.json").write_bytes(
            (FIXTURES / "new" / "brokers.json").read_bytes()[:999]
        )
        (broken / "more_brokers.json").write_bytes(
            (FIXTURES / "new" / "more_brokers.json").read_bytes()
        )
        _copy_laws(broken)

        code, out, err = self.run_cli("sync", "--from-dir", str(broken))

        self.assertEqual((code, out), (1, ""))
        self.assertEqual(len(err.splitlines()), 1)
        self.assertTrue(err.startswith("error: "))
        _, after, _ = self.sync("new")
        self.assertIn("broker: 32 added, 1 removed", after)

    def test_directory_without_laws_file_exits_1_and_keeps_the_previous_state(self) -> None:
        self.sync("old")
        lawless = self.tmp / "lawless"
        lawless.mkdir()
        for name in ("brokers.json", "more_brokers.json"):
            shutil.copyfile(FIXTURES / "new" / name, lawless / name)

        code, out, err = self.run_cli("sync", "--from-dir", str(lawless))

        self.assertEqual((code, out), (1, ""))
        self.assertEqual(len(err.splitlines()), 1)
        self.assertTrue(err.startswith("error: "))
        self.assertIn("laws.py", err)
        _, after, _ = self.sync("new")
        self.assertIn("broker: 32 added, 1 removed", after)

    def test_sync_from_github_reports_the_commit(self) -> None:
        code, out, _ = self.run_cli("sync", opener=_serve_fixture("new"))

        self.assertEqual(code, 0)
        self.assertIn("github:gary23w/f-ck_data_brokers@main", out)
        self.assertIn("commit e75fc42", out)

    def test_from_dir_cannot_be_combined_with_repo(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exit_:
            self.run_cli("sync", "--from-dir", "somewhere", "--repo", "owner/name")

        self.assertEqual(exit_.exception.code, 2)


class PeopleCommandTest(CliTestCase):
    def test_add_person_and_email_then_list(self) -> None:
        self.run_cli("person", "add", "Test Person")

        code, _, _ = self.run_cli("identity", "add", "1", "--email", "test@example.com")
        _, listing, _ = self.run_cli("person", "list")

        self.assertEqual(code, 0)
        self.assertIn("1  Test Person", listing)
        self.assertIn("email  test@example.com  current  unverified", listing)

    def test_a_name_a_letter_cannot_use_exits_1_naming_the_rule_not_the_value(self) -> None:
        """Covers R29 and AE10."""
        code, out, err = self.run_cli("person", "add", "Erika 2")
        _, listing, _ = self.run_cli("person", "list")

        self.assertEqual((code, out), (1, ""))
        self.assertEqual(
            err,
            "error: a name may contain only letters, spaces, hyphens, apostrophes and periods\n",
        )
        self.assertIn("No persons.", listing)

    def test_invalid_phone_exits_1_and_writes_nothing(self) -> None:
        self.run_cli("person", "add", "Test Person")

        code, _, err = self.run_cli("identity", "add", "1", "--phone", "030 1234567")
        _, listing, _ = self.run_cli("person", "list")

        self.assertEqual(code, 1)
        self.assertIn("international", err)
        self.assertNotIn("identity", listing)

    def test_postal_status_and_delete(self) -> None:
        self.run_cli("person", "add", "Test Person")
        self.run_cli(
            "identity", "add", "1", "--postal", "Musterweg 1", "12345", "Musterstadt", "de"
        )
        self.run_cli("identity", "add", "1", "--phone", "+49 30 1234567")

        self.run_cli("identity", "status", "1", "former")
        _, listing, _ = self.run_cli("person", "list")
        self.run_cli("identity", "delete", "2")
        self.run_cli("person", "delete", "1")
        _, empty, _ = self.run_cli("person", "list")

        self.assertIn("postal_address  Musterweg 1, 12345 Musterstadt, DE  former", listing)
        self.assertIn("phone  +49301234567  current", listing)
        self.assertIn("No persons.", empty)

    def test_shared_email_warns_on_stderr(self) -> None:
        for name in ("Anna", "Ben"):
            self.run_cli("person", "add", name)
        self.run_cli("identity", "add", "1", "--email", "family@example.org")

        code, _, err = self.run_cli("identity", "add", "2", "--email", "family@example.org")
        _, again, _ = self.run_cli("identity", "add", "2", "--email", "family@example.org")

        self.assertEqual(code, 0)
        self.assertIn("warning: family@example.org is also stored", err)
        self.assertIn("already", again)

    def test_person_list_shows_the_owner_or_no_ha_user(self) -> None:
        owner = "0123456789abcdef0123456789abcdef"
        self.run_cli("person", "add", "Cli Person")
        with contextlib.closing(store.connect(self.db)) as conn:
            people.add_owned_person(
                conn,
                people.parse_ha_user([owner]),
                "Erika Muster",
                people.parse_email("erika@example.org"),
                now=NOW,
            )

        code, listing, _ = self.run_cli("person", "list")

        self.assertEqual(code, 0)
        self.assertEqual(
            listing,
            "1  Cli Person\n"
            "    no HA user\n"
            "    no legal region: gets no requests\n"
            "2  Erika Muster\n"
            f"    HA user {owner}\n"
            "    identity 1  email  erika@example.org  current  unverified\n"
            "    no legal region: gets no requests\n",
        )

    def test_unknown_person_exits_1(self) -> None:
        code, _, err = self.run_cli("identity", "add", "5", "--email", "test@example.com")

        self.assertEqual((code, err), (1, "error: person 5 does not exist\n"))


EU_PLACE_LINE = (
    b"    'eu': ('European Union, Norway, Iceland or Liechtenstein', 'gdpr'),"
    b"  # the GDPR applies in all of the EEA\n"
)
EU_LIST_LINE = (
    "eu  European Union, Norway, Iceland or Liechtenstein"
    "  gdpr  GDPR Article 17 erasure and Article 21 objection"
)


class RegionCommandTest(CliTestCase):
    def sync_with_laws(self, laws_body: bytes, brokers_from: str = "new") -> tuple[int, str, str]:
        """Sync broker files from a fixture folder together with the given laws.py body."""
        folder = self.tmp / f"laws-{len(list(self.tmp.iterdir()))}"
        folder.mkdir()
        for name in ("brokers.json", "more_brokers.json"):
            shutil.copyfile(FIXTURES / brokers_from / name, folder / name)
        (folder / "laws.py").write_bytes(laws_body)
        return self.run_cli("sync", "--from-dir", str(folder))

    def test_region_list_shows_code_label_and_law_sorted(self) -> None:
        self.sync("new")

        code, out, _ = self.run_cli("region", "list")

        lines = out.splitlines()
        self.assertEqual(code, 0)
        self.assertIn(EU_LIST_LINE, lines)
        self.assertEqual(lines[0].split("  ")[0], "albania")
        self.assertEqual(lines, sorted(lines))

    def test_region_list_before_sync_says_to_sync(self) -> None:
        code, out, _ = self.run_cli("region", "list")

        self.assertEqual((code, out), (0, "No legal regions yet; run sync first.\n"))

    def test_region_add_and_remove_show_in_person_list(self) -> None:
        self.sync("new")
        self.run_cli("person", "add", "Test Person")
        self.run_cli("person", "add", "Other Person")

        added = self.run_cli("region", "add", "1", "EU")
        again = self.run_cli("region", "add", "1", "eu")
        _, listing, _ = self.run_cli("person", "list")
        removed = self.run_cli("region", "remove", "1", "eu")
        _, after, _ = self.run_cli("person", "list")

        self.assertEqual(added, (0, "Added region eu to person 1\n", ""))
        self.assertEqual(again, (0, "Person 1 already has region eu\n", ""))
        self.assertEqual(
            listing,
            "1  Test Person\n"
            "    no HA user\n"
            "    region eu\n"
            "2  Other Person\n"
            "    no HA user\n"
            "    no legal region: gets no requests\n",
        )
        self.assertEqual(removed, (0, "Removed region eu from person 1\n", ""))
        self.assertIn(
            "1  Test Person\n    no HA user\n    no legal region: gets no requests\n", after
        )

    def drafts(self, person_id: int) -> list[str]:
        with contextlib.closing(sqlite3.connect(self.db)) as conn:
            rows = conn.execute(
                "SELECT broker_key FROM request WHERE person_id = ? AND status = 'draft'",
                (person_id,),
            )
            return sorted(key for (key,) in rows)

    def eu_brokers(self) -> list[str]:
        with contextlib.closing(store.connect(self.db)) as conn:
            regions = (people.PersonRegion(code="eu", listed=True, first_buildout=True),)
            entries = requests.applicable_brokers(regions, store.load_current(conn), NOW)
        return sorted(entry.key for entry in entries)

    def test_region_add_and_remove_leave_the_persons_drafts_derived(self) -> None:
        """Covers R27 for the command line."""
        self.sync("new")
        self.run_cli("person", "add", "Test Person")
        self.run_cli("person", "add", "Other Person")

        self.run_cli("region", "add", "1", "eu")
        added = self.drafts(1)
        self.run_cli("region", "remove", "1", "eu")

        self.assertEqual(added, self.eu_brokers())
        self.assertGreater(len(added), 0)
        self.assertEqual((self.drafts(1), self.drafts(2)), ([], []))

    def test_sync_derives_every_persons_drafts(self) -> None:
        """Covers R27: brokers added upstream gain drafts, removed ones lose them."""
        self.sync("old")
        self.run_cli("person", "add", "Test Person")
        self.run_cli("region", "add", "1", "eu")
        old = self.drafts(1)

        code, _, _ = self.sync("new")

        self.assertEqual(code, 0)
        self.assertEqual(self.drafts(1), self.eu_brokers())
        self.assertNotEqual(self.drafts(1), old)

    def test_person_add_derives_for_the_new_person(self) -> None:
        self.sync("new")
        with mock.patch.object(requests, "derive_drafts", wraps=requests.derive_drafts) as spy:
            self.run_cli("person", "add", "Test Person")

        self.assertEqual([call.kwargs["person_id"] for call in spy.call_args_list], [1])

    def test_region_add_before_sync_exits_1(self) -> None:
        self.run_cli("person", "add", "Test Person")

        code, out, err = self.run_cli("region", "add", "1", "eu")

        self.assertEqual((code, out), (1, ""))
        self.assertIn("run sync first", err)

    def test_person_brokers_lists_entries_with_bases_and_counts(self) -> None:
        self.sync("new")
        self.run_cli("person", "add", "Test Person")
        self.run_cli("region", "add", "1", "eu")
        self.run_cli("region", "add", "1", "california")

        code, out, _ = self.run_cli("person", "brokers", "1")

        lines = out.splitlines()
        self.assertEqual(code, 0)
        self.assertIn(
            'ca-1175  "Acxiom LLC"  statutory ccpa for california; statutory gdpr for eu', lines
        )
        self.assertEqual(
            (lines.index("Platform accounts:"), lines.index("Business data:")), (842, 904)
        )
        self.assertIn(
            '    app-adobe  "Adobe"  statutory ccpa for california; statutory gdpr for eu', lines
        )
        self.assertEqual(
            lines[-1], "Applies: 842 brokers, 61 platform accounts, 17 business-data entries"
        )

    def test_person_brokers_without_region_states_the_reason(self) -> None:
        self.sync("new")
        self.run_cli("person", "add", "Test Person")

        result = self.run_cli("person", "brokers", "1")

        self.assertEqual(
            result,
            (0, "Person 1 has no legal region and gets no requests; see 'region add'.\n", ""),
        )

    def test_person_brokers_for_unknown_person_exits_1(self) -> None:
        self.sync("new")

        result = self.run_cli("person", "brokers", "5")

        self.assertEqual(result, (1, "", "error: person 5 does not exist\n"))

    def test_new_law_table_adds_place_and_law_without_broker_changes(self) -> None:
        """Covers AE1."""
        self.sync("old")

        code, out, _ = self.sync_with_laws(
            (FIXTURES / "new" / "laws.py").read_bytes(), brokers_from="old"
        )

        lines = out.splitlines()
        self.assertEqual(code, 0)
        self.assertIn("added  place  philippines", lines)
        self.assertTrue(any(line.startswith("added  law  ph_dpa  ") for line in lines))
        self.assertTrue(any(line.startswith("changed  law  kr_pipa  ") for line in lines))
        self.assertFalse(
            [line for line in lines if "  broker  " in line or line.startswith("broker:")]
        )

    def test_sync_that_drops_a_held_place_warns_by_person_id(self) -> None:
        """Covers AE5."""
        self.sync("new")
        self.run_cli("person", "add", "Test Person")
        self.run_cli("region", "add", "1", "eu")
        laws = (FIXTURES / "new" / "laws.py").read_bytes()
        self.assertEqual(laws.count(EU_PLACE_LINE), 1)

        code, out, err = self.sync_with_laws(laws.replace(EU_PLACE_LINE, b""))
        _, listing, _ = self.run_cli("person", "list")
        _, brokers, _ = self.run_cli("person", "brokers", "1")

        self.assertEqual(code, 0)
        self.assertIn("removed  place  eu", out.splitlines())
        self.assertIn("warning: person 1 holds region 'eu', which upstream no longer lists\n", err)
        self.assertNotIn("Test Person", out + err)
        self.assertIn("    region eu (no longer listed upstream)\n", listing)
        self.assertIn('ca-1175  "Acxiom LLC"  unknown_region for eu', brokers.splitlines())

    def test_control_characters_in_place_labels_are_shown_escaped(self) -> None:
        laws = (FIXTURES / "new" / "laws.py").read_bytes()
        original = b"'california': ('California', 'ccpa')"
        self.assertEqual(laws.count(original), 1)
        self.sync_with_laws(laws.replace(original, b"'california': ('Cali\\x1b[2Kfornia', 'ccpa')"))

        _, out, _ = self.run_cli("region", "list")

        self.assertIn("california  Cali\\x1b[2Kfornia  ccpa  ", out)
        self.assertNotIn("\x1b", out)


# Invented values only: no real mailbox or password belongs in the repository.
SENTINEL = "Sentinel-Pw-7f3a!"
USER = "scan.worker@mail.example.org"
MAILBOX = "shield@mail.example.org"
AE1_MAIN = (
    'new  ca-1461  "33 Mile Radius LLC"  strong  mail.33mileradius.com  main'
    "  2026-12-01T08:00:00+00:00 .. 2026-12-01T08:00:00+00:00"
)
AE1_JUNK = (
    'new  ca-1461  "33 Mile Radius LLC"  weak  mail.33mileradius.com  junk'
    "  2026-12-02T08:00:00+00:00 .. 2026-12-02T08:00:00+00:00"
)


def _gmail(all_mail: list[FakeMail], spam: list[FakeMail]) -> list[FakeFolder]:
    return [
        FakeFolder('"[Gmail]/All Mail"', "\\All", all_mail),
        FakeFolder('"[Gmail]/Spam"', "\\Junk", spam),
    ]


class ScanCommandTest(CliTestCase):
    def serve(self, folders: list[FakeFolder], **behaviour) -> FakeImapServer:
        server = FakeImapServer(folders, Behaviour(**behaviour)).start()
        self.addCleanup(server.stop)
        return server

    def options(self, port: int, **changes) -> str:
        path = self.tmp / "options.json"
        options = {
            "mailbox_host": "127.0.0.1",
            "mailbox_port": port,
            "mailbox_user": USER,
            "mailbox_password": SENTINEL,
            "mailbox_address": MAILBOX,
            "log_level": "info",
        }
        path.write_text(json.dumps(options | changes))
        return str(path)

    def scan(self, options: str) -> tuple[int, str, str]:
        return self.run_cli("scan", "--options", options, imap_factory=plain_imap)

    def assert_nothing_leaks(self, out: str, err: str, password: str = SENTINEL) -> None:
        """Covers R3 and R16 on one exit path."""
        for text in (out, err):
            self.assertNotIn(password, text)
            self.assertNotIn(USER, text)
            self.assertNotIn(MAILBOX, text)
        for path in self.tmp.glob("test.sqlite3*"):
            with self.subTest(path=path.name):
                self.assertNotIn(password.encode(), path.read_bytes())

    def assert_one_line_error(self, result: tuple[int, str, str], message: str) -> None:
        code, out, err = result
        self.assertEqual(code, 1)
        self.assertEqual(err, f"error: {message}\n")
        self.assert_nothing_leaks(out, err)

    def test_sync_then_scan_prints_counts_and_new_rows(self) -> None:
        """Covers AE1."""
        self.sync("new")
        server = self.serve(
            _gmail([mail(5), mail(6, sender="friend@unrelated.example")], [mail(7, day=2)])
        )

        code, out, err = self.scan(self.options(server.port))

        self.assertEqual((code, err), (0, ""))
        self.assertEqual(
            out.splitlines(),
            [
                "main: 2 read, 1 matched, 0 skipped",
                "junk: 1 read, 1 matched, 0 skipped",
                AE1_MAIN,
                AE1_JUNK,
            ],
        )
        self.assert_nothing_leaks(out, err)

    def test_second_scan_reports_only_counts(self) -> None:
        """Covers AE2."""
        self.sync("new")
        server = self.serve(_gmail([mail(5)], []))
        options = self.options(server.port)
        self.scan(options)

        code, out, _ = self.scan(options)

        self.assertEqual(
            (code, out),
            (0, "main: 1 read, 1 matched, 0 skipped\njunk: 0 read, 0 matched, 0 skipped\n"),
        )

    def test_evidence_list_prints_rows_with_their_date_range(self) -> None:
        self.sync("new")
        server = self.serve(_gmail([mail(5), mail(6, day=3)], [mail(7, day=2)]))
        self.scan(self.options(server.port))

        code, out, err = self.run_cli("evidence", "list")

        self.assertEqual((code, err), (0, ""))
        self.assertEqual(
            out.splitlines(),
            [
                'ca-1461  "33 Mile Radius LLC"  weak  mail.33mileradius.com  junk'
                "  2026-12-02T08:00:00+00:00 .. 2026-12-02T08:00:00+00:00",
                'ca-1461  "33 Mile Radius LLC"  strong  mail.33mileradius.com  main'
                "  2026-12-01T08:00:00+00:00 .. 2026-12-03T08:00:00+00:00",
            ],
        )
        self.assert_nothing_leaks(out, err)

    def test_evidence_of_a_broker_removed_later_is_marked(self) -> None:
        self.sync("old")
        server = self.serve(_gmail([mail(1, sender="dpo@reworldmedia.com")], []))
        self.scan(self.options(server.port))
        self.sync("new")

        _, out, _ = self.run_cli("evidence", "list")

        self.assertEqual(
            out,
            'more-reworld-media-unify-group  "Reworld Media (Unify Group)"  weak'
            "  reworldmedia.com  main  2026-12-01T08:00:00+00:00 .. 2026-12-01T08:00:00+00:00"
            "  (no longer listed upstream)\n",
        )

    def test_evidence_list_without_rows(self) -> None:
        self.assertEqual(self.run_cli("evidence", "list"), (0, "No evidence yet.\n", ""))

    def test_refused_login_exits_with_one_line(self) -> None:
        """Covers AE4."""
        self.sync("new")
        server = self.serve(_gmail([mail(1)], []), refuse_login=True)

        self.assert_one_line_error(
            self.scan(self.options(server.port)), "login refused by the mail server"
        )

    def test_mid_fetch_disconnect_exits_with_one_line(self) -> None:
        self.sync("new")
        server = self.serve(_gmail([mail(1)], []), drop_on_fetch=1)

        self.assert_one_line_error(
            self.scan(self.options(server.port)), "connection to the mail server was lost"
        )

    def test_closed_port_exits_with_one_line(self) -> None:
        self.sync("new")
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]

        self.assert_one_line_error(
            self.scan(self.options(port)), "could not connect to the mail server"
        )

    def test_missing_options_file_exits_with_one_line(self) -> None:
        self.sync("new")
        path = self.tmp / "absent.json"

        self.assert_one_line_error(
            self.scan(str(path)), f"cannot read options file {path}: No such file or directory"
        )

    def test_password_with_spaces_exits_before_connecting(self) -> None:
        self.sync("new")
        options = self.options(1, mailbox_password="qzxv wkpj hrtn bmlc")

        code, out, err = self.run_cli("scan", "--options", options)

        self.assertEqual(code, 1)
        self.assertEqual(
            err,
            f"error: options file {options}: mailbox_password may contain only printable ASCII"
            " characters without spaces; enter a Gmail app password without the spaces Google"
            " displays\n",
        )
        for part in ("qzxv", "wkpj", "hrtn", "bmlc"):
            self.assertNotIn(part, out + err)

    def test_scan_before_sync_never_opens_the_options_file(self) -> None:
        code, out, err = self.run_cli("scan", "--options", str(self.tmp / "absent.json"))

        self.assertEqual((code, out), (1, ""))
        self.assertEqual(err, "error: no brokers known yet; run sync first\n")

    def test_broker_name_with_a_control_character_is_printed_escaped(self) -> None:
        folder = self.tmp / "evil"
        folder.mkdir()
        (folder / "brokers.json").write_text(
            '{"brokers": {"ca-1": {"name": "Evil\\u001b[2J", "website": "evil.example"}}}'
        )
        (folder / "more_brokers.json").write_text('{"dead": {}, "found": {}, "left_out": {}}')
        _copy_laws(folder)
        self.run_cli("sync", "--from-dir", str(folder))
        server = self.serve(_gmail([mail(1, sender="x@evil.example")], []))

        _, out, _ = self.scan(self.options(server.port))

        self.assertIn('ca-1  "Evil\\x1b[2J"  strong  evil.example  main', out)
        self.assertNotIn("\x1b", out)

    def test_stored_sender_domain_is_printed_escaped(self) -> None:
        self.run_cli("evidence", "list")
        with contextlib.closing(store.connect(self.db)) as conn:
            conn.execute(
                "INSERT INTO evidence VALUES (?, 'ca-1', 'main', 'x\x1b[2J.example',"
                " 'website_domain', '2026-12-01T08:00:00+00:00', '2026-12-01T08:00:00+00:00')",
                (MAILBOX,),
            )

        _, out, _ = self.run_cli("evidence", "list")

        self.assertIn("x\\x1b[2J.example", out)
        self.assertNotIn("\x1b", out)


class Stop(BaseException):
    """Ends the serve loop from the injected sleep; not an Exception, so serve cannot catch it."""


def _stop_sleep(seconds: float) -> None:
    raise Stop


LOOPBACK = ("127.0.0.1", 0)
"""Where serve's panel listens in tests: never the app's 0.0.0.0:8099."""


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class ServeTestCase(CliTestCase):
    """Helpers for serve; no tests of its own."""

    def setUp(self) -> None:
        super().setUp()
        self.smtp_calls: list[str] = []
        """Every SMTP call no test asked for; the sender's catch-all would hide an exception."""
        self.addCleanup(lambda: self.assertEqual(self.smtp_calls, [], "no SMTP call may happen"))

    def no_smtp_send(self, settings, message, *, recipient) -> ConnectFailed:
        self.smtp_calls.append("send")
        return ConnectFailed()

    def no_smtp_login(self, settings) -> ConnectFailed:
        self.smtp_calls.append("login")
        return ConnectFailed()

    def options(self, **changes) -> str:
        path = self.tmp / "options.json"
        options = {
            "interval_hours": 24,
            "upstream_repo": "gary23w/f-ck_data_brokers",
            "upstream_ref": "main",
            "mailbox_host": "127.0.0.1",
            "mailbox_port": 1,
            "mailbox_user": USER,
            "mailbox_password": SENTINEL,
            "mailbox_address": MAILBOX,
        }
        path.write_text(json.dumps(options | changes))
        return str(path)

    def serve(
        self,
        options: str,
        *,
        clock=lambda: NOW,
        sleep=_stop_sleep,
        opener=None,
        panel_address=LOOPBACK,
        imap_factory=_no_imap,
        environ=None,
        core_base=None,
        smtp_send=None,
    ) -> tuple[int, str, str]:
        """Run serve; without ``environ`` there is no token, so nothing reaches a Core.

        Every SMTP call goes to ``smtp_send``, or fails the test; none reaches a mail server.
        """
        out, err = io.StringIO(), io.StringIO()
        code = main(
            ["--db", self.db, "serve", "--options", options],
            out=out,
            err=err,
            opener=opener or _serve_fixture("new"),
            clock=clock,
            imap_factory=imap_factory,
            sleep=sleep,
            panel_address=panel_address,
            panel_peer="127.0.0.1",
            environ=environ or {},
            core_base=core_base or "http://127.0.0.1:1/core/api",
            smtp_send=smtp_send or self.no_smtp_send,
            smtp_login=self.no_smtp_login,
        )
        return code, out.getvalue(), err.getvalue()

    def assert_stops(self, result: tuple[int, str, str], message: str, secret: str = SENTINEL):
        """Covers R10 and R12 on one start-time exit path."""
        code, out, err = result
        self.assertEqual((code, out, err), (1, "", f"error: {message}\n"))
        for path in self.tmp.glob("test.sqlite3*"):
            if not path.is_file():
                continue
            with self.subTest(path=path.name):
                self.assertNotIn(secret.encode(), path.read_bytes())
        for part in secret.split():
            self.assertNotIn(part, err)


class ServeCommandTest(ServeTestCase):
    def test_interval_out_of_range_stops_before_the_database_exists(self) -> None:
        """Covers AE3."""
        options = self.options(interval_hours=0)

        self.assert_stops(
            self.serve(options),
            f"options file {options}: interval_hours must be a whole number from 1 to 168",
        )
        self.assertFalse(Path(self.db).exists())

    def test_password_with_a_space_stops_with_the_rule_and_without_the_value(self) -> None:
        """Covers AE3."""
        options = self.options(mailbox_password="qzxv wkpj")

        self.assert_stops(
            self.serve(options),
            f"options file {options}: mailbox_password may contain only printable ASCII"
            " characters without spaces; enter a Gmail app password without the spaces Google"
            " displays",
            secret="qzxv wkpj",
        )

    def test_database_of_a_newer_schema_stops_the_app(self) -> None:
        """Covers AE3."""
        with contextlib.closing(sqlite3.connect(self.db)) as conn:
            conn.execute("PRAGMA user_version = 99")

        self.assert_stops(
            self.serve(self.options()),
            "database schema version 99 is newer than this app supports (9); update the app",
        )

    def test_database_that_cannot_be_opened_stops_the_app(self) -> None:
        """Covers R10: an sqlite error at the first open is a start error, not an unexpected one."""
        Path(self.db).mkdir()

        self.assert_stops(self.serve(self.options()), "unable to open database file")

    def test_missing_options_file_names_only_the_file(self) -> None:
        path = self.tmp / "absent.json"

        self.assert_stops(
            self.serve(str(path)), f"cannot read options file {path}: No such file or directory"
        )

    def test_malformed_upstream_repo_names_the_key_without_the_value(self) -> None:
        options = self.options(upstream_repo="x/y/z")

        self.assert_stops(
            self.serve(options),
            f"options file {options}: upstream_repo must have the form owner/name",
        )

    def test_unexpected_error_outside_a_step_stops_the_app_by_class_only(self) -> None:
        def clock():
            raise RuntimeError(f"{SENTINEL} {MAILBOX}")

        code, out, err = self.serve(self.options(), clock=clock)

        self.assertEqual((code, out), (1, ""))
        self.assertEqual(
            err,
            f"{NO_TOKEN_LINE}\n{CARD_NO_TOKEN_LINE}\n"
            "error: unexpected RuntimeError; the app stops\n",
        )

    def test_valid_options_run_a_cycle_and_print_its_status_block(self) -> None:
        slept = []

        def sleep(seconds: float) -> None:
            slept.append(seconds)
            raise Stop

        with self.assertRaises(Stop):
            self.serve(self.options(), sleep=sleep)

        self.assertEqual(slept, [24 * 3600])
        with contextlib.closing(store.connect(self.db)) as conn:
            (runs,) = conn.execute("SELECT count(*) FROM sync_run").fetchone()
        self.assertEqual(runs, 1)

    def test_status_block_goes_to_stdout_without_the_mailbox(self) -> None:
        out = io.StringIO()
        with self.assertRaises(Stop):
            main(
                ["--db", self.db, "serve", "--options", self.options()],
                out=out,
                err=io.StringIO(),
                opener=_serve_fixture("new"),
                clock=lambda: NOW,
                imap_factory=_no_imap_but_refused,
                sleep=_stop_sleep,
                panel_address=LOOPBACK,
                environ={},
            )

        lines = out.getvalue().splitlines()
        self.assertEqual(lines[0], "Cycle started 2026-12-17T09:00:00+00:00")
        self.assertEqual(lines[-2], "Scan failed: could not connect to the mail server")
        self.assertEqual(lines[-1], "Next cycle: 2026-12-18T09:00:00+00:00")
        for secret in (SENTINEL, USER, MAILBOX):
            self.assertNotIn(secret, out.getvalue())

    def test_port_already_taken_stops_at_start_without_a_cycle(self) -> None:
        opened = []

        def opener(request, timeout):
            opened.append(request.full_url)
            raise AssertionError("no cycle may run")

        with socket.socket() as taken:
            taken.bind(("127.0.0.1", 0))
            taken.listen()
            port = taken.getsockname()[1]
            result = self.serve(self.options(), opener=opener, panel_address=("127.0.0.1", port))

        self.assert_stops(
            result, f"the panel cannot listen on 127.0.0.1:{port}: Address already in use"
        )
        self.assertEqual(opened, [])
        with contextlib.closing(store.connect(self.db)) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM sync_run").fetchone(), (0,))

    def test_panel_answers_while_the_first_cycle_is_still_blocked(self) -> None:
        """Covers R16: the panel is bound and serving before the first cycle starts."""
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        fixture = _serve_fixture("new")

        def opener(request, timeout):
            entered.set()
            release.wait(10)
            return fixture(request, timeout)

        port = _free_port()
        ended = []

        def run() -> None:
            try:
                self.serve(self.options(), opener=opener, panel_address=("127.0.0.1", port))
            except Stop:
                ended.append("stopped")

        loop = threading.Thread(target=run)
        loop.start()
        self.addCleanup(loop.join, 10)
        self.assertTrue(entered.wait(10))

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.request("GET", "/", headers={"X-Remote-User-Id": "user-a"})
            response = conn.getresponse()
            status, body = response.status, response.read()
        finally:
            conn.close()

        self.assertEqual(status, 200)
        self.assertIn(ui_text.NO_PERSONS.encode(), body)
        release.set()
        loop.join(10)
        self.assertEqual(ended, ["stopped"])
        with self.assertRaises(ConnectionRefusedError):
            socket.create_connection(("127.0.0.1", port), timeout=1).close()

    def test_without_a_token_the_off_line_comes_once_cycles_run_and_the_panel_answers(
        self,
    ) -> None:
        """Covers R17: without SUPERVISOR_TOKEN sensors and notifications are off, nothing else."""
        port = _free_port()
        answers = []

        def sleep(seconds: float) -> None:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request("GET", "/", headers={"X-Remote-User-Id": "user-a"})
                answers.append(conn.getresponse().status)
            finally:
                conn.close()
            if len(answers) == 2:
                raise Stop

        with self.assertRaises(Stop):
            self.serve(
                self.options(),
                sleep=sleep,
                panel_address=("127.0.0.1", port),
                environ={"SUPERVISOR_TOKEN": "  "},
            )

        self.assertEqual(answers, [200, 200])
        with contextlib.closing(store.connect(self.db)) as conn:
            (runs,) = conn.execute("SELECT count(*) FROM sync_run").fetchone()
        self.assertEqual(runs, 1)
        self.assertFalse(
            [t for t in threading.enumerate() if t.name in ("ha-publisher", CARD_THREAD)]
        )

    def test_the_panel_offers_codes_only_with_smtp_settings(self) -> None:
        """Covers R21: serve hands its SMTP settings to the panel; nothing is sent here."""
        with contextlib.closing(store.connect(self.db)) as conn:
            person_id = people.add_owned_person(
                conn,
                people.parse_ha_user(["user-a"]),
                "Erika Muster",
                people.parse_email("erika@example.org"),
                now=NOW,
            )
        path = f"/person?id={person_id}"

        without = self.page_while_serving(self.options(), path)
        with_smtp = self.page_while_serving(self.options(smtp_host="smtp.test"), path)

        self.assertNotIn(b'action="request-code"', without)
        self.assertIn(b'action="request-code"', with_smtp)
        self.assertNotIn(SENTINEL.encode(), with_smtp)

    def page_while_serving(self, options: str, path: str) -> bytes:
        """The panel's page at ``path`` for user A, fetched while serve sleeps after a cycle."""
        port = _free_port()
        pages: list[bytes] = []

        def sleep(seconds: float) -> None:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request("GET", path, headers={"X-Remote-User-Id": "user-a"})
                pages.append(conn.getresponse().read())
            finally:
                conn.close()
            raise Stop

        with self.assertRaises(Stop):
            self.serve(options, sleep=sleep, panel_address=("127.0.0.1", port))
        return pages[0]

    def test_without_a_token_the_off_line_is_written_once_before_the_first_cycle(self) -> None:
        out, err = io.StringIO(), io.StringIO()
        cycles = []

        def sleep(seconds: float) -> None:
            cycles.append(err.getvalue())
            if len(cycles) == 2:
                raise Stop

        with self.assertRaises(Stop):
            main(
                ["--db", self.db, "serve", "--options", self.options()],
                out=out,
                err=err,
                opener=_serve_fixture("new"),
                clock=lambda: NOW,
                imap_factory=_no_imap_but_refused,
                sleep=sleep,
                panel_address=LOOPBACK,
                environ={},
            )

        self.assertEqual(cycles, [f"{NO_TOKEN_LINE}\n{CARD_NO_TOKEN_LINE}\n"] * 2)


class ServeSenderTest(ServeTestCase):
    """Covers R13, R15 and R22 at the process level: the sender's start, wake and stop."""

    def panel(self, port: int, path: str, fields: dict[str, str] | None = None) -> bytes:
        """GET ``path`` as user A, or POST ``fields`` to it; the answer's body."""
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            if fields is None:
                conn.request("GET", path, headers={"X-Remote-User-Id": "user-a"})
            else:
                body = urllib.parse.urlencode(fields).encode()
                headers = {
                    "X-Remote-User-Id": "user-a",
                    "Content-Type": "application/x-www-form-urlencoded",
                }
                conn.request("POST", path, body=body, headers=headers)
            return conn.getresponse().read()
        finally:
            conn.close()

    def test_a_code_asked_for_on_the_panel_goes_out_at_once_and_confirms_the_address(
        self,
    ) -> None:
        with contextlib.closing(store.connect(self.db)) as conn:
            person_id = people.add_owned_person(
                conn,
                people.parse_ha_user(["user-a"]),
                "Erika Muster",
                people.parse_email("erika@example.org"),
                now=NOW,
            )
        person = f"/person?id={person_id}"
        port = _free_port()
        mailed: queue.Queue = queue.Queue()
        threads_at_first_cycle: list[list[str]] = []
        fixture = _serve_fixture("new")

        def opener(request, timeout):
            if not threads_at_first_cycle:
                threads_at_first_cycle.append([t.name for t in threading.enumerate()])
            return fixture(request, timeout)

        def smtp_send(settings, message, *, recipient):
            mailed.put((recipient, message))
            return Sent()

        def sleep(seconds: float) -> None:
            form = Parsed(self.panel(port, person)).form("request-code")
            fields = {name: form.value(name) for name in ("csrf", "person", "identity")}
            self.panel(port, "/request-code", fields)
            recipient, message = mailed.get(timeout=10)
            code = re.search(r"\b[0-9]{6}\b", message.get_content()).group()
            form = Parsed(self.panel(port, person)).form("confirm-code")
            fields = {name: form.value(name) for name in ("csrf", "person", "identity")}
            self.panel(port, "/confirm-code", fields | {"code": code})
            raise Stop

        with self.assertRaises(Stop):
            self.serve(
                self.options(smtp_host="smtp.test"),
                opener=opener,
                sleep=sleep,
                panel_address=("127.0.0.1", port),
                smtp_send=smtp_send,
            )

        self.assertIn("sender", threads_at_first_cycle[0])
        self.assertNotIn("sender", [t.name for t in threading.enumerate()])
        with contextlib.closing(store.connect(self.db)) as conn:
            (verified,) = conn.execute(
                "SELECT verified_at FROM identity WHERE person_id = ?", (person_id,)
            ).fetchone()
        self.assertIsNotNone(verified)
        self.assertTrue(mailed.empty())

    def test_with_smtp_settings_the_sender_says_it_is_on(self) -> None:
        lines: list[str] = []

        def sleep(seconds: float) -> None:
            for _ in range(100):
                if "send: on" in err.getvalue():
                    break
                time.sleep(0.05)
            lines.extend(err.getvalue().splitlines())
            raise Stop

        err = io.StringIO()
        with self.assertRaises(Stop):
            main(
                ["--db", self.db, "serve", "--options", self.options(smtp_host="smtp.test")],
                out=io.StringIO(),
                err=err,
                opener=_serve_fixture("new"),
                clock=lambda: NOW,
                imap_factory=_no_imap_but_refused,
                sleep=sleep,
                panel_address=LOOPBACK,
                environ={},
                smtp_send=self.no_smtp_send,
                smtp_login=self.no_smtp_login,
            )

        self.assertIn("send: on, at most 100 mails a day", lines)

    def test_without_smtp_settings_serve_starts_no_sender_and_says_nothing_about_sending(
        self,
    ) -> None:
        threads: list[str] = []

        def sleep(seconds: float) -> None:
            threads.extend(t.name for t in threading.enumerate())
            raise Stop

        err = io.StringIO()
        with self.assertRaises(Stop):
            main(
                ["--db", self.db, "serve", "--options", self.options()],
                out=io.StringIO(),
                err=err,
                opener=_serve_fixture("new"),
                clock=lambda: NOW,
                imap_factory=_no_imap_but_refused,
                sleep=sleep,
                panel_address=LOOPBACK,
                environ={},
                smtp_send=self.no_smtp_send,
                smtp_login=self.no_smtp_login,
            )

        self.assertNotIn("sender", threads)
        self.assertNotIn("send:", err.getvalue())

    def test_start_turns_a_letter_left_sending_unknown_and_drops_every_code(self) -> None:
        with contextlib.closing(store.connect(self.db)) as conn:
            person_id = people.add_owned_person(
                conn,
                people.parse_ha_user(["user-a"]),
                "Erika Muster",
                people.parse_email("erika@example.org"),
                now=NOW,
            )
            conn.execute(
                "INSERT INTO letter (person_id, broker_key, recipient, sender, laws, reference,"
                " message_id, state, created_at) VALUES (?, 'ca-1000', 'privacy@broker.example',"
                " ?, '[\"gdpr\"]', 'ABCDEFGHIJ', '<a@mail.example.org>', 'sending', ?)",
                (person_id, MAILBOX, store.utc_iso(NOW)),
            )
            conn.execute(
                "INSERT INTO email_code (identity_id, state, attempts_left, created_at)"
                " SELECT id, 'queued', 5, ? FROM identity",
                (store.utc_iso(NOW),),
            )

        err = io.StringIO()
        with self.assertRaises(Stop):
            main(
                ["--db", self.db, "serve", "--options", self.options()],
                out=io.StringIO(),
                err=err,
                opener=_serve_fixture("new"),
                clock=lambda: NOW,
                imap_factory=_no_imap_but_refused,
                sleep=_stop_sleep,
                panel_address=LOOPBACK,
                environ={},
                smtp_send=self.no_smtp_send,
                smtp_login=self.no_smtp_login,
            )

        self.assertTrue(
            err.getvalue().startswith("send: 1 letters left as unknown after a restart\n")
        )
        with contextlib.closing(store.connect(self.db)) as conn:
            self.assertEqual(conn.execute("SELECT state FROM letter").fetchall(), [("unknown",)])
            self.assertEqual(conn.execute("SELECT count(*) FROM email_code").fetchone(), (0,))
            self.assertEqual(
                conn.execute("SELECT broker_key FROM contacted_broker").fetchall(), [("ca-1000",)]
            )


TOKEN = "Sentinel-Token-4c1e"
"""An invented SUPERVISOR_TOKEN: it may travel only in the Authorization header."""
NOTIFY_ENTITY = "notify.mobile_app_example_phone"
WORK_SENSOR = "sensor.databroker_shield_work_mailbox"
PERSON_SENSOR = "sensor.databroker_shield_person_"


@dataclasses.dataclass(frozen=True)
class CoreRequest:
    method: str
    path: str
    headers: list[tuple[str, str]]
    body: bytes


class LoopbackCore(http.server.ThreadingHTTPServer):
    """Core's REST API under /core/api on loopback: states in memory, every request recorded.

    A post answers 201 for a new entity and 200 for a held one; a wrong token answers 401.
    The WebSocket upgrade at /core/websocket goes to ``websocket``, which records it
    apart from the REST requests, as the Supervisor's proxy serves both on one port.
    """

    daemon_threads = False

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _CoreHandler)
        self.websocket = FakeCoreWs(TOKEN)
        self.states: dict[str, dict] = {NOTIFY_ENTITY: {"state": "unknown", "attributes": {}}}
        self.requests: list[CoreRequest] = []
        self.lock = threading.Lock()

    def handle_error(self, request, client_address) -> None:
        """Stay quiet."""

    def recorded(self) -> list[CoreRequest]:
        with self.lock:
            return list(self.requests)

    def base(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}/core/api"


class _CoreHandler(http.server.BaseHTTPRequestHandler):
    server: LoopbackCore

    def log_message(self, format, *args) -> None:
        """No request log on stderr."""

    def _reply(self, status: int, value: object = None) -> None:
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _answer(self) -> None:
        core = self.server
        if self.command == "GET" and self.path == "/core/websocket":
            core.websocket.heads.append(f"{self.requestline}\r\n{self.headers}".encode())
            core.websocket.serve(self.connection, self.headers.get("Sec-WebSocket-Key", ""))
            self.close_connection = True
            return None
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        with core.lock:
            core.requests.append(
                CoreRequest(self.command, self.path, list(self.headers.items()), body)
            )
            if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                return self._reply(401, {"message": "Unauthorized"})
            path = self.path.removeprefix("/core/api")
            entity = urllib.parse.unquote(path.removeprefix("/states/"))
            if self.command == "GET" and path == "/states":
                return self._reply(200, [{"entity_id": key} | v for key, v in core.states.items()])
            if path == "/services/notify/send_message":
                return self._reply(200, [])
            if self.command == "POST":
                created = entity not in core.states
                core.states[entity] = json.loads(body)
                return self._reply(201 if created else 200, core.states[entity])
            if entity not in core.states:
                return self._reply(404, {"message": "Entity not found."})
            if self.command == "DELETE":
                del core.states[entity]
                return self._reply(200, {"message": "Entity removed."})
            return self._reply(200, {"entity_id": entity} | core.states[entity])

    do_GET = do_POST = do_DELETE = _answer


class ServeWithCoreTest(ServeTestCase):
    """serve with a token against a loopback Core, a loopback mail server and a live panel."""

    def run_scenario(self, **changes) -> dict:
        """One cycle finds one broker; then A adds Erika in the panel; then serve stops.

        ``changes`` go into the options; with ``smtp_host`` the sender runs and sends nothing.

        The publisher ticks every 30 seconds, so a Core request that follows a
        cycle or a panel write within the 10-second deadline came from that wake.
        """
        core = LoopbackCore()
        threading.Thread(target=core.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(core.server_close)
        self.addCleanup(core.shutdown)
        imap = FakeImapServer(_gmail([mail(5)], []), Behaviour()).start()
        self.addCleanup(imap.stop)
        options = self.options(mailbox_port=imap.port, notify_entity=NOTIFY_ENTITY, **changes)
        port = _free_port()
        slept, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        out, err = io.StringIO(), io.StringIO()
        result: dict = {"responses": [], "out": out, "err": err}

        def sleep(seconds: float) -> None:
            slept.set()
            release.wait(30)
            raise Stop

        def run() -> None:
            with contextlib.suppress(Stop):
                main(
                    ["--db", self.db, "serve", "--options", options],
                    out=out,
                    err=err,
                    opener=_serve_fixture("new"),
                    clock=lambda: NOW,
                    imap_factory=plain_imap,
                    sleep=sleep,
                    panel_address=("127.0.0.1", port),
                    panel_peer="127.0.0.1",
                    environ={"SUPERVISOR_TOKEN": TOKEN},
                    core_base=core.base(),
                    hostname=lambda: "local-databroker-shield",
                    smtp_send=self.no_smtp_send,
                    smtp_login=self.no_smtp_login,
                )

        loop = threading.Thread(target=run)
        loop.start()
        self.addCleanup(loop.join, 30)
        self.assertTrue(slept.wait(30))
        self.assertTrue(_eventually(lambda: _paths(core, "POST", "/services/")))
        result["after_cycle"] = core.recorded()

        page = self.panel(port, "GET", "/", result)
        (token,) = re.findall(
            r'action="add-person"[^>]*>.*?value="([0-9a-f]{64})"', page, flags=re.S
        )
        form = urllib.parse.urlencode(
            {"csrf": token, "name": "Erika Muster", "email": "erika@example.org"}
        )
        self.panel(port, "POST", "/add-person", result, form.encode())
        self.assertTrue(_eventually(lambda: _paths(core, "POST", f"/states/{PERSON_SENSOR}")))
        self.assertTrue(_eventually(lambda: CARD_INSTALLED in err.getvalue()))

        release.set()
        loop.join(30)
        self.assertFalse(loop.is_alive())
        result["requests"] = core.recorded()
        result["states"] = dict(core.states)
        result["threads"] = [t.name for t in threading.enumerate()]
        result["websocket"] = core.websocket
        return result

    def panel(self, port: int, method: str, path: str, result: dict, body: bytes = b"") -> str:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            headers = {"X-Remote-User-Id": "user-a"}
            if body:
                headers["Content-Type"] = "application/x-www-form-urlencoded"
            conn.request(method, path, body=body or None, headers=headers)
            response = conn.getresponse()
            text = response.read().decode()
            result["responses"].append(f"{response.status} {response.getheaders()} {text}")
            return text
        finally:
            conn.close()

    def test_publishes_after_the_first_cycle_and_a_panel_write_wakes_the_publisher(self) -> None:
        """Covers R6, R13 and AE4: the cycle's outcome and its digest reach Core."""
        result = self.run_scenario()

        self.assertEqual(result["err"].getvalue(), f"{CARD_INSTALLED}\n")
        after_cycle = [(r.method, r.path.split("/core/api")[1]) for r in result["after_cycle"]]
        self.assertEqual(after_cycle[0], ("GET", "/states"))
        self.assertIn(("POST", f"/states/{WORK_SENSOR}"), after_cycle)
        notify = [r for r in result["requests"] if r.path.endswith("/notify/send_message")]
        self.assertEqual(len(notify), 1)
        self.assertEqual(
            json.loads(notify[0].body),
            {
                "entity_id": NOTIFY_ENTITY,
                "title": "Databroker Shield",
                "message": "Arbeits-Postfach: 1 neuer Broker",
            },
        )
        work = result["states"][WORK_SENSOR]
        self.assertEqual(work["state"], "1")
        self.assertEqual(work["attributes"]["last_cycle"], "2026-12-17T09:00:00+00:00")
        self.assertEqual(
            (work["attributes"]["sending"], work["attributes"]["sent_24h"]), ("off", 0)
        )
        (person,) = [key for key in result["states"] if key.startswith(PERSON_SENSOR)]
        self.assertEqual(
            result["states"][person]["attributes"]["friendly_name"],
            "Erika Muster: zutreffende Broker",
        )
        self.assertNotIn("ha-publisher", result["threads"])

    def test_installs_the_card_module_with_the_slug_from_the_hostname(self) -> None:
        """Covers AE1 through serve: the installer runs beside the publisher and ends."""
        result = self.run_scenario()

        fake = result["websocket"]
        self.assertEqual(
            [command["type"] for command in fake.commands()],
            ["get_config", "lovelace/info", "lovelace/resources", "lovelace/resources/create"],
        )
        (item,) = fake.model.resources
        self.assertEqual(item["type"], "module")
        self.assertTrue(item["url"].startswith(OWN_PREFIX))
        self.assertIn(
            f'const APP = {{ slug: "local_databroker_shield", version: "{__version__}" }};',
            urllib.parse.unquote(item["url"].removeprefix(DATA_HEADER)),
        )
        self.assertTrue(_eventually(lambda: CARD_THREAD not in _thread_names()))

    def test_token_and_password_appear_nowhere_but_the_authorization_header(self) -> None:
        """Covers AE6, AE9, R4, R14 and R17; the WebSocket carries the token only in ``auth``.

        Also AE8 in part: with SMTP settings, whose password is the sentinel, the sensors
        show sending, and no state body carries the token or the password.
        """
        result = self.run_scenario(smtp_host="smtp.test")

        work = result["states"][WORK_SENSOR]
        self.assertEqual(
            (work["attributes"]["sending"], work["attributes"]["sent_24h"]), ("ready", 0)
        )
        (person,) = [key for key in result["states"] if key.startswith(PERSON_SENSOR)]
        self.assertEqual(
            {key: result["states"][person]["attributes"][key] for key in ("approved", "sent")},
            {"approved": 0, "sent": 0},
        )
        bodies = json.dumps(result["states"])
        for secret in (TOKEN, SENTINEL):
            self.assertNotIn(secret, bodies)

        fake = result["websocket"]
        auth = [text for text in fake.texts() if json.loads(text)["type"] == "auth"]
        self.assertEqual([json.loads(t) for t in auth], [{"type": "auth", "access_token": TOKEN}])
        shown = [
            result["out"].getvalue(),
            result["err"].getvalue(),
            *result["responses"],
            *(text for text in fake.texts() if text not in auth),
            *(urllib.parse.unquote(item["url"]) for item in fake.model.resources),
            *(head.decode() for head in fake.heads),
        ]
        files = [p for p in self.tmp.rglob("*") if p.is_file() and p.name != "options.json"]
        self.assertTrue(files)
        for secret in (TOKEN, SENTINEL):
            for text in shown:
                self.assertNotIn(secret, text)
            for path in files:
                with self.subTest(path=path.name):
                    self.assertNotIn(secret.encode(), path.read_bytes())
        self.assertGreater(len(result["requests"]), 3)
        for request in result["requests"]:
            with self.subTest(request=f"{request.method} {request.path}"):
                headers = dict(request.headers)
                self.assertEqual(headers["Authorization"], f"Bearer {TOKEN}")
                others = [value for name, value in request.headers if name != "Authorization"]
                for secret in (TOKEN, SENTINEL, MAILBOX, USER):
                    self.assertNotIn(secret, request.path)
                    self.assertNotIn(secret.encode(), request.body)
                    for value in others:
                        self.assertNotIn(secret, value)


CARD_INSTALLED = 'card: dashboard card installed; reload the browser to find it under "Add card"'


def _thread_names() -> list[str]:
    return [t.name for t in threading.enumerate()]


def _paths(core: LoopbackCore, method: str, prefix: str) -> bool:
    return any(
        r.method == method and r.path.startswith(f"/core/api{prefix}") for r in core.recorded()
    )


def _eventually(condition, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return condition()


def _no_imap_but_refused(host, port):
    raise ConnectionRefusedError(f"{SENTINEL} refused")


class HelpTest(unittest.TestCase):
    def test_help_lists_the_command_groups(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as exit_:
            main(["--help"])

        self.assertEqual(exit_.exception.code, 0)
        for command in ("sync", "person", "identity", "region", "scan", "serve", "evidence"):
            self.assertIn(command, out.getvalue())


if __name__ == "__main__":
    unittest.main()
