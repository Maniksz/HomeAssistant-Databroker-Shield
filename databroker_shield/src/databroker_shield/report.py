"""Output wording shared by the command line and the app's status block.

Each function returns one unescaped line; the caller passes every line it
prints through ``shown``, so upstream or server text cannot add lines or
control codes. Mailbox addresses are never part of a line, and persons
appear only by ID.
"""

from collections import Counter
from collections.abc import Iterable

from databroker_shield.evidence import GradedEvidence
from databroker_shield.matching import FolderRole
from databroker_shield.scan import Reported, RoleCounts
from databroker_shield.store import OrphanedRegion
from databroker_shield.sync import Change, ChangeType, Totals
from databroker_shield.upstream import RecordKey, RecordKind


def shown(text: str) -> str:
    """Escape control characters so upstream text cannot steer the terminal."""
    return "".join(
        char if char.isprintable() else char.encode("unicode_escape").decode("ascii")
        for char in text
    )


def count_lines(changes: Iterable[Change]) -> list[str]:
    """One line per record kind that changed, with its count per change type."""
    counts = Counter((change.kind, change.type) for change in changes)
    lines = []
    for kind in RecordKind:
        parts = [
            f"{count} {change_type.value}"
            for change_type in ChangeType
            if (count := counts[kind, change_type])
        ]
        if parts:
            lines.append(f"{kind.value}: {', '.join(parts)}")
    return lines


def commit_suffix(commit_sha: str | None) -> str:
    return f" (commit {commit_sha[:7]})" if commit_sha else ""


def totals_line(totals: Totals) -> str:
    return (
        f"Active: {totals.brokers} brokers, {totals.platforms} platforms, {totals.aliases} aliases"
    )


def invalid_line(key: RecordKey, reason: str) -> str:
    kind, name = key
    return f"warning: invalid {kind.value} entry {name!r} kept as stored: {reason}"


def warning_line(warning: str) -> str:
    return f"warning: {warning}"


def orphan_line(orphan: OrphanedRegion) -> str:
    # By ID, not name: every Home Assistant admin can read the log.
    return (
        f"warning: person {orphan.person_id} holds region {orphan.code!r},"
        " which upstream no longer lists"
    )


def role_counts_line(role: FolderRole, counts: RoleCounts) -> str:
    return f"{role.value}: {counts.read} read, {counts.matched} matched, {counts.skipped} skipped"


def reported_line(row: Reported) -> str:
    return f"{row.outcome.value}  {evidence_line(row.graded)}"


def evidence_line(graded: GradedEvidence) -> str:
    """One row without its mailbox address, which is never printed."""
    row = graded.evidence
    name = "(unknown)" if graded.name is None else f'"{graded.name}"'
    line = (
        f"{row.broker_key}  {name}  {graded.strength.value}  {row.sender_domain}"
        f"  {row.role.value}  {row.first_received.isoformat()} .. {row.last_received.isoformat()}"
    )
    return line if graded.listed else f"{line}  (no longer listed upstream)"
