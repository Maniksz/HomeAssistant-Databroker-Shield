"""Command line: parse arguments, call the modules, print results.

No business rules live here. Exit code 0 means done or up to date; 1 means
nothing was written and stderr has a one-line reason.
"""

import argparse
import dataclasses
import sqlite3
import sys
import urllib.request
from collections import Counter
from collections.abc import Callable, Sequence
from contextlib import closing
from datetime import UTC, datetime
from typing import TextIO

from databroker_shield import applicability, evidence, fetch, imap_client, people, scan, store
from databroker_shield.settings import DEFAULT_OPTIONS, load_options
from databroker_shield.sync import Change, ChangeType, Totals
from databroker_shield.upstream import ParseError, RecordKind

DEFAULT_DB = "databroker-shield.sqlite3"

_EXPECTED_ERRORS = (
    fetch.FetchError,
    imap_client.MailboxError,
    ParseError,
    store.SchemaTooNewError,
    LookupError,
    ValueError,
    sqlite3.Error,
)
_SHOWS_FIELDS = (ChangeType.CHANGED, ChangeType.READDED)
_NO_PLACES = "No legal regions yet; run sync first."
_REASONS = {
    applicability.Reason.NO_REGIONS: (
        "Person {person_id} has no legal region and gets no requests; see 'region add'."
    ),
    applicability.Reason.NO_PLACES: _NO_PLACES,
}


@dataclasses.dataclass(frozen=True, slots=True)
class _Env:
    out: TextIO
    err: TextIO
    opener: Callable
    clock: Callable[[], datetime]
    imap_factory: imap_client.Factory


def main(
    argv: Sequence[str] | None = None,
    *,
    out: TextIO | None = None,
    err: TextIO | None = None,
    opener: Callable = urllib.request.urlopen,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    imap_factory: imap_client.Factory = imap_client.tls_connection,
) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "sync" and args.from_dir and (args.repo or args.ref):
        parser.error("--from-dir cannot be combined with --repo or --ref")
    env = _Env(out or sys.stdout, err or sys.stderr, opener, clock, imap_factory)
    try:
        with closing(store.connect(args.db)) as conn:
            return args.handler(args, conn, env)
    except _EXPECTED_ERRORS as error:
        print(f"error: {error}", file=env.err)
        return 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="databroker-shield",
        description=(
            "Keep the data broker list current, manage protected persons"
            " and find broker mail in the work mailbox."
        ),
    )
    parser.add_argument("--db", default=DEFAULT_DB, help=f"database file (default {DEFAULT_DB})")
    commands = parser.add_subparsers(dest="command", required=True)

    sync = commands.add_parser("sync", help="update the broker list from upstream")
    sync.add_argument(
        "--from-dir", help="read brokers.json, more_brokers.json and laws.py from here"
    )
    sync.add_argument("--repo", help=f"GitHub repository (default {fetch.DEFAULT_REPO})")
    sync.add_argument("--ref", help=f"branch, tag or commit (default {fetch.DEFAULT_REF})")
    sync.set_defaults(handler=_sync)

    person = commands.add_parser(
        "person", help="add, list or delete persons, or show their brokers"
    )
    person_commands = person.add_subparsers(dest="action", required=True)
    person_add = person_commands.add_parser("add", help="add a person by name")
    person_add.add_argument("name")
    person_add.set_defaults(handler=_person_add)
    person_commands.add_parser(
        "list", help="list persons with identities and regions"
    ).set_defaults(handler=_person_list)
    person_delete = person_commands.add_parser(
        "delete", help="delete a person and their identities"
    )
    person_delete.add_argument("person_id", type=int)
    person_delete.set_defaults(handler=_person_delete)
    person_brokers = person_commands.add_parser(
        "brokers", help="list the entries a person's requests go to, with their legal bases"
    )
    person_brokers.add_argument("person_id", type=int)
    person_brokers.set_defaults(handler=_person_brokers)

    region = commands.add_parser(
        "region", help="list legal regions, give or take them from persons"
    )
    region_commands = region.add_subparsers(dest="action", required=True)
    region_commands.add_parser("list", help="list the legal regions upstream knows").set_defaults(
        handler=_region_list
    )
    region_add = region_commands.add_parser("add", help="give a person a legal region")
    region_add.add_argument("person_id", type=int)
    region_add.add_argument("code", help="a code from 'region list', e.g. eu")
    region_add.set_defaults(handler=_region_add)
    region_remove = region_commands.add_parser("remove", help="take a legal region from a person")
    region_remove.add_argument("person_id", type=int)
    region_remove.add_argument("code")
    region_remove.set_defaults(handler=_region_remove)

    scan_parser = commands.add_parser(
        "scan", help="read the work mailbox read-only and store evidence of broker mail"
    )
    scan_parser.add_argument(
        "--options",
        default=DEFAULT_OPTIONS,
        help=f"Home Assistant app options with the mailbox settings (default {DEFAULT_OPTIONS})",
    )
    scan_parser.set_defaults(handler=_scan)

    evidence_parser = commands.add_parser("evidence", help="list evidence found by scans")
    evidence_commands = evidence_parser.add_subparsers(dest="action", required=True)
    evidence_commands.add_parser("list", help="list every evidence row").set_defaults(
        handler=_evidence_list
    )

    identity = commands.add_parser("identity", help="add, retire or delete identities")
    identity_commands = identity.add_subparsers(dest="action", required=True)
    identity_add = identity_commands.add_parser("add", help="add an email, phone or postal address")
    identity_add.add_argument("person_id", type=int)
    value = identity_add.add_mutually_exclusive_group(required=True)
    value.add_argument("--email")
    value.add_argument("--phone", help="international form, e.g. +49 30 1234567")
    value.add_argument("--postal", nargs=4, metavar=("STREET", "POSTAL_CODE", "CITY", "COUNTRY"))
    identity_add.set_defaults(handler=_identity_add)
    identity_status = identity_commands.add_parser(
        "status", help="mark an identity current or former"
    )
    identity_status.add_argument("identity_id", type=int)
    identity_status.add_argument("status", choices=[s.value for s in people.IdentityStatus])
    identity_status.set_defaults(handler=_identity_status)
    identity_delete = identity_commands.add_parser("delete", help="delete an identity")
    identity_delete.add_argument("identity_id", type=int)
    identity_delete.set_defaults(handler=_identity_delete)
    return parser


def _sync(args: argparse.Namespace, conn: sqlite3.Connection, env: _Env) -> int:
    if args.from_dir:
        files = fetch.read_from_dir(args.from_dir)
    else:
        files = fetch.fetch_from_github(
            args.repo or fetch.DEFAULT_REPO, args.ref or fetch.DEFAULT_REF, opener=env.opener
        )
    result = store.sync_upstream(
        conn,
        brokers_body=files.brokers_body,
        more_body=files.more_body,
        laws_body=files.laws_body,
        source=files.source,
        commit_sha=files.commit_sha,
        now=env.clock(),
    )
    for (kind, key), reason in result.invalid.items():
        print(
            _shown(f"warning: invalid {kind.value} entry {key!r} kept as stored: {reason}"),
            file=env.err,
        )
    for warning in result.warnings:
        print(_shown(f"warning: {warning}"), file=env.err)
    commit = f" (commit {files.commit_sha[:7]})" if files.commit_sha else ""
    print(f"Source: {files.source}{commit}", file=env.out)
    if not result.applied:
        print("Up to date: same upstream files as the last sync.", file=env.out)
    for line in _change_lines(result.changes):
        print(_shown(line), file=env.out)
    print(_totals_line(result.totals), file=env.out)
    # By ID, not name: every Home Assistant admin can read the sync log.
    for orphan in result.orphaned:
        print(
            _shown(
                f"warning: person {orphan.person_id} holds region {orphan.code!r},"
                " which upstream no longer lists"
            ),
            file=env.err,
        )
    return 0


def _shown(text: str) -> str:
    """Escape control characters so upstream text cannot steer the terminal."""
    return "".join(
        char if char.isprintable() else char.encode("unicode_escape").decode("ascii")
        for char in text
    )


def _change_lines(changes: list[Change]) -> list[str]:
    lines = [_change_line(change) for change in changes]
    counts = Counter((change.kind, change.type) for change in changes)
    for kind in RecordKind:
        shown = [
            f"{count} {change_type.value}"
            for change_type in ChangeType
            if (count := counts[kind, change_type])
        ]
        if shown:
            lines.append(f"{kind.value}: {', '.join(shown)}")
    return lines


def _change_line(change: Change) -> str:
    line = f"{change.type.value}  {change.kind.value}  {change.key}"
    if change.name:
        line += f'  "{change.name}"'
    if change.type in _SHOWS_FIELDS and change.fields:
        line += f"  fields: {', '.join(change.fields)}"
    return line


def _totals_line(totals: Totals) -> str:
    return (
        f"Active: {totals.brokers} brokers, {totals.platforms} platforms, {totals.aliases} aliases"
    )


def _person_add(args: argparse.Namespace, conn: sqlite3.Connection, env: _Env) -> int:
    person_id = people.add_person(conn, args.name, now=env.clock())
    print(f"Added person {person_id}: {args.name.strip()}", file=env.out)
    return 0


def _person_list(args: argparse.Namespace, conn: sqlite3.Connection, env: _Env) -> int:
    persons = people.list_persons(conn)
    if not persons:
        print("No persons.", file=env.out)
    for person in persons:
        print(f"{person.id}  {person.display_name}", file=env.out)
        for identity in person.identities:
            print(f"    identity {identity.id}  {_identity_text(identity)}", file=env.out)
        for region in person.regions:
            note = "" if region.listed else " (no longer listed upstream)"
            print(_shown(f"    region {region.code}{note}"), file=env.out)
        if not person.regions:
            print("    no legal region: gets no requests", file=env.out)
    return 0


def _identity_text(identity: people.StoredIdentity) -> str:
    value = identity.value
    text = f"{value.kind.value}  {_value_text(value)}  {identity.status.value}"
    if isinstance(value, people.Email):
        text += "  verified" if identity.verified_at else "  unverified"
    return text


def _value_text(value: people.IdentityValue) -> str:
    if isinstance(value, people.PostalAddress):
        return f"{value.street}, {value.postal_code} {value.city}, {value.country}"
    return value.normalized


def _person_delete(args: argparse.Namespace, conn: sqlite3.Connection, env: _Env) -> int:
    people.delete_person(conn, args.person_id)
    print(f"Deleted person {args.person_id} and their identities", file=env.out)
    return 0


def _identity_add(args: argparse.Namespace, conn: sqlite3.Connection, env: _Env) -> int:
    added = people.add_identity(conn, args.person_id, _identity_value(args), now=env.clock())
    for warning in added.warnings:
        print(f"warning: {warning}", file=env.err)
    if added.created:
        print(f"Added identity {added.id} to person {args.person_id}", file=env.out)
    else:
        print(f"Person {args.person_id} already has this value (identity {added.id})", file=env.out)
    return 0


def _identity_value(args: argparse.Namespace) -> people.IdentityValue:
    if args.email is not None:
        return people.parse_email(args.email)
    if args.phone is not None:
        return people.parse_phone(args.phone)
    street, postal_code, city, country = args.postal
    return people.parse_postal_address(
        street=street, postal_code=postal_code, city=city, country=country
    )


def _identity_status(args: argparse.Namespace, conn: sqlite3.Connection, env: _Env) -> int:
    people.set_identity_status(conn, args.identity_id, people.IdentityStatus(args.status))
    print(f"Identity {args.identity_id} is now {args.status}", file=env.out)
    return 0


def _identity_delete(args: argparse.Namespace, conn: sqlite3.Connection, env: _Env) -> int:
    people.delete_identity(conn, args.identity_id)
    print(f"Deleted identity {args.identity_id}", file=env.out)
    return 0


def _person_brokers(args: argparse.Namespace, conn: sqlite3.Connection, env: _Env) -> int:
    regions = people.region_codes(conn, args.person_id)
    result = applicability.applicable_entries(regions, store.load_current(conn), env.clock())
    if isinstance(result, applicability.Reason):
        print(_REASONS[result].format(person_id=args.person_id), file=env.out)
        return 0
    for entry in result.brokers:
        print(_shown(_entry_line(entry)), file=env.out)
    for title, entries in (
        ("Platform accounts:", result.platforms),
        ("Business data:", result.business),
    ):
        print(title, file=env.out)
        for entry in entries:
            print(_shown(f"    {_entry_line(entry)}"), file=env.out)
    print(
        f"Applies: {len(result.brokers)} brokers, {len(result.platforms)} platform accounts,"
        f" {len(result.business)} business-data entries",
        file=env.out,
    )
    return 0


def _entry_line(entry: applicability.Entry) -> str:
    return f'{entry.key}  "{entry.name}"  {"; ".join(map(_basis_text, entry.bases))}'


def _basis_text(basis: applicability.Basis) -> str:
    regions = ", ".join(basis.regions)
    if basis.law is None:
        return f"{basis.kind.value} for {regions}"
    return f"{basis.kind.value} {basis.law} for {regions}"


def _region_list(args: argparse.Namespace, conn: sqlite3.Connection, env: _Env) -> int:
    records = store.load_current(conn)
    places = applicability.active_fields(records, RecordKind.PLACE)
    if not places:
        print(_NO_PLACES, file=env.out)
    for code in sorted(places):
        law = places[code]["law"]
        law_name = records[RecordKind.LAW, law].fields["name"]
        print(_shown(f"{code}  {places[code]['label']}  {law}  {law_name}"), file=env.out)
    return 0


def _region_add(args: argparse.Namespace, conn: sqlite3.Connection, env: _Env) -> int:
    code = people.parse_region_code(args.code).code
    if people.add_region(conn, args.person_id, code, now=env.clock()):
        print(f"Added region {code} to person {args.person_id}", file=env.out)
    else:
        print(f"Person {args.person_id} already has region {code}", file=env.out)
    return 0


def _region_remove(args: argparse.Namespace, conn: sqlite3.Connection, env: _Env) -> int:
    code = people.parse_region_code(args.code).code
    people.remove_region(conn, args.person_id, code)
    print(f"Removed region {code} from person {args.person_id}", file=env.out)
    return 0


def _scan(args: argparse.Namespace, conn: sqlite3.Connection, env: _Env) -> int:
    result = scan.run(conn, lambda: load_options(args.options), factory=env.imap_factory)
    for role, counts in result.counts.items():
        print(
            f"{role.value}: {counts.read} read, {counts.matched} matched, {counts.skipped} skipped",
            file=env.out,
        )
    for row in result.rows:
        print(_shown(f"{row.outcome.value}  {_evidence_line(row.graded)}"), file=env.out)
    return 0


def _evidence_list(args: argparse.Namespace, conn: sqlite3.Connection, env: _Env) -> int:
    rows = evidence.list_evidence(conn)
    if not rows:
        print("No evidence yet.", file=env.out)
    for row in rows:
        print(_shown(_evidence_line(row)), file=env.out)
    return 0


def _evidence_line(graded: evidence.GradedEvidence) -> str:
    """One row without its mailbox address, which is never printed."""
    row = graded.evidence
    name = "(unknown)" if graded.name is None else f'"{graded.name}"'
    line = (
        f"{row.broker_key}  {name}  {graded.strength.value}  {row.sender_domain}"
        f"  {row.role.value}  {row.first_received.isoformat()} .. {row.last_received.isoformat()}"
    )
    return line if graded.listed else f"{line}  (no longer listed upstream)"
