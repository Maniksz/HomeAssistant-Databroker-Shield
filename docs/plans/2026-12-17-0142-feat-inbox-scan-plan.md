---
title: Read-Only Inbox Scan (Slice 2) - Plan
type: feat
date: 2026-12-17
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Read-Only Inbox Scan (Slice 2) - Plan

## Goal Capsule

- **Objective:** The user can see which data brokers have sent mail to the work mailbox, as evidence that they hold its address. The app never holds mail content and never exposes the mailbox password.
- **Means:** a read-only IMAP scan that fetches only sender and receipt date, a pure matcher over the synced broker list, and evidence rows that a rescan cannot duplicate (KTD2, KTD5, KTD6, KTD7).
- **Authority:** the user's messages beat this plan. Inside the plan, Requirements (R) win on behaviour, Key Technical Decisions (KTD) win on mechanism, and units follow both. `docs/konzept.md` holds product intent for later slices.
- **Execution profile:** `ce-work`, strictly ub-mode: data shape first, failing test first, pure core with a thin IMAP and SQLite shell, one small commit per unit with why, what and proof. Stage files by explicit path only.
- **Stop conditions:** stop and ask when work would:
  - send mail;
  - change anything in a mailbox, or send an IMAP command outside R6;
  - fetch any header other than `From`;
  - contact a real mail server from a test;
  - add a runtime dependency;
  - put a real mailbox address or a real password anywhere in the repository;
  - touch the untracked server-migration files in the repo root.
- **Who finishes:** Claude implements via `ce-work` on top of branch `feat/slice-1-broker-sync`. The user reviews. Nothing is pushed without the user asking.

---

## Product Contract

### Summary

A new `scan` command logs in to the work mailbox over IMAPS with the settings from the Home Assistant options file and opens the main folder and the spam folder read-only. It fetches only each mail's UID, receipt date and `From` header. A pure matcher compares the sender domain with the domains of the synced brokers and stores one evidence row per broker, sender domain and folder, with the first and last receipt date. A second command lists the evidence with a strength derived from how specific the match was.

### Problem Frame

Slices 1 and 1b know which brokers exist and which of them apply to a person, but nothing tells the app that a broker actually holds an address. The concept names the mailbox scan as the first passive evidence source, and a new piece of evidence is what triggers a request. The requests themselves remain the main scan, as the concept's basic assumption says.

The work mailbox will send the requests and read the answers. Its address is protected and serves as bait. Mail from a broker that has not been sent a request yet is evidence that the broker obtained the address. After a request, mail from that broker is a reply, which Slice 6 must tell apart. The concept's other bait signal, a sender who is not a broker writing to the address, is outside this slice.

### Key Decisions

- **Only sender and date are read, never subject or content.** (session-settled: user-approved — chosen over reading bodies or subjects for better matching: data minimisation, the app must not hold mail content.) Governs R6, R14.
- **The work mailbox is a dedicated Gmail account over IMAP with an app password; the provider is only a setting.** (session-settled: user-directed — chosen over the user's personal Hotmail via OAuth or an own mail server: simplest separate mailbox, switching provider is just a setting.) Governs R1, R5.
- **The app password lives only in the Home Assistant app options and tests prove it leaks nowhere.** (session-settled: user-approved — chosen over encrypting it in the database: the key would sit on the same disk.) Governs R1, R2, R3.
- **The first build-out covers only EU and US legal regions.** (session-settled: user-directed, 2026-12-17 — chosen over covering every upstream region at once: effort per law.) It limits requests, not evidence: the scan records evidence regardless of anyone's region, so no requirement in this plan is limited by region.
- **Stdlib-only Python 3.14 runtime, English code, German docs, no household data or locale defaults.** (session-settled: user-directed — chosen over other languages or third-party runtime dependencies: Home Assistant app constraints and publishability.) Governs R1, R19.

### Requirements

**Settings and the password**

- R1. The scan reads its settings from the Home Assistant options file: host, port (default 993), user, password, and an optional mailbox address that defaults to the user when the user is an email address. There is no default host.
- R2. A missing or malformed setting fails before any connection, with a one-line message that names the setting and the rule it breaks and never shows its value. A password containing anything other than printable ASCII without spaces is rejected this way, and its message says to enter a Gmail app password without the spaces Google displays.
- R3. The password never appears in stdout, stderr, any database file (including `-wal` and `-shm`), or any exception message or chain the CLI shows. It is never a command-line argument or environment variable. Tests prove this on every exit path with an invented sentinel password.
- R4. The connection always uses TLS with certificate and hostname checks and a fixed timeout. No setting turns TLS off.

**Reading the mailbox**

- R5. The scan reads the folder flagged `\All`, or `INBOX` when no folder has that flag, plus the folder flagged `\Junk` when one exists. Folders are chosen by flag, never by localized name.
- R6. Every folder is opened read-only, and each mail is fetched with only its UID, its server receipt date (`INTERNALDATE`) and its `From` header, without setting any flag. The client sends no IMAP command other than `CAPABILITY`, `LOGIN`, `LIST`, `EXAMINE`, `UID SEARCH`, `UID FETCH` and `LOGOUT`.
- R7. Every scan reads all mail of the chosen folders against the current broker list, so a broker added by a sync is checked against old mail too. Reading the same mail again changes nothing (R12).
- R8. Evidence is saved per batch: an interrupted scan keeps the evidence of every finished batch.
- R9. A scan before any broker sync is refused with "run sync first" and connects to nothing.

**Matching and evidence**

- R10. Broker domains are the website hosts of active broker and platform entries; an alias's hosts count for its canonical entry. Contact email addresses (broker, alias and found contact) match only as exact sender addresses. Left-out entries contribute nothing, and neither does an alias whose canonical entry is left out, removed or missing. Platform entries claim domains but never receive evidence.
- R11. A sender domain matches when it, or one of its parent domains, is claimed by a website host. Every broker claiming the sender domain or any of its parents receives evidence. The match is shared when more than one entry, platforms included, claims the sender domain or its parents.
- R12. An evidence row holds the mailbox address, the broker key, the folder role (`main` or `junk`), the sender domain, the match kind (`website_domain` or `contact_address`) and the first and last receipt date. Scanning the same mail again changes nothing; newer or older mail only widens the date range.
- R13. Strength is derived when read, never stored: `strong` when the match is a website domain claimed by that broker alone and the folder role is `main`, otherwise `weak`.
- R14. A mail is skipped and counted, and nothing about it is stored, when its `From` header does not parse to exactly one address, when its sender domain after IDNA has anything other than letters, digits, hyphens and dots, or when its receipt date does not parse. A skipped mail never fails the scan.
- R15. Evidence for a broker that upstream later removes stays stored and is shown as no longer listed.

**Command line**

- R16. `scan` prints, per folder role, the number of mails read, matched and skipped, then one line per new or widened evidence row. It never prints the mailbox address, the user or the password.
- R17. `evidence list` prints every evidence row with broker key, name, strength, sender domain, folder role and date range.
- R18. Connection, login, TLS and protocol failures end with exit 1 and a one-line message naming the category of failure; evidence from finished batches stays.

**Publishing**

- R19. Tests use invented mailbox addresses on reserved example domains and a loopback fake IMAP server; no test contacts a real mail server.

### Acceptance Examples

- AE1. Covers R5, R6, R10, R12, R13. **Given** a database synced from the new upstream fixture and a fake server whose `\All` folder holds a mail from a subdomain of a fixture broker's website host plus a mail from an unrelated sender, and whose `\Junk` folder holds a mail from the same broker, **when** `scan` runs, **then** that broker has a `strong` row for `main` and a `weak` row for `junk`, the unrelated mail yields nothing, and the server's command log holds only the commands R6 allows.
- AE2. Covers R7, R12. **Given** AE1 completed, **when** `scan` runs again, **then** it reads the same mails, changes no row and reports no row; **when** one newer mail from the same broker arrives and `scan` runs, **then** that broker's `main` row is reported widened and its last date moves.
- AE4. Covers R3, R18. **Given** a fake server that refuses the login, **when** `scan` runs with a sentinel password, **then** it exits 1 with "login refused by the mail server" and the sentinel is in neither stdout, stderr nor any database file.
- AE5. Covers R10, R11, R13. **Given** the new upstream fixture, **then** a mail from `docs.google.com` (the website host of the alias `or-data-00073`, counted for its canonical entry `ca-1276`, and under the `google.com` host of the platform `app-google`) gives `ca-1276` a `weak` row and neither `or-data-00073` nor `app-google` any row; a mail from a `gmail.com` sender not listed as a contact gives nothing; and a mail from a subdomain of `transunion.com` gives a `weak` row for each canonical entry whose website host is `transunion.com`.

### Scope Boundaries

- No sending, no SMTP, no Home Assistant packaging, no user interface, no schedule: the scan runs when the CLI command runs.
- No header other than `From` is read. `Authentication-Results` would expose forged senders, but it is outside the settled "sender and date" decision; see KTD3.
- Evidence is keyed by the mailbox address, not by a person. Showing evidence per person comes with the UI slices.
- Considered and not built:
  - A filter for mail the mailbox sent itself. Its sender is a freemail or own domain that only matches as an exact listed contact, and platforms never get evidence. Revisit if the work mailbox moves to a domain that a broker website shares.
  - A folder cursor (UIDVALIDITY and last UID per folder, reset when the broker domains change). The merge in R12 makes a full read converge to the same rows, a slow scan is visible to whoever runs it, and adding a cursor later needs only a new table. Revisit when a scan measurably becomes slow.
  - A stored tally of every sender domain, so new brokers can be checked without reading mail again. It would store senders that are not brokers; reading all mail on every scan (R7) covers the case.
  - Gmail's `X-GM-MSGID` to dedupe a mail seen in several folders. The merge in R12 makes duplicates harmless, and the extension is Gmail-only.
  - IMAP `IDLE`. The schedule belongs to a later slice.

#### Deferred to Follow-Up Work

- Slice 6 must treat a broker mail dated after the first request to that broker as a reply, not evidence, and only a new evidence row may trigger a draft. Otherwise requests and replies loop.
- Before Slice 5 or 6 uses this evidence, decide on whose behalf the work mailbox address is protected, so that its evidence can feed a person's sensor and requests. The address belongs to no person today.
- The concept's bait signal for senders who are not brokers needs its own evidence source; this slice stores nothing about them.
- The scheduled scan (Slice 5 or later) must run at least weekly, because Gmail deletes spam after 30 days.
- OAuth in place of the app password, if Google retires app passwords for personal accounts.
- The Home Assistant options schema for the mailbox settings (Slice 3) and the connection test on the Ingress page (Slice 4).
- A per-person view of evidence (the concept's "Fundstelle").

---

## Planning Contract

### Key Technical Decisions

- KTD1. **Settings come from the options file through `--options PATH` (default `/data/options.json`), and the password is a `Secret`.** The keys are `mailbox_host`, `mailbox_port`, `mailbox_user`, `mailbox_password` and `mailbox_address`; unknown keys are ignored, so the file can carry other app options. `Secret` masks its `repr` and `str` and hands its value only to the login call. Parsing rejects non-ASCII and control characters, because `imaplib` encodes the password as ASCII and a `UnicodeEncodeError` would carry the whole password in its message and attributes. It also rejects spaces, so a Gmail app password pasted as displayed fails with a clear rule instead of a refused login. Reading the file directly keeps one copy of the secret. (session-settled: user-approved — chosen over encrypting it in the database: the key would sit on the same disk.) Implements R1, R2, R3.
- KTD2. **One thin `imaplib` adapter owns the connection.** It builds `IMAP4_SSL` with `ssl.create_default_context()`, because without a context `imaplib` checks neither certificate nor hostname. It sets a 30-second timeout and keeps `debug` at 0, because higher levels print the `LOGIN` line. The connection factory is injected; tests pass plain `IMAP4` aimed at the loopback fake. Every `imaplib.IMAP4.error`, `OSError`, `ssl.SSLError` and `UnicodeError` becomes `MailboxError` with a fixed category message, raised `from None` so no chained exception carries server text or locals. The adapter drops the connection object after `LOGOUT`, because `imaplib` keeps the `LOGIN` line, password included, in its command log. Implements R3, R4, R18.
- KTD3. **The fetch is `UID FETCH` of `(UID INTERNALDATE BODY.PEEK[HEADER.FIELDS (FROM)])` after `EXAMINE`.** `EXAMINE` and `BODY.PEEK` each keep the mailbox unchanged; `ENVELOPE` or `BODY[HEADER]` would deliver the subject. `INTERNALDATE` is the server's receipt time, always present and not forgeable by the sender. It is parsed by our own parser into an aware UTC datetime, because `imaplib.Internaldate2tuple` returns host-local time and month names depend on the locale; the parser accepts RFC 3501's space-padded day. The `From` bytes are decoded as UTF-8 with replacement, then read with `email.utils.getaddresses(strict=True)`, which rejects malformed headers that `email.headerregistry` quietly misreads. Every per-mail failure is an R14 skip, so one odd mail cannot stop every later scan. (session-settled: user-approved — chosen over reading bodies or subjects for better matching: data minimisation.) Implements R6, R14.
  - **Conflict call-out:** the `From` domain is not authenticated, so a forged sender can create evidence. Reading `Authentication-Results` would grade that, but it is a third header and outside the settled decision. This plan keeps the decision, grades junk-folder evidence `weak` (R13), and records the trade-off for the user.
- KTD4. **Folders are chosen by special-use flag: `\All` (else `INBOX`) as role `main`, `\Junk` as role `junk`.** Gmail localizes folder names, so names are never matched; the raw quoted name from `LIST` is passed back to `EXAMINE` unchanged, which avoids depending on the automatic name quoting that only recent 3.14 patch releases have. `\All` covers archived and filtered mail that `INBOX` alone would miss. On Gmail, All Mail leaves out Spam, so the two roles do not overlap. Implements R5.
- KTD5. **The broker-domain index is a pure function of the stored records, in `matching.py`.** It reads `store.load_current` and `sync.classify_entries`: brokers and platforms claim domains, aliases resolve to their canonical entry, and left-out entries are skipped. `classify_entries` marks an entry as alias before checking left-out status, so the index must check the canonical entry's role and drop aliases whose canonical entry is not an active broker or platform (five such aliases point to the left-out `ca-1350` and others in the new fixture). A `website` value is split on `;`, `,` and whitespace. A scheme is added when missing, the host is taken with `urllib.parse.urlsplit`, tokens without a dot or failing IDNA are dropped, and a leading `www.` is removed. Domains are normalized once, in a new `domains.py` that takes over the IDNA core of `people._encode_domain`. `people` keeps its own messages, and `store` can import `domains.py` without a cycle. Domains are derived on read, so `PARSER_VERSION` does not change. Implements R10, R11, R13.
- KTD6. **Evidence is one row per (mailbox address, broker key, folder role, sender domain, match kind) in a new `evidence` table, merged by min and max of the receipt date.** The merge is idempotent and commutative, so rescans, renumbered UIDs and the same mail in two folders converge. Strength is derived at read time from the current index (R13), so a broker list change regrades old evidence instead of leaving a stale stored grade. The key is the address, not an `identity` row: `identity.person_id` is NOT NULL, the work mailbox address belongs to no person, and one address can belong to several persons. The existing `identity_by_value` index reaches persons only for a scanned address that belongs to a person, which the work mailbox address does not; who it is protected for is deferred (Scope Boundaries). Implements R12, R13, R15.
- KTD7. **Every scan reads all mail of both folders; there is no folder cursor.** Correctness rests on the merge in KTD6, and a full read checks brokers added by a sync against old mail without storing anything about other senders. A cursor would only save time on a mailbox that receives little mail, and adding one later needs only a new table, because both designs write the same evidence shape. That is also why the choice needed no bake-off. Implements R7.
- KTD8. **The scan lists UIDs with `UID SEARCH ALL`, fetches them in batches of 500 and writes each batch in one `store.transaction`.** IMAP I/O happens outside the transaction, as `sync_upstream` does with fetching. FETCH responses are grouped per message, and groups without a UID (unsolicited flag updates) are dropped. Implements R8.
- KTD9. **Migration 3 adds the `evidence` table (STRICT) and changes no existing table.** No other table references it, and evidence references brokers by key, not by foreign key, so it survives an upstream removal (R15).
- KTD10. **The CLI gains `scan --options PATH` and `evidence list`.** `MailboxError` joins `_EXPECTED_ERRORS`, and the "run sync first" check runs before the options file is opened. Upstream names and sender domains go through `_shown`. The settings never enter `_Env` or argparse, whose defaults print in `repr` and usage text. Implements R9, R16, R17, R18.
- KTD11. **The end-state test drives real `imaplib` against a stdlib loopback fake server, not a mocked connection.** The fake (a `socketserver` thread on `127.0.0.1:0`) answers only the commands R6 allows and returns `BAD` for anything else. It logs every command line and can:
  - renumber its UIDs under a new UIDVALIDITY;
  - refuse the login;
  - drop the connection mid-fetch;
  - send an unsolicited FETCH;
  - serve a folder name with spaces.

  Its mails carry subject and body sentinels, so tests can prove that content never reaches the app. Only this proves the FETCH parsing against `imaplib`'s real response shapes, and it is the concept's "nachgebauter IMAP-Server".

### High-Level Technical Design

One scan, from settings to evidence:

```mermaid
sequenceDiagram
  participant CLI as cli scan
  participant Set as settings
  participant Scan as scan
  participant IMAP as imap_client
  participant Store as store and evidence
  CLI->>Store: active broker records exist?
  Store-->>CLI: no: run sync first, exit 1
  CLI->>Set: parse options file
  Set-->>CLI: settings with Secret, or error naming the key
  CLI->>Scan: run(settings, conn, now)
  Scan->>Store: load records, build index
  Scan->>IMAP: login, LIST
  IMAP-->>Scan: folders with flags
  loop per folder role main, junk
    Scan->>IMAP: EXAMINE raw name, UID SEARCH ALL
    IMAP-->>Scan: all UIDs
    loop per batch of 500 UIDs
      Scan->>IMAP: UID FETCH UID INTERNALDATE BODY.PEEK FROM
      IMAP-->>Scan: uid, receipt date, From bytes
      Scan->>Scan: parse sender, match, build observations
      Scan->>Store: one transaction: merge evidence
    end
  end
  Scan->>IMAP: LOGOUT, drop connection
  Scan-->>CLI: counts and new or widened rows
```

Matching one sender and grading the result:

```mermaid
flowchart TB
  S[From header] --> P{exactly one address?}
  P -->|no| K[skip, count]
  P -->|yes| D{sender domain normalizes to letters, digits, hyphens, dots?}
  D -->|no| K
  D -->|yes| M{domain or a parent claimed by a website host?}
  M -->|yes| C[candidates: all entries claiming it or a parent]
  C --> F[drop platform entries]
  F --> E{any broker left?}
  E -->|no| N[no evidence]
  E -->|yes| W[website_domain row per broker]
  M -->|no| A{exact contact address?}
  A -->|yes| CA[contact_address row per broker]
  A -->|no| N
  W --> G{one claimant and folder role main?}
  G -->|yes| ST[strong]
  G -->|no| WK[weak]
  CA --> WK
```

### Assumptions

- Gmail's All Mail leaves out Spam; Google's help implies this but does not say it outright. If it is wrong, spam appears under both roles as separate rows, which costs nothing.
- Unauthenticated `From` domains are good enough for an address that brokers learn only through requests or leaks.
- Gmail keeps app passwords for personal accounts with 2-Step Verification. Google discourages them but has announced no end date.
- The Home Assistant base image ships a Python 3.14 patch release with the `imaplib` control-character fix (CVE-2025-15366). Passing raw `LIST` names keeps the plan independent of the auto-quoting change.
- Until Slice 6 sends requests, the dedicated mailbox receives little broker mail; the fake server proves the end state, not real findings.
- The option key names are provisional until Slice 3 writes the options schema; renaming them touches only `settings.py`.
- 500 UIDs per batch and a 30-second timeout are starting values.
- Reading every mail on each scan stays fast for a dedicated mailbox; a cursor is the recorded fallback (Scope Boundaries).

### Sequencing

U1 comes first; U2 needs it. U3 and U4 are independent. U5 needs U2 for grading on read. U6 needs U3, U4 and U5. U7 needs U6. U8 comes last.

---

## Implementation Units

### U1. Shared domain normalization

- **Goal:** one pure place that turns a domain or a website value into normalized hosts (KTD5).
- **Requirements:** R10, R11; KTD5.
- **Dependencies:** none.
- **Files:** create `databroker_shield/src/databroker_shield/domains.py` and `databroker_shield/tests/test_domains.py`; modify `databroker_shield/src/databroker_shield/people.py` to use the shared core.
- **Approach:**
  1. Move the IDNA encode-and-round-trip check from `people._encode_domain` into `domains.py`, returning a normalized domain or raising a module error without user-facing wording.
  2. Keep `people`'s existing messages by translating that error at its call site.
  3. Add a function that turns a `website` value into a set of hosts per KTD5.
- **Execution note:** failing test first; `tests/test_people.py` must stay green unchanged.
- **Patterns to follow:** `upstream.PLACE_CODE` moved below `people` for the same import reason.
- **Test scenarios:**
  - `Example.ORG.` normalizes to `example.org`; a Unicode domain becomes its `xn--` form.
  - `https://www.example.com/path` yields `example.com`; `example.com` without a scheme yields the same.
  - The `ca-1366` website value (a `;` list) yields every listed host in lowercase.
  - Tokens such as `Online` or `https` without a host yield nothing.
  - `privacyportal.onetrust.com` keeps its subdomain; only a leading `www.` is removed.
  - Every existing `parse_email` test still passes with unchanged messages.
- **Verification:** both runners green; mutation testing on `domains.py` leaves no unjustified survivors.

### U2. Broker-domain index, matching and strength

- **Goal:** the pure matcher and grading from KTD5 and R10, R11 and R13.
- **Requirements:** R10, R11, R13, R14; KTD5.
- **Dependencies:** U1.
- **Files:** create `databroker_shield/src/databroker_shield/matching.py` and `databroker_shield/tests/test_matching.py`.
- **Approach:**
  1. Build the index from stored records with `classify_entries`: website-host claims per canonical entry with its role, plus exact contact addresses.
  2. Match a sender address to observations: entry key, match kind, matched domain and whether it is shared.
  3. Grade an observation with its folder role into `strong` or `weak` (R13).
- **Execution note:** test-first and table-driven over the real `new` fixture loaded as stored records; no database.
- **Patterns to follow:** `applicability.py` (pure module over `load_current` output, `classify_entries` as the single classifier).
- **Test scenarios:**
  - Covers AE5. A sender at `docs.google.com` yields a weak `website_domain` match for `ca-1276` (canonical entry of the alias `or-data-00073`) and none for `or-data-00073` or `app-google`.
  - Covers AE5. A sender at `gmail.com` that is no listed contact yields nothing; a sender equal to a listed `gmail.com` contact yields a `contact_address` match for that broker only.
  - Covers AE5. A sender at a subdomain of `transunion.com` yields one shared match per canonical entry claiming `transunion.com`.
  - A sender at a subdomain of a broker's unique website host yields one strong match in role `main` and a weak one in role `junk`.
  - A sender at `www.google.com` yields nothing, because platforms never get evidence.
  - An alias's website host matches its canonical entry's key.
  - A left-out entry's host matches nothing; once the left-out record is removed, it matches again.
  - The left-out `ca-1350` and its aliases `or-data-00168` and `tx-20240045` give nothing for a sender at `pubmatic.com` or the exact address `privacy@pubmatic.com`.
  - The found-contact email of `ca-1461` matches as an exact address for `ca-1461`.
  - When `a.example.com` and `example.com` are claimed by different brokers, a sender at `x.a.example.com` is shared between them.
  - A sender at `consumerprivacy.experian.com` gives shared matches to `ca-1094`, `ca-1335`, `ca-1340` and `or-data-00018`.
- **Verification:** scenarios pass; mutation testing on `matching.py` leaves no unjustified survivors.

### U3. Mailbox settings and the secret

- **Goal:** parse the options file into settings with a masked password, per KTD1.
- **Requirements:** R1, R2, R3; KTD1.
- **Dependencies:** none.
- **Files:** create `databroker_shield/src/databroker_shield/settings.py` and `databroker_shield/tests/test_settings.py`.
- **Approach:** parse the JSON body at the boundary into `MailboxSettings`. The address is parsed with `people.parse_email` when given, or from the user when not. Every error names the key only.
- **Execution note:** write the leak scenarios first, with an invented sentinel password.
- **Patterns to follow:** `people.InvalidValue` messages and the frozen, slotted, keyword-only dataclass style.
- **Test scenarios:**
  - A complete options body yields settings with port 993 when `mailbox_port` is absent and the address equal to the user.
  - An explicit `mailbox_address` wins over the user; a user that is no email address and no `mailbox_address` fails, naming `mailbox_address`.
  - Missing `mailbox_host` or `mailbox_password` fails, naming the key.
  - A port of `0`, `70000` or `"993"` fails, naming `mailbox_port`.
  - A password with a space, a non-ASCII letter or a newline fails, naming `mailbox_password` and the rule; the message, `repr` and `args` of the error contain no part of the password.
  - A Gmail-shaped password in four space-separated groups fails with the message telling the user to remove the spaces.
  - `repr`, `str` and `format` of the settings and of the `Secret` never contain the sentinel.
  - An options file that is not JSON fails with a message naming the file and no file content.
  - Unknown keys are ignored.
- **Verification:** scenarios pass; mutation testing on `settings.py` leaves no unjustified survivors.

### U4. IMAP response parsing

- **Goal:** pure parsers for the three response shapes the scan uses and for the sender, per KTD3, KTD4 and KTD8.
- **Requirements:** R5, R6, R14; KTD3, KTD4, KTD8.
- **Dependencies:** none.
- **Files:** create `databroker_shield/src/databroker_shield/imap_wire.py` and `databroker_shield/tests/test_imap_wire.py`.
- **Approach:**
  1. `LIST` lines (bytes, or a tuple when the name comes as a literal) become folders with flags and the raw name token.
  2. Choose the folder roles per KTD4.
  3. `UID FETCH` items become (uid, receipt date in UTC, `From` bytes), grouped per message.
  4. A `From` header becomes one sender address and normalized domain, or a skip reason (R14, KTD3).
  5. Parse `INTERNALDATE` into an aware UTC datetime without `strptime` month names, or a skip reason.
- **Execution note:** test-first with byte fixtures shaped like `imaplib` output.
- **Test scenarios:**
  - A Gmail-shaped `LIST` with `\All`, `\Junk`, `\Sent` and `\Trash` chooses `"[Gmail]/All Mail"` as `main` and `"[Gmail]/Spam"` as `junk`, raw tokens kept.
  - A `LIST` without special-use flags chooses `INBOX` as `main` and no `junk`.
  - A folder name sent as a literal, and a modified-UTF-7 name, are kept byte for byte.
  - A FETCH result where `UID` and `INTERNALDATE` follow the header literal parses the same as one where they precede it.
  - An unsolicited `FETCH (FLAGS ...)` without a UID is dropped.
  - `17-Dec-2026 09:00:00 +0100` parses to 08:00 UTC; ` 7-Dec-2026 09:00:00 +0100` with a space-padded day parses; a malformed date is a skip, never an exception.
  - `"Name" <a@Sub.Example.COM>` yields `sub.example.com`; an encoded-word display name parses.
  - A raw 8-bit UTF-8 `From` header is either parsed or skipped, never raising.
  - An empty header, two addresses, and `alice@evil.test <bob@broker.test>` are skipped as unreadable.
  - A sender domain containing an escape character, such as `x\x1bc.example.com`, is skipped as unreadable.
- **Verification:** scenarios pass; mutation testing on `imap_wire.py` leaves no unjustified survivors.

### U5. Store: migration 3 and evidence persistence

- **Goal:** the `evidence` table with merge and read functions (KTD6, KTD9).
- **Requirements:** R8, R12, R13, R15; KTD6, KTD9.
- **Dependencies:** U2.
- **Files:** modify `databroker_shield/src/databroker_shield/store.py`; create `databroker_shield/src/databroker_shield/evidence.py` and `databroker_shield/tests/test_evidence.py`; modify `databroker_shield/tests/test_store.py`.
- **Approach:**
  1. Add migration 3 with the STRICT `evidence` table keyed per KTD6.
  2. A merge function upserts observations with min and max of the receipt date, inside the caller's transaction, and reports each row as new, widened or unchanged.
  3. A read function returns evidence rows with strength graded against the current index and a flag for brokers no longer listed.
- **Execution note:** update the schema-version pins first. In `tests/test_store.py`, `TABLES` gains `evidence`, the version checks move from 2 to 3, and the "newer schema" test uses version 4.
- **Patterns to follow:** `_MIGRATIONS`, `transaction()`, `utc_iso`, and `people.add_region` for an idempotent write that reports whether it changed anything.
- **Test scenarios:**
  - A version-2 database with rows in every table migrates to 3 and keeps its rows.
  - Merging the same observation twice leaves one row, reported new then unchanged.
  - An older mail widens the first date and a newer one the last; each is reported widened.
  - The same broker and domain in roles `main` and `junk` gives two rows.
  - A broker removed by a later sync keeps its rows, read as no longer listed.
  - A failure inside a batch transaction leaves the evidence unchanged.
- **Verification:** both runners green; `TABLES` and the version pins reflect version 3.

### U6. IMAP adapter, scan orchestration and the fake server

- **Goal:** the read-only scan end to end against a loopback fake server (KTD2, KTD7, KTD8, KTD11).
- **Requirements:** R3, R4, R5, R6, R7, R8, R9, R18, R19; KTD2, KTD3, KTD7, KTD8, KTD11.
- **Dependencies:** U3, U4, U5.
- **Files:**
  - create `databroker_shield/src/databroker_shield/imap_client.py` and `databroker_shield/src/databroker_shield/scan.py`;
  - create `databroker_shield/tests/imap_fake.py` and `databroker_shield/tests/test_scan.py`;
  - modify `databroker_shield/pyproject.toml` to add `imap_client.py` to `do_not_mutate`, as `fetch.py` is.
- **Approach:**
  1. The adapter wraps login, `LIST`, `EXAMINE`, UID search and fetch, and logout, with the injected factory and error mapping of KTD2.
  2. `scan.run` builds the index, walks the folder roles and batches of KTD8, and returns counts plus the new or widened rows.
  3. It refuses to start when no active broker record exists (R9).
  4. The fake server follows KTD11 and is started and stopped per test.
- **Execution note:** write the AE1 test first against the fake server; it stays red until the adapter and the orchestration exist.
- **Patterns to follow:** `fetch.py` (an injected opener, one error type with one-line messages), `store.sync_upstream` (I/O before the transaction).
- **Test scenarios:**
  - Covers AE1. The fixture broker mail in `\All` gives a strong row, the junk copy a weak row, the unrelated mail nothing, and the command log holds only the R6 commands, with `EXAMINE` and `BODY.PEEK[HEADER.FIELDS (FROM)]`.
  - Covers AE2. A second run reads the same mails and reports no row; after one new mail from the same broker, its `main` row is reported widened and the last date moves.
  - A sync that adds a broker whose website host matches an already scanned mail gives that broker a row on the next scan.
  - A server that renumbers UIDs under a new UIDVALIDITY yields the same rows on the next scan.
  - With more than 500 mails, a disconnect during the second batch keeps the first batch's rows and raises `MailboxError`; the next run ends with the same rows as an uninterrupted scan.
  - A mail with an unparsable date or sender is counted as skipped and the rest of its batch is stored.
  - A server without `\All` and `\Junk` is scanned through `INBOX` only.
  - A folder whose name contains spaces is examined with its raw `LIST` token.
  - A scan with no synced brokers raises before the factory is called.
  - The subject and body sentinels of every fake mail appear nowhere in the database files or the returned result.
  - The production factory passes an SSL context with certificate and hostname checks on and the fixed timeout.
- **Verification:** scenarios pass under both runners; branch coverage of `imap_client.py` and `scan.py` reaches the Verification Contract bar without network access beyond loopback.

### U7. Command line

- **Goal:** expose the scan and the evidence through the CLI (KTD10).
- **Requirements:** R2, R3, R9, R16, R17, R18; KTD10.
- **Dependencies:** U6.
- **Files:** modify `databroker_shield/src/databroker_shield/cli.py` and `databroker_shield/tests/test_cli.py`.
- **Approach:** add `scan --options PATH` and `evidence list`, add `MailboxError` to `_EXPECTED_ERRORS`, inject the IMAP factory through `main` as `opener` is injected, and print per R16 and R17.
- **Execution note:** write the leak tests first: run every exit path with a sentinel password and check stdout, stderr and the database files.
- **Patterns to follow:** `_sync` output and warnings, `_shown`, the `_Env` injection of streams and clock.
- **Test scenarios:**
  - Covers AE1. `sync --from-dir` then `scan` against the fake server prints the counts per role and one line for each new row with key, name, strength and sender domain.
  - `evidence list` after AE1 prints both rows with their date range; a broker removed by a later sync is marked no longer listed.
  - Covers AE4. A refused login exits 1 with "login refused by the mail server".
  - A missing options file, a password with a space, a closed port and a mid-fetch disconnect each exit 1 with one line.
  - On every path above, the sentinel password appears neither in stdout, stderr, the database file, nor its `-wal` or `-shm`.
  - On every path above, the invented mailbox address and user appear in neither stdout nor stderr.
  - `scan` before any sync exits 1 with "run sync first" and never opens the options file.
  - A broker name with a control character is printed escaped.
  - A stored sender domain is printed through the same escaping in `scan` and `evidence list` output.
- **Verification:** AE1, AE2, AE4 and AE5 pass end to end through the CLI or the scan module; both runners green.

### U8. Concept and glossary

- **Goal:** the docs describe the inbox scan, evidence by address and the folder rules.
- **Requirements:** R12, R13, R19.
- **Dependencies:** U7.
- **Files:** modify `docs/konzept.md` and `docs/glossar.md`.
- **Approach:**
  1. In the concept: mark Slice 2 as built, state that a Nachweis belongs to a mail address (the work mailbox's for now), reaches persons only through a matching identity, and that the work mailbox address belongs to no person yet; add the reply rule for Slice 6 and the weekly-scan note for the schedule.
  2. In the glossary: add Postfach-Scan (`scan.run`), Absender-Domain, Broker-Domain (`DomainIndex`), Ordnerrolle (`main`, `junk`), Stärke (`strong`, `weak`) and Postfach-Einstellungen (`MailboxSettings`, `Secret`), and update Nachweis.
- **Test expectation:** none -- documentation only.
- **Verification:** every code term in the new glossary rows exists in the code.

---

## Verification Contract

All commands run from `databroker_shield/` with the pinned Python 3.14.

| Gate | Command | Applies to | Passes when |
|---|---|---|---|
| Tests (pytest) | `uv run pytest -q` | every unit | all green |
| Tests (stdlib runner) | `uv run python -m unittest discover -s tests` | every unit | all green, same count as pytest |
| Coverage | `uv run coverage run -m pytest && uv run coverage report` | U1–U7 | at least 95 % branch coverage on `src/` |
| Lint and format | `uv run ruff check src tests` and `uv run ruff format --check src tests` | U1–U7 | no findings |
| Duplication | `uv run pylint --disable=all --enable=duplicate-code src` | U1–U7 | 10.00/10 |
| Mutation | `uv run mutmut run` with `domains.py`, `matching.py`, `settings.py`, `imap_wire.py`, `evidence.py` and `scan.py` in scope | U1–U6 | no surviving mutants, or each survivor justified in the commit message |
| Secret leak | the U3 and U7 sentinel tests | U3, U7 | sentinel absent from every output, error and database file |
| Smoke | `sync --from-dir` on the new fixture into a scratch database, then `scan` against the fake server started by a test helper, then `evidence list` | U7 | AE1 visible in the output |

---

## Definition of Done

- AE1, AE2, AE4 and AE5 pass.
- Every unit's scenarios pass under both runners, and every gate in the Verification Contract passes.
- No test contacts a real mail server; every mailbox address and password in the repository is invented.
- One commit per unit, in unit order, each stating why, what and the proof, each staging files by explicit path. The untracked server-migration files stay untracked, and nothing is pushed.
- No runtime dependency outside the standard library.
- No dead code or leftovers from abandoned attempts remain in the diff.
- The action log for the run is reported at the end, as ub-mode requires.

---

## Appendix

### Sources

- RFC 3501 §6.3.2 (`EXAMINE`), §6.4.5 (`BODY.PEEK`, `INTERNALDATE`), §9 (`date-day-fixed`, the space-padded day) and RFC 9051: https://www.rfc-editor.org/rfc/rfc3501, https://www.rfc-editor.org/rfc/rfc9051.
- RFC 6154, special-use mailboxes (`\All`, `\Junk`): https://www.rfc-editor.org/rfc/rfc6154.
- Python 3.14 `imaplib`, `ssl` and `email.utils` documentation: https://docs.python.org/3.14/library/imaplib.html, https://docs.python.org/3.14/library/ssl.html, https://docs.python.org/3.14/library/email.utils.html. `IMAP4_SSL` without a context uses an unverified default; the command log holds the `LOGIN` line.
- CVE-2025-15366, `imaplib` control characters in commands, fixed in the 3.14 patch line.
- Google help: Spam and Trash are deleted after 30 days (https://support.google.com/mail/answer/7015314); Gmail IMAP folders and All Mail (https://support.google.com/mail/answer/78892).
- Upstream fixture `databroker_shield/tests/fixtures/upstream/new/brokers.json`: 1,021 canonical entries; 29 domains claimed by several of them; `gmail.com` as contact domain of 4 brokers; `website` values without scheme, `;` lists (`ca-1366`) and third-party hosts (`docs.google.com` for `or-data-00073`, `privacyportal.onetrust.com`).
- Slice 1b plan: `docs/plans/2026-12-17-0019-feat-legal-regions-plan.md` (store, migration and CLI patterns this plan extends).

### Risks

| Risk | Mitigation |
|---|---|
| A forged `From` header creates evidence | junk evidence is weak (R13); the trade-off against reading `Authentication-Results` is recorded in KTD3 for the user |
| Google retires app passwords for personal accounts | authentication sits in one adapter (KTD2); OAuth is deferred work |
| The password leaks through `imaplib` internals | KTD1 rejects passwords that would raise with their value; KTD2 keeps `debug` at 0, re-raises `from None` and drops the connection; sentinel tests cover every exit path |
| A third-party host in a broker's `website` grades strong | shared and parent-domain claims make it weak (R11, R13); AE5 pins the known cases |
| Broker replies from Slice 6 are read as new evidence | reply rule recorded under Deferred to Follow-Up Work for Slice 6 |
| Spam is deleted before a scan sees it | weekly schedule recorded as a constraint for the scheduling slice |
