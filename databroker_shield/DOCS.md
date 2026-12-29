# Databroker Shield

The app keeps the list of data brokers up to date, keeps a request draft for every broker that applies to each person, and sends the requests a person's owner has approved from a shared work mailbox. It also searches that mailbox, read-only, for mail from brokers, reads the brokers' replies to its own letters, tracks each letter's legal deadline and sends reminders and other follow-ups on its own (see "Replies and follow-ups"). At start and then every `interval_hours` hours it runs a **cycle** and writes a short **status block** to the Log tab. It has its own **sidebar panel** where every HA user manages their people, confirms their mail addresses, reads the letters and approves them. It shows its results as **sensors** in Home Assistant and on its own **dashboard card**, and reports new findings as a **notification**, for example to a phone (see below).

A cycle has three steps:

1. **Sync:** The broker list is synced from the upstream repository on GitHub (`upstream_repo`, `upstream_ref`). Files that are the same as last time change nothing.
2. **Drafts:** Every person's drafts are brought in line with their regions, the broker list and the date, also when the sync failed (see "Request drafts"). With `smtp_host` set, a next round that the person's last approval still covers is then approved on its own (see "Approval carries into later rounds").
3. **Scan:** If a mailbox is set up, the app reads the sender and date of all mails in the main folder and the spam folder and stores evidence. It then finds the replies and bounces to its own letters and stores what they mean (see "Replies and follow-ups"). Only when the whole scan finished without an error does it queue the reminders, rebuttals and resends that are due. The scan sends nothing and changes nothing in the mailbox.

Sending runs apart from the cycle. With `smtp_host` set, a background **sender** mails confirmation codes, follow-ups and approved letters from the work mailbox, one at a time and under a daily limit (see "Sending"). Without `smtp_host`, the app sends no mail at all.

Everything the app keeps is in `/data/databroker-shield.sqlite3`. Between two cycles the database is closed. The panel opens it only for the duration of one request, and the sender only for short reads and writes, never while a mail is being handed over.

## Options

| Option | Meaning |
|---|---|
| `interval_hours` | Hours from the end of one cycle to the next, 1 to 168. At most weekly, because Gmail deletes spam after 30 days and the scan has to see it before then. Default 24. |
| `upstream_repo` | GitHub repository of the broker list as `owner/name`. Default `gary23w/f-ck_data_brokers`. |
| `upstream_ref` | Branch, tag or commit of the repository. Default `main`. |
| `mailbox_host` | IMAP server of the work mailbox, for example `imap.gmail.com`. |
| `mailbox_port` | IMAPS port, default 993. |
| `mailbox_user` | User name for the IMAP and the SMTP login. For Gmail, the mail address. |
| `mailbox_password` | The app password for the IMAP and the SMTP login. Enter a Gmail app password **without the spaces** that Google shows. |
| `mailbox_address` | Address under which evidence is stored, and the sender address of every mail the app sends. Needed only if `mailbox_user` is not a mail address. |
| `notify_entity` | Notify entity to which the app reports new findings, for example `notify.mobile_app_` followed by the name of the phone. Leave empty to run without notifications. See "Notifications" below. |
| `dashboard_card` | Adds the Databroker Shield card to Home Assistant's dashboard resources at every start, so it can be picked under **Add card**. When turned off, the app removes the card at its next start. Default on. See "Dashboard card" below. |
| `smtp_host` | SMTP server the work mailbox sends from, for example `smtp.gmail.com`. It uses `mailbox_user`, `mailbox_password` and the mailbox address; there is no separate login. Leave empty to run without sending. |
| `smtp_port` | SMTP port, default 465. Port 465 uses TLS from the first byte. Any other port, such as 587, must offer STARTTLS, or the app does not connect. The app never sends without TLS. |
| `daily_send_limit` | At most this many mails in any 24 hours, confirmation codes, letters and follow-ups together, 1 to 450. Default 100. See "Sending" below. |

If `mailbox_host`, `mailbox_user`, `mailbox_password` and `mailbox_address` are all empty, the app runs without a scan. If any of them is set, server, user and password must be correct, or the app does not start.

`smtp_host` needs the mailbox settings: set without them, the app does not start. With `smtp_host` empty, nothing is sent and nothing is queued to go out later. Drafts, letters and their brokers are still shown on the panel, but the buttons for codes and approval are missing, and the page says how to set up sending.

Gmail lets a consumer account send about 500 mails a day over SMTP, and every code and every letter counts. That is why `daily_send_limit` stops at 450. A new Gmail account should stay well below that for its first weeks.

If you switch `upstream_repo` to a different repository, you get that repository's list. Brokers missing there count as removed until you switch back. The evidence is kept.

## The status block

A first cycle with a mailbox set up looks like this:

```text
Cycle started 2026-12-17T09:00:00+00:00
Sync: applied from github:gary23w/f-ck_data_brokers@main (commit e75fc42)
broker: 1773 added
dead_address: 16 added
found_contact: 19 added
left_out: 20 added
place: 69 added
law: 63 added
Active: 947 brokers, 61 platforms, 752 aliases
Upstream: 0 invalid entries kept as stored, 0 warnings
Scan: done
main: 2 read, 1 matched, 0 skipped
junk: 1 read, 1 matched, 0 skipped
new  ca-1461  "33 Mile Radius LLC"  strong  mail.33mileradius.com  main  2026-12-01T08:00:00+00:00 .. 2026-12-01T08:00:00+00:00
new  ca-1461  "33 Mile Radius LLC"  weak  mail.33mileradius.com  junk  2026-12-02T08:00:00+00:00 .. 2026-12-02T08:00:00+00:00
Next cycle: 2026-12-18T09:00:05+00:00
```

The lines mean:

- **`Cycle started …`** and **`Next cycle: …`:** Start of this cycle and planned start of the next one, in UTC. The next one starts `interval_hours` after this cycle ends.
- **`Sync: applied from …`:** Upstream had new files, and they were applied. Below it is one line per kind of entry with the number of changes (`added`, `removed`, `readded`, `changed`), never one line per entry.
- **`Sync: up to date with …`:** The same files as at the last sync. Nothing changed.
- **`Active: …`:** Active brokers, platforms and aliases after the sync.
- **`Upstream: … invalid entries kept as stored, … warnings`:** How many upstream entries were invalid (they stay at their old state) and how many warnings the sync had. Only if the sync applied something, the warnings themselves follow as `warning: …`, at most 20, then `... and N more warnings`. A warning `warning: person 3 holds region 'xx', which upstream no longer lists` names people only by their number.
- **`Drafts: … added, … changed, … removed`:** The cycle changed drafts of people, for example after the sync added a broker. The line is missing when no draft changed.
- **`Drafts failed: …`:** The drafts could not be brought up to date, for example `Drafts failed: database is locked`. The next cycle tries again.
- **`Scan: done`:** The scan ran. Below it, per folder, `read, matched, skipped` (`main` is the main folder, `junk` the spam folder) and one line per new (`new`) or time-widened (`widened`) piece of evidence: broker, name, strength, sender domain, folder, first and last arrival. `skipped` counts mails without a readable sender or date, and reply candidates the app could not use: a candidate without a Message-ID, one whose headers could not be read, and one whose structure or bounce report could not be read and that belongs to no letter (see "Replies and follow-ups"). A broker's mail that arrived at or after the first letter to that broker gives no evidence and is not counted as `matched`; it is read as a possible reply instead.
- **`Scan skipped: no mailbox is configured`:** No mailbox is set up.
- **`Scan waiting: no broker list yet; it runs after the first sync`:** There has never been a successful sync, so there is nothing to match against. The scan runs in the first cycle after a successful sync. To avoid waiting, restart the app.
- **`Sync failed: …`** / **`Scan failed: …`:** The step failed. The line gives the reason (see below). The app keeps running and tries again in the next cycle. If the sync fails, it scans against the last stored broker list.

The mail address, user and password of the mailbox never appear in the log. Control characters from upstream or server texts are escaped, for example `\x1b`.

## The sidebar panel

Through Ingress the app shows its own panel in the Home Assistant sidebar, as soon as the **Show in sidebar** switch on the **Info** tab is on. Every HA user sees it, including users who are not administrators. The panel is in German, needs no JavaScript and no content from the internet, and follows the light or dark setting of the device, not the Home Assistant theme.

### What every user sees

- **Personen** (people): the people this HA user created, each as a row with the number of their regions or the note `Region fehlt` (region missing), and below them **Person hinzufügen** (add person) with a name and a first mail address. The name must follow the name rule (see "Renaming a person and the name rule"). The form is collapsed as long as there are people already. If no work mailbox is set up, a notice with the link **Postfach einrichten** (set up mailbox) appears above the list. Nobody sees other users' people on the panel, not even an administrator. A person created through the command line belongs to no HA user and appears on the panel for nobody. The name and numbers of every person, however, are shown by the sensors to all HA users (see "Sensors in Home Assistant" below). Below the people, the card **Statistik** (statistics) shows the app-wide numbers of all people (see "Metric sensors").
- **One person:** at the top the name and the buttons **Umbenennen** (rename) and **Person löschen** (delete person). Below them the card **Stand** (status) with six numbers: regions, applicable brokers, drafts, `freigegeben` (approved), `gesendet` (sent) and `Zustellung unklar oder abgelehnt` (delivery unknown or refused; this number also counts next rounds that wait for approval). The card also says why drafts cannot go out, whether sending is ready, and lists the letters that need attention (see "Withdrawing and sending again") and the next rounds that wait for approval. Below, side by side on wide screens: **Kontaktdaten** (contact details) with all mail addresses, phone numbers and postal addresses, each `aktuell` (current) or `veraltet` (outdated), with buttons to switch and delete, the code buttons on mail addresses (see "Confirming mail addresses") and one collapsed form each to add; and **Regionen** (regions) with the selection, which stays open as long as the person has no region. Last, while the person has drafts or approved letters not sent yet, or once a letter went out, the card **Briefe** (letters) with the automatic continuation, the progress of the person's letters, the sent letters with their outcomes (see "Replies and follow-ups"), the letter of each law, its brokers and the button **Freigeben…** (approve; see "Letters and approval"). It comes last because the list of sent letters can be long. **Person löschen** opens a dialog. Deleting requires the checkbox "Ja, diese Person endgültig löschen" (yes, delete this person permanently) and also deletes the person's drafts, approvals and letters. Once letters were sent, the dialog says how many and that replies arriving after the deletion are no longer assigned to the person. Earlier backups still contain the data.
- **Postfach** (mailbox): the page **Arbeits-Postfach** (work mailbox): whether a work mailbox is set up (`eingerichtet`, set up, or `nicht eingerichtet`, not set up), the four steps to set one up when there is none, whether sending is ready, and the connection test (see below).

Notes on the panel:

- Every mail address is shown as **`unbestätigt – noch nicht geschützt`** (unconfirmed, not protected yet) until it is confirmed with a code, and then as **`bestätigt – geschützt`** (confirmed, protected). Only confirmed addresses appear in letters. See "Confirming mail addresses".
- A person always keeps at least one current mail address. If you set the last one to `veraltet` or delete it, you get this notice instead: "Eine Person behält mindestens eine aktuelle Mail-Adresse. Füge erst eine weitere hinzu oder lösche die ganze Person." (A person keeps at least one current mail address. Add another first or delete the whole person.)
- **Region hinzufügen** (add region) offers only the regions the app drafts requests for: first **EU, Norwegen, Island und Liechtenstein** (EU, Norway, Iceland and Liechtenstein; all EU countries, for example Germany or Austria), then the US states with their own law and **Anderer Bundesstaat (USA)** (other US state). A region the person already has is missing from the choice. Each click on **Hinzufügen** (add) adds one region.
- **Weitere Länder (noch keine Anträge)** (further countries, no requests yet) lists all other countries of the broker list, folded. They cannot be chosen on the panel because the app drafts no requests for them yet; the command line (`region add`) can still set them.
- Regions have German names on the panel, for example `Brasilien` (Brazil) or `Kalifornien (USA)` (California). If a sync adds a new country, it shows the English name from the broker list until an app update.
- **`noch keine Anträge (Erstausbau EU/USA)`** (no requests yet, first rollout EU/US) is shown in the list of regions on every place except the EU and the US states, for example on a region set through the command line.
- **`nicht mehr gelistet`** (no longer listed) is shown on a region that upstream no longer carries. It stays with the person until it is removed.
- Before the first successful sync, the selection is replaced by: "Regionen stehen nach der ersten erfolgreichen Synchronisierung der Broker-Liste zur Wahl." (Regions can be chosen after the first successful sync of the broker list.)

### Request drafts

A draft is a request that waits for approval: one broker, one law, the person's regions. Drafts appear and disappear by themselves. There is no button to create or discard them; the buttons **Entwürfe anlegen** (create drafts) and **Alle Entwürfe verwerfen** (discard all drafts) of earlier versions are gone. The card **Stand** says so: `Entwürfe folgen den Regionen der Person von selbst. Gesendet wird erst, wenn du sie freigibst.` (Drafts follow the person's regions by themselves. Nothing is sent until you approve them.)

- A person has a draft for every broker on the broker list that applies to one of the person's regions in the first rollout (EU and USA), one per broker and law. That can be hundreds: for a person in `eu` it was 807 in testing. Platforms and company data get no draft.
- A draft whose broker or law no longer applies, for example after a region was removed, disappears. A draft whose legal basis or regions changed is updated. Approved and sent requests are never changed this way, and there is never a second open request for the same person, broker and law.
- A broker that got a letter for the person in the last 6 months gets no new draft. After that, a draft for the next round appears; its letter names the date and reference of the earlier one. If the person's last approval still covers it, it is approved on its own; otherwise it waits for the owner (see "Approval carries into later rounds").
- The drafts follow after every change to a person on the panel (adding the person, contact details, regions, renaming, a confirmed address), after `person add`, `region add`, `region remove` and `sync` on the command line, and in every cycle after the sync. A law that comes into force or a 6-month interval that ends therefore counts within one cycle.
- A person with only unconfirmed mail addresses also gets drafts. Whether a draft may go out is decided at approval and again right before sending (see "Letters and approval").
- The attribute `drafts` of the person's sensor therefore changes on its own, for example after a sync.

If the person gets no draft at all, the card **Stand** says why:

| Note | Cause |
|---|---|
| `Wähle eine Region; dann entstehen die Entwürfe von selbst.` (Choose a region; then the drafts appear by themselves.) | The person has no region. |
| `noch keine Anträge (Erstausbau EU/USA)` | No region of the person is in the EU or the USA. |
| `Regionen stehen nach der ersten erfolgreichen Synchronisierung der Broker-Liste zur Wahl.` | There has been no successful sync yet, so no broker list yet. |

### Confirming mail addresses

A letter names only mail addresses the person has proven to control. The owner confirms each address with a six-digit code that the app mails to it from the work mailbox.

- Next to each current, unconfirmed mail address is the button **Code senden** (send code). After a press the page says `Der Code wird gleich an die Adresse gesendet. Er gilt 24 Stunden.` (The code is sent to the address shortly. It is valid for 24 hours.), and the address shows `Code wird gesendet` (code is being sent) until the sender has mailed it. Codes go out before letters.
- Once the code is out, the address has the field **Code aus der Mail** (code from the mail) with **Bestätigen** (confirm), and the button **Neuen Code senden** (send a new code). A right code shows `Adresse bestätigt; sie ist jetzt geschützt.` (Address confirmed; it is protected now.) and the badge `bestätigt – geschützt`.
- A code is six digits. It is valid for 24 hours from sending and works once. Five wrong entries use it up. It also dies at every restart of the app, including a code that was asked for but not sent yet, and when its address is marked `veraltet` or deleted.
- A new code can be asked for 10 minutes after the last one. At most 3 codes in 24 hours go to one address, and at most 3 in 24 hours are asked for by one HA user. Deleting the address and adding it again does not reset the count. A request over a limit is refused at once and nothing is queued.
- The work mailbox's own address can never be confirmed as a person's address, also not in another spelling that reaches it: for Gmail, with dots, with a `+tag` or at `googlemail.com`.
- A confirmed address stays confirmed when it is marked `veraltet`. Letters name confirmed addresses, current and former.
- Evidence that already existed for an address when it was confirmed is never announced as new.
- Without `smtp_host`, the code buttons are missing, and the card **Kontaktdaten** says how to set up sending.

The code mail comes from the work mailbox with the subject `Dein Bestätigungscode` (your confirmation code). Its text is fixed and in German. Besides the code it says that the code confirms that the address belongs to the recipient; that the household's work mailbox then sends data-protection requests (access, erasure and objection) to data brokers in the recipient's name; and that passing the code on to the person who asked for it agrees to this. It says the code is valid for 24 hours and once, and that a code nobody expected should not be passed on. It never names the person, and it holds no text that an HA user typed.

When a code is refused or does not fit, the top of the page says why:

| Note | Cause |
|---|---|
| `Das ist das Arbeits-Postfach selbst. Es kann keine Adresse einer Person sein; dafür geht kein Code hinaus.` | The address reaches the work mailbox. No code is sent. |
| `Ein neuer Code geht frühestens 10 Minuten nach dem letzten.` | The last code was asked for less than 10 minutes ago. |
| `Höchstens 3 Codes am Tag je Adresse und je Person, die sie anfordert. Bitte versuche es morgen erneut.` | 3 codes in 24 hours went to this address or were asked for by this HA user. |
| `Der Code stimmt nicht. Nach fünf falschen Eingaben verfällt er.` | Wrong code; one of five attempts is used up. |
| `Der Code ist abgelaufen. Lass dir einen neuen senden.` | The code is older than 24 hours. |
| `Für diese Adresse gilt gerade kein Code. Lass dir einen neuen senden.` | No code is valid for the address: none was sent, it was used up, or the app restarted. |

An entry that is not six digits gets the field error `Bitte die sechs Ziffern aus der Mail eingeben.` (Please enter the six digits from the mail.)

### Letters and approval

Nothing reaches a broker before the person's owner approves it on the person's page.

The card **Briefe** (letters) is shown whenever the person has drafts or approved requests not sent yet, also before an address is confirmed and without `smtp_host`, and from the first letter on. It holds one folded entry per law, `<law> – <n> Broker`, with the law's name from the broker list, for example `GDPR Article 17 erasure and Article 21 objection – 807 Broker`:

- the letter of that law as a broker gets it, with the person's name and confirmed addresses. The broker's name, the reference and, for a broker written to before, the earlier request show as placeholders in angle brackets, because the app fills them in when it sends. Before an address is confirmed, `<no confirmed address yet>` stands in place of the addresses;
- folded inside, **Broker und ihre Adressen** (brokers and their addresses): every broker with the address its letter goes to, or `nur per Formular` (by form only) when the broker has no usable mail address.

**Freigeben…** (approve) on the card opens the dialog **Anträge freigeben** (approve requests). The button is there only with `smtp_host` set and when there is something to approve. The dialog shows:

- for each law, how many drafts may go out, as `<law>: <n> Entwürfe`;
- the drafts that cannot go out, with the reason (see the table below);
- an estimate: `<n> Briefe, beim Tageslimit ≈ <d> Tage` (n letters, about d days at the daily limit);
- what the approval also covers: reminders, rebuttals of a demanded form or ID, one resend after a bounce, and the next rounds, as long as the letter stays the same;
- the required checkbox `Ja, diese Anträge im Namen der Person senden` (yes, send these requests in the person's name) and the button **Jetzt freigeben** (approve now).

One approval covers all drafts of the person that may go out, exactly as the page showed them. Afterwards the page says `Freigegeben. Die Briefe gehen nach und nach unter dem Tageslimit hinaus.` (Approved. The letters go out bit by bit under the daily limit.) If the drafts, the letter text or an address changed after the page was loaded, nothing is approved, and the page says `Die Daten haben sich geändert, bitte erneut prüfen. Nichts wurde freigegeben.` (The data changed, please check again. Nothing was approved.) If everything was approved already, it says `Es war schon alles freigegeben. Die automatische Fortsetzung ist an.` (Everything was approved already. The automatic continuation is on.)

What an approval covers later:

- A draft for a new broker, for example after a new region or a sync, stays a draft until the owner approves again.
- A draft for the next round of a broker already written to is approved on its own while the letter stays the same (see "Approval carries into later rounds" below).
- Renaming the person, confirming another address, and a change of the law's text or of the broker's name, subject or address in the broker list change what the letter would say. Approved requests not sent yet then need a new approval: the page offers **Freigeben…** again, and one approval covers them again. Until then, the sender returns them to draft when it reaches them, all of that broker's requests together, so a broker never gets one law alone because another law's text changed. A request whose broker no longer applies to the person's regions returns to draft on its own.

What a letter contains is described under "Sending" below.

### Approval carries into later rounds

Six months after a letter, the broker's next round appears as a draft (see "Request drafts"). In each cycle, right after the drafts, the app approves such a draft on its own when all of these hold:

- the person's **automatic continuation** is on;
- the draft's letter would go to the same recipient with the same letter text and the same broker part as the request it follows, so the person's name, confirmed addresses, the law's text and the broker's entry in the broker list are unchanged;
- the earlier letter did not end `unzustellbar` (undeliverable).

A broker's drafts continue together or not at all, so a broker never gets one law alone while another law's round waits. A draft for a broker the person never wrote to always waits for the owner. Without `smtp_host` nothing continues.

A next round that does not continue waits for the owner. The card **Stand** lists it as `Neue Runde` (or `<n> neue Runden`) with the badge `wartet auf Freigabe` (waits for approval) and the text `Der Brief oder eine Adresse hat sich geändert; deshalb geht die neue Runde erst nach deiner Freigabe hinaus.` (The letter or an address changed; so the new round goes out only after your approval.) It counts in the person's `needs_attention`, and the owner gets one notification per person and waiting round (see "Notifications").

The card **Briefe** shows `Automatische Fortsetzung: an` (on) or `Automatische Fortsetzung: aus` (off) with a line on what that means. The continuation is on for every person after the update and after each approval. **Freigabe zurücknehmen** switches it off: from then on no reminder, rebuttal or resend goes out for the person's letters, and no later round continues, until the owner approves again. Queued follow-ups are dropped when the sender reaches them. The outcomes still move on their timers, so a letter can still end `abgelehnt` (refused) or `ohne Ergebnis` (no result) while the continuation is off. With the continuation off and nothing to approve, the card offers **Fortsetzung einschalten…** (switch continuation on), a dialog with the checkbox `Ja, für diese Person wieder einschalten` (yes, switch it on again for this person) and **Jetzt einschalten** (switch on now).

Why a draft cannot go out, as the card **Stand** and the dialog list it, with the number of drafts:

| Reason | Cause |
|---|---|
| `gehört keinem Home-Assistant-Nutzer` (belongs to no HA user) | The person was created on the command line. Such a person never gets a letter. |
| `wartet auf eine bestätigte Mail-Adresse` (waits for a confirmed mail address) | The person has no confirmed current mail address. |
| `Der Name enthält Zeichen, die ein Brief nicht nennen kann; bitte umbenennen` (the name holds characters a letter cannot name; please rename) | The name breaks the name rule. See "Renaming a person and the name rule". |
| `Broker gilt nicht mehr für die Regionen` (broker no longer applies to the regions) | The broker no longer applies under the draft's law. The next derivation removes the draft. |
| `nur per Formular, keine Mail-Adresse` (by form only, no mail address) | The broker list has no usable mail address for the broker: not one plain address, or the work mailbox's or a person's own address. The app does not fill in web forms. |
| `Broker in den letzten 6 Monaten schon angeschrieben` (broker written to in the last 6 months) | A letter to this broker for this person was sent, or may have been sent, less than 6 months ago (see "Sending"). |

### Withdrawing and sending again

- **Freigabe zurücknehmen** (withdraw approval) on the card **Stand**, shown while the person has approved requests, returns every approved request not yet handed to the mail server to draft: `Freigabe zurückgenommen; die Anträge sind wieder Entwürfe.` If a letter is being handed to the mail server at that moment, it cannot be stopped, and the page says so; if that handover does not get through, its requests become drafts instead of going out later. Sent letters stay sent. Withdrawing also switches the person's automatic continuation off, and the card says `Danach ruhen Erinnerungen, Einwände und spätere Runden bis zur nächsten Freigabe.` (After that, reminders, rebuttals and later rounds rest until the next approval.)
- The card **Stand** lists each letter whose delivery is unknown or refused, with the broker, the time and a badge: `kam vielleicht an` (may have arrived) for a letter whose handover the mail server did not confirm, for example because the connection broke, and `nicht zugestellt` (not delivered) for a letter the mail server refused. An unknown letter is never sent again on its own. Its line says `Erneutes Senden kann einen zweiten Brief bringen.` (Sending again can bring a second letter.)
- **Erneut senden** (send again) next to such a letter, shown with `smtp_host` set, queues its requests again: `Der Brief wird erneut gesendet.` The sender then sends a new letter with a new reference, after the owner's approval as it stands, so a change since then returns the requests to draft as above. If the approval was withdrawn while that letter was being handed over, nothing is sent: its requests become drafts at once, and the page says `Die Freigabe für diesen Brief wurde zurückgenommen; seine Anträge sind wieder Entwürfe. Er geht erst nach einer neuen Freigabe hinaus.` (The approval for this letter was withdrawn; its requests are drafts again. It goes out only after a new approval.) This is the only way past the 6-month rule.
- Withdrawing also returns the requests of an unknown or refused letter to draft. An unknown letter still counts for the 6-month rule, because it may have arrived; a refused one does not.

### Renaming a person and the name rule

**Umbenennen** (rename) at the top of the person's page opens the dialog **Person umbenennen** (rename person) with the current name and **Speichern** (save). A letter names the person with this name.

The name rule: a name holds letters of any alphabet, also with accents, spaces, hyphens, apostrophes (`'` and `’`) and periods, and at least one letter. Digits, brackets, `@`, tabs and line breaks are refused, so that a name cannot carry text a broker should not read. A refused name gets the field error `Nur Buchstaben, Leerzeichen, Bindestriche, Apostrophe und Punkte; so kann ein Brief den Namen nennen.` (Only letters, spaces, hyphens, apostrophes and periods; so a letter can name the name.) The rule applies when a person is added, on the panel and on the command line, and when a person is renamed.

A person stored before 0.6.0 under a name that breaks the rule keeps it until renamed. Their drafts show the reason `Der Name enthält Zeichen, die ein Brief nicht nennen kann; bitte umbenennen`, and **Freigeben…** is missing until then. A rename changes no draft, only the letter text; approved letters not sent yet then need a new approval (see "Letters and approval"). The person's sensor gets the new name right away.

### Opening the panel from the dashboard

There is no button for codes or approval directly in the dashboard, because only the panel knows which HA user is pressing and changes only that user's own people. The app's own dashboard card has the button **Panel öffnen** (open panel), which opens the panel. See "Dashboard card" below.

### Pages that show no data

These pages show a heading and a short text instead of data:

| Heading | Cause |
|---|---|
| `Kein Home-Assistant-Nutzer` (no Home Assistant user) | The request did not come through the sidebar, so it came without an HA user. |
| `Formular abgelaufen` (form expired) | The form is invalid or dates from before a restart of the app. Reload the page and fill in the form again. The entries are lost. |
| `Nicht gefunden` (not found) | The person or the entry does not exist or belongs to another HA user. Both look the same. |
| `Gerade beschäftigt, bitte erneut senden` (busy right now, please send again) | A cycle is writing to the database at the moment. Reload the page or send again. |
| `Ungültige Anfrage` (invalid request) | The app could not read the request, for example because it was too large. |
| `Unerwarteter Fehler` (unexpected error) | See `ui: unexpected <class>` below. |

### Why the mailbox is in the Configuration tab

Server, user and app password are entered only in the **Configuration** tab of the app, which only HA administrators can open. The panel never receives the password and therefore cannot reveal it. It shows only whether a mailbox is set up: `nicht eingerichtet` (not set up) with the steps to set one up, or `eingerichtet` (set up) with server and port. It never shows the user or the mail address, and neither does any sensor or notification. They belong to the login to the mailbox and therefore stay in the **Configuration** tab, which only administrators open. The work mailbox is a shared mailbox for everyone. Requests and code mails go out from it, so that nobody has to send from their own address. It belongs to no person. Below server and port, the card shows whether sending is ready (see "Sending").

Status and test use the settings from the last start of the app. After saving new options, restart the app.

### Connection test

**Verbindung testen** (test connection) on the mailbox page connects to the mail server over TLS, logs in, lists the folders and logs out. With `smtp_host` set, it then also logs in to the SMTP server and quits; if the IMAP step fails, the SMTP step is skipped, so a wrong password is tried only once. The test reads and sends no mail. Every user of the panel can start it and sees the result of the last test with its time in UTC (`Letzter Test: …`, last test), before the first test `Letzter Test: noch kein Test` (last test: no test yet). Reloading does not repeat the test. Without a mailbox set up, the button is missing, and so it is after `Anmeldung vom Mailserver abgelehnt.` until a restart, whether the test or the sender got that refusal.

The results do not say which of the two servers failed. A failed SMTP step shows as `Keine Verbindung zum Mailserver möglich.`, `TLS-Prüfung des Mailservers fehlgeschlagen.` (also when the server offers no STARTTLS on a port other than 465), `Anmeldung vom Mailserver abgelehnt.` or `Unerwartete Antwort vom Mailserver.`

| Result | Cause |
|---|---|
| `Verbindung erfolgreich. Gefundene Ordner: Hauptordner, Spam-Ordner.` (Connection successful. Folders found: main folder, spam folder.) | All fine. The scan reads both folders. |
| `Verbindung erfolgreich. Gefundene Ordner: Hauptordner.` | The mailbox has no folder with the attribute `\Junk`. The scan reads only the main folder. |
| `Verbindung erfolgreich. Gefundene Ordner: Spam-Ordner.` | Neither a folder with `\All` nor `INBOX`, only one with `\Junk`. The scan reads only the spam folder. |
| `Verbindung erfolgreich. Gefundene Ordner: keine.` (none) | Neither a folder with `\All` nor `INBOX` nor one with `\Junk`. The scan finds nothing to read. |
| `Keine Verbindung zum Mailserver möglich.` (No connection to the mail server possible.) | Server or port wrong, or no connection. |
| `TLS-Prüfung des Mailservers fehlgeschlagen.` (TLS check of the mail server failed.) | The server's certificate does not match the host name or is not trusted. |
| `Anmeldung vom Mailserver abgelehnt.` (Login refused by the mail server.) | User or app password wrong or revoked. Until the next start of the app, no further test runs and nothing is sent, so that the mail server does not lock the account. The page says so under the result. The scan in the cycle is not affected and keeps trying (see `Scan failed: login refused by the mail server`). |
| `Verbindung zum Mailserver abgebrochen.` (Connection to the mail server lost.) | The connection dropped during the test. |
| `Unerwartete Antwort vom Mailserver.` (Unexpected answer from the mail server.) | The server answered differently than expected. |
| `Unerwarteter Fehler: <Klasse>.` (Unexpected error: <class>.) | An error the code does not expect. Only the type is shown, because its text could contain a secret. Please report it with the line. |

If the test does not run, one of these notes is shown at the top of the page, and the last result stays in place:

| Note | Cause |
|---|---|
| `Gerade läuft schon ein Test. Bitte lade die Seite gleich neu.` (A test is already running. Please reload the page shortly.) | Another user is testing right now. Only one test runs at a time. |
| `Der letzte Test ist weniger als 60 Sekunden her. Bitte warte kurz und teste erneut.` (The last test was less than 60 seconds ago. Please wait a moment and test again.) | There are at least 60 seconds between the starts of two tests. Below it is `Nächster Test frühestens um …` (next test at the earliest at …) with the time in UTC. |
| `Kein weiterer Test bis zum Neustart der App.` (No further test until the app is restarted.) | The last test ended with `Anmeldung vom Mailserver abgelehnt.`, or the SMTP server refused the sender's login. Check the app password in the **Configuration** tab and restart the app. |

### In the log

The panel writes no line per request to the log. The only line from it is:

- **`ui: unexpected <Klasse>`:** A request to the panel failed with an error the code does not expect, or a connection dropped while answering. Only the type is shown, because its text could contain personal data or a secret. The panel shows `Unerwarteter Fehler`. App and panel keep running. Please report it with the line.

### People of a deleted HA user

If an HA user is deleted, their people stay in the database with all their data, but appear on the panel for nobody. **Requests the deleted user approved keep going out** until an administrator deletes the person, and so do the follow-ups to sent letters and the later rounds that continue the approval: the app cannot ask Home Assistant whether a user still exists, and the approval came from that user while it existed. Nobody can withdraw them on the panel. Their sensors stay visible to all HA users until the person is deleted. Even a newly created user with the same name does not see them, because the new user gets a new ID. Only an administrator can remove them, through the command line in the container (see also "By hand in the container" further below):

```sh
python3 -m databroker_shield --db /data/databroker-shield.sqlite3 person list
python3 -m databroker_shield --db /data/databroker-shield.sqlite3 person delete 3
```

`person list` shows `HA user <ID>` or `no HA user` under each person. Delete every person whose ID no longer belongs to an existing HA user with `person delete` and their number. This also deletes their drafts, approvals and letters, and stops their queue: a letter that is being handed to the mail server at that moment may still go out, but no further one does. Their sensor disappears after the next cycle or at the next start of the app, because the command line does not wake the running app. Earlier backups still contain them.

### How far "visible only to the own HA user" goes

Inside the panel, every HA user sees and changes only their own people. A person of someone else behaves like one that does not exist. Beyond that, this gives no protection:

- **Sensors** are visible to every HA user. Every person has a sensor with their name and their numbers, including other users' people and people without an HA user. This is intended: in the household, everyone should see the status of every person. No sensor shows mail addresses, region names, broker names, references or HA users. The app's dashboard card shows the same as the sensors and nothing more.

- **HA administrators** reach all people through a terminal with the command line and through backups.
- **Backups** contain the database with all people of all users.
- **Any script on the origin of Home Assistant**, such as another Ingress app or a custom card on the dashboard, can call the panel in the name of the currently logged-in user and read and change that user's people, including asking for codes and approving letters.

## Sending

With `smtp_host` set, one background sender in the app hands every mail to the SMTP server of the work mailbox: confirmation codes, the letters the owners have approved, and the follow-ups to those letters (see "Replies and follow-ups"). All mail leaves from the work mailbox address, over TLS. The sender runs on its own, between and during cycles, and starts again with the app.

### Pace and daily limit

- One mail at a time, with a pause of 60 to 120 seconds, chosen at random, between two mails.
- At most `daily_send_limit` mails in any 24 hours, codes, letters and follow-ups together. Codes go first, then follow-ups, then letters. Follow-ups share the letters' part of the limit. Of the limit, 5 mails are kept for codes, or half the limit, rounded down, when the limit is below 10. With the default of 100, at most 95 letters and follow-ups go out in 24 hours; with a limit of 3, two. At most 20 codes go out in 24 hours.
- Follow-ups go oldest first. Letters go in the order they were approved: one large approval delays a later one by days. The approval dialog shows the estimate.
- One letter per person and broker covers every law of the person's approved requests to that broker, for example both GDPR and CCPA for a person in `eu` and `california`.
- **The 6-month rule:** a letter to a broker that was sent, or may have been sent, holds that broker for the person for 183 days from the letter, across all laws. During that time the broker gets no new draft, and a stored draft for it cannot go out. A refused letter does not count. The only way past the rule is **Erneut senden** on an unknown or refused letter. The automatic resend after a bounce (see "Automatic follow-ups") repeats the same letter and is not a new one.

The panel shows the state of sending on the card **Stand** and on the mailbox page, and the work mailbox sensor shows it as the attribute `sending`:

| Panel | `sending` | Meaning |
|---|---|---|
| `Versand aus` (sending off) | `off` | `smtp_host` is empty. Nothing is sent. |
| `Versand bereit` (sending ready) | `ready` | Mail can go out. |
| `Versand pausiert` (sending paused) | `paused` | The mail server asked for a pause; the page says until when and why. |
| `Versand gestoppt` (sending stopped) | `blocked` | The mail server refused the login. Nothing is sent until the app restarts. Check the app password in the **Configuration** tab. |

### When the mail server says no

| Answer of the mail server | What happens |
|---|---|
| Daily quota used up (`5.4.5`) | All sending pauses for 24 hours: `Der Mailserver meldet sein Tageslimit erreicht` (the mail server reports its daily limit reached). |
| Suspected spam (`5.7.1`) | All sending pauses for 24 hours: `Der Mailserver hält die Mails für Spam` (the mail server takes the mails for spam). If the answer came for the recipient or after the content, it is about that one mail: the letter also counts as refused and waits for the owner, so it is not tried again first after the pause; a code is dropped like a refused one. |
| Slow down (`421` with `4.7.x`, or `454`) | All sending pauses for 2 hours: `Der Mailserver bremst den Versand` (the mail server slows sending down). |
| Login refused (`535` or `534`, or neither `PLAIN` nor `LOGIN` offered) | Sending stops until the app restarts, and so does the connection test. The app logs in once per attempt, with `PLAIN` when the server offers it and `LOGIN` otherwise, so a wrong password costs one refused login. |
| No connection, TLS failed, or another temporary error before the mail was handed over | Nothing was handed over. The mail stays queued and is tried again after the pause between two mails. |
| Another refusal of the recipient or the content | A letter becomes `nicht zugestellt` (refused) and waits for the owner. A refused code is dropped; the owner can ask for a new one. |
| The connection broke after the content was handed over | The mail may have gone out. A letter becomes `kam vielleicht an` (unknown) and is never sent again on its own. A code counts as sent. |

A pause lasts across a restart of the app. A letter that was being handed over when the app stopped becomes `kam vielleicht an` at the next start.

A follow-up is never sent twice. One that may have gone out (the connection broke after the content, or the app stopped while handing it over) counts as sent. One the mail server refused after the content is never tried again: a refused resend makes the letter `unzustellbar`, and a refused reminder or rebuttal leaves the letter on its timer. A follow-up that failed before the content was handed over stays queued, as a letter does.

### What a letter contains

A letter is a plain-text mail in English:

- **From** the work mailbox address, **to** the broker's mail address from the broker list. The subject is the broker's request subject from the broker list, or `Data protection request`, followed by the reference in brackets, for example `[DBS-ABCDEFGHJK]`. The reference is random and unique in the app.
- **In the person's voice:** the person's name and their confirmed mail addresses, current and former. It says that the person chose the address the mail comes from for this correspondence and asks for the reply there, where the app reads it.
- **One section per law,** each ending with the deadline for the answer in days from the broker list:
  - GDPR: access under Article 15, including the source of the data (Article 15(1)(g)), followed by the broker list's GDPR request, erasure under Article 17 and objection under Article 21, and then the app's own ground for erasure (Article 17(1)(d), unlawful processing unless the broker shows a lawful basis under Article 6(1)) and restriction of processing while the objection is verified (Article 18(1)(d) and 18(2));
  - CCPA: to know what was collected, from which sources, for which purpose and to whom it was disclosed; deletion, also by service providers and contractors; and an opt-out of the sale and sharing of the data;
  - every other law: the request text from the broker list.
- For a broker written to before, the date and reference of the earlier letter.
- At the end: please send every message only to the address the mail comes from; please do not write to the listed addresses, which only serve to find the data; the person will not fill in a form, confirm through a link or send an identity document; a broker that cannot handle the request should say why; the reference to quote in the reply; and the person's name.

Up to version 0.6.3 the closing asked a broker that wanted to verify the person to write to one of the person's own addresses, which the app never reads, so a confirmation could have gone unseen. Since version 0.7.0 the closing asks for the answer at the sending address first and offers the confirmation mail as an option. Because the letter text changed, an approval given before 0.7.0 no longer matches: every person needs one new approval (see the changelog).

Since version 0.8.3 no mail to a broker offers that confirmation any more: the letter, the reminder and the rebuttal ask the broker not to write to the person's own addresses. A broker may still do so, and one that insists on verifying the person may refuse the request. An approval given before 0.8.3 no longer matches, so the next round and a resend need one new approval per person; reminders and rebuttals go on without it.

A letter never contains a phone number, a postal address, an unconfirmed mail address, a birth date, an identity document or the app password. Of the work mailbox it shows only the sender address. The broker list has no category for address traders, so in this version no letter carries a postal address.

For each letter the app keeps the reference, the Message-ID, the recipient, the sender address, the laws it covered, its state and its time, until the person is deleted. Which brokers were ever written to, and when first, is kept even after that.

Besides the letter, a broker sees the mail's headers. The Message-ID ends with the domain of the work mailbox, and the app introduces itself to the SMTP server as `localhost`, so the name of the container is not shown. Gmail adds its own `Received` headers, which probably show the household's public IP address to every broker. Nothing in the app can hide that, short of sending through a relay.

### Who speaks in the letter

The letter is written in the first person, in the person's name, and names the work mailbox as the address the person chose for this correspondence. The code mail records the person's agreement. A broker may still treat the shared mailbox as an agent and ask for proof of authority: the European Data Protection Board's guidance lets a controller ask an agent for it, and the CCPA regulations let a business demand signed permission. Most other US state laws let an agent only opt out on someone's behalf. This version attaches no authorisation and sends no postal address. A demanded form or ID gets the app's rebuttal (see "Automatic follow-ups"); a request for proof of authority or for a postal address has to be answered by hand from the work mailbox. Both are planned for a later version.

Californians can also use California's Delete Request and Opt-out Platform (DROP). A resident enrols there themselves; the app does not create accounts. The app still sends its CCPA letters by mail.

### Lines in the log

The sender writes these lines only when what they say changes, never one per mail. None of them names a person, an address, a broker or a reference.

| Line | Meaning |
|---|---|
| `send: on, at most <n> mails a day` | Sending runs with this daily limit: after the start, and again when a pause ended. |
| `send: paused until <UTC> (<reason>)` | All sending pauses until this time. `<reason>` is `quota`, `rate_limited` or `spam` (see "When the mail server says no"). |
| `send: login refused; sending stops until the app restarts` | The mail server refused the login, in the sender or in the connection test. Check the app password in the **Configuration** tab and restart the app. |
| `send: could not reach the mail server (<outcome>)` | `<outcome>` is `ConnectFailed` (no connection), `TlsFailed` (TLS failed, or no STARTTLS on offer) or `Transient <code>` (a temporary error with its reply code). The mail stays queued. |
| `send: <n> letters left as unknown after a restart` | At the start, letters that were being handed over when the app stopped became `kam vielleicht an`. They wait for the owner. |
| `send: unexpected <class>` | An error the code does not expect. Only the type is shown, because its text could contain a secret. Sending keeps running. Please report it with the line. |

## Replies and follow-ups

Since version 0.7.0 the app reads the brokers' replies to its own letters, gives every letter an outcome with a legal deadline, and sends reminders, rebuttals and one resend by itself. Nobody has to read broker mail, and no approval is needed beyond the person's last one (see "Approval carries into later rounds"). Fixed German and English rules decide everything; no AI is involved. Reading replies needs the mailbox settings; sending follow-ups also needs `smtp_host`.

### How replies are found

In every scan, for each folder, the app looks for mail that belongs to an **open letter**: a letter that was handed to the mail server (`gesendet`, or `kam vielleicht an`) and whose outcome is not yet `gelöscht` or `keine Daten`.

- **Server-side search.** The app asks the mail server for mail whose `In-Reply-To` or `References` header holds one of its Message-IDs (of the letter, of its follow-ups, or of an earlier letter replaced by **Erneut senden**), for mail whose subject holds `DBS-` and the letter's reference, and for mail from `mailer-daemon` whose text holds one of its Message-IDs, which is how bounces are found. Each search covers mail since one day before the oldest open letter. The server answers only with the numbers of matching mails, so the app never reads a header of mail that does not refer to its letters.
- **Sender alone, main folder only.** A mail whose sender belongs to a broker counts for that broker's letter only when exactly one letter to that broker is open and not final, the mail arrived after that letter, it is not bulk or list mail (`Precedence: bulk` or `list`, or a `List-Unsubscribe` header), and it refers to no other letter of the app. If several letters are open that the sender could answer, for example for two people or because one privacy desk answers for several brokers, the mail belongs to the one letter that went to exactly the sender's address, else to the one letter whose broker the mail names in full in its subject or text. If neither gives exactly one letter, the mail is ignored for good: the app keeps a hash of its Message-ID so it never gives the mail to whichever letter is left later.
- **Never a reply:** mail sent from the work mailbox address and mail carrying one of the app's own Message-IDs, such as the copies of its letters in the main folder.

A mail belongs to a letter by its threading headers first, then by the reference in its subject (the reference of a replaced letter belongs to the letter that took over its requests), then, for a bounce, by the Message-ID of the returned mail, and only then by its sender.

### What the app reads and keeps

- **Step 1, every candidate:** the headers `From`, `Message-ID`, `In-Reply-To`, `References`, `Subject`, `Auto-Submitted`, `Precedence`, `List-Unsubscribe` and `Content-Type`, and the mail's structure. A mail the app already stored stops here. A mail that belongs to no letter stops here too; its text is never fetched.
- **Step 2, a bounce report found by the search:** its delivery-status part and the headers of the returned mail, each capped at 16 KiB, and nothing else. They are fetched before the report is given to a letter, because the returned Message-ID in them is what names the letter.
- **Step 3, only a mail that belongs to a letter, or by its sender to one of several:** the first 16 KiB of its first plain-text part, or else of its HTML part, and never an attachment.
- The folders are opened read-only and every part is fetched without marking it read. No mail is flagged, moved or deleted.
- **Kept per reply:** a SHA-256 hash of its Message-ID, the letter it belongs to (and the follow-up, when it answers one), its class, its folder (`main` or `junk`) and its arrival time. For a mail ignored under the sender rule, only the hash and the arrival time. Subject, text, sender address and quoted text exist only in memory during the scan and never reach the database, the log, a sensor, a notification or the panel. The one exception is a redirect: the single address a broker names for requests is kept, on the letter and for the broker, when it lies on the broker's own website domain (see "Redirect to another address"). That is the broker's address, never a person's.
- Reading the same mail again, in the next cycle, in the other folder or after a restart or crash, changes nothing.
- A mail without a `Message-ID` header cannot be recognised again, so it is never used and counts under `skipped` in every scan.
- A mail that cannot be read never stops the scan. If it belongs to a letter, it counts as an answer (`geantwortet`); otherwise it counts under `skipped`.

### Classes

The text is matched sentence by sentence after quoted text (`>` lines, "On … wrote:", "Am … schrieb", "-----Original Message-----", `From:`/`Von:` header blocks) and every sentence of the app's own letters are cut out, so a broker that quotes the request never confirms it by accident. The first rule that holds, in this order, decides:

| Class | When |
|---|---|
| Hard bounce, address gone | A delivery-status report with `Action: failed` and a status `5.1.x`: the address does not exist. |
| Other hard bounce | A delivery-status report with `Action: failed` and any other `5.x.x` status, for example a full mailbox (`5.2.2`) or a policy block (`5.7.x`). Delay notices, delivery notices and `4.x.x` reports are ignored. |
| Receipt | Any mail with `Auto-Submitted: auto-replied` is at most a receipt, unless it names another address for requests (then it is a redirect) or points to a form, such as "We do not accept privacy requests received via email. Please submit your request via this form." (then it is a demand), or says that a search found no data (then it is no data). It never confirms a deletion. |
| Refused by the broker | The broker says it is unable to comply or declines, rejects or refuses the request. A negated or conditional refusal ("no part of your request was denied", "if we deny your request") does not count. |
| Demand | The broker asks for an action: to use or complete a web form or portal ("requests must be submitted through our form"), to send a copy of an ID or passport, to verify the identity, or to click a link to confirm. |
| Extension | The broker announces that it needs more time or extends the deadline. A mere possibility ("may extend") does not count. |
| No data | The broker says it holds or found no data about the person, that a search found no record matching the details in the request, that it keeps no consumer data or no information on individuals at all, or that it holds nothing about people outside the United States or in the EU. A time limit after it ("longer than 90 days") makes it a retention rule, which does not count. |
| Deleted | The broker says in the past or perfect tense that the data was deleted, erased or removed, or that the deletion or erasure request was completed. A completed opt-out alone does not count. A negation or a condition within the five words before it ("not deleted", "once verified we will delete") never counts. |
| Receipt | The broker confirms that the request arrived or says it will process it. |
| Redirect | The broker asks to send the request to another address: "Please send your request to privacy@…", "This mailbox is not monitored; please direct requests to …", "Bitte wenden Sie sich an datenschutz@…". It replaces a demand, a receipt or an answer from the rows above, since writing to the named address is the quickest way on; a refusal, an extension, no data and a deletion still win. The same sentence must name the request ("request", "privacy", "data subject", "Anfrage", "Antrag", "Datenschutz" and the like), unless the reply says that its mailbox is not read ("this mailbox is not monitored", "dieses Postfach wird nicht überwacht"). So a contact line for questions ("If you have any questions, contact us at …", "Bei Fragen …", also when the question comes long before the address), a note on where to ask for information, an absence notice ("For urgent matters contact my colleague …"), a signature or a confidentiality footer does not count, and neither does an address the app already uses for the letter. |
| Answered | Everything else, including a reply that hands out data. |

When the rules are not sure, the class is "answered": that keeps the reminder path alive, while a wrong "deleted" would end it. A demand or a redirect in bulk mail (`List-Unsubscribe`, `Precedence: list`, or `Precedence: bulk` without `Auto-Submitted`) counts only as an answer, so the app never writes back to a newsletter or a mailing list. Auto-responders often add `Precedence: bulk` to their answers; with `Auto-Submitted` set, such a mail is a machine answer to the letter, not a newsletter. A broker system's automatic answer to the letter that sends the request to a form or to another address, marked `Auto-Submitted: auto-replied` or, by Outlook and Exchange, `auto-generated`, is a demand or a redirect and gets its one mail; since every kind of follow-up goes out at most once per letter, the same automatic answer to it starts no mail loop. Replies in other languages count as answers. A stored class is final; a later version with more phrases does not change it.

### Outcomes

Every letter handed over has an outcome beside its delivery state. The person's page shows it as a badge:

| Outcome on the panel | Meaning | Next step |
|---|---|---|
| `wartet` (waiting) | No reply yet. | Reminder after the deadline. |
| `Eingang bestätigt` (receipt confirmed) | The broker or its system confirmed the request. | Reminder after the deadline. |
| `geantwortet` (answered) | A human answer the rules could not place. | Reminder after the deadline. |
| `verlängert` (extended) | The broker announced an extension before the deadline; the deadline moved. | Reminder after the new deadline. |
| `Formular/Ausweis verlangt` (form or ID demanded) | The broker asked for a form or an ID. | The rebuttal goes out. |
| `Einspruch gesendet` (rebuttal sent) | The rebuttal was handed over. | Reminder after the deadline, at least 14 days after the rebuttal. |
| `andere Adresse genannt` (another address named) | The broker named another address for requests. | The letter goes there once (`Brief geht an die genannte Adresse`), or, when the address is not on the broker's website domain or there were several, `Adresse selbst prüfen: nicht die Domain des Brokers` (check the address yourself). |
| `an genannte Adresse gesendet` (sent to the named address) | The letter went to the address the broker named. | Reminder after the deadline, at least 14 days after; the deadline still counts from the first letter. |
| `erinnert` (reminded) | The reminder was handed over. | `ohne Ergebnis` 14 days later. |
| `unzustellbar, Neuversand folgt` (undeliverable, resend follows) | A bounce that may pass came back. | One resend 24 hours after the bounce. |
| `gelöscht` (deleted) | The broker confirmed the deletion. | None. |
| `keine Daten` (no data) | The broker holds no data about the person. | None. |
| `abgelehnt` (refused) | The broker refused, or demanded a form or ID again after the rebuttal. | None. |
| `ohne Ergebnis` (no result) | No success 14 days after the reminder. | None. |
| `unzustellbar` (undeliverable) | The address does not exist, the resend bounced, or the resend could not go out. | None. |
| `abgelöst` (closed by the next round) | The next round's letter to this broker was handed over. | None. |

- `gelöscht` and `keine Daten` are a **success**. A success replaces any other outcome, also a final one, and nothing changes it afterwards.
- `abgelehnt`, `ohne Ergebnis`, `unzustellbar` and `abgelöst` are **final**: only a late success changes them, and that sends nothing.
- Otherwise a reply moves a letter forward, never back: a receipt after an answer leaves it answered.
- When a later round's letter to a broker is handed over, every earlier outcome of that person and broker that is not final becomes `abgelöst`, and its queued follow-ups are deleted.
- A reply or bounce to a letter shown as `kam vielleicht an` proves that it went out. The letter becomes `gesendet`, as of its creation, with its requests, so its next round can follow, and it no longer needs attention.
- Letters sent before 0.7.0 get the outcome `wartet` with their deadline at the first scan after the update, and their replies are read from then on.

### Redirect to another address

Some brokers answer that requests go to another address. Since 0.8.0 the app sends the letter there by itself, once, within the person's last approval:

- **Only one address, only on the broker's domain.** The reply must name exactly one address the app does not already use, and its domain must be one of the hosts of the broker's `website` in the broker list, or below one (`dsar@privacy.broker.example` for `broker.example`). Anyone can send mail with a forged sender, so without this check a fake reply could send a person's request to a stranger. An address on another domain, or several addresses, send nothing: the letter shows `Adresse selbst prüfen` and keeps its reminder. If the same reply also asks for a form, it counts as a demand and gets the rebuttal instead, and a later demand moves the letter on as well.
- **The letter again, with the same reference.** It goes to the named address in the thread of the first letter, saying that the reply asked for this address and that the time limit runs from the first request. The deadline does not move. Later follow-ups to the letter go to the named address too.
- **The broker keeps the address.** It is stored for the broker, beside the broker list and never overwritten by a sync, so later letters to that broker, for any person and in later rounds, go there. Since the recipient changes, a request already approved but not yet sent and a next round wait for the owner's approval once, as after any address change.
- **A bounce forgets it.** If the mail to the named address bounces hard, the app forgets the address for the letter and the broker, and later mail goes to the broker list's address again.
- A second redirect for the same letter changes nothing.

### Deadlines

The deadline counts from the moment the letter was handed to the mail server, or from its creation for a letter shown as `kam vielleicht an`:

| Law | Deadline | Extended deadline |
|---|---|---|
| GDPR and UK GDPR | The same day of the next month; when that month is shorter, its last day. A letter of 31 August has its deadline on 30 September. | Three months after the start, so two months more. A letter of 31 May: 30 June, extended 31 August. |
| CCPA | 45 days, whatever the broker list says. | 90 days after the start. |
| Every other law | The days the broker list gives for the law. | Twice those days. |

- A letter covering several laws takes the latest deadline. A deadline on a Saturday or Sunday moves to the Monday after. Holidays are not counted.
- An extension counts once, and only when it arrived before the deadline. A later announcement counts as an answer.
- The letter itself still names the broker list's days for each law. The app's deadline follows the rules above.
- **Overdue:** a letter is overdue from one day after its deadline in force, the grace day, until its outcome is final.

### Automatic follow-ups

Right after a scan of every folder succeeded, the app decides which follow-ups are due, measured against the time that scan started. If the scan failed, for example because the mail server could not be reached, nothing is queued and no outcome ends on a timer, so an outage never sends a reminder blind. The sender then sends the queued follow-ups before new letters.

- **Rebuttal**, once per letter: when a reply demanded a form or an ID, also an automatic reply that sends the request to a form. It says that the request needs no form, that no ID will be sent, and that the broker should not write to the addresses listed in the request. For every law except the CCPA, other US state laws included, it cites Article 12(2) and 12(6) GDPR and the European Data Protection Board's Guidelines 01/2022; for the CCPA it cites section 7060 of the CCPA regulations; a letter covering both gets both. If a reply demands a form or an ID again at least 24 hours after the rebuttal, the outcome becomes `abgelehnt` once the deadline has passed.
- **Reminder**, once per letter: from the grace day after the deadline in force, and at least 14 days after a rebuttal, when the outcome is neither a success nor final, no bounce waits for its resend, and no other follow-up of the letter waits to go out. It says that the request has not been completed and that neither a confirmation of erasure nor one of holding no data arrived. 14 days after it was handed over without a success, the outcome becomes `ohne Ergebnis`; if the mail server refused the reminder, 14 days after it was queued. **The chain ends there.** The app files no complaint with a supervisory authority.
- **Resend**, once per letter: after a hard bounce that may pass (a status other than `5.1.x`), 24 hours after the bounce arrived. It repeats the original letter with its subject under a new Message-ID and goes to the recipient the owner approved, and only while the letter would still be approved as it is: if the person's name or confirmed addresses, the law's text or the broker's entry changed since the approval, nothing is sent and the outcome becomes `unzustellbar`. A bounce of the resend, or a refusal of the resend by the mail server, makes the outcome `unzustellbar`. A `5.1.x` bounce makes it `unzustellbar` at once, without a resend. A bounce of a reminder or a rebuttal changes nothing.

Every follow-up is a fixed English text from the work mailbox to the broker's address. A reminder and a rebuttal have the subject `Re:` plus the original subject with its reference. Every follow-up names the original letter in `In-Reply-To` and `References`, so it lands in the same thread. Each kind goes out at most once per letter. No follow-up answers automated or bulk mail, except that a bounce report starts the resend. Follow-ups stop at a success, when the next round goes out, and when the owner withdraws the approval. The follow-up texts are not part of what an approval checks, so a later version can change them without a new approval. Reminders and the rebuttal carry the person's current name and the letter's reference, so renaming a person after a letter went out changes the name in that letter's later reminder and rebuttal; the resend instead re-checks the full approval, as described above.

A letter that ended `unzustellbar` gets no automatic next round; its next round waits for the owner.

### On the person's page

The card **Briefe** stays once a letter went out. Below the line on the automatic continuation, a line such as `93 von 780 Briefen gesendet, 2 erledigt` (93 of 780 letters sent, 2 done) and a bar show how far the person's letters are, in five parts with their numbers below: `gelöscht oder keine Daten` (deleted or no data), `ohne Erfolg beendet` (ended without success: refused, no result or undeliverable), `braucht einen Schritt` (needs a step: an outcome that waits for a follow-up, or overdue), `wartet auf Antwort` (waiting for an answer) and `noch nicht gesendet` (not sent yet: the letters the person's open requests still make, one per broker). A letter closed by the next round is left out; its successor counts. A part without letters is not drawn.

Below the bar, the sent letters are folded by outcome, each fold with the outcome's badge and its number: first `überfällig` (overdue) with every overdue letter, then the outcomes that wait for a step (`andere Adresse genannt`, `Formular/Ausweis verlangt`, `unzustellbar, Neuversand folgt`, `erinnert`, `Einspruch gesendet`), then the waiting ones (`geantwortet`, `Eingang bestätigt`, `verlängert`, `an genannte Adresse gesendet`, `wartet`), then the final ones (`gelöscht`, `keine Daten`, `abgelehnt`, `ohne Ergebnis`, `unzustellbar`, `abgelöst`). The overdue fold and the folds that wait for a step are open. Within a fold, letters follow their deadline, side by side in as many columns as the width holds. A fold shows its first 25 letters and folds the rest under `Weitere <n> anzeigen` (show <n> more). Each letter shows the broker, then on one line a delivery badge for a letter shown as `kam vielleicht an` or `nicht zugestellt`, in the overdue fold its outcome badge (none for a plain waiting letter), the deadline as `Frist bis <date>` and the next step: `Erinnerung am <date>` (reminder on), `Einspruch geht raus` (rebuttal goes out), `Brief geht an die genannte Adresse` (letter goes to the named address), `Adresse selbst prüfen: nicht die Domain des Brokers` (check the address yourself: not the broker's domain), `ohne Ergebnis am <date>` (no result on), `Neuversand am <date>` (resend on) or `keine weiteren Schritte` (no further steps). Dates are days in UTC. The overview page has the card **Statistik** with all ten numbers of the metric sensors (see "Metric sensors" below) above the persons, or, below the persons, `Noch keine Anfragen gesendet` (no requests sent yet) before anything was counted.

### After updating to 0.7.0

- The update runs database migration 8 at the first start by itself. It adds the tables for replies, outcomes, follow-ups and counters and needs nothing from you.
- **Every person needs one new approval.** The letter's closing changed, so its text no longer matches the stamp of an approval given before 0.7.0. Approved letters not sent yet return to draft when the sender reaches them, and the page offers **Freigeben…** again. A next round after a letter sent before 0.7.0 waits for the owner once, with a notification, for the same reason. After that one approval, later rounds continue on their own.
- **Letters sent before 0.7.0 get follow-ups at once.** The automatic continuation is on for every person after the update, and reminders and rebuttals do not depend on the letter text. So the first scan that succeeds after the update can queue a reminder for every such letter past its deadline and grace day, and a rebuttal for a form or ID demand it finds, before any new approval. To hold them, choose **Freigabe zurücknehmen** on the person's page; that drops every queued follow-up of the person that has not gone out yet. One that the sender already handed over cannot be stopped.
- **No resend for letters sent before 0.7.0.** A resend checks the letter against the stamp of its own approval, which has the old letter text, and a new approval does not restamp letters already sent. A bounce that may pass therefore ends such a letter as `unzustellbar` without a resend, and its next round waits for the owner.
- The counters of the metric sensors start at 0. Letters sent before the update are not counted in `letters_sent`, but their replies count from now on.
- Until the checks of the installation guide confirm that Gmail finds replies and bounces, look at the work mailbox's inbox and spam folder now and then.

## Sensors in Home Assistant

The app creates three kinds of sensors in Home Assistant and keeps them up to date: one per person, one for the work mailbox and ten app-wide metric sensors. Every HA user sees all of them.

### One sensor per person

- **Entity:** `sensor.databroker_shield_person_<key>`. The key is a random sequence of 12 characters per person. It stays the same when the person is renamed, and no later person gets the key of a deleted one.
- **Name:** `<Name>: zutreffende Broker` (applicable brokers), for example "Erika Muster: zutreffende Broker". Control characters are dropped, and the name is cut off after 120 characters.
- **State:** the number of brokers on the broker list that apply to the person's regions in the first rollout (EU and USA), unit `Broker` (brokers). Without such a region, or before the first sync, it is 0. The number says which brokers come into question, **not** that they hold the person's data. There is no per-person evidence in this version; what came of the letters is in the attributes below.
- **Attribute `regions`:** the number of the person's legal regions, including regions without requests yet and regions upstream no longer lists. It never names a region.
- **Attribute `drafts`:** the number of request drafts of the person. Because there is one draft per broker and law, it can be larger than the state, for example for a person in the EU and in a US state. Drafts follow the regions, the broker list and the date on their own, so this number also changes without anyone pressing a button, for example after a sync.
- **Attribute `approved`:** the number of approved requests not sent yet, including those of a letter whose delivery is unknown or refused.
- **Attribute `sent`:** the number of requests whose letter the mail server took. A letter covers one broker and can cover several laws, so this counts requests, not letters.
- **Attribute `needs_attention`:** the number of letters whose delivery is unknown or refused and that still wait for the owner (see "Withdrawing and sending again"), plus each next round that waits for the owner's approval (see "Approval carries into later rounds"). A round counts once, however many brokers it holds.
- **Attributes of the person's letters** (see "Replies and follow-ups"), each a number over the person's letters handed over:
  - `answered`: letters with at least one human answer, that is any reply except a receipt or a bounce. A deletion, a refusal or a demand counts here too, so this is more than the outcome `geantwortet`;
  - `deleted`, `no_data`, `refused`, `undeliverable` and `no_result`: letters whose outcome is `gelöscht`, `keine Daten`, `abgelehnt`, `unzustellbar` or `ohne Ergebnis`;
  - `overdue`: letters past their deadline and its grace day whose outcome is not final.

The person sensors have no long-term statistics (no `state_class`), so that no statistics are left over from a deleted person.

### The work mailbox sensor

- **Entity:** `sensor.databroker_shield_work_mailbox`, name `Arbeits-Postfach: Broker mit Nachweis` (work mailbox: brokers with evidence).
- **State:** the number of brokers with evidence for the address of the work mailbox, unit `Broker` (brokers), including brokers that upstream no longer carries. `unknown` as long as no mailbox is set up or no scan has finished since the app started. After a restart of the app it is therefore `unknown` until the first scan of this run is finished. If a later scan fails, the number stays. The sensor has long-term statistics (`state_class: measurement`), the person sensors do not, so that no statistics are left over from a deleted person.
- **Attributes** from the start of the app:
  - `sending`: `off`, `ready`, `paused` or `blocked`, as in the table under "Sending";
  - `sent_24h`: the codes, letters and follow-ups handed to the mail server in the last 24 hours, the mails the daily limit counts.
- **Attributes** after the first cycle since the app started, missing before that:
  - `last_cycle`: start of the last cycle in UTC;
  - `sync`: `ok` or `failed`;
  - `scan`: `done` (scan ran), `skipped` (no mailbox set up), `waiting` (no broker list yet) or `failed`.

  The reason for a failure is shown by the status block in the log, never by the sensor.

### Metric sensors

Ten sensors show app-wide numbers over all people. Their entity IDs are fixed, and each has a unit and a state class but no device class, so Home Assistant keeps their long-term statistics and shows their history:

| Entity | Name | Unit | State class | Value |
|---|---|---|---|---|
| `sensor.databroker_shield_letters_sent` | `Databroker Shield: Briefe gesendet` | `Briefe` | `total_increasing` | Letters handed to the mail server, confirmed or not. |
| `sensor.databroker_shield_answered` | `Databroker Shield: geantwortet` | `Briefe` | `total_increasing` | Letters with at least one human answer, as the person attribute `answered`. |
| `sensor.databroker_shield_deleted` | `Databroker Shield: gelöscht` | `Briefe` | `total_increasing` | Letters that reached `gelöscht`. |
| `sensor.databroker_shield_no_data` | `Databroker Shield: keine Daten` | `Briefe` | `total_increasing` | Letters that reached `keine Daten`. |
| `sensor.databroker_shield_refused` | `Databroker Shield: abgelehnt` | `Briefe` | `total_increasing` | Letters that reached `abgelehnt`. |
| `sensor.databroker_shield_undeliverable` | `Databroker Shield: unzustellbar` | `Briefe` | `total_increasing` | Letters that reached `unzustellbar`. |
| `sensor.databroker_shield_reminders_sent` | `Databroker Shield: Erinnerungen gesendet` | `Erinnerungen` | `total_increasing` | Reminders handed to the mail server. Rebuttals and resends are not counted. |
| `sensor.databroker_shield_answer_rate` | `Databroker Shield: Antwortquote` | `%` | `measurement` | Letters with a human answer, in percent of the letters that are answered or past their deadline, with one decimal. A fresh answer counts at once, and the rate never exceeds 100. |
| `sensor.databroker_shield_median_days_to_answer` | `Databroker Shield: Tage bis zur Antwort (Median)` | `Tage` | `measurement` | The median of the days from handover to the first human answer, over the answered letters, with one decimal. |
| `sensor.databroker_shield_overdue` | `Databroker Shield: überfällig` | `Briefe` | `measurement` | Letters past their deadline and its grace day whose outcome is not final. |

- The **counters** (`total_increasing`) never go down, not even when a person and their letters are deleted. A letter raises each counter at most once, however often its replies are read. They start at 0 with version 0.7.0.
- The **gauges** (`measurement`) are computed over the current letters, so a deleted person's letters leave them. They are `unknown` while there is nothing to measure: the answer rate until a letter is answered or past its deadline, the median until a letter is answered, and `overdue` until a letter has an outcome.
- The overdue number moves when a deadline passes, also between two cycles.
- No metric sensor names a person, an address, a region, a broker, a reference or an HA user.

### When the sensors change

- A change on the panel, such as a new region, an approval or a confirmed address, shows in the sensor after a few seconds, and so does every mail the sender hands over. The result of a cycle shows right after the cycle.
- If a person is deleted on the panel, their sensor disappears after a few seconds. After `person delete` on the command line it disappears after the next cycle, and after a deletion while the app is stopped, at the next start.
- If Home Assistant rejects the deletion (`rejected HTTP <status>`, for example 405 when the Supervisor does not pass the deletion on), the app instead sets the sensor to `unavailable` and its name to "Databroker Shield: entfernte Person" (removed person). The sensor of a deleted person then shows "Nicht verfügbar" (unavailable) until the next HA restart, but their name is no longer in it. After the restart it is gone.
- If Home Assistant does not accept a single sensor or a sensor cannot be deleted, the other sensors and the notifications keep working. The app tries again every 30 seconds and writes a line to the log for it (see below).
- If a person is renamed, their sensor gets the new name immediately. Home Assistant still keeps the history under the old name, visible to all HA users, until it is deleted after the recorder's retention time. This also applies to the history of a deleted person. An administrator can remove it earlier with the action `recorder.purge_entities` and the sensor's entity.
- After a restart of Home Assistant the sensors are gone at first and are back at the latest one minute after Home Assistant answers again. The app checks this every 30 seconds.
- The sensors are plain states without a unique ID. Name, icon and area therefore cannot be edited in Home Assistant.

### Sensors on the dashboard

Standard cards show only the state. A tile card also shows attributes such as the drafts and the sent requests with `state_content`. Create one card per person with this YAML and replace the entity. In the card editor, the search finds the sensor by the person's name:

```yaml
type: tile
entity: sensor.databroker_shield_person_0123456789ab
state_content:
  - state
  - drafts
  - sent
```

For the work mailbox:

```yaml
type: tile
entity: sensor.databroker_shield_work_mailbox
state_content:
  - state
  - scan
  - sending
  - last_cycle
```

One card with every person, the work mailbox and a button that opens the app's panel is the app's own dashboard card, described next.

## Dashboard card

The app brings its own card for dashboards. It shows every person's numbers, the app-wide statistics and the work mailbox at a glance, in the look of the panel and in the dashboard's theme. You need no YAML and nothing else to install.

### Adding the card

1. Install or update the app and start it. The log shows `card: dashboard card installed; reload the browser to find it under "Add card"`.
2. Reload the browser page, so the browser loads the current card. Do this again after every update of the app.
3. Open a dashboard, choose **Edit dashboard** and **Add card**, and search for **Databroker Shield**. The list shows the card with a preview. Add it.

### What the card shows

The card is in German, like the panel. It reads only the app's sensors (see "Sensors in Home Assistant"), sends no request of its own and shows names only as text.

- **Head:** the app's shield and the title, by default `Databroker Shield`.
- **One block per person,** sorted by name: the person's name and seven numbers: **Regionen** (regions), **zutreffende Broker** (applicable brokers), **Entwürfe** (drafts), **freigegeben** (approved) and **gesendet** (sent), labelled as on the panel's **Stand** card, and **geantwortet** (answered) and **gelöscht** (deleted) from the attributes `answered` and `deleted`. When the attribute `needs_attention` is above 0, a warn badge next to the name says `Zustellung unklar oder abgelehnt: <n>` (delivery unknown or refused); the number also includes next rounds that wait for approval. A missing number shows as `–`, for example while the sensors still come from an older version of the app. A person added or deleted on the panel appears or disappears by itself; the card needs no editing. The sensor of a removed person ("Databroker Shield: entfernte Person") gets no block.
- **Statistik** (statistics): the numbers of the metric sensors (see "Metric sensors"), first **geantwortet**, **gelöscht**, **überfällig** (overdue), **Antwortquote** (answer rate) and **bis zur Antwort (Median)** (median days to an answer), then under `Weitere Zahlen` (more figures) **Briefe gesendet** (letters sent), **keine Daten** (no data), **abgelehnt** (refused), **unzustellbar** (undeliverable) and **Erinnerungen gesendet** (reminders sent). The rate shows as a whole percent such as `42 %`, the median in whole days such as `12 Tage`, and `unknown` as `–`. The section is missing while Home Assistant has none of the metric sensors, for example before the update to 0.7.0.
- **Arbeits-Postfach** (work mailbox): the number of brokers with evidence (`Broker mit Nachweis`), the number of mails in the last 24 hours (`gesendet (24 h)`, sent in 24 hours), a badge for the last cycle, a badge for sending, and the line `Letzter Zyklus` (last cycle) with its date and time. While the sensor is `unknown` (no mailbox set up, or no scan finished since the app started), the number of brokers shows as `–`.
- **Panel öffnen** (open panel): the only button. It opens the app's panel. The card offers no other action; everything that changes data stays on the panel. If the card cannot find the app's panel, it shows no button.

The badge of the work mailbox:

| Badge | Meaning |
|---|---|
| `noch kein Zyklus` (no cycle yet) | No cycle has finished since the app started. |
| `Abgleich fehlgeschlagen` (sync failed) | The last sync failed. |
| `Scan fehlgeschlagen` (scan failed) | The last scan failed. |
| `kein Postfach` (no mailbox) | No mailbox is set up. |
| `wartet auf Broker-Liste` (waiting for the broker list) | There has been no successful sync yet. |
| `abgeschlossen` (finished) | Sync and scan of the last cycle finished. |

The badge for sending:

| Badge | Meaning |
|---|---|
| `Versand aus` (sending off) | `smtp_host` is empty. |
| `Versand bereit` (sending ready) | Mail can go out. |
| `Versand pausiert` (sending paused) | The mail server asked for a pause. |
| `Versand gestoppt` (sending stopped) | The mail server refused the login; nothing is sent until the app restarts. |

Without the attribute `sending`, for example from an older version of the app, the card shows no badge for sending. The card shows the new numbers and sections after an update, such as **geantwortet**, **gelöscht** and **Statistik** after the update to 0.7.0, once the browser page is reloaded (see "Adding the card").

Without any sensor of the app the card shows only `Noch keine Daten von Databroker Shield` (no data from Databroker Shield yet), and without people `Noch keine Person angelegt.` (no person created yet).

The card editor has two fields: **Titel** (title) and **Arbeits-Postfach anzeigen** (show work mailbox), on by default. It always shows every person.

The card follows the dashboard's theme, light, dark or custom. The panel itself follows the device setting instead.

### How the app adds the card

The app registers the card as one dashboard resource of type `module`. The resource's URL starts with `data:text/javascript;charset=utf-8,` and holds the whole card, so nothing is written into Home Assistant's config folder and the app needs no access to it. Under **Settings > Dashboards > Resources** (shown in advanced mode, which is switched on in the user profile) it is the one entry starting with `data:text/javascript`.

At every start with `dashboard_card` on, the app makes sure there is exactly one such resource with the current card. After an update it replaces the resource's URL in place, and it deletes a second resource of the app if there is one. It never changes or deletes any other resource. With `dashboard_card` off, the next start deletes the app's resource and nothing else. The app reads its options only at start, so after changing the option, save and restart the app.

### Dashboards with YAML resources

If Home Assistant keeps its dashboard resources in YAML instead of managing them in the UI, the app cannot add the card. It writes `card: dashboards use YAML resources; the card cannot be added automatically` to the log, and a Home Assistant notification titled `Databroker Shield` says the same in German. The notification comes again at every start of the app as long as this is so. There are two ways out:

- Let Home Assistant manage the dashboard resources in the UI: change the `lovelace` setting in `configuration.yaml` that keeps resources in YAML, restart Home Assistant and then restart the app.
- Turn `dashboard_card` off. The app then leaves the dashboards alone and sends no notification.

### Removing the card

Uninstalling the app leaves its resource behind; the app has no step that runs on uninstall. The card then keeps loading and shows what the sensors still hold. To remove the resource:

- **Before uninstalling:** turn `dashboard_card` off, save, restart the app and wait for `card: dashboard card removed` in the log. Then uninstall the app.
- **By hand:** under **Settings > Dashboards > Resources** (advanced mode), delete the entry starting with `data:text/javascript`. While `dashboard_card` is on, the next start of the app adds it again.

Remove the card from your dashboards as well; without the resource it shows an error.

### If the card does not appear

- **"Databroker Shield" is missing under "Add card":** reload the browser page. Check the log for the `card:` lines below.
- **The dashboard shows "Custom element doesn't exist":** the browser has not loaded the card. Reload the browser page. If that does not help and Home Assistant is reached through a reverse proxy, the proxy may send a Content-Security-Policy that forbids `data:` scripts. Then the browser refuses the card. Allow `data:` for scripts in the proxy's policy, or use the dashboard without the proxy. The same error shows when the resource is gone, for example after `dashboard_card` was turned off.

### Lines in the log

The app writes these lines only when something changes, never one per attempt. None of them holds the card, a resource URL, the access token or anything about a person.

| Line | Meaning |
|---|---|
| `card: dashboard card installed; reload the browser to find it under "Add card"` | The app added the card's resource or brought it up to date, for example after an update of the app. Reload the browser page. |
| `card: dashboard card is up to date` | The resource was already right. Nothing was changed. |
| `card: dashboard card removed` | `dashboard_card` is off, and the app deleted its resource. |
| `card: dashboard card is off; nothing to remove` | `dashboard_card` is off, and there was no resource of the app. |
| `card: Home Assistant does not answer (<outcome>); the card follows when it does` | Home Assistant does not answer, for example during a restart. The app tries again every 30 seconds. |
| `card: Home Assistant runs in safe mode; the card waits` | Home Assistant runs in safe mode or recovery mode. The app tries again every 30 seconds and adds the card once Home Assistant runs normally. |
| `card: dashboards use YAML resources; the card cannot be added automatically` | See "Dashboards with YAML resources" above. |
| `card: Home Assistant refused the resource (<outcome>)` | Home Assistant refused the access token or a command for the resource. The app does not try again until its next start. Restart the app. If the line stays, please report it. |
| `card: no SUPERVISOR_TOKEN; the card is off` | The Supervisor gave no access token, for example when started outside Home Assistant. The app neither adds nor removes the card. |

`<outcome>` is a fixed value without any content of the answer: `unavailable` (no connection or a timeout), `unavailable HTTP 502` (Home Assistant is starting), `unexpected <class>` (an answer of the wrong shape or an unexpected error, only its type), `refused auth_invalid` (access token refused) or `command error <code>` (Home Assistant rejected a command, only its error code).

## Notifications

With the option `notify_entity`, the app reports when a cycle finds evidence for a broker that has never been reported for the work mailbox or for a person, and when a person's next round waits for the owner's approval.

**Finding the notify entity:** The Companion app creates a notify entity for every phone. Under **Developer tools > States**, filter for `notify.` and copy the phone's entity, for example `notify.mobile_app_` followed by the name of the phone. It must be listed there as a state. An action of the same name is not enough. Enter the option in the **Configuration** tab, save it and restart the app. Only `notify.` followed by lowercase letters, digits and `_` is allowed.

**What is reported:** at most one notification per cycle, with the title `Databroker Shield` and one line for the work mailbox and one per person with the number of new brokers, for example:

```text
Arbeits-Postfach: 2 neue Broker
```

(Work mailbox: 2 new brokers.) A person would appear with their name, for example "Erika Muster: 1 neuer Broker" (1 new broker). Broker names, mail addresses and regions never appear in a notification. Lines with new brokers are for information only; there is nothing to do. Lines for people with new brokers come only once there is evidence per person; this version collects evidence only for the work mailbox. A broker's mail after the first letter to that broker is a reply and is never reported as evidence (see "Replies and follow-ups").

A next round that waits for the owner (see "Approval carries into later rounds") gets one line per person and round, for example "Erika Muster: Eine neue Runde wartet im Panel auf Freigabe." (A new round waits for approval in the panel.) This line asks for action: open the person's page and approve. It names no broker. Each waiting round is reported once.

**Never twice:**

- What has been reported is never reported again, not even after a restart of the app.
- Evidence from before version 0.3.0 counts as reported. The update reports nothing.
- Without `notify_entity`, the app reports nothing, and the sensors work as usual. If the option is set later, the first notification summarises everything found since the update.

**If it does not work:**

- If a notification fails, the app writes `ha: notification failed (<result>); it is tried again after the next cycle` to the log. It is not lost. The app tries again after the next cycle, or as soon as Home Assistant answers again after an outage.
- If the entity does not exist or is `unavailable`, the notification waits, and the log shows `ha: notify entity not found or unavailable; notifications wait`. The line appears only if there is something to report. The app checks the entity only after the next cycle or when Home Assistant answers again. After correcting the option, restart the app. The restart runs a cycle, and the waiting notification comes with it.
- A notification that Home Assistant has accepted counts as sent, even if the phone does not show it because of the home Wi-Fi.

## Access to Home Assistant

For sensors, notifications and the dashboard card, the app has the permission `homeassistant_api` in `config.yaml`. **This permission gives the app administrator access to Home Assistant.** The app uses it only to write, read and delete its own sensors, to read the list of all states once at start (to remove sensors of deleted people), to read the state of the notify entity, to call `notify.send_message`, to keep its dashboard resource, and to call `persistent_notification.create` when dashboards use YAML resources. The sidebar panel never talks to Home Assistant and does not know the access token. The security rating stays at 8.

For the dashboard resource the app uses Home Assistant's WebSocket API, also through the Supervisor, once per start: it reads whether Home Assistant runs in safe mode (`get_config`), whether resources are kept in YAML (`lovelace/info`) and the list of resources (`lovelace/resources`), and then creates, updates or deletes only its own resource. The app reads and writes nothing in Home Assistant's config folder and has no access to it: `config.yaml` maps no folder, and the card lives only in Home Assistant's resource storage.

The Supervisor gives the app the access token (`SUPERVISOR_TOKEN`) at start. The app reads it once and sends it only to Home Assistant: in the `Authorization` header of the REST calls and in the `auth` message that opens the WebSocket connection. It never writes it to the log, the database, a sensor, a notification, a page, the card or the resource URL. The mailbox app password also never goes to Home Assistant.

The lines of the card installer are under "Dashboard card" above.

### Lines in the log

The app writes these lines only when something changes, never one per attempt. None of them names a person, a broker, a sensor or the mailbox.

| Line | Meaning |
|---|---|
| `ha: no SUPERVISOR_TOKEN; sensors and notifications are off` | The Supervisor gave no access token, for example when started outside Home Assistant. Without it there are no sensors and no notifications. Cycles and panel keep running. |
| `ha: Home Assistant does not answer (<result>); sensors follow when it does` | Home Assistant does not answer, for example during a restart. The app keeps trying and brings the sensors back as soon as it answers again. |
| `ha: Home Assistant answers again` | Home Assistant answers again. Waiting notifications go out now. |
| `ha: token refused (HTTP <status>)` | Home Assistant refuses the app's access token (401 or 403). Restart the app. If the line stays, please report it. |
| `ha: could not update a sensor (<result>)` | Home Assistant did not accept the state of a sensor. The other sensors and the notifications keep working. The app tries again every 30 seconds. |
| `ha: could not remove a sensor (<result>)` | Home Assistant did not delete the sensor of a deleted person. On `rejected HTTP <status>`, the app instead sets it to `unavailable` without a name. It disappears at the next HA restart (see "When the sensors change"). Otherwise it tries again every 30 seconds. The rest keeps running. |
| `ha: could not list the sensors (<result>)` | At start, the app could not read the list of states, for example because it is larger than 16 MiB. Sensors of people deleted while the app was stopped then stay for now. The app asks again at the next change or the next cycle. Everything else keeps running. |
| `ha: notification failed (<result>); it is tried again after the next cycle` | See "Notifications" above. |
| `ha: notify entity not found or unavailable; notifications wait` | See "Notifications" above. Check `notify_entity`. |
| `ha: unexpected <class>` | An error the code does not expect. Only the type is shown. The app tries again on the next pass. Please report it with the line. |

`<result>` is a fixed value without any content of the answer: `unavailable` (no connection), `unavailable HTTP 502` or `unavailable HTTP 503` (Home Assistant is starting), `refused HTTP <status>` (access token refused), `rejected HTTP <status>` (request rejected), `failed HTTP <status>` (error in Home Assistant), `not found` or `unexpected <class>`.

## Error messages

### The app does not start

These errors stop the app with exactly one line and an exit code other than 0. Home Assistant shows it as stopped. No message shows the value of an option, only its name and the rule.

| Line | Cause |
|---|---|
| `error: cannot read options file /data/options.json: …` | The options file is missing or unreadable. Reinstall the app. |
| `error: options file /data/options.json: interval_hours must be a whole number from 1 to 168` | Interval outside 1 to 168. |
| `error: options file /data/options.json: upstream_repo must have the form owner/name` | Repository not in the form `owner/name`. |
| `error: options file /data/options.json: upstream_ref may contain only letters, digits, '.', '_', '-' and '/'` | Branch, tag or commit with invalid characters. |
| `error: options file /data/options.json: mailbox_user is required` (likewise `mailbox_host`, `mailbox_password`) | One mailbox field is set, and another required one is missing. |
| `error: options file /data/options.json: mailbox_host must be a host name without spaces` | The server name contains a space or control character. |
| `error: options file /data/options.json: mailbox_user may contain only printable ASCII characters without spaces` | The user name contains spaces or umlauts. |
| `error: options file /data/options.json: mailbox_password may contain only printable ASCII characters without spaces; enter a Gmail app password without the spaces Google displays` | The password contains spaces or umlauts. Usually the Gmail app password was copied with its spaces. |
| `error: options file /data/options.json: mailbox_address is required when mailbox_user is no email address` | The user name is not a mail address. Set `mailbox_address`. |
| `error: options file /data/options.json: mailbox_address must be an email address` | `mailbox_address` is not a mail address. |
| `error: options file /data/options.json: notify_entity must be empty or a notify entity with only lowercase letters, digits and _ after the dot` | `notify_entity` does not start with `notify.` or contains uppercase letters, spaces or other characters after it. |
| `error: options file /data/options.json: smtp_host needs the mailbox settings to send from` | `smtp_host` is set, but the mailbox options are empty. Sending uses the mailbox's login and address. |
| `error: options file /data/options.json: smtp_host must be a host name without spaces` | The SMTP server name contains a space or control character. |
| `error: options file /data/options.json: smtp_port must be a whole number from 1 to 65535` | The SMTP port is not a port number. |
| `error: options file /data/options.json: daily_send_limit must be a whole number from 1 to 450` | The daily limit is outside 1 to 450. |
| `error: database schema version … is newer than this app supports (…); update the app` | The database comes from a newer version of the app, for example after restoring a backup into an older version. Update the app. |
| `error: the panel cannot listen on 0.0.0.0:8099: …` | The panel cannot open port 8099 in the container, for example because AppArmor forbids it. See the AppArmor section in the installation guide. |
| `error: unexpected <class>; the app stops` | An error the code does not expect. Only the type is shown, because its text could contain a secret. Please report it with the line. |

### A step fails, the app keeps running

Sync:

| Line | Cause |
|---|---|
| `Sync failed: request to https://api.github.com/… failed: …` | GitHub not reachable: no internet, DNS or TLS problem. |
| `Sync failed: request to … failed: HTTP 403 (Retry-After: …)` or `HTTP 429` | GitHub is rate-limiting requests. The next cycle tries again. |
| `Sync failed: request to … failed: HTTP 404` | The repository, branch or file does not exist. Check `upstream_repo` and `upstream_ref`. |
| `Sync failed: GitHub did not return a commit SHA: …` | GitHub returned no commit for `upstream_ref`. |
| `Sync failed: response from … exceeds 10485760 bytes` | An upstream file is larger than 10 MB and is rejected. |
| `Sync failed: brokers.json is not valid JSON: …` (likewise other files and `laws.py …`) | Upstream has a broken or unexpected file. Nothing is applied. The stored list stays. |

Scan:

| Line | Cause |
|---|---|
| `Scan failed: could not connect to the mail server` | Server or port wrong, or no connection. |
| `Scan failed: TLS check of the mail server failed` | The server's certificate does not match the host name or is not trusted. |
| `Scan failed: login refused by the mail server` | User or app password wrong or revoked. The app tries again every cycle, at most once per hour. |
| `Scan failed: connection to the mail server was lost` | The connection dropped. What had been read until then is stored. |
| `Scan failed: the mail server sent an unexpected answer` | The server answered differently than expected, for example by refusing one of the searches for replies. While the scan fails, no follow-up is queued and no outcome ends on a timer. |

Both steps:

| Line | Cause |
|---|---|
| `Sync failed: unable to open database file` and `Scan failed: unable to open database file` (likewise other SQLite messages such as `database is locked`) | The database in `/data` is not usable. |
| `Sync failed: unexpected <class>` or `Scan failed: unexpected <class>` | An unexpected error in this step. Only its type is shown. The app keeps running. Please report it with the line. |

## By hand in the container

For manual queries, such as `evidence list`, the command line needs the path of the database. Otherwise it creates a new one:

```sh
python3 -m databroker_shield --db /data/databroker-shield.sqlite3 evidence list
```

`person add`, `region add`, `region remove` and `sync` bring the drafts up to date like the panel does. `person add` refuses a name that breaks the name rule with `error: a name may contain only letters, spaces, hyphens, apostrophes and periods`. The command line cannot confirm addresses or approve anything, and a person it creates belongs to no HA user and never gets a letter. It does not wake the running app, so the sensors follow after the next cycle.

## Where else the app password is visible

The app uses the password for two logins only: to the IMAP server for the scan and the connection test, and to the SMTP server for sending. It is only in the app options, never in the database, the log, a mail or a sensor. It is visible anyway:

- in the **Configuration** tab when it is opened in YAML mode, and through the Supervisor API, so for every HA administrator;
- in plain text in every backup that contains the app, if the backup is unencrypted.

Therefore: use a dedicated mailbox only for broker mail, an app password instead of the main password, create backups encrypted and keep the backup key in a password manager. If a backup leaves the house unencrypted, revoke the app password in the Google account and enter a new one.
