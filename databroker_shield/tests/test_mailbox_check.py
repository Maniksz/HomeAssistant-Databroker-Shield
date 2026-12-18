"""The mailbox connection test: real imaplib against the loopback fake IMAP server."""

import functools
import shutil
import tempfile
import threading
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from databroker_shield.mailbox_check import (
    BlockedUntilRestart,
    Busy,
    CoolingDown,
    Failed,
    LastCheck,
    MailboxCheck,
    MailboxFailure,
    NotConfigured,
    Ok,
    Unexpected,
)
from databroker_shield.matching import FolderRole
from databroker_shield.settings import MailboxSettings, Secret, SmtpSecurity, SmtpSettings
from databroker_shield.smtp_client import UnexpectedError, log_in
from tests.imap_fake import Behaviour, FakeFolder, FakeImapServer, plain_imap
from tests.smtp_fake import FakeSmtpServer, Script, Step, Tls, throwaway_certificate

START = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
# Invented values only: no real mailbox or password belongs in the repository.
SENTINEL = "sentinel-Pa55-not-real"
MAILBOX = "shield@mail.example.org"


def _gmail(*, junk: bool = True) -> list[FakeFolder]:
    folders = [
        FakeFolder("INBOX", "\\HasNoChildren", []),
        FakeFolder('"[Gmail]/All Mail"', "\\All \\HasNoChildren", []),
        FakeFolder('"[Gmail]/Sent Mail"', "\\HasNoChildren \\Sent", []),
    ]
    if junk:
        folders.append(FakeFolder('"[Gmail]/Spam"', "\\HasNoChildren \\Junk", []))
    return folders


def _settings(port: int) -> MailboxSettings:
    return MailboxSettings(
        host="127.0.0.1", port=port, user=MAILBOX, password=Secret(SENTINEL), address=MAILBOX
    )


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


class Connector:
    """An IMAP factory that counts its calls and can run a step before connecting."""

    def __init__(self, before=None) -> None:
        self.calls = 0
        self.before = before

    def __call__(self, host: str, port: int):
        self.calls += 1
        if self.before is not None:
            self.before()
        return plain_imap(host, port)


class MailboxCheckTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = Clock()
        self.connector = Connector()

    def serve(self, folders: list[FakeFolder], **behaviour) -> FakeImapServer:
        server = FakeImapServer(folders, Behaviour(**behaviour)).start()
        self.addCleanup(server.stop)
        return server

    def check(self, server: FakeImapServer, connect=None) -> MailboxCheck:
        return MailboxCheck(
            _settings(server.port), connect=connect or self.connector, clock=self.clock
        )

    def assert_no_sentinel(self, *values: object) -> None:
        for value in values:
            with self.subTest(value=type(value).__name__):
                self.assertNotIn(SENTINEL, repr(value))
                self.assertNotIn(SENTINEL, str(value))


class SentinelTest(MailboxCheckTestCase):
    def test_refused_login_blocks_every_later_test_until_restart(self) -> None:
        """Covers AE3."""
        server = self.serve(_gmail(), refuse_login=True)
        check = self.check(server)

        first = check.run()
        self.clock.advance(5)
        second = check.run()
        self.clock.advance(3600)
        third = check.run()

        self.assertEqual(first, Failed(category=MailboxFailure.LOGIN))
        self.assertEqual(second, BlockedUntilRestart())
        self.assertEqual(third, BlockedUntilRestart())
        self.assertEqual(self.connector.calls, 1)
        self.assertEqual(server.commands(), [b"CAPABILITY", b"LOGIN"])
        self.assert_no_sentinel(first, second, third, check.last())

    def test_unexpected_error_is_named_by_its_class_only(self) -> None:
        def explode(host: str, port: int):
            raise RuntimeError(f"connect failed with {SENTINEL}")

        check = MailboxCheck(_settings(993), connect=explode, clock=self.clock)

        result = check.run()

        self.assertEqual(result, Unexpected(name="RuntimeError"))
        self.assert_no_sentinel(result, check.last())

    def test_unreachable_server_could_not_connect(self) -> None:
        def unreachable(host: str, port: int):
            raise ConnectionRefusedError(f"refused for {SENTINEL}")

        check = MailboxCheck(_settings(993), connect=unreachable, clock=self.clock)

        result = check.run()

        self.assertEqual(result, Failed(category=MailboxFailure.CONNECT))
        self.assert_no_sentinel(result, check.last())


class FolderRolesTest(MailboxCheckTestCase):
    def test_roles_found_name_main_and_junk_when_present(self) -> None:
        cases = [
            ("all and junk", True, Ok(roles=(FolderRole.MAIN, FolderRole.JUNK))),
            ("all without junk", False, Ok(roles=(FolderRole.MAIN,))),
        ]
        for label, junk, expected in cases:
            with self.subTest(label):
                server = self.serve(_gmail(junk=junk))

                check = self.check(server)

                result = check.run()

                self.assertEqual(result, expected)
                self.assert_no_sentinel(result, check.last())

    def test_the_server_sees_only_capability_login_list_and_logout(self) -> None:
        server = self.serve(_gmail())

        self.check(server).run()

        # imaplib asks for CAPABILITY again after LOGIN; the set of commands is what counts.
        self.assertEqual(set(server.commands()), {b"CAPABILITY", b"LOGIN", b"LIST", b"LOGOUT"})
        self.assertEqual(server.commands()[-1], b"LOGOUT")


class CooldownTest(MailboxCheckTestCase):
    def test_a_test_within_60_seconds_cools_down_and_one_after_runs(self) -> None:
        server = self.serve(_gmail())
        check = self.check(server)
        check.run()

        self.clock.advance(59)
        cooling = check.run()
        self.clock.advance(1)
        again = check.run()

        self.assertEqual(cooling, CoolingDown(until=START + timedelta(seconds=60)))
        self.assertEqual(again, Ok(roles=(FolderRole.MAIN, FolderRole.JUNK)))
        self.assertEqual(self.connector.calls, 2)
        self.assert_no_sentinel(cooling, again)

    def test_the_cooldown_counts_from_the_start_of_the_previous_test(self) -> None:
        server = self.serve(_gmail())
        check = self.check(server, Connector(before=lambda: self.clock.advance(10)))
        check.run()

        self.clock.advance(50)
        again = check.run()

        self.assertEqual(again, Ok(roles=(FolderRole.MAIN, FolderRole.JUNK)))

    def test_a_failed_test_cools_down_too(self) -> None:
        def unreachable(host: str, port: int):
            raise ConnectionRefusedError("refused")

        check = MailboxCheck(_settings(993), connect=unreachable, clock=self.clock)
        check.run()

        self.clock.advance(30)

        self.assertEqual(check.run(), CoolingDown(until=START + timedelta(seconds=60)))


class SingleFlightTest(MailboxCheckTestCase):
    def test_a_test_while_another_runs_is_busy_and_opens_no_connection(self) -> None:
        entered, release = threading.Event(), threading.Event()

        def hold() -> None:
            entered.set()
            release.wait(timeout=5)

        server = self.serve(_gmail())
        connector = Connector(before=hold)
        check = self.check(server, connector)
        first = threading.Thread(target=check.run)
        first.start()
        self.addCleanup(first.join, 5)
        self.addCleanup(release.set)
        self.assertTrue(entered.wait(timeout=5))

        result = check.run()
        release.set()
        first.join(timeout=5)

        self.assertEqual(result, Busy())
        self.assertEqual(connector.calls, 1)
        self.assertEqual(check.last().outcome, Ok(roles=(FolderRole.MAIN, FolderRole.JUNK)))


class StateTest(MailboxCheckTestCase):
    def test_no_mailbox_is_not_configured_and_connects_nowhere(self) -> None:
        def never(host: str, port: int):
            raise AssertionError("must not connect")

        check = MailboxCheck(None, connect=never, clock=self.clock)

        self.assertEqual(check.run(), NotConfigured())
        self.assertIsNone(check.last())

    def test_last_is_none_before_a_test_and_then_the_last_real_outcome(self) -> None:
        server = self.serve(_gmail())
        check = self.check(server)
        before = check.last()
        check.run()
        self.clock.advance(30)

        check.run()

        self.assertIsNone(before)
        self.assertEqual(
            check.last(),
            LastCheck(outcome=Ok(roles=(FolderRole.MAIN, FolderRole.JUNK)), at=START),
        )

    def test_a_blocked_answer_keeps_the_refused_login_as_last_outcome(self) -> None:
        server = self.serve(_gmail(), refuse_login=True)
        check = self.check(server)
        check.run()
        self.clock.advance(120)

        check.run()

        self.assertEqual(
            check.last(), LastCheck(outcome=Failed(category=MailboxFailure.LOGIN), at=START)
        )


def _smtp_settings(port: int) -> SmtpSettings:
    return SmtpSettings(
        host="127.0.0.1",
        port=port,
        security=SmtpSecurity.STARTTLS,
        user=MAILBOX,
        password=Secret(SENTINEL),
        address=MAILBOX,
        daily_limit=100,
    )


@unittest.skipUnless(shutil.which("openssl"), "needs openssl for a throwaway certificate")
class SmtpLoginTest(MailboxCheckTestCase):
    """With sending set up, the test also logs in to SMTP, and sends nothing."""

    def setUp(self) -> None:
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.certificate = throwaway_certificate(Path(folder.name))

    def serve_smtp(self, **script) -> FakeSmtpServer:
        server = FakeSmtpServer(
            Tls.STARTTLS,
            user=MAILBOX,
            password=SENTINEL,
            certificate=self.certificate,
            script=Script(**script),
        ).start()
        self.addCleanup(server.stop)
        return server

    def check_both(self, imap: FakeImapServer, smtp: FakeSmtpServer) -> MailboxCheck:
        return MailboxCheck(
            _settings(imap.port),
            connect=self.connector,
            clock=self.clock,
            smtp=_smtp_settings(smtp.port),
            smtp_login=functools.partial(log_in, tls=self.certificate.trusting_context),
        )

    def test_the_test_logs_in_to_imap_and_smtp_and_sends_nothing(self) -> None:
        imap, smtp = self.serve(_gmail()), self.serve_smtp()

        result = self.check_both(imap, smtp).run()

        self.assertEqual(result, Ok(roles=(FolderRole.MAIN, FolderRole.JUNK)))
        self.assertEqual(imap.commands()[-1], b"LOGOUT")
        self.assertEqual(smtp.commands(), ["EHLO", "STARTTLS", "EHLO", "AUTH", "QUIT"])
        self.assertEqual(smtp.messages, [])

    def test_a_refused_smtp_login_is_a_refusal_that_blocks_until_restart(self) -> None:
        imap, smtp = self.serve(_gmail()), self.serve_smtp(replies={Step.AUTH: "535 5.7.8"})
        check = self.check_both(imap, smtp)

        first = check.run()
        self.clock.advance(3600)
        second = check.run()

        self.assertEqual(first, Failed(category=MailboxFailure.LOGIN))
        self.assertEqual(second, BlockedUntilRestart())
        self.assertEqual(smtp.connections, 1)
        self.assert_no_sentinel(first, second, check.last())

    def test_a_refused_imap_login_never_tries_the_password_on_smtp(self) -> None:
        imap, smtp = self.serve(_gmail(), refuse_login=True), self.serve_smtp()

        result = self.check_both(imap, smtp).run()

        self.assertEqual(result, Failed(category=MailboxFailure.LOGIN))
        self.assertEqual(smtp.connections, 0)

    def test_smtp_failures_map_to_the_mailbox_failure_categories(self) -> None:
        cases = [
            ("connection lost", {"drop": Step.AUTH}, MailboxFailure.CONNECT),
            ("starttls refused", {"replies": {Step.STARTTLS: "454 4.7.0"}}, MailboxFailure.TLS),
            ("rate limited", {"replies": {Step.AUTH: "454 4.7.0"}}, MailboxFailure.PROTOCOL),
        ]
        for label, script, category in cases:
            with self.subTest(label):
                imap, smtp = self.serve(_gmail()), self.serve_smtp(**script)

                result = self.check_both(imap, smtp).run()

                self.assertEqual(result, Failed(category=category))
                self.assertEqual(smtp.messages, [])

    def test_an_unexpected_smtp_error_is_named_by_its_original_class(self) -> None:
        def explode(settings: SmtpSettings):
            raise UnexpectedError("ValueError")

        imap = self.serve(_gmail())
        check = MailboxCheck(
            _settings(imap.port),
            connect=self.connector,
            clock=self.clock,
            smtp=_smtp_settings(1),
            smtp_login=explode,
        )

        self.assertEqual(check.run(), Unexpected(name="ValueError"))

    def test_a_login_the_sender_saw_refused_blocks_the_test_before_any_connection(
        self,
    ) -> None:
        refused = threading.Event()
        imap = self.serve(_gmail())
        check = MailboxCheck(
            _settings(imap.port), connect=self.connector, clock=self.clock, login_refused=refused
        )
        refused.set()

        self.assertEqual(check.run(), BlockedUntilRestart())
        self.assertEqual(self.connector.calls, 0)
        self.assertIsNone(check.last())

    def test_a_login_the_test_saw_refused_stops_the_sender_too(self) -> None:
        refused = threading.Event()
        imap, smtp = self.serve(_gmail()), self.serve_smtp(replies={Step.AUTH: "535 5.7.8"})
        check = MailboxCheck(
            _settings(imap.port),
            connect=self.connector,
            clock=self.clock,
            smtp=_smtp_settings(smtp.port),
            smtp_login=functools.partial(log_in, tls=self.certificate.trusting_context),
            login_refused=refused,
        )

        check.run()

        self.assertTrue(refused.is_set())

    def test_without_smtp_settings_the_test_never_logs_in_to_smtp(self) -> None:
        def never(settings: SmtpSettings):
            raise AssertionError("must not log in to SMTP")

        imap = self.serve(_gmail())
        check = MailboxCheck(
            _settings(imap.port), connect=self.connector, clock=self.clock, smtp_login=never
        )

        self.assertEqual(check.run(), Ok(roles=(FolderRole.MAIN, FolderRole.JUNK)))


if __name__ == "__main__":
    unittest.main()
