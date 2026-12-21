"""Contract test for the Home Assistant app packaging.

The files are read as text, because the standard library has no YAML
parser. The checks pin what the requirements depend on, so a stray port,
Ingress stream or API key, a changed Ingress setting, or mail sent from any
module but the SMTP transport, fails here rather than in a review.
"""

import ast
import json
import re
import tomllib
import unittest
from pathlib import Path

from databroker_shield import __version__, cli, fetch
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
    "notify_entity",
    "dashboard_card",
    "smtp_host",
    "smtp_port",
    "daily_send_limit",
}
MAIL_SENDING_ALLOWED = {
    "smtp_client.py": ["imports smtplib"],
    "settings.py": ["port 465"],
}
"""Per module, the only findings allowed: the transport's import and the SMTP default port."""
MAIL_SUBMISSION_PORTS = frozenset({25, 465, 587})
PORT_WORD = re.compile(r"(?<![a-z])port(?![a-z])")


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


def _is_mail_port(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Constant)
        and type(node.value) is int
        and node.value in MAIL_SUBMISSION_PORTS
    )


def _port_candidates(node: ast.AST) -> list[ast.AST]:
    """Values that name a port: call arguments (also inside tuples) and values bound to *port*."""
    if isinstance(node, ast.Call):
        values = [*node.args, *(keyword.value for keyword in node.keywords)]
        return [
            item
            for value in values
            for item in (value.elts if isinstance(value, ast.Tuple | ast.List) else [value])
        ]
    if isinstance(node, ast.Assign | ast.AnnAssign):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        named = any(PORT_WORD.search(ast.unparse(target).lower()) for target in targets)
        return [node.value] if named and node.value is not None else []
    if isinstance(node, ast.arguments):
        positional = [*node.posonlyargs, *node.args]
        params = [*positional, *node.kwonlyargs]
        defaults = [
            *[None] * (len(positional) - len(node.defaults)),
            *node.defaults,
            *node.kw_defaults,
        ]
        return [
            default
            for param, default in zip(params, defaults, strict=True)
            if default is not None and PORT_WORD.search(param.arg.lower())
        ]
    return []


def mail_sending_findings(source: str) -> list[str]:
    """Imports of smtplib and mail submission ports passed to a call or bound to a port name."""
    findings = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            modules = [node.module or ""]
        else:
            modules = []
        findings += [
            f"line {node.lineno}: imports {name}"
            for name in modules
            if name.split(".")[0] == "smtplib"
        ]
        if isinstance(node, ast.Constant) and node.value == "smtplib":
            findings.append(f"line {node.lineno}: names smtplib")
        findings += [
            f"line {value.lineno}: port {value.value}"
            for value in _port_candidates(node)
            if _is_mail_port(value)
        ]
    return findings


class ConfigTest(unittest.TestCase):
    def setUp(self) -> None:
        self.config = _read("config.yaml")

    def test_version_equals_the_python_project_version(self) -> None:
        project = tomllib.loads(_read("pyproject.toml"))["project"]

        self.assertEqual(_scalar(self.config, "version"), f'"{project["version"]}"')
        self.assertEqual(project["version"], "0.8.0")

    def test_package_version_equals_the_project_and_app_version(self) -> None:
        project = tomllib.loads(_read("pyproject.toml"))["project"]

        self.assertEqual(__version__, project["version"])
        self.assertEqual(_scalar(self.config, "version"), f'"{__version__}"')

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

    def test_core_api_is_granted_for_the_sensors_and_notifications(self) -> None:
        self.assertEqual(_scalar(self.config, "homeassistant_api"), "true")

    def test_no_port_ingress_stream_host_network_api_or_image_key(self) -> None:
        for key in FORBIDDEN_KEYS:
            with self.subTest(key=key):
                self.assertIsNone(re.search(rf"^\s*{key}:", self.config, re.MULTILINE))

    def test_schema_covers_exactly_the_options_the_app_reads(self) -> None:
        schema = _section(self.config, "schema")

        self.assertEqual(set(schema), OPTION_KEYS)
        self.assertEqual(schema["mailbox_password"], "password?")
        self.assertEqual(schema["interval_hours"], "int(1,168)")
        self.assertEqual(schema["notify_entity"], "str?")
        self.assertEqual(schema["dashboard_card"], "bool")
        self.assertEqual(schema["smtp_host"], "str?")
        self.assertEqual(schema["smtp_port"], "port")
        self.assertEqual(schema["daily_send_limit"], "int(1,450)")
        for key in ("mailbox_host", "mailbox_user", "mailbox_address"):
            with self.subTest(key=key):
                self.assertTrue(schema[key].endswith("?"))

    def test_default_options_parse_to_the_upstream_project_without_a_mailbox(self) -> None:
        defaults = {
            key: json.loads(value) if value.isdigit() or value in ("true", "false") else value
            for key, value in _section(self.config, "options").items()
        }

        self.assertLessEqual(set(defaults), OPTION_KEYS)
        self.assertEqual(
            parse_app_options(json.dumps(defaults).encode(), label="config.yaml"),
            AppOptions(
                interval_hours=24,
                upstream=Upstream(repo=fetch.DEFAULT_REPO, ref=fetch.DEFAULT_REF),
                mailbox=None,
                dashboard_card=True,
            ),
        )
        self.assertEqual(defaults["dashboard_card"], True)

    def test_sending_options_default_to_port_465_and_100_mails_without_a_host(self) -> None:
        defaults = _section(self.config, "options")

        self.assertEqual(defaults["smtp_port"], "465")
        self.assertEqual(defaults["daily_send_limit"], "100")
        self.assertEqual(defaults["dashboard_card"], "true")
        self.assertNotIn("smtp_host", defaults)


class TranslationsTest(unittest.TestCase):
    def test_both_languages_name_and_describe_every_option(self) -> None:
        for language in ("de", "en"):
            text = _read(f"translations/{language}.yaml")
            described = re.findall(
                r"(?m)^  ([a-z_]+):\n    name: \S.*\n    description: \S.*$", text
            )
            with self.subTest(language=language):
                self.assertEqual(set(described), OPTION_KEYS)
                self.assertEqual(len(described), len(OPTION_KEYS))


class MailSendingTest(unittest.TestCase):
    """Only the SMTP transport submits mail, and only the settings name its port (KTD5)."""

    def modules(self) -> list[Path]:
        modules = sorted((APP / "src" / "databroker_shield").rglob("*.py"))
        self.assertGreater(len(modules), 20)
        return modules

    def test_only_the_transport_imports_smtplib_and_only_settings_name_port_465(self) -> None:
        for module in self.modules():
            findings = mail_sending_findings(module.read_text(encoding="utf-8"))
            with self.subTest(module=module.name):
                self.assertEqual(
                    [finding.split(": ", 1)[1] for finding in findings],
                    MAIL_SENDING_ALLOWED.get(module.name, []),
                )

    def test_port_465_is_the_smtp_default_of_the_settings(self) -> None:
        source = (APP / "src" / "databroker_shield" / "settings.py").read_text(encoding="utf-8")
        (finding,) = mail_sending_findings(source)
        line = int(finding.removeprefix("line ").split(":")[0])

        self.assertEqual(source.splitlines()[line - 1], "DEFAULT_SMTP_PORT = 465")

    def test_no_source_module_sets_the_smtp_debug_level(self) -> None:
        """smtplib's debug output prints the AUTH line, password included."""
        for module in self.modules():
            with self.subTest(module=module.name):
                self.assertNotIn("debuglevel", module.read_text(encoding="utf-8"))

    def test_the_scan_finds_smtplib_imports(self) -> None:
        sources = {
            "import smtplib": ["line 1: imports smtplib"],
            "import os, smtplib as mail": ["line 1: imports smtplib"],
            "from smtplib import SMTP_SSL": ["line 1: imports smtplib"],
            "import importlib\nimportlib.import_module('smtplib')": ["line 2: names smtplib"],
        }
        for source, expected in sources.items():
            with self.subTest(source=source):
                self.assertEqual(mail_sending_findings(source), expected)

    def test_the_scan_finds_mail_submission_ports_used_as_ports(self) -> None:
        sources = {
            'socket.create_connection(("mail.example.org", 587))': ["line 1: port 587"],
            'connect("mail.example.org", port=465)': ["line 1: port 465"],
            'Client("mail.example.org", 25)': ["line 1: port 25"],
            "SUBMISSION_PORT = 587": ["line 1: port 587"],
            "mail_port: int = 25": ["line 1: port 25"],
            "def open_mail(host, port=465): pass": ["line 1: port 465"],
            "def open_mail(host, *, port=587): pass": ["line 1: port 587"],
            "def open_mail(host, port=465, *, timeout=None): pass": ["line 1: port 465"],
        }
        for source, expected in sources.items():
            with self.subTest(source=source):
                self.assertEqual(mail_sending_findings(source), expected)

    def test_the_scan_ignores_the_same_numbers_when_they_are_no_port(self) -> None:
        sources = (
            "limit = 25",
            "def page(size=465): pass",
            "report_limit = 25",
            "def deliver(transport=587): pass",
            'connect("mail.example.org", 993)',
            "text = 'smtplib is not used'",
            "import imaplib",
        )
        for source in sources:
            with self.subTest(source=source):
                self.assertEqual(mail_sending_findings(source), [])


class NoRealMailHostTest(unittest.TestCase):
    """Every mail host a test or the smoke run names is a local fake or a reserved name.

    A host counts as a mail host when it is the value of ``mailbox_host`` or
    ``smtp_host``, a ``host=`` keyword, or a dotted name of three or more labels
    starting with smtp, imap or pop (``smtp.port`` is an attribute, not a host).
    """

    def test_tests_and_scripts_name_no_real_mail_host(self) -> None:
        found = {
            f"{path.relative_to(APP)}: {host}"
            for folder in ("tests", "scripts")
            for path in sorted((APP / folder).rglob("*"))
            # This file plants real names on purpose, to prove the check finds them.
            if path.suffix in {".py", ".sh", ".mjs"} and path != Path(__file__).resolve()
            for host in _real_mail_hosts(path.read_text(encoding="utf-8"))
        }
        self.assertEqual(found, set())

    def test_the_check_finds_a_real_host_in_every_form(self) -> None:
        text = (
            '"mailbox_host": "imap.gmail.com",\n'
            "smtp_host='smtp.mail.yahoo.com'\n"
            'Mailbox(host="mx.provider.net", port=993)\n'
            "connect to pop3.provider.de now\n"
        )
        self.assertEqual(
            _real_mail_hosts(text),
            {"imap.gmail.com", "smtp.mail.yahoo.com", "mx.provider.net", "pop3.provider.de"},
        )

    def test_the_check_lets_local_fakes_and_reserved_names_pass(self) -> None:
        text = (
            '"smtp_host": "smtp.test", "mailbox_host": "imap.test"\n'
            'host="127.0.0.1" host="localhost" host="imap.mail.example.org"\n'
            'host="<b>imap</b>.example.org" smtp_host="smtp test" host=""\n'
        )
        self.assertEqual(_real_mail_hosts(text), set())


_HOST_VALUE = re.compile(
    r"""(?:\bmailbox_host\b|\bsmtp_host\b|\bhost\b)["']?\s*[=:]\s*["']([^"'\n]*)["']"""
)
_MAIL_NAME = re.compile(
    r"(?<![\w.])(?:smtp|imap|pop3?)(?:\.[a-z0-9-]+)+\.[a-z]{2,}\b(?!\()", re.IGNORECASE
)
_HOST_NAME = re.compile(r"[A-Za-z0-9.-]+")
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "supervisor"})
_RESERVED_SUFFIXES = (".test", ".example", ".invalid", ".localhost")
_RESERVED_DOMAINS = ("example.org", "example.com", "example.net")


def _real_mail_hosts(text: str) -> set[str]:
    """Host names in ``text`` that could reach a real mail server."""
    names = {match.group(1) for match in _HOST_VALUE.finditer(text)}
    names |= {match.group(0) for match in _MAIL_NAME.finditer(text)}
    return {name for name in names if _HOST_NAME.fullmatch(name) and not _is_fake(name.lower())}


def _is_fake(name: str) -> bool:
    return (
        name in _LOCAL_HOSTS
        or name.endswith(_RESERVED_SUFFIXES)
        or any(name == domain or name.endswith("." + domain) for domain in _RESERVED_DOMAINS)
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
