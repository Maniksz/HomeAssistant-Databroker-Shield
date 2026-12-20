"""App-wide metric counters: how many letters reached an answer or an end, ever.

A counter lives in ``metric_total`` under its name and never goes down, not even
when a person and their letters are deleted (R20), because it names no person
and no letter. Each counter rises in the same transaction as the event that
earned it. The outcome's ``counted_<name>`` flag guards it, so a letter raises
each counter at most once however often its replies are read again.
"""

import sqlite3
from enum import StrEnum


class Counter(StrEnum):
    """A counter of letters; the value is its ``metric_total`` name and its flag's suffix."""

    ANSWERED = "answered"
    """Letters with at least one human answer: any reply but a receipt or a bounce."""
    DELETED = "deleted"
    NO_DATA = "no_data"
    REFUSED = "refused"
    """Refused by the broker, not by the mail server."""
    UNDELIVERABLE = "undeliverable"

    @property
    def flag(self) -> str:
        """The ``outcome`` column that marks a letter as counted."""
        return f"counted_{self.value}"


def bump(conn: sqlite3.Connection, counter: Counter) -> None:
    """Raise ``counter`` by one; runs inside the caller's transaction."""
    conn.execute(
        "INSERT INTO metric_total (name, value) VALUES (?, 1)"
        " ON CONFLICT (name) DO UPDATE SET value = value + 1",
        (counter.value,),
    )
