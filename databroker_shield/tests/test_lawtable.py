"""Tests for reading upstream's law table without executing it."""

import unittest
from pathlib import Path

from databroker_shield.lawtable import MAX_LAWS_BYTES, parse_laws
from databroker_shield.upstream import Law, ParseError, Place, RecordKind

FIXTURES = Path(__file__).parent / "fixtures" / "upstream"

_DATE_LOGIC = b"""
def applicable(law):
    if law == 'ley_7593' and clock.day(clock.now() - 3 * 3600) < '2027-11-27':
        return 'policy'
    return law


def request_text(law):
    return LAW_TEXT[applicable(law)]
"""


def _read(folder: str) -> bytes:
    return (FIXTURES / folder / "laws.py").read_bytes()


def _count(table, kind: RecordKind) -> int:
    return sum(1 for record_kind, _ in table.records if record_kind is kind)


def _body(
    *,
    places: str = "{'atlantis': ('Atlantis', 'atl_dpa')}",
    law_name: str | None = "{'atl_dpa': 'Atlantis Data Act request'}",
    law_text: str = "{'atl_dpa': 'Under the Atlantis Data Act, delete my data.'}",
    regulator: str = "{'atl_dpa': ('the Atlantis Data Office', 'File online.')}",
    deadline_days: str = "{'atl_dpa': 30}",
    us_places: str | None = "()",
    extra: str = "",
) -> bytes:
    lines = [
        f"PLACES = {places}",
        f"LAW_TEXT = {law_text}",
        f"REGULATOR = {regulator}",
        f"DEADLINE_DAYS = {deadline_days}",
    ]
    if law_name is not None:
        lines.append(f"LAW_NAME = {law_name}")
    if us_places is not None:
        lines.append(f"US_PLACES = {us_places}")
    return "\n".join([*lines, extra]).encode()


class RealFixtureTest(unittest.TestCase):
    def test_new_fixture_yields_every_place_and_law(self) -> None:
        table = parse_laws(_read("new"))

        self.assertEqual(_count(table, RecordKind.PLACE), 69)
        self.assertEqual(_count(table, RecordKind.LAW), 63)
        self.assertEqual(
            table.records[(RecordKind.PLACE, "california")],
            Place(label="California", law="ccpa", first_buildout=True),
        )
        self.assertIn((RecordKind.PLACE, "philippines"), table.records)

    def test_old_fixture_lacks_philippines(self) -> None:
        table = parse_laws(_read("old"))

        self.assertEqual(_count(table, RecordKind.PLACE), 68)
        self.assertNotIn((RecordKind.PLACE, "philippines"), table.records)

    def test_neither_fixture_warns_about_date_logic(self) -> None:
        for folder in ("old", "new"):
            with self.subTest(folder=folder):
                self.assertEqual(parse_laws(_read(folder)).warnings, ())

    def test_law_record_carries_all_four_tables(self) -> None:
        law = parse_laws(_read("new")).records[(RecordKind.LAW, "ley_7593")]

        self.assertEqual(
            law.regulator_name, "Paraguay's Agencia Nacional de Protección de Datos Personales"
        )
        self.assertEqual(law.deadline_days, 30)
        self.assertTrue(law.name)
        self.assertTrue(law.text)
        self.assertTrue(law.regulator_route.startswith("Article 51 gives you"))

    def test_blank_regulator_name_means_absent(self) -> None:
        law = parse_laws(_read("new")).records[(RecordKind.LAW, "policy")]

        self.assertIsNone(law.regulator_name)

    def test_both_fixtures_are_below_the_size_cap(self) -> None:
        for folder in ("old", "new"):
            with self.subTest(folder=folder):
                self.assertLess(len(_read(folder)), MAX_LAWS_BYTES)


class SmallBodyTest(unittest.TestCase):
    def test_minimal_body_yields_one_place_and_one_law(self) -> None:
        table = parse_laws(_body(extra=_DATE_LOGIC.decode()))

        self.assertEqual(
            dict(table.records),
            {
                (RecordKind.PLACE, "atlantis"): Place(
                    label="Atlantis", law="atl_dpa", first_buildout=False
                ),
                (RecordKind.LAW, "atl_dpa"): Law(
                    name="Atlantis Data Act request",
                    text="Under the Atlantis Data Act, delete my data.",
                    regulator_name="the Atlantis Data Office",
                    regulator_route="File online.",
                    deadline_days=30,
                ),
            },
        )

    def test_whitespace_regulator_name_means_absent(self) -> None:
        regulator = "{'atl_dpa': ('  ', 'No route configured.')}"
        law = parse_laws(_body(regulator=regulator)).records[(RecordKind.LAW, "atl_dpa")]

        self.assertIsNone(law.regulator_name)

    def test_record_fields_are_plain_values(self) -> None:
        table = parse_laws(_body())

        self.assertEqual(
            table.records[(RecordKind.PLACE, "atlantis")].fields(),
            {"label": "Atlantis", "law": "atl_dpa", "first_buildout": False},
        )

    def test_extra_top_level_names_are_ignored(self) -> None:
        table = parse_laws(_body(extra="NOTICE_DAYS = 7\nSTATE_TIPS = {'atlantis': 'x'}\n"))

        self.assertEqual(_count(table, RecordKind.PLACE), 1)

    def test_module_body_is_never_executed(self) -> None:
        body = _body(extra="raise RuntimeError('executed')\nfrom . import clock\n1 / 0\n")

        self.assertEqual(_count(parse_laws(body), RecordKind.LAW), 1)

    def test_deadline_of_one_day_is_accepted(self) -> None:
        law = parse_laws(_body(deadline_days="{'atl_dpa': 1}")).records[(RecordKind.LAW, "atl_dpa")]

        self.assertEqual(law.deadline_days, 1)


_THREE_PLACES = (
    "{'atlantis': ('Atlantis', 'atl_dpa'), 'eu': ('Europe', 'atl_dpa'),"
    " 'us_a': ('US state A', 'atl_dpa')}"
)


def _first_buildout(table) -> dict[str, bool]:
    return {
        key: record.first_buildout
        for (kind, key), record in table.records.items()
        if kind is RecordKind.PLACE
    }


class FirstBuildoutTest(unittest.TestCase):
    """Covers R9: eu and every code in upstream's US_PLACES are the first build-out."""

    def test_fixture_marks_eu_and_the_us_places(self) -> None:
        for folder in ("old", "new"):
            with self.subTest(folder=folder):
                marked = _first_buildout(parse_laws(_read(folder)))
                self.assertEqual(
                    {code: marked[code] for code in ("eu", "california", "us_other", "uk")},
                    {"eu": True, "california": True, "us_other": True, "uk": False},
                )
                self.assertEqual(sum(marked.values()), 21)

    def test_us_places_tuple_marks_its_codes_and_eu(self) -> None:
        table = parse_laws(_body(places=_THREE_PLACES, us_places="('us_a',)"))

        self.assertEqual(_first_buildout(table), {"atlantis": False, "eu": True, "us_a": True})
        self.assertEqual(len(table.warnings), 1)

    def test_without_the_tuple_only_eu_is_marked_and_a_warning_names_it(self) -> None:
        lines = _read("new").splitlines(keepends=True)
        kept = [line for line in lines if not line.startswith(b"US_PLACES = ")]
        self.assertEqual(len(kept), len(lines) - 1)

        table = parse_laws(b"".join(kept))

        self.assertEqual(
            {code for code, marked in _first_buildout(table).items() if marked}, {"eu"}
        )
        self.assertEqual(
            table.warnings,
            ("laws.py has no US_PLACES; only eu counts as the first build-out",),
        )

    def test_code_that_places_lacks_is_refused(self) -> None:
        with self.assertRaises(ParseError) as caught:
            parse_laws(_body(places=_THREE_PLACES, us_places="('us_a', 'nowhere')"))

        self.assertEqual(
            str(caught.exception), "laws.py table US_PLACES names 'nowhere', which PLACES lacks"
        )

    def test_value_that_is_not_a_tuple_of_texts_is_refused(self) -> None:
        for value in ("['us_a']", "{'us_a': 1}", "('us_a', 7)", "'us_a'", "tuple(PLACES)"):
            with self.subTest(value=value), self.assertRaises(ParseError) as caught:
                parse_laws(_body(places=_THREE_PLACES, us_places=value))
            self.assertEqual(
                str(caught.exception), "laws.py table US_PLACES must be a tuple of place codes"
            )


class DateLogicTest(unittest.TestCase):
    def _warnings(self, body: bytes) -> tuple[str, ...]:
        return parse_laws(body).warnings

    def test_changed_applicable_warns(self) -> None:
        original = _read("new")
        body = original.replace(b"return 'policy'", b"return 'ley_7593'")
        self.assertNotEqual(body, original)

        (warning,) = self._warnings(body)
        self.assertIn("date logic", warning)
        self.assertIn("gate table", warning)

    def test_changed_request_text_warns(self) -> None:
        original = _read("new")
        body = original.replace(b"'2027-05-13'", b"'2027-06-01'")
        self.assertNotEqual(body, original)

        self.assertEqual(len(self._warnings(body)), 1)

    def test_missing_function_warns(self) -> None:
        self.assertEqual(len(self._warnings(_body())), 1)


class RefusalTest(unittest.TestCase):
    def assertRefused(self, body: bytes, *names: str) -> None:
        with self.assertRaises(ParseError) as caught:
            parse_laws(body)
        for name in ("laws.py", *names):
            self.assertIn(name, str(caught.exception))

    def assertRefusedWith(self, body: bytes, message: str) -> None:
        with self.assertRaises(ParseError) as caught:
            parse_laws(body)
        self.assertEqual(str(caught.exception), message)

    def test_missing_table(self) -> None:
        self.assertRefused(_body(law_name=None), "LAW_NAME")

    def test_comprehension_is_not_a_literal(self) -> None:
        places = "{code: ('Atlantis', 'atl_dpa') for code in ['atlantis']}"
        self.assertRefused(_body(places=places), "PLACES", "literal")

    def test_joined_text_is_not_a_literal(self) -> None:
        law_text = "{'atl_dpa': 'Under the Atlantis ' + 'Data Act.'}"
        self.assertRefused(_body(law_text=law_text), "LAW_TEXT", "literal")

    def test_unhashable_key_is_not_a_literal(self) -> None:
        self.assertRefused(_body(deadline_days="{['atl_dpa']: 30}"), "DEADLINE_DAYS")

    def test_law_key_missing_from_a_law_table(self) -> None:
        regulator = "{'other_act': ('the Other Office', 'File online.')}"
        self.assertRefused(_body(regulator=regulator), "REGULATOR", "atl_dpa")

    def test_place_code_shape(self) -> None:
        for code in ("New-Jersey", "new_jersey2", "_atlantis", ""):
            with self.subTest(code=code):
                places = f"{{{code!r}: ('Atlantis', 'atl_dpa')}}"
                self.assertRefusedWith(
                    _body(places=places),
                    f"laws.py table PLACES has code {code!r}, which is not lowercase letters"
                    " and underscores",
                )

    def test_place_value_shape(self) -> None:
        for value in (
            "('Atlantis',)",
            "['Atlantis', 'atl_dpa']",
            "('  ', 'atl_dpa')",
            "('Atlantis', 7)",
        ):
            with self.subTest(value=value):
                self.assertRefused(_body(places=f"{{'atlantis': {value}}}"), "PLACES", "atlantis")

    def test_table_must_be_a_dict(self) -> None:
        self.assertRefused(_body(law_name="['atl_dpa']"), "LAW_NAME")

    def test_law_table_value_shape(self) -> None:
        cases = {
            "LAW_NAME": ({"law_name": "{'atl_dpa': 7}"}, "text"),
            "LAW_TEXT": ({"law_text": "{'atl_dpa': None}"}, "text"),
            "REGULATOR": (
                {"regulator": "{'atl_dpa': ('the Atlantis Data Office',)}"},
                "a pair of texts",
            ),
        }
        for table, (override, expected) in cases.items():
            with self.subTest(table=table):
                self.assertRefusedWith(
                    _body(**override), f"laws.py table {table} entry 'atl_dpa' must be {expected}"
                )

    def test_deadline_must_be_a_positive_whole_number(self) -> None:
        for days in ("0", "-5", "True", "30.0", "'30'"):
            with self.subTest(days=days):
                self.assertRefusedWith(
                    _body(deadline_days=f"{{'atl_dpa': {days}}}"),
                    "laws.py table DEADLINE_DAYS entry 'atl_dpa' must be"
                    " a positive whole number of days",
                )

    def test_body_that_is_not_utf8(self) -> None:
        self.assertRefused(_body() + b"\n# \xff\xfe\n")

    def test_date_logic_too_deep_to_fingerprint(self) -> None:
        deep = "def applicable(law):\n    return " + "+".join(["law"] * 3000) + "\n"
        self.assertRefusedWith(
            _body(extra=deep),
            "laws.py functions applicable and request_text are too deeply nested to compare",
        )

    def test_empty_place_table(self) -> None:
        """An empty list would orphan every person's regions; the last good one stays."""
        self.assertRefusedWith(_body(places="{}"), "laws.py table PLACES lists no place")

    def test_non_text_place_code(self) -> None:
        self.assertRefused(_body(places="{7: ('Atlantis', 'atl_dpa')}"), "PLACES")

    def test_regulator_part_that_is_not_text(self) -> None:
        regulator = "{'atl_dpa': ('the Atlantis Data Office', None)}"
        self.assertRefusedWith(
            _body(regulator=regulator),
            "laws.py table REGULATOR entry 'atl_dpa' must be a pair of texts",
        )

    def test_body_that_is_not_python(self) -> None:
        self.assertRefusedWith(b"PLACES = {\n", "laws.py is not valid Python: SyntaxError")

    def test_body_over_the_size_cap_is_not_parsed(self) -> None:
        # Not valid Python either: a parse attempt would fail with another message.
        with self.assertRaises(ParseError) as caught:
            parse_laws(b"(" * (MAX_LAWS_BYTES + 1))
        self.assertIn("laws.py", str(caught.exception))
        self.assertIn(str(MAX_LAWS_BYTES), str(caught.exception))

    def test_body_at_the_size_cap_parses(self) -> None:
        body = _body()
        padded = body + b"\n#" + b"x" * (MAX_LAWS_BYTES - len(body) - 2)
        self.assertEqual(len(padded), MAX_LAWS_BYTES)

        self.assertEqual(_count(parse_laws(padded), RecordKind.PLACE), 1)
        with self.assertRaises(ParseError):
            parse_laws(padded + b"x")
