"""What Home Assistant should show: the sensors, their difference and the notification digest.

Pure module: a snapshot of persons, the work mailbox and the metrics in, entity
states and a digest out. No database, no network, no clock. Nothing here names
a mail address, region, broker, reference or HA user: a person appears by
display name and a random key, the work mailbox and the metrics by fixed words,
and every attribute is a count or a fixed word (R22).

A person's sensor counts the brokers that apply to the person's first-build-out
regions. Its attributes are counts only:

- ``regions``: the person's legal regions;
- ``drafts``: open drafts, which follow the regions, the broker list and the
  date on their own;
- ``approved``: approved requests not yet sent, also those of a letter whose
  delivery is unknown or refused;
- ``sent``: requests whose letter the mail server took;
- ``needs_attention``: letters whose delivery is unknown or refused and that
  still hold requests, plus each later round that waits for approval;
- ``answered``, ``deleted``, ``no_data``, ``refused``, ``undeliverable``,
  ``no_result`` and ``overdue``: the person's handed-over letters by what came
  of them (R19), as ``metrics.LetterCounts`` has them.

The person sensor has no state class: long-term statistics of a deleted person
would stay behind. Each metric of ``metrics.SPECS`` has a sensor of its own with
a fixed entity ID, unit and state class and no device class, so Home Assistant
keeps its history (KTD11); a gauge with nothing to measure is ``unknown``.

The work mailbox sensor counts the brokers with evidence for the configured
mailbox address. Its attributes are ``sending``, a ``SendingWord``, and
``sent_24h``, the codes and letters sent in the last 24 hours, from the start;
and after the first cycle ``last_cycle``, ``sync`` and ``scan``, the cycle's
outcome as fixed words.
"""

import dataclasses
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from enum import StrEnum

from databroker_shield import metrics
from databroker_shield.metrics import LetterCounts, Metric, Value
from databroker_shield.scan import ScanResult
from databroker_shield.service import CycleReport, ScanNotRun, StepFailed

NAME_LIMIT = 120
PERSON_ENTITY_PREFIX = "sensor.databroker_shield_person_"
WORK_MAILBOX_ENTITY = "sensor.databroker_shield_work_mailbox"
TITLE = "Databroker Shield"
_WORK_MAILBOX_NAME = "Arbeits-Postfach"
_UNKNOWN = "unknown"


class SyncWord(StrEnum):
    OK = "ok"
    FAILED = "failed"


class ScanWord(StrEnum):
    DONE = "done"
    SKIPPED = "skipped"
    """No mailbox is configured."""
    WAITING = "waiting"
    """No broker list yet; the scan runs after the first sync."""
    FAILED = "failed"


class SendingWord(StrEnum):
    OFF = "off"
    """No SMTP settings."""
    READY = "ready"
    PAUSED = "paused"
    """A pause of all sending lasts."""
    BLOCKED = "blocked"
    """A mail server refused the login; nothing goes out until the app restarts."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class CycleOutcome:
    """The last cycle as fixed words. Create with ``next_cycle``."""

    started: datetime
    sync: SyncWord
    scan: ScanWord
    scan_finished: bool
    """True once a scan has finished since the app started; a later failed scan keeps it."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class PersonFacts:
    ha_key: str
    """12 lowercase hex characters, random per person."""
    name: str
    regions: int
    """How many legal regions the person holds; a count, never a region name."""
    applicable: int
    """The brokers on the broker list that apply to the person's first-build-out regions."""
    drafts: int
    approved: int
    sent: int
    needs_attention: int
    """Letters whose delivery is unknown or refused and that still hold requests."""
    letters: LetterCounts = LetterCounts()
    """The person's handed-over letters by what came of them."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Snapshot:
    persons: tuple[PersonFacts, ...]
    work_mailbox_brokers: int | None
    """Distinct brokers with evidence for the mailbox address; None without a mailbox."""
    last_cycle: CycleOutcome | None
    """None before the first cycle since the app started."""
    sending: SendingWord
    sent_24h: int
    """Codes and letters sent in the last 24 hours."""
    metrics: Mapping[Metric, Value] = dataclasses.field(
        default_factory=lambda: metrics.NOTHING.values
    )
    """One value per metric of ``metrics.SPECS``; a fresh database's by default."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class EntityState:
    entity_id: str
    state: str
    attributes: Mapping[str, str | int | float]

    def body(self) -> dict[str, object]:
        """The JSON body Core's ``POST /api/states/<entity_id>`` takes."""
        return {"state": self.state, "attributes": dict(self.attributes)}


@dataclasses.dataclass(frozen=True, slots=True)
class Changes:
    """What to send so Core holds the desired states: posts in entity order, then deletes."""

    posts: tuple[EntityState, ...]
    deletes: tuple[str, ...]


@dataclasses.dataclass(frozen=True, slots=True)
class WorkMailboxScope:
    """The work mailbox's notification scope; use ``WORK_MAILBOX``."""


WORK_MAILBOX = WorkMailboxScope()


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class PersonScope:
    ha_key: str
    name: str


type Scope = WorkMailboxScope | PersonScope


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Notices:
    """The brokers with evidence in one scope that were never notified for it."""

    scope: Scope
    broker_keys: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.broker_keys:
            raise ValueError("notices need at least one broker")


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class RoundNotice:
    """A later round of one person that waits for the owner's approval; it names no broker."""

    scope: PersonScope
    request_ids: tuple[int, ...]
    """The round's drafts; recorded as notified once Core accepted the digest."""

    def __post_init__(self) -> None:
        if not self.request_ids:
            raise ValueError("a round notice needs at least one draft")


type Pending = Notices | RoundNotice


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Digest:
    """One notification for a whole cycle. Create with ``digest``."""

    title: str
    message: str
    notices: tuple[Pending, ...]
    """What the digest announces; recorded in the ledger once Core accepted it."""


def next_cycle(previous: CycleOutcome | None, report: CycleReport) -> CycleOutcome:
    """The outcome after ``report``; a failure's text is dropped, only its word stays."""
    scan = _scan_word(report.scan)
    return CycleOutcome(
        started=report.started,
        sync=SyncWord.FAILED if isinstance(report.sync, StepFailed) else SyncWord.OK,
        scan=scan,
        scan_finished=scan is ScanWord.DONE or (previous is not None and previous.scan_finished),
    )


_NOT_RUN = {ScanNotRun.NO_MAILBOX: ScanWord.SKIPPED, ScanNotRun.NO_SYNC: ScanWord.WAITING}


def _scan_word(outcome: ScanResult | ScanNotRun | StepFailed) -> ScanWord:
    if isinstance(outcome, ScanResult):
        return ScanWord.DONE
    if isinstance(outcome, StepFailed):
        return ScanWord.FAILED
    return _NOT_RUN[outcome]


def sending_word(*, configured: bool, blocked: bool, paused: bool) -> SendingWord:
    """Whether mail can go out, in the panel's order: a refused login outlasts any pause."""
    if not configured:
        return SendingWord.OFF
    if blocked:
        return SendingWord.BLOCKED
    if paused:
        return SendingWord.PAUSED
    return SendingWord.READY


def clean_name(name: str) -> str:
    """A name without control characters, line breaks or runs of spaces, cut to 120 characters."""
    printable = "".join(char for char in name if char.isspace() or char.isprintable())
    return " ".join(printable.split())[:NAME_LIMIT].rstrip()


def person_entity_id(ha_key: str) -> str:
    return f"{PERSON_ENTITY_PREFIX}{ha_key}"


def desired_states(snapshot: Snapshot) -> dict[str, EntityState]:
    """Every entity state HA should hold, by entity ID: one per person, the work mailbox
    and one per metric."""
    states = [
        *map(_person_state, snapshot.persons),
        _work_mailbox_state(snapshot),
        *(_metric_state(metric, snapshot.metrics[metric]) for metric in metrics.SPECS),
    ]
    return {state.entity_id: state for state in states}


def _person_state(person: PersonFacts) -> EntityState:
    # No state_class: long-term statistics of a deleted person would stay behind.
    return EntityState(
        entity_id=person_entity_id(person.ha_key),
        state=str(person.applicable),
        attributes={
            "friendly_name": f"{clean_name(person.name)}: zutreffende Broker",
            "unit_of_measurement": "Broker",
            "icon": "mdi:account-search",
            "regions": person.regions,
            "drafts": person.drafts,
            "approved": person.approved,
            "sent": person.sent,
            "needs_attention": person.needs_attention,
            **dataclasses.asdict(person.letters),
        },
    )


def _metric_state(metric: Metric, value: Value) -> EntityState:
    spec = metrics.SPECS[metric]
    return EntityState(
        entity_id=metrics.entity_id(metric),
        state=_UNKNOWN if value is None else _number(value),
        attributes={
            "friendly_name": spec.friendly_name,
            "unit_of_measurement": spec.unit,
            "state_class": metrics.state_class(metric).value,
        },
    )


def _number(value: int | float) -> str:
    """A whole number without a decimal point, any other with its one decimal."""
    return str(int(value)) if float(value).is_integer() else str(value)


def _work_mailbox_state(snapshot: Snapshot) -> EntityState:
    cycle = snapshot.last_cycle
    attributes: dict[str, str | int] = {
        "friendly_name": f"{_WORK_MAILBOX_NAME}: Broker mit Nachweis",
        "unit_of_measurement": "Broker",
        "icon": "mdi:email-search",
        "state_class": "measurement",
        "sending": snapshot.sending.value,
        "sent_24h": snapshot.sent_24h,
    }
    if cycle is None:
        return EntityState(entity_id=WORK_MAILBOX_ENTITY, state=_UNKNOWN, attributes=attributes)
    attributes |= {
        "last_cycle": cycle.started.astimezone(UTC).isoformat(timespec="seconds"),
        "sync": cycle.sync.value,
        "scan": cycle.scan.value,
    }
    brokers = snapshot.work_mailbox_brokers
    known = brokers is not None and cycle.scan_finished
    return EntityState(
        entity_id=WORK_MAILBOX_ENTITY,
        state=str(brokers) if known else _UNKNOWN,
        attributes=attributes,
    )


def diff(desired: Mapping[str, EntityState], sent: Mapping[str, EntityState | None]) -> Changes:
    """Posts for new or changed states, deletes for entities no longer desired.

    A full re-push is the difference against nothing sent. A None in ``sent`` is an
    entity Core may hold with an older state; it is posted again, or deleted.
    """
    return Changes(
        posts=tuple(desired[key] for key in sorted(desired) if sent.get(key) != desired[key]),
        deletes=tuple(sorted(sent.keys() - desired.keys())),
    )


def digest(notices: Sequence[Pending]) -> Digest | None:
    """One title, one line per scope with its number of new brokers and one per waiting round.

    None without notices.
    """
    if not notices:
        return None
    return Digest(
        title=TITLE,
        message="\n".join(map(_digest_line, notices)),
        notices=tuple(notices),
    )


def _digest_line(notices: Pending) -> str:
    scope = notices.scope
    if isinstance(notices, RoundNotice):
        return f"{clean_name(scope.name)}: Eine neue Runde wartet im Panel auf Freigabe."
    shown = _WORK_MAILBOX_NAME if isinstance(scope, WorkMailboxScope) else clean_name(scope.name)
    count = len(notices.broker_keys)
    return f"{shown}: 1 neuer Broker" if count == 1 else f"{shown}: {count} neue Broker"
