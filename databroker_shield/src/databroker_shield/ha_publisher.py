"""The publisher: keeps Home Assistant's sensors in step with the database and notifies.

One ``Publisher.run_pass`` per wake (KTD5). A pass marked dirty opens the
database, reads the snapshot and the pending notices, and closes it again; the
mark is cleared only by a read that succeeded. A login block the snapshot has
not read yet counts as a mark, so a block set by the connection test, which
wakes nobody, or by the sender after its mark shows by the next tick. Then it
sends the difference between the desired states and the states it sent (KTD4). A plain tick reads
the work mailbox sensor and sends again only what Core did not take; a 404
there, or a 201 for a sensor it had sent, means Core lost its states, and every
desired state is sent again. After a cycle, and when Core answers again after
a failure, the pending notices go out as one digest; the ledger is written only
after Core accepted it, and a digest Core did not accept waits for the next
cycle.

Only a Core that does not answer or refuses the token stops a pass. Any other
failure belongs to one entity: the other sensors and the notices go on, and a
tick sends it again. A sensor no person has that Core will not delete (the
proxy may not pass DELETE on) is blanked instead, so no name stays in its state.

Home Assistant's state as the publisher sees it is a closed value, and a log
line is written only when it changes (KTD10). No line names a person, a broker
or the mailbox, and nothing reaches Core that does not come from the snapshot
or the digest. A pass never raises: anything unexpected writes its class name
only, and the next pass runs. ``PublisherThread`` runs the passes in a daemon
thread, at each wake and at least every 30 seconds.
"""

import enum
import sqlite3
import threading
from collections.abc import Callable, Mapping
from contextlib import closing
from datetime import datetime
from typing import Protocol, TextIO

from databroker_shield.core_api import (
    Done,
    Failure,
    NotFound,
    Posted,
    Refused,
    Rejected,
    StateRead,
    StatesListed,
    Unavailable,
)
from databroker_shield.ha_state import (
    PERSON_ENTITY_PREFIX,
    WORK_MAILBOX_ENTITY,
    CycleOutcome,
    Digest,
    EntityState,
    Pending,
    desired_states,
    diff,
    digest,
    next_cycle,
)
from databroker_shield.ha_store import (
    next_clock_change,
    pending_notices,
    read_snapshot,
    record_sent,
)
from databroker_shield.pass_thread import PassThread
from databroker_shield.service import CycleReport
from databroker_shield.settings import NotifyEntity

TICK_SECONDS = 30
"""The longest wait between two passes."""
NO_TOKEN_LINE = "ha: no SUPERVISOR_TOKEN; sensors and notifications are off"
_ANSWERS_AGAIN = "ha: Home Assistant answers again"
_ENTITY_MISSING = "ha: notify entity not found or unavailable; notifications wait"
_BUSY = (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
_UNREACHABLE = (Unavailable, Refused)
"""The failures that stop a pass; any other failure is one entity's."""
type Unreachable = Unavailable | Refused
_BLANK_STATE = "unavailable"
_BLANK_NAME = "Databroker Shield: entfernte Person"


class Core(Protocol):
    """What the publisher calls on Core; ``core_api.CoreApi`` in production."""

    def post_state(
        self, entity_id: str, state: str, attributes: Mapping[str, object]
    ) -> Posted | Failure: ...
    def get_state(self, entity_id: str) -> StateRead | Failure: ...
    def list_states(self) -> StatesListed | Failure: ...
    def delete_state(self, entity_id: str) -> Done | Failure: ...
    def send_message(self, entity: NotifyEntity, title: str, message: str) -> Done | Failure: ...


class Seen(enum.Enum):
    """Home Assistant as the publisher last saw it."""

    UNKNOWN = enum.auto()
    """No call answered yet since the app started."""
    AVAILABLE = enum.auto()
    UNAVAILABLE = enum.auto()
    REFUSED = enum.auto()


_DOWN = (Seen.UNAVAILABLE, Seen.REFUSED)
"""How HA is seen after a failed call; seeing it answer again sends the pending notices."""


class Topic(enum.Enum):
    """A kind of log line that is written once per change of its text.

    The value of a topic for one entity's failures is its line, with the outcome to fill in.
    """

    NOTIFY = enum.auto()
    """The notify entity is missing, or a notification failed."""
    UNEXPECTED = enum.auto()
    LIST = "ha: could not list the sensors ({})"
    """Core did not list its states, so sensors of deleted persons stay for now."""
    REMOVE = "ha: could not remove a sensor ({})"
    """Core did not delete a sensor no person has."""
    UPDATE = "ha: could not update a sensor ({})"
    """Core did not take a sensor's state."""


class Publisher:
    """Everything HA-facing, one pass per wake; marks may come from any thread."""

    def __init__(
        self,
        core: Core,
        *,
        open_database: Callable[[], sqlite3.Connection],
        mailbox_address: str | None,
        notify_entity: NotifyEntity | None,
        sending_configured: bool,
        login_refused: threading.Event,
        clock: Callable[[], datetime],
        err: TextIO,
    ) -> None:
        self._core = core
        self._open_database = open_database
        self._mailbox_address = mailbox_address
        self._notify_entity = notify_entity
        self._sending_configured = sending_configured
        self._login_refused = login_refused
        """Shared with the sender and the connection test, which set it."""
        self._clock = clock
        self._err = err
        # Written by the panel and the serve loop, under the lock.
        self._lock = threading.Lock()
        self._marks = 1
        """Counts every change mark; the first pass reads."""
        self._cycles = 0
        self._cycle: CycleOutcome | None = None
        # Owned by the pass alone.
        self._marks_read = 0
        self._blocked_read = False
        self._clock_change: datetime | None = None
        """When the last read's sending state, sent_24h or a metric goes stale by the clock."""
        self._cycles_notified = 0
        self._desired: dict[str, EntityState] = {}
        self._sent: dict[str, EntityState | None] = {}
        """What Core may hold: the state it took, or None after a post it did not take."""
        self._pending: tuple[Pending, ...] = ()
        self._unrecorded: Digest | None = None
        """A digest Core accepted whose ledger write failed; recorded before the next read."""
        self._listed = False
        """True once Core listed its states; every stale person sensor is then known."""
        self._stale: set[str] = set()
        """Person sensors Core holds that no person has and that are not removed yet."""
        self._blanked: set[str] = set()
        """Sensors blanked because Core would not delete them; never blanked twice."""
        self._seen = Seen.UNKNOWN
        self._said: dict[Topic, str | None] = {}
        """The last line written per topic; None once the topic is quiet again."""

    def changed(self) -> None:
        """The database changed: the next pass reads it."""
        with self._lock:
            self._marks += 1

    def cycle_done(self, report: CycleReport) -> None:
        """A cycle ended: the next pass reads, shows the outcome and sends pending notices."""
        with self._lock:
            self._cycle = next_cycle(self._cycle, report)
            self._marks += 1
            self._cycles += 1

    def run_pass(self) -> None:
        """One wake; never raises."""
        try:
            self._pass()
        except Exception as error:  # the thread must never die (R16)
            self._say(Topic.UNEXPECTED, f"ha: unexpected {type(error).__name__}")
        else:
            self._say(Topic.UNEXPECTED, None)

    def _pass(self) -> None:
        if self._unrecorded is not None:
            self._record(self._unrecorded)
        with self._lock:
            marks, cycles, cycle = self._marks, self._cycles, self._cycle
        blocked = self._login_refused.is_set()
        stale = self._clock_change is not None and self._clock() >= self._clock_change
        dirty = marks != self._marks_read or blocked != self._blocked_read or stale
        if dirty and not self._read(cycle, blocked):
            return
        self._marks_read, self._blocked_read = marks, blocked
        before = self._seen
        failure = self._send_states(dirty)
        if failure is not None:
            self._saw(failure)
            return
        self._saw_available()
        if cycles != self._cycles_notified or before in _DOWN:
            self._notify()
            self._cycles_notified = cycles

    def _read(self, cycle: CycleOutcome | None, blocked: bool) -> bool:
        """Read the snapshot and pending notices; False when the database is busy."""
        try:
            with closing(self._open_database()) as conn:
                now = self._clock()
                snapshot = read_snapshot(
                    conn,
                    mailbox_address=self._mailbox_address,
                    last_cycle=cycle,
                    now=now,
                    sending_configured=self._sending_configured,
                    login_refused=blocked,
                )
                clock_change = next_clock_change(conn, now)
                if self._notify_entity is not None:
                    self._pending = pending_notices(conn, mailbox_address=self._mailbox_address)
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode & 0xFF in _BUSY:  # an extended code keeps its primary
                return False
            raise
        self._desired = desired_states(snapshot)
        self._clock_change = clock_change
        return True

    def _send_states(self, dirty: bool) -> Unreachable | None:
        """Bring Core in step with the desired states; the failure that stopped it, if any.

        A listing Core did not give is asked for again at a dirty pass, never per tick.
        """
        if not self._listed and (dirty or self._seen is not Seen.AVAILABLE):
            if failure := self._list_stale():
                return failure
        if self._seen is not Seen.AVAILABLE:
            return self._push(full=True)
        if not dirty:
            read = self._core.get_state(WORK_MAILBOX_ENTITY)
            if isinstance(read, _UNREACHABLE):
                return read
            # Core lost its states, unless that sensor's own post is the one that failed.
            if isinstance(read, NotFound) and self._sent.get(WORK_MAILBOX_ENTITY) is not None:
                return self._push(full=True)
        return self._push(full=False)  # after a tick, only what a failed call still owes

    def _list_stale(self) -> Unreachable | None:
        """Note every person sensor Core holds that no person has; the push removes it."""
        listed = self._core.list_states()
        if isinstance(listed, _UNREACHABLE):
            return listed
        if not isinstance(listed, StatesListed):
            self._tell(Topic.LIST, listed)
            return None
        self._listed = True
        self._stale = {
            entity_id
            for entity_id in listed.entity_ids
            if entity_id.startswith(PERSON_ENTITY_PREFIX)
            and entity_id not in self._desired
            and entity_id not in self._blanked
        }
        return None

    def _push(self, *, full: bool) -> Unreachable | None:
        """Remove what no person has, then send the difference or every desired state.

        A 201 for a sent sensor means Core lost its states, and every state is sent again.
        """
        changes = diff(self._desired, self._sent)
        if failure := self._remove((*sorted(self._stale), *changes.deletes)):
            return failure
        posts = diff(self._desired, {}).posts if full else changes.posts
        trouble = None
        for state in posts:
            posted = self._core.post_state(state.entity_id, state.state, state.attributes)
            if isinstance(posted, _UNREACHABLE):
                return posted
            if not isinstance(posted, Posted):
                trouble = posted
                self._sent[state.entity_id] = None  # sent again, and deleted when not desired
                continue
            lost = posted.created and self._sent.get(state.entity_id) is not None
            self._sent[state.entity_id] = state
            if lost and not full:
                return self._push(full=True)
        if posts:
            self._tell(Topic.UPDATE, trouble)
        return None

    def _remove(self, entity_ids: tuple[str, ...]) -> Unreachable | None:
        """Delete sensors no person has; one Core will not delete is blanked instead.

        A blanked sensor keeps no name and is gone after Home Assistant's next restart.
        """
        trouble = None
        for entity_id in entity_ids:
            answer = self._core.delete_state(entity_id)
            if isinstance(answer, Rejected):  # e.g. 405: the proxy does not pass DELETE on
                trouble = answer
                answer = self._core.post_state(
                    entity_id, _BLANK_STATE, {"friendly_name": _BLANK_NAME}
                )
                if isinstance(answer, Posted):
                    self._blanked.add(entity_id)
            if isinstance(answer, _UNREACHABLE):
                return answer
            if isinstance(answer, Done | NotFound | Posted):
                self._sent.pop(entity_id, None)
                self._stale.discard(entity_id)
            else:
                trouble = answer
        if entity_ids:
            self._tell(Topic.REMOVE, trouble)
        return None

    def _tell(self, topic: Topic, trouble: Failure | None) -> None:
        """One line while calls of a kind fail; None once all of a round succeeded."""
        self._say(topic, None if trouble is None else topic.value.format(trouble))

    def _notify(self) -> None:
        """Send the pending notices as one digest once the notify entity is there."""
        sending = digest(self._pending)
        if self._notify_entity is None or sending is None:
            return
        read = self._core.get_state(self._notify_entity.entity_id)
        if isinstance(read, NotFound) or (
            isinstance(read, StateRead) and read.state == "unavailable"
        ):
            self._say(Topic.NOTIFY, _ENTITY_MISSING)
            return
        sent = (
            self._core.send_message(self._notify_entity, sending.title, sending.message)
            if isinstance(read, StateRead)
            else read
        )
        # Any failure here waits for the next cycle; the next tick finds an outage on its own.
        if not isinstance(sent, Done):
            self._say(
                Topic.NOTIFY,
                f"ha: notification failed ({sent}); it is tried again after the next cycle",
            )
            return
        self._say(Topic.NOTIFY, None)
        self._pending = ()
        self._unrecorded = sending
        self._record(sending)

    def _record(self, sent: Digest) -> None:
        with closing(self._open_database()) as conn:
            record_sent(conn, sent, now=self._clock())
        self._unrecorded = None

    def _saw(self, failure: Unreachable) -> None:
        """Core did not answer or refused; write a line when that changes how HA is seen."""
        if isinstance(failure, Refused):
            seen, line = Seen.REFUSED, f"ha: token refused (HTTP {failure.status})"
        else:
            seen = Seen.UNAVAILABLE
            line = f"ha: Home Assistant does not answer ({failure}); sensors follow when it does"
        if seen is not self._seen:
            self._write(line)
        self._seen = seen

    def _saw_available(self) -> None:
        if self._seen in _DOWN:
            self._write(_ANSWERS_AGAIN)
        self._seen = Seen.AVAILABLE

    def _say(self, topic: Topic, line: str | None) -> None:
        """Write ``line`` unless it was the topic's last; None makes the topic quiet."""
        if line is not None and line != self._said.get(topic):
            self._write(line)
        self._said[topic] = line

    def _write(self, line: str) -> None:
        print(line, file=self._err)


class PublisherThread:  # pragma: no mutate block
    """Runs a publisher's passes in a daemon thread: one now, then at each wake or tick."""

    def __init__(self, publisher: Publisher) -> None:
        self._publisher = publisher
        self._loop = PassThread("ha-publisher", self._pass, join_seconds=TICK_SECONDS)

    def start(self) -> None:
        self._loop.start()

    def changed(self) -> None:
        """The panel's ``on_change``: mark and wake."""
        self._publisher.changed()
        self._loop.wake()

    def cycle_done(self, report: CycleReport) -> None:
        """The serve loop's cycle callback: mark with the report and wake."""
        self._publisher.cycle_done(report)
        self._loop.wake()

    def stop(self) -> None:
        """End the thread after its current pass; a pass stuck longer than a tick is left behind."""
        self._loop.stop()

    def _pass(self) -> float:
        self._publisher.run_pass()
        return TICK_SECONDS
