# Databroker Shield

Die App hält die Liste der Datenbroker aktuell und durchsucht ein Arbeitspostfach nur lesend nach Post von Brokern. Beim Start und danach alle `interval_hours` Stunden führt sie einen **Zyklus** aus und schreibt dazu einen kurzen **Statusblock** in den Log-Tab. Daneben hat sie eine eigene **Seite in der Seitenleiste**, auf der jeder HA-Nutzer seine Personen pflegt (siehe unten).

Ein Zyklus besteht aus zwei Schritten:

1. **Sync:** Die Brokerliste wird aus dem Upstream-Repository auf GitHub abgeglichen (`upstream_repo`, `upstream_ref`). Gleiche Dateien wie beim letzten Mal ändern nichts.
2. **Scan:** Ist ein Postfach eingerichtet, liest die App Absender und Datum aller Mails im Hauptordner und im Spam-Ordner und speichert Nachweise. Sie verschickt nichts und ändert im Postfach nichts.

Alles, was die App behält, liegt in `/data/databroker-shield.sqlite3`. Zwischen zwei Zyklen ist die Datenbank geschlossen; die Seite öffnet sie nur für die Dauer einer Anfrage.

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

## Die Seite in der Seitenleiste

Über Ingress zeigt die App eine eigene Seite in der Seitenleiste von Home Assistant, sobald im Tab **Info** der Schalter **In Seitenleiste anzeigen** an ist. Jeder HA-Nutzer sieht sie, auch wer kein Administrator ist. Die Seite ist deutsch, kommt ohne JavaScript und ohne Inhalte aus dem Internet aus und folgt der hellen oder dunklen Einstellung des Geräts, nicht dem Design von Home Assistant.

### Was jeder Nutzer sieht

- **Personen:** die Personen, die dieser HA-Nutzer angelegt hat, und das Formular **Person hinzufügen** mit Name und einer ersten Mail-Adresse. Personen anderer Nutzer sieht niemand, auch ein Administrator nicht. Eine Person, die über die Kommandozeile angelegt wurde, gehört keinem HA-Nutzer und erscheint bei niemandem.
- **Eine Person:** ihre Mail-Adressen, Telefonnummern und Postanschriften, jede `aktuell` oder `früher`, mit Knöpfen zum Umstellen und Löschen und je einem Formular zum Hinzufügen; darunter ihre Regionen mit einer Auswahl und am Ende **Person löschen**. Löschen verlangt das Häkchen „Ja, diese Person endgültig löschen“. Frühere Backups enthalten die Daten weiterhin.
- **Postfach:** ob ein Arbeitspostfach eingerichtet ist, und der Verbindungstest (siehe unten).

Hinweise auf der Seite:

- **`unbestätigt – noch nicht geschützt`** steht an jeder Mail-Adresse. Die Bestätigung per Code kommt erst mit dem Versand von Mails in einer späteren Version. Bis dahin ist keine Adresse bestätigt, und eine Person hat nur unbestätigte Mail-Adressen.
- Eine Person behält immer mindestens eine aktuelle Mail-Adresse. Wer die letzte auf `früher` stellt oder löscht, bekommt stattdessen den Hinweis „Eine Person behält mindestens eine aktuelle Mail-Adresse. Füge erst eine weitere hinzu oder lösche die ganze Person.“
- **`noch keine Anträge (Erstausbau EU/USA)`** steht in der Auswahl und in der Liste der Regionen an jedem Ort außer `eu`, den US-Bundesstaaten und `us_other`. Solche Regionen lassen sich wählen; Anträge gibt es zuerst nur für EU und USA.
- **`nicht mehr gelistet`** steht an einer Region, die Upstream nicht mehr führt. Sie bleibt bei der Person, bis sie entfernt wird.
- Vor dem ersten erfolgreichen Sync steht statt der Auswahl: „Regionen stehen nach der ersten erfolgreichen Synchronisierung der Broker-Liste zur Wahl.“

Seiten, die keine Daten zeigen:

| Überschrift | Ursache |
|---|---|
| `Kein Home-Assistant-Nutzer` | Die Anfrage kam nicht über die Seitenleiste, also ohne HA-Nutzer. |
| `Formular abgelaufen` | Das Formular ist ungültig oder stammt von vor einem Neustart der App. Seite neu laden und das Formular erneut ausfüllen; die Eingaben gehen dabei verloren. |
| `Nicht gefunden` | Die Person oder der Eintrag existiert nicht oder gehört einem anderen HA-Nutzer; beides sieht gleich aus. |
| `Gerade beschäftigt, bitte erneut senden` | Ein Zyklus schreibt gerade in die Datenbank. Seite neu laden oder erneut senden. |
| `Ungültige Anfrage` | Die Anfrage war für die App nicht lesbar, etwa zu groß. |
| `Unerwarteter Fehler` | Siehe `ui: unexpected <Klasse>` unten. |

### Warum das Postfach im Tab Konfiguration steht

Server, Benutzer und App-Passwort werden nur im Tab **Konfiguration** der App eingetragen, den nur HA-Administratoren öffnen können. Die Seite bekommt das Passwort nie und kann es deshalb auch nicht verraten. Sie zeigt nur, ob ein Postfach eingerichtet ist: `Postfach: nicht eingerichtet` oder Server und Port. Benutzer und Mailadresse zeigt sie nie, weil die Adresse des Arbeitspostfachs ein Köder ist, den nur Broker kennen sollen.

Status und Test nutzen die Einstellungen vom letzten Start der App. Nach dem Speichern neuer Optionen die App neu starten.

### Verbindungstest

**Verbindung testen** auf der Postfach-Seite verbindet sich per TLS mit dem Mailserver, meldet sich an, listet die Ordner und meldet sich ab. Der Test liest und sendet keine Mail. Jeder Nutzer der Seite kann ihn starten und sieht das Ergebnis des letzten Tests mit seiner Zeit in UTC (`Letzter Test: …`), vor dem ersten Test `Letzter Test: noch kein Test`. Neu laden wiederholt den Test nicht. Ohne eingerichtetes Postfach fehlt der Knopf, ebenso nach `Anmeldung vom Mailserver abgelehnt.` bis zum Neustart.

| Ergebnis | Ursache |
|---|---|
| `Verbindung erfolgreich. Gefundene Ordner: Hauptordner, Spam-Ordner.` | Alles in Ordnung; der Scan liest beide Ordner. |
| `Verbindung erfolgreich. Gefundene Ordner: Hauptordner.` | Das Postfach hat keinen Ordner mit dem Merkmal `\Junk`; der Scan liest nur den Hauptordner. |
| `Verbindung erfolgreich. Gefundene Ordner: Spam-Ordner.` | Weder ein Ordner mit `\All` noch `INBOX`, nur einer mit `\Junk`; der Scan liest nur den Spam-Ordner. |
| `Verbindung erfolgreich. Gefundene Ordner: keine.` | Weder ein Ordner mit `\All` noch `INBOX` noch einer mit `\Junk`; der Scan findet nichts zu lesen. |
| `Keine Verbindung zum Mailserver möglich.` | Server oder Port falsch, oder keine Verbindung. |
| `TLS-Prüfung des Mailservers fehlgeschlagen.` | Das Zertifikat des Servers passt nicht zum Hostnamen oder ist nicht vertrauenswürdig. |
| `Anmeldung vom Mailserver abgelehnt.` | Benutzer oder App-Passwort falsch oder widerrufen. Bis zum nächsten Start der App läuft dann kein Test mehr, damit der Mailserver das Konto nicht sperrt; die Seite sagt das unter dem Ergebnis. Der Scan im Zyklus ist davon nicht betroffen und versucht es weiter (siehe `Scan failed: login refused by the mail server`). |
| `Verbindung zum Mailserver abgebrochen.` | Die Verbindung brach während des Tests ab. |
| `Unerwartete Antwort vom Mailserver.` | Der Server antwortete anders als erwartet. |
| `Unerwarteter Fehler: <Klasse>.` | Ein Fehler, den der Code nicht erwartet. Gezeigt wird nur der Typ, weil sein Text ein Geheimnis enthalten könnte. Bitte mit der Zeile melden. |

Läuft der Test nicht, steht oben auf der Seite einer dieser Hinweise, und das letzte Ergebnis bleibt stehen:

| Hinweis | Ursache |
|---|---|
| `Gerade läuft schon ein Test. Bitte lade die Seite gleich neu.` | Ein anderer Nutzer testet gerade; es läuft immer nur ein Test. |
| `Der letzte Test ist weniger als 60 Sekunden her. Bitte warte kurz und teste erneut.` | Zwischen dem Beginn zweier Tests liegen mindestens 60 Sekunden. Darunter steht `Nächster Test frühestens um …` mit der Zeit in UTC. |
| `Kein weiterer Test bis zum Neustart der App.` | Der letzte Test endete mit `Anmeldung vom Mailserver abgelehnt.` App-Passwort im Tab **Konfiguration** prüfen und die App neu starten. |

### Im Log

Die Seite schreibt keine Zeile pro Anfrage ins Log. Die einzige Zeile von ihr ist:

- **`ui: unexpected <Klasse>`:** Eine Anfrage an die Seite scheiterte an einem Fehler, den der Code nicht erwartet, oder eine Verbindung brach beim Antworten ab. Gezeigt wird nur der Typ, weil sein Text Personendaten oder ein Geheimnis enthalten könnte; die Seite zeigt `Unerwarteter Fehler`. App und Seite laufen weiter. Bitte mit der Zeile melden.

### Personen eines gelöschten HA-Nutzers

Wird ein HA-Nutzer gelöscht, bleiben seine Personen mit allen Angaben in der Datenbank, erscheinen aber bei niemandem mehr auf der Seite. Auch ein neu angelegter Nutzer mit demselben Namen sieht sie nicht, weil er eine neue ID bekommt. Entfernen kann sie nur ein Administrator über die Kommandozeile im Container (siehe auch „Von Hand im Container“ weiter unten):

```sh
python3 -m databroker_shield --db /data/databroker-shield.sqlite3 person list
python3 -m databroker_shield --db /data/databroker-shield.sqlite3 person delete 3
```

`person list` zeigt unter jeder Person `HA user <ID>` oder `no HA user`. Jede Person, deren ID zu keinem bestehenden HA-Nutzer mehr gehört, mit `person delete` und ihrer Nummer löschen. Frühere Backups enthalten sie weiterhin.

### Wie weit „nur für den eigenen HA-Nutzer sichtbar“ reicht

Innerhalb der Seite sieht und ändert jeder HA-Nutzer nur seine eigenen Personen; eine fremde Person verhält sich wie eine, die es nicht gibt. Darüber hinaus schützt das nicht:

- **HA-Administratoren** kommen über ein Terminal mit der Kommandozeile und über Backups an alle Personen.
- **Backups** enthalten die Datenbank mit allen Personen aller Nutzer.
- **Jedes Skript auf dem Origin von Home Assistant**, etwa eine andere Ingress-App oder eine eigene Karte (Custom Card) im Dashboard, kann die Seite im Namen des gerade angemeldeten Nutzers aufrufen und dessen Personen lesen und ändern.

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
| `error: the panel cannot listen on 0.0.0.0:8099: …` | Die Seite kann Port 8099 im Container nicht öffnen, etwa weil AppArmor es verbietet. Siehe den Abschnitt zu AppArmor in der Installationsanleitung. |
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
