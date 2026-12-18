"""Persons, their identities and their legal regions.

An identity is an email address, postal address or phone number. Values are
parsed and normalized here, where they enter. Nothing assumes a country:
a postal address carries an ISO 3166-1 alpha-2 code, and a phone number must
be given in international form. No other kind of identity exists, so birth
dates or ID numbers cannot be stored.

A legal region is a place code from the synced upstream law table, such as
``eu`` or ``california``. A person holds none by default. A region stays
assigned when upstream stops listing it; it is then marked as not listed.

A person created in the panel is owned by one Home Assistant user. The
``owned`` functions are the panel's only data access: each carries the owner
inside its SQL, and a row the user does not own raises the same ``NotFound``
as a row that does not exist. A person without an owner, such as one created
with the CLI, matches no owner. The other functions serve the CLI and ignore
owners.
"""

import dataclasses
import json
import re
import secrets
import sqlite3
import unicodedata
from collections.abc import Sequence
from datetime import datetime
from enum import StrEnum
from typing import ClassVar

from databroker_shield.domains import DomainProblem, InvalidDomain, encode_domain
from databroker_shield.store import canonical_json, transaction, utc_iso
from databroker_shield.upstream import PLACE_CODE


class InvalidValue(ValueError):
    """A name, identity value or region code was rejected; the message says why."""


class UnlistedRegion(InvalidValue):
    """A region code that upstream does not list as a place."""

    def __init__(self, code: str) -> None:
        super().__init__(f"region {code!r} is not listed upstream")


class NotFound(LookupError):
    """The row does not exist or the user does not own it; both read the same."""

    def __init__(self) -> None:
        super().__init__("not found")


class LastCurrentEmail(Exception):
    """The change would leave a person without a current email address."""

    def __init__(self) -> None:
        super().__init__(
            "a person keeps at least one current email address; delete the person instead"
        )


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
# HA uses 32 lowercase hex characters; the wider rule keeps a future format working.
_HA_USER_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
USER_HEADER = "X-Remote-User-Id"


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
    first_buildout: bool
    """True when the listed place lies in the first build-out (EU and US)."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ListedPlace:
    """A place upstream lists, which a person can take as a legal region."""

    code: str
    label: str
    first_buildout: bool


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class HaUser:
    """The Home Assistant user a request comes from. Create with ``parse_ha_user``."""

    id: str


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Person:
    id: int
    display_name: str
    owner: HaUser | None
    """None for a person created with the CLI or before persons had owners."""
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


_DOMAIN_MESSAGES = {
    DomainProblem.NO_DOT: "email domain {domain!r} needs a dot",
    DomainProblem.INVALID: "email domain {domain!r} is not a valid domain name",
    DomainProblem.CHANGES_WHEN_ENCODED: (
        "email domain {domain!r} would become {encoded!r} when encoded;"
        " enter the domain in its xn-- form"
    ),
}


def _encode_domain(domain: str) -> str:
    try:
        return encode_domain(domain)
    except InvalidDomain as error:
        message = _DOMAIN_MESSAGES[error.problem].format(domain=domain, encoded=error.encoded)
        raise InvalidValue(message) from error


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


def parse_ha_user(values: Sequence[str]) -> HaUser:
    """Parse every ``X-Remote-User-Id`` value of one request; exactly one must be given.

    The message never repeats the value.
    """
    if len(values) != 1:
        raise InvalidValue(f"{USER_HEADER} must occur exactly once")
    (text,) = values
    if not _HA_USER_ID.fullmatch(text):
        raise InvalidValue(f"{USER_HEADER} is not a valid HA user ID")
    return HaUser(id=text)


def add_person(conn: sqlite3.Connection, display_name: str, *, now: datetime) -> int:
    return conn.execute(
        "INSERT INTO person (display_name, created_at, ha_key) VALUES (?, ?, ?)",
        (_person_name(display_name), utc_iso(now), _new_ha_key()),
    ).lastrowid


def _new_ha_key() -> str:
    """The random key of a person's HA entity ID; never made of the name or the row ID."""
    return secrets.token_hex(6)


def _person_name(display_name: str) -> str:
    """The name trimmed; refused when blank or when a letter could not use it (R29).

    The message names the rule, never the value.
    """
    name = display_name.strip()
    if not name:
        raise InvalidValue("a person needs a name")
    if not usable_name(name):
        raise InvalidValue(
            "a name may contain only letters, spaces, hyphens, apostrophes and periods"
        )
    return name


_NAME_PUNCTUATION = frozenset(" -.'\u2019")
_COMBINING = frozenset({"Mn", "Mc"})


def usable_name(name: str) -> bool:
    """R10's name rule: whether a letter can name the person as ``name``.

    After NFC, a usable name holds letters, combining marks directly after a
    letter or another mark, spaces, hyphens, periods and the apostrophes ' and
    \u2019, with at least one letter. Digits, brackets, ``@``, tabs and line
    breaks are refused, so a name cannot carry text a broker should not read.
    """
    after_letter = False
    for char in unicodedata.normalize("NFC", name):
        if unicodedata.category(char) in _COMBINING:
            if not after_letter:
                return False
        elif char.isalpha():
            after_letter = True
        elif char in _NAME_PUNCTUATION:
            after_letter = False
        else:
            return False
    return any(char.isalpha() for char in name)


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
        identity_id, created = _insert_identity(
            conn, person_id, value, IdentityStatus.CURRENT, created_at
        )
        if not created:
            return AddedIdentity(id=identity_id, created=False, warnings=())
        return AddedIdentity(
            id=identity_id, created=True, warnings=_shared_email_warnings(conn, person_id, value)
        )


def _insert_identity(
    conn: sqlite3.Connection,
    person_id: int,
    value: IdentityValue,
    status: IdentityStatus,
    created_at: str,
) -> tuple[int, bool]:
    """Store a value for a person unless they have it; return its ID and whether it is new."""
    existing = conn.execute(
        "SELECT id FROM identity WHERE person_id = ? AND kind = ? AND normalized = ?",
        (person_id, value.kind.value, value.normalized),
    ).fetchone()
    if existing is not None:
        return existing[0], False
    identity_id = conn.execute(
        "INSERT INTO identity (person_id, kind, value, normalized, status, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (
            person_id,
            value.kind.value,
            canonical_json(dataclasses.asdict(value)),
            value.normalized,
            status.value,
            created_at,
        ),
    ).lastrowid
    return identity_id, True


def set_identity_status(conn: sqlite3.Connection, identity_id: int, status: IdentityStatus) -> None:
    """Set an identity current or former; a former address's pending code dies."""
    with transaction(conn):
        cursor = conn.execute(
            "UPDATE identity SET status = ? WHERE id = ?", (status.value, identity_id)
        )
        _require_one(cursor, "identity", identity_id)
        _drop_code_if_former(conn, identity_id, status)


def _drop_code_if_former(
    conn: sqlite3.Connection, identity_id: int, status: IdentityStatus
) -> None:
    """A code can confirm only a current address (R3)."""
    if status is IdentityStatus.FORMER:
        conn.execute("DELETE FROM email_code WHERE identity_id = ?", (identity_id,))


def delete_identity(conn: sqlite3.Connection, identity_id: int) -> None:
    cursor = conn.execute("DELETE FROM identity WHERE id = ?", (identity_id,))
    _require_one(cursor, "identity", identity_id)


def add_region(conn: sqlite3.Connection, person_id: int, code_text: str, *, now: datetime) -> bool:
    """Give a person a region upstream lists. Returns False when they already held it."""
    region = parse_region_code(code_text)
    added_at = utc_iso(now)
    with transaction(conn):
        _require_person(conn, person_id)
        places = listed_codes(conn)
        if not places:
            raise LookupError("no legal regions known yet; run sync first")
        if region.code not in places:
            raise LookupError(f"unknown legal region {region.code!r}; see 'region list'")
        return _insert_region(conn, person_id, region.code, added_at)


def _insert_region(conn: sqlite3.Connection, person_id: int, code: str, added_at: str) -> bool:
    cursor = conn.execute(
        "INSERT INTO person_region (person_id, code, added_at) VALUES (?, ?, ?)"
        " ON CONFLICT DO NOTHING",
        (person_id, code, added_at),
    )
    return cursor.rowcount == 1


def remove_region(conn: sqlite3.Connection, person_id: int, code_text: str) -> None:
    """Take a region from a person, also one upstream no longer lists."""
    region = parse_region_code(code_text)
    with transaction(conn):
        _require_person(conn, person_id)
        if not _delete_region(conn, person_id, region.code):
            raise LookupError(f"person {person_id} has no region {region.code!r}")


def _delete_region(conn: sqlite3.Connection, person_id: int, code: str) -> bool:
    cursor = conn.execute(
        "DELETE FROM person_region WHERE person_id = ? AND code = ?", (person_id, code)
    )
    return cursor.rowcount == 1


def region_codes(conn: sqlite3.Connection, person_id: int) -> tuple[str, ...]:
    """Return one person's region codes in code order, listed or not."""
    _require_person(conn, person_id)
    rows = conn.execute(
        "SELECT code FROM person_region WHERE person_id = ? ORDER BY code", (person_id,)
    )
    return tuple(code for (code,) in rows)


def list_persons(conn: sqlite3.Connection) -> list[Person]:
    """Every person, with or without an owner; for the CLI."""
    return _load_persons(conn, "TRUE", ())


def find_person(conn: sqlite3.Connection, person_id: int) -> Person | None:
    """One person, with or without an owner; None when there is none with this ID."""
    persons = _load_persons(conn, "p.id = ?", (person_id,))
    return persons[0] if persons else None


def listed_places(conn: sqlite3.Connection) -> tuple[ListedPlace, ...]:
    """Every place upstream lists, in code order; empty before the first sync."""
    # A place stored before first_buildout existed lacks the field until the next sync.
    rows = conn.execute(
        "SELECT key, json_extract(fields, '$.label'),"
        " coalesce(json_extract(fields, '$.first_buildout'), 0)"
        " FROM upstream_record WHERE kind = 'place' AND removed_run IS NULL ORDER BY key"
    )
    return tuple(
        ListedPlace(code=code, label=label, first_buildout=bool(first_buildout))
        for code, label, first_buildout in rows
    )


def list_owned_persons(conn: sqlite3.Connection, owner: HaUser) -> list[Person]:
    """The persons ``owner`` owns, with identities and regions, in creation order."""
    return _load_persons(conn, "p.owner_user_id = ?", (owner.id,))


def owned_person(conn: sqlite3.Connection, owner: HaUser, person_id: int) -> Person:
    persons = _load_persons(conn, "p.owner_user_id = ? AND p.id = ?", (owner.id, person_id))
    if not persons:
        raise NotFound()
    return persons[0]


def add_owned_person(
    conn: sqlite3.Connection, owner: HaUser, display_name: str, email: Email, *, now: datetime
) -> int:
    """Add a person owned by ``owner`` with a first email address, current and unconfirmed."""
    name = _person_name(display_name)
    created_at = utc_iso(now)
    with transaction(conn):
        person_id = conn.execute(
            "INSERT INTO person (display_name, created_at, owner_user_id, ha_key)"
            " VALUES (?, ?, ?, ?)",
            (name, created_at, owner.id, _new_ha_key()),
        ).lastrowid
        _insert_identity(conn, person_id, email, IdentityStatus.CURRENT, created_at)
    return person_id


def delete_owned_person(conn: sqlite3.Connection, owner: HaUser, person_id: int) -> None:
    """Delete a person ``owner`` owns; their identities and regions go with them."""
    cursor = conn.execute(
        "DELETE FROM person WHERE id = ? AND owner_user_id = ?", (person_id, owner.id)
    )
    if cursor.rowcount == 0:
        raise NotFound()


def rename_owned_person(
    conn: sqlite3.Connection, owner: HaUser, person_id: int, display_name: str
) -> None:
    """Give a person ``owner`` owns a new name, under the same rule as at add."""
    cursor = conn.execute(
        "UPDATE person SET display_name = ? WHERE id = ? AND owner_user_id = ?",
        (_person_name(display_name), person_id, owner.id),
    )
    if cursor.rowcount == 0:
        raise NotFound()


def add_owned_identity(
    conn: sqlite3.Connection,
    owner: HaUser,
    person_id: int,
    value: IdentityValue,
    status: IdentityStatus,
    *,
    now: datetime,
) -> bool:
    """Add a value with its status. Returns False, writing nothing, when the person has it."""
    created_at = utc_iso(now)
    with transaction(conn):
        _require_owned_person(conn, owner, person_id)
        _, created = _insert_identity(conn, person_id, value, status, created_at)
        return created


def set_owned_identity_status(
    conn: sqlite3.Connection, owner: HaUser, identity_id: int, status: IdentityStatus
) -> None:
    """Set an identity current or former; the last current email address stays current.

    A former address's pending code dies.
    """
    with transaction(conn):
        last = _is_last_current_email(conn, owner, identity_id)
        if last and status is IdentityStatus.FORMER:
            raise LastCurrentEmail()
        conn.execute("UPDATE identity SET status = ? WHERE id = ?", (status.value, identity_id))
        _drop_code_if_former(conn, identity_id, status)


def delete_owned_identity(conn: sqlite3.Connection, owner: HaUser, identity_id: int) -> None:
    """Delete an identity, except a person's last current email address."""
    with transaction(conn):
        if _is_last_current_email(conn, owner, identity_id):
            raise LastCurrentEmail()
        conn.execute("DELETE FROM identity WHERE id = ?", (identity_id,))


def add_owned_region(
    conn: sqlite3.Connection,
    owner: HaUser,
    person_id: int,
    region: RegionCode,
    *,
    now: datetime,
) -> bool:
    """Give a person a region upstream lists. Returns False when they already held it."""
    added_at = utc_iso(now)
    with transaction(conn):
        _require_owned_person(conn, owner, person_id)
        if region.code not in listed_codes(conn):
            raise UnlistedRegion(region.code)
        return _insert_region(conn, person_id, region.code, added_at)


def remove_owned_region(
    conn: sqlite3.Connection, owner: HaUser, person_id: int, region: RegionCode
) -> None:
    """Take a region from a person, also one upstream no longer lists or one they lack."""
    with transaction(conn):
        _require_owned_person(conn, owner, person_id)
        _delete_region(conn, person_id, region.code)


def _load_persons(conn: sqlite3.Connection, where: str, params: tuple) -> list[Person]:
    """Persons matching ``where`` on ``person p``, with their identities and regions."""
    identities: dict[int, list[StoredIdentity]] = {}
    rows = conn.execute(
        "SELECT i.id, i.person_id, i.kind, i.value, i.status, i.verified_at"
        f" FROM identity i JOIN person p ON p.id = i.person_id WHERE {where} ORDER BY i.id",
        params,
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
    places = {place.code: place for place in listed_places(conn)}
    regions: dict[int, list[PersonRegion]] = {}
    for person_id, code in conn.execute(
        "SELECT r.person_id, r.code FROM person_region r JOIN person p ON p.id = r.person_id"
        f" WHERE {where} ORDER BY r.person_id, r.code",
        params,
    ):
        place = places.get(code)
        regions.setdefault(person_id, []).append(
            PersonRegion(
                code=code,
                listed=place is not None,
                first_buildout=place is not None and place.first_buildout,
            )
        )
    return [
        Person(
            id=person_id,
            display_name=name,
            owner=None if owner is None else HaUser(id=owner),
            identities=tuple(identities.get(person_id, ())),
            regions=tuple(regions.get(person_id, ())),
        )
        for person_id, name, owner in conn.execute(
            f"SELECT p.id, p.display_name, p.owner_user_id FROM person p WHERE {where}"
            " ORDER BY p.id",
            params,
        )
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


def listed_codes(conn: sqlite3.Connection) -> frozenset[str]:
    """The codes of every place upstream lists; empty before the first sync."""
    return frozenset(place.code for place in listed_places(conn))


def _require_person(conn: sqlite3.Connection, person_id: int) -> None:
    if conn.execute("SELECT 1 FROM person WHERE id = ?", (person_id,)).fetchone() is None:
        raise LookupError(f"person {person_id} does not exist")


def _require_owned_person(conn: sqlite3.Connection, owner: HaUser, person_id: int) -> None:
    row = conn.execute(
        "SELECT 1 FROM person WHERE id = ? AND owner_user_id = ?", (person_id, owner.id)
    ).fetchone()
    if row is None:
        raise NotFound()


def _is_last_current_email(conn: sqlite3.Connection, owner: HaUser, identity_id: int) -> bool:
    """Whether the identity is its person's only current email; NotFound unless owned."""
    row = conn.execute(
        "SELECT i.kind = :email AND i.status = :current AND NOT EXISTS"
        " (SELECT 1 FROM identity o WHERE o.person_id = i.person_id AND o.id != i.id"
        " AND o.kind = :email AND o.status = :current)"
        " FROM identity i JOIN person p ON p.id = i.person_id"
        " WHERE i.id = :id AND p.owner_user_id = :owner",
        {
            "email": IdentityKind.EMAIL.value,
            "current": IdentityStatus.CURRENT.value,
            "id": identity_id,
            "owner": owner.id,
        },
    ).fetchone()
    if row is None:
        raise NotFound()
    return bool(row[0])


def _require_one(cursor: sqlite3.Cursor, what: str, row_id: int) -> None:
    if cursor.rowcount == 0:
        raise LookupError(f"{what} {row_id} does not exist")
