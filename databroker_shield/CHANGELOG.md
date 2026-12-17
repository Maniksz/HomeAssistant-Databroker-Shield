# Änderungen

## 0.1.0

- Erste Version als Home-Assistant-App: Broker-Sync und Posteingangs-Scan laufen beim Start und danach alle `interval_hours` Stunden; jeder Zyklus schreibt einen Statusblock ins Log.
- Basis-Image `ghcr.io/home-assistant/base-python:3.14-alpine3.24-2026.11.1`, nur `amd64`.
