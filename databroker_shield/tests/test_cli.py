"""End-to-end tests for the command line, on a temporary database."""

import contextlib
import io
import shutil
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from databroker_shield.cli import main

FIXTURES = Path(__file__).parent / "fixtures" / "upstream"
NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
NEW_SHA = "e75fc42a943f09aa49124b6d1567dce327319e15"


def _copy_laws(folder: Path) -> None:
    """Every --from-dir directory needs laws.py; copy the upstream one unchanged."""
    shutil.copyfile(FIXTURES / "new" / "laws.py", folder / "laws.py")


def _no_network(request, timeout):
    raise AssertionError(f"unexpected network request to {request.full_url}")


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

    def run_cli(self, *args: str, opener=_no_network) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        code = main(["--db", self.db, *args], out=out, err=err, opener=opener, clock=lambda: NOW)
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

    def test_unknown_person_exits_1(self) -> None:
        code, _, err = self.run_cli("identity", "add", "5", "--email", "test@example.com")

        self.assertEqual((code, err), (1, "error: person 5 does not exist\n"))


class HelpTest(unittest.TestCase):
    def test_help_lists_the_three_command_groups(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as exit_:
            main(["--help"])

        self.assertEqual(exit_.exception.code, 0)
        for command in ("sync", "person", "identity"):
            self.assertIn(command, out.getvalue())


if __name__ == "__main__":
    unittest.main()
