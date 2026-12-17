"""The publisher: keeps Home Assistant's sensors in step with the database and notifies.

One ``Publisher.run_pass`` per wake (KTD5). A pass marked dirty opens the
database, reads the snapshot and the pending notices, and closes it again; the
mark is cleared only by a read that succeeded. Then it sends the difference
between the desired states and the states it sent (KTD4). A plain tick only
reads the work mailbox sensor; a 404 there, or a 201 for a sensor it had sent,
means Core lost its states, and every desired state is sent again. After a
cycle, and when Core answers again after a failure, the pending notices go out
as one digest; the ledger is written only after Core accepted it, and a
digest Core did not accept waits for the next cycle.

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
    StateRead,
    StatesListed,
)
from databroker_shield.ha_state import (
    PERSON_ENTITY_PREFIX,
    WORK_MAILBOX_ENTITY,
    CycleOutcome,
    Digest,
    EntityState,
    Notices,
    desired_states,
    diff,
    digest,
    next_cycle,
)
from databroker_shield.ha_store import pending_notices, read_snapshot, record_sent
from databroker_shield.service import CycleReport
from databroker_shield.settings import NotifyEntity

TICK_SECONDS = 30
"""The longest wait between two passes."""
NO_TOKEN_LINE = "ha: no SUPERVISOR_TOKEN; sensors and notifications are off"
_ANSWERS_AGAIN = "ha: Home Assistant answers again"
_ENTITY_MISSING = "ha: notify entity not found or unavailable; notifications wait"
_BUSY = (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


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
    """A kind of log line that is written once per change of its text."""

    NOTIFY = enum.auto()
    """The notify entity is missing, or a notification failed."""
    UNEXPECTED = enum.auto()


class Publisher:
    """Everything HA-facing, one pass per wake; marks may come from any thread."""

    def __init__(
        self,
        core: Core,
        *,
        open_database: Callable[[], sqlite3.Connection],
        mailbox_address: str | None,
        notify_entity: NotifyEntity | None,
        clock: Callable[[], datetime],
        err: TextIO,
    ) -> None:
        self._core = core
        self._open_database = open_database
        self._mailbox_address = mailbox_address
        self._notify_entity = notify_entity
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
        self._cycles_notified = 0
        self._desired: dict[str, EntityState] = {}
        self._sent: dict[str, EntityState] = {}
        self._pending: tuple[Notices, ...] = ()
        self._unrecorded: Digest | None = None
        """A digest Core accepted whose ledger write failed; recorded before the next read."""
        self._cleaned = False
        """True once the start-time listing removed every stale person sensor."""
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
        dirty = marks != self._marks_read
        if dirty and not self._read(cycle):
            return
        self._marks_read = marks
        before = self._seen
        failure = self._send_states(dirty)
        if failure is not None:
            self._saw(failure)
            return
        self._saw_available()
        if cycles != self._cycles_notified or before in _DOWN:
            self._notify()
            self._cycles_notified = cycles

    def _read(self, cycle: CycleOutcome | None) -> bool:
        """Read the snapshot and pending notices; False when the database is busy."""
        try:
            with closing(self._open_database()) as conn:
                snapshot = read_snapshot(
                    conn,
                    mailbox_address=self._mailbox_address,
                    last_cycle=cycle,
                    now=self._clock(),
                )
                if self._notify_entity is not None:
                    self._pending = pending_notices(conn, mailbox_address=self._mailbox_address)
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode & 0xFF in _BUSY:  # an extended code keeps its primary
                return False
            raise
        self._desired = desired_states(snapshot)
        return True

    def _send_states(self, dirty: bool) -> Failure | None:
        """Bring Core in step with the desired states; the failure that stopped it, if any."""
        if not self._cleaned and (failure := self._clean_up()):
            return failure
        if self._seen is not Seen.AVAILABLE:
            return self._push(full=True)
        if dirty:
            return self._push(full=False)
        read = self._core.get_state(WORK_MAILBOX_ENTITY)
        if isinstance(read, NotFound):
            return self._push(full=True)
        return None if isinstance(read, StateRead) else read

    def _clean_up(self) -> Failure | None:
        """Delete every person sensor Core holds that is not desired."""
        listed = self._core.list_states()
        if not isinstance(listed, StatesListed):
            return listed
        for entity_id in listed.entity_ids:
            if entity_id.startswith(PERSON_ENTITY_PREFIX) and entity_id not in self._desired:
                if failure := self._delete(entity_id):
                    return failure
        self._cleaned = True
        return None

    def _push(self, *, full: bool) -> Failure | None:
        """Send the difference, or every desired state; a 201 for a sent sensor sends all."""
        changes = diff(self._desired, self._sent)
        posts = diff(self._desired, {}).posts if full else changes.posts
        for state in posts:
            posted = self._core.post_state(state.entity_id, state.state, state.attributes)
            if not isinstance(posted, Posted):
                return posted
            lost = posted.created and state.entity_id in self._sent
            self._sent[state.entity_id] = state
            if lost and not full:
                return self._push(full=True)
        for entity_id in changes.deletes:
            if failure := self._delete(entity_id):
                return failure
            del self._sent[entity_id]
        return None

    def _delete(self, entity_id: str) -> Failure | None:
        deleted = self._core.delete_state(entity_id)
        return None if isinstance(deleted, Done | NotFound) else deleted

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

    def _saw(self, failure: Failure) -> None:
        """Core failed a call; write a line when that changes how HA is seen."""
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
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._run, name="ha-publisher", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def changed(self) -> None:
        """The panel's ``on_change``: mark and wake."""
        self._publisher.changed()
        self._wake.set()

    def cycle_done(self, report: CycleReport) -> None:
        """The serve loop's cycle callback: mark with the report and wake."""
        self._publisher.cycle_done(report)
        self._wake.set()

    def stop(self) -> None:
        """End the thread after its current pass; a pass stuck longer than a tick is left behind."""
        self._stopping.set()
        self._wake.set()
        self._thread.join(TICK_SECONDS)

    def _run(self) -> None:
        while not self._stopping.is_set():
            self._publisher.run_pass()
            self._wake.wait(TICK_SECONDS)
            self._wake.clear()
