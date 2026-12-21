"""The panel's HTTP shell: a real server on loopback, driven with http.client and raw sockets.

The trusted peer is 127.0.0.1 here; one test sets another address to prove the refusal.
"""

import contextlib
import dataclasses
import http.client
import importlib.resources
import io
import re
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.parse
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from databroker_shield import (
    approval,
    confirmation,
    ha_store,
    ingress,
    people,
    requests,
    store,
    ui_pages,
    ui_text,
)
from databroker_shield.applicability import active_fields, applicable_entries
from databroker_shield.metrics import Counter, Gauge, Tally
from databroker_shield.people import HaUser
from databroker_shield.sending import Hold, PauseReason
from databroker_shield.settings import MailboxSettings, Secret, SmtpSecurity, SmtpSettings
from databroker_shield.smtp_client import LoginRefused
from databroker_shield.upstream import RecordKind
from databroker_shield.ui_forms import Form, Problem, mint_token
from databroker_shield.ui_text import Banner, FixedPage, Notice
from tests.imap_fake import Behaviour, FakeFolder, FakeImapServer
from tests.test_mailbox_check import Clock, Connector
from tests.test_ui_pages import Parsed, draft_forms, drafts_section

NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
KEY = b"k" * 32
CODE_KEY = b"m" * 32
OTHER_KEY = b"o" * 32
USER_A = "user-a"
USER_B = "user-b"
# Invented values only: no real mailbox or password belongs in the repository.
SENTINEL = "Sentinel-Pw-3c8e!"
IMAP_USER = "scan.worker@mail.example.org"
MAILBOX = "shield@mail.example.org"
FIXTURES = Path(__file__).parent / "fixtures" / "upstream"
MISSING = "999999"
KTD8_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'self'; form-action 'self';"
        " frame-ancestors 'self'; base-uri 'none'"
    ),
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
FORM_TYPE = "application/x-www-form-urlencoded"


def _no_imap(host, port):
    raise AssertionError("unexpected mail server connection")


def _no_smtp_login(settings):
    raise AssertionError("unexpected SMTP login")


@dataclasses.dataclass(frozen=True)
class Reply:
    status: int
    headers: list[tuple[str, str]]
    body: bytes

    def header(self, name: str) -> str | None:
        values = [value for key, value in self.headers if key.lower() == name.lower()]
        if len(values) > 1:
            raise AssertionError(f"{name} occurs {len(values)} times")
        return values[0] if values else None

    def text(self) -> str:
        """Status, headers and body as one text, for leak checks."""
        lines = [f"{key}: {value}" for key, value in self.headers]
        return "\n".join([str(self.status), *lines, self.body.decode("utf-8", "replace")])


def split_raw(raw: bytes) -> tuple[str, dict[str, str], bytes]:
    """Status line, headers and body of one raw HTTP response."""
    head, _, body = raw.partition(b"\r\n\r\n")
    status_line, *lines = head.decode("latin-1").split("\r\n")
    return status_line, dict(line.split(": ", 1) for line in lines), body


class PanelTestCase(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        self.db = str(self.tmp / "test.sqlite3")
        store.connect(self.db).close()
        self.err = io.StringIO()
        self.start()

    def start(self, **changes) -> ingress.PanelServer:
        """Start a panel server on a free loopback port and make it the one requests go to."""
        settings = {
            "trusted_peer": "127.0.0.1",
            "open_database": lambda: store.connect(self.db),
            "mailbox": None,
            "imap_factory": _no_imap,
            "key": KEY,
            "code_key": CODE_KEY,
            "smtp": None,
            "smtp_login": _no_smtp_login,
            "login_refused": threading.Event(),
            "clock": lambda: NOW,
            "err": self.err,
            "timeout": 2.0,
        }
        server = ingress.start(("127.0.0.1", 0), ingress.Panel(**(settings | changes)))
        self.addCleanup(ingress.stop, server)
        self.server = server
        self.port = server.server_address[1]
        return server

    def request(
        self,
        method: str,
        path: str,
        headers: list[tuple[str, str]] = (),
        body: bytes = b"",
        *,
        port: int | None = None,
    ) -> Reply:
        """Send exactly these headers (plus Host) and this body; nothing is added."""
        conn = http.client.HTTPConnection("127.0.0.1", port or self.port, timeout=5)
        try:
            conn.putrequest(method, path, skip_accept_encoding=True)
            for name, value in headers:
                conn.putheader(name, value)
            conn.endheaders(body or None)
            response = conn.getresponse()
            return Reply(response.status, response.getheaders(), response.read())
        finally:
            conn.close()

    def get(self, path: str, user: str | None = USER_A, *, port: int | None = None) -> Reply:
        headers = [] if user is None else [("X-Remote-User-Id", user)]
        return self.request("GET", path, headers, port=port)

    def post(
        self,
        form: Form,
        fields: dict[str, str],
        user: str = USER_A,
        *,
        token: str | None = "mint",
        headers: list[tuple[str, str]] = (),
    ) -> Reply:
        if token == "mint":
            token = mint_token(KEY, HaUser(id=user), form)
        sent = fields if token is None else {"csrf": token} | fields
        body = urllib.parse.urlencode(sent).encode()
        return self.request(
            "POST",
            f"/{form}",
            [
                ("X-Remote-User-Id", user),
                ("Content-Type", FORM_TYPE),
                ("Content-Length", str(len(body))),
                *headers,
            ],
            body,
        )

    def raw(self, data: bytes, *, port: int | None = None) -> bytes:
        """Send raw bytes and read until the server closes; a reset ends the read too."""
        received = b""
        with socket.create_connection(("127.0.0.1", port or self.port), timeout=5) as sock:
            with contextlib.suppress(ConnectionResetError, BrokenPipeError):
                sock.sendall(data)
                while chunk := sock.recv(65536):
                    received += chunk
        return received

    def add_person(self, user: str = USER_A, name: str = "Erika Muster") -> int:
        reply = self.post(Form.ADD_PERSON, {"name": name, "email": "erika@example.org"}, user)
        self.assertEqual(reply.status, 303)
        query = urllib.parse.urlsplit(reply.header("Location")).query
        return int(urllib.parse.parse_qs(query)["id"][0])

    def query(self, sql: str, params: tuple = ()) -> list[tuple]:
        with contextlib.closing(sqlite3.connect(self.db)) as conn:
            return conn.execute(sql, params).fetchall()

    def identity_ids(self, person_id: int) -> list[int]:
        rows = self.query("SELECT id FROM identity WHERE person_id = ? ORDER BY id", (person_id,))
        return [row_id for (row_id,) in rows]

    def dump(self) -> list[list[tuple]]:
        return [
            self.query(f"SELECT * FROM {table} ORDER BY 1, 2")
            for table in ("person", "identity", "person_region", "request", "letter")
        ]

    def drafts(self) -> int:
        (count,) = self.query("SELECT count(*) FROM request")[0]
        return count

    def shown_drafts(self, person_id: str) -> tuple[int, str, list[str]]:
        """The count on the person's page, its drafts section's text, and its draft forms."""
        page = self.get(f"/person?id={person_id}")
        self.assertEqual(page.status, 200)
        text, parsed = drafts_section(page.body)
        shown = re.search(r"([0-9]+) Entwürfe", text)
        assert shown is not None
        return int(shown[1]), text, draft_forms(parsed)

    def sync(self, version: str = "new") -> None:
        upstream = FIXTURES / version
        with contextlib.closing(store.connect(self.db)) as conn:
            store.sync_upstream(
                conn,
                brokers_body=(upstream / "brokers.json").read_bytes(),
                more_body=(upstream / "more_brokers.json").read_bytes(),
                laws_body=(upstream / "laws.py").read_bytes(),
                source="dir:fixture",
                commit_sha=None,
                now=NOW,
            )

    def assert_fixed(self, reply: Reply, status: int, page: FixedPage) -> None:
        self.assertEqual(reply.status, status)
        self.assertEqual(reply.body, ui_pages.fixed_page(page))

    def assert_ktd8_headers(self, headers: dict[str, str] | list[tuple[str, str]]) -> None:
        names = dict(headers)
        for name, value in KTD8_HEADERS.items():
            self.assertEqual(names.get(name), value, name)
        self.assertNotIn("X-Frame-Options", names)
        self.assertNotIn("Python", names.get("Server", ""))


class PeerTest(PanelTestCase):
    def test_every_request_from_a_foreign_peer_gets_no_byte(self) -> None:
        """Covers AE2: the refusal comes before a byte, whatever the request holds."""
        self.start(trusted_peer="127.0.0.2")
        token = mint_token(KEY, HaUser(id=USER_A), Form.ADD_PERSON)
        body = f"csrf={token}&name=Erika&email=erika%40example.org".encode()
        requests = {
            "get": b"GET / HTTP/1.1\r\nHost: x\r\nX-Remote-User-Id: user-a\r\n\r\n",
            "post": (
                b"POST /add-person HTTP/1.1\r\nHost: x\r\nX-Remote-User-Id: user-a\r\n"
                b"Content-Type: " + FORM_TYPE.encode() + b"\r\n"
                b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body
            ),
            "garbage": b"GARBAGE LINE WITHOUT SENSE\r\n\r\n",
            "head": b"HEAD / HTTP/1.1\r\nHost: x\r\n\r\n",
        }
        for name, data in requests.items():
            with self.subTest(request=name):
                self.assertEqual(self.raw(data), b"")
        self.assertEqual(self.query("SELECT count(*) FROM person"), [(0,)])
        self.assertEqual(self.err.getvalue(), "")

    def test_silent_connection_from_the_trusted_peer_is_closed_after_the_timeout(self) -> None:
        self.start(timeout=0.2)
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            started = time.monotonic()
            self.assertEqual(sock.recv(1), b"")
            waited = time.monotonic() - started
        self.assertGreaterEqual(waited, 0.15)
        self.assertLess(waited, 4)
        self.assertEqual(self.err.getvalue(), "")


class UserHeaderTest(PanelTestCase):
    def test_request_without_one_well_formed_user_gets_the_no_user_page(self) -> None:
        """Covers AE2: a person created with the CLI shows in no answer."""
        with contextlib.closing(store.connect(self.db)) as conn:
            people.add_person(conn, "Cli Only Person", now=NOW)
        cases = {
            "missing": [],
            "malformed": [("X-Remote-User-Id", "bad id")],
            "twice": [("X-Remote-User-Id", USER_A), ("X-Remote-User-Id", USER_A)],
        }
        for name, headers in cases.items():
            with self.subTest(header=name):
                reply = self.request("GET", "/", headers)
                self.assert_fixed(reply, 403, FixedPage.NO_USER)
                self.assertNotIn(b"Cli Only Person", reply.body)

        overview = self.get("/")
        self.assertEqual(overview.status, 200)
        self.assertIn(ui_text.NO_PERSONS.encode(), overview.body)
        self.assertNotIn(b"Cli Only Person", overview.body)

    def test_post_without_a_user_gets_the_no_user_page_and_writes_nothing(self) -> None:
        body = b"name=Erika&email=erika%40example.org"
        reply = self.request(
            "POST",
            "/add-person",
            [("Content-Type", FORM_TYPE), ("Content-Length", str(len(body)))],
            body,
        )

        self.assert_fixed(reply, 403, FixedPage.NO_USER)
        self.assertEqual(self.query("SELECT count(*) FROM person"), [(0,)])


class IsolationTest(PanelTestCase):
    def test_person_added_by_a_is_shown_to_a_and_not_to_b(self) -> None:
        """Covers AE1."""
        reply = self.post(Form.ADD_PERSON, {"name": "Erika Muster", "email": "erika@example.org"})

        self.assertEqual(reply.status, 303)
        location = reply.header("Location")
        self.assertRegex(location, r"\Aperson\?id=[1-9][0-9]*&done=added\Z")
        page = self.get(f"/{location}")
        self.assertEqual(page.status, 200)
        self.assertIn(b"Erika Muster", page.body)
        self.assertIn(b"erika@example.org", page.body)
        self.assertIn(ui_text.NOTICES[Notice.ADDED].encode(), page.body)
        self.assertIn(b"Erika Muster", self.get("/").body)
        other = self.get("/", USER_B)
        self.assertIn(ui_text.NO_PERSONS.encode(), other.body)
        self.assertNotIn(b"Erika", other.body)
        self.assertEqual(self.query("SELECT owner_user_id FROM person"), [(USER_A,)])

    def test_every_request_of_b_naming_a_ids_answers_like_a_missing_id(self) -> None:
        """Covers AE1, R28: same status, headers and bytes as for an ID that does not exist."""
        self.start(smtp=SMTP)
        self.sync()
        person = str(self.add_person())
        (identity,) = map(str, self.identity_ids(int(person)))
        self.assertEqual(self.post(Form.ADD_REGION, {"person": person, "region": "eu"}).status, 303)
        self.assertGreater(self.drafts(), 0)
        letter = str(add_letter(self.db, int(person), "unknown"))
        before = self.dump()

        def requests(
            person_id: str, identity_id: str, letter_id: str
        ) -> dict[str, Callable[[], Reply]]:
            both = {"person": person_id, "identity": identity_id}
            return {
                "view": lambda: self.get(f"/person?id={person_id}", USER_B),
                Form.ADD_IDENTITY: lambda: self.post(
                    Form.ADD_IDENTITY,
                    {"person": person_id, "kind": "email", "status": "current"}
                    | {"email": "b@example.org"},
                    USER_B,
                ),
                Form.SET_IDENTITY_STATUS: lambda: self.post(
                    Form.SET_IDENTITY_STATUS, both | {"status": "former"}, USER_B
                ),
                Form.DELETE_IDENTITY: lambda: self.post(Form.DELETE_IDENTITY, both, USER_B),
                Form.ADD_REGION: lambda: self.post(
                    Form.ADD_REGION, {"person": person_id, "region": "california"}, USER_B
                ),
                "add-unlisted-region": lambda: self.post(
                    Form.ADD_REGION, {"person": person_id, "region": "atlantis"}, USER_B
                ),
                Form.REMOVE_REGION: lambda: self.post(
                    Form.REMOVE_REGION, {"person": person_id, "region": "eu"}, USER_B
                ),
                Form.DELETE_PERSON: lambda: self.post(
                    Form.DELETE_PERSON, {"person": person_id, "confirm": "yes"}, USER_B
                ),
                "delete-unconfirmed": lambda: self.post(
                    Form.DELETE_PERSON, {"person": person_id}, USER_B
                ),
                Form.RENAME_PERSON: lambda: self.post(
                    Form.RENAME_PERSON, {"person": person_id, "name": "Max Beispiel"}, USER_B
                ),
                "rename-unusable": lambda: self.post(
                    Form.RENAME_PERSON, {"person": person_id, "name": "Max 2"}, USER_B
                ),
                Form.APPROVE_ALL: lambda: self.post(
                    Form.APPROVE_ALL,
                    {"person": person_id, "digest": "0" * 64, "confirm": "yes"},
                    USER_B,
                ),
                "approve-unticked": lambda: self.post(
                    Form.APPROVE_ALL, {"person": person_id, "digest": "0" * 64}, USER_B
                ),
                Form.WITHDRAW_APPROVAL: lambda: self.post(
                    Form.WITHDRAW_APPROVAL, {"person": person_id}, USER_B
                ),
                Form.REQUEUE: lambda: self.post(
                    Form.REQUEUE, {"person": person_id, "letter": letter_id}, USER_B
                ),
                "requeue-own-person-foreign-letter": lambda: self.post(
                    Form.REQUEUE, {"person": own, "letter": letter_id}, USER_B
                ),
            }

        own = str(self.add_person(USER_B, "Max Beispiel"))
        before = self.dump()
        foreign = requests(person, identity, letter)
        missing = requests(MISSING, MISSING, MISSING)
        for name, send in foreign.items():
            with self.subTest(request=name):
                answer = send()
                self.assertEqual(answer, missing[name]())
                self.assert_fixed(answer, 404, FixedPage.NOT_FOUND)
        self.assertEqual(self.dump(), before)


def add_letter(db: str, person_id: int, state: str) -> int:
    """A letter of the person's first request, with that request linked to it."""
    with contextlib.closing(store.connect(db)) as conn, store.transaction(conn):
        request_id, broker = conn.execute(
            "SELECT id, broker_key FROM request WHERE person_id = ? ORDER BY id LIMIT 1",
            (person_id,),
        ).fetchone()
        letter_id = conn.execute(
            "INSERT INTO letter (person_id, broker_key, recipient, sender, laws, reference,"
            " message_id, state, smtp_code, created_at, sent_at)"
            " VALUES (?, ?, 'privacy@broker.example', ?, '[\"gdpr\"]', 'REF0000001',"
            " '<1@mail.example.org>', ?, ?, ?, NULL)",
            (
                person_id,
                broker,
                MAILBOX,
                state,
                "550" if state == "refused" else None,
                store.utc_iso(NOW - timedelta(days=1)),
            ),
        ).lastrowid
        conn.execute(
            "UPDATE request SET status = 'approved', approved_at = ?, letter_id = ?,"
            " approved_recipient = 'privacy@broker.example', approved_text_sha = ?,"
            " approved_broker_sha = ? WHERE id = ?",
            (store.utc_iso(NOW), letter_id, "a" * 64, "b" * 64, request_id),
        )
    return letter_id


SENDING_OFF = f"{ui_text.SENDING_OFF} {ui_text.SENDING_OFF_TEXT}"
"""The status card's last line while the panel runs without SMTP settings."""


class DraftsTest(PanelTestCase):
    def eu_person(self, user: str = USER_A, name: str = "Erika Muster") -> str:
        person = str(self.add_person(user, name))
        reply = self.post(Form.ADD_REGION, {"person": person, "region": "eu"}, user)
        self.assertEqual(reply.status, 303)
        return person

    def rows(self, person: str) -> list[tuple]:
        return self.query("SELECT * FROM request WHERE person_id = ? ORDER BY id", (int(person),))

    def test_adding_eu_leaves_one_draft_per_applicable_broker_with_no_other_form(self) -> None:
        """Covers R12, R27 and AE1.

        In ``eu`` alone every broker has exactly one law (GDPR), so the number of
        drafts equals the number of applicable brokers.
        """
        self.sync()
        person = str(self.add_person())
        self.assertEqual(self.shown_drafts(person)[0], 0)
        with contextlib.closing(store.connect(self.db)) as conn:
            brokers = applicable_entries(["eu"], store.load_current(conn), NOW).brokers
        expected = sum(len(entry.bases) for entry in brokers)
        self.assertEqual(expected, len(brokers))
        self.assertGreater(expected, 0)

        reply = self.post(Form.ADD_REGION, {"person": person, "region": "eu"})

        self.assertEqual(
            (reply.status, reply.header("Location")), (303, f"person?id={person}&done=added")
        )
        count, text, forms = self.shown_drafts(person)
        self.assertEqual((count, forms), (expected, []))
        self.assertIn(f"{len(brokers)} zutreffende Broker", text)
        self.assertIn(ui_text.DRAFTS_FOLLOW_REGIONS, text)
        self.assertEqual(self.drafts(), expected)
        self.assertEqual(
            self.query("SELECT DISTINCT law, status FROM request"), [("gdpr", "draft")]
        )

    def test_removing_eu_deletes_the_drafts_at_once(self) -> None:
        """Covers AE9."""
        self.sync()
        person = self.eu_person()
        self.assertGreater(self.drafts(), 0)

        reply = self.post(Form.REMOVE_REGION, {"person": person, "region": "eu"})

        self.assertEqual(reply.status, 303)
        count, text, forms = self.shown_drafts(person)
        self.assertEqual((count, forms), (0, []))
        self.assertTrue(text.endswith(ui_text.NO_REGION_FOR_DRAFTS + SENDING_OFF), text)
        self.assertEqual(self.drafts(), 0)

    def test_a_region_change_for_one_person_leaves_every_other_person_as_they_were(self) -> None:
        self.sync()
        erika = self.eu_person()
        other = self.eu_person(USER_B, "Max Muster")
        before = self.rows(other)
        self.assertGreater(len(before), 0)

        for form, region in ((Form.ADD_REGION, "california"), (Form.REMOVE_REGION, "eu")):
            reply = self.post(form, {"person": erika, "region": region})
            self.assertEqual(reply.status, 303)

        self.assertEqual(self.rows(other), before)
        self.assertEqual({row[3] for row in self.rows(erika)}, {"ccpa"})

    def test_every_person_scoped_write_derives_for_its_person_afterwards(self) -> None:
        """Covers R27: the derivation follows each write; deleting the person needs none."""
        self.sync()
        with mock.patch.object(requests, "derive_drafts", wraps=requests.derive_drafts) as spy:
            person = str(self.add_person())
            (first,) = self.identity_ids(int(person))
            email = {"kind": "email", "status": "current", "email": "e2@example.org"}
            pair = {"person": person, "identity": str(first)}
            writes = [
                (Form.ADD_IDENTITY, {"person": person} | email),
                (Form.SET_IDENTITY_STATUS, pair | {"status": "former"}),
                (Form.DELETE_IDENTITY, pair),
                (Form.ADD_REGION, {"person": person, "region": "eu"}),
                (Form.REMOVE_REGION, {"person": person, "region": "eu"}),
            ]
            for form, fields in writes:
                with self.subTest(form=form):
                    self.assertEqual(self.post(form, fields).status, 303)
            self.assertEqual(
                self.post(Form.DELETE_PERSON, {"person": person, "confirm": "yes"}).status, 303
            )

        self.assertEqual(
            [call.kwargs["person_id"] for call in spy.call_args_list], [int(person)] * 6
        )
        self.assertEqual({call.kwargs["now"] for call in spy.call_args_list}, {NOW})

    def test_a_busy_database_during_the_derivation_still_answers_the_write(self) -> None:
        """The write stands; the next derivation catches up."""
        calls: list[None] = []
        self.start(
            on_change=lambda: calls.append(None),
            open_database=lambda: _quick(store.connect(self.db)),
        )
        self.sync()
        person = str(self.add_person())
        derive = requests.derive_drafts

        def locked(conn: sqlite3.Connection, **kwargs) -> requests.Derived:
            with contextlib.closing(store.connect(self.db)) as holder:
                holder.execute("BEGIN IMMEDIATE")
                try:
                    return derive(conn, **kwargs)
                finally:
                    holder.execute("ROLLBACK")

        with mock.patch.object(requests, "derive_drafts", locked):
            reply = self.post(Form.ADD_REGION, {"person": person, "region": "eu"})

        self.assertEqual(
            (reply.status, reply.header("Location")), (303, f"person?id={person}&done=added")
        )
        self.assertEqual(self.query("SELECT code FROM person_region"), [("eu",)])
        self.assertEqual((self.drafts(), len(calls)), (0, 2))
        self.assertEqual(self.err.getvalue(), "")
        self.assertEqual(
            self.post(Form.ADD_REGION, {"person": person, "region": "california"}).status, 303
        )
        self.assertEqual(
            {law for (law,) in self.query("SELECT DISTINCT law FROM request")}, {"gdpr", "ccpa"}
        )

    def test_the_draft_forms_are_gone_and_answer_like_an_unknown_form(self) -> None:
        """Covers R27: no form creates or discards drafts any more."""
        self.sync()
        person = self.eu_person()
        before = self.dump()

        def post(path: str) -> Reply:
            token = mint_token(KEY, HaUser(id=USER_A), path)
            body = urllib.parse.urlencode({"csrf": token, "person": person}).encode()
            headers = [
                ("X-Remote-User-Id", USER_A),
                ("Content-Type", FORM_TYPE),
                ("Content-Length", str(len(body))),
            ]
            return self.request("POST", f"/{path}", headers, body)

        unknown = post("no-such-form")
        self.assert_fixed(unknown, 404, FixedPage.NOT_FOUND)
        for path in ("create-drafts", "discard-drafts"):
            with self.subTest(path):
                self.assertEqual(post(path), unknown)
        self.assertEqual(self.dump(), before)

    def test_a_region_without_requests_is_refused_at_the_picker(self) -> None:
        self.sync()
        person = str(self.add_person())

        reply = self.post(Form.ADD_REGION, {"person": person, "region": "uk"})

        self.assertEqual(reply.status, 400)
        self.assertIn("Diese Region steht nicht zur Wahl.", reply.body.decode())
        self.assertEqual(self.query("SELECT code FROM person_region"), [])

    def test_page_says_why_nothing_can_be_drafted(self) -> None:
        unsynced = str(self.add_person(name="Before Sync"))
        before_sync = self.shown_drafts(unsynced)
        self.sync()
        no_region = str(self.add_person(name="No Region"))
        uk_only = str(self.add_person(name="Uk Only"))
        # The panel offers no region outside the first build-out; the CLI still adds one.
        with contextlib.closing(store.connect(self.db)) as conn:
            people.add_region(conn, int(uk_only), "uk", now=NOW)
        cases = {
            "before the first sync": (before_sync, ui_text.REGIONS_AFTER_SYNC),
            "no region": (self.shown_drafts(no_region), ui_text.NO_REGION_FOR_DRAFTS),
            "only uk": (self.shown_drafts(uk_only), "noch keine Anträge (Erstausbau EU/USA)"),
        }
        for name, ((count, text, forms), why) in cases.items():
            with self.subTest(name):
                self.assertEqual((count, forms), (0, []))
                self.assertTrue(text.endswith(why + SENDING_OFF), text)
        self.assertEqual(self.drafts(), 0)


class OnChangeTest(PanelTestCase):
    def test_runs_once_after_each_successful_write_and_never_after_a_refused_one(self) -> None:
        calls: list[None] = []
        self.start(
            on_change=lambda: calls.append(None),
            open_database=lambda: _quick(store.connect(self.db)),
        )
        self.sync()
        person = str(self.add_person())
        self.assertEqual(len(calls), 1)
        first = str(self.identity_ids(int(person))[0])
        email = {"person": person, "kind": "email", "status": "current", "email": "e2@example.org"}
        pair = {"person": person, "identity": first}
        writes = [
            (Form.ADD_IDENTITY, email),
            (Form.ADD_IDENTITY, email),
            (Form.ADD_REGION, {"person": person, "region": "eu"}),
            (Form.ADD_REGION, {"person": person, "region": "eu"}),
            (Form.REMOVE_REGION, {"person": person, "region": "eu"}),
            (Form.SET_IDENTITY_STATUS, pair | {"status": "former"}),
            (Form.DELETE_IDENTITY, pair),
        ]
        for form, fields in writes:
            with self.subTest(form=form, fields=fields):
                before = len(calls)
                self.assertEqual(self.post(form, fields).status, 303)
                self.assertEqual(len(calls), before + 1)

        holder = store.connect(self.db)
        self.addCleanup(holder.close)
        holder.execute("BEGIN IMMEDIATE")
        busy = self.post(Form.ADD_REGION, {"person": person, "region": "eu"})
        holder.execute("ROLLBACK")
        only = str(self.identity_ids(int(person))[0])
        region = {"person": person, "region": "eu"}
        refused = {
            "busy": lambda: busy,
            "missing token": lambda: self.post(Form.ADD_REGION, region, token=None),
            "cross-site": lambda: self.post(
                Form.ADD_REGION, region, headers=[("Sec-Fetch-Site", "cross-site")]
            ),
            "foreign person": lambda: self.post(Form.ADD_REGION, region, USER_B),
            "missing person": lambda: self.post(
                Form.ADD_REGION, {"person": MISSING, "region": "eu"}
            ),
            "field error": lambda: self.post(Form.ADD_PERSON, {"name": "", "email": "x"}),
            "last current mail": lambda: self.post(
                Form.DELETE_IDENTITY, {"person": person, "identity": only}
            ),
            "bad form": lambda: self.post(Form.ADD_REGION, {"person": "0", "region": "eu"}),
            "mailbox test": lambda: self.post(Form.MAILBOX_TEST, {}),
            "view": lambda: self.get(f"/person?id={person}"),
        }
        before = len(calls)
        statuses = {name: send().status for name, send in refused.items()}
        self.assertEqual(
            statuses,
            {
                "busy": 503,
                "missing token": 403,
                "cross-site": 403,
                "foreign person": 404,
                "missing person": 404,
                "field error": 400,
                "last current mail": 400,
                "bad form": 400,
                "mailbox test": 303,
                "view": 200,
            },
        )
        self.assertEqual(len(calls), before)

        self.assertEqual(
            self.post(Form.DELETE_PERSON, {"person": person, "confirm": "yes"}).status, 303
        )
        self.assertEqual(len(calls), before + 1)


class LastCurrentEmailTest(PanelTestCase):
    def test_retiring_or_deleting_the_only_current_mail_is_refused(self) -> None:
        """Covers AE4."""
        person = self.add_person()
        (identity,) = self.identity_ids(person)
        fields = {"person": str(person), "identity": str(identity)}
        attempts = {
            Form.SET_IDENTITY_STATUS: fields | {"status": "former"},
            Form.DELETE_IDENTITY: fields,
        }
        for form, sent in attempts.items():
            with self.subTest(form=form):
                reply = self.post(form, sent)

                self.assertEqual(reply.status, 400)
                parsed = Parsed(reply.body)
                (banner,) = parsed.by_class("banner")
                self.assertEqual(banner.text, ui_text.BANNERS[Banner.LAST_CURRENT_EMAIL])
                (item,) = parsed.by_class("identity")
                self.assertIn("erika@example.org", item.text)
                self.assertIn(ui_text.STATUSES[people.IdentityStatus.CURRENT], item.text)
                self.assertIn(ui_text.UNCONFIRMED, item.text)
        self.assertEqual(
            self.query("SELECT status, verified_at FROM identity"), [("current", None)]
        )


class FormTest(PanelTestCase):
    def test_field_errors_answer_400_with_the_form_refilled_and_escaped(self) -> None:
        reply = self.post(Form.ADD_PERSON, {"name": "<script>x</script>", "email": "not-a-mail"})

        self.assertEqual(reply.status, 400)
        self.assertNotIn(b"<script>", reply.body)
        form = Parsed(reply.body).form(Form.ADD_PERSON)
        self.assertEqual(form.field("name").attrs["value"], "<script>x</script>")
        # Both fields are refused: the name has characters a letter cannot use (R29).
        self.assertEqual(len(form.by_tag("p", **{"class": "field-error"})), 2)
        self.assertEqual(self.query("SELECT count(*) FROM person"), [(0,)])

    def test_field_error_on_a_person_page_refills_that_form(self) -> None:
        person = str(self.add_person())
        reply = self.post(
            Form.ADD_IDENTITY,
            {"person": person, "kind": "phone", "status": "former", "phone": "0301234"},
        )

        self.assertEqual(reply.status, 400)
        form = Parsed(reply.body).form(Form.ADD_IDENTITY, kind="phone")
        self.assertEqual(form.field("phone").attrs["value"], "0301234")
        self.assertEqual(len(self.identity_ids(int(person))), 1)

    def test_each_write_redirects_to_its_page_with_its_notice(self) -> None:
        self.sync()
        person = str(self.add_person())
        email = {"person": person, "kind": "email", "status": "current"}
        steps = [
            (Form.ADD_IDENTITY, email | {"email": "e2@example.org"}, Notice.ADDED),
            (Form.ADD_IDENTITY, email | {"email": "e2@example.org"}, Notice.UNCHANGED),
            (Form.ADD_REGION, {"person": person, "region": "eu"}, Notice.ADDED),
            (Form.ADD_REGION, {"person": person, "region": "eu"}, Notice.UNCHANGED),
            (Form.REMOVE_REGION, {"person": person, "region": "eu"}, Notice.REMOVED),
        ]
        for form, fields, notice in steps:
            with self.subTest(form=form, notice=notice):
                reply = self.post(form, fields)
                self.assertEqual(reply.status, 303)
                self.assertEqual(reply.header("Location"), f"person?id={person}&done={notice}")
        first, second = self.identity_ids(int(person))
        pair = {"person": person, "identity": str(first)}
        for form, fields, notice in [
            (Form.SET_IDENTITY_STATUS, pair | {"status": "former"}, Notice.SAVED),
            (Form.DELETE_IDENTITY, pair, Notice.DELETED),
        ]:
            with self.subTest(form=form):
                reply = self.post(form, fields)
                self.assertEqual(reply.header("Location"), f"person?id={person}&done={notice}")
        self.assertEqual(self.identity_ids(int(person)), [second])

        deleted = self.post(Form.DELETE_PERSON, {"person": person, "confirm": "yes"})
        self.assertEqual((deleted.status, deleted.header("Location")), (303, "./?done=deleted"))
        self.assertIn(ui_text.NOTICES[Notice.DELETED].encode(), self.get("/?done=deleted").body)
        self.assertEqual(self.query("SELECT count(*) FROM person"), [(0,)])

    def test_region_delisted_while_the_form_is_carried_out_is_a_field_error(self) -> None:
        """A sync between the panel's read of the listed places and the write."""
        self.sync()
        person = str(self.add_person())
        fields = {"person": person, "region": "utah"}

        synced = []

        def sync_old_once() -> datetime:
            # The panel reads the clock after parsing the form and before the write. No
            # fixture delists a region the panel offers, so the race marks one removed the
            # way a sync does.
            if not synced:
                synced.append(True)
                with contextlib.closing(store.connect(self.db)) as conn, conn:
                    conn.execute(
                        "UPDATE upstream_record SET removed_run = last_changed_run"
                        " WHERE kind = 'place' AND key = 'utah'"
                    )
            return NOW

        self.start(clock=sync_old_once)
        raced = self.post(Form.ADD_REGION, fields)

        self.assertEqual(raced.status, 400)
        form = Parsed(raced.body).form(Form.ADD_REGION)
        (error,) = form.by_tag("p", **{"class": "field-error"})
        self.assertEqual(error.text, ui_text.PROBLEMS[Problem.NOT_LISTED])
        self.assertEqual(raced.body, self.post(Form.ADD_REGION, fields).body)
        self.assertEqual(self.query("SELECT count(*) FROM person_region"), [(0,)])
        self.assertEqual(self.err.getvalue(), "")

    def test_malformed_body_or_unknown_path_is_refused(self) -> None:
        repeated = self.request(
            "POST",
            "/add-person",
            [
                ("X-Remote-User-Id", USER_A),
                ("Content-Type", FORM_TYPE),
                ("Content-Length", "13"),
            ],
            b"name=a&name=b",
        )
        self.assert_fixed(repeated, 400, FixedPage.BAD_REQUEST)
        self.assert_fixed(self.get("/nowhere"), 404, FixedPage.NOT_FOUND)
        self.assert_fixed(self.post("nowhere", {}), 404, FixedPage.NOT_FOUND)
        self.assert_fixed(self.get("/person?id=01"), 404, FixedPage.NOT_FOUND)
        self.assert_fixed(self.get("/person?id=1&id=1"), 404, FixedPage.NOT_FOUND)


class CsrfTest(PanelTestCase):
    def test_missing_or_foreign_token_gets_the_fixed_forbidden_page(self) -> None:
        other = self.start(key=OTHER_KEY)
        page = Parsed(self.get("/", port=other.server_address[1]).body)
        foreign_token = page.form(Form.ADD_PERSON).value("csrf")
        self.start()
        fields = {"name": "Posted-Name-5e1d", "email": "posted@example.org"}

        for name, token in (("missing", None), ("other key", foreign_token)):
            with self.subTest(token=name):
                reply = self.post(Form.ADD_PERSON, fields, token=token)

                self.assert_fixed(reply, 403, FixedPage.FORBIDDEN)
                self.assertIn(b"Bitte lade die Seite neu", reply.body)
                self.assertNotIn(b"Posted-Name-5e1d", reply.body)
                self.assertNotIn(b"posted@example.org", reply.body)
        self.assertEqual(self.query("SELECT count(*) FROM person"), [(0,)])

    def test_cross_site_post_with_a_valid_token_is_refused(self) -> None:
        fields = {"name": "Erika Muster", "email": "erika@example.org"}
        reply = self.post(Form.ADD_PERSON, fields, headers=[("Sec-Fetch-Site", "cross-site")])

        self.assert_fixed(reply, 403, FixedPage.FORBIDDEN)
        self.assertEqual(self.query("SELECT count(*) FROM person"), [(0,)])
        same = self.post(Form.ADD_PERSON, fields, headers=[("Sec-Fetch-Site", "same-origin")])
        self.assertEqual(same.status, 303)


class BoundsTest(PanelTestCase):
    def post_raw(self, headers: list[tuple[str, str]], body: bytes) -> Reply:
        return self.request("POST", "/add-person", [("X-Remote-User-Id", USER_A), *headers], body)

    def test_post_without_content_length_is_refused(self) -> None:
        reply = self.post_raw([("Content-Type", FORM_TYPE)], b"name=Erika")

        self.assert_fixed(reply, 400, FixedPage.BAD_REQUEST)

    def test_post_over_16_kib_is_refused_before_the_body_is_read(self) -> None:
        """No body is sent: a server waiting for it would time out instead of answering 413."""
        reply = self.post_raw([("Content-Type", FORM_TYPE), ("Content-Length", "16385")], b"")

        self.assert_fixed(reply, 413, FixedPage.BAD_REQUEST)
        self.assertEqual(self.err.getvalue(), "")

    def test_malformed_length_transfer_encoding_or_type_is_refused(self) -> None:
        cases = {
            "signed length": [("Content-Type", FORM_TYPE), ("Content-Length", "+5")],
            "two lengths": [
                ("Content-Type", FORM_TYPE),
                ("Content-Length", "5"),
                ("Content-Length", "5"),
            ],
            "chunked": [
                ("Content-Type", FORM_TYPE),
                ("Transfer-Encoding", "chunked"),
                ("Content-Length", "5"),
            ],
            "json": [("Content-Type", "application/json"), ("Content-Length", "5")],
        }
        for name, headers in cases.items():
            with self.subTest(case=name):
                self.assert_fixed(self.post_raw(headers, b"name="), 400, FixedPage.BAD_REQUEST)
        self.assertEqual(self.query("SELECT count(*) FROM person"), [(0,)])

    def test_oversize_post_carrying_a_second_request_gets_one_response(self) -> None:
        token = mint_token(KEY, HaUser(id=USER_B), Form.ADD_PERSON)
        smuggled_body = f"csrf={token}&name=Smuggled&email=b%40example.org".encode()
        smuggled = (
            b"POST /add-person HTTP/1.0\r\nX-Remote-User-Id: user-b\r\n"
            b"Content-Type: " + FORM_TYPE.encode() + b"\r\n"
            b"Content-Length: " + str(len(smuggled_body)).encode() + b"\r\n\r\n" + smuggled_body
        )
        outer = (
            b"POST /add-person HTTP/1.1\r\nHost: x\r\nX-Remote-User-Id: user-a\r\n"
            b"Content-Type: " + FORM_TYPE.encode() + b"\r\n"
            b"Content-Length: 16385\r\n\r\n"
        )

        received = self.raw(outer + smuggled)

        self.assertEqual(received.count(b"HTTP/1.0 "), 1)
        self.assertTrue(received.startswith(b"HTTP/1.0 413 "))
        self.assertEqual(self.query("SELECT count(*) FROM person"), [(0,)])


class StdlibAnswerTest(PanelTestCase):
    def test_garbage_request_line_and_head_get_the_fixed_page(self) -> None:
        requests = {
            "garbage": (b"GARBAGE LINE WITHOUT SENSE\r\n\r\n", "400"),
            "http/0.9": (b"GET /\r\n", "400"),
            "head": (b"HEAD / HTTP/1.1\r\nHost: x\r\nX-Remote-User-Id: user-a\r\n\r\n", "501"),
        }
        for name, (data, status) in requests.items():
            with self.subTest(request=name):
                status_line, headers, body = split_raw(self.raw(data))

                self.assertEqual(status_line.split(" ")[:2], ["HTTP/1.0", status])
                self.assert_ktd8_headers(headers)
                self.assertEqual(headers["Content-Type"], "text/html; charset=utf-8")
                self.assertEqual(body, ui_pages.fixed_page(FixedPage.BAD_REQUEST))
        self.assertEqual(self.err.getvalue(), "")

    def test_no_request_writes_an_access_log_line(self) -> None:
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            self.get("/")
            self.get("/nowhere")
            self.get("/", None)
            self.raw(b"GARBAGE LINE WITHOUT SENSE\r\n\r\n")
            self.add_person()

        self.assertEqual(stderr.getvalue(), "")
        self.assertEqual(self.err.getvalue(), "")


class HeadersTest(PanelTestCase):
    def test_every_response_carries_the_policy_headers(self) -> None:
        person = self.add_person()
        replies = {
            "overview": self.get("/"),
            "person": self.get(f"/person?id={person}&done=saved"),
            "mailbox": self.get("/mailbox"),
            "style": self.get("/style.css"),
            "not found": self.get(f"/person?id={MISSING}"),
            "no user": self.get("/", None),
            "redirect": self.post(
                Form.ADD_PERSON, {"name": "Max Muster", "email": "max@example.org"}
            ),
            "forbidden": self.post(Form.ADD_PERSON, {}, token=None),
            "bad request": self.post_without_length(),
        }
        for name, reply in replies.items():
            with self.subTest(answer=name):
                self.assert_ktd8_headers(reply.headers)
                self.assertEqual(reply.header("Content-Length"), str(len(reply.body)))

    def post_without_length(self) -> Reply:
        return self.request("POST", "/add-person", [("X-Remote-User-Id", USER_A)], b"x")

    def test_style_sheet_is_the_package_file(self) -> None:
        reply = self.get("/style.css")

        self.assertEqual(reply.status, 200)
        self.assertEqual(reply.header("Content-Type"), "text/css; charset=utf-8")
        expected = (importlib.resources.files("databroker_shield") / "style.css").read_bytes()
        self.assertEqual(reply.body, expected)

    def test_pages_are_utf8_html(self) -> None:
        reply = self.get("/mailbox")

        self.assertEqual(reply.status, 200)
        self.assertEqual(reply.header("Content-Type"), "text/html; charset=utf-8")
        self.assertIn(ui_text.NOT_CONFIGURED.encode(), reply.body)


class ErrorTest(PanelTestCase):
    def test_unexpected_error_in_a_view_logs_one_line_with_its_class_only(self) -> None:
        def broken():
            raise RuntimeError(f"{SENTINEL} {MAILBOX}")

        self.start(open_database=broken)
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            reply = self.get("/")

        self.assert_fixed(reply, 500, FixedPage.ERROR)
        self.assertEqual(self.err.getvalue(), "ui: unexpected RuntimeError\n")
        self.assertEqual(stderr.getvalue(), "")

    def test_database_error_other_than_busy_is_unexpected(self) -> None:
        self.start(
            open_database=lambda: sqlite3.connect(
                f"file:{self.db}?mode=ro", uri=True, autocommit=True
            )
        )

        reply = self.post(Form.ADD_PERSON, {"name": "Erika Muster", "email": "e@example.org"})

        self.assert_fixed(reply, 500, FixedPage.ERROR)
        self.assertEqual(self.err.getvalue(), "ui: unexpected OperationalError\n")

    def test_database_error_other_than_busy_in_the_derivation_is_unexpected(self) -> None:
        """Only a busy database is let pass after a write; any other error is unexpected."""
        self.sync()
        person = str(self.add_person())
        failing = mock.Mock(side_effect=sqlite3.OperationalError("disk I/O error"))

        with mock.patch.object(requests, "derive_drafts", failing):
            reply = self.post(Form.ADD_REGION, {"person": person, "region": "eu"})

        self.assert_fixed(reply, 500, FixedPage.ERROR)
        self.assertEqual(self.err.getvalue(), "ui: unexpected OperationalError\n")
        self.assertEqual(failing.call_count, 1)

    def test_database_error_without_an_sqlite_code_is_unexpected(self) -> None:
        """Not every OperationalError carries ``sqlite_errorcode``; one built in Python lacks it."""

        def broken():
            raise sqlite3.OperationalError(SENTINEL)

        self.start(open_database=broken)

        reply = self.get("/")

        self.assert_fixed(reply, 500, FixedPage.ERROR)
        self.assertEqual(self.err.getvalue(), "ui: unexpected OperationalError\n")

    def test_error_outside_an_answer_logs_one_line_without_a_traceback(self) -> None:
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            try:
                raise BrokenPipeError(SENTINEL)
            except BrokenPipeError:
                self.server.handle_error(None, ("127.0.0.1", 1))

        self.assertEqual(self.err.getvalue(), "ui: unexpected BrokenPipeError\n")
        self.assertEqual(stderr.getvalue(), "")


def _quick(conn: sqlite3.Connection) -> sqlite3.Connection:
    conn.execute("PRAGMA busy_timeout = 50")
    return conn


class BusyTest(PanelTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.start(open_database=lambda: _quick(store.connect(self.db)))

    def test_write_while_another_connection_holds_the_lock_answers_503_with_the_form(self) -> None:
        holder = store.connect(self.db)
        self.addCleanup(holder.close)
        holder.execute("BEGIN IMMEDIATE")

        reply = self.post(Form.ADD_PERSON, {"name": "Erika Muster", "email": "e@example.org"})

        self.assertEqual(reply.status, 503)
        parsed = Parsed(reply.body)
        (banner,) = parsed.by_class("banner")
        self.assertEqual(banner.text, ui_text.BUSY)
        form = parsed.form(Form.ADD_PERSON)
        self.assertEqual(form.field("name").attrs["value"], "Erika Muster")
        self.assertEqual(form.field("email").attrs["value"], "e@example.org")
        # Reading the numbers never waits for the writer: the statistics stay on the page.
        self.assertIn(ui_text.STATISTICS_HEADING, [h.text for h in parsed.by_tag("h2")])
        holder.execute("ROLLBACK")
        self.assertEqual(self.query("SELECT count(*) FROM person"), [(0,)])
        self.assertEqual(self.err.getvalue(), "")

    def test_request_while_the_database_is_locked_exclusively_gets_the_retry_page(self) -> None:
        holder = sqlite3.connect(self.db, autocommit=True)
        self.addCleanup(holder.close)
        holder.execute("PRAGMA locking_mode = EXCLUSIVE")
        holder.execute("BEGIN EXCLUSIVE")
        # store.connect would wait its own 5 s in the WAL pragma before the read is tried.
        self.start(open_database=lambda: sqlite3.connect(self.db, autocommit=True, timeout=0.05))

        self.assert_fixed(self.get("/"), 503, FixedPage.RETRY)
        self.assertEqual(self.err.getvalue(), "")


def _gmail() -> list[FakeFolder]:
    return [
        FakeFolder("INBOX", "\\HasNoChildren", []),
        FakeFolder('"[Gmail]/All Mail"', "\\All \\HasNoChildren", []),
        FakeFolder('"[Gmail]/Spam"', "\\HasNoChildren \\Junk", []),
    ]


class MailboxTest(PanelTestCase):
    def start_with_mailbox(
        self, before=None, panel: dict | None = None, **behaviour
    ) -> tuple[Connector, Clock]:
        imap = FakeImapServer(_gmail(), Behaviour(**behaviour)).start()
        self.addCleanup(imap.stop)
        connector, clock = Connector(before), Clock()
        settings = MailboxSettings(
            host="127.0.0.1",
            port=imap.port,
            user=IMAP_USER,
            password=Secret(SENTINEL),
            address=MAILBOX,
        )
        self.start(mailbox=settings, imap_factory=connector, clock=clock, **(panel or {}))
        return connector, clock

    def test_test_redirects_and_the_page_shows_the_stored_result_without_a_new_test(self) -> None:
        connector, clock = self.start_with_mailbox()

        reply = self.post(Form.MAILBOX_TEST, {})

        self.assertEqual((reply.status, reply.header("Location")), (303, "mailbox?done=test-run"))
        for _ in range(2):
            page = self.get("/mailbox?done=test-run")
            self.assertEqual(page.status, 200)
            self.assertIn(b"Verbindung erfolgreich. Gefundene Ordner: Hauptordner, Spam", page.body)
        self.assertEqual(connector.calls, 1)
        clock.now += timedelta(seconds=10)
        cooling = self.post(Form.MAILBOX_TEST, {})
        self.assertEqual(cooling.header("Location"), "mailbox?done=cooling")
        self.assertEqual(connector.calls, 1)

    def test_refused_login_blocks_the_next_test_and_the_password_never_leaks(self) -> None:
        """Covers AE3."""
        connector, clock = self.start_with_mailbox(refuse_login=True)
        replies = [self.post(Form.MAILBOX_TEST, {})]
        replies.append(self.get("/mailbox?done=test-run"))
        clock.now += timedelta(minutes=5)
        replies.append(self.post(Form.MAILBOX_TEST, {}))
        replies.append(self.get("/mailbox?done=blocked"))

        self.assertEqual(replies[0].header("Location"), "mailbox?done=test-run")
        self.assertIn(b"Anmeldung vom Mailserver abgelehnt", replies[1].body)
        self.assertEqual(replies[2].header("Location"), "mailbox?done=blocked")
        self.assertIn(ui_text.NOTICES[Notice.BLOCKED].encode(), replies[3].body)
        self.assertEqual(connector.calls, 1)
        for reply in replies:
            for secret in (SENTINEL, IMAP_USER, MAILBOX):
                self.assertNotIn(secret, reply.text())
        self.assertEqual(self.err.getvalue(), "")
        for path in self.tmp.glob("test.sqlite3*"):
            with self.subTest(path=path.name):
                self.assertNotIn(SENTINEL.encode(), path.read_bytes())

    def test_test_while_another_runs_redirects_to_the_busy_notice(self) -> None:
        entered, release = threading.Event(), threading.Event()

        def hold() -> None:
            entered.set()
            release.wait(timeout=5)

        connector, _ = self.start_with_mailbox(before=hold)
        first: list[Reply] = []
        running = threading.Thread(target=lambda: first.append(self.post(Form.MAILBOX_TEST, {})))
        running.start()
        self.addCleanup(running.join, 5)
        self.addCleanup(release.set)
        self.assertTrue(entered.wait(timeout=5))

        busy = self.post(Form.MAILBOX_TEST, {})
        release.set()
        running.join(5)

        self.assertEqual((busy.status, busy.header("Location")), (303, "mailbox?done=busy"))
        page = self.get("/mailbox?done=busy")
        self.assertIn(ui_text.NOTICES[Notice.BUSY].encode(), page.body)
        self.assertEqual([reply.header("Location") for reply in first], ["mailbox?done=test-run"])
        self.assertEqual(connector.calls, 1)
        self.assertEqual(self.err.getvalue(), "")

    def test_the_test_logs_in_to_smtp_and_a_refused_login_stops_the_sender(self) -> None:
        logins: list[SmtpSettings] = []
        refused = threading.Event()

        def smtp_login(settings: SmtpSettings) -> LoginRefused:
            logins.append(settings)
            return LoginRefused()

        self.start_with_mailbox(
            panel={"smtp": SMTP, "smtp_login": smtp_login, "login_refused": refused}
        )

        reply = self.post(Form.MAILBOX_TEST, {})

        self.assertEqual(reply.header("Location"), "mailbox?done=test-run")
        self.assertEqual(logins, [SMTP])
        self.assertTrue(refused.is_set())

    def test_a_login_the_sender_saw_refused_blocks_the_test_and_shows_on_the_page(self) -> None:
        refused = threading.Event()
        refused.set()
        connector, _ = self.start_with_mailbox(panel={"smtp": SMTP, "login_refused": refused})

        reply = self.post(Form.MAILBOX_TEST, {})
        page = Parsed(self.get("/mailbox").body)

        self.assertEqual(reply.header("Location"), "mailbox?done=blocked")
        self.assertEqual(connector.calls, 0)
        self.assertIn(ui_text.BLOCKED_UNTIL_RESTART, page.text)
        self.assertEqual(page.forms_to("mailbox-test"), [])
        (line,) = page.by_class("sending")
        self.assertEqual(line.text, f"{ui_text.SENDING_BLOCKED} {ui_text.SENDING_BLOCKED_TEXT}")

    def test_test_without_a_mailbox_returns_to_the_page(self) -> None:
        reply = self.post(Form.MAILBOX_TEST, {})

        self.assertEqual((reply.status, reply.header("Location")), (303, "mailbox"))


SMTP = SmtpSettings(
    host="smtp.test",
    port=465,
    security=SmtpSecurity.IMPLICIT_TLS,
    user=IMAP_USER,
    password=Secret(SENTINEL),
    address=MAILBOX,
    daily_limit=100,
)
CODE = "468024"


class ConfirmationTest(PanelTestCase):
    """Covers AE1, AE2, AE3 (part), R1-R5, R21 through the panel."""

    def setUp(self) -> None:
        super().setUp()
        self.calls: list[None] = []
        self.clock = Clock()
        self.clock.now = NOW
        self.start(smtp=SMTP, clock=self.clock, on_change=lambda: self.calls.append(None))
        self.person = self.add_person()
        (self.identity,) = self.identity_ids(self.person)
        self.replies: list[Reply] = []

    def fields(self, **extra: str) -> dict[str, str]:
        return {"person": str(self.person), "identity": str(self.identity)} | extra

    def ask(self, user: str = USER_A) -> Reply:
        reply = self.post(Form.REQUEST_CODE, self.fields(), user)
        self.replies.append(reply)
        return reply

    def enter(self, code: str, user: str = USER_A) -> Reply:
        reply = self.post(Form.CONFIRM_CODE, self.fields(code=code), user)
        self.replies.append(reply)
        return reply

    def page(self) -> Reply:
        reply = self.get(f"/person?id={self.person}")
        self.replies.append(reply)
        return reply

    def send(self) -> None:
        """What the sender does with the queued code, with a fixed code."""
        with contextlib.closing(store.connect(self.db)) as conn, store.transaction(conn):
            mail = confirmation.code_to_send(
                conn, now=self.clock(), new_code=lambda: confirmation.Code(CODE)
            )
            confirmation.record_code_sent(conn, mail, key=CODE_KEY, now=self.clock())

    def banner(self, reply: Reply) -> str:
        (banner,) = Parsed(reply.body).by_class("banner")
        return banner.text

    def codes(self) -> list[tuple]:
        return self.query("SELECT identity_id, state, attempts_left FROM email_code")

    def verified_at(self) -> str | None:
        return self.query("SELECT verified_at FROM identity WHERE id = ?", (self.identity,))[0][0]

    def test_an_owner_confirms_an_address_with_the_mailed_code(self) -> None:
        self.assertEqual(len(Parsed(self.page().body).forms_to("request-code")), 1)

        asked = self.ask()
        self.assertEqual(asked.status, 303)
        self.assertEqual(asked.header("Location"), f"person?id={self.person}&done=code-queued")
        self.assertEqual(self.codes(), [(self.identity, "queued", 5)])
        self.assertIn("Code wird gesendet", Parsed(self.page().body).text)
        self.send()
        shown = Parsed(self.page().body)
        self.assertEqual(len(shown.forms_to("confirm-code")), 1)

        wrong = self.enter("135791")
        self.assertEqual(wrong.status, 400)
        self.assertEqual(
            self.banner(wrong), "Der Code stimmt nicht. Nach fünf falschen Eingaben verfällt er."
        )
        self.assertEqual(self.codes(), [(self.identity, "sent", 4)])
        self.assertEqual(len(self.calls), 2)
        right = self.enter(CODE)
        self.assertEqual(right.status, 303)
        self.assertEqual(right.header("Location"), f"person?id={self.person}&done=confirmed")
        self.assertEqual(self.verified_at(), NOW.isoformat())
        self.assertEqual(self.codes(), [])
        self.assertEqual(len(self.calls), 3)
        self.assertIn("bestätigt – geschützt", Parsed(self.page().body).text)

    def test_no_answer_shows_the_code_its_mac_or_the_password(self) -> None:
        self.ask()
        self.send()
        (mac,) = self.query("SELECT mac FROM email_code")[0]
        self.page()
        self.enter("12345")
        self.enter("135791")
        self.enter(CODE)
        self.page()

        for reply in self.replies:
            for secret in (CODE, mac, SENTINEL):
                with self.subTest(status=reply.status, secret=secret):
                    self.assertNotIn(secret, reply.text())
        self.assertEqual(self.err.getvalue(), "")

    def test_a_code_that_is_no_six_digits_is_a_field_error_that_echoes_nothing(self) -> None:
        self.ask()
        self.send()

        reply = self.enter("1234567")

        self.assertEqual(reply.status, 400)
        field = Parsed(reply.body).form("confirm-code").field("code")
        self.assertNotIn("value", field.attrs)
        self.assertNotIn("1234567", reply.text())
        self.assertEqual(self.codes(), [(self.identity, "sent", 5)])

    def test_refused_requests_and_entries_say_why_on_the_page(self) -> None:
        self.ask()
        self.assertEqual(self.banner(self.enter(CODE)), ui_text.BANNERS[Banner.NO_CODE])
        self.send()
        too_soon = self.ask()
        self.assertEqual(too_soon.status, 400)
        self.assertEqual(self.banner(too_soon), ui_text.BANNERS[Banner.CODE_TOO_SOON])
        self.clock.now = NOW + timedelta(hours=24)
        self.assertEqual(self.banner(self.enter(CODE)), ui_text.BANNERS[Banner.CODE_EXPIRED])
        self.assertEqual(self.codes(), [])
        self.assertEqual(len(self.calls), 2)

    def test_every_refusal_and_entry_has_its_own_banner(self) -> None:
        self.assertEqual(
            ingress._CODE_BANNERS,
            {
                confirmation.Refusal.WORK_MAILBOX: Banner.CODE_WORK_MAILBOX,
                confirmation.Refusal.TOO_SOON: Banner.CODE_TOO_SOON,
                confirmation.Refusal.OWNER_LIMIT: Banner.CODE_LIMIT,
                confirmation.Refusal.ADDRESS_LIMIT: Banner.CODE_LIMIT,
                confirmation.Entry.WRONG: Banner.CODE_WRONG,
                confirmation.Entry.EXPIRED: Banner.CODE_EXPIRED,
                confirmation.Entry.NO_CODE: Banner.NO_CODE,
            },
        )

    def test_the_work_mailbox_address_is_refused_before_anything_is_queued(self) -> None:
        """Covers AE2."""
        added = {"person": str(self.person), "kind": "email", "status": "current"}
        self.post(Form.ADD_IDENTITY, added | {"email": MAILBOX.upper()})
        self.identity = self.identity_ids(self.person)[1]

        reply = self.ask()

        self.assertEqual(reply.status, 400)
        self.assertEqual(self.banner(reply), ui_text.BANNERS[Banner.CODE_WORK_MAILBOX])
        self.assertEqual(self.codes(), [])

    def test_another_owner_asks_and_enters_like_for_a_missing_address(self) -> None:
        self.ask()
        self.send()
        calls = len(self.calls)

        for reply in (self.ask(USER_B), self.enter(CODE, USER_B)):
            with self.subTest(reply=reply):
                self.assertEqual(reply.status, 404)
                self.assertEqual(reply.body, ui_pages.fixed_page(FixedPage.NOT_FOUND))
        self.assertEqual(self.codes(), [(self.identity, "sent", 5)])
        self.assertIsNone(self.verified_at())
        self.assertEqual(len(self.calls), calls)

    def test_without_smtp_settings_no_code_is_offered_or_queued(self) -> None:
        """Covers AE3 (part), R21."""
        self.start(smtp=None, on_change=lambda: self.calls.append(None))
        calls = len(self.calls)

        page = Parsed(self.page().body)
        reply = self.ask()

        self.assertEqual(page.forms_to("request-code"), [])
        self.assertIn(ui_text.SENDING_MISSING, page.text)
        self.assertEqual(reply.status, 400)
        self.assertEqual(reply.body, ui_pages.fixed_page(FixedPage.BAD_REQUEST))
        self.assertEqual(self.codes(), [])
        self.assertEqual(len(self.calls), calls)


EU_BROKERS = 807
SENDABLE = 782


def card_text(parsed: Parsed, heading: str) -> str:
    (section,) = [e for e in parsed.by_tag("section") if e.text.startswith(heading)]
    return section.text


class ApprovalTest(PanelTestCase):
    """Covers R8, R9, R11, R28, AE3, AE6 through the panel."""

    def setUp(self) -> None:
        super().setUp()
        self.calls: list[None] = []
        self.start(smtp=SMTP, on_change=lambda: self.calls.append(None))
        self.sync()
        self.person = str(self.add_person())
        self.assertEqual(
            self.post(Form.ADD_REGION, {"person": self.person, "region": "eu"}).status, 303
        )
        self.query_write("UPDATE identity SET verified_at = ?", (store.utc_iso(NOW),))

    def query_write(self, sql: str, params: tuple = ()) -> None:
        with contextlib.closing(store.connect(self.db)) as conn, store.transaction(conn):
            conn.execute(sql, params)

    def page(self) -> Parsed:
        reply = self.get(f"/person?id={self.person}")
        self.assertEqual(reply.status, 200)
        return Parsed(reply.body)

    def approve(self, digest: str | None = None, **extra: str) -> Reply:
        if digest is None:
            digest = self.page().form("approve-all").value("digest")
        fields = {"person": self.person, "digest": digest, "confirm": "yes"} | extra
        return self.post(Form.APPROVE_ALL, fields)

    def statuses(self) -> dict[str, int]:
        rows = self.query("SELECT status, count(*) FROM request GROUP BY status")
        return dict(rows)

    def test_the_page_shows_every_letter_and_broker_and_approving_takes_what_it_showed(
        self,
    ) -> None:
        """Covers AE3: 807 brokers listed, 782 with an address, about 9 days at 100 a day."""
        page = self.page()

        self.assertEqual(len(page.by_class("broker")), EU_BROKERS)
        self.assertEqual(len(page.by_class("letter")), 1)
        (dialog,) = [e for e in page.elements if e.attrs.get("id") == "approve-all"]
        self.assertIn(f"{SENDABLE} Briefe, beim Tageslimit ≈ 9 Tage", dialog.text)
        self.assertIn("25 Entwürfe: nur per Formular, keine Mail-Adresse", dialog.text)
        for absent in ("REF", "Message-ID", SENTINEL):
            self.assertNotIn(absent, page.text)
        calls = len(self.calls)

        reply = self.approve()

        self.assertEqual(
            (reply.status, reply.header("Location")),
            (303, f"person?id={self.person}&done={Notice.APPROVED}"),
        )
        self.assertEqual(self.statuses(), {"approved": SENDABLE, "draft": EU_BROKERS - SENDABLE})
        self.assertEqual(len(self.calls), calls + 1)
        after = self.page()
        self.assertIn(f"{SENDABLE} freigegeben", after.text)
        self.assertEqual(after.forms_to("approve-all"), [])
        self.assertEqual(len(after.forms_to("withdraw-approval")), 1)

    def test_a_second_click_on_the_same_page_changes_nothing(self) -> None:
        digest = self.page().form("approve-all").value("digest")
        self.assertEqual(self.approve(digest).status, 303)
        before = self.dump()

        reply = self.approve(digest)

        self.assertEqual(
            reply.header("Location"), f"person?id={self.person}&done={Notice.APPROVAL_UNCHANGED}"
        )
        self.assertEqual(self.dump(), before)

    def test_without_the_tick_the_dialog_comes_back_with_its_error(self) -> None:
        digest = self.page().form("approve-all").value("digest")
        calls = len(self.calls)

        reply = self.post(Form.APPROVE_ALL, {"person": self.person, "digest": digest})

        self.assertEqual(reply.status, 400)
        form = Parsed(reply.body).form("approve-all")
        self.assertEqual(form.field("confirm").attrs["aria-invalid"], "true")
        self.assertEqual(self.statuses(), {"draft": EU_BROKERS})
        self.assertEqual(len(self.calls), calls)

    def test_data_changed_since_the_page_shows_the_banner_and_approves_nothing(self) -> None:
        """Covers R9: what was approved is what was shown."""
        digest = self.page().form("approve-all").value("digest")
        self.query_write("UPDATE person SET display_name = 'Erika Beispiel'")
        calls = len(self.calls)

        reply = self.approve(digest)

        self.assertEqual(reply.status, 400)
        (banner,) = Parsed(reply.body).by_class("banner")
        self.assertEqual(banner.text, ui_text.BANNERS[Banner.DATA_CHANGED])
        self.assertEqual(self.statuses(), {"draft": EU_BROKERS})
        self.assertEqual(len(self.calls), calls + 1, "the kept derivation reaches the sensors")

    def test_withdrawing_returns_the_approved_requests_to_drafts(self) -> None:
        """Covers AE6."""
        self.assertEqual(self.approve().status, 303)

        reply = self.post(Form.WITHDRAW_APPROVAL, {"person": self.person})

        self.assertEqual(
            reply.header("Location"), f"person?id={self.person}&done={Notice.WITHDRAWN}"
        )
        self.assertEqual(self.statuses(), {"draft": EU_BROKERS})
        self.assertEqual(len(self.page().forms_to("withdraw-approval")), 0)

    def test_withdrawing_while_a_letter_is_handed_over_says_so(self) -> None:
        self.assertEqual(self.approve().status, 303)
        add_letter(self.db, int(self.person), "sending")

        reply = self.post(Form.WITHDRAW_APPROVAL, {"person": self.person})

        self.assertEqual(
            reply.header("Location"),
            f"person?id={self.person}&done={Notice.WITHDRAWN_IN_TRANSIT}",
        )
        self.assertEqual(self.statuses(), {"approved": 1, "draft": EU_BROKERS - 1})

    def test_a_letter_of_unknown_delivery_can_be_sent_again(self) -> None:
        letter = add_letter(self.db, int(self.person), "unknown")
        page = self.page()
        self.assertIn(ui_text.DUPLICATE_HINT, page.text)

        reply = self.post(Form.REQUEUE, {"person": self.person, "letter": str(letter)})

        self.assertEqual(
            reply.header("Location"), f"person?id={self.person}&done={Notice.REQUEUED}"
        )
        self.assertEqual(
            self.query("SELECT state FROM letter WHERE id = ?", (letter,)), [("superseded",)]
        )
        self.assertEqual(
            self.query("SELECT count(*) FROM request WHERE letter_id IS NOT NULL"), [(0,)]
        )
        self.assertEqual(self.page().by_class("letter-row"), [])

    def test_a_letter_withdrawn_in_transit_is_not_sent_again_and_the_page_says_so(self) -> None:
        """R8, R11: no notice claims a resend that waits for a new approval."""
        self.assertEqual(self.approve().status, 303)
        letter = add_letter(self.db, int(self.person), "sending")
        self.post(Form.WITHDRAW_APPROVAL, {"person": self.person})
        # What the sender records for an Unknown outcome.
        self.query_write("UPDATE letter SET state = 'unknown' WHERE id = ?", (letter,))

        reply = self.post(Form.REQUEUE, {"person": self.person, "letter": str(letter)})

        self.assertEqual(self.statuses(), {"draft": EU_BROKERS})
        self.assertEqual(
            reply.header("Location"),
            f"person?id={self.person}&done={Notice.REQUEUE_NEEDS_APPROVAL}",
        )

    def test_without_smtp_settings_nothing_is_approved_or_requeued(self) -> None:
        """Covers R21."""
        digest = self.page().form("approve-all").value("digest")
        letter = add_letter(self.db, int(self.person), "refused")
        self.start(smtp=None, on_change=lambda: self.calls.append(None))
        before = self.dump()
        calls = len(self.calls)

        page = self.page()
        approve = self.approve(digest)
        requeue = self.post(Form.REQUEUE, {"person": self.person, "letter": str(letter)})

        self.assertEqual(page.forms_to("approve-all"), [])
        self.assertEqual(len(page.by_class("letter-row")), 1)
        self.assertEqual(page.forms_to("requeue-letter"), [])
        self.assertIn(ui_text.SENDING_OFF_TEXT, page.text)
        for reply in (approve, requeue):
            self.assertEqual(reply.body, ui_pages.fixed_page(FixedPage.BAD_REQUEST))
        self.assertEqual(self.dump(), before)
        self.assertEqual(len(self.calls), calls)

    def test_a_stored_name_a_letter_cannot_use_holds_the_drafts_until_renamed(self) -> None:
        """Covers AE10: a legacy name loads, says why, and a rename makes the drafts sendable."""
        self.query_write("UPDATE person SET display_name = 'Erika (alt)'")
        rows = self.query("SELECT * FROM request ORDER BY id")

        held = self.page()

        self.assertIn(
            ui_text.held(Hold.NAME_NOT_USABLE, EU_BROKERS), card_text(held, ui_text.STATUS_HEADING)
        )
        self.assertEqual(held.forms_to("approve-all"), [])
        self.assertEqual(held.form("rename-person").field("name").attrs["value"], "Erika (alt)")
        reply = self.post(Form.RENAME_PERSON, {"person": self.person, "name": "Erika Muster"})
        self.assertEqual(reply.status, 303)
        renamed = self.page()
        self.assertEqual(self.query("SELECT * FROM request ORDER BY id"), rows)
        self.assertEqual(len(renamed.forms_to("approve-all")), 1)
        (preview,) = renamed.by_class("letter")
        self.assertIn("Erika Muster", preview.text)
        self.assertNotIn("Erika (alt)", renamed.text)

    def test_a_pause_shows_on_the_person_and_the_mailbox_page(self) -> None:
        """Covers R16."""
        until = NOW + timedelta(hours=3)
        self.query_write(
            "INSERT INTO send_pause (id, until, reason) VALUES (1, ?, 'quota')",
            (store.utc_iso(until),),
        )
        wanted = f"{ui_text.SENDING_PAUSED} {ui_text.paused_until(until, PauseReason.QUOTA)}"

        person = self.page()
        mailbox = Parsed(self.get("/mailbox").body)

        self.assertEqual(person.by_class("sending")[0].text, wanted)
        (line,) = mailbox.by_class("sending")
        self.assertEqual(line.text, wanted)

    def sent_letter(self, outcome: str, deadline_at: datetime, **times: datetime) -> int:
        """The person's first request in a letter that went out, with its outcome row."""
        letter = add_letter(self.db, int(self.person), "sending")
        self.query_write(
            "UPDATE letter SET state = 'sent', sent_at = ? WHERE id = ?",
            (store.utc_iso(NOW - timedelta(days=40)), letter),
        )
        self.query_write("UPDATE request SET status = 'sent' WHERE letter_id = ?", (letter,))
        self.query_write(
            "INSERT INTO outcome (letter_id, state, deadline_at, rebutted_at, reminded_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                letter,
                outcome,
                store.utc_iso(deadline_at),
                *(
                    None if times.get(name) is None else store.utc_iso(times[name])
                    for name in ("rebutted_at", "reminded_at")
                ),
            ),
        )
        return letter

    def broker_name(self, letter: int) -> str:
        ((key,),) = self.query("SELECT broker_key FROM letter WHERE id = ?", (letter,))
        with contextlib.closing(store.connect(self.db)) as conn:
            brokers = active_fields(store.load_current(conn), RecordKind.BROKER)
        return brokers[key]["name"]

    def test_a_sent_letter_shows_its_outcome_and_never_its_reference_or_reply(self) -> None:
        """Covers R18, R22."""
        letter = self.sent_letter(
            "reminded", NOW - timedelta(days=20), reminded_at=NOW - timedelta(days=5)
        )
        reply_key = "c" * 64
        self.query_write(
            "INSERT INTO reply (id_sha, letter_id, class, folder_role, received_at)"
            " VALUES (?, ?, 'answered', 'main', ?)",
            (reply_key, letter, store.utc_iso(NOW - timedelta(days=30))),
        )

        reply = self.get(f"/person?id={self.person}")
        page = Parsed(reply.body)

        (row,) = page.by_class("outcome")
        self.assertEqual(
            row.text,
            f"{self.broker_name(letter)}erinnertFrist bis 27.11.2026ohne Ergebnis am 26.12.2026",
        )
        (fold,) = page.by_class("outcomes")
        self.assertTrue(fold.text.startswith("überfällig (1)"), fold.text)
        self.assertIn(row.text, card_text(page, ui_text.LETTERS_HEADING))
        for absent in ("REF0000001", "1@mail.example.org", reply_key):
            self.assertNotIn(absent, reply.body.decode())

    def refused(self, letter: int, kind: str, queued_at: datetime) -> None:
        self.query_write(
            "INSERT INTO followup (letter_id, kind, state, message_id, created_at)"
            " VALUES (?, ?, 'refused', ?, ?)",
            (letter, kind, f"<{kind}@mail.example.org>", store.utc_iso(queued_at)),
        )

    def test_a_refused_rebuttal_shows_the_reminder_as_next_step(self) -> None:
        letter = self.sent_letter("demand", NOW + timedelta(days=10))
        self.refused(letter, "rebuttal", NOW - timedelta(days=1))

        (row,) = self.page().by_class("outcome")

        self.assertTrue(row.text.endswith("Erinnerung am 28.12.2026"), row.text)

    def test_a_refused_reminder_shows_no_result_14_days_after_it_was_queued(self) -> None:
        letter = self.sent_letter("waiting", NOW - timedelta(days=3))
        self.refused(letter, "reminder", NOW - timedelta(days=2))

        (row,) = self.page().by_class("outcome")

        self.assertTrue(row.text.endswith("ohne Ergebnis am 29.12.2026"), row.text)

    def test_a_waiting_next_round_counts_in_the_attention_tile(self) -> None:
        """Covers R15: the tile counts the round as the sensor does, and names no broker."""
        letter = self.sent_letter("deleted", NOW + timedelta(days=10))
        ((sent_request,),) = self.query("SELECT id FROM request WHERE letter_id = ?", (letter,))
        ((draft,),) = self.query(
            "SELECT id FROM request WHERE status = 'draft' ORDER BY id LIMIT 1"
        )
        self.query_write(
            "UPDATE request SET round = 2, previous_id = ? WHERE id = ?", (sent_request, draft)
        )
        with contextlib.closing(store.connect(self.db)) as conn:
            expected = approval.attention_counts(conn)[int(self.person)]

        page = self.page()

        self.assertEqual(expected, 1)
        self.assertIn(f"1 {ui_text.STAT_ATTENTION}", [s.text for s in page.by_class("stat")])
        (row,) = page.by_class("letter-row")
        self.assertTrue(row.text.startswith(f"Neue Runde{ui_text.ROUND_WAITING}"), row.text)

    def test_with_the_continuation_off_and_nothing_open_the_owner_switches_it_on(self) -> None:
        """Covers R16: the approval form takes the page's digest and only sets the switch."""
        self.assertEqual(self.approve().status, 303)
        self.sent_letter("waiting", NOW + timedelta(days=10))
        self.post(Form.WITHDRAW_APPROVAL, {"person": self.person})
        self.post(Form.REMOVE_REGION, {"person": self.person, "region": "eu"})
        self.assertEqual(self.statuses(), {"sent": 1})

        paused = self.page()

        (line,) = paused.by_class("continuation")
        self.assertTrue(line.text.startswith(ui_text.CONTINUATION_OFF), line.text)
        self.assertIn(ui_text.RESUME_BUTTON, card_text(paused, ui_text.LETTERS_HEADING))

        reply = self.approve()

        self.assertEqual(
            reply.header("Location"), f"person?id={self.person}&done={Notice.APPROVAL_UNCHANGED}"
        )
        self.assertEqual(self.query("SELECT continue_approval FROM person"), [(1,)])
        resumed = self.page()
        (line,) = resumed.by_class("continuation")
        self.assertTrue(line.text.startswith(ui_text.CONTINUATION_ON), line.text)
        self.assertEqual(resumed.forms_to("approve-all"), [])
        self.assertEqual(len(resumed.forms_to("withdraw-approval")), 1)


class StatisticsTest(PanelTestCase):
    """Covers R21: the overview shows the numbers the sensors show."""

    def test_the_overview_reads_the_metrics_the_sensors_publish(self) -> None:
        self.assertIn(ui_text.NO_LETTERS_SENT, Parsed(self.get("/").body).text)
        with contextlib.closing(store.connect(self.db)) as conn, store.transaction(conn):
            conn.executemany(
                "INSERT INTO metric_total (name, value) VALUES (?, ?)",
                [("letters_sent", 3), ("answered", 2), ("deleted", 1), ("reminders_sent", 1)],
            )
        with contextlib.closing(store.connect(self.db)) as conn:
            values = ha_store.read_metrics(conn, NOW).values

        page = Parsed(self.get("/").body)

        tiles = [s.text for s in page.by_class("stat")]
        self.assertEqual(
            tiles,
            [
                f"{ui_text.metric_value(metric, values[metric])} {ui_text.METRIC_LABELS[metric]}"
                for metric in (
                    Counter.ANSWERED,
                    Counter.DELETED,
                    Gauge.OVERDUE,
                    Gauge.ANSWER_RATE,
                    Gauge.MEDIAN_DAYS_TO_ANSWER,
                    Tally.LETTERS_SENT,
                    Counter.NO_DATA,
                    Counter.REFUSED,
                    Counter.UNDELIVERABLE,
                    Tally.REMINDERS_SENT,
                )
            ],
        )
        self.assertEqual(tiles[:3], ["2 geantwortet", "1 gelöscht", "– überfällig"])


class LoginBlockTest(PanelTestCase):
    def test_a_refused_login_shows_on_the_person_page_and_hides_the_pause(self) -> None:
        """Covers R16: the block stops sending until the app restarts."""
        refused = threading.Event()
        refused.set()
        self.start(smtp=SMTP, login_refused=refused)
        with contextlib.closing(store.connect(self.db)) as conn:
            person_id = people.add_owned_person(
                conn,
                people.parse_ha_user([USER_A]),
                "Erika Muster",
                people.parse_email("erika@example.org"),
                now=NOW,
            )
            conn.execute(
                "INSERT INTO send_pause (id, until, reason) VALUES (1, ?, 'quota')",
                (store.utc_iso(NOW + timedelta(hours=3)),),
            )

        page = Parsed(self.get(f"/person?id={person_id}").body)

        wanted = f"{ui_text.SENDING_BLOCKED} {ui_text.SENDING_BLOCKED_TEXT}"
        self.assertEqual([line.text for line in page.by_class("sending")], [wanted, wanted])


class RenameTest(PanelTestCase):
    """Covers R29, AE10 through the panel."""

    def test_a_name_a_letter_cannot_use_is_refused_on_add_and_nobody_is_added(self) -> None:
        """Covers AE10."""
        reply = self.post(Form.ADD_PERSON, {"name": "Erika 2", "email": "erika@example.org"})

        self.assertEqual(reply.status, 400)
        (error,) = Parsed(reply.body).by_class("field-error")
        self.assertEqual(error.text, ui_text.PROBLEMS[Problem.NAME_NOT_USABLE])
        self.assertEqual(self.query("SELECT count(*) FROM person"), [(0,)])

    def test_renaming_saves_the_name_and_derives_for_the_person(self) -> None:
        calls: list[None] = []
        self.start(on_change=lambda: calls.append(None))
        person = str(self.add_person())
        before = len(calls)

        with mock.patch.object(requests, "derive_drafts", wraps=requests.derive_drafts) as spy:
            reply = self.post(Form.RENAME_PERSON, {"person": person, "name": " Erika Beispiel "})

        self.assertEqual(reply.header("Location"), f"person?id={person}&done={Notice.SAVED}")
        self.assertEqual(self.query("SELECT display_name FROM person"), [("Erika Beispiel",)])
        self.assertEqual([c.kwargs["person_id"] for c in spy.call_args_list], [int(person)])
        self.assertEqual(len(calls), before + 1)
        page = Parsed(self.get(f"/person?id={person}").body)
        self.assertEqual(page.form("rename-person").field("name").attrs["value"], "Erika Beispiel")

    def test_a_name_a_letter_cannot_use_is_refused_on_rename_and_kept(self) -> None:
        person = str(self.add_person())

        reply = self.post(Form.RENAME_PERSON, {"person": person, "name": "Erika <2>"})

        self.assertEqual(reply.status, 400)
        parsed = Parsed(reply.body)
        (dialog,) = [e for e in parsed.elements if e.attrs.get("id") == "rename-person"]
        self.assertEqual(dialog.attrs["class"], "card")
        self.assertEqual(parsed.form("rename-person").field("name").attrs["value"], "Erika <2>")
        self.assertEqual(self.query("SELECT display_name FROM person"), [("Erika Muster",)])


class WalTest(PanelTestCase):
    def wal(self) -> Path:
        return Path(f"{self.db}-wal")

    def test_no_wal_file_remains_after_any_panel_write(self) -> None:
        self.sync()
        self.assertFalse(self.wal().exists())
        person = str(self.add_person())
        self.assertFalse(self.wal().exists(), "add person")
        writes = {
            Form.ADD_IDENTITY: {"person": person, "kind": "email", "status": "former"}
            | {"email": "old@example.org"},
            Form.ADD_REGION: {"person": person, "region": "eu"},
            Form.REMOVE_REGION: {"person": person, "region": "eu"},
            Form.DELETE_PERSON: {"person": person, "confirm": "yes"},
        }
        for form, fields in writes.items():
            with self.subTest(form=form):
                self.assertEqual(self.post(form, fields).status, 303)
                self.assertFalse(self.wal().exists())

    def test_write_during_a_cycle_leaves_no_wal_once_the_cycle_closes(self) -> None:
        cycle = store.connect(self.db)
        try:
            self.add_person()
            self.assertTrue(self.wal().exists())
        finally:
            cycle.close()

        self.assertFalse(self.wal().exists())


if __name__ == "__main__":
    unittest.main()
