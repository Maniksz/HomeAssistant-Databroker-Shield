# Änderungen

## 0.3.0

- Sensoren in Home Assistant: je geschützte Person ein Sensor „<Name>: zutreffende Broker“ mit der Zahl der Broker, die für die Regionen der Person gelten, und ein Sensor „Arbeits-Postfach: Broker mit Nachweis“ für die Funde im gemeinsamen Arbeitspostfach. Die App hält sie aktuell und legt sie nach einem Neustart von Home Assistant wieder an.
- Neue Option `notify_entity`: Findet ein Scan einen bisher nicht gesehenen Broker, meldet die App das an diese Notify-Entität, etwa an die Companion-App auf dem Telefon. Ohne die Option wird nichts gemeldet; die Sensoren arbeiten wie gewohnt.
- Auf der Seite einer Person legt der Knopf **Entwürfe anlegen** Antrags-Entwürfe für alle Broker an, die für die Person gelten; **Alle Entwürfe verwerfen** löscht sie wieder. Entwürfe werden noch nicht gesendet, und die App sendet keine Mail.
- Die App bekommt `homeassistant_api` und spricht damit über den Supervisor mit Home Assistant. Diese Berechtigung gibt der App Administrator-Zugriff auf Home Assistant. Die Sicherheitsbewertung bleibt 8.

## 0.2.0

- Eigene Seite in der Home-Assistant-Seitenleiste über Ingress (Port 8099, auch für Nicht-Admins): Jeder HA-Nutzer legt dort die Personen an, die er schützt, pflegt ihre Angaben und Regionen, löscht sie wieder und sieht nur seine eigenen Personen.
- Verbindungstest für das Arbeitspostfach auf derselben Seite: meldet sich per IMAP an, listet die Ordner und meldet sich wieder ab; es wird nichts gelesen und keine Mail gesendet. Es läuft immer nur ein Test, danach folgt eine Pause von 60 Sekunden; nach einer abgelehnten Anmeldung bleibt der Test bis zum Neustart der App gesperrt.
- Die Seiten sind serverseitig erzeugtes HTML ohne JavaScript und ohne Inhalte aus dem Internet; die Stile liegen in `style.css` im App-Paket.
- Setzt Home Assistant 2026.12.0 oder neuer voraus.

## 0.1.0

- Erste Version als Home-Assistant-App: Broker-Sync und Posteingangs-Scan laufen beim Start und danach alle `interval_hours` Stunden; jeder Zyklus schreibt einen Statusblock ins Log.
- Basis-Image `ghcr.io/home-assistant/base-python:3.14-alpine3.24-2026.11.1`, nur `amd64`.
