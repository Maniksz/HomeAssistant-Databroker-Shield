"""Whether a request may go out, and whether the daily budget lets a mail go now.

Pure module: plain values the shell builds from rows in, one answer out. No
database, no clock, no network. Sendability is computed and never stored:
approval and the sender both ask it, and the panel counts its reasons. The
budget counts the send log over a rolling 24 hours.
"""

import dataclasses
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from enum import StrEnum

from databroker_shield import contacts
from databroker_shield.people import Email, IdentityStatus, Person, usable_name
from databroker_shield.requests import (
    NothingToDraft,
    StoredLetter,
    StoredRequest,
    applicable_brokers,
    interval_ends,
)
from databroker_shield.sync import StoredRecord
from databroker_shield.upstream import RecordKey

DAY = timedelta(hours=24)
SPACING = timedelta(seconds=60)
"""The least time between two mails of any kind."""
CODES_A_DAY = 20
CODE_RESERVE = 5
"""Mails a day kept for codes from a limit of 10 up; below that half the limit."""


class Hold(StrEnum):
    """Why a request may not go out, in the order R10 checks them."""

    NO_OWNER = "no_owner"
    NO_CONFIRMED_ADDRESS = "no_confirmed_address"
    NAME_NOT_USABLE = "name_not_usable"
    NO_LONGER_APPLIES = "no_longer_applies"
    NO_MAIL_CONTACT = "no_mail_contact"
    INTERVAL = "interval"


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Sendable:
    recipient: str
    """The address the letter goes to, as resolved now."""


@dataclasses.dataclass(frozen=True, slots=True)
class Held:
    """A request that may not go out. Raises ``ValueError`` unless only an interval has an end."""

    reason: Hold
    until: datetime | None = None
    """When the interval ends, for ``INTERVAL`` only."""

    def __post_init__(self) -> None:
        if (self.reason is Hold.INTERVAL) != (self.until is not None):
            raise ValueError("an interval hold, and only that, has an end")


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Context:
    """Everything sendability reads besides the requests."""

    person: Person
    person_addresses: frozenset[str]
    """Every person's email addresses, of any status, confirmed or not."""
    work_mailbox: str | None
    """``None`` while no SMTP settings exist."""
    records: Mapping[RecordKey, StoredRecord]
    letters: tuple[StoredLetter, ...]
    """The person's letters."""
    now: datetime
    learned: Mapping[str, str] = dataclasses.field(default_factory=dict)
    """Broker key -> the address it named for requests (``contacts.learned_addresses``)."""

    @property
    def own_addresses(self) -> frozenset[str]:
        """Addresses no letter may go to: every person's and the work mailbox."""
        if self.work_mailbox is None:
            return self.person_addresses
        return self.person_addresses | {self.work_mailbox}


def sendable(
    requests: Iterable[StoredRequest], context: Context
) -> dict[StoredRequest, Sendable | Held]:
    """Whether each of the person's requests may go out now, with the first reason it may not."""
    person_hold = _person_hold(context.person)
    brokers = applicable_brokers(context.person.regions, context.records, context.now)
    applies = (
        set()
        if isinstance(brokers, NothingToDraft)
        else {(entry.key, basis.law) for entry in brokers for basis in entry.bases}
    )
    own = context.own_addresses
    held = interval_ends(context.letters, context.now)

    def check(request: StoredRequest) -> Sendable | Held:
        if person_hold is not None:
            return person_hold
        if (request.broker_key, request.law) not in applies:
            return Held(Hold.NO_LONGER_APPLIES)
        recipient = contacts.resolve(
            context.records, request.broker_key, own, learned=context.learned
        )
        if isinstance(recipient, contacts.NoContact):
            return Held(Hold.NO_MAIL_CONTACT)
        if request.broker_key in held:
            return Held(Hold.INTERVAL, until=held[request.broker_key])
        return Sendable(recipient=recipient)

    return {request: check(request) for request in requests}


def _person_hold(person: Person) -> Held | None:
    if person.owner is None:
        return Held(Hold.NO_OWNER)
    if not any(
        isinstance(identity.value, Email)
        and identity.status is IdentityStatus.CURRENT
        and identity.verified_at is not None
        for identity in person.identities
    ):
        return Held(Hold.NO_CONFIRMED_ADDRESS)
    if not usable_name(person.display_name):
        return Held(Hold.NAME_NOT_USABLE)
    return None


class PauseReason(StrEnum):
    """Why all sending pauses; ``send_pause.reason`` holds the same list."""

    QUOTA = "quota"
    RATE_LIMITED = "rate_limited"
    SPAM = "spam"


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Pause:
    """A pause of all sending that survives a restart (R16)."""

    until: datetime
    reason: PauseReason


class MailKind(StrEnum):
    """What a mail in the send log was; ``send_log.kind`` holds the same list."""

    CODE = "code"
    LETTER = "letter"


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class SentMail:
    kind: MailKind
    sent_at: datetime


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Ledger:
    """What the budget reads: the limit, the send log and the pause."""

    daily_limit: int
    sent: tuple[SentMail, ...]
    """The send log; rows older than 24 hours count only for the spacing."""
    pause_until: datetime | None


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Budget:
    """Whether a code and whether a letter may go now."""

    code: bool
    letter: bool


def budget(ledger: Ledger, now: datetime) -> Budget:
    """What the daily limit, the spacing and a pause let go at ``now``."""
    if ledger.pause_until is not None and now < ledger.pause_until:
        return Budget(code=False, letter=False)
    if any(now - mail.sent_at < SPACING for mail in ledger.sent):
        return Budget(code=False, letter=False)
    today = [mail.kind for mail in ledger.sent if now - mail.sent_at < DAY]
    under_limit = len(today) < ledger.daily_limit
    letters = ledger.daily_limit - _code_reserve(ledger.daily_limit)
    return Budget(
        code=under_limit and today.count(MailKind.CODE) < CODES_A_DAY,
        letter=under_limit and today.count(MailKind.LETTER) < letters,
    )


def days_for(letters: int, daily_limit: int) -> int:
    """How many days ``letters`` letters take at ``daily_limit``, after the code reserve."""
    a_day = daily_limit - _code_reserve(daily_limit)
    return -(-letters // a_day)


def _code_reserve(daily_limit: int) -> int:
    return min(CODE_RESERVE, daily_limit // 2)
