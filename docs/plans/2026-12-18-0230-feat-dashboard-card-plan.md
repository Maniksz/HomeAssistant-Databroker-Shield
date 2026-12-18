---
title: Dashboard Card Shipped and Installed by the App - Plan
type: feat
date: 2026-12-18
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Dashboard Card Shipped and Installed by the App - Plan

## Goal Capsule

- **Objective:** After installing or updating Databroker Shield, a household member opens a dashboard, clicks "Add card", picks "Databroker Shield" from the list and sees every person's status and the work mailbox at a glance, in the same look as the app's panel and in the dashboard's own theme, without writing YAML and without installing anything else.
- **Means:** the app ships one vanilla JavaScript card module and registers it as a `data:` URL dashboard resource over Core's WebSocket API (KD2, KTD1, KTD4, KTD5). The card reads only the app's sensors (KD3, KTD7).
- **Authority:** the user's messages beat this plan. Inside the plan, Requirements (R) win on behaviour, Key Technical Decisions (KTD) win on mechanism, and units follow both. The slice-5 plan (`docs/plans/2026-12-17-1141-feat-ha-sensors-notifications-plan.md`) still governs sensors and notifications; this plan changes them only where an R or KTD here says so. The MQTT plan (`docs/plans/2026-12-18-0130-feat-mqtt-discovery-plan.md`) is parked and does not apply.
- **Execution profile:** `ce-work`, strictly ub-mode: data shape first, failing test first, illegal states unrepresentable, parse at the boundary, pure core with a thin I/O shell, idempotent writes, one small commit per unit with why, what and proof, an action log at the end, the glossary kept current. Stage files by explicit path only. U1 is packaging and goes first (see Sequencing).
- **Stop conditions:** stop and ask when work would:
  - add a runtime dependency outside the Python standard library, a custom integration, HACS, MQTT, a second package, `hassio_api`, a `map` entry, a mapped port, host network, or any JavaScript dependency, build step or file loaded from the internet;
  - read or write anything in Home Assistant's config folder (R15);
  - put the `SUPERVISOR_TOKEN` anywhere but the WebSocket `auth` message and the REST `Authorization` header, or the app password anywhere but the options file and the IMAP login (R14);
  - put a person's name, a mail address, a region name, a broker name or an HA user ID into the card module, the resource URL, a log line or a notification;
  - render any sensor text in the card as HTML;
  - create, update or delete a dashboard resource whose URL does not start with the app's own prefix (KTD1);
  - restart Home Assistant or call any service other than `notify.send_message` and `persistent_notification.create`;
  - connect to any real Home Assistant, mail server or GitHub from a test or the smoke run;
  - touch the untracked `*.sh`, `umzug-*.md` or `.impeccable/` in the repo root, edit the parked MQTT plan, commit with an AI named as author or co-author, or push.
- **Who finishes:** U1–U9 are implemented via `ce-work` on branch `feat/slice-1-broker-sync`, including the Docker smoke run and the local browser check. The user installs 0.5.0 in Home Assistant and runs the human checks in Definition of Done. Nothing is pushed.

---

## Product Contract

### Summary

The app gains its own dashboard card. At start it registers the card as one dashboard resource whose URL is a `data:` URL holding the whole JavaScript module, so "Add card" lists "Databroker Shield" with a preview. The card shows each person's three numbers from the panel's "Stand" card and the work mailbox, in the panel's visual language but with the colours of the dashboard's theme, and offers one button that opens the panel. An app option turns the installation off, which removes the resource again at the next start.

Product Contract preservation: changed: R9–R12, R14, R15, AE1–AE5, AE9 — the card is registered as a `data:` URL instead of a file in Home Assistant's `www` folder (KD2), and R11 sends a notification only for YAML resources (KD7); AE6 removed (it covered the created `www` folder); AE11 added.

### Problem Frame

Since 0.3.0 the app writes plain sensors. Home Assistant offers them nowhere but in Developer tools, so DOCS.md tells users to paste a tile card YAML per person and a button card YAML whose path they copy from the address bar. The user asked why the app cannot offer its own widget after installation. MQTT discovery (a device with "Add to dashboard") needed the Mosquitto app, and an own integration needed HACS; the user rejected both because they want the app itself to offer the widget, without an extra app. A Lovelace card is the one widget form an app can deliver on its own: a JavaScript module listed as a dashboard resource.

### Key Decisions

- KD1. **Stay a Home Assistant app; no HACS integration, no second package, no MQTT.** (session-settled: user-directed — chosen over MQTT discovery through the Mosquitto app, parked on `feat/mqtt-discovery`, and over an own integration through HACS: the user wants the app itself to offer a widget without an extra app.) Governs R1, R8, R16.
- KD2. **The app ships a custom card and registers it itself as a `data:` URL resource, visibly and switchably.** (session-settled: user-directed — chosen over copying the file into Home Assistant's `www` folder and registering `/local/...`: that route needed a read-write mount of the whole config folder, AppArmor rules and a Core restart after creating `www`; a spike showed a `data:` module works.) Governs R1, R8–R12, R15.
- KD3. **The card only reads the app's sensors and opens the panel.** Data-changing actions stay in the Ingress panel, because only the panel knows which HA user acts (konzept "HA-Anbindung"). Governs R2, R4, R6, R7.
- KD4. **The card carries the redesigned panel's design: the "Stand" card with its three numbers, badges, shapes, the shield logo and the panel's German labels, coloured by Home Assistant's theme.** No sensor carried a person's region count, so R13 adds one. (session-settled: user-approved — the `regions` attribute chosen over showing two numbers and leaving the sensors as in 0.4.0.) Governs R2, R5, R13.
- KD5. **Standing project constraints:** stdlib-only Python 3.14 runtime, English code, German panel and card text, English public texts without emoji, a publishable app without household data, and the secrets rules of konzept "Geheimnisse". The card stays German only. (session-settled: user-approved — chosen over following `hass.language` with English text: the panel and the sensor names are German too.) Governs R5, R14, R16.
- KD6. **The option is on by default.** (session-settled: user-approved — chosen over an opt-in option: the user wants the card offered right after installation; the option is visible, documented, and turning it off removes the resource.) Governs R8, R10.
- KD7. **A notification only where Core can receive it and the user must act.** (session-settled: user-approved — chosen over a notification for every unfinished case: a Core that does not answer cannot show one, and safe mode resolves itself.) Governs R11.

### Requirements

**The card in the dashboard**

- R1. Once the app has registered the card and the browser has reloaded the dashboard, "Add card" lists "Databroker Shield" with a name, a description and a live preview, and adding it needs no YAML.
- R2. The card shows one block per person sensor with the person's name and three numbers labelled as on the panel's "Stand" card: Regionen, zutreffende Broker, Entwürfe. It also shows the work mailbox's brokers with evidence and the last cycle's outcome. A person added or deleted on the panel appears or disappears without editing the card.
- R3. The card has a defined look for each of these states: no sensor of the app at all, no person, the work mailbox before the first cycle or scan, and the sensors of deleted persons that Home Assistant would not delete ("Databroker Shield: entfernte Person"), which the card hides.
- R4. The card has one button, which opens the app's panel. It offers no other action.
- R5. The card follows the dashboard's theme in light, dark and custom themes and looks like a native Home Assistant card, with the panel's shapes, badges and shield logo.
- R6. The card reads only the app's sensors from the frontend's `hass` object. It sends no network request of its own and never renders a sensor's text as HTML.
- R7. The card shows `drafts` as a number and assumes nothing about how drafts come about; attributes it does not know are ignored, so slice 6a's new attributes change nothing.

**Installation and lifecycle**

- R8. An app option `dashboard_card`, on by default, controls the installation and is listed in the Configuration tab with a German and an English description.
- R9. With the option on, every app start leaves exactly one dashboard resource of the app, of type `module`, whose URL is the current card module. A start after an update replaces that resource's URL in place, a second resource of the app is deleted, and no other resource is ever touched.
- R10. With the option off, the next app start deletes the app's resources and nothing else.
- R11. Where the app cannot finish, it says so once in the log:
  - dashboards with YAML resources: no resource is created, and a Home Assistant notification also says that the card cannot be added automatically and how to switch resources to management in the UI or turn the option off;
  - safe or recovery mode: the app waits and retries every 30 seconds;
  - Core not answering: the app retries every 30 seconds.
- R12. Uninstalling the app leaves its resource behind; the module needs nothing else, so dashboards keep loading. DOCS.md says to turn the option off and restart the app before uninstalling, and how to delete the resource by hand.

**Sensors**

- R13. A person's sensor gains the attribute `regions`, the number of the person's legal regions. No sensor names a region.

**Secrets and boundaries**

- R14. The `SUPERVISOR_TOKEN` leaves the app only in the WebSocket `auth` message and the REST `Authorization` header; it appears in no log line, file, notification, card module or resource URL. The app password never reaches Home Assistant. The card module and its resource URL hold nothing about the household.
- R15. The app reads and writes nothing in Home Assistant's config folder: `config.yaml` has no `map` entry, and the AppArmor profile keeps files confined to `/data`.
- R16. Public texts stay English without emoji, the card's text is German, the app is released as 0.5.0, and the security rating stays 8.

### Acceptance Examples

- AE1. Covers R1, R9. **Given** storage-mode dashboards and the option on, **when** the app starts, **then** the resource list holds one `module` resource whose URL starts with the app's own prefix and percent-decodes to the shipped card source with the app's slug and version filled in.
- AE2. Covers R9. **Given** AE1, **when** the app restarts, **then** it sends no create, update or delete. **Given** a second resource of the app, **then** the first keeps or gets the current URL and the second is deleted.
- AE3. Covers R9. **Given** AE1 and a new card module in a later version, **when** the app starts, **then** the existing resource's URL is updated in place, keeping its ID.
- AE4. Covers R10. **Given** AE1, **when** the option is turned off and the app restarts, **then** the resource is gone, and a third start sends nothing.
- AE5. Covers R11. **Given** YAML resource mode, **when** the app starts with the option on, **then** no create is sent, and one log line and one notification say the card cannot be added automatically; neither holds the module URL.
- AE7. Covers R11. **Given** Core reports safe mode, **when** the app starts, **then** it sends no resource command and tries again on the next tick.
- AE8. Covers R6. **Given** a person named `<img src=x onerror=alert(1)>`, **when** the card renders, **then** the name shows as text and no element besides the card's own exists.
- AE9. Covers R14. **Given** an invented sentinel token, **then** it appears only in the fake Core's record of the WebSocket `auth` message and the REST `Authorization` headers, and nowhere in the log, `/data`, the card module, the resource URL or a notification.
- AE10. Covers R2, R3. **Given** two persons, one blanked sensor and a work mailbox sensor in state `unknown` without attributes, **then** the card shows two person blocks sorted by name, no block for the blanked sensor, the work mailbox number as "–" and the badge "noch kein Zyklus". **Given** no sensor of the app, **then** it shows only the empty state and the button.
- AE11. Covers R9, R10. **Given** resources `/local/other-card.js`, `/hacsfiles/x/x.js` and a `data:text/javascript` URL without the app's marker, **when** the app starts with the option on or off, **then** none of them is updated or deleted.

### Scope Boundaries

- No card editor beyond `getConfigForm` with two fields (KTD9).
- No actions in the card besides opening the panel (KD3).
- The panel stays free of JavaScript; the card is the only JavaScript the app ships.
- No English card text; the card is German like the panel (KD5).
- Non-goals considered and not built:
  - **No file in Home Assistant's `www` folder.** KTD1 documents that route as the fallback. Evidence that would change this: the human check shows a Home Assistant frontend or companion app refusing the `data:` module.
  - **No unattended path for YAML resource mode.** The module URL is tens of kilobytes, too long to paste from a notification. Evidence that would change this: a household running YAML resources that wants the card.
  - **No Unix-socket transport (`SUPERVISOR_SOCKET`) for Core.** The Supervisor prepares to stop the TCP token, announced for Supervisor API calls from 2027.6.0, and it is unclear whether `/core/*` is affected. It would hit the existing REST sensors too. Evidence that would change this: a Supervisor release notes entry or deprecation warning naming `/core/websocket` or `/core/api`.
  - **No cleanup on uninstall.** No hook exists; R12 covers it, and a left-behind card shows what the sensors still hold.
  - **No "app is overdue" signal on the card.** The card shows the last cycle's time; a stopped app shows an old time. Evidence that would change this: a household that missed a stopped app for days.
  - **No re-registration after a user deleted the resource by hand.** The resource lives in Core's storage and survives restarts; a deleted one comes back at the next app start, and DOCS says so.
  - **No live watch of the option.** Options are read once at start, as for every other option.
  - **No coordination between two installs of the app on one Home Assistant** (a local build beside the store build). Both claim the one marker, and the later start wins. Evidence that would change this: a user who runs both.
  - **No runtime handling of a damaged shipped card source.** The contract test of KTD13 rejects one before release.

#### Deferred to Follow-Up Work

- Slice 6a's U9 adds person attributes (`approved`, `sent`, `needs_attention`) and work mailbox attributes (`sending`, `sent_24h`). The card can show them in a later version; this plan only makes sure they break nothing (R7).
- An English card text following `hass.language`, if the app gains users outside German-speaking households.

---

## Planning Contract

### Key Technical Decisions

- KTD1. **The card is registered as a `data:` URL module that the app builds at start from one shipped source file.** (session-settled: user-directed — chosen over copying the file into `www/databroker_shield/` and registering `/local/databroker_shield/databroker-shield-card.js?v=<hash>`: that needed a read-write `homeassistant_config` map, AppArmor rules for it and a Core restart after creating `www`.) Implements R1, R4, R9, R14, R15.
  - The source is `src/databroker_shield/databroker-shield-card.js`; the Dockerfile's existing `COPY` takes it into the image. Its first bytes are the fixed marker comment `/* databroker-shield-card */` and a newline, and it holds exactly one placeholder line declaring the app constant with slug `null` and version `"dev"`.
  - At start the app replaces that one line with the parsed slug (KTD4) and the version from `databroker_shield.__version__`, both JSON-encoded. The URL is `data:text/javascript;charset=utf-8,` followed by the module percent-encoded as UTF-8, leaving only ASCII letters, digits and `-._~` unescaped. Escaping the rest is required: the URL parser drops raw newlines and tabs, `#` starts a fragment, and a raw `%` reads as an escape.
  - The app's own resources are exactly those whose URL starts with the `data:` header plus the encoded marker (`OWN_PREFIX`). Nothing else is ever touched (AE11).
  - The URL changes whenever the module's bytes change, so it needs no hash query, and a browser reload always loads the current card.
  - The URL holds only shipped code, the slug and the version (R14). A test caps it at 256 KiB, far below the WebSocket message limits on the way to Core (Assumptions).
  - Evidence: Core validates `url` only as `cv.string` (`homeassistant/components/lovelace/const.py`, `RESOURCE_CREATE_FIELDS`); the frontend's `loadModule` sets the URL as the `src` of a `<script type="module">` (`src/common/dom/load_resource.ts`); a local browser spike showed a `data:text/javascript` module defining the custom element and pushing to `window.customCards`; the user's Home Assistant sends no Content-Security-Policy header, runs dashboards in storage mode and has no resources yet.
  - Fallback, not built: if a real Home Assistant frontend refused `data:` modules, the `www` route above is the documented alternative, with its map, AppArmor rules and restart notice.
- KTD2. **A stdlib RFC 6455 client in two layers, one short session per reconcile.** `ws_wire.py` is pure: the client handshake request and the check of `Sec-WebSocket-Accept`, masked client text frames, and parsing of server text, continuation, ping and close frames with 7-, 16- and 64-bit lengths and a 1 MiB message cap. `core_ws.py` owns the socket like `imap_client.py`: it connects to `supervisor` port 80, upgrades `/core/websocket`, answers `auth_required` with `auth` within the 10-second window, answers pings, and runs numbered commands. Every call returns one closed outcome, mirroring `core_api.py`: result, command error (code only), unavailable (no connection, 502 before the upgrade, or a close right after `auth_ok`), refused (`auth_invalid`), or unexpected (class name only). A timeout on connect, upgrade or any command counts as unavailable. No outcome holds the token, a frame or a message body. A session connects, runs the three reads of KTD5 and then one command per action KTD4 returns, answers pings while it runs, and closes. Implements R9–R11, R14.
- KTD3. **The token rule widens by one place.** konzept "Geheimnisse" rule 6 and the `core_api.py` docstring say the token goes only into the `Authorization` header. Over the WebSocket it must go into the `auth` message. `core_ws.py` reveals the `Secret` only while building that one frame, and the sentinel tests of U3 and U8 cover the new path. The rule's wording changes in U9. Implements R14.
- KTD4. **Reconcile is a pure function from what Core holds to what to send.** `card_resource.py` holds the closed values and the decision. Implements R9, R10.
  - `AppSlug`, parsed at the boundary from the container hostname (the Supervisor sets it to the slug with `-` for `_`): `local-databroker-shield` or 8 lowercase hex characters plus `-databroker-shield`. `AppSlug` holds the Supervisor slug with `-` turned back into `_` (`local_databroker_shield`, `a1b2c3d4_databroker_shield`); `/app/<slug>` uses that form. Anything else is no slug; the module then carries `null`, and the card falls back to `hass.panels` (KTD7).
  - `CardModule`: built from the shipped source, the slug and the version per KTD1. A source without the marker first or without exactly one placeholder line raises; the contract test of KTD13 runs this same builder on the shipped file, so the installer needs no outcome for it.
  - `ResourceList`: Core's list parsed at the boundary into ID, type and URL; an entry is the app's own only when its URL starts with `OWN_PREFIX`. An entry with a missing or non-string ID or URL is never own.
  - `reconcile(own_resources, desired | None)` returns a closed set of actions: nothing; create; or update the first own resource when its URL or type differs and delete the rest. With `None` (option off) it deletes every own resource.
  - Core's wire shapes (Core 2026.12.0, `components/lovelace/resources.py` and `helpers/collection.py`): `lovelace/resources` returns items with `id`, `type` and `url`; `lovelace/resources/create` takes `res_type` and `url`; `lovelace/resources/update` takes `resource_id`, `res_type` and `url`; `lovelace/resources/delete` takes `resource_id`. The message's own `type` field holds the command name, which is why the resource type travels as `res_type`.
- KTD5. **The installer runs at start in its own daemon thread until it reaches a final outcome.** `card_install.py` has one loop. Implements R9–R11.
  1. Build the desired URL once from the shipped source (KTD1), or `None` with the option off.
  2. Open one WebSocket session: `get_config` (safe or recovery mode means wait), `lovelace/info` (`resource_mode: yaml` is a final outcome without a resource command; with the option off it is the "off" outcome), `lovelace/resources`, then the actions of KTD4.
  3. Wait 30 seconds after unavailable, unexpected or safe mode, and stop at any final outcome: installed, up to date, removed, off with nothing to remove, YAML mode, refused, or a command error.

  It starts in `cli._serve` beside the publisher, only with a token, and the serve loop never waits for it. A separate thread was chosen over a step in the publisher's pass because the publisher's `Seen` and notification logic would gain a second concern for a one-time job.
- KTD7. **The card is one ES module with a pure view model and a thin element.** The module exports `cardView(states, config, locale)`, a pure function from the `hass.states` map to a plain view: person blocks sorted by name, the work mailbox line, the empty states of R3, and the badge words of KTD10. Only state numbers and the attributes `friendly_name`, `regions`, `drafts`, `last_cycle`, `sync` and `scan` are read. A person's name is `friendly_name` with the suffix `": zutreffende Broker"` that `ha_state._person_state` appends removed, or the whole `friendly_name` when the suffix is absent. A person sensor named "Databroker Shield: entfernte Person" (`_BLANK_NAME` in `ha_publisher.py`, set on removed persons) gets no block. The element class is defined only when `customElements` exists and only when the tag is not yet defined, so a second load of another module version does nothing. Rendering uses `createElement` and `textContent` only, re-renders only when one of the app's states changed, and wraps the content in `ha-card`. The button dispatches `hass-action` with `navigate` to `/app/<slug>` from the embedded app constant (KTD1); without a slug it uses the first entry of `hass.panels` whose `component_name` is `app` and whose `config.addon` ends in `_databroker_shield`, and without either it shows no button. `getStubConfig` returns `{}`, which means all persons and the work mailbox, so new persons show up without editing. Implements R2–R7.
- KTD8. **The person sensor gains `regions`.** `PersonFacts` gains `regions`, and `read_snapshot` counts `person.regions`. Adding one count attribute to an existing sensor keeps "only sensors" true (KD3) and keeps konzept's rule that no sensor names a region. (session-settled: user-approved — chosen over a card with two numbers; it instantiates KD4.) Implements R13, R2.
- KTD9. **The card picker entry and the editor.** `window.customCards` gets `type: databroker-shield-card`, name "Databroker Shield", a German description, `preview: true` and the repository URL from `repository.yaml`. `getConfigForm` offers two fields, a title (text) and "Arbeits-Postfach anzeigen" (boolean, default on), so the card editor shows a form instead of YAML. (session-settled: user-approved — chosen over a card without options, where the stub `{}` alone makes it addable.) `getGridOptions` asks for 12 columns with a minimum of 6, and `getCardSize` counts one row for the head, three per person and two for the work mailbox. Implements R1.
- KTD10. **Design: the panel's shapes, Home Assistant's colours.** The card reuses the panel's structure and sizes from `style.css`: a head with the shield and the title, per person the name and a three-column grid of tiles (8 px radius, 28 px number, 12 px label), 8 px-radius badges, and the button row with a divider on top. The button is a native `<button>`, at least 40 px high, with a `:focus-visible` outline in `--primary-color` and its visible label as its name; the inlined shield is `aria-hidden`. The work mailbox block has a head row with `MAILBOX_HEADING` and its badge, one tile with the sensor's number and "Broker mit Nachweis", and a muted line "Letzter Zyklus" with `last_cycle` as date and time through `Intl.DateTimeFormat` in the given locale; a missing or unparsable `last_cycle` leaves the line out. Only the work mailbox block has a badge; person blocks have none. The first matching row picks it, from the values `ha_state.SyncWord` and `ha_state.ScanWord` define:

  | Condition | Badge | Tone |
  |---|---|---|
  | no `sync` attribute (no cycle yet) | "noch kein Zyklus" | neutral |
  | `sync: failed` | "Abgleich fehlgeschlagen" | warn |
  | `scan: failed` | "Scan fehlgeschlagen" | warn |
  | `scan: skipped` | "kein Postfach" | neutral |
  | `scan: waiting` | "wartet auf Broker-Liste" | neutral |
  | `sync: ok` and `scan: done` | "abgeschlossen" | ok |

  The tile grid is three columns with `minmax`, wraps onto more rows when the card is narrow (6 grid columns or a 320 px phone), labels wrap instead of being cut, and long person names wrap. Colours come only from theme variables:

  | Panel token | Card variable |
  |---|---|
  | `--card`, card radius and border | `ha-card` itself |
  | `--text` | `--primary-text-color` |
  | `--muted` | `--secondary-text-color` |
  | `--field` (tile background) | `--secondary-background-color` |
  | `--border` | `--divider-color` |
  | `--primary`, `--button` | `--primary-color` |
  | `.badge` | `--secondary-background-color` with `--primary-text-color` |
  | `.badge.warn`, `.badge.ok` | `--warning-color`, `--success-color`, tinted with `color-mix` |

  Labels shared with the panel come from `ui_text.py` (`STATUS_HEADING`, `STAT_REGIONS`, `STAT_BROKERS`, `STAT_DRAFTS`, `NO_PERSONS`, `MAILBOX_HEADING`, `APP_NAME`), and a Python test checks the JS holds each of them. Card-only words: "Broker mit Nachweis", "Letzter Zyklus", "Panel öffnen", "Noch keine Daten von Databroker Shield", and the six badge words of the table above. The shield is `docs/images/icon.svg`, inlined as SVG with its own gradient; a test compares its path data. Implements R2, R5.
- KTD11. **Telling the user: fixed log lines on change, and one notification for YAML mode.** Log lines, prefixed `card:` like the `ha:` lines and written only when the text changes:
  - `card: dashboard card installed; reload the browser to find it under "Add card"`;
  - `card: dashboard card is up to date`;
  - `card: dashboard card removed`;
  - `card: dashboard card is off; nothing to remove`;
  - `card: Home Assistant does not answer (<outcome>); the card follows when it does`;
  - `card: Home Assistant runs in safe mode; the card waits`;
  - `card: dashboards use YAML resources; the card cannot be added automatically`;
  - `card: Home Assistant refused the resource (<outcome>)`;
  - `card: no SUPERVISOR_TOKEN; the card is off`.

  For YAML mode with the option on, the app also calls `persistent_notification.create` over the existing REST client with the fixed `notification_id` `databroker_shield_card`, title "Databroker Shield" and a German message naming the two ways out (KD7). The fixed ID makes a repeat replace, not add. `<outcome>` is the closed value of KTD2; no line or notification holds the module URL. Implements R11, R14.
- KTD12. **The option and the packaging.** `config.yaml` gains `dashboard_card: true` under `options` and `bool` under `schema`, and version 0.5.0 in U9. `settings.py` gains a boolean reader that refuses anything but `true` or `false`, and `AppOptions` gains `dashboard_card`. `src/databroker_shield/__init__.py` gains `__version__`, pinned by the packaging contract test to `pyproject.toml` and `config.yaml`. The packaging contract test's schema keys gain `dashboard_card`; `map` stays in `FORBIDDEN_KEYS`, and the AppArmor test stays pinned to `/data`. The security rating formula counts neither `map` nor `homeassistant_api`; the human check confirms 8. Implements R8, R15, R16.
- KTD13. **Testing the JavaScript without a runtime dependency.** (session-settled: user-approved — `node --test` chosen as a dev-only gate with no npm package, over relying on the contract test and the browser check alone.) The pure view model runs under Node's built-in test runner, a dev tool like `uv`. A Python contract test reads the shipped file and fails on `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`, `fetch(`, `XMLHttpRequest`, `WebSocket`, `EventSource`, `import(` and any `http` or `https` URL other than the repository URL from `repository.yaml` (KTD9) and the SVG namespace `http://www.w3.org/2000/svg` (KTD10). It also checks the labels and the shield of KTD10, the marker as the first bytes, the one placeholder line, and that `card_resource` builds a URL under the 256 KiB cap from the shipped file. A browser check with `playwright-cli` loads the module through its generated `data:` URL into a static harness page with a stub `ha-card`, theme variables and invented states, in light and dark, and screenshots each state of AE10 and AE8. Implements R5, R6.
- KTD14. **The Docker smoke run proves the installer against a fake Core WebSocket.** `smoke_fakes.py` answers the WebSocket upgrade at `/core/websocket` on the `supervisor` alias, using the server half of `tests/core_ws_fake.py`, which speaks `ws_wire` frames. It keeps a resource list, knows `get_config`, `lovelace/info` and the resource commands with KTD4's wire shapes (anything else is `invalid_format`), switches to YAML mode or safe mode and seeds foreign resources on the control port, and records every message. The app container gets `--hostname local-databroker-shield`. Implements AE1–AE5, AE7, AE9, AE11 in the built image.

### High-Level Technical Design

One installer run at app start (KTD1, KTD4, KTD5, KTD11):

```mermaid
sequenceDiagram
  participant I as Installer thread
  participant P as Supervisor proxy
  participant C as Core
  I->>I: build data URL from the shipped source (option on) or none (option off)
  I->>P: GET /core/websocket (upgrade)
  P-->>I: auth_required
  I->>P: auth (token)
  P-->>I: auth_ok
  I->>C: get_config
  alt safe or recovery mode
    I-->>I: wait 30 s, retry
  else normal
    I->>C: lovelace/info
    alt resource_mode yaml
      I->>C: persistent_notification.create (REST, option on only)
    else storage
      I->>C: lovelace/resources
      I->>C: create, or update first own and delete other own, or nothing
    end
  end
  I->>P: close
```

Installer outcomes (KTD5, KTD11):

```mermaid
stateDiagram-v2
  [*] --> Connecting: start with token
  Connecting --> Waiting: unavailable, unexpected or safe mode
  Waiting --> Connecting: after 30 s
  Connecting --> Installed: created or updated
  Connecting --> UpToDate: nothing to send
  Connecting --> Removed: option off, own resources deleted
  Connecting --> Off: option off, nothing to remove
  Connecting --> YamlMode: resource_mode yaml
  Connecting --> Refused: auth_invalid or command error
  Installed --> [*]
  UpToDate --> [*]
  Removed --> [*]
  Off --> [*]
  YamlMode --> [*]
  Refused --> [*]
```

What the card renders (KTD7, KTD10, R3):

```mermaid
flowchart TB
  S[hass.states] --> A{any sensor of the app?}
  A -->|no| E[empty state and button]
  A -->|yes| P{person sensors with a number?}
  P -->|none| N[Noch keine Person angelegt]
  P -->|some| B[one block per person, sorted by name: Regionen, zutreffende Broker, Entwuerfe]
  N --> W{show work mailbox?}
  B --> W
  W -->|yes| M[Arbeits-Postfach: number or dash, badge, last cycle]
  W -->|no| X[button row]
  M --> X
```

### Output Structure

```text
databroker_shield/src/databroker_shield/
  databroker-shield-card.js   the card source, shipped verbatim
  ws_wire.py                  pure RFC 6455 frame codec
  core_ws.py                  WebSocket session to Core through the proxy
  card_resource.py            pure: slug, card module and data URL, reconcile
  card_install.py             session, retries, log lines, notification
databroker_shield/tests/
  core_ws_fake.py             in-process fake Core WebSocket
  test_ws_wire.py
  test_core_ws.py
  test_card_resource.py
  test_card_install.py
  test_card_js.py             contract test on the shipped JS
  js/card_view.test.mjs       node --test on the view model
databroker_shield/scripts/
  card_harness.py             writes the browser-check page with the data URL
```

### System-Wide Impact

- **Home Assistant config:** untouched; no mount, AppArmor unchanged (R15). The card module lives in Core's resource storage as the resource's URL.
- **Updating 0.4.0 installs:** with the default on, the update adds a resource without a further click; the CHANGELOG says so (KD6).
- **Every HA user:** the card shows every person's name and numbers, as the sensors already do (konzept "Sensoren"). The module reaches only logged-in users through the resource list and holds no data (R14).
- **Settings > Dashboards > Resources** (advanced mode) shows one entry with a long `data:` URL.
- **Sensors:** one new attribute, `regions` (R13). Tile cards from DOCS.md keep working.
- **Slice 6a:** its new attributes need no card change (R7); its migration and sensor work are untouched.
- **Panel:** unchanged and still free of JavaScript. The DOCS section with the button card YAML is replaced by the card.
- **Trust boundary:** a second channel to Core (WebSocket) with the same token and admin rights (KTD2, KTD3).

### Assumptions

- Browsers and the companion apps load a `data:` module resource as the local spike did. The human check in Definition of Done confirms it on the real Home Assistant; KTD1's fallback covers a refusal.
- The WebSocket path from the app through the Supervisor proxy to Core accepts a message of up to 256 KiB (aiohttp's default limit is 4 MiB; not verified against the running proxy). The URL cap of KTD1 keeps the message small, and the human check confirms the create.
- The Supervisor keeps setting the container hostname from the slug with `-` for `_`. If it does not, `AppSlug` parses nothing and the card uses the fallback (KTD4).
- `get_config` over the WebSocket reports `safe_mode` and `recovery_mode` in Home Assistant 2026.12. If a key is missing, the app treats it as false.
- `getConfigForm` is available in the frontend of Home Assistant 2026.12; its exact introduction version was not verified.
- `persistent_notification.create` with the same `notification_id` replaces the earlier notification instead of adding one.
- Node 22 or later runs the `.js` source with `export` as an ES module through syntax detection; the dev Mac has Node 26.

### Sequencing

U1 lands first: the option and the version constant, which change nothing visible. U2, U4 and U6 have no dependencies. U3 needs U2. U7 needs U4 (the marker and placeholder contract) and U6. U5 needs U1, U3, U4 and U7 (its tests build the URL from the shipped source). U8 needs U5 and U7. U9 comes last.

---

## Implementation Units

File paths below are repo-relative. Paths starting with `docs/`, the root `README.md` and `repository.yaml` are at the repository root.

### U1. Option and version constant

**Goal:** the app has the `dashboard_card` option and knows its own version, and nothing else changes.

**Requirements:** R8, R15, R16; KD6, KTD12.

**Dependencies:** none.

**Files:**
- `databroker_shield/config.yaml`
- `databroker_shield/translations/de.yaml`
- `databroker_shield/translations/en.yaml`
- `databroker_shield/src/databroker_shield/__init__.py`
- `databroker_shield/src/databroker_shield/settings.py`
- `databroker_shield/tests/test_settings.py`
- `databroker_shield/tests/test_app_package.py`

**Approach:**
1. Add the option and schema entry of KTD12; no `map`, no AppArmor change.
2. Add the boolean reader and `AppOptions.dashboard_card`, default true when the key is absent.
3. Translations: a German and an English name and description, saying the option adds the card to Home Assistant's dashboard resources and that turning it off removes it at the next start.
4. Add `__version__` and pin it in the packaging contract test; extend the schema-keys check.

**Execution note:** packaging first; the contract test is the proof.

**Patterns to follow:** `_Reader.notify_entity` and the existing option tests; `ConfigTest` in `tests/test_app_package.py`.

**Test scenarios:**
- `dashboard_card` absent parses to true; `true` and `false` parse; `"yes"`, `1` and `null` raise a `SettingsError` naming the key only.
- The schema keys equal the option keys including `dashboard_card`.
- `__version__` equals the version in `pyproject.toml` and `config.yaml`.
- The existing tests that forbid `map` and pin AppArmor to `/data` pass unchanged.

**Verification:** both test runners are green; the defaults parse.

### U2. WebSocket frame codec

**Goal:** a pure codec for the client side of RFC 6455.

**Requirements:** R14; KTD2.

**Dependencies:** none.

**Files:**
- `databroker_shield/src/databroker_shield/ws_wire.py`
- `databroker_shield/tests/test_ws_wire.py`

**Approach:**
1. Closed frame types: text, continuation, ping, pong, close; anything else is a protocol error.
2. Encode: the upgrade request for a path and key, masked client text, pong and close frames, with the mask from an injected source.
3. Decode: a server frame from bytes with all three length forms, reassembly of continuation frames up to the 1 MiB cap, and the accept-key check.
4. The decoder also covers the server half the fake needs (unmasked frames out, masked frames in).

**Execution note:** test-first from the RFC's worked examples, before any socket exists.

**Patterns to follow:** `imap_wire.py` (pure codec beside a socket owner).

**Test scenarios:**
- The accept key for `dGhlIHNhbXBsZSBub25jZQ==` is `s3pPLMBiTxaQ9kYGzzhZRbK+xOo=` (RFC 6455 section 1.3).
- "Hello" as an unmasked frame is `81 05 48 65 6c 6c 6f`, and masked with key `37 fa 21 3d` is `81 85 37 fa 21 3d 7f 9f 4d 51 58` (section 5.7).
- A 256-byte and a 65,536-byte payload use the 16-bit and 64-bit length forms.
- A message split into a text frame and two continuation frames decodes as one; a message over 1 MiB is a protocol error.
- A ping frame yields a pong with the same payload; a close frame yields its code.
- An unknown opcode, a reserved bit set, or a masked server frame is a protocol error.

**Verification:** both runners green; no mutant survives in `ws_wire.py`.

### U3. Core WebSocket session and fake

**Goal:** one short session to Core through the Supervisor, with closed outcomes and the token only in `auth`.

**Requirements:** R14; KTD2, KTD3.

**Dependencies:** U2.

**Files:**
- `databroker_shield/src/databroker_shield/core_ws.py`
- `databroker_shield/tests/core_ws_fake.py`
- `databroker_shield/tests/test_core_ws.py`
- `databroker_shield/src/databroker_shield/core_api.py`
- `databroker_shield/tests/test_core_api.py`

**Approach:**
1. `core_ws.py`: connect, upgrade, authenticate, run commands by increasing ID, answer pings while waiting, close. Base URL injected like `core_base`; 10-second timeouts.
2. Outcomes as KTD2 lists them, each with a `__str__` like the `core_api` outcomes so log lines can name them.
3. `core_ws_fake.py`: a threaded socket server speaking `ws_wire`, scripted per test: auth answer, command answers, a 502 before the upgrade, a close after `auth_ok`, a ping mid-command. It records every message it received, and it answers a resource command with a missing or extra field (per KTD4's wire shapes) with `success: false` and code `invalid_format`, as Core does.
4. `core_api.py` gains `create_notification(notification_id, title, message)` for `persistent_notification.create`, shaped like `send_message`.

**Execution note:** test-first against the fake; the sentinel scenario comes first.

**Patterns to follow:** `core_api.CoreApi` (closed outcomes, never raises, `Secret.reveal` at one spot); `tests/imap_fake.py`.

**Test scenarios:**
- Covers AE9. With a sentinel token, the fake sees it in the `auth` message only; it is in no outcome's `repr` or `str`, and no outcome holds a frame or body.
- `auth_invalid` gives refused; a 502 before the upgrade and a close right after `auth_ok` give unavailable.
- A command answered `success: false` with `unknown_command` gives a command error holding the code only.
- A ping between two commands is answered with a pong, and the session continues.
- A wrong `Sec-WebSocket-Accept`, invalid JSON and a timeout give the outcomes KTD2 names, and the socket is closed afterwards.
- A command carrying a 200 KiB string reaches the fake intact.
- `create_notification` posts the fixed body to `/services/persistent_notification/create` and maps statuses like `send_message`.

**Verification:** both runners green; coverage of `core_ws.py` at least 95 % branches.

### U4. Slug, card module and reconcile

**Goal:** the pure decisions of the installer.

**Requirements:** R9, R10, R14; KTD1, KTD4.

**Dependencies:** none.

**Files:**
- `databroker_shield/src/databroker_shield/card_resource.py`
- `databroker_shield/tests/test_card_resource.py`

**Approach:**
1. `AppSlug` from a hostname.
2. `CardModule` from source text, slug and version, and the `data:` URL and `OWN_PREFIX` of KTD1.
3. `ResourceList` parsed from Core's answer.
4. `reconcile` as KTD4 says, returning a closed set of actions.

**Execution note:** test-first; pure.

**Patterns to follow:** `ha_state.diff` (pure difference into sends); parse-at-boundary in `settings.py`.

**Test scenarios:**
- `local-databroker-shield` parses to `local_databroker_shield` and `a1b2c3d4-databroker-shield` to `a1b2c3d4_databroker_shield`; `databroker-shield`, `A1B2C3D4-databroker-shield` and `a1b2c3d4-other` do not parse.
- An invented source with the marker and one placeholder line gives a module whose first bytes are the marker and whose app constant holds the JSON-encoded slug and version; without a slug it holds `null`.
- A source without the marker first, with no placeholder line, or with two placeholder lines is refused.
- The URL starts with `OWN_PREFIX` and percent-decodes to the module exactly; it holds no raw newline, tab, space, `#` or `%` outside an escape; an umlaut round-trips as UTF-8.
- Covers AE1. No own resource gives one create of type `module` with the desired URL.
- Covers AE2. One own resource with the desired URL and type `module` gives nothing; two own resources give an update of the first only when it differs, and a delete of the second.
- Covers AE3. An own resource with an older URL gives an update of that ID.
- Covers AE4. Option off with two own resources gives two deletes; with none, nothing.
- Covers AE11. `/local/other-card.js`, `/hacsfiles/x/x.js`, a `data:text/javascript` URL without the marker, and entries with a missing or non-string ID or URL never appear in an action.

**Verification:** both runners green; no mutant survives in `card_resource.py`.

### U5. Installer thread

**Goal:** the app reconciles the resource at every start, as KTD5 runs it.

**Requirements:** R8–R11, R14; KTD5, KTD11.

**Dependencies:** U1, U3, U4, U7.

**Files:**
- `databroker_shield/src/databroker_shield/card_install.py`
- `databroker_shield/src/databroker_shield/cli.py`
- `databroker_shield/tests/test_card_install.py`
- `databroker_shield/tests/test_cli.py`

**Approach:**
1. Build the desired URL from the shipped source through U4, or none with the option off.
2. Session step with the commands of KTD5 and the actions from U4.
3. Outcome lines and the notification of KTD11, each written once per change of text.
4. `cli._serve` reads the hostname, builds the installer when a token exists and starts it as a daemon thread after the panel; without a token it writes the KTD11 line once.
5. Add `card_install.py` and `core_ws.py` to mutmut's `do_not_mutate`, like the other I/O modules.

**Execution note:** test-first with `core_ws_fake`; then one integration test through `cli.main(["serve", ...])` with a fake sleep.

**Patterns to follow:** `ha_publisher.Publisher._say` (one line per change), `PublisherThread`, `cli._publisher`.

**Test scenarios:**
- Covers AE1. Storage mode, option on, no resources: one create whose URL decodes to the shipped source with slug and version, and the installed line.
- Covers AE2. A second run sends no create, update or delete and writes the up-to-date line.
- Covers AE3. An own resource with an older URL is updated in place.
- Covers AE4. Option off removes the own resources with the removed line; a second run sends nothing and writes the off line.
- Covers AE5. YAML mode, option on: no resource command, the YAML line once, and one notification whose message holds neither `data:` nor the marker.
- YAML mode, option off: no resource command, the off line, no notification.
- Covers AE7. Safe mode: no resource command; the next tick retries and succeeds after the fake leaves safe mode.
- Unavailable on the first try and available on the second: the unavailable line once, then installed.
- An unexpected outcome (invalid JSON from the fake) on the first try and success on the second: the does-not-answer line once, then installed.
- A create sent with `type` instead of `res_type` is refused by the fake, so the shape test fails before any human check.
- `auth_invalid` and a command error each end with the refused line and no retry.
- Covers AE11. Foreign resources seeded in the fake are unchanged after a run with the option on and one with it off.
- Covers AE9. With a sentinel token and app password, neither appears in any line, notification, resource URL or file under `/data`.
- `serve` without a token starts no installer and writes the KTD11 line once.

**Verification:** both runners green; every KTD11 line is produced by at least one test.

### U6. `regions` on the person sensor

**Goal:** the card can show the panel's three numbers.

**Requirements:** R13; KTD8.

**Dependencies:** none.

**Files:**
- `databroker_shield/src/databroker_shield/ha_state.py`
- `databroker_shield/src/databroker_shield/ha_store.py`
- `databroker_shield/tests/test_ha_state.py`
- `databroker_shield/tests/test_ha_store.py`

**Approach:**
1. `PersonFacts.regions` and the attribute on `_person_state`.
2. `read_snapshot` counts `person.regions`.

**Execution note:** test-first.

**Patterns to follow:** `drafts` on `PersonFacts`.

**Test scenarios:**
- A person with two regions gets `regions: 2`; one without gets `regions: 0`.
- Adding a region on the panel changes the attribute and the diff posts the sensor again.
- No attribute value is a string that names a region.

**Verification:** both runners green; the publisher tests pass unchanged apart from the new attribute.

### U7. The card module

**Goal:** the card of R1–R7 in the panel's design.

**Requirements:** R1–R7; KTD1, KTD7, KTD9, KTD10, KTD13.

**Dependencies:** U4 (the marker and placeholder contract), U6.

**Files:**
- `databroker_shield/src/databroker_shield/databroker-shield-card.js`
- `databroker_shield/tests/js/card_view.test.mjs`
- `databroker_shield/tests/test_card_js.py`
- `databroker_shield/scripts/card_harness.py`

**Approach:**
1. The marker as first bytes and the one placeholder line of KTD1.
2. The pure `cardView` and its badge and number formatting with `Intl` and the given locale.
3. The element: `setConfig` (throws on a wrong type for `title` or `show_work_mailbox` and ignores every other key, because the frontend adds `type`, `grid_options`, `visibility` and others), the `hass` setter with change detection, rendering per KTD7 and KTD10, the button per KTD7.
4. Registration per KTD9, guarded per KTD7.
5. The contract test of KTD13, and `card_harness.py`, which writes the harness page into a given scratch folder with the module embedded through its `data:` URL from U4.

**Execution note:** test-first on `cardView` with `node --test`; then the contract test; the browser check last.

**Patterns to follow:** `_status_section`, `_stat`, `_person_list` in `ui_pages.py` for structure; `style.css` for sizes.

**Test scenarios:**
- Covers AE10. Two persons and one blanked sensor (state `unavailable`, name "Databroker Shield: entfernte Person"): two blocks sorted by name, no blanked block. Person fixtures in the node tests and the harness use the exact `friendly_name` shape `ha_state` produces (`"Anna: zutreffende Broker"`), and the block shows "Anna".
- A Python contract test checks that the suffix the JS strips equals the one `ha_state._person_state` appends.
- Each row of KTD10's badge table gives its word and tone; a missing `last_cycle` leaves out the "Letzter Zyklus" line.
- Covers AE10. No app sensor: the empty view with the button only.
- A person sensor without `regions` shows "–" for Regionen; a non-numeric `drafts` shows "–".
- Work mailbox `unknown` without attributes: "–" and "noch kein Zyklus"; `scan: failed` gives the warn badge; `last_cycle` formats in the given locale.
- `show_work_mailbox: false` leaves out the work mailbox line.
- Unknown attributes such as `approved` and `sending` change nothing in the view.
- `getStubConfig` returns `{}`; `setConfig({title: 3})` throws; `setConfig({type: "custom:databroker-shield-card", grid_options: {columns: 6}, visibility: []})` succeeds.
- Covers AE8. The contract test finds none of the forbidden APIs of KTD13; the browser check renders the HTML name as text.
- The contract test finds every shared label of KTD10, the shield's path data, the marker first, one placeholder line, and a generated URL under 256 KiB.
- Browser check, loaded through the `data:` URL: one person, three persons, no sensor and the work mailbox states, each in light and dark theme variables, plus a 320 px wide card with a long invented name where tiles wrap and no label is cut; the button is reached with Tab and shows its focus ring; a second module with another version does not throw.

**Verification:** `node --test` green; the contract test green under both runners; screenshots of the browser check reviewed against the panel.

### U8. Fake Core WebSocket in the Docker smoke run

**Goal:** the built image proves the installer end to end.

**Requirements:** R9–R11, R14 in the built image; KTD14.

**Dependencies:** U5, U7.

**Files:**
- `databroker_shield/scripts/smoke_fakes.py`
- `databroker_shield/scripts/smoke_core.py`
- `databroker_shield/scripts/docker_smoke.sh`

**Approach:**
1. Serve the fake Core WebSocket from `smoke_fakes.py` as KTD14 says, sharing state with the fake REST Core so notifications are recorded too.
2. Start the app with the hostname of KTD14.
3. Add `smoke_core.py` modes per acceptance example, reading the fake over the control port.

**Execution note:** smoke-first; each mode exits non-zero on its first violation, like the existing modes.

**Test scenarios:**
- Covers AE1, AE2. First start creates one resource whose URL decodes to the shipped source; a restart sends nothing.
- Covers AE4. A start with `dashboard_card: false` removes the resource.
- Covers AE5. YAML mode: no create, the log line and one notification.
- Covers AE7. Safe mode for 40 seconds, then normal: no command during safe mode, one create after.
- Covers AE11. Seeded foreign resources are untouched after the starts above.
- Covers AE9. The sentinel token appears only in the fake's `auth` record and REST headers; not in the log, `/data`, the resource URL or a notification.

**Verification:** `scripts/docker_smoke.sh` exits 0, the existing sections stay green, and no container, network or scratch folder is left.

### U9. Documentation and release

**Goal:** users can use, switch off and remove the card; project docs describe it; the app is 0.5.0.

**Requirements:** R8, R11, R12, R13, R16; KTD3, KTD11, KTD12.

**Dependencies:** U1–U8.

**Files:**
- `databroker_shield/DOCS.md`
- `databroker_shield/CHANGELOG.md`
- `databroker_shield/README.md`
- `databroker_shield/config.yaml`
- `databroker_shield/pyproject.toml`
- `databroker_shield/src/databroker_shield/__init__.py`
- `databroker_shield/tests/test_app_package.py`
- `README.md`
- `docs/installation.md`
- `docs/konzept.md`
- `docs/glossar.md`
- `databroker_shield/src/databroker_shield/core_api.py`

**Approach:**
1. DOCS.md, English, no emoji: a section "Dashboard card" covering adding it, what it shows, the option, the browser reload, YAML resources (no automatic install; how to switch to management in the UI or turn the option off), safe mode, removal before uninstall and by hand (Settings > Dashboards > Resources in advanced mode, the entry starting with `data:text/javascript`), "Custom element doesn't exist" behind a reverse proxy whose Content-Security-Policy forbids `data:` scripts, and the KTD11 log lines. Replace "Opening the panel from the dashboard" with a pointer to the card; add `regions` under the person sensor; extend "Access to Home Assistant" with the WebSocket use and the fact that the app reads nothing in the config folder.
2. CHANGELOG 0.5.0, stating that the update adds a dashboard resource unless the option is turned off; README feature line.
3. Version 0.5.0 in `config.yaml`, `pyproject.toml`, `__version__` and the version pin of the contract test.
4. `docs/konzept.md` (German): HA-Anbindung and Oberfläche for the card, the "Sensoren" row for `regions`, Geheimnisse rule 6 for the `auth` message (KTD3), a table of revisable decisions for this slice including the `www` fallback, and the open point about discovery through HACS closed.
5. `docs/glossar.md` (German): Dashboard-Karte, Karten-Ressource, App-Slug; the Sensor entry gains `regions`.
6. `docs/installation.md` (German): the human checks of Definition of Done.
7. The `core_api.py` docstring names the WebSocket `auth` message as the token's second place.

**Test expectation:** none -- documentation and the version pin, which the contract test covers.

**Verification:** every KTD11 line appears in DOCS.md; no public text contains emoji or household data; versions match.

---

## Verification Contract

All commands run from `databroker_shield/` with the pinned Python 3.14, except the smoke run and the browser check.

| Gate | Command | Applies to | Passes when |
|---|---|---|---|
| Tests (pytest) | `uv run pytest -q` | every unit | all green |
| Tests (stdlib runner) | `uv run python -m unittest discover -s tests` | every unit | all green, same count as pytest |
| JS view model | `node --test tests/js/` | U7 | all green, no npm package installed |
| Coverage | `uv run coverage run -m pytest && uv run coverage report` | U1–U6 | at least 95 % branch coverage on `src/` |
| Lint and format | `uv run ruff check src tests scripts` and `uv run ruff format --check src tests scripts` | U1–U8 | no findings |
| Duplication | `uv run pylint --disable=all --enable=duplicate-code src` | U2–U6 | 10.00/10 |
| Mutation | `uv run mutmut run` with `ws_wire.py`, `card_resource.py` and `ha_state.py` in scope | U2, U4, U6 | no surviving mutants, or each survivor justified in the commit message |
| Secret leak | the sentinel scenarios of U3, U5 and U8 | those units | token and app password only where R14 allows |
| Packaging contract | `tests/test_app_package.py` under both runners | U1, U9 | green |
| Docker smoke | `DOCKER=/usr/local/bin/docker bash scripts/docker_smoke.sh` on the dev Mac | U8, re-run after U9 | exits 0 and cleans up |
| Browser check | `playwright-cli` on the page `scripts/card_harness.py` writes into a scratch folder | U7 | screenshots of every AE10 state and AE8 in light and dark and at 320 px, loaded through the `data:` URL; browser session closed afterwards |
| In Home Assistant | the user follows `docs/installation.md` | after U9 | the human checks below hold |

---

## Definition of Done

- AE1–AE5 and AE7–AE11 pass where the units name them: in-process, in the Docker smoke run, or in the browser check.
- Every unit's scenarios pass under both runners and `node --test`, and every automated gate passes.
- Every slice-5 test passes, changed only by the new `regions` attribute.
- No test or smoke run contacts a real Home Assistant, mail server or GitHub; every token, password, name and address in the repository is invented, with `example.org`-style domains.
- No runtime dependency outside the standard library; the card loads nothing from the internet and has no build step.
- One commit per unit in Sequencing order, each with why, what and proof, staged by explicit path, with no AI named as author or co-author. The untracked `*.sh`, `umzug-*.md` and `.impeccable/` stay untouched; nothing is pushed.
- No dead code or leftovers from abandoned attempts in the diff; no browser session, server or watcher left running.
- The action log for the run is reported at the end, as ub-mode requires.
- Human steps, done by the user:
  - install 0.5.0, see rating 8 on the Info tab, and see the log say the card is installed (or the YAML line);
  - under Settings > Dashboards > Resources (advanced mode), see exactly one entry starting with `data:text/javascript`;
  - reload the browser, open a dashboard, "Add card", find "Databroker Shield" with preview, add it without YAML;
  - see each person with Regionen, zutreffende Broker and Entwürfe matching the panel, and the work mailbox;
  - switch the HA theme between light and dark and see the card follow;
  - open the same dashboard in the companion app and see the card;
  - press "Panel öffnen" and land in the app's panel, with and without "Show in sidebar";
  - add a person on the panel and see a new block without editing the card;
  - restart the app and see no second resource;
  - turn the option off, restart the app, and see the resource gone; turn it on again.

---

## Open Questions

None blocks implementation; the default is what the plan builds.

- Q9. Should households with YAML resources get the module some other way, for example as a downloadable file from the panel? Default: no; the user's Home Assistant runs storage mode, and the notification names the two ways out (R11).

---

## Appendix

### Sources

- Home Assistant 2026.12 source, read at tags Core 2026.12.0, Supervisor 2026.12.4, Frontend 20261125.6:
  - Supervisor WebSocket proxy at `/core/websocket`: commands run as the Supervisor user, who is an admin; only `supervisor/` and `hassio/` types are blocked; 10-second auth window; 30-second heartbeat (`supervisor/api/proxy.py`, `api/middleware/security.py`, `apps/model.py`).
  - Lovelace resources: `lovelace/info` reports `resource_mode`; create, update and delete exist only in storage mode and need admin; the list is empty in safe mode; `url` is validated only as `cv.string` (`components/lovelace/__init__.py`, `const.py` `RESOURCE_CREATE_FIELDS`, `resources.py`, `websocket.py`, `helpers/collection.py`).
  - The frontend loads a `module` resource by setting its URL as the `src` of a `<script type="module">` (`src/common/dom/load_resource.ts`).
  - The security rating counts neither `map` nor `homeassistant_api` (`apps/utils.py::rating_security`).
  - The `app` panel at `/app/<slug>` always opens an app's Ingress; the dedicated panel exists only with "Show in sidebar" (`components/hassio/addon_panel.py`, `frontend/src/panels/app/ha-panel-app.ts`); the container hostname is the slug with `-` for `_` (`apps/model.py::hostname`).
  - Custom card API: `window.customCards`, `getStubConfig`, `getConfigForm`, `getGridOptions`, `hass-action` navigation, the "Custom element doesn't exist" error after two seconds (`frontend/src/panels/lovelace/types.ts`, `create-element/create-element-base.ts`, `state/action-mixin.ts`); https://developers.home-assistant.io/docs/frontend/custom-ui/custom-card
  - No uninstall hook (`supervisor/apps/app.py::uninstall`).
- Spike, 2026-12-18: a local browser loaded a `data:text/javascript` module that defined a custom element and pushed to `window.customCards`; the user's Home Assistant sends no Content-Security-Policy header, runs dashboards in storage mode and had no resources.
- RFC 6455, sections 1.3 and 5.7, for the codec's worked examples.
- Prior art: safepay/ha-bom-radar-loop-addon PR #65 (an app registering its card resource over the proxy; not run against a live HA); AlexxIT/WebRTC `init_resource` (find the own resource, update in place).
- Repository: `core_api.py` (closed outcomes), `ha_publisher.py` (`_say`, `PublisherThread`, `_BLANK_NAME`), `ha_state.py`, `ha_store.read_snapshot`, `cli._serve`, `imap_wire.py` and `tests/imap_fake.py`, `scripts/smoke_fakes.py`, `tests/test_app_package.py` (`FORBIDDEN_KEYS` with `map`, the AppArmor test), `style.css`, `ui_pages._status_section`, `ui_text.py`, `docs/images/icon.svg`, `repository.yaml`.

### Risks

| Risk | Mitigation |
|---|---|
| A real frontend or companion app refuses the `data:` module | human check on desktop and companion app; KTD1's `www` fallback is documented |
| A future Home Assistant, or a reverse proxy in front of it, sends a Content-Security-Policy that forbids `data:` scripts | same fallback; DOCS names a proxy CSP as the cause of "Custom element doesn't exist"; revisit when release notes mention CSP |
| A long resource URL strains the WebSocket path or the resources page | 256 KiB cap tested from the shipped file (KTD1, KTD13); U3 proves a 200 KiB command through the client |
| YAML resource mode blocks registration | log line and notification name the two ways out (R11, Q9) |
| Safe mode lists no resources and a create would duplicate | check `get_config` first; reconcile deletes extra own resources at the next start (KTD4, KTD5) |
| A person name with HTML runs script in another user's browser | `textContent` only, enforced by the contract test (KTD7, KTD13) |
| Browsers keep an old card | the URL changes with the module; a reload loads the new one, and DOCS says so (KTD1) |
| A future Supervisor stops the TCP token or demotes apps from admin | recorded as a non-goal; affects the REST sensors too; revisit at 2027.6 |
| The hostname does not yield a slug | `hass.panels` fallback; the button disappears rather than breaking the card (KTD7) |
| The parked MQTT plan also claims 0.5.0 | it is parked; a later revival takes the next version |
