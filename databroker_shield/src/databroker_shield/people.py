"""Persons, their identities and their legal regions.

An identity is an email address, postal address or phone number. Values are
parsed and normalized here, where they enter. Nothing assumes a country:
a postal address carries an ISO 3166-1 alpha-2 code, and a phone number must
be given in international form. No other kind of identity exists, so birth
dates or ID numbers cannot be stored.

A legal region is a place code from the synced upstream law table, such as
``eu`` or ``california``. A person holds none by default. A region stays
assigned when upstream stops listing it; it is then marked as not listed.
"""

import dataclasses
import json
import sqlite3
from datetime import datetime
from enum import StrEnum
from typing import ClassVar

from databroker_shield.store import canonical_json, transaction, utc_iso
from databroker_shield.upstream import PLACE_CODE


class InvalidValue(ValueError):
    """A name, identity value or region code was rejected; the message says why."""


class IdentityKind(StrEnum):
    EMAIL = "email"
    POSTAL_ADDRESS = "postal_address"
    PHONE = "phone"


class IdentityStatus(StrEnum):
    CURRENT = "current"
    FORMER = "former"


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Email:
    """Create with ``parse_email``."""

    kind: ClassVar[IdentityKind] = IdentityKind.EMAIL
    address: str

    @property
    def normalized(self) -> str:
        return self.address


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Phone:
    """Create with ``parse_phone``."""

    kind: ClassVar[IdentityKind] = IdentityKind.PHONE
    number: str

    @property
    def normalized(self) -> str:
        return self.number


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class PostalAddress:
    """Create with ``parse_postal_address``."""

    kind: ClassVar[IdentityKind] = IdentityKind.POSTAL_ADDRESS
    street: str
    postal_code: str
    city: str
    country: str

    @property
    def normalized(self) -> str:
        parts = (self.street, self.postal_code, self.city, self.country)
        return " | ".join(" ".join(part.split()).casefold() for part in parts)


type IdentityValue = Email | Phone | PostalAddress

_VALUE_TYPES: dict[IdentityKind, type[IdentityValue]] = {
    value_type.kind: value_type for value_type in (Email, Phone, PostalAddress)
}
_PHONE_SEPARATORS = str.maketrans("", "", " -./()")


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class AddedIdentity:
    id: int
    created: bool
    """False when the person already had this value; nothing was written."""
    warnings: tuple[str, ...]


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class StoredIdentity:
    id: int
    value: IdentityValue
    status: IdentityStatus
    verified_at: str | None


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class RegionCode:
    """A legal region code such as ``eu`` or ``california``. Create with ``parse_region_code``."""

    code: str


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class PersonRegion:
    code: str
    listed: bool
    """False when upstream no longer lists the region as a place."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Person:
    id: int
    display_name: str
    identities: tuple[StoredIdentity, ...]
    regions: tuple[PersonRegion, ...]


def parse_email(text: str) -> Email:
    address = text.strip()
    if address.count("@") != 1 or any(char.isspace() for char in address):
        raise InvalidValue(f"email address {address!r} needs exactly one @ and no spaces")
    local, domain = address.split("@")
    if not local:
        raise InvalidValue(f"email address {address!r} has nothing before the @")
    return Email(address=f"{local.lower()}@{_encode_domain(domain.lower())}")


def _encode_domain(domain: str) -> str:
    if "." not in domain:
        raise InvalidValue(f"email domain {domain!r} needs a dot")
    try:
        encoded = domain.encode("idna").decode("ascii")
    except UnicodeError as error:
        raise InvalidValue(f"email domain {domain!r} is not a valid domain name") from error
    # An ASCII domain is already in wire form, xn-- labels included: only Unicode can change.
    if not domain.isascii() and encoded.encode("ascii").decode("idna") != domain:
        raise InvalidValue(
            f"email domain {domain!r} would become {encoded!r} when encoded;"
            " enter the domain in its xn-- form"
        )
    return encoded


def parse_phone(text: str) -> Phone:
    shown = text.strip()
    compact = shown.replace("(0)", "").translate(_PHONE_SEPARATORS)
    if not compact.startswith("+"):
        raise InvalidValue(f"phone number {shown!r} must be international, starting with +")
    digits = compact[1:]
    if not (digits.isascii() and digits.isdigit()):
        raise InvalidValue(f"phone number {shown!r} may contain only digits after the +")
    if not 8 <= len(digits) <= 15:
        raise InvalidValue(f"phone number {shown!r} needs 8 to 15 digits after the +")
    return Phone(number=compact)


def parse_postal_address(
    *, street: str, postal_code: str, city: str, country: str
) -> PostalAddress:
    parts = {"street": street.strip(), "postal_code": postal_code.strip(), "city": city.strip()}
    missing = [name for name, value in parts.items() if not value]
    if missing:
        raise InvalidValue(f"postal address is missing: {', '.join(missing)}")
    code = country.strip().upper()
    if not (len(code) == 2 and code.isascii() and code.isalpha()):
        raise InvalidValue(f"country {country.strip()!r} must be a two-letter code such as DE")
    return PostalAddress(**parts, country=code)


def parse_region_code(text: str) -> RegionCode:
    code = text.strip().lower()
    if not PLACE_CODE.fullmatch(code):
        raise InvalidValue(
            f"region code {text.strip()!r} may contain only letters and underscores,"
            " starting with a letter"
        )
    return RegionCode(code=code)


def add_person(conn: sqlite3.Connection, display_name: str, *, now: datetime) -> int:
    name = display_name.strip()
    if not name:
        raise InvalidValue("a person needs a name")
    return conn.execute(
        "INSERT INTO person (display_name, created_at) VALUES (?, ?)", (name, utc_iso(now))
    ).lastrowid


def delete_person(conn: sqlite3.Connection, person_id: int) -> None:
    """Delete a person; their identities and regions go with them."""
    _require_one(conn.execute("DELETE FROM person WHERE id = ?", (person_id,)), "person", person_id)


def add_identity(
    conn: sqlite3.Connection, person_id: int, value: IdentityValue, *, now: datetime
) -> AddedIdentity:
    """Add a value to a person. Adding a value the person already has changes nothing."""
    created_at = utc_iso(now)
    with transaction(conn):
        _require_person(conn, person_id)
        existing = conn.execute(
            "SELECT id FROM identity WHERE person_id = ? AND kind = ? AND normalized = ?",
            (person_id, value.kind.value, value.normalized),
        ).fetchone()
        if existing is not None:
            return AddedIdentity(id=existing[0], created=False, warnings=())
        identity_id = conn.execute(
            "INSERT INTO identity (person_id, kind, value, normalized, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                person_id,
                value.kind.value,
                canonical_json(dataclasses.asdict(value)),
                value.normalized,
                IdentityStatus.CURRENT.value,
                created_at,
            ),
        ).lastrowid
        return AddedIdentity(
            id=identity_id, created=True, warnings=_shared_email_warnings(conn, person_id, value)
        )


def set_identity_status(conn: sqlite3.Connection, identity_id: int, status: IdentityStatus) -> None:
    cursor = conn.execute(
        "UPDATE identity SET status = ? WHERE id = ?", (status.value, identity_id)
    )
    _require_one(cursor, "identity", identity_id)


def delete_identity(conn: sqlite3.Connection, identity_id: int) -> None:
    cursor = conn.execute("DELETE FROM identity WHERE id = ?", (identity_id,))
    _require_one(cursor, "identity", identity_id)


def add_region(conn: sqlite3.Connection, person_id: int, code_text: str, *, now: datetime) -> bool:
    """Give a person a region upstream lists. Returns False when they already held it."""
    region = parse_region_code(code_text)
    added_at = utc_iso(now)
    with transaction(conn):
        _require_person(conn, person_id)
        places = _listed_places(conn)
        if not places:
            raise LookupError("no legal regions known yet; run sync first")
        if region.code not in places:
            raise LookupError(f"unknown legal region {region.code!r}; see 'region list'")
        cursor = conn.execute(
            "INSERT INTO person_region (person_id, code, added_at) VALUES (?, ?, ?)"
            " ON CONFLICT DO NOTHING",
            (person_id, region.code, added_at),
        )
        return cursor.rowcount == 1


def remove_region(conn: sqlite3.Connection, person_id: int, code_text: str) -> None:
    """Take a region from a person, also one upstream no longer lists."""
    region = parse_region_code(code_text)
    with transaction(conn):
        _require_person(conn, person_id)
        cursor = conn.execute(
            "DELETE FROM person_region WHERE person_id = ? AND code = ?", (person_id, region.code)
        )
        if cursor.rowcount == 0:
            raise LookupError(f"person {person_id} has no region {region.code!r}")


def region_codes(conn: sqlite3.Connection, person_id: int) -> tuple[str, ...]:
    """Return one person's region codes in code order, listed or not."""
    _require_person(conn, person_id)
    rows = conn.execute(
        "SELECT code FROM person_region WHERE person_id = ? ORDER BY code", (person_id,)
    )
    return tuple(code for (code,) in rows)


def list_persons(conn: sqlite3.Connection) -> list[Person]:
    identities: dict[int, list[StoredIdentity]] = {}
    rows = conn.execute(
        "SELECT id, person_id, kind, value, status, verified_at FROM identity ORDER BY id"
    )
    for identity_id, person_id, kind, value, status, verified_at in rows:
        identities.setdefault(person_id, []).append(
            StoredIdentity(
                id=identity_id,
                value=_VALUE_TYPES[IdentityKind(kind)](**json.loads(value)),
                status=IdentityStatus(status),
                verified_at=verified_at,
            )
        )
    places = _listed_places(conn)
    regions: dict[int, list[PersonRegion]] = {}
    for person_id, code in conn.execute(
        "SELECT person_id, code FROM person_region ORDER BY person_id, code"
    ):
        regions.setdefault(person_id, []).append(PersonRegion(code=code, listed=code in places))
    return [
        Person(
            id=person_id,
            display_name=name,
            identities=tuple(identities.get(person_id, ())),
            regions=tuple(regions.get(person_id, ())),
        )
        for person_id, name in conn.execute("SELECT id, display_name FROM person ORDER BY id")
    ]


def _shared_email_warnings(
    conn: sqlite3.Connection, person_id: int, value: IdentityValue
) -> tuple[str, ...]:
    if not isinstance(value, Email):
        return ()
    (others,) = conn.execute(
        "SELECT count(DISTINCT person_id) FROM identity"
        " WHERE kind = ? AND normalized = ? AND person_id != ?",
        (IdentityKind.EMAIL.value, value.normalized, person_id),
    ).fetchone()
    if not others:
        return ()
    return (f"{value.address} is also stored for {others} other person(s)",)


def _listed_places(conn: sqlite3.Connection) -> frozenset[str]:
    rows = conn.execute(
        "SELECT key FROM upstream_record WHERE kind = 'place' AND removed_run IS NULL"
    )
    return frozenset(code for (code,) in rows)


def _require_person(conn: sqlite3.Connection, person_id: int) -> None:
    if conn.execute("SELECT 1 FROM person WHERE id = ?", (person_id,)).fetchone() is None:
        raise LookupError(f"person {person_id} does not exist")


def _require_one(cursor: sqlite3.Cursor, what: str, row_id: int) -> None:
    if cursor.rowcount == 0:
        raise LookupError(f"{what} {row_id} does not exist")
