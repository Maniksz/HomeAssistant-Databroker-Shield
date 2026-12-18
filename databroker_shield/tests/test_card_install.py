"""Tests for the card installer, against the loopback fake Core WebSocket.

Every run goes through ``Installer.run`` with a real ``CoreWs`` session to
``core_ws_fake``; only the REST notification goes to a recording stand-in. The
injected sleep is the tick: it records the wait and changes the fake, as Core
would change between two tries.
"""

import importlib.resources
import io
import json
import unittest
from urllib.parse import unquote

from databroker_shield import __version__, card_install
from databroker_shield.card_resource import (
    DATA_HEADER,
    MARKER,
    OWN_PREFIX,
    PLACEHOLDER,
    AppSlug,
    build_module,
)
from databroker_shield.core_api import Done
from databroker_shield.core_api import Unavailable as RestUnavailable
from databroker_shield.core_ws import CommandError, CoreWs
from databroker_shield.settings import Secret
from tests.core_ws_fake import Fail, FakeCoreWs, FakeCoreWsServer, Raw

# Invented values only: no real token belongs in the repository.
TOKEN = "sentinel-token-7f3a"
HOSTNAME = "local-databroker-shield"
SLUG = AppSlug("local_databroker_shield")
SOURCE = (importlib.resources.files("databroker_shield") / "databroker-shield-card.js").read_text(
    encoding="utf-8"
)
FOREIGN = (
    "/local/other-card.js",
    "/hacsfiles/x/x.js",
    "data:text/javascript;charset=utf-8,export%20const%20x%20%3D%201%3B",
)

INSTALLED = 'card: dashboard card installed; reload the browser to find it under "Add card"'
UP_TO_DATE = "card: dashboard card is up to date"
REMOVED = "card: dashboard card removed"
OFF = "card: dashboard card is off; nothing to remove"
SAFE_MODE = "card: Home Assistant runs in safe mode; the card waits"
YAML = "card: dashboards use YAML resources; the card cannot be added automatically"


def no_answer(outcome: str) -> str:
    return f"card: Home Assistant does not answer ({outcome}); the card follows when it does"


def refused(outcome: str) -> str:
    return f"card: Home Assistant refused the resource ({outcome})"


def result_text(value: object) -> str:
    """Core's answer to the first command of a session, for ``Raw``."""
    return json.dumps({"id": 1, "type": "result", "success": True, "result": value})


class Notices:
    """Records ``persistent_notification.create`` calls and answers each with ``answer``."""

    def __init__(self, answer: object = None) -> None:
        self.sent: list[tuple[str, str, str]] = []
        self.answer = answer or Done()

    def create_notification(self, notification_id: str, title: str, message: str) -> object:
        self.sent.append((notification_id, title, message))
        return self.answer


class InstallerTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.fake = FakeCoreWs(TOKEN)
        self.model = self.fake.model
        self.server = FakeCoreWsServer(self.fake).start()
        self.addCleanup(self.server.stop)
        self.notices = Notices()
        self.slept: list[float] = []
        self.ticks: list = []
        """What each sleep does to the fake, in order; a sleep past the list fails the test."""

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        if len(self.slept) > len(self.ticks):
            raise AssertionError("the installer retried more often than the test allows")
        self.ticks[len(self.slept) - 1]()

    def run_installer(self, *, enabled: bool = True, token: str = TOKEN) -> list[str]:
        """One installer run to its final outcome; the lines it wrote."""
        err = io.StringIO()
        installer = card_install.Installer(
            CoreWs(Secret(token), base=self.server.base),
            self.notices,
            card_install.desired_module(enabled, HOSTNAME),
            err=err,
            sleep=self.sleep,
        )
        installer.run()
        return err.getvalue().splitlines()

    def kinds(self) -> list[str]:
        return [command["type"] for command in self.fake.commands()]

    def resource_commands(self) -> list[dict]:
        return [c for c in self.fake.commands() if c["type"].startswith("lovelace/resources/")]

    def own(self) -> list[dict]:
        return [item for item in self.model.resources if item["url"].startswith(OWN_PREFIX)]

    def desired_url(self) -> str:
        return build_module(SOURCE, SLUG, __version__).url


class StorageModeTest(InstallerTestCase):
    def test_option_on_without_resources_creates_the_shipped_module(self) -> None:
        """Covers AE1."""
        lines = self.run_installer()

        self.assertEqual(lines, [INSTALLED])
        self.assertEqual(
            self.kinds(),
            ["get_config", "lovelace/info", "lovelace/resources", "lovelace/resources/create"],
        )
        (item,) = self.model.resources
        self.assertEqual(item["type"], "module")
        self.assertTrue(item["url"].startswith(OWN_PREFIX))
        filled = f'const APP = {{ slug: "local_databroker_shield", version: "{__version__}" }};'
        self.assertEqual(
            unquote(item["url"].removeprefix(DATA_HEADER)), SOURCE.replace(PLACEHOLDER, filled)
        )
        self.assertEqual(self.slept, [])

    def test_a_second_run_sends_nothing_and_says_up_to_date(self) -> None:
        """Covers AE2."""
        self.run_installer()
        before = list(self.model.resources)

        lines = self.run_installer()

        self.assertEqual(lines, [UP_TO_DATE])
        self.assertEqual(len(self.resource_commands()), 1)
        self.assertEqual(self.model.resources, before)

    def test_a_second_own_resource_is_deleted_and_the_first_gets_the_current_url(self) -> None:
        """Covers AE2."""
        first = self.model.add("module", build_module(SOURCE, SLUG, "0.0.1").url)
        second = self.model.add("module", self.desired_url())

        lines = self.run_installer()

        self.assertEqual(lines, [INSTALLED])
        self.assertEqual(self.model.resources, [{**first, "url": self.desired_url()}])
        self.assertEqual(
            self.resource_commands()[-1],
            {"id": 5, "type": "lovelace/resources/delete", "resource_id": second["id"]},
        )

    def test_an_older_own_resource_is_updated_in_place(self) -> None:
        """Covers AE3."""
        old = self.model.add("module", build_module(SOURCE, SLUG, "0.0.1").url)

        lines = self.run_installer()

        self.assertEqual(lines, [INSTALLED])
        self.assertEqual(
            [c["type"] for c in self.resource_commands()], ["lovelace/resources/update"]
        )
        self.assertEqual(self.model.resources, [{**old, "url": self.desired_url()}])

    def test_option_off_removes_own_resources_and_a_second_run_sends_nothing(self) -> None:
        """Covers AE4."""
        self.run_installer()

        removed = self.run_installer(enabled=False)
        off = self.run_installer(enabled=False)

        self.assertEqual((removed, off), ([REMOVED], [OFF]))
        self.assertEqual(self.model.resources, [])
        self.assertEqual(
            [c["type"] for c in self.resource_commands()],
            ["lovelace/resources/create", "lovelace/resources/delete"],
        )

    def test_foreign_resources_stay_untouched_with_the_option_on_and_off(self) -> None:
        """Covers AE11."""
        foreign = [self.model.add("module", url) for url in FOREIGN]

        on = self.run_installer()
        off = self.run_installer(enabled=False)

        self.assertEqual((on, off), ([INSTALLED], [REMOVED]))
        self.assertEqual(self.model.resources, foreign)
        touched = {c.get("resource_id") for c in self.resource_commands()}
        self.assertFalse(touched & {item["id"] for item in foreign})

    def test_the_installers_create_has_the_shape_the_strict_fake_accepts(self) -> None:
        """A create with ``type`` instead of ``res_type`` is refused, the installer's is not."""
        with CoreWs(Secret(TOKEN), base=self.server.base).session() as session:
            wrong = session.command(
                "lovelace/resources/create", resource_type="module", url=self.desired_url()
            )
        self.assertEqual(wrong, CommandError(code="invalid_format"))
        self.assertEqual(self.model.resources, [])

        self.assertEqual(self.run_installer(), [INSTALLED])
        self.assertEqual(len(self.own()), 1)


class YamlModeTest(InstallerTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.model.resource_mode = "yaml"

    def test_option_on_says_so_once_and_notifies_without_the_module(self) -> None:
        """Covers AE5."""
        lines = self.run_installer()

        self.assertEqual(lines, [YAML])
        self.assertEqual(self.kinds(), ["get_config", "lovelace/info"])
        ((notification_id, title, message),) = self.notices.sent
        self.assertEqual((notification_id, title), ("databroker_shield_card", "Databroker Shield"))
        self.assertIn("YAML", message)
        self.assertIn("Dashboard-Karte", message)
        for leak in ("data:", MARKER, OWN_PREFIX):
            self.assertNotIn(leak, message)

    def test_a_notification_core_does_not_take_is_not_retried(self) -> None:
        self.notices.answer = RestUnavailable(status=None)

        lines = self.run_installer()

        self.assertEqual(lines, [YAML])
        self.assertEqual(len(self.notices.sent), 1)
        self.assertEqual(self.slept, [])

    def test_option_off_writes_the_off_line_without_command_or_notification(self) -> None:
        lines = self.run_installer(enabled=False)

        self.assertEqual(lines, [OFF])
        self.assertEqual(self.kinds(), ["get_config", "lovelace/info"])
        self.assertEqual(self.notices.sent, [])


class WaitingTest(InstallerTestCase):
    def test_safe_or_recovery_mode_waits_without_a_resource_command_then_installs(self) -> None:
        """Covers AE7."""
        for mode in ("safe_mode", "recovery_mode"):
            with self.subTest(mode):
                self.setUp()
                setattr(self.model, mode, True)
                self.ticks = [lambda mode=mode: setattr(self.model, mode, False)]

                lines = self.run_installer()

                self.assertEqual(lines, [SAFE_MODE, INSTALLED])
                self.assertEqual(self.slept, [30])
                self.assertEqual(
                    self.kinds(),
                    [
                        "get_config",
                        "get_config",
                        "lovelace/info",
                        "lovelace/resources",
                        "lovelace/resources/create",
                    ],
                )

    def test_a_config_without_the_mode_keys_is_normal_mode(self) -> None:
        self.fake.script.replies["get_config"] = Raw(result_text({"version": "2026.12.0"}))

        self.assertEqual(self.run_installer(), [INSTALLED])
        self.assertEqual(self.slept, [])

    def test_unavailable_twice_says_so_once_then_installs(self) -> None:
        self.fake.script.upgrade_status = 502
        self.ticks = [lambda: None, lambda: setattr(self.fake.script, "upgrade_status", 101)]

        lines = self.run_installer()

        self.assertEqual(lines, [no_answer("unavailable HTTP 502"), INSTALLED])
        self.assertEqual(self.slept, [30, 30])

    def test_invalid_json_on_the_first_try_then_installs(self) -> None:
        self.fake.script.replies["get_config"] = Raw("not json")
        self.ticks = [self.fake.script.replies.clear]

        lines = self.run_installer()

        self.assertEqual(lines, [no_answer("unexpected MalformedAnswer"), INSTALLED])
        self.assertEqual(self.slept, [30])

    def test_answers_of_the_wrong_shape_count_as_unexpected(self) -> None:
        cases = {
            "get_config": ["safe_mode"],
            "lovelace/info": {"resource_mode": "elsewhere"},
            "lovelace/resources": {"items": []},
        }
        for kind, value in cases.items():
            with self.subTest(kind):
                self.setUp()
                position = ["get_config", "lovelace/info", "lovelace/resources"].index(kind) + 1
                self.fake.script.replies[kind] = Raw(
                    result_text(value).replace('"id": 1', f'"id": {position}')
                )
                self.ticks = [self.fake.script.replies.clear]

                lines = self.run_installer()

                self.assertEqual(lines, [no_answer("unexpected MalformedAnswer"), INSTALLED])
                self.assertEqual(len(self.own()), 1)


class RefusedTest(InstallerTestCase):
    def test_auth_invalid_ends_with_the_refused_line_and_no_retry(self) -> None:
        lines = self.run_installer(token="sentinel-wrong-token-2b9d")

        self.assertEqual(lines, [refused("refused auth_invalid")])
        self.assertEqual((self.slept, self.fake.commands()), ([], []))

    def test_a_command_error_ends_with_the_refused_line_and_no_retry(self) -> None:
        self.fake.script.replies["lovelace/resources/create"] = Fail("home_assistant_error")

        lines = self.run_installer()

        self.assertEqual(lines, [refused("command error home_assistant_error")])
        self.assertEqual((self.slept, self.model.resources), ([], []))


class SecretsTest(InstallerTestCase):
    def test_the_token_travels_only_in_the_auth_message(self) -> None:
        """Covers AE9."""
        lines = self.run_installer()
        self.model.resource_mode = "yaml"
        lines += self.run_installer()
        self.model.resource_mode = "storage"
        lines += self.run_installer(enabled=False)

        self.assertEqual(lines, [INSTALLED, YAML, REMOVED])
        auth = [text for text in self.fake.texts() if json.loads(text)["type"] == "auth"]
        self.assertEqual(
            [json.loads(text) for text in auth], [{"type": "auth", "access_token": TOKEN}] * 3
        )
        shown = [
            *lines,
            *(part for sent in self.notices.sent for part in sent),
            *(text for text in self.fake.texts() if text not in auth),
            *(head.decode() for head in self.fake.heads),
        ]
        self.assertGreater(len(shown), 10)
        for text in shown:
            self.assertNotIn(TOKEN, text)
            self.assertNotIn(TOKEN, unquote(text))


if __name__ == "__main__":
    unittest.main()
