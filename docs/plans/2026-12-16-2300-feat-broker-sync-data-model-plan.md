---
title: Broker Sync and Data Model (Slice 1) - Plan
type: feat
date: 2026-12-16
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Broker Sync and Data Model (Slice 1) - Plan

## Goal Capsule

- **Objective:** On command, a user pulls the current public data-broker list into a local database, sees exactly what changed upstream since the last pull, and records the people and contact details they want to protect. The code is laid out so other Home Assistant users can install the result as an app.
- **Means:** a dependency-free Python 3.14 command-line program with SQLite, living inside the Home Assistant app folder of this repository (KTD1, KTD6).
- **Authority:** the user's messages beat this plan. Inside the plan, Requirements (R) win on behaviour, Key Technical Decisions (KTD) win on mechanism, and units follow both. `docs/konzept.md` holds product intent for later slices.
- **Execution profile:** `ce-work`, strictly ub-mode: data shape first, failing test first, pure core, one small commit per unit with why, what and proof. Stage files by explicit path only.
- **Stop conditions:** stop and ask when work would send mail, open a mailbox, add a runtime dependency, or touch the untracked server-migration files in the repo root. Also stop when the upstream data path no longer resolves.
- **Who finishes:** Claude implements via `ce-work`. The user reviews. Nothing is pushed without the user asking.

---

## Product Contract

### Summary

Slice 1 builds the data core of databroker-shield. A `sync` command fetches the upstream broker list and its curated corrections, pinned to one upstream commit. It stores them, and writes an entry to the change log for every addition, removal, re-addition and field change. Running it again on unchanged data writes nothing. Separate commands store persons and their identities: email addresses, optional postal addresses and optional phone numbers. There is no mail, no UI and no Home Assistant packaging yet; those come in later slices.

### Problem Frame

Every later slice depends on two lists: who the brokers are, and whose data to protect. The upstream list (gary23w/f-ck_data_brokers, MIT) changes several times a day and has no schema guarantee. Brokers appear, disappear and come back, and contact addresses get corrected. Without a local copy that records changes, later slices cannot tell a new broker from a renamed one. They also could not detect a bad upstream commit before personal data goes out based on it. The user also wants the app shareable from the start, so nothing in the core may assume this one household.

### Key Decisions

- **Home Assistant app that others can install.** session-settled: user-directed. The user chose this over a standalone Docker VM, then asked for it to be publishable as an app from day one. Governs R16, R17, R18.
- **Persons for self, friends and family from Slice 1.** session-settled: user-directed. Governs R10, R14.
- **Postal address optional.** session-settled: user-approved. Governs R11.
- **Slice 1 scope as confirmed:**
  - platforms are kept but flagged;
  - removed brokers are kept and marked;
  - emails are stored unverified;
  - no broker categories yet;
  - sync runs on command only.

  session-settled: user-approved. Governs R4, R9, R13.
- **Data from upstream, logic of our own.** Upstream data files are synced; upstream code is not. Auto-updated code from a young single-maintainer repository, running next to mail credentials, is a risk; a JSON file cannot execute. Governs R1, R8.

### Requirements

**Broker sync**

- R1. `sync` stores every upstream record of four kinds: broker entries from `brokers.json`, and the `dead`, `found` and `left_out` corrections from `more_brokers.json`. There is one stored record per upstream key; aliases (`same_as`) stay separate records.
- R2. A sync whose fetched content is byte-identical to the last applied sync, parsed by the same parser version, writes nothing at all.
- R3. Every applied sync writes one change-log entry per changed record. The entry has a change type (`added`, `removed`, `readded`, `changed`) and holds the old and new value of each affected field.
- R4. A record missing from a new snapshot is marked removed, never deleted. If it returns later, it is marked active again and logged as `readded`.
- R5. A sync that fails anywhere (network, HTTP error, parse error, lock timeout) leaves the database unchanged and exits non-zero with a one-line reason.
- R7. A malformed broker entry is reported as a warning and never counts as removed. Its stored record stays as it was. A snapshot without a valid top-level structure is rejected whole.
- R8. Every applied sync records its provenance: source (GitHub repository and ref, or local directory), the resolved upstream commit SHA when fetched, the SHA-256 of both files, and the time applied.
- R9. After each sync the command prints one line per change (type, kind, key, broker name, and the changed field names), then change counts per kind and type, then the active totals. The totals count brokers (canonical, not left out, not platforms), platforms (`app-*` entries or entries with source "platform, read on its own pages") and aliases.

**Persons and identities**

- R10. A person can be created with a display name alone; the name must be non-empty after trimming.
- R11. An identity is exactly one of: email address, postal address (street line, postal code, city, country) or phone number. No other kind can be stored, so birth dates and ID numbers cannot enter the database.
- R12. Identity values are parsed and normalized where they enter. No country, region or dialling code is assumed: postal addresses carry an explicit ISO 3166-1 alpha-2 country, and phone numbers must be given in international form.
- R13. The same normalized value may exist only once per person and kind. The same value on two persons is allowed; for email the command prints a warning. Email identities are stored as unverified.
- R14. An identity's value never changes after creation. Its status moves between `current` and `former`, and it can be deleted. Deleting a person deletes their identities.

**Publishability**

- R15. The upstream repository, its ref and the database path are command options with defaults, not constants scattered through the code.
- R16. The repository contains no personal or household data. Fixtures use invented persons, and the untracked server-migration files are never committed.
- R17. The repository credits the upstream data: a notice names gary23w/f-ck_data_brokers, its MIT licence and its `credit` text, both at the repository root and next to the test fixtures that copy upstream files.
- R18. The database carries a schema version. Opening a database migrates it forward in order, and refuses a database newer than the code.

### Acceptance Examples

- AE1. **Covers R1, R3, R9.** Given an empty database, when `sync --from-dir` reads the old fixture (upstream `9d161a8`), then it logs 1742 `added` broker records plus 14 dead, 16 found and 19 left-out records. It reports 916 brokers, 61 platforms and 752 aliases.
- AE2. **Covers R3, R4, R9.** Given the database from AE1, when `sync --from-dir` reads the new fixture (upstream `e75fc42`), then it logs for brokers exactly 32 `added`, 1 `removed` (`more-reworld-media-unify-group`, printed by name) and 0 `changed`. For corrections it logs 2 dead, 3 found and 1 left-out record `added`. It reports 947 brokers, 61 platforms and 752 aliases.
- AE3. **Covers R2.** Given the database from AE2, when the same new fixture is synced again, then no table row changes and the command reports the database is already up to date.
- AE4. **Covers R4.** Given the database from AE2, when the old fixture is synced again, then `more-reworld-media-unify-group` is logged `readded`, the 32 newer brokers are logged `removed`, and the 6 newer correction records are logged `removed`.

### Scope Boundaries

Considered and not built, with what would change the call:

- **Dry-run mode:** nothing asked for it, and every change is printed by name (R9). Build it if reviewing large upstream changes becomes a habit.
- **Mass-removal guard (abort when an upstream commit removes many records):** in Slice 1 a human runs every sync and sees each removal listed (R9). Nothing reads the list yet. A removed record is kept and marked (R4), and the next good snapshot re-adds it. Build it in Slice 5, when syncs run unattended, and before Slice 6 sends anything.
- **Distinct exit code for "applied with warnings":** a human reads the output in Slice 1. Revisit when the scheduler in Slice 5 runs syncs unattended.
- **ETag conditional requests and raw JSON storage:** the content hash (R2) and the commit SHA (R8) already detect "unchanged" and let anyone re-fetch the exact input.
- **Linking renamed upstream ids:** a rename of a name-derived `more-*` or `app-*` id shows up as remove plus add. Accepted; build a manual "successor of" link if real renames cause trouble.

### Deferred to Follow-Up Work

- Slice 2: derive each broker's domain set from `website`, `email` and `rights_url`. About 800 websites lack a scheme and 60 hold several `;`-separated domains.
- Slice 3, Home Assistant app packaging:
  - `config.yaml`, `Dockerfile`, `repository.yaml`, `translations/`;
  - English `README.md` and `DOCS.md`;
  - prebuilt image publishing via home-assistant/builder;
  - adding arm64 to `arch`, which costs nothing while the code stays stdlib-only;
  - deciding whether the database under `/data` goes into Home Assistant backups. If it does, a deleted person survives in older backups, and `DOCS.md` must say so.
- Slice 5: scheduled sync with a mass-removal guard, and sensors for last sync time and change counts.
- Slice 6:
  - contact selection: port the rules of upstream `designated()` and the `found`/`preferred` logic as a pure function;
  - human review of contact changes before sending;
  - person-deletion policy once requests reference persons.
- Slice 7: broker categories (address trader etc.), manually added brokers in their own table, and a person's region for the upstream `only` filter.
- Later: ownership links between persons and Home Assistant users (one parent manages several people).

### Open Questions

- **Licence for this repository's own code (non-blocking).** Default: MIT, matching upstream. The user decides before the first public push.

---

## Planning Contract

### Key Technical Decisions

- KTD1. **The Python project lives inside the app folder `databroker_shield/`.** A shareable Home Assistant app repository has `repository.yaml` at the root and one folder per app. The app's `Dockerfile` uses `COPY rootfs /`, which only resolves if the app folder is the build context. Neither the contributor docs nor the apps-example repository state the build context, so this is an inference, to be confirmed in Slice 3. Putting the code there now avoids moving every file later.
- KTD2. **Stdlib only at runtime; Python pinned to 3.14.** The runtime uses `sqlite3`, `json`, `urllib.request`, `hashlib`, `dataclasses`, `enum` and `argparse`. The target image is `ghcr.io/home-assistant/base-python:3.14-alpine3.24-2026.11.1` (Python 3.14.10). Local development uses `/opt/homebrew/bin/python3.14` (also 3.14.10, SQLite 3.54.1), never the default `python3`, which is 3.15. `requires-python = ">=3.14,<3.15"`. Dev tools (pytest, coverage, mutmut, ruff, pylint) live in a dependency group only.
- KTD3. **One generic upstream record store.** Every upstream record is keyed by (kind, key), with kind ∈ {broker, dead_address, found_contact, left_out}. Its typed fields are serialized as canonical JSON (sorted keys, no whitespace). One diff function and one apply path serve all four kinds. Parsing into typed frozen dataclasses happens at the boundary (KTD4), so the JSON column only ever holds validated data.
- KTD4. **One normal form, decided at the parse boundary.**
  - Strings are trimmed; an empty string becomes absent.
  - `only` becomes a sorted tuple without duplicates.
  - A missing `business` becomes false.
  - Keys the parser does not know are ignored for diffing and reported as a warning with their count.
  - URLs and emails stay as upstream wrote them (trimmed); repair belongs to Slice 2.
  - `dead` is keyed by the lowercased address. `found` and `left_out` are keyed by broker id.
  - The `same` section is not stored, because upstream already bakes it into `same_as`.
- KTD5. **Fetch pinned to one commit; content hash decides "unchanged".** One request to the GitHub commits API resolves the ref to a 40-hex SHA. Both raw files are then fetched at that SHA, so they always match. Requests use HTTPS only, a 30-second timeout, a 10 MB body cap and a generic `User-Agent`. HTTP 403/429 fails the sync and shows `Retry-After` when present. The no-op rule (R2) compares the two SHA-256 hashes and a `PARSER_VERSION` constant with the last applied run, so it works the same for `--from-dir`. Bumping `PARSER_VERSION` whenever KTD4's normal form or the stored field set changes makes the next sync re-apply, instead of reporting "up to date" over stale records. A request is injectable so tests never touch the network.
- KTD6. **Sync is three pieces:**
  1. a pure parser turns bytes into a snapshot (records plus invalid ids plus warnings);
  2. a pure diff turns current state plus snapshot into a change set;
  3. a thin apply step writes it in one `BEGIN IMMEDIATE` transaction.

  Current state is read after the write lock is taken, so two concurrent syncs cannot log the same change twice.
- KTD7. **SQLite connection and schema pattern.**
  - Open with `autocommit=True`, set the PRAGMAs, and control transactions with explicit `BEGIN IMMEDIATE` / `COMMIT`. Under `autocommit=False`, Python 3.14 silently ignores `foreign_keys=ON` and rejects `journal_mode=WAL`.
  - PRAGMAs: `foreign_keys=ON`, `journal_mode=WAL`, `busy_timeout=5000`, `secure_delete=ON` (deleted personal data does not linger in free pages).
  - Tables are `STRICT`. Schema changes are an ordered list of migrations tracked by `PRAGMA user_version` (R18).
  - Timestamps are UTC ISO-8601 text from an injected clock; no default datetime adapters.
- KTD8. **No port of upstream selection logic in Slice 1.** `designated()`, dead-address filtering and `found` precedence decide where mail goes, which is Slice 6 work. Slice 1 stores their inputs raw (R1), so Slice 6 can implement them as a pure function with nothing to re-fetch. Ported code will carry upstream's MIT notice.
- KTD9. **Tests are `unittest.TestCase` classes.** pytest runs them on the Mac, and mutmut needs pytest. `python -m unittest` runs them later in the Alpine image without extra packages. Fixtures:
  - real upstream files pinned to two commits; the SHA-256 values were checked against the raw files on 2026-12-16:

    | Folder | Upstream commit | `brokers.json` SHA-256 | `more_brokers.json` SHA-256 |
    |---|---|---|---|
    | `tests/fixtures/upstream/old/` | `9d161a8953a83789b04950bcbce886b560677973` | `a1d2c5ebfa37efd28dba35c2f8df7bec634aa6454713a0d9326243196de8fb39` | `05e617d207205dbc6486b62b45cb41dc881ff7cac3fa439a0528fe277643e23a` |
    | `tests/fixtures/upstream/new/` | `e75fc42a943f09aa49124b6d1567dce327319e15` | `77acbc80ff112b10a300b78a0bcf20cab46a9c24745922810c2501491ca0da6f` | `030154f5a1c6d29b352397c082afde850749707f33f4622dd87793cf3ddfe313` |

  - small synthetic JSON built inside tests for each edge case.
- KTD10. **Identity normalization (R12):**
  - Email: exactly one `@`; local part and domain non-empty; domain IDNA-encoded, lowercased and containing a dot; local part lowercased; no provider-specific folding. The stdlib `idna` codec follows IDNA 2003 and silently maps `ß` to `ss`, so reject a domain whose encoding does not decode back to the lowercased input.
  - Phone: first remove a literal `(0)` trunk-prefix group, then drop spaces, `-`, `.`, `/` and parentheses; the result must be `+` followed by 8–15 digits (E.164).
  - Postal address: street line, postal code and city non-empty after trimming; country exactly two letters, stored uppercase. The normalized key is the four parts casefolded, with whitespace collapsed.

### High-Level Technical Design

Sync data flow (KTD5, KTD6):

```mermaid
flowchart TB
  A[CLI sync] --> B{source}
  B -->|GitHub| C[resolve ref to commit SHA]
  C --> D[fetch brokers.json and more_brokers.json at SHA]
  B -->|--from-dir| E[read both files]
  D --> F[sha256 of both bodies]
  E --> F
  F --> G[BEGIN IMMEDIATE]
  G --> H{hashes and parser version equal last applied run?}
  H -->|yes| N[rollback, print up to date, exit 0]
  H -->|no| I[pure parse to snapshot]
  I -->|structural error| X[rollback, exit 1]
  I --> J[read current records]
  J --> K[pure diff]
  K --> L[write records, change log, sync run]
  L --> M[COMMIT, print changes, counts and totals]
  C -->|network or HTTP error| X
  D -->|network, HTTP error or size cap| X
```

Upstream record lifecycle, per (kind, key) (R3, R4, R7):

```mermaid
stateDiagram-v2
  [*] --> Active: present, logged added
  Active --> Active: fields differ, logged changed
  Active --> Active: entry invalid, untouched plus warning
  Active --> Removed: absent, logged removed
  Removed --> Active: present again, logged readded
  Removed --> Removed: still absent, nothing written
```

Data model, schema version 1 (KTD3, KTD7):

```mermaid
erDiagram
  sync_run ||--o{ change_log : produces
  sync_run ||--o{ upstream_record : "first seen / last changed / removed in"
  person ||--o{ identity : has
  sync_run {
    int id
    text applied_at
    text source
    text commit_sha "null for --from-dir"
    text brokers_sha256
    text more_sha256
    int parser_version
  }
  upstream_record {
    text kind "broker, dead_address, found_contact, left_out"
    text key
    text fields "canonical JSON"
    int first_seen_run
    int last_changed_run
    int removed_run "null while active"
  }
  change_log {
    int id
    int run_id
    text kind
    text key
    text change "added, removed, readded, changed"
    text fields "field to old and new"
  }
  person {
    int id
    text display_name
    text created_at
  }
  identity {
    int id
    int person_id
    text kind "email, postal_address, phone"
    text value "canonical JSON"
    text normalized "unique per person and kind"
    text status "current, former"
    text verified_at "email only, null in Slice 1"
    text created_at
  }
```

### Output Structure

```text
LICENSE                      (licence choice: Open Questions)
NOTICE.md                    (upstream attribution, R17)
.gitignore
databroker_shield/           (Home Assistant app folder; config.yaml and Dockerfile arrive in Slice 3)
  pyproject.toml
  .python-version
  src/databroker_shield/
    __init__.py
    __main__.py
    cli.py
    upstream.py              (parse snapshot, pure)
    sync.py                  (diff, pure)
    fetch.py                 (GitHub and directory sources)
    store.py                 (connection, migrations, queries, apply)
    people.py                (identity values and person operations)
  tests/
    fixtures/upstream/NOTICE.md
    fixtures/upstream/old/{brokers.json,more_brokers.json}
    fixtures/upstream/new/{brokers.json,more_brokers.json}
    test_upstream.py  test_sync.py  test_store.py  test_fetch.py  test_people.py  test_cli.py
```

### Assumptions

- The upstream data path `src/fuck_data_brokers/data/` stays where it is. It is package data, not a documented feed; R15 keeps the repository and ref configurable, and a moved path fails loudly through R5.
- A home IP stays far below the GitHub API limit of 60 unauthenticated requests per hour; each sync uses one API request.

### Sequencing

U1 first. U2 → U3 → U4 → U5 form the sync chain. U6 needs only U1 and U4's connection and migration code; it can follow U4 directly. U7 wires everything; U8 closes the documentation.

---

## Implementation Units

### U1. Project skeleton inside the app folder

- **Goal:** a runnable, empty package in `databroker_shield/` that both test runners discover.
- **Requirements:** R16, R17; KTD1, KTD2, KTD9.
- **Dependencies:** none.
- **Files:**
  - create `databroker_shield/pyproject.toml`, `databroker_shield/.python-version`, `databroker_shield/src/databroker_shield/__init__.py`, `databroker_shield/src/databroker_shield/__main__.py`;
  - create `databroker_shield/tests/__init__.py`, `databroker_shield/tests/test_package.py`, root `.gitignore`, root `NOTICE.md`;
  - `LICENSE` waits for the Open Question.
- **Approach:**
  1. `pyproject.toml` declares no runtime dependencies and a `dev` dependency group (pytest, coverage, mutmut, ruff, pylint). Configure `[tool.mutmut]` and ruff's complexity rule (`C901`).
  2. `.gitignore` covers `*.sqlite3*`, virtual environments, caches and mutmut output.
  3. `NOTICE.md` credits upstream per R17.
- **Test scenarios:**
  - one smoke test imports `databroker_shield` and `databroker_shield.__main__`. Both runners exit with code 5 when they find no tests, so U1 needs this one test to pass its own gate.
- **Verification:** `uv run pytest` and `uv run python -m unittest discover -s tests` both run from `databroker_shield/` and report 1 test passed; `uv run python --version` prints 3.14.x.

### U2. Upstream snapshot parser

- **Goal:** a pure function from the two file bodies to a typed snapshot: records per kind, invalid broker ids with reasons, and warnings.
- **Requirements:** R1, R7; KTD3, KTD4.
- **Dependencies:** U1.
- **Files:**
  - create `databroker_shield/src/databroker_shield/upstream.py` and `databroker_shield/tests/test_upstream.py`;
  - create `databroker_shield/tests/fixtures/upstream/NOTICE.md` and the fixture folders `old/` and `new/` per KTD9.
- **Approach:**
  1. Define frozen, slotted dataclasses for the four record kinds and the snapshot.
  2. Parse the top level strictly. Parse entries one by one: an entry error records its id as invalid instead of raising.
  3. Each record can serialize itself to canonical field values for the store.
  4. Fetch the four fixture files from the raw URLs at the commits in KTD9. Check each SHA-256 before writing any count-based test, and record both commits in the fixtures' `NOTICE.md`.
- **Execution note:** implement test-first, starting from the real fixtures so messy shapes drive the parser.
- **Test scenarios:**
  - new fixture parses into 1773 broker, 16 dead_address, 19 found_contact and 20 left_out records, with no invalid ids; the old fixture into 1742, 14, 16 and 19;
  - an entry with `email: ""` and no `delete_url` yields the same record as one where both keys are missing;
  - `only: ["uk", "eu", "uk"]` normalizes to `("eu", "uk")`;
  - `business` missing equals `business: false`;
  - an entry with an unknown key `checked` parses, and the warnings count one unknown key `checked`;
  - an entry with an empty `name` or `only: "eu"` (a string) lands in the invalid set with a reason, and the rest of the snapshot parses;
  - `same_as` pointing at a missing id is stored as given and produces a warning;
  - `brokers` missing, `brokers` a list, non-JSON bytes or a truncated body each raise a parse error;
  - a dead address in mixed case is keyed lowercased.
- **Verification:** all scenarios pass; parsing the real new fixture yields the counts above.

### U3. Diff

- **Goal:** a pure function from current records plus snapshot to an ordered change set.
- **Requirements:** R3, R4, R7; KTD6.
- **Dependencies:** U2.
- **Files:** create `databroker_shield/src/databroker_shield/sync.py` and `databroker_shield/tests/test_sync.py`.
- **Approach:**
  1. Current state comes in as plain values per (kind, key): fields plus whether the record is removed.
  2. A `changed` change lists only the fields that differ, each with old and new value.
  3. Output order is deterministic (kind, then key) so logs and tests are stable.
- **Execution note:** implement test-first.
- **Test scenarios:**
  - **Covers AE2.** Diffing state built from the old fixture against the new fixture yields 32 broker `added`, 1 `removed` and 0 `changed`.
  - a record whose `email` changed yields one `changed` with only `email` old→new;
  - a record whose `same_as` goes from absent to an id yields `changed` on `same_as`;
  - a removed record present again yields `readded`, plus `changed` fields when its values also differ;
  - a removed record still absent yields nothing;
  - an invalid id that exists as active state yields nothing (no removal);
  - identical inputs yield an empty change set;
  - an empty `brokers` map against 1000 active records yields 1000 `removed` changes and nothing else.
- **Verification:** scenarios pass; the module has no imports of `sqlite3`, `urllib` or the clock.

### U4. SQLite store and apply

- **Goal:** open or create the database at schema version 1, read current upstream state, and apply a change set atomically with its sync run.
- **Requirements:** R2, R3, R5, R8, R9, R18; KTD3, KTD7.
- **Dependencies:** U3.
- **Files:** create `databroker_shield/src/databroker_shield/store.py` and `databroker_shield/tests/test_store.py`.
- **Approach:**
  1. Connection setup and the migration list follow KTD7. Migration 1 creates all tables from the data-model diagram, including `person` and `identity`, so U6 needs no second migration.
  2. CHECK constraints pin every enumerated column to its allowed values. `verified_at` must be null unless the kind is email.
  3. The sync entry point takes the write lock, checks the hash pair and parser version against the last run (KTD5), and reads state. It calls the diff, then writes records, change-log rows and the run, all in one transaction.
  4. A totals query implements R9's counting rules.
- **Patterns to follow:** KTD7; the transaction boundary in KTD6.
- **Test scenarios:**
  - a fresh file database reports `user_version` 1 and `foreign_keys` 1;
  - opening a database whose `user_version` is higher than the code knows raises and changes nothing;
  - **Covers AE1.** Applying the old fixture to an empty database writes 1742 + 14 + 16 + 19 records, as many `added` log rows and one sync run; totals are 916 / 61 / 752.
  - **Covers AE3.** Applying the same bodies again leaves every table's row count and content unchanged.
  - **Covers AE4.** Applying old, then new, then old again logs `readded` for `more-reworld-media-unify-group`.
  - the same bodies with a higher parser version are applied again; only records whose stored fields differ are logged `changed`;
  - an exception raised between record writes and commit (injected) leaves all tables unchanged;
  - two connections syncing the same new bodies one after the other produce one set of log rows; the second reports up to date;
  - the stored `fields` JSON of a record survives a round trip unchanged.
- **Verification:** scenarios pass against temporary file databases (not `:memory:`, so WAL and locking are real).

### U5. Upstream fetch

- **Goal:** produce the two file bodies plus provenance from GitHub (pinned to one commit) or from a local directory.
- **Requirements:** R5, R8, R15; KTD5.
- **Dependencies:** U1.
- **Files:** create `databroker_shield/src/databroker_shield/fetch.py` and `databroker_shield/tests/test_fetch.py`.
- **Approach:**
  1. The default repository, ref and data path are constants in this one module. The CLI can override repository and ref.
  2. HTTP goes through an injected opener; tests pass a fake that records requested URLs and returns canned responses.
  3. Validate the SHA response before using it.
- **Test scenarios:**
  - the fake returns SHA `e75fc42…` (40 hex); both raw URLs requested contain that SHA, not the ref;
  - a SHA response that is not 40 hex characters fails with a parse error;
  - HTTP 403 with `Retry-After: 120` fails, and the message contains 120;
  - HTTP 429, a timeout and a connection error each fail with a one-line reason;
  - a body larger than the cap fails without reading the rest;
  - a configured `http://` repository URL is refused before any request;
  - `--from-dir` with a missing `more_brokers.json` fails, naming the missing file;
  - provenance from `--from-dir` has no commit SHA and the directory as source.
- **Verification:** scenarios pass with no network access.

### U6. Persons and identities

- **Goal:** parse identity values and store persons and identities under R10–R14.
- **Requirements:** R10, R11, R12, R13, R14; KTD10.
- **Dependencies:** U4 (connection and schema).
- **Files:** create `databroker_shield/src/databroker_shield/people.py` and `databroker_shield/tests/test_people.py`.
- **Approach:**
  1. Value types per identity kind: one `parse` per kind returns the value or a parse error. The kind enum has exactly three members (R11).
  2. Operations: add person, list persons with identities, delete person, add identity, set identity status, delete identity.
  3. Adding an identity whose normalized value already exists for that person returns the existing one (idempotent).
- **Execution note:** implement test-first; parsing scenarios first, storage second.
- **Test scenarios:**
  - `" Anna@Example.COM "` normalizes to `anna@example.com`; `"a@b"` (no dot in the domain), `"a@@b.de"` and `"@b.de"` are rejected;
  - an internationalized domain `jürgen@müller.de` stores its domain IDNA-encoded; `a@straße.de` is rejected with a reason;
  - `"+49 (0)30 1234567"` normalizes to `+49301234567`; `"+1 (555) 010-0000"` normalizes to `+15550100000`; `"+49 30 1234567"` normalizes to `+49301234567`; `"030 1234567"` is rejected as not international; `"+12345"` is rejected as too short;
  - a postal address with country `de` is stored as `DE`; a missing city or a three-letter country is rejected;
  - a person named `"   "` is rejected; a person with only a name is stored;
  - adding the same email twice to one person returns the same identity id and stores one row;
  - the same postal address on two persons is stored twice without warning; the same email on two persons is stored with a warning;
  - status changes `current` → `former` → `current`, and repeating a status change is a no-op;
  - deleting a person removes their identities;
  - a new email identity has `verified_at` null; a direct insert of `verified_at` on a phone identity fails the CHECK constraint.
- **Verification:** scenarios pass; fixtures use invented names and example.com/example.org domains only (R16).

### U7. Command-line interface

- **Goal:** the user-facing commands `sync`, `person …` and `identity …`, with readable output and exit codes 0 (done or up to date) and 1 (nothing written).
- **Requirements:** R5, R9, R15; AE1–AE4 end to end.
- **Dependencies:** U4, U5, U6.
- **Files:** create `databroker_shield/src/databroker_shield/cli.py`, modify `databroker_shield/src/databroker_shield/__main__.py`, create `databroker_shield/tests/test_cli.py`.
- **Approach:**
  1. Use `argparse` with subcommands and a global `--db` (default `databroker-shield.sqlite3` in the working directory; Slice 3 passes `/data/…`).
  2. Sync flags: `--from-dir`, `--repo` and `--ref`.
  3. The CLI holds no business rules; it parses arguments, calls the modules and formats results. Errors print one line to stderr.
- **Test scenarios:**
  - **Covers AE1–AE4.** Calling `main([...])` on a temporary database with old, new, new and old fixture directories prints the expected counts and totals, and exits 0 every time; after the new fixture the output contains a `removed` line naming `more-reworld-media-unify-group`;
  - a directory whose `brokers.json` is truncated exits 1 with a one-line reason, and a following `sync` of the new fixture still sees the previous state;
  - `person add "Test Person"` then `identity add <id> --email test@example.com` then `person list` shows the person with one unverified email;
  - an invalid phone exits 1 with the parse reason and writes nothing.
- **Verification:** scenarios pass; `uv run python -m databroker_shield --help` lists the three command groups.

### U8. Concept and glossary update

- **Goal:** bring the German project docs in line with what Slice 1 built.
- **Requirements:** R1, KTD8.
- **Dependencies:** U7.
- **Files:** modify `docs/konzept.md`, `docs/glossar.md`.
- **Approach:**
  1. In the Konzept broker-list row, state that `brokers.json` already contains the more list. `more_brokers.json` supplies only the `dead`, `found` and `left_out` corrections.
  2. Replace the per-broker "zuletzt gesehen" with the sync-run provenance. Note that the app is planned as publishable.
  3. Add glossary entries for Abgleich/`SyncRun`, Änderungsprotokoll/`ChangeLogEntry`, Upstream-Eintrag/`UpstreamRecord` and Korrektur/`Correction`.
- **Test expectation:** none, documentation only.
- **Verification:** each new code term in `src/` that names a domain concept appears in `docs/glossar.md`.

---

## Verification Contract

All commands run from `databroker_shield/` with the pinned Python 3.14.

| Gate | Command | Applies to | Passes when |
|---|---|---|---|
| Tests (pytest) | `uv run pytest` | every unit | all green |
| Tests (stdlib runner) | `uv run python -m unittest discover -s tests` | every unit | all green, same count as pytest |
| Coverage | `uv run coverage run --branch -m pytest && uv run coverage report` | U2–U7 | ≥ 95 % branch coverage on `src/` |
| Complexity (crapper stand-in) | `uv run ruff check --select C901,E,F,B,UP` with max complexity 10 | U2–U7 | no findings |
| Duplication (dryer stand-in) | `uv run pylint --disable=all --enable=duplicate-code src` | U2–U7 | no findings |
| Mutation (mutator stand-in) | `uv run mutmut run` on `upstream.py`, `sync.py`, `people.py` | U2, U3, U6 | no surviving mutants, or each survivor justified in the commit message |

The crapper, dryer and mutator tools named by ub-mode are not installed; the stand-ins above cover the same intent.

---

## Definition of Done

- AE1–AE4 pass end to end through the CLI (U7).
- Every unit's scenarios pass under both runners, and the gates in the Verification Contract pass.
- The work is one commit per unit, in unit order. Each commit message states why, what, and how it was proven. Each commit stages files by explicit path; the untracked server-migration files remain untracked.
- No runtime dependency exists outside the standard library.
- No personal data appears in fixtures, tests or docs (R16).
- No dead code or leftovers from abandoned attempts remain in the diff.
- The action log for the run is reported at the end, as ub-mode requires.

---

## Appendix

### Sources

- Upstream: https://github.com/gary23w/f-ck_data_brokers. Files used: `src/fuck_data_brokers/data/brokers.json` and `more_brokers.json`, plus `registry.py` (`usable()`, `designated()`) for KTD8. The upstream list is rebuilt by an hourly workflow and had more than 30 commits in 30 days.
- Home Assistant apps: https://contributors.home-assistant.io/apps/ (repository, publishing, Dockerfile guides) and https://github.com/home-assistant/apps-example for KTD1.
- Base image: https://github.com/home-assistant/docker-base, release 2026.11.1, for KTD2.
- Python 3.14 `sqlite3` transaction control: https://docs.python.org/3.14/library/sqlite3.html. The `autocommit` pitfalls in KTD7 were measured on 3.14.10.

### Risks

| Risk | Mitigation |
|---|---|
| Upstream moves or renames its data path | R15 options plus R5 failure; a changed path fails loudly and writes nothing |
| A bad upstream commit empties or shrinks the list | every removal is printed by name (R9) and kept (R4); the next good snapshot re-adds it; R8 pins which commit did it; a guard comes with unattended sync in Slice 5 |
| Upstream recomputes `same_as` on every build, producing churn that is not a real-world change | logged like any other field change; Slice 6 reviews contact-relevant changes before sending |
| SQLite in the base image differs from the inferred 3.54.1 | Slice 3 smoke check prints `sqlite3.sqlite_version`; Slice 1 uses no feature newer than STRICT tables (3.37) |
| Upstream logic and our later Slice 6 port drift apart | KTD8 keeps raw inputs; the Slice 6 port cites the upstream commit it mirrors |
