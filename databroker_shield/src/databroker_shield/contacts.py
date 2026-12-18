"""The address a letter to a broker goes to, chosen from the upstream records.

Pure module: stored upstream records in, one address or why there is none out.
It follows upstream's correction rules, in this order:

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
from collections.abc import Collection, Mapping
from enum import StrEnum

from databroker_shield.applicability import active_fields
from databroker_shield.domains import InvalidDomain, encode_domain
from databroker_shield.letters import Recipient
from databroker_shield.sync import StoredRecord
from databroker_shield.upstream import RecordKey, RecordKind

_ATOM = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
_LABEL = r"[A-Za-z0-9-]+"
# RFC 5322's dot-atom local part and a domain of letters, digits and hyphens: no
# display name, brackets, comma, space, control character, comment or literal.
_PLAIN_ADDRESS = re.compile(rf"{_ATOM}(?:\.{_ATOM})*@{_LABEL}(?:\.{_LABEL})+")


class NoContact(StrEnum):
    """Why a broker has no address a letter can go to."""

    NO_ADDRESS = "no_address"
    """Upstream gives no email for the broker, or no longer lists it."""
    UNUSABLE = "unusable"
    """The chosen email is not one plain ASCII address."""
    OWN_ADDRESS = "own_address"
    """The chosen email is the work mailbox or a person's address."""


def resolve(
    records: Mapping[RecordKey, StoredRecord], broker_key: str, own_addresses: Collection[str]
) -> str | NoContact:
    """Return the address a letter to ``broker_key`` goes to, as upstream gives it.

    ``own_addresses`` are the work mailbox and every person's addresses; they
    compare in any case.
    """
    candidate = _candidate(records, broker_key)
    if candidate is None:
        return NoContact.NO_ADDRESS
    if not _plain_address(candidate):
        return NoContact.UNUSABLE
    if candidate.lower() in {address.lower() for address in own_addresses}:
        return NoContact.OWN_ADDRESS
    return candidate


def recipient(
    records: Mapping[RecordKey, StoredRecord], broker_key: str, address: str
) -> Recipient:
    """The broker as a letter to ``address`` names it, as upstream lists it now.

    An alias reads its main entry and keeps its own key. A found contact's request
    subject corrects the entry's; its name does not replace the entry's.
    """
    brokers = active_fields(records, RecordKind.BROKER)
    key = brokers.get(broker_key, {}).get("same_as") or broker_key
    entry = brokers.get(key, {})
    found = active_fields(records, RecordKind.FOUND_CONTACT).get(key, {})
    return Recipient(
        key=broker_key,
        name=entry.get("name"),
        address=address,
        request_subject=found.get("request_subject") or entry.get("request_subject"),
    )


def _candidate(records: Mapping[RecordKey, StoredRecord], broker_key: str) -> str | None:
    brokers = active_fields(records, RecordKind.BROKER)
    key = brokers.get(broker_key, {}).get("same_as") or broker_key
    if key not in brokers:
        return None
    found = active_fields(records, RecordKind.FOUND_CONTACT).get(key)
    if found is not None and found["preferred"]:
        return found["email"]
    email = brokers[key]["email"]
    if email is not None and email.lower() not in active_fields(records, RecordKind.DEAD_ADDRESS):
        return email
    return None if found is None else found["email"]


def _plain_address(candidate: str) -> bool:
    """One ASCII dot-atom ``local@domain`` whose domain passes IDNA encoding."""
    if not _PLAIN_ADDRESS.fullmatch(candidate):
        return False
    try:
        encode_domain(candidate.partition("@")[2])
    except InvalidDomain:
        return False
    return True
