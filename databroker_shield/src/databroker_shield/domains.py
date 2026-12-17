"""Domain names in one normal form: lowercase, IDNA-encoded, without ``www.``.

Pure module. ``encode_domain`` is the IDNA core that email addresses and
broker websites share. Errors carry a problem code instead of user-facing
wording, so each caller words its own message.
"""

import re
import urllib.parse
from enum import StrEnum

_LETTERS_DIGITS_HYPHENS = re.compile(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+")
_WEBSITE_SEPARATORS = re.compile(r"[;,\s]+")


class DomainProblem(StrEnum):
    NO_DOT = "no_dot"
    INVALID = "invalid"
    CHANGES_WHEN_ENCODED = "changes_when_encoded"
    NOT_LETTERS_DIGITS_HYPHENS = "not_letters_digits_hyphens"


class InvalidDomain(ValueError):
    """A domain was rejected; ``problem`` says why."""

    def __init__(self, problem: DomainProblem, *, encoded: str | None = None) -> None:
        self.problem = problem
        self.encoded = encoded
        """The IDNA form, for ``CHANGES_WHEN_ENCODED``."""


def encode_domain(domain: str) -> str:
    """Return ``domain`` in IDNA form; an ASCII domain comes back as given."""
    if "." not in domain:
        raise InvalidDomain(DomainProblem.NO_DOT)
    try:
        encoded = domain.encode("idna").decode("ascii")
        # An ASCII domain is already in wire form, xn-- labels included: only Unicode can change.
        changes = not domain.isascii() and encoded.encode("ascii").decode("idna") != domain
    except UnicodeError:
        # The decode fails too, e.g. on a broken xn-- label next to Unicode ones.
        raise InvalidDomain(DomainProblem.INVALID) from None
    if changes:
        raise InvalidDomain(DomainProblem.CHANGES_WHEN_ENCODED, encoded=encoded)
    return encoded


def normalize_domain(text: str) -> str:
    """Return a domain lowercased, without one trailing dot, IDNA-encoded.

    The result holds only letters, digits, hyphens and dots.
    """
    encoded = encode_domain(text.strip().lower().removesuffix("."))
    if not _LETTERS_DIGITS_HYPHENS.fullmatch(encoded):
        raise InvalidDomain(DomainProblem.NOT_LETTERS_DIGITS_HYPHENS)
    return encoded


def website_hosts(website: str) -> frozenset[str]:
    """Return the normalized hosts in a broker's ``website`` value.

    The value may list several URLs or bare hosts. A token without a usable
    host is dropped, and a leading ``www.`` is removed.
    """
    hosts = set()
    for token in _WEBSITE_SEPARATORS.split(website):
        host = _host_of(token)
        if host is not None:
            hosts.add(host)
    return frozenset(hosts)


def _host_of(token: str) -> str | None:
    url = token if "://" in token else f"https://{token}"
    try:
        host = urllib.parse.urlsplit(url).hostname
    except ValueError:
        return None
    if host is None:
        return None
    try:
        return normalize_domain(host.removeprefix("www."))
    except InvalidDomain:
        return None
