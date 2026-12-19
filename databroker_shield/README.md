# Databroker Shield

Home Assistant app that keeps the list of data brokers up to date, sends access and erasure requests to them from a work mailbox after the owner of each person has approved the letter, and regularly scans that mailbox, read-only, for mail from brokers. After each cycle it writes a short status block to the Log tab. Its sensors and its own dashboard card show every person's status and the work mailbox in Home Assistant.

The Documentation tab (`DOCS.md`) explains the options, status lines and error messages.
