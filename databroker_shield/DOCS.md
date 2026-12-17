# Databroker Shield

Die App hält die Liste der Datenbroker aktuell und durchsucht ein Arbeitspostfach nur lesend nach Post von Brokern. Sie läuft ohne Oberfläche: Beim Start und danach alle `interval_hours` Stunden führt sie einen **Zyklus** aus und schreibt dazu einen kurzen **Statusblock** in den Log-Tab.

Ein Zyklus besteht aus zwei Schritten:

1. **Sync:** Die Brokerliste wird aus dem Upstream-Repository auf GitHub abgeglichen (`upstream_repo`, `upstream_ref`). Gleiche Dateien wie beim letzten Mal ändern nichts.
2. **Scan:** Ist ein Postfach eingerichtet, liest die App Absender und Datum aller Mails im Hauptordner und im Spam-Ordner und speichert Nachweise. Sie verschickt nichts und ändert im Postfach nichts.

Alles, was die App behält, liegt in `/data/databroker-shield.sqlite3`. Zwischen zwei Zyklen ist die Datenbank geschlossen.

## Optionen

| Option | Bedeutung |
|---|---|
| `interval_hours` | Stunden vom Ende eines Zyklus bis zum nächsten, 1 bis 168. Höchstens wöchentlich, weil Gmail Spam nach 30 Tagen löscht und der Scan ihn vorher sehen muss. Standard 24. |
| `upstream_repo` | GitHub-Repository der Brokerliste als `besitzer/name`. Standard `gary23w/f-ck_data_brokers`. |
| `upstream_ref` | Branch, Tag oder Commit des Repositorys. Standard `main`. |
| `mailbox_host` | IMAP-Server des Arbeitspostfachs, z. B. `imap.gmail.com`. |
| `mailbox_port` | IMAPS-Port, Standard 993. |
| `mailbox_user` | Benutzername für die Anmeldung, bei Gmail die Mailadresse. |
| `mailbox_password` | Das App-Passwort. Ein Gmail-App-Passwort **ohne die Leerzeichen** eingeben, die Google anzeigt. |
| `mailbox_address` | Adresse, unter der Nachweise gespeichert werden. Nur nötig, wenn `mailbox_user` keine Mailadresse ist. |

Bleiben `mailbox_host`, `mailbox_user`, `mailbox_password` und `mailbox_address` alle leer, läuft die App ohne Scan. Ist eines davon gesetzt, müssen Server, Benutzer und Passwort stimmen, sonst startet die App nicht.

Wer `upstream_repo` auf ein anderes Repository umstellt, bekommt dessen Liste: Broker, die dort fehlen, gelten als entfernt, bis wieder zurückgestellt wird. Die Nachweise bleiben erhalten.

## Der Statusblock

Ein erster Zyklus mit eingerichtetem Postfach sieht so aus:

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

Die Zeilen bedeuten:

- **`Cycle started …`** und **`Next cycle: …`:** Beginn dieses Zyklus und geplanter Beginn des nächsten, in UTC. Der nächste beginnt `interval_hours` nach dem Ende dieses Zyklus.
- **`Sync: applied from …`:** Upstream hatte neue Dateien; sie sind übernommen. Darunter eine Zeile pro Art von Eintrag mit der Zahl der Änderungen (`added`, `removed`, `readded`, `changed`), nie eine Zeile pro Eintrag.
- **`Sync: up to date with …`:** Dieselben Dateien wie beim letzten Abgleich; nichts geändert.
- **`Active: …`:** Aktive Broker, Plattformen und Aliase nach dem Abgleich.
- **`Upstream: … invalid entries kept as stored, … warnings`:** Wie viele Upstream-Einträge ungültig waren (sie bleiben im alten Stand) und wie viele Warnungen der Abgleich hatte. Nur wenn der Sync etwas übernommen hat, folgen die Warnungen selbst als `warning: …`, höchstens 20, dann `... and N more warnings`. Eine Warnung `warning: person 3 holds region 'xx', which upstream no longer lists` nennt Personen nur mit ihrer Nummer.
- **`Scan: done`:** Der Scan lief. Darunter pro Ordner `gelesen, mit Treffer, übersprungen` (`main` ist der Hauptordner, `junk` der Spam-Ordner) und eine Zeile pro neuem (`new`) oder zeitlich erweitertem (`widened`) Nachweis: Broker, Name, Stärke, Absender-Domain, Ordner, erster und letzter Eingang.
- **`Scan skipped: no mailbox is configured`:** Kein Postfach eingerichtet.
- **`Scan waiting: no broker list yet; it runs after the first sync`:** Es gab noch nie einen erfolgreichen Sync, also nichts zum Abgleichen. Der Scan läuft im nächsten Zyklus nach einem erfolgreichen Sync. Wer nicht warten will, startet die App neu.
- **`Sync failed: …`** / **`Scan failed: …`:** Der Schritt ist gescheitert; die Zeile nennt den Grund (siehe unten). Die App läuft weiter und versucht es im nächsten Zyklus wieder. Scheitert der Sync, scannt sie gegen die zuletzt gespeicherte Brokerliste.

Die Mailadresse, der Benutzer und das Passwort des Postfachs stehen nie im Log. Steuerzeichen aus Upstream- oder Servertexten werden maskiert ausgegeben, z. B. `\x1b`.

## Fehlermeldungen

### Die App startet nicht

Diese Fehler stoppen die App mit genau einer Zeile und einem Exit-Code ungleich 0; Home Assistant zeigt sie als gestoppt. Den Wert einer Option zeigt keine Meldung, nur ihren Namen und die Regel.

| Zeile | Ursache |
|---|---|
| `error: cannot read options file /data/options.json: …` | Die Optionsdatei fehlt oder ist nicht lesbar; die App neu installieren. |
| `error: options file /data/options.json: interval_hours must be a whole number from 1 to 168` | Intervall außerhalb 1 bis 168. |
| `error: options file /data/options.json: upstream_repo must have the form owner/name` | Repository nicht in der Form `besitzer/name`. |
| `error: options file /data/options.json: upstream_ref may contain only letters, digits, '.', '_', '-' and '/'` | Branch, Tag oder Commit mit unzulässigen Zeichen. |
| `error: options file /data/options.json: mailbox_user is required` (ebenso `mailbox_host`, `mailbox_password`) | Ein Postfach-Feld ist gesetzt, ein nötiges anderes fehlt. |
| `error: options file /data/options.json: mailbox_host must be a host name without spaces` | Der Servername enthält ein Leerzeichen oder Steuerzeichen. |
| `error: options file /data/options.json: mailbox_user may contain only printable ASCII characters without spaces` | Der Benutzername enthält Leerzeichen oder Umlaute. |
| `error: options file /data/options.json: mailbox_password may contain only printable ASCII characters without spaces; enter a Gmail app password without the spaces Google displays` | Das Passwort enthält Leerzeichen oder Umlaute; meist das Gmail-App-Passwort mit Leerzeichen kopiert. |
| `error: options file /data/options.json: mailbox_address is required when mailbox_user is no email address` | Benutzername ist keine Mailadresse; `mailbox_address` setzen. |
| `error: options file /data/options.json: mailbox_address must be an email address` | `mailbox_address` ist keine Mailadresse. |
| `error: database schema version … is newer than this app supports (…); update the app` | Die Datenbank stammt von einer neueren Version der App, etwa nach dem Zurückspielen eines Backups in eine ältere Version. Die App aktualisieren. |
| `error: unexpected <Klasse>; the app stops` | Ein Fehler, den der Code nicht erwartet. Gezeigt wird nur der Typ, weil sein Text ein Geheimnis enthalten könnte. Bitte mit der Zeile melden. |

### Ein Schritt scheitert, die App läuft weiter

Sync:

| Zeile | Ursache |
|---|---|
| `Sync failed: request to https://api.github.com/… failed: …` | GitHub nicht erreichbar: kein Internet, DNS- oder TLS-Problem. |
| `Sync failed: request to … failed: HTTP 403 (Retry-After: …)` oder `HTTP 429` | GitHub begrenzt die Anfragen; der nächste Zyklus versucht es wieder. |
| `Sync failed: request to … failed: HTTP 404` | Repository, Branch oder Datei gibt es nicht; `upstream_repo` und `upstream_ref` prüfen. |
| `Sync failed: GitHub did not return a commit SHA: …` | GitHub hat für `upstream_ref` keinen Commit geliefert. |
| `Sync failed: response from … exceeds 10485760 bytes` | Eine Upstream-Datei ist größer als 10 MB und wird abgelehnt. |
| `Sync failed: brokers.json is not valid JSON: …` (ebenso andere Dateien und `laws.py …`) | Upstream hat eine kaputte oder unerwartete Datei. Nichts wird übernommen; die gespeicherte Liste bleibt. |

Scan:

| Zeile | Ursache |
|---|---|
| `Scan failed: could not connect to the mail server` | Server oder Port falsch, oder keine Verbindung. |
| `Scan failed: TLS check of the mail server failed` | Das Zertifikat des Servers passt nicht zum Hostnamen oder ist nicht vertrauenswürdig. |
| `Scan failed: login refused by the mail server` | Benutzer oder App-Passwort falsch oder widerrufen. Die App versucht es jeden Zyklus erneut, höchstens einmal pro Stunde. |
| `Scan failed: connection to the mail server was lost` | Die Verbindung brach ab; was bis dahin gelesen war, ist gespeichert. |
| `Scan failed: the mail server sent an unexpected answer` | Der Server antwortete anders als erwartet. |

Beide Schritte:

| Zeile | Ursache |
|---|---|
| `Sync failed: unable to open database file` und `Scan failed: unable to open database file` (ebenso andere SQLite-Meldungen wie `database is locked`) | Die Datenbank in `/data` ist nicht nutzbar. |
| `Sync failed: unexpected <Klasse>` oder `Scan failed: unexpected <Klasse>` | Ein unerwarteter Fehler in diesem Schritt; nur sein Typ wird gezeigt. Die App läuft weiter. Bitte mit der Zeile melden. |

## Von Hand im Container

Für Abfragen von Hand, etwa `evidence list`, braucht die Kommandozeile den Pfad der Datenbank, sonst legt sie eine neue an:

```sh
python3 -m databroker_shield --db /data/databroker-shield.sqlite3 evidence list
```

## Wo das App-Passwort sonst sichtbar ist

Das Passwort steht nur in den App-Optionen, nie in der Datenbank oder im Log. Sichtbar ist es trotzdem:

- im Tab **Konfiguration**, wenn er im YAML-Modus geöffnet wird, und über die Supervisor-API, also für jeden HA-Administrator;
- in jedem Backup, das die App enthält, im Klartext, wenn das Backup unverschlüsselt ist.

Deshalb: ein eigenes Postfach nur für Broker-Post verwenden, ein App-Passwort statt des Hauptpassworts, Backups verschlüsselt anlegen und den Backup-Schlüssel im Passwortmanager ablegen. Verlässt ein Backup das Haus unverschlüsselt, das App-Passwort im Google-Konto widerrufen und ein neues eintragen.
