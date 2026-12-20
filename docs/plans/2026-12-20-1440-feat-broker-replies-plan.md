---
title: Broker Replies, Deadlines, Automatic Follow-ups and Metrics (Slice 6b) - Plan
type: feat
date: 2026-12-20
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Broker Replies, Deadlines, Automatic Follow-ups and Metrics (Slice 6b) - Plan

## Goal Capsule

- **Objective:** Once an owner has approved a person, the household sees in Home Assistant how each broker answered and whether the person's data is deleted, and every follow-up a broker needs happens without anyone reading broker mail, approving again, or using AI.
- **Means:** The scan will recognise replies and bounces to sent letters and classify them by fixed rules (KTD1, KTD2, KTD5). Each letter gets an outcome with a legal deadline (KTD4, KTD6). The app queues reminders, rebuttals and one resend itself (KTD7, KTD8), continues the person's approval into later rounds (KTD9), and publishes metrics with history (KTD11).
- **Authority:** The user's Key Decisions below, then the Requirements, then the KTDs, then unit text. `docs/konzept.md` is updated to match, not the other way round.
- **Stop conditions:**
  - Evidence that a settled Key Decision cannot work. Report it; do not work around it.
  - Any path that could send a mail for a person without a stored approval chain, or send a follow-up twice. Stop and fix the design first.
  - Any test or smoke step that would contact a real mail server.
- **Execution profile:** ub-mode. Data shape first, a failing test before each change, pure modules for rules, one commit per unit with why, what and proof, an action log at the end.
- **Who finishes:** `ce-work` implements U1–U13. Release 0.7.0 is installed in HA the usual way. The real-Gmail checks in `docs/installation.md` belong to the user, each after the user's go.

---

## Product Contract

### Summary

The app reads only the replies to its own letters, recognises receipt, deletion, no data, form or ID demands, extensions, refusals and bounces by fixed German and English rules, and stores only the resulting state. It tracks the legal deadline of every letter and sends reminders, rebuttals and one resend on its own. A person's single approval carries into later rounds as long as the letter stays the same. Sensors with long-term statistics, the dashboard card and a new statistics section on the panel show how many brokers answered and deleted.

### Problem Frame

Since 6a the app sends letters, but after "gesendet" it knows nothing. Brokers answer into the work mailbox, ask for a form or an ID copy, announce extensions, or never answer, and the address can bounce. Today a human must read every reply in Gmail, remember deadlines and write follow-ups, which defeats the concept's promise that nobody has to deal with brokers again. The scan even skips replies on purpose (6a R19) so they do not count as evidence, which means they are dropped rather than understood. The household also cannot see whether the effort works, because no sensor shows answers, deletions or how they change over time.

### Key Decisions

- **The app reads subject and text only of replies to its own letters and stores only the derived state.** (session-settled: user-directed — chosen over reading headers only and letting the owner set each state by hand: the owner should not have to read every reply, and storing only the state keeps data minimal.) Governs R1, R3, R4.
- **6b covers replies, states, deadlines, follow-ups and metrics; evidence-triggered drafts, the postal address, the authorisation document and a broker category move to slice 6c.** (session-settled: user-directed — chosen over building the whole 6b row of the concept at once: a shorter path to something visible.) Governs the Scope Boundaries.
- **Everything after approval runs without the owner and without AI.** (session-settled: user-directed — chosen over asking the owner about unclear replies and approving each reminder: the user wants no intervention.) Governs R7, R8, R11–R14.
- **One approval per person covers every follow-up from fixed templates and every later round while the approval stamp stays equal.** This changes 6a, where each new round waited for approval. (session-settled: user-approved — chosen over approval per round: proposed with the 6a rule change shown, and the user accepted.) Governs R15, R16.
- **The chain ends at "ohne Ergebnis" after one reminder; there is no complaint to a supervisory authority.** (session-settled: user-approved — chosen over the concept's chain up to a complaint, which needs the person's signature.) Governs R11.
- **A form or ID demand gets one rebuttal from a fixed template; the app never clicks a link and never sends an ID.** (session-settled: user-approved — chosen over leaving such letters to the owner.) Governs R12.
- **A hard bounce for a reason that may pass (status 5.2.x mailbox full, 5.7.x policy) gets one automatic resend; a bounce saying the address does not exist (5.1.x), or a second bounce, ends as "unzustellbar".** (session-settled: user-approved — first chosen over marking the letter refused at the first bounce, then narrowed in the plan review over resending after every hard bounce: a resend to an address that does not exist bounces again and hurts the work mailbox's reputation.) Governs R13.
- **Metrics live in Home Assistant with history.** The user asked for them together with this slice. Governs R19–R22.

### Requirements

**Finding replies**

- R1. Each cycle finds the candidate mails of open letters: mail whose sender matches a written-to broker, and mail the IMAP server finds by one of the app's own Message-IDs, its reference in the subject, or as a delivery-status report naming one of its Message-IDs. The app reads no header and no text of any other mail.
- R2. The app's own mails, sent from the work address or carrying one of its Message-IDs, are never candidates.
- R3. Of a candidate, the app fetches only the headers it needs. Only after the candidate is attributed to a letter (R5) does it fetch at most a capped piece of its text, never an attachment. The mailbox stays unchanged (no flag, no move). A candidate that cannot be parsed never stops the scan.
- R4. Of a reply, the app stores only a hash of its Message-ID, the letter it belongs to, its class, its folder role and its arrival time. Subject, text, sender address and quotes never reach the database, a log, a sensor, a notification or the panel.
- R5. A reply belongs to a letter by threading or reference first. A match by sender alone counts only when exactly one letter to that broker with a non-final outcome exists, the mail is not bulk mail, arrived after that letter, and lies in the main folder; otherwise it is ignored.
- R6. Reading the same mail again in a later cycle, after a restart or after a crash changes nothing.

**Classifying**

- R7. Fixed German and English rules sort a reply into one class: receipt, deleted, no data, demand (a form or an ID asked for), extension, refused by broker, hard bounce of a gone address (5.1.x), other hard bounce, or answered. A reply that hands out data counts as answered.
- R8. When the rules are not sure, the class is "answered". A negated or conditional statement ("not deleted", "once verified we will delete") never yields deleted. Mail marked `Auto-Submitted: auto-replied` is at most receipt; other automated mail (such as a portal's `auto-generated` confirmation) runs the full rules.

**Outcomes and deadlines**

- R9. Every handed-over letter has an outcome next to its delivery state: waiting, receipt confirmed, answered, extended, demand, rebutted, reminded, bounced (resend pending), deleted, no data, refused by broker, no result, undeliverable, or closed by the next round.
- R10. Every letter has a deadline from its handover: one month for GDPR-type laws (same day next month, clamped to the month's end), 45 days for CCPA, the upstream days for other laws, the latest of these when a letter covers several laws, rolled past weekends. An extension announced before the deadline moves it once, by at most the law's extension.

**Follow-ups**

- R11. When the deadline has passed by a grace day, a scan that started after that moment succeeded, and the outcome is neither a success nor final, the app sends one reminder. Fourteen days after the reminder without success the outcome becomes "ohne Ergebnis".
- R12. A form or ID demand gets one rebuttal: no form is required, no ID is sent, and the broker may confirm the identity by a mail to the listed address. A further demand by a human at least 24 hours after the rebuttal makes the outcome "abgelehnt" once the deadline passes.
- R13. A hard bounce of the original letter with status 5.1.x (address does not exist) makes the outcome "unzustellbar" at once. Any other hard bounce triggers one resend at least 24 hours later to the approved recipient, only while the letter's approval stamp is unchanged; otherwise the outcome becomes "unzustellbar" at once. A hard bounce of the resend, or an SMTP refusal of it, makes the outcome "unzustellbar"; delay notices are ignored.
- R14. Each kind of follow-up goes out at most once per letter, under the existing pace and daily limit and before new letters. None answers auto-submitted or bulk mail, except that a hard-bounce report triggers the resend of R13. Follow-ups stop at success or when the next round goes out, and a late success upgrades a final outcome without sending anything.

**Approval continuation**

- R15. A next-round draft is approved automatically when its approval stamp equals that of the request it follows, the person's continuation is on, and the previous letter did not end undeliverable. Otherwise it waits for the owner, counts as needing attention, and the owner gets one notification per waiting round.
- R16. Withdrawing an approval switches continuation off for that person until the owner approves again, and the approval dialog says what an approval covers.
- R17. The letter asks the broker to send its answer to the address it came from, where the app reads it, and offers that the broker may verify by a mail to a listed address, which the person confirms from there.

**Showing it**

- R18. The person page shows per broker the outcome, the deadline and the next automatic step.
- R19. The person sensor carries the counts answered, deleted, no data, refused, undeliverable, no result and overdue.
- R20. App-wide metric sensors keep long-term history: counters of letters sent, answered, deleted, no data, refused, undeliverable and reminders never go down, not even when a person is deleted; answer rate, median days to an answer and overdue letters are gauges and are `unknown` while there is nothing to measure.
- R21. The dashboard card shows "geantwortet" and "gelöscht" per person and the app-wide numbers; the panel overview gets a "Statistik" section with the same numbers.
- R22. No sensor, attribute or notification names an address, a region, a broker, a reference or an HA user.

**Documentation**

- R23. DOCS, README and CHANGELOG (English) and concept, glossary and installation guide (German) describe 6b, including the real-Gmail checks for the user and the 6c split.

### Acceptance Examples

- AE1. Covers R1, R4, R6, R20.
  - **Given:** a sent letter with reference `[DBS-ABCDEFGHIJ]` and a reply in the main folder quoting it and saying "we have deleted your personal data".
  - **When:** two cycles run.
  - **Then:** the outcome is deleted, the deleted counter rose by one in total, and no file under `/data` contains any word of the reply.
- AE2. Covers R2. Our own sent copy of the letter lies in the `\All` folder. It is not a candidate, and the outcome stays waiting.
- AE3. Covers R12, R14.
  - **Given:** a reply "please use our web form".
  - **When:** cycles run, and five minutes after the rebuttal a ticket auto-ack repeats "please use our portal".
  - **Then:** exactly one rebuttal goes out, and the outcome is rebutted, not refused.
- AE4. Covers R11.
  - **Given:** a GDPR letter sent on 31 August with no reply.
  - **When:** a cycle with a successful scan runs on 2 October.
  - **Then:** one reminder is queued. If the IMAP server is down that cycle, nothing is queued.
- AE5. Covers R13. A DSN `Action: failed`, `Status: 5.2.2` naming the letter's Message-ID triggers one resend a day later. A second DSN for the resend ends as undeliverable, and no third mail follows. A DSN with `Status: 5.1.1` ends as undeliverable at once, with no resend.
- AE6. Covers R15, R16.
  - **Given:** 183 days after round 1, a round-2 draft with an equal stamp.
  - **Then:** the draft is approved and sent without the owner.
  - **And:** after the person was renamed, the draft waits, `needs_attention` counts it, and one notification says a round waits.
- AE7. Covers R20. Deleting a person with two deleted outcomes leaves every counter sensor's value unchanged.
- AE8. Covers R5. A broker mail without reference or threading arrives while two persons have open letters to that broker. It is ignored.
- AE9. Covers R8. The replies "we have not deleted your data" and "once verified we will delete your data" never become deleted.

### Scope Boundaries

**Not built, considered:**

- A UID cursor per folder. The reply ledger (R6) makes cycles idempotent, and header reads stay limited to candidates. Revisit if a full scan of a large mailbox takes minutes.
- A DKIM or SPF check before a sender-only match may count as success. R5 already limits sender-only matches to one open letter in the main folder. Revisit if a spoofed "deleted" shows up.
- Re-classifying stored replies after a rule change. Classes are final once stored, so metrics never rewrite history.
- A holiday calendar. The weekend roll plus the grace day absorbs holidays.
- Following links, filling broker forms, or reading the persons' own mailboxes.

#### Deferred to Follow-Up Work

- Slice 6c: drafts triggered by new evidence, the postal address and the authorisation document for brokers that ask, and a broker category for address traders.
- A later slice: the concept's "letzte Frist → Beschwerde" after "ohne Ergebnis".
- Classifier rules for further languages (French, Dutch, Spanish); replies in them count as answered until then.

---

## Planning Contract

### Key Technical Decisions

- KTD1. **Candidates come from the existing sender match plus server-side searches; the app never fetches headers of other mail.** Sender matches reuse today's `FROM` read. Threading, reference and DSN candidates come from `UID SEARCH` with `HEADER In-Reply-To`, `HEADER References`, `SUBJECT "DBS-…"`, and for DSNs `FROM mailer-daemon` (or `HEADER Content-Type report`) combined with `BODY "<own Message-ID>"`, so backscatter for mail the app never sent is not a candidate. The searches are chunked into `OR` chains and bounded by `SINCE` the oldest open letter. Only the UIDs come back, so mail that does not refer to a letter stays unread. Implements R1, R2 under the first Key Decision. Conflict call-out: the Key Decision says "replies of written-to brokers". Bounces come from the mail system, and ticket vendors use foreign domains, so a sender gate alone misses both. The search widens the gate to "mail that refers to our letters", which is a reply by construction.
- KTD2. **Fetching is two-step and capped.**
  - Step 1 fetches the header fields Message-ID, In-Reply-To, References, Subject, Auto-Submitted, Precedence, List-Unsubscribe and Content-Type plus `BODYSTRUCTURE`.
  - Ledgered Message-IDs stop there. Attribution (KTD12 order, R5) runs on these headers, the folder and the arrival time; an unattributed candidate stops there too, and its text is never fetched.
  - Step 2, for attributed candidates only, fetches `BODY.PEEK` of the first `text/plain` part, else `text/html`, capped at 16 KiB. A DSN gets its `message/delivery-status` part and the returned headers part instead.
  - The folder stays `EXAMINE`d read-only. Partial QP and base64 are decoded leniently; an unknown or invalid charset falls back to UTF-8 with `errors="replace"`.
  - Each candidate's structure parse, part decode, DSN parse and classification run inside a per-candidate guard. An attributed candidate that fails is ledgered as answered; an unattributed one is counted as skipped. Neither aborts the folder or fails the scan, so one bad mail cannot stop every follow-up (KTD7).

  Implements R3 under the first Key Decision.
- KTD3. **Migration 8 adds tables keyed by `letter.id` and leaves `letter` and its CHECKs alone.** A broker refusal must not reuse `letter.state='refused'`, which means "the SMTP server refused" and frees the 183-day hold. Rebuilding `letter` is risky because `request` references it.
  - `reply` holds a SHA-256 of the Message-ID (or folder role, UIDVALIDITY and UID when there is none) as key, plus letter id, a nullable follow-up id (set when the mail threads to or a DSN names a follow-up, so a late bounce of the original is not taken for a bounce of the resend), class, folder role and received time.
  - `outcome` holds one row per letter: state, deadline, extended flag, rebuttal and reminder times, and first-time flags for the metrics.
  - `followup` holds id, letter id, kind (reminder, rebuttal, resend), state (queued, sending, sent, unknown, refused), its own UNIQUE Message-ID, created and sent times, and UNIQUE (letter id, kind).
  - `metric_total` holds name and value.
  - `person.continue_approval` is a 0/1 column, default 1.
  - `request.continued` is a 0/1 column marking automatic approvals, and `request.notified_at` a nullable time marking that the owner was told a next round waits.

  Follow-ups reuse `send_log.kind='letter'`, so its CHECK stays. Implements R4, R6, R9, R14, R15, R20.
- KTD4. **The outcome is a pure fold over the letter's replies and follow-ups in arrival order.** A new pure module `outcomes.py` computes the outcome. The scan and the sender store its result in the same transaction as the event that changed it. A class, once stored, is final. Class to outcome: receipt gives receipt confirmed, answered gives answered, extension gives extended, demand gives demand, refused gives refused by broker, deleted and no data give their success outcomes, and a hard bounce gives bounced, or undeliverable when its status is 5.1.x or the reply's follow-up id names the resend. The DSN status is kept as two classes (gone address, other hard bounce). Implements R6, R9, R12, R14.
- KTD5. **The classifier is a pure module of ordered rule families.**
  - Priority runs hard bounce, then `Auto-Submitted: auto-replied` (at most receipt), then refusal, demand (form or ID), extension, no data, deleted, receipt, and otherwise answered. Form and ID are one class because both lead to the same rebuttal; a reply handing out data is answered, because nothing acts on it differently.
  - Before matching it cuts quoted text (`>` lines, "On … wrote:", "Am … schrieb", "-----Original Message-----", "Von:/From:" blocks) and every sentence of the app's own templates.
  - Deleted needs a past or perfect form with no negator within five words.
  - The phrase lists are data in `replies.py`, so a later version can add phrases without code changes.

  Implements R7, R8, AE9. Phrase families start from `best-practices` §3 and must be checked against real replies during the user's Gmail checks.
- KTD6. **Deadlines are a pure function per law family.**
  - `gdpr` and `uk_gdpr` use the EDPB month rule: same day next month, clamped to the month's end, extension up to two months.
  - `ccpa` uses 45 days plus 45.
  - Every other law uses upstream `deadline_days`, with extension equal to that again.
  - A letter takes the latest deadline of its laws.
  - Weekends roll to Monday, and the reminder waits one more grace day.
  - The reminder deadline is 14 days, and a rebuttal guarantees at least 14 days before a reminder.
  - The start is `sent_at`, or `created_at` for an `unknown` letter.

  GDPR's suspension while an identity check is pending is not modelled: the rebuttal answers at once, and the 14-day floor covers the rest. Implements R10.
- KTD7. **Follow-ups are decided in the cycle and sent by the sender.**
  - Right after a scan of both folders succeeds, the cycle queues due `followup` rows. The decision compares the deadline with the scan's start time, never with "now".
  - The sender claims queued follow-ups before new letters, oldest due first, and rechecks the outcome in the claim transaction.
  - It follows 6a's claim pattern: a `sending` row and a `send_log` row before any network.
  - An `unknown` follow-up counts as handed over and is never retried.
  - An SMTP refusal (`Refused` or `Spam` after DATA) records the follow-up `refused` and never retries it: a refused resend makes the outcome undeliverable, a refused reminder or rebuttal leaves the outcome on its timer. An answer before DATA deletes the `send_log` row and leaves the follow-up queued, as for letters.
  - A resend goes to the approved recipient. At claim time the sender recomputes the letter's stamp as `approval.recheck` does; on any difference it sends nothing, deletes the queued resend and sets the outcome to undeliverable.
  - A failed scan queues nothing.

  Implements R11–R14, AE4. Rejected alternative: decide in the sender every minute, which fires reminders blind after an IMAP outage.
- KTD8. **Follow-up mails are fixed English texts in `letters.py`.**
  - Each mail threads to the original with `In-Reply-To` and `References`.
  - The subject is "Re:" plus the original subject with its reference.
  - The reminder says the request has not been completed and no confirmation of erasure or of holding no data arrived.
  - The rebuttal cites Art. 12(2) and 12(6) GDPR and the EDPB guidelines 01/2022, or for CCPA §7060 and §7063, and repeats the offer to verify by a mail to the listed address.
  - The resend repeats the original text with a new Message-ID.

  Follow-up texts are not part of `text_sha`, so changing them later needs no new approval. Implements R12–R14.
- KTD9. **Continuation is a new step in `approval.py`, run right after `derive_drafts`.** The stamp needs `approval._snapshot` (sendable recipient, contacts, letter text, work address), and `requests.py` sits below `approval.py`, so `derive_drafts` stays unchanged. `service.run_cycle` calls `approval.continue_rounds(conn, now, work_mailbox)` after it.
  - A round-N+1 draft is approved, in one transaction per person, when three things hold:
    - the person's `continue_approval` is on;
    - the draft's stamp (recipient, `text_sha`, `broker_sha`) equals the stamp of its `previous_id` request;
    - the previous letter's outcome is not undeliverable.
  - It gets `request.continued = 1`.
  - Withdrawing sets `continue_approval` to 0, and the owner's next approval sets it to 1.
  - A waiting round raises `needs_attention` and one notice. `notified_broker` is keyed by broker and filled from evidence, so it cannot track rounds; the notice uses `request.notified_at` instead, and names no broker.

  Implements R15, R16. A new round-1 broker always waits for the owner.
- KTD10. **The letter's closing asks for the answer at the sending address and keeps a verification path.** Today `_CLOSING` asks brokers to write to the person's own address, which the app never reads. A broker that follows it would end as "ohne Ergebnis" while a confirmation waits unseen. The new closing asks for the answer at the sending address and still offers that the broker may verify by a mail to a listed address, which the person confirms from there. Dropping the verification offer was rejected: the broker could not check the identity itself, lawful demands would rise, and after the rebuttal they would end as "abgelehnt" for a check the app gave up. `text_sha` changes, so every person needs one new approval. No letter has gone out yet on the only install, so nothing is lost.
- KTD11. **Metrics are their own sensors with fixed entity ids.**
  - Counters live in `metric_total`. Each rises in the same transaction as its event, guarded by the outcome's first-time flags, and is published with `state_class: total_increasing`.
  - Rate, median and overdue are computed over current rows and published with `state_class: measurement`, or `unknown` when empty. The answer rate is letters with a human answer divided by letters that are answered or past their deadline, so it never exceeds 100 % and shows a fresh answer at once.
  - Units are fixed words, and no `device_class` is set.
  - `EntityState.attributes` widens to allow floats.
  - The person sensor gets counts over current rows and stays without `state_class`, for the reason it has none today.
  - `next_clock_change` also returns the next deadline, so overdue moves without waiting for a cycle.

  Implements R19–R21.
- KTD12. **Replies also settle unknown and superseded letters.** A reply or bounce matching an `unknown` letter turns it into `sent` with `sent_at = created_at`, sets its requests to `sent` in the same transaction (as the sender's Sent record does, so the next round can be derived), and clears its need for attention. A reply to a superseded reference belongs to the letter that now holds its requests. Implements R5, R9.
- KTD13. **A new round closes the old one.** When a round-N+1 letter is handed over, every non-final outcome of earlier rounds for that person and broker becomes "closed by the next round", and their queued follow-ups are deleted in the same transaction. Late replies to old references may still upgrade the old outcome to success, but never send anything. Implements R14.
- KTD14. **The fakes grow with the reader.**
  - `tests/imap_fake.py` stores a raw RFC 822 message per mail and answers the SEARCH and FETCH forms of KTD1 and KTD2.
  - Today's exact-bytes check stays for the old FETCH so existing tests keep their meaning.
  - The smoke fakes get a control route that appends a mail to a folder, so the smoke can answer the letter the fake SMTP caught.
  - The built image runs on the real clock, so the smoke checks only what happens within one cycle. The 24-hour resend wait is proven in U7's unit tests with the `Clock` fake.

### High-Level Technical Design

Outcome of a handed-over letter (delivery state in `letter.state` is unchanged):

```mermaid
stateDiagram-v2
    [*] --> waiting: letter handed over
    waiting --> receipt: receipt or auto-reply
    waiting --> answered: class unsure
    receipt --> answered
    waiting --> extended: extension before deadline
    receipt --> extended
    answered --> extended
    waiting --> demand: form or ID asked
    receipt --> demand
    answered --> demand
    extended --> demand
    demand --> rebutted: rebuttal handed over
    rebutted --> refused: human demand again, at deadline
    waiting --> refused: refusal
    answered --> refused
    waiting --> reminded: deadline + grace, fresh scan
    receipt --> reminded
    answered --> reminded
    extended --> reminded
    rebutted --> reminded
    reminded --> no_result: 14 days, no success
    waiting --> bounced: hard DSN
    bounced --> waiting: resend handed over
    bounced --> undeliverable: hard DSN for resend
    waiting --> success: deleted or no data
    receipt --> success
    answered --> success
    extended --> success
    demand --> success
    rebutted --> success
    reminded --> success
    no_result --> success: late, sends nothing
    refused --> success: late, sends nothing
    no_result --> closed: next round handed over
    refused --> closed
    undeliverable --> closed
    waiting --> closed
    receipt --> closed
    answered --> closed
    extended --> closed
    demand --> closed
    rebutted --> closed
    reminded --> closed
    bounced --> closed
    closed --> success: late, sends nothing
```

Edges into `closed` all mean "the next round was handed over" (KTD13); queued follow-ups of the closed letter are deleted with it. A failed resend claim (changed stamp, KTD7) also leads from `bounced` to `undeliverable`.

One cycle, with the sender running on its own beside it:

```mermaid
flowchart TB
  A[sync] --> A2[backfill missing outcome rows]
  A2 --> B[derive drafts, then continue approvals]
  B --> C[scan: FROM read, evidence as today]
  C --> D[UID SEARCH threading, reference, DSN]
  D --> E[candidates minus own mail]
  E --> F[fetch headers; skip ledgered; attribute or drop]
  F --> G[attributed only: fetch capped text or DSN parts]
  G --> H[classify, store reply + outcome + counters]
  H --> I{both folders scanned OK?}
  I -->|yes| J[queue due follow-ups]
  I -->|no| K[queue nothing]
  J --> L[sender: follow-ups first, then letters]
```

New tables beside the 6a ledger:

```mermaid
erDiagram
  person ||--o{ letter : has
  letter ||--o| outcome : has
  letter ||--o{ reply : receives
  letter ||--o{ followup : gets
  person {
    int continue_approval
  }
  request {
    int continued
    text notified_at
  }
  outcome {
    text state
    text deadline_at
  }
  reply {
    text id_sha
    int followup_id
    text class
    text received_at
  }
  followup {
    text kind
    text state
    text message_id
  }
  metric_total {
    text name
    int value
  }
```

### Output Structure

New source and test files; everything else changes existing files.

- `databroker_shield/src/databroker_shield/replies.py` (classifier, pure)
- `databroker_shield/src/databroker_shield/deadlines.py` (deadline rules, pure)
- `databroker_shield/src/databroker_shield/outcomes.py` (outcome fold, pure)
- `databroker_shield/src/databroker_shield/followups.py` (due follow-ups and their records)
- `databroker_shield/src/databroker_shield/metrics.py` (counters and gauges)
- `databroker_shield/tests/test_replies.py`, `test_deadlines.py`, `test_outcomes.py`, `test_followups.py`, `test_metrics.py`
- `databroker_shield/scripts/smoke_replies.py`

### System-Wide Impact

- **Privacy surface grows.** For the first time the app reads mail text. R4 and the sentinel tests guard it: text reaches memory only, and no file under `/data` holds any of it.
- **Sending volume grows.** Follow-ups share the daily limit, and repeated bounces can hurt the Gmail account's reputation. R13 allows one resend only.
- **The 6a approval rule changes.** The glossary entry "Freigabe" and the approval dialog text must say that an approval now carries into later rounds.
- **The HA statistics database gains new statistic ids** that outlive a later removal of a metric. The entity ids stay fixed for that reason.

### Sequencing

U1 first. U2 and U3 are independent of each other. U4 needs U1. U5 needs U2–U4. U6 before U7. U7 needs U3, U5 and U6. U8 needs U1 and U6. U9 needs U5 and U7. U10 needs U8 and U9; U11 needs U9. U12 needs U7. U13 comes last.

---

## Implementation Units

| U-ID | Title | Main files | Depends on |
|---|---|---|---|
| U1 | Migration 8 and data shapes | `store.py`, `requests.py` | none |
| U2 | Reply classifier | `replies.py` | none |
| U3 | Deadline rules | `deadlines.py` | none |
| U4 | Candidate search and minimal fetch | `imap_client.py`, `imap_wire.py`, `tests/imap_fake.py` | U1 |
| U5 | Replies in the scan and the outcome fold | `scan.py`, `outcomes.py` | U2, U3, U4 |
| U6 | Letter closing and follow-up texts | `letters.py` | none |
| U7 | Queuing and sending follow-ups | `followups.py`, `service.py`, `sender.py`, `sending.py` | U3, U5, U6 |
| U8 | Approval carries into later rounds | `approval.py`, `service.py`, `ha_store.py`, `ui_text.py` | U1, U6 |
| U9 | Metrics and sensors | `metrics.py`, `ha_store.py`, `ha_state.py`, `ha_publisher.py` | U5, U7 |
| U10 | Panel: outcomes and statistics | `ui_pages.py`, `ui_text.py`, `style.css` |U8, U9 |
| U11 | Dashboard card | `databroker-shield-card.js` | U9 |
| U12 | Replies in the Docker smoke | `scripts/smoke_fakes.py`, `scripts/smoke_replies.py`, `scripts/docker_smoke.sh` | U7 |
| U13 | Documentation and release 0.7.0 | docs, `config.yaml`, `pyproject.toml` | all |

All source paths below are under `databroker_shield/`.

### U1. Migration 8 and data shapes

- **Goal:** The tables and enums of KTD3 exist, and every 6a database upgrades without losing a row.
- **Requirements:** R4, R6, R9, R14, R15, R20.
- **Dependencies:** none.
- **Files:** `src/databroker_shield/store.py`, `src/databroker_shield/requests.py` (enums mirroring the new CHECK lists), `tests/test_store.py`.
- **Approach:**
  1. Add migration 8 with `reply`, `outcome`, `followup` and `metric_total`, every foreign key `ON DELETE CASCADE` to `letter` (and `reply.followup_id` to `followup`), and `ALTER TABLE ADD COLUMN` for `person.continue_approval` and `request.continued` with CHECK (0,1) and for the nullable `request.notified_at`.
  2. Add `StrEnum`s `ReplyClass`, `OutcomeState`, `FollowupKind` and `FollowupState`, each with a docstring naming the CHECK it mirrors.
  3. Add an index on `followup` for queued rows. Add a partial unique index allowing at most one `sending` follow-up, as for letters.
  4. Comment in the migration why `letter` is not rebuilt (KTD3).
- **Patterns to follow:** migration 7 comments, `_MIGRATIONS`, the `LedgerTestCase` per-CHECK tests, the `UpgradeFrom…` classes.
- **Test scenarios:**
  - A fresh database reports schema 8; a database at 9 is refused.
  - An `UpgradeFromSeven` database with people, letters in every state and requests keeps all rows. `continue_approval` is 1 and `continued` is 0 on existing rows.
  - `followup` refuses a second row of the same kind for one letter, and a state outside the list; `refused` is accepted.
  - Existing requests have `notified_at` NULL after the upgrade.
  - Deleting a person removes its letters' `reply`, `outcome` and `followup` rows; `metric_total` keeps its values.
  - `reply` refuses a class outside `ReplyClass` and a duplicate key.
- **Verification:** `foreign_key_check` is clean after upgrade, and every enum equals its CHECK list.

### U2. Reply classifier

- **Goal:** A pure function turns a reply's relevant headers and decoded text into one `ReplyClass` (KTD5).
- **Requirements:** R7, R8, AE9.
- **Dependencies:** none.
- **Files:** `src/databroker_shield/replies.py`, `tests/test_replies.py`.
- **Approach:**
  1. The input is a small frozen shape: the `Auto-Submitted` value, bulk flag, DSN facts, text. The output is the class only.
  2. Text preparation is separate and pure: cut quotes and the app's template sentences (taken from `letters.py` constants), fold whitespace and case, strip HTML through `html.parser`.
  3. Phrase families are tuples of compiled patterns per class and language, applied in the KTD5 order. Negation and condition vetoes apply to deleted and no data.
- **Execution note:** Test-first, one class per red test, with invented German and English samples in `example.org` style.
- **Patterns to follow:** `matching.py` and `letters.py` as pure modules; frozen `slots=True, kw_only=True` dataclasses.
- **Test scenarios:**
  - "We have deleted your personal data" and "Ihre Daten wurden gelöscht" give deleted.
  - "We do not hold any personal data about you" and "Zu Ihrer Person sind keine Daten gespeichert" give no data.
  - "Please use our web form at https://broker.example.org/privacy" gives demand.
  - "Please send a copy of your ID" and "Bitte senden Sie uns eine Ausweiskopie" give demand; "click the link to confirm your request" gives demand.
  - "Please find attached a copy of the data we hold" gives answered.
  - "We need a further two months" and "Wir verlängern die Frist" give extension.
  - "We are unable to comply with your request" gives refused.
  - "We have not deleted your data" never gives deleted; "once verified we will delete your data" gives demand or receipt, never deleted.
  - A reply whose only "delete" words sit in a quoted copy of the app's own letter gives answered.
  - `Auto-Submitted: auto-replied` with deletion words gives receipt.
  - `Auto-Submitted: auto-generated` with "your personal data has been deleted" gives deleted.
  - An HTML-only reply with "Ihre Daten wurden gelöscht" in a table cell gives deleted.
  - A DSN with `Status: 5.1.1` gives the gone-address bounce; one with `Status: 5.2.2` gives the other hard bounce; a `delayed` DSN gives no bounce.
  - A French reply gives answered.
  - Empty text gives answered.
- **Verification:** each class has at least one German and one English sample, and mutation testing leaves no surviving mutant in `replies.py`.

### U3. Deadline rules

- **Goal:** A pure function gives a letter's deadline, its extended deadline, the reminder moment and the "ohne Ergebnis" moment (KTD6).
- **Requirements:** R10, R11, AE4.
- **Dependencies:** none.
- **Files:** `src/databroker_shield/deadlines.py`, `tests/test_deadlines.py`.
- **Approach:**
  1. The inputs are the laws (upstream `Law` with `deadline_days`), the start time, an optional extension time and an optional rebuttal time. Output times are UTC.
  2. Law family is a fixed mapping in this module: `gdpr`, `uk_gdpr` use the month rule, `ccpa` 45 days; everything else uses upstream days.
- **Patterns to follow:** `requests.interval_ends` for pure date logic; `lawtable.Law`.
- **Test scenarios:**
  - GDPR, start 5 March gives 5 April; start 31 August gives 30 September; start 31 January in a leap year gives 29 February.
  - A deadline on a Saturday moves to Monday; the reminder moment is one day after the rolled deadline.
  - CCPA, start 1 June gives 16 July; with an extension it gives 30 August.
  - A letter with `gdpr` and `ccpa` takes the later of the two.
  - An extension received after the deadline changes nothing, and a second extension changes nothing.
  - A rebuttal three days before the deadline pushes the reminder to 14 days after the rebuttal.
  - An unknown law key uses upstream days.
- **Verification:** no clock read inside the module, and mutation testing leaves no surviving mutant.

### U4. Candidate search and minimal fetch

- **Goal:** The IMAP layer returns candidate UIDs by search (KTD1) and fetches capped headers, structure, text and DSN parts (KTD2) without changing the mailbox.
- **Requirements:** R1, R2, R3.
- **Dependencies:** U1.
- **Files:** `src/databroker_shield/imap_client.py`, `src/databroker_shield/imap_wire.py`, `tests/imap_fake.py`, `tests/test_imap_wire.py`, `tests/test_scan.py` (client-level cases).
- **Approach:**
  1. `imap_wire` builds search commands from a list of Message-IDs and references: chunked, quoted and bounded by `SINCE`. It parses `BODYSTRUCTURE` into part numbers with type, charset and encoding, and parses FETCH answers with several literals per message.
  2. Decoding of a capped part is lenient: trim base64 to a multiple of four, drop a trailing partial QP escape, decode with `errors="replace"`, and fall back to UTF-8 for an unknown charset. Parse failures raise one typed error that U5's per-candidate guard catches (KTD2).
  3. `imap_client` adds the commands to its allowed list in the module docstring and keeps `EXAMINE`, `uid()` and the fixed error mapping.
  4. The fake stores raw messages, answers `UID SEARCH` with `OR`, `HEADER`, `SUBJECT`, `FROM`, `SINCE`, and the new FETCH forms, and logs every command.
- **Execution note:** Start with failing wire-level tests on recorded byte strings, then the fake. The search forms are checked on real Gmail by the user later (U13).
- **Patterns to follow:** `imap_wire.parse_fetch`, `_messages`; `MailboxError` mapping; the "no real mail host" structural test.
- **Test scenarios:**
  - A search for three Message-IDs and two references over 1 200 letters is split into chunks under the command length limit, and every chunk carries `SINCE`.
  - The DSN search pairs `FROM mailer-daemon` with `BODY "<own Message-ID>"`; a bounce of a mail the app never sent is not returned by the fake.
  - A part with charset `x-unknown`, a malformed `BODYSTRUCTURE` and a truncated DSN each raise the typed parse error, never another exception.
  - `BODYSTRUCTURE` of a multipart/alternative mail gives part `1` text/plain UTF-8 QP and part `2` text/html.
  - A FETCH answer with header literal and body literal for two messages parses into two mails.
  - A base64 part cut at 16 KiB in the middle of a quartet decodes without error.
  - A DSN `multipart/report` gives the delivery-status fields and the returned Message-ID.
  - The fake's command log shows only `EXAMINE`, never `SELECT` or `STORE`, and every body fetch uses `BODY.PEEK`.
  - A mail larger than the cap is fetched only up to the cap.
- **Verification:** the existing scan tests pass unchanged, and the command log shows no fetch for a non-candidate.

### U5. Replies in the scan and the outcome fold

- **Goal:** The scan turns candidates into ledgered replies attributed to letters and updates outcomes and counters, idempotently (KTD4, KTD12).
- **Requirements:** R1, R2, R4, R5, R6, R9, AE1, AE2, AE8.
- **Dependencies:** U2, U3, U4.
- **Files:** `src/databroker_shield/scan.py`, `src/databroker_shield/outcomes.py`, `src/databroker_shield/metrics.py` (counter increments only), `tests/test_scan.py`, `tests/test_outcomes.py`.
- **Approach:**
  1. Before scanning, the cycle creates a `waiting` outcome with its computed deadline (U3) for every `sent` or `unknown` letter that has none, so letters handed over before 0.7.0 are read and reminded too.
  2. Open letters are those with an outcome that is not final, plus final ones that a late success may still upgrade. They come from `letter` and `followup` rows, not `contacted_broker`, so a deleted person's broker is no longer read. Final letters are matched only by threading, reference or DSN; the sender-only rule counts only letters with a non-final outcome.
  3. Drop candidates sent from the work address or carrying an own Message-ID.
  4. Attribute on the step-1 headers in this order, and fetch text (KTD2 step 2) only for attributed candidates:
     1. threading, recording the follow-up id when the mail threads to a follow-up;
     2. reference, including a superseded reference through its successor letter;
     3. DSN returned Message-ID, recording the follow-up id when it names one;
     4. the sender-only rule of R5.
  5. Run parse and classification per candidate inside the guard of KTD2.
  6. Fold with `outcomes.fold`, then store the reply, outcome and counters in one short transaction per letter. A reply that settles an `unknown` letter also sets its requests to `sent` there (KTD12). No network runs inside it.
  5. The 6a evidence rule stays: replies never become evidence. Only the old "skipped" path is replaced by the ledger.
  6. `test_scan.py`'s sentinel test changes to "read, never stored". The sentinel words may pass through memory but appear in no file under `/data`, including `-wal` and `-shm`.
- **Patterns to follow:** `scan._scan_folder` batching; `evidence.merge` idempotency; `store.transaction`.
- **Test scenarios:**
  - Covers AE1. A reference reply "we have deleted" gives deleted. A second scan leaves rows and counters unchanged.
  - Covers AE2. The app's own sent copy in `\All` is no candidate.
  - Covers AE8. A sender-only mail with two open letters to that broker is ignored and not ledgered.
  - A sender-only mail with one open letter, `List-Unsubscribe` set, is ignored.
  - The same reply moved from junk to main dedups by Message-ID hash.
  - A reply to an `unknown` letter turns it into `sent` with `sent_at` equal to `created_at`, sets its requests to `sent`, removes it from `needs_attention`, and round 2 is derived 183 days later.
  - An `UpgradeFromSeven` database with a sent letter and no outcome gets a `waiting` outcome with a deadline in the first cycle, and later a reminder.
  - In round 2, a sender-only mail from the broker attributes to the round-2 letter although round 1's closed letter exists.
  - The text of a sender-only candidate that is not attributed is never fetched; the fake's command log shows no body fetch for it.
  - A candidate with a malformed `BODYSTRUCTURE` is ledgered as answered when attributed, the folder scan continues, and the scan counts as successful.
  - A late hard DSN naming the original letter, after the resend went out, does not make the outcome undeliverable; one naming the resend does.
  - A reply quoting a superseded reference lands on the successor letter.
  - A deleted then a receipt reply, in arrival order, keep deleted.
  - A late deleted after "ohne Ergebnis" upgrades to deleted and queues nothing.
  - The subject and body sentinels of fetched candidates appear in no file under the data directory.
- **Verification:** two identical cycles produce identical database dumps.

### U6. Letter closing and follow-up texts

- **Goal:** The letter asks for answers at the sending address (KTD10), and pure renderers produce reminder, rebuttal and resend mails (KTD8).
- **Requirements:** R12, R13, R14, R17.
- **Dependencies:** none.
- **Files:** `src/databroker_shield/letters.py`, `tests/test_letters.py`.
- **Approach:**
  1. Replace `_CLOSING`.
  2. Add `reminder_message`, `rebuttal_message` and `resend_message`, each taking the original letter facts and a new Message-ID. Each sets `In-Reply-To` and `References`.
  3. The rebuttal picks the GDPR or CCPA paragraph by the letter's laws, and uses the GDPR text for other laws.
  4. Export the template sentences the classifier must cut (U2).
- **Patterns to follow:** `letter_message`, `_message`, the module's pure-function rule.
- **Test scenarios:**
  - The new closing asks for the answer at the sending address and offers verification by a mail to a listed address.
  - `text_sha` of every law preview changes once, and that is pinned by a test.
  - A reminder carries `In-Reply-To` with the original Message-ID, a subject starting "Re:" with the reference, and the "not completed" sentence.
  - A rebuttal for a GDPR letter cites Art. 12(2) and 12(6) and the EDPB guidelines; for a CCPA letter it cites §7060 and §7063.
  - A resend repeats the original body with a new Message-ID.
  - No follow-up mail contains a postal address, a birth date or an attachment.
- **Verification:** the renderers read no clock and no database.

### U7. Queuing and sending follow-ups

- **Goal:** After a successful scan the cycle queues due follow-ups, and the sender hands them over once each under the shared budget (KTD7, KTD13).
- **Requirements:** R11, R12, R13, R14, AE3, AE4, AE5.
- **Dependencies:** U3, U5, U6.
- **Files:**
  - `src/databroker_shield/followups.py`, `src/databroker_shield/service.py`, `src/databroker_shield/sender.py`, `src/databroker_shield/sending.py`;
  - tests: `tests/test_followups.py`, `tests/test_sender.py`, `tests/test_service.py`, `tests/test_sending.py`.
- **Approach:**
  1. `followups.due` is pure. Given outcomes, deadlines and the scan's start time, it lists follow-ups to queue: a reminder after the deadline plus grace; a rebuttal for a demand; a resend 24 hours after a hard bounce.
  2. A repeated human demand 24 hours or more after the rebuttal becomes "abgelehnt" at the deadline, instead of a reminder.
  3. `service.run_cycle` calls it only when both folders scanned without `MailboxError`.
  4. `Sender._claim` takes queued follow-ups before letters, rechecks the outcome and inserts the `sending` state and a `send_log` row before the hand-over.
  5. `recover` turns `sending` follow-ups into `unknown`. Recording a reminder sets the outcome to reminded. `Refused` and `Spam` after DATA record the follow-up `refused` (KTD7); an answer before DATA leaves it queued.
  6. At claim time, a resend whose letter stamp differs from the approved stamp (rename, changed address list, changed recipient) sends nothing; the queued resend is deleted and the outcome becomes undeliverable.
  7. Handing over a next-round letter closes older outcomes and deletes their queued follow-ups (KTD13).
- **Patterns to follow:** `_claim_letter`, `_insert_letter`, `_record`, `recover`; the `Clock` and `Crash` fakes in `test_sender.py`.
- **Test scenarios:**
  - Covers AE4. A GDPR letter from 31 August with a scan on 2 October queues one reminder. With `MailboxError` that cycle, nothing is queued.
  - Covers AE3. A form demand queues one rebuttal. An ack repeating "please use our portal" five minutes after it changes nothing. A human demand two days later turns the outcome "abgelehnt" at the deadline, and no reminder follows.
  - Covers AE5. A `5.1.1` DSN gives undeliverable and queues nothing. A `5.2.2` DSN queues a resend for the next day. A hard DSN for the resend gives undeliverable. A third mail never goes out.
  - A hard DSN carrying `Auto-Submitted: auto-replied` still queues the resend.
  - A person renamed after approval: the resend is not sent, and the outcome becomes undeliverable.
  - A reminder refused by the SMTP server is recorded `refused`, never retried, and "ohne Ergebnis" follows on the normal timer; a refused resend gives undeliverable.
  - Two cycles in a row queue one reminder in total.
  - A crash between hand-over and record leaves the reminder `unknown`, and no second reminder follows after restart.
  - Queued follow-ups go out before approved letters, and the daily limit counts them.
  - No follow-up is queued for a letter whose only reply was auto-submitted with a form demand.
  - A deleted reply arriving after the reminder was queued but before the claim cancels the reminder at claim time.
  - Handing over round 2 closes round 1's reminded outcome and deletes its queued follow-up.
- **Verification:** no follow-up leaves without a `send_log` row, and no test opens a network connection inside a transaction.

### U8. Approval carries into later rounds

- **Goal:** Next-round drafts with an equal stamp are approved automatically, others wait with attention and one notice (KTD9).
- **Requirements:** R15, R16, AE6.
- **Dependencies:** U1, U6.
- **Files:**
  - `src/databroker_shield/approval.py`, `src/databroker_shield/service.py`, `src/databroker_shield/ha_store.py` (the notice), `src/databroker_shield/ui_pages.py`, `src/databroker_shield/ui_text.py`;
  - tests: `tests/test_approval.py`, `tests/test_service.py`, `tests/test_ha_store.py`, `tests/test_ui_pages.py`.
- **Approach:**
  1. New `approval.continue_rounds(conn, now, work_mailbox)` stamps each round-N+1 draft with `_snapshot` and approves it, in one transaction per person, when KTD9's three conditions hold. It stores the stamp and `continued = 1`. `service.run_cycle` calls it right after `requests.derive_drafts`, which stays unchanged.
  2. `withdraw_owned` sets `continue_approval = 0`. `approve_owned` sets it to 1.
  3. `attention_counts` adds waiting next-round drafts. `ha_store.pending_notices` adds draft requests with round > 1 and `notified_at` NULL; `record_sent` sets `notified_at` for them in its transaction.
  4. The approval dialog gets one sentence. In German, it says that the approval also covers reminders, objections to form or ID requests, a resend after a bounce and the next rounds as long as the letter stays the same. The withdraw dialog adds that reminders, objections and later rounds stop until the next approval.
  5. The person's letters card shows a line "Automatische Fortsetzung: an" or "aus", with one sentence saying what it means. The notice reads, in German, that a new round for the named person waits for approval in the panel; it names no broker.
- **Patterns to follow:** `approval._Line.due()`, `approve_owned`'s single transaction; `ha_store.pending_notices` with `notified_broker`.
- **Test scenarios:**
  - Covers AE6. A round-2 draft with an equal stamp is approved with `continued = 1` and picked up by the sender.
  - Covers AE6. After a rename the round-2 draft stays a draft, `needs_attention` rises by one, and exactly one notice is pending, naming no broker. A person already notified about evidence from that broker still gets this notice, and a round-3 draft gets its own.
  - A changed upstream recipient leaves the draft waiting.
  - After a withdrawal, round-2 drafts wait; after the next owner approval they continue.
  - A new round-1 broker always waits.
  - A broker whose previous letter ended undeliverable gets no automatic round.
  - Owner A's approval never continues a person of owner B.
- **Verification:** no code path approves a round-1 draft except `approve_owned`.

### U9. Metrics and sensors

- **Goal:** Counters and gauges exist as their own HA sensors with statistics, and the person sensor carries the new counts (KTD11).
- **Requirements:** R19, R20, R22, AE7.
- **Dependencies:** U5, U7.
- **Files:**
  - `src/databroker_shield/metrics.py`, `src/databroker_shield/ha_store.py`, `src/databroker_shield/ha_state.py`, `src/databroker_shield/ha_publisher.py`;
  - tests: `tests/test_metrics.py`, `tests/test_ha_state.py`, `tests/test_ha_store.py`, `tests/test_ha_publisher.py`.
- **Approach:**
  1. `metrics.py` names every counter and gauge once: entity id, German friendly name, unit, state class.
  2. Counter values come from `metric_total`. The answer rate is letters with a human answer divided by letters that are answered or past their deadline (KTD11). The median days run from hand-over to the first human reply. Overdue counts letters past deadline plus grace that are not final. Rate and median are `unknown` when empty.
  3. `ha_state` builds one `EntityState` per metric, with attributes widened to allow floats.
  4. The person sensor adds `answered`, `deleted`, `no_data`, `refused`, `undeliverable`, `no_result` and `overdue`.
  5. `next_clock_change` adds the next deadline instant.
- **Patterns to follow:** `_work_mailbox_state`, `desired_states`, `diff`; the privacy docstring of `ha_state.py`.
- **Test scenarios:**
  - Covers AE7. Two deleted outcomes, then deleting the person, leave every counter sensor's state unchanged.
  - The rate is `unknown` with no letter answered or past its deadline, and 50 with one answered of two past their deadline.
  - A letter answered before its deadline counts in both numerator and denominator, so three answered letters, none past deadline, give 100.
  - The median of answer times of 3, 10 and 40 days is 10.
  - Counter sensors carry `state_class: total_increasing` and a unit. Gauges carry `measurement`. No sensor carries `device_class`.
  - No metric or person attribute holds an address, a broker key, a reference or a user id.
  - A deadline passing between cycles raises overdue at the next publisher pass.
- **Verification:** the publisher posts metric sensors again after a simulated Core restart.

### U10. Panel: outcomes and statistics

- **Goal:** The person page shows per broker the outcome, the deadline and the next automatic step. The overview gets a "Statistik" section (R18, R21).
- **Requirements:** R18, R21, R22.
- **Dependencies:** U8, U9.
- **Files:** `src/databroker_shield/ui_pages.py`, `src/databroker_shield/ui_text.py`, `src/databroker_shield/style.css`, `tests/test_ui_pages.py`.
- **Approach:**
  1. Extend the letters section with one line per sent letter: broker name, outcome badge, deadline date, next step text. The badge is the primary status; the delivery state shows only while it is not `sent`.
  2. Every `OutcomeState` maps once, in `ui_text.py`, to a German label, a badge variant and a next-step text:

     | Outcome | Label | Badge | Next step |
     |---|---|---|---|
     | waiting | wartet | neutral | Erinnerung am {date} |
     | receipt confirmed | Eingang bestätigt | neutral | Erinnerung am {date} |
     | answered | geantwortet | neutral | Erinnerung am {date} |
     | extended | verlängert | neutral | Erinnerung am {date} |
     | demand | Formular/Ausweis verlangt | warn | Einspruch geht raus |
     | rebutted | Einspruch gesendet | warn | Erinnerung am {date} |
     | reminded | erinnert | warn | ohne Ergebnis am {date} |
     | bounced | unzustellbar, Neuversand folgt | warn | Neuversand am {date} |
     | deleted | gelöscht | ok | keine weiteren Schritte |
     | no data | keine Daten | ok | keine weiteren Schritte |
     | refused by broker | abgelehnt | error | keine weiteren Schritte |
     | no result | ohne Ergebnis | error | keine weiteren Schritte |
     | undeliverable | unzustellbar | error | keine weiteren Schritte |
     | closed by next round | abgelöst | neutral | keine weiteren Schritte |

  3. The lines are grouped under folded headings: "Braucht einen Schritt oder überfällig" (open, ordered by deadline), "Wartet" and "Abgeschlossen" (closed, with a count in the summary).
  4. A next round waiting for approval gets its own attention row: broker-free text saying a new round waits because the letter or an address changed, no requeue button, and a pointer to the existing approval button. The attention tile counts both kinds.
  5. The "Statistik" section uses the existing `_stat` tiles. It leads with geantwortet, gelöscht and überfällig, then answer rate and median days, then the other counters under a folded "Weitere Zahlen". Percent shows as "42 %", days as "12 Tage"; before any letter went out it shows one line "Noch keine Anfragen gesendet". It reads the same numbers as the sensors, from one shared query in `metrics.py`.
  6. All German strings go in `ui_text.py`. The page shows no reply text and no reference.
- **Patterns to follow:** `_status_section`, `_stat`, badge classes from the 0.6.3 design.
- **Test scenarios:**
  - A deleted letter shows the badge "gelöscht" and no next step.
  - A reminded letter shows the date of "ohne Ergebnis" as next step.
  - A letter waiting for the next round's approval is listed under attention with "wartet auf Freigabe".
  - The Statistik section shows `–` for an `unknown` rate, and "Noch keine Anfragen gesendet" when no letter went out.
  - Every `OutcomeState` has a label, badge and next-step text; a test iterates the enum.
  - An overdue reminded letter is listed under "Braucht einen Schritt oder überfällig" before a waiting one.
  - The page HTML contains neither the reply sentinel words nor the reference.
- **Verification:** the page tests pin the German texts.

### U11. Dashboard card

- **Goal:** The card shows "geantwortet" and "gelöscht" per person and the app-wide numbers (R21).
- **Requirements:** R21.
- **Dependencies:** U9.
- **Files:** `src/databroker_shield/databroker-shield-card.js`, `tests/js/card_view.test.mjs`, `tests/test_card_js.py`.
- **Approach:**
  1. `cardView` reads the new person attributes and the metric sensors by their fixed ids.
  2. A formatter shows percentages ("42 %") and day values ("12 Tage"), and `–` for `unknown`. The app-wide row leads with geantwortet, gelöscht and überfällig, as the panel does.
  3. Labels go in `TEXT`. The data URL stays under the 256 KiB cap.
- **Patterns to follow:** `cardView`, `count()`, the sensor-name contract test.
- **Test scenarios:**
  - A person with `answered` 12 and `deleted` 5 renders both numbers with their German labels.
  - A rate of 41.7 renders as "42 %"; `unknown` renders "–".
  - The contract test finds every metric entity id the app publishes.
- **Verification:** `node --test tests/js/` passes, and the card URL size test passes.

### U12. Replies in the Docker smoke

- **Goal:** The built image recognises a reply and a bounce end to end against fakes (KTD14).
- **Requirements:** R1, R4, R9, R13, AE1, AE5.
- **Dependencies:** U7.
- **Files:** `scripts/smoke_fakes.py`, `scripts/smoke_replies.py`, `scripts/docker_smoke.sh`.
- **Approach:**
  1. Add a control route to the fake IMAP that appends a raw mail to a folder.
  2. After the existing send step, `smoke_replies.py` reads the reference and Message-ID from the fake SMTP's captured letter. It injects a "we have deleted" reply for one letter and a hard DSN for another, then restarts the container to trigger a cycle, as the existing smoke does.
  3. It checks the outcomes through the panel and the sensors at the fake Core: deleted for the first letter, bounced with a resend as next step for the second. The 24-hour resend itself is proven in U7 (KTD14).
  4. Finally it greps `/data` for the reply sentinels.
- **Patterns to follow:** `smoke_send.py`, the `/smtp-reply` control route.
- **Test scenarios:**
  - Covers AE1. The deleted reply sets the person's `deleted` attribute to 1 and the counter sensor to 1.
  - Covers AE5 up to the queued resend. The DSN sets the outcome to bounced, and the panel shows the resend as the next step.
  - The `/data` grep finds no sentinel.
- **Verification:** `docker_smoke.sh` exits 0 and cleans up.

### U13. Documentation and release 0.7.0

- **Goal:** The docs describe 6b and the real-Gmail checks, and the version is 0.7.0 (R23).
- **Requirements:** R23.
- **Dependencies:** U1–U12.
- **Files:**
  - English public docs: `databroker_shield/DOCS.md`, `databroker_shield/README.md`, `README.md`, `databroker_shield/CHANGELOG.md`;
  - German docs: `docs/konzept.md`, `docs/glossar.md`, `docs/installation.md`;
  - version: `databroker_shield/config.yaml`, `databroker_shield/pyproject.toml`, `databroker_shield/uv.lock`, `databroker_shield/src/databroker_shield/__init__.py`, `databroker_shield/tests/test_app_package.py`.
- **Approach:**
  1. DOCS gets the outcomes, deadlines, follow-ups, continuation, metrics and the privacy rule for read text.
  2. The concept marks 6b built and adds a 6c row. Its state machine is replaced by the new one, and it records that the chain stops at "ohne Ergebnis".
  3. The glossary gets Antwort (new meaning), Ergebnis, Frist, Erinnerung, Einspruch, Neuversand, Fortsetzung der Freigabe and Kennzahl, and updates Freigabe.
  4. The installation guide adds the user's real-Gmail checks, each needing the user's go:
     - whether Gmail keeps the app's Message-ID in the Sent copy;
     - whether `SUBJECT "DBS-…"` and `HEADER In-Reply-To` searches find a test reply;
     - what a real bounce looks like, and whether a `BODY` search for the letter's Message-ID finds it;
     - which classes real broker replies get.
- **Test expectation:** none beyond `tests/test_app_package.py` pinning the version. The docs are prose.
- **Verification:** no emoji in public docs, and the German docs stay German.

---

## Verification Contract

All commands run from `databroker_shield/` with the pinned Python 3.14, except the smoke run.

| Gate | Command | Applies to | Passes when |
|---|---|---|---|
| Tests (pytest) | `uv run pytest -q` | every unit | all green |
| Tests (stdlib runner) | `uv run python -m unittest discover -s tests` | every unit | all green, same count as pytest |
| Coverage | `uv run coverage run -m pytest && uv run coverage report` | U1–U10 | at least 95 % branch coverage on `src/` |
| Tests (card) | `node --test tests/js/` | U11 | all green |
| Lint and format | `uv run ruff check src tests scripts` and `uv run ruff format --check src tests scripts` | every unit | no findings |
| Duplication | `uv run pylint --disable=all --enable=duplicate-code src` | U1–U10 | 10.00/10 |
| Mutation | `uv run mutmut run` with `replies.py`, `deadlines.py`, `outcomes.py`, `followups.py`, `metrics.py` and the touched parts of `letters.py`, `imap_wire.py`, `ha_state.py` in scope | U2, U3, U5–U9 | no surviving mutants, or each survivor justified in the commit message |
| Text never stored | the sentinel scenarios of U5 and U12 | U5, U12 | no reply word in any file under the data directory, any log line, sensor or page |
| No real mail | every SMTP and IMAP host in tests and smoke is a local fake (`127.0.0.1`, `*.test`) | every unit | the structural test finds no other mail host |
| Packaging contract | `tests/test_app_package.py` under both runners | U13 | green |
| Docker smoke | `scripts/docker_smoke.sh` on the dev Mac | U12, re-run after U13 | exits 0 and cleans up |
| Real Gmail | the user follows `docs/installation.md` | after U13, each step after the user's go | the four checks of U13 hold or are reported |

---

## Definition of Done

- AE1–AE9 pass in unit tests; AE1 also passes in the Docker smoke run, and AE5 up to the queued resend.
- Every gate in the Verification Contract passes, except the real-Gmail row, which belongs to the user.
- No test or smoke run contacts a real mail server, GitHub or Home Assistant. Every person, address, reference and reply in the repository is invented, with `example.org`-style domains.
- No mail leaves without a `send_log` row, no follow-up kind leaves twice for one letter, and no round-1 draft is approved except by the owner's approval form.
- Reply text exists only in memory during a cycle.
- One commit per unit in the Sequencing order, each stating why, what and the proof, each staging files by explicit path. The untracked `*.sh`, `umzug-*.md` and `.impeccable/` stay untouched. Commits carry no AI attribution.
- No runtime dependency outside the standard library.
- No dead code or leftovers from abandoned attempts remain. The 6a "replies are skipped" path is replaced, not kept beside the ledger.
- The action log for the run is reported at the end, as ub-mode requires.

---

## Appendix

### Sources

- Code facts: `src/databroker_shield/scan.py` (R19 skip, 6a), `imap_client.py` (`FETCH_ITEMS`, allowed commands), `store.py` (migrations 1–7, `letter` CHECKs), `requests.py` (`INTERVAL`, `interval_ends`, `drafts_for`), `approval.py` (stamp, `approve_owned`, `withdraw_owned`, `requeue_owned`), `sender.py` (`_claim`, `_insert_letter`, `recover`), `letters.py` (`_CLOSING`, reference and Message-ID format), `ha_state.py` (privacy rule, no `state_class` on persons), `tests/imap_fake.py` (exact-bytes FETCH).
- Prior plans: `docs/plans/2026-12-17-2303-feat-sending-requests-plan.md` (6a, its deferred-to-6b list), `docs/plans/2026-12-17-0142-feat-inbox-scan-plan.md` (cursor deferred), `docs/plans/2026-12-17-1141-feat-ha-sensors-notifications-plan.md` (no person `state_class`).
- EDPB Guidelines 01/2022 on the right of access, section 5.3 (deadline computation, suspension, extension) and section 3.3 (ID copies disproportionate): https://www.edpb.europa.eu/our-work-tools/our-documents/guidelines/guidelines-012022-data-subject-rights-right-access_en
- CCPA regulations: §7021 (10 business days, 45 + 45 days), §7060, §7062, §7063: https://law.cornell.edu/regulations/california/11-CCR-7021
- RFC 3464 (delivery status notifications): https://www.rfc-editor.org/rfc/rfc3464
- RFC 3834 (auto-responses): https://www.rfc-editor.org/rfc/rfc3834
- Gmail IMAP extensions (X-GM-THRID, X-GM-RAW): https://developers.google.com/workspace/gmail/imap/imap-extensions
- HA sensor statistics from POSTed states, `homeassistant/components/sensor/recorder.py`, and https://www.home-assistant.io/docs/configuration/long-term-statistics/

### Risks

| Risk | Mitigation |
|---|---|
| Gmail's search index tokenises `SUBJECT`/`HEADER` searches differently from RFC 3501, so reference or threading searches miss replies | Sender matches still find broker replies. The user's Gmail check in U13 tests each form, and a miss falls back to `X-GM-RAW` in a follow-up fix. |
| A false "gelöscht" ends follow-ups for a broker that did not delete | Past-tense rule, negation veto, quote and template cut (KTD5). Unsure means "answered", which keeps the reminder path alive. |
| Real broker wording differs from the starting phrase lists | Phrase lists are data. The user's Gmail check reports classes of real replies, and new phrases ship as a small update. |
| Ticket vendors answer from foreign domains without threading headers | Those replies are missed and the case runs to a reminder. The reminder threads to the original, so the vendor usually answers in-thread. |
| Repeated bounces hurt the work mailbox's reputation | One resend only (R13), and undeliverable brokers get no automatic next round (KTD9). A 5.1.x bounce (address does not exist) gets no resend at all. |
| A Gmail `BODY` search does not find a DSN by Message-ID, so bounces are missed | The user's Gmail check in U13 tests it. A missed bounce runs to a reminder, which bounces too, and the case ends as "ohne Ergebnis" instead of "unzustellbar". |
| Changing `_CLOSING` forces one re-approval of every person | Done now, before any letter has gone out (KTD10). Letters sent before 0.7.0 still get an outcome row (U5). |
| One malformed mail stops every follow-up | Per-candidate guard (KTD2): a failing candidate never fails the scan. |
