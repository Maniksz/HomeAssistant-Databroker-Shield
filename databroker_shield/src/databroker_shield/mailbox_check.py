"""The panel's mailbox connection test: connect, log in, list folders, log out.

It reuses ``open_mailbox``, so it sends only CAPABILITY, LOGIN, LIST and
LOGOUT, and the password stays inside the login call. After "login refused"
no test runs again until the app restarts, so a wrong password cannot lock
the account. An unexpected error is named by its class only, because its text
could carry a secret.
"""

import dataclasses
import threading
from collections.abc import Callable
from datetime import datetime, timedelta

from databroker_shield.imap_client import Factory, MailboxError, MailboxFailure, open_mailbox
from databroker_shield.imap_wire import choose_folders
from databroker_shield.matching import FolderRole
from databroker_shield.settings import MailboxSettings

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
    ) -> None:
        self._mailbox = mailbox
        self._connect = connect
        self._clock = clock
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
        now = self._clock()
        refusal = _refusal(self._last, now)
        if refusal is not None:
            return refusal
        outcome = _test(mailbox, self._connect)
        self._last = LastCheck(outcome=outcome, at=now)
        return outcome


def _refusal(last: LastCheck | None, now: datetime) -> Refusal | None:
    if last is None:
        return None
    if last.outcome == LOGIN_REFUSED:
        return BlockedUntilRestart()
    until = last.at + COOLDOWN
    if now < until:
        return CoolingDown(until=until)
    return None


def _test(mailbox: MailboxSettings, connect: Factory) -> CheckOutcome:
    try:
        with open_mailbox(mailbox, connect) as session:
            return Ok(roles=tuple(choose_folders(session.folders())))
    except MailboxError as error:
        return Failed(category=error.category)
    except Exception as error:  # its text could carry the password (R15)
        return Unexpected(name=type(error).__name__)
