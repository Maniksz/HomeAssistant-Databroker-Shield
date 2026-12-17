"""Mailbox settings, read from the Home Assistant app options file.

The options file is parsed here, where it enters. The password becomes a
``Secret``, which never shows its value; only the login call reads it. No
error message shows a setting's value, and no error carries the file content
or a chained exception that does.
"""

import dataclasses
import json
import os
from collections.abc import Mapping

from databroker_shield import people

DEFAULT_OPTIONS = "/data/options.json"
DEFAULT_PORT = 993

_NOT_JSON = object()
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


def load_options(path: str | os.PathLike) -> MailboxSettings:
    try:
        with open(path, "rb") as file:
            body = file.read()
    except OSError as error:
        raise SettingsError(f"cannot read options file {path}: {error.strerror}") from None
    return parse_options(body, label=str(path))


def parse_options(body: bytes, *, label: str) -> MailboxSettings:
    """Parse the options file body; unknown keys are ignored."""
    options = _json_or_marker(body)
    # Raised outside the except clause: a decode error holds the whole file, password included.
    if options is _NOT_JSON:
        raise SettingsError(f"options file {label} is not valid JSON")
    if not isinstance(options, dict):
        raise SettingsError(f"options file {label} must hold a JSON object")
    reader = _Reader(options, label)
    user = reader.user("mailbox_user")
    return MailboxSettings(
        host=reader.host("mailbox_host"),
        port=reader.port("mailbox_port"),
        user=user,
        password=reader.password("mailbox_password"),
        address=reader.address("mailbox_address", user=user),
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

    def port(self, key: str) -> int:
        value = self.options.get(key)
        if value is None:
            return DEFAULT_PORT
        if type(value) is not int or not 1 <= value <= 65535:
            raise self.error(key, "must be a whole number from 1 to 65535")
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
