"""Tests for the dashboard card resource: the slug, the card module and reconcile.

Pure module: a hostname, an invented card source, a version and Core's resource
list in, closed values and actions out. Every expected value here is written
out by hand; the real card file is not used.
"""

import unittest
from urllib.parse import unquote

from databroker_shield.card_resource import (
    DATA_HEADER,
    MARKER,
    OWN_PREFIX,
    PLACEHOLDER,
    AppSlug,
    CardModule,
    Create,
    Delete,
    ResourceList,
    Update,
    build_module,
    parse_slug,
    reconcile,
)

OWN = "data:text/javascript;charset=utf-8,%2F%2A%20databroker-shield-card%20%2A%2F"
HEADER = "data:text/javascript;charset=utf-8,"
SOURCE = (
    "/* databroker-shield-card */\n"
    "// Grüße an die Karte\n"
    'const APP = { slug: null, version: "dev" };\n'
    "export const x = 1;\t# 100%\n"
)
SLUG = AppSlug("local_databroker_shield")


def module(version: str = "0.5.0") -> CardModule:
    return build_module(SOURCE, SLUG, version)


def own_url(text: str) -> str:
    """An own-looking URL that is not the desired one."""
    return OWN + "%0A" + text


class SlugTest(unittest.TestCase):
    def test_supervisor_hostnames_parse_to_the_slug_with_underscores(self) -> None:
        cases = {
            "local-databroker-shield": "local_databroker_shield",
            "a1b2c3d4-databroker-shield": "a1b2c3d4_databroker_shield",
        }
        for hostname, slug in cases.items():
            with self.subTest(hostname):
                self.assertEqual(parse_slug(hostname), AppSlug(slug))

    def test_other_hostnames_give_no_slug(self) -> None:
        for hostname in (
            "databroker-shield",
            "A1B2C3D4-databroker-shield",
            "a1b2c3d4-other",
            "a1b2c3d-databroker-shield",
            "a1b2c3d4e-databroker-shield",
            "a1b2c3g4-databroker-shield",
            "local-databroker-shield\n",
            "xlocal-databroker-shield",
            "local-databroker-shieldx",
            "",
        ):
            with self.subTest(hostname):
                self.assertIsNone(parse_slug(hostname))


class ModuleTest(unittest.TestCase):
    def test_the_placeholder_line_gets_the_json_slug_and_version(self) -> None:
        self.assertEqual(
            build_module(SOURCE, SLUG, "0.5.0").text,
            "/* databroker-shield-card */\n"
            "// Grüße an die Karte\n"
            'const APP = { slug: "local_databroker_shield", version: "0.5.0" };\n'
            "export const x = 1;\t# 100%\n",
        )

    def test_without_a_slug_the_app_constant_holds_null(self) -> None:
        text = build_module(SOURCE, None, 'v"1').text
        self.assertEqual(text.split("\n")[2], 'const APP = { slug: null, version: "v\\"1" };')

    def test_the_placeholder_may_be_the_last_line_without_a_newline(self) -> None:
        source = '/* databroker-shield-card */\nconst APP = { slug: null, version: "dev" };'
        self.assertEqual(
            build_module(source, SLUG, "1").text,
            '/* databroker-shield-card */\nconst APP = { slug: "local_databroker_shield",'
            ' version: "1" };',
        )

    def test_a_source_without_the_marker_first_is_refused(self) -> None:
        placeholder = 'const APP = { slug: null, version: "dev" };\n'
        for source in (
            placeholder,
            "\n/* databroker-shield-card */\n" + placeholder,
            "/* databroker-shield-card */ " + placeholder,
            "/* databroker-shield-card */" + placeholder,
        ):
            with (
                self.subTest(source),
                self.assertRaisesRegex(
                    ValueError, r"^the card source must start with its marker line$"
                ),
            ):
                build_module(source, SLUG, "1")

    def test_a_source_without_exactly_one_placeholder_line_is_refused(self) -> None:
        line = 'const APP = { slug: null, version: "dev" };'
        for body in (
            "",
            "  " + line,
            line + " // x",
            line.replace("null", "nul"),
            line + "\n" + line,
        ):
            with (
                self.subTest(body),
                self.assertRaisesRegex(
                    ValueError, r"^the card source must hold exactly one placeholder line$"
                ),
            ):
                build_module("/* databroker-shield-card */\n" + body + "\n", SLUG, "1")


class UrlTest(unittest.TestCase):
    def test_the_url_starts_with_the_own_prefix_and_decodes_to_the_module(self) -> None:
        built = module()
        self.assertTrue(built.url.startswith(OWN))
        self.assertEqual(unquote(built.url.removeprefix(HEADER), encoding="utf-8"), built.text)

    def test_only_unreserved_characters_stay_unescaped(self) -> None:
        payload = module().url.removeprefix(HEADER)
        self.assertRegex(payload, r"\A(?:[A-Za-z0-9._~-]|%[0-9A-F]{2})*\Z")
        for raw in ("\n", "\t", " ", "#", "/", '"'):
            with self.subTest(raw):
                self.assertNotIn(raw, payload)

    def test_an_umlaut_is_encoded_as_utf8(self) -> None:
        self.assertIn("Gr%C3%BC%C3%9Fe", module().url)

    def test_the_url_is_exact(self) -> None:
        source = '/* databroker-shield-card */\nconst APP = { slug: null, version: "dev" };'
        self.assertEqual(
            build_module(source, None, "1").url,
            OWN + "%0Aconst%20APP%20%3D%20%7B%20slug%3A%20null%2C%20version%3A%20%221%22%20%7D%3B",
        )


class ResourceListTest(unittest.TestCase):
    def test_own_entries_are_parsed_in_order(self) -> None:
        listed = ResourceList.parse(
            [
                {"id": "b2", "type": "module", "url": own_url("b")},
                {"id": "a1", "type": "js", "url": own_url("a")},
                {"id": "c3", "url": own_url("c")},
                {"id": "d4", "type": 7, "url": own_url("d")},
            ]
        )
        self.assertEqual(
            [(entry.resource_id, entry.res_type, entry.url) for entry in listed.own],
            [
                ("b2", "module", own_url("b")),
                ("a1", "js", own_url("a")),
                ("c3", None, own_url("c")),
                ("d4", None, own_url("d")),
            ],
        )

    def test_foreign_and_malformed_entries_are_never_own(self) -> None:
        listed = ResourceList.parse(
            [
                {"id": "l1", "type": "module", "url": "/local/other-card.js"},
                {"id": "h1", "type": "module", "url": "/hacsfiles/x/x.js"},
                {"id": "d1", "type": "module", "url": HEADER + "export%20const%20x%3D1%3B"},
                {"id": "d2", "type": "module", "url": "data:text/javascript," + OWN[35:]},
                {"type": "module", "url": OWN},
                {"id": 5, "type": "module", "url": OWN},
                {"id": None, "type": "module", "url": OWN},
                {"id": "u1", "type": "module"},
                {"id": "u2", "type": "module", "url": ["x"]},
                "not an entry",
                None,
            ]
        )
        self.assertEqual(listed.own, ())

    def test_a_url_holding_the_prefix_later_is_not_own(self) -> None:
        self.assertEqual(
            ResourceList.parse([{"id": "x", "type": "module", "url": "/local/a.js?" + OWN}]).own,
            (),
        )


def listed(*entries: tuple[str, str | None, str]) -> ResourceList:
    return ResourceList.parse(
        [
            {"id": resource_id, "url": url} | ({} if res_type is None else {"type": res_type})
            for resource_id, res_type, url in entries
        ]
    )


FOREIGN = (
    ("l1", "module", "/local/other-card.js"),
    ("h1", "module", "/hacsfiles/x/x.js"),
    ("d1", "module", HEADER + "export%20const%20x%3D1%3B"),
    ("m1", "module", None),
)


class ReconcileTest(unittest.TestCase):
    def test_no_own_resource_gives_one_create(self) -> None:
        desired = module()
        self.assertEqual(reconcile(listed(), desired), (Create(url=desired.url),))

    def test_a_current_own_resource_gives_nothing(self) -> None:
        desired = module()
        self.assertEqual(reconcile(listed(("a1", "module", desired.url)), desired), ())

    def test_an_older_url_is_updated_in_place(self) -> None:
        desired = module("0.5.0")
        older = module("0.4.0")
        self.assertEqual(
            reconcile(listed(("a1", "module", older.url)), desired),
            (Update(resource_id="a1", url=desired.url),),
        )

    def test_a_wrong_or_missing_type_is_updated(self) -> None:
        desired = module()
        for res_type in ("js", "css", None):
            with self.subTest(res_type):
                self.assertEqual(
                    reconcile(listed(("a1", res_type, desired.url)), desired),
                    (Update(resource_id="a1", url=desired.url),),
                )

    def test_a_second_own_resource_is_deleted(self) -> None:
        desired = module()
        old = own_url("old")
        cases = {
            "first current": ((desired.url, desired.url), (Delete(resource_id="b2"),)),
            "first old": (
                (old, desired.url),
                (Update(resource_id="a1", url=desired.url), Delete(resource_id="b2")),
            ),
        }
        for name, ((first, second), actions) in cases.items():
            with self.subTest(name):
                self.assertEqual(
                    reconcile(listed(("a1", "module", first), ("b2", "module", second)), desired),
                    actions,
                )

    def test_option_off_deletes_every_own_resource(self) -> None:
        self.assertEqual(
            reconcile(listed(("a1", "module", own_url("a")), ("b2", "js", own_url("b"))), None),
            (Delete(resource_id="a1"), Delete(resource_id="b2")),
        )

    def test_option_off_without_own_resources_gives_nothing(self) -> None:
        self.assertEqual(reconcile(listed(), None), ())

    def test_foreign_resources_never_appear_in_an_action(self) -> None:
        desired = module()
        foreign = ResourceList.parse(
            [{"id": i, "type": t, "url": u} for i, t, u in FOREIGN]
            + [{"type": "module", "url": OWN}, {"id": 9, "type": "module", "url": OWN}]
        )
        for wanted in (desired, None):
            with self.subTest(option_on=wanted is not None):
                actions = reconcile(foreign, wanted)
                self.assertEqual(actions, () if wanted is None else (Create(url=desired.url),))


class PayloadTest(unittest.TestCase):
    def test_each_action_gives_the_core_command_without_a_message_id(self) -> None:
        url = module().url
        cases = (
            (
                Create(url=url),
                {"type": "lovelace/resources/create", "res_type": "module", "url": url},
            ),
            (
                Update(resource_id="a1", url=url),
                {
                    "type": "lovelace/resources/update",
                    "resource_id": "a1",
                    "res_type": "module",
                    "url": url,
                },
            ),
            (Delete(resource_id="a1"), {"type": "lovelace/resources/delete", "resource_id": "a1"}),
        )
        for action, payload in cases:
            with self.subTest(action):
                self.assertEqual(action.payload(), payload)


class ShapeTest(unittest.TestCase):
    def test_the_contract_strings_are_fixed(self) -> None:
        self.assertEqual(MARKER, "/* databroker-shield-card */")
        self.assertEqual(PLACEHOLDER, 'const APP = { slug: null, version: "dev" };')
        self.assertEqual(DATA_HEADER, HEADER)
        self.assertEqual(OWN_PREFIX, OWN)


if __name__ == "__main__":
    unittest.main()
