"""Tests for the Core REST transport, through a real HTTP server on loopback."""

import dataclasses
import http.client
import http.server
import json
import socket
import threading
import time
import unittest

from databroker_shield import core_api
from databroker_shield.core_api import (
    CoreApi,
    Done,
    Failed,
    NotFound,
    Posted,
    Refused,
    Rejected,
    StateRead,
    StatesListed,
    Unavailable,
    Unexpected,
)
from databroker_shield.settings import NotifyEntity, Secret

# Invented values only: no real token belongs in the repository.
SENTINEL = "Sentinel-Token-9d2b"
ENTITY = "sensor.databroker_shield_person_3"
NOTIFY = NotifyEntity(entity_id="notify.pixel_7")
NOTICE_ID = "databroker_shield_card"
SHORT_TIMEOUT = 0.3


@dataclasses.dataclass(frozen=True)
class Recorded:
    method: str
    path: str
    headers: list[tuple[str, str]]
    body: bytes


@dataclasses.dataclass(frozen=True)
class Answer:
    status: int = 200
    body: bytes = b""
    headers: tuple[tuple[str, str], ...] = ()
    wait: bool = False
    """Hold the connection open after the headers and body until the test ends."""
    declared_length: int | None = None
    """A Content-Length that differs from the body actually sent."""
    delay: float = 0.0
    """Seconds to hold the answer back before its status line."""


class FakeCore(http.server.ThreadingHTTPServer):
    """Records every request and answers each with the next canned ``Answer``."""

    daemon_threads = False
    """server_close joins every handler thread, so no test leaves one running."""

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.recorded: list[Recorded] = []
        self.answers: list[Answer | BaseException] = []
        self.release = threading.Event()

    def handle_error(self, request, client_address) -> None:
        """Stay quiet: a raising handler must not print its text, sentinel included."""


class _Handler(http.server.BaseHTTPRequestHandler):
    server: FakeCore

    def log_message(self, format, *args) -> None:
        """No request log on stderr."""

    def _answer(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        self.server.recorded.append(
            Recorded(self.command, self.path, list(self.headers.items()), body)
        )
        answer = self.server.answers.pop(0) if self.server.answers else Answer()
        if isinstance(answer, BaseException):
            raise answer
        self.server.release.wait(answer.delay)
        self.send_response(answer.status)
        for name, value in answer.headers:
            self.send_header(name, value)
        if answer.declared_length is not None:
            self.send_header("Content-Length", str(answer.declared_length))
        self.end_headers()
        self.wfile.write(answer.body)
        self.wfile.flush()
        if answer.wait:
            self.server.release.wait()

    do_GET = do_POST = do_DELETE = _answer


def _chain(error: BaseException | None) -> list[BaseException]:
    seen = []
    while error is not None and error not in seen:
        seen.append(error)
        error = error.__cause__ or error.__context__
    return seen


class CoreApiTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.core = FakeCore()
        thread = threading.Thread(target=self.core.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        # Cleanups run last in, first out: release waiting handlers, then stop the server.
        self.addCleanup(thread.join)
        self.addCleanup(self.core.server_close)
        self.addCleanup(self.core.shutdown)
        self.addCleanup(self.core.release.set)
        self.api = self.client()

    def client(self, token: str = SENTINEL, **changes) -> CoreApi:
        port = self.core.server_address[1]
        return CoreApi(Secret(token), base=f"http://127.0.0.1:{port}/core/api", **changes)

    def answer(self, *answers: Answer | BaseException) -> None:
        self.core.answers.extend(answers)

    def json_answer(self, value: object, status: int = 200) -> Answer:
        return Answer(
            status=status,
            body=json.dumps(value).encode(),
            headers=(("Content-Type", "application/json"),),
            declared_length=len(json.dumps(value).encode()),
        )

    def assert_hides(self, value: object, secret: str = SENTINEL) -> None:
        texts = [str(value), repr(value)]
        if isinstance(value, BaseException):
            texts += [f"{error} {error!r} {error.args!r}" for error in _chain(value)]
        for text in texts:
            self.assertNotIn(secret, text)

    def every_call(self, api: CoreApi | None = None) -> list[object]:
        api = api or self.api
        return [
            api.post_state(ENTITY, "4 Broker", {"friendly_name": "Erika Muster"}),
            api.get_state(ENTITY),
            api.list_states(),
            api.delete_state(ENTITY),
            api.send_message(NOTIFY, "Databroker Shield", "Erika Muster: 1 neuer Broker"),
            api.create_notification(NOTICE_ID, "Databroker Shield", "Karte nicht eingerichtet"),
        ]


class TokenHygieneTest(CoreApiTestCase):
    def test_token_travels_only_in_the_authorization_header(self) -> None:
        self.answer(
            Answer(status=201),
            self.json_answer({"entity_id": ENTITY, "state": "4 Broker"}),
            self.json_answer([{"entity_id": ENTITY}]),
        )

        outcomes = self.every_call()

        self.assertEqual(len(self.core.recorded), 6)
        for request in self.core.recorded:
            with self.subTest(method=request.method, path=request.path):
                authorization = [
                    value for name, value in request.headers if name.lower() == "authorization"
                ]
                self.assertEqual(authorization, [f"Bearer {SENTINEL}"])
                others = [
                    value for name, value in request.headers if name.lower() != "authorization"
                ]
                self.assertNotIn(SENTINEL, " ".join(others))
                self.assertNotIn(SENTINEL, request.path)
                self.assertNotIn(SENTINEL.encode(), request.body)
        for outcome in outcomes:
            self.assert_hides(outcome)

    def test_client_repr_hides_the_token(self) -> None:
        self.assert_hides(self.api)

    def test_server_that_breaks_off_with_the_token_in_its_error_is_unavailable(self) -> None:
        self.answer(RuntimeError(f"handler failed for Bearer {SENTINEL}"))

        outcome = self.api.get_state(ENTITY)

        self.assertEqual(outcome, Unavailable(status=None))
        self.assert_hides(outcome)

    def test_client_side_runtime_error_with_the_token_is_unexpected_by_class_name(self) -> None:
        def failing_connection(*args, **kwargs) -> http.client.HTTPConnection:
            return _FailingConnection(*args, **kwargs)

        api = self.client(connection=failing_connection)

        outcomes = self.every_call(api)

        self.assertEqual(outcomes, [Unexpected(name="RuntimeError")] * 6)
        for outcome in outcomes:
            self.assertEqual(str(outcome), "unexpected RuntimeError")
            self.assert_hides(outcome)
            self.assertIsNone(getattr(outcome, "__cause__", None))
            self.assertIsNone(getattr(outcome, "__context__", None))

    def test_token_that_cannot_be_a_header_is_unexpected_without_its_value(self) -> None:
        api = self.client(token=f"{SENTINEL}\r\nX-Leak: 1")

        outcomes = self.every_call(api)

        self.assertEqual(outcomes, [Unexpected(name="ValueError")] * 6)
        for outcome in outcomes:
            self.assert_hides(outcome)
        self.assertEqual(self.core.recorded, [])


class _FailingConnection(http.client.HTTPConnection):
    def getresponse(self) -> http.client.HTTPResponse:
        raise RuntimeError(f"broken while holding Bearer {SENTINEL}")


class RequestShapeTest(CoreApiTestCase):
    def test_post_state_sends_state_and_attributes_as_json(self) -> None:
        attributes = {"friendly_name": "Erika Muster", "drafts": 3}

        self.api.post_state(ENTITY, "4 Broker", attributes)

        (request,) = self.core.recorded
        self.assertEqual((request.method, request.path), ("POST", f"/core/api/states/{ENTITY}"))
        self.assertEqual(json.loads(request.body), {"state": "4 Broker", "attributes": attributes})
        self.assertIn(("Content-Type", "application/json"), request.headers)

    def test_post_state_created_and_updated_are_both_done(self) -> None:
        self.answer(Answer(status=201), Answer(status=200))

        created = self.api.post_state(ENTITY, "4 Broker", {})
        updated = self.api.post_state(ENTITY, "4 Broker", {})

        self.assertEqual((created, updated), (Posted(created=True), Posted(created=False)))
        self.assertEqual((str(created), str(updated)), ("done", "done"))

    def test_get_state_reads_the_state(self) -> None:
        self.answer(self.json_answer({"entity_id": "notify.pixel_7", "state": "unavailable"}))

        outcome = self.api.get_state("notify.pixel_7")

        self.assertEqual(outcome, StateRead(state="unavailable"))
        self.assertEqual(str(outcome), "done")
        (request,) = self.core.recorded
        self.assertEqual((request.method, request.path), ("GET", "/core/api/states/notify.pixel_7"))
        self.assertEqual(request.body, b"")

    def test_list_states_reads_the_entity_ids(self) -> None:
        self.answer(
            self.json_answer(
                [
                    {"entity_id": "sensor.databroker_shield_person_3", "state": "4 Broker"},
                    {"entity_id": "light.kitchen", "state": "on", "attributes": {}},
                ]
            )
        )

        outcome = self.api.list_states()

        self.assertEqual(
            outcome,
            StatesListed(entity_ids=("sensor.databroker_shield_person_3", "light.kitchen")),
        )
        (request,) = self.core.recorded
        self.assertEqual((request.method, request.path), ("GET", "/core/api/states"))

    def test_delete_state(self) -> None:
        outcome = self.api.delete_state(ENTITY)

        self.assertEqual(outcome, Done())
        (request,) = self.core.recorded
        self.assertEqual((request.method, request.path), ("DELETE", f"/core/api/states/{ENTITY}"))

    def test_send_message_calls_notify_send_message_with_the_entity(self) -> None:
        outcome = self.api.send_message(
            NOTIFY, "Databroker Shield", "Arbeits-Postfach: 2 neue Broker"
        )

        self.assertEqual(outcome, Done())
        (request,) = self.core.recorded
        self.assertEqual(
            (request.method, request.path), ("POST", "/core/api/services/notify/send_message")
        )
        self.assertEqual(
            json.loads(request.body),
            {
                "entity_id": "notify.pixel_7",
                "title": "Databroker Shield",
                "message": "Arbeits-Postfach: 2 neue Broker",
            },
        )

    def test_create_notification_calls_persistent_notification_create(self) -> None:
        outcome = self.api.create_notification(
            NOTICE_ID, "Databroker Shield", "Die Karte kann nicht automatisch hinzugefügt werden."
        )

        self.assertEqual(outcome, Done())
        (request,) = self.core.recorded
        self.assertEqual(
            (request.method, request.path),
            ("POST", "/core/api/services/persistent_notification/create"),
        )
        self.assertEqual(
            json.loads(request.body),
            {
                "notification_id": "databroker_shield_card",
                "title": "Databroker Shield",
                "message": "Die Karte kann nicht automatisch hinzugefügt werden.",
            },
        )
        self.assertIn(("Content-Type", "application/json"), request.headers)

    def test_entity_id_is_quoted_into_the_path(self) -> None:
        self.api.delete_state("sensor.a b/../c?d")

        (request,) = self.core.recorded
        self.assertEqual(request.path, "/core/api/states/sensor.a%20b%2F..%2Fc%3Fd")

    def test_base_without_a_path_or_with_a_trailing_slash(self) -> None:
        port = self.core.server_address[1]
        for base, path in (
            (f"http://127.0.0.1:{port}", "/states"),
            (f"http://127.0.0.1:{port}/core/api/", "/core/api/states"),
        ):
            with self.subTest(base=base):
                CoreApi(Secret(SENTINEL), base=base).list_states()
                self.assertEqual(self.core.recorded[-1].path, path)

    def test_defaults_reach_the_supervisor_proxy_with_30_s_only_for_a_notify_call(
        self,
    ) -> None:
        opened = []
        port = self.core.server_address[1]

        def to_fake_core(host, port_given, *, timeout) -> http.client.HTTPConnection:
            opened.append((host, port_given, timeout))
            return http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)

        api = CoreApi(Secret(SENTINEL), connection=to_fake_core)
        self.every_call(api)

        self.assertEqual(
            opened,
            [("supervisor", None, 10)] * 4 + [("supervisor", None, 30), ("supervisor", None, 10)],
        )
        self.assertEqual(self.core.recorded[2].path, "/core/api/states")
        self.assertEqual(core_api.MAX_ANSWER_BYTES, 16 * 1024 * 1024)


class StatusTest(CoreApiTestCase):
    def test_each_status_maps_to_its_outcome(self) -> None:
        for status, outcome, text in (
            (404, NotFound(), "not found"),
            (502, Unavailable(status=502), "unavailable HTTP 502"),
            (503, Unavailable(status=503), "unavailable HTTP 503"),
            (401, Refused(status=401), "refused HTTP 401"),
            (403, Refused(status=403), "refused HTTP 403"),
            (400, Rejected(status=400), "rejected HTTP 400"),
            (405, Rejected(status=405), "rejected HTTP 405"),
            (499, Rejected(status=499), "rejected HTTP 499"),
            (500, Failed(status=500), "failed HTTP 500"),
            (501, Failed(status=501), "failed HTTP 501"),
            (504, Failed(status=504), "failed HTTP 504"),
            (599, Failed(status=599), "failed HTTP 599"),
        ):
            with self.subTest(status=status):
                self.answer(Answer(status=status, body=f"body {SENTINEL}".encode()))
                result = self.api.get_state(ENTITY)
                self.assertEqual(result, outcome)
                self.assertEqual(str(result), text)
                self.assert_hides(result)

    def test_every_call_maps_a_failure_the_same_way(self) -> None:
        self.answer(*[Answer(status=401)] * 6)

        self.assertEqual(self.every_call(), [Refused(status=401)] * 6)

    def test_any_2xx_is_done_and_other_statuses_are_unexpected(self) -> None:
        self.answer(Answer(status=204), Answer(status=299))
        self.assertEqual(self.api.delete_state(ENTITY), Done())
        self.assertEqual(self.api.post_state(ENTITY, "1 Broker", {}), Posted(created=False))
        for status in (199, 300, 302, 600):
            with self.subTest(status=status):
                self.answer(Answer(status=status))
                self.assertEqual(self.api.delete_state(ENTITY), Unexpected(name="UnexpectedStatus"))

    def test_refused_connection_is_unavailable(self) -> None:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        api = CoreApi(Secret(SENTINEL), base=f"http://127.0.0.1:{port}/core/api")

        outcome = api.list_states()

        self.assertEqual(outcome, Unavailable(status=None))
        self.assertEqual(str(outcome), "unavailable")

    def test_server_that_never_answers_is_unavailable_after_the_timeout(self) -> None:
        listener = socket.socket()
        self.addCleanup(listener.close)
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        api = CoreApi(Secret(SENTINEL), base=f"http://127.0.0.1:{port}", timeout=SHORT_TIMEOUT)

        started = time.monotonic()
        outcome = api.post_state(ENTITY, "1 Broker", {})

        self.assertEqual(outcome, Unavailable(status=None))
        self.assertGreaterEqual(time.monotonic() - started, SHORT_TIMEOUT * 0.9)

    def test_a_notice_waits_longer_for_its_answer_than_a_state_call(self) -> None:
        """A notify call may wait on a phone push; a state call gives up sooner."""
        api = self.client(timeout=SHORT_TIMEOUT, notify_timeout=10)
        self.answer(Answer(delay=SHORT_TIMEOUT * 3), Answer(delay=SHORT_TIMEOUT * 3))

        self.assertEqual(api.get_state(ENTITY), Unavailable(status=None))
        self.assertEqual(api.send_message(NOTIFY, "Databroker Shield", "x"), Done())

    def test_body_that_breaks_off_is_unavailable(self) -> None:
        for body in (b'{"state": "on"', b'{"state": "on"}'):
            with self.subTest(body=body):
                self.answer(Answer(body=body, declared_length=40))
                self.assertEqual(self.api.get_state(ENTITY), Unavailable(status=None))
        chunked = b'20\r\n[{"entity_id": "light.kitchen"}]'
        self.answer(Answer(body=chunked, headers=(("Transfer-Encoding", "chunked"),)))
        self.assertEqual(self.api.list_states(), Unavailable(status=None))

    def test_answer_that_is_no_http_is_unavailable(self) -> None:
        listener = socket.socket()
        self.addCleanup(listener.close)
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        api = CoreApi(Secret(SENTINEL), base=f"http://127.0.0.1:{port}", timeout=2)

        def reply_garbage() -> None:
            conn, _ = listener.accept()
            with conn:
                conn.recv(65536)
                conn.sendall(b"NOT HTTP AT ALL\r\n\r\n")

        server = threading.Thread(target=reply_garbage)
        server.start()
        outcome = api.delete_state(ENTITY)
        server.join()

        self.assertEqual(outcome, Unavailable(status=None))


class AnswerBodyTest(CoreApiTestCase):
    def test_declared_body_over_the_cap_is_refused_without_reading_it(self) -> None:
        self.answer(
            Answer(body=b"[", declared_length=core_api.MAX_ANSWER_BYTES + 1, wait=True),
            Answer(body=b"{", declared_length=core_api.MAX_ANSWER_BYTES + 1, wait=True),
        )
        api = self.client(timeout=5)

        started = time.monotonic()
        listed = api.list_states()
        read = api.get_state(ENTITY)

        self.assertEqual(listed, Unexpected(name="AnswerTooLarge"))
        self.assertEqual(read, Unexpected(name="AnswerTooLarge"))
        self.assertLess(time.monotonic() - started, 4)

    def test_undeclared_body_over_the_cap_is_refused(self) -> None:
        self.answer(Answer(body=b" " * (core_api.MAX_ANSWER_BYTES + 1)))

        self.assertEqual(self.api.list_states(), Unexpected(name="AnswerTooLarge"))

    def test_body_at_the_cap_is_read(self) -> None:
        body = b"[" + b" " * (core_api.MAX_ANSWER_BYTES - 2) + b"]"
        self.answer(Answer(body=body, declared_length=len(body)))

        self.assertEqual(self.api.list_states(), StatesListed(entity_ids=()))

    def test_malformed_state_answers_are_unexpected_without_the_body(self) -> None:
        for body in (
            f"not json {SENTINEL}".encode(),
            b"\xff\xfe",
            json.dumps([SENTINEL]).encode(),
            json.dumps({"entity_id": ENTITY}).encode(),
            json.dumps({"state": 4}).encode(),
            json.dumps({"state": None}).encode(),
            json.dumps({"state": "x" * 256}).encode(),
        ):
            with self.subTest(body=body[:40]):
                self.answer(Answer(body=body, declared_length=len(body)))
                outcome = self.api.get_state(ENTITY)
                self.assertEqual(outcome, Unexpected(name="MalformedAnswer"))
                self.assert_hides(outcome)

    def test_longest_state_is_read(self) -> None:
        self.answer(self.json_answer({"state": "x" * 255}))

        self.assertEqual(self.api.get_state(ENTITY), StateRead(state="x" * 255))

    def test_malformed_state_lists_are_unexpected_without_the_body(self) -> None:
        for value in (
            {"entity_id": SENTINEL},
            {},
            "",
            [SENTINEL],
            [{"state": SENTINEL}],
            [{"entity_id": 7}],
            [{"entity_id": "light.kitchen"}, None],
        ):
            with self.subTest(value=value):
                self.answer(self.json_answer(value))
                outcome = self.api.list_states()
                self.assertEqual(outcome, Unexpected(name="MalformedAnswer"))
                self.assert_hides(outcome)

    def test_chunked_body_is_read(self) -> None:
        payload = json.dumps([{"entity_id": "light.kitchen"}]).encode()
        chunked = b"%x\r\n%s\r\n0\r\n\r\n" % (len(payload), payload)
        self.answer(
            Answer(
                body=chunked,
                headers=(("Transfer-Encoding", "chunked"),),
            )
        )

        self.assertEqual(self.api.list_states(), StatesListed(entity_ids=("light.kitchen",)))


if __name__ == "__main__":
    unittest.main()
