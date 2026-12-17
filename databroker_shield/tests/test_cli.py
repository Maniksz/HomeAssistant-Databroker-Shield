"""End-to-end tests for the command line, on a temporary database."""

import contextlib
import http.client
import io
import json
import shutil
import socket
import sqlite3
import tempfile
import threading
import unittest
from datetime import UTC, datetime
from pathlib import Path

from databroker_shield import people, store, ui_text
from databroker_shield.cli import main
from tests.imap_fake import (
    Behaviour,
    FakeFolder,
    FakeImapServer,
    FakeMail,
    mail,
    plain_imap,
)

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


class ServeCommandTest(CliTestCase):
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
    ) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        code = main(
            ["--db", self.db, "serve", "--options", options],
            out=out,
            err=err,
            opener=opener or _serve_fixture("new"),
            clock=clock,
            imap_factory=_no_imap,
            sleep=sleep,
            panel_address=panel_address,
            panel_peer="127.0.0.1",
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
            "database schema version 99 is newer than this app supports (6); update the app",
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
        self.assertEqual(err, "error: unexpected RuntimeError; the app stops\n")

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
