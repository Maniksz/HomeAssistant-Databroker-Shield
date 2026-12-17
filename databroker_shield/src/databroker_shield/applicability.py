"""Which broker-list entries a person's requests go to, and which law each can cite.

Pure module: the person's legal regions, the stored upstream records and the
current instant in, one result out. No database, no network, no clock.
"""

import dataclasses
from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta, timezone
from enum import StrEnum

from databroker_shield.sync import EntryRole, StoredRecord, classify_entries
from databroker_shield.upstream import RecordKey, RecordKind


class BasisKind(StrEnum):
    STATUTORY = "statutory"
    VOLUNTARY = "voluntary"
    UNKNOWN_REGION = "unknown_region"


class Reason(StrEnum):
    """Why no entry can apply to a person."""

    NO_REGIONS = "no_regions"
    NO_PLACES = "no_places"


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Basis:
    kind: BasisKind
    law: str | None
    """The law key upstream's ``applicable`` returns, which sets regulator and deadline.

    ``None`` for an unknown region. A voluntary basis from a date gate keeps the
    gated key (dpdp, me_pdpl) but its request must not quote that law's text.
    """
    law_name: str | None
    regions: tuple[str, ...]


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Entry:
    key: str
    name: str
    bases: tuple[Basis, ...]


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Applicability:
    brokers: tuple[Entry, ...]
    platforms: tuple[Entry, ...]
    business: tuple[Entry, ...]


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _Gate:
    """A law cited as statute only on one side of a local date."""

    utc_offset: timedelta
    boundary: date
    statutory_before: bool
    """True: statutory before the boundary; False: statutory from it."""
    voluntary_law: str | None = None
    """The law key cited outside the window instead of the gated one."""


# Mirrors upstream's ``applicable`` and ``request_text`` in laws.py; lawtable
# warns when those functions change.
_GATES = {
    "ley_7593": _Gate(
        utc_offset=timedelta(hours=-3),
        boundary=date(2027, 11, 27),
        statutory_before=False,
        voluntary_law="policy",
    ),
    "dpdp": _Gate(
        utc_offset=timedelta(hours=5, minutes=30),
        boundary=date(2027, 5, 13),
        statutory_before=False,
    ),
    "me_pdpl": _Gate(
        utc_offset=timedelta(hours=1), boundary=date(2027, 3, 19), statutory_before=True
    ),
}

_VOLUNTARY_LAWS = frozenset({"policy", "us_other"})


def applicable_entries(
    regions: Iterable[str], records: Mapping[RecordKey, StoredRecord], now: datetime
) -> Applicability | Reason:
    """Return the entries a person with ``regions`` can send requests to, with their bases.

    An entry applies when it is active, not an alias, not left out, and its
    ``only`` list is empty or shares a region with the person. ``now`` must be
    timezone-aware; date-gated laws decide by the local date of their place.
    """
    codes = set(regions)
    places = active_fields(records, RecordKind.PLACE)
    if not codes:
        return Reason.NO_REGIONS
    if not places:
        return Reason.NO_PLACES
    laws = active_fields(records, RecordKind.LAW)
    region_bases = {code: _basis_of(code, places, now) for code in codes}
    lists: dict[str, list[Entry]] = {"brokers": [], "platforms": [], "business": []}
    for key, role in sorted(classify_entries(records).items()):
        if role in (EntryRole.ALIAS, EntryRole.LEFT_OUT):
            continue
        fields = records[(RecordKind.BROKER, key)].fields
        covered = codes.intersection(fields["only"]) if fields["only"] else codes
        if covered:
            entry = Entry(key=key, name=fields["name"], bases=_bases(covered, region_bases, laws))
            lists[_list_of(role, fields)].append(entry)
    return Applicability(**{name: tuple(entries) for name, entries in lists.items()})


def active_fields(
    records: Mapping[RecordKey, StoredRecord], kind: RecordKind
) -> dict[str, Mapping[str, object]]:
    """Fields of the records of one kind that upstream still lists, by key."""
    return {
        key: record.fields
        for (record_kind, key), record in records.items()
        if record_kind is kind and not record.removed
    }


def _basis_of(
    code: str, places: Mapping[str, Mapping[str, object]], now: datetime
) -> tuple[BasisKind, str]:
    """Return the basis kind and the key it merges by: the law key, or the code if unknown."""
    if code not in places:
        return BasisKind.UNKNOWN_REGION, code
    law = places[code]["law"]
    gate = _GATES.get(law)
    if gate is not None and not _in_force(gate, now):
        return BasisKind.VOLUNTARY, gate.voluntary_law or law
    if law in _VOLUNTARY_LAWS:
        return BasisKind.VOLUNTARY, law
    return BasisKind.STATUTORY, law


def _in_force(gate: _Gate, now: datetime) -> bool:
    before = now.astimezone(timezone(gate.utc_offset)).date() < gate.boundary
    return before == gate.statutory_before


def _bases(
    covered: set[str],
    region_bases: Mapping[str, tuple[BasisKind, str]],
    laws: Mapping[str, Mapping[str, object]],
) -> tuple[Basis, ...]:
    grouped: dict[tuple[BasisKind, str], list[str]] = {}
    for code in sorted(covered):
        grouped.setdefault(region_bases[code], []).append(code)
    return tuple(
        Basis(kind=kind, law=None, law_name=None, regions=tuple(codes))
        if kind is BasisKind.UNKNOWN_REGION
        else Basis(kind=kind, law=law, law_name=laws[law]["name"], regions=tuple(codes))
        for (kind, law), codes in grouped.items()
    )


def _list_of(role: EntryRole, fields: Mapping[str, object]) -> str:
    if role is EntryRole.PLATFORM:
        return "platforms"
    return "business" if fields["business"] else "brokers"
