"""Parse the upstream broker list and its corrections into typed records.

Pure module: two file bodies in, one ``Snapshot`` out. It owns the normal form
that every later comparison relies on:

- strings are trimmed, and an empty string means absent (``None``);
- region lists become sorted tuples without duplicates;
- a missing flag means ``False``;
- unknown keys are ignored and reported as warnings.

Bump ``PARSER_VERSION`` whenever the normal form or the stored field set
changes, so the next sync re-applies instead of reporting "up to date".
"""

import dataclasses
import json
import re
from collections import Counter
from collections.abc import Mapping
from enum import StrEnum

PARSER_VERSION = 2

# The shape of a place code in upstream's law table, and so of a person's region.
PLACE_CODE = re.compile(r"[a-z][a-z_]*")


class ParseError(Exception):
    """The input does not have the top-level structure of an upstream snapshot."""


class RecordKind(StrEnum):
    BROKER = "broker"
    DEAD_ADDRESS = "dead_address"
    FOUND_CONTACT = "found_contact"
    LEFT_OUT = "left_out"
    PLACE = "place"
    LAW = "law"


type RecordKey = tuple[RecordKind, str]


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _Record:
    def fields(self) -> dict[str, object]:
        """Field values as plain JSON values, the form the store keeps."""
        return {
            field.name: _to_json(getattr(self, field.name)) for field in dataclasses.fields(self)
        }


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class BrokerEntry(_Record):
    name: str
    email: str | None
    rights_url: str | None
    website: str | None
    source: str | None
    same_as: str | None
    delete_url: str | None
    export_url: str | None
    request_subject: str | None
    only: tuple[str, ...]
    business: bool


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class DeadAddress(_Record):
    note: str | None


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class FoundContact(_Record):
    name: str | None
    email: str | None
    rights_url: str | None
    request_subject: str | None
    checked: str | None
    why: str | None
    preferred: bool


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class LeftOut(_Record):
    name: str | None
    checked: str | None
    why: str | None


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Place(_Record):
    """Where a person lives, and the law key that place's requests cite."""

    label: str
    law: str
    first_buildout: bool
    """True for ``eu`` and upstream's US places, the regions requests are built for first."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Law(_Record):
    name: str
    text: str
    regulator_name: str | None
    regulator_route: str
    deadline_days: int


type Record = BrokerEntry | DeadAddress | FoundContact | LeftOut | Place | Law


@dataclasses.dataclass(frozen=True, slots=True)
class Snapshot:
    records: Mapping[RecordKey, Record]
    invalid: Mapping[RecordKey, str]
    warnings: tuple[str, ...]


@dataclasses.dataclass(frozen=True, slots=True)
class _Spec:
    """How one record kind is read: which keys are text, flags or lists."""

    kind: RecordKind
    record_type: type[_Record]
    text: tuple[str, ...]
    flags: tuple[str, ...] = ()
    lists: tuple[str, ...] = ()
    required: tuple[str, ...] = ()


_BROKER = _Spec(
    RecordKind.BROKER,
    BrokerEntry,
    text=(
        "name",
        "email",
        "rights_url",
        "website",
        "source",
        "same_as",
        "delete_url",
        "export_url",
        "request_subject",
    ),
    flags=("business",),
    lists=("only",),
    required=("name",),
)
_DEAD = _Spec(RecordKind.DEAD_ADDRESS, DeadAddress, text=("note",))
_FOUND = _Spec(
    RecordKind.FOUND_CONTACT,
    FoundContact,
    text=("name", "email", "rights_url", "request_subject", "checked", "why"),
    flags=("preferred",),
)
_LEFT_OUT = _Spec(RecordKind.LEFT_OUT, LeftOut, text=("name", "checked", "why"))


class _InvalidEntry(Exception):
    pass


def parse_snapshot(brokers_body: bytes, more_body: bytes) -> Snapshot:
    """Parse ``brokers.json`` and ``more_brokers.json`` into one snapshot.

    Raises ``ParseError`` when either body lacks the expected top-level shape.
    A malformed single entry does not raise; it is listed in ``invalid``.
    """
    brokers = _section(_load_object(brokers_body, "brokers.json"), "brokers", "brokers.json")
    more = _load_object(more_body, "more_brokers.json")
    sources = [
        (_BROKER, brokers),
        (_DEAD, _dead_as_entries(_section(more, "dead", "more_brokers.json"))),
        (_FOUND, _section(more, "found", "more_brokers.json")),
        (_LEFT_OUT, _section(more, "left_out", "more_brokers.json")),
    ]
    records: dict[RecordKey, Record] = {}
    invalid: dict[RecordKey, str] = {}
    warnings: list[str] = []
    for spec, entries in sources:
        unknown: Counter[str] = Counter()
        for key, raw in entries.items():
            try:
                records[(spec.kind, key)] = _parse_entry(raw, spec, unknown)
            except _InvalidEntry as error:
                invalid[(spec.kind, key)] = str(error)
        warnings.extend(
            f"unknown {spec.kind.value} field '{name}' in {count} entries"
            for name, count in sorted(unknown.items())
        )
    warnings.extend(_missing_alias_warnings(records))
    return Snapshot(records=records, invalid=invalid, warnings=tuple(warnings))


def _load_object(body: bytes, label: str) -> dict:
    try:
        data = json.loads(body)
    except ValueError as error:
        raise ParseError(f"{label} is not valid JSON: {error}") from error
    if not isinstance(data, dict):
        raise ParseError(f"{label} must hold a JSON object at the top level")
    return data


def _section(data: dict, name: str, label: str) -> dict:
    section = data.get(name)
    if not isinstance(section, dict):
        raise ParseError(f"{label} must hold an object named '{name}'")
    return section


def _dead_as_entries(dead: dict) -> dict:
    """Dead addresses map address to a note; key them by the lowercased address."""
    return {address.strip().lower(): {"note": note} for address, note in dead.items()}


def _parse_entry(raw: object, spec: _Spec, unknown: Counter[str]) -> _Record:
    if not isinstance(raw, dict):
        raise _InvalidEntry("entry is not an object")
    known = {*spec.text, *spec.flags, *spec.lists}
    unknown.update(name for name in raw if name not in known)
    values: dict[str, object] = {}
    for name in spec.text:
        values[name] = _text(raw, name)
    for name in spec.flags:
        values[name] = _flag(raw, name)
    for name in spec.lists:
        values[name] = _text_set(raw, name)
    for name in spec.required:
        if values[name] is None:
            raise _InvalidEntry(f"field '{name}' is required")
    return spec.record_type(**values)


def _text(raw: dict, name: str) -> str | None:
    value = raw.get(name)
    if value is None:
        return None
    if not isinstance(value, str):
        raise _InvalidEntry(f"field '{name}' must be text")
    return value.strip() or None


def _flag(raw: dict, name: str) -> bool:
    value = raw.get(name)
    if value is None:
        return False
    if not isinstance(value, bool):
        raise _InvalidEntry(f"field '{name}' must be true or false")
    return value


def _text_set(raw: dict, name: str) -> tuple[str, ...]:
    value = raw.get(name)
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise _InvalidEntry(f"field '{name}' must be a list of text")
    items = tuple(sorted({item.strip() for item in value} - {""}))
    # Absent means everyone; a given list with nothing in it means nobody, which
    # the stored form cannot say, so the entry is refused instead.
    if not items:
        raise _InvalidEntry(f"field '{name}' lists no region")
    return items


def _missing_alias_warnings(records: Mapping[RecordKey, Record]) -> list[str]:
    return [
        f"broker '{key}' is an alias of missing '{record.same_as}'"
        for (_, key), record in records.items()
        if isinstance(record, BrokerEntry)
        and record.same_as is not None
        and (RecordKind.BROKER, record.same_as) not in records
    ]


def _to_json(value: object) -> object:
    return list(value) if isinstance(value, tuple) else value
