# Databroker Shield

Die App hält die Liste der Datenbroker aktuell und durchsucht ein Arbeitspostfach nur lesend nach Post von Brokern. Beim Start und danach alle `interval_hours` Stunden führt sie einen **Zyklus** aus und schreibt dazu einen kurzen **Statusblock** in den Log-Tab. Daneben hat sie eine eigene **Seite in der Seitenleiste**, auf der jeder HA-Nutzer seine Personen pflegt und Antrags-Entwürfe anlegt, zeigt ihre Ergebnisse als **Sensoren** in Home Assistant und meldet neue Funde als **Benachrichtigung**, etwa aufs Telefon (siehe unten).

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
| `notify_entity` | Notify-Entität, an die die App neue Funde meldet, z. B. `notify.mobile_app_` und der Name des Telefons. Leer lassen, um ohne Benachrichtigung zu laufen. Siehe „Benachrichtigungen“ unten. |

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

- **Personen:** die Personen, die dieser HA-Nutzer angelegt hat, und das Formular **Person hinzufügen** mit Name und einer ersten Mail-Adresse. Auf der Seite sieht niemand die Personen anderer Nutzer, auch ein Administrator nicht. Eine Person, die über die Kommandozeile angelegt wurde, gehört keinem HA-Nutzer und erscheint auf der Seite bei niemandem. Name und Zahlen jeder Person zeigen dagegen die Sensoren allen HA-Nutzern (siehe „Sensoren in Home Assistant“ unten).
- **Eine Person:** ihre Mail-Adressen, Telefonnummern und Postanschriften, jede `aktuell` oder `früher`, mit Knöpfen zum Umstellen und Löschen und je einem Formular zum Hinzufügen; darunter ihre Regionen mit einer Auswahl, die **Antrags-Entwürfe** (siehe unten) und am Ende **Person löschen**. Löschen verlangt das Häkchen „Ja, diese Person endgültig löschen“ und löscht auch die Entwürfe der Person. Frühere Backups enthalten die Daten weiterhin.
- **Postfach:** ob ein Arbeitspostfach eingerichtet ist, und der Verbindungstest (siehe unten).

Hinweise auf der Seite:

- **`unbestätigt – noch nicht geschützt`** steht an jeder Mail-Adresse. Die Bestätigung per Code kommt erst mit dem Versand von Mails in einer späteren Version. Bis dahin ist keine Adresse bestätigt, und eine Person hat nur unbestätigte Mail-Adressen.
- Eine Person behält immer mindestens eine aktuelle Mail-Adresse. Wer die letzte auf `früher` stellt oder löscht, bekommt stattdessen den Hinweis „Eine Person behält mindestens eine aktuelle Mail-Adresse. Füge erst eine weitere hinzu oder lösche die ganze Person.“
- **`noch keine Anträge (Erstausbau EU/USA)`** steht in der Auswahl und in der Liste der Regionen an jedem Ort außer `eu`, den US-Bundesstaaten und `us_other`. Solche Regionen lassen sich wählen; Anträge gibt es zuerst nur für EU und USA.
- **`nicht mehr gelistet`** steht an einer Region, die Upstream nicht mehr führt. Sie bleibt bei der Person, bis sie entfernt wird.
- Vor dem ersten erfolgreichen Sync steht statt der Auswahl: „Regionen stehen nach der ersten erfolgreichen Synchronisierung der Broker-Liste zur Wahl.“

### Antrags-Entwürfe

Auf der Seite einer Person zeigt der Abschnitt **Antrags-Entwürfe** die Zahl der Entwürfe (`Entwürfe: <Zahl>`) und den Hinweis `Entwürfe werden noch nicht gesendet.`

- **Entwürfe anlegen** legt mit einem Druck einen Entwurf für jeden Broker der Broker-Liste an, der für eine Region der Person im Erstausbau (EU und USA) gilt, einen pro Broker und Gesetz. Das können Hunderte sein: Für eine Person in `eu` waren es im Test 807. Plattformen und Firmendaten bekommen keinen Entwurf. Danach steht oben `Entwürfe angelegt; nichts wurde gesendet.`
- Ein zweiter Druck legt nur an, was noch fehlt. Fehlt nichts, steht `War schon vorhanden; nichts geändert.` Doppelte Entwürfe gibt es nicht.
- **Alle Entwürfe verwerfen** löscht alle Entwürfe der Person, danach steht `Alle Entwürfe verworfen.` Der Knopf erscheint nur, wenn es Entwürfe gibt.
- Ein Entwurf ist nur ein Merkposten: Broker, Gesetz und Regionen, ohne Brieftext. Die App sendet in dieser Version keinen Entwurf und keine andere Mail. Versand mit Freigabe kommt in einer späteren Version. Auch eine Person mit nur unbestätigten Mail-Adressen bekommt Entwürfe; was gesendet werden darf, entscheidet erst der Versand.

Kann ein Druck nichts anlegen, fehlt der Knopf, und an seiner Stelle steht der Grund:

| Hinweis | Ursache |
|---|---|
| `Wähle zuerst eine Region; dann lassen sich Entwürfe anlegen.` | Die Person hat keine Region. |
| `noch keine Anträge (Erstausbau EU/USA)` | Keine Region der Person liegt in der EU oder den USA. |
| `Regionen stehen nach der ersten erfolgreichen Synchronisierung der Broker-Liste zur Wahl.` | Es gab noch keinen erfolgreichen Sync, also noch keine Broker-Liste. |

### Die Seite vom Dashboard aus öffnen

Einen Knopf für Entwürfe direkt im Dashboard gibt es nicht, weil nur die Seite weiß, welcher HA-Nutzer drückt, und nur dessen eigene Personen ändert. Eine Schaltflächen-Karte kann aber die Seite öffnen. Dazu die Seite über die Seitenleiste öffnen und den Pfad aus der Adresszeile des Browsers kopieren, also alles nach Host und Port. Nicht die Adresse mit `/api/hassio_ingress/` verwenden; sie gilt nur für eine Sitzung. Dann eine Karte mit diesem YAML anlegen und `<Pfad>` durch den kopierten Pfad ersetzen:

```yaml
type: button
name: Databroker Shield
icon: mdi:shield-account
tap_action:
  action: navigate
  navigation_path: <Pfad>
```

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

Server, Benutzer und App-Passwort werden nur im Tab **Konfiguration** der App eingetragen, den nur HA-Administratoren öffnen können. Die Seite bekommt das Passwort nie und kann es deshalb auch nicht verraten. Sie zeigt nur, ob ein Postfach eingerichtet ist: `Postfach: nicht eingerichtet` oder Server und Port. Benutzer und Mailadresse zeigt sie nie, auch kein Sensor und keine Benachrichtigung: Sie gehören zur Anmeldung am Postfach und bleiben deshalb im Tab **Konfiguration**, den nur Administratoren öffnen. Das Arbeitspostfach ist ein gemeinsames Postfach für alle; Anträge sollen später von dort ausgehen, damit niemand von seiner eigenen Adresse senden muss. Es gehört keiner Person.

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

Wird ein HA-Nutzer gelöscht, bleiben seine Personen mit allen Angaben in der Datenbank, erscheinen aber bei niemandem mehr auf der Seite. Ihre Sensoren bleiben für alle HA-Nutzer sichtbar, bis die Person gelöscht ist. Auch ein neu angelegter Nutzer mit demselben Namen sieht sie nicht, weil er eine neue ID bekommt. Entfernen kann sie nur ein Administrator über die Kommandozeile im Container (siehe auch „Von Hand im Container“ weiter unten):

```sh
python3 -m databroker_shield --db /data/databroker-shield.sqlite3 person list
python3 -m databroker_shield --db /data/databroker-shield.sqlite3 person delete 3
```

`person list` zeigt unter jeder Person `HA user <ID>` oder `no HA user`. Jede Person, deren ID zu keinem bestehenden HA-Nutzer mehr gehört, mit `person delete` und ihrer Nummer löschen. Ihr Sensor verschwindet nach dem nächsten Zyklus oder beim nächsten Start der App, weil die Kommandozeile die laufende App nicht weckt. Frühere Backups enthalten sie weiterhin.

### Wie weit „nur für den eigenen HA-Nutzer sichtbar“ reicht

Innerhalb der Seite sieht und ändert jeder HA-Nutzer nur seine eigenen Personen; eine fremde Person verhält sich wie eine, die es nicht gibt. Darüber hinaus schützt das nicht:

- **Sensoren** sieht jeder HA-Nutzer. Jede Person hat einen Sensor mit ihrem Namen und ihren Zahlen, auch die Personen anderer Nutzer und Personen ohne HA-Nutzer. So ist es gewollt: Im Haushalt soll jeder den Stand jeder Person sehen. Mail-Adressen, Regionen, Broker-Namen und HA-Nutzer zeigt kein Sensor.

- **HA-Administratoren** kommen über ein Terminal mit der Kommandozeile und über Backups an alle Personen.
- **Backups** enthalten die Datenbank mit allen Personen aller Nutzer.
- **Jedes Skript auf dem Origin von Home Assistant**, etwa eine andere Ingress-App oder eine eigene Karte (Custom Card) im Dashboard, kann die Seite im Namen des gerade angemeldeten Nutzers aufrufen und dessen Personen lesen und ändern.

## Sensoren in Home Assistant

Die App legt in Home Assistant zwei Arten von Sensoren an und hält sie aktuell. Jeder HA-Nutzer sieht alle davon.

### Ein Sensor pro Person

- **Entität:** `sensor.databroker_shield_person_<Schlüssel>`. Der Schlüssel ist eine zufällige Folge aus 12 Zeichen pro Person. Er bleibt beim Umbenennen gleich, und keine spätere Person bekommt den Schlüssel einer gelöschten.
- **Name:** `<Name>: zutreffende Broker`, etwa „Erika Muster: zutreffende Broker“. Steuerzeichen fallen weg, der Name wird nach 120 Zeichen abgeschnitten.
- **Zustand:** die Zahl der Broker auf der Broker-Liste, die für die Regionen der Person im Erstausbau (EU und USA) gelten, Einheit `Broker`. Ohne solche Region oder vor dem ersten Sync ist sie 0. Die Zahl sagt, welche Broker in Frage kommen, **nicht**, dass sie Daten der Person haben. Einen Nachweis pro Person gibt es in dieser Version nicht. Eine spätere Version ergänzt den Stand der Anträge (angeschrieben, geantwortet, gelöscht).
- **Attribut `drafts`:** die Zahl der Antrags-Entwürfe der Person. Weil es einen Entwurf pro Broker und Gesetz gibt, kann sie größer sein als der Zustand, etwa bei einer Person in der EU und in einem US-Bundesstaat.

### Der Sensor des Arbeitspostfachs

- **Entität:** `sensor.databroker_shield_work_mailbox`, Name `Arbeits-Postfach: Broker mit Nachweis`.
- **Zustand:** die Zahl der Broker mit Nachweis für die Adresse des Arbeitspostfachs, Einheit `Broker`, auch Broker, die Upstream nicht mehr führt. `unknown`, solange kein Postfach eingerichtet ist oder seit dem Start der App noch kein Scan fertig ist. Nach einem Neustart der App steht er also auf `unknown`, bis der erste Scan dieses Laufs fertig ist. Scheitert ein späterer Scan, bleibt die Zahl stehen. Der Sensor hat Langzeitstatistiken (`state_class: measurement`), die Personen-Sensoren nicht, damit von einer gelöschten Person keine Statistik übrig bleibt.
- **Attribute** nach dem ersten Zyklus seit dem Start der App, vorher fehlen sie:
  - `last_cycle`: Beginn des letzten Zyklus in UTC;
  - `sync`: `ok` oder `failed`;
  - `scan`: `done` (Scan lief), `skipped` (kein Postfach eingerichtet), `waiting` (noch keine Broker-Liste) oder `failed`.

  Den Grund eines Fehlers zeigt der Statusblock im Log, nie der Sensor.

### Wann sich die Sensoren ändern

- Eine Änderung auf der Seite, etwa eine neue Region oder neue Entwürfe, steht nach wenigen Sekunden im Sensor; das Ergebnis eines Zyklus direkt nach dem Zyklus.
- Wird eine Person auf der Seite gelöscht, verschwindet ihr Sensor nach wenigen Sekunden. Nach `person delete` auf der Kommandozeile verschwindet er nach dem nächsten Zyklus, nach einem Löschen bei gestoppter App beim nächsten Start.
- Lehnt Home Assistant das Löschen ab (`rejected HTTP <Status>`, etwa 405, wenn der Supervisor das Löschen nicht weiterreicht), setzt die App den Sensor stattdessen auf `unavailable` und seinen Namen auf „Databroker Shield: entfernte Person“. Der Sensor einer gelöschten Person zeigt dann bis zum nächsten HA-Neustart „Nicht verfügbar“, ihr Name steht aber nicht mehr darin. Nach dem Neustart ist er weg.
- Nimmt Home Assistant einen einzelnen Sensor nicht an oder lässt sich ein Sensor nicht löschen, laufen die anderen Sensoren und die Benachrichtigungen trotzdem weiter. Die App versucht es alle 30 Sekunden wieder und schreibt dazu eine Zeile ins Log (siehe unten).
- Wird eine Person umbenannt, bekommt ihr Sensor sofort den neuen Namen. Den Verlauf mit dem alten Namen behält Home Assistant trotzdem, sichtbar für alle HA-Nutzer, bis er nach der Aufbewahrungszeit des Recorders gelöscht wird. Das gilt auch für den Verlauf einer gelöschten Person. Ein Administrator kann ihn früher mit der Aktion `recorder.purge_entities` und der Entität des Sensors entfernen.
- Nach einem Neustart von Home Assistant sind die Sensoren zunächst weg und spätestens eine Minute, nachdem Home Assistant wieder antwortet, wieder da. Die App prüft das alle 30 Sekunden.
- Die Sensoren sind reine Zustände ohne eindeutige ID. Name, Symbol und Bereich lassen sich deshalb in Home Assistant nicht bearbeiten.

### Sensoren im Dashboard

Standard-Karten zeigen nur den Zustand. Eine Kachel-Karte zeigt mit `state_content` auch die Entwürfe. Pro Person eine Karte mit diesem YAML anlegen und die Entität ersetzen; im Karten-Editor findet die Suche den Sensor über den Namen der Person:

```yaml
type: tile
entity: sensor.databroker_shield_person_0123456789ab
state_content:
  - state
  - drafts
```

Für das Arbeitspostfach:

```yaml
type: tile
entity: sensor.databroker_shield_work_mailbox
state_content:
  - state
  - scan
  - last_cycle
```

Eine Karte, die die Seite der App öffnet, steht oben unter „Die Seite vom Dashboard aus öffnen“.

## Benachrichtigungen

Mit der Option `notify_entity` meldet die App, wenn ein Zyklus einen Nachweis für einen Broker findet, der für das Arbeitspostfach oder für eine Person noch nie gemeldet wurde.

**Die Notify-Entität finden:** Die Companion-App legt für jedes Telefon eine Notify-Entität an. Unter **Entwicklerwerkzeuge > Zustände** nach `notify.` filtern und die Entität des Telefons kopieren, etwa `notify.mobile_app_` und der Name des Telefons. Sie muss dort als Zustand stehen; eine Aktion gleichen Namens reicht nicht. Die Option im Tab **Konfiguration** eintragen, speichern und die App neu starten. Erlaubt sind nur `notify.` und danach Kleinbuchstaben, Ziffern und `_`.

**Was gemeldet wird:** höchstens eine Benachrichtigung pro Zyklus, mit dem Titel `Databroker Shield` und einer Zeile für das Arbeitspostfach und je Person mit der Zahl der neuen Broker, etwa:

```text
Arbeits-Postfach: 2 neue Broker
```

Eine Person stünde mit ihrem Namen da, etwa „Erika Muster: 1 neuer Broker“. Broker-Namen, Mail-Adressen und Regionen stehen nie in einer Benachrichtigung. In dieser Version betrifft jede Benachrichtigung das Arbeitspostfach und ist nur zur Information; es ist nichts zu tun. Zeilen für Personen kommen erst, wenn es Nachweise pro Person gibt; diese Version sammelt Nachweise nur für das Arbeitspostfach.

**Nie doppelt:**

- Was gemeldet wurde, wird nie wieder gemeldet, auch nicht nach einem Neustart der App.
- Nachweise aus der Zeit vor Version 0.3.0 gelten als gemeldet; das Update meldet nichts.
- Ohne `notify_entity` meldet die App nichts, und die Sensoren arbeiten wie gewohnt. Wird die Option später gesetzt, fasst die erste Benachrichtigung alles zusammen, was seit dem Update gefunden wurde.

**Wenn es nicht klappt:**

- Scheitert eine Benachrichtigung, schreibt die App `ha: notification failed (<Ergebnis>); it is tried again after the next cycle` ins Log. Sie geht nicht verloren: Die App versucht es nach dem nächsten Zyklus wieder, oder sobald Home Assistant nach einem Ausfall wieder antwortet.
- Gibt es die Entität nicht oder ist sie `unavailable`, wartet die Benachrichtigung, und im Log steht `ha: notify entity not found or unavailable; notifications wait`. Die Zeile erscheint nur, wenn etwas zu melden ist. Die App prüft die Entität erst nach dem nächsten Zyklus oder wenn Home Assistant wieder antwortet. Nach dem Korrigieren der Option die App neu starten: Der Neustart führt einen Zyklus aus, und mit ihm kommt die wartende Benachrichtigung.
- Eine Benachrichtigung, die Home Assistant angenommen hat, gilt als gesendet, auch wenn das Telefon sie über das WLAN zu Hause nicht anzeigt.

## Zugriff auf Home Assistant

Für Sensoren und Benachrichtigungen hat die App in `config.yaml` die Berechtigung `homeassistant_api`. **Diese Berechtigung gibt der App Administrator-Zugriff auf Home Assistant.** Die App nutzt ihn nur, um ihre eigenen Sensoren zu schreiben, zu lesen und zu löschen, beim Start einmal die Liste aller Zustände zu lesen (um Sensoren gelöschter Personen zu entfernen), den Zustand der Notify-Entität zu lesen und `notify.send_message` aufzurufen. Die Seite in der Seitenleiste spricht nie mit Home Assistant und kennt den Zugangsschlüssel nicht. Die Sicherheitsstufe bleibt 8.

Den Zugangsschlüssel (`SUPERVISOR_TOKEN`) gibt der Supervisor der App beim Start. Die App liest ihn einmal und schreibt ihn nie ins Log, in die Datenbank, in einen Sensor, eine Benachrichtigung oder eine Seite. Auch das App-Passwort des Postfachs geht nie an Home Assistant.

### Zeilen im Log

Diese Zeilen schreibt die App nur, wenn sich etwas ändert, nie eine pro Versuch. Keine nennt eine Person, einen Broker, einen Sensor oder das Postfach.

| Zeile | Bedeutung |
|---|---|
| `ha: no SUPERVISOR_TOKEN; sensors and notifications are off` | Der Supervisor hat keinen Zugangsschlüssel gegeben, etwa beim Start außerhalb von Home Assistant. Ohne ihn gibt es keine Sensoren und keine Benachrichtigungen; Zyklen und Seite laufen weiter. |
| `ha: Home Assistant does not answer (<Ergebnis>); sensors follow when it does` | Home Assistant antwortet nicht, etwa während eines Neustarts. Die App versucht es weiter und bringt die Sensoren zurück, sobald es wieder antwortet. |
| `ha: Home Assistant answers again` | Home Assistant antwortet wieder. Wartende Benachrichtigungen gehen jetzt raus. |
| `ha: token refused (HTTP <Status>)` | Home Assistant lehnt den Zugangsschlüssel der App ab (401 oder 403). Die App neu starten; bleibt die Zeile, bitte melden. |
| `ha: could not update a sensor (<Ergebnis>)` | Home Assistant hat den Zustand eines Sensors nicht angenommen. Die anderen Sensoren und die Benachrichtigungen laufen weiter; die App versucht es alle 30 Sekunden wieder. |
| `ha: could not remove a sensor (<Ergebnis>)` | Home Assistant hat den Sensor einer gelöschten Person nicht gelöscht. Bei `rejected HTTP <Status>` setzt die App ihn stattdessen auf `unavailable` ohne Namen; er verschwindet beim nächsten HA-Neustart (siehe „Wann sich die Sensoren ändern“). Sonst versucht sie es alle 30 Sekunden wieder. Der Rest läuft weiter. |
| `ha: could not list the sensors (<Ergebnis>)` | Beim Start konnte die App die Liste der Zustände nicht lesen, etwa weil sie größer als 16 MiB ist. Sensoren von Personen, die bei gestoppter App gelöscht wurden, bleiben dann vorerst stehen; die App fragt bei der nächsten Änderung oder dem nächsten Zyklus wieder. Alles andere läuft weiter. |
| `ha: notification failed (<Ergebnis>); it is tried again after the next cycle` | Siehe „Benachrichtigungen“ oben. |
| `ha: notify entity not found or unavailable; notifications wait` | Siehe „Benachrichtigungen“ oben; `notify_entity` prüfen. |
| `ha: unexpected <Klasse>` | Ein Fehler, den der Code nicht erwartet. Gezeigt wird nur der Typ. Die App versucht es beim nächsten Durchgang wieder. Bitte mit der Zeile melden. |

`<Ergebnis>` ist eine feste Angabe ohne Inhalt der Antwort: `unavailable` (keine Verbindung), `unavailable HTTP 502` oder `unavailable HTTP 503` (Home Assistant startet gerade), `refused HTTP <Status>` (Zugangsschlüssel abgelehnt), `rejected HTTP <Status>` (Anfrage abgelehnt), `failed HTTP <Status>` (Fehler in Home Assistant), `not found` oder `unexpected <Klasse>`.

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
| `error: options file /data/options.json: notify_entity must be empty or a notify entity with only lowercase letters, digits and _ after the dot` | `notify_entity` beginnt nicht mit `notify.` oder enthält danach Großbuchstaben, Leerzeichen oder andere Zeichen. |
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
