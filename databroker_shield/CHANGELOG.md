# Changelog

## 0.6.3

Changed:

- The code step of a mail address is one row: the field **Code aus der Mail** (code from the mail), **Bestätigen** (confirm) and **Neuen Code senden** (send a new code) side by side. The field fits six digits.
- A text field with focus looks as in Home Assistant: its bottom line and label turn blue, with no ring around the field.

## 0.6.2

Fixed:

- A mail server that offers CRAM-MD5 but refuses it turned a correct app password into "login refused" and stopped all sending until a restart. Over the TLS session the app now logs in with PLAIN, or with LOGIN when PLAIN is not offered, still with one attempt, so a wrong password costs one refused login.
- **Erneut senden** (send again) on a letter whose approval was withdrawn while it was handed over said the letter would be sent again, although it waits for a new approval. Its requests now become drafts at once, and the page says `Die Freigabe für diesen Brief wurde zurückgenommen; seine Anträge sind wieder Entwürfe. Er geht erst nach einer neuen Freigabe hinaus.` (The approval for this letter was withdrawn; its requests are drafts again. It goes out only after a new approval.)

## 0.6.1

Fixed:

- The first start after updating from 0.5.0 stopped with "unable to open database file". The database update needs temporary storage, and the app's security profile allows no temporary folder. The app now keeps that storage in memory.

## 0.6.0

Added:

- **Sending requests with approval.** On a person's page the new card **Briefe** (letters) shows the letter of each law, filled in with the person's name and confirmed mail addresses, and every broker it goes to with its address. **Freigeben…** (approve) opens a dialog with the number of drafts per law, the drafts that cannot go out and why, an estimate in days and a required checkbox. Nothing reaches a broker before this approval, and an approval covers only what the page showed: drafts that appear later, and letters whose text changed through a rename or a newly confirmed address, wait for the next approval.
- One English letter per person and broker, covering every law of the person's approved requests, with a unique reference such as `[DBS-…]` in subject and body. It names the person and their confirmed mail addresses, current and former, and nothing else: no phone number, no postal address, no birth date, no identity document.
- **Confirming mail addresses by code.** **Code senden** (send code) mails a six-digit code from the work mailbox; entering it marks the address `bestätigt – geschützt` (confirmed, protected). A code is valid for 24 hours and once, dies after five wrong entries or a restart, and is limited to 3 a day per address and per HA user. The work mailbox's own address, in any Gmail spelling, cannot be confirmed. Only confirmed addresses appear in letters.
- A background sender mails codes and letters from the work mailbox over SMTP with TLS, one at a time with 60 to 120 seconds in between, under a daily limit that keeps a few mails for codes. A quota, rate or spam answer from the mail server pauses all sending, also across a restart; a refused login stops it until the app restarts. A letter whose handover is unknown is never sent again on its own.
- **Freigabe zurücknehmen** (withdraw approval) returns approved letters not yet handed over to draft; **Erneut senden** (send again) queues a letter whose delivery is unknown or refused once more.
- A broker gets at most one letter per person in 6 months. After that, the next round's drafts appear on their own and name the earlier letter.
- New options `smtp_host`, `smtp_port` (465 with TLS from the start, any other port with STARTTLS) and `daily_send_limit` (1 to 450, default 100). Sending reuses the mailbox user, app password and address. With `smtp_host` empty, the app sends nothing, as before.
- With sending set up, the connection test also logs in to the SMTP server.
- The person's sensor gains the attributes `approved`, `sent` and `needs_attention`; the work mailbox sensor gains `sending` (`off`, `ready`, `paused`, `blocked`) and `sent_24h`. Existing attributes keep their meaning.
- The dashboard card shows each person's numbers **freigegeben** and **gesendet** (approved, sent), a warn badge when letters need attention, and for the work mailbox a badge for sending and the mails of the last 24 hours. Reload the browser page after the update to see them.
- **Umbenennen** (rename) on a person's page. A person's name may contain only letters, spaces, hyphens, apostrophes and periods, when added on the panel or the command line and when renamed. A person stored earlier under another name keeps it until renamed, but gets no letter until then.
- New log lines starting with `send:` and, in the status block, `Drafts: … added, … changed, … removed`. DOCS.md lists them.

Changed:

- **Drafts follow the person's regions, the broker list and the date on their own**: after every change to a person, after every sync and in every cycle. The update keeps existing drafts, and the first cycle after it creates the drafts of every person with a region in the EU or the USA. Updating sends nothing by itself: `smtp_host` is empty until set, and every letter waits for approval.
- A broker's mail that arrives after the first letter to it counts as a reply, not as new evidence: it raises no sensor and sends no notification. This version does not read replies yet; check the work mailbox's inbox and spam folder by hand at least every two weeks.

Removed:

- The buttons **Entwürfe anlegen** (create drafts) and **Alle Entwürfe verwerfen** (discard all drafts).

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
