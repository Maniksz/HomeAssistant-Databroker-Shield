# Glossar

Ein Begriff, eine Bedeutung. Im Code stehen die englischen Namen.

| Begriff | Code | Bedeutung |
|---|---|---|
| Person | `Person` | Ein Mensch, für den die App arbeitet (ich, Freunde, Familie). Gehört zu einem HA-Nutzer, der sie sehen darf. |
| HA-Nutzer | `HaUser`, `parse_ha_user`, `Person.owner` (Spalte `person.owner_user_id`) | Der Home-Assistant-Nutzer, von dem eine Anfrage an die Oberfläche kommt, gelesen aus der Kopfzeile `X-Remote-User-Id`, die genau einmal vorkommen muss. Als Besitzer (`owner`) einer Person ist er der Einzige, der sie in der Oberfläche sieht und ändert. Eine Person aus der Kommandozeile hat keinen. |
| Identität | `Identity` (`Email`, `PostalAddress`, `Phone`; `IdentityKind`, `IdentityStatus`) | Ein Merkmal einer Person, nach dem Broker suchen: Mailadresse, Postanschrift oder Telefonnummer. Mailadressen gelten erst nach Bestätigung per Code. Status: aktuell oder früher. |
| Arbeits-Postfach | `WorkMailbox` | Das Postfach, das Anträge sendet und Antworten liest. Seine Adresse ist selbst eine geschützte Identität. |
| Broker | `Broker` | Eine Firma, die personenbezogene Daten sammelt oder verkauft. Kommt aus der Broker-Liste oder wird von Hand ergänzt. |
| Adresshändler | `BrokerCategory.ADDRESS_TRADER` | Broker, der Postanschriften handelt. Nur er bekommt die Postanschrift. |
| Broker-Liste | `BrokerList` | Die abgeglichene Liste aller Broker, gespeist aus f-ck_data_brokers. |
| Abgleich | `sync_upstream`, `SyncResult` (Tabelle `sync_run`) | Ein Lauf, der die Broker-Liste mit Upstream abgleicht. Hält Quelle, Commit und Prüfsummen fest. Dieselben Dateien ein zweites Mal ergeben keinen neuen Abgleich. |
| Upstream-Eintrag | `RecordKind`, `BrokerEntry`, `StoredRecord` (Tabelle `upstream_record`) | Ein Datensatz aus Upstream: Broker, tote Adresse, gefundener Kontakt, ausgelassener Eintrag, Ort oder Gesetz. Wird nie gelöscht, nur als entfernt markiert. |
| Gesetzestabelle | `parse_laws`, `LawTable` | Upstreams `laws.py`, gelesen als Daten, nie ausgeführt. Kommt im selben Abgleich und aus demselben Commit wie die Broker-Liste. |
| Ort, Ortsliste | `Place` (`RecordKind.PLACE`) | Ein Eintrag der Gesetzestabelle: Code (z. B. `eu`, `california`, `other`), Bezeichnung und das Gesetz, das Anträge dort zitieren. Die Ortsliste ist die Auswahl für Rechtsregionen. |
| Gesetz | `Law` (`RecordKind.LAW`) | Name, Antragstext, Aufsicht und Frist eines Gesetzes aus der Gesetzestabelle. `policy` heißt: kein Gesetz, Bitte nach Datenschutzerklärung. |
| Korrektur | `DeadAddress`, `FoundContact`, `LeftOut` | Nachträge aus `more_brokers.json`: tote Adresse, besserer Kontakt, bewusst ausgelassener Eintrag. |
| Änderung | `Change`, `ChangeType` (Tabelle `change_log`) | Eine Zeile pro geändertem Upstream-Eintrag in einem Abgleich: hinzugefügt, entfernt, wieder da oder geändert, mit alt → neu je Feld. |
| Summen | `Totals` | Aktive Broker, Plattformen (`app-*` oder Plattform-Quelle) und Aliase (`same_as`). Ausgelassene Einträge zählen nicht. |
| Rechtsregion | `RegionCode`, `PersonRegion`, `add_region` (Tabelle `person_region`) | Ein Ort, in dem eine Person geschützt werden will. Mehrere pro Person, keine Vorgabe. Ohne Rechtsregion bekommt eine Person keine Anträge. Fällt der Ort upstream weg, bleibt die Zuordnung und wird markiert. |
| Rechtsgrundlage | `Basis`, `BasisKind` | Worauf sich ein Antrag an einen Broker stützt: `statutory` (Gesetz gilt), `voluntary` (kein Gesetz, noch nicht in Kraft, oder `us_other`) oder `unknown_region` (Ort nicht mehr gelistet). Nie ein geratenes Gesetz. |
| Stichtag | Gate-Tabelle in `applicability` | Ein Gesetz, das ab oder bis zu einem Datum gilt (Paraguay, Indien, Montenegro), nach dem Ortsdatum. Spiegelt Upstreams Datumslogik; ändert die sich, warnt der Abgleich. |
| Anwendbarkeit | `applicable_entries`, `Applicability`, `Reason` | Welche Broker für eine Person gelten und mit welcher Rechtsgrundlage. Plattformen und Firmendaten stehen getrennt. |
| Eintragsrolle | `EntryRole`, `classify_entries` | Was ein aktiver Broker-Listen-Eintrag ist: Alias, ausgelassen, Plattform oder Broker. Eine Stelle für Summen und Anwendbarkeit. |
| Nachweis | `Evidence`, `GradedEvidence`, `merge`, `list_evidence` (Tabelle `evidence`) | Ein Beleg, dass ein Broker eine Mailadresse hat. Eine Zeile pro Mailadresse, Broker, Ordnerrolle, Absender-Domain und Art des Treffers, mit erstem und letztem Eingangsdatum. Ein neuer Scan erweitert nur den Zeitraum. Personen erreicht er über eine Identität mit derselben Adresse. |
| Postfach-Scan | `scan.run`, `ScanResult`, `RoleCounts` | Ein Lauf, der das Arbeits-Postfach nur lesend nach Broker-Mail durchsucht und Nachweise speichert. Liest jedes Mal alle Mails, in Paketen zu 500, jedes Paket in einer eigenen Transaktion. |
| Absender-Domain | `Sender`, `parse_sender` | Die Domain der einen Adresse in der Kopfzeile `From`, kleingeschrieben und IDNA-kodiert. Eine Mail ohne lesbare Absender-Domain oder lesbares Datum wird übersprungen und gezählt. |
| Broker-Domain | `DomainIndex`, `build_index`, `website_hosts` | Ein Website-Host eines aktiven Brokers oder einer Plattform, ohne führendes `www.`. Ein Alias beansprucht für seinen Haupteintrag. Teilen sich mehrere Einträge eine Domain oder eine übergeordnete, ist der Treffer geteilt. |
| Ordnerrolle | `FolderRole` (`main`, `junk`) | Wo eine Mail lag: `main` ist der Ordner mit dem Merkmal `\All` (sonst `INBOX`), `junk` der mit `\Junk`. Gewählt nach Merkmal, nie nach Name. |
| Stärke | `Strength` (`strong`, `weak`) | Wie belastbar ein Nachweis ist. `strong` nur für eine Website-Domain, die ein Broker allein beansprucht, im Ordner `main`; sonst `weak`. Wird beim Lesen berechnet, nie gespeichert. |
| App-Optionen | `AppOptions`, `Upstream`, `parse_app_options`, `load_app_options` | Alles, was die App beim Start einmal aus `/data/options.json` liest: Intervall in Stunden, Upstream (Repository und Branch, Tag oder Commit) und die Postfach-Einstellungen. Das Postfach ist leer, wenn keiner seiner Schlüssel gesetzt ist; dann fällt der Scan aus. |
| Zyklus | `run_cycle`, `CycleReport`, `SyncDone`, `ScanNotRun`, `StepFailed` | Ein Durchgang der App: Datenbank öffnen, Broker-Abgleich, Postfach-Scan, Datenbank schließen. Jeder Schritt endet in genau einem Ergebnis; ein gescheiterter Schritt hält den nächsten Zyklus nicht auf. |
| Statusblock | `status_text` | Die paar Zeilen, die ein Zyklus ins Log schreibt: Beginn, Abgleich als Zählzeilen, Scan pro Ordnerrolle, neue oder erweiterte Nachweise, nächster Zyklus. Nennt Personen nur mit Nummer, nie das Postfach. |
| Dauerbetrieb | `serve` (Befehl `serve`) | Die App in Home Assistant: prüft Optionen und Datenbank einmal, dann ein Zyklus beim Start und danach alle `interval_hours` Stunden. Nur ein Fehler beim Start stoppt sie. |
| Postfach-Einstellungen | `MailboxSettings`, `Secret`, `load_options` | Server, Port, Benutzer, App-Passwort und Mailadresse des Arbeits-Postfachs aus den App-Optionen (`/data/options.json`). Das Passwort ist ein `Secret`, das seinen Wert nie zeigt. |
| Oberfläche | `ingress` (`PanelServer`), `ui_pages`, `ui_forms`, `ui_text` | Die eigene Seite der App in der Seitenleiste von Home Assistant über Ingress (Port 8099), für jeden HA-Nutzer. Nimmt nur Anfragen vom Supervisor (`172.30.32.2`) an, zeigt jedem nur seine eigenen Personen und kommt ohne JavaScript aus. Alle Texte stehen deutsch in `ui_text`. |
| Verbindungstest | `mailbox_check`, `MailboxCheck`, `CheckOutcome` | Ein Test des Arbeits-Postfachs von der Oberfläche aus: per TLS verbinden, anmelden, Ordner auflisten, abmelden, ohne Mail zu lesen oder zu senden. Ergebnis sind die gefundenen Ordnerrollen oder eine feste Fehlerart. Es läuft immer nur ein Test, danach 60 Sekunden Pause; nach abgelehnter Anmeldung keiner mehr bis zum Neustart der App. |
| Fundstelle | `Finding` | Ein Broker zusammen mit allen Nachweisen zu einer Person. |
| Herkunft | `Origin` | Von wem ein Broker die Daten hat, laut Auskunft nach Art. 15 Abs. 1 lit. g DSGVO. |
| Antrag | `Request` | Ein Schreiben an einen Broker in einer Runde: Auskunft (Art. 15), Löschung (Art. 17), Widerspruch (Art. 21). |
| Runde | `Round` | Eine Wiederholung eines Antrags an denselben Broker, mit Verweis auf die vorige Runde. |
| Auslöser | `Trigger` | Warum ein Antrag entsteht: neuer Nachweis oder Kalender. |
| Status | `RequestStatus` | Der Stand eines Antrags in der Zustandsmaschine (siehe Konzept). |
| Ereignis | `RequestEvent` | Ein Eintrag im Verlauf eines Antrags: gesendet, Antwort, Erinnerung usw. |
| Köder | `Canary` | Eine Adresse, die nur Broker kennen. Post von anderen ist ein Nachweis mit klarer Herkunft. |
