"""The card installer: keeps the app's dashboard resource as the option wants it.

It runs once per app start in its own daemon thread (``start``). Each try opens
one WebSocket session to Core: ``get_config`` (safe or recovery mode waits),
``lovelace/info`` (YAML resources end the run without a resource command),
``lovelace/resources``, then one command per action ``card_resource.reconcile``
returns. Core not answering, an answer of the wrong shape and safe mode wait 30
seconds and try again; every other outcome is final.

Each outcome has one fixed log line, written only when it differs from the last
one. With the option on and YAML resources, one Home Assistant notification
says how to get out. No line or notification holds the module URL or the token.
"""

import dataclasses
import enum
import importlib.resources
import threading
from collections.abc import Callable, Mapping
from typing import Protocol, TextIO

from databroker_shield import __version__
from databroker_shield.card_resource import (
    CardModule,
    ResourceList,
    build_module,
    parse_slug,
    reconcile,
)
from databroker_shield.core_api import Done
from databroker_shield.core_api import Failure as RestFailure
from databroker_shield.core_ws import (
    CommandError,
    CoreWs,
    Refused,
    Result,
    Session,
    Unavailable,
    Unexpected,
)

RETRY_SECONDS = 30
THREAD_NAME = "card-installer"
SOURCE_FILE = "databroker-shield-card.js"
NO_TOKEN_LINE = "card: no SUPERVISOR_TOKEN; the card is off"
NOTIFICATION_ID = "databroker_shield_card"
NOTIFICATION_TITLE = "Databroker Shield"
NOTIFICATION_MESSAGE = (
    "Die Dashboards nutzen YAML-Ressourcen, daher kann Databroker Shield seine Karte"
    " nicht selbst hinzufügen. Stelle die Ressourcen in Home Assistant auf die Verwaltung"
    " über die Oberfläche um oder schalte in der App die Option „Dashboard-Karte“ aus."
)
_MALFORMED = Unexpected(name="MalformedAnswer")
"""Core answered, but not in the shape the command returns."""


class Finished(enum.Enum):
    """A final outcome without a failure; the value is its log line."""

    INSTALLED = 'card: dashboard card installed; reload the browser to find it under "Add card"'
    UP_TO_DATE = "card: dashboard card is up to date"
    REMOVED = "card: dashboard card removed"
    OFF = "card: dashboard card is off; nothing to remove"
    YAML = "card: dashboards use YAML resources; the card cannot be added automatically"

    @property
    def line(self) -> str:
        return self.value


class SafeMode(enum.Enum):
    """Core runs in safe or recovery mode: wait and try again."""

    WAITING = "card: Home Assistant runs in safe mode; the card waits"

    @property
    def line(self) -> str:
        return self.value


@dataclasses.dataclass(frozen=True, slots=True)
class NoAnswer:
    """Core did not answer, or not in the expected shape: wait and try again."""

    failure: Unavailable | Unexpected

    @property
    def line(self) -> str:
        return (
            f"card: Home Assistant does not answer ({self.failure}); the card follows when it does"
        )


@dataclasses.dataclass(frozen=True, slots=True)
class Refusal:
    """Core refused the token or a command: final."""

    failure: Refused | CommandError

    @property
    def line(self) -> str:
        return f"card: Home Assistant refused the resource ({self.failure})"


type Outcome = Finished | Refusal | SafeMode | NoAnswer


class Notices(Protocol):
    def create_notification(
        self, notification_id: str, title: str, message: str
    ) -> Done | RestFailure: ...


def desired_module(enabled: bool, hostname: str) -> CardModule | None:
    """The shipped card with this app's slug and version, or None with the option off."""
    if not enabled:
        return None
    source = (importlib.resources.files("databroker_shield") / SOURCE_FILE).read_text(
        encoding="utf-8"
    )
    return build_module(source, parse_slug(hostname), __version__)


class Installer:
    """Tries until a final outcome; see the module docstring."""

    def __init__(
        self,
        core: CoreWs,
        notices: Notices,
        desired: CardModule | None,
        *,
        err: TextIO,
        sleep: Callable[[float], None],
    ) -> None:
        self._core = core
        self._notices = notices
        self._desired = desired
        self._err = err
        self._sleep = sleep
        self._said: str | None = None

    def __repr__(self) -> str:
        return f"Installer(core={self._core!r}, enabled={self._desired is not None})"

    def run(self) -> None:
        """Try, and wait ``RETRY_SECONDS`` after each outcome, until a final one."""
        while True:
            outcome = self._try()
            self._say(outcome.line)
            match outcome:
                case Finished.YAML:
                    self._notices.create_notification(
                        NOTIFICATION_ID, NOTIFICATION_TITLE, NOTIFICATION_MESSAGE
                    )
                    return
                case Finished() | Refusal():
                    return
            self._sleep(RETRY_SECONDS)

    def _try(self) -> Outcome:
        with self._core.session() as session:
            return self._steps(session)

    def _steps(self, session: Session) -> Outcome:
        config = _mapping(session.command("get_config"))
        if not isinstance(config, Mapping):
            return _failed(config)
        if config.get("safe_mode") is True or config.get("recovery_mode") is True:
            return SafeMode.WAITING
        info = _mapping(session.command("lovelace/info"))
        if not isinstance(info, Mapping):
            return _failed(info)
        match info.get("resource_mode"):
            case "yaml":
                return Finished.YAML if self._desired is not None else Finished.OFF
            case "storage":
                pass
            case _:
                return NoAnswer(_MALFORMED)
        return self._reconcile(session)

    def _reconcile(self, session: Session) -> Outcome:
        """List the resources and send what ``reconcile`` returns."""
        listed = session.command("lovelace/resources")
        if not isinstance(listed, Result):
            return _failed(listed)
        if not isinstance(listed.value, list):
            return NoAnswer(_MALFORMED)
        actions = reconcile(ResourceList.parse(listed.value), self._desired)
        for action in actions:
            fields = action.payload()
            sent = session.command(fields.pop("type"), **fields)
            if not isinstance(sent, Result):
                return _failed(sent)
        if self._desired is None:
            return Finished.REMOVED if actions else Finished.OFF
        return Finished.INSTALLED if actions else Finished.UP_TO_DATE

    def _say(self, line: str) -> None:
        """Write ``line`` unless it was the last one written."""
        if line != self._said:
            print(line, file=self._err)
        self._said = line


def start(installer: Installer) -> None:
    """Run the installer in a daemon thread; nobody waits for it."""
    threading.Thread(target=installer.run, name=THREAD_NAME, daemon=True).start()


def _mapping(
    outcome: Result | CommandError | Unavailable | Refused | Unexpected,
) -> Mapping | CommandError | Unavailable | Refused | Unexpected:
    """A result's value when it is a mapping; another value is an unexpected answer."""
    if not isinstance(outcome, Result):
        return outcome
    return outcome.value if isinstance(outcome.value, Mapping) else _MALFORMED


def _failed(failure: CommandError | Unavailable | Refused | Unexpected) -> Refusal | NoAnswer:
    if isinstance(failure, CommandError | Refused):
        return Refusal(failure)
    return NoAnswer(failure)
