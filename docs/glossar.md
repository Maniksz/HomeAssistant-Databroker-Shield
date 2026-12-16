# Glossar

Ein Begriff, eine Bedeutung. Im Code stehen die englischen Namen.

| Begriff | Code | Bedeutung |
|---|---|---|
| Person | `Person` | Ein Mensch, für den die App arbeitet (ich, Freunde, Familie). Gehört zu einem HA-Nutzer, der sie sehen darf. |
| Identität | `Identity` | Ein Merkmal einer Person, nach dem Broker suchen: Mailadresse, Postanschrift oder Telefonnummer. Mailadressen gelten erst nach Bestätigung per Code. |
| Arbeits-Postfach | `WorkMailbox` | Das Postfach, das Anträge sendet und Antworten liest. Seine Adresse ist selbst eine geschützte Identität. |
| Broker | `Broker` | Eine Firma, die personenbezogene Daten sammelt oder verkauft. Kommt aus der Broker-Liste oder wird von Hand ergänzt. |
| Adresshändler | `BrokerCategory.ADDRESS_TRADER` | Broker, der Postanschriften handelt. Nur er bekommt die Postanschrift. |
| Broker-Liste | `BrokerList` | Die abgeglichene Liste aller Broker, gespeist aus f-ck_data_brokers. |
| Nachweis | `Evidence` | Ein Beleg, dass ein Broker eine Identität hat. Hat Quelle, Datum und Stärke. |
| Fundstelle | `Finding` | Ein Broker zusammen mit allen Nachweisen zu einer Person. |
| Herkunft | `Origin` | Von wem ein Broker die Daten hat, laut Auskunft nach Art. 15 Abs. 1 lit. g DSGVO. |
| Antrag | `Request` | Ein Schreiben an einen Broker in einer Runde: Auskunft (Art. 15), Löschung (Art. 17), Widerspruch (Art. 21). |
| Runde | `Round` | Eine Wiederholung eines Antrags an denselben Broker, mit Verweis auf die vorige Runde. |
| Auslöser | `Trigger` | Warum ein Antrag entsteht: neuer Nachweis oder Kalender. |
| Status | `RequestStatus` | Der Stand eines Antrags in der Zustandsmaschine (siehe Konzept). |
| Ereignis | `RequestEvent` | Ein Eintrag im Verlauf eines Antrags: gesendet, Antwort, Erinnerung usw. |
| Köder | `Canary` | Eine Adresse, die nur Broker kennen. Post von anderen ist ein Nachweis mit klarer Herkunft. |
