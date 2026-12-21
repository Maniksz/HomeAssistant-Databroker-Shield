"""The panel's HTTP shell behind Home Assistant Ingress.

Thin I/O around the pure core: ``ui_forms`` parses a submission, the owned
functions of ``people``, ``confirmation`` and ``approval`` read and write,
``ui_pages`` renders. The overview's numbers come from ``ha_store.read_metrics``,
as the sensors' do. A person's sent letters are read here with their outcome,
deadline and follow-up times only: no reference, Message-ID or reply reaches
the page.
After each person-scoped write the person's drafts are derived again. Each
submission carried out calls ``on_change`` once. A connection
from any peer but the trusted one is closed before a handler thread starts
and before a byte is sent. Every answer, the stdlib's own refusals included,
is one of the shell's pages with the policy headers; nothing is logged per
request, and an unexpected error logs its class only.

Each request that needs the database opens its own connection and closes it
before the answer is written, so no ``-wal`` file outlives a request.
"""

import dataclasses
import importlib.resources
import re
import sqlite3
import sys
import threading
import urllib.parse
from collections.abc import Callable, Mapping
from contextlib import closing
from datetime import datetime
from email.message import Message
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import BinaryIO, TextIO

from databroker_shield import (
    approval,
    confirmation,
    followups,
    ha_store,
    people,
    requests,
    ui_pages,
)
from databroker_shield.applicability import active_fields
from databroker_shield.approval import Approval, Requeued
from databroker_shield.confirmation import CodeRefused, Entry, Refusal
from databroker_shield.imap_client import Factory
from databroker_shield.mailbox_check import (
    BlockedUntilRestart,
    Busy,
    CheckAnswer,
    CoolingDown,
    MailboxCheck,
    NotConfigured,
)
from databroker_shield.people import HaUser
from databroker_shield.requests import (
    HANDED_OVER,
    FollowupKind,
    FollowupState,
    LetterState,
    NothingToDraft,
    OutcomeState,
    sql_list,
)
from databroker_shield.settings import MailboxSettings, SmtpSettings
from databroker_shield.smtp_client import LoginOutcome
from databroker_shield.store import load_current, parse_utc
from databroker_shield.sync import StoredRecord
from databroker_shield.ui_forms import (
    MAX_BODY_BYTES,
    AddIdentity,
    AddPerson,
    AddRegion,
    ApproveAll,
    BadForm,
    Command,
    ConfirmCode,
    DeleteIdentity,
    DeletePerson,
    Field,
    FieldError,
    Form,
    FormErrors,
    Problem,
    RemoveRegion,
    RenamePerson,
    RequestCode,
    Requeue,
    SetIdentityStatus,
    WithdrawApproval,
    check_token,
    decode_body,
    form_for_path,
    parse_command,
    parse_row_id,
    posted_values,
)
from databroker_shield.ui_pages import (
    LetterOutcome,
    MailboxView,
    OverviewView,
    PersonView,
    form_tokens,
)
from databroker_shield.ui_text import Banner, FixedPage, Notice
from databroker_shield.upstream import RecordKey, RecordKind

_HTML = "text/html; charset=utf-8"
_CSS = "text/css; charset=utf-8"
_FORM_TYPE = "application/x-www-form-urlencoded"
_POLICY_HEADERS = (
    (
        "Content-Security-Policy",
        "default-src 'none'; style-src 'self'; form-action 'self';"
        " frame-ancestors 'self'; base-uri 'none'",
    ),
    ("Cache-Control", "no-store"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
)
# ASCII digits only: int() would also take '+5', '1_0' or other scripts' digits.
_LENGTH = re.compile(r"[0-9]{1,18}")
_STYLE = (importlib.resources.files("databroker_shield") / "style.css").read_bytes()
_TEST_NOTICES: Mapping[type, Notice | None] = {
    NotConfigured: None,
    Busy: Notice.BUSY,
    CoolingDown: Notice.COOLING,
    BlockedUntilRestart: Notice.BLOCKED,
}
"""The notice after a connection test that did not run; one that ran shows its result."""
_CODE_BANNERS: Mapping[Refusal | Entry, Banner] = {
    Refusal.WORK_MAILBOX: Banner.CODE_WORK_MAILBOX,
    Refusal.TOO_SOON: Banner.CODE_TOO_SOON,
    Refusal.OWNER_LIMIT: Banner.CODE_LIMIT,
    Refusal.ADDRESS_LIMIT: Banner.CODE_LIMIT,
    Entry.WRONG: Banner.CODE_WRONG,
    Entry.EXPIRED: Banner.CODE_EXPIRED,
    Entry.NO_CODE: Banner.NO_CODE,
}
"""Why a code was not queued or an entered code confirmed nothing."""


class _NotDone(Exception):
    """A code or approval command that was refused; the page says why with its banner."""

    def __init__(self, banner: Banner) -> None:
        super().__init__(banner.value)
        self.banner = banner


def _nothing() -> None:
    """The default ``on_change``: nobody listens."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Panel:
    """Everything the shell needs, injected; ``cli`` wires the production values."""

    trusted_peer: str
    """The only peer address served: the Supervisor's Ingress proxy in production."""
    open_database: Callable[[], sqlite3.Connection]
    mailbox: MailboxSettings | None
    """The mailbox settings the app started with; the options file is never read again."""
    imap_factory: Factory
    smtp: SmtpSettings | None
    """The sending settings the app started with; without them nothing is offered to send."""
    smtp_login: Callable[[SmtpSettings], LoginOutcome]
    """The connection test's SMTP login; ``smtp_client.log_in`` in production."""
    login_refused: threading.Event
    """Set once a mail server refused the login; shared with the sender until the app restarts."""
    key: bytes
    """The per-process CSRF key."""
    code_key: bytes
    """The per-process key of the confirmation codes' MACs; the sender gets the same one."""
    clock: Callable[[], datetime]
    err: TextIO
    timeout: float = 10.0
    """Seconds a connection may stay silent before it is closed."""
    on_change: Callable[[], None] = _nothing
    """Called once after each submission carried out, before its redirect is sent.

    Also when it changed nothing, such as a region added twice, and after an approval
    refused because the data changed, whose derivation stays; never after any other
    refused, forbidden, not-found or failed submission, a connection test or a page view.
    """


class BindError(Exception):
    """The panel cannot listen on its address; the message holds no secret."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Answer:
    status: HTTPStatus
    body: bytes = b""
    content_type: str = _HTML
    location: str | None = None
    """A relative URL, for a redirect."""


class PanelServer(ThreadingHTTPServer):
    """The panel's server; its connection test is the one of the process."""

    def __init__(self, address: tuple[str, int], panel: Panel) -> None:
        self.panel = panel
        self.check = MailboxCheck(
            panel.mailbox,
            connect=panel.imap_factory,
            clock=panel.clock,
            smtp=panel.smtp,
            smtp_login=panel.smtp_login,
            login_refused=panel.login_refused,
        )
        super().__init__(address, _Handler)
        self.thread = threading.Thread(
            target=self.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )

    def verify_request(self, request: object, client_address: tuple[str, int]) -> bool:
        """Runs before a handler thread starts; False closes the connection without a byte."""
        return client_address[0] == self.panel.trusted_peer

    def handle_error(self, request: object, client_address: tuple[str, int]) -> None:
        """An error outside an answer, such as a client gone while writing: one line only."""
        _log_unexpected(self.panel.err, sys.exception())


def start(address: tuple[str, int], panel: Panel) -> PanelServer:
    """Bind ``address`` and serve from a daemon thread."""
    try:
        server = PanelServer(address, panel)
    except OSError as error:
        host, port = address
        raise BindError(f"the panel cannot listen on {host}:{port}: {error.strerror}") from None
    server.thread.start()
    return server


def stop(server: PanelServer) -> None:
    server.shutdown()
    server.server_close()
    server.thread.join()


class _Handler(BaseHTTPRequestHandler):
    """One request: user header, then the GET or POST flow; HTTP/1.0, one answer per connection."""

    server: PanelServer

    def setup(self) -> None:
        self.timeout = self.server.panel.timeout
        super().setup()

    def parse_request(self) -> bool:
        """The stdlib's parse, refusing HTTP/0.9: such a request carries no headers at all."""
        if not super().parse_request():
            return False
        if self.request_version == "HTTP/0.9":
            self.send_error(HTTPStatus.BAD_REQUEST)
            return False
        return True

    def do_GET(self) -> None:
        self._reply(self._get)

    def do_POST(self) -> None:
        self._reply(self._post)

    def send_error(self, code: int, message: str | None = None, explain: str | None = None):
        """The stdlib's own refusals, such as a bad request line, get the fixed page too."""
        _write(self.wfile, _fixed(HTTPStatus(code), FixedPage.BAD_REQUEST))

    def log_message(self, format: str, *args: object) -> None:
        """Silenced: the panel writes no access log (R15)."""

    def _reply(self, respond: Callable[[HaUser], Answer]) -> None:
        try:
            user = _user(self.headers)
            if user is None:
                answer = _fixed(HTTPStatus.FORBIDDEN, FixedPage.NO_USER)
            else:
                answer = respond(user)
        except Exception as error:  # every failure becomes a page; its text is never shown
            answer = _failure(error, self.server.panel.err)
        _write(self.wfile, answer)

    def _get(self, user: HaUser) -> Answer:
        panel = self.server.panel
        url = urllib.parse.urlsplit(self.path)
        query = urllib.parse.parse_qs(url.query)
        notice = ui_pages.parse_notice(_one(query, "done"))
        match url.path:
            case "/style.css":
                return Answer(status=HTTPStatus.OK, body=_STYLE, content_type=_CSS)
            case "/mailbox":
                with closing(panel.open_database()) as conn:
                    pause = approval.active_pause(conn, panel.clock())
                view = MailboxView(
                    tokens=form_tokens(panel.key, user),
                    mailbox=panel.mailbox,
                    last=self.server.check.last(),
                    sending=panel.smtp is not None,
                    pause=pause,
                    blocked=panel.login_refused.is_set(),
                    notice=notice,
                )
                return Answer(status=HTTPStatus.OK, body=ui_pages.mailbox_page(view))
            case "/":
                person_id = None
            case "/person":
                person_id = parse_row_id(_one(query, "id"))
                if person_id is None:
                    raise people.NotFound()
            case _:
                raise people.NotFound()
        with closing(panel.open_database()) as conn:
            page = _form_page(conn, panel, user, person_id, notice=notice)
        return Answer(status=HTTPStatus.OK, body=page)

    def _post(self, user: HaUser) -> Answer:
        panel = self.server.panel
        form = form_for_path(urllib.parse.urlsplit(self.path).path.removeprefix("/"))
        if form is None:
            raise people.NotFound()
        length = _body_length(self.headers)
        if isinstance(length, Answer):
            return length
        fields = decode_body(self.rfile.read(length))
        if _forged(self.headers, panel.key, user, form, fields):
            return _fixed(HTTPStatus.FORBIDDEN, FixedPage.FORBIDDEN)
        if form is Form.MAILBOX_TEST:
            return _redirect(_mailbox_location(self.server.check.run()))
        with closing(panel.open_database()) as conn:
            return _submit(conn, panel, user, form, fields)


def _user(headers: Message) -> HaUser | None:
    try:
        return people.parse_ha_user(headers.get_all(people.USER_HEADER, []))
    except people.InvalidValue:
        return None


def _one(query: Mapping[str, list[str]], name: str) -> str | None:
    values = query.get(name, [])
    return values[0] if len(values) == 1 else None


def _body_length(headers: Message) -> int | Answer:
    """The body's length, checked before a byte of it is read; or the refusal."""
    lengths = headers.get_all("Content-Length", [])
    if (
        "Transfer-Encoding" in headers
        or len(lengths) != 1
        or not _LENGTH.fullmatch(lengths[0])
        or headers.get_content_type() != _FORM_TYPE
    ):
        return _fixed(HTTPStatus.BAD_REQUEST, FixedPage.BAD_REQUEST)
    length = int(lengths[0])
    if length > MAX_BODY_BYTES:
        return _fixed(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, FixedPage.BAD_REQUEST)
    return length


def _forged(
    headers: Message, key: bytes, user: HaUser, form: Form, fields: Mapping[str, str]
) -> bool:
    """A cross-site POST, or one without this process's token for this user and form (KTD6)."""
    sites = headers.get_all("Sec-Fetch-Site", [])
    if any(site != "same-origin" for site in sites):
        return True
    return not check_token(key, user, form, fields.get(Field.TOKEN))


def _submit(
    conn: sqlite3.Connection, panel: Panel, user: HaUser, form: Form, fields: Mapping[str, str]
) -> Answer:
    """Parse and carry out one form: redirect, or the page again with why it was not done."""
    # The panel offers only regions requests are drafted for; the CLI adds any listed one.
    offered = frozenset(p.code for p in people.listed_places(conn) if p.first_buildout)
    command = parse_command(form, fields, listed=offered)
    if isinstance(command, FormErrors):
        page = _form_page(conn, panel, user, command.person_id, refill=command)
        return Answer(status=HTTPStatus.BAD_REQUEST, body=page)
    now = panel.clock()
    try:
        location, person_id = _execute(conn, panel, user, command, now)
    except _NotDone as refused:
        if refused.banner is Banner.DATA_CHANGED:
            panel.on_change()  # the approval's derivation stays
        page = _form_page(conn, panel, user, command.person_id, banner=refused.banner)
        return Answer(status=HTTPStatus.BAD_REQUEST, body=page)
    except people.LastCurrentEmail:
        page = _form_page(conn, panel, user, command.person_id, banner=Banner.LAST_CURRENT_EMAIL)
        return Answer(status=HTTPStatus.BAD_REQUEST, body=page)
    except people.UnlistedRegion:
        # A sync delisted the place after ``listed`` was read: the parser's own answer.
        refill = FormErrors(
            form=form,
            person_id=command.person_id,
            values=posted_values(fields),
            errors={Field.REGION: FieldError(problem=Problem.NOT_LISTED)},
        )
        page = _form_page(conn, panel, user, command.person_id, refill=refill)
        return Answer(status=HTTPStatus.BAD_REQUEST, body=page)
    except sqlite3.OperationalError as error:
        if not _is_busy(error):
            raise
        refill = FormErrors(
            form=form,
            person_id=parse_row_id(fields.get(Field.PERSON)),
            values=posted_values(fields),
            errors={},
        )
        page = _form_page(conn, panel, user, refill.person_id, refill=refill, banner=Banner.BUSY)
        return Answer(status=HTTPStatus.SERVICE_UNAVAILABLE, body=page)
    if person_id is not None:
        _derive_after_write(conn, person_id, now)
    panel.on_change()
    return _redirect(location)


def _execute(
    conn: sqlite3.Connection, panel: Panel, user: HaUser, command: Command, now: datetime
) -> tuple[str, int | None]:
    """Carry out one owned write; return the relative URL to show next and whose drafts follow.

    The person is None after the person was deleted, or when only a code was asked
    for: there is nobody to derive for. A refused code command raises ``_NotDone``.
    """
    match command:
        case AddPerson(name=name, email=email):
            person_id = people.add_owned_person(conn, user, name, email, now=now)
            return _person_url(person_id, Notice.ADDED), person_id
        case AddIdentity() | SetIdentityStatus() | DeleteIdentity():
            return _execute_identity(conn, user, command, now)
        case AddRegion(person_id=person_id, region=region):
            created = people.add_owned_region(conn, user, person_id, region, now=now)
            return _person_url(person_id, _added(created)), person_id
        case RemoveRegion(person_id=person_id, region=region):
            people.remove_owned_region(conn, user, person_id, region)
            return _person_url(person_id, Notice.REMOVED), person_id
        case DeletePerson(person_id=person_id):
            people.delete_owned_person(conn, user, person_id)
            return f"./?done={Notice.DELETED}", None
        case RenamePerson(person_id=person_id, name=name):
            people.rename_owned_person(conn, user, person_id, name)
            return _person_url(person_id, Notice.SAVED), person_id
        case RequestCode() | ConfirmCode():
            return _execute_code(conn, panel, user, command, now)
        case ApproveAll() | WithdrawApproval() | Requeue():
            return _execute_approval(conn, panel, user, command, now)


def _execute_identity(
    conn: sqlite3.Connection,
    user: HaUser,
    command: AddIdentity | SetIdentityStatus | DeleteIdentity,
    now: datetime,
) -> tuple[str, int | None]:
    """Add an identity, change its status or delete it."""
    match command:
        case AddIdentity(person_id=person_id, value=value, status=status):
            created = people.add_owned_identity(conn, user, person_id, value, status, now=now)
            return _person_url(person_id, _added(created)), person_id
        case SetIdentityStatus(person_id=person_id, identity_id=identity_id, status=status):
            people.set_owned_identity_status(conn, user, identity_id, status)
            return _person_url(person_id, Notice.SAVED), person_id
        case DeleteIdentity(person_id=person_id, identity_id=identity_id):
            people.delete_owned_identity(conn, user, identity_id)
            return _person_url(person_id, Notice.DELETED), person_id


def _execute_code(
    conn: sqlite3.Connection,
    panel: Panel,
    user: HaUser,
    command: RequestCode | ConfirmCode,
    now: datetime,
) -> tuple[str, int | None]:
    """Ask for a code or enter one; a refusal raises ``_NotDone`` with its banner."""
    match command:
        case RequestCode(person_id=person_id, identity_id=identity_id):
            _request_code(conn, panel, user, identity_id, now)
            return _person_url(person_id, Notice.CODE_QUEUED), None
        case ConfirmCode(person_id=person_id, identity_id=identity_id, code=code):
            entry = confirmation.confirm_code_owned(
                conn, user, identity_id, code, key=panel.code_key, now=now
            )
            if entry is not Entry.CONFIRMED:
                raise _NotDone(_CODE_BANNERS[entry])
            return _person_url(person_id, Notice.CONFIRMED), person_id


def _execute_approval(
    conn: sqlite3.Connection,
    panel: Panel,
    user: HaUser,
    command: ApproveAll | WithdrawApproval | Requeue,
    now: datetime,
) -> tuple[str, int | None]:
    """Approve, withdraw or send a letter again; data changed since the page raises ``_NotDone``.

    The page offers approving and sending again only with SMTP settings, so such a
    post without them is malformed (R21). Approving derives in its own transaction.
    """
    match command:
        case ApproveAll(person_id=person_id, digest=digest):
            smtp = _smtp(panel)
            outcome = approval.approve_owned(
                conn, user, person_id, digest, now=now, work_mailbox=smtp.address
            )
            if outcome is Approval.CHANGED:
                raise _NotDone(Banner.DATA_CHANGED)
            notice = Notice.APPROVED if outcome is Approval.APPROVED else Notice.APPROVAL_UNCHANGED
            return _person_url(person_id, notice), None
        case WithdrawApproval(person_id=person_id):
            withdrawn = approval.withdraw_owned(conn, user, person_id)
            notice = Notice.WITHDRAWN_IN_TRANSIT if withdrawn.in_transit else Notice.WITHDRAWN
            return _person_url(person_id, notice), person_id
        case Requeue(person_id=person_id, letter_id=letter_id):
            _smtp(panel)
            requeued = approval.requeue_owned(conn, user, person_id, letter_id)
            notice = (
                Notice.REQUEUED if requeued is Requeued.QUEUED else Notice.REQUEUE_NEEDS_APPROVAL
            )
            return _person_url(person_id, notice), person_id


def _smtp(panel: Panel) -> SmtpSettings:
    if panel.smtp is None:
        raise BadForm("nothing is sent without SMTP settings")
    return panel.smtp


def _request_code(
    conn: sqlite3.Connection, panel: Panel, user: HaUser, identity_id: int, now: datetime
) -> None:
    """Queue a code; the page offers none without sending, so such a post is malformed (R21)."""
    smtp = _smtp(panel)
    try:
        confirmation.request_code_owned(conn, user, identity_id, work_mailbox=smtp.address, now=now)
    except CodeRefused as refused:
        raise _NotDone(_CODE_BANNERS[refused.reason]) from None


def _derive_after_write(conn: sqlite3.Connection, person_id: int, now: datetime) -> None:
    """Derive the person's drafts once their write committed (KTD15).

    A busy database does not fail the answer: the write stands, and the next
    derivation, at the latest the next cycle's, catches up.
    """
    try:
        requests.derive_drafts(conn, now=now, person_id=person_id)
    except sqlite3.OperationalError as error:
        if not _is_busy(error):
            raise


def _added(created: bool) -> Notice:
    return Notice.ADDED if created else Notice.UNCHANGED


def _person_url(person_id: int, notice: Notice) -> str:
    return f"person?id={person_id}&done={notice}"


def _mailbox_location(answer: CheckAnswer) -> str:
    notice = _TEST_NOTICES.get(type(answer), Notice.TEST_RUN)
    return "mailbox" if notice is None else f"mailbox?done={notice}"


def _form_page(
    conn: sqlite3.Connection,
    panel: Panel,
    user: HaUser,
    person_id: int | None,
    *,
    refill: FormErrors | None = None,
    banner: Banner | None = None,
    notice: Notice | None = None,
) -> bytes:
    """The overview, or the page of a person ``user`` owns; NotFound for any other person."""
    tokens = form_tokens(panel.key, user)
    if person_id is None:
        persons = tuple(people.list_owned_persons(conn, user))
        view = OverviewView(
            tokens=tokens,
            persons=persons,
            mailbox_ready=panel.mailbox is not None,
            metrics=ha_store.read_metrics(conn, panel.clock()),
            refill=refill,
            banner=banner,
            notice=notice,
        )
        return ui_pages.overview_page(view)
    person = people.owned_person(conn, user, person_id)
    places = people.listed_places(conn)
    now = panel.clock()
    records = load_current(conn)
    applicable = requests.applicable_brokers(person.regions, records, now)
    return ui_pages.person_page(
        PersonView(
            tokens=tokens,
            person=person,
            places=places,
            brokers=0 if isinstance(applicable, NothingToDraft) else len(applicable),
            review=approval.review_owned(conn, user, person_id, now=now, smtp=panel.smtp),
            nothing_to_draft=applicable if isinstance(applicable, NothingToDraft) else None,
            sending=panel.smtp is not None,
            pause=approval.active_pause(conn, now),
            blocked=panel.login_refused.is_set(),
            codes=confirmation.live_codes(conn, user, person_id, now=now),
            outcomes=_letter_outcomes(conn, person_id, records),
            waiting_rounds=approval.waiting_rounds(conn, person_id),
            now=now,
            refill=refill,
            banner=banner,
            notice=notice,
        )
    )


def _letter_outcomes(
    conn: sqlite3.Connection, person_id: int, records: Mapping[RecordKey, StoredRecord]
) -> tuple[LetterOutcome, ...]:
    """The person's letters still handed over, sent or unknown, that have an outcome.

    The bounce time is the first bounce of the original that may pass; a refused
    rebuttal or reminder comes along, as the next step depends on it.
    """
    names = {
        key: fields["name"] for key, fields in active_fields(records, RecordKind.BROKER).items()
    }
    refused = (
        "SELECT f.created_at FROM followup f WHERE f.letter_id = l.id"
        f" AND f.state = '{FollowupState.REFUSED.value}' AND f.kind = "
    )
    rows = conn.execute(
        "SELECT l.broker_key, l.state, o.state, o.deadline_at, o.rebutted_at, o.reminded_at,"
        " l.redirect_to, o.redirected_at,"
        " (SELECT min(r.received_at) FROM reply r WHERE r.letter_id = l.id"
        f"  AND {followups.ORIGINAL_BOUNCE}),"
        f" EXISTS ({refused}'{FollowupKind.REBUTTAL.value}'),"
        f" ({refused}'{FollowupKind.REMINDER.value}')"
        " FROM letter l JOIN outcome o ON o.letter_id = l.id"
        f" WHERE l.person_id = ? AND l.state IN {sql_list(HANDED_OVER)} ORDER BY l.id",
        (person_id,),
    )
    return tuple(
        LetterOutcome(
            broker=names.get(broker_key, broker_key),
            delivery=LetterState(delivery),
            state=OutcomeState(state),
            deadline_at=datetime.fromisoformat(deadline_at),
            rebutted_at=parse_utc(rebutted_at),
            reminded_at=parse_utc(reminded_at),
            bounced_at=parse_utc(bounced_at),
            rebuttal_refused=bool(rebuttal_refused),
            reminder_refused_at=parse_utc(reminder_refused_at),
            redirect_to=redirect_to,
            redirected_at=parse_utc(redirected_at),
        )
        for (
            broker_key,
            delivery,
            state,
            deadline_at,
            rebutted_at,
            reminded_at,
            redirect_to,
            redirected_at,
            bounced_at,
            rebuttal_refused,
            reminder_refused_at,
        ) in rows
    )


def _failure(error: Exception, err: TextIO) -> Answer:
    """The page for a request that raised: one decision for every handler."""
    match error:
        case people.NotFound():
            return _fixed(HTTPStatus.NOT_FOUND, FixedPage.NOT_FOUND)
        case BadForm():
            return _fixed(HTTPStatus.BAD_REQUEST, FixedPage.BAD_REQUEST)
        case sqlite3.OperationalError() if _is_busy(error):
            return _fixed(HTTPStatus.SERVICE_UNAVAILABLE, FixedPage.RETRY)
    _log_unexpected(err, error)
    return _fixed(HTTPStatus.INTERNAL_SERVER_ERROR, FixedPage.ERROR)


def _is_busy(error: sqlite3.OperationalError) -> bool:
    """The database is locked by another connection past the busy timeout."""
    # Only errors raised by SQLite carry the code; one raised in Python has none.
    return getattr(error, "sqlite_errorcode", 0) & 0xFF == sqlite3.SQLITE_BUSY


def _log_unexpected(err: TextIO, error: BaseException | None) -> None:
    # The class only: an error's text could carry personal data or a secret (R15).
    print(f"ui: unexpected {type(error).__name__}", file=err)


def _fixed(status: HTTPStatus, page: FixedPage) -> Answer:
    return Answer(status=status, body=ui_pages.fixed_page(page))


def _redirect(location: str) -> Answer:
    return Answer(status=HTTPStatus.SEE_OTHER, location=location)


def _write(wfile: BinaryIO, answer: Answer) -> None:
    """The one writer of every answer: status line and headers written whatever the request."""
    headers = [
        ("Content-Type", answer.content_type),
        ("Content-Length", str(len(answer.body))),
        *_POLICY_HEADERS,
    ]
    if answer.location is not None:
        headers.append(("Location", answer.location))
    lines = [f"HTTP/1.0 {answer.status.value} {answer.status.phrase}"]
    lines += [f"{name}: {value}" for name, value in headers]
    wfile.write(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + answer.body)
