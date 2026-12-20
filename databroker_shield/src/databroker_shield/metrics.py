"""App-wide metrics: counters that never go down and gauges over the current letters.

Every metric is named once here, in ``SPECS``: its entity ID, German friendly
name, unit and state class follow from that one row. Home Assistant keeps
long-term statistics for each, because each has a state class; none has a
device class, since no HA device class means "letters".

A counter lives in ``metric_total`` under its name and never goes down, not even
when a person and their letters are deleted (R20), because it names no person
and no letter. Each counter rises in the same transaction as the event that
earned it:

- a ``Counter`` when a letter's outcome first reaches it; the outcome's
  ``counted_<name>`` flag guards it, so a letter raises each counter at most
  once however often its replies are read again;
- a ``Tally`` when the sender records a mail as handed over, confirmed or not;
  the letter or follow-up leaves ``sending`` only once, which guards it.

A gauge is computed over the current letters, so a deleted person's letters
leave it. It is ``None`` (``unknown`` in HA) while there is nothing to measure.
``readings`` is pure: the facts of each handed-over letter, the stored totals and
the instant in; ``ha_store.read_metrics`` reads them, and the panel, the card
and the sensors all show its numbers. No value names a person, an address, a
broker, a reference or an HA user.
"""

import dataclasses
import sqlite3
import statistics
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from enum import StrEnum

from databroker_shield.requests import OutcomeState

ENTITY_PREFIX = "sensor.databroker_shield_"
_DAY = timedelta(days=1)


class Counter(StrEnum):
    """A counter of letters; the value is its ``metric_total`` name and its flag's suffix."""

    ANSWERED = "answered"
    """Letters with at least one human answer: any reply but a receipt or a bounce."""
    DELETED = "deleted"
    NO_DATA = "no_data"
    REFUSED = "refused"
    """Refused by the broker, not by the mail server."""
    UNDELIVERABLE = "undeliverable"

    @property
    def flag(self) -> str:
        """The ``outcome`` column that marks a letter as counted."""
        return f"counted_{self.value}"


class Tally(StrEnum):
    """A counter of mails handed over; the value is its ``metric_total`` name."""

    LETTERS_SENT = "letters_sent"
    """Letters the mail server took, or that left without its confirmation."""
    REMINDERS_SENT = "reminders_sent"
    """Reminders handed over the same way; rebuttals and resends are not counted."""


class Gauge(StrEnum):
    """A value over the current letters."""

    ANSWER_RATE = "answer_rate"
    """Answered letters, in percent of the letters answered or past their deadline."""
    MEDIAN_DAYS_TO_ANSWER = "median_days_to_answer"
    """From hand-over to the first human answer, over the answered letters."""
    OVERDUE = "overdue"
    """Letters past their deadline and grace day whose outcome is not final."""


type Metric = Counter | Tally | Gauge
type Value = int | float | None
"""A metric's value; None while there is nothing to measure."""


class StateClass(StrEnum):
    TOTAL_INCREASING = "total_increasing"
    MEASUREMENT = "measurement"


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Spec:
    """How Home Assistant shows one metric."""

    friendly_name: str
    unit: str


_LETTERS = "Briefe"
SPECS: Mapping[Metric, Spec] = {
    Tally.LETTERS_SENT: Spec(friendly_name="Databroker Shield: Briefe gesendet", unit=_LETTERS),
    Counter.ANSWERED: Spec(friendly_name="Databroker Shield: geantwortet", unit=_LETTERS),
    Counter.DELETED: Spec(friendly_name="Databroker Shield: gelöscht", unit=_LETTERS),
    Counter.NO_DATA: Spec(friendly_name="Databroker Shield: keine Daten", unit=_LETTERS),
    Counter.REFUSED: Spec(friendly_name="Databroker Shield: abgelehnt", unit=_LETTERS),
    Counter.UNDELIVERABLE: Spec(friendly_name="Databroker Shield: unzustellbar", unit=_LETTERS),
    Tally.REMINDERS_SENT: Spec(
        friendly_name="Databroker Shield: Erinnerungen gesendet", unit="Erinnerungen"
    ),
    Gauge.ANSWER_RATE: Spec(friendly_name="Databroker Shield: Antwortquote", unit="%"),
    Gauge.MEDIAN_DAYS_TO_ANSWER: Spec(
        friendly_name="Databroker Shield: Tage bis zur Antwort (Median)", unit="Tage"
    ),
    Gauge.OVERDUE: Spec(friendly_name="Databroker Shield: überfällig", unit=_LETTERS),
}
"""Every metric, in the order the sensors, the panel and the card show them."""


def entity_id(metric: Metric) -> str:
    """The metric's fixed entity ID."""
    return f"{ENTITY_PREFIX}{metric.value}"


def state_class(metric: Metric) -> StateClass:
    """Counters only rise; gauges go up and down."""
    return StateClass.MEASUREMENT if isinstance(metric, Gauge) else StateClass.TOTAL_INCREASING


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class LetterFacts:
    """What the gauges need of one handed-over letter with an outcome."""

    person_id: int
    state: OutcomeState
    deadline_at: datetime
    """The deadline in force, extended or not."""
    overdue_from: datetime | None
    """The end of the grace day after the deadline; None once the outcome is final."""
    handed_over_at: datetime
    answered_at: datetime | None
    """When the first human answer arrived; None without one."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class LetterCounts:
    """A person's letters by what came of them; the person sensor's attributes (R19)."""

    answered: int = 0
    deleted: int = 0
    no_data: int = 0
    refused: int = 0
    undeliverable: int = 0
    no_result: int = 0
    overdue: int = 0


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Readings:
    """Every metric's value, and each person's counts."""

    values: Mapping[Metric, Value]
    """One value per metric of ``SPECS``, in its order."""
    persons: Mapping[int, LetterCounts]
    """By person ID; a person without a handed-over letter is missing."""


NOTHING = Readings(
    values={metric: None if isinstance(metric, Gauge) else 0 for metric in SPECS}, persons={}
)
"""The readings of a fresh database: no counter has risen, and nothing is measured."""


def readings(letters: Iterable[LetterFacts], totals: Mapping[str, int], now: datetime) -> Readings:
    """The metrics at ``now``: counters from ``totals``, gauges over ``letters``."""
    letters = tuple(letters)
    gauges: dict[Metric, Value] = {
        Gauge.ANSWER_RATE: _answer_rate(letters, now),
        Gauge.MEDIAN_DAYS_TO_ANSWER: _median_days(letters),
        Gauge.OVERDUE: _counts(letters, now).overdue if letters else None,
    }
    by_person: dict[int, list[LetterFacts]] = {}
    for letter in letters:
        by_person.setdefault(letter.person_id, []).append(letter)
    return Readings(
        values={
            metric: gauges[metric] if isinstance(metric, Gauge) else totals.get(metric.value, 0)
            for metric in SPECS
        },
        persons={person_id: _counts(tuple(own), now) for person_id, own in by_person.items()},
    )


def next_change(letters: Iterable[LetterFacts], now: datetime) -> datetime | None:
    """When a gauge next moves with the clock alone: a deadline or a grace day ends."""
    instants = (
        instant
        for letter in letters
        for instant in (letter.deadline_at, letter.overdue_from)
        if instant is not None and instant > now
    )
    return min(instants, default=None)


def _answer_rate(letters: tuple[LetterFacts, ...], now: datetime) -> float | None:
    # A fresh answer counts at once, and a letter past its deadline counts as unanswered
    # until an answer comes; so the rate never exceeds 100.
    answered = sum(letter.answered_at is not None for letter in letters)
    measured = sum(
        letter.answered_at is not None or letter.deadline_at <= now for letter in letters
    )
    return None if measured == 0 else round(100 * answered / measured, 1)


def _median_days(letters: tuple[LetterFacts, ...]) -> float | None:
    days = [
        (letter.answered_at - letter.handed_over_at) / _DAY
        for letter in letters
        if letter.answered_at is not None
    ]
    return round(statistics.median(days), 1) if days else None


def _counts(letters: tuple[LetterFacts, ...], now: datetime) -> LetterCounts:
    def having(state: OutcomeState) -> int:
        return sum(letter.state is state for letter in letters)

    return LetterCounts(
        answered=sum(letter.answered_at is not None for letter in letters),
        deleted=having(OutcomeState.DELETED),
        no_data=having(OutcomeState.NO_DATA),
        refused=having(OutcomeState.REFUSED),
        undeliverable=having(OutcomeState.UNDELIVERABLE),
        no_result=having(OutcomeState.NO_RESULT),
        overdue=sum(
            letter.overdue_from is not None and letter.overdue_from <= now for letter in letters
        ),
    )


def bump(conn: sqlite3.Connection, counter: Counter | Tally) -> None:
    """Raise ``counter`` by one; runs inside the caller's transaction."""
    conn.execute(
        "INSERT INTO metric_total (name, value) VALUES (?, 1)"
        " ON CONFLICT (name) DO UPDATE SET value = value + 1",
        (counter.value,),
    )
