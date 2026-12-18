"""The dashboard card as a Lovelace resource: the app slug, the card module and reconcile.

Pure module: the container hostname, the shipped card source, the version and
Core's resource list in, closed values and the commands to send out. No
network, no file, no clock.

The card is registered as a ``data:`` URL module. The app's own resources are
exactly those whose URL starts with ``OWN_PREFIX``; nothing else is ever
created, updated or deleted. The module holds only shipped code, the slug and
the version, nothing about the household.
"""

import dataclasses
import json
import re
from collections.abc import Mapping, Sequence
from urllib.parse import quote

MARKER = "/* databroker-shield-card */"
"""The card source's first line; it makes the app's resource URLs recognisable."""
PLACEHOLDER = 'const APP = { slug: null, version: "dev" };'
"""The one source line that ``build_module`` fills with the slug and version."""
DATA_HEADER = "data:text/javascript;charset=utf-8,"
OWN_PREFIX = DATA_HEADER + quote(MARKER, safe="")
MODULE = "module"
"""Core's resource type for an ES module."""

_HOSTNAME = re.compile(r"(?:local|[0-9a-f]{8})-databroker-shield")


@dataclasses.dataclass(frozen=True, slots=True)
class AppSlug:
    """The Supervisor slug, such as ``local_databroker_shield``. Create with ``parse_slug``."""

    value: str


def parse_slug(hostname: str) -> AppSlug | None:
    """The slug from the container hostname, which the Supervisor sets with ``-`` for ``_``.

    None when the hostname is not this app's.
    """
    if _HOSTNAME.fullmatch(hostname) is None:
        return None
    return AppSlug(hostname.replace("-", "_"))


@dataclasses.dataclass(frozen=True, slots=True)
class CardModule:
    """The card source with the app constant filled in. Create with ``build_module``."""

    text: str

    @property
    def url(self) -> str:
        """The ``data:`` URL: every byte but ASCII letters, digits and ``-._~`` escaped."""
        return DATA_HEADER + quote(self.text, safe="")


def build_module(source: str, slug: AppSlug | None, version: str) -> CardModule:
    """Replace the placeholder line with the JSON-encoded slug (or ``null``) and version.

    Raises ValueError when the source does not start with the marker line or does
    not hold exactly one placeholder line.
    """
    if not source.startswith(MARKER + "\n"):
        raise ValueError("the card source must start with its marker line")
    lines = source.split("\n")
    found = [index for index, line in enumerate(lines) if line == PLACEHOLDER]
    if len(found) != 1:
        raise ValueError("the card source must hold exactly one placeholder line")
    shown = json.dumps(None if slug is None else slug.value)
    lines[found[0]] = f"const APP = {{ slug: {shown}, version: {json.dumps(version)} }};"
    return CardModule("\n".join(lines))


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class OwnResource:
    """One of the app's resources as Core lists it."""

    resource_id: str
    res_type: str | None
    """None when Core's entry has no string type."""
    url: str


@dataclasses.dataclass(frozen=True, slots=True)
class ResourceList:
    """The app's own resources in Core's order. Create with ``parse``."""

    own: tuple[OwnResource, ...]

    @classmethod
    def parse(cls, items: Sequence[object]) -> ResourceList:
        """Keep the entries with a string ID and a string URL starting with ``OWN_PREFIX``."""
        return cls(tuple(own for item in items if (own := _own(item)) is not None))


def _own(item: object) -> OwnResource | None:
    if not isinstance(item, Mapping):
        return None
    resource_id, res_type, url = item.get("id"), item.get("type"), item.get("url")
    if not isinstance(resource_id, str) or not isinstance(url, str):
        return None
    if not url.startswith(OWN_PREFIX):
        return None
    return OwnResource(
        resource_id=resource_id,
        res_type=res_type if isinstance(res_type, str) else None,
        url=url,
    )


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Create:
    url: str

    def payload(self) -> dict[str, str]:
        """The WebSocket command without its message ID."""
        return {"type": "lovelace/resources/create", "res_type": MODULE, "url": self.url}


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Update:
    resource_id: str
    url: str

    def payload(self) -> dict[str, str]:
        """The WebSocket command without its message ID."""
        return {
            "type": "lovelace/resources/update",
            "resource_id": self.resource_id,
            "res_type": MODULE,
            "url": self.url,
        }


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Delete:
    resource_id: str

    def payload(self) -> dict[str, str]:
        """The WebSocket command without its message ID."""
        return {"type": "lovelace/resources/delete", "resource_id": self.resource_id}


type Action = Create | Update | Delete


def reconcile(resources: ResourceList, desired: CardModule | None) -> tuple[Action, ...]:
    """What to send so Core holds exactly one own resource with the desired module.

    With ``desired`` None (option off) every own resource is deleted. Otherwise the
    first own resource is updated in place when its URL or type differs, the rest
    are deleted, and a create is sent only when there is none. An empty tuple
    means Core already holds the desired state.
    """
    own = resources.own
    if desired is None:
        return tuple(Delete(resource_id=entry.resource_id) for entry in own)
    if not own:
        return (Create(url=desired.url),)
    first, *rest = own
    keep: tuple[Action, ...] = ()
    if first.url != desired.url or first.res_type != MODULE:
        keep = (Update(resource_id=first.resource_id, url=desired.url),)
    return keep + tuple(Delete(resource_id=entry.resource_id) for entry in rest)
