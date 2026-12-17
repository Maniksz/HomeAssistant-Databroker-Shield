---
title: Legal Regions per Person (Slice 1b) - Plan
type: feat
date: 2026-12-17
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Legal Regions per Person (Slice 1b) - Plan

## Goal Capsule

- **Objective:** For each protected person, the user can see which data brokers a request should go to and which law each request can cite, based on the legal regions the person lives in, without the tool assuming a country or citing a law that does not apply.
- **Means:** sync upstream's law table alongside the broker list, store legal regions per person, and compute applicability in one pure function (KTD1, KTD3, KTD6).
- **Authority:** the user's messages beat this plan. Inside the plan, Requirements (R) win on behaviour, Key Technical Decisions (KTD) win on mechanism, and units follow both. `docs/konzept.md` holds product intent for later slices.
- **Execution profile:** `ce-work`, strictly ub-mode: data shape first, failing test first, pure core, one small commit per unit with why, what and proof. Stage files by explicit path only.
- **Stop conditions:** stop and ask when work would send mail, open a mailbox, add a runtime dependency, execute or import upstream code, or touch the untracked server-migration files in the repo root. Also stop when upstream `laws.py` no longer parses as literals at the pinned fixture commits.
- **Who finishes:** Claude implements via `ce-work` on top of branch `feat/slice-1-broker-sync`. The user reviews. Nothing is pushed without the user asking.

---

## Product Contract

### Summary

Every sync also loads upstream's table of places and laws from the same commit, read as data and never executed. A person gets one or more legal regions from that place list. A pure function answers, for one person, which brokers apply and on which legal basis, and the CLI shows the result.

### Problem Frame

Slice 1 stores brokers and persons but treats every broker as relevant to every person and has no notion of law. 220 of 1,773 upstream brokers only hold data on people in certain places (`only`), and the right to deletion differs by place: the GDPR in the EU, CCPA in California, no general right in many US states. Without legal regions a later letter step would write to the wrong brokers or cite the wrong law.

### Key Decisions

- **Legal region, not country, several per person, no default.** (session-settled: user-directed — chosen over one country per person: US privacy law is per state and the EU is one bloc.) Governs R6, R7.
- **Region vocabulary and law names come from upstream, synced.** (session-settled: user-directed — chosen over our own maintained law table: upstream maintains verified citations, deadlines and regulators and updates them with the broker list.) Governs R1, R2, R6.
- **Never a guessed law.** A region without a usable statute gets a voluntary basis; a region no longer listed upstream gets an explicit unknown basis. (session-settled: user-approved — chosen over mapping such regions to the nearest statute.) Governs R13.
- **`us_other` is voluntary.** Upstream gives it its own law key but cites no statute. (session-settled: user-approved — chosen over treating every non-`policy` key as statutory.) Governs R13.
- **A person without a region gets no requests, and the tool says so.** (session-settled: user-approved — chosen over making a region mandatory at person creation, which would break Slice 1 data.) Governs R16.

### Requirements

**Law table sync**

- R1. Each sync loads upstream `src/fuck_data_brokers/laws.py` from the same commit as the broker files and reads its places and laws as data; upstream code is never imported or executed.
- R2. A `laws.py` whose required tables are missing, not plain literals, wrongly shaped or inconsistent fails the whole sync with a one-line reason naming the table, and nothing is written.
- R3. Places and laws are stored like broker records: added, changed, removed and readded show up in the change log and the sync output, and a removed place is marked, never deleted.
- R4. A sync where only `laws.py` changed is applied. A sync whose three files equal the last applied sync is "Up to date". The first sync on a database from Slice 1 is applied even when the broker files are unchanged.
- R5. A broker entry with an explicitly empty `only` list is treated as invalid (warned about, kept as stored), so it never applies to everyone.

**Legal regions per person**

- R6. A person can hold one or more legal regions, each a code from the current synced place list. No region is assigned by default.
- R7. Adding a code that is not in the current place list is rejected with a hint to list the codes or to sync first; adding a region the person already holds changes nothing.
- R8. A region can be removed from a person even when upstream no longer lists it; removing a region the person does not hold is an error.
- R9. Deleting a person deletes their regions.
- R10. The CLI lists the available regions with label and law name, shows each person's regions, flags persons without regions and regions no longer listed upstream, and the sync warns once per such orphaned assignment.

**Applicability**

- R11. For a person, a broker applies when it is active, not an alias, not left out, and its `only` is absent or shares a region with the person. Platform accounts and business-data entries are reported apart from the main list.
- R12. Each applicable broker carries its legal bases: one per distinct law key from the matching regions, naming the law and the regions it came from, ordered by region code.
- R13. A basis is `statutory`, `voluntary` or `unknown_region`. `voluntary` covers law key `policy`, `us_other`, and a date-gated law outside its effective window; `unknown_region` covers a region no longer listed upstream.
- R14. Date-gated laws decide by the local date of the place, and a sync warns when upstream's date logic in `laws.py` differs from the logic our gate table mirrors.
- R15. Dead-address and found-contact corrections never change whether a broker applies.
- R16. A person without regions gets no brokers, and the result states that reason instead of an empty list.

**Publishing**

- R17. Fixtures copy upstream `laws.py` unmodified and are credited in the fixture `NOTICE.md`; tests use invented persons only.

### Acceptance Examples

- AE1. Covers R4, R3. **Given** a database synced from the old broker files with the old `laws.py`, **when** syncing the same old broker files with the new `laws.py`, **then** the sync is applied with zero broker changes and reports `added  place  philippines` and `added  law  ph_dpa`.
- AE2. Covers R11, R12. **Given** a person with regions `eu` and `california`, **then** a broker without `only` carries bases `ccpa` and `gdpr`, a broker with `only: ["eu"]` carries only `gdpr`, and a broker with `only: ["uk"]` does not apply.
- AE3. Covers R11. **Given** a person with region `uk`, **then** `ca-1175` (Acxiom LLC, no `only`) applies once and its alias `more-acxiom` (`only: ["uk"]`) does not appear.
- AE4. Covers R13, R14. **Given** a person with region `paraguay`, **then** on 2027-11-26 (Paraguay local date) the basis is `voluntary`, and on 2027-11-27 it is `statutory` with law key `ley_7593`.
- AE5. Covers R10, R13. **Given** a person with region `eu`, **when** a sync applies a `laws.py` without `eu`, **then** the sync warns about that person, `person list` marks `eu` as no longer listed, and the person's bases from `eu` are `unknown_region`.

### Scope Boundaries

- No mail, letters, deadlines or regulator routing in use; the synced `LAW_TEXT`, `REGULATOR` and `DEADLINE_DAYS` are stored for Slice 6 but not read.
- No user interface or Home Assistant entities in this slice.
- No region derived from the postal address.
- Not built: a three-level basis (`statutory` with full deletion versus partial rights such as access only). It needs rights data per law (full deletion versus access only) that upstream's law table does not carry; the KTD7 gates encode timing only. Revisit when the letter step shows a need.
- Not built: automatic removal of orphaned regions. Stored assignments stay until the user removes them, matching how removed upstream records stay stored.

### Deferred to Follow-Up Work

- Dashboard split for the UI slices: status and progress as native Home Assistant entities on standard cards, forms on the Ingress page styled like Home Assistant.
- US states with laws enacted in 2026 (Alabama, Louisiana, Oklahoma, Vermont) arrive when upstream adds their codes; until then those residents use `us_other`.
- California's Delete Act platform (DROP) as an alternative channel for `california`, in the letter slice.

### Open Questions

None blocking. Norway, Iceland and Liechtenstein use `eu` (upstream's label for `eu` names them); places absent from the list use `other`.

---

## Planning Contract

### Key Technical Decisions

- KTD1. **Read `laws.py` with `ast.parse` and `ast.literal_eval` on top-level assignments only.** Required names: `PLACES`, `LAW_NAME`, `LAW_TEXT`, `REGULATOR`, `DEADLINE_DAYS`; every other name is ignored. Checks: place codes match `[a-z][a-z_]*`, `PLACES` values are pairs of non-blank strings, every law key in `PLACES` exists in each of the four law tables, deadlines are positive integers. Any `SyntaxError`, `ValueError`, `TypeError`, `RecursionError`, `MemoryError` or decode error becomes the existing `ParseError` with the table name. The parser rejects a body over `MAX_LAWS_BYTES` (512 KiB; upstream's file is about 105 KB) with `ParseError` before `ast.parse`, because parse memory grows far faster than the body and `read_from_dir` applies no cap. (session-settled: user-directed — chosen over our own maintained table: self-updating and upstream-verified; a format change fails the whole sync and the last good state stays.)
- KTD2. **`laws.py` is a third fetched file at the same commit SHA.** Its path is `src/fuck_data_brokers/laws.py`, one level above the data path. `--from-dir` expects a flat directory with all three files; a missing `laws.py` is fatal, consistent with R2.
- KTD3. **Places and laws are two new record kinds in the existing store.** `place` (key = code; fields label, law) and `law` (key = law key; fields name, text, regulator name, regulator route, deadline days). They reuse the pure diff, the change log and removal marking (R3). SQLite cannot alter the CHECK lists on `upstream_record.kind` and `change_log.kind`, so migration 2 rebuilds both tables inside its transaction and keeps their rows and foreign keys.
- KTD4. **The no-op key includes the SHA-256 of `laws.py`.** Migration 2 adds `sync_run.laws_sha256`, NULL on old rows, so the first sync after the upgrade differs from the last run and is applied (R4). `PARSER_VERSION` stays 1: broker parsing does not change in a way that alters stored fields.
- KTD5. **An explicitly empty `only` makes the entry invalid** with reason "field 'only' lists no region". Upstream writes `[]` when all of an entry's places dropped out of its place list, which upstream reads as "nobody", while absent `only` means "everyone". The same holds for a list whose items are all blank after trimming, which today normalises to `()` and so to "everyone". Marking it invalid reuses the Slice 1 rule (warned, kept as stored) without changing the stored form of 1,553 unrestricted brokers.
- KTD6. **Applicability is a pure module, `applicability.py`.** Input: a person's regions, the current stored records, and today's UTC instant. Output: a result with applicable brokers and their bases, separate platform and business lists, and a reason when nothing applies (R16). Exclusion follows upstream parity: removed, `same_as` aliases (the canonical entry's `only` decides) and `left_out` keys. The classification of alias, left-out, platform and broker moves out of `sync.count_totals` into one shared function, so totals and applicability cannot drift.
- KTD7. **Our own gate table mirrors upstream's date logic.** Three rows: `ley_7593` before 2027-11-27 at UTC-3 replaces its law key with `policy`, as upstream's `applicable` does, so no basis names a law not yet in force and it merges with other `policy` regions under R12; `dpdp` before 2027-05-13 at UTC+5:30 and `me_pdpl` from 2027-03-19 at UTC+1 keep their law key and only become `voluntary`, as upstream changes only their request text. (session-settled: user-approved, 2026-12-17 — chosen over swapping them to `policy` as well: the key keeps the right regulator and deadline; the letter slice must not quote a gated law's text while its basis is voluntary.) The local date is the UTC instant plus the gate's offset. The module also holds the SHA-256 of `ast.dump` of upstream's `applicable` and `request_text` functions at the fixture commit; the law parser returns a warning when the synced file's functions hash differently (R14). This is the only hand-kept legal data, and the warning says when to review it.
- KTD8. **The `voluntary` rule is one set:** law key `policy`, law key `us_other`, and a gate outside its window. Everything else with a known place is `statutory`.
- KTD9. **Regions are stored in `person_region`** (person id, code, added at; primary key person and code; cascade on person delete). The code is not a foreign key to `upstream_record`, because an assignment must survive its place being removed (R8, R10). Adding validates against active `place` records; removing validates shape only.
- KTD10. **CLI shape mirrors `identity`:** `region list` (codes with label and law name), `region add PERSON CODE`, `region remove PERSON CODE`, and `person brokers PERSON` printing the applicability result with a count line. Upstream labels and law names pass through the existing `_shown` escaping. Error precedence: unknown person, then empty place list ("run sync first"), then unknown code.

### High-Level Technical Design

Sync with the law table, then applicability for one person:

```mermaid
flowchart TB
  F[fetch: brokers.json, more_brokers.json, laws.py at one SHA] --> P1[upstream.parse_snapshot]
  F --> P2[lawtable.parse: literal tables to place and law records]
  P2 -->|format error| X[ParseError, exit 1, nothing written]
  P1 --> S[store.sync_upstream]
  P2 --> S
  S --> K{run key incl. laws sha equals last run?}
  K -->|yes| U[Up to date]
  K -->|no| D[sync.diff over broker, correction, place, law records]
  D --> W[write changes, sync_run with laws sha]
  W --> O[warn per person region whose place is removed]
```

Basis decision per matching region (directional):

```mermaid
flowchart TB
  R[region code of the person] --> A{active place record?}
  A -->|no| UR[unknown_region]
  A -->|yes| L[law key of the place]
  L --> V{policy or us_other?}
  V -->|yes| VO[voluntary]
  V -->|no| G{gate for this law key?}
  G -->|no| ST[statutory]
  G -->|yes| W{local date inside window?}
  W -->|yes| ST
  W -->|no| VO
```

### Assumptions

- Upstream keeps `laws.py` as top-level literal assignments; both fixture commits (`9d161a8`, `e75fc42`) satisfy every check in KTD1.
- No published broker entry carries `only: []` today; KTD5 covers the case before it happens.
- A person's "today" for gates is derived from the injected clock; the CLI passes the real time.

### Sequencing

U1, U2 and U3 are independent. U4 needs U1–U3. U5 needs U4. U6 needs U2 and U4's record shapes. U7 needs U4–U6. U8 comes last.

---

## Implementation Units

### U1. Empty `only` is invalid

- **Goal:** an entry whose `only` is an empty list is reported invalid and kept as stored (R5, KTD5).
- **Requirements:** R5.
- **Dependencies:** none.
- **Files:** modify `databroker_shield/src/databroker_shield/upstream.py` and `databroker_shield/tests/test_upstream.py`.
- **Approach:** an `only` given as a list with no non-blank item after trimming (`[]` or `["  "]`) is invalid with reason "field 'only' lists no region"; absent or null stays unrestricted; a list with at least one non-blank item drops blank items as today.
- **Execution note:** failing test first.
- **Test scenarios:**
  - an entry with `"only": []` lands in `invalid` with reason "field 'only' lists no region";
  - an entry without `only`, with `"only": null`, and with `"only": ["eu"]` parse as before;
  - an entry with `"only": ["  "]` is invalid with the same reason (today it silently means everyone); `["eu", " "]` still parses to `("eu",)`.
- **Verification:** both runners green; the stored fields of fixture brokers are unchanged (no field-change rows when re-syncing the old fixture after this unit).

### U2. Law table parser

- **Goal:** parse a `laws.py` body into `place` and `law` records plus warnings, or raise `ParseError` (R1, R2, R14).
- **Requirements:** R1, R2, R14, R17; KTD1, KTD3, KTD7.
- **Dependencies:** none.
- **Files:** create `databroker_shield/src/databroker_shield/lawtable.py` and `databroker_shield/tests/test_lawtable.py`; modify `databroker_shield/src/databroker_shield/upstream.py` (two new `RecordKind` members and record types); add `databroker_shield/tests/fixtures/upstream/old/laws.py` and `databroker_shield/tests/fixtures/upstream/new/laws.py` copied unmodified from commits `9d161a8` and `e75fc42`; update `databroker_shield/tests/fixtures/upstream/NOTICE.md` and `databroker_shield/pyproject.toml`.
- **Approach:**
  1. Parse the body as a module without executing it, collect top-level assignments by name, evaluate only the required names as literals.
  2. Check shapes and cross-table integrity per KTD1; each failure names the table.
  3. Emit one `place` record per code and one `law` record per law key.
  4. Reject a body over `MAX_LAWS_BYTES` before parsing.
  5. Hash the two date-logic functions and compare with the constant from KTD7; a mismatch or a missing function adds a warning.
- **Execution note:** test-first. Fixture files are data: tests read them as bytes and never import them. Exclude `tests/fixtures/` from ruff, formatting and coverage in `databroker_shield/pyproject.toml` so the unmodified upstream copies are not linted or rewritten.
- **Patterns to follow:** `upstream.parse_snapshot` for the result shape and error messages; frozen, slotted, keyword-only record dataclasses with `fields()`.
- **Test scenarios:**
  - the new fixture yields 69 places and 63 laws, `california` has law `ccpa`, and `philippines` exists; the old fixture yields 68 places without `philippines`;
  - neither fixture produces a date-logic warning;
  - a body where `applicable` returns something else for Paraguay produces the date-logic warning;
  - a missing `LAW_NAME` fails with a message naming `LAW_NAME`;
  - `PLACES` built by a comprehension, or a `LAW_TEXT` value joined with `+`, fails as not a literal;
  - a place whose law key is missing from `REGULATOR` fails, naming both;
  - a place code `New-Jersey` fails the code shape check; a deadline of `0` fails;
  - an extra top-level name such as `NOTICE_DAYS` is ignored;
  - a body that is not valid UTF-8, or not valid Python, fails with `ParseError`, never another exception type;
  - a body one byte over `MAX_LAWS_BYTES` fails with `ParseError` naming `laws.py` without being parsed; both fixture files are below the cap;
  - the module body is never executed: a body whose top level would raise at import still parses when the required literals are valid.
- **Verification:** scenarios pass; mutation testing on `lawtable.py` leaves no unjustified survivors.

### U3. Fetch the third file

- **Goal:** both fetch paths return the `laws.py` body with the two broker files (KTD2).
- **Requirements:** R1, R2.
- **Dependencies:** none. The `laws.py` path constant lives in `fetch.py` next to the other file names.
- **Files:** modify `databroker_shield/src/databroker_shield/fetch.py` and `databroker_shield/tests/test_fetch.py`.
- **Approach:** add `laws_body` to `FetchedFiles`; `fetch_from_github` makes a third request at the resolved SHA under `src/fuck_data_brokers/`; `read_from_dir` reads `laws.py` from the same flat directory. Any failure aborts the whole fetch as today.
- **Patterns to follow:** existing `_get` and `_read_file` helpers and error messages.
- **Test scenarios:**
  - a GitHub fetch requests `laws.py` at the same SHA as the broker files, with the correct path;
  - an HTTP error on `laws.py` raises `FetchError` and returns nothing;
  - `read_from_dir` on a fixture directory returns all three bodies;
  - `read_from_dir` on a directory without `laws.py` raises `FetchError` naming the file.
- **Verification:** both runners green; existing fetch tests updated, not deleted.

### U4. Store: migration 2 and syncing laws

- **Goal:** places and laws sync atomically with brokers, the run key covers `laws.py`, and persons can hold regions in storage (R3, R4, R9).
- **Requirements:** R3, R4, R9, R10 (orphan detection data); KTD3, KTD4, KTD9.
- **Dependencies:** U1, U2, U3.
- **Files:** modify `databroker_shield/src/databroker_shield/store.py`, `databroker_shield/src/databroker_shield/sync.py` (diff covers the new kinds) and `databroker_shield/tests/test_store.py`.
- **Approach:**
  1. Migration 2: rebuild `upstream_record` and `change_log` with the widened kind CHECK, copy rows, keep foreign keys; add `sync_run.laws_sha256`; create `person_region`.
  2. `sync_upstream` takes the laws body, parses it before the transaction, and adds the laws hash to the run key.
  3. The result carries the orphaned assignments: person regions whose place is removed after this sync.
- **Execution note:** write the v1-to-v2 upgrade test first, with seeded broker, change-log and person rows.
- **Patterns to follow:** the `_MIGRATIONS` tuple, `transaction()`, STRICT tables, UTC ISO timestamps.
- **Test scenarios:**
  - Covers AE1. old brokers with old laws, then old brokers with new laws: applied, zero broker changes, place `philippines` and law `ph_dpa` added;
  - three identical files twice: second sync is "Up to date" and writes nothing;
  - a v1 database with one applied sync is migrated, keeps its rows, and the next sync with the same broker files is applied;
  - a `laws.py` parse failure writes nothing, including no `sync_run` row;
  - a place removed upstream is marked removed and readded later, with change-log rows;
  - Covers AE5. a person holding `eu` and a sync whose laws lack `eu`: the result lists that orphaned assignment;
  - deleting a person deletes their `person_region` rows;
  - a database newer than migration 2 is still refused.
- **Verification:** both runners green; `TABLES` and schema version in tests reflect version 2.

### U5. Regions on persons

- **Goal:** add, remove and list a person's legal regions (R6–R10).
- **Requirements:** R6, R7, R8, R10; KTD9.
- **Dependencies:** U4.
- **Files:** modify `databroker_shield/src/databroker_shield/people.py` and `databroker_shield/tests/test_people.py`.
- **Approach:** a region code value type parsed at the boundary (trimmed, lowercased, shape-checked); add validates against active `place` records and is idempotent; remove validates shape only and errors when the person does not hold the code; `list_persons` returns each person's regions marked listed or no longer listed.
- **Patterns to follow:** `add_identity` (idempotent add returning whether it was created), `_require_one` and `LookupError` messages, `InvalidValue` for bad input.
- **Test scenarios:**
  - ` EU ` is stored as `eu` for an existing person after a sync;
  - adding `eu` twice stores one row and reports it existed;
  - adding before any sync fails with the "run sync first" message; adding `germany` after a sync fails naming the code;
  - adding to an unknown person fails with the person error before any region check;
  - removing an orphaned code works; removing a code the person does not hold fails with `person N has no region 'x'`;
  - a person with `eu` and `california` lists both in code order, and an orphaned one is marked.
- **Verification:** scenarios pass; mutation testing on the new region code leaves no unjustified survivors.

### U6. Applicability

- **Goal:** the pure function from KTD6 with bases per R12–R16.
- **Requirements:** R11, R12, R13, R14, R15, R16; KTD6, KTD7, KTD8.
- **Dependencies:** U2 (record kinds), U4 (stored record shape).
- **Files:** create `databroker_shield/src/databroker_shield/applicability.py` and `databroker_shield/tests/test_applicability.py`; modify `databroker_shield/src/databroker_shield/sync.py` to use the shared classification in `count_totals`.
- **Approach:** classify active broker records once, match `only` against the person's regions, resolve each matching region to a basis per KTD7 and KTD8, dedupe by law key keeping region codes, order by region code.
- **Execution note:** test-first, table-driven over in-memory stored records; no database.
- **Test scenarios:**
  - Covers AE2. person `{eu, california}`: unrestricted broker gets `ccpa` and `gdpr`; `only: ["eu"]` gets `gdpr`; `only: ["uk"]` does not apply;
  - Covers AE3. person `{uk}` gets `ca-1175` once and never `more-acxiom`;
  - a removed broker and a `left_out` broker do not apply; when the `left_out` record is itself removed, the broker applies again;
  - a broker whose only email is listed as dead still applies;
  - `app-*` entries and business entries appear only in their own lists;
  - person `{belize, other}` gets one `policy` basis naming both regions;
  - person `{us_other}` gets `voluntary`;
  - Covers AE4. person `{paraguay}` is `voluntary` with law key `policy` at 2027-11-27 02:59 UTC and `statutory` with law key `ley_7593` at 03:00 UTC; person `{paraguay, other}` before that instant gets one `policy` basis naming both regions;
  - person `{india}` is `voluntary` before 2027-05-13 local and `statutory` from then; person `{montenegro}` is `statutory` before 2027-03-19 local and `voluntary` from then;
  - Covers AE5. an orphaned region yields `unknown_region`;
  - a person without regions gets the "no regions" reason and no brokers;
  - totals from `count_totals` are unchanged on both fixtures after the classification moves.
- **Verification:** scenarios pass; mutation testing on `applicability.py` leaves no unjustified survivors.

### U7. Command line

- **Goal:** expose regions and applicability through the CLI (KTD10).
- **Requirements:** R7, R8, R10, R11, R16; KTD10.
- **Dependencies:** U4, U5, U6.
- **Files:** modify `databroker_shield/src/databroker_shield/cli.py` and `databroker_shield/tests/test_cli.py` (all `--from-dir` call sites gain `laws.py`).
- **Approach:** add the `region` command group and `person brokers`; `person list` prints regions and flags; `sync` prints one warning per orphaned assignment and the law-table warnings; every upstream-derived string goes through `_shown`.
- **Patterns to follow:** the `identity` group, `_EXPECTED_ERRORS`, `_Env` injection of clock and streams.
- **Test scenarios:**
  - `region list` after a sync shows `eu` with its label and `gdpr` law name;
  - `region add` then `person list` shows the region; a person without region is flagged;
  - `region add` before sync exits 1 with "run sync first";
  - `person brokers` for `{eu}` prints one line per broker with its bases and a count line; for a person without region it prints the reason and exits 0;
  - Covers AE5. a sync that removes `eu` prints the orphan warning identifying the person by ID only (every Home Assistant admin can read the sync log);
  - a `--from-dir` directory without `laws.py` exits 1 with the file named, and the database is unchanged;
  - an upstream place label containing a control character is shown escaped.
- **Verification:** AE1–AE5 pass end to end through the CLI or store; both runners green.

### U8. Concept and glossary

- **Goal:** the docs describe legal regions, the synced law table and the dashboard split.
- **Requirements:** R17.
- **Dependencies:** U7.
- **Files:** modify `docs/konzept.md`, `docs/glossar.md` and `NOTICE.md` at the repository root (credit `laws.py`).
- **Approach:** add glossary entries for Rechtsregion (`legal region`), Rechtsgrundlage (`legal basis`) with its three values, and Ortsliste (`place list`); add the legal-region slice to the slice table; record the dashboard split under the UI slices.
- **Test expectation:** none -- documentation only.
- **Verification:** every code term in the new glossary rows exists in the code.

---

## Verification Contract

All commands run from `databroker_shield/` with the pinned Python 3.14.

| Gate | Command | Applies to | Passes when |
|---|---|---|---|
| Tests (pytest) | `uv run pytest` | every unit | all green |
| Tests (stdlib runner) | `uv run python -m unittest discover -s tests` | every unit | all green, same count as pytest |
| Coverage | `uv run coverage run --branch -m pytest && uv run coverage report` | U1–U7 | at least 95 % branch coverage on `src/` |
| Lint and complexity | `uv run ruff check src tests` and `uv run ruff format --check src tests` | U1–U7 | no findings |
| Duplication | `uv run pylint --disable=all --enable=duplicate-code src` | U1–U7 | 10.00/10 |
| Mutation | `uv run mutmut run` with `lawtable.py`, `applicability.py`, `people.py`, `upstream.py`, `sync.py` in scope | U1, U2, U5, U6 | no surviving mutants, or each survivor justified in the commit message |
| Smoke | `sync --from-dir` on both fixtures into a scratch database, then `region add` and `person brokers` | U7 | AE1 and AE2 visible in the output |

---

## Definition of Done

- AE1–AE5 pass.
- Every unit's scenarios pass under both runners, and every gate in the Verification Contract passes.
- One commit per unit, in unit order, each stating why, what and the proof, each staging files by explicit path; the untracked server-migration files stay untracked; nothing is pushed.
- Upstream code is never imported or executed, in code or tests.
- No runtime dependency outside the standard library; no personal data in fixtures, tests or docs.
- No dead code or leftovers from abandoned attempts remain in the diff.
- The action log for the run is reported at the end, as ub-mode requires.

---

## Appendix

### Sources

- Upstream `src/fuck_data_brokers/laws.py` (`PLACES`, `LAW_NAME`, `LAW_TEXT`, `REGULATOR`, `DEADLINE_DAYS`, `applicable`, `request_text`), `registry.py` (`only` filtered to `PLACES`, empty list possible) and `roster.py` (one place per person, aliases and left-out entries dropped), read at commit `e75fc42` of gary23w/f-ck_data_brokers (MIT).
- EEA Joint Committee Decision 154/2018: the GDPR applies in Norway, Iceland and Liechtenstein, which upstream's `eu` label reflects.
- Chile Law 21.719 takes effect 2027-10-15 with no upstream gate; it needs no gate row until upstream adds one.
- Slice 1 plan: `docs/plans/2026-12-16-2300-feat-broker-sync-data-model-plan.md` (store, parser and CLI patterns this plan extends).

### Risks

| Risk | Mitigation |
|---|---|
| Upstream refactors `laws.py` away from literals and every sync fails | R2 keeps the last good state; the error names the table; the fix is a parser change in one module |
| Upstream adds a new date gate in code | KTD7's fingerprint warning on every sync until the gate table is reviewed |
| The table rebuild in migration 2 loses rows | upgrade test with seeded rows in every rebuilt table runs before the migration code is written |
| US state laws drift ahead of upstream codes | residents use `us_other` (voluntary) until upstream adds codes; recorded under Deferred |
