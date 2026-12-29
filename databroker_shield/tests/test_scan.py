"""End-to-end tests of the read-only scan: real imaplib against a loopback fake server."""

import base64
import contextlib
import dataclasses
import gc
import hashlib
import imaplib
import shutil
import socket
import sqlite3
import ssl
import subprocess
import tempfile
import unittest
import weakref
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from databroker_shield import (
    approval,
    ha_store,
    imap_client,
    imap_wire,
    people,
    requests,
    scan,
    store,
)
from databroker_shield.evidence import Outcome
from databroker_shield.ha_state import WORK_MAILBOX, Notices
from databroker_shield.imap_client import MailboxError
from databroker_shield.imap_wire import choose_folders
from databroker_shield.matching import FolderRole, Strength
from databroker_shield.replies import Dsn
from databroker_shield.settings import MailboxSettings, Secret
from tests.imap_fake import (
    BODY_SENTINEL,
    BROKER_MAIL,
    SUBJECT_SENTINEL,
    Behaviour,
    FakeFolder,
    FakeImapServer,
    FakeMail,
    mail,
    plain_imap,
    raw_mail,
)

FIXTURES = Path(__file__).parent / "fixtures" / "upstream"
NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
# Invented values only: no real mailbox or password belongs in the repository.
SENTINEL = "Sentinel-Pw-7f3a!"
MAILBOX = "shield@mail.example.org"
ALLOWED = {
    b"CAPABILITY",
    b"LOGIN",
    b"LIST",
    b"EXAMINE",
    b"UID SEARCH",
    b"UID FETCH",
    b"LOGOUT",
}
MAIN = FolderRole.MAIN
JUNK = FolderRole.JUNK


def _gmail(all_mail: list[FakeMail], spam: list[FakeMail]) -> list[FakeFolder]:
    return [
        FakeFolder("INBOX", "\\HasNoChildren", []),
        FakeFolder('"[Gmail]/All Mail"', "\\All \\HasNoChildren", all_mail),
        FakeFolder('"[Gmail]/Spam"', "\\HasNoChildren \\Junk", spam),
        FakeFolder('"[Gmail]/Sent Mail"', "\\HasNoChildren \\Sent", [mail(90)]),
    ]


def _never_called(*args):
    raise AssertionError("must not be called")


class ScanTestCase(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        self.db = self.tmp / "test.sqlite3"
        self.conn = store.connect(self.db)
        self.addCleanup(self.conn.close)

    def sync(self, folder: Path, *, conn=None) -> None:
        store.sync_upstream(
            conn or self.conn,
            brokers_body=(folder / "brokers.json").read_bytes(),
            more_body=(folder / "more_brokers.json").read_bytes(),
            laws_body=(folder / "laws.py").read_bytes(),
            source=f"dir:{folder}",
            commit_sha=None,
            now=NOW,
        )

    def serve(self, folders: list[FakeFolder], **behaviour) -> FakeImapServer:
        server = FakeImapServer(folders, Behaviour(**behaviour)).start()
        self.addCleanup(server.stop)
        return server

    def scan(self, server: FakeImapServer, *, conn=None) -> scan.ScanResult:
        settings = MailboxSettings(
            host="127.0.0.1",
            port=server.port,
            user=MAILBOX,
            password=Secret(SENTINEL),
            address=MAILBOX,
        )
        return scan.run(conn or self.conn, lambda: settings, factory=plain_imap)

    def stored(self, conn=None) -> list[tuple]:
        return (
            (conn or self.conn).execute("SELECT * FROM evidence ORDER BY 1, 2, 3, 4, 5").fetchall()
        )

    def summary(self, result: scan.ScanResult) -> list[tuple]:
        return [
            (
                row.graded.evidence.broker_key,
                row.graded.evidence.role,
                row.graded.strength,
                row.outcome,
            )
            for row in result.rows
        ]


class FixtureScanTest(ScanTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.sync(FIXTURES / "new")

    def test_broker_mail_in_all_mail_is_strong_and_in_spam_weak(self) -> None:
        """Covers AE1."""
        server = self.serve(
            _gmail(
                [mail(5), mail(6, sender='"Friend" <friend@unrelated.example>')],
                [mail(7, day=2)],
            )
        )

        result = self.scan(server)

        self.assertEqual(
            self.summary(result),
            [
                ("ca-1461", MAIN, Strength.STRONG, Outcome.NEW),
                ("ca-1461", JUNK, Strength.WEAK, Outcome.NEW),
            ],
        )
        self.assertEqual(
            result.counts,
            {
                MAIN: scan.RoleCounts(read=2, matched=1, skipped=0),
                JUNK: scan.RoleCounts(read=1, matched=1, skipped=0),
            },
        )
        self.assertEqual(len(self.stored()), 2)
        self.assertLessEqual(set(server.commands()), ALLOWED)
        examined = [line.split(b" ", 2)[2] for line in server.log if b" EXAMINE " in line]
        self.assertEqual(examined, [b'"[Gmail]/All Mail"', b'"[Gmail]/Spam"'])
        fetches = [line for line in server.log if b" UID FETCH " in line]
        self.assertTrue(fetches)
        for line in fetches:
            self.assertTrue(line.endswith(b" (UID INTERNALDATE BODY.PEEK[HEADER.FIELDS (FROM)])"))

    def test_second_scan_changes_nothing_and_newer_mail_widens(self) -> None:
        """Covers AE2."""
        all_mail = [mail(5), mail(6, sender="friend@unrelated.example")]
        server = self.serve(_gmail(all_mail, [mail(7, day=2)]))
        self.scan(server)
        before = self.stored()

        again = self.scan(server)

        self.assertEqual(again.rows, ())
        self.assertEqual(again.counts[MAIN], scan.RoleCounts(read=2, matched=1, skipped=0))
        self.assertEqual(self.stored(), before)

        all_mail.append(mail(8, day=9))
        widened = self.scan(server)

        self.assertEqual(
            self.summary(widened), [("ca-1461", MAIN, Strength.STRONG, Outcome.WIDENED)]
        )
        self.assertEqual(
            widened.rows[0].graded.evidence.last_received, datetime(2026, 12, 9, 8, 0, tzinfo=UTC)
        )

    def test_renumbered_uids_under_a_new_uidvalidity_give_the_same_rows(self) -> None:
        server = self.serve(_gmail([mail(5), mail(6, day=3)], [mail(7)]))
        self.scan(server)
        before = self.stored()
        server.renumber(1000)

        result = self.scan(server)

        self.assertEqual(result.rows, ())
        self.assertEqual(self.stored(), before)

    def test_disconnect_in_the_second_batch_keeps_the_first_and_a_rerun_completes(self) -> None:
        mails = [FakeMail(uid=1, internaldate="bad date", sender=BROKER_MAIL)]
        mails += [mail(uid) for uid in range(2, 501)]
        mails += [mail(uid, sender="x@docs.google.com", day=2) for uid in range(501, 600)]
        mails.append(mail(600, day=5))
        dropping = self.serve(_gmail(mails, []), drop_on_fetch=2)

        with self.assertRaises(MailboxError) as caught:
            self.scan(dropping)

        self.assertEqual(str(caught.exception), "connection to the mail server was lost")
        self.assertEqual([row[1] for row in self.stored()], ["ca-1461"])
        healthy = self.serve(_gmail(mails, []))
        self.scan(healthy)
        self.assertEqual(healthy.fetches, 2)
        with closing(store.connect(self.tmp / "fresh.sqlite3")) as fresh:
            self.sync(FIXTURES / "new", conn=fresh)
            uninterrupted = self.scan(healthy, conn=fresh)
            self.assertEqual(self.stored(), self.stored(fresh))
        self.assertEqual([row[1] for row in self.stored()], ["ca-1276", "ca-1461"])
        self.assertEqual(
            uninterrupted.counts[MAIN], scan.RoleCounts(read=600, matched=599, skipped=1)
        )
        # ca-1461 is new in the first batch and widened in the second: still reported new.
        self.assertEqual(
            self.summary(uninterrupted),
            [
                ("ca-1461", MAIN, Strength.STRONG, Outcome.NEW),
                ("ca-1276", MAIN, Strength.WEAK, Outcome.NEW),
            ],
        )
        self.assertEqual(
            uninterrupted.rows[0].graded.evidence.last_received,
            datetime(2026, 12, 5, 8, 0, tzinfo=UTC),
        )

    def test_unchanged_row_does_not_hide_a_new_row_after_it(self) -> None:
        all_mail = [mail(1)]
        server = self.serve(_gmail(all_mail, []))
        self.scan(server)
        all_mail.append(mail(2, sender="offers@bestpickreports.com"))

        result = self.scan(server)

        self.assertEqual(self.summary(result), [("ca-1490", MAIN, Strength.STRONG, Outcome.NEW)])

    def test_unreadable_mails_are_skipped_and_the_rest_of_the_batch_is_stored(self) -> None:
        all_mail = [
            FakeMail(uid=1, internaldate="31-Feb-2026 09:00:00 +0100", sender=BROKER_MAIL),
            mail(2, sender="undisclosed-recipients:;"),
            mail(3, sender="news@ü.xn--zz"),
            FakeMail(uid=4, internaldate="01-Jan-0001 00:30:00 +0100", sender=BROKER_MAIL),
            mail(5),
        ]
        server = self.serve(_gmail(all_mail, []), unsolicited=True, uid_after_literal=True)

        result = self.scan(server)

        self.assertEqual(result.counts[MAIN], scan.RoleCounts(read=5, matched=1, skipped=4))
        self.assertEqual(self.summary(result), [("ca-1461", MAIN, Strength.STRONG, Outcome.NEW)])

    def test_server_without_special_use_flags_is_scanned_through_inbox_only(self) -> None:
        server = self.serve(
            [
                FakeFolder("Archive", "\\HasNoChildren", [mail(1)]),
                FakeFolder("INBOX", "\\HasNoChildren", [mail(2)]),
            ]
        )

        result = self.scan(server)

        self.assertEqual(list(result.counts), [MAIN])
        self.assertEqual(
            [line.split(b" ", 2)[2] for line in server.log if b" EXAMINE " in line], [b"INBOX"]
        )

    def test_folder_names_with_spaces_or_as_literal_are_examined_as_listed(self) -> None:
        server = self.serve(
            [
                FakeFolder('"Alle Nachrichten"', "\\All", [mail(1)]),
                FakeFolder('Unerwünscht "Spam"', "\\Junk", [mail(2)], literal_name=True),
            ]
        )

        result = self.scan(server)

        self.assertEqual(list(result.counts), [MAIN, JUNK])
        examined = [line.split(b" ", 2)[2] for line in server.log if b" EXAMINE " in line]
        self.assertEqual(
            examined, [b'"Alle Nachrichten"', 'Unerwünscht \\"Spam\\"'.join('""').encode()]
        )

    def test_empty_folder_sends_no_fetch(self) -> None:
        server = self.serve(_gmail([], []))

        result = self.scan(server)

        self.assertEqual(result.counts[MAIN], scan.RoleCounts(read=0, matched=0, skipped=0))
        self.assertNotIn(b"UID FETCH", server.commands())

    def test_refused_login_is_a_mailbox_error_without_chain(self) -> None:
        server = self.serve(_gmail([mail(1)], []), refuse_login=True)

        with self.assertRaises(MailboxError) as caught:
            self.scan(server)

        self.assertEqual(str(caught.exception), "login refused by the mail server")
        self.assertIsNone(caught.exception.__cause__)
        self.assertTrue(caught.exception.__suppress_context__)
        self.assertNotIn(b"LOGOUT", server.commands())

    def test_refused_examine_is_an_unexpected_answer(self) -> None:
        server = self.serve(_gmail([mail(1)], []), refuse_examine=True)

        with self.assertRaises(MailboxError) as caught:
            self.scan(server)

        self.assertEqual(str(caught.exception), "the mail server sent an unexpected answer")

    def test_closed_port_cannot_connect(self) -> None:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        settings = MailboxSettings(
            host="127.0.0.1", port=port, user=MAILBOX, password=Secret(SENTINEL), address=MAILBOX
        )

        with self.assertRaises(MailboxError) as caught:
            scan.run(self.conn, lambda: settings, factory=plain_imap)

        self.assertEqual(str(caught.exception), "could not connect to the mail server")

    def test_user_imaplib_cannot_encode_is_an_unexpected_answer(self) -> None:
        """Settings refuse such a user; this pins the adapter's backstop."""
        server = self.serve(_gmail([mail(1)], []))
        settings = MailboxSettings(
            host="127.0.0.1",
            port=server.port,
            user="jürgen",
            password=Secret(SENTINEL),
            address=MAILBOX,
        )

        with self.assertRaises(MailboxError) as caught:
            scan.run(self.conn, lambda: settings, factory=plain_imap)

        self.assertEqual(str(caught.exception), "the mail server sent an unexpected answer")

    def test_certificate_failure_is_a_tls_error(self) -> None:
        def failing(host, port):
            raise ssl.SSLCertVerificationError("certificate verify failed")

        settings = MailboxSettings(
            host="127.0.0.1", port=1, user=MAILBOX, password=Secret(SENTINEL), address=MAILBOX
        )

        with self.assertRaises(MailboxError) as caught:
            scan.run(self.conn, lambda: settings, factory=failing)

        self.assertEqual(str(caught.exception), "TLS check of the mail server failed")


def _at(uid: int, internaldate: str, sender: str = BROKER_MAIL) -> FakeMail:
    return FakeMail(uid=uid, internaldate=internaldate, sender=sender)


class ReplyScanTest(ScanTestCase):
    """Covers R19: a broker's mail at or after the first letter to it is a reply, not evidence.

    Such a mail is no longer counted as skipped: it is a reply candidate (``ReplyLedgerTest``).
    """

    def setUp(self) -> None:
        super().setUp()
        self.sync(FIXTURES / "new")

    def contact(self, broker_key: str, first_sent_at: datetime) -> None:
        with store.transaction(self.conn):
            self.conn.execute(
                "INSERT INTO contacted_broker (broker_key, first_sent_at) VALUES (?, ?)",
                (broker_key, store.utc_iso(first_sent_at)),
            )

    def test_mail_before_the_first_letter_is_evidence_and_after_it_a_reply(self) -> None:
        """Covers AE7."""
        self.contact("ca-1461", datetime(2026, 12, 1, 10, 0, tzinfo=UTC))
        server = self.serve(
            _gmail(
                [
                    _at(1, "01-Dec-2026 10:00:00 +0100"),
                    _at(2, "01-Dec-2026 12:00:00 +0100"),
                ],
                [],
            )
        )

        result = self.scan(server)

        self.assertEqual(self.summary(result), [("ca-1461", MAIN, Strength.STRONG, Outcome.NEW)])
        row = result.rows[0].graded.evidence
        self.assertEqual(row.last_received, datetime(2026, 12, 1, 9, 0, tzinfo=UTC))
        self.assertEqual(self.stored()[0][-1], "2026-12-01T09:00:00+00:00")
        self.assertEqual(result.counts[MAIN], scan.RoleCounts(read=2, matched=1, skipped=0))

    def test_arrival_is_compared_as_a_point_in_time_and_the_letter_time_is_a_reply(self) -> None:
        self.contact("ca-1461", datetime(2026, 12, 1, 10, 0, tzinfo=UTC))
        server = self.serve(
            _gmail(
                [
                    # 09:59:59 UTC, although the wall clock reads later than the letter.
                    _at(1, "01-Dec-2026 10:59:59 +0100"),
                    # Exactly the letter's time.
                    _at(2, "01-Dec-2026 11:00:00 +0100"),
                ],
                [_at(3, "01-Dec-2026 11:00:00 +0100")],
            )
        )

        result = self.scan(server)

        self.assertEqual(self.summary(result), [("ca-1461", MAIN, Strength.STRONG, Outcome.NEW)])
        self.assertEqual(
            result.rows[0].graded.evidence.last_received,
            datetime(2026, 12, 1, 9, 59, 59, tzinfo=UTC),
        )
        self.assertEqual(
            result.counts,
            {
                MAIN: scan.RoleCounts(read=2, matched=1, skipped=0),
                JUNK: scan.RoleCounts(read=1, matched=0, skipped=0),
            },
        )

    def test_mail_from_a_broker_never_written_to_is_evidence_as_before(self) -> None:
        self.contact("ca-1461", datetime(2026, 12, 1, 10, 0, tzinfo=UTC))
        server = self.serve(
            _gmail([mail(1, day=5), mail(2, sender="offers@bestpickreports.com", day=5)], [])
        )

        result = self.scan(server)

        self.assertEqual(self.summary(result), [("ca-1490", MAIN, Strength.STRONG, Outcome.NEW)])
        self.assertEqual([row[1] for row in self.stored()], ["ca-1490"])
        self.assertEqual(result.counts[MAIN], scan.RoleCounts(read=2, matched=1, skipped=0))

    def test_reply_does_not_widen_evidence_from_an_earlier_scan(self) -> None:
        all_mail = [mail(1)]
        server = self.serve(_gmail(all_mail, []))
        self.scan(server)
        before = self.stored()
        self.contact("ca-1461", datetime(2026, 12, 2, 10, 0, tzinfo=UTC))
        all_mail.append(mail(2, day=9))

        result = self.scan(server)

        self.assertEqual(result.rows, ())
        self.assertEqual(self.stored(), before)
        self.assertEqual(result.counts[MAIN], scan.RoleCounts(read=2, matched=1, skipped=0))

    def test_deleting_the_person_keeps_the_broker_a_replier(self) -> None:
        """Covers AE7: the ledger outlives the person and the letter."""
        person_id = people.add_person(self.conn, "Erika Example", now=NOW)
        with store.transaction(self.conn):
            self.conn.execute(
                "INSERT INTO letter (person_id, broker_key, recipient, sender, laws, reference,"
                " message_id, state, created_at, sent_at)"
                " VALUES (?, 'ca-1461', 'privacy@broker.example.org', ?, 'gdpr', 'DBS-TEST-1',"
                " '<test-1@mail.example.org>', 'sent', ?, ?)",
                (person_id, MAILBOX, "2026-12-01T10:00:00+00:00", "2026-12-01T10:00:00+00:00"),
            )
        self.contact("ca-1461", datetime(2026, 12, 1, 10, 0, tzinfo=UTC))
        people.delete_person(self.conn, person_id)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM letter").fetchone(), (0,))
        server = self.serve(_gmail([mail(1, day=9)], []))

        result = self.scan(server)

        self.assertEqual(result.rows, ())
        self.assertEqual(self.stored(), [])
        self.assertEqual(result.counts[MAIN], scan.RoleCounts(read=1, matched=0, skipped=0))

    def test_reply_raises_no_work_mailbox_count_and_no_notice(self) -> None:
        self.contact("ca-1461", datetime(2026, 12, 1, 10, 0, tzinfo=UTC))
        server = self.serve(
            _gmail([mail(1, day=9), mail(2, sender="offers@bestpickreports.com", day=9)], [])
        )

        self.scan(server)

        snapshot = ha_store.read_snapshot(
            self.conn,
            mailbox_address=MAILBOX,
            last_cycle=None,
            now=NOW,
            sending_configured=False,
            login_refused=False,
        )
        self.assertEqual(snapshot.work_mailbox_brokers, 1)
        self.assertEqual(
            ha_store.pending_notices(self.conn, mailbox_address=MAILBOX),
            (Notices(scope=WORK_MAILBOX, broker_keys=("ca-1490",)),),
        )


def _throwaway_certificate(folder: Path) -> tuple[Path, Path]:
    """A self-signed certificate for 127.0.0.1, made per test and never committed."""
    cert, key = folder / "cert.pem", folder / "key.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:P-256",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=fake imap",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
    )
    return cert, key


@unittest.skipUnless(shutil.which("openssl"), "needs openssl for a throwaway certificate")
class TlsScanTest(ScanTestCase):
    def test_scan_over_tls_checks_the_certificate_and_the_host(self) -> None:
        self.sync(FIXTURES / "new")
        cert, key = _throwaway_certificate(self.tmp)
        server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_context.load_cert_chain(cert, key)
        server = FakeImapServer(_gmail([mail(5)], []), ssl_context=server_context).start()
        self.addCleanup(server.stop)
        settings = MailboxSettings(
            host="127.0.0.1",
            port=server.port,
            user=MAILBOX,
            password=Secret(SENTINEL),
            address=MAILBOX,
        )
        trusted = ssl.create_default_context(cafile=cert)

        def factory(host: str, port: int) -> imaplib.IMAP4:
            return imaplib.IMAP4_SSL(host, port, ssl_context=trusted, timeout=2)

        result = scan.run(self.conn, lambda: settings, factory=factory)

        self.assertEqual(self.summary(result), [("ca-1461", MAIN, Strength.STRONG, Outcome.NEW)])
        # The production factory trusts only the system's CAs, so the same server fails.
        with self.assertRaises(MailboxError) as caught:
            scan.run(self.conn, lambda: settings, factory=imap_client.tls_connection)
        self.assertEqual(str(caught.exception), "TLS check of the mail server failed")


class SyncThenScanTest(ScanTestCase):
    def write_upstream(self, name: str, brokers: str) -> Path:
        folder = self.tmp / name
        folder.mkdir()
        (folder / "brokers.json").write_text(f'{{"brokers": {{{brokers}}}}}')
        (folder / "more_brokers.json").write_text('{"dead": {}, "found": {}, "left_out": {}}')
        shutil.copyfile(FIXTURES / "new" / "laws.py", folder / "laws.py")
        return folder

    def test_broker_added_by_a_sync_matches_mail_scanned_before(self) -> None:
        one = '"ca-1": {"name": "One", "website": "one.example"}'
        two = '"ca-2": {"name": "Two", "website": "https://www.two.example"}'
        server = self.serve(_gmail([mail(1, sender="news@mail.two.example")], []))
        self.sync(self.write_upstream("first", one))
        self.assertEqual(self.scan(server).rows, ())

        self.sync(self.write_upstream("second", f"{one}, {two}"))
        result = self.scan(server)

        self.assertEqual(self.summary(result), [("ca-2", MAIN, Strength.STRONG, Outcome.NEW)])
        self.assertEqual(result.rows[0].graded.name, "Two")

    def test_mail_matching_a_contacted_and_another_broker_is_evidence_for_the_other(
        self,
    ) -> None:
        one = '"ca-1": {"name": "One", "website": "shared.example"}'
        two = '"ca-2": {"name": "Two", "website": "shared.example"}'
        self.sync(self.write_upstream("both", f"{one}, {two}"))
        with store.transaction(self.conn):
            self.conn.execute(
                "INSERT INTO contacted_broker (broker_key, first_sent_at)"
                " VALUES ('ca-1', '2026-12-01T10:00:00+00:00')"
            )
        server = self.serve(_gmail([mail(1, sender="news@shared.example", day=9)], []))

        result = self.scan(server)

        self.assertEqual([row.graded.evidence.broker_key for row in result.rows], ["ca-2"])
        self.assertEqual(result.counts[MAIN], scan.RoleCounts(read=1, matched=1, skipped=0))

    def test_scan_without_synced_brokers_connects_to_nothing(self) -> None:
        with self.assertRaises(scan.NoBrokersError) as caught:
            scan.run(self.conn, _never_called, factory=_never_called)

        self.assertEqual(str(caught.exception), "no brokers known yet; run sync first")
        # The command line still reports it through its LookupError catch.
        self.assertIsInstance(caught.exception, LookupError)


OWN_ID = "<k5w2original@mail.example.org>"
FOLLOW_UP_ID = "<p3q7followup@mail.example.org>"
REFERENCE = "ABCDEFGHJK"
LETTER_SENT = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
DELETED = "Ihre Daten wurden gelöscht. "


def _raw(*lines: str, body: bytes = b"") -> bytes:
    return "\r\n".join(lines).encode() + b"\r\n\r\n" + body


def _report(returned_id: str, references: str = OWN_ID) -> bytes:
    """A delivery-status report on the mail ``returned_id``, as a mail system sends it."""
    return _raw(
        "From: Mail Delivery Subsystem <mailer-daemon@relay.example.org>",
        f"To: {MAILBOX}",
        "Subject: Delivery Status Notification (Failure)",
        "Message-ID: <report-1@relay.example.org>",
        'Content-Type: multipart/report; report-type=delivery-status; boundary="r1"',
        body=_raw(
            "--r1",
            'Content-Type: text/plain; charset="UTF-8"',
            "",
            "Your message was not delivered.",
            "--r1",
            "Content-Type: message/delivery-status",
            "",
            "Reporting-MTA: dns; relay.example.org",
            "",
            "Final-Recipient: rfc822; privacy@broker.example",
            "Action: failed",
            "Status: 5.1.1",
            "--r1",
            "Content-Type: text/rfc822-headers",
            "",
            f"From: {MAILBOX}",
            f"Message-ID: {returned_id}",
            f"References: {references}",
            "Subject: Reminder [DBS-ABCDEFGHJK]",
            "",
            "--r1--",
        ),
    )


def _candidate_folder() -> list[FakeMail]:
    text = DELETED.encode() * 2000
    encoded = base64.encodebytes(text).replace(b"\n", b"\r\n")
    return [
        raw_mail(
            11,
            _raw(
                "From: Privacy <privacy@broker.example>",
                f"In-Reply-To: {OWN_ID}",
                f"Subject: Re: {SUBJECT_SENTINEL}",
                'Content-Type: multipart/alternative; boundary="a1"',
                body=_raw(
                    "--a1",
                    'Content-Type: text/plain; charset="UTF-8"',
                    "Content-Transfer-Encoding: quoted-printable",
                    "",
                    "Ihre Daten wurden gel=C3=B6scht.",
                    "--a1",
                    'Content-Type: text/html; charset="UTF-8"',
                    "",
                    f"<p>{BODY_SENTINEL}</p>",
                    "--a1--",
                ),
            ),
            day=2,
        ),
        raw_mail(
            12,
            _raw(
                "From: Helpdesk <tickets@helpdesk.example>",
                f"Subject: Ticket 991: [DBS-{REFERENCE}]",
                body=b"We received your request.\r\n",
            ),
            day=3,
        ),
        raw_mail(13, _report(FOLLOW_UP_ID), day=4),
        # Backscatter: a report on a mail the app never sent.
        raw_mail(14, _report("<forged@mail.example.org>", "<other@mail.example.org>"), day=4),
        # Quotes the app's Message-ID in its text, but no mail system sent it.
        raw_mail(
            15,
            _raw("From: friend@unrelated.example", "Subject: fwd", body=OWN_ID.encode()),
            day=4,
        ),
        # Threads to the letter, but arrived before it.
        raw_mail(
            16, _raw("From: privacy@broker.example", f"In-Reply-To: {OWN_ID}"), day=20, month="Nov"
        ),
        raw_mail(
            17,
            _raw(
                "From: privacy@broker.example",
                f"References: {OWN_ID}",
                "Content-Type: text/plain; charset=utf-8",
                "Content-Transfer-Encoding: base64",
                body=encoded,
            ),
            day=5,
        ),
    ]


class CandidateClientTest(ScanTestCase):
    """Covers R1 and R3: candidates by server-side search, read in two capped steps."""

    @contextlib.contextmanager
    def examined(self, server: FakeImapServer) -> Iterator[imap_client.Mailbox]:
        settings = MailboxSettings(
            host="127.0.0.1",
            port=server.port,
            user=MAILBOX,
            password=Secret(SENTINEL),
            address=MAILBOX,
        )
        with imap_client.open_mailbox(settings, plain_imap) as mailbox:
            mailbox.uids(choose_folders(mailbox.folders())[MAIN])
            yield mailbox

    def candidates(self, mailbox: imap_client.Mailbox) -> tuple[int, ...]:
        return mailbox.candidates(
            message_ids=[OWN_ID, FOLLOW_UP_ID], references=[REFERENCE], since=LETTER_SENT
        )

    def test_search_finds_replies_by_thread_and_reference_and_only_reports_on_own_mail(
        self,
    ) -> None:
        server = self.serve(_gmail(_candidate_folder(), []))

        with self.examined(server) as mailbox:
            found = self.candidates(mailbox)

        self.assertEqual(found, (11, 12, 13, 17))
        searches = [line for line in server.log if b" UID SEARCH " in line and b"ALL" not in line]
        reports = [line for line in searches if b"BODY" in line]
        self.assertEqual(len(reports), 1)
        self.assertIn(b'FROM "mailer-daemon" OR BODY "' + OWN_ID.encode(), reports[0])
        self.assertTrue(all(b" SINCE 30-Nov-2026 " in line for line in searches))

    def test_candidates_are_read_in_two_steps_without_changing_the_mailbox(self) -> None:
        server = self.serve(_gmail(_candidate_folder(), []))

        with self.examined(server) as mailbox:
            found = self.candidates(mailbox)
            heads = {head.uid: head for head in map(imap_wire.parse_head, mailbox.heads(found))}
            reply = heads[11].structure
            [text] = mailbox.sections([11], [imap_wire.text_part(reply).section])
            report_parts = imap_wire.dsn_parts(heads[13].structure)
            [report] = mailbox.sections([13], report_parts.sections)

        self.assertEqual(sorted(heads), [11, 12, 13, 17])
        self.assertEqual(heads[11].in_reply_to, (OWN_ID,))
        self.assertEqual(heads[12].subject, f"Ticket 991: [DBS-{REFERENCE}]")
        self.assertEqual(
            imap_wire.read_text(text, imap_wire.text_part(reply)), "Ihre Daten wurden gelöscht."
        )
        self.assertEqual(
            imap_wire.parse_dsn(report, report_parts),
            imap_wire.DsnReport(
                recipients=(Dsn(action="failed", status="5.1.1"),),
                returned_message_id=FOLLOW_UP_ID,
            ),
        )
        self.assertLessEqual(set(server.commands()), ALLOWED)
        self.assertIn(b"EXAMINE", server.commands())
        fetches = [line for line in server.log if b" UID FETCH " in line]
        self.assertEqual([line.split(b" ")[3] for line in fetches], [b"11,12,13,17", b"11", b"13"])
        for line in fetches:
            self.assertEqual(line.count(b"BODY["), 0)
            self.assertGreater(line.count(b"BODY.PEEK["), 0)

    def test_a_part_larger_than_the_cap_is_fetched_only_up_to_the_cap(self) -> None:
        server = self.serve(_gmail(_candidate_folder(), []))

        with self.examined(server) as mailbox:
            [head] = map(imap_wire.parse_head, mailbox.heads([17]))
            part = imap_wire.text_part(head.structure)
            [fetched] = mailbox.sections([17], [part.section])

        self.assertEqual(len(fetched.items["BODY[1]<0>"]), imap_client.PART_CAP)
        self.assertIn(b" (UID BODY.PEEK[1]<0.16384>)", server.log[-2])
        text = imap_wire.read_text(fetched, part)
        self.assertGreater(len(text), 11000)
        self.assertTrue((DELETED * 2000).startswith(text))

    def test_twelve_hundred_letters_are_searched_in_commands_the_server_accepts(self) -> None:
        ids = [f"<{index:026d}@mail.example.org>" for index in range(1200)]
        folder = [
            raw_mail(1, _raw("From: privacy@broker.example", f"In-Reply-To: {ids[-1]}"), day=2),
            raw_mail(2, _raw("From: privacy@broker.example", f"References: {ids[600]}"), day=2),
        ]
        server = self.serve(_gmail(folder, []))

        with self.examined(server) as mailbox:
            found = mailbox.candidates(message_ids=ids, references=[], since=LETTER_SENT)

        self.assertEqual(found, (1, 2))
        self.assertGreater(sum(b" UID SEARCH " in line for line in server.log), 10)

    def test_no_candidate_sends_no_fetch(self) -> None:
        server = self.serve(_gmail([], []))

        with self.examined(server) as mailbox:
            self.assertEqual(mailbox.heads([]), ())
            self.assertEqual(mailbox.sections([], ["1"]), ())

        self.assertNotIn(b"UID FETCH", server.commands())


OTHER_REFERENCE = "QRSTUVWXYZ"
OTHER_ID = "<m4n6other@mail.example.org>"
RESEND_ID = "<r8s2resend@mail.example.org>"
DELETED_EN = "We have deleted your personal data."
NEWS = "News <news@mail.33mileradius.com>"
"""A sender of broker ca-1461, the broker the letters below go to."""
_TEXT = ("Content-Type: text/plain; charset=utf-8",)


def _mail(uid: int, *headers: str, text: str = "", day: int = 2, month: str = "Dec") -> FakeMail:
    """A plain-text mail with ``headers``; its Message-ID derives from the UID."""
    return raw_mail(
        uid,
        _raw(f"Message-ID: <mail-{uid}@broker.example>", *headers, *_TEXT, body=text.encode()),
        day=day,
        month=month,
    )


def _id_sha(uid: int) -> str:
    return hashlib.sha256(f"<mail-{uid}@broker.example>".encode()).hexdigest()


def _bounce(uid: int, returned_id: str, status: str, day: int) -> FakeMail:
    """A mail system's hard bounce of the app's mail ``returned_id``."""
    return raw_mail(
        uid,
        _raw(
            "From: Mail Delivery Subsystem <mailer-daemon@relay.example.org>",
            f"Message-ID: <bounce-{uid}@relay.example.org>",
            "Subject: Delivery Status Notification (Failure)",
            'Content-Type: multipart/report; report-type=delivery-status; boundary="r1"',
            body=_raw(
                "--r1",
                *_TEXT,
                "",
                f"{BODY_SENTINEL} could not be delivered.",
                "--r1",
                "Content-Type: message/delivery-status",
                "",
                "Reporting-MTA: dns; relay.example.org",
                "",
                "Final-Recipient: rfc822; privacy@broker.example",
                "Action: failed",
                f"Status: {status}",
                "--r1",
                "Content-Type: text/rfc822-headers",
                "",
                f"From: {MAILBOX}",
                f"Message-ID: {returned_id}",
                f"References: {OWN_ID}",
                "",
                "--r1--",
            ),
        ),
        day=day,
    )


def _nested(uid: int, depth: int, *headers: str, text: str = DELETED_EN) -> FakeMail:
    """A mail whose structure nests deeper than the reader follows."""
    body = _raw(*_TEXT, body=text.encode())
    for level in reversed(range(depth)):
        boundary = f"n{level:02d}x"
        body = _raw(
            f'Content-Type: multipart/mixed; boundary="{boundary}"',
            body=b"--%s\r\n%s\r\n--%s--" % (boundary.encode(), body, boundary.encode()),
        )
    own = (f"Message-ID: <mail-{uid}@broker.example>", *headers)
    return raw_mail(uid, "".join(f"{header}\r\n" for header in own).encode() + body, day=2)


class ReplyLedgerTest(ScanTestCase):
    """Covers R1, R2, R4, R5, R6 and R9: replies become ledger rows, outcomes and counters."""

    def setUp(self) -> None:
        super().setUp()
        self.sync(FIXTURES / "new")
        self.person = people.add_person(self.conn, "Erika Example", now=NOW)

    def letter(
        self,
        *,
        person_id: int | None = None,
        broker_key: str = "ca-1461",
        state: str = "sent",
        reference: str = REFERENCE,
        message_id: str = OWN_ID,
        created: datetime = LETTER_SENT,
        recipient: str = "privacy@broker.example",
    ) -> int:
        """A letter as the sender records it; the scan gives it its outcome row."""
        created_at = store.utc_iso(created)
        with store.transaction(self.conn):
            letter_id = self.conn.execute(
                "INSERT INTO letter (person_id, broker_key, recipient, sender, laws, reference,"
                " message_id, state, created_at, sent_at)"
                " VALUES (?, ?, ?, ?, '[\"gdpr\"]', ?, ?, ?, ?, ?)",
                (
                    person_id or self.person,
                    broker_key,
                    recipient,
                    MAILBOX,
                    reference,
                    message_id,
                    state,
                    created_at,
                    created_at if state == "sent" else None,
                ),
            ).lastrowid
            self.conn.execute(
                "INSERT INTO contacted_broker VALUES (?, ?) ON CONFLICT DO NOTHING",
                (broker_key, created_at),
            )
        return letter_id

    def set_outcome(self, letter_id: int, state: str) -> None:
        """What U7 writes for a timer or the next round; the deadline is the scan's."""
        with store.transaction(self.conn):
            self.conn.execute(
                "INSERT INTO outcome (letter_id, state, deadline_at) VALUES (?, ?, ?)"
                " ON CONFLICT (letter_id) DO UPDATE SET state = excluded.state",
                (letter_id, state, store.utc_iso(LETTER_SENT)),
            )

    def outcome(self, letter_id: int) -> str | None:
        row = self.conn.execute(
            "SELECT state FROM outcome WHERE letter_id = ?", (letter_id,)
        ).fetchone()
        return row and row[0]

    def replies(self) -> list[tuple]:
        return self.conn.execute(
            "SELECT id_sha, letter_id, followup_id, class, folder_role, received_at FROM reply"
            " ORDER BY received_at, id_sha"
        ).fetchall()

    def totals(self) -> dict[str, int]:
        return dict(self.conn.execute("SELECT name, value FROM metric_total"))

    def body_fetches(self, server: FakeImapServer) -> list[bytes]:
        return [line for line in server.log if b" UID FETCH " in line and b"<0." in line]

    def test_a_deletion_by_reference_is_stored_once_however_often_it_is_read(self) -> None:
        """Covers AE1 and R6: two cycles end in identical databases."""
        letter_id = self.letter()
        reply = _mail(
            21,
            "From: Privacy Team <privacy@helpdesk.example>",
            f"Subject: Re: Ticket 77 [DBS-{REFERENCE}]",
            text=DELETED_EN,
        )
        server = self.serve(_gmail([reply], []))

        first = self.scan(server)
        dump = list(self.conn.iterdump())
        second = self.scan(server)

        self.assertEqual(self.outcome(letter_id), "deleted")
        self.assertEqual(
            self.replies(),
            [(_id_sha(21), letter_id, None, "deleted", "main", "2026-12-02T08:00:00+00:00")],
        )
        self.assertEqual(self.totals(), {"answered": 1, "deleted": 1})
        self.assertEqual(
            self.conn.execute(
                "SELECT counted_answered, counted_deleted, counted_no_data FROM outcome"
            ).fetchall(),
            [(1, 1, 0)],
        )
        self.assertEqual(list(self.conn.iterdump()), dump)
        self.assertEqual(first.counts, second.counts)
        self.assertEqual(len(self.body_fetches(server)), 1)
        self.assertLessEqual(set(server.commands()), ALLOWED)

    def test_the_apps_own_sent_copy_is_no_candidate(self) -> None:
        """Covers AE2 and R2."""
        letter_id = self.letter()
        copies = [
            _mail(
                22,
                f"From: {MAILBOX}",
                f"Subject: Erasure request [DBS-{REFERENCE}]",
                text=DELETED_EN,
            ),
            raw_mail(
                23,
                _raw(
                    "From: Forwarder <forwarder@unrelated.example>",
                    f"Message-ID: {OWN_ID}",
                    f"Subject: Erasure request [DBS-{REFERENCE}]",
                    *_TEXT,
                    body=DELETED_EN.encode(),
                ),
            ),
        ]
        server = self.serve(_gmail(copies, []))

        self.scan(server)

        self.assertEqual(self.outcome(letter_id), "waiting")
        self.assertEqual(self.replies(), [])
        self.assertEqual(self.body_fetches(server), [])
        # The sent copy is known from its sender already; the other needs its Message-ID.
        heads = [line for line in server.log if line.endswith(b" BODYSTRUCTURE)")]
        self.assertEqual([line.split(b" ")[3] for line in heads], [b"23"])

    def test_a_sender_only_mail_with_two_open_letters_to_the_broker_is_ignored(self) -> None:
        """Covers AE8 and R5."""
        other = people.add_person(self.conn, "Max Example", now=NOW)
        letters = [
            self.letter(),
            self.letter(person_id=other, reference=OTHER_REFERENCE, message_id=OTHER_ID),
        ]
        server = self.serve(_gmail([_mail(31, f"From: {NEWS}", text=DELETED_EN, day=3)], []))

        self.scan(server)

        self.assertEqual([self.outcome(letter_id) for letter_id in letters], ["waiting"] * 2)
        self.assertEqual(self.replies(), [])
        self.assertEqual(self.totals(), {})

    def test_an_ambiguous_sender_only_mail_stays_ignored_once_one_letter_is_left(self) -> None:
        """Covers AE8 and R5: the decision is made once, not again when a letter ends."""
        other = people.add_person(self.conn, "Max Example", now=NOW)
        first = self.letter()
        second = self.letter(person_id=other, reference=OTHER_REFERENCE, message_id=OTHER_ID)
        server = self.serve(_gmail([_mail(33, f"From: {NEWS}", text=DELETED_EN, day=3)], []))
        self.scan(server)
        self.set_outcome(first, "refused")

        self.scan(server)

        self.assertEqual((self.outcome(first), self.outcome(second)), ("refused", "waiting"))
        self.assertEqual(self.replies(), [])
        # The first scan read the text for a broker's name; the second reads nothing again.
        self.assertEqual(len(self.body_fetches(server)), 1)
        self.assertEqual(
            self.conn.execute("SELECT id_sha FROM skipped_mail").fetchall(), [(_id_sha(33),)]
        )

    def two_letters(self, *recipients: str) -> list[int]:
        """Open letters of two persons to one broker, each to its own address."""
        other = people.add_person(self.conn, "Max Example", now=NOW)
        first, second = recipients
        return [
            self.letter(recipient=first),
            self.letter(
                person_id=other, reference=OTHER_REFERENCE, message_id=OTHER_ID, recipient=second
            ),
        ]

    def test_the_sender_that_is_one_letters_recipient_decides(self) -> None:
        address = NEWS.rpartition("<")[2].rstrip(">")
        first, second = self.two_letters(address.upper(), "privacy@broker.example")
        server = self.serve(_gmail([_mail(38, f"From: {NEWS}", text=DELETED_EN, day=3)], []))

        self.scan(server)

        self.assertEqual((self.outcome(first), self.outcome(second)), ("deleted", "waiting"))

    def name_broker(self, broker_key: str, name: str) -> None:
        with store.transaction(self.conn):
            self.conn.execute(
                "UPDATE upstream_record SET fields = json_set(fields, '$.name', ?)"
                " WHERE kind = 'broker' AND key = ?",
                (name, broker_key),
            )

    def shared_desk(self, text: str, *names: str) -> tuple[list[int], FakeImapServer]:
        """Two brokers whose answers come from one sender, and a mail with ``text``."""
        keys = self.brokers_sharing_a_host()
        for key, name in zip(keys, names, strict=True):
            self.name_broker(key, name)
        found = [
            self.letter(broker_key=keys[0]),
            self.letter(broker_key=keys[1], reference=OTHER_REFERENCE, message_id=OTHER_ID),
        ]
        return found, self.serve(_gmail([_mail(39, f"From: {NEWS}", text=text, day=3)], []))

    def brokers_sharing_a_host(self) -> tuple[str, str]:
        with store.transaction(self.conn):
            (website,) = self.conn.execute(
                "SELECT json_extract(fields, '$.website') FROM upstream_record"
                " WHERE kind = 'broker' AND key = 'ca-1461'"
            ).fetchone()
            (other,) = self.conn.execute(
                "SELECT min(key) FROM upstream_record WHERE kind = 'broker' AND key LIKE 'ca-%'"
                " AND key <> 'ca-1461'"
            ).fetchone()
            self.conn.execute(
                "UPDATE upstream_record SET fields = json_set(fields, '$.website', ?)"
                " WHERE kind = 'broker' AND key = ?",
                (website, other),
            )
        return "ca-1461", other

    def test_the_one_broker_a_shared_desk_names_gets_the_mail(self) -> None:
        letters, server = self.shared_desk(
            f"{DELETED_EN}\nThe privacy team of  Alpha Data Inc.", "Alpha Data Inc.", "Beta LLC"
        )

        self.scan(server)

        self.assertEqual([self.outcome(letter) for letter in letters], ["deleted", "waiting"])
        self.assertEqual(self.conn.execute("SELECT * FROM skipped_mail").fetchall(), [])

    def test_a_shared_desk_that_names_both_none_or_part_of_a_name_decides_nothing(self) -> None:
        for text in ("Alpha Data Inc. and Beta LLC", "Your privacy team", "Alpha Data Income"):
            with self.subTest(text=text):
                self.conn.execute("DELETE FROM letter")
                self.conn.execute("DELETE FROM skipped_mail")
                letters, server = self.shared_desk(
                    f"{DELETED_EN}\n{text}", "Alpha Data Inc", "Beta LLC"
                )

                self.scan(server)

                self.assertEqual([self.outcome(letter) for letter in letters], ["waiting"] * 2)
                self.assertEqual(self.replies(), [])

    def test_a_sender_only_mail_with_one_open_letter_counts(self) -> None:
        letter_id = self.letter()
        server = self.serve(_gmail([_mail(32, f"From: {NEWS}", text=DELETED_EN, day=3)], []))

        result = self.scan(server)

        self.assertEqual(self.outcome(letter_id), "deleted")
        self.assertEqual([row[1:4] for row in self.replies()], [(letter_id, None, "deleted")])
        # Still no evidence: the broker was written to before the mail arrived (R19).
        self.assertEqual(result.rows, ())

    def test_a_broker_mail_about_another_letter_is_not_taken_by_sender_alone(self) -> None:
        """Covers R5: threading and reference come first, also for a letter no longer open."""
        done = self.letter()
        self.set_outcome(done, "deleted")
        other = people.add_person(self.conn, "Max Example", now=NOW)
        waiting = self.letter(person_id=other, reference=OTHER_REFERENCE, message_id=OTHER_ID)
        mails = [
            _mail(35, f"From: {NEWS}", f"Subject: Re: [DBS-{REFERENCE}]", text=DELETED_EN, day=3),
            _mail(36, f"From: {NEWS}", f"References: {OWN_ID}", text=DELETED_EN, day=3),
        ]
        server = self.serve(_gmail(mails, []))

        self.scan(server)

        self.assertEqual(self.outcome(waiting), "waiting")
        self.assertEqual(self.replies(), [])
        self.assertEqual(self.body_fetches(server), [])

    def test_a_report_shaped_broker_mail_found_by_sender_is_not_read_as_a_report(self) -> None:
        letter_id = self.letter()
        report = raw_mail(
            37,
            _raw(
                f"From: {NEWS}",
                "Message-ID: <mail-37@broker.example>",
                "List-Unsubscribe: <mailto:leave@mail.33mileradius.com>",
                'Content-Type: multipart/report; report-type=delivery-status; boundary="r1"',
                body=_raw(
                    "--r1",
                    *_TEXT,
                    "",
                    "Weekly news.",
                    "--r1",
                    "Content-Type: message/delivery-status",
                    "",
                    "Reporting-MTA: dns; mail.33mileradius.com",
                    "",
                    "Final-Recipient: rfc822; someone@unrelated.example",
                    "Action: failed",
                    "Status: 5.1.1",
                    "--r1--",
                ),
            ),
            day=3,
        )
        server = self.serve(_gmail([report], []))

        self.scan(server)

        self.assertEqual(self.outcome(letter_id), "waiting")
        self.assertEqual(self.body_fetches(server), [])

    def test_a_sender_only_mail_in_the_junk_folder_is_ignored(self) -> None:
        letter_id = self.letter()
        server = self.serve(_gmail([], [_mail(34, f"From: {NEWS}", text=DELETED_EN, day=3)]))

        self.scan(server)

        self.assertEqual(self.outcome(letter_id), "waiting")
        self.assertEqual(self.replies(), [])
        self.assertFalse([line for line in server.log if line.endswith(b" BODYSTRUCTURE)")])

    def test_bulk_mail_from_the_broker_is_ignored_and_its_text_never_fetched(self) -> None:
        bulk_headers = (
            "List-Unsubscribe: <mailto:leave@mail.33mileradius.com>",
            "Precedence: bulk",
        )
        for number, bulk in enumerate(bulk_headers, start=2):
            with self.subTest(bulk):
                letter_id = self.letter(
                    person_id=people.add_person(self.conn, "Bulk Example", now=NOW),
                    reference=f"BULKBULK{number}{number}",
                    message_id=f"<bulk{number}@mail.example.org>",
                )
                newsletter = _mail(33, f"From: {NEWS}", bulk, text=DELETED_EN, day=3)
                server = self.serve(_gmail([newsletter], []))

                self.scan(server)

                self.assertEqual(self.outcome(letter_id), "waiting")
                self.assertEqual(self.replies(), [])
                # Its headers are read, as a candidate's are, but never its text.
                heads = [line for line in server.log if line.endswith(b" BODYSTRUCTURE)")]
                self.assertEqual([line.split(b" ")[3] for line in heads], [b"33"])
                self.assertEqual(self.body_fetches(server), [])
                with store.transaction(self.conn):
                    self.conn.execute("DELETE FROM letter WHERE id = ?", (letter_id,))

    def test_a_reply_moved_from_junk_to_main_is_read_once(self) -> None:
        letter_id = self.letter()
        reply = _mail(41, "From: privacy@broker.example", f"In-Reply-To: {OWN_ID}", text="Thanks.")
        all_mail: list[FakeMail] = []
        spam = [reply]
        server = self.serve(_gmail(all_mail, spam))
        self.scan(server)
        dump = list(self.conn.iterdump())

        spam.clear()
        all_mail.append(dataclasses.replace(reply, uid=42))
        self.scan(server)

        self.assertEqual(
            self.replies(),
            [(_id_sha(41), letter_id, None, "answered", "junk", "2026-12-02T08:00:00+00:00")],
        )
        self.assertEqual(list(self.conn.iterdump()), dump)
        self.assertEqual(self.totals(), {"answered": 1})

    def test_two_copies_of_one_reply_in_a_folder_are_one_reply(self) -> None:
        letter_id = self.letter()
        reply = _mail(43, "From: privacy@broker.example", f"In-Reply-To: {OWN_ID}", text="Thanks.")
        server = self.serve(_gmail([reply, dataclasses.replace(reply, uid=44)], []))

        self.scan(server)

        self.assertEqual(
            [row[:4] for row in self.replies()], [(_id_sha(43), letter_id, None, "answered")]
        )
        self.assertEqual(self.totals(), {"answered": 1})

    def test_a_reply_settles_an_unknown_letter_so_the_next_round_follows(self) -> None:
        """Covers KTD12."""
        self.conn.execute(
            "INSERT INTO person_region (person_id, code, added_at) VALUES (?, 'eu', ?)",
            (self.person, store.utc_iso(NOW)),
        )
        requests.derive_drafts(self.conn, now=LETTER_SENT, person_id=self.person)
        (broker_key,) = self.conn.execute(
            "SELECT broker_key FROM request ORDER BY id LIMIT 1"
        ).fetchone()
        letter_id = self.letter(broker_key=broker_key, state="unknown")
        with store.transaction(self.conn):
            self.conn.execute(
                "UPDATE request SET status = 'approved', approved_at = ?,"
                " approved_recipient = 'privacy@broker.example', approved_text_sha = 'aa',"
                " approved_broker_sha = 'bb', letter_id = ? WHERE broker_key = ?",
                (store.utc_iso(LETTER_SENT), letter_id, broker_key),
            )
        self.assertEqual(approval.attention_counts(self.conn), {self.person: 1})
        reply = _mail(51, "From: privacy@broker.example", f"References: {OWN_ID}", text="Thanks.")
        server = self.serve(_gmail([reply], []))

        self.scan(server)

        self.assertEqual(
            self.conn.execute(
                "SELECT state, sent_at FROM letter WHERE id = ?", (letter_id,)
            ).fetchall(),
            [("sent", store.utc_iso(LETTER_SENT))],
        )
        self.assertEqual(
            {
                status
                for (status,) in self.conn.execute(
                    "SELECT status FROM request WHERE letter_id = ?", (letter_id,)
                )
            },
            {"sent"},
        )
        self.assertEqual(approval.attention_counts(self.conn), {})
        self.assertEqual(self.outcome(letter_id), "answered")
        later = LETTER_SENT + timedelta(days=184)
        requests.derive_drafts(self.conn, now=later, person_id=self.person)
        self.assertEqual(
            self.conn.execute(
                "SELECT count(*) FROM request WHERE broker_key = ? AND round = 2"
                " AND status = 'draft'",
                (broker_key,),
            ).fetchone(),
            (1,),
        )

    def test_a_letter_from_before_the_upgrade_gets_a_waiting_outcome_with_its_deadline(
        self,
    ) -> None:
        """Covers the ``UpgradeFromSeven`` case: 6a letters have no outcome row yet."""
        path = self.tmp / "slice6a.sqlite3"
        with closing(sqlite3.connect(path, autocommit=True)) as v7:
            v7.executescript("".join(store._MIGRATIONS[:7]))
            v7.execute("PRAGMA user_version = 7")
            v7.executescript(
                """
                INSERT INTO person VALUES (1, 'Erika Muster', '2026-12-01T09:00:00+00:00', NULL,
                    '0123456789ab');
                INSERT INTO letter VALUES (1, 1, 'ca-1461', 'p@a.example', 'w@example.org',
                    '["gdpr"]', 'AAAAAAAAAA', '<1@example.org>', 'sent', NULL,
                    '2026-12-10T09:00:00+00:00', '2026-12-10T09:01:00+00:00');
                INSERT INTO letter VALUES (2, 1, 'ca-1461', 'p@a.example', 'w@example.org',
                    '["ccpa"]', 'BBBBBBBBBB', '<2@example.org>', 'unknown', NULL,
                    '2026-12-10T09:00:00+00:00', NULL);
                INSERT INTO letter VALUES (3, 1, 'ca-1461', 'p@a.example', 'w@example.org',
                    '["gdpr"]', 'CCCCCCCCCC', '<3@example.org>', 'refused', '550',
                    '2026-12-10T09:00:00+00:00', NULL);
                INSERT INTO letter VALUES (4, 1, 'ca-1461', 'p@a.example', 'w@example.org',
                    '["gdpr"]', 'DDDDDDDDDD', '<4@example.org>', 'superseded', NULL,
                    '2026-12-10T09:00:00+00:00', NULL);
                """
            )
        with closing(store.connect(path)) as upgraded:
            self.sync(FIXTURES / "new", conn=upgraded)
            self.scan(self.serve(_gmail([], [])), conn=upgraded)

            rows = upgraded.execute(
                "SELECT letter_id, state, deadline_at, extended, rebutted_at, reminded_at"
                " FROM outcome ORDER BY letter_id"
            ).fetchall()

        # 10 January 2027 is a Sunday; the unknown letter counts from its creation.
        self.assertEqual(
            rows,
            [
                (1, "waiting", "2027-01-11T09:01:00+00:00", 0, None, None),
                (2, "waiting", "2027-01-25T09:00:00+00:00", 0, None, None),
            ],
        )

    def test_in_round_two_a_sender_only_mail_belongs_to_the_round_two_letter(self) -> None:
        first = self.letter(
            reference=OTHER_REFERENCE,
            message_id=OTHER_ID,
            created=LETTER_SENT - timedelta(days=200),
        )
        self.set_outcome(first, "closed")
        second = self.letter()
        server = self.serve(_gmail([_mail(61, f"From: {NEWS}", text="Thanks.", day=3)], []))

        self.scan(server)

        self.assertEqual([row[1:4] for row in self.replies()], [(second, None, "answered")])
        self.assertEqual((self.outcome(first), self.outcome(second)), ("closed", "answered"))

    def test_a_structure_too_deep_to_read_is_answered_and_the_folder_goes_on(self) -> None:
        letter_id = self.letter()
        other = self.letter(
            person_id=people.add_person(self.conn, "Max Example", now=NOW),
            broker_key="ca-1490",
            reference=OTHER_REFERENCE,
            message_id=OTHER_ID,
        )
        deep = _nested(71, 22, "From: privacy@broker.example", f"In-Reply-To: {OWN_ID}")
        normal = _mail(
            72, "From: privacy@broker.example", f"In-Reply-To: {OTHER_ID}", text=DELETED_EN
        )
        # Found by the report search, but neither readable nor attributable by its headers.
        nowhere = _nested(73, 22, "From: mailer-daemon@relay.example.org", text=OWN_ID)
        server = self.serve(_gmail([deep, normal, nowhere], []))

        result = self.scan(server)

        self.assertEqual(
            [row[:4] for row in self.replies()],
            [(_id_sha(71), letter_id, None, "answered"), (_id_sha(72), other, None, "deleted")],
        )
        self.assertEqual(result.counts[MAIN].skipped, 1)
        self.assertEqual([line.split(b" ")[3] for line in self.body_fetches(server)], [b"72"])

    def test_a_subject_with_a_non_ascii_charset_name_does_not_stop_the_folder(self) -> None:
        letter_id = self.letter()
        other = self.letter(
            person_id=people.add_person(self.conn, "Max Example", now=NOW),
            broker_key="ca-1490",
            reference=OTHER_REFERENCE,
            message_id=OTHER_ID,
        )
        odd = _mail(
            74,
            "From: privacy@broker.example",
            f"In-Reply-To: {OWN_ID}",
            "Subject: =?\u00fctf-8?q?Hallo?=",
            text=DELETED_EN,
        )
        normal = _mail(
            75, "From: privacy@broker.example", f"In-Reply-To: {OTHER_ID}", text=DELETED_EN
        )
        server = self.serve(_gmail([odd, normal], []))

        self.scan(server)

        self.assertCountEqual(
            [row[:4] for row in self.replies()],
            [(_id_sha(74), letter_id, None, "deleted"), (_id_sha(75), other, None, "deleted")],
        )

    def test_a_late_bounce_of_the_original_after_the_resend_changes_nothing(self) -> None:
        """Covers R13: only a bounce of the resend ends the letter undeliverable."""
        letter_id = self.letter()
        with store.transaction(self.conn):
            resend_id = self.conn.execute(
                "INSERT INTO followup (letter_id, kind, state, message_id, created_at, sent_at)"
                " VALUES (?, 'resend', 'sent', ?, ?, ?)",
                (letter_id, RESEND_ID, store.utc_iso(NOW), "2026-12-02T10:00:00+00:00"),
            ).lastrowid
        all_mail = [_bounce(81, OWN_ID, "5.2.2", day=3)]
        server = self.serve(_gmail(all_mail, []))

        self.scan(server)
        late = self.outcome(letter_id)
        all_mail.append(_bounce(82, RESEND_ID, "5.2.2", day=4))
        self.scan(server)

        self.assertEqual(late, "waiting")
        self.assertEqual(self.outcome(letter_id), "undeliverable")
        self.assertEqual(
            [row[1:4] for row in self.replies()],
            [(letter_id, None, "bounce_other"), (letter_id, resend_id, "bounce_other")],
        )
        self.assertEqual(self.totals(), {"undeliverable": 1})
        # The report's own text part is never read, only its status and returned headers.
        self.assertTrue(self.body_fetches(server))
        for line in self.body_fetches(server):
            self.assertTrue(line.endswith(b" (UID BODY.PEEK[2]<0.16384> BODY.PEEK[3]<0.16384>)"))

    def test_a_reply_quoting_a_superseded_reference_lands_on_its_successor(self) -> None:
        old = self.letter(
            state="superseded",
            reference=OTHER_REFERENCE,
            message_id=OTHER_ID,
            created=LETTER_SENT - timedelta(days=1),
        )
        successor = self.letter()
        reply = _mail(
            91,
            "From: privacy@helpdesk.example",
            f"Subject: Your request [DBS-{OTHER_REFERENCE}]",
            text="We received your request.",
        )
        server = self.serve(_gmail([reply], []))

        self.scan(server)

        self.assertEqual([row[1:4] for row in self.replies()], [(successor, None, "receipt")])
        self.assertEqual((self.outcome(old), self.outcome(successor)), (None, "receipt"))

    def test_replies_of_one_scan_fold_in_arrival_order(self) -> None:
        """A receipt and a later bounce report: the letter was delivered, so no bounce."""
        letter_id = self.letter()
        mails = [
            _bounce(141, OWN_ID, "5.2.2", day=3),
            _mail(
                142,
                "From: privacy@broker.example",
                f"In-Reply-To: {OWN_ID}",
                text="We received your request.",
                day=2,
            ),
        ]
        server = self.serve(_gmail(mails, []))

        self.scan(server)

        self.assertEqual(self.outcome(letter_id), "receipt")
        self.assertEqual([row[3] for row in self.replies()], ["receipt", "bounce_other"])

    def test_a_demand_in_bulk_mail_is_only_an_answer(self) -> None:
        """Covers R14: nothing answers bulk mail, so its demand gets no rebuttal."""
        for number, automated in enumerate(
            (
                "List-Unsubscribe: <mailto:leave@helpdesk.example>",
                "Precedence: list",
            ),
            start=1,
        ):
            with self.subTest(automated):
                message_id = f"<demand{number}@mail.example.org>"
                letter_id = self.letter(
                    person_id=people.add_person(self.conn, "Demand Example", now=NOW),
                    reference=f"DEMANDDEM{number}",
                    message_id=message_id,
                )
                ack = _mail(
                    150 + number,
                    "From: tickets@helpdesk.example",
                    f"In-Reply-To: {message_id}",
                    automated,
                    text="Please fill in our web form.",
                )
                self.scan(self.serve(_gmail([ack], [])))

                self.assertEqual(self.outcome(letter_id), "answered")
        human = _mail(
            159,
            "From: privacy@broker.example",
            f"In-Reply-To: {OWN_ID}",
            text="Please fill in our web form.",
        )
        letter_id = self.letter()
        self.scan(self.serve(_gmail([human], [])))
        self.assertEqual(self.outcome(letter_id), "demand")

    def test_a_machine_reply_that_sends_the_request_to_a_form_is_a_demand(self) -> None:
        """A broker's automatic answer refusing mail requests gets the one rebuttal; once per
        letter is the loop guard, so answering it cannot start a mail loop. Outlook and
        Exchange mark such answers auto-generated, others auto-replied."""
        for number, (header, name) in enumerate(
            (
                ("Auto-Submitted: auto-replied", "Machine Alpha"),
                ("Auto-Submitted: auto-generated", "Machine Beta"),
            ),
            start=1,
        ):
            with self.subTest(header):
                message_id = f"<machine{number}@mail.example.org>"
                letter_id = self.letter(
                    person_id=people.add_person(self.conn, name, now=NOW),
                    reference=f"MACHINEAA{'BC'[number - 1]}",
                    message_id=message_id,
                )
                auto = _mail(
                    160 + number,
                    "From: privacy@broker.example",
                    f"In-Reply-To: {message_id}",
                    header,
                    text="Thank you for your email. We do not accept privacy requests received"
                    " via email. Please submit your request via this form"
                    " (https://forms.example.org/r/a).",
                )

                self.scan(self.serve(_gmail([auto], [])))

                self.assertEqual(self.outcome(letter_id), "demand")

    def test_a_deletion_then_an_automatic_receipt_stays_deleted(self) -> None:
        letter_id = self.letter()
        answers = [
            _mail(101, "From: privacy@broker.example", f"In-Reply-To: {OWN_ID}", text=DELETED_EN),
            _mail(
                102,
                "From: privacy@broker.example",
                f"In-Reply-To: {OWN_ID}",
                "Auto-Submitted: auto-replied",
                text="Out of office.",
                day=3,
            ),
        ]
        server = self.serve(_gmail(answers, []))

        self.scan(server)

        self.assertEqual(self.outcome(letter_id), "deleted")
        self.assertEqual([row[3] for row in self.replies()], ["deleted", "receipt"])

    def test_a_late_deletion_upgrades_no_result_and_queues_nothing(self) -> None:
        letter_id = self.letter()
        self.set_outcome(letter_id, "no_result")
        reply = _mail(
            111, "From: privacy@broker.example", f"In-Reply-To: {OWN_ID}", text=DELETED_EN
        )
        server = self.serve(_gmail([reply], []))

        self.scan(server)

        self.assertEqual(self.outcome(letter_id), "deleted")
        self.assertEqual(self.totals(), {"answered": 1, "deleted": 1})
        self.assertEqual(self.conn.execute("SELECT count(*) FROM followup").fetchone(), (0,))

    def test_mail_content_is_read_but_never_stored(self) -> None:
        """Covers AE1 and R4: subject and text pass through memory, never into a file."""
        letter_id = self.letter()
        reply = _mail(
            121,
            "From: privacy@broker.example",
            f"In-Reply-To: {OWN_ID}",
            f"Subject: Re: {SUBJECT_SENTINEL}",
            text=f"{BODY_SENTINEL}. {DELETED_EN}",
        )
        server = self.serve(_gmail([reply, mail(2, sender="a@unrelated.example")], [mail(3)]))

        result = self.scan(server)

        self.assertEqual(self.outcome(letter_id), "deleted")
        self.assertEqual(len(self.body_fetches(server)), 1)
        files = sorted(self.tmp.glob("test.sqlite3*"))
        self.assertEqual(
            [path.name for path in files], ["test.sqlite3", "test.sqlite3-shm", "test.sqlite3-wal"]
        )
        contents = [path.read_bytes() for path in files]
        self.conn.close()
        contents += [path.read_bytes() for path in self.tmp.glob("test.sqlite3*")]
        for sentinel in (SUBJECT_SENTINEL, BODY_SENTINEL, SENTINEL):
            self.assertNotIn(sentinel, repr(result))
            for content in contents:
                with self.subTest(sentinel=sentinel):
                    self.assertNotIn(sentinel.encode(), content)


class ConnectionLifetimeTest(ScanTestCase):
    def test_connection_object_is_dropped_when_the_session_ends(self) -> None:
        """imaplib logs the LOGIN line, password included: nothing may keep the connection."""
        server = self.serve(_gmail([mail(1)], []))
        opened = []

        def factory(host: str, port: int) -> imaplib.IMAP4:
            conn = plain_imap(host, port)
            opened.append(weakref.ref(conn))
            return conn

        settings = MailboxSettings(
            host="127.0.0.1",
            port=server.port,
            user=MAILBOX,
            password=Secret(SENTINEL),
            address=MAILBOX,
        )
        with imap_client.open_mailbox(settings, factory) as mailbox:
            mailbox.folders()
        gc.collect()

        self.assertIsNone(opened[0]())
        self.assertIsNotNone(mailbox)


class ProductionFactoryTest(unittest.TestCase):
    def test_tls_connection_checks_certificate_and_host_with_a_fixed_timeout(self) -> None:
        with mock.patch.object(imaplib, "IMAP4_SSL") as imap4_ssl:
            connection = imap_client.tls_connection("imap.mail.example.org", 993)

        imap4_ssl.assert_called_once()
        args, kwargs = imap4_ssl.call_args
        self.assertEqual(args, ("imap.mail.example.org", 993))
        self.assertEqual(kwargs["timeout"], 30)
        context = kwargs["ssl_context"]
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertIs(connection, imap4_ssl.return_value)


if __name__ == "__main__":
    unittest.main()
