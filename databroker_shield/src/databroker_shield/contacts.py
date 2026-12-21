"""The address a letter to a broker goes to, chosen from the upstream records.

Pure module: stored upstream records in, one address or why there is none out.
An address the broker itself named in a reply, on its own website domain,
comes first; the scan learns it. Then upstream's correction rules, in this order:

1. a ``found`` contact flagged ``preferred`` wins, also when it gives a form
   only and no email;
2. otherwise the registry ``email``, unless it is listed as a dead address;
3. otherwise a ``found`` email;
4. otherwise none, so the broker takes requests by form only.

``recipient`` names the broker of a letter to the chosen address: the
entry's name, and the request subject of the found contact, else the entry's.
Approval and the sender both build it here, so the broker part they hash is
the same.

An alias resolves through its main entry. Upstream is third-party text on a
moving branch, so the chosen candidate counts only as one plain ASCII address
(an RFC 5322 dot-atom before the ``@``, letters, digits and hyphens after it),
and never when it is the work mailbox or a person's own address. A candidate
that fails gives no contact; the next rule is not tried.
"""

import re
import sqlite3
from collections.abc import Collection, Mapping
from enum import StrEnum
from types import MappingProxyType

from databroker_shield.domains import InvalidDomain, encode_domain
from databroker_shield.letters import Recipient
from databroker_shield.sync import StoredRecord
from databroker_shield.upstream import RecordKey, RecordKind

_ATOM = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
_LABEL = r"[A-Za-z0-9-]+"
# RFC 5322's dot-atom local part and a domain of letters, digits and hyphens: no
# display name, brackets, comma, space, control character, comment or literal.
_PLAIN_ADDRESS = re.compile(rf"{_ATOM}(?:\.{_ATOM})*@{_LABEL}(?:\.{_LABEL})+")
_NOTHING_LEARNED: Mapping[str, str] = MappingProxyType({})


class NoContact(StrEnum):
    """Why a broker has no address a letter can go to."""

    NO_ADDRESS = "no_address"
    """Upstream gives no email for the broker, or no longer lists it."""
    UNUSABLE = "unusable"
    """The chosen email is not one plain ASCII address."""
    OWN_ADDRESS = "own_address"
    """The chosen email is the work mailbox or a person's address."""


def resolve(
    records: Mapping[RecordKey, StoredRecord],
    broker_key: str,
    own_addresses: Collection[str],
    *,
    learned: Mapping[str, str] = _NOTHING_LEARNED,
) -> str | NoContact:
    """Return the address a letter to ``broker_key`` goes to.

    ``own_addresses`` are the work mailbox and every person's addresses; they
    compare in any case. ``learned`` maps a broker's main key to the address it
    named in a reply, on its own website domain (``scan``), by its own or its main
    key; while upstream still
    lists the broker, that address wins, unless it is unusable or one's own.
    """
    candidate = _candidate(records, broker_key)
    if candidate is None:
        return NoContact.NO_ADDRESS
    named = learned.get(broker_key) or learned.get(_main_key(records, broker_key))
    if named is not None and _plain_address(named) and not _own(named, own_addresses):
        return named
    if not _plain_address(candidate):
        return NoContact.UNUSABLE
    if _own(candidate, own_addresses):
        return NoContact.OWN_ADDRESS
    return candidate


def _own(address: str, own_addresses: Collection[str]) -> bool:
    return address.lower() in {own.lower() for own in own_addresses}


def learned_addresses(conn: sqlite3.Connection) -> Mapping[str, str]:
    """Broker key -> the address the broker named for requests, as the scan learned it."""
    return dict(conn.execute("SELECT broker_key, address FROM broker_address"))


def recipient(
    records: Mapping[RecordKey, StoredRecord], broker_key: str, address: str
) -> Recipient:
    """The broker as a letter to ``address`` names it, as upstream lists it now.

    An alias reads its main entry and keeps its own key. A found contact's request
    subject corrects the entry's; its name does not replace the entry's.
    """
    key = _main_key(records, broker_key)
    entry = _active(records, RecordKind.BROKER, key) or {}
    found = _active(records, RecordKind.FOUND_CONTACT, key) or {}
    return Recipient(
        key=broker_key,
        name=entry.get("name"),
        address=address,
        request_subject=found.get("request_subject") or entry.get("request_subject"),
    )


def _candidate(records: Mapping[RecordKey, StoredRecord], broker_key: str) -> str | None:
    key = _main_key(records, broker_key)
    entry = _active(records, RecordKind.BROKER, key)
    if entry is None:
        return None
    found = _active(records, RecordKind.FOUND_CONTACT, key)
    if found is not None and found["preferred"]:
        return found["email"]
    email = entry["email"]
    if email is not None and _active(records, RecordKind.DEAD_ADDRESS, email.lower()) is None:
        return email
    return None if found is None else found["email"]


def _main_key(records: Mapping[RecordKey, StoredRecord], broker_key: str) -> str:
    """The key of the entry an alias points to, else ``broker_key`` itself."""
    entry = _active(records, RecordKind.BROKER, broker_key) or {}
    return entry.get("same_as") or broker_key


def _active(
    records: Mapping[RecordKey, StoredRecord], kind: RecordKind, key: str
) -> Mapping[str, object] | None:
    """The fields of one record upstream still lists, else None.

    A direct lookup: called per broker, so it must not scan every record.
    """
    record = records.get((kind, key))
    return None if record is None or record.removed else record.fields


def _plain_address(candidate: str) -> bool:
    """One ASCII dot-atom ``local@domain`` whose domain passes IDNA encoding."""
    if not _PLAIN_ADDRESS.fullmatch(candidate):
        return False
    try:
        encode_domain(candidate.partition("@")[2])
    except InvalidDomain:
        return False
    return True
