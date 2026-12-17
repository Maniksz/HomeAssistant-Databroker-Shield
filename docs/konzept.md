# databroker-shield – Konzept

Stand: 17.12.2026. Ergebnis des Brainstormings. Gebaut sind Scheibe 1 (Broker-Abgleich, Personen und Identitäten, Kommandozeile), Scheibe 1b (Rechtsregionen), Scheibe 2 (Postfach-Scan), Scheibe 3 (Home-Assistant-App im Dauerbetrieb) und Scheibe 4 (Ingress-Oberfläche mit Personen pro HA-Nutzer und Verbindungstest). Die Installation in Home Assistant macht ein Mensch nach [installation.md](installation.md).

## Ziel

Für mich, Freunde und Familie wissen, welche Firmen unsere Daten haben, und sie zum Löschen bringen. Danach soll sich niemand mehr darum kümmern müssen: Die App wird nur aktiv, wenn es einen neuen Nachweis gibt, und fragt nur, wenn eine Entscheidung nötig ist.

Prüfbarer Endzustand: eine Liste aller Firmen, die Daten einer Person haben, mit Nachweis, Herkunft und Stand jedes Antrags.

## Grundannahme

In der EU gibt es keinen Index, in dem man nachschlagen kann, wer welche Daten hat. Auch Dienste wie Incogni scannen hier nicht, sondern schicken Anträge. **Der Antrag selbst ist der Scan.** Zusätzlich sammeln wir Nachweise aus eigenen Quellen.

## Entscheidungen

| Thema | Entscheidung |
|---|---|
| Plattform | Home-Assistant-App (früher „Add-on“) in der HA-OS-VM auf Proxmox. Ein Docker-Image, eigenes App-Repository. Von Anfang an so gebaut, dass andere das Repository einbinden können: keine Haushaltsdaten und keine Ländervorgaben im Code, Upstream-Quelle einstellbar. |
| Ressourcen | HA-VM hat nur ca. 2 GB RAM: Python + SQLite, kein Headless-Browser, Texterkennung erst später und optional. |
| HA-Anbindung | Zuerst ohne eigene Integration: Sensoren und Benachrichtigungen über die Core-API (`homeassistant_api: true`). Eine Integration (HACS) nur, wenn nötig. |
| Oberfläche | Eigene Oberfläche über Ingress (Seitenleiste). Personen pro HA-Nutzer über `X-Remote-User-Id`. Aufteilung: Stand und Fortschritt als native HA-Entitäten auf Standard-Karten, Formulare auf der Ingress-Seite im HA-Stil. |
| Nutzer | Ich, Freunde, Familie: Personen sind ab Scheibe 1 im Modell. |
| Arbeits-Postfach | Ein eigenes Postfach sendet Anträge und liest Antworten. Start: neues Gmail-Konto mit App-Passwort über IMAP/SMTP. Das Postfach ist nur eine Einstellung, ein Wechsel (EU-Anbieter, INWX-Subdomain, eigener Server) kostet nichts. |
| Schutz | Jede hinzugefügte Mailadresse wird geschützt, nach Bestätigung per Code. Der Code kommt mit Scheibe 6, weil er per Mail aus dem Arbeits-Postfach verschickt wird; bis dahin wird jede Mailadresse aus der Oberfläche als „unbestätigt – noch nicht geschützt“ gespeichert und angezeigt. Die Adresse des Arbeits-Postfachs ist selbst geschützt und dient als Köder: Wer außer Brokern an sie schreibt, hat sie von einem Broker. |
| Personendaten | Name (Pflicht), bestätigte Mailadressen (mind. eine), Postanschriften inkl. früherer (optional), Telefon (optional). Nie Geburtsdatum oder Ausweis. Bis Scheibe 6 Codes liefert, hat eine Person nur unbestätigte Mailadressen; die Regel gilt bis dahin als „mindestens eine aktuelle Mailadresse“. |
| Rechtsregion | Eine Person wird in einer oder mehreren Rechtsregionen geschützt, ohne Vorgabe. Auswahl ist die Ortsliste aus Upstreams `laws.py` (z. B. `eu`, `uk`, `california`, `other`); Norwegen, Island und Liechtenstein fallen unter `eu`. Die Region entscheidet, welche Broker gelten (`only`) und welches Gesetz ein Antrag zitiert. Ohne Gesetz oder vor Inkrafttreten heißt die Grundlage „freiwillig“, nie ein geratenes Gesetz. |
| Erstausbau | Zuerst nur EU und USA: `eu` sowie die US-Bundesstaaten aus der Ortsliste und `us_other`. Nur für diese Regionen werden Anträge geschrieben, getestet und verschickt (DSGVO; CCPA und die übrigen US-Landesgesetze, `us_other` freiwillig). Andere Regionen bleiben in den Daten, bekommen aber vorerst keine Anträge, und die App sagt das. Die Stichtags-Regeln (Paraguay, Indien, Montenegro) bleiben, werden aber nicht ausgebaut. Weitere Regionen kommen später nach Bedarf dazu. Das ist eine Grenze dessen, was geprüft ist, keine Ländervorgabe: Niemand bekommt eine Region voreingestellt. |
| Datensparsamkeit | Die Postanschrift geht nur an Broker der Kategorie Adresshändler oder an Broker, die ausdrücklich danach fragen. Welches Feld an wen geht, entscheidet eine Stelle im Code. |
| Auslöser | Ein neuer Nachweis. Optional ein monatlicher Lauf mit Mindestabstand pro Broker (Vorgabe 6 Monate, Warnung bei weniger), wegen Art. 12 Abs. 5 DSGVO („exzessiv“). |
| Wiederholung | Fester Baustein: Jede Runde verweist auf die vorige (Datum, Aktenzeichen). Mit jedem Antrag geht ein Widerspruch nach Art. 21 mit. |
| Broker-Liste | Aktualisiert sich selbst aus gary23w/f-ck_data_brokers (MIT), immer alle drei Dateien (`brokers.json`, `more_brokers.json`, `laws.py`) aus demselben Commit. `laws.py` wird nur als Daten gelesen, nie ausgeführt. `brokers.json` enthält die „more“-Liste schon mit; `more_brokers.json` liefert nur die Korrekturen `dead`, `found` und `left_out`. Eigener Kern, kein Wrapper um das Tool. Jeder Abgleich protokolliert hinzugefügt, entfernt, wieder da und geändert; entfernte Einträge bleiben gespeichert. Ein neuer Broker wird gegen die Nachweise geprüft, nicht blind angeschrieben. |
| Fortschritt | Das Dashboard zeigt pro Antrag den Stand: gesendet, beantwortet, Fristen, Eskalation. |

## Nachweis-Quellen

Passiv (es gehen keine Daten raus):
1. Postfach-Abgleich: Absender-Domains gegen Broker-Domains, nur Absender und Datum, keine Inhalte. Gebaut in Scheibe 2 (`scan`):
   - Gelesen werden der Ordner mit dem Merkmal `\All` (sonst `INBOX`) als Ordnerrolle `main` und der Ordner mit `\Junk` als `junk`. Die Ordner werden nur über ihr Merkmal gewählt, nie über ihren übersetzten Namen, und nur lesend geöffnet. Pro Mail werden nur UID, Eingangsdatum des Servers und die Kopfzeile `From` geholt; Betreff und Inhalt kommen nie an.
   - Broker-Domains sind die Website-Hosts aktiver Broker und Plattformen. Ein Alias zählt für seinen Haupteintrag, ausgelassene Einträge zählen nicht. Plattformen beanspruchen Domains, bekommen aber nie einen Nachweis. Kontaktadressen treffen nur als exakt gleiche Absenderadresse.
   - Eine Absender-Domain trifft, wenn sie oder eine übergeordnete Domain beansprucht ist. Stark ist ein Nachweis nur, wenn genau ein Broker die Domain beansprucht und die Mail im Hauptordner lag; sonst schwach. Die Stärke wird beim Lesen aus der aktuellen Broker-Liste berechnet, nie gespeichert.
   - Jeder Scan liest alle Mails neu, so wird ein neu abgeglichener Broker auch gegen alte Post geprüft. Dieselbe Mail ein zweites Mal ändert nichts; andere Mails erweitern nur den Zeitraum.
   - Seit Scheibe 3 läuft der Scan in der App von selbst: in jedem Zyklus nach dem Broker-Abgleich, beim Start und dann alle `interval_hours` Stunden, höchstens wöchentlich, weil Gmail Spam nach 30 Tagen löscht.
2. Alias-Leak: Mail an einen Alias von einem fremden Absender.
3. Werbebrief: Nach Art. 14 DSGVO muss die Herkunft der Adresse drinstehen (Foto hochladen, später Texterkennung).
4. Have I Been Pwned (kostenpflichtiger API-Schlüssel).

Aktiv:
1. Auskunft nach Art. 15: Die Antwort nennt die Herkunft (lit. g). Der Kette nachgehen, bis zur ursprünglichen Quelle.
2. Antworten auf Löschanträge: „keine Daten“ heißt auch „nicht dort“.

## Datenmodell

Siehe auch [Glossar](glossar.md).

| Objekt | Wichtigste Felder |
|---|---|
| Person | Name, HA-Nutzer (wer sie sieht) |
| Identität | Person, Art (Mail, Postanschrift, Telefon), Wert, bestätigt am, aktuell oder früher |
| Broker | Name, Domains, Kontakt (Mail oder Formular), Kategorie, Regionen, erster Abgleich, letzte Änderung, entfernt in Abgleich |
| Abgleich | Zeitpunkt, Quelle, Commit, Prüfsummen beider Dateien, Parser-Version |
| Änderung | Abgleich, Art, Schlüssel, Typ (hinzugefügt, entfernt, wieder da, geändert), alt → neu je Feld |
| Nachweis | Mailadresse, Broker, Ordnerrolle, Absender-Domain, Art des Treffers (Website-Domain oder Kontaktadresse), erstes und letztes Eingangsdatum; die Stärke wird beim Lesen berechnet |
| Antrag | Person, Broker, Runde, vorige Runde, Auslöser, Status, Frist, Aktenzeichen |
| Ereignis | Antrag, Zeitpunkt, Art |
| Herkunft | Broker A hat die Daten von Broker B, laut Auskunft nach Art. 15 |

Ein Nachweis aus dem Postfach-Scan gehört zu einer Mailadresse, vorerst der des Arbeits-Postfachs, nicht zu einer Person. Personen erreicht er nur über eine Identität mit derselben Adresse. Die Adresse des Arbeits-Postfachs gehört noch keiner Person. Wird ein Broker upstream entfernt, bleibt sein Nachweis gespeichert und wird als nicht mehr gelistet angezeigt.

Status eines Antrags (nur diese Übergänge sind erlaubt):

```
Entwurf → freigegeben → gesendet → Eingang bestätigt → Ergebnis
Ergebnis: gelöscht | keine Daten | Formular | Ausweis verlangt | abgelehnt
ohne Antwort nach 1 Monat: Erinnerung → letzte Frist → Beschwerde
```

## Scheiben

Jede Scheibe endet in einem prüfbaren Zustand.

| # | Scheibe | Prüfbar durch |
|---|---|---|
| 1 | Datenmodell (Broker, Person, Identität) und Broker-Abgleich in SQLite | Anzahl Broker und Änderungsprotokoll stimmen |
| 1b | Rechtsregionen pro Person, Gesetzestabelle aus Upstream, welche Broker mit welcher Rechtsgrundlage gelten | Nur-Gesetzes-Änderung wird übernommen; Person in `eu` und `california` bekommt GDPR und CCPA |
| 2 | Postfach-Scan, nur lesend (gebaut: `scan`, `evidence list`) | Test gegen nachgebauten IMAP-Server findet eine bekannte Broker-Mail |
| 3 | App aus der Vorlage `home-assistant/apps-example`, lokal unter `local_apps` (gebaut: `serve`). Dauerbetrieb ohne Oberfläche: ein Zyklus aus Broker-Abgleich und Postfach-Scan beim Start und danach alle `interval_hours` Stunden (1 bis 168, also mindestens wöchentlich, weil Gmail Spam nach 30 Tagen löscht), ein Statusblock pro Zyklus im Log | App startet in HA; Docker-Smoke-Lauf gegen nachgebaute TLS-Server auf dem Entwicklungsrechner |
| 4 | Ingress-Oberfläche: Postfach einrichten (Verbindungstest), Personen pro HA-Nutzer (gebaut: Seite in der Seitenleiste für jeden HA-Nutzer). „Postfach einrichten“ heißt dabei: Die Seite zeigt, ob ein Postfach eingerichtet ist, und testet die Verbindung; die Einstellungen selbst stehen im Tab „Konfiguration“ der App | Personen sind nur für ihren HA-Nutzer sichtbar: erfüllt innerhalb der Oberfläche, belegt durch Tests und den Docker-Smoke-Lauf mit zwei Nutzern; die Prüfung mit zwei echten HA-Nutzern macht ein Mensch nach [installation.md](installation.md). Grenze: Das gilt nicht gegenüber HA-Admins (Backups, Terminal mit der Kommandozeile) und nicht gegenüber Skripten auf dem Origin von Home Assistant, etwa einer anderen Ingress-App oder einer eigenen Karte |
| 5 | Sensoren und Handy-Benachrichtigungen über die Core-API, auf den Ergebnissen der Zyklen aus Scheibe 3. HA-Entitäten sieht jeder HA-Nutzer: Sensoren dürfen die Personen eines anderen HA-Nutzers weder nennen noch zählen; vor Sensoren pro Person zu klären | Sensor „X Broker haben dich“, Knopf löst einen Entwurf aus |
| 6 | Versand und Antworten (Art. 15, 17, 21), Antworten erkennen; Bestätigungscode per Mail für Mailadressen; nur EU und USA (siehe Erstausbau). Mail eines Brokers nach dem ersten Antrag an ihn ist eine Antwort, kein Nachweis, und nur ein neuer Nachweis löst einen Entwurf aus; sonst schaukeln sich Anträge und Antworten auf | Ende-zu-Ende-Test mit dem echten Gmail-Konto |
| 7 | Ausbau: Alias-Leaks, monatlicher Modus, Herkunftsketten, ggf. Integration | je Baustein |

## Vorgaben aus der offiziellen App-Doku

Quelle: https://contributors.home-assistant.io/apps/

- Basis-Image `ghcr.io/home-assistant/base-python` mit fester Version, nur `amd64`.
- Daten unter `/data` (sind in HA-Backups enthalten), Caches per `backup_exclude` ausnehmen. Das greift erst, sobald es Caches gibt; Scheibe 3 schreibt nur die Datenbank und schließt sie zwischen zwei Zyklen, damit ein Backup im laufenden Betrieb eine ruhende Datei kopiert; seit Scheibe 4 schließt auch jede Anfrage der Oberfläche sie wieder.
- Ingress: nur Anfragen von `172.30.32.2` annehmen, relative URLs, `homeassistant: "2026.12.0"` für `X-Forwarded-Prefix`.
- Ziel Sicherheitsstufe 8: Basis 5, eigenes AppArmor-Profil +1, und +2 dafür, wie die App erreichbar ist. In Scheibe 3 kamen die +2 daher, dass nichts offen war (kein Ingress, kein Port, kein Host-Netzwerk); seit Scheibe 4 kommen sie von Ingress (`ingress: true`, weiterhin kein Port und kein Host-Netzwerk).
- Optionen nur für Grundeinstellungen (Typ `password` für das App-Passwort). Personen und Adressen liegen in der eigenen Datenbank.

## Geheimnisse

Das App-Passwort des Arbeits-Postfachs muss im Klartext an Gmail gehen. Es lässt sich nicht hashen. Selbst verschlüsseln bringt nichts, weil der Schlüssel daneben auf derselben Platte läge. Der Schutz kommt aus fünf Regeln:

1. **Kleiner Schaden:** eigenes Konto nur für Broker-Post, App-Passwort statt Hauptpasswort, Zwei-Faktor an. Wenn es leakt, wird es im Google-Konto widerrufen und neu erzeugt.
2. **Eine Kopie:** Das Passwort liegt nur in den App-Optionen (`/data/options.json`, Typ `password`). Es steht nie in der Datenbank, in Logs, in Fehlermeldungen oder im Repo. Seit Scheibe 2 belegen Tests das auf jedem Ausgang mit einem erfundenen Prüf-Passwort: nicht in Ausgabe, Fehlermeldung, Ausnahme-Kette oder Datenbankdatei (auch `-wal` und `-shm`). Seit Scheibe 3 auch auf jedem Weg von `serve` und im Docker-Smoke-Lauf: nicht im Log und in keiner Datei unter `/data` außer `options.json`. Seit Scheibe 4 auch für die Oberfläche und den Verbindungstest: in keiner Antwort und keinem Header. Der Startbefehl des Containers liest die Optionen nicht, das Passwort wird also nie Argument oder Umgebungsvariable.
3. **Backups verschlüsselt:** HA-Backups enthalten die Optionen. Den Backup-Schlüssel im Passwortmanager ablegen.
4. **Host abgesichert:** Wer root auf Proxmox oder der HA-VM hat, kann die Optionen lesen. Deshalb SSH nur mit Schlüssel und Zwei-Faktor für HA-Admins.
5. **Nicht sichtbar:** Der Tab „Konfiguration“ zeigt das Feld maskiert (im YAML-Modus sieht ein HA-Admin es im Klartext). Die eigene Oberfläche bekommt das Passwort nie und zeigt weder Passwort noch Benutzer noch Adresse des Postfachs, das Dashboard auch nicht.

Später optional: OAuth statt App-Passwort. Das Token ist genauso ein Geheimnis auf der Platte und lohnt sich nur, wenn ein Hotmail-Postfach gescannt werden soll.

## Rücknehmbare Entscheidungen aus Scheibe 4

Diese Punkte wurden beim Bau von Scheibe 4 ohne Rückfrage entschieden. Jeder lässt sich zurücknehmen.

| Entscheidung | Alternative |
|---|---|
| Die Seite sieht jeder HA-Nutzer, nicht nur Admins (`panel_admin: false`). Familienmitglieder ohne Admin-Rechte sind der Grund für Personen pro Nutzer. | Seite nur für Admins; dann bleibt die Trennung für Nicht-Admins ungeprüft. |
| Das Postfach wird im Tab „Konfiguration“ eingerichtet; die Seite zeigt nur, ob eines eingerichtet ist, mit Server und Port, und bietet den Verbindungstest. So bekommt die Seite das Passwort nie. | Optionen über die Supervisor-API schreiben; dann liefe das Passwort durch ein Formular der Seite. |
| Die Bestätigung per Code kommt mit Scheibe 6. Bis dahin ist jede Mailadresse aus der Oberfläche „unbestätigt – noch nicht geschützt“, und eine Person hat nur unbestätigte Mailadressen. Die Regel „mindestens eine bestätigte Mailadresse“ gilt bis dahin als „mindestens eine aktuelle Mailadresse“. | Versand über SMTP aus dem Arbeits-Postfach schon jetzt; das zieht den Versand vor. |
| Scheibe 6 schickt keinen Antrag für eine unbestätigte Adresse, für eine Person ohne HA-Nutzer und für eine Person, deren HA-Nutzer nicht mehr existiert. | – |
| Die Auswahl der Regionen zeigt jeden Ort aus Upstream; Orte außerhalb von EU und USA tragen den Hinweis „noch keine Anträge (Erstausbau EU/USA)“. Zum Erstausbau zählen `eu` und die Orte aus Upstreams `US_PLACES`. | Nur Orte des Erstausbaus zur Wahl stellen. |
| Status und Verbindungstest nutzen die Einstellungen vom letzten Start der App; einen Hinweis „seit dem Start geändert“ gibt es nicht. | Prüfsumme der Optionsdatei vergleichen und den Hinweis zeigen. |
| Ein Formular nach einem Neustart der App wird nicht wiederhergestellt: Die Seite bittet, neu zu laden und erneut zu senden, die Eingaben sind weg. | Eingaben wiederherstellen; dafür bräuchte es eine Schlüssel-ID, die ein Angreifer erfinden kann. |
| Die Seite zeigt keinen Hinweis auf eine Adresse, die auch eine andere Person hat. Kommt er, zählt er nur Personen desselben HA-Nutzers, denn eine Zahl über alle Nutzer verrät Nutzer A, was Nutzer B speichert. | – |
| Texte und Knöpfe erreichen einen Kontrast von 4,5:1 und weichen deshalb leicht vom Primärton von Home Assistant ab. | HA-Primärton unverändert übernehmen. |
| Zwischen zwei Anfragen der Seite gibt es, wie zwischen zwei Zyklen, keine `-wal`-Datei. Hält ein Zyklus gerade noch eine Verbindung offen, entfernt deren Schließen die Datei. | – |

## Offen

- Anmeldung von Freunden ohne HA-Zugang: nur per E-Mail (Einladung, Code, Freigabe per Mail) oder mit Link von außen.
- Nachweis, dass eine gesuchte Adresse zum Antragsteller gehört, wenn der Antrag vom Arbeits-Postfach kommt (Art. 12 Abs. 6).
- Ob die automatische Erkennung (Discovery) auch mit einer eigenen HACS-Integration funktioniert.
- Für wen die Adresse des Arbeits-Postfachs geschützt ist, damit ihre Nachweise in den Sensor und die Anträge einer Person fließen; vor Scheibe 5 oder 6 zu klären.
