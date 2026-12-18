// Tests for the dashboard card's pure view model and its element's config handling.
// Runs with Node's built-in runner: `node --test tests/js/` from databroker_shield/.
// It imports the shipped card file itself; every name and number here is invented.

import assert from "node:assert/strict";
import { test } from "node:test";

const CARD = new URL("../../src/databroker_shield/databroker-shield-card.js", import.meta.url);
const { cardView, panelPath } = await import(CARD.href);

const PERSON = "sensor.databroker_shield_person_";
const MAILBOX = "sensor.databroker_shield_work_mailbox";

// The exact shape ha_state._person_state gives a person's sensor.
function person(key, name, applicable, extra = {}) {
  const entity_id = `${PERSON}${key}`;
  const attributes = {
    friendly_name: `${name}: zutreffende Broker`,
    unit_of_measurement: "Broker",
    icon: "mdi:account-search",
    regions: 2,
    drafts: 0,
    ...extra,
  };
  return [entity_id, { entity_id, state: String(applicable), attributes }];
}

// The removed person's sensor as ha_publisher blanks it.
function blanked(key) {
  const entity_id = `${PERSON}${key}`;
  const attributes = { friendly_name: "Databroker Shield: entfernte Person" };
  return [entity_id, { entity_id, state: "unavailable", attributes }];
}

function mailbox(state, extra = {}) {
  const attributes = {
    friendly_name: "Arbeits-Postfach: Broker mit Nachweis",
    unit_of_measurement: "Broker",
    icon: "mdi:email-search",
    state_class: "measurement",
    ...extra,
  };
  return [MAILBOX, { entity_id: MAILBOX, state, attributes }];
}

const CYCLE = { last_cycle: "2026-12-18T12:00:00+00:00", sync: "ok", scan: "done" };

function states(...entries) {
  const foreign = ["sensor.kitchen_temperature", { state: "21", attributes: {} }];
  return Object.fromEntries([foreign, ...entries]);
}

test("two persons and a blanked sensor give two blocks sorted by name", () => {
  const view = cardView(
    states(person("bbbbbbbbbbbb", "Zoe", 4), blanked("cccccccccccc"), person("aaaaaaaaaaaa", "Anna", 7)),
    {},
    "de",
  );
  assert.deepEqual(
    view.persons.map((block) => block.name),
    ["Anna", "Zoe"],
  );
  assert.equal(view.empty, false);
  assert.equal(view.noPersons, false);
});

test("a person block shows Regionen, zutreffende Broker and Entwürfe as on the panel", () => {
  const view = cardView(states(person("aaaaaaaaaaaa", "Anna", 1234, { regions: 3, drafts: 5 })), {}, "de");
  assert.deepEqual(view.persons[0].tiles, [
    { value: "3", label: "Regionen" },
    { value: "1.234", label: "zutreffende Broker" },
    { value: "5", label: "Entwürfe" },
  ]);
});

test("a friendly name without the suffix is the whole name", () => {
  const [id, state] = person("aaaaaaaaaaaa", "x", 1);
  state.attributes.friendly_name = "Anna";
  assert.equal(cardView({ [id]: state }, {}, "de").persons[0].name, "Anna");
});

test("a missing regions and a non-numeric drafts show a dash", () => {
  const [id, state] = person("aaaaaaaaaaaa", "Anna", 1, { drafts: "viele" });
  delete state.attributes.regions;
  const values = cardView({ [id]: state }, {}, "de").persons[0].tiles.map((tile) => tile.value);
  assert.deepEqual(values, ["–", "1", "–"]);
});

test("unknown attributes change nothing", () => {
  const plain = cardView(states(person("aaaaaaaaaaaa", "Anna", 1), mailbox("2", CYCLE)), {}, "de");
  const extra = cardView(
    states(
      person("aaaaaaaaaaaa", "Anna", 1, { approved: 4, sending: 1 }),
      mailbox("2", { ...CYCLE, approved: 9 }),
    ),
    {},
    "de",
  );
  assert.deepEqual(extra, plain);
});

test("no sensor of the app gives the empty view", () => {
  const view = cardView(states(), {}, "de");
  assert.equal(view.empty, true);
  assert.deepEqual(view.persons, []);
  assert.equal(view.mailbox, null);
});

test("the work mailbox without persons shows that no person exists yet", () => {
  const view = cardView(states(mailbox("unknown")), {}, "de");
  assert.equal(view.empty, false);
  assert.equal(view.noPersons, true);
});

test("the work mailbox before the first cycle shows a dash and noch kein Zyklus", () => {
  const view = cardView(states(mailbox("unknown")), {}, "de");
  assert.deepEqual(view.mailbox, {
    value: "–",
    label: "Broker mit Nachweis",
    badge: { text: "noch kein Zyklus", tone: "neutral" },
    lastCycle: null,
  });
});

const BADGES = [
  [{ sync: "failed", scan: "failed" }, "Abgleich fehlgeschlagen", "warn"],
  [{ sync: "ok", scan: "failed" }, "Scan fehlgeschlagen", "warn"],
  [{ sync: "ok", scan: "skipped" }, "kein Postfach", "neutral"],
  [{ sync: "ok", scan: "waiting" }, "wartet auf Broker-Liste", "neutral"],
  [{ sync: "ok", scan: "done" }, "abgeschlossen", "ok"],
];

for (const [words, text, tone] of BADGES) {
  test(`sync ${words.sync} and scan ${words.scan} give the badge ${text}`, () => {
    const view = cardView(states(mailbox("3", { ...CYCLE, ...words })), {}, "de");
    assert.deepEqual(view.mailbox.badge, { text, tone });
  });
}

test("the work mailbox number follows the locale", () => {
  assert.equal(cardView(states(mailbox("1234", CYCLE)), {}, "de").mailbox.value, "1.234");
  assert.equal(cardView(states(mailbox("1234", CYCLE)), {}, "en-US").mailbox.value, "1,234");
});

test("the last cycle shows as date and time in the given locale", () => {
  const german = cardView(states(mailbox("3", CYCLE)), {}, "de").mailbox.lastCycle;
  const english = cardView(states(mailbox("3", CYCLE)), {}, "en-US").mailbox.lastCycle;
  assert.match(german, /^\d{2}\.\d{2}\.2026, \d{2}:\d{2}$/);
  assert.match(english, /^Dec \d{1,2}, 2026, \d{1,2}:\d{2}\s?[AP]M$/);
});

test("a missing or unparsable last cycle leaves the line out", () => {
  const missing = { sync: "ok", scan: "done" };
  assert.equal(cardView(states(mailbox("3", missing)), {}, "de").mailbox.lastCycle, null);
  const garbled = { ...CYCLE, last_cycle: "gestern" };
  assert.equal(cardView(states(mailbox("3", garbled)), {}, "de").mailbox.lastCycle, null);
});

test("show_work_mailbox false leaves out the work mailbox", () => {
  const view = cardView(states(person("aaaaaaaaaaaa", "Anna", 1), mailbox("3", CYCLE)), { show_work_mailbox: false }, "de");
  assert.equal(view.mailbox, null);
  assert.equal(view.persons.length, 1);
});

test("the title is the configured one, else the app's name", () => {
  assert.equal(cardView(states(), {}, "de").title, "Databroker Shield");
  assert.equal(cardView(states(), { title: "Datenschutz" }, "de").title, "Datenschutz");
});

// The sidebar entry Home Assistant lists for an app panel (hass.panels).
function appPanel(addon) {
  return { component_name: "app", url_path: `app_${addon}`, config: { addon } };
}

test("the button opens the app's own panel when the app knows its slug", () => {
  const panels = { other: appPanel("a0b1c2d3_databroker_shield") };
  assert.equal(panelPath({ slug: "local_databroker_shield" }, panels), "/app/local_databroker_shield");
  assert.equal(panelPath({ slug: "local_databroker_shield" }, undefined), "/app/local_databroker_shield");
});

test("without a slug the button opens the sidebar panel of an app ending in the app's name", () => {
  const panels = {
    lovelace: { component_name: "lovelace", config: null },
    other: appPanel("core_mosquitto"),
    ours: appPanel("a0b1c2d3_databroker_shield"),
  };
  assert.equal(panelPath({ slug: null }, panels), "/app/a0b1c2d3_databroker_shield");
});

test("without a slug and without a matching panel there is no button", () => {
  assert.equal(panelPath({ slug: null }, undefined), null);
  assert.equal(panelPath({ slug: null }, {}), null);
  const near = {
    other: appPanel("core_mosquitto"),
    iframe: { component_name: "iframe", config: { addon: "local_databroker_shield" } },
    bare: { component_name: "app" },
    numeric: { component_name: "app", config: { addon: 7 } },
  };
  assert.equal(panelPath({ slug: null }, near), null);
});

// The element, against minimal stand-ins for the browser globals. The import at the
// top already ran without them, as in Node or a page that loads the module early.
test("the element checks its config and offers an empty stub", async () => {
  const registry = new Map();
  globalThis.HTMLElement = class {};
  globalThis.customElements = {
    get: (tag) => registry.get(tag),
    define: (tag, element) => registry.set(tag, element),
  };
  globalThis.window = globalThis;
  try {
    await import(`${CARD.href}?load=1`);
    const Card = registry.get("databroker-shield-card");
    assert.deepEqual(Card.getStubConfig(), {});
    const card = new Card();
    assert.throws(() => card.setConfig({ title: 3 }));
    assert.throws(() => card.setConfig({ show_work_mailbox: "ja" }));
    card.setConfig({ type: "custom:databroker-shield-card", grid_options: { columns: 6 }, visibility: [] });
    assert.equal(window.customCards.length, 1);
    assert.equal(window.customCards[0].type, "databroker-shield-card");

    await import(`${CARD.href}?load=2`);
    assert.equal(registry.get("databroker-shield-card"), Card);
    assert.equal(window.customCards.length, 1);
  } finally {
    delete globalThis.HTMLElement;
    delete globalThis.customElements;
    delete globalThis.window;
    delete globalThis.customCards;
  }
});
