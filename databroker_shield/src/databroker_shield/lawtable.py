"""Read upstream's law table, ``laws.py``, as data into typed records.

Pure module: one file body in, one ``LawTable`` out. The body is parsed as a
syntax tree and only the required top-level assignments are evaluated, as plain
literals; upstream code is never imported or executed. Any other top-level name
is ignored.

Strings are kept as upstream writes them, except that a blank regulator name
means absent (``None``).

The optional ``US_PLACES`` tuple names the US places; with ``eu`` they form the
first build-out, the places requests are built for first.
"""

import ast
import dataclasses
import hashlib
from collections.abc import Mapping

from databroker_shield.upstream import PLACE_CODE, Law, ParseError, Place, RecordKey, RecordKind

# Upstream's file is about 105 KB. Parse memory grows far faster than the body,
# so a longer body is refused before it is parsed.
MAX_LAWS_BYTES = 512 * 1024

# SHA-256 of ``ast.dump`` of upstream's ``applicable`` and then ``request_text``
# at the fixture commits. Our gate table mirrors those two functions. The dump
# format belongs to the interpreter, so a new Python version can also change it.
DATE_LOGIC_SHA256 = "6118beaf86af0c21763feb133e0dc65d59b4fa98049c96f8fcac09a9d450f3e5"
_DATE_LOGIC_FUNCTIONS = ("applicable", "request_text")
_DATE_LOGIC_WARNING = (
    "upstream's date logic in laws.py (applicable, request_text) changed;"
    " review the gate table before relying on date-gated laws"
)
_EU = "eu"
_NO_US_PLACES_WARNING = "laws.py has no US_PLACES; only eu counts as the first build-out"
_US_PLACES_SHAPE = "laws.py table US_PLACES must be a tuple of place codes"


@dataclasses.dataclass(frozen=True, slots=True)
class LawTable:
    records: Mapping[RecordKey, Place | Law]
    warnings: tuple[str, ...]


def parse_laws(body: bytes) -> LawTable:
    """Parse a ``laws.py`` body into ``place`` and ``law`` records.

    Raises ``ParseError`` naming ``laws.py`` and the table when a required table
    is missing, not a plain literal, wrongly shaped or inconsistent.
    """
    if len(body) > MAX_LAWS_BYTES:
        raise ParseError(f"laws.py is longer than {MAX_LAWS_BYTES} bytes")
    module = _parse_module(body)
    assigned = {
        target.id: node.value
        for node in module.body
        if isinstance(node, ast.Assign)
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    pairs = _place_pairs(_table(assigned, "PLACES"))
    us_places, us_warnings = _us_places(assigned, pairs)
    places = {
        code: Place(label=label, law=law, first_buildout=code == _EU or code in us_places)
        for code, (label, law) in pairs.items()
    }
    tables = {
        name: _table(assigned, name)
        for name in ("LAW_NAME", "LAW_TEXT", "REGULATOR", "DEADLINE_DAYS")
    }
    records: dict[RecordKey, Place | Law] = {
        (RecordKind.PLACE, code): place for code, place in places.items()
    }
    for key in sorted({place.law for place in places.values()}):
        records[(RecordKind.LAW, key)] = _law(key, tables)
    return LawTable(records=records, warnings=_date_logic_warnings(module) + us_warnings)


def _parse_module(body: bytes) -> ast.Module:
    try:
        return ast.parse(body.decode("utf-8"), filename="laws.py")
    except UnicodeDecodeError as error:
        raise ParseError(f"laws.py is not valid UTF-8: {error.reason}") from error
    except (SyntaxError, ValueError, RecursionError, MemoryError) as error:
        raise ParseError(f"laws.py is not valid Python: {type(error).__name__}") from error


def _table(assigned: Mapping[str, ast.expr], name: str) -> dict:
    node = assigned.get(name)
    if node is None:
        raise ParseError(f"laws.py must assign the table {name}")
    try:
        value = ast.literal_eval(node)
    except (ValueError, TypeError, RecursionError, MemoryError) as error:
        raise ParseError(f"laws.py table {name} is not a plain literal") from error
    if not isinstance(value, dict):
        raise ParseError(f"laws.py table {name} must be a dict")
    return value


def _us_places(
    assigned: Mapping[str, ast.expr], places: Mapping[str, object]
) -> tuple[frozenset[str], tuple[str, ...]]:
    """Upstream's US place codes, and a warning when the tuple is missing."""
    node = assigned.get("US_PLACES")
    if node is None:
        return frozenset(), (_NO_US_PLACES_WARNING,)
    try:
        value = ast.literal_eval(node)
    except (ValueError, TypeError, RecursionError, MemoryError) as error:
        raise ParseError(_US_PLACES_SHAPE) from error
    if not (isinstance(value, tuple) and all(isinstance(code, str) for code in value)):
        raise ParseError(_US_PLACES_SHAPE)
    for code in value:
        if code not in places:
            raise ParseError(f"laws.py table US_PLACES names {code!r}, which PLACES lacks")
    return frozenset(value), ()


def _place_pairs(table: dict) -> dict[str, tuple[str, str]]:
    if not table:
        raise ParseError("laws.py table PLACES lists no place")
    places: dict[str, tuple[str, str]] = {}
    for code, value in table.items():
        if not isinstance(code, str) or not PLACE_CODE.fullmatch(code):
            raise ParseError(
                f"laws.py table PLACES has code {code!r}, which is not lowercase letters"
                " and underscores"
            )
        if not (isinstance(value, tuple) and len(value) == 2 and all(map(_non_blank, value))):
            raise ParseError(
                f"laws.py table PLACES entry {code!r} must be a pair of non-blank texts"
            )
        places[code] = value
    return places


def _law(key: str, tables: Mapping[str, dict]) -> Law:
    def entry(name: str) -> object:
        if key not in tables[name]:
            raise ParseError(f"laws.py table {name} has no entry for law {key!r} used in PLACES")
        return tables[name][key]

    def wrong(name: str, expected: str) -> ParseError:
        return ParseError(f"laws.py table {name} entry {key!r} must be {expected}")

    name, text = entry("LAW_NAME"), entry("LAW_TEXT")
    if not isinstance(name, str):
        raise wrong("LAW_NAME", "text")
    if not isinstance(text, str):
        raise wrong("LAW_TEXT", "text")
    regulator = entry("REGULATOR")
    if not (
        isinstance(regulator, tuple)
        and len(regulator) == 2
        and all(isinstance(part, str) for part in regulator)
    ):
        raise wrong("REGULATOR", "a pair of texts")
    days = entry("DEADLINE_DAYS")
    # ``type`` rather than ``isinstance``: ``True`` is an int too.
    if type(days) is not int or days < 1:
        raise wrong("DEADLINE_DAYS", "a positive whole number of days")
    regulator_name, regulator_route = regulator
    return Law(
        name=name,
        text=text,
        regulator_name=regulator_name if regulator_name.strip() else None,
        regulator_route=regulator_route,
        deadline_days=days,
    )


def _non_blank(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _date_logic_warnings(module: ast.Module) -> tuple[str, ...]:
    functions = {node.name: node for node in module.body if isinstance(node, ast.FunctionDef)}
    try:
        dump = "".join(
            ast.dump(functions[name]) for name in _DATE_LOGIC_FUNCTIONS if name in functions
        )
    except (RecursionError, MemoryError) as error:
        raise ParseError(
            "laws.py functions applicable and request_text are too deeply nested to compare"
        ) from error
    if hashlib.sha256(dump.encode()).hexdigest() == DATE_LOGIC_SHA256:
        return ()
    return (_DATE_LOGIC_WARNING,)
