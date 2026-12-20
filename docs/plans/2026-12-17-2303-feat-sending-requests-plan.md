---
title: Sending Requests with Approval and Confirmed Addresses (Slice 6a) - Plan
type: feat
date: 2026-12-17
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
deepened: 2026-12-17
---

# Sending Requests with Approval and Confirmed Addresses (Slice 6a) - Plan

## Goal Capsule

- **Objective:** A household member's data-protection requests actually reach the data brokers that apply to them, and only after the person's owner has seen and approved what will be sent. Each request names only mail addresses the person has proven to control, leaves from the shared work mailbox, and is recorded so that a later slice can match the broker's reply to it.
- **Means:** drafts follow the person's regions, the broker list and the date on their own (KTD15), and the person's page shows the filled-in letter for each law (KTD4). Confirmation codes and request letters go out over SMTP from the work mailbox through one background sender thread in `serve` (KTD5, KTD6). Approval is a form on the person's page in the Ingress panel (KTD10). Migration 7 adds the approval, letter and ledger data (KTD1).
- **Authority:** the user's messages beat this plan. Inside the plan, Requirements (R) win on behaviour, Key Technical Decisions (KTD) win on mechanism, and units follow both. `docs/konzept.md` holds product intent for later slices; U11 updates it where this plan's decisions change it.
- **Execution profile:** `ce-work`, strictly ub-mode: data shape first, failing test first, illegal states unrepresentable, parse at the boundary, pure core with a thin I/O shell, idempotent writes, one small commit per unit with why, what and proof, an action log at the end, the glossary kept current. Stage files by explicit path only.
- **Stop conditions:** stop and ask when work would:
  - connect to any real mail server, or to any SMTP or IMAP host other than a local fake (the real-Gmail check in R26 is the user's step, run only after the user's explicit go);
  - send a letter or code before the owner's approval or request on the panel, approve a draft by anything but the owner's click, or send from any address other than the work mailbox;
  - put the app password or `SUPERVISOR_TOKEN` into a log line, the database, a mail, an HA state, attribute or notification, a panel response, a test fixture or the repository;
  - put a birth date, an ID document, a phone number, a postal address or an unconfirmed address into a letter;
  - send for a region outside the first build-out (EU and US);
  - put a real mailbox address, a real password or household data anywhere in the repository;
  - add a runtime dependency outside the standard library, JavaScript in the panel, or a custom integration;
  - touch the untracked `*.sh`, `umzug-*.md` or `.impeccable/` in the repo root, or push.
- **Who finishes:** U1–U12 are implemented via `ce-work` on branch `feat/slice-1-broker-sync`, including the Docker smoke run, and released as 0.6.0. The user rebuilds the app in Home Assistant, sets the SMTP options and runs the real-Gmail check in steps, each after an explicit go (R26). Nothing is pushed.
- **Baseline:** the plan builds on branch `feat/slice-1-broker-sync` at `dcbd26c`, app 0.5.0. That baseline holds the redesigned panel with its region picker (0.4.0 and later) and the dashboard card (0.5.0, `docs/plans/2026-12-18-0230-feat-dashboard-card-plan.md`). The card reads the person sensor's state and its `regions` and `drafts` attributes, and the work mailbox sensor; 6a keeps all of them and teaches the card the new progress (R20, U9).

---

## Product Contract

Product Contract preservation: changed: R9, R10, R12, AE3, AE6, Scope Boundaries, Q4, Q9, Q12; added R27, R28, AE9, Q13, Q14. Why: the user decided on 2026-12-18 that drafts are derived automatically, the draft buttons go away, and the owner sees the filled-in letter before approving. Second update, 2026-12-18: changed R20 (the dashboard card shows the new progress), R24 (release 0.6.0), AE2 (the odd name is stored, not added); added R29 and AE10 (name rule at add and rename); Open Questions Q1–Q14 became Settled Questions. Why: the user accepted every default ("Ja, 6a bauen"), and the dashboard card shipped as 0.5.0 after this plan was written.

### Summary

The app keeps each person's drafts up to date by itself: one per broker and law that applies to the person's regions, following region changes, broker syncs and the date, with no button to create or discard them. The owner of a person can confirm each of the person's mail addresses with a six-digit code that the app mails from the work mailbox. On the person's page the owner reads the letter each law produces, filled in with the person's name and confirmed addresses, and the brokers it will go to. Once at least one address is confirmed, the owner approves with one ticked confirmation; drafts that appear later wait for the next approval. A sender thread then mails one letter per broker from the work mailbox, paced under a daily limit, and records reference, Message-ID, recipient and time of each letter. A broker's mail that arrives after the first letter to it counts as a reply, not as new evidence. The person's sensor gains counts of approved and sent requests.

### Problem Frame

Slice 5 left every person with hundreds of drafts and no way to send them. The drafts are also invisible: a draft is a row without letter text, made by the button **Entwürfe anlegen**, whose only visible effect is a number. A manual step that creates something the owner cannot look at adds work and no control; the control belongs where the owner reads the letter. The concept's premise is that the request itself is the scan, so nothing protects a person until requests actually go out. Three rules block a naive "send all drafts" button. A request must only name addresses the person controls, or the app could ask brokers about a stranger's data; until now no address can be confirmed. Nobody wants hundreds of legal letters to leave in their name without seeing them first. And the work mailbox's scan would read every broker reply as fresh evidence, which raises sensors, sends notifications and, once evidence triggers drafts, sends more requests.

Research added three constraints. Consumer Gmail allows 500 mails a day, shared by every person's letters and every code mail, so one person's batch of about 800 drafts takes days. A broker may treat the shared mailbox as an agent and ask for proof of authority, and outside California US laws let agents only opt out. The upstream law table has no Art. 15 text and no broker category, so the letter text and the address-trader rule have no data to stand on.

### Key Decisions

- **Requests and code mails leave only from the shared work mailbox.** (session-settled: user-directed — chosen over sending from a person's own address: nobody should send from their own mail.) Governs R1, R13.
- **The first build-out covers only EU and US legal regions.** (session-settled: user-directed — chosen over every upstream region at once: effort per law.) Governs R10.
- **The app password lives only in the app options.** (session-settled: user-approved — chosen over encrypting it in the database: the key would sit on the same disk.) Governs R22.
- **Stdlib-only Python 3.14 runtime, English code, German panel text, English public texts without emoji, a publishable app without household data.** (session-settled: user-directed — chosen over third-party runtime dependencies and over German public texts: a public app repository for others.) Governs R23, R24.
- **Drafts are derived automatically; the buttons Entwürfe anlegen and Alle Entwürfe verwerfen go away, and the owner sees the filled-in letter before approving.** (session-settled: user-directed — chosen over the manual draft buttons from Slice 5: a draft has no visible content, so creating it by hand gives the owner work without control.) Governs R9, R12, R27, R28.
- **Nothing is sent without the owner's explicit approval on the panel.** The concept has required this since the brainstorm; automatic drafts do not change it. Governs R8, R9, R28.
- **Mail addresses are confirmed by a code sent by mail before they are protected or named in a request.** Approved in the concept, row 6. Governs R1–R7.
- **A broker's mail after the first letter to it is a reply, not evidence.** Otherwise requests and replies feed each other (concept, row 6). Governs R19.
- **Every open question takes the plan's default.** (session-settled: user-approved — chosen over answering Q1–Q14 one by one: the user accepted every default on 2026-12-18 with "Ja, 6a bauen".) Governs R10, R11, R14, R20, R29; see Settled Questions.
- **Letters never carry an ID document or a birth date; the postal address goes only to address traders.** The concept's data-minimisation rule. Conflict call-out: no broker category exists in the code or in upstream's data, so in 6a no broker is an address trader and no letter carries a postal address. The concept's second case, "brokers that ask for it", needs reply recognition and belongs to 6b. Governs R14.

### Requirements

**Confirming mail addresses**

- R1. On a person's page, the owner can ask for a confirmation code for each current, unconfirmed mail address. The app mails the code from the work mailbox to that address.
- R2. The owner enters the code on the panel. A correct, valid code confirms the address; a wrong one uses up one of five attempts.
- R3. A code is valid for 24 hours from sending and works once. It dies after five wrong attempts, at an app restart, and when its address is deleted or marked former. A new code can be asked for 10 minutes after the last one. At most 3 codes a day go to one address and at most 3 a day are asked for by one HA user, also when the address is deleted and added again; a request over a limit is refused at once, not queued.
- R4. The code mail has fixed text and the code. It never contains a person's name or any text an HA user typed.
- R5. The work mailbox's own address can never be confirmed as a person's address, in any spelling that delivers to it (for Gmail: dots, `+tag` and `googlemail.com`).
- R6. Confirming an address never announces evidence that already existed for that address when it was confirmed.
- R7. Only confirmed addresses are protected. They alone link evidence to a person, as today, and they alone appear in letters. A confirmed address stays confirmed when it is marked former.

**Drafts**

- R12. The app keeps each person's drafts to this rule:
  - it adds a draft for every broker and law that applies to one of the person's first-build-out regions and has neither an open request (draft or approved) nor a letter for this person that was sent, or may have been sent, in the last 6 months (R10);
  - it removes a draft whose broker and law no longer apply, and updates a draft whose basis or regions changed;
  - it never changes a request past draft and never creates a second open request for the same person, broker and law.

  A draft for a broker that got a letter earlier is the next round and refers to the previous one. Deriving again with unchanged inputs changes nothing.
- R27. Drafts follow their inputs without any button: after every change to a person on the panel or the command line, after every upstream sync, and once in every cycle, so a law that comes into force or an interval that ends counts within one cycle. The panel has no button to create or discard drafts.

**Approving**

- R8. Nothing reaches a broker before the owner approves it on the person's page. One approval covers all of the person's sendable drafts and needs a ticked confirmation.
- R9. Before approving, the owner sees what will be sent:
  - the letter of each law, filled in with the person's name and confirmed addresses as a broker will receive it;
  - each broker with the address its letter goes to, and the number of brokers per law;
  - the number of drafts that cannot be sent and why, and the estimated number of days at the daily limit.

  The person's page shows the letters and brokers whenever the person has drafts or approved requests not yet sent, also before an address is confirmed and without SMTP settings.
- R28. An approval covers only the drafts the owner saw when approving. A draft derived later, for a new broker, a new region or the next round, stays a draft until the owner approves again.
- R10. A draft is sendable only if all of these hold:
  - the person has an owner and at least one confirmed current address;
  - the person's name contains only letters, spaces, hyphens, apostrophes and periods;
  - the broker still applies to one of the person's first-build-out regions under the draft's law;
  - the broker has a usable mail address: one plain address, not the work mailbox and not an address of any person;
  - no letter to that broker for this person was sent, or may have been sent, in the last 6 months.

  This is checked at approval and again right before sending. A request also returns to draft at sending time when its recipient or its letter text differs from what the owner approved, for example after an upstream sync or a change to the person's name or confirmed addresses (Q13).
- R11. The owner can withdraw the approval of everything not yet handed to the mail server. The owner can queue again any request whose delivery was refused or is unknown; a withdrawn unknown letter still counts for the 6-month interval.
- R29. A person's name must follow R10's name rule when the person is added, on the panel and on the command line, and when the owner renames the person on the person's page. A person stored before 0.6.0 with an unusable name keeps it until renamed; its drafts show `name_not_usable` (Q12).

**Sending**

- R13. Letters leave only from the work mailbox over SMTP with TLS: one mail per person and broker, covering every law of the approved requests. Each mail carries a reference that is unique in the app, in its subject and its body.
- R14. A letter names the person and the person's confirmed addresses, current and former, and nothing else about them. It never names a phone number, a postal address, an unconfirmed address or the work mailbox's login.
- R15. The app sends at most `daily_send_limit` mails in any 24 hours, code mails included, with a pause of at least one minute between two mails. Code mails go before letters.
- R16. When the server reports a daily quota, rate limiting, suspected spam or a refused login, all sending pauses. Quota, rate and spam pauses survive a restart. A refused login pauses until the app restarts. The panel and the work mailbox sensor show the pause.
- R17. The app never sends a letter twice on its own. A letter whose content was handed over but not confirmed by the server, including after a crash, is marked "unknown" and waits for the owner (R11).
- R18. Each letter keeps its reference, Message-ID, recipient, sender address, the laws it covered, state and time until its person is deleted. Which brokers were ever written to, and when first, is kept even after.

**Replies**

- R19. A broker's mail that reaches the work mailbox at or after the first letter to that broker is a reply. It neither creates nor widens evidence, so it raises no sensor, triggers no notification and starts no draft.

**What people see**

- R20. A person's sensor keeps its state (brokers that apply) and its attributes `regions` and `drafts`, and gains `approved`, `sent` and `needs_attention` (unknown or refused). The work mailbox sensor keeps its state and attributes and gains `sending` (`off`, `ready`, `paused`, `blocked`) and `sent_24h`. No sensor shows an address, a region name, a broker or a reference. The dashboard card shows each person's approved and sent counts and any letters that need attention, and the work mailbox's sending state and mails in the last 24 hours, with the panel's German labels.
- R21. Without SMTP settings, the code and approval buttons are absent and the page says how to set up sending. Nothing is queued to go out later.

**Secrets, data and documentation**

- R22. The app password never appears in the database, a log line, an error, a panel response, an HA state, attribute or notification, a mail, a test fixture or the repository. Tests prove this on every new path with an invented sentinel.
- R23. Code and tests use only invented `example.org`-style data for persons, addresses and mailboxes. No real mailbox address enters the repository.
- R24. README, DOCS.md and CHANGELOG describe sending in English without emoji. The concept, glossary and installation guide, which are German, describe Slice 6a as built and record this plan's reversible decisions. The app version becomes 0.6.0, with a CHANGELOG entry for it.
- R25. The app keeps security rating 8.
- R26. The user checks sending against the real Gmail account in separate steps, each started only after the user's explicit go. The steps are: the connection test with SMTP, one code to the user's own address, then a first broker batch with a low daily limit.

### Acceptance Examples

- AE1. Covers R1–R3, R6. **Given** Erika Muster with `erika@example.org` unconfirmed and evidence for broker `acme` already stored under that address, **when** the owner asks for a code, the fake mail server receives it and the owner enters it, **then** the address shows as confirmed and no notification names a new broker for Erika. **When** the owner enters a wrong code five times, **then** the code dies and the page offers a new one.
- AE2. Covers R4, R5. **Given** a person stored before 0.6.0 under the name `<b>Ruf an</b>`, **when** a code is sent, **then** the mail contains neither that name nor any other text the user typed. **Given** the work mailbox address is added to a person, **when** the owner asks for a code, **then** the page refuses and no mail is sent; the same holds for a dotted or `+tag` spelling of it.
- AE3. Covers R8, R9, R21. **Given** Erika has 807 drafts and a confirmed address, **when** the owner opens her page, **then** it shows the GDPR letter with Erika's name and confirmed address, and the brokers it goes to. **When** the owner opens the approval dialog, **then** the fake mail server has received nothing, and the dialog shows counts per law, the drafts that cannot be sent with their reasons, and an estimate in days. **Given** no SMTP host is set, **then** the letter is still shown, and neither the code nor the approval button is.
- AE4. Covers R10, R13–R15, R18. **Given** Erika is approved in `eu` and `california`, **when** the sender runs, **then** each broker that applies under both GDPR and CCPA gets one mail with both sections, a reference in subject and body, Erika's name and confirmed addresses only, and at most `daily_send_limit` mails arrive in 24 hours.
- AE5. Covers R16, R17. **Given** the fake server answers `550 5.4.5` to a letter, **then** sending pauses for 24 hours, also across a restart, and the work mailbox sensor shows `paused`. **Given** the connection drops after the mail content was handed over, **then** the letter is `unknown`, is not sent again on its own, and appears under `needs_attention`.
- AE6. Covers R11, R12. **Given** Erika's requests are approved and partly sent, **when** the owner withdraws, **then** the unsent ones are drafts again and the sent ones stay sent. **When** the next cycle derives drafts again, **then** no new draft appears for a broker already approved or mailed in the last 6 months.
- AE7. Covers R18, R19. **Given** a letter to `acme` was sent at 10:00, **when** a scan finds mail from `acme` at 09:00 and at 11:00, **then** only the 09:00 mail counts as evidence. **When** Erika is deleted, **then** a later mail from `acme` still counts as a reply.
- AE8. Covers R22. **Given** an invented sentinel password, **when** the app sends codes and letters, fails a login and serves the panel, **then** the sentinel appears only in the SMTP and IMAP login exchange. It appears in no mail, log line, panel response, request body to Core, or file under `/data` other than `options.json`.
- AE9. Covers R12, R27, R28. **Given** Erika lives in `eu` and the owner has approved all her drafts, **when** a sync adds broker `newco` that applies in `eu`, **then** after that cycle Erika has one draft for `newco`, it is not approved, and no letter to `newco` reaches the fake mail server until the owner approves again. **When** the owner removes `eu`, **then** Erika's GDPR drafts disappear at once, and her approved, unsent GDPR requests return to draft at sending time (R10) and disappear at the next derivation.
- AE10. Covers R29, R10. **Given** the owner adds a person named `Erika 2`, **then** the panel refuses the name with a field error and adds nobody. **Given** a person stored as `Erika (alt)` with drafts and a confirmed address, **then** the page shows the reason `name_not_usable` and no approval button; **when** the owner renames her `Erika Muster`, **then** the preview names `Erika Muster`, the drafts are unchanged, and the approval button appears.

### Scope Boundaries

- No reply recognition, request states after "sent", deadlines, reminders or escalation (6b).
- No periodic sending. Derivation (R27) brings back each broker's next round after 6 months, but every round waits for the owner's approval (R28).
- No drafts for brokers that derivation does not cover, such as a broker with evidence outside the person's regions (6b).
- No web-form submission: brokers without a mail address stay drafts and are counted as "nur per Formular".
- No letter languages other than English.
- Considered and not built:
  - Reconciling "unknown" letters by searching the Sent folder over IMAP. The owner sees them and decides (R11, R17). Revisit if unknown letters turn out to be common.
  - Taking turns between persons in the send queue. Letters go in approval order, so one large batch delays a later one by days; the panel shows the estimate (R9). Revisit when two household members approve at the same time in practice.
  - Plus-addressing (`work+ref@…`) in `Reply-To`. The reference in subject and body is the matching key for 6b; some broker systems drop `+`. Revisit in 6b if subject matching fails.
  - A phone notification when sending pauses. The pause shows on the sensor and the panel (R16, R20). Revisit if a pause goes unnoticed for days.
  - A separate signal when an upstream law-text change returns an approved batch to draft. The approved count falls and `drafts` rises on the sensor and the page (R20), and one approval re-stamps the batch (U6). Revisit if a batch stalls unnoticed for days.
  - A phone notification when new drafts wait for approval. The person sensor's `drafts` attribute shows them (R20, Q9). Revisit if a next round after 6 months goes unapproved for weeks.
  - A signed authorisation document attached to letters. It goes only to a broker that asks for one, which needs 6b (see Settled Questions, Q1).
  - Checking that a person's HA user still exists. The Core REST API cannot list users. Approval needs the owner's own panel request, so the user existed then; DOCS explains how an admin stops an orphaned person's queue (see Assumptions).
  - One confirmed owner of an address across persons. Two persons may share an address and each confirms it; the per-address code limit bounds guessing (KTD7). Revisit if shared addresses cause wrong notices.
  - A lifetime cap on wrong code attempts per address. Three codes a day with five attempts each keeps guessing below one in 60,000 a day per address.
  - A per-owner share of the daily letter budget. Letters go in approval order (see above).
  - Making the panel's SMTP login test admin-only. A refused login there means the password in the options is wrong, which also stops the sender; sharing the block is correct.
  - California's Delete Request and Opt-out Platform (DROP). A resident enrols themselves; the app does not create accounts. DOCS points to it.

#### Deferred to Follow-Up Work

- 6b: recognise replies by reference and Message-ID, record states after "sent" (receipt confirmed, deleted, no data, form, ID asked, refused), deadlines and reminders, and show "geantwortet" and "gelöscht" on the person sensor.
- 6b: drafts that new evidence triggers beyond derivation, for a broker outside the person's regions, with the trigger recorded.
- 6b: the postal address for brokers that ask for it, and a broker category source for address traders.
- 6b: the authorisation document for a broker that asks for proof of authority.
- Bounce (DSN) handling, so a refused delivery after acceptance shows up.
- German letters for German brokers, once broker country data exists.
- OAuth instead of the app password, if Google ends app passwords.

### Settled Questions

The user accepted the default of every question on 2026-12-18 ("Ja, 6a bauen"). Each entry keeps the question, the default that now holds, and the rejected alternative; "Built in" names the units that implement it. None blocks implementation.

- Q1. **Settled 2026-12-18, default accepted.** **In whose voice is the letter written?** Holds: first person from the data subject, naming the work mailbox as the address the person chose for this correspondence, and offering verification through the person's confirmed address. The alternative is an openly agent letter with a signed authorisation on file. Under EDPB guidance a controller may ask an agent for proof of authority, and under CCPA §7063 a business may demand signed permission; most other US state laws let agents only opt out. Built in U3, U11.
- Q2. **Settled 2026-12-18, default accepted.** **Is the code mail the person's consent?** Holds: yes. Its fixed text says that the household's work mailbox will send data-protection requests in the recipient's name and that passing on the code agrees to it. The confirmation time is the consent time. Built in U3, U5.
- Q3. **Settled 2026-12-18, default accepted.** **What may a letter say about the person?** Holds: name and confirmed addresses, current and former. No phone number, no postal address. Built in U3.
- Q4. **Settled 2026-12-18, default accepted.** **How fine is approval?** Now that drafts appear on their own, approval is the owner's only step. Holds: all sendable drafts of one person at once, exactly the set the page showed; drafts derived later wait for a new approval (R28). Alternatives: per law, or per broker. An approval that also covers future drafts is ruled out by the decision that nothing goes out without the owner's click. Built in U6.
- Q5. **Settled 2026-12-18, default accepted.** **Is the 6-month minimum interval a hard rule?** Holds: a hard hold in 6a; the only override is queuing an unknown or refused letter again (Q11). The concept says "warning when less", which implies an override. Built in U2, U6.
- Q6. **Settled 2026-12-18, default accepted.** **What happens to a letter whose delivery is unknown?** Holds: never resent automatically. The owner queues it again or withdraws it. The alternative is to resend after 24 hours and accept a possible duplicate. Built in U7.
- Q7. **Settled 2026-12-18, default accepted.** **What is the daily limit?** Holds: option `daily_send_limit`, 100 by default, 1 to 450, with up to 5 of them kept for code mails (half the limit below 10, so a limit of 3 still lets two letters out). A new Gmail account should stay low for its first weeks. Built in U2, U4.
- Q8. **Settled 2026-12-18, default accepted.** **Which recipients does the real-Gmail check use?** Holds: first the connection test, then one code to the user's own address. Only after a separate go: one real person's batch with `daily_send_limit` at 3 for the first day. Built in U11.
- Q9. **Settled 2026-12-18, default accepted.** **What should the person sensor show now that drafts move on their own?** Holds: the state stays "zutreffende Broker", the attribute `drafts` keeps its name and counts open drafts, which now change after syncs and region changes without any press, and the progress goes into the new attributes. The alternative renames `drafts` to say that it waits for approval; that breaks the tile cards DOCS.md tells users to build. Built in U9, U11.
- Q10. **Settled 2026-12-18, default accepted.** **California residents: email or DROP?** Holds: send the CCPA letters by email as drafted, and point to DROP in DOCS. Built in U11.
- Q11. **Settled 2026-12-18, default accepted.** **Does queuing an unknown letter again override the 6-month hold?** R10 blocks a broker that "may have been" written to, Q5 allows no override, yet R11 and Q6 let the owner queue an unknown letter again. Holds: yes, queuing again is the owner's explicit override for that one letter, and only `unknown` and `refused` letters can be queued again. A letter Gmail accepted that later bounces stays `sent` and holds the broker for 6 months until 6b reads bounces; the alternative is to let the owner queue `sent` letters again too, with a duplicate warning. Built in U2, U6.
- Q12. **Settled 2026-12-18, default accepted.** **How does an owner fix a person name that letters cannot use?** A name with digits, brackets or `@` makes every draft unsendable (R10), and the panel had no rename form. Holds: check the name against R10's rule when a person is added, on the panel and the command line, and add a rename form to the person page (R29). The alternative is a reason line that tells the owner to delete and add the person again, which also drops confirmed addresses. A rename changes no draft, because drafts do not depend on the name, but it changes the letter preview. Approved, unsent requests stay approved; their stored hashes now differ, so the page offers "Freigeben…" again and one approval re-stamps them (U6), and any not re-stamped return to draft at claim time (Q13, KTD2). Built in U2 (the shared name rule) and U6 (the add-time check and the rename form).
- Q13. **Settled 2026-12-18, default accepted.** **Does a change to the person's name or confirmed addresses after approval stop the approved letters?** Holds: yes. An approved request whose letter, as rendered at claim time, names the person differently from what the owner saw returns to draft and waits for a new approval (R10, KTD2). Confirming a second address in the middle of a 9-day batch therefore needs one more click. The alternative pins only the recipient and the law text, as before, and lets a letter name an address confirmed after the approval. Built in U3, U6, U7.
- Q14. **Settled 2026-12-18, default accepted.** **Should a queued letter wait for a law derived later for the same broker?** When the owner adds `california` while a broker's approved GDPR letter is still queued, the GDPR letter goes out alone, and the 6-month interval (KTD2) then holds the new CCPA draft for that broker. Holds: send as approved and let the CCPA draft wait for the interval, as the plan builds. The alternative holds the queued letter until the new draft is approved, so both laws go in one letter. Built in U7.

---

## Planning Contract

### Key Technical Decisions

- KTD1. **Migration 7 rebuilds `request` and adds five tables; it never touches `person`.** Migration 7 is still the next free number: at `dcbd26c` (0.5.0) `store._MIGRATIONS` holds six scripts, the last adding `person.ha_key` and `notified_broker`; the card slice added none.
  - `request` gets `status` in `draft`, `approved` or `sent`, plus `approved_at`, `approved_recipient`, `approved_text_sha` (SHA-256 of the law's letter preview the owner saw, KTD4), `approved_broker_sha` (SHA-256 of the broker name and effective subject as rendered at approval, KTD4) and `letter_id`. `trigger` allows only `derived` (KTD15); Slice 5's `manual` goes away with its button.
    - `(letter_id, person_id, broker_key)` is a composite foreign key to `letter (id, person_id, broker_key)`, with no `ON DELETE` action. `letter` carries `UNIQUE (id, person_id, broker_key)`, so a request can only link to a letter of its own person and broker. `ON DELETE SET NULL` was rejected: it fails a person delete or not depending on table creation order, because the nulled row then breaks the status CHECK.
    - CHECKs: a draft has no approval columns and no `letter_id`; an approved or sent request has all approval columns; a sent request has `letter_id`.
  - The partial unique index becomes one over open requests (`status IN ('draft','approved')`), under a new name, plus an index on `letter_id`.
  - New tables:
    - `letter`: person (cascade), broker key, recipient, sender, the laws covered (JSON), `reference` (unique, random), `message_id` (unique), `state` in `sending`, `sent`, `unknown`, `refused` or `superseded`, `smtp_code`, `created_at`, `sent_at`. CHECKs: `sent_at` is set exactly for `sent`, and `refused` has `smtp_code`. A partial unique index allows at most one letter in `sending`.
    - `contacted_broker`: broker key (primary key) and `first_sent_at`, with no person.
    - `email_code`: identity (unique, cascade), state `queued` or `sent`, MAC and expiry (both set exactly for `sent`), `attempts_left` with `CHECK (attempts_left BETWEEN 0 AND 5)`.
    - `send_log`: kind (`code` or `letter`), time, and for codes the requesting owner and a SHA-256 of the normalised address. No person ID, no address in clear.
    - `send_pause`: one row with until and reason.
  - Order inside the migration, which runs in one transaction with foreign keys on:
    1. create `letter` and the other new tables;
    2. create `request_v2`, with `previous_id REFERENCES request_v2 (id)`, so the rename rewrites the reference and the drop never trips over it;
    3. copy every row with its `id` as a draft with trigger `derived`;
    4. drop `request`, rename `request_v2`, create the indexes;
    5. require an empty `PRAGMA foreign_key_check` and equal row counts before `user_version` is set.

  Rejected alternative: keep `request` as drafts only and record approval in a new table. That leaves the concept's state machine split across two tables, and 6b would rebuild `request` anyway. A bake-off was not warranted: both shapes are concrete and the choice is judgment, not development. Implements R8, R11, R12, R17, R18, R27.
- KTD2. **Whether a request may be sent is one pure function, computed and never stored.** `sending.py` takes a request, the person's name, confirmed addresses and owner, every person's addresses, the work mailbox address, the current upstream records and the person's letters per broker. It returns sendable or one reason from a closed set: `no_owner`, `no_confirmed_address`, `name_not_usable`, `no_longer_applies`, `no_mail_contact`, `interval` (with the date it ends). The name rule is one pure predicate, `people.usable_name`, that R29's add and rename checks share. Approval and the sender both call it (R10). The panel counts the reasons over the person's drafts at read time, like evidence strength. The interval is 183 days per person and broker, across laws, measured from the `created_at` of the person's letters in state `sending`, `sent` or `unknown`; `refused` and `superseded` letters do not count. Derivation never adds a draft inside the interval but keeps one that is already stored (KTD15), so a draft shows `interval` after a withdraw, a claim-time return, or a letter to the same broker under another law. At sending time the sender also compares the resolved recipient, the hash of the law's preview (KTD4) and the hash of the broker part with `approved_recipient`, `approved_text_sha` and `approved_broker_sha`; a difference returns the request to draft (R10, Q13). Implements R10, R12.
- KTD3. **The recipient comes from a pure contact resolver over the upstream records.** `contacts.py` follows upstream's correction rules:
  1. a `found` contact flagged `preferred` wins;
  2. otherwise the registry `email`, unless it is listed as a dead address;
  3. otherwise a `found` email;
  4. otherwise none, so the broker is form-only.

  An alias resolves through its main entry, as the matching code already does. Upstream is a public third-party repository on a moving branch, so a candidate counts only as one strict ASCII address: local part and domain without display name, angle brackets, comma, whitespace or control characters, and a domain that passes `domains.encode_domain`. A candidate that fails, or equals the work mailbox or any person's address, gives no contact. The sender resolves again at claim time and stores the address used on the letter. Implements R10, R13, R18.
- KTD4. **Letters are rendered by a pure module from fixed English templates.** `letters.py` builds one plain-text UTF-8 message per person and broker:
  - Subject: `Data protection request [DBS-<reference>]`, or upstream's `request_subject` followed by the bracket. Upstream's subject is used only when it is printable, at most 120 characters and free of `[DBS-`; otherwise the fixed subject applies. The broker's name from upstream follows the same rule (one printable line of at most 120 characters, else the broker key), because it is untrusted text in a letter in the person's name. The reference is 10 random base32 characters, never derived from a row ID, because SQLite reuses IDs after a delete.
  - Body: an opening in the person's voice (Q1), the person's name and confirmed addresses (R14), then one section per law of the claimed requests.
    - GDPR: own text for Art. 15 including the source under Art. 15(1)(g), followed by upstream's `gdpr` text, which covers Art. 17(1) and the objection under Art. 21(1) and 21(2).
    - CCPA: own text for know, delete and opt-out of sale and sharing.
    - Every other first-build-out law, and `us_other`: upstream's law text for that law.
  - Closing: the deadline from the law table, a sentence offering verification through the confirmed address with no ID, and the reference again. A later round names the previous round's reference and date.
  - Headers: `From` is the work mailbox address. `Message-ID` is a random token at the work address's domain; `email.utils.make_msgid` is not used, because it embeds the process ID and the time.

  The upstream texts already cover deletion and opt-out in the first person; only GDPR access and CCPA need own wording. A voluntary basis never quotes a statute's text, because `us_other` is the only voluntary law in the first build-out and has its own upstream text. The code mail is a second fixed German template with the code as its only variable (R4).

  The preview of a law renders the same templates for one law, filled in with the person's name and confirmed addresses. Placeholders stand in for the broker's name, the reference and a previous round; with no confirmed address, a marked placeholder line stands in for the addresses. `approved_text_sha` is the SHA-256 of that preview, so the page, the approval and the claim compare the same text (R9, R10). Implements R4, R9, R13, R14.
- KTD5. **`smtp_client.py` is the only module that imports `smtplib`.** Port 465 uses implicit TLS; any other port must offer STARTTLS, or the connection fails. Both use `ssl.create_default_context()` and a 30-second timeout. It runs the SMTP steps one at a time (EHLO, login, MAIL, RCPT, DATA, QUIT), so it knows whether the mail content was already handed over. Every call ends in one outcome from a closed set:
  - `Sent`
  - `Unknown`: the connection was lost after DATA started
  - `Refused(code)`: a 5xx answer to RCPT or DATA
  - `Transient(code)`: any other 4xx
  - `Quota`: 5.4.5
  - `RateLimited`: 421 4.7.x or 454
  - `Spam`: 5.7.1. A 550 5.7.1 at RCPT or after DATA is about that one mail and carries its code; a 5.7.1 before RCPT carries none and is about the account (decided 2026-12-20 after review, commit 59663f3)
  - `LoginRefused`: 535 or 534
  - `ConnectFailed`
  - `TlsFailed`

  Codes are kept as numbers only and the server's text is dropped, because it can contain addresses. Every `smtplib` and `ssl` error is mapped with `raise … from None`, like `imap_client._failures`, and no outcome keeps an exception or traceback, whose frames hold the password. Like `imap_client.open_mailbox`, it drops every reference to the `smtplib` object in `finally`, because `SMTP.login` stores the password on it. The debug level is never set; a structural test forbids `set_debuglevel`, because it prints the AUTH line. EHLO uses the fixed name `localhost`, so the container's host name never reaches a broker. The structural test `MailSendingTest` becomes an allow-list for this one module. Implements R13, R16, R17, R22.
- KTD6. **One daemon sender thread owns all outgoing mail.** `sender.py` follows `PublisherThread`. It waits on an event, which the panel sets after a code request, an approval or a requeue, with a 60-second tick. On each wake:
  1. If an earlier pass holds a known outcome it could not record, it records that first and claims nothing new, like `Publisher._unrecorded`.
  2. It reads its plan inside one short transaction: the pause row, the 24-hour count from `send_log`, the time since the last send and the next item. A queued code comes first. Otherwise it takes the person and broker of the oldest approval, with every approved, unclaimed request of that person and broker, whatever its `approved_at`.
  3. If the item can go, it claims it in the same transaction. A letter claim re-checks KTD2, renders the full message (KTD4) and validates it. A request that `no_longer_applies` returns to draft alone. Any other failure, including a changed recipient, preview hash or broker-part hash, returns all of that person and broker's requests to draft, so a broker never gets one law alone because another law's text changed. When nothing is left, the pass moves on to the next item. Otherwise the remaining requests are linked to a new `letter` row in state `sending`, with reference, Message-ID, recipient, sender and laws. A `send_log` row is added and its row ID kept in memory. The transaction is committed before any network traffic.
  4. It sends over KTD5 with no transaction open.
  5. It records the outcome in a second short transaction:
     - `Sent`: the letter and its requests become sent.
     - `Unknown`: the letter becomes unknown.
     - `Refused`: the letter becomes refused.
     - `Spam` with a code, a 550 5.7.1 at RCPT or after DATA: the letter becomes refused and waits for the owner's requeue, and all sending pauses for 24 hours like any `Spam`. A code mail with that answer is dropped like a refused one. Decided 2026-12-20 after review (commit 59663f3): counting it among the outcomes before DATA freed the letter, so the same letter was claimed first after every pause, got the same answer and paused all sending again each day.
     - Every outcome before DATA (`Transient`, `Quota`, `RateLimited`, `Spam` without a code, a 5.7.1 before RCPT that stays a 24-hour pause, `LoginRefused`, `ConnectFailed`, `TlsFailed`): the requests' `letter_id` is cleared, then the letter row and its `send_log` row are deleted, so the requests are free and the budget counts only mail handed over. `Quota`, `RateLimited` and `Spam` also write the pause row. `LoginRefused` also sets an in-memory block until restart, shared with the panel's connection test. For a code, the same outcomes delete only its `send_log` row and leave the code `queued`, so a later pass sends it after the pause; `Refused` deletes the code row and keeps the `send_log` row, so the identity shows "Code senden" again; `Unknown` counts as sent.

     For `Sent` and `Unknown`, the same transaction upserts `contacted_broker` from values held in memory, keeping the earlier `first_sent_at`, which is the letter's `created_at`. An update that finds no letter, because the person was deleted meanwhile, changes nothing and raises nothing, and `contacted_broker` is still written.

  `serve` runs the start-time recovery once, before the panel and the sender start, and no other command runs it. It turns every letter still in `sending` into `unknown` with its `contacted_broker` row, and deletes every `email_code` row, because the code key lived only in the old process (KTD8). Accepted window: a crash between the claim commit and DATA leaves an `unknown` letter for mail that never left, and that broker's later mail counts as replies. The pause between two mails is 60 to 120 seconds, chosen at random. The thread runs only when the mailbox and `smtp_host` are set. Implements R13, R15–R18.
- KTD7. **The daily budget counts `send_log` rows over a rolling 24 hours.**
  - Codes keep a reserve of `min(5, daily_send_limit // 2)` mails. A letter may go while fewer than `daily_send_limit` minus the reserve letters, and fewer than `daily_send_limit` mails of any kind, went out in the last 24 hours. Codes may use the whole limit and at most 20 a day. The reserve is Q7's 5 from a limit of 10 upward; below that it shrinks, so the low first-day limit of Q8 still lets letters out (2 letters at a limit of 3).
  - Codes are also limited to 3 a day per owner and 3 a day per address hash, counted in the same log, so deleting and adding an address again does not reset them (R3). At request time the count also includes the owner's and the address hash's `queued` `email_code` rows, so codes queued faster than the sender's pacing cannot pass the limit.
  - Pauses: `Quota` 24 hours, `Spam` 24 hours, `RateLimited` 2 hours.
  - The log is pruned to the last 7 days in the claim transaction.

  Implements R3, R15, R16.
- KTD8. **Codes are six random digits, stored only as an HMAC under a key that lives in the process.**
  - Generation: `confirmation.py` makes the code with `secrets` at send time inside the sender. The plain code exists only in memory and in the mail. The row stores `hmac-sha256(process_key, identity_id || code)`, and `hmac.compare_digest` checks it. `record_code_sent` updates only a row that is still `queued`.
  - Request: asking for a code writes a `queued` row, scoped to the owner in SQL like `people`'s owned functions.
  - Refusals, checked before anything is queued: a former, confirmed or unknown identity; an address that delivers to the work mailbox, compared in canonical form (for `gmail.com` and `googlemail.com`: dots and `+tag` removed, `googlemail.com` read as `gmail.com`); a request within 10 minutes of the last one; and any limit of KTD7.
  - Entry: the code field parses as exactly six ASCII digits, `[0-9]{6}`. Every check runs in one `BEGIN IMMEDIATE` transaction that reads the row, decrements `attempts_left` with a guarded update, compares, and commits. It returns a closed outcome (`confirmed`, `wrong`, `expired`, `no_code`) instead of raising, so a wrong guess is never rolled back, and parallel posts cannot share one attempt.
  - Confirmation: the same transaction sets `identity.verified_at`, deletes the row and inserts every broker key of evidence stored under that address, in every folder role, into `notified_broker` for the person with `ON CONFLICT DO NOTHING` (RR3 from the Slice 5 review). The join is `evidence.mailbox = identity.normalized`; both are normalised the same way.
  - Former or deleted addresses: marking an identity former deletes its code row, and deleting the identity cascades.

  A database copy therefore never reveals a live code; the price is that a restart kills pending codes, the same trade the panel's per-process form key already makes. Implements R1–R7.
- KTD9. **The scan drops reply mail before it becomes an observation.** `scan.run` loads `contacted_broker` once, next to the upstream records. `scan._scan_folder` skips a match when the mail's arrival is at or after that broker's `first_sent_at`. Evidence then never grows from replies, so `ha_store`, the sensor and the notices need no second filter. Broker keys on both sides are canonical, so they join directly. The filter applies to the work mailbox, the only mailbox the app scans; a later scan of a person's own mailbox decides its own rule. Implements R19.
- KTD10. **The panel only queues and wakes; it never talks SMTP inside a request.**
  - New forms:
    - `RequestCode` and `ConfirmCode` on each email item;
    - `ApproveAll`, with the `Field.CONFIRM` checkbox, inside a `popover` dialog like the delete dialog;
    - `WithdrawApproval`;
    - `Requeue`.

    Each form carries one hidden ID and parses at the boundary in `ui_forms.py`. `ApproveAll` also carries a digest: SHA-256 over the sorted (broker key, recipient, broker-part hash, law, preview hash) tuples the page rendered for the person's drafts and approved, unclaimed requests, so it covers the person's name, confirmed addresses, broker names and subjects too.
  - Slice 5's `CreateDrafts` and `DiscardDrafts`, their buttons and their notices go away (R27).
  - All writes are owner-scoped in SQL and call `on_change`, which now wakes the publisher and the sender.
  - The person's page shows, per law, the preview from KTD4 inside a `<details>` element that needs no script, and below it every broker with the address its letter goes to. The approval dialog sits on the same page and shows the counts, reasons and estimate from KTD2 and KTD7.
  - Withdraw clears `letter_id` and returns approved requests to draft; a letter row stays as it is, so an `unknown` one keeps counting for the interval. Requests linked to a letter in `sending` are left untouched, because that letter is being handed over; the send's outcome settles them, and the withdraw notice says one letter is in transit. Requeue acts on one letter: its form carries the letter ID, it marks that `unknown` or `refused` letter `superseded` and clears `letter_id`, so its requests are claimed again. A letter "needs attention" only while it is `unknown` or `refused` and still has linked requests; after a withdraw it has none, so it leaves the attention list, `needs_attention` and the requeue form, while an `unknown` one keeps counting for the interval (KTD2).
  - The connection test on the mailbox page also connects to SMTP and logs in, without sending.
  - `RenamePerson` carries the person ID and the name field. It sits in a `popover` dialog opened by an "Umbenennen" button beside "Person löschen" in the page head, and a refused name re-renders it as a card with the field error, like the delete dialog's refusal. The add-person form parses its name with the same rule (R29).
  - New UI follows the redesigned panel's components in `ui_pages.py` and `style.css`: `_card` sections, `_stat` numbers in `stats`, `badge` and `badge warn`, `list` and `item` rows with `actions`, `_folded` `<details>`, `popover` dialogs, `form-actions`, and `button secondary` or `button danger`. The letter preview is a `<pre>` in a new `letter` class that wraps long lines. Every text comes from `ui_text` in German; no inline style and no script.

  Implements R1, R2, R8, R9, R11, R21, R27, R28, R29.
- KTD11. **Three new options, the new version, an unchanged rating.**
  - New options: `smtp_host` (`str?`), `smtp_port` (`port`, default 465) and `daily_send_limit` (`int(1,450)`, default 100). Login and password are reused from the mailbox options; the sender address is the mailbox address.
  - `settings.py` parses them into `SmtpSettings`, which is present only when the mailbox is set and `smtp_host` is set.
  - `translations/de.yaml` and `en.yaml` describe them.
  - The version becomes 0.6.0 in `config.yaml`, `pyproject.toml`, `uv.lock` and `__init__.__version__`, and `config.yaml`'s description mentions sending after approval. The card module carries the version through `card_resource.build_module`, so the card is re-registered on the first start of 0.6.0.
  - The existing `dashboard_card` option stays as it is.
  - The AppArmor profile already allows any TCP stream; only its comment changes.
  - The security rating stays 8 (R25).

  Implements R21, R24, R25.
- KTD12. **HA state stays a pure function of the snapshot.**
  - `PersonFacts` gains `approved`, `sent` and `needs_attention`. `drafts` keeps its name and counts only drafts (Q9).
  - The work mailbox state gains `sending` and `sent_24h`. The `sending` word is a closed set owned by `ha_state.py`, `SendingWord`: `off`, `ready`, `paused` or `blocked`.
  - `ha_store` reads the counts in the existing snapshot query.
  - The sender wakes the publisher after each recorded send.
  - `PersonFacts` keeps `regions`, and the person sensor keeps its state, `friendly_name` suffix and the attributes `regions` and `drafts`, so the 0.5.0 card and users' tile cards keep working. The work mailbox keeps `last_cycle`, `sync` and `scan`.
  - The dashboard card (`databroker-shield-card.js`) reads the new attributes in its pure `cardView`. A person block adds the numbers "freigegeben" and "gesendet" after the existing three, and a warn badge "Zustellung unklar oder abgelehnt: <n>" when `needs_attention` is above 0, its label the shared `ui_text` constant. The work mailbox block adds a second badge for `sending` (`paused` "Versand pausiert" and `blocked` "Versand gesperrt" as warn, `ready` "Versand bereit" as ok, `off` "Versand aus" as neutral) and the number "gesendet (24 h)". A missing or non-numeric attribute shows "–" like `regions`; a missing `sending` shows no second badge. Labels shared with the panel come from `ui_text`, as `test_card_js.SHARED_LABELS` requires.

  Implements R20.
- KTD13. **Fixed log lines from the sender, written only when its state changes.**
  - `send: on, at most <n> mails a day`
  - `send: paused until <UTC> (<code>)`
  - `send: login refused; sending stops until the app restarts`
  - `send: could not reach the mail server (<outcome>)`
  - `send: <n> letters left as unknown after a restart`
  - `send: unexpected <Class>`

  No line names a person, an address, a broker or a reference. Implements R16, R22.
- KTD14. **The Docker smoke run proves sending against a fake TLS SMTP server.** `smoke_fakes.py` gains an SMTP server as `smtp.test` on 465 with the throwaway CA. It records every message and every SMTP command, answers scripted errors on its control port and accepts the sentinel login. `smtp_host` in the smoke options is `smtp.test`, so a letter to any broker address in the fixture lands in the fake. Implements R1–R22 in the built image.
- KTD15. **Drafts stay stored rows, and one idempotent derivation keeps them equal to R12's rule.** (session-settled: user-directed — chosen over the manual draft buttons from Slice 5: a draft has no visible content, so creating it by hand gives the owner work without control.)
  - Pure core: `requests.drafts_for` takes the person's regions, the upstream records, `now`, the person's stored drafts, approved requests and letters per broker. It returns the target set of drafts, each with broker, law, basis, regions, round and previous request:
    - every applicable broker and law that has a stored draft, whatever the interval;
    - every other applicable broker and law without an approved request, only outside the interval.

    `previous_id` points only at a request in status `sent`, so deleting a draft never breaks a reference.
  - Shell: one function derives for one person or for every person, each person in one short `BEGIN IMMEDIATE` transaction:
    1. insert a missing draft with `ON CONFLICT DO NOTHING`, so it never races an approval;
    2. update a stored draft whose basis or regions differ;
    3. delete a stored draft whose broker and law no longer apply.

    Every statement is limited to `status = 'draft'`. A stored draft that still applies stays, also inside the interval: a withdraw, a claim-time return or a letter to the same broker under another law can leave one there (KTD2). It returns how many drafts it added, changed and removed.
  - Callers:
    - `ingress._submit`, after each person-scoped write committed, for that person; withdraw and requeue are such writes. A busy database there does not fail the request, because the write stands; the next derivation catches up.
    - `requests.approve_owned`, first inside its own transaction, before it compares the digest.
    - `service.run_cycle`, after the sync step whether it succeeded or failed, for every person. It is guarded like the other steps; the status block gets one line when drafts changed or the step failed.
    - The CLI handlers for `sync`, `person add`, `region add` and `region remove`.
  - Time: the cycle covers the date gates in `applicability._in_force` and ending intervals within `interval_hours`, 24 by default.

  A stale draft set is harmless: nothing is sent without approval, and approval derives first and refuses on a changed digest (KTD10). Rejected alternative: compute drafts at read time and store request rows only from approval on. That needs no callers and is never stale, but withdraw and a failed claim check would have no draft row to return to, migration 7 would drop Slice 5's rows, and 6b's evidence trigger would have no row to mark. No bake-off: both shapes are concrete and the choice is judgment. Implements R12, R27, R28.

### High-Level Technical Design

Runtime inside Home Assistant after this slice:

```mermaid
flowchart TB
  USER[Owner in the panel] -->|person changes, code request, code, approve, withdraw| PANEL[ingress.py server thread]
  PANEL -->|owned writes, then derive the person's drafts| DB[(SQLite in /data)]
  PANEL -->|wake| SENDER[sender thread]
  PANEL -->|wake| PUB[publisher thread]
  SENDER -->|claim and record, short transactions| DB
  SENDER -->|smtp_client.py, TLS| SMTP[Work mailbox SMTP server]
  SMTP --> BROKER[Broker inbox]
  SMTP --> PERSON[Person's own inbox: code mail]
  SENDER -->|wake after a send| PUB
  LOOP[serve loop: sync, derive drafts, scan] -->|derive every person's drafts; scan drops replies via contacted_broker| DB
  PUB -->|sensors| CORE[HA Core]
```

Life of a request:

```mermaid
stateDiagram-v2
  [*] --> draft: derived, broker and law apply, no open request, outside the interval (KTD15)
  draft --> draft: derived again, basis or regions updated
  draft --> [*]: derived again, broker and law no longer apply
  draft --> approved: owner approves, sendable (KTD2)
  approved --> draft: owner withdraws (not while its letter is sending), or claim-time check fails
  approved --> approved: claimed into a letter (letter_id set)
  approved --> sent: letter answered 250
  approved --> approved: letter unknown or refused, needs attention
  approved --> approved: owner queues again (letter_id cleared)
  sent --> [*]: 6b continues
```

Life of a letter (one per person and broker):

```mermaid
stateDiagram-v2
  [*] --> sending: claimed, Message-ID and reference stored, committed
  sending --> sent: 250 after DATA
  sending --> unknown: connection lost after DATA, or found in sending at start
  sending --> refused: 5xx to RCPT or DATA
  unknown --> superseded: owner queues again
  refused --> superseded: owner queues again
  sending --> [*]: any failure before DATA: row and budget entry removed, requests free again
```

Life of a confirmation code:

```mermaid
stateDiagram-v2
  [*] --> queued: owner asks, address current and not the work mailbox
  queued --> sent: sender mails it, MAC stored, expires in 24 h
  sent --> [*]: right code: address confirmed, RR3 baseline written
  sent --> [*]: 5 wrong, expired, restart, address former or deleted
  queued --> queued: failure before DATA, sent on a later pass
  queued --> [*]: refused at RCPT, restart, address former or deleted
```

One send, as a sequence:

```mermaid
sequenceDiagram
  participant P as Panel
  participant S as Sender thread
  participant D as Database
  participant M as SMTP server
  P->>D: approve (owner-scoped, one transaction)
  P->>S: wake
  S->>D: BEGIN: pause? budget? next item; re-check; insert letter (sending); send_log; COMMIT
  S->>M: EHLO, login, MAIL, RCPT, DATA
  M-->>S: 250, or an error, or silence
  S->>D: BEGIN: letter sent, requests sent, contacted_broker; COMMIT
  S->>P: (publisher woken for sensors)
```

Data after migration 7:

```mermaid
erDiagram
  person ||--o{ request : "cascade"
  person ||--o{ letter : "cascade"
  letter |o--o{ request : "letter_id, no action"
  identity ||--o| email_code : "cascade"
  request {
    text status "draft, approved, sent"
    text trigger "derived"
    text approved_at
    text approved_text_sha
    text approved_broker_sha
    int letter_id
    int round
    int previous_id
  }
  letter {
    text broker_key
    text recipient
    text sender
    text reference "unique"
    text message_id "unique"
    text state "sending, sent, unknown, refused, superseded"
    text smtp_code
    text sent_at
  }
  contacted_broker {
    text broker_key "primary key"
    text first_sent_at
  }
  email_code {
    int identity_id
    text state "queued, sent"
    text mac
    text expires_at
    int attempts_left
  }
  send_log {
    text kind "code, letter"
    text sent_at
  }
  send_pause {
    text until
    text reason
  }
```

### Output Structure

```text
databroker_shield/
  config.yaml, pyproject.toml, uv.lock, CHANGELOG.md, DOCS.md, README.md   (modified)
  translations/de.yaml, translations/en.yaml                     (modified)
  apparmor.txt                                                   (comment only)
  scripts/docker_smoke.sh, smoke_fakes.py, smoke_ingress.py, card_harness.py   (modified)
  scripts/smoke_send.py                                          (new)
  src/databroker_shield/contacts.py      (new, pure)
  src/databroker_shield/sending.py       (new, pure)
  src/databroker_shield/letters.py       (new, pure)
  src/databroker_shield/confirmation.py  (new)
  src/databroker_shield/smtp_client.py   (new, I/O)
  src/databroker_shield/sender.py        (new, thread)
  src/databroker_shield/__init__.py, store.py, requests.py, people.py, settings.py,
    mailbox_check.py, scan.py, service.py, ha_state.py, ha_store.py, cli.py,
    ingress.py, ui_forms.py, ui_pages.py, ui_text.py, style.css,
    databroker-shield-card.js   (modified)
  tests/smtp_fake.py                     (new)
  tests/test_contacts.py, test_sending.py, test_letters.py,
    test_confirmation.py, test_smtp_client.py, test_sender.py   (new)
  tests/test_store.py, test_requests.py, test_people.py, test_settings.py,
    test_mailbox_check.py, test_scan.py, test_service.py, test_ha_state.py,
    test_ha_store.py, test_cli.py, test_ingress.py, test_ui_forms.py, test_ui_pages.py,
    test_app_package.py, test_card_js.py, test_card_resource.py   (modified)
  tests/js/card_view.test.mjs            (modified)
docs/konzept.md, docs/glossar.md, docs/installation.md (modified)
```

### System-Wide Impact

- **The app now writes to the outside world in people's names.** Each letter is a legal act. R8, R10, R17 and the stop conditions exist so that no test, smoke run or crash sends one by mistake.
- **Shared quota.** Every person's letters and every code mail come out of one daily budget, so a large batch delays everyone (R15).
- **Data lifecycle.** Deleting a person deletes their letters and codes, but `contacted_broker` stays. It holds only broker keys and times, so a deleted person's brokers keep being treated as repliers (R18, R19).
- **Drafts change without a user action.** One sync or one date can add or remove hundreds of drafts in a cycle, and the person sensor's `drafts` attribute follows. Only drafts change; nothing is approved or sent (R27, R28).
- **Dashboard card.** The card is a shipped module that reads sensor attributes by name. 6a only adds attributes, so a card still cached from 0.5.0 shows the old three numbers; the 0.6.0 module shows the new ones once the browser reloads (U9).
- **Threads.** `serve` gains a sender thread next to the panel, the publisher and the card installer's start-time step. Nothing it meets stops the app; only start-time errors do.
- **Docs.** Every text that says "nothing is sent" or names the draft buttons changes, together with the tests that assert it: `ui_text.DRAFTS_NOT_SENT`, `CREATE_DRAFTS_BUTTON`, `DISCARD_DRAFTS_BUTTON`, `NO_REGION_FOR_DRAFTS`, `Notice.DRAFTED` and `Notice.DISCARDED`, the DOCS.md section "Request drafts", the README line about the draft button, the concept, the glossary entries for drafts and triggers, installation step 7, and the module docstrings of `requests.py`, `ha_state.py` and `imap_client.py`.

### Assumptions

- A code is valid for 24 hours, the most NIST SP 800-63A-4 allows for email, because family members may pass a code on late. The attempt limit is 5, and a new code may be asked for after 10 minutes.
- Gmail's 500-per-day limit applies to SMTP sending with an app password. Errors `5.4.5`, `421 4.7.x`, `454`, `5.7.1`, `535` and `534` mean what Google's Workspace pages say; that they apply to consumer accounts is inferred. The default limit of 100 and the 60–120-second spacing are conservative choices; Google publishes no per-minute figure.
- The Gmail app password used for IMAP also works for SMTP. Gmail files SMTP-submitted mail in its Sent folder and keeps or records the Message-ID. The real-Gmail check (R26) confirms both; 6b's matching does not depend on the Message-ID alone, because the reference is in subject and body.
- Letters in English reach brokers in every first-build-out region. No broker country data exists to choose another language.
- The owner's approval through the panel proves that the HA user existed at approval. Approved requests of a person whose HA user is deleted later keep going out until an admin deletes the person. DOCS says so. This narrows the Slice 4 decision "no request for a person whose HA user no longer exists", which has no data source.
- A broker's mail at or after its first letter is a reply even when it is marketing. Some evidence is lost; the concept accepts that.
- A reply from a ticketing vendor or a sister company counts as evidence for that other broker. Accepted for 6a.
- One letter per person and broker combines its laws, because a broker should get one request per person, not two.
- Deriving drafts once per cycle is soon enough for date gates and ending intervals: `interval_hours` defaults to 24, and a late draft only delays a request that still needs approval.
- Gmail's `Received` header for an SMTP submission probably shows the household's public IP address to every broker. Nothing in the app can hide it short of a relay. The real-Gmail check looks at the header, and DOCS states what a broker sees.

### Sequencing

U1 first. U2 and U3 need U1. U12 needs U2 and comes right after it, so the draft buttons are gone before approval is built. U4 needs nothing new. U5 needs U1 and U4's settings. U6 needs U2, U3 and U12. U7 needs U2–U6. U8 and U9 need U1; U9 also needs U7 for the `sending` word. U10 needs U1–U9 and U12. U11 comes last and documents what U1–U10 and U12 built.

---

## Implementation Units

| U-ID | Title | Key files | Depends on |
|---|---|---|---|
| U1 | Approval, letter and ledger data | `store.py`, `requests.py` | none |
| U2 | Sendability, contacts and the draft rule | `sending.py`, `contacts.py`, `requests.py` | U1 |
| U12 | Drafts follow their inputs | `requests.py`, `service.py`, `cli.py`, panel files | U1, U2 |
| U3 | Letter and code mail texts | `letters.py` | U1 |
| U4 | SMTP transport, options and connection test | `smtp_client.py`, `settings.py`, `mailbox_check.py`, `config.yaml` | none |
| U5 | Confirming addresses by code | `confirmation.py`, `people.py`, panel files | U1, U4 |
| U6 | Approval, rename and name rule on the person's page | `requests.py`, `people.py`, panel files | U2, U3, U12 |
| U7 | Sender thread | `sender.py`, `cli.py`, `ingress.py` | U2–U6 |
| U8 | Replies are not evidence | `scan.py` | U1 |
| U9 | Sensors and the dashboard card show sending | `ha_state.py`, `ha_store.py`, `databroker-shield-card.js` | U1, U7 |
| U10 | Sending in the Docker smoke run | `scripts/*` | U1–U9, U12 |
| U11 | Documentation and release 0.6.0 | docs, `config.yaml`, `pyproject.toml` | U1–U10, U12 |

### U1. Approval, letter and ledger data

**Goal:** the database can hold approved and sent requests, letters, codes, the send budget and the replies ledger, and refuses states the state machine does not allow.

**Requirements:** R8, R11, R12, R17, R18, R27

**Dependencies:** none

**Files:**
- `databroker_shield/src/databroker_shield/store.py`
- `databroker_shield/src/databroker_shield/requests.py`
- `databroker_shield/tests/test_store.py`
- `databroker_shield/tests/test_requests.py`

**Approach:**
1. Append migration 7 to `store._MIGRATIONS` per KTD1, in the order KTD1 gives. It follows migration 2's create, copy, drop and rename pattern for `request`.
2. Widen `RequestStatus` (`DRAFT`, `APPROVED`, `SENT`), replace `Trigger.MANUAL` with `Trigger.DERIVED`; Slice 5's `create_owned_drafts` then writes `Trigger.DERIVED` until U12 removes that function, so the button keeps working between U1 and U12, and add `LetterState` and `CodeState` as `StrEnum`s whose values match the CHECK lists.
3. Update every upgrade test that pins `user_version` 6, and add an `UpgradeFromSixTest` with drafts, evidence and identities in place.

**Execution note:** start with failing CHECK tests for each illegal combination.

**Patterns to follow:** migration 2 (`store.py`) for the rebuild; migration 6 for added tables and its baseline insert.

**Test scenarios:**
- Upgrading a version-6 database keeps every draft with its broker, law, basis, regions and creation time, now with trigger `derived`, and the person's identities, regions and evidence stay intact.
- Inserting a request with trigger `manual` fails.
- Inserting a request with status `sent` and no `letter_id` fails.
- Inserting a draft with `approved_at` set fails.
- A second open request (draft or approved) for the same person, broker and law fails; a sent one next to a new draft is allowed.
- Deleting a person removes their requests, letters and codes, and leaves `contacted_broker` and `send_log` unchanged.
- Deleting a letter that a request still links to fails; after the request's `letter_id` is cleared it succeeds.
- Two letters with the same reference or Message-ID fail.
- A letter in state `sent` without `sent_at` fails, and one in `sending` with `sent_at` fails.
- A database at version 8 is refused, as before.
- Deleting a person who has a sent request and its letter succeeds, on an upgraded and on a fresh database.
- A request cannot link to a letter of another person or another broker.
- A second letter in `sending` fails.
- After the upgrade, `PRAGMA foreign_key_check` is empty and the stored SQL of `request` references `"request"`, not `request_v2`.
- An `email_code` row with `attempts_left` 6, or a `sent` row without MAC, fails.

**Verification:** both test runners are green, and the migration runs on a copy of a Slice 5 smoke database.

### U2. Sendability, contacts and the draft rule

**Goal:** one pure place decides whether a request may go out and to which address, and one pure function says which drafts a person should have, without duplicating open or recent requests.

**Requirements:** R10, R12, R13

**Dependencies:** U1

**Files:**
- `databroker_shield/src/databroker_shield/contacts.py`
- `databroker_shield/src/databroker_shield/sending.py`
- `databroker_shield/src/databroker_shield/requests.py`
- `databroker_shield/src/databroker_shield/people.py`
- `databroker_shield/tests/test_people.py`
- `databroker_shield/tests/test_contacts.py`
- `databroker_shield/tests/test_sending.py`
- `databroker_shield/tests/test_requests.py`

**Approach:**
1. `contacts.resolve` implements KTD3 over `StoredRecord` fields.
2. `people.usable_name` is R10's pure name rule. It normalises to NFC, then allows letters (`str.isalpha`), combining marks (Unicode categories Mn and Mc) directly after a letter or another mark, spaces, hyphens, periods and the apostrophes U+0027 and U+2019, with at least one letter. The name is stored as entered; the rule only checks it. `sending.sendable` implements KTD2 and calls it. `sending.budget` computes from KTD7 whether a code or a letter may go now, and the estimated days for N letters.
3. `requests.drafts_for` becomes KTD15's pure core and returns the target draft set: it also takes the person's stored drafts, approved requests and letters per broker, adds new pairs only outside the interval, keeps stored drafts whatever the interval, and returns the round and previous ID for a broker mailed before.

**Execution note:** implement test-first; these modules are pure and in mutation scope.

**Patterns to follow:** `applicability.py` (pure, records in, result out); `requests.NothingToDraft` for closed reason sets.

**Test scenarios:**
- A broker with a registry email that is not dead resolves to it.
- A broker whose registry email is listed dead resolves to its `found` email, and to none without one.
- A `found` contact marked `preferred` beats a working registry email.
- An alias resolves through its main entry; a broker with no email anywhere resolves to none.
- A request for a person without a confirmed current address is `no_confirmed_address`, even when a confirmed former address exists.
- A person without an owner is `no_owner`, and one named `Erika (call +49…)` or `x@example.org` is `name_not_usable`.
- `usable_name` accepts `Erika Muster`, `Jean-Luc O'Neil`, `O’Neil` with a typographic apostrophe, `J. R. Ewing`, `Zoë Ånström` precomposed and decomposed, and a Devanagari name, and refuses a combining mark with no letter before it, `Erika 2`, `<b>Ruf an</b>`, a name of only spaces or periods, and a name with a tab or line break.
- A broker whose upstream email is `a@example.org, b@example.org`, `Name <a@example.org>`, or contains a line break resolves to none.
- A broker whose upstream email equals the work mailbox or a person's address resolves to none.
- A GDPR request whose person no longer has `eu` is `no_longer_applies`; so is one whose broker was removed upstream.
- A request for a broker mailed for this person 100 days ago is `interval` with the end date; at 183 days it is sendable.
- A letter in state `unknown` 100 days ago blocks like a sent one; a `refused` or `superseded` one does not.
- An interval for another person or another broker does not block.
- `budget` with 95 letters in the last 24 hours and a limit of 100 refuses a letter and allows a code.
- At a limit of 3, one code and two letters fit; a third letter is refused, and so is a second code after them.
- `budget` refuses anything inside an active pause and anything within 60 seconds of the last send.
- With 21 codes in the last 24 hours, `budget` refuses a code.
- The estimate for 807 letters at a limit of 100 is 9 days.
- `drafts_for` after an approval creates no draft for the approved triples and creates drafts for the others.
- `drafts_for` after a letter sent 200 days ago creates round 2 with the previous request's ID. After one sent 10 days ago, it creates nothing for that broker.
- `drafts_for` with the same regions and records, one day before and one day after a date gate in `applicability`, returns that law's basis from each side of the gate.
- `drafts_for` for a person without a first-build-out region returns the same `NothingToDraft` reasons as in Slice 5.
- `drafts_for` keeps a stored draft whose broker got a letter 10 days ago, and adds no draft for another law of that broker.
- A round-2 draft's previous ID is a request in status `sent`, never a draft.

**Verification:** both runners green, no surviving mutants in `contacts.py` and `sending.py`, or each survivor justified.

### U12. Drafts follow their inputs

**Goal:** every person's drafts appear, change and disappear on their own, and the panel has no button to create or discard them.

**Requirements:** R12, R27, R28; the Key Decision on automatic drafts (KTD15)

**Dependencies:** U1, U2

**Files:**
- `databroker_shield/src/databroker_shield/requests.py`
- `databroker_shield/src/databroker_shield/service.py`
- `databroker_shield/src/databroker_shield/cli.py`
- `databroker_shield/src/databroker_shield/ingress.py`
- `databroker_shield/src/databroker_shield/ui_forms.py`
- `databroker_shield/src/databroker_shield/ui_pages.py`
- `databroker_shield/src/databroker_shield/ui_text.py`
- `databroker_shield/scripts/smoke_ingress.py`
- `databroker_shield/tests/test_requests.py`
- `databroker_shield/tests/test_service.py`
- `databroker_shield/tests/test_cli.py`
- `databroker_shield/tests/test_ingress.py`
- `databroker_shield/tests/test_ui_forms.py`
- `databroker_shield/tests/test_ui_pages.py`

**Approach:**
1. `requests.py` gains KTD15's shell, for one person or every person, and loses `create_owned_drafts` and `discard_owned_drafts`. `count_owned_drafts` stays for the page.
2. `service.run_cycle` derives after the sync step and reports the outcome; `status_text` prints its line per KTD15.
3. `ingress._submit` derives for the person after every person-scoped write; the CLI does the same in the handlers KTD15 names.
4. Remove `Form.CREATE_DRAFTS` and `Form.DISCARD_DRAFTS`, their parsers and commands, their buttons, `Notice.DRAFTED` and `Notice.DISCARDED`. The "Stand" card keeps the counts and the reason line when nothing can be drafted; `NO_REGION_FOR_DRAFTS` stops naming a button.
5. `smoke_ingress.py` checks that drafts appear after a region is added, instead of pressing a button.

**Execution note:** start with the failing idempotence and "never touches a non-draft" tests on a real database.

**Patterns to follow:** `requests.create_owned_drafts` for the insert with `ON CONFLICT DO NOTHING`; `service._guarded` and `_sync_lines` for a guarded cycle step and its status line; `ha_publisher.Publisher.changed` for the wake after a panel write.

**Test scenarios:**
- Deriving twice with unchanged inputs adds, changes and removes nothing the second time.
- Adding the region `eu` on the panel leaves the person with one draft per applicable broker and GDPR, with no other form posted.
- Removing `eu` deletes the person's GDPR drafts and leaves approved and sent requests untouched.
- A broker removed upstream loses its drafts after the next cycle; a broker added upstream that applies gains one.
- With a fake clock moved past a date gate, the next cycle updates the basis of the affected drafts and changes no approved request.
- A letter sent 183 days ago brings a round-2 draft at the next cycle, and it stays a draft.
- Covers AE9. After the owner approved every draft, a sync that adds `newco` gives one draft for `newco`, and no request becomes approved without a new approval.
- A draft that a withdraw left inside the interval survives the next derivation.
- Adding `california` while a broker's approved GDPR letter is queued, then sending that letter, leaves the broker's CCPA draft in place through later derivations, with reason `interval`.
- An approved request and a derived draft never exist for the same person, broker and law, also when the derivation runs while an approval commits.
- A cycle whose sync fails still derives; a busy database during the derivation step prints one status line and the next cycle derives.
- A busy database during the derivation after a panel write still answers the write with its normal redirect and notice.
- The CLI commands `region add` and `sync` leave the person's drafts derived.
- The person page has no form `create-drafts` or `discard-drafts`, and posting either answers like an unknown form.
- A region change for one person leaves every other person's drafts as they were.

**Verification:** both runners green; the Slice 5 smoke steps for drafts pass without a button.

### U3. Letter and code mail texts

**Goal:** every mail the app sends, and the preview the owner reads, is rendered by one pure module from fixed templates and the minimum of personal data.

**Requirements:** R4, R9, R13, R14

**Dependencies:** U1

**Files:**
- `databroker_shield/src/databroker_shield/letters.py`
- `databroker_shield/tests/test_letters.py`

**Approach:**
1. Implement KTD4 with `email.message.EmailMessage`.
2. The input is a frozen value carrying:
   - the person's display name and confirmed addresses;
   - the broker's name, resolved address and optional `request_subject`;
   - the laws with their law-table entries;
   - the reference, the previous round and the work address.
3. Add the code mail template, the preview of one law filled with the person's data and the placeholders from KTD4, and the preview hash.

**Execution note:** write the "never contains" tests first.

**Patterns to follow:** `ui_text.py` for fixed texts in one place; `ha_state.clean_name` for stripping control characters from a display name.

**Test scenarios:**
- Covers AE4. A person with GDPR and CCPA requests to one broker gets one message with both sections, the reference in subject and body, and the work address as `From`.
- The GDPR section names Art. 15 with 15(1)(g) and then contains upstream's `gdpr` text for Art. 17 and Art. 21. The CCPA section names know, delete and opt-out.
- A `us_other` request uses upstream's `us_other` text; a Virginia request uses upstream's law text for Virginia.
- A broker with `request_subject` keeps it and gets the bracketed reference appended.
- A round-2 request names the previous reference and date.
- The body contains every confirmed address, current and former, and no unconfirmed address.
- The body contains no phone number or postal address, even when the person has them stored.
- A display name with a line break or control character does not add a line or a header.
- Covers AE2. The code mail contains the code and fixed text only: rendering it for a person named `<b>Ruf an</b>` with an address `ruf@example.org` leaves both strings out of the mail, except the recipient header.
- The `Message-ID` header ends with the work address's domain, contains no process ID, and two renders give two different IDs.
- An upstream `request_subject` with a line break, more than 120 characters or `[DBS-` is replaced by the fixed subject.
- An upstream broker name with a line break or more than 120 characters is rendered as the broker key.
- The preview for GDPR contains the same text as a real letter except the broker part, the reference and the previous round, and it names the person and every confirmed address.
- The preview for a person without a confirmed address shows the marked placeholder line and no unconfirmed address.
- The preview hash changes when the name or the set of confirmed addresses changes, and stays the same for two brokers under the same law.

**Verification:** both runners green, `letters.py` in mutation scope.

### U4. SMTP transport, options and connection test

**Goal:** the app can log in and send one mail over TLS from the work mailbox and reports every result as a fixed outcome without secrets.

**Requirements:** R13, R16, R17, R21, R22, R25

**Dependencies:** none

**Files:**
- `databroker_shield/src/databroker_shield/smtp_client.py`
- `databroker_shield/src/databroker_shield/settings.py`
- `databroker_shield/src/databroker_shield/mailbox_check.py`
- `databroker_shield/config.yaml`
- `databroker_shield/translations/de.yaml`
- `databroker_shield/translations/en.yaml`
- `databroker_shield/apparmor.txt`
- `databroker_shield/pyproject.toml`
- `databroker_shield/tests/smtp_fake.py`
- `databroker_shield/tests/test_smtp_client.py`
- `databroker_shield/tests/test_settings.py`
- `databroker_shield/tests/test_mailbox_check.py`
- `databroker_shield/tests/test_app_package.py`

**Approach:**
1. `tests/smtp_fake.py` follows `tests/imap_fake.py`: a `socketserver` that speaks enough ESMTP, with implicit TLS or STARTTLS, logs every command and stores every message. It also answers scripted errors per step and can drop the connection mid-DATA.
2. `smtp_client.py` implements KTD5.
3. `settings.py` and `config.yaml` implement KTD11.
4. `mailbox_check` adds an SMTP login step to the existing test and keeps its lock, cooldown and block until restart.
5. `MailSendingTest` becomes an allow-list. Add `smtp_client` to mutmut's `do_not_mutate` as an I/O adapter.

**Execution note:** start with the sentinel tests for every outcome.

**Patterns to follow:** `imap_client.py` (`tls_connection`, `_failures`, `finally` cleanup); `settings._Reader`; `mailbox_check.MailboxCheck`.

**Test scenarios:**
- Port 465 with implicit TLS against the fake sends one message and returns `Sent`; the fake stored exactly that message.
- Port 587 against a fake that offers STARTTLS sends; against one that does not, the result is `TlsFailed` and no login is attempted.
- A certificate from an unknown CA gives `TlsFailed`.
- A refused login (535) gives `LoginRefused`.
- 550 5.4.5 gives `Quota`, 421 4.7.0 and 454 give `RateLimited`, and 550 5.7.1 to MAIL gives `Spam`; 550 5.7.1 to RCPT and 554 5.7.1 after the content give `Spam` with the code (decided 2026-12-20 after review).
- 550 5.1.1 to RCPT gives `Refused(550)`, and 451 to MAIL gives `Transient(451)`.
- A dropped connection before DATA gives a transient or connect outcome, never `Unknown`.
- A dropped connection after the message content was sent gives `Unknown`.
- With the sentinel password, no outcome's `repr` or `str`, no raised error, its chain or traceback text, and nothing in stdout or stderr contains it, for every outcome including `Transient`, `Refused` and an unexpected error.
- The fake records `EHLO localhost`.
- The structural test finds no `set_debuglevel` in `src/`.
- After the call, no live object reachable from the client holds the password.
- Options without `smtp_host` give no `SmtpSettings`; with `smtp_host` but no mailbox, start refuses with a message naming the key, not the value.
- `daily_send_limit` outside 1–450 is refused.
- The packaging test: `config.yaml` lists the new options with their defaults next to the existing `dashboard_card`, and both translations describe exactly the option keys. The version bump itself is U11's.
- The packaging test: `smtplib` appears only in `smtp_client.py`, and port 465 appears only in `settings.py`'s SMTP default.
- The connection test logs in to IMAP and SMTP, sends nothing, and reports an SMTP login refusal as a refusal.

**Verification:** both runners green; the packaging contract test is green.

### U5. Confirming addresses by code

**Goal:** an owner can confirm a person's address with a mailed code, and confirmation releases no old evidence.

**Requirements:** R1–R7, R21

**Dependencies:** U1, U4

**Files:**
- `databroker_shield/src/databroker_shield/confirmation.py`
- `databroker_shield/src/databroker_shield/people.py`
- `databroker_shield/src/databroker_shield/ui_forms.py`
- `databroker_shield/src/databroker_shield/ui_pages.py`
- `databroker_shield/src/databroker_shield/ui_text.py`
- `databroker_shield/src/databroker_shield/style.css`
- `databroker_shield/src/databroker_shield/ingress.py`
- `databroker_shield/tests/test_confirmation.py`
- `databroker_shield/tests/test_people.py`
- `databroker_shield/tests/test_ui_forms.py`
- `databroker_shield/tests/test_ui_pages.py`
- `databroker_shield/tests/test_ingress.py`

**Approach:**
1. `confirmation.py` holds the owner-scoped writes from KTD8:
   - `request_code_owned`;
   - `confirm_code_owned`, including the RR3 baseline;
   - `code_to_send` and `record_code_sent` for the sender.

   The sender itself is U7; here a test calls `code_to_send` directly.
2. `people.set_identity_status` deletes a pending code row when an address becomes former.
3. `ui_pages._identity_item` shows one of four states:
   - unconfirmed with "Code senden";
   - "Code wird gesendet";
   - a code field with "Bestätigen";
   - "bestätigt – geschützt".

   Without `SmtpSettings` it shows the hint from R21 instead of the button.
4. The `Panel` receives the work mailbox address, normalised, for the R5 check.

**Execution note:** write the RR3 baseline test first, as Slice 5's review suggested (TG1).

**Patterns to follow:** `requests.create_owned_drafts` (owner in SQL, `NotFound` for foreign IDs); `ingress._execute` and `Notice` codes; migration 6's baseline insert.

**Test scenarios:**
- Covers AE1. Asking for a code queues one row. Sending it through `code_to_send` and `record_code_sent` with a fixed code, then confirming with that code, sets `verified_at`. `ha_store.pending_notices` then returns no person notice for evidence stored under that address before confirmation.
- Evidence for a new broker stored under the address after confirmation is announced once.
- Five wrong codes delete the row, and the sixth attempt with the right code fails as "no code".
- Ten parallel wrong posts use up at most five attempts; the sixth and later answer "no code".
- A code field of full-width digits, or of seven digits, is refused by the parser.
- After 3 codes to one address in a day, deleting and adding the address again does not allow a fourth; a fourth code request by the same owner that day is refused too.
- One owner asks for codes for four different addresses before the sender runs; the fourth request is refused at once.
- A code 24 hours and one second after sending is refused as expired.
- A second request within 10 minutes is refused, and one after 10 minutes replaces the row.
- Covers AE2. Asking for a code for the work mailbox address, or for a dotted, `+tag` or `googlemail.com` spelling of it, is refused before anything is queued.
- Asking for a code for a former, confirmed or foreign identity answers like a missing one.
- Entering a code for another owner's identity answers like a missing one and uses up no attempt.
- Marking the address former deletes its pending code; deleting the identity deletes it by cascade.
- A process key different from the one that made the MAC refuses the right code, which is what a restart does.
- Covers AE3 (part). Without SMTP settings the person page shows no "Code senden" button and shows the hint.
- The panel never shows the code or its MAC, and no response contains the sentinel password.

**Verification:** both runners green; the cross-owner scenarios pass.

### U6. Approval, rename and name rule on the person's page

**Goal:** the owner reads the letters and the brokers they go to, then approves, withdraws or queues again, and can give a person a name letters can use, all without JavaScript.

**Requirements:** R8, R9, R11, R12, R16, R21, R28, R29; Settled Questions Q4, Q5, Q11, Q12, Q13

**Dependencies:** U2, U3, U12

**Files:**
- `databroker_shield/src/databroker_shield/requests.py`
- `databroker_shield/src/databroker_shield/people.py`
- `databroker_shield/src/databroker_shield/cli.py`
- `databroker_shield/src/databroker_shield/style.css`
- `databroker_shield/src/databroker_shield/ui_forms.py`
- `databroker_shield/src/databroker_shield/ui_pages.py`
- `databroker_shield/src/databroker_shield/ui_text.py`
- `databroker_shield/src/databroker_shield/ingress.py`
- `databroker_shield/tests/test_requests.py`
- `databroker_shield/tests/test_people.py`
- `databroker_shield/tests/test_cli.py`
- `databroker_shield/tests/test_ui_forms.py`
- `databroker_shield/tests/test_ui_pages.py`
- `databroker_shield/tests/test_ingress.py`

**Approach:**
1. `requests.py` gains owner-scoped functions:
   - `approve_owned`: in one transaction it derives the person's drafts (KTD15) and recomputes the page's digest. When the digest matches, it approves the drafts that pass `sending.sendable` and re-stamps `approved_at`, `approved_recipient`, `approved_text_sha` and `approved_broker_sha` on the approved, unclaimed requests that still pass, so one approval after a rename or a newly confirmed address covers the whole batch (Q13). It returns a closed outcome (`approved`, `unchanged`, `changed`) instead of raising: on `changed` it commits the derivation, approves nothing, and the page re-renders with "Die Daten haben sich geändert, bitte erneut prüfen" from the derived rows.
   - `withdraw_owned` and `requeue_owned`, per KTD10.

   It also gains `review_owned`, which returns counts per law, per reason, per state, and the estimate, computed over letters (one per broker with a sendable request), not drafts.
2. A "Briefe" card shows, per law the person has drafts or approved, unclaimed requests under, one closed `<details>` element whose summary names the law and its broker count. Inside, the preview from U3 comes first, then a nested closed `<details>` with the brokers sorted by name, one per row with name and recipient address (KTD10). It is shown whenever the person has drafts or approved, unclaimed requests, also without a confirmed address or SMTP settings (R9). The "Freigeben…" button sits at the end of this card and appears when at least one draft passes `sending.sendable`, or an approved, unclaimed request's stored hashes differ from what the page now renders.
3. The "Stand" card shows drafts, approved, sent and "Zustellung unklar oder abgelehnt", with the unsendable reasons as short lines. Below it, one row per unknown or refused letter names the broker, the state in plain German (unknown: "kam vielleicht an"; refused: "nicht zugestellt") and the date, with a per-letter "Erneut senden" form whose text for unknown letters warns about a possible duplicate. A status line shows the sending state (R16): ready, or paused until a time formatted by `ui_text.moment` (UTC, like every time on the panel) with a plain-German reason, read from the `send_pause` row. U7 adds the in-memory login block when it wires the sender into the panel, so the line can also say blocked, with the instruction to check the app password and restart. The person's identity items and the mailbox page show the same line.
4. A "Freigeben…" button opens a `popover` dialog with the counts, the reasons, the estimate, a required checkbox and "Jetzt freigeben".
5. Replace `DRAFTS_NOT_SENT` with a text that says drafts follow the person's regions on their own and go out only after approval.
6. The delete dialog adds the number of sent letters and that later replies are no longer assigned to the person.
7. Name rule and rename (R29, Q12): `people._person_name` refuses a name that fails `usable_name` with `InvalidValue`, so `add_person`, `add_owned_person` and the CLI's `person add` refuse it; `ui_forms` parses the add-person name with the same rule into a field error with its own German problem text. `people.rename_owned_person` updates `display_name` owner-scoped in SQL and raises `NotFound` for a foreign ID. `Form.RENAME_PERSON` and its dialog follow KTD10. A rename is a person-scoped write, so `ingress._submit` derives afterwards (KTD15) and wakes the publisher, whose next state carries the new `friendly_name`.

**Patterns to follow:** `ui_pages._delete_dialog` (popover, refusal re-render as a card, `Field.CONFIRM`); `ui_forms._PARSERS`; `people.delete_owned_person` for an owner-scoped write.

**Test scenarios:**
- Covers AE3. With 807 drafts and a confirmed address, the page shows the GDPR preview with the person's name and confirmed address and the brokers with their recipients, and the dialog shows counts per law that add up to the sendable drafts, the reason counts and "≈ 9 Tage" at a limit of 100. Nothing has been handed to the sender.
- A person with drafts and no confirmed address sees the preview with the placeholder line, the reason line and no approval button.
- Approving without the checkbox re-renders the form with a problem and approves nothing.
- Approving with the checkbox approves exactly the sendable drafts, and drafts with a reason stay drafts.
- A second approval is a no-op with its own notice.
- A broker's upstream email that changes between showing the page and posting the approval approves nothing and re-renders with the change problem; so does an address confirmed in between.
- After a refused approval, the re-rendered page carries the freshly derived drafts, and a second click with that page's digest approves.
- With 300 of 800 approved requests claimed, confirming a second address shows the "Freigeben…" button, and approving once re-stamps the other 500 in one transaction.
- With 807 drafts, the "Briefe" card renders every broker, and every `<details>` element is closed until the owner opens it.
- Covers AE9. After an approval, a draft derived later stays a draft, the page counts it, and the approval button offers it again.
- A foreign person ID answers like a missing one for approve and withdraw, and Requeue with a letter ID of another owner's person answers like a missing one and leaves that letter as it was.
- Covers AE6. Withdrawing after two letters were sent returns all other approved requests to draft and leaves the sent ones sent.
- Requeue marks unknown and refused letters `superseded` and frees their requests; a sent letter is untouched.
- Withdrawing while a letter is `sending` leaves its requests approved and linked; a later `Sent` makes them sent.
- The "Zustellung unklar oder abgelehnt" list shows each such letter with broker name, state and date, and an unknown row says the letter may have arrived.
- Withdrawing requests whose letter is `unknown` makes them drafts, and approving them again is refused with `interval`; afterwards that letter shows no "Erneut senden" row and no longer counts as needing attention.
- A person without a confirmed current address shows no approval button and the reason line.
- Without SMTP settings, the preview is shown and no approval button is.
- The page lists each broker with its recipient address and never shows a reference or a Message-ID.
- Covers AE10. Adding a person named `Erika 2` on the panel re-renders the add form with the name's field error and adds nobody; `person add` on the CLI with that name exits with an error naming the field, not the value.
- Covers AE10. Renaming `Erika (alt)` to `Erika Muster` changes the preview's name, leaves every draft row as it was, and the "Freigeben…" button appears; renaming to `Erika 2` re-renders the dialog with the field error and changes nothing.
- Renaming a person of another owner answers like a missing one.
- Renaming a person with 3 approved, unclaimed requests shows the "Freigeben…" button again, and one approval re-stamps them (Q13).
- The page head shows "Umbenennen" beside "Person löschen", and the rename dialog opens closed until the button is pressed.

**Verification:** both runners green; `ui_pages.py` and `ui_forms.py` changes in mutation scope.

### U7. Sender thread

**Goal:** approved letters and queued codes go out paced, under the budget, idempotently across crashes, and never in a panel request.

**Requirements:** R13, R15–R18, R22

**Dependencies:** U2–U6

**Files:**
- `databroker_shield/src/databroker_shield/sender.py`
- `databroker_shield/src/databroker_shield/cli.py`
- `databroker_shield/src/databroker_shield/ingress.py`
- `databroker_shield/tests/test_sender.py`
- `databroker_shield/tests/test_cli.py`

**Approach:**
1. `sender.Sender.run_pass` implements KTD6 and KTD7 with injected clock, random source, database opener, SMTP function and code key. `SenderThread` wraps it like `PublisherThread`, marked `# pragma: no mutate block`.
2. `cli._serve` builds the process code key with `secrets.token_bytes`, runs the start-time recovery, and starts the thread after the panel and before the first cycle, only with `SmtpSettings`. It stops the thread first on exit.
3. `ingress.Panel.on_change` fans out to the publisher and the sender, and the panel reads the sender's login block for U6's status line.
4. The log lines follow KTD13.

**Execution note:** test `run_pass` with the fake SMTP server and a fake clock; test the thread wiring only for start, wake and stop.

**Patterns to follow:** `ha_publisher.Publisher` (`_read`, busy handling, `_unrecorded`, catch-all with class name only); `service._guarded`.

**Test scenarios:**
- A queued code is sent before an older approved letter.
- A code whose send fails before DATA stays queued with no `send_log` row and goes out on a later pass; a code refused at RCPT leaves no code row and one `send_log` row.
- Covers AE4. Approved requests of one person for one broker under two laws produce one letter, both requests become sent, `contacted_broker` gets one row, and the publisher is woken.
- No pass sends while a database transaction is open (the fake SMTP's DATA handler asserts it can take a write lock).
- With limit 3, the third letter waits until the first `send_log` row is 24 hours old.
- Two passes within 60 seconds send at most one mail.
- Covers AE5. `Quota` writes a 24-hour pause, removes the letter row and frees its requests. A new `Sender` built on the same database stays paused.
- Covers AE5. A drop after DATA leaves the letter `unknown` with `contacted_broker` written, and no later pass sends it again.
- A letter left in `sending` is `unknown` after the start-time recovery, and the recovery log line counts it.
- `LoginRefused` stops all sending until a new process starts, and the connection test and the person page's status line show the block.
- A request whose person lost their `eu` region between approval and claim returns to draft and is not sent.
- A person deleted between claim and record still yields a `contacted_broker` row and no error escapes.
- Every outcome before DATA, including `ConnectFailed` and `LoginRefused`, leaves no letter row, no `send_log` row and free requests.
- A record transaction that fails with a busy database after `Sent` is retried on the next pass before any new claim, and the letter ends `sent`.
- A request whose approved recipient differs from the one resolved at claim returns to draft and nothing is sent.
- A request whose person was renamed or confirmed another address after approval returns to draft at claim, and nothing is sent (Q13).
- A GDPR law-text change between approval and claim returns both the GDPR and the CCPA request for that broker to draft, and nothing goes to that broker.
- A broker name or subject changed upstream between approval and claim returns that broker's requests to draft.
- A pass whose first item fails its claim check sends the next eligible item in the same pass.
- A draft, including one derived after the last approval, is never claimed.
- `contacted_broker.first_sent_at` is the first letter's claim time and never moves later.
- After every scenario, an invariant query finds no sent request whose letter is not sent, and no link across persons or brokers.
- An unexpected exception in a pass logs `send: unexpected <Class>` and the next pass runs.
- With the sentinel password and an invented `SUPERVISOR_TOKEN` sentinel, no log line, mail, letter row, `send_log` row or database file contains either.
- A code sent with a fixed value appears in the code mail only: not in captured stdout or stderr, any `ha_state` body, any letter, the `email_code` or `send_log` rows, or the database file's bytes.
- Without `SmtpSettings`, `serve` starts no sender and logs nothing about sending.

**Verification:** both runners green; coverage at least 95 % branch on `sender.py` and `sending.py`.

### U8. Replies are not evidence

**Goal:** broker mail after the first letter to that broker never becomes evidence.

**Requirements:** R19

**Dependencies:** U1

**Files:**
- `databroker_shield/src/databroker_shield/scan.py`
- `databroker_shield/tests/test_scan.py`

**Approach:** KTD9. Load the ledger once per scan; filter matches by arrival time against it before building observations.

**Patterns to follow:** `scan._scan_folder`'s existing skip counting.

**Test scenarios:**
- Covers AE7. With a first letter to `acme` at 10:00, mail from `acme` at 09:00 is evidence and mail at 11:00 is not; the 11:00 mail does not widen the 09:00 evidence's last arrival.
- Mail from a broker never written to is evidence as before.
- After the person who caused the letter is deleted, mail from `acme` after 10:00 still is not evidence.
- A reply does not raise the work mailbox sensor count and produces no pending notice.
- The skipped replies are counted, so the status block shows them.

**Verification:** both runners green.

### U9. Sensors and the dashboard card show sending

**Goal:** the household sees on the dashboard, in the sensors and in the Databroker Shield card, how far each person's requests are and whether sending runs.

**Requirements:** R20; Settled Question Q9

**Dependencies:** U1, U7

**Files:**
- `databroker_shield/src/databroker_shield/ha_state.py`
- `databroker_shield/src/databroker_shield/ha_store.py`
- `databroker_shield/src/databroker_shield/ha_publisher.py`
- `databroker_shield/src/databroker_shield/cli.py`
- `databroker_shield/src/databroker_shield/ui_text.py`
- `databroker_shield/src/databroker_shield/databroker-shield-card.js`
- `databroker_shield/scripts/card_harness.py`
- `databroker_shield/tests/test_ha_state.py`
- `databroker_shield/tests/test_ha_store.py`
- `databroker_shield/tests/test_ha_publisher.py`
- `databroker_shield/tests/test_card_js.py`
- `databroker_shield/tests/js/card_view.test.mjs`

**Approach:**
1. KTD12 on the sensors. The snapshot query counts approved and sent requests and unknown or refused letters per person, next to the existing draft and region counts. It reads `send_pause`, the in-memory block from the sender, and the 24-hour `send_log` count. The `ha_state` module docstring names every attribute.
2. KTD12 on the card. `cardView` reads `approved`, `sent`, `needs_attention`, `sending` and `sent_24h`; the element and its style use the existing `stat`, `badge` and `hint` classes. The labels the panel also shows ("freigegeben", "gesendet", "Zustellung unklar oder abgelehnt") come from `ui_text` and join `SHARED_LABELS`; the `sending` words come from the `ha_state` enum, like the sync and scan words.
3. `card_harness.py` adds a person with progress and a paused mailbox to its states, so the browser check sees the new tiles and badges.

**Execution note:** start with the failing node tests for the new view fields; the card's contract tests in `test_card_js.py` stay green throughout.

**Patterns to follow:** `ha_state.desired_states`, `SyncWord` and `ScanWord`; the card's `badge` table and `count`; `regions` on the person sensor in the card plan (U6 there).

**Test scenarios:**
- A person with 3 approved, 2 sent and 1 unknown letter with linked requests has attributes `approved: 3`, `sent: 2` and `needs_attention: 1`, and an unchanged state; after the owner withdraws that letter's requests, `needs_attention` is 0.
- A person with 5 drafts, 3 approved and 2 sent requests has `drafts: 5`.
- The work mailbox sensor shows `sending: off` without SMTP settings, `ready` when idle, `paused` during a pause and `blocked` after a refused login.
- `sent_24h` counts codes and letters.
- No state or attribute contains an address, a broker key, a reference or a region.
- Covers AE8 (part). Neither the password sentinel nor the `SUPERVISOR_TOKEN` sentinel appears in any state body or in the built card module, and a fixed confirmation code appears in no state body.
- A person sensor still carries `friendly_name` with the suffix ": zutreffende Broker", `regions` and `drafts` with their 0.5.0 meaning. The node tests that pin the three tiles and the dash values grow to five tiles, and the "unknown attributes change nothing" test switches to attribute names the card does not read, because `approved` and `sending` become known.
- Card: a person with `approved: 3`, `sent: 2`, `needs_attention: 0` shows the tiles Regionen, zutreffende Broker, Entwürfe, freigegeben 3 and gesendet 2 in that order, and no warn badge.
- Card: `needs_attention: 1` adds the warn badge "Zustellung unklar oder abgelehnt: 1"; a missing or non-numeric `approved` shows "–".
- Card: the work mailbox with `sending: paused` shows a warn badge "Versand pausiert", `blocked` "Versand gesperrt", `ready` an ok badge, `off` a neutral one, and `sent_24h: 4` the number 4; without `sending` it shows only the cycle badge, as in 0.5.0.
- Card: attributes the card does not read still change nothing in the view.
- Card contract: every `SendingWord` value appears in the card source, and the shared labels come from `ui_text`.

**Verification:** both Python runners and `node --test tests/js/` green; `ha_state.py` in mutation scope.

### U10. Sending in the Docker smoke run

**Goal:** the built image proves codes, approval, sending, pausing and the secret rules against fake servers.

**Requirements:** R1–R22

**Dependencies:** U1–U9, U12

**Files:**
- `databroker_shield/scripts/smoke_fakes.py`
- `databroker_shield/scripts/docker_smoke.sh`
- `databroker_shield/scripts/smoke_ingress.py`
- `databroker_shield/scripts/smoke_send.py`

**Approach:** KTD14. New steps:
1. Add a person, ask for a code, read it from the fake's recorded mail and confirm it.
2. Check that drafts appeared without any press, that the person page shows the GDPR preview with the confirmed address, and that the fake has no letter yet.
3. Approve with `daily_send_limit` at 3.
4. Wait for two letters (the step-1 code mail counts toward the limit, KTD7), then check that a third is not sent.
5. Restart the app container with `daily_send_limit` at 10, script `550 5.4.5` for the next letter, and check the `paused` attribute on the fake Core.
6. Restart the app container again and check that the pause holds.
7. Grep every recorded mail, log line, panel response, Core request and `/data` file for the password sentinel, the `SUPERVISOR_TOKEN` sentinel and the step-1 confirmation code. The password may appear only in the SMTP and IMAP login exchanges, the token only in the requests to the fake Core's API, and the code only in the code mail and the panel post that confirmed it.

**Execution note:** packaging and integration; prove it with the smoke run, not unit tests.

**Patterns to follow:** the Slice 5 fake Core and its control port; `smoke_core.py`'s `Control` and `Dump`.

**Test scenarios:**
- Covers AE1, AE3, AE4, AE5 and AE8 through the steps above.
- The fake SMTP's recipients match resolved broker addresses from the fixture and are never the person's address, except for the code mail.
- No recorded mail header contains the container's host name.

**Verification:** `scripts/docker_smoke.sh` exits 0 and leaves no container, network or image tag other than `local/databroker-shield`.

### U11. Documentation and release 0.6.0

**Goal:** users and admins know how sending works, what it costs and how to stop it, and the concept matches what is built.

**Requirements:** R24, R26, and the user-facing text of R1–R21, R27 and R28

**Dependencies:** U1–U10, U12

**Files:**
- `databroker_shield/DOCS.md`
- `databroker_shield/CHANGELOG.md`
- `databroker_shield/README.md`
- `README.md`
- `databroker_shield/config.yaml`
- `databroker_shield/pyproject.toml`
- `databroker_shield/uv.lock`
- `databroker_shield/src/databroker_shield/__init__.py`
- `databroker_shield/tests/test_app_package.py`
- `databroker_shield/tests/test_card_resource.py`
- `docs/konzept.md`
- `docs/glossar.md`
- `docs/installation.md`

**Approach:**
1. DOCS.md, in English without emoji, covers:
   - the new options and Gmail's limit;
   - that drafts follow regions, the broker list and the date on their own, when that happens (R27), and that the buttons **Entwürfe anlegen** and **Alle Entwürfe verwerfen** are gone, replacing the section "Request drafts";
   - confirming addresses and what the code mail says;
   - the letter preview on the person's page, the approval dialog, what a letter contains and never contains, and that later drafts and a change of name or confirmed addresses need a new approval (R28, Q13);
   - withdraw and queue again;
   - the pause states, the new sensor attributes, and that `drafts` now moves without a press;
   - in the section "Dashboard card", the new numbers and badges, and that a browser reload shows them;
   - renaming a person and the name rule for new persons (R29);
   - the new log lines;
   - how an admin stops an orphaned person's queue;
   - the authority caveat (Q1), California's DROP, and where the app password is now used;
   - that 0.6.0 does not read broker replies: until reply recognition lands, someone with access to the work mailbox checks its inbox and spam folder at least every two weeks (Gmail deletes spam after 30 days) and answers verification requests by hand, because an unanswered one can let the request lapse while the 6-month interval blocks a resend.
2. CHANGELOG gets a `## 0.6.0` entry in the existing style: sending with approval and confirmed addresses, the new options, sensor attributes and card numbers, the rename form and name rule under "Added" or "Changed", and the removed draft buttons under "Removed". Both READMEs drop the sentence about the draft button.
3. The version becomes 0.6.0 per KTD11; `test_app_package.py` pins 0.6.0, and `test_card_resource.py` follows where it pins the current version.
4. The concept marks Slice 6a built and splits row 6 into 6a and 6b. It adds the request and letter states to the state machine and a table of reversible decisions from this plan's Assumptions and Settled Questions. The rows on triggers ("Auslöser"), the request entity and Slice 5, and the decision row on drafts, say that drafts are derived automatically instead of pressed.
5. The glossary adds Bestätigungscode, Freigabe, Brief, Aktenzeichen (reference), Versandbudget, angeschriebener Broker and Antwort, and rewrites Entwurf and Auslöser for `Trigger.DERIVED`. The Adresshändler entry drops its code term `BrokerCategory.ADDRESS_TRADER`, because no such code exists.
6. `installation.md` rewrites step 7 so that drafts appear without a press, gets the steps of R26 in German, each marked as needing the user's go, and a German step to read broker replies in the work mailbox by hand until 6b.

**Test expectation:** none beyond the version pins — documentation and version only; the version pin in `test_app_package.py` is changed to 0.6.0 first and seen failing.

**Verification:** every statement in DOCS.md matches a test or a KTD. No real address or household data appears in any changed file.

---

## Verification Contract

All commands run from `databroker_shield/` with the pinned Python 3.14, except the smoke run.

| Gate | Command | Applies to | Passes when |
|---|---|---|---|
| Tests (pytest) | `uv run pytest -q` | every unit | all green |
| Tests (stdlib runner) | `uv run python -m unittest discover -s tests` | every unit | all green, same count as pytest |
| Coverage | `uv run coverage run -m pytest && uv run coverage report` | U1–U9, U12 | at least 95 % branch coverage on `src/` |
| Tests (card) | `node --test tests/js/` | U9, U11 | all green |
| Lint and format | `uv run ruff check src tests scripts` and `uv run ruff format --check src tests scripts` | U1–U10, U12 | no findings |
| Duplication | `uv run pylint --disable=all --enable=duplicate-code src` | U1–U9, U12 | 10.00/10 |
| Mutation | `uv run mutmut run` with `contacts.py`, `sending.py`, `letters.py`, `confirmation.py`, `ha_state.py` and the touched parts of `requests.py`, `service.py`, `scan.py`, `ui_forms.py` and `ui_pages.py` in scope | U1–U9, U12 | no surviving mutants, or each survivor justified in the commit message |
| Isolation | the cross-owner scenarios of U5 and U6 | U5, U6 | every foreign ID answers like a missing one |
| Secret leak | the sentinel scenarios of U4, U5, U7, U9 and U10 | those units | the password appears only in login exchanges with the fake servers, the `SUPERVISOR_TOKEN` only in requests to the fake Core, and a confirmation code only in its code mail and the confirming post |
| No real mail | every SMTP and IMAP host in tests and smoke is a local fake (`127.0.0.1`, `*.test`) | every unit | a structural test finds no other mail host in `tests/` or `scripts/` |
| Packaging contract | `tests/test_app_package.py` under both runners | U4, U11 | green |
| Docker smoke | `scripts/docker_smoke.sh` on the dev Mac | U10, re-run after U11 | exits 0 and cleans up |
| Real Gmail | the user follows `docs/installation.md` | after U11, each step after the user's go | R26 holds |

---

## Definition of Done

- AE1–AE10 pass in unit tests, and AE1, AE3–AE5 and AE8 also in the Docker smoke run.
- The 0.5.0 dashboard card's node tests and contract tests pass, extended for the new numbers and badges (U9), and the Docker smoke's card steps pass with version 0.6.0.
- Every gate in the Verification Contract passes, except the real-Gmail row, which belongs to the user.
- No test or smoke run contacts a real mail server, GitHub or Home Assistant. Every person, address, user ID, token and password in the repository is invented, with `example.org`-style domains.
- `smtplib` is imported only by `smtp_client.py`, and no letter can leave without an approval row and a sendability check. No code path approves a draft except the owner's approval form.
- One commit per unit in the Sequencing order, each stating why, what and the proof, each staging files by explicit path. The untracked `*.sh`, `umzug-*.md` and `.impeccable/` stay untouched, and nothing is pushed.
- No runtime dependency outside the standard library, no JavaScript, no custom integration.
- No dead code or leftovers from abandoned attempts remain in the diff; nothing of Slice 5's draft buttons, forms, notices or `Trigger.MANUAL` is left.
- The action log for the run is reported at the end, as ub-mode requires.
- Human steps, done by the user and not by the implementation, each after the user's explicit go:
  - copy the clean tree into `local_apps`, rebuild the app, and confirm the Info tab still shows rating 8;
  - set `smtp_host` to Gmail's SMTP server and run the connection test;
  - add a person with the user's own address, check that drafts and the letter preview appear without a press, ask for a code, check it arrives from the work mailbox, enter it, and look at the mail's headers and the Sent folder for the Message-ID;
  - only after a separate go: set `daily_send_limit` to 3, approve one person, and check two letters in the Sent folder (KTD7 keeps one mail of 3 for codes), the `sent` attribute and the work mailbox sensor;
  - raise the limit when satisfied, or withdraw.

---

## Appendix

### Sources

- Repository facts, checked 2026-12-17:
  - `store._MIGRATIONS` holds six migrations. `request` allows only `draft` and `manual`, with a partial unique index on open drafts. `identity.verified_at` is written by nothing.
  - `scan._scan_folder` is where matches become observations. `ha_store.pending_notices` joins evidence to persons through confirmed addresses.
  - `ingress` handles POSTs synchronously with a 10-second silence timeout. `PublisherThread` is the only wakeable worker. `tests/test_app_package.py` `MailSendingTest` forbids `smtplib` and ports 25, 465 and 587.
  - No `BrokerCategory` exists in `src/` or upstream data. Upstream's `gdpr` text covers Art. 17 and Art. 21 only; the US texts cover deletion and opt-out.
  - One press drafted 807 requests for an `eu` person (DOCS.md).
- Repository facts for automatic drafts, checked 2026-12-18:
  - Drafts are made only by `requests.create_owned_drafts` and removed only by `discard_owned_drafts`, behind `Form.CREATE_DRAFTS` and `Form.DISCARD_DRAFTS` in `ingress._execute`; `scripts/smoke_ingress.py` and `tests/test_ingress.py` press them.
  - `requests.drafts_for` depends on the person's regions, the upstream records and `now`; `applicability._in_force` switches bases at fixed local dates in 2027.
  - `service.run_cycle` runs sync then scan every `interval_hours` (default 24); `store.transaction` opens `BEGIN IMMEDIATE` and does not nest.
  - `ha_store.read_snapshot` already computes `applicable_brokers` for every person and counts drafts per person for the `drafts` attribute.
- Repository facts after the dashboard card, checked 2026-12-18 at `dcbd26c` (0.5.0):
  - `store._MIGRATIONS` holds six scripts, so migration 7 is the next number.
  - `ha_state._person_state` publishes `friendly_name`, `unit_of_measurement`, `icon`, `regions` and `drafts`; `PersonFacts` carries `regions`. `card_harness.py` and `test_card_js.py` build `PersonFacts` directly.
  - `databroker-shield-card.js` exports `cardView` and reads only the states and `friendly_name`, `regions`, `drafts`, `last_cycle`, `sync` and `scan`; `tests/js/card_view.test.mjs` pins that unknown attributes change nothing, and `test_card_js.SHARED_LABELS` pins labels shared with `ui_text`.
  - `cli._serve` starts the panel, the publisher and the card installer; `Panel.on_change` is the publisher's `changed`.
  - The person page's head holds the name and "Person löschen" in `page-head`; the "Stand" card still carries `CREATE_DRAFTS` and `DISCARD_DRAFTS`. The region picker offers only first-build-out regions. `people._person_name` only strips and refuses an empty name; no rename exists.
  - The version 0.5.0 sits in `config.yaml`, `pyproject.toml`, `uv.lock` and `__init__.py`.
- Dashboard card plan: `docs/plans/2026-12-18-0230-feat-dashboard-card-plan.md` (R7: 6a's attributes must break nothing; KTD7, KTD8).
- Slice 5 plan and review: `docs/plans/2026-12-17-1141-feat-ha-sensors-notifications-plan.md` (KTD5 publisher, KTD7 ledger, KTD8 request table), review residual RR3 and testing gap TG1 (person-scope baseline at confirmation).
- Gmail: sending limits https://support.google.com/mail/answer/22839; SMTP error codes https://knowledge.workspace.google.com/admin/support/troubleshooting/gmail-smtp-errors-and-codes; app passwords https://support.google.com/accounts/answer/185833; sender guidelines https://support.google.com/a/answer/81126.
- Python 3.14 `smtplib` and `email.utils`: https://docs.python.org/3.14/library/smtplib.html, https://docs.python.org/3.14/library/email.utils.html. RFC 1047 and RFC 5321 §4.5.3.2 on mail accepted with the reply lost.
- EDPB Guidelines 01/2022 on the right of access, v2.1, sections 3.3, 3.4, 3.4.2, 5.3 and 6.3: https://www.edpb.europa.eu/system/files/2023-04/edpb_guidelines_202201_data_subject_rights_access_v2_en.pdf
- CCPA regulations, approved text, §§7021, 7026, 7063: https://cppa.ca.gov/regulations/pdf/ccpa_updates_cyber_risk_admt_appr_text.pdf. DROP: https://privacy.ca.gov/drop/
- NIST SP 800-63A-4 §3.8 and SP 800-63B-4 §3.2.2 on confirmation codes.

### Risks

| Risk | Mitigation |
|---|---|
| A sync or a date change adds or removes hundreds of drafts at once | drafts never go out without a new approval (R28), and the approval digest binds to what the page showed (KTD10) |
| A test or smoke run mails a real broker | only local fakes as mail hosts, a structural test for it, and a stop condition (Verification Contract "No real mail") |
| Brokers reject letters from the shared mailbox as an agent request | first-person letters offering verification through the confirmed address (Q1); 6b records "authority asked" and the authorisation document |
| Gmail suspends the new account for volume or spam | low default limit, spacing, one personalised mail per broker, a pause on 5.7.1 (KTD7); the user starts with a limit of 3 |
| A crash sends a letter twice | the letter row is committed before SMTP, and anything uncertain is `unknown` and never resent automatically (KTD6) |
| Broker replies flood sensors and notifications | `contacted_broker` survives person deletion, and the scan drops replies (KTD9) |
| A pending code is read from a backup | codes are stored as an HMAC under a key that lives only in the process (KTD8) |
| Any HA user makes the work mailbox send arbitrary text | the code mail has fixed text; names in letters are restricted; recipients are strict addresses from upstream (R4, R10, KTD3) |
| An upstream commit redirects letters to an attacker address | strict address parsing, the recipient list on the person's page, and a return to draft when the recipient or letter text differs from what was approved (KTD2, KTD3, KTD10) |
| An HA user spends the code budget or spams a stranger | codes limited per owner, per address and globally, in a log that survives deleting the address (KTD7) |
| A family member's batch stalls behind another's | the estimate in the approval dialog; taking turns is considered and not built |
| Google ends app passwords | the transport sits behind one module; OAuth is deferred |
