"""Tests for the mailbox settings read from the Home Assistant options file."""

import json
import tempfile
import unittest
from pathlib import Path

from databroker_shield.settings import (
    MailboxSettings,
    Secret,
    SettingsError,
    load_options,
    parse_options,
)

# Invented values only: no real mailbox or password belongs in the repository.
SENTINEL = "Sentinel-Pw-7f3a!"
USER = "scan.worker@mail.example.org"
OPTIONS = {
    "mailbox_host": "imap.mail.example.org",
    "mailbox_user": USER,
    "mailbox_password": SENTINEL,
}
PASSWORD_RULE = (
    "options file test.json: mailbox_password may contain only printable ASCII characters"
    " without spaces; enter a Gmail app password without the spaces Google displays"
)


def _parse(**changes) -> MailboxSettings:
    options = {**OPTIONS, **changes}
    return parse_options(json.dumps(options).encode(), label="test.json")


def _without(key: str) -> MailboxSettings:
    options = {name: value for name, value in OPTIONS.items() if name != key}
    return parse_options(json.dumps(options).encode(), label="test.json")


def _chain(error: BaseException):
    """The error and every exception chained to it, shown or not."""
    seen = []
    while error is not None and error not in seen:
        seen.append(error)
        error = error.__cause__ or error.__context__
    return seen


class SecretLeakTest(unittest.TestCase):
    def assert_hides(self, text: str, secret: str = SENTINEL) -> None:
        for part in secret.split():
            self.assertNotIn(part, text)

    def assert_error_hides(self, error: BaseException, secret: str = SENTINEL) -> None:
        for chained in _chain(error):
            self.assert_hides(f"{chained} {chained!r} {chained.args!r}", secret)
            self.assert_hides(repr(vars(chained)) if hasattr(chained, "__dict__") else "", secret)

    def test_settings_and_secret_never_show_the_password(self) -> None:
        settings = _parse()

        for text in (repr(settings), str(settings), f"{settings}", f"{settings.password}"):
            with self.subTest(text=text):
                self.assert_hides(text)
        self.assert_hides(repr(settings.password) + str(settings.password))
        self.assertEqual(settings.password.reveal(), SENTINEL)

    def test_secret_shows_a_fixed_placeholder(self) -> None:
        self.assertEqual(repr(Secret(SENTINEL)), "Secret('<hidden>')")
        self.assertEqual(str(Secret(SENTINEL)), "Secret('<hidden>')")

    def test_secret_holds_no_attribute_dictionary(self) -> None:
        with self.assertRaises(TypeError):
            vars(Secret(SENTINEL))

    def test_rejected_password_names_the_rule_and_hides_the_value(self) -> None:
        for password in (
            "qwtz plmk",
            "pqäxz-vrwk",
            "lqnz\nbrxk",
            "tqbz\tvrjk",
            "qzxv wkpj hrtn bmlc",
        ):
            with self.subTest(password=password), self.assertRaises(SettingsError) as caught:
                _parse(mailbox_password=password)
            self.assertEqual(str(caught.exception), PASSWORD_RULE)
            self.assert_error_hides(caught.exception, password)

    def test_broken_json_names_the_file_and_shows_no_content(self) -> None:
        body = json.dumps(OPTIONS).encode()[:-1]

        with self.assertRaises(SettingsError) as caught:
            parse_options(body, label="/data/options.json")

        self.assertEqual(str(caught.exception), "options file /data/options.json is not valid JSON")
        self.assert_error_hides(caught.exception)

    def test_every_other_error_hides_the_password(self) -> None:
        for changes in (
            {"mailbox_port": "993"},
            {"mailbox_host": ""},
            {"mailbox_user": "no-address"},
            {"mailbox_address": "not an address"},
        ):
            with self.subTest(changes=changes), self.assertRaises(SettingsError) as caught:
                _parse(**changes)
            self.assert_error_hides(caught.exception)


class ParseOptionsTest(unittest.TestCase):
    def test_complete_options_with_defaults(self) -> None:
        settings = _parse()

        self.assertEqual(settings.host, "imap.mail.example.org")
        self.assertEqual(settings.port, 993)
        self.assertEqual(settings.user, USER)
        self.assertEqual(settings.address, USER)

    def test_given_port_and_address_win(self) -> None:
        settings = _parse(mailbox_port=143, mailbox_address=" Shield@Mail.Example.ORG ")

        self.assertEqual(settings.port, 143)
        self.assertEqual(settings.address, "shield@mail.example.org")

    def test_null_and_empty_optional_values_mean_absent(self) -> None:
        settings = _parse(mailbox_port=None, mailbox_address="")

        self.assertEqual((settings.port, settings.address), (993, USER))

    def test_user_that_is_no_address_needs_an_address(self) -> None:
        with self.assertRaises(SettingsError) as caught:
            _parse(mailbox_user="scanworker")

        self.assertEqual(
            str(caught.exception),
            "options file test.json: mailbox_address is required when mailbox_user"
            " is no email address",
        )
        self.assertEqual(_parse(mailbox_user="scanworker", mailbox_address=USER).user, "scanworker")

    def test_malformed_address_names_the_key_but_not_the_value(self) -> None:
        with self.assertRaises(SettingsError) as caught:
            _parse(mailbox_address="shield at example")

        self.assertEqual(
            str(caught.exception),
            "options file test.json: mailbox_address must be an email address",
        )

    def test_missing_required_keys_are_named(self) -> None:
        for key in ("mailbox_host", "mailbox_user", "mailbox_password"):
            with self.subTest(key=key), self.assertRaises(SettingsError) as caught:
                _without(key)
            self.assertEqual(str(caught.exception), f"options file test.json: {key} is required")

    def test_empty_or_null_required_value_counts_as_missing(self) -> None:
        for value in ("", "  ", None):
            with self.subTest(value=value), self.assertRaises(SettingsError) as caught:
                _parse(mailbox_host=value)
            self.assertEqual(
                str(caught.exception), "options file test.json: mailbox_host is required"
            )

    def test_empty_password_counts_as_missing(self) -> None:
        with self.assertRaises(SettingsError) as caught:
            _parse(mailbox_password="")

        self.assertEqual(
            str(caught.exception), "options file test.json: mailbox_password is required"
        )

    def test_text_values_must_be_text(self) -> None:
        for key in ("mailbox_host", "mailbox_user", "mailbox_password", "mailbox_address"):
            with self.subTest(key=key), self.assertRaises(SettingsError) as caught:
                _parse(**{key: 42})
            self.assertEqual(str(caught.exception), f"options file test.json: {key} must be text")

    def test_user_that_imap_cannot_send_is_rejected(self) -> None:
        for user in ("jürgen@mail.example.org", "scan worker", "a\nb@mail.example.org"):
            with self.subTest(user=user), self.assertRaises(SettingsError) as caught:
                _parse(mailbox_user=user, mailbox_address=USER)
            self.assertEqual(
                str(caught.exception),
                "options file test.json: mailbox_user may contain only printable ASCII"
                " characters without spaces",
            )

    def test_host_with_a_space_is_rejected(self) -> None:
        with self.assertRaises(SettingsError) as caught:
            _parse(mailbox_host="imap mail.example.org")

        self.assertEqual(
            str(caught.exception),
            "options file test.json: mailbox_host must be a host name without spaces",
        )

    def test_port_must_be_a_whole_number_in_range(self) -> None:
        for port in (0, 65536, 70000, "993", 993.0, True):
            with self.subTest(port=port), self.assertRaises(SettingsError) as caught:
                _parse(mailbox_port=port)
            self.assertEqual(
                str(caught.exception),
                "options file test.json: mailbox_port must be a whole number from 1 to 65535",
            )
        self.assertEqual((_parse(mailbox_port=1).port, _parse(mailbox_port=65535).port), (1, 65535))

    def test_printable_ascii_password_edges_are_accepted(self) -> None:
        password = "!~" + "".join(chr(code) for code in range(0x21, 0x7F))

        self.assertEqual(_parse(mailbox_password=password).password.reveal(), password)

    def test_unknown_keys_are_ignored(self) -> None:
        self.assertEqual(_parse(log_level="debug", other_app_option=[1, 2]).port, 993)

    def test_top_level_must_be_an_object(self) -> None:
        with self.assertRaises(SettingsError) as caught:
            parse_options(b"[1, 2]", label="test.json")

        self.assertEqual(str(caught.exception), "options file test.json must hold a JSON object")


class LoadOptionsTest(unittest.TestCase):
    def test_file_is_read_and_parsed(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "options.json"
            path.write_text(json.dumps(OPTIONS))

            self.assertEqual(load_options(path).host, "imap.mail.example.org")

    def test_missing_file_names_the_path(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "absent.json"

            with self.assertRaises(SettingsError) as caught:
                load_options(path)

        self.assertEqual(
            str(caught.exception), f"cannot read options file {path}: No such file or directory"
        )

    def test_file_that_is_not_utf8_is_not_valid_json(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "options.json"
            path.write_bytes(b'{"mailbox_host": "\xff"}')

            with self.assertRaises(SettingsError) as caught:
                load_options(path)

        self.assertEqual(str(caught.exception), f"options file {path} is not valid JSON")

    def test_error_names_the_path_given(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "options.json"
            path.write_text("{")

            with self.assertRaises(SettingsError) as caught:
                load_options(path)

        self.assertEqual(str(caught.exception), f"options file {path} is not valid JSON")


if __name__ == "__main__":
    unittest.main()
