"""End-to-end tests of the read-only scan: real imaplib against a loopback fake server."""

import gc
import imaplib
import shutil
import socket
import ssl
import subprocess
import tempfile
import unittest
import weakref
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from databroker_shield import ha_store, imap_client, people, scan, store
from databroker_shield.evidence import Outcome
from databroker_shield.ha_state import WORK_MAILBOX, Notices
from databroker_shield.imap_client import MailboxError
from databroker_shield.matching import FolderRole, Strength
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

    def test_mail_content_never_reaches_the_database_or_the_result(self) -> None:
        server = self.serve(_gmail([mail(1), mail(2, sender="a@unrelated.example")], [mail(3)]))

        result = self.scan(server)
        self.conn.close()

        for sentinel in (SUBJECT_SENTINEL, BODY_SENTINEL, SENTINEL):
            self.assertNotIn(sentinel, repr(result))
            for path in self.tmp.glob("test.sqlite3*"):
                with self.subTest(sentinel=sentinel, path=path.name):
                    self.assertNotIn(sentinel.encode(), path.read_bytes())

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
    """Covers R19: a broker's mail at or after the first letter to it is a reply."""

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
        self.assertEqual(result.counts[MAIN], scan.RoleCounts(read=2, matched=1, skipped=1))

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
                MAIN: scan.RoleCounts(read=2, matched=1, skipped=1),
                JUNK: scan.RoleCounts(read=1, matched=0, skipped=1),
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
        self.assertEqual(result.counts[MAIN], scan.RoleCounts(read=2, matched=1, skipped=1))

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
        self.assertEqual(result.counts[MAIN], scan.RoleCounts(read=2, matched=1, skipped=1))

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
        self.assertEqual(result.counts[MAIN], scan.RoleCounts(read=1, matched=0, skipped=1))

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
