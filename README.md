# databroker-shield

Home-Assistant-App, die für mich, Freunde und Familie DSGVO-Anträge an Datenbroker verwaltet: Nachweise sammeln, Auskunft und Löschung verlangen, Antworten verfolgen.

Stand: Die App gleicht die Brokerliste ab und durchsucht ein Arbeitspostfach nur lesend nach Broker-Post. Als Home-Assistant-App (Ordner [`databroker_shield/`](databroker_shield/)) läuft sie im Dauerbetrieb und schreibt pro Zyklus einen Statusblock ins Log. Über eine eigene Seite in der HA-Seitenleiste (Ingress) pflegt jeder HA-Nutzer seine Personen mit Mailadressen, Postanschriften, Telefonnummern und Rechtsregionen und sieht nur seine eigenen; dieselbe Seite testet die Verbindung zum Arbeitspostfach. Die Kommandozeile im Container bleibt für Admins. Anträge verschickt sie noch nicht, und Mailadressen bleiben bis dahin unbestätigt.

Installation in Home Assistant: [docs/installation.md](docs/installation.md). Konzept: [docs/konzept.md](docs/konzept.md), Begriffe: [docs/glossar.md](docs/glossar.md).
