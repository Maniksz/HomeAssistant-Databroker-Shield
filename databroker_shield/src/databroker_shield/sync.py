"""Compare stored upstream records with a new snapshot.

Pure module: no database, no network, no clock. ``diff`` decides what a sync
changes; the store only writes the result.
"""

import dataclasses
from collections.abc import Mapping
from enum import StrEnum

from databroker_shield.upstream import RecordKey, RecordKind, Snapshot


class ChangeType(StrEnum):
    ADDED = "added"
    REMOVED = "removed"
    READDED = "readded"
    CHANGED = "changed"


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class StoredRecord:
    """An upstream record as the store holds it."""

    fields: Mapping[str, object]
    removed: bool


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Change:
    kind: RecordKind
    key: str
    type: ChangeType
    name: str | None
    """The record's name, new if present, else old; ``None`` for kinds without one."""
    fields: Mapping[str, tuple[object, object]]
    """Each affected field as (old value, new value); absent is ``None``."""


def diff(current: Mapping[RecordKey, StoredRecord], snapshot: Snapshot) -> list[Change]:
    """Return the changes that turn ``current`` into ``snapshot``, ordered by kind and key.

    A key the snapshot lists as invalid is left exactly as stored.
    """
    changes = []
    for record_key in sorted(current.keys() | snapshot.records.keys()):
        if record_key in snapshot.invalid:
            continue
        stored = current.get(record_key)
        record = snapshot.records.get(record_key)
        new_fields = record.fields() if record is not None else None
        change_type = _change_type(stored, new_fields)
        if change_type is None:
            continue
        old_fields = None if stored is None else stored.fields
        changes.append(
            Change(
                kind=record_key[0],
                key=record_key[1],
                type=change_type,
                name=(new_fields or old_fields).get("name"),
                fields=_field_changes(old_fields, new_fields),
            )
        )
    return changes


PLATFORM_SOURCE = "platform, read on its own pages"


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Totals:
    brokers: int
    platforms: int
    aliases: int


def count_totals(current: Mapping[RecordKey, StoredRecord]) -> Totals:
    """Count active upstream entries.

    An alias is an entry with ``same_as``. Of the rest, an entry listed as left
    out counts nowhere, a platform is an ``app-`` id or has the platform source,
    and everything else is a broker.
    """
    active = {record_key: record for record_key, record in current.items() if not record.removed}
    left_out = {key for kind, key in active if kind is RecordKind.LEFT_OUT}
    brokers = platforms = aliases = 0
    for (kind, key), record in active.items():
        if kind is not RecordKind.BROKER:
            continue
        if record.fields.get("same_as") is not None:
            aliases += 1
        elif key in left_out:
            continue
        elif key.startswith("app-") or record.fields.get("source") == PLATFORM_SOURCE:
            platforms += 1
        else:
            brokers += 1
    return Totals(brokers=brokers, platforms=platforms, aliases=aliases)


def _change_type(
    stored: StoredRecord | None, new_fields: Mapping[str, object] | None
) -> ChangeType | None:
    if stored is None:
        return ChangeType.ADDED  # a key comes from the store or the snapshot, never neither
    if new_fields is None:
        return None if stored.removed else ChangeType.REMOVED
    if stored.removed:
        return ChangeType.READDED
    return ChangeType.CHANGED if stored.fields != new_fields else None


def _field_changes(
    old: Mapping[str, object] | None, new: Mapping[str, object] | None
) -> dict[str, tuple[object, object]]:
    old = old or {}
    new = new or {}
    return {
        name: (old.get(name), new.get(name))
        for name in sorted(old.keys() | new.keys())
        if old.get(name) != new.get(name)
    }
