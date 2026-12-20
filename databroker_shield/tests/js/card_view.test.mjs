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
    approved: 0,
    sent: 0,
    needs_attention: 0,
    answered: 0,
    deleted: 0,
    no_data: 0,
    refused: 0,
    undeliverable: 0,
    no_result: 0,
    overdue: 0,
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
    sending: "ready",
    sent_24h: 0,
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

test("a person block shows the counts in the panel's order and labels", () => {
  const extra = { regions: 3, drafts: 5, approved: 3, sent: 2, needs_attention: 0, answered: 12, deleted: 5 };
  const view = cardView(states(person("aaaaaaaaaaaa", "Anna", 1234, extra)), {}, "de");
  assert.deepEqual(view.persons[0].tiles, [
    { value: "3", label: "Regionen" },
    { value: "1.234", label: "zutreffende Broker" },
    { value: "5", label: "Entwürfe" },
    { value: "3", label: "freigegeben" },
    { value: "2", label: "gesendet" },
    { value: "12", label: "geantwortet" },
    { value: "5", label: "gelöscht" },
  ]);
  assert.equal(view.persons[0].attention, null);
});

test("letters that need attention add a warn badge with their number", () => {
  const view = cardView(states(person("aaaaaaaaaaaa", "Anna", 1, { needs_attention: 1 })), {}, "de");
  assert.deepEqual(view.persons[0].attention, { text: "Zustellung unklar oder abgelehnt: 1", tone: "warn" });
  const many = cardView(states(person("aaaaaaaaaaaa", "Anna", 1, { needs_attention: 1200 })), {}, "de");
  assert.equal(many.persons[0].attention.text, "Zustellung unklar oder abgelehnt: 1.200");
});

test("a missing, non-numeric or zero needs_attention shows no badge", () => {
  for (const value of [undefined, "viele", -1, 0.5, 0, "0"]) {
    const [id, state] = person("aaaaaaaaaaaa", "Anna", 1, { needs_attention: value });
    if (value === undefined) delete state.attributes.needs_attention;
    assert.equal(cardView({ [id]: state }, {}, "de").persons[0].attention, null, String(value));
  }
});

test("a friendly name without the suffix is the whole name", () => {
  const [id, state] = person("aaaaaaaaaaaa", "x", 1);
  state.attributes.friendly_name = "Anna";
  assert.equal(cardView({ [id]: state }, {}, "de").persons[0].name, "Anna");
});

test("a missing regions, a non-numeric drafts and approved and a missing sent show a dash", () => {
  const [id, state] = person("aaaaaaaaaaaa", "Anna", 1, { drafts: "viele", approved: "drei" });
  delete state.attributes.regions;
  delete state.attributes.sent;
  const values = cardView({ [id]: state }, {}, "de").persons[0].tiles.map((tile) => tile.value);
  assert.deepEqual(values, ["–", "1", "–", "–", "–", "0", "0"]);
});

test("a person sensor of app 0.5.0 shows dashes for the new counts and no badge", () => {
  const [id, state] = person("aaaaaaaaaaaa", "Anna", 1, { regions: 3, drafts: 5 });
  for (const key of ["approved", "sent", "needs_attention", "answered", "deleted"]) delete state.attributes[key];
  const block = cardView({ [id]: state }, {}, "de").persons[0];
  assert.deepEqual(block.tiles.map((tile) => tile.value), ["3", "1", "5", "–", "–", "–", "–"]);
  assert.equal(block.attention, null);
});

// The app-wide metric sensors as ha_state._metric_state gives them, by name.
const METRIC = "sensor.databroker_shield_";
const METRICS = {
  letters_sent: "80",
  answered: "30",
  deleted: "12",
  no_data: "9",
  refused: "2",
  undeliverable: "1",
  reminders_sent: "1200",
  answer_rate: "41.7",
  median_days_to_answer: "12",
  overdue: "3",
};

function metrics(values = METRICS) {
  return Object.entries(values).map(([name, state]) => {
    const entity_id = `${METRIC}${name}`;
    return [entity_id, { entity_id, state, attributes: { friendly_name: `Databroker Shield: ${name}` } }];
  });
}

test("the app-wide numbers lead with geantwortet, gelöscht and überfällig, then rate and days", () => {
  const view = cardView(states(person("aaaaaaaaaaaa", "Anna", 1), ...metrics()), {}, "de");
  assert.deepEqual(view.statistics, {
    lead: [
      { value: "30", label: "geantwortet" },
      { value: "12", label: "gelöscht" },
      { value: "3", label: "überfällig" },
      { value: "42 %", label: "Antwortquote" },
      { value: "12 Tage", label: "bis zur Antwort (Median)" },
    ],
    more: [
      { value: "80", label: "Briefe gesendet" },
      { value: "9", label: "keine Daten" },
      { value: "2", label: "abgelehnt" },
      { value: "1", label: "unzustellbar" },
      { value: "1.200", label: "Erinnerungen gesendet" },
    ],
  });
});

test("a rate rounds to a whole percent and days to whole days", () => {
  const value = (rate, days) => {
    const view = cardView(states(...metrics({ ...METRICS, answer_rate: rate, median_days_to_answer: days })), {}, "de");
    return [view.statistics.lead[3].value, view.statistics.lead[4].value];
  };
  assert.deepEqual(value("41.7", "12.4"), ["42 %", "12 Tage"]);
  assert.deepEqual(value("100", "0.5"), ["100 %", "1 Tag"]);
  assert.deepEqual(value("0", "1"), ["0 %", "1 Tag"]);
  assert.deepEqual(value("0.4", "1234.6"), ["0 %", "1.235 Tage"]);
});

test("an unknown, unavailable, garbled or missing metric shows a dash", () => {
  const shown = states(
    ...metrics({
      ...METRICS,
      answer_rate: "unknown",
      median_days_to_answer: "unavailable",
      overdue: "unknown",
      deleted: "4.5",
      no_data: "",
    }),
  );
  delete shown[`${METRIC}refused`];
  const view = cardView(shown, {}, "de");
  assert.deepEqual(
    view.statistics.lead.map((tile) => tile.value),
    ["30", "–", "–", "–", "–"],
  );
  assert.deepEqual(
    view.statistics.more.map((tile) => tile.value),
    ["80", "–", "–", "1", "1.200"],
  );
});

test("a garbled rate or day value shows a dash", () => {
  for (const garbled of ["", "12abc", "-3", "1e3", " 4", "NaN", "Infinity"]) {
    const view = cardView(
      states(...metrics({ ...METRICS, answer_rate: garbled, median_days_to_answer: garbled })),
      {},
      "de",
    );
    assert.deepEqual(
      view.statistics.lead.slice(3).map((tile) => tile.value),
      ["–", "–"],
      JSON.stringify(garbled),
    );
  }
});

test("without any metric sensor, as before app 0.7.0, the card leaves the numbers out", () => {
  const view = cardView(states(person("aaaaaaaaaaaa", "Anna", 1), mailbox("3", CYCLE)), {}, "de");
  assert.equal(view.statistics, null);
});

test("unknown attributes change nothing", () => {
  const plain = cardView(states(person("aaaaaaaaaaaa", "Anna", 1), mailbox("2", CYCLE)), {}, "de");
  const extra = cardView(
    states(
      person("aaaaaaaaaaaa", "Anna", 1, { letters: 4, queue: 1, sending: "paused" }),
      mailbox("2", { ...CYCLE, budget: 9, approved: 3 }),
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
    sending: { text: "Versand bereit", tone: "ok" },
    sent24h: { value: "0", label: "gesendet (24 h)" },
    lastCycle: null,
  });
});

const SENDING = [
  ["paused", "Versand pausiert", "warn"],
  ["blocked", "Versand gestoppt", "warn"],
  ["ready", "Versand bereit", "ok"],
  ["off", "Versand aus", "neutral"],
];

for (const [word, text, tone] of SENDING) {
  test(`sending ${word} gives the second badge ${text}`, () => {
    const view = cardView(states(mailbox("3", { ...CYCLE, sending: word })), {}, "de");
    assert.deepEqual(view.mailbox.sending, { text, tone });
    assert.deepEqual(view.mailbox.badge, { text: "abgeschlossen", tone: "ok" });
  });
}

test("the mails of the last 24 hours show as a number", () => {
  const view = cardView(states(mailbox("3", { ...CYCLE, sent_24h: 4 })), {}, "de");
  assert.deepEqual(view.mailbox.sent24h, { value: "4", label: "gesendet (24 h)" });
});

test("a work mailbox of app 0.5.0 shows only the cycle badge and a dash for the mails", () => {
  const [id, state] = mailbox("3", CYCLE);
  delete state.attributes.sending;
  delete state.attributes.sent_24h;
  const view = cardView({ [id]: state }, {}, "de");
  assert.equal(view.mailbox.sending, null);
  assert.deepEqual(view.mailbox.badge, { text: "abgeschlossen", tone: "ok" });
  assert.equal(view.mailbox.sent24h.value, "–");
});

test("an unknown sending word shows no second badge", () => {
  const view = cardView(states(mailbox("3", { ...CYCLE, sending: "sending" })), {}, "de");
  assert.equal(view.mailbox.sending, null);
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

test("the element renders again when a metric changes, and not when nothing of the app does", async () => {
  const registry = new Map();
  globalThis.HTMLElement = class {};
  globalThis.customElements = {
    get: (tag) => registry.get(tag),
    define: (tag, element) => registry.set(tag, element),
  };
  globalThis.window = globalThis;
  try {
    await import(`${CARD.href}?load=3`);
    const card = new (registry.get("databroker-shield-card"))();
    let renders = 0;
    card._render = () => {
      renders += 1;
    };
    const hass = (shown) => ({ states: shown, panels, locale: { language: "de" } });
    const panels = {};
    const before = states(person("aaaaaaaaaaaa", "Anna", 1), ...metrics());
    card.hass = hass(before);
    card.hass = hass({ ...before, "sensor.kitchen_temperature": { state: "22" } });
    assert.equal(renders, 1);
    const rate = `${METRIC}answer_rate`;
    card.hass = hass({ ...before, [rate]: { ...before[rate], state: "50" } });
    assert.equal(renders, 2);
  } finally {
    delete globalThis.HTMLElement;
    delete globalThis.customElements;
    delete globalThis.window;
    delete globalThis.customCards;
  }
});
