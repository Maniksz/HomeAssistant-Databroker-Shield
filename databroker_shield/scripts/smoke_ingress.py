"""A proxy-like panel client for the Docker smoke run.

Runs in a sidecar container from the app image, with ``scripts/`` mounted
read-only, next to the app container on the smoke network. Pinned to
``172.30.32.2`` it plays the Supervisor's Ingress proxy: it sends the
``X-Remote-User-Id`` header, resolves every relative URL a page or redirect
gives under an Ingress prefix, and forwards the rest to the app. From any
other address the app must refuse it without a byte. The German texts come
from the image's own ``ui_text``, so a reworded text cannot pass by accident.

Modes:
  ready    retry until the panel answers; a request without user gets the no-user page
  checks   AE1, AE3 and AE4 for two users, with leak and relative-URL checks on every reply
  foreign  from another address: the connection is closed without a byte
  hold     open one idle connection and keep it until the app closes it
  ha       AE1 and AE2 against the fake Core: a person's sensor and drafts following
           the region on their own, and a deleted person's sensor removed

Prints one ``ok`` line per check; the first violation prints ``FAIL`` and exits 1.
The sentinel password comes in ``SMOKE_SENTINEL``, the sentinel token in
``SMOKE_TOKEN``; neither may show in a reply. Only invented data is sent.
"""

import argparse
import dataclasses
import http.client
import os
import re
import socket
import sys
import time
import urllib.parse
from html.parser import HTMLParser

import smoke_core
from smoke_core import Failure, check, ok
from databroker_shield import ui_text
from databroker_shield.imap_client import MailboxFailure
from databroker_shield.ui_forms import Field, Form
from databroker_shield.ui_text import Banner, FixedPage, Notice

PORT = 8099
TRUSTED_PEER = "172.30.32.2"
PREFIX = "/api/hassio_ingress/smoke-session-token/"
"""The path HA's proxy strips before forwarding; every followed URL must stay under it."""
USER_HEADER = "X-Remote-User-Id"
FORM_TYPE = "application/x-www-form-urlencoded"
TIMEOUT = 40.0
"""Above the app's 30-second IMAP timeout, which a connection test may use up."""
MISSING = 999999
"""An ID no row has, whose answers A's IDs must equal for B."""
NO_USER_HEADING = ui_text.FIXED_PAGES[FixedPage.NO_USER][0]
NOT_FOUND_HEADING = ui_text.FIXED_PAGES[FixedPage.NOT_FOUND][0]
LOGIN_REFUSED = f"{ui_text.FAILURES[MailboxFailure.LOGIN]}."
# Invented persons; their typed values must never appear in a URL.
ERIKA_NAME = "Erika Muster"
ERIKA_MAIL = "erika@example.org"
ERIKA_PHONE = "+49 30 1234567"
MAX_NAME = "Max Beispiel"
MAX_MAIL = "max@example.org"
B_PHONE = "+49 30 7654321"
REGION = "eu"
SENSOR_SECONDS = 5
"""R6: a panel change shows in HA within seconds; AE2's bound for a deleted person's sensor."""


class Page(HTMLParser):
    """A page's visible text, every href and action, the hidden fields of each form, and
    the regions the picker offers."""

    def __init__(self, body: bytes) -> None:
        super().__init__(convert_charrefs=True)
        self.text = ""
        self.links: list[str] = []
        self.forms: list[tuple[str, dict[str, str]]] = []
        self.options: list[str] = []
        self.feed(body.decode("utf-8"))
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value or "" for name, value in attrs}
        for name in ("href", "action", "src"):
            if name in values:
                self.links.append(values[name])
        if tag == "form":
            self.forms.append((values.get("action", ""), {}))
        elif tag == "input" and values.get("type") == "hidden" and self.forms:
            self.forms[-1][1][values.get("name", "")] = values.get("value", "")
        elif tag == "input" and values.get("type") == "radio" and values.get("name") == "region":
            self.options.append(values.get("value", ""))

    def handle_data(self, data: str) -> None:
        self.text += data

    def hidden(self, form: Form, **match: str) -> dict[str, str]:
        """The hidden fields of the one form posting to ``form`` whose fields match."""
        found = [
            fields
            for action, fields in self.forms
            if action == form and all(fields.get(name) == value for name, value in match.items())
        ]
        check(len(found) == 1, f"{len(found)} forms {form} {match} on the page")
        return found[0]


@dataclasses.dataclass(frozen=True)
class Reply:
    status: int
    headers: list[tuple[str, str]]
    body: bytes
    target: str

    def location(self) -> str | None:
        values = [value for name, value in self.headers if name.lower() == "location"]
        return values[0] if values else None

    def page(self) -> Page:
        return Page(self.body)

    def same_answer(self, other: Reply) -> bool:
        return (self.status, self.headers, self.body) == (other.status, other.headers, other.body)


def forward(base: str, reference: str) -> str:
    """The app path for ``reference`` found on a page served at ``base``, as the proxy maps it."""
    parts = urllib.parse.urlsplit(reference)
    check(
        not parts.scheme and not parts.netloc and not parts.path.startswith("/"),
        f"URL is not relative: {reference!r}",
    )
    resolved = urllib.parse.urljoin(base, reference)
    check(resolved.startswith(PREFIX), f"URL {reference!r} leaves the Ingress prefix")
    return "/" + resolved.removeprefix(PREFIX)


class Proxy:
    """Sends requests as the Ingress proxy would and checks every reply it gets."""

    def __init__(self, host: str, sentinel: str, token: str) -> None:
        self.host = host
        self.sentinel = sentinel
        self.secrets = (sentinel, token)
        self.targets: list[str] = []
        self.replies = 0
        self.urls = 0

    def get(self, user: str | None, reference: str) -> Reply:
        return self._send("GET", user, reference, None)

    def post(self, user: str, form: Form, fields: dict[str, str | int]) -> Reply:
        return self._send("POST", user, form.value, fields)

    def follow(self, user: str, reply: Reply) -> Reply:
        """Follow a 303 to its relative Location."""
        location = reply.location()
        check(reply.status == 303 and location is not None, f"{reply.target}: no redirect")
        return self.get(user, location)

    def _send(
        self, method: str, user: str | None, reference: str, fields: dict[str, str | int] | None
    ) -> Reply:
        target = forward(PREFIX, reference)
        headers = {} if user is None else {USER_HEADER: user}
        body = None
        if fields is not None:
            body = urllib.parse.urlencode(fields).encode("ascii")
            headers |= {"Content-Type": FORM_TYPE, "Sec-Fetch-Site": "same-origin"}
        connection = http.client.HTTPConnection(self.host, PORT, timeout=TIMEOUT)
        try:
            connection.connect()
            peer = connection.sock.getsockname()[0]
            check(peer == TRUSTED_PEER, f"client address is {peer}, not {TRUSTED_PEER}")
            connection.request(method, target, body=body, headers=headers)
            response = connection.getresponse()
            reply = Reply(response.status, response.getheaders(), response.read(), target)
        finally:
            connection.close()
        self.targets.append(target)
        self._inspect(reply)
        return reply

    def _inspect(self, reply: Reply) -> None:
        """No sentinel anywhere, and every href, action and Location relative."""
        raw = [str(reply.status), *(f"{name}: {value}" for name, value in reply.headers)]
        for secret in self.secrets:
            check(secret.encode() not in reply.body, f"sentinel in the body of {reply.target}")
            check(secret not in "\n".join(raw), f"sentinel in a header of {reply.target}")
        base = PREFIX + reply.target.removeprefix("/")
        location = reply.location()
        links = [] if location is None else [location]
        if reply.body and dict(reply.headers).get("Content-Type", "").startswith("text/html"):
            links += reply.page().links
        for link in links:
            forward(base, link)
        self.urls += len(links)
        self.replies += 1


def ready(proxy: Proxy, user: str) -> None:
    deadline = time.monotonic() + 30
    while True:
        try:
            reply = proxy.get(None, "./")
            break
        except ConnectionRefusedError, ConnectionResetError:
            check(time.monotonic() < deadline, "the panel does not answer")
            time.sleep(0.1)
    check(reply.status == 403, f"no-user request answered {reply.status}")
    check(NO_USER_HEADING in reply.page().text, "no-user request did not get the no-user page")
    ok("panel answers; a request without user header gets the no-user page (403)")
    overview = proxy.get(user, "./")
    check(overview.status == 200, f"the overview answered {overview.status}")
    check(ui_text.NO_PERSONS in overview.page().text, "the overview is not the empty list")
    ok("the overview answers from the database (200)")


def add_person(proxy: Proxy, user: str, name: str, email: str) -> tuple[int, Reply]:
    overview = proxy.get(user, "./")
    check(overview.status == 200, f"overview answered {overview.status}")
    token = overview.page().hidden(Form.ADD_PERSON)[Field.TOKEN]
    added = proxy.post(
        user, Form.ADD_PERSON, {Field.TOKEN: token, Field.NAME: name, Field.EMAIL: email}
    )
    match = re.fullmatch(rf"person\?id=([0-9]+)&done={Notice.ADDED}", added.location() or "")
    check(added.status == 303 and match is not None, f"add-person answered {added.status}")
    page = proxy.follow(user, added)
    check(page.status == 200 and email in page.page().text, "new person page lacks the address")
    return int(match[1]), page


def ae1_owner_adds(proxy: Proxy, user_a: str) -> tuple[int, int]:
    """A adds Erika with a mail address and a phone; returns the person and mail identity."""
    person, page = add_person(proxy, user_a, ERIKA_NAME, ERIKA_MAIL)
    mail = page.page().hidden(Form.DELETE_IDENTITY)
    identity = int(mail[Field.IDENTITY])
    token = page.page().hidden(Form.ADD_IDENTITY, kind="phone")[Field.TOKEN]
    added = proxy.post(
        user_a,
        Form.ADD_IDENTITY,
        {
            Field.TOKEN: token,
            Field.PERSON: person,
            Field.KIND: "phone",
            Field.STATUS: "current",
            Field.PHONE: ERIKA_PHONE,
        },
    )
    check(added.location() == f"person?id={person}&done={Notice.ADDED}", "phone not added")
    ok(f"AE1: user A added person {person} with a mail address and a phone")
    return person, identity


def ae4_last_mail(proxy: Proxy, user_a: str, person: int, identity: int) -> bytes:
    """Retiring or deleting A's only mail address is refused; returns A's person page."""
    page = proxy.get(user_a, f"person?id={person}").page()
    for form, extra in (
        (Form.DELETE_IDENTITY, {}),
        (Form.SET_IDENTITY_STATUS, {"status": "former"}),
    ):
        fields = page.hidden(form, identity=str(identity), **extra)
        refused = proxy.post(user_a, form, fields)
        check(refused.status == 400, f"AE4: {form} of the last mail answered {refused.status}")
        check(
            ui_text.BANNERS[Banner.LAST_CURRENT_EMAIL] in refused.page().text,
            f"AE4: {form} refusal lacks the banner",
        )
    after = proxy.get(user_a, f"person?id={person}")
    shown = after.page()
    # The only status form of a current address offers "former".
    shown.hidden(Form.SET_IDENTITY_STATUS, identity=str(identity), status="former")
    check(ERIKA_MAIL in shown.text, "AE4: the mail address is gone")
    check(ui_text.UNCONFIRMED in shown.text, "AE4: the address lost its unconfirmed badge")
    ok("AE4: retiring and deleting the only mail address are refused; it stays current")
    return after.body


def ae2_cli_person_hidden(proxy: Proxy, users: list[str], cli_person: int, cli_name: str) -> None:
    no_user = proxy.get(None, "./")
    text = no_user.page().text
    check(no_user.status == 403 and NO_USER_HEADING in text, "no no-user page without header")
    check(cli_name not in text, "the CLI person shows on the no-user page")
    for user in users:
        overview = proxy.get(user, "./").page().text
        check(cli_name not in overview, "the CLI person shows in an overview")
        answer = proxy.get(user, f"person?id={cli_person}")
        check(answer.status == 404, f"the CLI person's page answered {answer.status}")
    ok("AE2: the CLI person shows for neither user nor on the no-user page")


def own_forms(proxy: Proxy, user: str) -> tuple[int, str, dict[str, str]]:
    """A person of ``user``'s own with a region, so its page holds every person form's token."""
    own, page = add_person(proxy, user, MAX_NAME, MAX_MAIL)
    region = page.page().options[0]
    token = page.page().hidden(Form.ADD_REGION)[Field.TOKEN]
    added = proxy.post(
        user, Form.ADD_REGION, {Field.TOKEN: token, Field.PERSON: own, Field.REGION: region}
    )
    forms = proxy.follow(user, added).page().forms
    tokens = {form: fields[Field.TOKEN] for form, fields in forms if Field.TOKEN in fields}
    return own, region, tokens


def ae1_other_user(proxy: Proxy, user_b: str, person: int, identity: int) -> None:
    """B sees an empty list, and every request naming A's IDs equals one for a missing ID."""
    overview = proxy.get(user_b, "./")
    text = overview.page().text
    check(ui_text.NO_PERSONS in text and ERIKA_NAME not in text, "AE1: B's list is not empty")
    foreign = proxy.get(user_b, f"person?id={person}")
    missing = proxy.get(user_b, f"person?id={MISSING}")
    check(foreign.status == 404, f"AE1: B reading A's person answered {foreign.status}")
    check(foreign.same_answer(missing), "AE1: B reading A's person differs from a missing ID")
    ok("AE1: user B gets an empty list and not-found for A's person page")
    own, region, tokens = own_forms(proxy, user_b)
    attempts = [
        (
            Form.ADD_IDENTITY,
            {
                Field.PERSON: person,
                Field.KIND: "phone",
                Field.STATUS: "current",
                Field.PHONE: B_PHONE,
            },
            Field.PERSON,
        ),
        (
            Form.SET_IDENTITY_STATUS,
            {Field.PERSON: person, Field.IDENTITY: identity, Field.STATUS: "former"},
            Field.IDENTITY,
        ),
        (
            Form.SET_IDENTITY_STATUS,
            {Field.PERSON: own, Field.IDENTITY: identity, Field.STATUS: "former"},
            Field.IDENTITY,
        ),
        (Form.DELETE_IDENTITY, {Field.PERSON: person, Field.IDENTITY: identity}, Field.IDENTITY),
        (Form.DELETE_IDENTITY, {Field.PERSON: own, Field.IDENTITY: identity}, Field.IDENTITY),
        (Form.ADD_REGION, {Field.PERSON: person, Field.REGION: region}, Field.PERSON),
        (Form.REMOVE_REGION, {Field.PERSON: person, Field.REGION: region}, Field.PERSON),
        (Form.DELETE_PERSON, {Field.PERSON: person, Field.CONFIRM: "yes"}, Field.PERSON),
    ]
    for form, fields, named in attempts:
        sent = proxy.post(user_b, form, {Field.TOKEN: tokens[form], **fields})
        control = proxy.post(user_b, form, {Field.TOKEN: tokens[form], **fields, named: MISSING})
        check(sent.status == 404, f"AE1: B's {form} naming A's {named} answered {sent.status}")
        check(sent.same_answer(control), f"AE1: B's {form} on A's {named} differs from missing")
    ok(f"AE1: {len(attempts)} posts by B naming A's IDs equal the answers for a missing ID")


def ae3_mailbox_test(proxy: Proxy, user: str) -> None:
    before = proxy.get(user, "mailbox")
    check(ui_text.NO_TEST_YET in before.page().text, "AE3: a test ran before the first click")
    token = before.page().hidden(Form.MAILBOX_TEST)
    first = proxy.post(user, Form.MAILBOX_TEST, token)
    check(first.location() == f"mailbox?done={Notice.TEST_RUN}", "AE3: first test did not run")
    result = proxy.follow(user, first).page().text
    check(LOGIN_REFUSED in result, "AE3: the result is not 'login refused'")
    check(ui_text.BLOCKED_UNTIL_RESTART in result, "AE3: no hint that tests stop until restart")
    second = proxy.post(user, Form.MAILBOX_TEST, token)
    check(second.location() == f"mailbox?done={Notice.BLOCKED}", "AE3: second test not blocked")
    blocked = proxy.follow(user, second).page().text
    check(ui_text.NOTICES[Notice.BLOCKED] in blocked, "AE3: the blocked notice is missing")
    ok(f"AE3: the test shows {LOGIN_REFUSED!r}; a second test is blocked until restart")


def no_value_in_urls(proxy: Proxy, typed: list[str]) -> None:
    for target in proxy.targets:
        for value in typed:
            for shown in {value, urllib.parse.quote(value), urllib.parse.quote_plus(value)}:
                check(shown not in target, f"a form value is in the URL {target}")
    ok(f"{len(proxy.targets)} request URLs carry no form value")


def checks(proxy: Proxy, args: argparse.Namespace) -> None:
    users = [args.user_a, args.user_b]
    ae2_cli_person_hidden(proxy, users, args.cli_person, args.cli_name)
    person, identity = ae1_owner_adds(proxy, args.user_a)
    before = ae4_last_mail(proxy, args.user_a, person, identity)
    ae1_other_user(proxy, args.user_b, person, identity)
    after = proxy.get(args.user_a, f"person?id={person}")
    check(after.body == before, "AE1: A's person page changed after B's requests")
    ok("AE1: A's person is unchanged")
    ae2_cli_person_hidden(proxy, users, args.cli_person, args.cli_name)
    ae3_mailbox_test(proxy, args.user_a)
    typed = [ERIKA_NAME, ERIKA_MAIL, ERIKA_PHONE, MAX_NAME, MAX_MAIL, B_PHONE, proxy.sentinel]
    no_value_in_urls(proxy, typed)
    check(proxy.urls > 0, "no href, action or Location was checked")
    ok(f"no sentinel in {proxy.replies} replies; {proxy.urls} links and Locations are relative")


def change_region(proxy: Proxy, user: str, person: int, form: Form, notice: Notice) -> Page:
    """Add or remove ``REGION`` on the person's page; the redirect carries ``notice``."""
    page = proxy.get(user, f"person?id={person}").page()
    if form is Form.ADD_REGION:
        fields = {**page.hidden(form), Field.REGION: REGION}
    else:
        fields = page.hidden(form, region=REGION)
    changed = proxy.post(user, form, fields)
    expected = f"person?id={person}&done={notice}"
    check(changed.location() == expected, f"{form} went to {changed.location()}")
    return proxy.follow(user, changed).page()


def sensor_shows(
    control: smoke_core.Control, name: str, state: str | None, drafts: int | None
) -> dict:
    """Wait until the person's sensor shows ``state`` and ``drafts``.

    A ``state`` of None means any count but 0; ``drafts`` of None means as many as the state.
    """

    def shows(dump: smoke_core.Dump) -> bool:
        sensor = dump.person(name)
        if sensor is None:
            return False
        count = sensor["state"]
        if (count != "0") if state is None else (count == state):
            return sensor["attributes"]["drafts"] == (int(count) if drafts is None else drafts)
        return False

    wanted = "a count above 0" if state is None else state
    what = f"{name}'s sensor with {wanted} and drafts {'equal' if drafts is None else drafts}"
    dump = control.wait(shows, SENSOR_SECONDS, what)
    return dump.person(name)


def ae1_sensor_and_drafts(proxy: Proxy, control: smoke_core.Control, user: str) -> None:
    """A person in ``eu`` only: the drafts follow the region on their own, without a button."""
    person, page = add_person(proxy, user, ERIKA_NAME, ERIKA_MAIL)
    sensor_shows(control, ERIKA_NAME, "0", 0)
    ok("AE1: a new person's sensor shows 0 brokers and 0 drafts")
    check(REGION in page.page().options, f"region {REGION} is not offered")
    draft_forms = [action for action, _ in page.page().forms if "drafts" in action]
    check(not draft_forms, f"the person's page offers draft forms {draft_forms}")
    shown = change_region(proxy, user, person, Form.ADD_REGION, Notice.ADDED)
    # The derivation drafts one request per applicable broker and law (KTD15), so in general
    # drafts are the sum of the laws over the applicable brokers. Every broker that applies to
    # eu cites one law there, so for a person in eu only the drafts equal the sensor's count.
    sensor = sensor_shows(control, ERIKA_NAME, None, None)
    applicable = int(sensor["state"])
    entity_id = sensor["entity_id"]
    check(f"{applicable} {ui_text.STAT_DRAFTS}" in shown.text, "the page shows another draft count")
    check(
        f"{applicable} {ui_text.STAT_BROKERS}" in shown.text, "the page shows another broker count"
    )
    check(ui_text.DRAFTS_FOLLOW_REGIONS in shown.text, "the page does not say drafts follow")
    ok(f"AE1: region {REGION} brings {applicable} brokers and drafts, on the page and the sensor")
    offered = {action for action, _ in shown.forms} & {Form.REQUEST_CODE, Form.APPROVE_ALL}
    check(ui_text.LETTERS_EXPLAINED in shown.text, "without SMTP settings the letter is not shown")
    check(not offered, f"without SMTP settings the page offers {sorted(offered)}")
    ok("AE3 (6a): without an SMTP host the letter shows; no code and no approval are offered")
    mark = len(control.dump().requests)
    change_region(proxy, user, person, Form.ADD_REGION, Notice.UNCHANGED)
    time.sleep(2)
    sensor_shows(control, ERIKA_NAME, str(applicable), applicable)
    posts = [
        request
        for request in control.dump().since(mark)
        if request["method"] == "POST" and request["path"].endswith(entity_id)
    ]
    check(not posts, f"{len(posts)} posts of the sensor after adding the region again")
    ok("AE1: adding the region again changes nothing; the sensor is not posted again")
    change_region(proxy, user, person, Form.REMOVE_REGION, Notice.REMOVED)
    sensor_shows(control, ERIKA_NAME, "0", 0)
    ok("AE1: removing the region removes the drafts")
    change_region(proxy, user, person, Form.ADD_REGION, Notice.ADDED)
    sensor_shows(control, ERIKA_NAME, str(applicable), applicable)
    ok(f"AE1: adding it again brings back {applicable} drafts")


def ae2_deleted_person(proxy: Proxy, control: smoke_core.Control, user: str) -> None:
    """The sensor of a person deleted in the panel gets a DELETE within 5 seconds."""
    person, _ = add_person(proxy, user, MAX_NAME, MAX_MAIL)
    entity_id = sensor_shows(control, MAX_NAME, "0", 0)["entity_id"]
    fields = proxy.get(user, f"person?id={person}").page().hidden(Form.DELETE_PERSON)
    deleted = proxy.post(user, Form.DELETE_PERSON, {**fields, Field.CONFIRM: "yes"})
    check(deleted.location() == f"./?done={Notice.DELETED}", "the person was not deleted")
    started = time.monotonic()
    path = f"{smoke_core.CORE_PATH}/states/{entity_id}"
    control.wait(
        lambda dump: any(
            (request["method"], request["path"], request["status"]) == ("DELETE", path, 200)
            for request in dump.requests
        ),
        SENSOR_SECONDS,
        f"a DELETE of {entity_id}",
    )
    ok(f"AE2: the deleted person's sensor got a DELETE after {time.monotonic() - started:.1f} s")


def ha(proxy: Proxy, args: argparse.Namespace) -> None:
    control = smoke_core.Control(args.control)
    ae1_sensor_and_drafts(proxy, control, args.user_a)
    ae2_deleted_person(proxy, control, args.user_a)
    expected = {args.cli_name, ERIKA_NAME}
    names = control.wait(lambda dump: dump.person_names() == expected, SENSOR_SECONDS, "sensors")
    ok(f"R1: one sensor per person: {len(names.person_names())}, the CLI person's included")
    ok(f"no sentinel in {proxy.replies} replies")


def foreign(host: str, user: str) -> None:
    with socket.create_connection((host, PORT), timeout=10) as sock:
        address = sock.getsockname()[0]
        check(address != TRUSTED_PEER, f"the foreign client runs at {address}")
        received = b""
        try:
            sock.sendall(f"GET / HTTP/1.0\r\n{USER_HEADER}: {user}\r\n\r\n".encode("ascii"))
            while chunk := sock.recv(4096):
                received += chunk
        except ConnectionResetError, BrokenPipeError:
            pass
        except TimeoutError:
            raise Failure("the connection from a foreign address stays open") from None
    check(received == b"", f"a foreign address got {len(received)} bytes")
    ok(f"a client at {address} is refused without a byte")


def hold(host: str) -> None:
    with socket.create_connection((host, PORT), timeout=10) as sock:
        address = sock.getsockname()[0]
        check(address == TRUSTED_PEER, f"the idle client runs at {address}")
        sock.settimeout(None)
        print("holding an idle connection", flush=True)
        try:
            sock.recv(1)
        except OSError:
            pass


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("ready").add_argument("--user", required=True)
    modes.add_parser("hold")
    foreign_parser = modes.add_parser("foreign")
    foreign_parser.add_argument("--user", required=True)
    checks_parser = modes.add_parser("checks")
    for name in ("--user-a", "--user-b", "--cli-name"):
        checks_parser.add_argument(name, required=True)
    checks_parser.add_argument("--cli-person", type=int, required=True)
    ha_parser = modes.add_parser("ha")
    for name in ("--user-a", "--cli-name", "--control"):
        ha_parser.add_argument(name, required=True)
    args = parser.parse_args()
    proxy = Proxy(args.host, os.environ["SMOKE_SENTINEL"], os.environ["SMOKE_TOKEN"])
    try:
        match args.mode:
            case "ready":
                ready(proxy, args.user)
            case "checks":
                checks(proxy, args)
            case "foreign":
                foreign(args.host, args.user)
            case "hold":
                hold(args.host)
            case "ha":
                ha(proxy, args)
    except Failure as failure:
        print(f"FAIL {failure}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
