# Databroker Shield

Home Assistant app that keeps the list of data brokers up to date, sends access and erasure requests to them from a work mailbox after the owner of each person has approved the letter, and regularly scans that mailbox, read-only, for mail from brokers. It recognises the brokers' replies to its letters by fixed rules, tracks each letter's legal deadline and sends reminders, rebuttals and one resend on its own; of a reply it keeps only the outcome, never the text. After each cycle it writes a short status block to the Log tab. Its sensors, including statistics with long-term history, and its own dashboard card show every person's status, the outcomes and the work mailbox in Home Assistant.

The Documentation tab (`DOCS.md`) explains the options, status lines, outcomes, deadlines, follow-ups, sensors and error messages.
