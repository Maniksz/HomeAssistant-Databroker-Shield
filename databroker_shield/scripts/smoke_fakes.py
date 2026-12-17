"""TLS fakes for the Docker smoke run: an IMAP server and GitHub, in one process.

Runs in a sidecar container from the app image, with ``tests/`` and
``scripts/`` mounted read-only, never inside the app container. The fake
IMAP server answers as ``imap.test`` on 993 with one broker mail in the
main and one in the spam folder; a second one on 1993 refuses every login.
With ``--github on`` a fake GitHub on 443 answers the commit and raw-file
URLs from the committed ``new`` fixture, under the names ``api.github.com``
and ``raw.githubusercontent.com``. With ``--github slow`` it holds the commit
answer back for 15 seconds first, so a sync is still running meanwhile.
"""

import argparse
import http.server
import ssl
import threading
import time
from pathlib import Path

from tests.imap_fake import Behaviour, FakeFolder, FakeImapServer, FakeMail

FIXTURE = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "upstream" / "new"
COMMIT_SHA = "e75fc42a943f09aa49124b6d1567dce327319e15"
BROKER_MAIL = "News <news@mail.33mileradius.com>"
SLOW_SECONDS = 15
"""Below the app's 30-second fetch timeout, so the delayed sync still applies."""
REFUSING_PORT = 1993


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
    if args.github == "off":
        print("fakes ready: imap", flush=True)
        threading.Event().wait()
    if args.github == "slow":
        FakeGitHub.delay = SLOW_SECONDS
    github = http.server.ThreadingHTTPServer(("0.0.0.0", 443), FakeGitHub)
    github.socket = context.wrap_socket(github.socket, server_side=True)
    print(f"fakes ready: imap, github {args.github}", flush=True)
    github.serve_forever()


if __name__ == "__main__":
    main()
