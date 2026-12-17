# databroker-shield

Home-Assistant-App, die für mich, Freunde und Familie DSGVO-Anträge an Datenbroker verwaltet: Nachweise sammeln, Auskunft und Löschung verlangen, Antworten verfolgen.

Stand: Die App gleicht die Brokerliste ab, verwaltet Personen, Identitäten und Rechtsregionen über die Kommandozeile und durchsucht ein Arbeitspostfach nur lesend nach Broker-Post. Als Home-Assistant-App (Ordner [`databroker_shield/`](databroker_shield/)) läuft sie ohne Oberfläche im Dauerbetrieb und schreibt pro Zyklus einen Statusblock ins Log. Anträge verschickt sie noch nicht.

Installation in Home Assistant: [docs/installation.md](docs/installation.md). Konzept: [docs/konzept.md](docs/konzept.md), Begriffe: [docs/glossar.md](docs/glossar.md).
