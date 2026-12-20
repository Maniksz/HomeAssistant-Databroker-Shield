"""A letter's deadlines: when the broker must answer, and when the app follows up (KTD6).

Pure module: the letter's laws and the times the caller knows in, one
``Deadlines`` out. No database, no clock. Times are UTC, and every result keeps
the start's time of day, as ``requests.interval_ends`` does.

The law family decides the period. ``gdpr`` and ``uk_gdpr`` count in months
(the EDPB rule: same day next month, clamped to the month's end), ``ccpa``
counts 45 days whatever upstream lists, and every other law counts upstream's
``deadline_days``. An extension adds two months, 45 days or the same days again.
Both the deadline and the extended deadline are counted from the start, not
chained from each other, so a clamped first month cannot shorten the total:
start 31 May gives 30 June and, extended, 31 August. A letter takes the latest
date of its laws, and a date on a weekend moves to the Monday after.

An extension counts once, and only if it arrived before the deadline. The
extended deadline depends on the start alone, so a second extension cannot move
it again. The caller passes the time of the first extension: a later one after
the deadline would count as no extension at all.

The reminder waits one grace day past the deadline in force, and at least 14
days after a rebuttal. "Ohne Ergebnis" comes 14 days after the reminder that
was actually sent, which a mailbox outage may have delayed.
"""

import calendar
import dataclasses
from collections.abc import Iterable
from datetime import datetime, timedelta

from databroker_shield.letters import LawPart

_MONTH_RULE_LAWS = frozenset({"gdpr", "uk_gdpr"})
_MONTHS = 1
_EXTENSION_MONTHS = 2
# Laws whose days are statutory here, whatever upstream lists.
_FIXED_DAYS = {"ccpa": 45}

GRACE = timedelta(days=1)
REBUTTAL_FLOOR = timedelta(days=14)
NO_RESULT_AFTER = timedelta(days=14)


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Deadlines:
    deadline: datetime
    """The legal deadline, past weekends."""
    extended: datetime | None
    """The extended deadline, past weekends; ``None`` without an extension in time."""
    reminder_at: datetime
    """From this moment the reminder is due."""
    no_result_at: datetime | None
    """From this moment the outcome is "ohne Ergebnis"; ``None`` before a reminder went out."""


def letter_deadlines(
    laws: Iterable[LawPart],
    start: datetime,
    *,
    extension_at: datetime | None = None,
    rebuttal_at: datetime | None = None,
    reminded_at: datetime | None = None,
) -> Deadlines:
    """The deadlines of a letter covering ``laws`` and handed over at ``start``.

    ``start`` is ``sent_at``, or ``created_at`` for a letter in ``unknown``.
    ``extension_at`` is when the first extension arrived, ``rebuttal_at`` when
    the rebuttal went out and ``reminded_at`` when the reminder went out.
    Raises ``ValueError`` without a law.
    """
    periods = [_periods(part, start) for part in laws]
    deadline = _past_weekend(max(plain for plain, _ in periods))
    extended = None
    if extension_at is not None and extension_at < deadline:
        extended = _past_weekend(max(longer for _, longer in periods))
    return Deadlines(
        deadline=deadline,
        extended=extended,
        reminder_at=reminder_due(extended or deadline, rebuttal_at),
        no_result_at=None if reminded_at is None else no_result_due(reminded_at),
    )


def reminder_due(deadline_at: datetime, rebutted_at: datetime | None) -> datetime:
    """One grace day past the deadline in force, and at least 14 days after a rebuttal."""
    at = deadline_at + GRACE
    if rebutted_at is not None:
        at = max(at, rebutted_at + REBUTTAL_FLOOR)
    return at


def no_result_due(reminded_at: datetime) -> datetime:
    """When a letter reminded at ``reminded_at`` ends "ohne Ergebnis" without success."""
    return reminded_at + NO_RESULT_AFTER


def _periods(part: LawPart, start: datetime) -> tuple[datetime, datetime]:
    """The law's deadline and extended deadline, both counted from ``start``, before weekends."""
    if part.key in _MONTH_RULE_LAWS:
        return _add_months(start, _MONTHS), _add_months(start, _MONTHS + _EXTENSION_MONTHS)
    days = timedelta(days=_FIXED_DAYS.get(part.key, part.law.deadline_days))
    return start + days, start + 2 * days


def _add_months(moment: datetime, months: int) -> datetime:
    """The same day ``months`` later, clamped to that month's last day."""
    year, month_index = divmod(moment.month - 1 + months, 12)
    year += moment.year
    month = month_index + 1
    day = min(moment.day, calendar.monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)


def _past_weekend(moment: datetime) -> datetime:
    """Saturday and Sunday move to the Monday after; a weekday stays."""
    weekday = moment.weekday()
    if weekday >= calendar.SATURDAY:
        return moment + timedelta(days=7 - weekday)
    return moment
