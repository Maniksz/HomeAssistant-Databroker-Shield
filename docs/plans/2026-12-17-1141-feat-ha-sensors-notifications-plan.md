---
title: Sensors, Notifications and Drafts in Home Assistant (Slice 5) - Plan
type: feat
date: 2026-12-17
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Sensors, Notifications and Drafts in Home Assistant (Slice 5) - Plan

## Goal Capsule

- **Objective:** Everyone in the household sees on a normal Home Assistant dashboard, for each protected person, how many brokers apply to that person's legal regions, and what the shared work mailbox has turned up. A phone notification arrives when a scan finds a broker that was not seen before. The owner of a person can create that person's request drafts with one button, and nothing is sent yet. This makes the concept's checkable state for Slice 5 true: a sensor shows "X Broker" per person, and a button creates a draft.
- **Means:** the app talks to HA Core through the Supervisor's REST proxy with the app's token (KTD2). A publisher thread in the `serve` process keeps state-only sensors in step with the database and re-creates them after a Core restart (KTD4, KTD5). The draft button lives on the person's page in the Ingress panel, not in an HA button entity (KTD1).
- **Authority:** the user's messages beat this plan. Inside the plan, Requirements (R) win on behaviour, Key Technical Decisions (KTD) win on mechanism, and units follow both. `docs/konzept.md` holds product intent for later slices and is updated by U8 where this plan's settled decisions override it.
- **Execution profile:** `ce-work`, strictly ub-mode: data shape first, failing test first, illegal states unrepresentable, parse at the boundary, pure core with a thin I/O shell, idempotent writes, one small commit per unit with why, what and proof, an action log at the end, the glossary kept current. Stage files by explicit path only. U6 and U7 are packaging; prove them with the packaging contract test and the Docker smoke run.
- **Stop conditions:** stop and ask when work would:
  - send any mail, open an SMTP connection, or put letter text into a draft;
  - add `hassio_api`, `auth_api`, a mapped port, host network, `ingress_stream`, a WebSocket client, or a custom integration;
  - put the app password or `SUPERVISOR_TOKEN` into a log line, the database, an HA state, attribute or notification, a test fixture or the repository;
  - put a mail address, region, broker name or HA user ID into an HA state, attribute or notification;
  - create drafts for a region outside the first build-out (EU and US);
  - put a real mailbox address, a real password or household data anywhere in the repository;
  - touch the untracked `*.sh`, `umzug-*.md` or `.impeccable/` in the repo root, or push.
- **Who finishes:** Claude implements U1–U8 via `ce-work` on branch `feat/slice-1-broker-sync`, including the Docker smoke run. The user rebuilds the app in Home Assistant, sets the notify entity and runs the human checks in Definition of Done. Nothing is pushed.

---

## Product Contract

### Summary

The app publishes one sensor per person and one for the work mailbox to Home Assistant and keeps them current after each cycle, after each change in the panel and after a Core restart. A scan that finds evidence for a new broker sends one notification per cycle to a phone chosen in the app options. On a person's page in the panel, the owner creates request drafts for every broker that applies to the person's EU and US regions and can discard them again. Drafts are stored, counted and shown; sending them is Slice 6.

### Problem Frame

Since Slice 4 the household manages persons in the panel, and the app scans the work mailbox every cycle. What the app finds is visible only as status lines in the Log tab, which only admins can open, and nobody learns of a new finding unless they look. The concept wants the opposite: the app stays quiet and only speaks up when there is new evidence, and progress appears as native HA entities on standard dashboard cards.

Two facts shape what a sensor can honestly say today. The only scanned mailbox is the shared work mailbox, which sends requests for everyone and belongs to no person, so its evidence cannot count for anyone. And a person's mail addresses stay unconfirmed until Slice 6 delivers codes, while evidence may reach a person only through a confirmed address. So no person has evidence of their own in this slice, and an evidence count per person would read 0 for everyone with no planned way to rise: no person's own mailbox is scanned, and the concept treats a broker's mail after the first request as an answer, not evidence. The person sensor therefore counts the brokers that apply to the person's legal regions ("zutreffende Broker"). That number is true and has content now, and its name does not claim proof. From Slice 6 the sensor also shows request progress.

The concept's next step after evidence is a request. Slice 6 sends requests, but it needs drafts to send, and the concept's checkable state for this slice asks for a button that creates one.

### Key Decisions

- **One sensor per person.** (session-settled: user-directed — chosen over app-level sensors only: the household wants to see each person's status.) Accepted consequence: every HA user sees the names and counts of every person, which overrides the concept line that sensors must not name or count another HA user's persons. Governs R1, R2, R5.
- **The work mailbox is a shared sending mailbox for everyone, not a person's bait address.** (session-settled: user-directed — chosen over the mailbox as one person's bait or assigned to one person: requests go out from it because nobody should send from their own address.) Its scan evidence belongs to no person and is shown on an app-level sensor. Governs R2, R3, R4, R13.
- **The app password lives only in the app options.** (session-settled: user-approved — chosen over encrypting it in the database: the key would sit on the same disk.) Governs R17.
- **The first build-out covers only EU and US legal regions.** (session-settled: user-directed — chosen over all regions at once: effort per law.) Other regions keep the hint "noch keine Anträge (Erstausbau EU/USA)". Governs R9, R11.
- **Stdlib-only Python 3.14 runtime, English code, German docs, a publishable app without household data or locale defaults, following the official HA app guidelines.** (session-settled: user-directed — chosen over third-party runtime dependencies or other languages: HA app constraints and publishability.) Governs R18, R19, R20.
- **A person's sensor counts the brokers that apply to the person's legal regions, not evidence.** (session-settled: user-directed 2026-12-17 — chosen over an evidence count that stays 0 until a per-person evidence source exists: honest and has content now.) From Slice 6 it gains request progress (angeschrieben, geantwortet, gelöscht); not built in this slice. Governs R1, R2.
- **One press drafts every broker that applies to the person, triggered by hand.** (session-settled: user-directed 2026-12-17 — chosen over drafting only brokers with evidence: it matches the concept's monthly sending mode and how Incogni and DeleteMe work; sending stays Slice 6 and needs the user's approval.) A press can create hundreds of drafts. The concept gets both modes: manual or periodic for every applicable broker, and triggered by new evidence. Governs R8, R9.
- **Persons stay unconfirmed until Slice 6 delivers codes; Slice 6 sends nothing for an unconfirmed address, an owner-less person, or a person whose HA user no longer exists.** (session-settled: user-approved in Slice 4.) Drafting does not depend on confirmation. Governs R2, R12.

### Requirements

**Sensors**

- R1. Every person in the database has exactly one sensor. Its display name carries the person's name. Its state is the number of brokers on the broker list that apply to the person's first-build-out regions ("zutreffende Broker"); without such a region it is 0. Its one attribute is the count of the person's open drafts.
- R2. Evidence reaches a person's notification scope only through a confirmed mail address of that person, current or former, and never through the work mailbox address. In this slice that scope therefore stays empty, and the documentation says that the person's number is brokers that apply, not proof that they hold data.
- R3. One app-level sensor shows the work mailbox. Its state is the number of brokers with evidence for the configured mailbox address. Its attributes give the time of the last cycle and the outcome of its sync and scan as fixed words. Its state is `unknown` while no mailbox is configured or no scan has finished yet.
- R4. No sensor, attribute or notification shows a mail address, the mailbox user or password, a region, a broker name or an HA user ID.
- R5. A sensor keeps its entity ID when the person is renamed, and no later person ever gets the entity ID of a deleted one.
- R6. A change in the panel shows in HA within seconds. A cycle's results show right after the cycle. A deleted person's sensor disappears within seconds of a panel delete, at the next cycle after a CLI delete, and at app start for a delete made while the app was stopped.
- R7. After a Home Assistant restart, every sensor is back within one minute of Core answering again.

**Drafts**

- R8. On a person's page the owner creates drafts with one button. Each draft is one request in status draft, round 1, triggered by hand, for one broker and the one law it will cite.
- R9. A press drafts every broker on the broker list (not platform accounts or business data) that applies to one of the person's regions inside the first build-out, once per law that applies. Regions outside the first build-out, and regions upstream no longer lists, give no drafts.
- R10. A second press creates only drafts that do not exist yet as open drafts, so repeated or double presses never duplicate one.
- R11. The person's page shows how many drafts exist and says that drafts are not sent yet. When a press could draft nothing, the page says why: no region, only regions outside the first build-out ("noch keine Anträge (Erstausbau EU/USA)"), or no broker list yet.
- R12. The owner can discard all of a person's drafts. Deleting a person deletes its drafts. Nothing in this slice sends a draft or any other mail.

**Notifications**

- R13. When a cycle stores evidence for a broker that was never notified for that scope (the work mailbox, or one person), the app sends one notification for the whole cycle to the notify entity set in the app options. It names each scope with its number of new brokers. A person scope shows the person's name, the work mailbox shows as "Arbeits-Postfach".
- R14. Evidence that existed before this version is never notified. A notification that was sent is never repeated, also across app restarts. A notification that failed is tried again after the next cycle or when HA answers again.
- R15. Without a notify entity in the options, no notification is sent and the sensors work as usual.

**Robustness and secrets**

- R16. Neither a stopped, restarting or unreachable Home Assistant, nor a refused token, nor any unexpected answer stops the `serve` loop, the panel or the publisher. The log gets one line when HA stops answering and one when it answers again, never one line per attempt.
- R17. The `SUPERVISOR_TOKEN` is read once at start and never appears in a log line, the database, an HA state, attribute or notification, a panel response, a test fixture or the repository. The app password never appears in anything sent to HA. Without a token, sensors and notifications are off and the log says so once.
- R18. The app keeps security rating 8, and its documentation states that `homeassistant_api` gives the app administrator access to Home Assistant.

**Documentation**

- R19. German documentation explains each sensor and what its number means today, the notify option, the draft button, how a dashboard button can open the panel, the admin access, and the human checks. Concept, glossary and README describe Slice 5 as built and record the settled decisions above.
- R20. Code and tests use only invented `example.org`-style data; no real mailbox address enters the repository.

### Acceptance Examples

- AE1. Covers R1, R2, R6, R8, R10, R11. **Given** user A adds "Erika Muster" with `erika@example.org` and region `eu` in the panel, **when** A presses the draft button twice, **then** HA shows Erika's sensor with a state equal to the number of brokers applying to `eu`, `drafts` 0 before the first press, equal to the state after it, and unchanged after the second.
- AE2. Covers R5, R6. **Given** Erika's sensor exists, **when** A deletes Erika in the panel, **then** the sensor is removed from HA within seconds. **Given** a sensor of a person deleted while the app was stopped is still in HA, **when** the app starts, **then** that sensor is removed.
- AE3. Covers R7, R16. **Given** the app runs with published sensors, **when** Core restarts and its proxy answers 502 for a while, **then** the log shows one "does not answer" line and one "answers again" line, and every sensor is back within one minute of Core answering.
- AE4. Covers R13, R14. **Given** a notify entity is set and a fresh database, **when** the first cycle stores evidence for two brokers in the work mailbox, **then** HA receives one notification saying "Arbeits-Postfach: 2 neue Broker". **When** the app restarts and the next cycle finds the same mail, **then** no notification is sent.
- AE5. Covers R14, R16. **Given** Core answers 502 during a cycle that finds a new broker, **when** Core answers again, **then** the pending notification is sent once.
- AE6. Covers R4, R17. **Given** an invented sentinel password and an invented sentinel token, **when** the app runs a cycle, publishes sensors, notifies and serves the panel, **then** the token appears only in the `Authorization` header of requests to Core, and neither sentinel appears in any request body to Core, log line, panel response or file under `/data` other than `options.json`.
- AE7. Covers R3, R18, R19. **Given** the rebuilt app in Home Assistant with the real work mailbox and a notify entity for the user's phone, **when** a cycle runs, **then** the work mailbox sensor and one sensor per person appear on a dashboard, a notification for new evidence reaches the phone, and the Info tab still shows rating 8. This example is checked by the user.

### Scope Boundaries

- No sending, no SMTP, no confirmation code, no letter text in a draft, and no approval step (Slice 6).
- No drafts triggered by new evidence and no periodic run; this slice builds only the manual press. The evidence trigger needs Slice 6's rule that a broker's mail after the first request is an answer, not evidence.
- No per-user notification routing: one notify entity for the household.
- No broker list per person in HA, and no evidence list in the panel; the CLI keeps `person brokers` and `evidence list`.
- No CLI command for drafts; drafts are created and discarded in the panel only.
- Considered and not built:
  - A native HA button entity. REST cannot create `button` or `input_button`; creating a helper needs the WebSocket API, which the stdlib has no client for, and any HA user could press it for anyone's person (KTD1). Revisit if a later slice ships a custom integration.
  - Reading button presses from `/api/stream`. It needs an admin-made helper per person and a long-lived stream for one rare action. Revisit together with the native button.
  - The legacy `notify.mobile_app_<device>` service. It reports success even when the push was dropped, and its name depends on the phone's registration (KTD6). Revisit if tap targets or tags become necessary.
  - Broker names in notifications. They pass a push relay and show on a lock screen; the app's log and the panel can show them later.
  - A retry loop for a failed notification between cycles. A failed send stays pending and is tried after the next cycle or on recovery (R14); retrying every tick could hit the 500-per-day push limit. Revisit if notifications are seen to arrive a cycle late.
  - Updating HA when the CLI changes a person between cycles. The CLI runs in another process and cannot wake the publisher; CLI edits are an admin cleanup path, and the next cycle or an app restart applies them (R6). Revisit if admins edit persons with the CLI regularly.
  - Reading the database on every 30-second check. The check is an HTTP request only, so the database stays closed while the app idles, as Slices 3 and 4 promise (KTD5).
  - The Unix socket transport the Supervisor is preparing. Core does not bind it yet; the transport stays behind one module so the switch is local (KTD2).

#### Deferred to Follow-Up Work

- Slice 6: letter text, approval, sending and the 500-per-day Gmail limit; status transitions after draft; re-checking a draft's region and law at approval.
- Slice 6: request progress per person (angeschrieben, geantwortet, gelöscht) on the person sensor, as attributes or states.
- Slice 6: a broker's reply arriving in the work mailbox after a request is an answer, so it must neither raise the work mailbox sensor nor trigger a notification as new evidence.
- Slice 6: drafts triggered by new evidence for a person.
- Per-user notification routing through the HA person's mobile app, once per-person evidence exists.
- A switch to the Supervisor's per-app Core socket when Core binds it (supervisor#7391).

---

## Planning Contract

### Key Technical Decisions

- KTD1. **The draft button is a form on the person's page in the Ingress panel, not an HA button entity.** The REST API cannot create a `button` or `input_button`. A helper needs the WebSocket API, which means a hand-written RFC 6455 client, or an admin who creates one helper per person in the UI. An `input_button` is also pressable by every HA user for any person, while the panel already knows the HA user from `X-Remote-User-Id`, checks CSRF, and scopes every write to the owner in SQL. The trade-off is that there is no one-tap press on a dashboard card; a dashboard button card can open the panel with a `navigate` action, and the owner presses the button there. A custom integration is not unavoidable, so it stays out. Implements R8, R10, R12.
- KTD2. **One stdlib transport module talks to `http://supervisor/core/api` with `Authorization: Bearer <SUPERVISOR_TOKEN>`.** `core_api.py` uses `http.client` with a 10-second timeout for state calls and 30 seconds for the notify call, which may wait on a phone push (review RR2), a response size cap of 16 MiB, and the base address injected so tests and the smoke run can point it elsewhere. Every call returns one outcome from a closed set: done, not found, unavailable (connection error, 502 or 503), refused (401 or 403), rejected (any other 4xx, with its status), failed (5xx), or unexpected (class name only). No outcome and no error carries the token or a response body. The token is read once from the environment in `cli._serve` into the existing `settings.Secret`. Conflict call-out: the Supervisor plans to deprecate this proxy and `homeassistant_api: true` in favour of a per-app Core socket and user (supervisor#7391); nothing changes yet, the target version is open, and the app will still need the admin role because posting states and calling services through it are admin-only. Keeping the transport in one module makes that switch local. Implements R16, R17.
- KTD3. **Entity IDs come from a random key per person, never from the row ID or the name.** Migration 6 adds `person.ha_key`, 12 lowercase hex characters, unique, filled for existing persons inside the migration and set on every insert. The migration adds the column with `ALTER TABLE` and a CHECK on its shape, fills it with `UPDATE`, and creates the unique index; it never rebuilds `person`, because dropping that table inside the migration's transaction with foreign keys on would cascade-delete every identity, region and draft. Person sensors are `sensor.databroker_shield_person_<ha_key>`; the work mailbox sensor is `sensor.databroker_shield_work_mailbox`. `person.id` is an `INTEGER PRIMARY KEY` without `AUTOINCREMENT`, so SQLite can hand a deleted person's ID to the next person, who would then inherit the old sensor's recorder history; the random key rules that out and keeps the entity ID stable across renames (R5). Display names are German: `<name>: zutreffende Broker` and `Arbeits-Postfach: Broker mit Nachweis`. The name is stripped of control characters and cut to 120 characters, because CLI names have no length limit. Each sensor carries `unit_of_measurement: Broker` and an `mdi:` icon. Only the work mailbox sensor carries `state_class: measurement`; a person sensor gets none, because long-term statistics of a deleted person's sensor would stay behind as an orphan. Implements R1, R3, R4, R5.
- KTD4. **The sensors HA should have are a pure function of a snapshot, and the publisher only sends the difference.** `ha_state.py` turns a snapshot (persons with name, key, applicable count and draft count, plus the work mailbox count and the last cycle's outcome) into the desired set of entity states. It compares the desired set with the set last sent and yields posts for new or changed states and deletes for removed entities. A full re-push sends every desired state again. At app start the publisher reads `GET /api/states` once and deletes every `sensor.databroker_shield_person_*` that is not desired, so a person deleted while the app was stopped leaves nothing behind (R6). Implements R1, R3, R6, R7.
- KTD5. **A daemon publisher thread in the `serve` process owns everything HA-facing.** `cli._serve` starts it after the panel and before the first cycle, only when a token is present. It waits on a `threading.Event` for at most 30 seconds. The panel sets the event after each successful write; the cycle sets it at its end with that cycle's report. On every wake it does this:
  1. If marked dirty, it opens the database, reads the snapshot and the pending notices, and closes the database again. The dirty mark is cleared only after a successful read, so a locked database is read again on the next tick.
  2. It sends the difference (KTD4). A 201 answer to a post for an entity it had already sent means Core lost its states, so it does a full re-push; the 201s inside a full re-push do not count.
  3. On a plain tick it only asks for the work mailbox sensor (`GET /api/states/sensor.databroker_shield_work_mailbox`). A 404 means Core restarted and lost the states, so it does a full re-push.
  4. After a cycle, and on the change from unavailable to available, it sends pending notifications (KTD6). Before the notify call it reads `GET /api/states/<notify_entity>`; a 404 or the state `unavailable` leaves the notices pending, makes no notify call and writes the KTD10 line for a missing entity, because `notify.send_message` is assumed to answer 200 for an entity that does not exist (see Assumptions).

  The database stays closed between dirty wakes, so the "no `-wal` file while idle" guarantee of Slices 3 and 4 holds. Each pass runs inside one catch-all that logs only the error class, so the thread never dies. Log lines are written only when the HA state changes (KTD10). Implements R6, R7, R14, R16.
- KTD6. **Notifications go through `notify.send_message` with the entity from the option `notify_entity`, one digest per cycle.** The option is parsed at the boundary: empty, or `notify.` followed by an object ID of lowercase letters, digits and `_`. `notify.send_message` takes the target as `entity_id` and reports a failed push as HTTP 500, so a failure stays visible. The legacy `notify.mobile_app_<device>` service returns 200 even when the push was dropped and takes its name from the phone's registration. The message has a fixed German title, "Databroker Shield", and one line per scope: `<Scope>: 1 neuer Broker` or `<Scope>: <n> neue Broker`. A person scope shows the person's name, cleaned exactly like the sensor display name (KTD3), so a line break in a name cannot add a line; the work mailbox is "Arbeits-Postfach". No broker names. One call per cycle at most, so the 500-pushes-per-day limit of the companion app is out of reach. Implements R13, R15.
- KTD7. **A notice ledger in the database makes notifications idempotent.** Migration 6 adds `notified_broker`: an optional `person_id` (foreign key, cascading delete; empty for the work mailbox scope), a `broker_key` and the time it was notified. One row exists per scope and broker, enforced by a unique index over the person ID (empty counted as 0) and the broker key. The migration inserts every broker key already in `evidence` as notified for the work mailbox scope, so an upgrade does not announce old findings (R14). Pending notices are, per scope, the brokers with evidence in that scope minus the ledger. The ledger rows are written only after the notify entity was found (KTD5 step 4) and Core answered the notify call with success. When `notify_entity` is not set, the ledger stays untouched, and the first notification after setting it covers everything found since the upgrade, as one digest. Implements R13, R14.
- KTD8. **Migration 5 adds a `request` table that can hold only what this slice creates.** Columns: ID, `person_id` (foreign key, cascading delete), `broker_key` (no foreign key, as in `evidence`), `law` (the law key the request will cite), `basis` (`statutory` or `voluntary`), `regions` (JSON list of the region codes the law covers for this broker), `round`, `previous_id`, `trigger`, `status`, `created_at`. CHECKs allow `trigger = 'manual'` and `status = 'draft'` only, and `round = 1` exactly when `previous_id` is empty. Slice 6 rebuilds the table to widen the lists, as migration 2 did for `upstream_record`. A partial unique index on (`person_id`, `broker_key`, `law`) where `status = 'draft'` makes a second press a no-op (`INSERT ... ON CONFLICT DO NOTHING`, which skips only the uniqueness conflict; `INSERT OR IGNORE` would also skip a row that breaks a CHECK). The Python side mirrors this with `RequestStatus`, `Trigger` and a frozen `Draft` value that cannot be built for a region outside the first build-out. A draft holds no letter text. Implements R8, R9, R10, R12.
- KTD9. **What a press drafts is a pure function in `requests.py` over `applicability.applicable_entries`.** Its input is the person's listed regions inside the first build-out (from `PersonRegion.first_buildout`) and the stored upstream records. Every entry on the `brokers` list yields one draft per basis whose kind is statutory or voluntary. Platforms and business data yield none, because a request to them is an account or company matter, not a broker request. With no such region, or before the first sync, the result is a reason, not an empty list, so the page can say why (R11). The owner-scoped write in `requests.py` carries the owner inside its SQL, like `people`'s owned functions, and runs in one `BEGIN IMMEDIATE` transaction. Implements R8, R9, R10, R11.
- KTD10. **The publisher's log lines are fixed and written only on a change.** The lines are:
  - `ha: no SUPERVISOR_TOKEN; sensors and notifications are off`, once at start;
  - `ha: Home Assistant does not answer (<outcome>); sensors follow when it does`;
  - `ha: Home Assistant answers again`;
  - `ha: token refused (HTTP <status>)`;
  - `ha: could not update a sensor (<outcome>)`, `ha: could not remove a sensor (<outcome>)` and `ha: could not list the sensors (<outcome>)`, each once while calls of its kind fail. Only an unavailable or refused outcome stops a pass; any other failure belongs to one entity, and a person sensor Core will not delete is posted as `unavailable` without a name (review RR1);
  - `ha: notification failed (<outcome>); it is tried again after the next cycle`;
  - `ha: notify entity not found or unavailable; notifications wait`, once per change;
  - `ha: unexpected <Class>`.

  `<outcome>` is the closed outcome from KTD2 with a status code at most. No line names a person, a broker or the mailbox. The publisher also never sends anything to HA that does not come from the snapshot (KTD4) or the digest (KTD6). Implements R4, R16, R17.
- KTD11. **`config.yaml` gains `homeassistant_api: true` and the `notify_entity: str?` option, and the version becomes 0.3.0.** The security rating does not count `homeassistant_api`, so it stays 5 + 1 (own AppArmor) + 2 (Ingress) = 8. The AppArmor child profile needs no new rule: `network inet stream` covers TCP to `supervisor`, which the Supervisor puts into the container's `/etc/hosts`. The packaging contract test moves `homeassistant_api` from forbidden to required, and keeps the other forbidden keys. The slug stays `databroker_shield`, well under the Supervisor's 60-character limit for apps with `homeassistant_api`; a too-long slug would stop the app at its first start in HA, which the human check covers. A structural test asserts that no module under `src/` imports `smtplib` or opens port 25, 465 or 587. Implements R12, R18.
- KTD12. **The Docker smoke run proves the HA side against a fake Core.** `smoke_fakes.py` gains an HTTP fake that answers as host `supervisor` on port 80 under `/core/api`. It checks the bearer token, keeps states in memory, answers a state post with 201 for a new entity and 200 for an existing one, records every request, and has a control port that is not under `/core/api` for three actions: clear all states (a Core restart), answer 502 for a while (Core down), and dump the recorded requests. The app container gets the sentinel token through `-e SUPERVISOR_TOKEN`, and the fakes container gets the network alias `supervisor`. `smoke_ingress.py` drives the panel steps; a new step script reads the recorded requests and checks AE1–AE6. Implements R1–R17 in the built image.
- KTD13. **The work mailbox sensor's outcome words are a closed set, owned by `ha_state.py`.** `sync` is `ok` or `failed`; `scan` is `done`, `skipped`, `waiting` or `failed`; `last_cycle` is the cycle's start in UTC. A failure's text never reaches an attribute. Implements R3, R4.

### High-Level Technical Design

Runtime inside Home Assistant after this slice:

```mermaid
flowchart TB
  USER[HA user in browser] -->|panel, X-Remote-User-Id| PANEL[ingress.py server thread]
  PANEL -->|owned writes, drafts| DB[(/data/databroker-shield.sqlite3)]
  PANEL -->|wake after write| PUB[ha_publisher thread]
  LOOP[serve loop, main thread] -->|cycle: sync, scan| DB
  LOOP -->|wake with cycle report| PUB
  PUB -->|snapshot and notices, only when dirty| DB
  PUB -->|core_api.py, Bearer token| PROXY[Supervisor proxy http://supervisor/core/api]
  PROXY --> CORE[HA Core: state machine, notify.send_message]
  CORE --> DASH[Dashboard cards: one sensor per person, work mailbox sensor]
  CORE --> PHONE[Companion app on the phone]
```

The publisher's view of Home Assistant:

```mermaid
stateDiagram-v2
  [*] --> Unknown: app start
  Unknown --> Available: first call done, stale person sensors deleted
  Unknown --> Unavailable: 502, 503 or no connection
  Unknown --> Refused: 401 or 403
  Available --> Available: tick, sensor found, or dirty diff sent
  Available --> Republish: tick finds work mailbox sensor missing (404), or a post answers 201
  Republish --> Available: every desired state sent
  Available --> Unavailable: 502, 503 or no connection
  Unavailable --> Republish: answers again, then pending notices sent
  Refused --> Unknown: next tick tries again
```

Data added by migrations 5 and 6:

```mermaid
erDiagram
  person ||--o{ request : "drafts (cascade)"
  person ||--o{ notified_broker : "person scope (cascade)"
  person {
    int id
    text display_name
    text owner_user_id
    text ha_key "new, unique, random"
  }
  request {
    int id
    int person_id
    text broker_key
    text law
    text basis "statutory or voluntary"
    text regions "JSON"
    int round "1"
    int previous_id "empty"
    text trigger "manual"
    text status "draft"
    text created_at
  }
  notified_broker {
    int person_id "empty for work mailbox"
    text broker_key
    text notified_at
  }
```

### Output Structure

```text
databroker_shield/
  config.yaml                                  (modified)
  CHANGELOG.md, DOCS.md, pyproject.toml        (modified)
  translations/de.yaml, translations/en.yaml   (modified)
  scripts/docker_smoke.sh                      (modified)
  scripts/smoke_fakes.py                       (modified: fake Core)
  scripts/smoke_ingress.py                     (modified: draft steps)
  scripts/smoke_core.py                        (new: checks on recorded Core requests)
  src/databroker_shield/store.py               (modified: migrations 5 and 6)
  src/databroker_shield/requests.py            (new)
  src/databroker_shield/ha_state.py            (new, pure)
  src/databroker_shield/ha_store.py            (new)
  src/databroker_shield/core_api.py            (new)
  src/databroker_shield/ha_publisher.py        (new)
  src/databroker_shield/people.py, settings.py, service.py, cli.py,
    ingress.py, ui_forms.py, ui_pages.py, ui_text.py  (modified)
  tests/test_requests.py, test_ha_state.py, test_ha_store.py,
    test_core_api.py, test_ha_publisher.py     (new)
  tests/test_store.py, test_people.py, test_settings.py, test_service.py,
    test_cli.py, test_ingress.py, test_ui_forms.py, test_ui_pages.py,
    test_app_package.py                        (modified)
docs/konzept.md, docs/glossar.md, docs/installation.md, README.md (modified)
```

### System-Wide Impact

- **Privilege:** the app now holds an HA administrator credential. The panel, which non-admins reach, never calls Core and never sees the token; only the publisher thread uses it, and only for the calls in KTD4 and KTD6.
- **Visibility:** names and counts of all persons become visible to every HA user through sensors, by the settled decision. The panel keeps its per-owner isolation for everything else.
- **Data model:** two migrations; `person` gains `ha_key`. Slice 6 inherits a `request` table restricted to drafts and must rebuild it to widen status and trigger.
- **Process:** `serve` gains a third thread. Start-time errors still stop the app; nothing the publisher meets does.

### Assumptions

- The concept's wording "X Broker haben dich" becomes "<Name>: zutreffende Broker" (R1): brokers that apply are not brokers proven to hold the data, and the name must not claim proof.
- A draft is one row per broker and law with no text (KTD8). A press covers every applicable broker, following the concept's premise that the request is the scan, not only brokers with evidence, which no person has yet.
- Platform accounts and business-data entries get no drafts (KTD9).
- Drafts may be created for a person with only unconfirmed addresses; Slice 6 decides what may be sent.
- One notify entity serves the household; the notification names the person in a person scope, which the settled visibility decision covers.
- Existing evidence is marked as notified by the migration (KTD7), so an upgrade is silent.
- Owner-less persons (CLI) get a sensor too, because every HA user sees all person sensors anyway.
- States written with `POST /api/states` disappear when Core restarts, and the Supervisor proxy answers 502 until Core is running. Both come from reading the Core and Supervisor sources, not from documentation; AE3 in the smoke run checks the app's side and the human check confirms it in HA.
- `notify.send_message` with a mobile app notify entity reaches the phone in the HA version the app requires (2026.12.0). Checked by the user (AE7).
- The 30-second tick is short enough for R7 and cheap: one small GET.
- In this slice every notification concerns the work mailbox and is informational; person lines can appear only once persons have an evidence source. The person scope of the ledger and the digest stays in this slice anyway: it is the same pure code path as the work mailbox scope, R13 names it, and the cascade on person delete must exist before any person evidence does.
- `notify.send_message` answers 200 when its entity does not exist, because Core's entity service call only logs a missing entity. Not confirmed from Core's source; the pre-check in KTD5 step 4 is harmless if Core raises instead, and the human checks include a wrong `notify_entity`.
- A push the companion app delivers over local push on home Wi-Fi reports no delivery error to Core, so a push dropped there counts as sent. Accepted: the sensor still shows the count.
- AppArmor allows the connection to `supervisor` with the existing `network inet stream` rule. Checked by the user; the install guide keeps the complain-mode steps.

### Sequencing

U1 first. U2 needs U1. U3 needs U1. U4 needs nothing new. U5 needs U2, U3 and U4. U6 needs U5. U7 needs U6. U8 comes last and documents what U1–U7 built.

---

## Implementation Units

### U1. Draft requests in the data model

- **Goal:** store drafts as typed rows that cannot hold anything but a manual first-round draft for a first-build-out law, and compute what a press drafts as a pure function (KTD8, KTD9).
- **Requirements:** R8, R9, R10, R11, R12; KTD8, KTD9.
- **Dependencies:** none.
- **Files:** modify `databroker_shield/src/databroker_shield/store.py`; create `databroker_shield/src/databroker_shield/requests.py` and `databroker_shield/tests/test_requests.py`; modify `databroker_shield/tests/test_store.py`.
- **Approach:**
  1. Add migration 5 to `store._MIGRATIONS` per KTD8.
  2. In `requests.py`, the value types `RequestStatus`, `Trigger`, `Draft` and a reason type for "nothing to draft".
  3. A pure `drafts_for` from the person's regions and the stored records to drafts or a reason (KTD9).
  4. Owner-scoped writes: create the person's drafts, discard them, and count them, each with the owner inside its SQL and `NotFound` for a foreign or missing person.
- **Execution note:** test-first; write the illegal-row scenarios against the raw table before the Python types.
- **Patterns to follow:** `people.add_owned_identity` and `_require_owned_person` for owner scope; `store._MIGRATIONS` as history; `applicability.applicable_entries` for the broker set.
- **Test scenarios:**
  - A database at schema 4 with persons migrates to 5, and `request` is empty.
  - Inserting a row with status other than `draft`, trigger other than `manual`, round 2 without `previous_id`, or round 1 with one fails on the CHECKs.
  - A person in `eu` against the fixture upstream gets one draft per broker on the `brokers` list with `basis` statutory and the GDPR key, and none for platforms or business data.
  - A person in `eu` and `california` gets two drafts for a broker without `only`, one per law, each listing its region.
  - A broker whose `only` names a non-build-out place only gets no draft for a person in `eu`.
  - A person in `us_other` only gets voluntary drafts.
  - A person with only `uk` gets the reason "outside first build-out"; with no region, "no region"; before the first sync, "no broker list".
  - A region upstream no longer lists gives no draft.
  - Pressing twice creates the drafts once; the second press returns 0 new drafts.
  - Two connections pressing at once create each draft once.
  - Owner B creating, discarding or counting A's person's drafts raises `NotFound` with the same text as a missing ID, and A's drafts are unchanged.
  - Discarding removes all of the person's drafts; deleting the person removes them by cascade.
- **Verification:** both runners green; mutation testing on `requests.py` leaves no unjustified survivors.

### U2. Draft button on the person's page

- **Goal:** the owner creates and discards a person's drafts in the panel and sees their count (KTD1).
- **Requirements:** R8, R10, R11, R12; KTD1.
- **Dependencies:** U1.
- **Files:** modify `databroker_shield/src/databroker_shield/ui_forms.py`, `databroker_shield/src/databroker_shield/ui_pages.py`, `databroker_shield/src/databroker_shield/ui_text.py` and `databroker_shield/src/databroker_shield/ingress.py`; modify `databroker_shield/tests/test_ui_forms.py`, `databroker_shield/tests/test_ui_pages.py` and `databroker_shield/tests/test_ingress.py`.
- **Approach:**
  1. Two commands, create drafts and discard drafts, each with the person ID and its own CSRF form name.
  2. The person view gains a drafts section: count, the hint that drafts are not sent yet, the create button, and the discard button when drafts exist. When U1 returns a reason, the section shows it instead of the create button.
  3. New notice codes `drafted` and `discarded`; "nothing new" reuses `unchanged`.
  4. `Panel` gains an `on_change` callback, called after every successful write; `cli` wires it to the publisher in U5, tests pass a recorder.
- **Patterns to follow:** existing commands and `_execute`; fixed notice codes in the query; `ui_text` for every German text.
- **Test scenarios:**
  - Covers AE1. The owner posts "create drafts" and gets `303` to the person page with `done=drafted`; the page shows the count; a second post answers `done=unchanged` and the count stays.
  - The discard post removes the drafts and the page shows 0 and no discard button.
  - A person with only `uk` shows "noch keine Anträge (Erstausbau EU/USA)" and no create button; with no region, a hint to add one; before the first sync, the existing "after the first sync" text.
  - User B posting either command for A's person gets the not-found page, identical to a missing ID.
  - A post without a token or with another form's token gets the fixed `403` page.
  - The drafts section and the hint render escaped and hold only relative URLs.
  - `on_change` is called once after each successful write of any kind and never after a refused, forbidden or failed one.
- **Verification:** both runners green; duplication gate stays at 10.00.

### U3. HA state model and notice ledger

- **Goal:** a pure description of the sensors and the notification digest, and the database reads and writes that feed it (KTD3, KTD4, KTD6, KTD7).
- **Requirements:** R1, R2, R3, R4, R5, R13, R14; KTD3, KTD4, KTD6, KTD7, KTD13.
- **Dependencies:** U1.
- **Files:** modify `databroker_shield/src/databroker_shield/store.py` and `databroker_shield/src/databroker_shield/people.py`; create `databroker_shield/src/databroker_shield/ha_state.py`, `databroker_shield/src/databroker_shield/ha_store.py`, `databroker_shield/tests/test_ha_state.py` and `databroker_shield/tests/test_ha_store.py`; modify `databroker_shield/tests/test_store.py` and `databroker_shield/tests/test_people.py`.
- **Approach:**
  1. Migration 6 per KTD3 and KTD7: `person.ha_key` with a unique index and values for existing rows, `notified_broker` with its unique index, and the baseline insert.
  2. Every person insert in `people.py` sets a fresh `ha_key` from `secrets`.
  3. `ha_state.py`: snapshot types, entity IDs and display names (KTD3), the desired set (R1, R3), the diff (KTD4), and the digest text (KTD6). No I/O.
  4. `ha_store.py`: read the snapshot for a given work mailbox address, read pending notices per scope, and record a sent digest's scopes and brokers in one transaction.
- **Execution note:** test-first; write the R2 and R4 scenarios first.
- **Patterns to follow:** `evidence.list_evidence` and `grade` for reading evidence against the current broker list; `report.py` as the single owner of wording; `applicability.applicable_entries` for the person's state.
- **Test scenarios:**
  - A database at schema 5 with three persons and evidence for two brokers migrates to 6: each person has a distinct 12-hex `ha_key`, both brokers are in the ledger for the work mailbox scope, and every identity, region and draft is still there.
  - A new person gets a key; renaming is not possible, and deleting and re-adding a person with the same name gives a different key.
  - Evidence for the work mailbox address enters no person's notification scope, even when a person holds that address as a confirmed identity.
  - Evidence for `erika@example.org` enters Erika's notification scope only once that identity has `verified_at`; unconfirmed, it does not count.
  - A former confirmed address still counts.
  - The work mailbox state is the number of distinct brokers with evidence for the configured address, `unknown` without a mailbox or before the first scan.
  - A person with region `eu` has a state equal to the number of broker-list entries that apply to `eu`; a person with no region or only regions outside the first build-out has state 0; platform accounts and business data are not counted.
  - The desired state set holds no mail address, region, broker key or name, or HA user ID, for a fixture where all of them exist.
  - A display name with a control character and 200 characters becomes a clean 120-character name.
  - The diff of identical sets is empty; a changed draft count yields one post; a removed person yields one delete; a full re-push yields every state.
  - Pending notices: two new brokers in the work mailbox give one scope with count 2; a broker already in the ledger is not pending; a widened evidence row adds nothing.
  - The digest for the work mailbox with 2 and Erika with 1 is one title and the two lines `Arbeits-Postfach: 2 neue Broker` and `Erika Muster: 1 neuer Broker`, with no broker name.
  - A person named with a line break followed by `Arbeits-Postfach: 9 neue Broker` yields a digest with exactly one line per scope.
  - A person sensor has no `state_class`; the work mailbox sensor has `state_class: measurement`.
  - Recording a digest makes its brokers non-pending; recording twice changes nothing; deleting Erika removes her ledger rows.
- **Verification:** both runners green; mutation testing on `ha_state.py` leaves no unjustified survivors.

### U4. Core API transport and options

- **Goal:** a small stdlib client for the Core REST calls the app needs, and the boundary parse of the token and the notify entity (KTD2, KTD6).
- **Requirements:** R15, R16, R17; KTD2, KTD6.
- **Dependencies:** none.
- **Files:** create `databroker_shield/src/databroker_shield/core_api.py` and `databroker_shield/tests/test_core_api.py`; modify `databroker_shield/src/databroker_shield/settings.py` and `databroker_shield/tests/test_settings.py`.
- **Approach:**
  1. Calls: post a state, get a state, list states, delete a state, call `notify.send_message`. Each returns the closed outcome of KTD2.
  2. The token is a `Secret`, revealed only to build the header.
  3. `AppOptions` gains an optional notify entity, parsed per KTD6 with a message that names the key but never the value.
- **Execution note:** test through a real `http.server` on loopback that records requests; write the sentinel-token scenarios first.
- **Patterns to follow:** `settings.Secret` and `_Reader`; `service._guarded` for expected and unexpected errors; `fetch.py` for size-capped HTTP reads.
- **Test scenarios:**
  - Posting a state sends JSON with `state` and `attributes` and the bearer header; 200 and 201 are both done.
  - A GET that answers 404 is not found; 502, 503 and a refused connection are unavailable; 401 and 403 are refused; 400 is rejected with its status; 500 is failed.
  - A server that never answers yields unavailable after the timeout.
  - A body over the size cap is refused without reading it all.
  - A handler raising `RuntimeError` with the sentinel token in its text yields `unexpected RuntimeError`; the sentinel is in no outcome, `repr` or exception chain.
  - The recorded requests hold the sentinel only in the `Authorization` header.
  - `notify_entity` accepts `notify.pixel_7` and empty; refuses `notify.`, `light.kitchen`, `notify.Pixel`, and a value with a space, each naming `notify_entity`.
- **Verification:** both runners green; `core_api.py` joins `do_not_mutate` as an I/O shell, its logic covered by these tests.

### U5. Publisher thread and its start in `serve`

- **Goal:** keep HA in step with the database and send notifications without ever stopping the loop or the panel (KTD4, KTD5, KTD10).
- **Requirements:** R6, R7, R13, R14, R16, R17; KTD4, KTD5, KTD10.
- **Dependencies:** U2, U3, U4.
- **Files:** create `databroker_shield/src/databroker_shield/ha_publisher.py` and `databroker_shield/tests/test_ha_publisher.py`; modify `databroker_shield/src/databroker_shield/service.py`, `databroker_shield/src/databroker_shield/cli.py`, `databroker_shield/tests/test_service.py` and `databroker_shield/tests/test_cli.py`.
- **Approach:**
  1. A publisher object with the transport, database opener, work mailbox address, notify entity, clock and error stream injected, and one method per wake, so tests drive passes without a thread.
  2. A thin thread wrapper with the event and the 30-second wait.
  3. `service.serve` takes an optional callback for each cycle report.
  4. `cli._serve` reads `SUPERVISOR_TOKEN` from the environment once and starts the publisher after the panel, with `on_change` and the cycle callback wired to it. Without a token it logs the KTD10 line and starts nothing.
- **Execution note:** test the pass logic against a fake transport first, then one end-to-end test through `cli.main` with a loopback fake Core.
- **Patterns to follow:** `ingress.start` and `stop` for the thread; `mailbox_check` for injected clock and state; `test_cli.assert_nothing_leaks` for sentinels.
- **Test scenarios:**
  - The first pass lists states, deletes a stale `sensor.databroker_shield_person_*`, keeps `sensor.other_thing`, and posts every desired state.
  - A dirty pass after a draft press posts only the changed person sensor.
  - A tick posts nothing and reads one sensor; a 404 on it re-posts every state.
  - Covers AE3. Three ticks answering 502 write one "does not answer" line; the next good answer writes one "answers again" line and re-posts every state.
  - A 401 writes the token-refused line once over several ticks.
  - Covers AE4. After a cycle that stored new evidence for two brokers, one notify call is made with the digest and the ledger records both; the next cycle with the same mail makes no call.
  - Covers AE5. A notify call answering 500, or made while Core answers 502, leaves the notices pending, writes one failure line, and the next cycle or recovery sends them once.
  - Without a notify entity no notify call is made and the ledger stays empty.
  - With a notify entity the fake Core does not hold, no notify call is made, no ledger row is written, the missing-entity line is logged once, and the notices are sent once the entity appears.
  - Core clearing its states just before a dirty pass: the post of the work mailbox sensor answers 201, and the publisher re-posts every state.
  - A transport raising an unexpected error in a pass writes `ha: unexpected <Class>` and the next pass runs.
  - A dirty pass that meets a locked database writes nothing to HA, stays dirty, and the next tick reads the snapshot and sends it.
  - The database file has no `-wal` after a pass, and a plain tick does not open the database.
  - `serve` with a token publishes after the first cycle, and a panel write wakes the publisher within a second.
  - `serve` without a token logs the off line once, runs cycles and serves the panel.
  - Covers AE6. With a sentinel token and sentinel password: stdout, stderr, panel responses and database files hold neither; request bodies to the fake Core hold neither.
- **Verification:** both runners green; branch coverage at the Verification Contract bar; `ha_publisher.py`'s thread wrapper joins `do_not_mutate`, the pass logic stays in mutation scope.

### U6. App configuration for the Core API

- **Goal:** grant `homeassistant_api`, declare `notify_entity`, and pin both and the no-sending rule in the contract test (KTD11).
- **Requirements:** R12, R15, R18; KTD11.
- **Dependencies:** U5.
- **Files:** modify `databroker_shield/config.yaml`, `databroker_shield/translations/de.yaml`, `databroker_shield/translations/en.yaml`, `databroker_shield/pyproject.toml`, `databroker_shield/CHANGELOG.md` and `databroker_shield/tests/test_app_package.py`.
- **Approach:** add `homeassistant_api: true` and `notify_entity: str?` to the schema, both translations, the description line, and version 0.3.0 in both files. The contract test moves `homeassistant_api` to required, keeps every other forbidden key, and scans `src/` for `smtplib` and the mail submission ports. The `CMD` and the AppArmor profile stay unchanged.
- **Execution note:** packaging; write the contract test change first.
- **Test scenarios:**
  - The config holds `homeassistant_api: true` and the schema key `notify_entity: str?`.
  - None of `hassio_api`, `auth_api`, `ports`, `host_network`, `ingress_stream` and the other forbidden keys appears.
  - Both translation files describe `notify_entity`.
  - No source module imports `smtplib`.
  - The config version equals the `pyproject.toml` version, 0.3.0.
- **Verification:** both runners green with the contract test.

### U7. Fake Core in the Docker smoke run

- **Goal:** prove sensors, drafts, notifications, recovery and secret hygiene in the built image without a real Home Assistant (KTD12).
- **Requirements:** R1–R17; AE1–AE6; KTD12.
- **Dependencies:** U6.
- **Files:** modify `databroker_shield/scripts/smoke_fakes.py`, `databroker_shield/scripts/smoke_ingress.py` and `databroker_shield/scripts/docker_smoke.sh`; create `databroker_shield/scripts/smoke_core.py`.
- **Approach:**
  1. The fake Core per KTD12 in the fakes container, with the network alias `supervisor`.
  2. Start the app with the sentinel token and a `notify_entity` such as `notify.smoke_phone`.
  3. Panel steps through `smoke_ingress.py`: user A adds a person with `eu`, presses the draft button twice, discards, presses again, and deletes a second person.
  4. `smoke_core.py` reads the fake's recorded requests and states over the control port and checks each scenario.
  5. A second app start on the same `/data` proves the ledger, and a seeded stale sensor proves start cleanup.
  6. Update the expected schema version to 6, and keep every Slice 3 and 4 check.
- **Execution note:** packaging verification; run it after U6 and again after U8.
- **Test scenarios:**
  - Covers AE1. After the panel steps the fake holds the work mailbox sensor and one person sensor with a state above 0 and `drafts` equal to it after the presses.
  - Covers AE2. The deleted person's sensor gets a DELETE within 5 seconds; a stale person sensor seeded before the second start is deleted at start.
  - Covers AE3. After the fake clears its states, every sensor is back within 45 seconds; during 60 seconds of 502 the log shows one "does not answer" and one "answers again" line, and the status blocks continue.
  - Covers AE4. The first run sends one notify call naming "Arbeits-Postfach" and the count of brokers in the fake mailbox; the second start sends none.
  - Covers AE6. The sentinel token appears only in `Authorization` headers the fake recorded; neither sentinel is in any recorded body, the app log, or a file under `/data` except `options.json`.
  - No recorded request goes to any Core path other than `/api/states` and `/api/services/notify/send_message`.
  - While the app sleeps, `/data` holds no `-wal` file.
  - `docker stop` still ends the container within 10 seconds.
- **Verification:** `docker_smoke.sh` exits 0 and leaves no container, network or scratch file behind.

### U8. German documentation and concept

- **Goal:** document sensors, notifications, the draft button and the admin access, and bring concept, glossary, install guide and README in line with the settled decisions (R19).
- **Requirements:** R18, R19, R20.
- **Dependencies:** U7.
- **Files:** modify `databroker_shield/DOCS.md`, `docs/installation.md`, `docs/konzept.md`, `docs/glossar.md` and `README.md`.
- **Approach:**
  1. `DOCS.md`:
     - the two sensors and their attributes, that a person's number counts brokers that apply to the person's regions and is no proof that they hold data, and that a later version adds request progress;
     - a tile card example per person sensor whose `state_content` shows the state and `drafts`, because standard cards show only the state;
     - that a work mailbox notification is informational in this version and needs no action;
     - that deleting or renaming a person removes or renames its sensor at once, while the recorder keeps the earlier name in the history, visible to all HA users, until its purge period ends; an admin can remove it sooner with `recorder.purge_entities`;
     - the `notify_entity` option, how to find a phone's notify entity, and what a notification says;
     - the draft button, that one press drafts every applicable broker (possibly hundreds), the hints, and that drafts are not sent;
     - a dashboard button card with a `navigate` action to the panel;
     - the `ha:` log lines;
     - that `homeassistant_api` gives the app administrator access to Home Assistant;
     - that every HA user sees names and counts of all persons through sensors, while the panel still shows each user only their own persons. Replace the line that nobody sees another user's persons, and the reason "Köder" for hiding the mailbox address.
  2. `docs/installation.md`: rebuild, set `notify_entity`, add the sensors to a dashboard with the tile card from DOCS.md, check a notification on the phone, restart Home Assistant and see the sensors return, check rating 8, and the AppArmor complain-mode steps if the connection to `supervisor` is denied.
  3. `docs/konzept.md`:
     - mark Slice 5 as built, with the "Prüfbar" column naming the sensor "<Name>: zutreffende Broker" and the panel button;
     - replace the Scheibe 5 line that sensors must not name or count another user's persons with the settled per-person decision and its accepted consequence;
     - replace the bait sentence in the Schutz row and fix the Arbeits-Postfach row and the data-model paragraph: shared sending mailbox, belongs to no person, its evidence on an app-level sensor;
     - close the open question about whose the work mailbox is;
     - in the goal paragraph and the Auslöser row, replace the rule that the app acts only on new evidence: drafts come in two modes, manual or periodic for every applicable broker (this slice builds the manual press) and triggered by new evidence, with sending always after approval (Slice 6) and the minimum gap per broker kept;
     - record the Slice 6 extension of the person sensor with request progress;
     - update the HA-Anbindung row, the Antrag row in the data model, and the Vorgaben on rating and admin access;
     - add the token to the Geheimnisse rules;
     - add a table "Rücknehmbare Entscheidungen aus Scheibe 5" with this plan's assumptions.
  4. `docs/glossar.md`: fix the Arbeits-Postfach row; add Sensor (`ha_state`), Entwurf (`RequestStatus.DRAFT`, `Draft`), Benachrichtigung (`notify_entity`, `notified_broker`), Core-API (`core_api`) and Veröffentlicher (`ha_publisher`); add "von Hand" (`Trigger.MANUAL`) to Auslöser.
  5. `README.md`: Slice 5 as built.
- **Test expectation:** none -- documentation only.
- **Verification:** every code name in the new glossary rows exists in the code; every log line and page text DOCS.md quotes matches the code; no real mailbox address appears.

---

## Verification Contract

All commands run from `databroker_shield/` with the pinned Python 3.14, except the smoke run.

| Gate | Command | Applies to | Passes when |
|---|---|---|---|
| Tests (pytest) | `uv run pytest -q` | every unit | all green |
| Tests (stdlib runner) | `uv run python -m unittest discover -s tests` | every unit | all green, same count as pytest |
| Coverage | `uv run coverage run -m pytest && uv run coverage report` | U1–U5 | at least 95 % branch coverage on `src/` |
| Lint and format | `uv run ruff check src tests scripts` and `uv run ruff format --check src tests scripts` | U1–U7 | no findings |
| Duplication | `uv run pylint --disable=all --enable=duplicate-code src` | U1–U5 | 10.00/10 |
| Mutation | `uv run mutmut run` with `requests.py`, `ha_state.py`, `ha_publisher.py`'s pass logic, `settings.py` and the touched `ui_forms.py` and `ui_pages.py` in scope | U1–U5 | no surviving mutants, or each survivor justified in the commit message |
| Isolation | the cross-owner scenarios of U1 and U2 | U1, U2 | every foreign ID answers like a missing one |
| Secret leak | the sentinel scenarios of U4, U5 and U7 | U4, U5, U7 | token and password absent from every body, log, response and file |
| Packaging contract | `tests/test_app_package.py` under both runners | U6 | green |
| Docker smoke | `scripts/docker_smoke.sh` on the dev Mac | U7, re-run after U8 | exits 0 and cleans up |
| In Home Assistant | the user follows `docs/installation.md` | after U8 | AE7 holds |

---

## Definition of Done

- AE1–AE6 pass in the Docker smoke run and in-process in the unit tests named in U1–U5.
- Every unit's scenarios pass under both runners, and every automated gate in the Verification Contract passes.
- No test or smoke run contacts a real mail server, GitHub or Home Assistant; every person, address, user ID, token and password in the repository is invented, with `example.org`-style domains.
- No module sends mail or opens an SMTP connection; drafts hold no letter text.
- One commit per unit in the Sequencing order, each stating why, what and the proof, each staging files by explicit path. The untracked `*.sh`, `umzug-*.md` and `.impeccable/` stay untouched, and nothing is pushed.
- No runtime dependency outside the standard library, no WebSocket client, no custom integration, no JavaScript.
- No dead code or leftovers from abandoned attempts remain in the diff; the smoke run leaves no container, network or image tag other than `local/databroker-shield`.
- The action log for the run is reported at the end, as ub-mode requires.
- Human steps, done by the user and not by the implementation:
  - copy the clean tree into `local_apps` and rebuild the app; confirm the Info tab still shows rating 8;
  - set `notify_entity` to the phone's notify entity and restart the app;
  - add the work mailbox sensor and a person sensor to a dashboard with the tile card from DOCS.md;
  - set `notify_entity` to an entity that does not exist, see the missing-entity log line and no lost notice, then fix it and receive the digest;
  - create a person in `eu`, press the draft button, and see `drafts` rise on the sensor;
  - wait for or force a cycle with new broker mail, and see the notification on the phone;
  - restart Home Assistant and see the sensors return within a minute;
  - optionally add a dashboard button card whose `navigate` action opens the panel;
  - if AppArmor blocks the connection to `supervisor`, follow the complain-mode steps and report the denied lines.

---

## Appendix

### Sources

- Home Assistant app docs and sources, read 2026-12-17:
  - Security rating: base 5, own AppArmor +1, `ingress: true` +2; `homeassistant_api` is not in the formula. https://contributors.home-assistant.io/apps/reference/security-rating/ and `supervisor/apps/utils.py::rating_security`.
  - App-to-Core communication: `homeassistant_api: true`, `http://supervisor/core/api` with the bearer `SUPERVISOR_TOKEN`, and the warning that the app then acts as an HA administrator. https://contributors.home-assistant.io/apps/guides/communication/
  - The proxy answers 502 until Core is running and passes Core's own status otherwise; the token changes on every app start; `supervisor` is in the container's `/etc/hosts`. `supervisor/api/proxy.py`, `supervisor/apps/app.py`, `supervisor/docker/app.py`.
  - The planned deprecation of the proxy and of `homeassistant_api: true`, and the active 60-character slug limit for apps with `homeassistant_api`. supervisor#7391, supervisor#7538, `supervisor/apps/const.py`.
- Core REST API: `POST /api/states/<id>` is admin-only, answers 201 or 200, accepts any attributes, rejects states over 255 characters and entity IDs outside `[a-z0-9_]`; `DELETE /api/states/<id>` answers 200 or 404; such states have no unique ID and live only in memory. https://contributors.home-assistant.io/core/internals/rest-api/, `homeassistant/components/api/__init__.py`, https://www.home-assistant.io/faq/unique_id/
- Buttons: real `button` entities need an integration; `input_button/create` exists only on the WebSocket API and is admin-only; dashboard actions cannot make an arbitrary HTTP request. `homeassistant/components/input_button/`, https://www.home-assistant.io/dashboards/actions/
- Notifications: `notify.send_message` takes `entity_id`, `title` and `message` and raises on failure; the legacy mobile app service swallows send and rate-limit errors; the companion app allows 500 pushes per device and day. `homeassistant/components/mobile_app/notify.py`, https://www.home-assistant.io/integrations/notify/, https://companion.home-assistant.io/docs/notifications/notification-details
- Repository facts: `store._MIGRATIONS` holds four migrations and `person.id` is an `INTEGER PRIMARY KEY` without `AUTOINCREMENT`; `evidence.mailbox` holds the scanned address; `identity.verified_at` is set by nothing yet; `PersonRegion.first_buildout` and `ListedPlace.first_buildout` exist; `tests/test_app_package.py` lists `homeassistant_api` among forbidden keys; `scripts/docker_smoke.sh` gives the fakes network aliases; `ingress.Panel` has no change hook yet.
- Slice 4 plan: `docs/plans/2026-12-17-0438-feat-ingress-ui-plan.md` (KTD3 owner scope, KTD6 CSRF, KTD12 no `-wal` while idle, KTD14 smoke topology). Slice 3 plan: `docs/plans/2026-12-17-0303-feat-home-assistant-app-plan.md`.

### Risks

| Risk | Mitigation |
|---|---|
| The app's admin credential to HA is misused through the panel | the panel never calls Core and never sees the token; only the publisher uses it, for the calls in KTD4 and KTD6; DOCS names the admin access (R18) |
| A person's number is read as "this many brokers hold my data" | the display name says "zutreffende Broker", and DOCS says the number counts brokers that apply, not proof (R1, R2, R19) |
| A deleted person's sensor history passes to a new person | random `ha_key` per person (KTD3) |
| Sensors vanish after a Core restart and stay gone until the next cycle | 30-second tick on one sensor, full re-push on 404 or recovery (KTD5) |
| A flood of notifications from the first scan or from retries | one digest per cycle, retries only after a cycle or recovery, ledger written on success only (KTD6, KTD7) |
| The Supervisor retires the REST proxy | one transport module; the switch to the per-app socket is local (KTD2) |
| A family member's name appears on every user's dashboard | accepted by the settled decision; DOCS says so |
| Pressing the draft button creates hundreds of rows | rows are small, one transaction, idempotent; nothing is sent; discard removes them (R12) |
| AppArmor in HA blocks the connection to `supervisor` | `network inet stream` already allows it; complain-mode steps in the install guide |
