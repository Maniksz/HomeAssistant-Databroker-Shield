"""App options, mailbox and SMTP settings, read from the Home Assistant app options file.

The options file is parsed here, where it enters. The password becomes a
``Secret``, which never shows its value; only the login call reads it. No
error message shows a setting's value, and no error carries the file content
or a chained exception that does.
"""

import dataclasses
import json
import os
import re
from collections.abc import Mapping
from enum import StrEnum

from databroker_shield import fetch, people

DEFAULT_OPTIONS = "/data/options.json"
DEFAULT_PORT = 993
DEFAULT_SMTP_PORT = 465
"""The SMTP default, and the one port that speaks TLS from the first byte (RFC 8314)."""
DEFAULT_DAILY_SEND_LIMIT = 100
MAILBOX_KEYS = ("mailbox_host", "mailbox_user", "mailbox_password", "mailbox_address")
"""Setting any one of these configures the mailbox; ``mailbox_port`` alone does not."""

_NOT_JSON = object()
_NOTIFY_ENTITY = re.compile(r"notify\.[a-z0-9_]+")
# Worded without "notify." so the message can never contain a refused value.
_NOTIFY_RULE = (
    "must be empty or a notify entity with only lowercase letters, digits and _ after the dot"
)
_PASSWORD_RULE = (
    "may contain only printable ASCII characters without spaces;"
    " enter a Gmail app password without the spaces Google displays"
)


class SettingsError(ValueError):
    """A setting is missing or malformed; the message names the key, never its value."""


class Secret:
    """A password that never shows its value. Read it only with ``reveal``."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "Secret('<hidden>')"

    __str__ = __repr__


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class MailboxSettings:
    host: str
    port: int
    user: str
    password: Secret
    address: str
    """The mailbox address that evidence is stored under."""


class SmtpSecurity(StrEnum):
    """How the SMTP connection gets its TLS; plain SMTP is never used."""

    IMPLICIT_TLS = "implicit_tls"
    STARTTLS = "starttls"


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class SmtpSettings:
    """Sending from the work mailbox: its login, its address, and the SMTP server."""

    host: str
    port: int
    security: SmtpSecurity
    """Implicit TLS on port 465, STARTTLS on every other port."""
    user: str
    password: Secret
    address: str
    """The sender address: the mailbox address."""
    daily_limit: int
    """At most this many mails in any 24 hours, from 1 to 450."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Upstream:
    """Where the broker list comes from: a GitHub ``owner/name`` and a branch, tag or SHA."""

    repo: str
    ref: str


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class NotifyEntity:
    """The household's notify entity: ``notify.`` and an object ID of ``a-z``, ``0-9`` and ``_``."""

    entity_id: str


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class AppOptions:
    """Everything the unattended app reads from its options, once at start."""

    interval_hours: int
    upstream: Upstream
    mailbox: MailboxSettings | None
    """None when no mailbox key is set: the scan is then skipped."""
    notify_entity: NotifyEntity | None = None
    """None when the option is empty or absent: no notification is sent."""
    dashboard_card: bool = True
    """Whether the app keeps its card registered as a dashboard resource; on when absent."""
    smtp: SmtpSettings | None = None
    """None when ``smtp_host`` is empty or absent: nothing is sent."""


def load_options(path: str | os.PathLike) -> MailboxSettings:
    return parse_options(_read(path), label=str(path))


def load_app_options(path: str | os.PathLike) -> AppOptions:
    return parse_app_options(_read(path), label=str(path))


def parse_options(body: bytes, *, label: str) -> MailboxSettings:
    """Parse the mailbox settings of the options file body; unknown keys are ignored."""
    return _mailbox(_reader(body, label))


def parse_app_options(body: bytes, *, label: str) -> AppOptions:
    """Parse the whole options file body for the unattended app; unknown keys are ignored."""
    reader = _reader(body, label)
    mailbox = _mailbox(reader) if any(map(reader.is_set, MAILBOX_KEYS)) else None
    return AppOptions(
        interval_hours=reader.interval("interval_hours"),
        upstream=Upstream(repo=reader.repo("upstream_repo"), ref=reader.ref("upstream_ref")),
        mailbox=mailbox,
        notify_entity=reader.notify_entity("notify_entity"),
        dashboard_card=reader.switch("dashboard_card", default=True),
        smtp=_smtp(reader, mailbox) if reader.is_set("smtp_host") else None,
    )


def parse_supervisor_token(value: str | None) -> Secret | None:
    """The ``SUPERVISOR_TOKEN`` environment value; missing or blank means no token."""
    if value is None or not value.strip():
        return None
    return Secret(value)


def _read(path: str | os.PathLike) -> bytes:
    try:
        with open(path, "rb") as file:
            return file.read()
    except OSError as error:
        raise SettingsError(f"cannot read options file {path}: {error.strerror}") from None


def _reader(body: bytes, label: str) -> _Reader:
    options = _json_or_marker(body)
    # Raised outside the except clause: a decode error holds the whole file, password included.
    if options is _NOT_JSON:
        raise SettingsError(f"options file {label} is not valid JSON")
    if not isinstance(options, dict):
        raise SettingsError(f"options file {label} must hold a JSON object")
    return _Reader(options, label)


def _mailbox(reader: _Reader) -> MailboxSettings:
    user = reader.user("mailbox_user")
    return MailboxSettings(
        host=reader.host("mailbox_host"),
        port=reader.port("mailbox_port", default=DEFAULT_PORT),
        user=user,
        password=reader.password("mailbox_password"),
        address=reader.address("mailbox_address", user=user),
    )


def _smtp(reader: _Reader, mailbox: MailboxSettings | None) -> SmtpSettings:
    host = reader.host("smtp_host")
    if mailbox is None:
        raise reader.error("smtp_host", "needs the mailbox settings to send from")
    port = reader.port("smtp_port", default=DEFAULT_SMTP_PORT)
    limit = reader.whole_number("daily_send_limit", 1, 450)
    return SmtpSettings(
        host=host,
        port=port,
        security=SmtpSecurity.IMPLICIT_TLS if port == DEFAULT_SMTP_PORT else SmtpSecurity.STARTTLS,
        user=mailbox.user,
        password=mailbox.password,
        address=mailbox.address,
        daily_limit=DEFAULT_DAILY_SEND_LIMIT if limit is None else limit,
    )


def _json_or_marker(body: bytes) -> object:
    try:
        return json.loads(body)
    except ValueError:
        return _NOT_JSON


@dataclasses.dataclass(frozen=True, slots=True)
class _Reader:
    options: Mapping[str, object]
    label: str

    def error(self, key: str, rule: str) -> SettingsError:
        return SettingsError(f"options file {self.label}: {key} {rule}")

    def is_set(self, key: str) -> bool:
        return self.options.get(key) not in (None, "")

    def optional_text(self, key: str) -> str | None:
        value = self.options.get(key)
        if value is None:
            return None
        if not isinstance(value, str):
            raise self.error(key, "must be text")
        return value.strip() or None

    def text(self, key: str) -> str:
        value = self.optional_text(key)
        if value is None:
            raise self.error(key, "is required")
        return value

    def user(self, key: str) -> str:
        user = self.text(key)
        # imaplib sends the user name as ASCII and refuses CR, LF and NUL.
        if not _printable_ascii(user):
            raise self.error(key, "may contain only printable ASCII characters without spaces")
        return user

    def host(self, key: str) -> str:
        host = self.text(key)
        if not all(char.isprintable() and not char.isspace() for char in host):
            raise self.error(key, "must be a host name without spaces")
        return host

    def port(self, key: str, *, default: int) -> int:
        port = self.whole_number(key, 1, 65535)
        return default if port is None else port

    def interval(self, key: str) -> int:
        hours = self.whole_number(key, 1, 168)
        if hours is None:
            raise self.error(key, "is required")
        return hours

    def whole_number(self, key: str, low: int, high: int) -> int | None:
        value = self.options.get(key)
        if value is None:
            return None
        if type(value) is not int or not low <= value <= high:
            raise self.error(key, f"must be a whole number from {low} to {high}")
        return value

    def repo(self, key: str) -> str:
        repo = self.text(key)
        # fetch's own error shows the value; this one names only the key.
        if not fetch.is_valid_repo(repo):
            raise self.error(key, "must have the form owner/name")
        return repo

    def ref(self, key: str) -> str:
        ref = self.text(key)
        if not fetch.is_valid_ref(ref):
            raise self.error(key, "may contain only letters, digits, '.', '_', '-' and '/'")
        return ref

    def notify_entity(self, key: str) -> NotifyEntity | None:
        entity_id = self.optional_text(key)
        if entity_id is None:
            return None
        if _NOTIFY_ENTITY.fullmatch(entity_id) is None:
            raise self.error(key, _NOTIFY_RULE)
        return NotifyEntity(entity_id=entity_id)

    def switch(self, key: str, *, default: bool) -> bool:
        if key not in self.options:
            return default
        value = self.options[key]
        if type(value) is not bool:
            raise self.error(key, "must be true or false")
        return value

    def password(self, key: str) -> Secret:
        value = self.options.get(key)
        if value is None or value == "":
            raise self.error(key, "is required")
        if not isinstance(value, str):
            raise self.error(key, "must be text")
        # imaplib sends the password as ASCII; anything else would raise with its value.
        if not _printable_ascii(value):
            raise self.error(key, _PASSWORD_RULE)
        return Secret(value)

    def address(self, key: str, *, user: str) -> str:
        given = self.optional_text(key)
        email = _email_or_none(user if given is None else given)
        if email is not None:
            return email.address
        if given is None:
            raise self.error(key, "is required when mailbox_user is no email address")
        raise self.error(key, "must be an email address")


def _printable_ascii(text: str) -> bool:
    return all("!" <= char <= "~" for char in text)


def _email_or_none(text: str) -> people.Email | None:
    # people's messages show the address; the caller words its own.
    try:
        return people.parse_email(text)
    except people.InvalidValue:
        return None
