"""The panel's mailbox connection test: connect, log in, list folders, log out.

It reuses ``open_mailbox``, so it sends only CAPABILITY, LOGIN, LIST and
LOGOUT, and the password stays inside the login call. With sending set up, it
then logs in to SMTP with ``smtp_client.log_in`` and quits without sending; an
IMAP failure skips that step, so a wrong password is tried once. After "login
refused" from either server, here or in the sender, no test runs again and
nothing is sent until the app restarts, so a wrong password cannot lock the
account. An unexpected error is named by its class only, because its text could
carry a secret.
"""

import dataclasses
import threading
from collections.abc import Callable
from datetime import datetime, timedelta

from databroker_shield.imap_client import Factory, MailboxError, MailboxFailure, open_mailbox
from databroker_shield.imap_wire import choose_folders
from databroker_shield.matching import FolderRole
from databroker_shield.settings import MailboxSettings, SmtpSettings
from databroker_shield.smtp_client import (
    ConnectFailed,
    LoggedIn,
    LoginOutcome,
    LoginRefused,
    TlsFailed,
    UnexpectedError,
    log_in,
)

COOLDOWN = timedelta(seconds=60)


@dataclasses.dataclass(frozen=True, slots=True)
class Ok:
    """Connected, logged in, listed the folders and logged out."""

    roles: tuple[FolderRole, ...]
    """The folder roles found, main before junk."""


@dataclasses.dataclass(frozen=True, slots=True)
class Failed:
    """One of the fixed failure categories of the IMAP connection."""

    category: MailboxFailure


@dataclasses.dataclass(frozen=True, slots=True)
class Unexpected:
    """Any other error, which is not expected from the mail server."""

    name: str
    """The exception's class name; never its message."""


@dataclasses.dataclass(frozen=True, slots=True)
class BlockedUntilRestart:
    """The server refused the login earlier; no test runs until the app restarts."""


@dataclasses.dataclass(frozen=True, slots=True)
class NotConfigured:
    """The app started without mailbox settings."""


@dataclasses.dataclass(frozen=True, slots=True)
class Busy:
    """Another test is running right now."""


@dataclasses.dataclass(frozen=True, slots=True)
class CoolingDown:
    """The previous test started less than 60 seconds ago."""

    until: datetime
    """When the next test may run: 60 seconds after the previous one started."""


type CheckOutcome = Ok | Failed | Unexpected
type Refusal = NotConfigured | Busy | BlockedUntilRestart | CoolingDown
type CheckAnswer = CheckOutcome | Refusal

LOGIN_REFUSED = Failed(category=MailboxFailure.LOGIN)
"""The outcome that blocks every further test until the app restarts."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class LastCheck:
    """The outcome of the last test that ran, and when it started."""

    outcome: CheckOutcome
    at: datetime


class MailboxCheck:
    """The one connection test of the process, with the mailbox settings the app started with."""

    def __init__(
        self,
        mailbox: MailboxSettings | None,
        *,
        connect: Factory,
        clock: Callable[[], datetime],
        smtp: SmtpSettings | None = None,
        smtp_login: Callable[[SmtpSettings], LoginOutcome] = log_in,
        login_refused: threading.Event | None = None,
    ) -> None:
        self._mailbox = mailbox
        self._connect = connect
        self._clock = clock
        self._smtp = smtp
        self._smtp_login = smtp_login
        self._login_refused = threading.Event() if login_refused is None else login_refused
        """Set once a mail server refused the login; the sender shares it."""
        self._lock = threading.Lock()
        self._last: LastCheck | None = None

    def last(self) -> LastCheck | None:
        """The last test that ran; refused runs leave it unchanged. None before the first."""
        return self._last

    def run(self) -> CheckAnswer:
        """Run one test, unless one runs now, ran less than 60 s ago, or the login was refused."""
        # Checked first, so the test only ever receives real settings.
        if self._mailbox is None:
            return NotConfigured()
        if not self._lock.acquire(blocking=False):
            return Busy()
        try:
            return self._run_alone(self._mailbox)
        finally:
            self._lock.release()

    def _run_alone(self, mailbox: MailboxSettings) -> CheckAnswer:
        if self._login_refused.is_set():
            return BlockedUntilRestart()
        now = self._clock()
        cooling = _cooling(self._last, now)
        if cooling is not None:
            return cooling
        outcome = self._test(mailbox)
        if outcome == LOGIN_REFUSED:
            self._login_refused.set()
        self._last = LastCheck(outcome=outcome, at=now)
        return outcome

    def _test(self, mailbox: MailboxSettings) -> CheckOutcome:
        try:
            with open_mailbox(mailbox, self._connect) as session:
                found = Ok(roles=tuple(choose_folders(session.folders())))
            if self._smtp is None:
                return found
            return _smtp_outcome(self._smtp_login(self._smtp), found)
        except MailboxError as error:
            return Failed(category=error.category)
        except UnexpectedError as error:
            return Unexpected(name=error.name)
        except Exception as error:  # its text could carry the password (R15)
            return Unexpected(name=type(error).__name__)


def _cooling(last: LastCheck | None, now: datetime) -> CoolingDown | None:
    if last is None:
        return None
    until = last.at + COOLDOWN
    if now < until:
        return CoolingDown(until=until)
    return None


def _smtp_outcome(login: LoginOutcome, found: Ok) -> CheckOutcome:
    """The SMTP login's outcome in the categories the panel shows for the mailbox."""
    match login:
        case LoggedIn():
            return found
        case LoginRefused():
            return LOGIN_REFUSED
        case ConnectFailed():
            return Failed(category=MailboxFailure.CONNECT)
        case TlsFailed():
            return Failed(category=MailboxFailure.TLS)
    return Failed(category=MailboxFailure.PROTOCOL)
