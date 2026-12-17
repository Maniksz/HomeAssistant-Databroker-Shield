"""Contract test for the Home Assistant app packaging.

The files are read as text, because the standard library has no YAML
parser. The checks pin what the requirements depend on, so a stray port,
Ingress stream or API key, or a changed Ingress setting, fails here rather
than in a review.
"""

import json
import re
import tomllib
import unittest
from pathlib import Path

from databroker_shield import cli, fetch
from databroker_shield.settings import AppOptions, Upstream, parse_app_options


def _app_folder() -> Path:
    """The folder holding config.yaml, found upward from here (mutmut runs a copy of tests)."""
    return next(
        folder for folder in Path(__file__).resolve().parents if (folder / "config.yaml").is_file()
    )


APP = _app_folder()
FORBIDDEN_KEYS = (
    "ports",
    "host_network",
    "ingress_stream",
    "homeassistant_api",
    "hassio_api",
    "auth_api",
    "docker_api",
    "full_access",
    "privileged",
    "map",
    "image",
)
INGRESS_KEYS = {
    "ingress": "true",
    "ingress_port": "8099",
    "panel_admin": "false",
    "homeassistant": '"2026.12.0"',
}
OPTION_KEYS = {
    "interval_hours",
    "upstream_repo",
    "upstream_ref",
    "mailbox_host",
    "mailbox_port",
    "mailbox_user",
    "mailbox_password",
    "mailbox_address",
}


def _read(name: str, folder: Path = APP) -> str:
    return (folder / name).read_text(encoding="utf-8")


def _section(text: str, name: str) -> dict[str, str]:
    """The ``key: value`` lines indented under a top-level ``name:`` line."""
    match = re.search(rf"^{name}:\n((?:[ ]+.*\n)+)", text, re.MULTILINE)
    if match is None:
        return {}
    pairs = (line.strip().split(":", 1) for line in match.group(1).splitlines())
    return {key: value.strip() for key, value in pairs}


def _scalar(text: str, key: str) -> str | None:
    match = re.search(rf"^{key}: *(.*)$", text, re.MULTILINE)
    return None if match is None else match.group(1).strip()


class ConfigTest(unittest.TestCase):
    def setUp(self) -> None:
        self.config = _read("config.yaml")

    def test_version_equals_the_python_project_version(self) -> None:
        project = tomllib.loads(_read("pyproject.toml"))["project"]

        self.assertEqual(_scalar(self.config, "version"), f'"{project["version"]}"')
        self.assertEqual(project["version"], "0.2.0")

    def test_slug_architecture_and_init(self) -> None:
        self.assertEqual(_scalar(self.config, "slug"), "databroker_shield")
        self.assertEqual(
            re.findall(r"^arch:\n((?:  - .*\n)+)", self.config, re.MULTILINE), ["  - amd64\n"]
        )
        self.assertEqual(_scalar(self.config, "init"), "false")

    def test_ingress_opens_the_panel_port_for_every_user(self) -> None:
        for key, value in INGRESS_KEYS.items():
            with self.subTest(key=key):
                self.assertEqual(_scalar(self.config, key), value)
        self.assertEqual(int(INGRESS_KEYS["ingress_port"]), cli.PANEL_ADDRESS[1])
        self.assertRegex(_scalar(self.config, "panel_icon") or "", r"^mdi:[a-z-]+$")

    def test_panel_listens_where_the_supervisor_connects_and_answers_only_its_proxy(self) -> None:
        """The Supervisor contract: Ingress proxies from 172.30.32.2 to the app's port 8099."""
        self.assertEqual(cli.PANEL_ADDRESS, ("0.0.0.0", 8099))
        self.assertEqual(cli.INGRESS_PEER, "172.30.32.2")

    def test_no_port_ingress_stream_host_network_api_or_image_key(self) -> None:
        for key in FORBIDDEN_KEYS:
            with self.subTest(key=key):
                self.assertIsNone(re.search(rf"^\s*{key}:", self.config, re.MULTILINE))

    def test_schema_covers_exactly_the_options_the_app_reads(self) -> None:
        schema = _section(self.config, "schema")

        self.assertEqual(set(schema), OPTION_KEYS)
        self.assertEqual(schema["mailbox_password"], "password?")
        self.assertEqual(schema["interval_hours"], "int(1,168)")
        for key in ("mailbox_host", "mailbox_user", "mailbox_address"):
            with self.subTest(key=key):
                self.assertTrue(schema[key].endswith("?"))

    def test_default_options_parse_to_the_upstream_project_without_a_mailbox(self) -> None:
        defaults = {
            key: json.loads(value) if value.isdigit() else value
            for key, value in _section(self.config, "options").items()
        }

        self.assertLessEqual(set(defaults), OPTION_KEYS)
        self.assertEqual(
            parse_app_options(json.dumps(defaults).encode(), label="config.yaml"),
            AppOptions(
                interval_hours=24,
                upstream=Upstream(repo=fetch.DEFAULT_REPO, ref=fetch.DEFAULT_REF),
                mailbox=None,
            ),
        )


class DockerfileTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dockerfile = _read("Dockerfile")

    def test_base_image_is_pinned_and_built_upon(self) -> None:
        self.assertRegex(
            self.dockerfile,
            r"(?m)^ARG BUILD_FROM=ghcr\.io/home-assistant/base-python:"
            r"3\.14-alpine3\.24-\d{4}\.\d{1,2}\.\d+$",
        )
        self.assertRegex(self.dockerfile, r"(?m)^FROM \$\{BUILD_FROM\}$")

    def test_the_copied_source_tree_holds_the_panel_style_sheet(self) -> None:
        (source,) = re.findall(
            r"(?m)^COPY (\S+) /opt/databroker_shield/databroker_shield$", self.dockerfile
        )

        self.assertEqual(source, "src/databroker_shield")
        self.assertTrue((APP / source / "style.css").is_file())

    def test_nothing_is_installed_and_the_entrypoint_is_the_base_image(self) -> None:
        for word in ("pip", "apk add", "ENTRYPOINT", "bashio", "SSL_CERT_"):
            with self.subTest(word=word):
                self.assertNotIn(word, self.dockerfile)

    def test_command_runs_serve_through_with_contenv_without_option_values(self) -> None:
        (command,) = re.findall(r"(?m)^CMD (\[.*\])$", self.dockerfile)
        args = json.loads(command)

        self.assertEqual(args[0], "/usr/bin/with-contenv")
        self.assertRegex(args[1], r"^/usr/local/bin/python3")
        self.assertEqual(args[2:4], ["-m", "databroker_shield"])
        self.assertEqual(args[4], "--db")
        self.assertTrue(args[5].startswith("/data/"))
        self.assertEqual(args[6:], ["serve", "--options", "/data/options.json"])


class AppArmorTest(unittest.TestCase):
    def setUp(self) -> None:
        self.profile = _read("apparmor.txt")

    def test_one_parent_profile_named_after_the_slug_and_one_child(self) -> None:
        top = re.findall(r"(?m)^profile (\S+)", self.profile)
        children = re.findall(r"(?m)^[ \t]+profile (\S+)", self.profile)

        self.assertEqual(top, ["databroker_shield"])
        self.assertEqual(len(children), 1)
        transition = rf"(?m)^[ \t]+/usr/local/bin/python3\S* cx -> {children[0]},$"
        self.assertRegex(self.profile, transition)

    def test_child_confines_files_and_network(self) -> None:
        child = self.profile[re.search(r"(?m)^[ \t]+profile ", self.profile).start() :]

        self.assertIsNone(re.search(r"(?m)^[ \t]*file,$", child))
        self.assertIsNone(re.search(r"(?m)^[ \t]*network,$", child))
        self.assertRegex(child, r"(?m)^[ \t]*/data/\{,\*\*\} rwk,$")


class DockerignoreTest(unittest.TestCase):
    def test_only_the_dockerfile_and_the_source_enter_the_build(self) -> None:
        lines = [
            line.strip()
            for line in _read(".dockerignore").splitlines()
            if line.strip() and not line.startswith("#")
        ]

        self.assertEqual(lines[0], "*")
        reincluded = {line[1:].rstrip("/") for line in lines if line.startswith("!")}
        self.assertEqual(reincluded, {"Dockerfile", "src"})
        self.assertIn("**/__pycache__", lines)


class RepositoryTest(unittest.TestCase):
    def test_repository_has_a_name_and_no_address(self) -> None:
        text = _read("repository.yaml", APP.parent)

        self.assertTrue(_scalar(text, "name"))
        self.assertNotIn("@", text)


if __name__ == "__main__":
    unittest.main()
