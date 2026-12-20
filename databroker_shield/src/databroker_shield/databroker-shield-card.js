/* databroker-shield-card */
// The Databroker Shield dashboard card: every person's counts, the app-wide
// numbers and the work mailbox, read from the app's sensors, in the panel's look and the dashboard's
// theme. It reads only hass.states, hass.panels and the locale, sends nothing
// over the network, and puts sensor text into the page as text only.
// The app replaces the next line with its slug and version when it registers
// the card; see card_resource.build_module.
const APP = { slug: null, version: "dev" };

const TAG = "databroker-shield-card";
const APP_NAME = "Databroker Shield";
const REPOSITORY = "https://github.com/Maniksz/HomeAssistant-Databroker-Shield";
const PERSON_PREFIX = "sensor.databroker_shield_person_";
const WORK_MAILBOX = "sensor.databroker_shield_work_mailbox";
const PERSON_SUFFIX = ": zutreffende Broker";
const BLANK_NAME = "Databroker Shield: entfernte Person";
const APP_SUFFIX = "_databroker_shield";
const DASH = "–";
const SVG_NS = "http://www.w3.org/2000/svg";

const TEXT = {
  status: "Stand",
  regions: "Regionen",
  brokers: "zutreffende Broker",
  drafts: "Entwürfe",
  approved: "freigegeben",
  sent: "gesendet",
  answered: "geantwortet",
  deleted: "gelöscht",
  attention: "Zustellung unklar oder abgelehnt",
  noPersons: "Noch keine Person angelegt.",
  mailbox: "Arbeits-Postfach",
  evidence: "Broker mit Nachweis",
  sent24h: "gesendet (24 h)",
  lastCycle: "Letzter Zyklus",
  statistics: "Statistik",
  more: "Weitere Zahlen",
  overdue: "überfällig",
  answerRate: "Antwortquote",
  medianDays: "bis zur Antwort (Median)",
  lettersSent: "Briefe gesendet",
  noDataLetters: "keine Daten",
  refused: "abgelehnt",
  undeliverable: "unzustellbar",
  remindersSent: "Erinnerungen gesendet",
  day: "Tag",
  days: "Tage",
  open: "Panel öffnen",
  noData: "Noch keine Daten von Databroker Shield",
  description: "Zeigt für jede Person und das Arbeits-Postfach den Stand von Databroker Shield.",
  titleField: "Titel",
  mailboxField: "Arbeits-Postfach anzeigen",
  badTitle: "Der Titel muss ein Text sein.",
  badMailbox: "„Arbeits-Postfach anzeigen“ muss an oder aus sein.",
  badConfig: "Die Konfiguration der Karte ist ungültig.",
};

const NO_CYCLE = { text: "noch kein Zyklus", tone: "neutral" };
const SYNC_FAILED = { text: "Abgleich fehlgeschlagen", tone: "warn" };
const SCAN_FAILED = { text: "Scan fehlgeschlagen", tone: "warn" };
const NO_MAILBOX = { text: "kein Postfach", tone: "neutral" };
const WAITING = { text: "wartet auf Broker-Liste", tone: "neutral" };
const FINISHED = { text: "abgeschlossen", tone: "ok" };
const SENDING_OFF = { text: "Versand aus", tone: "neutral" };
const SENDING_READY = { text: "Versand bereit", tone: "ok" };
const SENDING_PAUSED = { text: "Versand pausiert", tone: "warn" };
const SENDING_BLOCKED = { text: "Versand gestoppt", tone: "warn" };

// The app-wide metric sensors by their fixed entity IDs, in the panel's order:
// the lead row first, then the other numbers. A label is the sensor's German name.
const STATISTICS = {
  lead: [
    { id: "sensor.databroker_shield_answered", label: TEXT.answered, show: count },
    { id: "sensor.databroker_shield_deleted", label: TEXT.deleted, show: count },
    { id: "sensor.databroker_shield_overdue", label: TEXT.overdue, show: count },
    { id: "sensor.databroker_shield_answer_rate", label: TEXT.answerRate, show: percent },
    { id: "sensor.databroker_shield_median_days_to_answer", label: TEXT.medianDays, show: days },
  ],
  more: [
    { id: "sensor.databroker_shield_letters_sent", label: TEXT.lettersSent, show: count },
    { id: "sensor.databroker_shield_no_data", label: TEXT.noDataLetters, show: count },
    { id: "sensor.databroker_shield_refused", label: TEXT.refused, show: count },
    { id: "sensor.databroker_shield_undeliverable", label: TEXT.undeliverable, show: count },
    { id: "sensor.databroker_shield_reminders_sent", label: TEXT.remindersSent, show: count },
  ],
};
const METRIC_IDS = [...STATISTICS.lead, ...STATISTICS.more].map((row) => row.id);

/**
 * The card's content as plain data, from the hass.states map.
 * Reads only the app's sensors: their states and the attributes friendly_name,
 * regions, drafts, approved, sent, needs_attention, answered, deleted,
 * last_cycle, sync, scan, sending and sent_24h.
 */
export function cardView(states, config, locale) {
  const numbers = new Intl.NumberFormat(locale);
  const collator = new Intl.Collator(locale);
  const persons = Object.entries(states)
    .filter(([id, state]) => id.startsWith(PERSON_PREFIX) && name(id, state) !== BLANK_NAME)
    .map(([id, state]) => personBlock(id, state, numbers))
    .sort((a, b) => collator.compare(a.name, b.name) || (a.id < b.id ? -1 : 1));
  const work = states[WORK_MAILBOX];
  const shown = work !== undefined && config.show_work_mailbox !== false;
  return {
    title: config.title || APP_NAME,
    empty: persons.length === 0 && work === undefined,
    noPersons: persons.length === 0,
    persons,
    statistics: statisticsBlock(states, numbers),
    mailbox: shown ? mailboxBlock(work, numbers, locale) : null,
  };
}

function name(id, state) {
  const friendly = attributesOf(state).friendly_name;
  return typeof friendly === "string" ? friendly : id;
}

function attributesOf(state) {
  return state.attributes ?? {};
}

function personBlock(id, state, numbers) {
  const full = name(id, state);
  const attributes = attributesOf(state);
  return {
    id,
    name: full.endsWith(PERSON_SUFFIX) ? full.slice(0, -PERSON_SUFFIX.length) : full,
    tiles: [
      { value: count(attributes.regions, numbers), label: TEXT.regions },
      { value: count(state.state, numbers), label: TEXT.brokers },
      { value: count(attributes.drafts, numbers), label: TEXT.drafts },
      { value: count(attributes.approved, numbers), label: TEXT.approved },
      { value: count(attributes.sent, numbers), label: TEXT.sent },
      { value: count(attributes.answered, numbers), label: TEXT.answered },
      { value: count(attributes.deleted, numbers), label: TEXT.deleted },
    ],
    attention: attention(attributes.needs_attention, numbers),
  };
}

/** A warn badge with the number of letters that need attention; null for none or no number. */
function attention(value, numbers) {
  const shown = count(value, numbers);
  if (shown === DASH || Number(value) === 0) return null;
  return { text: `${TEXT.attention}: ${shown}`, tone: "warn" };
}

function mailboxBlock(state, numbers, locale) {
  const attributes = attributesOf(state);
  return {
    value: count(state.state, numbers),
    label: TEXT.evidence,
    badge: badge(attributes.sync, attributes.scan),
    sending: sendingBadge(attributes.sending),
    sent24h: { value: count(attributes.sent_24h, numbers), label: TEXT.sent24h },
    lastCycle: when(attributes.last_cycle, locale),
  };
}

/** The app-wide numbers; null without any metric sensor, as before app 0.7.0. */
function statisticsBlock(states, numbers) {
  if (!METRIC_IDS.some((id) => states[id] !== undefined)) return null;
  const tiles = (rows) => rows.map((row) => ({ value: row.show(states[row.id]?.state, numbers), label: row.label }));
  return { lead: tiles(STATISTICS.lead), more: tiles(STATISTICS.more) };
}

/** A whole number formatted for the locale; a dash for anything else. */
function count(value, numbers) {
  const whole =
    typeof value === "number"
      ? Number.isInteger(value) && value >= 0
      : typeof value === "string" && /^\d+$/.test(value);
  return whole ? numbers.format(Number(value)) : DASH;
}

/** A rate as a whole percent, "42 %"; a dash for unknown or anything else. */
function percent(value, numbers) {
  const measured = measurement(value);
  return measured === null ? DASH : `${numbers.format(Math.round(measured))} %`;
}

/** A span as whole days, "12 Tage"; a dash for unknown or anything else. */
function days(value, numbers) {
  const measured = measurement(value);
  if (measured === null) return DASH;
  const whole = Math.round(measured);
  return `${numbers.format(whole)} ${whole === 1 ? TEXT.day : TEXT.days}`;
}

/** A gauge's state as a number, as ha_state writes it: digits with an optional decimal part; else null. */
function measurement(value) {
  return typeof value === "string" && /^\d+(\.\d+)?$/.test(value) ? Number(value) : null;
}

/** The first row of the badge table that matches; null when none does. */
function badge(sync, scan) {
  if (sync === undefined) return NO_CYCLE;
  if (sync === "failed") return SYNC_FAILED;
  if (scan === "failed") return SCAN_FAILED;
  if (scan === "skipped") return NO_MAILBOX;
  if (scan === "waiting") return WAITING;
  if (sync === "ok" && scan === "done") return FINISHED;
  return null;
}

/** The badge for the sending word; null for a missing or unknown word, as before 0.6.0. */
function sendingBadge(sending) {
  if (sending === "off") return SENDING_OFF;
  if (sending === "ready") return SENDING_READY;
  if (sending === "paused") return SENDING_PAUSED;
  if (sending === "blocked") return SENDING_BLOCKED;
  return null;
}

function when(value, locale) {
  if (typeof value !== "string") return null;
  const moment = new Date(value);
  if (Number.isNaN(moment.getTime())) return null;
  return new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" }).format(moment);
}

/** The panel path the button opens, from the app's own slug, else the sidebar panel's; null for no button. */
export function panelPath(app, panels) {
  const slug = appSlug(app, panels);
  return slug === null ? null : `/app/${slug}`;
}

function appSlug(app, panels) {
  if (typeof app.slug === "string") return app.slug;
  const panel = Object.values(panels ?? {}).find(
    (entry) =>
      entry?.component_name === "app" &&
      typeof entry.config?.addon === "string" &&
      entry.config.addon.endsWith(APP_SUFFIX),
  );
  return panel === undefined ? null : panel.config.addon;
}

function appStates(states) {
  return Object.keys(states)
    .filter((id) => id.startsWith(PERSON_PREFIX) || id === WORK_MAILBOX || METRIC_IDS.includes(id))
    .map((id) => states[id]);
}

function sameList(a, b) {
  return a.length === b.length && a.every((item, index) => item === b[index]);
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function tile(entry) {
  const node = el("p", "stat");
  node.append(el("span", "stat-num", entry.value), " ", el("span", "stat-label", entry.label));
  return node;
}

function stats(tiles) {
  const node = el("div", "stats");
  node.setAttribute("role", "group");
  node.setAttribute("aria-label", TEXT.status);
  node.append(...tiles.map(tile));
  return node;
}

/** A block's heading with its badges; a badge that is null is left out. */
function blockHead(title, badges) {
  const head = el("div", "block-head");
  head.append(el("h3", "name", title));
  const shown = badges.filter((entry) => entry !== null);
  if (shown.length > 0) {
    const row = el("div", "badges");
    row.append(...shown.map((entry) => el("span", `badge ${entry.tone}`, entry.text)));
    head.append(row);
  }
  return head;
}

function personSection(block) {
  const node = el("section", "person");
  node.append(blockHead(block.name, [block.attention]), stats(block.tiles));
  return node;
}

function mailboxSection(block) {
  const node = el("section", "mailbox");
  const tiles = [{ value: block.value, label: block.label }, block.sent24h];
  node.append(blockHead(TEXT.mailbox, [block.badge, block.sending]), stats(tiles));
  if (block.lastCycle !== null) {
    node.append(el("p", "hint", `${TEXT.lastCycle}: ${block.lastCycle}`));
  }
  return node;
}

function statisticsSection(block) {
  const node = el("section", "statistics");
  node.append(blockHead(TEXT.statistics, []), stats(block.lead), el("p", "hint", TEXT.more), stats(block.more));
  return node;
}

function content(view) {
  const node = el("div", "content");
  const head = el("div", "head");
  head.append(shield(), el("h2", "title", view.title));
  node.append(head);
  if (view.empty) {
    node.append(el("p", "empty", TEXT.noData));
    return node;
  }
  if (view.noPersons) node.append(el("p", "empty", TEXT.noPersons));
  node.append(...view.persons.map(personSection));
  if (view.statistics !== null) node.append(statisticsSection(view.statistics));
  if (view.mailbox !== null) node.append(mailboxSection(view.mailbox));
  return node;
}

// The app icon, docs/images/icon.svg, with its own gradient under a card-specific id.
const SHIELD_OUTLINE = "M64 8 L110 24 V58 C110 88 90 110 64 121 C38 110 18 88 18 58 V24 Z";
const SHIELD_GRADIENT = "dbs-card-shield-gradient";
const SHIELD = [
  ["path", { d: SHIELD_OUTLINE, fill: `url(#${SHIELD_GRADIENT})` }],
  ["path", { d: SHIELD_OUTLINE, fill: "none", stroke: "#ffffff", "stroke-opacity": ".25", "stroke-width": "2" }],
  ["rect", { x: "38", y: "44", width: "52", height: "36", rx: "5", fill: "#ffffff" }],
  [
    "path",
    {
      d: "M40 47 L64 65 L88 47",
      fill: "none",
      stroke: "#0277bd",
      "stroke-width": "4",
      "stroke-linejoin": "round",
      "stroke-linecap": "round",
    },
  ],
  ["circle", { cx: "88", cy: "82", r: "15", fill: "#ff7043", stroke: "#ffffff", "stroke-width": "3.5" }],
  [
    "path",
    { d: "M82 76 L94 88 M94 76 L82 88", stroke: "#ffffff", "stroke-width": "4", "stroke-linecap": "round" },
  ],
];

function svg(tag, attributes) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  return node;
}

function shield() {
  const root = svg("svg", { viewBox: "0 0 128 128", "aria-hidden": "true", focusable: "false" });
  const gradient = svg("linearGradient", { id: SHIELD_GRADIENT, x1: "0", y1: "0", x2: "0", y2: "1" });
  gradient.append(
    svg("stop", { offset: "0", "stop-color": "#29b6f6" }),
    svg("stop", { offset: "1", "stop-color": "#0277bd" }),
  );
  const defs = svg("defs", {});
  defs.append(gradient);
  root.append(defs, ...SHIELD.map(([tag, attributes]) => svg(tag, attributes)));
  return root;
}

const STYLE = `
:host { display: block; }
ha-card { height: 100%; box-sizing: border-box; font-size: 14px; line-height: 20px; color: var(--primary-text-color); }
.content { padding: 16px; }
.head { display: flex; align-items: center; gap: 12px; margin: 0 0 16px; }
.head svg { flex: none; width: 32px; height: 32px; }
.title { margin: 0; min-width: 0; font-size: 24px; line-height: 32px; font-weight: 400; letter-spacing: -0.012em; overflow-wrap: anywhere; }
.person + .person { margin-top: 16px; }
.name { margin: 0 0 8px; font-size: 16px; line-height: 24px; font-weight: 500; overflow-wrap: anywhere; }
.stats { display: grid; grid-template-columns: repeat(auto-fill, minmax(max(96px, calc((100% - 16px) / 3)), 1fr)); gap: 8px; }
.stat { margin: 0; min-width: 0; padding: 12px 16px; border-radius: 8px; background-color: var(--secondary-background-color); }
.stat-num { display: block; font-size: 28px; line-height: 36px; }
.stat-label { font-size: 12px; line-height: 16px; color: var(--secondary-text-color); overflow-wrap: break-word; hyphens: auto; }
.statistics, .mailbox { margin: 16px -16px 0; padding: 16px 16px 0; border-top: 1px solid var(--divider-color); }
.block-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 4px 16px; margin: 0 0 8px; }
.block-head .name { margin: 0; }
.badges { display: flex; flex-wrap: wrap; gap: 4px; }
.badge { padding: 2px 8px; border-radius: 8px; font-size: 12px; line-height: 16px; font-weight: 500; color: var(--primary-text-color); background-color: var(--secondary-background-color); }
.badge.warn { color: color-mix(in srgb, var(--warning-color) 45%, var(--primary-text-color)); background-color: color-mix(in srgb, var(--warning-color) 20%, transparent); }
.badge.ok { color: color-mix(in srgb, var(--success-color) 45%, var(--primary-text-color)); background-color: color-mix(in srgb, var(--success-color) 20%, transparent); }
.statistics .hint { margin: 12px 0 8px; }
.hint { margin: 8px 0 0; font-size: 12px; line-height: 16px; color: var(--secondary-text-color); }
.empty { margin: 0; padding: 8px 0 16px; text-align: center; font-size: 16px; line-height: 24px; font-weight: 500; }
.actions { display: flex; justify-content: flex-end; padding: 8px; border-top: 1px solid var(--divider-color); }
button { display: inline-flex; align-items: center; justify-content: center; min-height: 40px; padding: 0 16px; border: 0; border-radius: 9999px; font: inherit; font-weight: 500; cursor: pointer; color: var(--text-primary-color); background-color: var(--primary-color); }
button:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
`;

function defineCard() {
  class DatabrokerShieldCard extends HTMLElement {
    static getStubConfig() {
      return {};
    }

    static getConfigForm() {
      const labels = { title: TEXT.titleField, show_work_mailbox: TEXT.mailboxField };
      return {
        schema: [
          { name: "title", selector: { text: {} } },
          { name: "show_work_mailbox", selector: { boolean: {} }, default: true },
        ],
        computeLabel: (field) => labels[field.name],
      };
    }

    setConfig(config) {
      if (typeof config !== "object" || config === null) throw new Error(TEXT.badConfig);
      const { title, show_work_mailbox } = config;
      if (title !== undefined && typeof title !== "string") throw new Error(TEXT.badTitle);
      if (show_work_mailbox !== undefined && typeof show_work_mailbox !== "boolean") {
        throw new Error(TEXT.badMailbox);
      }
      this._config = { title, show_work_mailbox };
      this._seen = null;
      this._render();
    }

    set hass(hass) {
      this._hass = hass;
      const seen = [hass.locale?.language, hass.panels, ...appStates(hass.states)];
      if (this._seen && sameList(seen, this._seen)) return;
      this._seen = seen;
      this._render();
    }

    getCardSize() {
      const view = this._view;
      if (view === undefined) return 3;
      const statistics = view.statistics === null ? 0 : 7;
      return 1 + 5 * view.persons.length + statistics + (view.mailbox === null ? 0 : 2);
    }

    getGridOptions() {
      return { columns: 12, min_columns: 6 };
    }

    _render() {
      if (this._hass === undefined || this._config === undefined) return;
      const hass = this._hass;
      const view = cardView(hass.states, this._config, hass.locale?.language ?? hass.language ?? "de");
      this._view = view;
      const card = document.createElement("ha-card");
      card.append(content(view));
      const path = panelPath(APP, hass.panels);
      if (path !== null) card.append(this._actions(path));
      const style = document.createElement("style");
      style.textContent = STYLE;
      const root = this.shadowRoot ?? this.attachShadow({ mode: "open" });
      root.replaceChildren(style, card);
    }

    _actions(path) {
      const row = el("div", "actions");
      const button = el("button", "", TEXT.open);
      button.type = "button";
      button.addEventListener("click", () => {
        const tap_action = { action: "navigate", navigation_path: path };
        const detail = { config: { tap_action }, action: "tap" };
        this.dispatchEvent(new CustomEvent("hass-action", { bubbles: true, composed: true, detail }));
      });
      row.append(button);
      return row;
    }
  }
  return DatabrokerShieldCard;
}

if (typeof customElements !== "undefined" && customElements.get(TAG) === undefined) {
  customElements.define(TAG, defineCard());
  window.customCards = window.customCards ?? [];
  window.customCards.push({
    type: TAG,
    name: APP_NAME,
    description: TEXT.description,
    preview: true,
    documentationURL: REPOSITORY,
  });
}
