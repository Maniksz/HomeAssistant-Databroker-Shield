# Changelog

## 0.8.4

Changed:

- **More answers count as done.** Replies that say a search found nothing ("we were unable to locate any records matching your details"), that a broker holds nothing about people outside the United States or in the EU, or that a deletion request was completed now end the letter as `keine Daten` or `gelöscht`. Such letters get no reminder.
- **Shared privacy desks.** When one sender answers for several brokers, the mail goes to the letter sent to exactly that address, or to the one broker the mail names. A mail that fits no single letter is still ignored.

Fixed:

- **A negated refusal is no refusal.** "No part of your request was denied" no longer ends a letter as `abgelehnt`.

Replies stored before this version keep their class.

## 0.8.3

Changed:

- **Brokers are asked not to write to a person's own addresses.** The letter, the reminder and the rebuttal no longer offer a confirmation mail to a listed address. They say that the addresses only serve to find the data and that every message goes to the sending address. The letter also says that the person will not fill in a form, confirm through a link or send an identity document. A broker that insists on verifying the person may refuse.
- **One new approval per person** is needed before the next round or a resend goes out, because the letter text changed. Reminders and rebuttals go on without it.

## 0.8.2

Changed:

- **The letters card shows progress.** A bar and a line such as `93 von 780 Briefen gesendet, 2 erledigt` show how many of a person's letters are done, ended without success, need a step, wait for an answer or are not sent yet.
- **Sent letters fold by outcome.** Each outcome has its own fold with badge and number, overdue letters first, and the letters sit side by side in columns instead of one long list.
- **The letters card comes after contacts and regions** on the person's page, so a long list no longer pushes them down.
- **Statistik on top.** On the overview the card shows all ten numbers above the persons, nothing folded, once something was counted.

## 0.8.1

Fixed, after checking every stored reply against the rules:

- A contact line such as "If you have questions that are not answered above, contact us at …" was read as a redirect: "not answered" counted as a mailbox no one reads. That exception now needs the mailbox named ("this mailbox is not monitored"), and words such as "questions", "issues" or "information" anywhere before the ask rule a redirect out.
- An auto-reply marked `Precedence: bulk`, as many auto-responders do, was treated as a newsletter, so a form demand in it got no rebuttal. With `Auto-Submitted` set it now counts as an auto-reply; `List-Unsubscribe` and `Precedence: list` still mark list mail.
- More replies are recognised: "please complete the form", "requests must be submitted through our form or page" (demand); "your request has been received", "is being reviewed", "will reply", "will be suppressed" (receipt); "we do not retain any consumer data", "no information on individuals" (no data).

## 0.8.0

Added:

- **A broker that names another address gets the letter there.** Replies such as "Please send your request to privacy@…", "This mailbox is not monitored; please direct requests to …" or "Bitte wenden Sie sich an datenschutz@…" are a new class, redirect, also in automatic answers. When the reply names exactly one new address and it lies on the broker's own website domain, the app sends the letter there once, in the same thread and with the same reference, and later follow-ups go there too; the deadline still counts from the first letter. The broker keeps the address for later letters, for every person, until a hard bounce forgets it; an upstream sync never overwrites it. Another domain or several addresses send nothing: the letter shows `Adresse selbst prüfen`, unless the same reply asks for a form, which still gets the rebuttal. The ask must name the request in its sentence, or the reply must say its mailbox is not read, so absence notices, signatures and footers never redirect. New outcomes `andere Adresse genannt` and `an genannte Adresse gesendet`.

Changed:

- The database moves to schema version 9 (follow-up, reply and outcome tables rebuilt for the new values; every row is kept).
- A request approved but not yet sent, and a next round, wait for the owner's approval once when its broker's address changes because the broker named a new one.

## 0.7.7

Changed:

- **Shorter, clearer letter lists on the person's page.** A plain waiting letter shows no `wartet` badge, since its fold already says so; within `Wartet`, letters with news (`Eingang bestätigt`, `geantwortet`, `verlängert`) come first. A fold shows its first 25 letters and folds the rest under `Weitere <n> anzeigen`, so hundreds of letters no longer make the page endless. Rows are 56px high, as other lists in the panel.

## 0.7.6

Fixed:

- **Outlook and Exchange auto-answers that send the request to a form get the rebuttal too.** They mark the mail `Auto-Submitted: auto-generated`, not `auto-replied`, so 0.7.5 still capped their demand to an answer. Now only bulk mail (`List-Unsubscribe`, `Precedence: bulk` or `list`) is capped. The same automatic answer to the rebuttal queues nothing, because each follow-up goes out at most once per letter.

## 0.7.5

Fixed:

- **0.7.4 did not reach the outcome.** The scan still turned every demand in automated mail into an answer, so an auto-reply that sends the request to a form ended as `geantwortet` without the rebuttal. Now only bulk mail and machine notices other than an auto-reply (`Auto-Submitted` values such as `auto-generated`) stay answers; an auto-reply that sends the request to a form is a demand and gets the one rebuttal. Every follow-up still goes out at most once per letter, so this cannot start a mail loop.

## 0.7.4

Fixed:

- **An automatic reply that sends the request to a form is a demand.** Before, every mail with `Auto-Submitted: auto-replied` counted as a receipt, so a broker that answers each mail with "we do not accept requests by email, use this form" never got the rebuttal. Such an auto-reply is now read for the demand phrases only; any other auto-reply stays a receipt.
- New demand phrases: "submit your request via this form", "we do not accept (privacy) requests received via email", "we cannot process requests sent by e-mail" and "Anfragen per E-Mail können wir nicht bearbeiten". A reply classified before the update keeps its class.

## 0.7.3

Changed:

- **The tick of a dialog says what it confirms and sits beside its box.** The approval tick now reads `Ja, die Person ist einverstanden, dass die App diese Anträge in ihrem Namen sendet`: the owner confirms the person's consent. Every dialog tick shows its text in body size, centred on the box, instead of the small field-label style above it.
- **A dialog's action stays greyed until its tick is set**, as Home Assistant's disabled button. The panel runs without script, so the browser still refuses a click without the tick; the button now shows it beforehand.

## 0.7.2

Fixed:

- **Scans no longer fail on Gmail once many letters are open.** The reply search joined up to about 285 search terms with `OR` in one command. A read-only check against Gmail showed that it accepts 100 such terms and refuses 127 with `BAD`, which failed the whole scan and stopped every follow-up from about 40 open letters on. Each search now joins at most 50 terms; more open letters mean more, shorter searches.

## 0.7.1

Upgrade note:

- **Every person with EU (GDPR) letters needs one new approval after the update.** The GDPR letter gained two sentences (see below), so its text no longer matches the stamp of an approval given before 0.7.1. Open each such person's page and choose **Freigeben…** again. Letters already sent keep their reminders and rebuttals; a bounce of a GDPR letter sent before 0.7.1 ends as `unzustellbar` without a resend, because the resend checks the letter's approval stamp.

Changed:

- **The GDPR letter names the ground for erasure and asks for restriction.** After the broker list's erasure and objection text, it adds that without a lawful basis under Article 6(1) the data have been processed unlawfully and must be erased under Article 17(1)(d), and asks under Article 18(1)(d) and 18(2) that the broker only store the data, and not disclose, sell or share them, while it verifies the objection.

## 0.7.0

Upgrade note:

- **Every person needs one new approval after the update.** The letter's closing changed (see below), so the letter text no longer matches the stamp of an approval given before 0.7.0. Approved letters not sent yet return to draft when the sender reaches them, and a next round after a letter sent before 0.7.0 waits for the owner once. Open each person's page and choose **Freigeben…** again; later rounds then continue on their own.
- **Letters sent before 0.7.0 get follow-ups without a new approval.** Every person's automatic continuation is on after the update, so the first successful scan can queue a reminder for each such letter past its deadline and a rebuttal for a demand it finds. Withdrawing the person's approval drops the queued ones that have not gone out yet. A bounce of such a letter ends as `unzustellbar` without a resend, because the resend checks the letter's old approval stamp.
- Database migration 8 runs by itself at the first start. It adds tables for replies, outcomes, follow-ups and counters and new columns with defaults to people and requests; no stored value changes.
- Reload the browser page after the update so the dashboard card shows the new numbers.

Added:

- **Replies are read.** Each scan finds the replies and bounces to the app's own letters: by the threading headers and the reference in the subject, by server-side search, by the returned Message-ID of a bounce, and by the sender when exactly one letter to that broker is open. Only for a mail that belongs to a letter does the app fetch the first 16 KiB of its text, never an attachment. Of a reply it keeps only a hash of its Message-ID, the letter, the class, the folder and the arrival time; subject, text and sender address never reach the database, the log, a sensor or the panel. The mailbox stays unchanged.
- **Fixed German and English rules** sort a reply into receipt, deleted, no data, form or ID demanded, extension, refused, hard bounce (address gone or other) or answered. Unsure means answered; a negated or conditional statement never counts as deleted. No AI is involved.
- **Outcomes and deadlines.** Every letter handed over has an outcome next to its delivery state, from `wartet` (waiting) to `gelöscht` (deleted), `keine Daten` (no data), `abgelehnt` (refused), `ohne Ergebnis` (no result), `unzustellbar` (undeliverable) or `abgelöst` (closed by the next round), and a legal deadline: one month for GDPR and UK GDPR (same day next month, clamped to the month's end, extended up to three months), 45 days for the CCPA (extended up to 90), the broker list's days for other laws (extended to twice that), past weekends.
- **Automatic follow-ups without the owner:** one reminder a grace day after the deadline, after a successful scan only; one rebuttal to a form or ID demand, citing Art. 12(2) and 12(6) GDPR and the EDPB Guidelines 01/2022, or the CCPA regulations; one resend 24 hours after a bounce that may pass. A bounce saying the address does not exist (5.1.x), or a bounce of the resend, ends as `unzustellbar`. 14 days after the reminder without success the outcome is `ohne Ergebnis`, and the chain ends there. Follow-ups go before new letters under the same daily limit.
- **The approval carries into later rounds.** A next-round draft is approved on its own while its letter would go out unchanged, the person's automatic continuation is on and the earlier letter was deliverable. Otherwise it waits for the owner, counts in `needs_attention`, and the owner gets one notification per waiting round, without a broker name. The card **Briefe** shows `Automatische Fortsetzung: an` or `aus`; withdrawing an approval switches it off, which stops follow-ups and later rounds until the next approval, and **Fortsetzung einschalten…** switches it on again when there is nothing to approve. The approval dialog says what an approval covers.
- **On the person's page** every sent letter shows its broker, outcome, deadline and next step, folded into `Braucht einen Schritt oder überfällig`, `Wartet` and `Abgeschlossen`. The overview gains a **Statistik** card.
- **Metric sensors with history:** `sensor.databroker_shield_letters_sent`, `_answered`, `_deleted`, `_no_data`, `_refused`, `_undeliverable` and `_reminders_sent` are counters (`total_increasing`) that never go down, not even when a person is deleted; `_answer_rate` (%), `_median_days_to_answer` (days) and `_overdue` are gauges (`measurement`) and `unknown` while there is nothing to measure. The counters start at 0.
- The person sensor gains the attributes `answered`, `deleted`, `no_data`, `refused`, `undeliverable`, `no_result` and `overdue`. `needs_attention` now also counts next rounds that wait for approval.
- The dashboard card shows **geantwortet** and **gelöscht** per person and a **Statistik** section with the app-wide numbers.

Changed:

- The letter's closing asks the broker to send its answer to the address the mail comes from, where the app reads it, and still offers verification by a confirmation mail to one of the listed addresses. Before, it asked a broker that wanted to verify the person to write to the person's own address, which the app never reads.
- A broker's mail after the first letter to it no longer counts under `skipped` in the status block; it is read as a possible reply. `skipped` now also counts reply candidates the app could not use.

Not in this version: drafts triggered by new evidence, the postal address and an authorisation document for brokers that ask for them, and a broker category for address traders. They are planned for the next slice.

## 0.6.3

Changed:

- The code step of a mail address is one row: the field **Code aus der Mail** (code from the mail), **Bestätigen** (confirm) and **Neuen Code senden** (send a new code) side by side. The field fits six digits.
- A text field with focus looks as in Home Assistant: its bottom line and label turn blue, with no ring around the field.

## 0.6.2

Fixed:

- A mail server that offers CRAM-MD5 but refuses it turned a correct app password into "login refused" and stopped all sending until a restart. Over the TLS session the app now logs in with PLAIN, or with LOGIN when PLAIN is not offered, still with one attempt, so a wrong password costs one refused login.
- **Erneut senden** (send again) on a letter whose approval was withdrawn while it was handed over said the letter would be sent again, although it waits for a new approval. Its requests now become drafts at once, and the page says `Die Freigabe für diesen Brief wurde zurückgenommen; seine Anträge sind wieder Entwürfe. Er geht erst nach einer neuen Freigabe hinaus.` (The approval for this letter was withdrawn; its requests are drafts again. It goes out only after a new approval.)

## 0.6.1

Fixed:

- The first start after updating from 0.5.0 stopped with "unable to open database file". The database update needs temporary storage, and the app's security profile allows no temporary folder. The app now keeps that storage in memory.

## 0.6.0

Added:

- **Sending requests with approval.** On a person's page the new card **Briefe** (letters) shows the letter of each law, filled in with the person's name and confirmed mail addresses, and every broker it goes to with its address. **Freigeben…** (approve) opens a dialog with the number of drafts per law, the drafts that cannot go out and why, an estimate in days and a required checkbox. Nothing reaches a broker before this approval, and an approval covers only what the page showed: drafts that appear later, and letters whose text changed through a rename or a newly confirmed address, wait for the next approval.
- One English letter per person and broker, covering every law of the person's approved requests, with a unique reference such as `[DBS-…]` in subject and body. It names the person and their confirmed mail addresses, current and former, and nothing else: no phone number, no postal address, no birth date, no identity document.
- **Confirming mail addresses by code.** **Code senden** (send code) mails a six-digit code from the work mailbox; entering it marks the address `bestätigt – geschützt` (confirmed, protected). A code is valid for 24 hours and once, dies after five wrong entries or a restart, and is limited to 3 a day per address and per HA user. The work mailbox's own address, in any Gmail spelling, cannot be confirmed. Only confirmed addresses appear in letters.
- A background sender mails codes and letters from the work mailbox over SMTP with TLS, one at a time with 60 to 120 seconds in between, under a daily limit that keeps a few mails for codes. A quota, rate or spam answer from the mail server pauses all sending, also across a restart; a refused login stops it until the app restarts. A letter whose handover is unknown is never sent again on its own.
- **Freigabe zurücknehmen** (withdraw approval) returns approved letters not yet handed over to draft; **Erneut senden** (send again) queues a letter whose delivery is unknown or refused once more.
- A broker gets at most one letter per person in 6 months. After that, the next round's drafts appear on their own and name the earlier letter.
- New options `smtp_host`, `smtp_port` (465 with TLS from the start, any other port with STARTTLS) and `daily_send_limit` (1 to 450, default 100). Sending reuses the mailbox user, app password and address. With `smtp_host` empty, the app sends nothing, as before.
- With sending set up, the connection test also logs in to the SMTP server.
- The person's sensor gains the attributes `approved`, `sent` and `needs_attention`; the work mailbox sensor gains `sending` (`off`, `ready`, `paused`, `blocked`) and `sent_24h`. Existing attributes keep their meaning.
- The dashboard card shows each person's numbers **freigegeben** and **gesendet** (approved, sent), a warn badge when letters need attention, and for the work mailbox a badge for sending and the mails of the last 24 hours. Reload the browser page after the update to see them.
- **Umbenennen** (rename) on a person's page. A person's name may contain only letters, spaces, hyphens, apostrophes and periods, when added on the panel or the command line and when renamed. A person stored earlier under another name keeps it until renamed, but gets no letter until then.
- New log lines starting with `send:` and, in the status block, `Drafts: … added, … changed, … removed`. DOCS.md lists them.

Changed:

- **Drafts follow the person's regions, the broker list and the date on their own**: after every change to a person, after every sync and in every cycle. The update keeps existing drafts, and the first cycle after it creates the drafts of every person with a region in the EU or the USA. Updating sends nothing by itself: `smtp_host` is empty until set, and every letter waits for approval.
- A broker's mail that arrives after the first letter to it counts as a reply, not as new evidence: it raises no sensor and sends no notification. This version does not read replies yet; check the work mailbox's inbox and spam folder by hand at least every two weeks.

Removed:

- The buttons **Entwürfe anlegen** (create drafts) and **Alle Entwürfe verwerfen** (discard all drafts).

## 0.5.0

- New dashboard card **Databroker Shield**: after a browser reload it is listed under **Add card** with a preview and needs no YAML. It shows every person with the numbers Regionen, zutreffende Broker and Entwürfe (regions, applicable brokers, drafts), the work mailbox with the last cycle, and one button, **Panel öffnen** (open panel). It follows the dashboard's theme and only reads the app's sensors.
- **The update adds a dashboard resource to Home Assistant** at the app's first start, unless the new option `dashboard_card` is turned off first. The resource holds the whole card as a `data:` URL; the app writes nothing into Home Assistant's config folder. Turning the option off removes the resource at the next start. Before uninstalling the app, turn the option off and restart the app; DOCS.md explains how to delete the resource by hand.
- With dashboards that keep their resources in YAML, the app cannot add the card. It says so once in the log and in a Home Assistant notification.
- A person's sensor gains the attribute `regions`, the number of the person's legal regions. No sensor names a region.
- The app now also talks to Home Assistant over its WebSocket API, with the same access token, to keep its dashboard resource.

## 0.4.0

- The sidebar panel looks like a Home Assistant page: a top bar with tabs, cards, and buttons and input fields in Home Assistant's style, light or dark following the device setting.
- People are listed as rows with the number of their regions or the note `Region fehlt` (region missing). If the work mailbox is not set up, the overview says so.
- A person's page starts with the status: regions, applicable brokers and drafts, with the draft buttons. Contact details and regions sit next to it; the forms to add entries are collapsed. **Person löschen** (delete person) sits at the top and asks for confirmation in a dialog.
- Contact data no longer in use is called `veraltet` (outdated) instead of `früher`; the button is **Als veraltet markieren** (mark as outdated).
- **Region hinzufügen** (add region) offers only the regions with requests, EU first; all other countries are listed folded below and cannot be chosen. Regions have German names on the panel.
- The mailbox page is called **Arbeits-Postfach** (work mailbox), explains what it is for, and shows the setup steps when no mailbox is configured. The connection test result is shown in green or red.

## 0.3.0

- Sensors in Home Assistant: one sensor per protected person, "<Name>: zutreffende Broker", with the number of brokers that apply to that person's regions, and one sensor, "Arbeits-Postfach: Broker mit Nachweis", for the findings in the shared work mailbox. The app keeps them current and recreates them after Home Assistant restarts.
- New option `notify_entity`: when a scan finds a broker not seen before, the app reports it to this notify entity, for example the Companion app on a phone. Without the option nothing is reported; the sensors work as usual.
- On a person's page, the button **Entwürfe anlegen** (create drafts) creates request drafts for every broker that applies to the person; **Alle Entwürfe verwerfen** (discard all drafts) deletes them again. Drafts are not sent yet, and the app sends no mail.
- The app gets `homeassistant_api` and uses it to talk to Home Assistant through the Supervisor. This permission gives the app administrator access to Home Assistant. The security rating stays at 8.

## 0.2.0

- Own page in the Home Assistant sidebar via Ingress (port 8099, also for non-admins): each Home Assistant user adds the people they protect, maintains their details and regions, deletes them again, and sees only their own people.
- Connection test for the work mailbox on the same page: it logs in over IMAP, lists the folders and logs out again; nothing is read and no mail is sent. Only one test runs at a time, followed by a 60-second pause; after a refused login the test stays locked until the app restarts.
- The pages are server-rendered HTML with no JavaScript and no content from the internet; the styles are in `style.css` inside the app package.
- Requires Home Assistant 2026.12.0 or newer.

## 0.1.0

- First release as a Home Assistant app: broker sync and inbox scan run at start and then every `interval_hours` hours; each cycle writes a status block to the log.
- Base image `ghcr.io/home-assistant/base-python:3.14-alpine3.24-2026.11.1`, `amd64` only.
