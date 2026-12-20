"""Contract tests for the shipped dashboard card module.

They read ``databroker-shield-card.js`` as text: no HTML sink or network API,
no URL but the repository's and the SVG namespace, the panel's shared labels,
the shield of ``docs/images/icon.svg``, the sensor names and person attributes
``ha_state`` and ``ha_publisher`` produce, every metric sensor of
``metrics.SPECS`` with its German name, and the marker and placeholder ``card_resource``
needs to build a ``data:`` URL under the cap. The card's behaviour is tested
by ``tests/js/card_view.test.mjs`` under ``node --test``.
"""

import json
import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from databroker_shield import card_resource, ha_publisher, ha_state, metrics, ui_text
from databroker_shield.card_resource import AppSlug, build_module

PACKAGE = Path(card_resource.__file__).parent
SOURCE = (PACKAGE / "databroker-shield-card.js").read_text(encoding="utf-8")
REPO_ROOT = next(
    folder for folder in Path(__file__).resolve().parents if (folder / "repository.yaml").is_file()
)
SVG_NS = "http://www.w3.org/2000/svg"
URL_CAP = 256 * 1024

FORBIDDEN = (
    "innerHTML",
    "outerHTML",
    "insertAdjacentHTML",
    "document.write",
    "fetch(",
    "XMLHttpRequest",
    "WebSocket",
    "EventSource",
    "import(",
)
SHARED_LABELS = (
    ui_text.STATUS_HEADING,
    ui_text.STAT_REGIONS,
    ui_text.STAT_BROKERS,
    ui_text.STAT_DRAFTS,
    ui_text.STAT_APPROVED,
    ui_text.STAT_SENT,
    ui_text.STAT_ATTENTION,
    ui_text.SENDING_OFF,
    ui_text.SENDING_READY,
    ui_text.SENDING_PAUSED,
    ui_text.SENDING_BLOCKED,
    ui_text.NO_PERSONS,
    ui_text.MAILBOX_HEADING,
    ui_text.APP_NAME,
    *ui_text.METRIC_LABELS.values(),
)


def repository_url() -> str:
    text = (REPO_ROOT / "repository.yaml").read_text(encoding="utf-8")
    match = re.search(r"^url:\s*(\S+)\s*$", text, re.MULTILINE)
    assert match is not None, "repository.yaml has no url"
    return match.group(1)


def constant(name: str) -> object:
    """The JSON value of a top-level ``const NAME = <string>;`` in the card source."""
    match = re.search(rf'^const {name} = ("(?:[^"\\]|\\.)*");$', SOURCE, re.MULTILINE)
    assert match is not None, f"the card has no string constant {name}"
    return json.loads(match.group(1))


class ForbiddenApiTest(unittest.TestCase):
    def test_no_html_sink_or_network_api(self) -> None:
        for word in FORBIDDEN:
            with self.subTest(word=word):
                self.assertNotIn(word, SOURCE)

    def test_only_the_repository_and_svg_namespace_urls(self) -> None:
        urls = set(re.findall(r"https?://[^\s\"'`)<>]+", SOURCE))
        self.assertLessEqual(urls, {repository_url(), SVG_NS})
        self.assertIn(repository_url(), urls)


class SharedTextTest(unittest.TestCase):
    def test_shared_labels_come_from_ui_text(self) -> None:
        for label in SHARED_LABELS:
            with self.subTest(label=label):
                self.assertIn(json.dumps(label, ensure_ascii=False), SOURCE)

    def test_sensor_names_match_what_the_app_publishes(self) -> None:
        facts = ha_state.PersonFacts(
            ha_key="0" * 12,
            name="Anna",
            regions=1,
            applicable=2,
            drafts=0,
            approved=0,
            sent=0,
            needs_attention=0,
        )
        snapshot = ha_state.Snapshot(
            persons=(facts,),
            work_mailbox_brokers=None,
            last_cycle=None,
            sending=ha_state.SendingWord.OFF,
            sent_24h=0,
        )
        state = ha_state.desired_states(snapshot)[ha_state.person_entity_id(facts.ha_key)]
        friendly = state.attributes["friendly_name"]
        assert isinstance(friendly, str)
        self.assertEqual(constant("PERSON_SUFFIX"), friendly.removeprefix("Anna"))
        self.assertEqual(constant("PERSON_PREFIX"), ha_state.PERSON_ENTITY_PREFIX)
        self.assertEqual(constant("WORK_MAILBOX"), ha_state.WORK_MAILBOX_ENTITY)
        self.assertEqual(constant("BLANK_NAME"), ha_publisher._BLANK_NAME)
        for key in ("answered", "deleted"):
            with self.subTest(attribute=key):
                self.assertIn(key, state.attributes)
                self.assertIn(f"attributes.{key}", SOURCE)

    def test_every_metric_sensor_the_app_publishes_is_read(self) -> None:
        snapshot = ha_state.Snapshot(
            persons=(),
            work_mailbox_brokers=None,
            last_cycle=None,
            sending=ha_state.SendingWord.OFF,
            sent_24h=0,
        )
        published = set(ha_state.desired_states(snapshot))
        for metric in metrics.SPECS:
            entity = metrics.entity_id(metric)
            with self.subTest(metric=metric):
                self.assertIn(entity, published)
                self.assertIn(json.dumps(entity), SOURCE)
                # The tile label is the panel's (SHARED_LABELS), not the sensor's name.
                self.assertIn(metric, ui_text.METRIC_LABELS)

    def test_badge_rows_use_the_published_words(self) -> None:
        for word in (*ha_state.SyncWord, *ha_state.ScanWord, *ha_state.SendingWord):
            with self.subTest(word=word):
                self.assertIn(json.dumps(word.value), SOURCE)


class ShieldTest(unittest.TestCase):
    def test_the_shield_is_the_app_icon(self) -> None:
        icon = ET.parse(REPO_ROOT / "docs" / "images" / "icon.svg").getroot()
        paths = {node.attrib["d"] for node in icon.iter(f"{{{SVG_NS}}}path")}
        self.assertTrue(paths)
        for data in paths:
            with self.subTest(path=data):
                self.assertTrue(json.dumps(data) in SOURCE, "path data missing from the card")


class ModuleContractTest(unittest.TestCase):
    def test_marker_first_and_one_placeholder_line(self) -> None:
        self.assertTrue(SOURCE.startswith(card_resource.MARKER + "\n"))
        self.assertEqual(SOURCE.split("\n").count(card_resource.PLACEHOLDER), 1)

    def test_the_built_url_stays_under_the_cap(self) -> None:
        module = build_module(SOURCE, AppSlug("a1b2c3d4_databroker_shield"), "0.4.0")
        self.assertTrue(module.url.startswith(card_resource.OWN_PREFIX))
        self.assertLess(len(module.url.encode()), URL_CAP)


if __name__ == "__main__":
    unittest.main()
