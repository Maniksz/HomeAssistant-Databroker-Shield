---
title: Home Assistant App Packaging (Slice 3) - Plan
type: feat
date: 2026-12-17
deepened: 2026-12-17
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Home Assistant App Packaging (Slice 3) - Plan

## Goal Capsule

- **Objective:** A Home Assistant user can install databroker-shield as a local app, start it, and read in its log that the broker list stays current and the work mailbox is checked for broker mail, without running a command. This makes the concept's checkable state "App startet in HA" reachable.
- **Means:** the existing uv project folder becomes the app folder (KTD1), with an image built on a pinned `base-python` without installing packages (KTD2). A new `serve` command runs sync and scan in an unattended loop and prints one status block per cycle (KTD5, KTD7, KTD8).
- **Authority:** the user's messages beat this plan. Inside the plan, Requirements (R) win on behaviour, Key Technical Decisions (KTD) win on mechanism, and units follow both. `docs/konzept.md` holds product intent for later slices.
- **Execution profile:** `ce-work`, strictly ub-mode: data shape first, failing test first, pure core with a thin I/O shell, one small commit per unit with why, what and proof. Stage files by explicit path only. U4 and U5 are mostly packaging; prove them by the packaging contract test and the Docker smoke run rather than unit coverage.
- **Stop conditions:** stop and ask when work would:
  - send mail, or send an IMAP command outside Slice 2's R6;
  - open a port, enable Ingress, host network, or any Home Assistant or Supervisor API access;
  - install a package at build or run time, or add a runtime dependency;
  - put a real mailbox address, a real password or household data anywhere in the repository;
  - pick a licence for the repository;
  - touch the untracked server-migration files in the repo root, or push.
- **Who finishes:** Claude implements U1–U6 via `ce-work` on branch `feat/slice-1-broker-sync`, including the local Docker smoke run. The user performs the install into the Home Assistant VM by following `docs/installation.md` (human steps listed in Definition of Done). Nothing is pushed without the user asking.

---

## Product Contract

### Summary

The repository becomes a Home Assistant app repository whose one app is the existing `databroker_shield/` folder, with a `config.yaml`, a Dockerfile on a pinned Python base image, an AppArmor profile and German documentation. Inside the container, a new `serve` command reads the app options once, then runs a cycle at start and again every `interval_hours`: a broker sync, then the inbox scan when a mailbox is configured. Each cycle prints one short status block to the app log. A German install guide walks the user through copying the folder into `local_apps`, entering the app password and checking the log and security rating.

### Problem Frame

Slices 1, 1b and 2 work only as a command line run by hand on a developer machine. The concept's platform is a Home Assistant app in the HA OS VM, and its goal is that nobody has to look after the app once it runs. Until the code runs inside Home Assistant on its own schedule, the broker list goes stale and broker mail is never checked unless someone types a command. Slice 3 closes that gap without any user interface: the log tab is the only window, so the log has to say what happened in a few lines and stay small over months. Gmail deletes spam after 30 days, so an unattended scan has to run at least weekly to see broker mail that lands there.

### Key Decisions

- **A Home Assistant app, not a custom integration.** (session-settled: user-directed — chosen over a HACS integration first: like AdGuard, it runs inside HA in its own Docker image; an integration comes only if needed.) Governs R1.
- **Installed locally first, but publishable as its own app repository from day one.** (session-settled: user-directed — chosen over a private-only build: others should be able to add the repository, so no household data, no country defaults in code and a configurable upstream source.) Governs R1, R5.
- **The app password lives only in the app options.** (session-settled: user-approved — chosen over encrypting it in the database: the key would sit on the same disk.) Governs R12.
- **The first build-out covers only EU and US legal regions.** (session-settled: user-directed — chosen over all regions at once: effort per law.) It limits requests, which this slice does not send. The scan records evidence regardless of region, and no option presets a region (R5).
- **Stdlib-only Python 3.14 runtime, English code, German docs.** (session-settled: user-directed — chosen over other languages or third-party runtime dependencies: HA app constraints and publishability.) Governs R2, R14.

### Requirements

**Packaging**

- R1. The repository is a valid Home Assistant app repository: `repository.yaml` at the root and one app folder that installs by copying it into the `local_apps` share. No file in it holds household data or a personal maintainer address.
- R2. The image builds from a pinned `ghcr.io/home-assistant/base-python` 3.14 tag for `amd64` only, installs no package at build or run time, and contains the runtime package but no tests, dev tools or virtual environment.
- R3. The app maps no port, uses no host network and requests no Home Assistant or Supervisor API, and ships its own AppArmor profile, so its security rating is 8.
- R4. Everything the app keeps lives under `/data`, with the database at `/data/databroker-shield.sqlite3`. The app writes no temp or log files; its log is stdout and stderr only.

**Options**

- R5. The options are `interval_hours` (1 to 168, default 24), `upstream_repo` and `upstream_ref` (defaulting to the upstream project), and the mailbox keys of Slice 2, with the password as type `password`. No option presets a person, region or mailbox.
- R6. The options are read once at start. A malformed option stops the app with one line that names the key and the rule, never the value.
- R7. The mailbox counts as configured when any of `mailbox_host`, `mailbox_user`, `mailbox_password` or `mailbox_address` is set; Slice 2's settings rules then apply in full. When none is set, every cycle reports the scan as skipped because no mailbox is configured.

**Unattended run**

- R8. The app runs a cycle at start and then `interval_hours` after each cycle ends. A cycle is a broker sync, then the inbox scan when the mailbox is configured.
- R9. A failed step logs one line naming the failure and the loop continues. When the sync fails, the scan still runs against the stored broker list. When the mailbox is configured but no sync has ever succeeded, the scan is reported as waiting for the first sync; R7's "skipped" takes precedence when no mailbox is configured.
- R10. A database written by a newer version, or an error the code does not expect at start, stops the app with one line and a non-zero exit, so Home Assistant shows it as stopped. An unexpected error inside a cycle marks that step failed as `unexpected <Class>` and the loop continues, so one odd mail or answer cannot halt the app on every restart. No traceback is printed. (Narrowed during the lfg run on 2026-12-17, following the plan review's recommendation; the user may revert it.)
- R11. Each cycle prints one status block: its start time, the sync outcome as counts (never one line per change), the scan counts per folder role, one line per new or widened evidence row, and the time of the next cycle. Every line is escaped so upstream or server text cannot add lines or control codes, and a cycle prints at most 20 warning lines plus a count of the rest. The block never prints the mailbox address, user or password, and names persons only by ID.
- R12. The password appears in no log line, database file or exception output on any `serve` path, extending Slice 2's R3. The container's start command never reads the options, so the password never becomes an argument or environment variable.
- R13. Stopping the app at any moment leaves the database consistent, and the app stops within Home Assistant's stop timeout.

**Documentation**

- R14. German documentation explains the options, every status and error line, and the install steps a human performs; concept, glossary and README describe Slice 3 as built.

### Acceptance Examples

- AE1. Covers R4, R8, R11, R12. **Given** a fresh `/data` whose options point the mailbox at a fake TLS IMAP server and the upstream at a fake GitHub serving the `new` fixture, with an invented sentinel password, **when** the container starts, **then** the first status block shows the sync as applied with counts, the scan counts for `main` and `junk`, and a new `strong` row for the fixture broker. The sentinel is in neither the log nor any file under `/data` other than `options.json`, SQLite's side files included.
- AE2. Covers R7, R9. **Given** a configured mailbox and an unreachable upstream on a fresh `/data`, **when** the container starts, **then** the status block shows the sync as failed with one line and the scan as waiting for the first sync. **Given** options without any mailbox key and an unreachable upstream, **then** the sync fails and the scan is reported as skipped because no mailbox is configured. The app keeps running in both cases, and a later cycle with a reachable upstream applies the sync.
- AE3. Covers R6, R10. **Given** `interval_hours: 0`, or a password containing a space, or a database at a newer schema version, **when** the container starts, **then** it exits non-zero after one line that names the key or the schema problem, and the value is not shown.
- AE4. Covers R1, R3. **Given** the app folder copied into `local_apps` on the HA VM, **when** the user installs and starts it, **then** the Log tab shows the first status block and the Info tab shows security rating 8. This example is checked by the user.

### Scope Boundaries

- No Ingress page (Slice 4), no sensors, notifications or `homeassistant_api` (Slice 5), no sending (Slice 6).
- No `aarch64` image, no prebuilt published image (`image:` key), no CI builder or linter workflow, no icon or logo.
- Persons, identities and regions cannot be managed from Home Assistant in this slice; the scan's evidence is keyed by the mailbox address and needs no person.
- Considered and not built:
  - A SIGTERM handler. Python's default action ends the process at once when s6 passes on the stop signal, and R13 already holds through atomic syncs and per-batch scan commits. Revisit if the smoke run or HA ever reports a stop as a crash.
  - A short retry while the first sync keeps failing. The status block says the scan waits for the first sync, and a restart retries at once. Revisit if fresh installs regularly start offline.
  - `match(...)` schema patterns for `upstream_repo` and `upstream_ref`. The start-time parse (R6) owns that rule; a second copy in YAML would drift.
  - A cap on evidence lines per cycle. Evidence rows are bounded by brokers × sender domains × two roles, and only new or widened rows print.
  - A persisted last-cycle time. Running a cycle at every start is idempotent and costs four GitHub requests and one mailbox read.
  - A `backup_pre` checkpoint or `backup: cold`. Cold backups restart the app every night; the per-cycle connection leaves no WAL file during the sleep (KTD9).
  - An environment default for `--db`, so that a `docker exec` CLI call reaches `/data`. Hand use inside the container is out of scope until Slice 4; DOCS.md names the `--db` flag instead.
  - A watchdog. Without a port there is nothing to probe; a start-time fatal error halts the container (R10), which Home Assistant shows.

#### Deferred to Follow-Up Work

- A licence file and a maintainer line in `repository.yaml`; the user decides both before the repository is published.
- Publishing: a remote, an `image:` key, the HA builder workflow and `aarch64`, plus icon and logo.
- Slice 4 replaces the "no person management in HA" gap and adds Ingress; rating 8 then comes from Ingress (+2) in place of "no exposure" (+2).
- Slice 5 adds sensors over the Core API on top of this loop's results.
- Slice 6 must not send a request to a contact address that an unattended sync changed until a human has seen the change; from this slice on, syncs apply upstream changes without review.

---

## Planning Contract

### Key Technical Decisions

- KTD1. **The existing uv project `databroker_shield/` is the app folder, and `repository.yaml` sits at the repo root.** The Supervisor builds with the app folder as the Docker build context, so the source must live inside it; this folder already holds `src/databroker_shield`, the tests and the tooling. A separate `app/` folder would need a copy step that drifts from the source. This needed no bake-off: it is the only layout that keeps the source inside the build context without copying. Implements R1.
- KTD2. **The Dockerfile follows the template: `ARG BUILD_FROM` with the pinned default `ghcr.io/home-assistant/base-python:3.14-alpine3.24-2026.11.1`, then `FROM ${BUILD_FROM}`.** It copies `src/databroker_shield` to `/opt/databroker_shield/databroker_shield` and sets `PYTHONPATH`, `PYTHONUNBUFFERED=1` and `PYTHONDONTWRITEBYTECODE=1`. `pip install .` would download the `uv_build` backend, and the package needs nothing but the standard library, so nothing is installed. Unbuffered output keeps the log in order under s6; no bytecode files means nothing is written outside `/data`. A `.dockerignore` excludes everything except `src/` and the Dockerfile. The Dockerfile sets no `SSL_CERT_*` variable, so the smoke run's trust override (KTD11) can never reach production. The tag's amd64 manifest was checked on 2026-12-17, and `build.yaml` is deprecated. Implements R2, R4.
- KTD3. **The process is the image's exec-form `CMD`: `/usr/bin/with-contenv /usr/local/bin/python3 -m databroker_shield --db /data/databroker-shield.sqlite3 serve --options /data/options.json`, with `init: false` and the base image's `/init` left as the entrypoint.** The docs allow `CMD` for one program. HA's s6-overlay guide says s6 may start the `CMD` with a minimal environment and a `PATH` without `/usr/local/bin`; `with-contenv` restores the image `ENV` and any `docker -e` variable (KTD2's `PYTHONPATH` and unbuffered output, KTD11's `SSL_CERT_FILE`), and the absolute interpreter path removes the dependence on `PATH`. The implementer confirms both paths inside the pinned image before writing the `CMD`. Any exit of `serve` then ends the container with that exit code, so a fatal error stops the app (R10) without a `finish` script. The template's legacy `services.d` pair was rejected: its `finish` restarts the service on exit 0 and on every death by signal (256), so an out-of-memory kill would loop through a fresh cycle (four GitHub requests and a mailbox login) every few seconds. The newer `s6-rc.d` format only pays off once there is a second process. Nothing in the start path calls `bashio::config`, so the password stays out of arguments, the environment and bashio's debug log. Implements R10, R12, R13.
- KTD4. **`settings.py` gains one parse of the whole options file into `AppOptions`: interval, an `Upstream` (repo and ref) and `MailboxSettings | None`.** It reuses the `_Reader` messages, so no error shows a value. `fetch` keeps ownership of the repo and ref rules but exposes them as pure yes-or-no checks; `settings` words the error by key (`upstream_repo`, `upstream_ref`), because `fetch`'s own `FetchError` text shows the value. The mailbox section is one shared parse that returns `MailboxSettings` or `None`, and it is `None` exactly when R7's four keys are all absent. `parse_options` and `load_options` keep their Slice 2 behaviour and messages for `scan --options`, and the new `parse_app_options` adds interval and upstream on top of the shared mailbox parse. The key names are Slice 2's, which closes that plan's "provisional" assumption. Implements R5, R6, R7.
- KTD5. **A new `service.py` holds the cycle: a pure `CycleReport`, a thin `run_cycle` shell and a `serve` loop with an injected clock and sleep.** The report is a sum type per step:
  - sync: applied or up to date, with source, commit, counts per change type, totals and warnings; or failed, with one line;
  - scan: done, with counts and reported rows; skipped, because no mailbox is configured; waiting for the first sync; or failed, with one line.

  The mailbox check comes first (R9), so `scan.run` only ever receives real `MailboxSettings`. A failed per-cycle `store.connect` fails both steps with its one line. `run_cycle` opens the database, runs `store.sync_upstream` with `fetch` and then `scan.run`, and closes the database, reusing the opener and IMAP factory injection `cli.main` already has. A new public `report.py` owns all output wording shared between the CLI and the status block:
  - the escaping (today's `_shown`);
  - the evidence line and the totals line;
  - the count line per change kind (today inside `cli._change_lines`);
  - the warning, invalid-entry and orphaned-region lines (today inline in `cli._sync`);
  - the per-role scan counts line (today inline in `cli._scan`).

  `cli` keeps only its per-change lines. One owner keeps the duplicate-code gate green and the DOCS.md quotes true for both outputs. Implements R8, R9, R11.
- KTD6. **`serve` owns its error boundary; `cli.main` dispatches it before opening its shared connection and outside `_EXPECTED_ERRORS`.** `main`'s catch prints the message of any `ValueError` or `LookupError`, and its connection would live for the whole loop, keeping a `-wal` file during the sleep (KTD9). Inside `serve`, errors split by when they happen:
  - At start: `SettingsError`, `SchemaTooNewError` and `sqlite3.Error` from the first `store.connect` (which migrates) print one line and exit 1, before the loop starts.
  - Per step: `FetchError`, `ParseError`, `MailboxError` and `sqlite3.Error` become a failed step with their existing one-line message, and the loop continues. A new `scan.NoBrokersError`, a subclass of `LookupError` so `cli`'s existing catch still holds, becomes "waiting for the first sync". A plain `KeyError` from a bug is not caught this way.
  - Any other `Exception` ends `serve` with `error: unexpected <ExceptionClass>; the app stops` and exit 1, without the message or a traceback, because unknown text could carry a secret. `BaseException` (signals, `SystemExit`) keeps its own exit semantics.

  Implements R9, R10, R12.
- KTD7. **The schedule is a cycle at start, then a sleep of `interval_hours` after each cycle ends.** Nothing is persisted (see Scope Boundaries). The upper bound of 168 hours keeps the scan inside Gmail's 30-day spam window, and the HA schema `int(1,168)` mirrors the code's parse. Implements R5, R8.
- KTD8. **The status block prints counts, not changes.** The first sync of the fixture prints 1,968 per-change lines through `_sync`, and its warnings repeat on every run because `store._result` reports the snapshot's warnings each time. The block therefore shows one line per change kind with counts per type, totals, the number of invalid entries and warnings, and the warnings themselves only when the sync was applied, at most 20 of them. Upstream warning text embeds raw JSON keys and field names, and `fetch` failure lines carry server text, so the whole block passes through the escaping before it is printed. Orphaned regions are printed as person IDs, as `_sync` does today. Evidence rows use the existing evidence line. Implements R11.
- KTD9. **Backups stay `hot` (the default), and each cycle opens and closes its own database connection.** Closing the last connection checkpoints and removes the `-wal` file, so during the sleep `/data` holds one consistent database file. `backup_exclude` is left out because the app writes no cache. Implements R4, R13.
  - **Conflict call-out:** the docs-derived rule "caches excluded via `backup_exclude`" has nothing to apply to yet. A backup that overlaps a running cycle could still copy the database and its WAL at different moments; the cycle is short, and the risk is recorded.
- KTD10. **`apparmor.txt` keeps the template's shape: a parent profile named after the slug for s6, and a child profile that confines Python.** The parent is the template's s6 part, including its bare `file,` rule, plus an exec transition from the Python interpreter into the child (`cx`). The interpreter path is confirmed inside the built image first, because the base image builds Python into `/usr/local`. A flat profile would run Python under the parent's `file,` and confine no file access at all. The child holds only:
  - map and read rules for the interpreter, `/usr/local/lib/**` and the shared libraries Python loads;
  - read access to `/opt/databroker_shield/**`, `/etc/ssl/**`, `/etc/resolv.conf` and `/etc/hosts`;
  - `/data/** rwk`, because SQLite locks its files;
  - `network inet stream`, `network inet6 stream`, `network inet dgram` and `network inet6 dgram`, because DNS needs UDP and the host may resolve to IPv6, while raw and packet sockets stay denied;
  - receiving signals from s6, as in the template.

  The rating is 5 + 2 (no Ingress, no host network, no mapped port) + 1 (own profile) = 8. Implements R3, R4.
  - **Conflict call-out:** Docker Desktop on the dev Mac runs without AppArmor, so the profile and the rating can only be checked in Home Assistant by the user. The install guide covers complain mode and the audit log, and a fallback: without `apparmor.txt` the app still starts, at rating 7.
- KTD11. **Local verification is a hermetic Docker smoke run, separate from pytest and unittest.** A sidecar container from the same image runs two TLS fakes on one Docker network, with the app folder's `tests/` and `scripts/` bind-mounted read-only from the working tree, so the image itself keeps no test code (R2, KTD2): the Slice 2 fake IMAP server and a small fake GitHub that serves the `new` fixture. The fake GitHub serves the commit and raw-file URLs under the network aliases `api.github.com` and `raw.githubusercontent.com`. A throwaway CA is generated in a scratch directory outside the repo at smoke time. It reaches the app container through `SSL_CERT_FILE`, the standard OpenSSL variable that `ssl.create_default_context` reads, and `SSL_CERT_DIR` points at an empty directory, so no public CA is trusted. TLS checks stay on, and no code changes. The network is created with `--internal`, so a stopped fake can never fall through to the real GitHub. The run uses `--platform linux/amd64` on the arm64 Mac and `--log-opt max-size` so the smoke itself stays bounded. Cleanup of containers, network and scratch directory runs from an exit trap on every path, failure and interrupt included, because the scratch directory holds the CA key and the sentinel. Implements R2, R4, R12, R13 and AE1–AE3.
- KTD12. **The app version in `config.yaml` equals the `pyproject.toml` version, starting at `0.1.0`, and a packaging contract test pins it.** The same test pins the other config facts R1–R5 depend on, so a stray `ports:` or `ingress:` key fails a test, not a review. Implements R1, R2, R3, R5.
- KTD13. **The human copies a clean tree made with `git archive` of the app folder, never the working folder.** The working folder holds a 58 MB `.venv` and `mutants/`, which `.dockerignore` keeps out of the image but not out of a Samba copy. Implements R1.

### High-Level Technical Design

Runtime inside Home Assistant:

```mermaid
flowchart TB
  SUP[Supervisor] -->|writes at start| OPT[/data/options.json/]
  SUP -->|starts container, parent AppArmor profile| S6[s6-overlay /init]
  S6 -->|CMD, child profile| SRV[python3 -m databroker_shield serve]
  SRV -->|read once| OPT
  SRV -->|connect per cycle| DB[(/data/databroker-shield.sqlite3)]
  SRV -->|HTTPS| GH[GitHub: upstream repo and ref]
  SRV -->|IMAPS, read-only| MB[Work mailbox]
  SRV -->|status block| LOG[stdout: HA Log tab]
  SRV -. any exit ends the container with its code .-> SUP
```

The `serve` lifecycle:

```mermaid
flowchart TB
  A[start] --> B{options parse}
  B -->|error| X[one line, exit 1]
  B -->|ok| C{open and migrate database}
  C -->|schema too new or sqlite error| X
  C -->|ok, close| D[cycle: open database]
  D --> E[sync from upstream]
  E -->|applied, up to date or failed| F{mailbox configured?}
  F -->|no| G[scan skipped]
  F -->|yes| H{any broker synced?}
  H -->|no| I[scan waits for first sync]
  H -->|yes| J[scan: done or failed]
  G --> K[close database, print status block]
  I --> K
  J --> K
  K --> L[sleep interval_hours]
  L --> D
  E -.->|unexpected exception| Y[unexpected ClassName, exit 1]
  J -.->|unexpected exception| Y
```

The smoke topology (KTD11): one user-defined Docker network holds the app container and the fakes sidecar. The sidecar answers as `imap.test` on 993 and as `api.github.com` and `raw.githubusercontent.com` on 443, all with certificates signed by the throwaway CA that the app container trusts through `SSL_CERT_FILE`.

### Output Structure

```text
repository.yaml
databroker_shield/
  config.yaml
  Dockerfile
  .dockerignore
  apparmor.txt
  DOCS.md
  README.md
  CHANGELOG.md
  translations/en.yaml
  translations/de.yaml
  scripts/docker_smoke.sh
  scripts/smoke_fakes.py
  src/databroker_shield/service.py
  src/databroker_shield/report.py
  tests/test_service.py
  tests/test_app_package.py
docs/installation.md
```

### Assumptions

- Optional schema keys the user leaves empty are absent from `/data/options.json`; an empty string or `null` is treated the same way by `_Reader`, so any of the three works.
- `password?` is a valid optional password type; the docs list `password` with the generic `?` suffix.
- The Samba share for local apps is named `local_apps`, as the testing guide and the concept say; older installs may still show `addons`. The install guide names both.
- HA OS keeps app logs in a size-limited journal, so a log that grows by a few lines per cycle stays bounded without log files of our own.
- The pinned base image ships a Python 3.14 patch release at or above 3.14.10 with the `imaplib` fix that Slice 2's assumptions rely on; the smoke run prints the version.
- Home Assistant's default stop timeout of 10 seconds is enough, because the process ends on the first signal.
- Under s6-overlay v3, the `CMD` may start with a minimal environment; `with-contenv` (KTD3) gives it the image's `ENV` either way. The process receives the stop signal from `/init`, and its exit code becomes the container's exit code. The smoke run checks all three (U5).
- The Mac can build and run `linux/amd64` images under emulation; a slow smoke run is acceptable.
- Live upstream content is never part of a test; the smoke run's fake GitHub serves the committed `new` fixture.

### Sequencing

U1 first. U2 needs U1. U3 needs U2. U4 needs U3 for the command its `CMD` starts. U5 needs U4. U6 comes last and documents what U1–U5 built.

---

## Implementation Units

### U1. App options parsed at the boundary

- **Goal:** one parse of the options file into `AppOptions`, with the mailbox optional (KTD4).
- **Requirements:** R5, R6, R7, R12; KTD4.
- **Dependencies:** none.
- **Files:** modify `databroker_shield/src/databroker_shield/settings.py` and `databroker_shield/src/databroker_shield/fetch.py`; modify `databroker_shield/tests/test_settings.py` and `databroker_shield/tests/test_fetch.py`.
- **Approach:**
  1. Expose `fetch`'s repo and ref rules as pure yes-or-no checks that `_validate_repo` and `_validate_ref` keep using, so their messages do not change.
  2. Split the mailbox part of `parse_options` into a shared parse that returns `MailboxSettings` or `None` per R7; `parse_options` keeps raising its Slice 2 messages when the result is `None`.
  3. Add `AppOptions` and `Upstream` as frozen, slotted, keyword-only dataclasses, and `parse_app_options`, which reads interval and upstream through `_Reader` and the mailbox through the shared parse.
- **Execution note:** write the sentinel scenarios first, then the shape tests.
- **Patterns to follow:** `_Reader` and its key-only messages; `_json_or_marker`, which raises outside the `except` clause.
- **Test scenarios:**
  - An options body with only `interval_hours`, `upstream_repo`, `upstream_ref` and `mailbox_port: 993` yields an interval of 24 hours, the default upstream and no mailbox.
  - A body with all mailbox keys yields the same `MailboxSettings` as Slice 2's parse.
  - Only `mailbox_password` set fails, naming `mailbox_user`; the message, `repr` and `args` hold no part of the sentinel.
  - `interval_hours` of `0`, `169`, `"24"` and `true` each fail, naming `interval_hours`; `1` and `168` pass.
  - `upstream_repo` of `x`, `x/y/z`, `https://github.com/x/y` and `../x` each fail, naming `upstream_repo` and the rule, and the message does not contain the value; `upstream_ref` of `..` fails the same way.
  - A missing `interval_hours`, `upstream_repo` or `upstream_ref` fails, naming the key, because the schema always supplies them.
  - Every existing `test_settings` and `test_fetch` scenario passes unchanged, including `scan --options` on a body without mailbox keys.
- **Verification:** both runners green; mutation testing on `settings.py` leaves no unjustified survivors.

### U2. The cycle and its status block

- **Goal:** the pure cycle report, its text, and the shell that runs one cycle and the loop (KTD5, KTD6, KTD7, KTD8, KTD9).
- **Requirements:** R8, R9, R10, R11, R12, R13; KTD5–KTD9.
- **Dependencies:** U1.
- **Files:** create `databroker_shield/src/databroker_shield/service.py`, `databroker_shield/src/databroker_shield/report.py` and `databroker_shield/tests/test_service.py`; modify `databroker_shield/src/databroker_shield/cli.py` to import the moved wording, and `databroker_shield/src/databroker_shield/scan.py` for `NoBrokersError`.
- **Approach:**
  1. Move the shared wording listed in KTD5 from `cli.py` into public functions in `report.py`; `cli`'s `sync` and `scan` output stays byte for byte the same.
  2. Raise `scan.NoBrokersError` in place of the plain `LookupError` (KTD6).
  3. Define the report shape per KTD5, so that "scan done" cannot exist without counts and "failed" cannot exist without its line.
  4. Write the pure text function from a report and the next cycle time, per KTD8 and R11.
  5. Write `run_cycle` (connection per cycle, KTD9) and `serve` with injected clock, sleep, opener and IMAP factory; tests stop the loop through the injected sleep.
- **Execution note:** test-first against the `new` fixture served by an injected opener and the loopback fake IMAP server; no network.
- **Patterns to follow:** `cli.main`'s injection of `opener`, `clock` and `imap_factory`; `store.sync_upstream`'s I/O before the transaction; `scan.run`'s refusal before reading settings.
- **Test scenarios:**
  - Covers AE1. A first cycle with the fake opener and a fake IMAP server holding a fixture broker mail reports the sync as applied, counts per role, and one new `strong` row; the text has one counts line per change kind and no per-change line.
  - A second cycle reports the sync as up to date, no evidence lines, and no warning text.
  - Covers AE2. With no mailbox and an opener that raises, the sync fails with `fetch`'s one line, the scan is reported as skipped, and the IMAP factory is never called.
  - Covers AE2. With a configured mailbox, an opener that raises and no stored brokers, the scan is reported as waiting for the first sync; with stored brokers it still runs.
  - A refused login reports the scan as failed with "login refused by the mail server" and the loop continues to the next sleep.
  - An IMAP factory that raises `RuntimeError`, `ValueError` or `KeyError` whose text contains the sentinel ends `serve` with `error: unexpected <ExceptionClass>; the app stops` and a non-zero result; neither the text nor stderr holds the message.
  - A `KeyError` raised inside the scan stops `serve` as unexpected; it is never reported as waiting for the first sync.
  - A database that cannot be opened during a cycle fails both steps with the database line, and the loop continues.
  - A warning and a fetch failure whose text contains `\n` and `\x1b` each print escaped on one line; an applied sync with 25 warnings prints 20 and a line counting the other 5.
  - The injected sleep receives `interval_hours` in seconds after each cycle, and the status block's next-cycle time is the cycle end plus the interval.
  - After a cycle returns, the database has no `-wal` file.
  - On every path above, the sentinel password and the invented mailbox address and user appear neither in the text nor in any database file.
  - A broker name with a control character prints escaped in the evidence line.
- **Verification:** both runners green; mutation testing on `service.py` and `report.py` leaves no unjustified survivors; branch coverage stays at the Verification Contract bar.

### U3. The `serve` command

- **Goal:** expose the loop on the command line with start-time checks and exit codes (KTD6).
- **Requirements:** R6, R10, R12; KTD6.
- **Dependencies:** U2.
- **Files:** modify `databroker_shield/src/databroker_shield/cli.py` and `databroker_shield/tests/test_cli.py`.
- **Approach:** add `serve --options PATH` (default `/data/options.json`). `main` dispatches it before its `store.connect` block and outside `_EXPECTED_ERRORS` (KTD6). `serve` parses the options, opens and migrates the database once, closes it, and hands over to `service.serve`. Start-time failures print `error: <message>` and return 1.
- **Execution note:** write the leak tests first, running each start-time exit path with the sentinel password.
- **Patterns to follow:** `_EXPECTED_ERRORS`, `_Env` injection; `scan --options` keeps the settings out of argparse defaults.
- **Test scenarios:**
  - Covers AE3. `interval_hours: 0` returns 1 with one line naming `interval_hours`, and the database file is never created.
  - Covers AE3. A password with a space returns 1 with the Slice 2 rule message and without the sentinel.
  - Covers AE3. A database whose `user_version` is above the current schema returns 1 with the `SchemaTooNewError` line.
  - A missing options file returns 1 with the file name only.
  - An `upstream_repo` of `x/y/z` returns 1 naming `upstream_repo`, without the value.
  - With valid options, `serve` runs one cycle through the injected sleep and prints the status block to the injected stdout.
- **Verification:** both runners green; the sentinel appears in no stdout, stderr or database file on any `serve` path.

### U4. App folder, image and AppArmor profile

- **Goal:** turn `databroker_shield/` into an installable app folder and the repo into an app repository (KTD1, KTD2, KTD3, KTD10, KTD12).
- **Requirements:** R1, R2, R3, R4, R5; KTD1–KTD3, KTD10, KTD12.
- **Dependencies:** U3.
- **Files:**
  - create `repository.yaml`;
  - create `databroker_shield/config.yaml`, `databroker_shield/Dockerfile`, `databroker_shield/.dockerignore` and `databroker_shield/apparmor.txt`;
  - create `databroker_shield/translations/en.yaml` and `databroker_shield/translations/de.yaml`;
  - create `databroker_shield/README.md` and `databroker_shield/CHANGELOG.md`;
  - create `databroker_shield/tests/test_app_package.py`;
  - modify `databroker_shield/pyproject.toml` only if the packaging test needs a path setting.
- **Approach:**
  1. `repository.yaml` carries `name` only: no URL until a remote exists, and no maintainer address (Deferred to Follow-Up Work).
  2. `config.yaml` sets `name`, quoted `version`, `slug: databroker_shield`, `description`, `arch: [amd64]` and `init: false`, plus `options` and `schema` per R5. It sets no `ports`, `host_network`, `ingress`, `homeassistant_api`, `hassio_api`, `map` or `image`.
  3. The Dockerfile and `.dockerignore` follow KTD2 and KTD3.
  4. The profile follows KTD10. Confirm the interpreter path inside the built image before writing its transition rule.
  5. The translations name and describe each option in English and German, without values.
- **Execution note:** mostly packaging. Write the contract test first; the image is proven in U5.
- **Patterns to follow:** `home-assistant/apps-example` (`example/config.yaml`, `example/Dockerfile`, `example/apparmor.txt`, `example/translations/en.yaml`); the template's labels. Its `rootfs/etc/services.d` scripts are deliberately not copied (KTD3).
- **Test scenarios:** the contract test reads the files as text, because the standard library has no YAML parser, and checks:
  - the `config.yaml` version equals the `pyproject.toml` version;
  - `arch` lists only `amd64`, and `init` is `false`;
  - none of `ports`, `host_network`, `ingress`, `homeassistant_api`, `hassio_api`, `auth_api`, `docker_api`, `full_access`, `privileged`, `map` or `image` appears as a key;
  - `mailbox_password` has schema type `password?`, and every option key in `config.yaml` is one that `settings` reads;
  - the Dockerfile's `BUILD_FROM` default matches `base-python:3.14-alpine3.24-` followed by a date tag, and the Dockerfile has no `pip`, `apk add`, `ENTRYPOINT`, `bashio` or `SSL_CERT_`;
  - the Dockerfile's `CMD` is in exec form, starts with `with-contenv` followed by an absolute interpreter path, runs `databroker_shield` with `--db /data/` and `serve`, and passes no option value;
  - `apparmor.txt` has exactly one top-level `profile` line, named `databroker_shield`, and one child profile; the child contains no bare `file,` and no bare `network,`;
  - `.dockerignore` keeps `tests`, `scripts`, `.venv` and `mutants` out;
  - `repository.yaml` has a `name` and no `@`.
- **Verification:** both runners green with the contract test.

### U5. Docker smoke run

- **Goal:** prove the image starts, runs a cycle against TLS fakes and stops cleanly on the dev Mac (KTD11).
- **Requirements:** R2, R4, R8, R9, R10, R11, R12, R13; AE1, AE2, AE3; KTD11.
- **Dependencies:** U4.
- **Files:**
  - create `databroker_shield/scripts/smoke_fakes.py` and `databroker_shield/scripts/docker_smoke.sh`;
  - modify `databroker_shield/tests/imap_fake.py` to accept an optional server-side TLS context and an optional bind host and port, defaulting to today's `127.0.0.1` and an ephemeral port so the unit tests do not change;
  - modify `databroker_shield/tests/test_scan.py` with one scenario for the TLS path.
- **Approach:**
  1. `smoke_fakes.py` serves the fake IMAP server with fixture mails and a fake GitHub with the `new` fixture, both over TLS, using `tests/imap_fake.py` and `http.server`.
  2. `docker_smoke.sh` works only in a scratch directory outside the repo:
     - registers its cleanup in an exit trap first (KTD11);
     - generates the CA and server certificates with SANs for `imap.test`, `api.github.com` and `raw.githubusercontent.com`;
     - writes the fake `options.json` with an invented sentinel password;
     - creates the `--internal` network, starts the sidecar with `tests/`, `scripts/` and the scratch certificate directory bind-mounted read-only, the fakes bound to `0.0.0.0` on 993 and 443, and starts the app container with `SSL_CERT_FILE` and an empty `SSL_CERT_DIR`.
  3. The script asserts on `docker logs`, `docker diff` and the files in the mounted `/data`.
- **Execution note:** packaging verification; run it after every change to U4's files and before U6. The smoke is a separate gate, not part of the pytest or unittest count.
- **Test scenarios:**
  - Covers AE1. The first status block shows the sync applied, counts for `main` and `junk`, and a new `strong` row for the fixture broker.
  - Covers AE1. The sentinel is absent from `docker logs` and, searched as bytes, from every file under the mounted `/data` except `options.json`, SQLite's side files included.
  - Covers AE2. On a fresh `/data` with the mailbox configured and the fake GitHub stopped, the block shows the sync failed and the scan waiting for the first sync; with mailbox keys removed, it shows the sync failed and the scan skipped.
  - After the fake GitHub starts again and the app restarts, the sync is applied.
  - Covers AE3. `interval_hours: 0` makes the container exit non-zero after one line.
  - `docker stop` ends the container within 10 seconds; a restart prints a second block with the sync up to date and no new rows.
  - `docker diff` on the app container shows no change outside `/run` and `/tmp`, and `/tmp` is empty. `/data` holds only the options file and the database, with no `-wal` during the sleep.
  - The image holds no `tests`, `.venv` or `mutants` path, and `python3 --version` inside it prints 3.14.
- **Verification:** `docker_smoke.sh` exits 0 and leaves no container, network or scratch file behind, also when an assertion fails or the run is interrupted.

### U6. German documentation and concept

- **Goal:** document the app for its users and the install for the human step; bring concept, glossary and README up to date (R14).
- **Requirements:** R14; KTD10, KTD13.
- **Dependencies:** U5.
- **Files:** create `databroker_shield/DOCS.md` and `docs/installation.md`; modify `docs/konzept.md`, `docs/glossar.md` and `README.md`.
- **Approach:**
  1. `DOCS.md` (German, shown in the app's Documentation tab):
     - each option, with "interval at most weekly" and a note that the Gmail app password is entered without spaces;
     - an example status block, with the meaning of each step outcome;
     - each fixed error line from `imap_client._Failure` and `fetch`, with likely causes;
     - that switching `upstream_repo` marks brokers removed until it is switched back;
     - the `--db /data/databroker-shield.sqlite3` flag for hand use inside the container;
     - where else the app password is visible (Configuration tab in YAML mode, backups), with the advice from the Risks table.
  2. `docs/installation.md` (German), the human steps in order:
     - build the clean tree with `git archive` (KTD13);
     - copy it into the `local_apps` share (or `addons` on older installs) through the Samba or SSH app;
     - open **Einstellungen > Apps > App installieren**, run **Nach Updates suchen** and install from **Lokale Apps**;
     - enter the mailbox host, user and Gmail app password on the Configuration tab;
     - start the app, read the first status block in the Log tab, and check the security rating 8 on the Info tab;
     - rebuild after an update;
     - if AppArmor blocks something: switch to complain mode, read `journalctl _TRANSPORT="audit" -g 'apparmor="ALLOWED"'`, and use the fallback without the profile (KTD10).
  3. Concept:
     - mark Slice 3 as built;
     - state that rating 8 comes from "no exposure" now and from Ingress from Slice 4 on;
     - move the scheduled scan from Slice 5's column to Slice 3, keeping sensors and notifications in Slice 5;
     - note under "Vorgaben" that `backup_exclude` applies once caches exist.
  4. Glossary: add App-Optionen (`AppOptions`, `Upstream`), Zyklus (`run_cycle`, `CycleReport`), Statusblock and Dauerbetrieb (`serve`).
  5. README: replace "Noch kein Code" with the state and a link to the install guide.
- **Test expectation:** none -- documentation only.
- **Verification:** every code name in the new glossary rows exists in the code; every error line DOCS.md quotes matches the code's text.

---

## Verification Contract

All commands run from `databroker_shield/` with the pinned Python 3.14, except the smoke run.

| Gate | Command | Applies to | Passes when |
|---|---|---|---|
| Tests (pytest) | `uv run pytest -q` | every unit | all green |
| Tests (stdlib runner) | `uv run python -m unittest discover -s tests` | every unit | all green, same count as pytest |
| Coverage | `uv run coverage run -m pytest && uv run coverage report` | U1–U3 | at least 95 % branch coverage on `src/` |
| Lint and format | `uv run ruff check src tests scripts` and `uv run ruff format --check src tests scripts` | U1–U5 | no findings |
| Duplication | `uv run pylint --disable=all --enable=duplicate-code src` | U1–U3 | 10.00/10 |
| Mutation | `uv run mutmut run` with `settings.py`, `service.py` and `report.py` in scope | U1–U2 | no surviving mutants, or each survivor justified in the commit message |
| Secret leak | the U1–U3 sentinel tests and the U5 log and `/data` checks | U1–U3, U5 | sentinel absent from every output, error and file |
| Packaging contract | `tests/test_app_package.py` under both runners | U4 | green |
| Docker smoke | `scripts/docker_smoke.sh` on the dev Mac | U5, re-run after U6 | exits 0 and cleans up |
| In Home Assistant | the user follows `docs/installation.md` | after U6 | AE4: Log tab shows a status block; Info tab shows rating 8 |

---

## Definition of Done

- AE1–AE3 pass in the Docker smoke run, and AE1 and AE2 also pass in-process in `tests/test_service.py`.
- Every unit's scenarios pass under both runners, and every automated gate in the Verification Contract passes.
- No test or smoke run contacts a real mail server or GitHub; every mailbox address and password in the repository is invented, and certificates and keys exist only in the scratch directory during a smoke run.
- One commit per unit, in unit order, each stating why, what and the proof, each staging files by explicit path. The untracked server-migration files stay untracked, and nothing is pushed.
- No runtime dependency outside the standard library, and no package installed in the image.
- No dead code or leftovers from abandoned attempts remain in the diff; the smoke run leaves no container, network or image tag other than `local/databroker-shield`.
- The action log for the run is reported at the end, as ub-mode requires.
- Human steps, done by the user and not by the implementation:
  - create the clean copy and put it into `local_apps` on the HA VM;
  - install the app from **Lokale Apps** and enter the Gmail app password in the Configuration tab;
  - start the app and confirm the first status block in the Log tab and security rating 8 on the Info tab (AE4);
  - if AppArmor denies access, follow the complain-mode steps and report the denied lines;
  - choose a licence and a maintainer line before the repository is published.

---

## Appendix

### Sources

- Home Assistant app docs, read 2026-12-17: configuration reference (`init`, `backup`, `backup_exclude`, `apparmor`, schema keys), security rating (start 5; own AppArmor +1; no Ingress, no host network and no mapped port +2), security guide (AppArmor template and complain-mode debugging), testing (copy into `local_apps`, `ha apps rebuild --force local_<slug>`), Dockerfile guide (`build.yaml` deprecated; `BUILD_FROM` needs a default since Supervisor 2026.04.0), s6-overlay guide (`init: false`, no own `ENTRYPOINT`), options guide (types, `?` suffix, options written at each start), repository guide (`repository.yaml` needs only `name`): https://contributors.home-assistant.io/apps/.
- Template `home-assistant/apps-example`, branch `main`: `repository.yaml`, `example/config.yaml`, `example/Dockerfile`, `example/apparmor.txt`, `example/rootfs/etc/services.d/example/{run,finish}`, `example/translations/en.yaml`: https://github.com/home-assistant/apps-example.
- `home-assistant/docker-base`: Alpine base with s6-overlay 3.2.3.2, bashio 0.20.0, `ENTRYPOINT ["/init"]`, ca-certificates; Python built into `/usr/local`; release 2026.11.1. The amd64 manifest of `ghcr.io/home-assistant/base-python:3.14-alpine3.24-2026.11.1` was confirmed with `docker manifest inspect`.
- Repository facts: `cli.main` opens one connection per call and catches `_EXPECTED_ERRORS`; `settings._Reader` treats empty, null and missing alike; `fetch._validate_repo` and `_validate_ref` own the upstream rules; `store.connect` uses WAL and `secure_delete`, and closing the connection removes the `-wal` file; the first `sync` of the `new` fixture prints 1,968 change lines; `databroker_shield/` holds an untracked `.venv` and `mutants/`.
- Dev Mac: Docker 29.10.1 on arm64 without AppArmor in `SecurityOptions`.
- Slice 2 plan: `docs/plans/2026-12-17-0142-feat-inbox-scan-plan.md` (settings keys, sentinel tests, fake IMAP server, the weekly-scan constraint).

### Risks

| Risk | Mitigation |
|---|---|
| The AppArmor profile denies something only in HA, so the app fails there after passing locally | TCP and UDP over IPv4 and IPv6 plus library rules in the child profile (KTD10); complain-mode steps and a no-profile fallback in the install guide |
| The password is visible outside the app: an HA admin sees it in the Configuration tab's YAML mode and through the Supervisor API, and an unencrypted backup holds it in plain text | accepted under the Key Decision that keeps it in the app options; DOCS.md and the install guide say to use a dedicated work mailbox, keep backups encrypted and revoke the app password if a backup leaves the house |
| A hot backup overlaps a running cycle | per-cycle connection leaves no WAL during the sleep (KTD9); risk recorded |
| A wrong Gmail password is retried every cycle | at most hourly by the schema bound; the status block names the refused login |
| The pinned base image tag is pulled from the registry | pin updated deliberately with a CHANGELOG entry; the contract test rejects an unpinned tag |
| A new code path prints a secret | unexpected errors print only their class (KTD6); sentinel tests on every `serve` path and in the smoke run |
| The first sync fails offline and the log says the scan waits | documented in DOCS.md; a restart retries at once |
