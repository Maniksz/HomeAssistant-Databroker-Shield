# Changelog

## 0.3.0

- Sensors in Home Assistant: one sensor per protected person, "<Name>: zutreffende Broker", with the number of brokers that apply to that person's regions, and one sensor, "Arbeits-Postfach: Broker mit Nachweis", for the findings in the shared work mailbox. The app keeps them current and recreates them after Home Assistant restarts.
- New option `notify_entity`: when a scan finds a broker not seen before, the app reports it to this notify entity, for example the Companion app on a phone. Without the option nothing is reported; the sensors work as usual.
- On a person's page, the button **Entwürfe anlegen** (create drafts) creates request drafts for every broker that applies to the person; **Alle Entwürfe verwerfen** (discard all drafts) deletes them again. Drafts are not sent yet, and the app sends no mail.
- The app gets `homeassistant_api` and uses it to talk to Home Assistant through the Supervisor. This permission gives the app administrator access to Home Assistant. The security rating stays at 8.

## 0.2.0

- Own page in the Home Assistant sidebar via Ingress (port 8099, also for non-admins): each Home Assistant user adds the people they protect, maintains their details and regions, deletes them again, and sees only their own people.
- Connection test for the work mailbox on the same page: it logs in over IMAP, lists the folders and logs out again; nothing is read and no mail is sent. Only one test runs at a time, followed by a 60-second pause; after a refused login the test stays locked until the app restarts.
- The pages are server-rendered HTML with no JavaScript and no content from the internet; the styles are in `style.css` inside the app package.
- Requires Home Assistant 2026.12.0 or newer.

## 0.1.0

- First release as a Home Assistant app: broker sync and inbox scan run at start and then every `interval_hours` hours; each cycle writes a status block to the log.
- Base image `ghcr.io/home-assistant/base-python:3.14-alpine3.24-2026.11.1`, `amd64` only.
