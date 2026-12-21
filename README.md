<p align="center">
  <img src="docs/images/banner.png" alt="Databroker Shield: Who is trading your personal data? Find out, then demand access and erasure, right from Home Assistant." width="100%">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Home%20Assistant-App-18BCF2?logo=homeassistant&logoColor=white" alt="Home Assistant App">
  <img src="https://img.shields.io/badge/dynamic/yaml?url=https%3A%2F%2Fraw.githubusercontent.com%2FManiksz%2FHomeAssistant-Databroker-Shield%2Fmain%2Fdatabroker_shield%2Fconfig.yaml&query=%24.version&label=version&color=0277bd" alt="Version">
  <img src="https://img.shields.io/badge/license-MIT-blue" alt="License: MIT">
  <img src="https://img.shields.io/badge/100%25-local-2e7d32" alt="100% local">
  <img src="https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white" alt="Python 3.14">
</p>

<p align="center">
  <a href="https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FManiksz%2FHomeAssistant-Databroker-Shield">
    <img src="https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg" alt="Add repository to Home Assistant">
  </a>
</p>

Hundreds of data brokers collect names, email addresses, postal addresses and phone numbers, and sell them on. The GDPR and US laws such as the CCPA give you the right to access and erasure, but only one broker and one request at a time. **Databroker Shield** does that work for you, your family and your friends. It runs locally in your Home Assistant, with no cloud subscription.

## What it does

<table>
  <tr>
    <td width="48" align="center"><img src="docs/images/icons/sync.svg" width="28" alt=""></td>
    <td><b>Up-to-date broker list</b><br>Syncs more than 900 active data brokers for the EU and the US every day from <a href="https://databrokers.dev/">f*ck Data Brokers</a> (<a href="https://github.com/gary23w/f-ck_data_brokers">source</a>).</td>
    <td><img src="https://img.shields.io/badge/ready-2e7d32" alt="ready"></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/images/icons/mail-search.svg" width="28" alt=""></td>
    <td><b>Collects evidence</b><br>Scans a dedicated work mailbox for mail from brokers by sender and date only. The text of a mail is read only when it is a reply to one of the app's own letters (see below).</td>
    <td><img src="https://img.shields.io/badge/ready-2e7d32" alt="ready"></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/images/icons/people.svg" width="28" alt=""></td>
    <td><b>Manage people</b><br>Right in the Home Assistant sidebar. Each Home Assistant user sees only the people they added.</td>
    <td><img src="https://img.shields.io/badge/ready-2e7d32" alt="ready"></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/images/icons/bell.svg" width="28" alt=""></td>
    <td><b>Sensors, dashboard card and notifications</b><br>One sensor per person, statistics sensors with history (answered, deleted, answer rate, overdue), a ready-made dashboard card that shows everyone at a glance, and new findings arrive as a notification on your phone.</td>
    <td><img src="https://img.shields.io/badge/ready-2e7d32" alt="ready"></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/images/icons/send.svg" width="28" alt=""></td>
    <td><b>Send requests</b><br>Access and erasure requests by email from the work mailbox, only after you have read and approved the letter, and only naming email addresses confirmed by code. One approval per person also covers the follow-ups and the next rounds, as long as the letter stays the same.</td>
    <td><img src="https://img.shields.io/badge/ready-2e7d32" alt="ready"></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/images/icons/mail-search.svg" width="28" alt=""></td>
    <td><b>Track replies and follow up</b><br>Recognises receipts, deletions, "no data", form or ID demands, extensions, refusals and bounces by fixed German and English rules, with no AI. Tracks the legal deadline of every letter and sends one reminder, one rebuttal to a form or ID demand, and one resend after a bounce on its own. Only the outcome is stored, never the text of a reply.</td>
    <td><img src="https://img.shields.io/badge/ready-2e7d32" alt="ready"></td>
  </tr>
</table>

> [!NOTE]
> **Privacy:** everything stays on your Home Assistant server, except the requests you approve and their follow-ups, which go to the brokers by email. Of a broker's reply the app keeps only a hash of its Message-ID, its class, folder and arrival time, never its text. The mailbox password lives only in the app options, never in the database, the log, a mail or a sensor.

## Installation

1. Click **Add repository to Home Assistant** above, or add `https://github.com/Maniksz/HomeAssistant-Databroker-Shield` under **Settings → Apps → App Store → ⋮ → Repositories**.
2. Install **Databroker Shield** and start it.
3. Enter your work mailbox on the **Configuration** tab. To send requests, also enter its SMTP server.

The app's **Documentation** tab explains every option. A step-by-step guide in German is in [docs/installation.md](docs/installation.md).

## Status

The app keeps the broker list in sync and scans a work mailbox read-only for mail from brokers. As a Home Assistant app (folder [`databroker_shield/`](databroker_shield/)) it runs continuously and writes a status block to the log after each cycle. On its own page in the Home Assistant sidebar (Ingress), each Home Assistant user manages their people with email addresses, postal addresses, phone numbers and legal regions, and sees only their own; the same page tests the connection to the work mailbox. In Home Assistant the app shows one sensor per person with the number of brokers that apply to that person's regions, and one sensor with the number of brokers the shared work mailbox has evidence for. Its own dashboard card, added under **Add card** without YAML, shows every person and the work mailbox and opens the app's page. The app reports new findings as a notification, for example to a phone. Each person has a request draft for every broker that applies, kept up to date on its own. On a person's page, the owner confirms the person's email addresses with a code, reads the letter for each law and approves it; the app then sends one letter per broker from the work mailbox, paced under a daily limit. It reads the brokers' replies to its letters, shows each letter's outcome and deadline on the person's page, sends reminders, rebuttals and one resend on its own, and carries the approval into the next round six months later while the letter stays the same. The chain ends at "no result" after one reminder; the app files no complaint with a supervisory authority. App-wide statistics sensors with long-term history show how many brokers answered and deleted. Drafts triggered by new evidence, the postal address and an authorisation document for brokers that ask for them come in a later version. The command line inside the container remains for admins.

The design notes are in German: concept in [docs/konzept.md](docs/konzept.md), glossary in [docs/glossar.md](docs/glossar.md). The broker list comes from [gary23w/f-ck_data_brokers](https://github.com/gary23w/f-ck_data_brokers); see [NOTICE.md](NOTICE.md).

## Credits

The broker list, the contact data and the law table come from [gary23w/f-ck_data_brokers](https://github.com/gary23w/f-ck_data_brokers), published under the MIT license. That project collects data brokers from official registries (California, Oregon, Texas) and reviewed international reports. Databroker Shield downloads it at runtime and turns it into requests for the people you protect. Details are in [NOTICE.md](NOTICE.md).

## License

[MIT](LICENSE)
