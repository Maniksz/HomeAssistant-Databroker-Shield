"""TLS fakes for the Docker smoke run: an IMAP server and GitHub, in one process.

Runs in a sidecar container from the app image, with ``tests/`` and
``scripts/`` mounted read-only, never inside the app container. The fake
IMAP server answers as ``imap.test`` on 993 with one broker mail in the
main and one in the spam folder; a second one on 1993 refuses every login.
With ``--github on`` a fake GitHub on 443 answers the commit and raw-file
URLs from the committed ``new`` fixture, under the names ``api.github.com``
and ``raw.githubusercontent.com``. With ``--github slow`` it holds the commit
answer back for 15 seconds first, so a sync is still running meanwhile.

A fake Home Assistant Core answers in every mode as the Supervisor's proxy,
``http://supervisor/core/api`` on port 80. It checks the bearer token from
``SMOKE_TOKEN``, keeps states in memory (201 for a new entity, 200 for one it
holds), always holds the notify entity ``notify.smoke_phone``, and records
every request with the status it answered. A control port that is not under
``/core/api`` dumps the records and states, clears the states as a Core
restart does, makes Core answer 502 for a number of seconds, and makes every
state delete answer a fixed status, as a proxy that does not pass DELETE on.

The same port 80 answers the WebSocket upgrade at ``/core/websocket`` with the
server half of ``tests/core_ws_fake.py`` (KTD14): one dashboard resource list
that outlives a Core restart, ``get_config``, ``lovelace/info`` and the resource
commands. It records every upgrade request head and every message apart from
the REST requests. The control port switches it to YAML resources or safe mode
and seeds foreign resources; the dump holds its records and resources.

A fake mail server answers as ``smtp.test`` on 465 with implicit TLS (KTD14).
It offers AUTH PLAIN and accepts only the sentinel login from ``SMOKE_USER``
and ``SMOKE_SENTINEL``, takes mail only after that login, and records every
session: each command line, the ``AUTH`` line included, and each message with
the reply it got. The control port dumps the sessions and scripts the reply to
the next message's content, such as ``550 5.4.5``, once.

The control port also appends a raw RFC 822 mail to a folder of the fake IMAP
server, under the next UID and a given INTERNALDATE (KTD14), so the smoke can
answer a letter the fake mail server took.
"""

import argparse
import base64
import http.server
import json
import os
import socketserver
import ssl
import threading
import time
import urllib.parse
from pathlib import Path

from tests.core_ws_fake import CoreModel, FakeCoreWs
from tests.imap_fake import Behaviour, FakeFolder, FakeImapServer, FakeMail

FIXTURE = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "upstream" / "new"
COMMIT_SHA = "e75fc42a943f09aa49124b6d1567dce327319e15"
BROKER_MAIL = "News <news@mail.33mileradius.com>"
SLOW_SECONDS = 15
"""Below the app's 30-second fetch timeout, so the delayed sync still applies."""
REFUSING_PORT = 1993
CORE_PORT = 80
CONTROL_PORT = 8081
CORE_PREFIX = "/core/api"
WEBSOCKET_PATH = "/core/websocket"
NOTIFY_ENTITY = "notify.smoke_phone"
SMTP_PORT = 465


class FakeGitHub(http.server.BaseHTTPRequestHandler):
    delay = 0

    def do_GET(self) -> None:
        if self.headers["Host"] == "api.github.com" and "/commits/" in self.path:
            time.sleep(self.delay)
            body = COMMIT_SHA.encode()
        elif self.headers["Host"] == "raw.githubusercontent.com":
            file = FIXTURE / self.path.rsplit("/", 1)[1]
            if not file.is_file():
                self.send_error(404)
                return
            body = file.read_bytes()
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class CoreState:
    """What the fake Core holds and saw; every member under ``lock``."""

    def __init__(self, token: str) -> None:
        self.token = token
        self.lock = threading.Lock()
        self.states: dict[str, dict[str, object]] = {}
        self.requests: list[dict[str, object]] = []
        self.down_until = 0.0
        self.delete_status: int | None = None
        """Every state delete answers this while set."""
        self.ws = FakeCoreWs(token, CoreModel())
        """The WebSocket half; its model has its own lock."""
        self.ws_heads: list[str] = []
        """Every WebSocket upgrade request head, as text."""
        self.restart()

    def restart(self) -> None:
        """Core lost every state; its notify entity comes back with the integration."""
        self.states = {
            NOTIFY_ENTITY: {"entity_id": NOTIFY_ENTITY, "state": "unknown", "attributes": {}}
        }


class FakeCore(http.server.BaseHTTPRequestHandler):
    core: CoreState

    def do_GET(self) -> None:
        if self.path == WEBSOCKET_PATH and self.headers.get("Upgrade", "").lower() == "websocket":
            self._websocket()
        else:
            self._answer()

    def do_POST(self) -> None:
        self._answer()

    def do_DELETE(self) -> None:
        self._answer()

    def log_message(self, format: str, *args: object) -> None:
        pass

    def _websocket(self) -> None:
        """Hand the upgraded connection to the WebSocket fake; it is never a REST request."""
        with self.core.lock:
            self.core.ws_heads.append(f"{self.requestline}\r\n{self.headers}")
        self.core.ws.serve(self.connection, self.headers.get("Sec-WebSocket-Key", ""))
        self.close_connection = True

    def _answer(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length).decode("utf-8", "replace")
        core = self.core
        with core.lock:
            status, answer = self._respond(core, body)
            core.requests.append(
                {
                    "method": self.command,
                    "path": self.path,
                    "headers": [[name, value] for name, value in self.headers.items()],
                    "body": body,
                    "status": status,
                    "at": time.monotonic(),
                }
            )
        payload = json.dumps(answer).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _respond(self, core: CoreState, body: str) -> tuple[int, object]:
        if time.monotonic() < core.down_until:
            return 502, {"message": "Bad Gateway"}
        if self.headers.get("Authorization") != f"Bearer {core.token}":
            return 401, {"message": "Unauthorized"}
        if not self.path.startswith(CORE_PREFIX + "/"):
            return 404, {"message": "Not found"}
        path = self.path.removeprefix(CORE_PREFIX)
        if (self.command, path) == ("GET", "/states"):
            return 200, list(core.states.values())
        if (self.command, path) in (
            ("POST", "/services/notify/send_message"),
            ("POST", "/services/persistent_notification/create"),
        ):
            return 200, []
        if not path.startswith("/states/"):
            return 404, {"message": "Not found"}
        entity_id = urllib.parse.unquote(path.removeprefix("/states/"))
        held = core.states.get(entity_id)
        match self.command:
            case "GET":
                return (404, {"message": "Entity not found."}) if held is None else (200, held)
            case "POST":
                sent = json.loads(body)
                state = {"entity_id": entity_id, **sent}
                core.states[entity_id] = state
                return (201 if held is None else 200), state
            case _:
                return _delete(core, entity_id)


def _delete(core: CoreState, entity_id: str) -> tuple[int, object]:
    if core.delete_status is not None:
        return core.delete_status, {"message": "Method Not Allowed"}
    if core.states.pop(entity_id, None) is None:
        return 404, {"message": "Entity not found."}
    return 200, {"message": "Entity removed."}


class SmtpRecord:
    """Every session the fake mail server saw, and the reply scripted for the next content."""

    def __init__(self, user: str, password: str) -> None:
        self.lock = threading.Lock()
        self.sessions: list[dict[str, list]] = []
        """Per session ``commands``, every line as sent, and ``messages`` with their replies."""
        self.next_reply: str | None = None
        """Answers the next message's content instead of taking it, once."""
        self.login = base64.b64encode(f"\0{user}\0{password}".encode()).decode()

    def open(self) -> dict[str, list]:
        session: dict[str, list] = {"commands": [], "messages": []}
        with self.lock:
            self.sessions.append(session)
        return session

    def note(self, items: list, item: object) -> None:
        with self.lock:
            items.append(item)

    def take_reply(self) -> str:
        """The scripted reply, used up, or the one that takes the mail."""
        with self.lock:
            reply, self.next_reply = self.next_reply, None
        return reply or "250 2.0.0 queued"


class FakeSmtp(socketserver.StreamRequestHandler):
    """One session: implicit TLS, then EHLO, AUTH PLAIN, MAIL, RCPT, DATA and QUIT."""

    record: SmtpRecord
    context: ssl.SSLContext

    def setup(self) -> None:
        self.request = self.context.wrap_socket(self.request, server_side=True)
        super().setup()

    def handle(self) -> None:
        session = self.record.open()
        logged_in = False
        self._reply("220 smtp.test ESMTP ready")
        while line := self.rfile.readline():
            command = line.rstrip(b"\r\n").decode("utf-8", "replace")
            self.record.note(session["commands"], command)
            verb = command.split(" ", 1)[0].upper()
            if verb == "QUIT":
                self._reply("221 2.0.0 bye")
                return
            if verb == "EHLO":
                self._reply("250-smtp.test\r\n250 AUTH PLAIN")
            elif verb == "AUTH":
                logged_in = command.split(" ")[1:] == ["PLAIN", self.record.login]
                self._reply("235 2.7.0 accepted" if logged_in else "535 5.7.8 refused")
            elif verb not in ("MAIL", "RCPT", "DATA"):
                self._reply("502 5.5.1 not implemented")
            elif not logged_in:
                self._reply("530 5.7.0 authentication required")
            elif verb == "DATA":
                self._reply("354 go ahead")
                content = self._content()
                reply = self.record.take_reply()
                self.record.note(session["messages"], {"content": content, "reply": reply})
                self._reply(reply)
            else:
                self._reply("250 2.1.0 ok")

    def _content(self) -> str:
        """The content up to the final dot, with dot-stuffing undone."""
        lines = []
        while (line := self.rfile.readline()) not in (b".\r\n", b""):
            lines.append(line[1:] if line.startswith(b"..") else line)
        return b"".join(lines).decode("utf-8", "replace")

    def _reply(self, text: str) -> None:
        self.wfile.write(text.encode() + b"\r\n")


class SmtpServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


def start_smtp(record: SmtpRecord, context: ssl.SSLContext) -> None:
    """Serve the fake mail server on 465 in a daemon thread."""
    bound = type(FakeSmtp.__name__, (FakeSmtp,), {"record": record, "context": context})
    server = SmtpServer(("0.0.0.0", SMTP_PORT), bound)
    threading.Thread(target=server.serve_forever, daemon=True).start()


class CoreControl(http.server.BaseHTTPRequestHandler):
    """``GET /dump`` and ``POST`` ``/clear``, ``/down?seconds=N``, ``/delete-status?status=N``,
    ``/yaml?on=0|1``, ``/safe?on=0|1`` and ``/seed?res_type=T&url=U``; for the mail server
    ``GET /smtp`` and ``POST /smtp-reply?reply=R``, without ``reply`` to take mail again;
    for the IMAP server ``POST /imap-append?folder=F&internaldate=D`` with the raw mail as
    the body, ``F`` the folder's name without quotes; it answers the new mail's UID.

    Never under /core/api.
    """

    core: CoreState
    smtp: SmtpRecord
    folders: list[FakeFolder]

    def do_GET(self) -> None:
        if self.path == "/smtp":
            with self.smtp.lock:
                payload = json.dumps({"sessions": self.smtp.sessions}).encode()
            self._send(payload)
            return
        if self.path != "/dump":
            self.send_error(404)
            return
        model = self.core.ws.model
        with self.core.lock, model.lock:
            answer = {
                "requests": self.core.requests,
                "states": self.core.states,
                "down_until": self.core.down_until,
                "ws_heads": self.core.ws_heads,
                "ws_texts": self.core.ws.texts(),
                "resources": model.resources,
            }
            payload = json.dumps(answer).encode()
        self._send(payload)

    def do_POST(self) -> None:
        parts = urllib.parse.urlsplit(self.path)
        query = {name: values[0] for name, values in urllib.parse.parse_qs(parts.query).items()}
        model = self.core.ws.model
        if parts.path == "/seed":
            model.add(query["res_type"], query["url"])
            self._send(b"{}")
            return
        if parts.path == "/imap-append":
            self._append(query)
            return
        if parts.path == "/smtp-reply":
            with self.smtp.lock:
                self.smtp.next_reply = query.get("reply")
            self._send(b"{}")
            return
        with self.core.lock, model.lock:
            if parts.path == "/clear":
                self.core.restart()
            elif parts.path == "/down":
                self.core.down_until = time.monotonic() + float(query["seconds"])
            elif parts.path == "/delete-status":
                self.core.delete_status = int(query["status"])
            elif parts.path == "/yaml":
                model.resource_mode = "yaml" if query["on"] == "1" else "storage"
            elif parts.path == "/safe":
                model.safe_mode = query["on"] == "1"
            else:
                self.send_error(404)
                return
        self._send(b"{}")

    def log_message(self, format: str, *args: object) -> None:
        pass

    def _append(self, query: dict[str, str]) -> None:
        """Put the body into the named folder as a new mail, after every UID it holds."""
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        found = [folder for folder in self.folders if folder.token.strip('"') == query["folder"]]
        if len(found) != 1:
            self.send_error(404)
            return
        mails = found[0].mails
        uid = max((mail.uid for mail in mails), default=0) + 1
        mails.append(FakeMail(uid=uid, internaldate=query["internaldate"], sender="", raw=raw))
        self._send(json.dumps({"uid": uid}).encode())

    def _send(self, payload: bytes) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def start_core(token: str, smtp: SmtpRecord, folders: list[FakeFolder]) -> None:
    """Serve the fake Core on port 80 and the control of it and the mail servers on 8081."""
    core = CoreState(token)
    for port, handler in ((CORE_PORT, FakeCore), (CONTROL_PORT, CoreControl)):
        members = {"core": core, "smtp": smtp, "folders": folders}
        bound = type(handler.__name__, (handler,), members)
        server = http.server.ThreadingHTTPServer(("0.0.0.0", port), bound)
        threading.Thread(target=server.serve_forever, daemon=True).start()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--certs", type=Path, required=True)
    parser.add_argument("--github", choices=["on", "slow", "off"], required=True)
    args = parser.parse_args()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(args.certs / "server.pem", args.certs / "server.key")

    folders = [
        FakeFolder("INBOX", "\\HasNoChildren", []),
        FakeFolder(
            '"[Gmail]/All Mail"',
            "\\All \\HasNoChildren",
            [FakeMail(uid=5, internaldate="01-Dec-2026 09:00:00 +0100", sender=BROKER_MAIL)],
        ),
        FakeFolder(
            '"[Gmail]/Spam"',
            "\\HasNoChildren \\Junk",
            [FakeMail(uid=7, internaldate="02-Dec-2026 09:00:00 +0100", sender=BROKER_MAIL)],
        ),
    ]
    FakeImapServer(folders, ssl_context=context, address=("0.0.0.0", 993)).start()
    FakeImapServer(
        folders,
        Behaviour(refuse_login=True),
        ssl_context=context,
        address=("0.0.0.0", REFUSING_PORT),
    ).start()
    smtp = SmtpRecord(os.environ["SMOKE_USER"], os.environ["SMOKE_SENTINEL"])
    start_smtp(smtp, context)
    start_core(os.environ["SMOKE_TOKEN"], smtp, folders)
    if args.github == "off":
        print("fakes ready: imap, smtp, core", flush=True)
        threading.Event().wait()
    if args.github == "slow":
        FakeGitHub.delay = SLOW_SECONDS
    github = http.server.ThreadingHTTPServer(("0.0.0.0", 443), FakeGitHub)
    github.socket = context.wrap_socket(github.socket, server_side=True)
    print(f"fakes ready: imap, smtp, core, github {args.github}", flush=True)
    github.serve_forever()


if __name__ == "__main__":
    main()
