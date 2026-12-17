<p align="center">
  <img src="docs/images/banner.png" alt="Databroker Shield: Wer handelt mit deinen Daten? Finde es heraus und verlange Auskunft und Löschung, direkt aus Home Assistant." width="100%">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Home%20Assistant-App-18BCF2?logo=homeassistant&logoColor=white" alt="Home Assistant App">
  <img src="https://img.shields.io/badge/dynamic/yaml?url=https%3A%2F%2Fraw.githubusercontent.com%2FManiksz%2FHomeAssistant-Databroker-Shield%2Fmain%2Fdatabroker_shield%2Fconfig.yaml&query=%24.version&label=Version&color=0277bd" alt="Version">
  <img src="https://img.shields.io/badge/Lizenz-MIT-blue" alt="Lizenz: MIT">
  <img src="https://img.shields.io/badge/100%25-lokal-2e7d32" alt="100 % lokal">
  <img src="https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white" alt="Python 3.14">
</p>

<p align="center">
  <a href="https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FManiksz%2FHomeAssistant-Databroker-Shield">
    <img src="https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg" alt="Repository zu Home Assistant hinzufügen">
  </a>
</p>

Hunderte Datenbroker sammeln Namen, Mailadressen, Anschriften und Telefonnummern und verkaufen sie weiter. DSGVO und US-Gesetze wie der CCPA geben dir das Recht auf Auskunft und Löschung, aber nur Broker für Broker, Antrag für Antrag. **Databroker Shield** nimmt dir diese Arbeit ab: für dich, deine Familie und Freunde, lokal in deinem Home Assistant, ohne Cloud-Abo.

## Was die App kann

- ✅ **Brokerliste immer aktuell:** Sie gleicht täglich über 900 aktive Datenbroker für die EU und die USA ab.
- ✅ **Nachweise sammeln:** Sie liest ein eigenes Arbeitspostfach mit, aber nur Absender und Datum, nie den Inhalt.
- ✅ **Personen verwalten:** Das geht in der HA-Seitenleiste. Jeder HA-Nutzer sieht nur seine eigenen Personen.
- ✅ **Sensoren und Benachrichtigungen:** Pro Person gibt es einen Sensor, und neue Funde kommen als Meldung aufs Telefon.
- 🚧 **Anträge versenden und Antworten verfolgen:** Daran wird gerade gearbeitet.

> **Datenschutz:** Alles bleibt auf deinem Home-Assistant-Server. Das Postfach-Passwort steht nur in den App-Optionen, nie in Datenbank, Log oder Sensor.

## Installation

1. Klicke oben auf **„Repository zu Home Assistant hinzufügen“**, oder trage `https://github.com/Maniksz/HomeAssistant-Databroker-Shield` unter **Einstellungen → Apps → App Store → ⋮ → Repositories** ein.
2. Installiere **Databroker Shield** und starte die App.
3. Trag in der **Konfiguration** dein Arbeitspostfach ein.

Alle Schritte im Detail: [docs/installation.md](docs/installation.md).

## Stand

Home-Assistant-App, die für mich, Freunde und Familie DSGVO-Anträge an Datenbroker verwaltet: Nachweise sammeln, Auskunft und Löschung verlangen, Antworten verfolgen.

Die App gleicht die Brokerliste ab und durchsucht ein Arbeitspostfach nur lesend nach Broker-Post. Als Home-Assistant-App (Ordner [`databroker_shield/`](databroker_shield/)) läuft sie im Dauerbetrieb und schreibt pro Zyklus einen Statusblock ins Log. Über eine eigene Seite in der HA-Seitenleiste (Ingress) pflegt jeder HA-Nutzer seine Personen mit Mailadressen, Postanschriften, Telefonnummern und Rechtsregionen und sieht dort nur seine eigenen; dieselbe Seite testet die Verbindung zum Arbeitspostfach. In Home Assistant zeigt die App pro Person einen Sensor mit der Zahl der Broker, die für die Regionen der Person gelten, und einen Sensor mit der Zahl der Broker, für die das gemeinsame Arbeitspostfach einen Nachweis hat; neue Funde meldet sie als Benachrichtigung, etwa aufs Telefon. Auf der Seite einer Person legt ein Knopf Antrags-Entwürfe für alle zutreffenden Broker an. Die Kommandozeile im Container bleibt für Admins. Die App verschickt noch keine Anträge, auch keine Entwürfe, und Mailadressen bleiben bis dahin unbestätigt.

Konzept: [docs/konzept.md](docs/konzept.md), Begriffe: [docs/glossar.md](docs/glossar.md). Die Brokerliste stammt aus [gary23w/f-ck_data_brokers](https://github.com/gary23w/f-ck_data_brokers), siehe [NOTICE.md](NOTICE.md).

## Lizenz

[MIT](LICENSE)
