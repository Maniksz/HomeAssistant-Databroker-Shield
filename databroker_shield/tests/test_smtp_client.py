"""The SMTP transport: real smtplib against the loopback fake SMTP server.

The fake listens on a free port, so the settings name the TLS mode directly;
``test_settings`` proves that port 465 means implicit TLS and every other port
STARTTLS.
"""

import base64
import contextlib
import dataclasses
import email
import email.policy
import gc
import io
import shutil
import smtplib
import ssl
import tempfile
import traceback
import types
import unittest
from email.message import EmailMessage
from pathlib import Path
from unittest import mock

from databroker_shield import smtp_client
from databroker_shield.settings import Secret, SmtpSecurity, SmtpSettings
from databroker_shield.smtp_client import (
    ConnectFailed,
    LoggedIn,
    LoginRefused,
    Quota,
    RateLimited,
    Refused,
    Sent,
    Spam,
    TlsFailed,
    Transient,
    UnexpectedError,
    Unknown,
    log_in,
    send,
)
from tests.smtp_fake import REPLY_SENTINEL, FakeSmtpServer, Script, Step, Tls
from tests.smtp_fake import throwaway_certificate

# Invented values only: no real mailbox or password belongs in the repository.
SENTINEL = "sentinel-Smtp-Pw-0b7e-not-real"
MAILBOX = "shield@mail.example.org"
BROKER = "privacy@broker.example.org"
CREDENTIALS = base64.b64encode(f"\0{MAILBOX}\0{SENTINEL}".encode())
SECRET_FORMS = (SENTINEL, CREDENTIALS.decode(), base64.b64encode(SENTINEL.encode()).decode())
"""The password and the forms AUTH PLAIN sends it in."""
ENVELOPE = ["EHLO", "AUTH", "MAIL", "RCPT", "DATA", "QUIT"]
BODY = "Grüße.\n.A line with a leading dot.\nRegards\n"


def _message() -> EmailMessage:
    message = EmailMessage()
    message["From"] = MAILBOX
    message["To"] = BROKER
    message["Subject"] = "Data protection request [DBS-TESTREF000]"
    # A leading dot and UTF-8 text prove the content arrives unchanged.
    message.set_content(BODY)
    return message


def _wire(message: EmailMessage) -> bytes:
    """The message as it travels: CRLF line ends and 7-bit, so no server needs 8BITMIME."""
    return message.as_bytes(policy=message.policy.clone(linesep="\r\n", cte_type="7bit"))


def _lingering() -> list[object]:
    """smtplib connections and frames of the SMTP code still alive after a collection."""
    gc.collect()
    files = {smtplib.__file__, smtp_client.__file__}
    return [
        item
        for item in gc.get_objects()
        if isinstance(item, smtplib.SMTP)
        or (isinstance(item, types.FrameType) and item.f_code.co_filename in files)
    ]


@unittest.skipUnless(shutil.which("openssl"), "needs openssl for a throwaway certificate")
class SmtpTestCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.certificate = throwaway_certificate(Path(folder.name))
        self.out = io.StringIO()

    def serve(self, tls: Tls = Tls.IMPLICIT, **script) -> FakeSmtpServer:
        server = FakeSmtpServer(
            tls,
            user=MAILBOX,
            password=SENTINEL,
            certificate=self.certificate,
            script=Script(**script),
        ).start()
        self.addCleanup(server.stop)
        return server

    def settings(self, port: int, security: SmtpSecurity = SmtpSecurity.IMPLICIT_TLS):
        return SmtpSettings(
            host="127.0.0.1",
            port=port,
            security=security,
            user=MAILBOX,
            password=Secret(SENTINEL),
            address=MAILBOX,
            daily_limit=100,
        )

    def trusting(self) -> ssl.SSLContext:
        return self.certificate.trusting_context()

    def send(self, settings: SmtpSettings, *, recipient: str = BROKER, tls=None):
        with contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.out):
            return send(settings, _message(), recipient=recipient, tls=tls or self.trusting)

    def log_in(self, settings: SmtpSettings, *, tls=None):
        with contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.out):
            return log_in(settings, tls=tls or self.trusting)

    def assert_clean(self, *texts: str) -> None:
        for text in (*texts, self.out.getvalue()):
            for secret in (*SECRET_FORMS, REPLY_SENTINEL):
                self.assertNotIn(secret, text)

    def assert_login_seen(self, server: FakeSmtpServer) -> None:
        """The proof is not vacuous: the password did travel in the login exchange."""
        self.assertIn(b"AUTH PLAIN " + CREDENTIALS, server.log)


class SentinelTest(SmtpTestCase):
    """No outcome, error, output or live object holds the password or the server's text."""

    def test_every_outcome_hides_the_password_and_the_server_text(self) -> None:
        cases = [
            ("sent", {}, Sent()),
            ("unknown", {"drop": Step.CONTENT}, Unknown()),
            ("refused", {"replies": {Step.RCPT: "550 5.1.1"}}, Refused(code=550)),
            ("transient", {"replies": {Step.MAIL: "451 4.3.0"}}, Transient(code=451)),
            ("quota", {"replies": {Step.CONTENT: "550 5.4.5"}}, Quota()),
            ("rate limited", {"replies": {Step.MAIL: "421 4.7.0"}}, RateLimited()),
            ("spam", {"replies": {Step.CONTENT: "550 5.7.1"}}, Spam(code=550)),
            ("login refused", {"replies": {Step.AUTH: "535 5.7.8"}}, LoginRefused()),
            ("connect failed", {"drop": Step.RCPT}, ConnectFailed()),
        ]
        for label, script, expected in cases:
            with self.subTest(label):
                server = self.serve(**script)

                outcome = self.send(self.settings(server.port))

                self.assertEqual(outcome, expected)
                self.assert_login_seen(server)
                self.assert_clean(repr(outcome), str(outcome))
                self.assertEqual(_lingering(), [])

    def test_a_tls_failure_hides_the_password(self) -> None:
        server = self.serve()

        outcome = self.send(self.settings(server.port), tls=ssl.create_default_context)

        self.assertEqual(outcome, TlsFailed())
        self.assert_clean(repr(outcome), str(outcome))
        self.assertEqual(_lingering(), [])

    def test_an_unexpected_error_after_login_names_its_class_only(self) -> None:
        server = self.serve()
        # smtplib refuses a line break in a command with a ValueError that quotes the line.
        recipient = f"{BROKER}\r\nRCPT TO:<{REPLY_SENTINEL}>"

        with self.assertRaises(UnexpectedError) as caught:
            self.send(self.settings(server.port), recipient=recipient)

        error = caught.exception
        self.assertEqual(error.name, "ValueError")
        self.assertEqual(str(error), "unexpected ValueError")
        self.assertIsNone(error.__cause__)
        self.assertIsNone(error.__context__)
        self.assert_login_seen(server)
        self.assert_clean(repr(error), "".join(traceback.format_exception(error)))
        for frame, _ in traceback.walk_tb(error.__traceback__):
            for value in frame.f_locals.values():
                self.assertNotIsInstance(value, smtplib.SMTP)
                self.assertNotIsInstance(value, BaseException)
                self.assert_clean(value if isinstance(value, str) else "")
        del error, caught
        self.assertEqual(_lingering(), [])

    def test_an_unexpected_error_before_connecting_names_its_class_only(self) -> None:
        def explode() -> ssl.SSLContext:
            raise RuntimeError(f"no context for {SENTINEL}")

        with self.assertRaises(UnexpectedError) as caught:
            self.send(self.settings(1), tls=explode)

        error = caught.exception
        self.assertEqual(error.name, "RuntimeError")
        self.assertIsNone(error.__context__)
        self.assert_clean(repr(error), "".join(traceback.format_exception(error)))

    def test_a_login_check_hides_the_password(self) -> None:
        for label, script, expected in [
            ("logged in", {}, LoggedIn()),
            ("refused", {"replies": {Step.AUTH: "535 5.7.8"}}, LoginRefused()),
        ]:
            with self.subTest(label):
                server = self.serve(**script)

                outcome = self.log_in(self.settings(server.port))

                self.assertEqual(outcome, expected)
                self.assert_login_seen(server)
                self.assert_clean(repr(outcome), str(outcome))
                self.assertEqual(_lingering(), [])


class DeliveryTest(SmtpTestCase):
    def test_implicit_tls_sends_one_message_that_the_server_stores_unchanged(self) -> None:
        server = self.serve(Tls.IMPLICIT)

        outcome = self.send(self.settings(server.port))

        self.assertEqual(outcome, Sent())
        self.assertEqual(server.messages, [_wire(_message())])
        (stored,) = server.messages
        self.assertTrue(stored.isascii())
        parsed = email.message_from_bytes(stored, policy=email.policy.default)
        self.assertEqual(parsed.get_content(), BODY)
        self.assertEqual(server.commands(), ENVELOPE)
        # smtplib sends its command words in lower case.
        self.assertIn(f"mail from:<{MAILBOX}>".encode(), server.log)
        self.assertIn(f"rcpt to:<{BROKER}>".encode(), server.log)

    def test_starttls_sends_after_the_upgrade(self) -> None:
        server = self.serve(Tls.STARTTLS)

        outcome = self.send(self.settings(server.port, SmtpSecurity.STARTTLS))

        self.assertEqual(outcome, Sent())
        self.assertEqual(server.messages, [_wire(_message())])
        self.assertEqual(server.commands(), ["EHLO", "STARTTLS", *ENVELOPE])

    def test_ehlo_names_localhost_never_the_machine(self) -> None:
        for tls, security, hellos in [
            (Tls.IMPLICIT, SmtpSecurity.IMPLICIT_TLS, 1),
            (Tls.STARTTLS, SmtpSecurity.STARTTLS, 2),
        ]:
            with self.subTest(tls):
                server = self.serve(tls)

                self.send(self.settings(server.port, security))

                ehlo = [line for line in server.log if line.lower().startswith(b"ehlo")]
                self.assertEqual(ehlo, [b"ehlo localhost"] * hellos)

    def test_a_server_without_starttls_fails_before_any_login(self) -> None:
        server = self.serve(Tls.NONE)

        outcome = self.send(self.settings(server.port, SmtpSecurity.STARTTLS))

        self.assertEqual(outcome, TlsFailed())
        self.assertEqual(server.commands(), ["EHLO"])

    def test_a_certificate_from_an_unknown_ca_fails_before_any_login(self) -> None:
        """The default context trusts only the system's CAs and checks the host."""
        for tls, security in [
            (Tls.IMPLICIT, SmtpSecurity.IMPLICIT_TLS),
            (Tls.STARTTLS, SmtpSecurity.STARTTLS),
        ]:
            with self.subTest(tls):
                server = self.serve(tls)
                settings = self.settings(server.port, security)

                sent = send(settings, _message(), recipient=BROKER)
                logged_in = log_in(settings)

                self.assertEqual((sent, logged_in), (TlsFailed(), TlsFailed()))
                self.assertNotIn("AUTH", server.commands())
                self.assertEqual(server.messages, [])

    def test_a_refused_starttls_is_a_tls_failure(self) -> None:
        server = self.serve(Tls.STARTTLS, replies={Step.STARTTLS: "454 4.7.0"})

        outcome = self.send(self.settings(server.port, SmtpSecurity.STARTTLS))

        self.assertEqual(outcome, TlsFailed())
        self.assertNotIn("AUTH", server.commands())

    def test_the_production_connection_has_a_fixed_timeout_and_name(self) -> None:
        cases = [
            ("SMTP_SSL", Tls.IMPLICIT, SmtpSecurity.IMPLICIT_TLS),
            ("SMTP", Tls.STARTTLS, SmtpSecurity.STARTTLS),
        ]
        for name, tls, security in cases:
            with self.subTest(name):
                server = self.serve(tls)
                with mock.patch.object(smtplib, name, wraps=getattr(smtplib, name)) as made:
                    self.send(self.settings(server.port, security))

                kwargs = made.call_args.kwargs
                self.assertEqual(kwargs["timeout"], 30)
                self.assertEqual(kwargs["local_hostname"], "localhost")


class OutcomeTest(SmtpTestCase):
    def assert_outcome(self, expected, *, stored: int = 0, **script) -> FakeSmtpServer:
        server = self.serve(**script)

        outcome = self.send(self.settings(server.port))

        self.assertEqual(outcome, expected)
        self.assertEqual(len(server.messages), stored)
        return server

    def test_quota_rate_and_spam_answers_pause_kinds(self) -> None:
        cases = [
            ("quota", {Step.CONTENT: "550 5.4.5"}, Quota()),
            ("rate 421 4.7.0", {Step.MAIL: "421 4.7.0"}, RateLimited()),
            ("rate 454", {Step.RCPT: "454 4.7.0"}, RateLimited()),
            ("spam at the sender", {Step.MAIL: "550 5.7.1"}, Spam()),
            ("spam at the recipient", {Step.RCPT: "550 5.7.1"}, Spam(code=550)),
            ("spam after the content", {Step.CONTENT: "554 5.7.1"}, Spam(code=554)),
        ]
        for label, replies, expected in cases:
            with self.subTest(label):
                self.assert_outcome(expected, replies=replies)

    def test_a_login_refusal_wins_over_its_enhanced_code(self) -> None:
        for reply in ("535 5.7.8", "535 5.7.1", "534 5.7.9"):
            with self.subTest(reply):
                server = self.assert_outcome(LoginRefused(), replies={Step.AUTH: reply})
                self.assertNotIn("MAIL", server.commands())

    def test_a_wrong_password_costs_one_login_attempt_whatever_the_server_offers(self) -> None:
        """Gmail offers LOGIN and PLAIN; smtplib's login() would try both."""
        for offered in ("PLAIN", "LOGIN PLAIN", "PLAIN LOGIN", "LOGIN", "CRAM-MD5 PLAIN LOGIN"):
            with self.subTest(offered):
                server = self.serve(mechanisms=offered)

                settings = dataclasses.replace(
                    self.settings(server.port), password=Secret("Wrong-Pw-0815")
                )

                outcome = self.send(settings)

                self.assertEqual(outcome, LoginRefused())
                self.assertEqual(server.commands().count("AUTH"), 1)

    def test_a_server_without_auth_refuses_the_login(self) -> None:
        self.assert_outcome(LoginRefused(), auth=False)

    def test_the_right_password_logs_in_with_plain_or_login_whatever_else_is_offered(
        self,
    ) -> None:
        """A server may offer CRAM-MD5 and refuse it; the session is TLS, so PLAIN serves."""
        for offered, used in (("CRAM-MD5 PLAIN", "PLAIN"), ("LOGIN", "LOGIN")):
            with self.subTest(offered):
                server = self.assert_outcome(Sent(), stored=1, mechanisms=offered)

                [auth] = [line for line in server.log if line.upper().startswith(b"AUTH")]
                self.assertTrue(auth.startswith(b"AUTH " + used.encode() + b" "), auth)

    def test_no_login_in_common_refuses_the_login_without_trying_one(self) -> None:
        server = self.assert_outcome(LoginRefused(), mechanisms="CRAM-MD5 XOAUTH2")

        self.assertNotIn("AUTH", server.commands())
        self.assertNotIn("MAIL", server.commands())

    def test_refusals_and_transient_answers_keep_only_the_code(self) -> None:
        cases = [
            ("unknown recipient", {Step.RCPT: "550 5.1.1"}, Refused(code=550)),
            ("busy sender", {Step.MAIL: "451 4.3.0"}, Transient(code=451)),
            ("refused data command", {Step.DATA: "554 5.3.0"}, Refused(code=554)),
            ("421 without 4.7", {Step.RCPT: "421 4.3.2"}, Transient(code=421)),
            ("refused content", {Step.CONTENT: "552 5.3.4"}, Refused(code=552)),
            # smtplib answers a line over 8192 bytes itself with 500 and a text, not bytes.
            ("overlong answer", {Step.RCPT: "250 " + "x" * 9000}, Refused(code=500)),
        ]
        for label, replies, expected in cases:
            with self.subTest(label):
                self.assert_outcome(expected, replies=replies)

    def test_a_5xx_before_rcpt_refuses_no_letter_and_is_transient(self) -> None:
        """Refused marks the letter itself; an answer before RCPT is about the session."""
        cases = [
            ("refused hello", {Step.EHLO: "550 5.5.0"}, Transient(code=550)),
            ("login needs more", {Step.AUTH: "530 5.7.0"}, Transient(code=530)),
            ("refused sender", {Step.MAIL: "553 5.1.8"}, Transient(code=553)),
        ]
        for label, replies, expected in cases:
            with self.subTest(label):
                self.assert_outcome(expected, replies=replies)

    def test_a_garbled_answer_counts_as_a_lost_connection(self) -> None:
        cases = [
            ("before data", {Step.RCPT: "299"}, ConnectFailed()),
            ("to starttls", {Step.STARTTLS: "299"}, TlsFailed()),
            ("after the content", {Step.CONTENT: "251"}, Unknown()),
            ("unreadable after the content", {Step.CONTENT: "ok then"}, Unknown()),
        ]
        for label, replies, expected in cases:
            with self.subTest(label):
                server = self.serve(Tls.STARTTLS, replies=replies)

                outcome = self.send(self.settings(server.port, SmtpSecurity.STARTTLS))

                self.assertEqual(outcome, expected)

    def test_a_drop_before_data_never_counts_as_handed_over(self) -> None:
        for step in (Step.EHLO, Step.AUTH, Step.MAIL, Step.RCPT):
            with self.subTest(step):
                self.assert_outcome(ConnectFailed(), drop=step)

    def test_a_drop_after_data_started_is_unknown(self) -> None:
        for step in (Step.DATA, Step.CONTENT):
            with self.subTest(step):
                self.assert_outcome(Unknown(), drop=step)

    def test_a_lost_quit_after_the_server_took_the_mail_is_still_sent(self) -> None:
        self.assert_outcome(Sent(), stored=1, drop=Step.QUIT)

    def test_a_server_nobody_listens_on_could_not_be_reached(self) -> None:
        server = self.serve()
        port = server.port
        server.stop()

        self.assertEqual(self.send(self.settings(port)), ConnectFailed())


class LoginCheckTest(SmtpTestCase):
    def test_the_login_check_sends_no_mail(self) -> None:
        server = self.serve(Tls.STARTTLS)

        outcome = self.log_in(self.settings(server.port, SmtpSecurity.STARTTLS))

        self.assertEqual(outcome, LoggedIn())
        self.assertEqual(server.commands(), ["EHLO", "STARTTLS", "EHLO", "AUTH", "QUIT"])
        self.assertEqual(server.messages, [])


if __name__ == "__main__":
    unittest.main()
