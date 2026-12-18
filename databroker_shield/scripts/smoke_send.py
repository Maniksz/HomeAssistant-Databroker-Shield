"""Sending checks of the Docker smoke run: codes, approval, letters, pause and secrets.

Runs in a sidecar container from the app image, pinned to the Supervisor's
Ingress address like ``smoke_ingress.py``, with ``scripts/``, the upstream
fixture, the app's ``/data`` and its saved log mounted read-only. It drives
the panel through ``smoke_ingress.Proxy`` and reads the fake mail server
(``smoke_fakes.py``, ``smtp.test``) and the fake Core over their control port.
Standard library only; the texts come from the image's ``ui_text``, the rules
from the plan (KTD7, KTD13, KTD14).

Modes:
  letters  add Erika in ``eu``, mail her a code and confirm it; the preview names her
           confirmed address and nothing went to a broker; approve at a limit of 3; two
           letters go out and a third does not (AE1, AE3, AE4)
  script   the fake answers the next message's content with ``--reply``, once
  mark     print the number of sessions the fake mail server saw so far
  clear    Core loses every state, as at its restart
  paused   the next letter got 550 5.4.5; the work mailbox sensor shows ``paused`` (AE5)
  held     after a restart Core shows ``paused`` again, and no session came (AE5)
  secrets  the password only in the SMTP login, the token only towards Core, the code
           only in its mail, in no app log line and in nothing under ``/data``; no mail
           header names the app's host name (AE8)

Prints one ``ok`` line per check; the first violation prints ``FAIL`` and exits 1.
The sentinels come in ``SMOKE_SENTINEL`` and ``SMOKE_TOKEN``.
"""

import argparse
import base64
import dataclasses
import email
import email.policy
import json
import os
import re
import sqlite3
import sys
import time
import urllib.parse
from collections.abc import Callable
from contextlib import closing
from email.message import EmailMessage
from html.parser import HTMLParser
from pathlib import Path

import smoke_core
import smoke_ingress
from smoke_core import Failure, check, ok
from smoke_ingress import ERIKA_MAIL, ERIKA_NAME, Proxy
from databroker_shield import ui_text
from databroker_shield.ui_forms import Field, Form
from databroker_shield.ui_text import Notice

DAILY_LIMIT = 3
LETTERS_A_DAY = 2
"""KTD7: at a limit of 3 the codes keep 1 mail, so 2 letters may go in 24 hours."""
CODE_SECONDS = 30
"""The panel wakes the sender, so the code mail arrives within this time."""
SPACING_SECONDS = 120
"""The sender waits 60 s plus up to 60 s at random between two mails."""
HOLD_SECONDS = SPACING_SECONDS + 30
"""After the second letter, a third would have come within this time."""
SENSOR_SECONDS = 15
RESTART_SECONDS = 60
"""After a start, the publisher's first pass reaches a Core that lost its states in this time."""
FIXTURE = Path("/smoke/fixture")
DATA = Path("/data")
"""The app's data directory, mounted read-only."""
APP_LOG = Path("/smoke/log/app.log")
"""The app container's whole log, written there by the shell."""
PLACEHOLDER = "<no confirmed address yet>"
"""The preview's stand-in while the person has no confirmed address."""
QUOTA_REPLY = "550 5.4.5"
REFERENCE = re.compile(r"\[DBS-([A-Z2-7]{10})\]")
ADDRESS = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
ESTIMATE = re.compile(r"(\d+) Briefe?, beim Tageslimit ≈ (\d+) Tage")


@dataclasses.dataclass(frozen=True)
class Mail:
    """One message the fake took or refused, with its session's envelope."""

    session: int
    sender: str
    recipients: list[str]
    content: str
    reply: str

    @property
    def taken(self) -> bool:
        return self.reply.startswith("250")

    def message(self) -> EmailMessage:
        return email.message_from_string(self.content, policy=email.policy.default)

    def body(self) -> str:
        return self.message().get_content()


def envelope(commands: list[str], verb: str) -> list[str]:
    pattern = re.compile(rf"{verb}:<([^>]*)>", re.IGNORECASE)
    return [found[1] for command in commands if (found := pattern.match(command))]


class MailControl(smoke_core.Control):
    """The control port, also for the fake mail server."""

    def sessions(self) -> list[dict]:
        return json.loads(self._call("GET", "/smtp"))["sessions"]

    def mails(self) -> list[Mail]:
        found = []
        for number, session in enumerate(self.sessions()):
            commands = session["commands"]
            check(len(session["messages"]) <= 1, f"session {number} carried more than one mail")
            senders = envelope(commands, "mail from")
            found += [
                Mail(
                    number,
                    senders[0],
                    envelope(commands, "rcpt to"),
                    message["content"],
                    message["reply"],
                )
                for message in session["messages"]
            ]
        return found

    def taken(self) -> list[Mail]:
        return [mail for mail in self.mails() if mail.taken]

    def script(self, reply: str | None) -> None:
        query = "" if reply is None else "?" + urllib.parse.urlencode({"reply": reply})
        self._call("POST", f"/smtp-reply{query}")

    def wait_mails(self, count: int, seconds: float, what: str) -> list[Mail]:
        deadline = time.monotonic() + seconds
        while len(taken := self.taken()) < count:
            check(time.monotonic() < deadline, f"not within {seconds:g} s: {what}")
            time.sleep(0.5)
        return taken


class Letters(HTMLParser):
    """The previews in ``<pre class="letter">`` and the recipients each law lists."""

    def __init__(self, body: bytes) -> None:
        super().__init__(convert_charrefs=True)
        self.previews: list[str] = []
        self.recipients: list[str] = []
        self._capture: list[str] | None = None
        self._in_broker = False
        self.feed(body.decode("utf-8"))
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = (dict(attrs).get("class") or "").split()
        if tag == "pre" and "letter" in classes:
            self.previews.append("")
            self._capture = self.previews
        elif tag == "li":
            self._in_broker = "broker" in classes
        elif tag == "span" and "supporting" in classes and self._in_broker:
            self.recipients.append("")
            self._capture = self.recipients

    def handle_endtag(self, tag: str) -> None:
        if tag in ("pre", "span"):
            self._capture = None
        elif tag == "li":
            self._in_broker = False

    def handle_data(self, data: str) -> None:
        if self._capture is not None:
            self._capture[-1] += data


def fixture_addresses() -> set[str]:
    """Every mail address the upstream fixture names, in lower case."""
    found: set[str] = set()
    for file in FIXTURE.iterdir():
        found |= {address.lower() for address in ADDRESS.findall(file.read_text("utf-8"))}
    check(found, "the fixture names no mail address")
    return found


def code_in(code: str) -> re.Pattern[str]:
    """The code as a number of its own, not inside a longer run of digits."""
    return re.compile(rf"(?<![0-9]){code}(?![0-9])")


def the_code(mail: Mail) -> str:
    codes = [line for line in mail.body().splitlines() if re.fullmatch("[0-9]{6}", line)]
    check(len(codes) == 1, f"{len(codes)} codes in the code mail")
    return codes[0]


def code_mail(control: MailControl) -> Mail:
    """The one mail to the person's own address."""
    mails = [mail for mail in control.taken() if mail.recipients == [ERIKA_MAIL]]
    check(len(mails) == 1, f"{len(mails)} mails to {ERIKA_MAIL}")
    return mails[0]


def check_code_mail(mail: Mail, work_address: str) -> None:
    message = mail.message()
    check(mail.sender == work_address, f"the code mail's envelope sender is {mail.sender}")
    check(message["From"] == work_address, f"the code mail is from {message['From']}")
    check(message["To"] == ERIKA_MAIL, f"the code mail is to {message['To']}")
    check(ERIKA_NAME not in mail.content, "the code mail names the person")
    ok(f"AE1: one code mail from the work address to {ERIKA_MAIL}, without the person's name")


def person_page(proxy: Proxy, user: str, person: int) -> smoke_ingress.Reply:
    page = proxy.get(user, f"person?id={person}")
    check(page.status == 200, f"the person's page answered {page.status}")
    return page


def post_and_follow(
    proxy: Proxy, user: str, form: Form, fields: dict[str, str], person: int, notice: Notice
) -> smoke_ingress.Reply:
    posted = proxy.post(user, form, fields)
    expected = f"person?id={person}&done={notice}"
    check(posted.location() == expected, f"{form} went to {posted.location()}")
    return proxy.follow(user, posted)


def ae1_code(
    proxy: Proxy, control: MailControl, user: str, person: int, work_address: str
) -> smoke_ingress.Reply:
    """Ask for a code, read it from the fake's mail and enter it; returns the page after."""
    fields = person_page(proxy, user, person).page().hidden(Form.REQUEST_CODE)
    post_and_follow(proxy, user, Form.REQUEST_CODE, fields, person, Notice.CODE_QUEUED)
    control.wait_mails(1, CODE_SECONDS, "the code mail")
    mail = code_mail(control)
    check_code_mail(mail, work_address)
    code = the_code(mail)
    # From here on no panel reply may show the code.
    proxy.secrets = (*proxy.secrets, code)
    page = person_page(proxy, user, person).page()
    fields = {**page.hidden(Form.CONFIRM_CODE), Field.CODE: code}
    confirmed = post_and_follow(proxy, user, Form.CONFIRM_CODE, fields, person, Notice.CONFIRMED)
    shown = confirmed.page().text
    check(ui_text.CONFIRMED in shown, "the address is not shown as confirmed")
    check(ui_text.UNCONFIRMED not in shown, "the address is still shown as unconfirmed")
    ok("AE1: the code from the fake's mail confirmed the address")
    return confirmed


def ae3_review(page: smoke_ingress.Reply, control: MailControl) -> tuple[set[str], int]:
    """The preview names Erika and her confirmed address; returns the recipients and letters."""
    letters = Letters(page.body)
    check(letters.previews, "the person's page shows no letter")
    for preview in letters.previews:
        check(ERIKA_NAME in preview and ERIKA_MAIL in preview, "a preview lacks name or address")
        check(PLACEHOLDER not in preview, "a preview still lacks the confirmed address")
    recipients = {text.lower() for text in letters.recipients if "@" in text}
    check(recipients, "the page lists no recipient address")
    ok(f"AE3: {len(letters.previews)} preview(s) name {ERIKA_NAME} and {ERIKA_MAIL}")
    estimate = ESTIMATE.search(page.page().text)
    check(estimate is not None, "the approval dialog shows no estimate")
    count, days = int(estimate[1]), int(estimate[2])
    check(days == -(-count // LETTERS_A_DAY), f"{count} letters take {days} days at {DAILY_LIMIT}")
    ok(f"AE3: the dialog estimates {count} letters in {days} days at a limit of {DAILY_LIMIT}")
    mails = control.mails()
    check([mail.recipients for mail in mails] == [[ERIKA_MAIL]], "the fake got more than the code")
    ok("AE3: with the dialog open the fake mail server has the code mail only")
    return recipients, count


def check_letter(mail: Mail, work_address: str, allowed: set[str]) -> None:
    message = mail.message()
    check(mail.sender == work_address, f"a letter's envelope sender is {mail.sender}")
    check(message["From"] == work_address, f"a letter is from {message['From']}")
    check(len(mail.recipients) == 1, f"a letter went to {len(mail.recipients)} recipients")
    recipient = mail.recipients[0]
    check(recipient.lower() != ERIKA_MAIL, "a letter went to the person's own address")
    check(recipient.lower() in allowed, "a letter went to an address no broker of hers resolves to")
    check(message["To"] == recipient, "a letter's To differs from its recipient")
    reference = REFERENCE.search(message["Subject"])
    check(reference is not None, "a letter's subject has no reference")
    body = mail.body()
    check(reference[1] in body, "a letter's body lacks the subject's reference")
    check(ERIKA_NAME in body and ERIKA_MAIL in body, "a letter lacks name or confirmed address")
    check(PLACEHOLDER not in body, "a letter holds the preview's placeholder")


def work_mailbox(dump: smoke_core.Dump) -> dict:
    sensor = dump.states.get(smoke_core.WORK_MAILBOX)
    return {} if sensor is None else sensor["attributes"]


def wait_sensors(
    control: MailControl, expected: dict, person: dict, what: str, seconds: float = SENSOR_SECONDS
) -> None:
    """Wait until the work mailbox and Erika's sensor show these attributes."""

    def shows(dump: smoke_core.Dump) -> bool:
        sensor = dump.person(ERIKA_NAME)
        attributes = {} if sensor is None else sensor["attributes"]
        return all(work_mailbox(dump).get(key) == value for key, value in expected.items()) and all(
            attributes.get(key) == value for key, value in person.items()
        )

    control.wait(shows, seconds, what)


def letters(proxy: Proxy, control: MailControl, args: argparse.Namespace) -> None:
    """Steps 1 to 4: code, preview, approval at a limit of 3, two letters and no third."""
    person, _ = smoke_ingress.add_person(proxy, args.user, ERIKA_NAME, ERIKA_MAIL)
    smoke_ingress.change_region(proxy, args.user, person, Form.ADD_REGION, Notice.ADDED)
    drafts = int(smoke_ingress.sensor_shows(control, ERIKA_NAME, None, None)["state"])
    before = Letters(person_page(proxy, args.user, person).body)
    check(before.previews and all(PLACEHOLDER in text for text in before.previews), "no preview")
    ok(f"AE3: {drafts} drafts appeared without a press; the preview waits for a confirmed address")
    page = ae1_code(proxy, control, args.user, person, args.work_address)
    allowed, count = ae3_review(page, control)
    fixture = fixture_addresses()
    check(allowed <= fixture, "the page lists a recipient the fixture does not name")
    fields = {**page.page().hidden(Form.APPROVE_ALL), Field.CONFIRM: "yes"}
    post_and_follow(proxy, args.user, Form.APPROVE_ALL, fields, person, Notice.APPROVED)
    ok(f"AE4: approved {count} letters at a limit of {DAILY_LIMIT}")
    started = time.monotonic()
    taken = control.wait_mails(1 + LETTERS_A_DAY, 2 * SPACING_SECONDS + 60, "two letters")
    arrived = time.monotonic()
    sent = [mail for mail in taken if mail.recipients != [ERIKA_MAIL]]
    for mail in sent:
        check_letter(mail, args.work_address, allowed)
    ok(f"AE4: {len(sent)} letters after {arrived - started:.0f} s, each to a broker address")
    time.sleep(max(0.0, arrived + HOLD_SECONDS - time.monotonic()))
    after = control.sessions()
    check(len(after) == 1 + LETTERS_A_DAY, f"{len(after)} sessions after {HOLD_SECONDS} s")
    ok(f"AE4: no third letter within {HOLD_SECONDS} s; the code counts toward the limit (KTD7)")
    wait_sensors(
        control,
        {"sending": "ready", "sent_24h": 1 + LETTERS_A_DAY},
        {"sent": LETTERS_A_DAY, "approved": count - LETTERS_A_DAY, "needs_attention": 0},
        "sent_24h 3, two requests sent, the rest approved",
    )
    approved = count - LETTERS_A_DAY
    ok(f"AE4: the sensors show sent_24h 3, {LETTERS_A_DAY} sent and {approved} approved")
    ok(f"no sentinel and no code in {proxy.replies} panel replies")


def paused(control: MailControl) -> None:
    """Step 5: the next letter got the quota answer, and Core shows ``paused``."""
    deadline = time.monotonic() + SPACING_SECONDS
    while not (refused := [mail for mail in control.mails() if not mail.taken]):
        check(time.monotonic() < deadline, "no letter met the scripted quota answer")
        time.sleep(0.5)
    check(len(refused) == 1, f"{len(refused)} refused mails")
    check(refused[0].reply.startswith(QUOTA_REPLY), f"the fake answered {refused[0].reply}")
    check(refused[0].recipients != [ERIKA_MAIL], "the refused mail was not a letter")
    ok(f"AE5: the next letter got {QUOTA_REPLY}")
    wait_sensors(control, {"sending": "paused", "sent_24h": 1 + LETTERS_A_DAY}, {}, "paused")
    ok("AE5: the work mailbox sensor shows sending paused; sent_24h stays 3")


def held(control: MailControl, mark: int) -> None:
    """Step 6: after a restart, a Core that lost its states shows ``paused`` again."""
    wait_sensors(
        control, {"sending": "paused"}, {"sent": LETTERS_A_DAY}, "paused again", RESTART_SECONDS
    )
    check(len(control.sessions()) == mark, "the fake mail server saw a session after the restart")
    ok("AE5: after a restart the sensor shows paused again and no mail was tried")


def smtp_secrets(control: MailControl, user_name: str, hostname: str, code: str) -> None:
    """The password only in each AUTH line, which carries it; EHLO names no host."""
    sentinel, token = os.environ["SMOKE_SENTINEL"], os.environ["SMOKE_TOKEN"]
    commands = [command for session in control.sessions() for command in session["commands"]]
    logins = [command for command in commands if command.startswith("AUTH PLAIN ")]
    check(logins, "no SMTP login")
    for login in logins:
        given = base64.b64decode(login.removeprefix("AUTH PLAIN ")).decode()
        check(given == f"\0{user_name}\0{sentinel}", "an SMTP login without the sentinel")
    for command in commands:
        if command in logins:
            continue
        check(sentinel not in command and token not in command, "a secret in an SMTP command")
        check(not code_in(code).search(command), "the code in an SMTP command")
        check(hostname not in command, "an SMTP command names the app's host name")
    ok(f"AE8: the password only in {len(logins)} SMTP logins; no command names the host")


def mail_secrets(control: MailControl, hostname: str, code: str) -> None:
    """No secret in any mail, the code in its code mail only, no host name in a header."""
    sentinel, token = os.environ["SMOKE_SENTINEL"], os.environ["SMOKE_TOKEN"]
    code_session = code_mail(control).session
    mails = control.mails()
    for mail in mails:
        for name, value in mail.message().items():
            check(hostname not in value, f"header {name} names the app's host name")
        texts = (mail.content, mail.body())
        check(not any(sentinel in text or token in text for text in texts), "a secret in a mail")
        found = any(code_in(code).search(text) for text in texts)
        check(found == (mail.session == code_session), "the code outside its code mail")
    ok(f"AE8: {len(mails)} mails: no secret; the code only in the code mail")
    ok("no mail header names the app's host name")


def core_secrets(control: MailControl, code: str) -> None:
    """The token only as the bearer and in ``auth``; no sentinel and no code towards Core."""
    sentinel, token = os.environ["SMOKE_SENTINEL"], os.environ["SMOKE_TOKEN"]
    dump = control.dump()
    for request in dump.requests:
        smoke_core.token_only_in_authorization(request, token, [sentinel])
        check(not code_in(code).search(request["body"]), f"the code in {request['path']}")
    for text in dump.ws_texts:
        if json.loads(text).get("type") == "auth":
            continue
        check(token not in text and sentinel not in text, "a secret in a WebSocket message")
        check(not code_in(code).search(text), "the code in a WebSocket message")
    ok(f"AE8: {len(dump.requests)} Core requests: the token only as bearer, no sentinel or code")


def stored_secrets(code: str) -> None:
    """No file under /data, no database cell and no app log line holds the code."""
    files = sorted(DATA.iterdir())
    for file in [*files, APP_LOG]:
        raw = file.read_bytes().decode("latin-1")
        check(not code_in(code).search(raw), f"the code in {file.name}")
    # Read-only mount and a stopped app: nothing may change, so no lock or -shm is needed.
    database = f"file:{DATA}/databroker-shield.sqlite3?mode=ro&immutable=1"
    cells = 0
    with closing(sqlite3.connect(database, uri=True)) as conn:
        tables = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        for (table,) in tables:
            for row in conn.execute(f'SELECT * FROM "{table}"'):
                cells += len(row)
                check(not any(code_in(code).search(str(value)) for value in row), table)
    ok(f"AE8: the code in no app log line, none of {len(files)} files under /data")
    ok(f"AE8: the code in none of {cells} database cells")


def secrets(control: MailControl, args: argparse.Namespace) -> None:
    """Step 7, once the app stopped: every secret only where it belongs."""
    code = the_code(code_mail(control))
    smtp_secrets(control, args.user_name, args.hostname, code)
    mail_secrets(control, args.hostname, code)
    core_secrets(control, code)
    stored_secrets(code)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    parser.add_argument("--control", required=True)
    parser.add_argument("--work-address", required=True)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("letters").add_argument("--user", required=True)
    modes.add_parser("script").add_argument("--reply")
    modes.add_parser("mark")
    modes.add_parser("clear")
    modes.add_parser("paused")
    modes.add_parser("held").add_argument("--since", type=int, required=True)
    secrets_parser = modes.add_parser("secrets")
    secrets_parser.add_argument("--user-name", required=True)
    secrets_parser.add_argument("--hostname", required=True)
    args = parser.parse_args()
    control = MailControl(args.control)
    proxy = Proxy(args.host, os.environ["SMOKE_SENTINEL"], os.environ["SMOKE_TOKEN"])
    modes_run: dict[str, Callable[[], object]] = {
        "letters": lambda: letters(proxy, control, args),
        "script": lambda: control.script(args.reply),
        "mark": lambda: print(len(control.sessions()), flush=True),
        "clear": control.clear,
        "paused": lambda: paused(control),
        "held": lambda: held(control, args.since),
        "secrets": lambda: secrets(control, args),
    }
    try:
        modes_run[args.mode]()
    except Failure as failure:
        print(f"FAIL {failure}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
