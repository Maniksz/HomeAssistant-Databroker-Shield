# Databroker Shield

The app keeps the list of data brokers up to date and searches a work mailbox, read-only, for mail from brokers. At start and then every `interval_hours` hours it runs a **cycle** and writes a short **status block** to the Log tab. It also has its own **sidebar panel** where every HA user manages their people and creates request drafts. It shows its results as **sensors** in Home Assistant and on its own **dashboard card**, and reports new findings as a **notification**, for example to a phone (see below).

A cycle has two steps:

1. **Sync:** The broker list is synced from the upstream repository on GitHub (`upstream_repo`, `upstream_ref`). Files that are the same as last time change nothing.
2. **Scan:** If a mailbox is set up, the app reads the sender and date of all mails in the main folder and the spam folder and stores evidence. It sends nothing and changes nothing in the mailbox.

Everything the app keeps is in `/data/databroker-shield.sqlite3`. Between two cycles the database is closed. The panel opens it only for the duration of one request.

## Options

| Option | Meaning |
|---|---|
| `interval_hours` | Hours from the end of one cycle to the next, 1 to 168. At most weekly, because Gmail deletes spam after 30 days and the scan has to see it before then. Default 24. |
| `upstream_repo` | GitHub repository of the broker list as `owner/name`. Default `gary23w/f-ck_data_brokers`. |
| `upstream_ref` | Branch, tag or commit of the repository. Default `main`. |
| `mailbox_host` | IMAP server of the work mailbox, for example `imap.gmail.com`. |
| `mailbox_port` | IMAPS port, default 993. |
| `mailbox_user` | User name for the login. For Gmail, the mail address. |
| `mailbox_password` | The app password. Enter a Gmail app password **without the spaces** that Google shows. |
| `mailbox_address` | Address under which evidence is stored. Needed only if `mailbox_user` is not a mail address. |
| `notify_entity` | Notify entity to which the app reports new findings, for example `notify.mobile_app_` followed by the name of the phone. Leave empty to run without notifications. See "Notifications" below. |
| `dashboard_card` | Adds the Databroker Shield card to Home Assistant's dashboard resources at every start, so it can be picked under **Add card**. When turned off, the app removes the card at its next start. Default on. See "Dashboard card" below. |

If `mailbox_host`, `mailbox_user`, `mailbox_password` and `mailbox_address` are all empty, the app runs without a scan. If any of them is set, server, user and password must be correct, or the app does not start.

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
- **`Scan: done`:** The scan ran. Below it, per folder, `read, matched, skipped` (`main` is the main folder, `junk` the spam folder) and one line per new (`new`) or time-widened (`widened`) piece of evidence: broker, name, strength, sender domain, folder, first and last arrival.
- **`Scan skipped: no mailbox is configured`:** No mailbox is set up.
- **`Scan waiting: no broker list yet; it runs after the first sync`:** There has never been a successful sync, so there is nothing to match against. The scan runs in the first cycle after a successful sync. To avoid waiting, restart the app.
- **`Sync failed: …`** / **`Scan failed: …`:** The step failed. The line gives the reason (see below). The app keeps running and tries again in the next cycle. If the sync fails, it scans against the last stored broker list.

The mail address, user and password of the mailbox never appear in the log. Control characters from upstream or server texts are escaped, for example `\x1b`.

## The sidebar panel

Through Ingress the app shows its own panel in the Home Assistant sidebar, as soon as the **Show in sidebar** switch on the **Info** tab is on. Every HA user sees it, including users who are not administrators. The panel is in German, needs no JavaScript and no content from the internet, and follows the light or dark setting of the device, not the Home Assistant theme.

### What every user sees

- **Personen** (people): the people this HA user created, each as a row with the number of their regions or the note `Region fehlt` (region missing), and below them **Person hinzufügen** (add person) with a name and a first mail address. The form is collapsed as long as there are people already. If no work mailbox is set up, a notice with the link **Postfach einrichten** (set up mailbox) appears above the list. Nobody sees other users' people on the panel, not even an administrator. A person created through the command line belongs to no HA user and appears on the panel for nobody. The name and numbers of every person, however, are shown by the sensors to all HA users (see "Sensors in Home Assistant" below).
- **One person:** at the top the name and the button **Person löschen** (delete person); below it the card **Stand** (status) with the number of regions, applicable brokers and drafts, and the buttons for the request drafts (see below). Next to it, or below it on narrow screens: **Kontaktdaten** (contact details) with all mail addresses, phone numbers and postal addresses, each `aktuell` (current) or `veraltet` (outdated), with buttons to switch and delete and one collapsed form each to add; and **Regionen** (regions) with the selection, which stays open as long as the person has no region. **Person löschen** opens a dialog. Deleting requires the checkbox "Ja, diese Person endgültig löschen" (yes, delete this person permanently) and also deletes the person's drafts. Earlier backups still contain the data.
- **Postfach** (mailbox): the page **Arbeits-Postfach** (work mailbox): whether a work mailbox is set up (`eingerichtet`, set up, or `nicht eingerichtet`, not set up), the four steps to set one up when there is none, and the connection test (see below).

Notes on the panel:

- **`unbestätigt – noch nicht geschützt`** (unconfirmed, not protected yet) is shown on every mail address. Confirmation by code comes only with the sending of mail in a later version. Until then no address is confirmed, and a person has only unconfirmed mail addresses.
- A person always keeps at least one current mail address. If you set the last one to `veraltet` or delete it, you get this notice instead: "Eine Person behält mindestens eine aktuelle Mail-Adresse. Füge erst eine weitere hinzu oder lösche die ganze Person." (A person keeps at least one current mail address. Add another first or delete the whole person.)
- **Region hinzufügen** (add region) offers only the regions the app drafts requests for: first **EU, Norwegen, Island und Liechtenstein** (EU, Norway, Iceland and Liechtenstein; all EU countries, for example Germany or Austria), then the US states with their own law and **Anderer Bundesstaat (USA)** (other US state). A region the person already has is missing from the choice. Each click on **Hinzufügen** (add) adds one region.
- **Weitere Länder (noch keine Anträge)** (further countries, no requests yet) lists all other countries of the broker list, folded. They cannot be chosen on the panel because the app drafts no requests for them yet; the command line (`region add`) can still set them.
- Regions have German names on the panel, for example `Brasilien` (Brazil) or `Kalifornien (USA)` (California). If a sync adds a new country, it shows the English name from the broker list until an app update.
- **`noch keine Anträge (Erstausbau EU/USA)`** (no requests yet, first rollout EU/US) is shown in the list of regions on every place except the EU and the US states, for example on a region set through the command line.
- **`nicht mehr gelistet`** (no longer listed) is shown on a region that upstream no longer carries. It stays with the person until it is removed.
- Before the first successful sync, the selection is replaced by: "Regionen stehen nach der ersten erfolgreichen Synchronisierung der Broker-Liste zur Wahl." (Regions can be chosen after the first successful sync of the broker list.)

### Request drafts

On a person's page, the card **Stand** shows the number of drafts (`<Zahl> Entwürfe`, <number> drafts), next to it the number of brokers that apply to the person's regions (`<Zahl> zutreffende Broker`, <number> applicable brokers, the same number as the person's sensor), and the note `Entwürfe werden noch nicht gesendet.` (Drafts are not sent yet.)

- **Entwürfe anlegen** (create drafts) creates with one press a draft for every broker on the broker list that applies to a region of the person in the first rollout (EU and USA), one per broker and law. That can be hundreds: for a person in `eu` it was 807 in testing. Platforms and company data get no draft. Afterwards the top shows `Entwürfe angelegt; nichts wurde gesendet.` (Drafts created; nothing was sent.)
- A second press creates only what is still missing. If nothing is missing, it shows `War schon vorhanden; nichts geändert.` (Already there; nothing changed.) There are no duplicate drafts.
- **Alle Entwürfe verwerfen** (discard all drafts) deletes all drafts of the person, after which it shows `Alle Entwürfe verworfen.` (All drafts discarded.) The button appears only if there are drafts.
- A draft is only a placeholder: broker, law and regions, without letter text. In this version the app sends no draft and no other mail. Sending with approval comes in a later version. A person with only unconfirmed mail addresses also gets drafts. What may be sent is decided only by the sending.

If a press cannot create anything, the button is missing and the reason is shown in its place:

| Note | Cause |
|---|---|
| `Wähle zuerst eine Region; dann lassen sich Entwürfe anlegen.` (Choose a region first; then drafts can be created.) | The person has no region. |
| `noch keine Anträge (Erstausbau EU/USA)` | No region of the person is in the EU or the USA. |
| `Regionen stehen nach der ersten erfolgreichen Synchronisierung der Broker-Liste zur Wahl.` | There has been no successful sync yet, so no broker list yet. |

### Opening the panel from the dashboard

There is no button for drafts directly in the dashboard, because only the panel knows which HA user is pressing and changes only that user's own people. The app's own dashboard card has the button **Panel öffnen** (open panel), which opens the panel. See "Dashboard card" below.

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

Server, user and app password are entered only in the **Configuration** tab of the app, which only HA administrators can open. The panel never receives the password and therefore cannot reveal it. It shows only whether a mailbox is set up: `nicht eingerichtet` (not set up) with the steps to set one up, or `eingerichtet` (set up) with server and port. It never shows the user or the mail address, and neither does any sensor or notification. They belong to the login to the mailbox and therefore stay in the **Configuration** tab, which only administrators open. The work mailbox is a shared mailbox for everyone. Requests are meant to go out from it later, so that nobody has to send from their own address. It belongs to no person.

Status and test use the settings from the last start of the app. After saving new options, restart the app.

### Connection test

**Verbindung testen** (test connection) on the mailbox page connects to the mail server over TLS, logs in, lists the folders and logs out. The test reads and sends no mail. Every user of the panel can start it and sees the result of the last test with its time in UTC (`Letzter Test: …`, last test), before the first test `Letzter Test: noch kein Test` (last test: no test yet). Reloading does not repeat the test. Without a mailbox set up, the button is missing, and so it is after `Anmeldung vom Mailserver abgelehnt.` until a restart.

| Result | Cause |
|---|---|
| `Verbindung erfolgreich. Gefundene Ordner: Hauptordner, Spam-Ordner.` (Connection successful. Folders found: main folder, spam folder.) | All fine. The scan reads both folders. |
| `Verbindung erfolgreich. Gefundene Ordner: Hauptordner.` | The mailbox has no folder with the attribute `\Junk`. The scan reads only the main folder. |
| `Verbindung erfolgreich. Gefundene Ordner: Spam-Ordner.` | Neither a folder with `\All` nor `INBOX`, only one with `\Junk`. The scan reads only the spam folder. |
| `Verbindung erfolgreich. Gefundene Ordner: keine.` (none) | Neither a folder with `\All` nor `INBOX` nor one with `\Junk`. The scan finds nothing to read. |
| `Keine Verbindung zum Mailserver möglich.` (No connection to the mail server possible.) | Server or port wrong, or no connection. |
| `TLS-Prüfung des Mailservers fehlgeschlagen.` (TLS check of the mail server failed.) | The server's certificate does not match the host name or is not trusted. |
| `Anmeldung vom Mailserver abgelehnt.` (Login refused by the mail server.) | User or app password wrong or revoked. Until the next start of the app, no further test runs, so that the mail server does not lock the account. The page says so under the result. The scan in the cycle is not affected and keeps trying (see `Scan failed: login refused by the mail server`). |
| `Verbindung zum Mailserver abgebrochen.` (Connection to the mail server lost.) | The connection dropped during the test. |
| `Unerwartete Antwort vom Mailserver.` (Unexpected answer from the mail server.) | The server answered differently than expected. |
| `Unerwarteter Fehler: <Klasse>.` (Unexpected error: <class>.) | An error the code does not expect. Only the type is shown, because its text could contain a secret. Please report it with the line. |

If the test does not run, one of these notes is shown at the top of the page, and the last result stays in place:

| Note | Cause |
|---|---|
| `Gerade läuft schon ein Test. Bitte lade die Seite gleich neu.` (A test is already running. Please reload the page shortly.) | Another user is testing right now. Only one test runs at a time. |
| `Der letzte Test ist weniger als 60 Sekunden her. Bitte warte kurz und teste erneut.` (The last test was less than 60 seconds ago. Please wait a moment and test again.) | There are at least 60 seconds between the starts of two tests. Below it is `Nächster Test frühestens um …` (next test at the earliest at …) with the time in UTC. |
| `Kein weiterer Test bis zum Neustart der App.` (No further test until the app is restarted.) | The last test ended with `Anmeldung vom Mailserver abgelehnt.` Check the app password in the **Configuration** tab and restart the app. |

### In the log

The panel writes no line per request to the log. The only line from it is:

- **`ui: unexpected <Klasse>`:** A request to the panel failed with an error the code does not expect, or a connection dropped while answering. Only the type is shown, because its text could contain personal data or a secret. The panel shows `Unerwarteter Fehler`. App and panel keep running. Please report it with the line.

### People of a deleted HA user

If an HA user is deleted, their people stay in the database with all their data, but appear on the panel for nobody. Their sensors stay visible to all HA users until the person is deleted. Even a newly created user with the same name does not see them, because the new user gets a new ID. Only an administrator can remove them, through the command line in the container (see also "By hand in the container" further below):

```sh
python3 -m databroker_shield --db /data/databroker-shield.sqlite3 person list
python3 -m databroker_shield --db /data/databroker-shield.sqlite3 person delete 3
```

`person list` shows `HA user <ID>` or `no HA user` under each person. Delete every person whose ID no longer belongs to an existing HA user with `person delete` and their number. Their sensor disappears after the next cycle or at the next start of the app, because the command line does not wake the running app. Earlier backups still contain them.

### How far "visible only to the own HA user" goes

Inside the panel, every HA user sees and changes only their own people. A person of someone else behaves like one that does not exist. Beyond that, this gives no protection:

- **Sensors** are visible to every HA user. Every person has a sensor with their name and their numbers, including other users' people and people without an HA user. This is intended: in the household, everyone should see the status of every person. No sensor shows mail addresses, region names, broker names or HA users. The app's dashboard card shows the same as the sensors and nothing more.

- **HA administrators** reach all people through a terminal with the command line and through backups.
- **Backups** contain the database with all people of all users.
- **Any script on the origin of Home Assistant**, such as another Ingress app or a custom card on the dashboard, can call the panel in the name of the currently logged-in user and read and change that user's people.

## Sensors in Home Assistant

The app creates two kinds of sensors in Home Assistant and keeps them up to date. Every HA user sees all of them.

### One sensor per person

- **Entity:** `sensor.databroker_shield_person_<key>`. The key is a random sequence of 12 characters per person. It stays the same when the person is renamed, and no later person gets the key of a deleted one.
- **Name:** `<Name>: zutreffende Broker` (applicable brokers), for example "Erika Muster: zutreffende Broker". Control characters are dropped, and the name is cut off after 120 characters.
- **State:** the number of brokers on the broker list that apply to the person's regions in the first rollout (EU and USA), unit `Broker` (brokers). Without such a region, or before the first sync, it is 0. The number says which brokers come into question, **not** that they hold the person's data. There is no per-person evidence in this version. A later version adds the status of the requests (written to, answered, deleted).
- **Attribute `regions`:** the number of the person's legal regions, including regions without requests yet and regions upstream no longer lists. It never names a region.
- **Attribute `drafts`:** the number of request drafts of the person. Because there is one draft per broker and law, it can be larger than the state, for example for a person in the EU and in a US state.

### The work mailbox sensor

- **Entity:** `sensor.databroker_shield_work_mailbox`, name `Arbeits-Postfach: Broker mit Nachweis` (work mailbox: brokers with evidence).
- **State:** the number of brokers with evidence for the address of the work mailbox, unit `Broker` (brokers), including brokers that upstream no longer carries. `unknown` as long as no mailbox is set up or no scan has finished since the app started. After a restart of the app it is therefore `unknown` until the first scan of this run is finished. If a later scan fails, the number stays. The sensor has long-term statistics (`state_class: measurement`), the person sensors do not, so that no statistics are left over from a deleted person.
- **Attributes** after the first cycle since the app started, missing before that:
  - `last_cycle`: start of the last cycle in UTC;
  - `sync`: `ok` or `failed`;
  - `scan`: `done` (scan ran), `skipped` (no mailbox set up), `waiting` (no broker list yet) or `failed`.

  The reason for a failure is shown by the status block in the log, never by the sensor.

### When the sensors change

- A change on the panel, such as a new region or new drafts, shows in the sensor after a few seconds. The result of a cycle shows right after the cycle.
- If a person is deleted on the panel, their sensor disappears after a few seconds. After `person delete` on the command line it disappears after the next cycle, and after a deletion while the app is stopped, at the next start.
- If Home Assistant rejects the deletion (`rejected HTTP <status>`, for example 405 when the Supervisor does not pass the deletion on), the app instead sets the sensor to `unavailable` and its name to "Databroker Shield: entfernte Person" (removed person). The sensor of a deleted person then shows "Nicht verfügbar" (unavailable) until the next HA restart, but their name is no longer in it. After the restart it is gone.
- If Home Assistant does not accept a single sensor or a sensor cannot be deleted, the other sensors and the notifications keep working. The app tries again every 30 seconds and writes a line to the log for it (see below).
- If a person is renamed, their sensor gets the new name immediately. Home Assistant still keeps the history under the old name, visible to all HA users, until it is deleted after the recorder's retention time. This also applies to the history of a deleted person. An administrator can remove it earlier with the action `recorder.purge_entities` and the sensor's entity.
- After a restart of Home Assistant the sensors are gone at first and are back at the latest one minute after Home Assistant answers again. The app checks this every 30 seconds.
- The sensors are plain states without a unique ID. Name, icon and area therefore cannot be edited in Home Assistant.

### Sensors on the dashboard

Standard cards show only the state. A tile card also shows the drafts with `state_content`. Create one card per person with this YAML and replace the entity. In the card editor, the search finds the sensor by the person's name:

```yaml
type: tile
entity: sensor.databroker_shield_person_0123456789ab
state_content:
  - state
  - drafts
```

For the work mailbox:

```yaml
type: tile
entity: sensor.databroker_shield_work_mailbox
state_content:
  - state
  - scan
  - last_cycle
```

One card with every person, the work mailbox and a button that opens the app's panel is the app's own dashboard card, described next.

## Dashboard card

The app brings its own card for dashboards. It shows every person's numbers and the work mailbox at a glance, in the look of the panel and in the dashboard's theme. You need no YAML and nothing else to install.

### Adding the card

1. Install or update the app and start it. The log shows `card: dashboard card installed; reload the browser to find it under "Add card"`.
2. Reload the browser page, so the browser loads the current card. Do this again after every update of the app.
3. Open a dashboard, choose **Edit dashboard** and **Add card**, and search for **Databroker Shield**. The list shows the card with a preview. Add it.

### What the card shows

The card is in German, like the panel. It reads only the app's sensors (see "Sensors in Home Assistant"), sends no request of its own and shows names only as text.

- **Head:** the app's shield and the title, by default `Databroker Shield`.
- **One block per person,** sorted by name: the person's name and three numbers labelled as on the panel's **Stand** card: **Regionen** (regions), **zutreffende Broker** (applicable brokers) and **Entwürfe** (drafts). A person added or deleted on the panel appears or disappears by itself; the card needs no editing. The sensor of a removed person ("Databroker Shield: entfernte Person") gets no block.
- **Arbeits-Postfach** (work mailbox): the number of brokers with evidence (`Broker mit Nachweis`), a badge for the last cycle and the line `Letzter Zyklus` (last cycle) with its date and time. While the sensor is `unknown` (no mailbox set up, or no scan finished since the app started), the number shows as `–`.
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

With the option `notify_entity`, the app reports when a cycle finds evidence for a broker that has never been reported for the work mailbox or for a person.

**Finding the notify entity:** The Companion app creates a notify entity for every phone. Under **Developer tools > States**, filter for `notify.` and copy the phone's entity, for example `notify.mobile_app_` followed by the name of the phone. It must be listed there as a state. An action of the same name is not enough. Enter the option in the **Configuration** tab, save it and restart the app. Only `notify.` followed by lowercase letters, digits and `_` is allowed.

**What is reported:** at most one notification per cycle, with the title `Databroker Shield` and one line for the work mailbox and one per person with the number of new brokers, for example:

```text
Arbeits-Postfach: 2 neue Broker
```

(Work mailbox: 2 new brokers.) A person would appear with their name, for example "Erika Muster: 1 neuer Broker" (1 new broker). Broker names, mail addresses and regions never appear in a notification. In this version every notification concerns the work mailbox and is for information only. There is nothing to do. Lines for people come only once there is evidence per person. This version collects evidence only for the work mailbox.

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
| `Scan failed: the mail server sent an unexpected answer` | The server answered differently than expected. |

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

## Where else the app password is visible

The password is only in the app options, never in the database or the log. It is visible anyway:

- in the **Configuration** tab when it is opened in YAML mode, and through the Supervisor API, so for every HA administrator;
- in plain text in every backup that contains the app, if the backup is unencrypted.

Therefore: use a dedicated mailbox only for broker mail, an app password instead of the main password, create backups encrypted and keep the backup key in a password manager. If a backup leaves the house unencrypted, revoke the app password in the Google account and enter a new one.
