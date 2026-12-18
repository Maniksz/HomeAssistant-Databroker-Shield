"""German place names and the order the region picker offers places in."""

import contextlib
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from databroker_shield import people, region_names, store

FIXTURE = Path(__file__).parent / "fixtures" / "upstream" / "new"


class NameTest(unittest.TestCase):
    def test_every_upstream_place_has_a_german_name(self) -> None:
        db = Path(tempfile.mkdtemp()) / "places.sqlite3"
        with contextlib.closing(store.connect(db)) as conn:
            store.sync_upstream(
                conn,
                brokers_body=(FIXTURE / "brokers.json").read_bytes(),
                more_body=(FIXTURE / "more_brokers.json").read_bytes(),
                laws_body=(FIXTURE / "laws.py").read_bytes(),
                source="dir:fixture",
                commit_sha=None,
                now=datetime(2026, 12, 18, tzinfo=UTC),
            )
            codes = {place.code for place in people.listed_places(conn)}
        self.assertEqual(len(codes), 69)
        self.assertEqual(codes - region_names.NAMES.keys(), set())

    def test_a_place_without_a_german_name_shows_upstreams_label(self) -> None:
        self.assertEqual(region_names.name("atlantis", "Atlantis"), "Atlantis")
        self.assertEqual(region_names.name("brazil", "Brazil"), "Brasilien")

    def test_the_picker_puts_the_eu_first_and_other_us_states_last(self) -> None:
        places = [
            ("us_other", "Another US state"),
            ("texas", "Texas"),
            ("eu", "European Union"),
            ("california", "California"),
        ]
        ordered = sorted(places, key=lambda p: region_names.picker_order(*p))
        self.assertEqual([code for code, _ in ordered], ["eu", "california", "texas", "us_other"])
