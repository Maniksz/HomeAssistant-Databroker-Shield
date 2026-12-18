# Changelog

## 0.5.0

- New dashboard card **Databroker Shield**: after a browser reload it is listed under **Add card** with a preview and needs no YAML. It shows every person with the numbers Regionen, zutreffende Broker and Entwürfe (regions, applicable brokers, drafts), the work mailbox with the last cycle, and one button, **Panel öffnen** (open panel). It follows the dashboard's theme and only reads the app's sensors.
- **The update adds a dashboard resource to Home Assistant** at the app's first start, unless the new option `dashboard_card` is turned off first. The resource holds the whole card as a `data:` URL; the app writes nothing into Home Assistant's config folder. Turning the option off removes the resource at the next start. Before uninstalling the app, turn the option off and restart the app; DOCS.md explains how to delete the resource by hand.
- With dashboards that keep their resources in YAML, the app cannot add the card. It says so once in the log and in a Home Assistant notification.
- A person's sensor gains the attribute `regions`, the number of the person's legal regions. No sensor names a region.
- The app now also talks to Home Assistant over its WebSocket API, with the same access token, to keep its dashboard resource.

## 0.4.0

- The sidebar panel looks like a Home Assistant page: a top bar with tabs, cards, and buttons and input fields in Home Assistant's style, light or dark following the device setting.
- People are listed as rows with the number of their regions or the note `Region fehlt` (region missing). If the work mailbox is not set up, the overview says so.
- A person's page starts with the status: regions, applicable brokers and drafts, with the draft buttons. Contact details and regions sit next to it; the forms to add entries are collapsed. **Person löschen** (delete person) sits at the top and asks for confirmation in a dialog.
- Contact data no longer in use is called `veraltet` (outdated) instead of `früher`; the button is **Als veraltet markieren** (mark as outdated).
- **Region hinzufügen** (add region) offers only the regions with requests, EU first; all other countries are listed folded below and cannot be chosen. Regions have German names on the panel.
- The mailbox page is called **Arbeits-Postfach** (work mailbox), explains what it is for, and shows the setup steps when no mailbox is configured. The connection test result is shown in green or red.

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
