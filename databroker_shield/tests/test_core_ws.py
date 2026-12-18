"""Tests for the Core WebSocket session, against the loopback fake Core."""

import base64
import dataclasses
import json
import socket
import threading
import time
import unittest

from databroker_shield import core_api
from databroker_shield.core_ws import (
    DEFAULT_BASE,
    CommandError,
    CoreWs,
    Refused,
    Result,
    Unavailable,
    Unexpected,
    base_beside_rest,
)
from databroker_shield.settings import Secret
from databroker_shield.ws_wire import Close, Pong, Text
from tests.core_ws_fake import (
    PING_PAYLOAD,
    Fail,
    FakeCoreWs,
    FakeCoreWsServer,
    PingFirst,
    PingForever,
    Raw,
    Script,
    Silent,
)

# Invented values only: no real token belongs in the repository.
SENTINEL = "sentinel-token-7f3a"
BODY_SENTINEL = "body-sentinel-c41e"
SHORT_TIMEOUT = 0.3
WAIT = 5


def fixed_random(size: int) -> bytes:
    """Deterministic stand-in for ``os.urandom``: the handshake key and every mask."""
    return bytes(range(1, size + 1))


class CoreWsTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.fake = FakeCoreWs(SENTINEL)
        self.server = FakeCoreWsServer(self.fake).start()
        self.addCleanup(self.server.stop)
        self.api = self.client()

    def client(self, token: str = SENTINEL, **changes) -> CoreWs:
        changes.setdefault("random", fixed_random)
        return CoreWs(Secret(token), base=self.server.base, **changes)

    def assert_hides(self, value: object, *secrets: str) -> None:
        for secret in secrets or (SENTINEL, BODY_SENTINEL):
            self.assertNotIn(secret, str(value))
            self.assertNotIn(secret, repr(value))


class TokenHygieneTest(CoreWsTestCase):
    def test_token_travels_only_in_the_auth_message_and_no_outcome_holds_a_body(self) -> None:
        """AE9: the sentinel is in the ``auth`` message and nowhere else."""
        self.fake.script.replies[2] = Fail("unknown_command", f"no such command {BODY_SENTINEL}")
        self.fake.script.replies[3] = PingFirst()
        self.fake.script.replies[4] = Raw(f"not json {BODY_SENTINEL} {SENTINEL}")

        with self.api.session() as session:
            outcomes = [
                session.command("get_config"),
                session.command("lovelace/nope"),
                session.command("lovelace/info"),
                session.command("lovelace/resources"),
            ]
            self.assert_hides(session, SENTINEL)

        self.assertEqual(
            outcomes,
            [
                Result(value={"safe_mode": False, "recovery_mode": False}),
                CommandError(code="unknown_command"),
                Result(value={"resource_mode": "storage"}),
                Unexpected(name="MalformedAnswer"),
            ],
        )
        texts = self.fake.texts()
        carrying = [text for text in texts if SENTINEL in text]
        self.assertEqual(carrying, [json.dumps({"type": "auth", "access_token": SENTINEL})])
        self.assertEqual(json.loads(texts[0]), {"type": "auth", "access_token": SENTINEL})
        (head,) = self.fake.heads
        self.assertNotIn(SENTINEL.encode(), head)
        for message in self.fake.received:
            if not isinstance(message, Text):
                self.assertNotIn(SENTINEL, repr(message))
        for outcome in outcomes:
            with self.subTest(outcome=type(outcome).__name__):
                self.assert_hides(outcome)
                fields = {field.name for field in dataclasses.fields(outcome)}
                self.assertLessEqual(fields, {"value", "code", "status", "name"})
        self.assert_hides(self.api, SENTINEL)


class HandshakeTest(CoreWsTestCase):
    def test_auth_invalid_is_refused_and_ends_the_session(self) -> None:
        api = self.client(token="wrong-token-0000")

        with api.session() as session:
            outcomes = [session.command("get_config"), session.command("lovelace/info")]

        self.assertEqual(outcomes, [Refused(), Refused()])
        self.assertEqual(str(outcomes[0]), "refused auth_invalid")
        self.assertEqual(self.fake.commands(), [])
        self.assertTrue(self.fake.disconnected.wait(WAIT))

    def test_502_before_the_upgrade_is_unavailable(self) -> None:
        self.fake.script.upgrade_status = 502

        with self.api.session() as session:
            outcome = session.command("get_config")

        self.assertEqual(outcome, Unavailable(status=502))
        self.assertEqual(str(outcome), "unavailable HTTP 502")
        self.assertEqual(self.fake.received, [])

    def test_other_status_before_the_upgrade_is_unexpected(self) -> None:
        self.fake.script.upgrade_status = 403

        with self.api.session() as session:
            outcome = session.command("get_config")

        self.assertEqual(outcome, Unexpected(name="UpgradeRefused"))
        self.assertEqual(str(outcome), "unexpected UpgradeRefused")

    def test_close_right_after_auth_ok_is_unavailable(self) -> None:
        self.fake.script.close_after_auth = True

        with self.api.session() as session:
            outcomes = [session.command("get_config"), session.command("lovelace/info")]

        self.assertEqual(outcomes, [Unavailable(status=None)] * 2)
        self.assertEqual(str(outcomes[0]), "unavailable")

    def test_wrong_accept_key_is_unexpected_and_the_socket_closes(self) -> None:
        self.fake.script.accept = "c29tZXRoaW5nIGVsc2U="

        with self.api.session() as session:
            outcome = session.command("get_config")

        self.assertEqual(outcome, Unexpected(name="ProtocolError"))
        self.assertTrue(self.fake.disconnected.wait(WAIT))
        self.assertEqual(self.fake.received, [])

    def test_greeting_or_auth_answer_of_another_type_is_unexpected(self) -> None:
        for change in (
            {"greeting": json.dumps({"type": "auth_ok"})},
            {"greeting": "[]"},
            {"auth_reply": json.dumps({"type": "auth_later"})},
        ):
            with self.subTest(change=change):
                self.fake.script = Script(**change)
                with self.api.session() as session:
                    outcome = session.command("get_config")
                self.assertEqual(outcome, Unexpected(name="MalformedAnswer"))

    def test_refused_connection_is_unavailable(self) -> None:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        api = CoreWs(Secret(SENTINEL), base=f"http://127.0.0.1:{port}/core")

        with api.session() as session:
            outcome = session.command("get_config")

        self.assertEqual(outcome, Unavailable(status=None))

    def test_server_that_hangs_up_before_the_upgrade_answer_is_unavailable(self) -> None:
        listener = socket.socket()
        self.addCleanup(listener.close)
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        api = CoreWs(Secret(SENTINEL), base=f"http://127.0.0.1:{listener.getsockname()[1]}")

        def hang_up() -> None:
            conn, _ = listener.accept()
            with conn:
                conn.recv(65536)
                conn.sendall(b"HTTP/1.1 101 Switching")

        server = threading.Thread(target=hang_up)
        server.start()
        with api.session() as session:
            outcome = session.command("get_config")
        server.join()

        self.assertEqual(outcome, Unavailable(status=None))

    def test_defaults_reach_the_supervisor_proxy_with_a_10_s_timeout(self) -> None:
        opened = []

        def to_fake(address, *, timeout) -> socket.socket:
            opened.append((address, timeout))
            return socket.create_connection(("127.0.0.1", self.server.port), timeout=timeout)

        api = CoreWs(Secret(SENTINEL), random=fixed_random, connect=to_fake)
        with api.session() as session:
            outcome = session.command("get_config")

        self.assertIsInstance(outcome, Result)
        ((address, timeout),) = opened
        self.assertEqual(address, ("supervisor", 80))
        self.assertTrue(9 < timeout <= 10)
        key = base64.b64encode(fixed_random(16)).decode()
        (head,) = self.fake.heads
        self.assertTrue(
            head.startswith(b"GET /core/websocket HTTP/1.1\r\nHost: supervisor\r\n"), head
        )
        self.assertIn(f"Sec-WebSocket-Key: {key}\r\n".encode(), head)
        self.assertEqual(repr(api), "CoreWs(host='supervisor')")


class BaseTest(unittest.TestCase):
    def test_the_websocket_base_sits_beside_the_rest_base(self) -> None:
        self.assertEqual(base_beside_rest(core_api.DEFAULT_BASE), DEFAULT_BASE)
        self.assertEqual(
            base_beside_rest("http://127.0.0.1:8123/core/api/"), "http://127.0.0.1:8123/core"
        )
        self.assertEqual(
            base_beside_rest("http://127.0.0.1:8123/core"), "http://127.0.0.1:8123/core"
        )


class CommandTest(CoreWsTestCase):
    def test_commands_are_numbered_from_1_and_carry_their_fields(self) -> None:
        with self.api.session() as session:
            session.command("get_config")
            session.command("lovelace/info")
            session.command("lovelace/resources/delete", resource_id="abc")

        self.assertEqual(
            self.fake.commands(),
            [
                {"id": 1, "type": "get_config"},
                {"id": 2, "type": "lovelace/info"},
                {"id": 3, "type": "lovelace/resources/delete", "resource_id": "abc"},
            ],
        )

    def test_block_end_sends_a_close_frame_and_ends_the_session(self) -> None:
        with self.api.session() as session:
            session.command("get_config")

        self.assertTrue(self.fake.disconnected.wait(WAIT))
        self.assertEqual(self.fake.received[-1], Close(1000))
        self.assertEqual(session.command("lovelace/info"), Unavailable(status=None))
        self.assertEqual(len(self.fake.commands()), 1)

    def test_command_error_holds_the_code_only_and_the_session_goes_on(self) -> None:
        with self.api.session() as session:
            failed = session.command("lovelace/nope")
            after = session.command("lovelace/info")

        self.assertEqual(failed, CommandError(code="unknown_command"))
        self.assertEqual(str(failed), "command error unknown_command")
        self.assertEqual(after, Result(value={"resource_mode": "storage"}))
        self.assertEqual(str(after), "done")

    def test_ping_while_waiting_is_answered_with_a_pong_and_the_session_goes_on(self) -> None:
        self.fake.script.replies[1] = PingFirst()

        with self.api.session() as session:
            first = session.command("get_config")
            second = session.command("lovelace/info")

        self.assertIsInstance(first, Result)
        self.assertEqual(second, Result(value={"resource_mode": "storage"}))
        self.assertTrue(self.fake.disconnected.wait(WAIT))
        kinds = [type(message).__name__ for message in self.fake.received]
        self.assertEqual(kinds, ["Text", "Text", "Pong", "Text", "Close"])
        self.assertEqual(self.fake.received[2], Pong(PING_PAYLOAD))

    def test_invalid_json_is_unexpected_and_ends_the_session(self) -> None:
        self.fake.script.replies[1] = Raw('{"id": 1, "type": "result"')

        with self.api.session() as session:
            outcomes = [session.command("get_config"), session.command("lovelace/info")]
            self.assertTrue(self.fake.disconnected.wait(WAIT))

        self.assertEqual(outcomes, [Unexpected(name="MalformedAnswer")] * 2)
        self.assertEqual(len(self.fake.commands()), 1)

    def test_timeout_is_unavailable_and_ends_the_session(self) -> None:
        self.fake.script.replies[1] = Silent()
        api = self.client(timeout=SHORT_TIMEOUT)

        started = time.monotonic()
        with api.session() as session:
            outcome = session.command("get_config")
            self.assertTrue(self.fake.disconnected.wait(WAIT))

        self.assertEqual(outcome, Unavailable(status=None))
        self.assertGreaterEqual(time.monotonic() - started, SHORT_TIMEOUT * 0.9)

    def test_a_peer_that_only_pings_cannot_hold_a_command_past_the_timeout(self) -> None:
        self.fake.script.replies[1] = PingForever()
        api = self.client(timeout=SHORT_TIMEOUT)

        started = time.monotonic()
        with api.session() as session:
            outcome = session.command("get_config")

        self.assertEqual(outcome, Unavailable(status=None))
        self.assertLess(time.monotonic() - started, SHORT_TIMEOUT * 5)

    def test_malformed_results_are_unexpected(self) -> None:
        for text in (
            "[]",
            json.dumps({"id": 2, "type": "result", "success": True, "result": None}),
            json.dumps({"id": 1, "type": "event", "event": {}}),
            json.dumps({"id": 1, "type": "result", "success": True}),
            json.dumps({"id": 1, "type": "result", "success": 1, "result": None}),
            json.dumps({"id": 1, "type": "result", "success": False, "error": {"code": 7}}),
            json.dumps(
                {"id": 1, "type": "result", "success": False, "error": {"code": BODY_SENTINEL}}
            ),
        ):
            with self.subTest(text=text):
                self.fake.script.replies[1] = Raw(text)
                with self.api.session() as session:
                    outcome = session.command("get_config")
                self.assertEqual(outcome, Unexpected(name="MalformedAnswer"))
                self.assert_hides(outcome)

    def test_a_200_kib_string_reaches_core_intact(self) -> None:
        url = "data:text/javascript;charset=utf-8," + "%2F" * (200 * 1024 // 3 + 1)
        self.assertGreater(len(url), 200 * 1024)

        with self.api.session() as session:
            outcome = session.command("lovelace/resources/create", res_type="module", url=url)

        (sent,) = self.fake.commands()
        self.assertEqual(
            sent, {"id": 1, "type": "lovelace/resources/create", "res_type": "module", "url": url}
        )
        self.assertEqual(self.fake.model.resources[0]["url"], url)
        self.assertIsInstance(outcome, Result)
        self.assertNotIn(url, repr(outcome))


class FakeCoreModelTest(CoreWsTestCase):
    """The fake answers the resource commands with Core's wire shapes, for U5 and U8."""

    def test_resources_are_created_listed_updated_and_deleted(self) -> None:
        with self.api.session() as session:
            created = session.command("lovelace/resources/create", res_type="module", url="/a.js")
            resource_id = created.value["id"]
            updated = session.command(
                "lovelace/resources/update", resource_id=resource_id, res_type="js", url="/b.js"
            )
            listed = session.command("lovelace/resources")
            deleted = session.command("lovelace/resources/delete", resource_id=resource_id)
            empty = session.command("lovelace/resources")
            gone = session.command("lovelace/resources/delete", resource_id=resource_id)

        self.assertIsInstance(resource_id, str)
        self.assertEqual(created.value, {"id": resource_id, "type": "module", "url": "/a.js"})
        self.assertEqual(updated.value, {"id": resource_id, "type": "js", "url": "/b.js"})
        self.assertEqual(listed.value, [{"id": resource_id, "type": "js", "url": "/b.js"}])
        self.assertEqual((deleted.value, empty.value), (None, []))
        self.assertEqual(gone, CommandError(code="not_found"))

    def test_missing_extra_or_mistyped_fields_are_invalid_format(self) -> None:
        with self.api.session() as session:
            outcomes = [
                session.command("lovelace/resources/create", url="/a.js"),
                session.command("lovelace/resources/create", res_type="module", url="/a.js", x=1),
                session.command("lovelace/resources/create", res_type="script", url="/a.js"),
                session.command("lovelace/resources/update", resource_id="1", url="/a.js"),
                session.command("lovelace/resources/delete", resource_id=1),
                session.command("lovelace/resources/delete"),
                session.command("lovelace/resources", res_type="module"),
                session.command("get_config", verbose=True),
            ]

        self.assertEqual(outcomes, [CommandError(code="invalid_format")] * len(outcomes))
        self.assertEqual(self.fake.model.resources, [])

    def test_modes_come_from_the_model(self) -> None:
        self.fake.model.safe_mode = True
        self.fake.model.resource_mode = "yaml"

        with self.api.session() as session:
            config = session.command("get_config")
            info = session.command("lovelace/info")

        self.assertEqual(config.value, {"safe_mode": True, "recovery_mode": False})
        self.assertEqual(info.value, {"resource_mode": "yaml"})


if __name__ == "__main__":
    unittest.main()
