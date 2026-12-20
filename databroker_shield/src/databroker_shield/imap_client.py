"""The one IMAP connection: log in, read folders and mails read-only, log out.

A thin adapter over ``imaplib``. It sends only CAPABILITY, LOGIN, LIST,
EXAMINE, UID SEARCH, UID FETCH and LOGOUT. UID SEARCH asks for all UIDs or for
mail that refers to the app's letters (HEADER, SUBJECT, FROM, BODY, OR,
SINCE). UID FETCH asks for UID, receipt date and the ``From`` header; for a
candidate, the reply headers and ``BODYSTRUCTURE``; and for an attributed
candidate, parts capped at ``PART_CAP`` octets. Every body fetch uses
``BODY.PEEK``, so the mailbox is never changed. Every failure becomes a
``MailboxError`` with a fixed one-line message and no chained exception, so
neither server text nor the password reaches the user. Reading a candidate's
answer is left to the caller, so one unreadable mail cannot fail the others.
"""

import contextlib
import imaplib
import ssl
from collections.abc import Callable, Iterator, Sequence
from datetime import datetime
from enum import StrEnum

from databroker_shield.imap_wire import (
    FetchBatch,
    Fetched,
    Folder,
    candidate_searches,
    parse_fetch,
    parse_fetch_items,
    parse_list,
    parse_search,
)
from databroker_shield.settings import MailboxSettings

TIMEOUT_SECONDS = 30
FETCH_ITEMS = "(UID INTERNALDATE BODY.PEEK[HEADER.FIELDS (FROM)])"
HEAD_ITEMS = (
    "(UID INTERNALDATE BODY.PEEK[HEADER.FIELDS (FROM MESSAGE-ID IN-REPLY-TO REFERENCES SUBJECT"
    " AUTO-SUBMITTED PRECEDENCE LIST-UNSUBSCRIBE CONTENT-TYPE)] BODYSTRUCTURE)"
)
PART_CAP = 16 * 1024
"""Octets of one part a reply's class is read from; the rest is never fetched."""

type Factory = Callable[[str, int], imaplib.IMAP4]


class MailboxFailure(StrEnum):
    """Why talking to the mail server failed; the value is the fixed message."""

    CONNECT = "could not connect to the mail server"
    TLS = "TLS check of the mail server failed"
    LOGIN = "login refused by the mail server"
    LOST = "connection to the mail server was lost"
    PROTOCOL = "the mail server sent an unexpected answer"


class MailboxError(Exception):
    """Talking to the mail server failed; the message names only the category."""

    def __init__(self, category: MailboxFailure) -> None:
        super().__init__(category.value)
        self.category = category


def tls_connection(host: str, port: int) -> imaplib.IMAP4:
    """Connect over TLS with certificate and host name checks."""
    # Without a context imaplib checks neither the certificate nor the host name.
    return imaplib.IMAP4_SSL(
        host, port, ssl_context=ssl.create_default_context(), timeout=TIMEOUT_SECONDS
    )


class Mailbox:
    """A logged-in, read-only session. Create with ``open_mailbox``."""

    def __init__(self, conn: imaplib.IMAP4) -> None:
        self._conn: imaplib.IMAP4 | None = conn

    def folders(self) -> tuple[Folder, ...]:
        with _failures(MailboxFailure.PROTOCOL):
            return parse_list(_ok(self._conn.list()))

    def uids(self, folder: Folder) -> tuple[int, ...]:
        """Open ``folder`` read-only and list all its UIDs."""
        with _failures(MailboxFailure.PROTOCOL):
            _ok(self._conn.select(folder.token, readonly=True))
            return parse_search(_ok(self._conn.uid("SEARCH", "ALL")))

    def fetch(self, uids: Sequence[int]) -> FetchBatch:
        uid_set = ",".join(map(str, uids))
        with _failures(MailboxFailure.PROTOCOL):
            return parse_fetch(_ok(self._conn.uid("FETCH", uid_set, FETCH_ITEMS)))

    def candidates(
        self, *, message_ids: Sequence[str], references: Sequence[str], since: datetime
    ) -> tuple[int, ...]:
        """The UIDs in the examined folder of mail that refers to one of the app's letters."""
        searches = candidate_searches(message_ids=message_ids, references=references, since=since)
        found: set[int] = set()
        with _failures(MailboxFailure.PROTOCOL):
            for criteria in searches:
                found.update(parse_search(_ok(self._conn.uid("SEARCH", criteria))))
        return tuple(sorted(found))

    def heads(self, uids: Sequence[int]) -> tuple[Fetched, ...]:
        """Step 1 for candidates; read each answer with ``imap_wire.parse_head``."""
        return self._fetch_items(uids, HEAD_ITEMS)

    def sections(self, uids: Sequence[int], sections: Sequence[str]) -> tuple[Fetched, ...]:
        """Step 2: the first ``PART_CAP`` octets of each section, such as ``1`` or ``3.HEADER``."""
        peeks = " ".join(f"BODY.PEEK[{section}]<0.{PART_CAP}>" for section in sections)
        return self._fetch_items(uids, f"(UID {peeks})")

    def _fetch_items(self, uids: Sequence[int], items: str) -> tuple[Fetched, ...]:
        if not uids:
            return ()
        uid_set = ",".join(map(str, uids))
        with _failures(MailboxFailure.PROTOCOL):
            return parse_fetch_items(_ok(self._conn.uid("FETCH", uid_set, items)))


@contextlib.contextmanager
def open_mailbox(settings: MailboxSettings, factory: Factory) -> Iterator[Mailbox]:
    """Connect and log in; log out when the block ends, or drop the connection on failure."""
    with _failures(MailboxFailure.CONNECT):
        conn = factory(settings.host, settings.port)
    mailbox = Mailbox(conn)
    try:
        with _failures(MailboxFailure.LOGIN):
            conn.login(settings.user, settings.password.reveal())
        yield mailbox
        with _failures(MailboxFailure.PROTOCOL):
            conn.logout()
    except BaseException:
        with contextlib.suppress(OSError):
            conn.shutdown()
        raise
    finally:
        # imaplib keeps the LOGIN line, password included, in its command log:
        # no reference may outlive the session, the caller's Mailbox included.
        mailbox._conn = None
        del conn


@contextlib.contextmanager
def _failures(category: MailboxFailure) -> Iterator[None]:
    """Turn any connection failure into a ``MailboxError`` of ``category`` or a closer one."""
    try:
        yield
    except ssl.SSLError:
        raise MailboxError(MailboxFailure.TLS) from None
    except imaplib.IMAP4.abort:
        raise MailboxError(MailboxFailure.LOST) from None
    except imaplib.IMAP4.error:
        raise MailboxError(category) from None
    except OSError:
        lost = MailboxFailure.CONNECT if category is MailboxFailure.CONNECT else MailboxFailure.LOST
        raise MailboxError(lost) from None
    except UnicodeError:
        raise MailboxError(MailboxFailure.PROTOCOL) from None


def _ok(response: tuple[str, list]) -> list:
    status, data = response
    if status != "OK":
        raise MailboxError(MailboxFailure.PROTOCOL)
    return data
