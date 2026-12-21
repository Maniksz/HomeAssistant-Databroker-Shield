"""Reply checks of the Docker smoke run: a broker's answer and a bounce, end to end.

Runs in a sidecar container from the app image, pinned to the Supervisor's
Ingress address like ``smoke_send.py``, with ``scripts/``, the app's ``/data``
and its saved log mounted read-only. It reads the letters the fake mail server
took (``smoke_fakes.py``, ``smtp.test``), puts mail into the fake IMAP server's
main folder over the control port, and reads the outcome on the panel and at the
fake Core. Standard library only; the texts come from the image's ``ui_text``,
the rules from the plan (AE1, AE5, KTD14).

The image runs on the real clock, so only what one cycle does is checked: the
bounce's resend shows as the next step, a day after the bounce came. That the
resend goes out then is proven by the unit tests with a fake clock (KTD14).

Modes:
  inject    a "we have deleted" reply threads to the first letter, a 5.2.2 report
            returns the second one's Message-ID; prints the report's arrival
  outcomes  after a cycle: the first letter is deleted, the second bounced with
            the resend as its next step, on the person's sensor, the metric
            sensors and the person's page (AE1, AE5)
  stored    once the app stopped: no word of either mail in any file under
            ``/data`` or in the app log (AE1)

Prints one ``ok`` line per check, apart from ``inject``; the first violation
prints ``FAIL`` and exits 1. The sentinels come in ``SMOKE_SENTINEL`` and
``SMOKE_TOKEN``.
"""

import argparse
import http.client
import json
import os
import re
import sys
import urllib.parse
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path

import smoke_core
from smoke_core import Failure, check, ok
from smoke_ingress import ERIKA_MAIL, ERIKA_NAME, Proxy
from smoke_send import LETTERS_A_DAY, REFERENCE, Mail, MailControl
from databroker_shield import ui_text
from databroker_shield.requests import OutcomeState
from databroker_shield.ui_text import NextStep

MAIN_FOLDER = "[Gmail]/All Mail"
"""The fake's ``\\All`` folder, which the scan reads as the main folder."""
RESEND_AFTER = timedelta(hours=24)
"""AE5: a bounce that may pass gets one resend a day later."""
CYCLE_SECONDS = 180
"""After a start, the cycle's scan has read the mail and the sensors show it."""
DATA = Path("/data")
APP_LOG = Path("/smoke/log/app.log")
BROKER = "Privacy Team <privacy@broker.example.org>"
RELAY = "Mail Delivery Subsystem <mailer-daemon@relay.example.org>"
# Invented words that only the two mails carry: none may reach /data, the log or the panel.
SUBJECT_SENTINEL = "Reply-Subject-Sentinel-3e7a"
BODY_SENTINEL = "Reply-Body-Sentinel-9c4f"
REPORT_SUBJECT_SENTINEL = "Bounce-Subject-Sentinel-5a0c"
REPORT_SENTINEL = "Bounce-Body-Sentinel-6b1d"
SENTINELS = (SUBJECT_SENTINEL, BODY_SENTINEL, REPORT_SUBJECT_SENTINEL, REPORT_SENTINEL)
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


class ReplyControl(MailControl):
    """The control port, also for the fake IMAP server."""

    def append(self, raw: bytes, arrived: datetime) -> None:
        """Put ``raw`` into the main folder as a mail that arrived at ``arrived``."""
        query = urllib.parse.urlencode({"folder": MAIN_FOLDER, "internaldate": imap_date(arrived)})
        connection = http.client.HTTPConnection(self.host, self.port, timeout=10)
        try:
            connection.request("POST", f"/imap-append?{query}", body=raw)
            response = connection.getresponse()
            answer = response.read()
        finally:
            connection.close()
        check(response.status == 200, f"control /imap-append answered {response.status}")
        check("uid" in json.loads(answer), "the fake IMAP server took no mail")


def imap_date(at: datetime) -> str:
    """``at`` as IMAP's INTERNALDATE, e.g. ``17-Dec-2026 09:00:00 +0000``."""
    at = at.astimezone(UTC)
    return f"{at.day:02d}-{_MONTHS[at.month - 1]}-{at.year} {at:%H:%M:%S} +0000"


def raw(*lines: str, body: bytes = b"") -> bytes:
    """A header block of ``lines`` with CRLF line ends, the blank line and ``body``."""
    return "\r\n".join(lines).encode() + b"\r\n\r\n" + body


def letter_ids(mail: Mail) -> tuple[str, str]:
    """The letter's Message-ID and the reference in its subject."""
    message = mail.message()
    reference = REFERENCE.search(message["Subject"])
    check(reference is not None, "a letter's subject has no reference")
    check(message["Message-ID"] is not None, "a letter has no Message-ID")
    return message["Message-ID"], reference[1]


def deleted_reply(mail: Mail) -> bytes:
    """A broker's human answer to ``mail`` that says the data is deleted (AE1)."""
    message_id, reference = letter_ids(mail)
    return raw(
        f"From: {BROKER}",
        f"To: {mail.sender}",
        f"Subject: Re: [DBS-{reference}] {SUBJECT_SENTINEL}",
        "Message-ID: <reply-1@broker.example.org>",
        f"In-Reply-To: {message_id}",
        f"References: {message_id}",
        'Content-Type: text/plain; charset="UTF-8"',
        body=f"Hello,\r\n\r\nwe have deleted your personal data.\r\n{BODY_SENTINEL}.\r\n".encode(),
    )


def bounce_report(mail: Mail) -> bytes:
    """A mail system's report that ``mail`` failed with 5.2.2, a bounce that may pass (AE5)."""
    message_id, _ = letter_ids(mail)
    return raw(
        f"From: {RELAY}",
        f"To: {mail.sender}",
        f"Subject: Delivery Status Notification (Failure) {REPORT_SUBJECT_SENTINEL}",
        "Message-ID: <bounce-1@relay.example.org>",
        'Content-Type: multipart/report; report-type=delivery-status; boundary="r1"',
        body=raw(
            "--r1",
            'Content-Type: text/plain; charset="UTF-8"',
            "",
            f"The mailbox is full. {REPORT_SENTINEL}.",
            "--r1",
            "Content-Type: message/delivery-status",
            "",
            "Reporting-MTA: dns; relay.example.org",
            "",
            f"Final-Recipient: rfc822; {mail.recipients[0]}",
            "Action: failed",
            "Status: 5.2.2",
            "--r1",
            "Content-Type: text/rfc822-headers",
            "",
            f"From: {mail.sender}",
            f"To: {mail.recipients[0]}",
            f"Message-ID: {message_id}",
            "",
            "--r1--",
        ),
    )


def two_letters(control: MailControl) -> tuple[Mail, Mail]:
    """The letters the fake took, in the order they went out; the code mail is not one."""
    letters = [mail for mail in control.taken() if mail.recipients != [ERIKA_MAIL]]
    check(len(letters) == LETTERS_A_DAY, f"the fake took {len(letters)} letters")
    return letters[0], letters[1]


def inject(control: ReplyControl) -> None:
    """Answer the first letter and bounce the second; print the report's arrival."""
    first, second = two_letters(control)
    arrived = datetime.now(UTC).replace(microsecond=0)
    control.append(deleted_reply(first), arrived)
    control.append(bounce_report(second), arrived)
    print(arrived.isoformat(), flush=True)


class Outcomes(HTMLParser):
    """The texts of each sent letter on the person's page, from ``<li class="... outcome">``.

    Each letter's texts start with the state its fold names, as the page shows it.
    """

    def __init__(self, body: bytes) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[list[str]] = []
        self._inside = False
        self._in_fold = False
        self._in_summary = False
        self._fold: list[str] = []
        self.feed(body.decode("utf-8"))
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = (dict(attrs).get("class") or "").split()
        if tag == "details" and "outcomes" in classes:
            self._in_fold, self._fold = True, []
        elif tag == "summary" and self._in_fold and not self._fold:
            self._in_summary = True
        elif tag == "li" and "outcome" in classes:
            self.items.append(self._fold[:1])
            self._inside = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "li":
            self._inside = False
        elif tag == "summary":
            self._in_summary = False

    def handle_data(self, data: str) -> None:
        if self._in_summary and data.strip():
            self._fold.append(data.strip())
        elif self._inside and data.strip():
            self.items[-1].append(data.strip())


def person_id(proxy: Proxy, user: str) -> int:
    """The ID of the one person on the overview."""
    overview = proxy.get(user, "./")
    check(overview.status == 200, f"the overview answered {overview.status}")
    found = {
        int(match[1])
        for link in overview.page().links
        if (match := re.fullmatch(r"person\?id=([0-9]+)", link))
    }
    check(len(found) == 1, f"the overview links {len(found)} persons")
    return found.pop()


def wait_counts(control: MailControl) -> None:
    """The cycle's scan read both mails: one letter deleted, none undeliverable."""
    person = {"answered": 1, "deleted": 1, "undeliverable": 0}
    metrics = {"answered": "1", "deleted": "1", "undeliverable": "0"}

    def shows(dump: smoke_core.Dump) -> bool:
        sensor = dump.person(ERIKA_NAME)
        attributes = {} if sensor is None else sensor["attributes"]
        states = {
            name: dump.states.get(f"{smoke_core.OWN_PREFIX}{name}", {}).get("state")
            for name in metrics
        }
        return states == metrics and all(attributes.get(k) == v for k, v in person.items())

    control.wait(shows, CYCLE_SECONDS, "one letter deleted and none undeliverable")
    ok(f"AE1: {ERIKA_NAME}'s sensor shows deleted 1, answered 1 and undeliverable 0")
    ok("AE1: the deleted and answered sensors show 1, the undeliverable sensor 0")


def one_item(items: list[list[str]], label: str) -> list[str]:
    found = [item for item in items if label in item]
    check(len(found) == 1, f"{len(found)} letters show {label!r}")
    return found[0]


def outcomes(proxy: Proxy, control: MailControl, user: str, bounced: datetime) -> None:
    """Steps 3 and 4 of the plan: the sensors, then the person's page (AE1, AE5)."""
    proxy.secrets = (*proxy.secrets, *SENTINELS)
    wait_counts(control)
    person = person_id(proxy, user)
    page = proxy.get(user, f"person?id={person}")
    check(page.status == 200, f"the person's page answered {page.status}")
    items = Outcomes(page.body).items
    check(len(items) == LETTERS_A_DAY, f"the person's page lists {len(items)} sent letters")
    label = ui_text.OUTCOMES[OutcomeState.DELETED].label
    none = ui_text.next_step(NextStep.NONE, None)
    deleted = one_item(items, label)
    check(none in deleted, f"the deleted letter's next step is not {none!r}: {deleted}")
    ok(f"AE1: the panel shows one letter {label!r}, with {none!r}")
    label = ui_text.OUTCOMES[OutcomeState.BOUNCED].label
    resend = ui_text.next_step(NextStep.RESEND, bounced + RESEND_AFTER)
    bounce = one_item(items, label)
    check(resend in bounce, f"the bounced letter's next step is not {resend!r}: {bounce}")
    ok(f"AE5: the panel shows the other letter {label!r}, with {resend!r}")
    ok(f"no sentinel and no word of either mail in {proxy.replies} panel replies")


def stored() -> None:
    """No sentinel of either mail, in any case, in a file under /data or the app log."""
    files = sorted(DATA.iterdir())
    for file in [*files, APP_LOG]:
        content = file.read_bytes().decode("latin-1").lower()
        for sentinel in SENTINELS:
            check(sentinel.lower() not in content, f"{sentinel} in {file.name}")
    ok(f"AE1: no word of either mail in the app log or any of {len(files)} files under /data")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    parser.add_argument("--control", required=True)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("inject")
    outcomes_parser = modes.add_parser("outcomes")
    outcomes_parser.add_argument("--user", required=True)
    outcomes_parser.add_argument("--bounced", type=datetime.fromisoformat, required=True)
    modes.add_parser("stored")
    args = parser.parse_args()
    control = ReplyControl(args.control)
    proxy = Proxy(args.host, os.environ["SMOKE_SENTINEL"], os.environ["SMOKE_TOKEN"])
    modes_run: dict[str, Callable[[], object]] = {
        "inject": lambda: inject(control),
        "outcomes": lambda: outcomes(proxy, control, args.user, args.bounced),
        "stored": stored,
    }
    try:
        modes_run[args.mode]()
    except Failure as failure:
        print(f"FAIL {failure}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
