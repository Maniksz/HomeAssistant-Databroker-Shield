"""Write a static page that shows the dashboard card in each state of the browser check.

Usage: ``uv run python scripts/card_harness.py OUTPUT_FOLDER`` writes
``OUTPUT_FOLDER/index.html``. Open it through ``file://``; ``?theme=dark``
switches to Home Assistant's dark theme variables, and ``?slug=none`` first
loads a module without a slug, so the button falls back to ``hass.panels``.

The page loads the shipped card through the ``data:`` URL that
``card_resource.build_module`` builds, like Home Assistant's frontend does,
then a second module with another version, which must do nothing. It defines
a stub ``ha-card`` and creates cards with invented ``hass`` objects whose
sensor states come from ``ha_state``. Errors, ``alert`` calls and the card's
``hass-action`` events are listed at the bottom of the page.

Standard library only; every name and number is invented.
"""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

from databroker_shield import __version__, card_resource, ha_publisher, ha_state
from databroker_shield.card_resource import AppSlug, build_module
from databroker_shield.ha_state import (
    CycleOutcome,
    PersonFacts,
    ScanWord,
    SendingWord,
    Snapshot,
    SyncWord,
)

SOURCE = Path(card_resource.__file__).with_name("databroker-shield-card.js")
SLUG = AppSlug("a1b2c3d4_databroker_shield")
STARTED = datetime(2026, 12, 18, 3, 0, tzinfo=UTC)
FOREIGN = {"sensor.kitchen_temperature": {"state": "21.5", "attributes": {}}}
PANELS = {
    SLUG.value: {
        "component_name": "app",
        "url_path": SLUG.value,
        "config": {"addon": SLUG.value},
    }
}

LIGHT = {
    "--primary-color": "#009ac7",
    "--text-primary-color": "#ffffff",
    "--primary-text-color": "#141414",
    "--secondary-text-color": "#5e5e5e",
    "--primary-background-color": "#fafafa",
    "--secondary-background-color": "#e5e5e5",
    "--card-background-color": "#ffffff",
    "--divider-color": "rgba(0, 0, 0, 0.12)",
    "--warning-color": "#ffa600",
    "--success-color": "#43a047",
}
DARK = LIGHT | {
    "--primary-color": "#18bcf2",
    "--text-primary-color": "#111111",
    "--primary-text-color": "#e1e1e1",
    "--secondary-text-color": "#9b9b9b",
    "--primary-background-color": "#111111",
    "--secondary-background-color": "#282828",
    "--card-background-color": "#1c1c1c",
    "--divider-color": "rgba(225, 225, 225, 0.12)",
}


def person(
    key: int,
    name: str,
    applicable: int,
    regions: int = 2,
    drafts: int = 0,
    *,
    approved: int = 0,
    sent: int = 0,
    needs_attention: int = 0,
) -> PersonFacts:
    return PersonFacts(
        ha_key=f"{key:012x}",
        name=name,
        regions=regions,
        applicable=applicable,
        drafts=drafts,
        approved=approved,
        sent=sent,
        needs_attention=needs_attention,
    )


def cycle(sync: SyncWord, scan: ScanWord) -> CycleOutcome:
    return CycleOutcome(started=STARTED, sync=sync, scan=scan, scan_finished=scan is ScanWord.DONE)


DONE = cycle(SyncWord.OK, ScanWord.DONE)


def states(
    persons: tuple[PersonFacts, ...],
    last_cycle: CycleOutcome | None = DONE,
    brokers: int | None = 4,
    blanked: tuple[int, ...] = (),
    sending: SendingWord = SendingWord.READY,
    sent_24h: int = 0,
) -> dict[str, object]:
    """The hass.states map: the app's sensors as ``ha_state`` builds them, and a foreign one."""
    snapshot = Snapshot(
        persons=persons,
        work_mailbox_brokers=brokers,
        last_cycle=last_cycle,
        sending=sending,
        sent_24h=sent_24h,
    )
    entities: dict[str, object] = {
        entity_id: {"entity_id": entity_id, **state.body()}
        for entity_id, state in ha_state.desired_states(snapshot).items()
    }
    for key in blanked:
        entity_id = ha_state.person_entity_id(f"{key:012x}")
        entities[entity_id] = {
            "entity_id": entity_id,
            "state": "unavailable",
            "attributes": {"friendly_name": ha_publisher._BLANK_NAME},
        }
    return FOREIGN | entities


ANNA = person(1, "Anna", 7, regions=3, drafts=2)
BERTA = person(8, "Berta", 9, regions=1, drafts=1, approved=3, sent=2, needs_attention=1)
SCENARIOS: tuple[tuple[str, dict[str, object], dict[str, object], bool], ...] = (
    ("Eine Person", states((ANNA,)), {}, False),
    (
        "Fortschritt, Zustellung unklar, Versand pausiert",
        states((BERTA, ANNA), sending=SendingWord.PAUSED, sent_24h=4),
        {},
        False,
    ),
    ("Versand gestoppt", states((ANNA,), sending=SendingWord.BLOCKED, sent_24h=1), {}, False),
    ("Versand aus", states((ANNA,), sending=SendingWord.OFF), {}, False),
    (
        "Drei Personen",
        states((person(2, "Ben", 12, drafts=1), ANNA, person(3, "Clara", 0, regions=1))),
        {},
        False,
    ),
    (
        "Zwei Personen, ein geleerter Sensor, Postfach vor dem ersten Zyklus (AE10)",
        states((person(4, "Zoe", 3), ANNA), last_cycle=None, blanked=(5,)),
        {},
        False,
    ),
    ("Kein Sensor der App (AE10)", dict(FOREIGN), {}, False),
    ("Keine Person, Postfach unbekannt", states((), last_cycle=None), {}, False),
    (
        "Abgleich fehlgeschlagen",
        states((ANNA,), cycle(SyncWord.FAILED, ScanWord.FAILED)),
        {},
        False,
    ),
    ("Scan fehlgeschlagen", states((ANNA,), cycle(SyncWord.OK, ScanWord.FAILED)), {}, False),
    ("Kein Postfach", states((ANNA,), cycle(SyncWord.OK, ScanWord.SKIPPED), None), {}, False),
    (
        "Wartet auf Broker-Liste",
        states((ANNA,), cycle(SyncWord.OK, ScanWord.WAITING), None),
        {},
        False,
    ),
    (
        "Eigener Titel, ohne Arbeits-Postfach",
        states((ANNA,)),
        {"title": "Datenschutz", "show_work_mailbox": False},
        False,
    ),
    ("HTML im Namen (AE8)", states((person(6, "<img src=x onerror=alert(1)>", 1),)), {}, False),
    (
        "320 px, langer Name",
        states((person(7, "Maximiliane Konstanze Sophie von Hohenberg-Lindenfels", 1234),)),
        {},
        True,
    ),
)


def _variables(values: dict[str, str]) -> str:
    return " ".join(f"{name}: {value};" for name, value in values.items())


def _json(value: object) -> str:
    """JSON safe inside an inline script."""
    return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c")


def page() -> str:
    source = SOURCE.read_text(encoding="utf-8")
    modules = {
        "main": build_module(source, SLUG, __version__).url,
        "second": build_module(source, SLUG, "0.0.0-second").url,
        "noslug": build_module(source, None, "0.0.0-noslug").url,
    }
    scenarios = [
        {"caption": caption, "states": hass_states, "config": config, "narrow": narrow}
        for caption, hass_states, config, narrow in SCENARIOS
    ]
    return f"""<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Databroker Shield card harness</title>
<style>
:root {{ {_variables(LIGHT)} }}
:root.dark {{ {_variables(DARK)} color-scheme: dark; }}
body {{
  margin: 0;
  padding: 16px;
  font-family: Roboto, Noto, -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
  color: var(--primary-text-color);
  background-color: var(--primary-background-color);
}}
#cards {{
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 460px), 1fr));
  align-items: start;
  gap: 16px;
}}
figure {{ margin: 0; }}
figcaption {{ margin: 0 0 4px; font-size: 12px; color: var(--secondary-text-color); }}
figure.narrow {{ width: 320px; }}
#log {{ margin: 16px 0 0; font-size: 12px; white-space: pre-wrap; }}
</style>
<script>
document.documentElement.classList.toggle(
  "dark", new URLSearchParams(location.search).get("theme") === "dark");
window.harnessLog = [];
function note(line) {{
  window.harnessLog.push(line);
  const log = document.getElementById("log");
  if (log) log.textContent = window.harnessLog.join("\\n");
}}
window.addEventListener("error", (event) => note("error: " + event.message));
window.addEventListener("unhandledrejection", (event) => note("rejection: " + event.reason));
window.alert = (text) => note("alert: " + text);
document.addEventListener("hass-action", (event) =>
  note("hass-action: " + JSON.stringify(event.detail)));
customElements.define("ha-card", class extends HTMLElement {{
  constructor() {{
    super();
    const style = document.createElement("style");
    style.textContent = `:host {{
      display: block;
      color: var(--primary-text-color);
      background: var(--ha-card-background, var(--card-background-color));
      border: 1px solid var(--ha-card-border-color, var(--divider-color));
      border-radius: var(--ha-card-border-radius, 12px);
    }}`;
    this.attachShadow({{ mode: "open" }}).append(style, document.createElement("slot"));
  }}
}});
</script>
</head>
<body>
<div id="cards"></div>
<pre id="log"></pre>
<script type="module">
const MODULES = {_json(modules)};
const SCENARIOS = {_json(scenarios)};
const PANELS = {_json(PANELS)};
const noSlug = new URLSearchParams(location.search).get("slug") === "none";
const order = noSlug ? ["noslug", "main", "second"] : ["main", "second"];

function load(url) {{
  return new Promise((resolve) => {{
    const script = document.createElement("script");
    script.type = "module";
    script.src = url;
    script.onload = resolve;
    script.onerror = () => {{ note("error: a module did not load"); resolve(); }};
    document.head.append(script);
  }});
}}

for (const name of order) await load(MODULES[name]);
await customElements.whenDefined("databroker-shield-card");
note("modules loaded: " + order.join(", ") + "; customCards: " + window.customCards.length);
for (const scenario of SCENARIOS) {{
  const figure = document.createElement("figure");
  if (scenario.narrow) figure.className = "narrow";
  const caption = document.createElement("figcaption");
  caption.textContent = scenario.caption;
  const card = document.createElement("databroker-shield-card");
  card.setConfig({{ type: "custom:databroker-shield-card", ...scenario.config }});
  card.hass = {{
    states: scenario.states,
    panels: noSlug ? PANELS : {{}},
    locale: {{ language: "de" }},
    language: "de",
  }};
  figure.append(caption, card);
  document.getElementById("cards").append(figure);
}}
document.body.dataset.ready = "true";
</script>
</body>
</html>
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("output", type=Path, help="folder to write index.html into")
    folder = parser.parse_args().output
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "index.html").write_text(page(), encoding="utf-8")
    print(folder / "index.html")


if __name__ == "__main__":
    main()
