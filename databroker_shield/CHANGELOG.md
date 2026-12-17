# Änderungen

## 0.2.0

- Eigene Seite in der Home-Assistant-Seitenleiste über Ingress (Port 8099, auch für Nicht-Admins): Jeder HA-Nutzer legt dort die Personen an, die er schützt, pflegt ihre Angaben und Regionen, löscht sie wieder und sieht nur seine eigenen Personen.
- Verbindungstest für das Arbeitspostfach auf derselben Seite: meldet sich per IMAP an, listet die Ordner und meldet sich wieder ab; es wird nichts gelesen und keine Mail gesendet. Es läuft immer nur ein Test, danach folgt eine Pause von 60 Sekunden; nach einer abgelehnten Anmeldung bleibt der Test bis zum Neustart der App gesperrt.
- Die Seiten sind serverseitig erzeugtes HTML ohne JavaScript und ohne Inhalte aus dem Internet; die Stile liegen in `style.css` im App-Paket.
- Setzt Home Assistant 2026.12.0 oder neuer voraus.

## 0.1.0

- Erste Version als Home-Assistant-App: Broker-Sync und Posteingangs-Scan laufen beim Start und danach alle `interval_hours` Stunden; jeder Zyklus schreibt einen Statusblock ins Log.
- Basis-Image `ghcr.io/home-assistant/base-python:3.14-alpine3.24-2026.11.1`, nur `amd64`.
