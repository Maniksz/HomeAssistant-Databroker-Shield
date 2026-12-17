"""Sync the ``new`` upstream fixture into a test database."""

import sqlite3
from datetime import datetime
from pathlib import Path

from databroker_shield import store

UPSTREAM = Path(__file__).parent / "fixtures" / "upstream" / "new"


def sync_fixture(conn: sqlite3.Connection, *, now: datetime, without: str | None = None) -> None:
    """Sync the fixture; ``without`` drops that region's line from the law table."""
    laws = (UPSTREAM / "laws.py").read_bytes()
    if without is not None:
        lines = laws.splitlines(keepends=True)
        kept = [line for line in lines if not line.startswith(f"    '{without}': ".encode())]
        if len(kept) != len(lines) - 1:
            raise AssertionError(f"the law table has no single line for {without!r}")
        laws = b"".join(kept)
    store.sync_upstream(
        conn,
        brokers_body=(UPSTREAM / "brokers.json").read_bytes(),
        more_body=(UPSTREAM / "more_brokers.json").read_bytes(),
        laws_body=laws,
        source="dir:fixture",
        commit_sha=None,
        now=now,
    )
