---
title: Ingress UI with Persons per HA User (Slice 4) - Plan
type: feat
date: 2026-12-17
deepened: 2026-12-17
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Ingress UI with Persons per HA User (Slice 4) - Plan

## Goal Capsule

- **Objective:** Every member of the household opens Databroker Shield from the Home Assistant sidebar, manages the persons they protect without a command line, and never sees anyone else's persons. An admin can check from the same page that the work mailbox the app scans is reachable. This makes the concept's checkable state "Personen sind nur für ihren HA-Nutzer sichtbar" true.
- **Means:** a stdlib HTTP server behind Ingress runs in the existing app process next to the `serve` loop (KTD1). Every person query carries the HA user as owner inside the SQL statement (KTD3). Pages are server-rendered HTML without script, in a copy of HA's look (KTD8).
- **Authority:** the user's messages beat this plan. Inside the plan, Requirements (R) win on behaviour, Key Technical Decisions (KTD) win on mechanism, and units follow both. `docs/konzept.md` holds product intent for later slices.
- **Execution profile:** `ce-work`, strictly ub-mode: data shape first, failing test first, pure core with a thin I/O shell, one small commit per unit with why, what and proof. Stage files by explicit path only. U6 and U7 are packaging; prove them with the packaging contract test and the Docker smoke run.
- **Stop conditions:** stop and ask when work would:
  - send any mail, or send an IMAP command beyond CAPABILITY, LOGIN, LIST and LOGOUT for the connection test;
  - add `hassio_api`, `homeassistant_api`, `auth_api`, a mapped port, host network or `ingress_stream`;
  - write the app options, or put the app password anywhere but `/data/options.json`;
  - show a person to anyone but its owner, or add an admin view of all persons;
  - add JavaScript, a third-party runtime dependency, or a font or asset loaded from the internet;
  - put a real mailbox address, a real password or household data anywhere in the repository;
  - touch the untracked server-migration files in the repo root, or push.
- **Who finishes:** Claude implements U1–U8 via `ce-work` on branch `feat/slice-1-broker-sync`, including the Docker smoke run. The user rebuilds the app in Home Assistant and runs the two-user check (AE5); the human steps are listed in Definition of Done. Nothing is pushed.

---

## Product Contract

### Summary

The app gains a sidebar panel through Ingress. Each HA user sees a list of the persons they own and can add a person with a name and a first mail address. They can add, retire and delete mail addresses, postal addresses and phone numbers, choose legal regions, and delete a person. A mailbox page shows whether a work mailbox is configured and lets anyone run a read-only connection test. Mailbox settings themselves stay in the app's Configuration tab.

### Problem Frame

Since Slice 3 the app runs unattended in Home Assistant, but persons, identities and regions can only be managed with the CLI inside the container. Only someone with shell access can do that, and the CLI shows every person to whoever runs it. The concept's users are the owner, friends and family, each of whom should manage their own persons from HA and see nobody else's. Without this, no person gets a legal region or a mail address from inside HA, so later slices have nothing to send requests for.

The mailbox also needs a check that every household member can see. `serve` runs a cycle right at start, so a wrong Gmail app password shows up within minutes of the restart that applies it, but only as a `Scan failed: login refused` line in the Log tab, which only admins can read. A password that stops working while the app runs shows up only at the next cycle, up to `interval_hours` (at most a week) later.

### Key Decisions

- **Own UI through Ingress in the HA sidebar, forms in HA style, persons per HA user via `X-Remote-User-Id`.** (session-settled: user-directed — chosen over a separate dashboard outside HA: it should look and feel like HA, like other apps.) Governs R1, R3, R4, R16.
- **The app password lives only in the app options.** (session-settled: user-approved — chosen over encrypting it in the database: the key would sit on the same disk.) Governs R11, R15.
- **Stdlib-only Python 3.14 runtime, English code, German docs, publishable without household data or country defaults.** (session-settled: user-directed — chosen over other languages or third-party runtime dependencies: HA app constraints and publishability.) Governs R9, R18.
- **The first build-out covers only EU and US legal regions; a person chooses regions and none is preset.** (session-settled: user-directed — chosen over all regions at once: effort per law.) It limits requests, which this slice does not send. Governs R9.
- **The panel is shown to every HA user, not only admins.** Family members without admin rights are the point of persons per user, and with HA's default (`panel_admin: true`) non-admins get no Ingress session at all. (lfg assumption 2026-12-17, user may revert) Governs R1, R11, R12.
- **Mailbox settings are entered in the app's Configuration tab; the panel shows their status and tests them.** The UI never receives the password, so the password rule above holds without exception, and HA restricts the Configuration tab to admins. This narrows the concept's "Postfach einrichten" to status plus connection test. (lfg assumption 2026-12-17, user may revert) Governs R11, R12.
- **Confirmation by code waits for Slice 6.** Delivering a code means sending mail from the work mailbox, which belongs to Slice 6 together with SMTP and its end-to-end test. Until then every mail address added in the panel is stored and shown as "unbestätigt – noch nicht geschützt". (lfg assumption 2026-12-17, user may revert) Documented consequence: until Slice 6 a person exists with unconfirmed mail addresses only, so the settled person rule "at least one confirmed mail address" holds in this slice as "at least one current mail address" (R7), and becomes "confirmed" when Slice 6 delivers codes. (lfg assumption 2026-12-17, user may revert) Governs R7, R8.

### Requirements

**Access and isolation**

- R1. The app shows a sidebar panel through Ingress to every HA user, maps no port and keeps security rating 8.
- R2. The panel's server answers only connections whose socket peer address is `172.30.32.2`; any other peer gets a refusal without content.
- R3. The HA user is taken only from the `X-Remote-User-Id` header, which must occur exactly once. A request without exactly one well-formed occurrence gets a fixed page that holds no person data.
- R4. A user sees and changes only the persons they own. Another user's person, identity or region behaves exactly like one that does not exist. A person without an owner, such as one created with the CLI, appears to nobody in the panel.

**Persons and identities**

- R5. A user adds a person with a name and a first mail address in one step; the person is owned by that user.
- R6. A user adds mail addresses, postal addresses and phone numbers to their person, each as current or former; sets an identity current or former; and deletes an identity. Name and each field have a length limit.
- R7. In the panel a person always keeps at least one current mail address: retiring or deleting the last one is refused with a hint to delete the person instead.
- R8. A mail address added in the panel is stored unconfirmed and shown as "unbestätigt – noch nicht geschützt".
- R9. A user gives their person legal regions chosen from every place upstream lists, with none preselected, and removes any region the person holds, including one upstream no longer lists. A place outside the first build-out (EU and US: `eu`, the US states upstream lists and `us_other`) shows the visible hint "noch keine Anträge (Erstausbau EU/USA)" in the picker and in the person's region list, as the concept's Erstausbau row requires. (lfg assumption 2026-12-17, user may revert) Before the first successful sync the panel says that regions become available after it.
- R10. A user deletes their person, with its identities and regions, after an explicit confirmation that also says earlier backups still hold the data.

**Mailbox**

- R11. The mailbox page shows whether a mailbox is configured and, if so, its server and port. It never shows the mailbox user, address or password. The page says that status and test use the settings from the last app start. (lfg assumption 2026-12-17, user may revert)
- R12. Any panel user can run a connection test with the settings the app started with: connect over TLS, log in, list folders, log out. The result names the folder roles found (`main`, `junk`) or one fixed failure category. Only one test runs at a time, a new test waits at least 60 seconds after the previous one, and after "login refused" no further test runs until the app restarts.

**Safety**

- R13. Every form submission is checked against cross-site forgery. A form with a bad or outdated token, such as one sent after an app restart, gets a fixed page that asks to reload the page and send again; the input is not restored. (lfg assumption 2026-12-17, user may revert)
- R14. Every text from users, upstream, HA headers or the mail server is escaped in the page, and no page runs script.
- R15. Personal data never appears in a URL or the log. The app password appears in no response, log line or database file. No path of the panel prints a traceback; an unexpected error logs only its class.
- R16. The panel answers within seconds of the app starting and while a cycle runs. A change made during a cycle is saved, or the page says to try again.
- R17. Every link, form target and redirect in the panel is relative.

**Documentation**

- R18. German documentation explains the panel, the connection test results, that persons of a deleted HA user stay stored and can only be removed with the CLI, and the human install and check steps; concept, glossary and README describe Slice 4 as built.

### Acceptance Examples

- AE1. Covers R3, R4, R5. **Given** user A has added person "Erika Muster" with `erika@example.org` and user B has none, **when** B opens the panel or sends any request naming A's person or identity IDs, **then** B sees an empty list and every answer equals the answer for an ID that does not exist, and A's data is unchanged.
- AE2. Covers R2, R3. **Given** the app is running, **when** a request arrives from a peer other than `172.30.32.2`, or from `172.30.32.2` without `X-Remote-User-Id`, **then** the first is refused without content and the second gets the fixed "no HA user" page; a person created with the CLI appears in neither.
- AE3. Covers R12, R15. **Given** options with an invented sentinel password that the mail server refuses, **when** a user runs the connection test twice, **then** the first shows "login refused by the mail server" and the second says no further test runs until restart. The sentinel is in no response, header, log line or file under `/data` except `options.json`.
- AE4. Covers R7, R8. **Given** a person with one current mail address, **when** the owner retires or deletes it, **then** the change is refused and the address still shows as current and "unbestätigt – noch nicht geschützt".
- AE5. Covers R1, R4. **Given** the rebuilt app in Home Assistant and two HA users, one of them not an admin, **when** each opens the panel and adds a person, **then** each sees only their own person, and the Info tab shows security rating 8. This example is checked by the user.

### Scope Boundaries

- No sensors, notifications or `homeassistant_api` (Slice 5); no sending, no confirmation code and no SMTP (Slice 6).
- No evidence, findings or brokers per person in the panel; the CLI keeps `person brokers` and `evidence list`.
- No admin view: an HA admin sees only their own persons in the panel. No transfer of persons between users.
- No editing of mailbox settings in the panel, and no "sync now" button.
- No English UI; all panel text is German, kept in one module.
- Considered and not built:
  - Writing options through `POST /addons/self/options`. The password would pass through the panel's own form, and changes apply only after a restart anyway. Revisit if setting up the mailbox in the Configuration tab proves too hard for users.
  - A `watchdog:` key and a health route. The Supervisor's source address for watchdog requests is not documented, and a refused probe would restart the app in a loop. A dead panel is visible at once as an error in the sidebar and a restart fixes it. Revisit if the panel is ever found dead while the loop runs.
  - Ending the app when the server thread dies. `serve_forever` only returns on shutdown, and a failed request is handled per request (KTD9).
  - Refusing a connection test while the cycle scans. Gmail allows several parallel IMAP sessions; the test's single-flight and cooldown (R12) bound the extra logins.
  - A CLI command to set a person's owner. Installs before Slice 4 hold no persons created in HA, and `person list` shows the owner (U1) so an admin can see owner-less ones. Revisit if someone has CLI persons to move into the panel.
  - Rename of a person or edit of an identity value; delete and add again does the same.
  - A deduplication of double-submitted "add person" forms. Post/Redirect/Get makes a repeat rare, and a duplicate person can be deleted.
  - A cap on concurrent handler threads. Foreign peers are dropped before a thread starts (KTD4), the Supervisor buffers bodies, and the socket timeout (KTD7) ends stalled connections. Revisit if the app's memory grows with open connections.
  - Per-owner limits on persons and identities, and a daily cap on connection tests. The users are one household, and a successful test already waits 60 seconds (R12).
  - Opaque per-owner IDs in URLs. Sequential IDs let a user estimate how many persons others created, but reveal no content; accepted.
  - Showing the HA display name. The stdlib server decodes headers as Latin-1, so umlauts would break, and the panel needs no greeting.
  - Restoring a form's input after an app restart. The failure is visible at once and costs one retyped form; restoring it needed a key ID that an attacker can invent, so a forged POST could come back prefilled. (lfg assumption 2026-12-17, user may revert)
  - A "changed since start" notice for the options file. It needed a hash of the options file, and an admin who saves options knows a restart applies them. (lfg assumption 2026-12-17, user may revert)
  - A shared-address hint in the panel. When built, it counts only the same owner's persons, because a count across owners tells user A what user B stores. (lfg assumption 2026-12-17, user may revert)
  - Following the HA theme. An Ingress page is a separate document without access to HA's theme variables; the page follows the device's light or dark setting (KTD8).

#### Deferred to Follow-Up Work

- Slice 6: deliver the confirmation code by mail, set `verified_at`, and send no request for an unconfirmed address, an owner-less person, or a person whose owner no longer exists as an HA user. (lfg assumption 2026-12-17, user may revert)
- Slice 6: send requests only for places inside the first build-out (EU and US); places outside it keep the "noch keine Anträge" hint from this slice and get no requests until a later slice builds them out.
- Slice 5 and 6: join evidence to a person only through a confirmed identity, so that adding someone else's address shows nothing about them.
- Slice 5: HA entities are visible to every HA user. Sensors must not name or count another user's persons; reconcile before building per-person sensors.

### Open Questions

None blocks implementation. These calls were settled during the lfg run on 2026-12-17; each is an lfg assumption the user may revert:

- Show the panel to every HA user (`panel_admin: false`); the alternative is an admin-only panel, which leaves per-user isolation untested for non-admins.
- Defer confirmation by code to Slice 6 and show panel addresses as "unbestätigt – noch nicht geschützt"; a person may hold only unconfirmed addresses until then. The alternative is SMTP from the work mailbox now, which brings sending forward.
- Keep mailbox settings in the Configuration tab and offer status plus connection test in the panel; the alternative is writing options through the Supervisor API, which routes the password through the panel.
- No form restore after a restart (R13), no "options changed" notice (R11), and no shared-address hint in the panel.
- The picker lists every upstream place and marks places outside EU/US with "noch keine Anträge (Erstausbau EU/USA)" (R9); the build-out set comes from upstream's `US_PLACES` plus `eu`.
- Panel text and button colours reach 4.5:1 contrast and so differ slightly from HA's literal primary token (KTD8).
- Slice 3's "no `-wal` file while the app sleeps" holds between panel requests too (KTD12).

---

## Planning Contract

### Key Technical Decisions

- KTD1. **One process: the `serve` loop stays in the main thread, and a `ThreadingHTTPServer` with daemon threads serves the panel from a second thread.** `serve` parses options, migrates the database, binds `0.0.0.0:8099` and starts the server thread before the first cycle, so the panel answers during the first sync (R16). A bind failure is a start-time error with one line and exit 1. Two s6 services were rejected: a second Python process costs memory on a 2 GB VM, needs an `s6-rc.d` tree in place of the exec-form `CMD`, and changes nothing about SQLite, which has two writers either way. This needed judgment, not a bake-off: both shapes are concrete and the choice is reversible. Daemon threads die with the process, so the stop behaviour of Slice 3 is unchanged. Implements R1, R16.
- KTD2. **Migration 4 adds `person.owner_user_id TEXT`, nullable, with a CHECK that a set value is not blank.** Existing and CLI-created persons keep `NULL`, which no panel query can match. The header is parsed at the boundary into an `HaUser` value: 1 to 64 characters of letters, digits, `-` and `_`. HA uses 32 lowercase hex characters, and the wider rule keeps a future format from locking everyone out. `person list` on the CLI shows the owner or "no HA user". Implements R3, R4.
- KTD3. **Owner-scoped functions in `people.py` are the panel's only data access, and each carries the owner inside its SQL.** A statement on an identity or region joins to `person` with `owner_user_id = ?` in the same statement or transaction, never as a separate Python check first. A foreign row and a missing row both raise one `NotFound` without an ID in its text. The functions are:
  - list a user's persons with identities and regions;
  - add a person with a first mail address in one transaction (R5);
  - add an identity with its status in one transaction (R6);
  - set an identity's status, and delete an identity, both refusing the last current mail address (R7);
  - add and remove a region, where removing an absent region succeeds;
  - delete a person.

  The panel's add functions return no shared-address warning; the CLI keeps its existing owner-blind functions and global warning. Implements R4, R5, R6, R7, R9, R10.
- KTD4. **The HTTP layer is a pure core and a thin shell.** `ui_forms.py` turns a method, flat path and decoded form into one typed command or a field error. `ui_pages.py` turns a view into HTML bytes. `ingress.py` is the shell: peer check in the server's `verify_request`, so a foreign connection is closed before a handler thread starts and without a byte sent; then header parse, CSRF check, one database connection per request, dispatch, response headers. Tests drive the core without sockets and the shell through a real server on loopback, with the trusted peer injected and `172.30.32.2` wired only in `cli`. Implements R2, R3, R16.
- KTD5. **Routes are flat and every URL is relative; Post/Redirect/Get answers a successful POST with `303` and a relative `Location`.** Paths are `./`, `person?id=N`, `mailbox`, `style.css` and one POST path per action. A notice after a redirect travels as a fixed code in the query (`?done=added`), never as a value. A form with errors is answered `400` with the form re-rendered and the input escaped, not redirected. The app does not read `X-Forwarded-Prefix` or `X-Ingress-Path`; relative URLs make both unnecessary, and the `homeassistant: "2026.12.0"` minimum stays as the docs require. Implements R15, R17.
- KTD6. **CSRF tokens are `HMAC-SHA256(per-process random key, user ID and form name)`, in a hidden field, compared in constant time.** The HMAC input encodes user ID and form name unambiguously, with a length prefix, because KTD2 allows `-` and `_` in IDs. A POST whose `Sec-Fetch-Site` header is present and not `same-origin` is refused; when the header is absent the token decides. Every missing, malformed or non-matching token, including one minted before an app restart, gets the fixed `403` page with the hint to reload the page and send again, so a forged POST never comes back as a prefilled form. No server-side session state exists. Implements R13.
- KTD7. **Requests are bounded and parsed strictly at the boundary.** Only `GET` and `POST` are served, and `ingress_stream` stays off. The server speaks HTTP/1.0 and closes every connection after its response, and a request with a `Transfer-Encoding` header is refused, so an unread body can never be parsed as a second request with its own user header. Each connection has a socket timeout of 10 seconds. A POST needs a `Content-Length` of at most 16 KiB and the type `application/x-www-form-urlencoded`, decodes as strict UTF-8, and refuses a repeated field. Field limits: name 120 characters, street and city 200, postal code 20; mail and phone keep their parser rules. Implements R6, R15.
- KTD8. **HTML is built only through one escaping helper, and the page carries a strict policy.** Every dynamic value passes through `html.escape` with quotes; tests feed `<script>`, quotes and `&` through person names, postal fields, place labels and parser messages. Response headers on every page:
  - `Content-Security-Policy: default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'self'; base-uri 'none'`;
  - `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`;
  - no `X-Frame-Options`, because HA shows the panel in a frame.

  Styling is one static `style.css` in the package, copying HA's design tokens: a Roboto-first system font stack without web fonts, primary `#009ac7` (dark `#18bcf2`), 4 px spacing steps, 12 px card radius, 40 px pill buttons, danger `#dc3146`, light and dark through `prefers-color-scheme`. Every text, link and button-label pair reaches at least 4.5:1 contrast in both schemes: link text and button fills in light mode use a darker shade of the primary hue, and button labels on `#18bcf2` in dark mode are dark text. (lfg assumption 2026-12-17, user may revert) Labels are visible above fields, required fields carry `*`, errors show as text next to the field. All panel text lives in `ui_text.py`. Implements R14, R16.
- KTD9. **The server logs nothing per request, and every answer goes through the shell's pages.** `log_message` is silenced, the server version string is blank, and `send_error` is replaced so the stdlib's own answers (bad request line, oversized headers, unsupported method) use the fixed page with the KTD8 headers. `handle_error` writes one line `ui: unexpected <Class>` and answers `500` with a fixed page. A `sqlite3.OperationalError` from a locked database answers `503` with "Gerade beschäftigt, bitte erneut senden" and the form re-rendered. Implements R15, R16.
- KTD10. **The mailbox page reads only the `AppOptions` loaded at start and never opens the options file.** It says that status and test use the settings from the last app start. Implements R11.
- KTD11. **`mailbox_check.py` runs the connection test through the existing `open_mailbox`, `folders` and `choose_folders`, so its secret hygiene carries over unchanged.** A process-wide object owns a non-blocking lock, the time of the last test, the last result with its time, and a "login refused" latch, with the clock injected. The test POST answers `303` to `mailbox`, and the mailbox page renders the stored last result for every user, or "noch kein Test" before the first one, so a reload never repeats a test. The result is a sum type: ok with the roles found, one `MailboxError` category, busy, cooling down until a time, or blocked until restart. An unexpected exception becomes `unexpected <Class>`. Implements R12, R15.
- KTD12. **Each request opens its own database connection with `store.connect`, writes in one short transaction, and closes it before the response is sent.** WAL and the 5-second busy timeout already serialize the panel with a cycle. Closing the last open connection checkpoints and removes the `-wal` file, so Slice 3's KTD9 guarantee holds: while the app sleeps and no request is in flight, the database is one file with no `-wal`. If a cycle still holds a connection, the cycle's close removes it. (lfg assumption 2026-12-17, user may revert) A U5 test and a smoke check prove it after panel writes. A hot backup can still meet a `-wal` during a request, a window of milliseconds, as it can during a cycle.
- KTD13. **`config.yaml` gains `ingress: true`, `ingress_port: 8099`, `panel_icon: mdi:shield-account`, `panel_admin: false` and `homeassistant: "2026.12.0"`, and the version becomes `0.2.0`.** The rating is 5 + 1 (own AppArmor profile) + 2 (Ingress) = 8. The AppArmor child profile needs no new rule: `network inet stream` covers bind and listen, and `style.css` sits under `/opt/databroker_shield`. The packaging contract test drops `ingress` from its forbidden keys and pins the new keys. Implements R1, R2.
- KTD14. **The Docker smoke run proves Ingress with fake proxy clients on a network that contains `172.30.32.2`.** The internal network gets subnet `172.30.32.0/24` with `--ip-range 172.30.32.128/25`, so every unpinned container (fakes, run-to-exit apps, the foreign-address client) draws from .128–.255 and none can take `172.30.32.2`. The app container runs at a fixed address below .128, and a client sidecar pinned to `172.30.32.2` runs `scripts/smoke_ingress.py` (stdlib `http.client`), sending the `X-Remote-User-Id` the Supervisor would set. A second client on another address must be refused. Implements R2, R4, R12, R15, R16, R17 and AE1–AE4.

### High-Level Technical Design

Runtime inside Home Assistant:

```mermaid
flowchart TB
  BR[Browser, HA user session] -->|panel in sidebar| CORE[HA Core ingress]
  CORE --> SUP[Supervisor ingress proxy 172.30.32.2]
  SUP -->|sets X-Remote-User-Id| SRV[ingress.py server thread :8099]
  SRV -->|connection per request| DB[(/data/databroker-shield.sqlite3)]
  SRV -->|connection test, read-only| MB[Work mailbox]
  LOOP[serve loop, main thread] -->|connection per cycle| DB
  LOOP --> GH[GitHub upstream]
  LOOP --> MB
  ADMIN[HA admin] -->|Configuration tab| OPT[/data/options.json/]
  OPT -->|read once at start| LOOP
```

One request through the shell:

```mermaid
flowchart TB
  A[request] --> B{peer is 172.30.32.2?}
  B -->|no| R1[refuse, no content]
  B -->|yes| C{X-Remote-User-Id well-formed?}
  C -->|no| R2[fixed no-user page]
  C -->|yes| D{GET or POST?}
  D -->|GET| G[owner-scoped read, render page]
  D -->|POST| E{size, type, UTF-8 ok?}
  E -->|no| R3[400 or 413]
  E -->|yes| F{CSRF token valid?}
  F -->|no| R5[403 fixed page: reload and send again]
  F -->|yes| H{command parses?}
  H -->|field error| R6[400 form re-rendered]
  H -->|yes| I[owner-scoped write]
  I -->|refused, e.g. last current mail| RB[400 person page with refusal banner]
  I -->|NotFound| R7[404 fixed page]
  I -->|locked| R8[503 retry page]
  I -->|ok| J[303 relative Location]
```

The connection test's states:

```mermaid
stateDiagram-v2
  [*] --> Ready
  Ready --> Running: test requested
  Running --> Ready: ok or other failure
  Running --> Blocked: login refused
  Ready --> Cooling: within 60 s of last test
  Cooling --> Ready: 60 s passed
  Running --> Running: second request answered busy
  Blocked --> [*]: app restart
```

Page composition: the overview shows the user's persons and links to each person and to the mailbox page. A person page holds the identity list with status and actions, the add-identity forms, the region list and picker, and the delete section. The mailbox page holds the status card and the test button with the last result.

### Output Structure

```text
databroker_shield/
  config.yaml                          (modified)
  CHANGELOG.md                         (modified)
  DOCS.md                              (modified)
  scripts/docker_smoke.sh              (modified)
  scripts/smoke_ingress.py             (new)
  src/databroker_shield/people.py      (modified)
  src/databroker_shield/store.py       (modified)
  src/databroker_shield/cli.py         (modified)
  src/databroker_shield/ui_forms.py    (new)
  src/databroker_shield/ui_pages.py    (new)
  src/databroker_shield/ui_text.py     (new)
  src/databroker_shield/style.css      (new)
  src/databroker_shield/mailbox_check.py (new)
  src/databroker_shield/ingress.py     (new)
  tests/test_people.py, test_store.py, test_cli.py, test_app_package.py (modified)
  tests/test_ui_forms.py, test_ui_pages.py, test_mailbox_check.py, test_ingress.py (new)
docs/installation.md, docs/konzept.md, docs/glossar.md, README.md (modified)
```

### System-Wide Impact

- **Auth boundary:** the app now has an entry point reachable by every HA user. Its trust rests on the peer check (KTD4) and the Supervisor's header handling; every later page or route must use the owner-scoped functions of KTD3.
- **Data model:** the `person` table gains an owner; owner-less persons exist only for the CLI. Slices 5 and 6 inherit the rules in Deferred to Follow-Up Work.
- **Process:** the `serve` start sequence gains a bind, and a second thread shares the database with the cycle (KTD1, KTD12).
- **CLI:** `person list` shows the owner; all other commands keep their behaviour and owner-blind scope.

### Assumptions

- Only start-time errors stop the app; an in-cycle error marks the step failed and the loop continues. This narrowed R10 of Slice 3 during the lfg run, and the user may revert it.
- The Supervisor removes client-sent `X-Remote-User-*` headers and sets them itself, as the Ingress guide states; the server's peer check is what makes that trust hold.
- HA Core refuses an Ingress session to a non-admin unless `panel_admin` is `false`, and answers `401` for a deleted or deactivated user before the app sees a request. Both come from a summarised read of the Core and Supervisor sources and are checked in AE5.
- The Supervisor buffers POST bodies when `ingress_stream` is off, so a POST arrives with `Content-Length`. The smoke run cannot prove this; AE5 does.
- The Ingress page runs on the HA origin, so a script injected into the panel could act in HA. KTD8's escaping and no-script policy are therefore requirements, not hardening.
- Upstream's `laws.py` keeps its `US_PLACES` tuple, which names the US places of the first build-out. If it disappears, only `eu` counts as built out and the sync reports a warning.
- Gmail accepts a connection test while the cycle holds its own IMAP session.
- An HA user ID never exceeds 64 characters of letters, digits, `-` and `_`.
- The UI is German only; the panel follows the device's light or dark setting, not the HA theme.

### Sequencing

U1 first. U2 needs U1. U4 needs nothing but the existing mailbox code and is built before U3, so the mailbox view takes U4's result type directly. U3 needs U1, U2 and U4. U5 needs U1–U4. U6 needs U5. U7 needs U6. U8 comes last and documents what U1–U7 built.

---

## Implementation Units

### U1. Owner in the data model and owner-scoped person functions

- **Goal:** persons belong to an HA user, every panel read or write is scoped to that owner in SQL (KTD2, KTD3), and each place records whether it lies inside the first build-out (R9).
- **Requirements:** R3, R4, R5, R6, R7, R8, R9, R10; KTD2, KTD3.
- **Dependencies:** none.
- **Files:** modify `databroker_shield/src/databroker_shield/store.py`, `databroker_shield/src/databroker_shield/people.py`, `databroker_shield/src/databroker_shield/lawtable.py`, `databroker_shield/src/databroker_shield/upstream.py` and `databroker_shield/src/databroker_shield/cli.py`; modify `databroker_shield/tests/test_store.py`, `databroker_shield/tests/test_people.py`, `databroker_shield/tests/test_lawtable.py`, `databroker_shield/tests/test_upstream.py` and `databroker_shield/tests/test_cli.py`.
- **Approach:**
  1. Add migration 4 to `_MIGRATIONS` per KTD2.
  2. Add `HaUser` and its parse to `people.py`, and the `NotFound` error.
  3. Add the owner-scoped functions listed in KTD3, each taking an `HaUser`.
  4. Show the owner in `cli`'s `person list`.
  5. `lawtable` reads upstream's optional `US_PLACES` tuple; every code in it must be listed in `PLACES`. Each place record gains `first_buildout`: true for `eu` and every code in `US_PLACES`. A missing tuple marks only `eu` and adds a warning. The changed record shape shows the places as changed once in the first sync after the update.
- **Execution note:** write the cross-owner scenarios first, against a database holding two owners and one owner-less person.
- **Patterns to follow:** `people.add_identity`'s transaction and idempotent return; `_require_one`; `store._MIGRATIONS` as history, never edited in place.
- **Test scenarios:**
  - A database at schema 3 with a person migrates to 4, and the person's owner is empty.
  - Adding a person with owner A and `erika@example.org` stores one person and one current, unconfirmed email in one transaction; a bad address stores neither.
  - Owner B's list is empty while A has a person; an owner-less person appears in neither list.
  - B reading, adding an identity to, changing status of, deleting an identity of, adding or removing a region of, or deleting A's person raises `NotFound` with the same text as for an ID that does not exist, and A's rows are unchanged.
  - Retiring or deleting A's only current email raises the last-email error; with a second current email both succeed.
  - Adding a former postal address stores status `former` in one step.
  - Removing a region the person does not hold succeeds without a change.
  - The panel's add functions return no shared-address warning; the CLI's `identity add` still prints its global warning.
  - A `laws.py` with `US_PLACES` marks `eu`, `california` and `us_other` as first build-out and `uk` not; a code in `US_PLACES` that `PLACES` lacks is a parse error; without the tuple only `eu` is marked and a warning names `US_PLACES`.
  - The header parse accepts a 32-character hex ID and refuses empty, 65 characters, a space, `/` and a non-ASCII letter.
  - Two `X-Remote-User-Id` values, even identical ones, are refused.
  - `person list` prints "no HA user" for an owner-less person and the ID for an owned one.
- **Verification:** both runners green; mutation testing on `people.py` leaves no unjustified survivors.

### U2. Form commands and CSRF tokens

- **Goal:** a pure parse from a POST's path and fields into one typed command or field errors, and the token functions (KTD4, KTD6, KTD7).
- **Requirements:** R5, R6, R9, R10, R12, R13, R15; KTD4, KTD6, KTD7.
- **Dependencies:** U1.
- **Files:** create `databroker_shield/src/databroker_shield/ui_forms.py` and `databroker_shield/tests/test_ui_forms.py`.
- **Approach:**
  1. One frozen dataclass per command, so a command cannot exist without its valid values.
  2. Parse the urlencoded body strictly per KTD7, then the fields with `people`'s parsers, collecting errors per field.
  3. Token mint and check per KTD6, with the key injected.
- **Execution note:** test-first; no I/O in this module.
- **Patterns to follow:** `settings._Reader` for per-key messages; `people.parse_*` for values.
- **Test scenarios:**
  - "add person" with a name and an address yields the command; an empty name and a missing `@` yield two field errors.
  - A name of 121 characters is refused; 120 passes.
  - A body with `name` twice, invalid UTF-8, or more than 16 KiB is refused before field parsing.
  - "add identity" for postal requires street, postal code, city and a two-letter country, and carries the chosen status.
  - "delete person" without the confirmation field is a field error.
  - "add region" with no value, or a value upstream does not list, is a field error next to the picker.
  - A person ID that is not a positive integer is refused.
  - A token minted for user A and form "add person" checks for that pair and fails for user B, for form "delete person" and under another key.
  - Token comparison uses constant-time comparison.
  - User `a-b` with form `c` and user `a` with form `b-c` get different tokens.
  - A malformed token, a token from another key, and a missing token are all refused alike.
- **Verification:** both runners green; mutation testing on `ui_forms.py` leaves no unjustified survivors.

### U3. Pages, texts and style

- **Goal:** pure rendering of every page from a view, with escaping and German texts (KTD5, KTD8).
- **Requirements:** R7, R8, R9, R10, R11, R12, R13, R14, R17; KTD5, KTD8.
- **Dependencies:** U1, U2, U4.
- **Files:** create `databroker_shield/src/databroker_shield/ui_pages.py`, `databroker_shield/src/databroker_shield/ui_text.py`, `databroker_shield/src/databroker_shield/style.css` and `databroker_shield/tests/test_ui_pages.py`.
- **Approach:**
  1. Views are plain dataclasses: overview, person, mailbox, no user, forbidden (with the reload hint), not found, error, retry. The person view carries an optional refusal banner for actions without an input field (retire or delete identity, remove region); it renders at the top of the page with the hint text from `ui_text.py`. Every fixed page (no user, forbidden, not found, error, retry) carries a relative link back to `./`.
  2. One helper builds escaped markup; no page string is built any other way.
  3. Every form gets its token from the view.
- **Patterns to follow:** `report.py` as the single owner of output wording.
- **Test scenarios:**
  - The overview with no person shows the add-person form and no list.
  - A person named `<script>alert(1)</script>` and a street `"&<>` render escaped in the overview and person page.
  - A place label from upstream with `<b>` renders escaped in the region picker.
  - A field error message containing the posted value renders escaped next to its field.
  - A mail identity shows "unbestätigt – noch nicht geschützt"; a former identity shows as former.
  - The region picker is a select whose first option is a disabled placeholder "Region wählen", the only selected option; it lists every listed place, sorted by label; with no places it shows the "after the first sync" text instead.
  - A place outside the first build-out shows "noch keine Anträge (Erstausbau EU/USA)" in the picker and in the person's region list; `eu` and a US state show no hint.
  - The forbidden page asks to reload the page and send again and shows no posted value.
  - The mailbox page says that status and test use the settings from the last app start.
  - Every text, link and button-label colour pair declared in `style.css` reaches 4.5:1 in light and dark, computed in the test with the WCAG formula.
  - A region upstream no longer lists shows as "nicht mehr gelistet" with a remove button.
  - The mailbox page for no mailbox shows "nicht eingerichtet" and the Configuration tab hint; for a mailbox it shows server and port, and the invented user and address appear nowhere in the bytes.
  - The delete confirmation says earlier backups keep the data.
  - A person view with the last-current-mail refusal shows the banner above the identity list; every fixed page holds a relative link to `./`.
  - On every page, no `href`, `action` or `src` starts with `/`, `//` or a scheme, and no `<script` or `on*=` attribute appears.
- **Verification:** both runners green; the duplication gate stays at 10.00.

### U4. Mailbox connection test

- **Goal:** the single-flight connection test with cooldown and latch (KTD11).
- **Requirements:** R12, R15; KTD11.
- **Dependencies:** none.
- **Files:** create `databroker_shield/src/databroker_shield/mailbox_check.py` and `databroker_shield/tests/test_mailbox_check.py`.
- **Approach:** reuse `imap_client.open_mailbox` and `imap_wire.choose_folders`; state lives in one object created per process, with clock and IMAP factory injected.
- **Execution note:** test-first against the loopback fake IMAP server in `tests/imap_fake.py`; write the sentinel scenarios first.
- **Patterns to follow:** `service._guarded` for expected and unexpected errors; `scan.run`'s use of `open_mailbox`.
- **Test scenarios:**
  - Covers AE3. A refusing server yields "login refused"; a second test yields "blocked until restart" without connecting.
  - A server with `\All` and `\Junk` folders yields ok with `main` and `junk`; without `\Junk` it yields ok with `main` only.
  - A second test within 60 seconds yields "cooling down until" the right time; after 60 seconds it runs.
  - A test while another holds the lock yields busy and opens no connection.
  - The fake server sees only CAPABILITY, LOGIN, LIST and LOGOUT.
  - A factory raising `OSError` yields "could not connect"; one raising `RuntimeError` with the sentinel in its text yields `unexpected RuntimeError`, and the sentinel is in no result.
  - No mailbox configured yields "not configured" without touching the lock.
  - After a test, the object returns that result and its time as the last result; before any test it returns none.
- **Verification:** both runners green; mutation testing on `mailbox_check.py` leaves no unjustified survivors.

### U5. Ingress server and its start in `serve`

- **Goal:** the HTTP shell and its wiring into `serve`, bound before the first cycle (KTD1, KTD4, KTD5, KTD6, KTD9, KTD10, KTD12).
- **Requirements:** R2, R3, R4, R11, R13, R15, R16, R17; KTD1, KTD4–KTD6, KTD9, KTD10, KTD12.
- **Dependencies:** U1, U2, U3, U4.
- **Files:** create `databroker_shield/src/databroker_shield/ingress.py` and `databroker_shield/tests/test_ingress.py`; modify `databroker_shield/src/databroker_shield/cli.py`, `databroker_shield/src/databroker_shield/service.py` if the loop needs a hook, and `databroker_shield/tests/test_cli.py`.
- **Approach:**
  1. A handler class per KTD4 and the request flow in the High-Level Technical Design, with trusted peer, database path, options, key and clock injected.
  2. `style.css` is read once from the package with `importlib.resources`.
  3. `cli._serve` binds and starts the server after the start checks and before `service.serve`; `OSError` from the bind joins the start-time errors.
- **Execution note:** test through a real `ThreadingHTTPServer` on `127.0.0.1` with port 0 and `http.client`, the trusted peer set to `127.0.0.1`; one scenario sets it to another address to prove refusal.
- **Patterns to follow:** `cli._serve`'s start-time error boundary; `test_cli.assert_nothing_leaks` for the sentinel checks.
- **Test scenarios:**
  - Covers AE2. With the trusted peer set to an address other than the client's, every request is refused without a body.
  - Covers AE2. A request without `X-Remote-User-Id`, or with `bad id`, gets the no-user page; an owner-less CLI person is not in it.
  - Covers AE1. User A adds a person through the add form and is redirected with `303` and a relative `Location`; user B's overview is empty, and B's GET and every POST naming A's IDs get bytes identical to a missing ID.
  - Covers AE4. The owner retires or deletes the only current mail address through the panel; the answer is `400` with the refusal banner, and the address still shows as current and "unbestätigt".
  - A POST without a token, and one with a token from a server started with another key, both get the fixed `403` page with the reload hint and none of the posted values.
  - An oversize POST whose body holds a second request with user B's header gets exactly one response, and the connection closes.
  - A silent connection from the trusted peer is closed after the socket timeout.
  - A garbage request line from a foreign peer gets zero bytes; from the trusted peer it gets the fixed page with the KTD8 headers and no `Python` in a `Server` header, and so does a `HEAD` request.
  - A POST with `Sec-Fetch-Site: cross-site` and a valid token is refused.
  - A POST without `Content-Length`, or with 16 KiB plus one byte, is refused before the body is read.
  - A write while another connection holds `BEGIN IMMEDIATE` past the busy timeout answers `503` with the form re-rendered.
  - A handler error inside a view writes one `ui: unexpected <Class>` line to stderr, no traceback, and answers `500`.
  - No request writes an access log line.
  - Every response carries the KTD8 headers.
  - The test POST answers `303` to `mailbox`; the following GET shows the stored result, and reloading it opens no new connection.
  - Covers AE3. The connection test against the fake IMAP server with the sentinel password: no response body or header, stderr line or database file holds the sentinel.
  - `serve` with a port already taken stops at start with one `error:` line and exit 1, and runs no cycle.
  - `serve` with valid options answers a GET on the panel while the first cycle's fake opener is still blocked.
  - After each kind of panel write (add person, add identity, add region, delete person) and with no cycle running, the database directory holds no `-wal` file.
  - A panel write while a cycle's connection is open leaves no `-wal` file once that connection closes.
- **Verification:** both runners green; branch coverage at the Verification Contract bar.

### U6. App configuration for Ingress

- **Goal:** enable Ingress in `config.yaml` and pin it in the contract test (KTD13).
- **Requirements:** R1, R2; KTD13.
- **Dependencies:** U5.
- **Files:** modify `databroker_shield/config.yaml`, `databroker_shield/pyproject.toml` (version), `databroker_shield/CHANGELOG.md` and `databroker_shield/tests/test_app_package.py`.
- **Approach:** add the KTD13 keys and bump both versions to `0.2.0`. The contract test moves `ingress` from forbidden to required and pins `ingress_port: 8099`, `panel_admin: false` and `homeassistant: "2026.12.0"`. It keeps forbidding `ingress_stream`, `ports`, `host_network` and the API keys, and checks that `style.css` sits inside the copied source tree. The `CMD` and AppArmor profile stay unchanged.
- **Execution note:** packaging; write the contract test change first.
- **Test scenarios:**
  - The config holds `ingress: true`, `ingress_port: 8099`, `panel_admin: false` and `homeassistant: "2026.12.0"`.
  - None of `ingress_stream`, `ports`, `host_network`, `hassio_api`, `homeassistant_api`, `auth_api` and the other Slice 3 forbidden keys appears.
  - The config version equals the `pyproject.toml` version, `0.2.0`.
  - `style.css` lies under `src/databroker_shield`, which the Dockerfile copies.
- **Verification:** both runners green with the contract test.

### U7. Ingress in the Docker smoke run

- **Goal:** prove the panel in the built image with proxy-like clients (KTD14).
- **Requirements:** R2, R3, R4, R12, R15, R16, R17; AE1–AE4; KTD14.
- **Dependencies:** U6.
- **Files:** create `databroker_shield/scripts/smoke_ingress.py`; modify `databroker_shield/scripts/docker_smoke.sh` and, if the fake IMAP needs a refusing instance, `databroker_shield/scripts/smoke_fakes.py`.
- **Approach:**
  1. Create the internal network with subnet `172.30.32.0/24` and `--ip-range 172.30.32.128/25`; start the app at a fixed address below .128 and the fakes as today, unpinned.
  2. Run `smoke_ingress.py` in a sidecar pinned to `172.30.32.2`, with two invented user IDs, and once from another address.
  3. Update the expected schema version to 4 in the AE3 check, and keep every Slice 3 check.
  4. Seed one owner-less person with the CLI inside the container before the panel checks.
- **Execution note:** packaging verification; run it after U6 and again after U8.
- **Test scenarios:**
  - The panel answers a GET within 10 seconds of container start while the fake GitHub delays its answer.
  - A client at another address is refused; a client at `172.30.32.2` without a user header gets the no-user page.
  - Covers AE1. User A adds a person and an identity; user B gets an empty list and not-found answers for A's IDs; the CLI person shows for neither.
  - Covers AE3. With a refusing fake IMAP and the sentinel password, the test result is "login refused", a second test is blocked, and the sentinel is in no response, header, log line or file under `/data` except `options.json`.
  - Covers AE4. Deleting A's only mail address is refused.
  - Every `href`, `action` and `Location` seen is relative, and no request URL the client sent carries a form value.
  - The app log holds no request line and no traceback, and the status blocks are intact.
  - After the panel checks, while the app sleeps, `/data` holds no `-wal` file.
  - `docker stop` with an idle open connection still ends the container within 10 seconds.
- **Verification:** `docker_smoke.sh` exits 0 and leaves no container, network or scratch file behind.

### U8. German documentation and concept

- **Goal:** document the panel and the human steps, and bring concept, glossary and README up to date (R18).
- **Requirements:** R18.
- **Dependencies:** U7.
- **Files:** modify `databroker_shield/DOCS.md`, `docs/installation.md`, `docs/konzept.md`, `docs/glossar.md` and `README.md`.
- **Approach:**
  1. `DOCS.md`: a panel section with what each user sees, why mailbox settings live in the Configuration tab, every connection test result with its cause, the "unbestätigt" label, the `ui: unexpected` log line, the "noch keine Anträge (Erstausbau EU/USA)" hint, that persons of a deleted HA user stay stored, leave the panel and are removed by an admin with `person list` and `person delete`, and that per-user visibility holds inside the panel but not against HA admins, backups or any script on the HA origin, such as another Ingress app or a custom card.
  2. `docs/installation.md`: rebuild after the update, turn on "In Seitenleiste anzeigen", run the connection test, check with a second, non-admin HA user that each sees only their own person, and check rating 8.
  3. Concept:
     - mark Slice 4 as built, with the narrowed "Postfach einrichten";
     - note under Vorgaben that rating 8 now comes from Ingress;
     - record that confirmation codes arrive with Slice 6 and until then a person may hold only unconfirmed mail addresses;
     - record the lfg assumptions of this plan as decisions the user may revert;
     - add the Slice 5 note that sensors must respect per-user visibility.
  4. Glossary: add HA-Nutzer (`HaUser`, owner), Oberfläche (Ingress panel) and Verbindungstest (`mailbox_check`).
- **Test expectation:** none -- documentation only.
- **Verification:** every code name in the new glossary rows exists in the code; every result line DOCS.md quotes matches the code's text.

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
| Mutation | `uv run mutmut run` with `people.py`, `ui_forms.py`, `ui_pages.py` and `mailbox_check.py` in scope | U1–U4 | no surviving mutants, or each survivor justified in the commit message |
| Isolation | the cross-owner scenarios of U1, U5 and U7 | U1, U5, U7 | every foreign ID answers like a missing one |
| Secret leak | the sentinel scenarios of U4, U5 and U7 | U4, U5, U7 | sentinel absent from every response, header, log and file |
| Packaging contract | `tests/test_app_package.py` under both runners | U6 | green |
| Docker smoke | `scripts/docker_smoke.sh` on the dev Mac | U7, re-run after U8 | exits 0 and cleans up |
| In Home Assistant | the user follows `docs/installation.md` | after U8 | AE5 holds |

---

## Definition of Done

- AE1–AE4 pass in the Docker smoke run, and in-process in `tests/test_ingress.py`.
- Every unit's scenarios pass under both runners, and every automated gate in the Verification Contract passes.
- No test or smoke run contacts a real mail server or GitHub; every person, address, user ID and password in the repository is invented, with `example.org`-style domains.
- One commit per unit, in the Sequencing order (U1, U2, U4, U3, U5–U8), each stating why, what and the proof, each staging files by explicit path. The untracked server-migration files stay untracked, and nothing is pushed.
- No runtime dependency outside the standard library, no JavaScript, and no asset loaded from outside the app.
- No dead code or leftovers from abandoned attempts remain in the diff; the smoke run leaves no container, network or image tag other than `local/databroker-shield`.
- The action log for the run is reported at the end, as ub-mode requires.
- Human steps, done by the user and not by the implementation:
  - copy the clean tree into `local_apps` and rebuild the app;
  - turn on "In Seitenleiste anzeigen" and open the panel;
  - run the connection test with the real Gmail app password;
  - check AE5 with a second HA user who is not an admin, and check rating 8 on the Info tab;
  - if AppArmor blocks the panel, follow the complain-mode steps and report the denied lines.

---

## Appendix

### Sources

- Home Assistant app docs, read 2026-12-17:
  - Ingress guide: accept only `172.30.32.2`, relative URLs, `X-Forwarded-Prefix` from HA 2026.12 with `homeassistant: 2026.12.0` before trusting it, `X-Ingress-Path` deprecated, `X-Remote-User-Id/-Name/-Display-Name` not guaranteed and set by the Supervisor after removing client copies: https://contributors.home-assistant.io/apps/guides/ingress/.
  - Configuration reference: `ingress_port` default 8099, `panel_admin` default `true` (admins only), `ingress_stream` default `false`, `watchdog` URL templates: https://contributors.home-assistant.io/apps/reference/configuration/.
  - Security rating: start 5, own AppArmor +1, `ingress: true` +2 regardless of ports, `hassio_api` with the default role unrated: https://contributors.home-assistant.io/apps/reference/security-rating/.
  - Supervisor apps API: `POST /addons/self/options` exists, and options apply at the next start: https://contributors.home-assistant.io/apps/supervisor-api/apps/.
- HA design docs: Roboto, 4 px spacing scale, radius tokens (`lg` 12 px), primary `#009ac7`/`#18bcf2`, danger `#dc3146`, pill buttons 40 px, visible labels and `*` for required fields: https://contributors.home-assistant.io/design/. Theme variables are applied by HA's root element and do not reach a separate document: https://contributors.home-assistant.io/frontend/architecture/theming/.
- Repository facts: `people.set_identity_status`, `delete_identity` and `list_persons` are owner-blind, and `_shared_email_warnings` counts across all persons; `identity.verified_at` exists with a CHECK that only mail may carry it; `store._MIGRATIONS` holds three migrations; `imap_client.open_mailbox` drops its connection reference after use; `tests/test_app_package.py` forbids an `ingress` key; `scripts/docker_smoke.sh` expects schema version 3.
- Upstream fixture `tests/fixtures/upstream/old/laws.py` defines `US_PLACES`, which `lawtable` does not parse yet; U1 adds it.
- Slice 3 plan: `docs/plans/2026-12-17-0303-feat-home-assistant-app-plan.md` (KTD3 process model, KTD9 backups, KTD11 smoke topology).

### Risks

| Risk | Mitigation |
|---|---|
| A foreign ID reaches another user's row through a helper that skips the owner | owner inside every SQL statement (KTD3); cross-owner scenarios in U1, U5 and U7 |
| Script injected through a name, address or upstream label runs on the HA origin | one escaping helper and a no-script CSP (KTD8); hostile-input scenarios in U3 |
| Any panel user triggers repeated logins with a wrong password and gets the Gmail account locked | single-flight, 60-second cooldown and a latch after "login refused" (KTD11) |
| A family member sees the work mailbox address, which is the canary | the page never shows user or address (R11) |
| Anyone with HA access can store someone else's address, and later slices act on it | addresses stay unconfirmed and unprotected (R8); Slice 6 gates sending on confirmation (Deferred) |
| A deleted HA user's persons stay stored and nobody sees them in the panel | DOCS names the CLI cleanup (R18, U8); Slice 6 sends nothing for them (Deferred) |
| AppArmor in HA blocks the listen socket | `network inet stream` already allows it; complain-mode steps in the install guide |
| A hot backup overlaps a panel write or a cycle | short write transactions; connections close after each request and cycle, so no `-wal` remains while idle (KTD12); checked in U5 and U7 |
| The real proxies behave differently from the smoke clients (headers, body framing) | AE5 in Home Assistant; assumptions listed |
| An unread body is parsed as a second request with a forged user header | HTTP/1.0 with one request per connection, `Transfer-Encoding` refused (KTD7) |
| "Visible only to their HA user" is read as stronger than it is | accepted: it holds inside the panel, not against HA admins (backups, a terminal with the CLI) or any script on the HA origin, such as another Ingress app or a custom card; DOCS.md and the concept say so (U8) |
