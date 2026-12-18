"""The one transport to Home Assistant Core's REST API, through the Supervisor's proxy.

Every call answers with one outcome from a closed set and never raises: done (in a
shape per call), not found, unavailable, refused, rejected, failed or unexpected.
The token is revealed here only to build the ``Authorization`` header; its one
other place is the ``auth`` message of the WebSocket session in ``core_ws``. No outcome holds
the token, a response body or an exception, so none can show them; an unexpected
error keeps its class name only.
"""

import dataclasses
import http.client
import json
import urllib.parse
from collections.abc import Callable, Mapping
from typing import Literal

from databroker_shield.settings import NotifyEntity, Secret

DEFAULT_BASE = "http://supervisor/core/api"
TIMEOUT_SECONDS = 10
"""For the state calls."""
NOTIFY_TIMEOUT_SECONDS = 30
"""For a notify call, which may wait on a phone push before Core answers."""
MAX_ANSWER_BYTES = 16 * 1024 * 1024
MAX_STATE_LENGTH = 255
"""Core refuses a longer state, so a longer one is no answer from Core."""


@dataclasses.dataclass(frozen=True, slots=True)
class Done:
    """Core did it; for a delete and a service call."""

    def __str__(self) -> str:
        return "done"


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Posted:
    """Core stored the state; ``created`` when the entity did not exist before (HTTP 201)."""

    created: bool

    def __str__(self) -> str:
        return "done"


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class StateRead:
    state: str

    def __str__(self) -> str:
        return "done"


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class StatesListed:
    entity_ids: tuple[str, ...]

    def __str__(self) -> str:
        return "done"


@dataclasses.dataclass(frozen=True, slots=True)
class NotFound:
    def __str__(self) -> str:
        return "not found"


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Unavailable:
    """No answer, a broken one, or the proxy says Core is away (502, 503)."""

    status: Literal[502, 503] | None

    def __str__(self) -> str:
        return "unavailable" if self.status is None else f"unavailable HTTP {self.status}"


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Refused:
    """The token was refused."""

    status: Literal[401, 403]

    def __str__(self) -> str:
        return f"refused HTTP {self.status}"


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Rejected:
    """Any other 4xx."""

    status: int

    def __str__(self) -> str:
        return f"rejected HTTP {self.status}"


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Failed:
    """Any 5xx other than 502 and 503."""

    status: int

    def __str__(self) -> str:
        return f"failed HTTP {self.status}"


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Unexpected:
    """Anything else; only the class name of what went wrong."""

    name: str

    def __str__(self) -> str:
        return f"unexpected {self.name}"


type Failure = NotFound | Unavailable | Refused | Rejected | Failed | Unexpected
type Connection = Callable[..., http.client.HTTPConnection]


class AnswerTooLarge(Exception):
    """The answer body is over ``MAX_ANSWER_BYTES``."""


class MalformedAnswer(Exception):
    """The answer body is not the JSON shape Core sends."""


class UnexpectedStatus(Exception):
    """A status that is neither 2xx, 4xx nor 5xx."""


class CoreApi:
    """Calls Core's REST API; each method returns one closed outcome and never raises."""

    __slots__ = (
        "_connection",
        "_host",
        "_notify_timeout",
        "_port",
        "_prefix",
        "_timeout",
        "_token",
    )

    def __init__(
        self,
        token: Secret,
        *,
        base: str = DEFAULT_BASE,
        timeout: float = TIMEOUT_SECONDS,
        notify_timeout: float = NOTIFY_TIMEOUT_SECONDS,
        connection: Connection = http.client.HTTPConnection,
    ) -> None:
        parts = urllib.parse.urlsplit(base)
        self._token = token
        self._host = parts.hostname
        self._port = parts.port
        self._prefix = parts.path.rstrip("/")
        self._timeout = timeout
        self._notify_timeout = notify_timeout
        self._connection = connection

    def __repr__(self) -> str:
        return f"CoreApi(host={self._host!r})"

    def post_state(
        self, entity_id: str, state: str, attributes: Mapping[str, object]
    ) -> Posted | Failure:
        body = {"state": state, "attributes": dict(attributes)}
        return self._call(
            "POST", _state_path(entity_id), body, lambda status, _: Posted(created=status == 201)
        )

    def get_state(self, entity_id: str) -> StateRead | Failure:
        return self._call("GET", _state_path(entity_id), None, _state_read)

    def list_states(self) -> StatesListed | Failure:
        return self._call("GET", "/states", None, _states_listed)

    def delete_state(self, entity_id: str) -> Done | Failure:
        return self._call("DELETE", _state_path(entity_id), None, lambda *_: Done())

    def send_message(self, entity: NotifyEntity, title: str, message: str) -> Done | Failure:
        body = {"entity_id": entity.entity_id, "title": title, "message": message}
        return self._call(
            "POST",
            "/services/notify/send_message",
            body,
            lambda *_: Done(),
            timeout=self._notify_timeout,
        )

    def create_notification(self, notification_id: str, title: str, message: str) -> Done | Failure:
        """Show a notice in Home Assistant; the same ``notification_id`` replaces it."""
        body = {"notification_id": notification_id, "title": title, "message": message}
        return self._call(
            "POST", "/services/persistent_notification/create", body, lambda *_: Done()
        )

    def _call[T](
        self,
        method: str,
        path: str,
        body: object,
        done: Callable[[int, http.client.HTTPResponse], T],
        *,
        timeout: float | None = None,
    ) -> T | Failure:
        """One request; ``timeout`` replaces the state calls' timeout."""
        try:
            connection = self._connection(
                self._host, self._port, timeout=self._timeout if timeout is None else timeout
            )
            try:
                response = self._send(connection, method, path, body)
                failure = _failure(response.status)
                return done(response.status, response) if failure is None else failure
            finally:
                connection.close()
        except OSError, http.client.HTTPException:
            return Unavailable(status=None)
        except Exception as error:  # one odd answer must not stop the caller (R16)
            return Unexpected(name=type(error).__name__)

    def _send(
        self, connection: http.client.HTTPConnection, method: str, path: str, body: object
    ) -> http.client.HTTPResponse:
        headers = {"Authorization": f"Bearer {self._token.reveal()}"}
        payload = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            payload = json.dumps(body).encode()
        connection.request(method, self._prefix + path, body=payload, headers=headers)
        return connection.getresponse()


def _state_path(entity_id: str) -> str:
    return "/states/" + urllib.parse.quote(entity_id, safe="")


def _failure(status: int) -> Failure | None:
    if 200 <= status < 300:
        return None
    if status == 404:
        return NotFound()
    if status in (401, 403):
        return Refused(status=status)
    if status in (502, 503):
        return Unavailable(status=status)
    if 400 <= status < 500:
        return Rejected(status=status)
    if 500 <= status < 600:
        return Failed(status=status)
    raise UnexpectedStatus


def _state_read(_status: int, response: http.client.HTTPResponse) -> StateRead:
    answer = _json(response)
    state = answer.get("state") if isinstance(answer, dict) else None
    if not isinstance(state, str) or len(state) > MAX_STATE_LENGTH:
        raise MalformedAnswer
    return StateRead(state=state)


def _states_listed(_status: int, response: http.client.HTTPResponse) -> StatesListed:
    answer = _json(response)
    if not isinstance(answer, list):
        raise MalformedAnswer
    entity_ids = tuple(item.get("entity_id") if isinstance(item, dict) else None for item in answer)
    if not all(isinstance(entity_id, str) for entity_id in entity_ids):
        raise MalformedAnswer
    return StatesListed(entity_ids=entity_ids)


def _json(response: http.client.HTTPResponse) -> object:
    declared = response.length
    if declared is not None and declared > MAX_ANSWER_BYTES:
        raise AnswerTooLarge
    body = response.read(MAX_ANSWER_BYTES + 1)
    if len(body) > MAX_ANSWER_BYTES:
        raise AnswerTooLarge
    if declared is not None and len(body) < declared:
        raise ConnectionError  # the connection broke off mid-body: unavailable
    try:
        return json.loads(body)
    except ValueError:
        raise MalformedAnswer from None
