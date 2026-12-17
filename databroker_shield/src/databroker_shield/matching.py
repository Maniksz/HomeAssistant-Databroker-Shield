"""Which brokers a mail sender points to, and how strong that evidence is.

Pure module: stored upstream records in, a ``DomainIndex`` out. Brokers and
platforms claim the hosts of their ``website``; an alias claims for its
canonical entry, and left-out entries claim nothing. Platforms never receive
evidence. Contact addresses match only as exact sender addresses, and only
when no website host claims the sender domain.
"""

import dataclasses
from collections.abc import Iterator, Mapping
from enum import StrEnum

from databroker_shield.domains import InvalidDomain, normalize_domain, website_hosts
from databroker_shield.sync import EntryRole, StoredRecord, classify_entries
from databroker_shield.upstream import RecordKey, RecordKind


class MatchKind(StrEnum):
    WEBSITE_DOMAIN = "website_domain"
    CONTACT_ADDRESS = "contact_address"


class FolderRole(StrEnum):
    """Where a mail lay: the main folder, or the spam folder."""

    MAIN = "main"
    JUNK = "junk"


class Strength(StrEnum):
    STRONG = "strong"
    WEAK = "weak"


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Sender:
    """A lowercased sender address with a normalized domain. Create with ``parse_sender``."""

    local: str
    domain: str

    @property
    def address(self) -> str:
        return f"{self.local}@{self.domain}"


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Match:
    broker_key: str
    kind: MatchKind


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class DomainIndex:
    """Create with ``build_index``."""

    hosts: Mapping[str, frozenset[str]]
    """Website host -> keys of the brokers and platforms that claim it."""
    platforms: frozenset[str]
    contacts: Mapping[str, frozenset[str]]
    """Exact contact address -> keys of the brokers that list it."""

    def claimants(self, domain: str) -> frozenset[str]:
        """Keys of every entry claiming ``domain`` or one of its parent domains."""
        return frozenset().union(*(self.hosts.get(name, ()) for name in _self_and_parents(domain)))

    def match(self, sender: Sender) -> tuple[Match, ...]:
        """Return the brokers ``sender`` is evidence for, in key order."""
        claimants = self.claimants(sender.domain)
        if claimants:
            return _matches(claimants - self.platforms, MatchKind.WEBSITE_DOMAIN)
        return _matches(self.contacts.get(sender.address, ()), MatchKind.CONTACT_ADDRESS)

    def strength(
        self, broker_key: str, kind: MatchKind, sender_domain: str, role: FolderRole
    ) -> Strength:
        """Strong only for a website domain this broker claims alone, in the main folder."""
        alone = kind is MatchKind.WEBSITE_DOMAIN and self.claimants(sender_domain) == {broker_key}
        return Strength.STRONG if alone and role is FolderRole.MAIN else Strength.WEAK


def parse_sender(text: str) -> Sender | None:
    """Parse ``local@domain``; ``None`` when it is no single readable address."""
    address = text.strip()
    if address.count("@") != 1 or any(char.isspace() for char in address):
        return None
    local, domain = address.split("@")
    try:
        return Sender(local=local.lower(), domain=normalize_domain(domain)) if local else None
    except InvalidDomain:
        return None


def build_index(records: Mapping[RecordKey, StoredRecord]) -> DomainIndex:
    roles = classify_entries(records)
    hosts: dict[str, set[str]] = {}
    contacts: dict[str, set[str]] = {}
    for key, owner in _owners(roles, records):
        fields = records[RecordKind.BROKER, key].fields
        for host in website_hosts(fields["website"] or ""):
            hosts.setdefault(host, set()).add(owner)
        _add_contact(contacts, fields["email"], owner, roles)
    for (kind, key), record in records.items():
        owner = _owner(key, roles, records)
        if kind is RecordKind.FOUND_CONTACT and not record.removed and owner is not None:
            _add_contact(contacts, record.fields["email"], owner, roles)
    return DomainIndex(
        hosts={host: frozenset(keys) for host, keys in hosts.items()},
        platforms=frozenset(key for key, role in roles.items() if role is EntryRole.PLATFORM),
        contacts={address: frozenset(keys) for address, keys in contacts.items()},
    )


def _owners(
    roles: Mapping[str, EntryRole], records: Mapping[RecordKey, StoredRecord]
) -> Iterator[tuple[str, str]]:
    """Yield (entry key, the broker or platform it claims for) for every claiming entry."""
    for key in roles:
        owner = _owner(key, roles, records)
        if owner is not None:
            yield key, owner


def _owner(
    key: str, roles: Mapping[str, EntryRole], records: Mapping[RecordKey, StoredRecord]
) -> str | None:
    if roles.get(key) is EntryRole.ALIAS:
        key = records[RecordKind.BROKER, key].fields["same_as"]
    return key if roles.get(key) in (EntryRole.BROKER, EntryRole.PLATFORM) else None


def _add_contact(
    contacts: dict[str, set[str]],
    email: str | None,
    owner: str,
    roles: Mapping[str, EntryRole],
) -> None:
    sender = None if email is None else parse_sender(email)
    if sender is not None and roles[owner] is EntryRole.BROKER:
        contacts.setdefault(sender.address, set()).add(owner)


def _matches(keys: frozenset[str] | tuple[()], kind: MatchKind) -> tuple[Match, ...]:
    return tuple(Match(broker_key=key, kind=kind) for key in sorted(keys))


def _self_and_parents(domain: str) -> Iterator[str]:
    labels = domain.split(".")
    for start in range(len(labels)):
        yield ".".join(labels[start:])
