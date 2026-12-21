"""Where a handed-over letter stands with its broker: a fold of its replies and follow-ups (KTD4).

Pure module: the letter's stored standing, new events and its deadline terms
in, the new standing out. No database, no clock. The fold starts from what is
stored, not from ``waiting``, because some states have no event row behind
them: "closed by the next round" and the timers of U7 are written directly.
The events given fold in arrival order. Events already folded into the stored
standing stay where they are, so a reply found only in a later scan folds after
them, whenever it arrived.

The rules follow the plan's state diagram:

- Deleted and no data are success. A success upgrades every other state, a
  final one too, and nothing moves it again, so a receipt after the deletion
  keeps it deleted.
- Refused, no result, undeliverable and closed are final: only a success
  changes them.
- Before that, a reply moves the letter forward and never back: a receipt only
  leaves ``waiting``, an unsure answer only ``waiting`` or a receipt, and a
  demand or refusal only a letter the broker has not yet asked something of.
  A redirect (another address named) also leaves a demand or a rebuttal; once
  the letter went to the named address, a second redirect changes nothing.
- An extension counts once and only before the legal deadline; it then moves
  the deadline. A late one is only an answer.
- A hard bounce concerns the original letter, the resend, or another
  follow-up. The resend's bounce ends the letter undeliverable. The original's
  counts only while nothing but bounces came back and no resend went out; a
  gone address (5.1.x) ends the letter at once, any other bounce waits for the
  resend. A bounce of a reminder or rebuttal changes nothing.

Each standing also says which ``metrics`` counters the letter has raised. The
fold adds a counter the first time its event happens, and the caller raises
exactly the ones that are new.
"""

import dataclasses
from collections.abc import Iterable
from datetime import datetime

from databroker_shield import deadlines
from databroker_shield.letters import LawPart
from databroker_shield.metrics import Counter
from databroker_shield.requests import FollowupKind, OutcomeState, ReplyClass

SUCCESS = frozenset({OutcomeState.DELETED, OutcomeState.NO_DATA})
FINAL = SUCCESS | {
    OutcomeState.REFUSED,
    OutcomeState.NO_RESULT,
    OutcomeState.UNDELIVERABLE,
    OutcomeState.CLOSED,
}
"""States nothing but a late success changes; the sender-only rule of R5 skips them."""

_S = OutcomeState
_C = ReplyClass
_BOUNCES = frozenset({_C.BOUNCE_GONE, _C.BOUNCE_OTHER})
HUMAN = frozenset(set(_C) - _BOUNCES - {_C.RECEIPT})
"""Classes only a person writes; a receipt may be an automatic one."""
_SUCCESS_OF = {_C.DELETED: _S.DELETED, _C.NO_DATA: _S.NO_DATA}
_MOVES = {
    _C.RECEIPT: (frozenset({_S.WAITING}), _S.RECEIPT),
    _C.ANSWERED: (frozenset({_S.WAITING, _S.RECEIPT}), _S.ANSWERED),
    _C.DEMAND: (
        frozenset({_S.WAITING, _S.RECEIPT, _S.ANSWERED, _S.EXTENDED, _S.REDIRECT}),
        _S.DEMAND,
    ),
    _C.REDIRECT: (
        frozenset({_S.WAITING, _S.RECEIPT, _S.ANSWERED, _S.EXTENDED, _S.DEMAND, _S.REBUTTED}),
        _S.REDIRECT,
    ),
    _C.REFUSED: (
        frozenset({_S.WAITING, _S.RECEIPT, _S.ANSWERED, _S.EXTENDED, _S.REDIRECT}),
        _S.REFUSED,
    ),
}
"""Reply class -> the states it moves a letter out of, and where to."""
_EXTENDABLE = frozenset({_S.WAITING, _S.RECEIPT, _S.ANSWERED})
_BOUNCEABLE = frozenset({_S.WAITING, _S.BOUNCED})
_REMINDABLE = frozenset(
    {_S.WAITING, _S.RECEIPT, _S.ANSWERED, _S.EXTENDED, _S.REBUTTED, _S.REDIRECT, _S.REDIRECTED}
)
_COUNTED_STATES = {
    _S.DELETED: Counter.DELETED,
    _S.NO_DATA: Counter.NO_DATA,
    _S.REFUSED: Counter.REFUSED,
    _S.UNDELIVERABLE: Counter.UNDELIVERABLE,
}


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Terms:
    """A letter's deadlines as the fold needs them."""

    deadline: datetime
    """The legal deadline; an extension counts only before it."""
    extended: datetime
    """The deadline an extension in time moves it to."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Standing:
    """A letter's outcome row, plus whether its resend went out."""

    state: OutcomeState
    deadline_at: datetime
    """The deadline in force, extended or not."""
    extended: bool = False
    rebutted_at: datetime | None = None
    redirected_at: datetime | None = None
    """When the letter went to the address the broker named."""
    reminded_at: datetime | None = None
    resent: bool = False
    """The resend was handed over; read from ``followup``, not stored in ``outcome``."""
    counted: frozenset[Counter] = frozenset()
    """The counters this letter has raised; the ``counted_`` flags."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Answer:
    """A reply or bounce, as its ``reply`` row stores it."""

    at: datetime
    """When it arrived."""
    reply_class: ReplyClass
    followup: FollowupKind | None = None
    """The follow-up the mail threads to or the bounce names; ``None`` for the original."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class FollowupSent:
    """A follow-up handed to the mail server, confirmed or not."""

    at: datetime
    kind: FollowupKind


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class FollowupRefused:
    """A follow-up the mail server refused after DATA; it is never sent again."""

    at: datetime
    kind: FollowupKind


type Event = Answer | FollowupSent | FollowupRefused


def terms(laws: Iterable[LawPart], start: datetime) -> Terms:
    """The terms of a letter covering ``laws`` and handed over at ``start``."""
    parts = tuple(laws)
    plain = deadlines.letter_deadlines(parts, start)
    # An extension at the start is in time unless the law gives no time at all, and only
    # then does none count.
    moved = deadlines.letter_deadlines(parts, start, extension_at=start).extended
    return Terms(deadline=plain.deadline, extended=moved or plain.deadline)


def overdue_from(state: OutcomeState, deadline_at: datetime) -> datetime | None:
    """When a letter in ``state`` becomes overdue: past its grace day; never once final."""
    return None if state in FINAL else deadline_at + deadlines.GRACE


def waiting(terms: Terms) -> Standing:
    """The standing of a letter just handed over."""
    return Standing(state=OutcomeState.WAITING, deadline_at=terms.deadline)


def fold(standing: Standing, events: Iterable[Event], *, terms: Terms) -> Standing:
    """Apply ``events`` to ``standing`` in arrival order; equal times keep their given order."""
    for event in sorted(events, key=lambda event: event.at):
        standing = _step(standing, event, terms)
        earned = _COUNTED_STATES.get(standing.state)
        if isinstance(event, Answer) and event.reply_class in HUMAN:
            standing = _count(standing, Counter.ANSWERED)
        if earned is not None:
            standing = _count(standing, earned)
    return standing


def _step(standing: Standing, event: Event, terms: Terms) -> Standing:
    match event:
        case Answer():
            return _answer(standing, event, terms)
        case FollowupSent():
            return _handed_over(standing, event)
        case FollowupRefused(kind=FollowupKind.RESEND) if standing.state not in FINAL:
            return dataclasses.replace(standing, state=_S.UNDELIVERABLE)
        case FollowupRefused():
            return standing


def _answer(standing: Standing, answer: Answer, terms: Terms) -> Standing:
    state = standing.state
    if state in SUCCESS:
        return standing
    if answer.reply_class in _SUCCESS_OF:
        return dataclasses.replace(standing, state=_SUCCESS_OF[answer.reply_class])
    if state in FINAL:
        return standing
    if answer.reply_class in _BOUNCES:
        return _bounce(standing, answer)
    if answer.reply_class is _C.EXTENSION:
        return _extension(standing, answer, terms)
    sources, target = _MOVES[answer.reply_class]
    return dataclasses.replace(standing, state=target) if state in sources else standing


def _bounce(standing: Standing, answer: Answer) -> Standing:
    if answer.followup is FollowupKind.RESEND:
        return dataclasses.replace(standing, state=_S.UNDELIVERABLE)
    if answer.followup is not None or standing.resent or standing.state not in _BOUNCEABLE:
        return standing
    gone = answer.reply_class is _C.BOUNCE_GONE
    return dataclasses.replace(standing, state=_S.UNDELIVERABLE if gone else _S.BOUNCED)


def _extension(standing: Standing, answer: Answer, terms: Terms) -> Standing:
    if standing.extended or standing.state not in _EXTENDABLE:
        return standing
    if answer.at >= terms.deadline:
        late = Answer(at=answer.at, reply_class=_C.ANSWERED, followup=answer.followup)
        return _answer(standing, late, terms)
    return dataclasses.replace(
        standing, state=_S.EXTENDED, extended=True, deadline_at=terms.extended
    )


def _handed_over(standing: Standing, sent: FollowupSent) -> Standing:
    state = standing.state
    match sent.kind:
        case FollowupKind.REBUTTAL:
            moved = _S.REBUTTED if state is _S.DEMAND else state
            return dataclasses.replace(standing, state=moved, rebutted_at=sent.at)
        case FollowupKind.REMINDER:
            moved = _S.REMINDED if state in _REMINDABLE else state
            return dataclasses.replace(standing, state=moved, reminded_at=sent.at)
        case FollowupKind.RESEND:
            moved = _S.WAITING if state is _S.BOUNCED else state
            return dataclasses.replace(standing, state=moved, resent=True)
        case FollowupKind.REDIRECT:
            moved = _S.REDIRECTED if state is _S.REDIRECT else state
            return dataclasses.replace(standing, state=moved, redirected_at=sent.at)


def _count(standing: Standing, counter: Counter) -> Standing:
    return dataclasses.replace(standing, counted=standing.counted | {counter})
