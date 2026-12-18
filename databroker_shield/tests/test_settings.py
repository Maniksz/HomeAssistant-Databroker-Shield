"""Tests for the mailbox settings read from the Home Assistant options file."""

import json
import tempfile
import unittest
from pathlib import Path

from databroker_shield.settings import (
    AppOptions,
    MailboxSettings,
    NotifyEntity,
    Secret,
    SettingsError,
    SmtpSecurity,
    SmtpSettings,
    Upstream,
    load_app_options,
    load_options,
    parse_app_options,
    parse_options,
    parse_supervisor_token,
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

    def test_options_without_mailbox_keys_name_the_first_required_key(self) -> None:
        """Characterizes Slice 2: scan --options on a body without mailbox keys."""
        for body in ({}, {"mailbox_port": 993, "interval_hours": 24}):
            with self.subTest(body=body), self.assertRaises(SettingsError) as caught:
                parse_options(json.dumps(body).encode(), label="test.json")
            self.assertEqual(
                str(caught.exception), "options file test.json: mailbox_user is required"
            )

    def test_top_level_must_be_an_object(self) -> None:
        with self.assertRaises(SettingsError) as caught:
            parse_options(b"[1, 2]", label="test.json")

        self.assertEqual(str(caught.exception), "options file test.json must hold a JSON object")


APP_OPTIONS = {
    "interval_hours": 24,
    "upstream_repo": "gary23w/f-ck_data_brokers",
    "upstream_ref": "main",
    "mailbox_port": 993,
}


def _app(**changes) -> AppOptions:
    options = {**APP_OPTIONS, **changes}
    return parse_app_options(json.dumps(options).encode(), label="test.json")


def _app_without(key: str) -> AppOptions:
    options = {name: value for name, value in APP_OPTIONS.items() if name != key}
    return parse_app_options(json.dumps(options).encode(), label="test.json")


class AppOptionsLeakTest(SecretLeakTest):
    def test_only_a_password_names_the_missing_user_and_hides_the_password(self) -> None:
        with self.assertRaises(SettingsError) as caught:
            _app(mailbox_password=SENTINEL)

        self.assertEqual(str(caught.exception), "options file test.json: mailbox_user is required")
        self.assert_error_hides(caught.exception)

    def test_interval_and_upstream_errors_hide_the_password(self) -> None:
        for changes in (
            {"interval_hours": 0},
            {"upstream_repo": "x"},
            {"upstream_ref": ".."},
            {"mailbox_password": "qwtz plmk"},
        ):
            with self.subTest(changes=changes), self.assertRaises(SettingsError) as caught:
                _app(**(OPTIONS | changes))
            self.assert_error_hides(caught.exception)
            self.assert_error_hides(caught.exception, "qwtz plmk")

    def test_parsed_app_options_never_show_the_password(self) -> None:
        options = _app(**OPTIONS)

        self.assert_hides(f"{options} {options!r}")


class ParseAppOptionsTest(unittest.TestCase):
    def test_options_without_mailbox_keys_mean_no_mailbox(self) -> None:
        options = _app()

        self.assertEqual(
            options,
            AppOptions(
                interval_hours=24,
                upstream=Upstream(repo="gary23w/f-ck_data_brokers", ref="main"),
                mailbox=None,
                notify_entity=None,
                dashboard_card=True,
            ),
        )

    def test_empty_or_null_mailbox_keys_mean_no_mailbox(self) -> None:
        options = _app(mailbox_host="", mailbox_user=None, mailbox_password="", mailbox_address="")

        self.assertIsNone(options.mailbox)

    def test_all_mailbox_keys_give_the_same_settings_as_the_scan(self) -> None:
        options = _app(**OPTIONS, mailbox_address="shield@mail.example.org")

        expected = _parse(mailbox_address="shield@mail.example.org")
        mailbox = options.mailbox
        self.assertEqual(
            (mailbox.host, mailbox.port, mailbox.user, mailbox.address),
            (expected.host, expected.port, expected.user, expected.address),
        )
        self.assertEqual(mailbox.password.reveal(), SENTINEL)

    def test_any_one_mailbox_key_makes_the_mailbox_configured(self) -> None:
        for key in ("mailbox_host", "mailbox_user", "mailbox_password", "mailbox_address"):
            with self.subTest(key=key), self.assertRaises(SettingsError):
                _app(**{key: OPTIONS.get(key, "shield@mail.example.org")})

    def test_interval_must_be_a_whole_number_of_hours_up_to_a_week(self) -> None:
        for interval in (0, 169, -1, "24", True, 24.0):
            with self.subTest(interval=interval), self.assertRaises(SettingsError) as caught:
                _app(interval_hours=interval)
            self.assertEqual(
                str(caught.exception),
                "options file test.json: interval_hours must be a whole number from 1 to 168",
            )
        self.assertEqual(
            (_app(interval_hours=1).interval_hours, _app(interval_hours=168).interval_hours),
            (1, 168),
        )

    def test_upstream_repo_must_be_owner_and_name(self) -> None:
        for repo in ("x", "x/y/z", "https://github.com/x/y", "../x"):
            with self.subTest(repo=repo), self.assertRaises(SettingsError) as caught:
                _app(upstream_repo=repo)
            self.assertEqual(
                str(caught.exception),
                "options file test.json: upstream_repo must have the form owner/name",
            )

    def test_upstream_ref_must_be_safe_path_segments(self) -> None:
        for ref in ("..", "a b", "feature//x"):
            with self.subTest(ref=ref), self.assertRaises(SettingsError) as caught:
                _app(upstream_ref=ref)
            self.assertEqual(
                str(caught.exception),
                "options file test.json: upstream_ref may contain only letters, digits,"
                " '.', '_', '-' and '/'",
            )

    def test_given_upstream_is_kept(self) -> None:
        options = _app(upstream_repo="someone/fork", upstream_ref="release/v1.2")

        self.assertEqual(options.upstream, Upstream(repo="someone/fork", ref="release/v1.2"))

    def test_keys_the_schema_always_supplies_are_required(self) -> None:
        for key in ("interval_hours", "upstream_repo", "upstream_ref"):
            with self.subTest(key=key), self.assertRaises(SettingsError) as caught:
                _app_without(key)
            self.assertEqual(str(caught.exception), f"options file test.json: {key} is required")

    def test_top_level_must_be_a_json_object(self) -> None:
        for body, message in (
            (b"[1]", "options file test.json must hold a JSON object"),
            (b"{", "options file test.json is not valid JSON"),
        ):
            with self.subTest(body=body), self.assertRaises(SettingsError) as caught:
                parse_app_options(body, label="test.json")
            self.assertEqual(str(caught.exception), message)

    def test_app_options_file_is_read_by_path(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "options.json"
            path.write_text(json.dumps(APP_OPTIONS))
            self.assertEqual(load_app_options(path).interval_hours, 24)
            path.write_text(json.dumps(APP_OPTIONS | {"interval_hours": 0}))
            with self.assertRaises(SettingsError) as invalid:
                load_app_options(path)
            self.assertEqual(
                str(invalid.exception),
                f"options file {path}: interval_hours must be a whole number from 1 to 168",
            )
            with self.assertRaises(SettingsError) as caught:
                load_app_options(Path(folder) / "absent.json")

        self.assertEqual(
            str(caught.exception),
            f"cannot read options file {Path(folder) / 'absent.json'}: No such file or directory",
        )


NOTIFY_RULE = (
    "options file test.json: notify_entity must be empty or a notify entity with only"
    " lowercase letters, digits and _ after the dot"
)


class NotifyEntityTest(SecretLeakTest):
    def test_absent_empty_or_null_notify_entity_means_none(self) -> None:
        for changes in (
            {},
            {"notify_entity": ""},
            {"notify_entity": "  "},
            {"notify_entity": None},
        ):
            with self.subTest(changes=changes):
                self.assertIsNone(_app(**changes).notify_entity)

    def test_notify_entity_is_kept(self) -> None:
        for value, entity_id in (
            ("notify.pixel_7", "notify.pixel_7"),
            (" notify.pixel_7 ", "notify.pixel_7"),
            ("notify.a", "notify.a"),
            ("notify._", "notify._"),
            ("notify.0", "notify.0"),
            ("notify.z9", "notify.z9"),
        ):
            with self.subTest(value=value):
                self.assertEqual(
                    _app(notify_entity=value).notify_entity, NotifyEntity(entity_id=entity_id)
                )

    def test_malformed_notify_entity_names_the_key_and_hides_the_value(self) -> None:
        for value in (
            "notify.",
            "light.kitchen",
            "notify.Pixel",
            "notify.pixel 7",
            "xnotify.a",
            "notifyxa",
            "notify.a.b",
            "notify.a-b",
            "notify.ab\nxyz",
            "notify.pix\u00e9l",
            "notify.\uff41",
        ):
            with self.subTest(value=value), self.assertRaises(SettingsError) as caught:
                _app(notify_entity=value)
            self.assertEqual(str(caught.exception), NOTIFY_RULE)
            self.assert_error_hides(caught.exception, value)

    def test_notify_entity_must_be_text(self) -> None:
        with self.assertRaises(SettingsError) as caught:
            _app(notify_entity=42)

        self.assertEqual(
            str(caught.exception), "options file test.json: notify_entity must be text"
        )


class DashboardCardTest(unittest.TestCase):
    def test_absent_dashboard_card_means_on(self) -> None:
        self.assertIs(_app().dashboard_card, True)

    def test_dashboard_card_true_and_false_are_kept(self) -> None:
        for value in (True, False):
            with self.subTest(value=value):
                self.assertIs(_app(dashboard_card=value).dashboard_card, value)

    def test_anything_but_true_or_false_names_the_key_only(self) -> None:
        for value in ("yes", 1, None):
            with self.subTest(value=value), self.assertRaises(SettingsError) as caught:
                _app(dashboard_card=value)
            self.assertEqual(
                str(caught.exception),
                "options file test.json: dashboard_card must be true or false",
            )


SMTP_HOST = "smtp.test"
SMTP_DEFAULTS = {"smtp_port": 465, "daily_send_limit": 100}
"""What the app's ``config.yaml`` always supplies."""


class SmtpOptionsTest(SecretLeakTest):
    def test_without_smtp_host_there_are_no_smtp_settings(self) -> None:
        for host in ({}, {"smtp_host": ""}, {"smtp_host": None}):
            with self.subTest(host=host):
                self.assertIsNone(_app(**OPTIONS, **SMTP_DEFAULTS, **host).smtp)
        self.assertIsNone(_app().smtp)

    def test_smtp_host_with_the_mailbox_reuses_its_login_and_address(self) -> None:
        options = _app(**OPTIONS, **SMTP_DEFAULTS, smtp_host=SMTP_HOST)

        self.assertEqual(
            options.smtp,
            SmtpSettings(
                host=SMTP_HOST,
                port=465,
                security=SmtpSecurity.IMPLICIT_TLS,
                user=USER,
                password=options.mailbox.password,
                address=USER,
                daily_limit=100,
            ),
        )
        self.assertEqual(options.smtp.password.reveal(), SENTINEL)
        self.assert_hides(f"{options} {options!r} {options.smtp}")

    def test_the_sender_address_is_the_mailbox_address(self) -> None:
        options = _app(
            **(OPTIONS | {"mailbox_user": "worker"}), mailbox_address=USER, smtp_host=SMTP_HOST
        )

        self.assertEqual((options.smtp.user, options.smtp.address), ("worker", USER))

    def test_absent_port_and_limit_take_the_defaults(self) -> None:
        smtp = _app(**OPTIONS, smtp_host=SMTP_HOST).smtp

        self.assertEqual((smtp.port, smtp.security, smtp.daily_limit), (465, "implicit_tls", 100))

    def test_port_465_means_implicit_tls_and_every_other_port_starttls(self) -> None:
        for port, security in [
            (465, SmtpSecurity.IMPLICIT_TLS),
            (587, SmtpSecurity.STARTTLS),
            (25, SmtpSecurity.STARTTLS),
            (2525, SmtpSecurity.STARTTLS),
        ]:
            with self.subTest(port=port):
                smtp = _app(**OPTIONS, smtp_host=SMTP_HOST, smtp_port=port).smtp
                self.assertEqual((smtp.port, smtp.security), (port, security))

    def test_smtp_host_without_a_mailbox_names_the_key_not_the_value(self) -> None:
        with self.assertRaises(SettingsError) as caught:
            _app(**SMTP_DEFAULTS, smtp_host=SMTP_HOST)

        self.assertEqual(
            str(caught.exception),
            "options file test.json: smtp_host needs the mailbox settings to send from",
        )
        self.assert_error_hides(caught.exception, SMTP_HOST)

    def test_daily_send_limit_must_be_a_whole_number_from_1_to_450(self) -> None:
        for limit in (1, 450):
            with self.subTest(limit=limit):
                options = _app(**OPTIONS, smtp_host=SMTP_HOST, daily_send_limit=limit)
                self.assertEqual(options.smtp.daily_limit, limit)
        for limit in (0, 451, -1, "100", 1.5, True):
            with self.subTest(limit=limit), self.assertRaises(SettingsError) as caught:
                _app(**OPTIONS, smtp_host=SMTP_HOST, daily_send_limit=limit)
            self.assertEqual(
                str(caught.exception),
                "options file test.json: daily_send_limit must be a whole number from 1 to 450",
            )
            self.assert_error_hides(caught.exception)

    def test_malformed_smtp_host_and_port_name_the_key_and_hide_the_password(self) -> None:
        for changes, message in [
            ({"smtp_host": "smtp test"}, "smtp_host must be a host name without spaces"),
            ({"smtp_host": 465}, "smtp_host must be text"),
            ({"smtp_port": 0}, "smtp_port must be a whole number from 1 to 65535"),
            ({"smtp_port": "465"}, "smtp_port must be a whole number from 1 to 65535"),
        ]:
            with self.subTest(changes=changes), self.assertRaises(SettingsError) as caught:
                _app(**OPTIONS, **({"smtp_host": SMTP_HOST} | changes))
            self.assertEqual(str(caught.exception), f"options file test.json: {message}")
            self.assert_error_hides(caught.exception)


TOKEN_SENTINEL = "Sentinel-Token-c41e"


class SupervisorTokenTest(unittest.TestCase):
    def test_missing_or_empty_token_means_none(self) -> None:
        for value in (None, "", "   "):
            with self.subTest(value=value):
                self.assertIsNone(parse_supervisor_token(value))

    def test_token_becomes_a_secret(self) -> None:
        token = parse_supervisor_token(TOKEN_SENTINEL)

        self.assertIsInstance(token, Secret)
        self.assertEqual(token.reveal(), TOKEN_SENTINEL)
        self.assertNotIn(TOKEN_SENTINEL, f"{token} {token!r}")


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
