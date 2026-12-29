# databroker-shield – Konzept

Stand: 20.12.2026. Ergebnis des Brainstormings. Gebaut sind Scheibe 1 (Broker-Abgleich, Personen und Identitäten, Kommandozeile), Scheibe 1b (Rechtsregionen), Scheibe 2 (Postfach-Scan), Scheibe 3 (Home-Assistant-App im Dauerbetrieb), Scheibe 4 (Ingress-Oberfläche mit Personen pro HA-Nutzer und Verbindungstest), Scheibe 5 (Sensoren, Benachrichtigungen und Antrags-Entwürfe), mit Version 0.5.0 eine eigene Dashboard-Karte mit Version 0.6.0 Scheibe 6a (Versand nach Freigabe an bestätigte Mailadressen) und mit Version 0.7.0 Scheibe 6b (Antworten erkennen, Ergebnis und Frist jedes Briefs, Nachfassen ohne Besitzer, Fortsetzung der Freigabe, Kennzahlen mit Verlauf). Die Installation in Home Assistant macht ein Mensch nach [installation.md](installation.md).

## Ziel

Für mich, Freunde und Familie wissen, welche Firmen unsere Daten haben, und sie zum Löschen bringen. Danach soll sich niemand mehr darum kümmern müssen, und die App fragt nur, wenn eine Entscheidung nötig ist. Entwürfe für Anträge entstehen auf zwei Wegen: von selbst für jeden Broker, der für eine Person gilt (seit Scheibe 6a abgeleitet aus ihren Regionen, der Broker-Liste und dem Datum, ohne Knopf), und ausgelöst durch einen neuen Nachweis (Scheibe 6c). Gesendet wird immer erst nach Freigabe (gebaut in Scheibe 6a), und der Mindestabstand pro Broker gilt immer. Seit Scheibe 6b deckt eine Freigabe pro Person auch das Nachfassen und die späteren Runden ab, solange der Brief gleich bleibt; alles nach der Freigabe läuft ohne Besitzer und ohne KI.

Prüfbarer Endzustand: eine Liste aller Firmen, die Daten einer Person haben, mit Nachweis, Herkunft und Stand jedes Antrags.

## Grundannahme

In der EU gibt es keinen Index, in dem man nachschlagen kann, wer welche Daten hat. Auch Dienste wie Incogni scannen hier nicht, sondern schicken Anträge. **Der Antrag selbst ist der Scan.** Zusätzlich sammeln wir Nachweise aus eigenen Quellen.

## Entscheidungen

| Thema | Entscheidung |
|---|---|
| Plattform | Home-Assistant-App (früher „Add-on“) in der HA-OS-VM auf Proxmox. Ein Docker-Image, eigenes App-Repository. Von Anfang an so gebaut, dass andere das Repository einbinden können: keine Haushaltsdaten und keine Ländervorgaben im Code, Upstream-Quelle einstellbar, nach den offiziellen Richtlinien für HA-Apps. Zur Laufzeit nur Python 3.14 mit der Standardbibliothek; Code englisch, Dokumentation deutsch. |
| Ressourcen | HA-VM hat nur ca. 2 GB RAM: Python + SQLite, kein Headless-Browser, Texterkennung erst später und optional. |
| HA-Anbindung | Ohne eigene Integration: Sensoren und Benachrichtigungen über die Core-API (`homeassistant_api: true`), über den Proxy des Supervisors (`http://supervisor/core/api`) mit dem Token der App. Gebaut in Scheibe 5: Die Sensoren sind reine Zustände, die die App schreibt und nach einem Neustart von Home Assistant neu anlegt; Benachrichtigungen gehen über `notify.send_message` an die Notify-Entität aus der Option `notify_entity`. Bestätigungscode, Freigabe, Zurücknehmen und erneutes Senden stehen auf der Seite der Person in der Ingress-Oberfläche, nicht als Knopf-Entität in HA: Über REST lässt sich keine anlegen, und jeder HA-Nutzer könnte sie für jede Person drücken. Seit Version 0.5.0 bringt die App eine eigene Dashboard-Karte mit und meldet sie bei jedem Start selbst als Dashboard-Ressource an, über die WebSocket-API von Core (`/core/websocket` beim Supervisor) mit demselben Token. Die Ressource ist eine `data:`-URL mit dem ganzen Modul; die App liest und schreibt nichts im Konfigurationsordner von Home Assistant. Die Karte liest nur die Sensoren der App und öffnet die Seite; Daten ändert nur die Seite, weil nur sie weiß, welcher HA-Nutzer handelt. Eine eigene Integration über HACS, ein zweites Paket oder MQTT braucht es dafür nicht. |
| Oberfläche | Eigene Oberfläche über Ingress (Seitenleiste). Personen pro HA-Nutzer über `X-Remote-User-Id`. Aufteilung: Stand und Fortschritt als Sensoren der App, gezeigt auf ihrer eigenen Dashboard-Karte oder auf Standard-Karten; Formulare auf der Ingress-Seite im HA-Stil. Die Karte (seit 0.5.0) trägt das Aussehen der Seite, folgt dem Design des Dashboards, ist deutsch und hat nur einen Knopf, „Panel öffnen“. Die Seite bleibt ohne JavaScript; die Karte ist das einzige JavaScript der App. |
| Nutzer | Ich, Freunde, Familie: Personen sind ab Scheibe 1 im Modell. |
| Arbeits-Postfach | Ein gemeinsames Sendepostfach für alle, kein Köder einer Person: Anträge gehen von dort aus, weil niemand von seiner eigenen Adresse senden soll, und es liest die Antworten. Seine Nachweise gehören keiner Person und stehen auf einem Sensor der App. Start: neues Gmail-Konto mit App-Passwort über IMAP/SMTP. Seit Scheibe 6a gehen Bestätigungscodes und Anträge über SMTP mit TLS von dort aus (Optionen `smtp_host`, `smtp_port`, `daily_send_limit`; Benutzer, Passwort und Adresse kommen vom Postfach). Das Postfach ist nur eine Einstellung, ein Wechsel (EU-Anbieter, INWX-Subdomain, eigener Server) kostet nichts. |
| Schutz | Jede hinzugefügte Mailadresse wird geschützt, nach Bestätigung per Code. Gebaut in Scheibe 6a: Der Besitzer der Person fordert auf ihrer Seite einen sechsstelligen Code an, die App schickt ihn aus dem Arbeits-Postfach an die Adresse, und mit dem richtigen Code steht sie als „bestätigt – geschützt“ da. Vorher heißt sie „unbestätigt – noch nicht geschützt“. Nur bestätigte Adressen stehen in Anträgen. Die Adresse des Arbeits-Postfachs ist keine Identität einer Person: Ihre Nachweise erreichen keine Person und keinen Antrag einer Person, sondern stehen auf dem Sensor des Arbeits-Postfachs. |
| Personendaten | Name (Pflicht), bestätigte Mailadressen (mind. eine), Postanschriften inkl. früherer (optional), Telefon (optional). Nie Geburtsdatum oder Ausweis. Gespeichert wird eine Person mit mindestens einer aktuellen Mailadresse; einen Brief bekommt sie erst mit mindestens einer bestätigten aktuellen Mailadresse. Seit Scheibe 6a gilt für den Namen eine Regel (nur Buchstaben, Leerzeichen, Bindestriche, Apostrophe und Punkte), damit ein Brief ihn nennen kann. |
| Rechtsregion | Eine Person wird in einer oder mehreren Rechtsregionen geschützt, ohne Vorgabe. Auswahl ist die Ortsliste aus Upstreams `laws.py` (z. B. `eu`, `uk`, `california`, `other`); Norwegen, Island und Liechtenstein fallen unter `eu`. Die Region entscheidet, welche Broker gelten (`only`) und welches Gesetz ein Antrag zitiert. Ohne Gesetz oder vor Inkrafttreten heißt die Grundlage „freiwillig“, nie ein geratenes Gesetz. |
| Erstausbau | Zuerst nur EU und USA: `eu` sowie die US-Bundesstaaten aus der Ortsliste und `us_other`. Nur für diese Regionen werden Anträge geschrieben, getestet und verschickt (DSGVO; CCPA und die übrigen US-Landesgesetze, `us_other` freiwillig). Andere Regionen bleiben in den Daten, bekommen aber vorerst keine Anträge, und die App sagt das. Die Stichtags-Regeln (Paraguay, Indien, Montenegro) bleiben, werden aber nicht ausgebaut. Weitere Regionen kommen später nach Bedarf dazu. Das ist eine Grenze dessen, was geprüft ist, keine Ländervorgabe: Niemand bekommt eine Region voreingestellt. |
| Datensparsamkeit | Die Postanschrift geht nur an Broker der Kategorie Adresshändler oder an Broker, die ausdrücklich danach fragen. Welches Feld an wen geht, entscheidet eine Stelle im Code. Weder der Code noch die Upstream-Daten kennen bisher eine Broker-Kategorie; in Scheibe 6a ist deshalb kein Broker Adresshändler, und kein Brief nennt eine Postanschrift. Scheibe 6b erkennt Antworten und speichert davon nur Klasse, Zeitpunkt und Hash; einzige Ausnahme seit 0.8.0 ist die eine Adresse, an die ein Broker Anträge schicken lässt, wenn sie auf seiner eigenen Website-Domain liegt (eine Adresse des Brokers, nie einer Person). Die Postanschrift für Broker, die danach fragen, und eine Quelle für die Kategorie Adresshändler kommen mit Scheibe 6c. |
| Auslöser | Zwei Wege zu Entwürfen: abgeleitet für jeden Broker, der für eine Person gilt, so wie Incogni und DeleteMe arbeiten, und ausgelöst durch einen neuen Nachweis (Scheibe 6c). Seit Scheibe 6a werden die Entwürfe ohne Knopf abgeleitet: nach jeder Änderung an einer Person auf der Seite oder in der Kommandozeile, nach jedem Abgleich und einmal in jedem Zyklus, sodass ein Gesetz, das in Kraft tritt, und ein Mindestabstand, der endet, binnen eines Zyklus zählen. Die Knöpfe „Entwürfe anlegen“ und „Alle Entwürfe verwerfen“ aus Scheibe 5 sind weg. Gesendet wird immer erst nach Freigabe, mit Mindestabstand pro Broker von 6 Monaten (183 Tage, über alle Gesetze), wegen Art. 12 Abs. 5 DSGVO („exzessiv“). Der Abstand ist in 6a eine feste Sperre; nur „Erneut senden“ für einen Brief mit unklarer oder abgelehnter Zustellung geht an ihr vorbei. Die nächste Runde entsteht nach Ablauf von selbst als Entwurf. In 6a wartete sie auf Freigabe; seit Scheibe 6b wird sie ohne neue Freigabe fortgesetzt, wenn ihr Stempel (Empfänger, Brieftext, Broker-Teil) dem der vorigen Runde gleicht, die Fortsetzung der Person an ist und der vorige Brief nicht unzustellbar endete. Sonst wartet sie, zählt als „braucht Aufmerksamkeit“, und der Besitzer bekommt eine Benachrichtigung pro wartender Runde. |
| Wiederholung | Fester Baustein: Jede Runde verweist auf die vorige (Datum, Aktenzeichen). Mit jedem Antrag geht ein Widerspruch nach Art. 21 mit, im DSGVO-Brief dazu der Löschgrund Art. 17 Abs. 1 lit. d und die Einschränkung nach Art. 18 bis zur Prüfung. |
| Broker-Liste | Aktualisiert sich selbst aus gary23w/f-ck_data_brokers (MIT), immer alle drei Dateien (`brokers.json`, `more_brokers.json`, `laws.py`) aus demselben Commit. `laws.py` wird nur als Daten gelesen, nie ausgeführt. `brokers.json` enthält die „more“-Liste schon mit; `more_brokers.json` liefert nur die Korrekturen `dead`, `found` und `left_out`. Eigener Kern, kein Wrapper um das Tool. Jeder Abgleich protokolliert hinzugefügt, entfernt, wieder da und geändert; entfernte Einträge bleiben gespeichert. Ein neuer Broker wird gegen die Nachweise geprüft, nicht blind angeschrieben. |
| Fortschritt | Das Dashboard zeigt pro Antrag den Stand: gesendet, beantwortet, Fristen, Eskalation. Gebaut in Scheibe 6b: Die Seite der Person zeigt jeden gesendeten Brief mit Ergebnis, Frist und nächstem Schritt; die Eskalation endet nach einer Erinnerung bei „ohne Ergebnis“, ohne Beschwerde bei der Aufsicht, weil die die Unterschrift der Person bräuchte. Sensoren der Person und Kennzahlen zeigen die Zahlen. |
| Sensoren | Ein Sensor pro Person, vom Nutzer so gewollt statt nur Sensoren der App: Der Haushalt soll den Stand jeder Person sehen. Akzeptierte Folge: Jeder HA-Nutzer sieht Namen und Zahlen jeder Person, auch der Personen anderer HA-Nutzer. Die Ingress-Seite zeigt weiterhin jedem nur seine eigenen Personen. Der Sensor einer Person zählt die Broker, die für ihre Rechtsregionen gelten, nicht Nachweise, damit er ehrlich ist und schon jetzt etwas zeigt. Seit 0.5.0 trägt er außerdem das Attribut `regions`, die Zahl der Rechtsregionen der Person, damit die Dashboard-Karte dieselben drei Zahlen zeigt wie die Seite. Seit Scheibe 6a trägt er den Stand der Anträge in den Attributen `approved` (freigegeben, noch nicht gesendet), `sent` (gesendet) und `needs_attention` (Briefe mit unklarer oder abgelehnter Zustellung); `drafts` behält seinen Namen und bewegt sich jetzt ohne Knopf. Seit Scheibe 6b trägt er außerdem `answered`, `deleted`, `no_data`, `refused`, `undeliverable`, `no_result` und `overdue`, und die Karte zeigt geantwortet und gelöscht. Dazu kommen zehn Kennzahlen als eigene Sensoren mit festem Entity-ID und `state_class`, damit Home Assistant den Verlauf hält; die Zähler sinken nie, auch nicht beim Löschen einer Person. Der Sensor der Person bleibt ohne `state_class`. Der Sensor des Arbeits-Postfachs trägt seit 6a `sending` (`off`, `ready`, `paused`, `blocked`) und `sent_24h`. Die Dashboard-Karte zeigt nichts, was die Sensoren nicht schon zeigen. Kein Sensor, kein Attribut und keine Benachrichtigung zeigt eine Mailadresse, eine Region, einen Broker-Namen oder eine HA-Nutzer-ID. |

## Nachweis-Quellen

Passiv (es gehen keine Daten raus):
1. Postfach-Abgleich: Absender-Domains gegen Broker-Domains, nur Absender und Datum, keine Inhalte. Gebaut in Scheibe 2 (`scan`). Antworten auf eigene Briefe sind kein Nachweis; wie Scheibe 6b sie liest, steht unter „Antworten und Nachfassen“ unten:
   - Gelesen werden der Ordner mit dem Merkmal `\All` (sonst `INBOX`) als Ordnerrolle `main` und der Ordner mit `\Junk` als `junk`. Die Ordner werden nur über ihr Merkmal gewählt, nie über ihren übersetzten Namen, und nur lesend geöffnet. Für den Nachweis werden pro Mail nur UID, Eingangsdatum des Servers und die Kopfzeile `From` geholt; Betreff und Inhalt kommen dafür nie an. Seit Scheibe 6b liest die App zusätzlich Kopfzeilen und, gedeckelt, den Text von Mails, die zu ihren eigenen Briefen gehören (siehe „Antworten und Nachfassen“).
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
| Person | Name, HA-Nutzer (wer sie auf der Seite sieht und ändert; ihren Sensor sehen alle HA-Nutzer), zufälliger Schlüssel für die Entität ihres Sensors |
| Identität | Person, Art (Mail, Postanschrift, Telefon), Wert, bestätigt am, aktuell oder früher |
| Broker | Name, Domains, Kontakt (Mail oder Formular), Kategorie, Regionen, erster Abgleich, letzte Änderung, entfernt in Abgleich |
| Abgleich | Zeitpunkt, Quelle, Commit, Prüfsummen beider Dateien, Parser-Version |
| Änderung | Abgleich, Art, Schlüssel, Typ (hinzugefügt, entfernt, wieder da, geändert), alt → neu je Feld |
| Nachweis | Mailadresse, Broker, Ordnerrolle, Absender-Domain, Art des Treffers (Website-Domain oder Kontaktadresse), erstes und letztes Eingangsdatum; die Stärke wird beim Lesen berechnet |
| Antrag | Person, Broker, Gesetz, Rechtsgrundlage, Regionen, Runde, vorige Runde, Auslöser, Status, Frist, Aktenzeichen. Seit Scheibe 6a: Auslöser abgeleitet, Status Entwurf, freigegeben oder gesendet, höchstens ein offener Antrag (Entwurf oder freigegeben) pro Person, Broker und Gesetz; die Freigabe hält Zeitpunkt, Empfänger und die Prüfsummen von Brieftext und Broker-Teil fest, die der Besitzer gesehen hat. Das Aktenzeichen steht am Brief; die Frist steht seit Scheibe 6b am Ergebnis des Briefs. Seit 6b außerdem: automatisch fortgesetzt ja oder nein, und wann der Besitzer von einer wartenden Runde erfuhr |
| Brief | Person, Broker, Empfänger, Absender, Gesetze, Aktenzeichen, Message-ID, Zustand (wird gesendet, gesendet, unklar, abgelehnt, ersetzt), SMTP-Code bei Ablehnung, Zeitpunkte. Eine Mail pro Person und Broker, die alle freigegebenen Gesetze für diesen Broker abdeckt; bleibt, bis die Person gelöscht wird |
| Angeschriebener Broker | Broker, Zeitpunkt des ersten Briefs; bleibt auch nach dem Löschen der Person, damit Post des Brokers eine Antwort bleibt |
| Antwort (seit 6b) | SHA-256 der Message-ID, Brief, Nachfassen, auf das sie sich bezieht, Klasse, Ordnerrolle, Eingang; nie Betreff, Text oder Absender. Dieselbe Mail ein zweites Mal ändert nichts |
| Übersprungene Mail (seit 6b) | SHA-256 der Message-ID und Eingang einer Broker-Mail, die nur über den Absender zu einem Brief passte, während mehrere Briefe an diesen Broker offen waren; sie bleibt für immer ohne Brief |
| Ergebnis (seit 6b) | Brief, Zustand, Frist, verlängert ja oder nein, Zeitpunkte von Einspruch und Erinnerung, je Kennzahl ein Merker, dass der Brief sie schon erhöht hat |
| Nachfassen (seit 6b) | Brief, Art (Erinnerung, Einspruch, Neuversand), Zustand (wartet, wird gesendet, gesendet, unklar, abgelehnt), eigene Message-ID, Zeitpunkte; jede Art höchstens einmal pro Brief |
| Kennzahl (seit 6b) | Name und Wert eines Zählers; ohne Person und ohne Brief, damit er beim Löschen einer Person bleibt |
| Fortsetzung (seit 6b) | an der Person: ob ihre letzte Freigabe in Nachfassen und spätere Runden weiterträgt |
| Bestätigungscode | Mailadresse, Zustand (wartet, gesendet), HMAC des Codes, Ablauf, übrige Versuche; der Code selbst steht nie in der Datenbank |
| Versandprotokoll | Art (Code oder Brief), Zeitpunkt, bei Codes der HA-Nutzer und die Prüfsumme der Adresse; daraus Tagesbudget und Code-Grenzen. Dazu eine Versandpause mit Ende und Grund |
| Gemeldeter Broker | Person oder Arbeits-Postfach, Broker, Zeitpunkt der Benachrichtigung; was hier steht, wird nie wieder gemeldet |
| Ereignis | Antrag, Zeitpunkt, Art |
| Herkunft | Broker A hat die Daten von Broker B, laut Auskunft nach Art. 15 |

Ein Nachweis aus dem Postfach-Scan gehört zu einer Mailadresse, vorerst der des Arbeits-Postfachs, nicht zu einer Person. Personen erreicht er nur über eine bestätigte Mailadresse der Person, aktuell oder früher, nie über die Adresse des Arbeits-Postfachs. Das Arbeits-Postfach ist ein gemeinsames Sendepostfach für alle und gehört keiner Person; seine Nachweise zeigt der Sensor des Arbeits-Postfachs. Wird ein Broker upstream entfernt, bleibt sein Nachweis gespeichert und wird als nicht mehr gelistet angezeigt.

Status eines Antrags (nur diese Übergänge sind erlaubt). Bis „gesendet“ gebaut seit Scheibe 6a:

```
Entwurf → freigegeben       nur durch die Freigabe des Besitzers auf der Seite
freigegeben → Entwurf       Freigabe zurückgenommen, oder beim Senden nicht mehr sendbar
                            oder anders als gesehen (Name, bestätigte Adressen, Gesetzestext, Broker)
freigegeben → gesendet      der Mailserver hat den Brief angenommen
Entwurf → (gelöscht)        Broker oder Gesetz gilt nicht mehr
```

Zustand eines Briefs:

```
wird gesendet → gesendet    Mailserver hat angenommen
wird gesendet → unklar      Verbindung nach der Übergabe abgebrochen, oder Neustart währenddessen
wird gesendet → abgelehnt   Mailserver lehnt Empfänger oder Inhalt ab
wird gesendet → (gelöscht)  Fehler vor der Übergabe: nichts ging hinaus, die Anträge werden neu vergeben
unklar | abgelehnt → ersetzt  „Erneut senden“; ein neuer Brief mit neuem Aktenzeichen
```

Ein Brief, der gesendet ist, unklar ist oder gerade gesendet wird, sperrt den Broker für die Person 183 Tage lang.

Ergebnis eines übergebenen Briefs, gebaut seit Scheibe 6b. Es steht neben dem Zustand des Briefs und ersetzt den früheren Plan „Eingang bestätigt → Ergebnis; ohne Antwort Erinnerung → letzte Frist → Beschwerde“:

```
wartet → Eingang bestätigt        Eingangsbestätigung oder automatische Antwort (Auto-Submitted: auto-replied)
wartet | Eingang bestätigt → geantwortet          Antwort, bei der die Regeln unsicher sind
wartet | Eingang bestätigt | geantwortet → verlängert   Verlängerung vor Ablauf der Frist; die Frist rückt einmal
wartet | Eingang bestätigt | geantwortet | verlängert → Formular/Ausweis verlangt   ein Mensch verlangt Formular oder Ausweis
Formular/Ausweis verlangt → Einspruch gesendet    der Einspruch ging hinaus
Einspruch gesendet → abgelehnt    ein Mensch verlangt es frühestens 24 Stunden danach erneut, und die Frist ist abgelaufen
wartet | Eingang bestätigt | geantwortet | verlängert → abgelehnt   der Broker lehnt ab
wartet | Eingang bestätigt | geantwortet | verlängert | Einspruch gesendet → erinnert
                                  Frist und ein Kulanztag vorbei (nach Einspruch frühestens 14 Tage),
                                  ein Scan aller Ordner nach diesem Zeitpunkt gelang, die Erinnerung ging hinaus
erinnert → ohne Ergebnis          14 Tage nach der Erinnerung ohne Erfolg; hier endet die Kette
wartet → unzustellbar, Neuversand folgt   harter Bounce, der vorübergehen kann (nicht 5.1.x)
unzustellbar, Neuversand folgt → wartet   der Neuversand ging hinaus, 24 Stunden nach dem Bounce
wartet → unzustellbar             Bounce mit 5.1.x (Adresse gibt es nicht)
unzustellbar, Neuversand folgt → unzustellbar   Bounce des Neuversands, Mailserver lehnt ihn ab,
                                  oder der Stempel der Freigabe hat sich geändert
jedes nicht endgültige → gelöscht | keine Daten   Erfolg
ohne Ergebnis | abgelehnt | unzustellbar | abgelöst → gelöscht | keine Daten   später Erfolg, sendet nichts
jedes nicht endgültige → abgelöst der Brief der nächsten Runde an diesen Broker wurde übergeben;
                                  sein vorgemerktes Nachfassen wird gelöscht
```

Gelöscht und keine Daten sind Erfolg und ändern sich nie mehr. Abgelehnt, ohne Ergebnis, unzustellbar und abgelöst sind endgültig. Eine Antwort bewegt ein Ergebnis nur vorwärts. Eine Beschwerde bei der Aufsicht nach „ohne Ergebnis“ gibt es nicht; sie bräuchte die Unterschrift der Person und ist für eine spätere Scheibe vorgemerkt.

## Antworten und Nachfassen

Gebaut in Scheibe 6b (Version 0.7.0). Was die App im Einzelnen tut, steht in der Dokumentation der App (`DOCS.md`, Abschnitt „Replies and follow-ups“).

- **Finden:** In jedem Scan sucht die App auf dem Server nach Mail zu ihren offenen Briefen: über `In-Reply-To` und `References` mit ihren Message-IDs, über `DBS-` und das Aktenzeichen im Betreff und, für Bounces, über Mail von `mailer-daemon`, deren Text eine ihrer Message-IDs enthält. Im Hauptordner zählt auch der Absender allein, wenn genau ein nicht endgültiger Brief an diesen Broker offen ist, die Mail danach kam und keine Massen-Mail ist. Eigene Mails sind nie eine Antwort.
- **Lesen:** Von jeder solchen Mail nur einige Kopfzeilen und die Struktur. Von einer Unzustellbarkeitsmeldung, die die Suche fand, Status und zurückgesandte Kopfzeilen, weil erst die zurückgesandte Message-ID den Brief nennt. Text nur, wenn die Mail zu einem Brief gehört, höchstens 16 KiB des ersten Textteils, nie ein Anhang. Das Postfach bleibt unverändert.
- **Speichern:** nur SHA-256 der Message-ID, Brief, Klasse, Ordnerrolle und Eingang; für eine Mail, die nur über den Absender passte, während mehrere Briefe offen waren, nur SHA-256 und Eingang. Betreff, Text, Absender und Zitate stehen nur während des Scans im Speicher.
- **Klassen:** feste deutsche und englische Regeln in fester Reihenfolge (Bounce, automatische Antwort höchstens Eingang oder keine Daten, abgelehnt, Formular oder Ausweis, Verlängerung, keine Daten, gelöscht, Eingang, sonst beantwortet). Zitate und die eigenen Sätze der App werden vorher entfernt; „gelöscht“ braucht Vergangenheit ohne Verneinung oder Bedingung davor. Im Zweifel beantwortet. Eine gespeicherte Klasse bleibt, auch wenn spätere Regeln anders entschieden.
- **Fristen:** DSGVO ein Monat nach der EDPB-Regel, verlängert bis drei Monate; CCPA 45 Tage, verlängert 90; andere Gesetze die Tage der Gesetzestabelle, verlängert das Doppelte; die späteste, Wochenende auf Montag; keine Feiertage.
- **Nachfassen:** Erinnerung, Einspruch und Neuversand, jede Art höchstens einmal pro Brief, nur nach einem gelungenen Scan aller Ordner vorgemerkt, gesendet vor neuen Briefen im selben Tageslimit. Nie als Antwort auf automatische oder Massen-Mail, außer dem Neuversand nach einem Bounce. Die App klickt nie einen Link und schickt nie einen Ausweis.
- **Freigabe zurücknehmen** schaltet die Fortsetzung aus: kein Nachfassen und keine spätere Runde bis zur nächsten Freigabe. Die Ergebnisse laufen auf ihren Zeitgebern weiter.

## Scheiben

Jede Scheibe endet in einem prüfbaren Zustand.

| # | Scheibe | Prüfbar durch |
|---|---|---|
| 1 | Datenmodell (Broker, Person, Identität) und Broker-Abgleich in SQLite | Anzahl Broker und Änderungsprotokoll stimmen |
| 1b | Rechtsregionen pro Person, Gesetzestabelle aus Upstream, welche Broker mit welcher Rechtsgrundlage gelten | Nur-Gesetzes-Änderung wird übernommen; Person in `eu` und `california` bekommt GDPR und CCPA |
| 2 | Postfach-Scan, nur lesend (gebaut: `scan`, `evidence list`) | Test gegen nachgebauten IMAP-Server findet eine bekannte Broker-Mail |
| 3 | App aus der Vorlage `home-assistant/apps-example`, lokal unter `local_apps` (gebaut: `serve`). Dauerbetrieb ohne Oberfläche: ein Zyklus aus Broker-Abgleich und Postfach-Scan beim Start und danach alle `interval_hours` Stunden (1 bis 168, also mindestens wöchentlich, weil Gmail Spam nach 30 Tagen löscht), ein Statusblock pro Zyklus im Log | App startet in HA; Docker-Smoke-Lauf gegen nachgebaute TLS-Server auf dem Entwicklungsrechner |
| 4 | Ingress-Oberfläche: Postfach einrichten (Verbindungstest), Personen pro HA-Nutzer (gebaut: Seite in der Seitenleiste für jeden HA-Nutzer). „Postfach einrichten“ heißt dabei: Die Seite zeigt, ob ein Postfach eingerichtet ist, und testet die Verbindung; die Einstellungen selbst stehen im Tab „Konfiguration“ der App | Personen sind nur für ihren HA-Nutzer sichtbar: erfüllt innerhalb der Oberfläche, belegt durch Tests und den Docker-Smoke-Lauf mit zwei Nutzern; die Prüfung mit zwei echten HA-Nutzern macht ein Mensch nach [installation.md](installation.md). Grenze: Das gilt nicht gegenüber HA-Admins (Backups, Terminal mit der Kommandozeile) und nicht gegenüber Skripten auf dem Origin von Home Assistant, etwa einer anderen Ingress-App oder einer eigenen Karte |
| 5 | Sensoren und Handy-Benachrichtigungen über die Core-API, auf den Ergebnissen der Zyklen aus Scheibe 3, und Antrags-Entwürfe von Hand (gebaut: ein Sensor pro Person, ein Sensor des Arbeits-Postfachs, Option `notify_entity`, Knopf **Entwürfe anlegen** auf der Seite der Person; den Knopf ersetzt seit Scheibe 6a die Ableitung ohne Knopf). Ein Sensor pro Person, so entschieden: Jeder HA-Nutzer sieht Namen und Zahlen jeder Person, auch der Personen anderer HA-Nutzer, und das ist akzeptiert | Sensor „<Name>: zutreffende Broker“ zeigt die Zahl der Broker, die für die Regionen der Person gelten; der Knopf **Entwürfe anlegen** auf der Seite der Person legt Entwürfe an, und ihre Zahl steht im Attribut `drafts`; belegt durch Tests und den Docker-Smoke-Lauf gegen ein nachgebautes Home Assistant, in Home Assistant geprüft von einem Menschen nach [installation.md](installation.md) |
| 6a | Versand nach Freigabe (gebaut, Version 0.6.0): Entwürfe werden ohne Knopf abgeleitet; Bestätigungscode per Mail für Mailadressen; die Seite der Person zeigt den Brief je Gesetz mit Name und bestätigten Adressen und die Broker, an die er geht; eine Freigabe pro Person mit Häkchen deckt genau das Gesehene ab; ein Versender schickt Codes und Briefe über SMTP aus dem Arbeits-Postfach, mit Pause zwischen zwei Mails und Tageslimit, und hält Aktenzeichen, Message-ID, Empfänger und Zeit jedes Briefs fest; Zurücknehmen und erneutes Senden; Mail eines Brokers nach dem ersten Brief an ihn ist eine Antwort, kein Nachweis: Sie erhöht weder den Sensor des Arbeits-Postfachs noch löst sie eine Benachrichtigung oder einen Entwurf aus, sonst schaukeln sich Anträge und Antworten auf; Stand der Anträge auf dem Sensor der Person (freigegeben, gesendet, Zustellung unklar oder abgelehnt) und auf der Dashboard-Karte; Umbenennen und Namensregel; nur EU und USA (siehe Erstausbau) | Tests und Docker-Smoke-Lauf gegen einen nachgebauten SMTP-Server mit TLS; Ende-zu-Ende-Prüfung mit dem echten Gmail-Konto durch einen Menschen nach [installation.md](installation.md), Schritt 9 |
| 6b | Antworten, Ergebnisse und Nachfassen (gebaut, Version 0.7.0): Antworten auf eigene Briefe erkennen (über Message-ID, Aktenzeichen, Bounce und Absender), nur den abgeleiteten Stand speichern; Ergebnis und Frist jedes Briefs nach der Zustandsmaschine oben; Erinnerung, Einspruch und ein Neuversand ohne Besitzer; die Kette endet bei „ohne Ergebnis“; Fortsetzung der Freigabe in spätere Runden; geantwortet, gelöscht und weitere Zahlen auf dem Sensor der Person und der Karte; Kennzahlen mit Verlauf; neuer Schluss des Briefs | Tests mit nachgebautem IMAP- und SMTP-Server, Docker-Smoke-Lauf mit einer Antwort; Prüfung mit dem echten Gmail-Konto durch einen Menschen nach [installation.md](installation.md), Schritt 10 |
| 6c | Entwürfe, die ein neuer Nachweis für eine Person auslöst; Postanschrift und Vollmacht für Broker, die danach fragen; eine Quelle für die Broker-Kategorie Adresshändler | Tests; Prüfung mit dem echten Gmail-Konto |
| 7 | Ausbau: Alias-Leaks, monatlicher Modus, Herkunftsketten, ggf. Integration | je Baustein |

## Vorgaben aus der offiziellen App-Doku

Quelle: https://contributors.home-assistant.io/apps/

- Basis-Image `ghcr.io/home-assistant/base-python` mit fester Version, nur `amd64`.
- Daten unter `/data` (sind in HA-Backups enthalten), Caches per `backup_exclude` ausnehmen. Das greift erst, sobald es Caches gibt; Scheibe 3 schreibt nur die Datenbank und schließt sie zwischen zwei Zyklen, damit ein Backup im laufenden Betrieb eine ruhende Datei kopiert; seit Scheibe 4 schließt auch jede Anfrage der Oberfläche sie wieder.
- Ingress: nur Anfragen von `172.30.32.2` annehmen, relative URLs, `homeassistant: "2026.12.0"` für `X-Forwarded-Prefix`.
- Ziel Sicherheitsstufe 8: Basis 5, eigenes AppArmor-Profil +1, und +2 dafür, wie die App erreichbar ist. In Scheibe 3 kamen die +2 daher, dass nichts offen war (kein Ingress, kein Port, kein Host-Netzwerk); seit Scheibe 4 kommen sie von Ingress (`ingress: true`, weiterhin kein Port und kein Host-Netzwerk). Seit Scheibe 5 hat die App `homeassistant_api: true`; die Sicherheitsstufe zählt das nicht und bleibt 8. Diese Berechtigung gibt der App Administrator-Zugriff auf Home Assistant; die Dokumentation der App sagt das. Die App nutzt sie nur für ihre eigenen Sensoren, die Benachrichtigung und seit 0.5.0 ihre Dashboard-Ressource (über die WebSocket-API, dazu `persistent_notification.create`, wenn die Dashboards YAML-Ressourcen nutzen); die Ingress-Seite spricht nie mit Home Assistant. Die App hat keinen `map`-Eintrag und liest und schreibt nichts im Konfigurationsordner von Home Assistant. Der Versand über SMTP seit 0.6.0 braucht keine neue Berechtigung: Das AppArmor-Profil erlaubt schon jede TCP-Verbindung, und die Stufe soll 8 bleiben; das prüft ein Mensch nach [installation.md](installation.md).
- Optionen nur für Grundeinstellungen (Typ `password` für das App-Passwort). Personen und Adressen liegen in der eigenen Datenbank.

## Geheimnisse

Das App-Passwort des Arbeits-Postfachs muss im Klartext an Gmail gehen. Es lässt sich nicht hashen. Selbst verschlüsseln bringt nichts, weil der Schlüssel daneben auf derselben Platte läge. Der Schutz kommt aus fünf Regeln, dazu eine sechste für den Zugangsschlüssel zu Home Assistant:

1. **Kleiner Schaden:** eigenes Konto nur für Broker-Post, App-Passwort statt Hauptpasswort, Zwei-Faktor an. Wenn es leakt, wird es im Google-Konto widerrufen und neu erzeugt.
2. **Eine Kopie:** Das Passwort liegt nur in den App-Optionen (`/data/options.json`, Typ `password`). Es steht nie in der Datenbank, in Logs, in Fehlermeldungen oder im Repo. Seit Scheibe 2 belegen Tests das auf jedem Ausgang mit einem erfundenen Prüf-Passwort: nicht in Ausgabe, Fehlermeldung, Ausnahme-Kette oder Datenbankdatei (auch `-wal` und `-shm`). Seit Scheibe 3 auch auf jedem Weg von `serve` und im Docker-Smoke-Lauf: nicht im Log und in keiner Datei unter `/data` außer `options.json`. Seit Scheibe 4 auch für die Oberfläche und den Verbindungstest: in keiner Antwort und keinem Header. Seit Scheibe 5 auch für alles, was an Home Assistant geht: in keinem Sensor, keinem Attribut, keiner Benachrichtigung und keiner Anfrage an Core. Seit Scheibe 6a auch für den Versand: Das Passwort geht nur in die Anmeldung beim SMTP-Server, nie in eine Mail, und ein Bestätigungscode steht nur in seiner Mail und im Formular, in das der Besitzer ihn eingibt, nie im Log, in der Datenbank oder in einem Sensor. Der Startbefehl des Containers liest die Optionen nicht, das Passwort wird also nie Argument oder Umgebungsvariable.
3. **Backups verschlüsselt:** HA-Backups enthalten die Optionen. Den Backup-Schlüssel im Passwortmanager ablegen.
4. **Host abgesichert:** Wer root auf Proxmox oder der HA-VM hat, kann die Optionen lesen. Deshalb SSH nur mit Schlüssel und Zwei-Faktor für HA-Admins.
5. **Nicht sichtbar:** Der Tab „Konfiguration“ zeigt das Feld maskiert (im YAML-Modus sieht ein HA-Admin es im Klartext). Die eigene Oberfläche bekommt das Passwort nie und zeigt weder Passwort noch Benutzer noch Adresse des Postfachs, das Dashboard auch nicht.
6. **Token nur im Speicher:** Den `SUPERVISOR_TOKEN` gibt der Supervisor der App als Umgebungsvariable. Die App liest ihn einmal beim Start und schickt ihn nur an Core, an genau zwei Stellen: in der Kopfzeile `Authorization` der REST-Aufrufe und, seit 0.5.0, in der Nachricht `auth`, die jede WebSocket-Verbindung eröffnet. Er steht nie in einer Log-Zeile, der Datenbank, einem Sensor, einem Attribut, einer Benachrichtigung, einer Antwort der Oberfläche, der Dashboard-Karte, der URL ihrer Ressource, einem Test oder im Repo; Tests und der Docker-Smoke-Lauf belegen das mit einem erfundenen Prüf-Token. Ohne Token laufen Zyklen und Oberfläche ohne Sensoren, Benachrichtigungen und Dashboard-Karte, und das Log sagt das einmal.

Später optional: OAuth statt App-Passwort. Das Token ist genauso ein Geheimnis auf der Platte und lohnt sich nur, wenn ein Hotmail-Postfach gescannt werden soll.

## Rücknehmbare Entscheidungen aus Scheibe 4

Diese Punkte wurden beim Bau von Scheibe 4 ohne Rückfrage entschieden. Jeder lässt sich zurücknehmen.

| Entscheidung | Alternative |
|---|---|
| Die Seite sieht jeder HA-Nutzer, nicht nur Admins (`panel_admin: false`). Familienmitglieder ohne Admin-Rechte sind der Grund für Personen pro Nutzer. | Seite nur für Admins; dann bleibt die Trennung für Nicht-Admins ungeprüft. |
| Das Postfach wird im Tab „Konfiguration“ eingerichtet; die Seite zeigt nur, ob eines eingerichtet ist, mit Server und Port, und bietet den Verbindungstest. So bekommt die Seite das Passwort nie. | Optionen über die Supervisor-API schreiben; dann liefe das Passwort durch ein Formular der Seite. |
| Die Bestätigung per Code kommt mit Scheibe 6. Bis dahin ist jede Mailadresse aus der Oberfläche „unbestätigt – noch nicht geschützt“, und eine Person hat nur unbestätigte Mailadressen. Die Regel „mindestens eine bestätigte Mailadresse“ gilt bis dahin als „mindestens eine aktuelle Mailadresse“. Erledigt mit Scheibe 6a. | Versand über SMTP aus dem Arbeits-Postfach schon jetzt; das zieht den Versand vor. |
| Scheibe 6 schickt keinen Antrag für eine unbestätigte Adresse, für eine Person ohne HA-Nutzer und für eine Person, deren HA-Nutzer nicht mehr existiert. Scheibe 6a engt den letzten Teil ein: Die REST-API von Core kann keine Nutzer auflisten, also gilt die Freigabe als Beleg, dass der HA-Nutzer damals existierte. Freigegebene Anträge einer Person, deren HA-Nutzer später gelöscht wird, gehen weiter hinaus, bis ein Admin die Person löscht; die Dokumentation der App sagt das. | – |
| Die Auswahl der Regionen zeigt jeden Ort aus Upstream; Orte außerhalb von EU und USA tragen den Hinweis „noch keine Anträge (Erstausbau EU/USA)“. Zum Erstausbau zählen `eu` und die Orte aus Upstreams `US_PLACES`. | Nur Orte des Erstausbaus zur Wahl stellen. |
| Status und Verbindungstest nutzen die Einstellungen vom letzten Start der App; einen Hinweis „seit dem Start geändert“ gibt es nicht. | Prüfsumme der Optionsdatei vergleichen und den Hinweis zeigen. |
| Ein Formular nach einem Neustart der App wird nicht wiederhergestellt: Die Seite bittet, neu zu laden und erneut zu senden, die Eingaben sind weg. | Eingaben wiederherstellen; dafür bräuchte es eine Schlüssel-ID, die ein Angreifer erfinden kann. |
| Die Seite zeigt keinen Hinweis auf eine Adresse, die auch eine andere Person hat. Kommt er, zählt er nur Personen desselben HA-Nutzers, denn eine Zahl über alle Nutzer verrät Nutzer A, was Nutzer B speichert. | – |
| Texte und Knöpfe erreichen einen Kontrast von 4,5:1 und weichen deshalb leicht vom Primärton von Home Assistant ab. | HA-Primärton unverändert übernehmen. |
| Zwischen zwei Anfragen der Seite gibt es, wie zwischen zwei Zyklen, keine `-wal`-Datei. Hält ein Zyklus gerade noch eine Verbindung offen, entfernt deren Schließen die Datei. | – |

## Rücknehmbare Entscheidungen aus Scheibe 5

Diese Punkte wurden beim Planen von Scheibe 5 als Annahmen festgelegt, zusätzlich zu den Entscheidungen des Nutzers oben. Jeder lässt sich zurücknehmen.

| Entscheidung | Alternative |
|---|---|
| Aus „X Broker haben dich“ wird „<Name>: zutreffende Broker“: Ein Broker, der gilt, ist kein Broker, der nachweislich Daten hat, und der Name darf keinen Nachweis behaupten. | Zahl der Broker mit Nachweis; die bleibt 0, bis es eine Nachweis-Quelle pro Person gibt. |
| Ein Entwurf ist eine Zeile pro Broker und Gesetz, ohne Text. Ein Druck deckt jeden Broker ab, der gilt, nach der Grundannahme „der Antrag selbst ist der Scan“, nicht nur Broker mit Nachweis, den noch keine Person hat. Seit Scheibe 6a gibt es keinen Druck mehr: Die Entwürfe werden abgeleitet, und den Brieftext zeigt die Seite aus der Vorlage, ohne ihn zu speichern. | Nur Broker mit Nachweis; Brieftext schon im Entwurf. |
| Plattform-Konten und Firmendaten bekommen keinen Entwurf; ein Antrag an sie ist eine Sache des Kontos oder der Firma. | Auch für sie Entwürfe anlegen. |
| Entwürfe gibt es auch für eine Person mit nur unbestätigten Adressen; was gesendet werden darf, entscheidet Scheibe 6 (seit 6a bei der Freigabe und noch einmal direkt vor dem Senden). | Entwürfe erst nach Bestätigung. |
| Eine Notify-Entität dient dem ganzen Haushalt. In einer Zeile für eine Person steht ihr Name; das deckt die Entscheidung zur Sichtbarkeit der Sensoren. | Benachrichtigung pro HA-Nutzer über die Companion-App der jeweiligen HA-Person. |
| Nachweise aus der Zeit vor Scheibe 5 gelten beim Update als gemeldet, damit das Update still bleibt. | Beim Update einmal alles melden. |
| Personen ohne HA-Nutzer (Kommandozeile) bekommen auch einen Sensor, weil jeder HA-Nutzer ohnehin alle Personen-Sensoren sieht. | Kein Sensor ohne HA-Nutzer. |
| Alle 30 Sekunden fragt die App einen Sensor ab; das reicht, damit Sensoren nach einem Neustart von Home Assistant binnen einer Minute zurück sind, und kostet nur eine kleine Anfrage. | Kürzerer Takt, oder auf einen Ereignis-Strom von Home Assistant hören. |
| In dieser Scheibe betrifft jede Benachrichtigung das Arbeits-Postfach und dient nur zur Information. Zeilen pro Person in der Benachrichtigung und Einträge pro Person in der Liste gemeldeter Broker sind trotzdem gebaut: derselbe Code, und das Löschen mit der Person muss stehen, bevor es Nachweise pro Person gibt. | Nur das Arbeits-Postfach bauen und die Personen in Scheibe 6 ergänzen. |
| Vor jeder Benachrichtigung liest die App den Zustand der Notify-Entität, weil `notify.send_message` für eine Entität, die es nicht gibt, vermutlich trotzdem Erfolg meldet. Das ist aus dem Code von Core nicht bestätigt; die Prüfung schadet nicht, falls Core einen Fehler meldet. | Ohne Vorab-Prüfung senden. |
| Eine Benachrichtigung, die die Companion-App per lokalem Push im WLAN zu Hause verloren hat, meldet Core nicht als Fehler und gilt als gesendet. Der Sensor zeigt die Zahl trotzdem. | – |

Diese Annahmen bestätigt erst Home Assistant, geprüft von einem Menschen nach [installation.md](installation.md):

- Zustände, die die App über `POST /api/states` schreibt, verschwinden bei einem Neustart von Core, und der Proxy des Supervisors antwortet mit 502, bis Core läuft. Das stammt aus dem Code von Core und Supervisor, nicht aus ihrer Dokumentation; der Docker-Smoke-Lauf prüft die Seite der App.
- `notify.send_message` mit der Notify-Entität der Companion-App erreicht das Telefon in der Version von Home Assistant, die die App verlangt (2026.12.0).
- AppArmor erlaubt die Verbindung zu `supervisor` mit der bestehenden Regel `network inet stream`; die Installationsanleitung behält die Schritte für den Beschwerde-Modus.

## Entscheidungen zur Dashboard-Karte (0.5.0)

Diese Punkte hat der Nutzer beim Planen der Dashboard-Karte entschieden oder als Annahme mitgetragen. Jeder lässt sich zurücknehmen.

| Entscheidung | Alternative |
|---|---|
| Die App bleibt eine Home-Assistant-App und bringt die Karte selbst mit: keine eigene Integration über HACS, kein zweites Paket, kein MQTT. Damit ist die Frage nach Discovery über eine HACS-Integration erledigt. | Eigene Integration über HACS; MQTT-Discovery über die Mosquitto-App (geplant, aber geparkt). |
| Die Karte wird als `data:`-URL angemeldet, die das ganze Modul enthält. Die App braucht keinen Zugriff auf den Konfigurationsordner; die URL ändert sich mit jedem neuen Modul, ein Neuladen des Browsers holt also immer die aktuelle Karte. | Rückfallweg, nicht gebaut: die Datei in den Ordner `www` von Home Assistant kopieren und als `/local/databroker_shield/databroker-shield-card.js?v=<hash>` anmelden. Das braucht eine `map` des Konfigurationsordners mit Schreibrecht, AppArmor-Regeln dafür und einen Neustart von Core, nachdem `www` angelegt wurde. Zu nehmen, falls ein echtes Frontend, die Companion-App oder eine Content-Security-Policy (etwa eines Reverse Proxys) `data:`-Module ablehnt. |
| Die Option `dashboard_card` ist standardmäßig an; das Update auf 0.5.0 legt die Ressource ohne weiteren Klick an, und das Änderungsprotokoll sagt das. Ausschalten entfernt die Ressource beim nächsten Start. | Option, die man erst einschalten muss. |
| Mit YAML-Ressourcen legt die App nichts an. Sie schreibt eine Log-Zeile und eine Benachrichtigung mit den zwei Auswegen: Ressourcen auf die Verwaltung über die Oberfläche umstellen oder die Option ausschalten. Einen Weg ohne Zutun gibt es nicht, denn die URL ist über 20.000 Zeichen lang und lässt sich nicht aus einer Benachrichtigung übernehmen. | Die Karte zusätzlich als Datei ausliefern (Rückfallweg oben), damit Haushalte mit YAML-Ressourcen sie selbst eintragen. |
| Eine Benachrichtigung gibt es nur, wo Core sie annehmen kann und der Nutzer handeln muss, also im YAML-Fall. Im abgesicherten Modus und ohne Antwort von Core wartet die App still und versucht es alle 30 Sekunden neu. | Eine Benachrichtigung für jeden nicht abgeschlossenen Fall. |
| Die Karte liest nur die Sensoren und öffnet die Seite. | Knöpfe für Aktionen auf der Karte; dafür fehlt der Karte der HA-Nutzer. |
| Der Sensor einer Person bekommt das Attribut `regions`, damit die Karte dieselben drei Zahlen zeigt wie die Seite. | Karte mit zwei Zahlen, Sensoren wie in 0.4.0. |
| Die Karte ist nur deutsch, wie die Seite und die Namen der Sensoren. | Text nach der Sprache von Home Assistant (`hass.language`). |
| Beim Deinstallieren bleibt die Ressource stehen, weil es dafür keinen Haken gibt. Die Dokumentation sagt, vorher die Option auszuschalten, und wie man die Ressource von Hand löscht. Eine von Hand gelöschte Ressource kommt beim nächsten Start wieder, solange die Option an ist. | – |
| Die App liest `dashboard_card` wie jede Option nur beim Start. | Die Option im Betrieb beobachten. |
| Zwei Installationen der App an einem Home Assistant, etwa ein lokaler Build neben der Store-Fassung, teilen sich die eine Ressource; der spätere Start gewinnt. | Eine Ressource pro Slug. |
| Die App erreicht Core weiter über TCP mit dem Token, nicht über den Unix-Socket des Supervisors (`SUPERVISOR_SOCKET`). | Umstellen, sobald der Supervisor das TCP-Token für `/core/websocket` oder `/core/api` abkündigt; das träfe auch die Sensoren. |

Diese Annahmen bestätigt erst Home Assistant, geprüft von einem Menschen nach [installation.md](installation.md), Schritt 8:

- Das Frontend im Browser und die Companion-App laden die Karte als `data:`-Modul. Belegt ist das bisher mit einem lokalen Browser-Test; die eigene Home-Assistant-Installation sendet keine Content-Security-Policy.
- Die Sicherheitsstufe bleibt 8, weil sie weder `homeassistant_api` noch die WebSocket-API zählt.
- Ob **Panel öffnen** die Seite (`/app/<slug>`) auch für HA-Nutzer öffnet, die keine Administratoren sind. Die Seite ist mit `panel_admin: false` für sie freigegeben; der Weg über die Karte ist für sie nicht geprüft.

## Rücknehmbare Entscheidungen aus Scheibe 6a (0.6.0)

Der Nutzer hat die Vorgaben aller offenen Fragen beim Planen von Scheibe 6a übernommen („Ja, 6a bauen“, 18.12.2026). Dazu kommen die Annahmen des Plans. Jede Zeile lässt sich zurücknehmen.

| Entscheidung | Alternative |
|---|---|
| Der Brief spricht in der ersten Person für die Person und nennt das Arbeits-Postfach als die Adresse, die sie für diesen Schriftverkehr gewählt hat; seit 0.8.3 bittet er, nicht an die genannten Adressen der Person zu schreiben, und bietet dort keine Prüfung mehr an. Ein Broker kann das Postfach trotzdem als Vertreter sehen und eine Vollmacht verlangen (EDPB-Leitlinien; CCPA §7063; die meisten anderen US-Gesetze lassen Vertreter nur widersprechen). | Offener Vertreterbrief mit unterschriebener Vollmacht. |
| Die Code-Mail ist die Einwilligung der Person: Ihr fester Text sagt, dass das Arbeits-Postfach des Haushalts in ihrem Namen Datenschutzanfragen schickt, und wer den Code weitergibt, stimmt zu. Der Zeitpunkt der Bestätigung ist der Zeitpunkt der Einwilligung. | Eigene Einwilligung, getrennt vom Code. |
| Ein Brief nennt Name und bestätigte Mailadressen der Person, aktuelle und frühere, sonst nichts: keine Telefonnummer, keine Postanschrift. | Telefonnummer und Postanschrift mitschicken. |
| Eine Freigabe deckt alle sendbaren Entwürfe einer Person auf einmal ab, genau so, wie die Seite sie zeigte. Entwürfe, die später entstehen, warten auf die nächste Freigabe. Seit Scheibe 6b gilt das nur noch für neue Broker: Die nächste Runde eines Brokers mit gleichem Stempel setzt die Freigabe fort (siehe „Entscheidungen aus Scheibe 6b“). | Freigabe pro Gesetz oder pro Broker. Eine Freigabe, die auch künftige Entwürfe abdeckt, ist ausgeschlossen. |
| Der Mindestabstand von 6 Monaten (183 Tage) ist eine feste Sperre; nur „Erneut senden“ für einen Brief mit unklarer oder abgelehnter Zustellung geht an ihr vorbei. | Warnung mit Möglichkeit, trotzdem zu senden. |
| Ein Brief mit unklarer Zustellung wird nie von selbst wiederholt; der Besitzer sendet ihn erneut oder nimmt die Freigabe zurück. Ein zurückgenommener unklarer Brief zählt weiter für den Mindestabstand. | Nach 24 Stunden von selbst erneut senden und ein Doppel in Kauf nehmen. |
| Tageslimit `daily_send_limit`, Vorgabe 100, erlaubt 1 bis 450, davon bis zu 5 Mails für Codes (bei einem Limit unter 10 die Hälfte, abgerundet), höchstens 20 Codes am Tag; zwischen zwei Mails 60 bis 120 Sekunden. Gmail erlaubt einem Verbraucherkonto 500 Mails am Tag; Google nennt keinen Wert pro Minute. | Höheres Limit, kürzere Pausen. |
| Die Prüfung mit dem echten Gmail-Konto geht in Stufen, jede erst nach ausdrücklicher Entscheidung des Nutzers: Verbindungstest mit SMTP, ein Code an die eigene Adresse, dann ein erster Stapel mit `daily_send_limit` 3. | Gleich mit dem vollen Limit starten. |
| Der Sensor der Person behält Zustand und `drafts`; der Fortschritt kommt in die neuen Attribute `approved`, `sent` und `needs_attention`, damit Kachel-Karten weiter funktionieren. | `drafts` umbenennen, damit der Name „wartet auf Freigabe“ sagt. |
| Für Kalifornien gehen die CCPA-Briefe per Mail; die Dokumentation weist auf DROP hin, wo sich Einwohner selbst eintragen. | Nur auf DROP verweisen. |
| Ein Name, den ein Brief nicht nennen kann, wird beim Anlegen (Seite und Kommandozeile) und beim Umbenennen abgelehnt; die Seite bekommt ein Formular zum Umbenennen. Ältere Namen bleiben bis zum Umbenennen; ihre Entwürfe sind solange nicht sendbar. | Hinweis, die Person zu löschen und neu anzulegen; das verliert die bestätigten Adressen. |
| Ändern sich nach der Freigabe Name oder bestätigte Adressen der Person, Gesetzestext oder Broker, geht der freigegebene Antrag beim Senden zurück in den Entwurf und wartet auf eine neue Freigabe. Eine zweite bestätigte Adresse mitten in einem Stapel kostet also einen Klick mehr. | Nur Empfänger und Gesetzestext festhalten; dann könnte ein Brief eine Adresse nennen, die erst nach der Freigabe bestätigt wurde. |
| Wartet für einen Broker noch ein freigegebener DSGVO-Brief, wenn die Person `california` dazubekommt, geht er allein hinaus; der neue CCPA-Entwurf wartet dann den Mindestabstand ab. | Den Brief zurückhalten, bis auch der neue Entwurf freigegeben ist. |
| Ein Code gilt 24 Stunden (das meiste, was NIST SP 800-63A-4 für Mail erlaubt), weil Familienmitglieder ihn spät weitergeben; 5 Versuche; ein neuer Code nach 10 Minuten; höchstens 3 Codes am Tag je Adresse und je HA-Nutzer. | Kürzere Gültigkeit. |
| Ein Brief pro Person und Broker deckt alle Gesetze ab, damit ein Broker nur eine Anfrage pro Person bekommt. | Ein Brief pro Gesetz. |
| Briefe sind englisch; Daten zum Land eines Brokers gibt es nicht. | Deutsche Briefe an deutsche Broker, sobald es Länderdaten gibt. |
| Mail eines Brokers ab seinem ersten Brief ist eine Antwort, auch wenn sie Werbung ist; etwas Nachweis geht verloren. Antwortet ein Ticket-Dienst oder eine Schwesterfirma, zählt das als Nachweis für diesen anderen Broker. | Werbung von Antworten unterscheiden. |
| Entwürfe einmal pro Zyklus abzuleiten reicht für Stichtage und endende Abstände, weil `interval_hours` 24 als Vorgabe hat und ein später Entwurf nur einen Antrag verzögert, der ohnehin auf Freigabe wartet. | Eigener Zeitgeber für die Ableitung. |
| Briefe gehen in der Reihenfolge der Freigaben; ein großer Stapel verzögert einen späteren um Tage, die Seite zeigt die Schätzung. | Personen abwechselnd bedienen. |
| Unklare Briefe werden nicht über IMAP im Gesendet-Ordner abgeglichen; der Besitzer sieht sie und entscheidet. | Abgleich über den Gesendet-Ordner. |
| Keine Handy-Benachrichtigung bei einer Versandpause, bei neuen Entwürfen oder wenn ein geänderter Gesetzestext einen Stapel zurück in den Entwurf schickt; Sensor und Seite zeigen es. | Benachrichtigung für jeden dieser Fälle. |
| Der Zustand „Anmeldung abgelehnt“ heißt auf Seite und Karte „Versand gestoppt“, nicht „Versand gesperrt“ wie im Plan; am Sensor bleibt es `blocked`. | „Versand gesperrt“. |

Diese Annahmen bestätigt erst das echte Gmail-Konto, geprüft von einem Menschen nach [installation.md](installation.md), Schritt 9:

- Das App-Passwort für IMAP gilt auch für SMTP.
- Gmail legt per SMTP gesendete Mails im Gesendet-Ordner ab und behält die Message-ID. Scheibe 6b verlässt sich nicht allein auf die Message-ID, weil das Aktenzeichen in Betreff und Text steht.
- Die Fehlercodes `5.4.5`, `421 4.7.x`, `454`, `5.7.1`, `535` und `534` bedeuten bei einem Verbraucherkonto dasselbe, was Googles Seiten für Workspace sagen.
- Die Kopfzeile `Received`, die Gmail für eine SMTP-Einlieferung setzt, zeigt vermutlich die öffentliche IP-Adresse des Haushalts jedem Broker. Ohne Relay lässt sich das in der App nicht verhindern; die Dokumentation sagt das.
- Englische Briefe erreichen Broker in allen Regionen des Erstausbaus.

## Entscheidungen aus Scheibe 6b (0.7.0)

Diese Punkte hat der Nutzer beim Planen von Scheibe 6b entschieden. Jede Zeile lässt sich zurücknehmen.

| Entscheidung | Alternative |
|---|---|
| Die App liest Betreff und Text nur von Antworten auf ihre eigenen Briefe und speichert nur den abgeleiteten Stand. | Nur Kopfzeilen lesen und jeden Stand von Hand setzen. |
| Alles nach der Freigabe läuft ohne Besitzer und ohne KI. | Unklare Antworten dem Besitzer vorlegen, jede Erinnerung freigeben. |
| Eine Freigabe pro Person deckt jedes Nachfassen aus festen Vorlagen und jede spätere Runde ab, solange der Stempel gleich bleibt. Das ändert die Regel aus 6a. | Freigabe pro Runde. |
| Die Kette endet nach einer Erinnerung bei „ohne Ergebnis“; keine Beschwerde bei der Aufsicht. | Kette bis zur Beschwerde, die die Unterschrift der Person braucht. |
| Formular oder Ausweis verlangt: ein Einspruch aus fester Vorlage; die App klickt keinen Link und schickt keinen Ausweis. | Solche Briefe dem Besitzer überlassen. |
| Ein harter Bounce, der vorübergehen kann (5.2.x Postfach voll, 5.7.x Richtlinie), bekommt einen Neuversand; einer mit 5.1.x (Adresse gibt es nicht) oder ein zweiter endet als „unzustellbar“. | Beim ersten Bounce abgelehnt, oder nach jedem harten Bounce neu senden; ein Neuversand an eine Adresse, die es nicht gibt, schadet dem Ruf des Postfachs. |
| Kennzahlen mit Verlauf leben in Home Assistant; der Nutzer wollte sie mit dieser Scheibe. | – |
| Der Schluss des Briefs bittet um die Antwort an die Absenderadresse und bietet weiter die Bestätigung per Mail an eine genannte Adresse an. Der Brieftext ändert sich dadurch einmal, und jede Person braucht nach dem Update eine neue Freigabe. | Der alte Schluss schickte Rückfragen an die Adresse der Person, die die App nie liest. |
| Entwürfe auf einen neuen Nachweis, Postanschrift, Vollmacht und Broker-Kategorie kommen mit Scheibe 6c. | Die ganze frühere Zeile 6b auf einmal. |

Diese Annahmen bestätigt erst das echte Gmail-Konto, geprüft von einem Menschen nach [installation.md](installation.md), Schritt 10:

- Gmail behält im Gesendet-Ordner die Message-ID, die die App setzt.
- Gmail findet Antworten über `HEADER In-Reply-To`/`References` und `SUBJECT "DBS-…"`, nimmt die langen `OR`-Ketten der App an und findet einen Bounce über `BODY` mit der Message-ID des Briefs.
- Die Phrasen der Regeln passen zu echten Broker-Antworten; Abweichungen kommen als kleines Update in die Phrasenlisten.

## Offen

- Anmeldung von Freunden ohne HA-Zugang: nur per E-Mail (Einladung, Code, Freigabe per Mail) oder mit Link von außen.
- Nachweis, dass eine gesuchte Adresse zum Antragsteller gehört, wenn der Antrag vom Arbeits-Postfach kommt (Art. 12 Abs. 6). Scheibe 6a bietet im Brief die Bestätigung über die bestätigte Adresse der Person an, seit 6b als Angebot nach der Bitte, an die Absenderadresse zu antworten; eine Vollmacht für Broker, die danach fragen, kommt mit 6c.
