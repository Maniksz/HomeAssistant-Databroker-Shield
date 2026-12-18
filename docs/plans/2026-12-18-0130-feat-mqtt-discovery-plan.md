---
title: Sensors as a Home Assistant Device through MQTT Discovery - Plan
type: feat
date: 2026-12-18
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

> **Status: parked (2026-12-18).** The user chose an own dashboard card instead (docs/plans/2026-12-18-0230-feat-dashboard-card-plan.md). The first four units are on branch `feat/mqtt-discovery`. Version and scope statements below are not current.

# Sensors as a Home Assistant Device through MQTT Discovery - Plan

## Goal Capsule

- **Objective:** A household member opens Settings > Devices in Home Assistant, finds the device "Databroker Shield" with every person sensor and the work mailbox sensor on it, and adds it to a dashboard with "Add to dashboard", without writing YAML. Existing cards keep showing the same numbers, and a deleted person leaves nothing behind.
- **Means:** the app announces its sensors by MQTT discovery to the Mosquitto broker app, with credentials from the Supervisor's services API and a stdlib MQTT 3.1.1 client (KD1, KTD1, KTD6). It switches over from the REST states of 0.4.0 once, without duplicate entities (KTD8), and stays on REST where no broker is set up (R9).
- **Authority:** the user's messages beat this plan. Inside the plan, Requirements (R) win on behaviour, Key Technical Decisions (KTD) win on mechanism, and units follow both. The slice-5 plan (`docs/plans/2026-12-17-1141-feat-ha-sensors-notifications-plan.md`) still governs notifications and REST mode; this plan changes it only where an R or KTD here says so.
- **Execution profile:** `ce-work`, strictly ub-mode: data shape first, failing test first, illegal states unrepresentable, parse at the boundary, pure core with a thin I/O shell, idempotent writes, one small commit per unit with why, what and proof, an action log at the end, the glossary kept current. Stage files by explicit path only. U8 and U9 are packaging and smoke; prove them with the packaging contract test and the Docker smoke run.
- **Stop conditions:** stop and ask when work would:
  - add a runtime dependency outside the standard library (no `paho-mqtt`), a custom integration, HACS, a second package, `hassio_api`, a mapped port or host network;
  - put the app password, the `SUPERVISOR_TOKEN` or the MQTT password into a log line, the database, an HA state or attribute, an MQTT payload other than the CONNECT packet, a test fixture with a real value, or the repository;
  - put a mail address, region, broker name or HA user ID into an MQTT topic or payload, or a person's name into a topic;
  - post a REST state for an entity ID after the app switched to MQTT (KTD1);
  - connect to any real MQTT broker, Home Assistant or mail server (the real Mosquitto check is the user's step);
  - touch the untracked `*.sh`, `umzug-*.md` or `.impeccable/` in the repo root, commit with an AI named as author or co-author, or push.
- **Who finishes:** U1–U10 are implemented via `ce-work` on branch `feat/slice-1-broker-sync`, including the Docker smoke run. The user rebuilds the app in Home Assistant, installs Mosquitto, confirms the MQTT integration and runs the human checks in Definition of Done. Nothing is pushed.

---

## Product Contract

### Summary

The app announces one Home Assistant device, "Databroker Shield", over MQTT discovery. The device holds one sensor per person and the work mailbox sensor, each with a unique ID, so Home Assistant offers them on the device page, for "Add to dashboard" and for editing name, icon and area. The entity IDs, states and attributes stay those of 0.4.0, so existing cards keep working. Without the Mosquitto broker app the app keeps today's REST sensors. Notifications do not change.

### Problem Frame

Since 0.3.0 the app writes its sensors with `POST /api/states`. Such states have no unique ID and no device. Home Assistant therefore lists them nowhere but in Developer tools, offers no "Add to dashboard", and does not let a user rename them or give them an area. DOCS.md tells users to paste a tile card YAML per person instead. The user asked why the app cannot offer its own widget after installation; a custom integration through HACS was rejected because the app is the product. MQTT discovery is the standard way for an app to create real entities with a device, as Zigbee2MQTT does.

### Key Decisions

- KD1. **Real entities come from MQTT discovery through the official Mosquitto broker app, inside this app.** (session-settled: user-directed — chosen over an own integration installed through HACS: the app is the product, and MQTT discovery is the standard app-side way, like Zigbee2MQTT.) Governs R1, R9, R16.
- KD2. **One sensor per person, with name and numbers visible to every HA user.** (session-settled: user-directed — chosen over app-level sensors only, in slice 5: the household wants to see each person's status.) Over MQTT the same names also reach every MQTT login of the broker; see the conflict call-out on KTD2. Governs R3, R4, R14.
- KD3. **Stdlib-only Python 3.14 runtime, English code, German panel text and German internal docs, English public texts without emoji, a publishable app without household data.** (session-settled: user-directed — chosen over third-party runtime dependencies, in slice 5: HA app constraints and publishability.) A hand-written MQTT 3.1.1 client is therefore part of the app. Governs R15, R16.

### Requirements

**Device and entities**

- R1. With the Mosquitto broker app installed and Home Assistant's MQTT integration set up, Home Assistant shows one device "Databroker Shield" that holds every person sensor and the work mailbox sensor, each with a unique ID.
- R2. The entities keep the entity IDs of 0.4.0, `sensor.databroker_shield_person_<ha_key>` and `sensor.databroker_shield_work_mailbox`, so cards that name them keep working, including tile cards with `state_content: drafts`, `scan` and `last_cycle`.
- R3. Each sensor keeps the state, unit and attributes of slice 5 (slice-5 R1, R3): a person's applicable brokers with the attribute `drafts`, and the work mailbox's brokers with evidence with `last_cycle`, `sync` and `scan`. The work mailbox state is `unknown` until a scan has finished since the app started.
- R4. Nothing reaches the broker that slice 5 kept out of HA (slice-5 R4): no mail address, mailbox user, region, broker name or HA user ID. A person's name appears only as the entity name; topics carry the random `ha_key` only.

**Lifecycle**

- R5. A change on the panel shows in Home Assistant within seconds, and a cycle's results right after the cycle (as slice-5 R6).
- R6. A deleted person's entity, and its entry in Home Assistant's entity registry, is gone within seconds of a panel delete, after the next cycle for a command-line delete, and at the next start for a delete made while the app was stopped. A delete made while Home Assistant or its MQTT connection was down is cleaned up at the latest after the next cycle once Home Assistant answers again.
- R7. After a Home Assistant restart the entities are back without any action by the app. After the MQTT broker comes back from a restart, they are back within one minute.
- R8. While the app is stopped, its entities show as unavailable; they come back when it runs.

**Switch and fallback**

- R9. Until the switch, an app without the Mosquitto broker app, or without Home Assistant's MQTT integration, keeps the REST sensors of 0.4.0 unchanged; after the switch R11 applies.
- R10. The switch from REST to MQTT needs no edit by the user and never creates a duplicate entity such as `sensor.databroker_shield_work_mailbox_2`. It happens at app start or after a cycle; when Home Assistant refuses to delete the old REST sensors, it happens at the next Home Assistant restart instead.
- R11. Once switched, the app never writes a REST sensor again. When the MQTT broker cannot be reached, the entities show as unavailable and the log says why.

**Notifications**

- R12. Notifications behave as in slice 5 (slice-5 R13–R15) in both modes, including the retry after the next cycle or when Home Assistant answers again.

**Secrets and log**

- R13. The MQTT password never appears in a log line, the database, a sensor, an attribute, an MQTT payload other than the CONNECT packet, a test fixture with a real value, or the repository. Tests and the Docker smoke run prove this with an invented sentinel, and they extend the existing proofs for the app password and the `SUPERVISOR_TOKEN` to every new output path (konzept "Geheimnisse").
- R14. The log tells, in fixed lines written only on a change, which way the sensors go and why the switch waits or MQTT fails. No line names a person, a data broker or a topic's content, and every line says "MQTT broker", never "broker" alone.

**Packaging and documentation**

- R15. The app declares `services: - mqtt:want`, stays stdlib-only, keeps its security rating, and becomes version 0.5.0.
- R16. DOCS.md (English) explains how to get the device: install Mosquitto, confirm the MQTT integration, restart the app, and the one Home Assistant restart when the switch waits. It also says who can read the retained person names on the MQTT broker, and that only one instance of the app may run.

### Acceptance Examples

- AE1. Covers R1, R2, R3, R10. **Given** a 0.4.0 install with REST sensors for two persons, the Mosquitto app running and the MQTT integration set up, **when** the app starts as 0.5.0, **then** the REST states are deleted, the MQTT broker holds a retained config per sensor with `unique_id`, `default_entity_id` equal to the 0.4.0 entity ID and the device "Databroker Shield", and no REST state is posted afterwards.
- AE2. Covers R10. **Given** Home Assistant answers every state delete with 405, **when** the app starts with the MQTT broker available, **then** it keeps the REST sensors current and logs that the switch waits for a Home Assistant restart; **when** Home Assistant then loses its states, **then** the app publishes the MQTT configs and posts no REST state.
- AE3. Covers R6. **Given** the app runs on MQTT, **when** a person is deleted on the panel, **then** within seconds the retained config, state and attributes of that person are cleared on the MQTT broker. **Given** a person was deleted while the app was stopped, **when** the app starts, **then** that person's retained config is cleared.
- AE4. Covers R7, R8, R11. **Given** the app runs on MQTT, **when** the MQTT broker drops the connection and comes back, **then** the app reconnects and republishes every retained message within one minute; **when** the app stops, **then** the availability topic holds `offline`.
- AE5. Covers R13. **Given** the services API answers with a sentinel MQTT password, **then** the sentinel appears in no log line, no file under `/data`, no Core request and no retained or published payload, and the fake MQTT broker saw it only in CONNECT.
- AE6. Covers R12. **Given** the app runs on MQTT and Core answers 502 while a cycle finds new evidence, **then** the digest goes out once when Core answers again.
- AE7. Covers R9. **Given** the app has not switched and the services API answers 400 "Service not enabled", **then** the app runs exactly as 0.4.0 and opens no MQTT connection.
- AE8. Covers R3. **Given** no scan has finished since the app started, **then** the work mailbox state topic holds `None`. **Given** no cycle has run since the app started, **then** its attributes topic holds `{}`.

### Scope Boundaries

- No new entities beyond the two kinds of 0.4.0 (see Q3). Diagnostic entities for the last cycle are a follow-up.
- No custom integration, no HACS, no Lovelace card shipped by the app.
- Notifications stay on Core's REST API (`notify.send_message`); `homeassistant_api: true` stays.
- Non-goals considered and not built:
  - **No automatic way back from MQTT to REST.** Falling back on "mqtt missing from Core's components" fires in safe and recovery mode and would collide with registered entities. Evidence that would change this: a user who removed the MQTT broker for good and needs sensors again (see Q2).
  - **No live defence against foreign writes to the app's topics.** Any MQTT login can overwrite them; the app republishes at reconnect and on every change. Evidence that would change this: a report of tampered states.
  - **No support for a second running instance.** Both would share client ID and topics, and each sweep would clear the other's configs. DOCS says one instance.
  - **No support for a changed discovery prefix, a TLS-only broker or an external broker without a Supervisor service.** The Mosquitto app always offers plain port 1883 internally; the prefix stays `homeassistant`.
  - **No recovery for a restored older database while the MQTT broker is down at start.** The app would post REST states onto registered entities until the next switch. It needs a backup restore and a broker outage at once.
  - **No tombstone ledger of deleted persons.** The Core state listing after each cycle finds leftovers (KTD9), which covers R6.

#### Deferred to Follow-Up Work

- Slice 6a's U9 adds sensor attributes (`approved`, `sent`, `needs_attention`, `sending`, `sent_24h`); it lands after this plan on the sensor shape of U1 and publishes through both routes unchanged.
- Diagnostic entities (last cycle as a timestamp, sync and scan as enum sensors) on the device page.

---

## Planning Contract

### Key Technical Decisions

- KTD1. **The sensor route is a closed value with a persisted, one-way switch.** The persisted route is `Rest` or `Mqtt`; the switch in progress (KTD8) is a separate in-memory closed value: idle, waiting, or verifying with its deadline. Migration 7 adds a single-row table that records when the app switched (`mqtt_since`); its presence means `Mqtt`, and nothing in the app removes it. While the row is absent, the app checks at start and after each cycle whether it can switch (KTD8). While it is present, the publisher never posts, lists for re-push or blanks a REST state; it only lists Core's states to find leftovers (KTD9). The persisted switch is needed because a Mosquitto restart answers 400 on the services API for a moment, and a REST post onto a registered MQTT entity makes Home Assistant refuse that entity ("Entity id already exists") until the state is deleted. Implements R9, R10, R11.
- KTD2. **Single-component discovery, one config topic per sensor, all with the same device block.** Topics:
  - config `homeassistant/sensor/databroker_shield/person_<ha_key>/config` and `homeassistant/sensor/databroker_shield/work_mailbox/config`;
  - state `databroker_shield/person_<ha_key>/state`, attributes `databroker_shield/person_<ha_key>/attributes`, and the same pair under `databroker_shield/work_mailbox/`;
  - availability `databroker_shield/availability`.

  `unique_id` is `databroker_shield_person_<ha_key>` or `databroker_shield_work_mailbox`; `default_entity_id` is the full 0.4.0 entity ID (honoured at first registration only, since HA 2025.10; `object_id` is gone since 2026.4). The device block has `identifiers: ["databroker_shield"]`, name "Databroker Shield" and `sw_version`; `origin` names the app, its version and the repository URL from `repository.yaml`. Single-component discovery was chosen over device discovery because a person's removal is then one empty retained message, while device discovery needs a two-step republish of all components. Conflict call-out (KD2): retained names on the MQTT broker reach a wider audience than the HA users accepted in slice 5. Every HA user can log in to Mosquitto, every app holding the `addons` login can read `homeassistant/#`, a host-mapped port 1883 exposes the same logins on the LAN, and Mosquitto's backups hold the retained messages until its next autosave after a delete. Names stay out of topics, and DOCS says so (R16, Q1). Implements R1, R2, R4, R6.
- KTD3. **One sensor description feeds both routes.** `ha_state.py` gains a pure `SensorSpec` per sensor: key, unique suffix, entity ID, display name, icon, unit, optional state class, state (a number or unknown) and extra attributes. `desired_states` keeps producing the same REST bodies from it, and a new pure module `ha_discovery.py` turns the same specs into the desired retained messages, a map from topic to payload. Its diff against what was published works like `ha_state.diff`: publish what is new or changed, send an empty retained payload for what is no longer desired. One source keeps the two routes from drifting and gives slice 6a one place to add attributes. Implements R3, R4, R5.
- KTD4. **Payload rules.** The config carries `name`, `icon`, `unit_of_measurement: Broker` and, for the work mailbox only, `state_class: measurement`, because the MQTT integration drops `friendly_name`, `icon`, `unit_of_measurement` and `state_class` from JSON attributes. Person sensors keep no state class, so a deleted person leaves no long-term statistics. The state topic holds the number, or the literal `None` for unknown: on a numeric sensor `None` is the only payload that yields `unknown` without an error, the string `unknown` raises and an empty payload is ignored. The attributes topic holds a JSON object with `drafts`, or `last_cycle`, `sync` and `scan`, and `{}` before the first cycle since start. Names are cleaned with `clean_name` as in slice 5. The friendly name gains the device prefix ("Databroker Shield Erika Muster: zutreffende Broker"), because MQTT entities have `has_entity_name` (Q4). The work mailbox keeps its entity ID, so its statistics continue. Implements R2, R3, R4.
- KTD5. **One app-level availability topic with a retained will.** CONNECT sets a retained will `offline` on `databroker_shield/availability`; after CONNACK the client publishes retained `online`; `PublisherThread.stop` publishes retained `offline` before DISCONNECT, because a clean DISCONNECT discards the will. Every config names that topic. The app does not subscribe to Home Assistant's birth topic `homeassistant/status`: configs, states and availability are retained, so a Home Assistant restart replays them, and a restart of the MQTT broker drops the app's connection, which triggers a full republish (KTD10). Implements R7, R8, R11.
- KTD6. **A two-layer stdlib MQTT client with a closed outcome set.** `mqtt_wire.py` is pure: it encodes CONNECT (protocol level 4, clean session, username, password, retained will), PUBLISH with QoS 1 and retain, SUBSCRIBE, UNSUBSCRIBE, PINGREQ and DISCONNECT, and decodes CONNACK, PUBACK, SUBACK, UNSUBACK, PINGRESP and inbound PUBLISH, with a remaining-length cap. `mqtt_client.py` owns the socket, like `imap_client.py`: 10-second connect and read timeouts, keepalive 120 seconds, a PINGREQ before any send when 60 seconds passed since the last one, and one QoS 1 publish in flight, waiting for its PUBACK. At the start of every pass the client checks the socket without blocking (a zero-timeout `select`, then reading what is pending); end of stream or a socket error marks the connection broken, so a drop by the MQTT broker is noticed within one 30-second tick, not at the next ping. Every call answers with one value from a closed set: done, refused login (CONNACK code), unreachable, protocol error, or unexpected (class name only); none holds the password or a payload it read. A missing PUBACK counts as a broken connection, so the next pass reconnects and republishes everything; what was sent is never assumed. The client ID is `databroker_shield`. Keepalive trace: the longest pass in MQTT mode is one notify (30 s) plus its entity read (10 s) plus the tick read (10 s); with the 30-second wait that stays under 90 s, well below the 180 s at which the broker drops a client with keepalive 120. Implements R7, R11, R13.
- KTD7. **The MQTT login comes from the Supervisor's services API and is parsed at the boundary.** `GET http://supervisor/services/mqtt` with the `SUPERVISOR_TOKEN` answers the Supervisor envelope `{"result": "ok", "data": {...}}`, and `host`, `port`, `ssl`, `username` and `password` are read from `data`; a body without that envelope is unexpected. A new function in `core_api.py`, with the Supervisor base injected like `core_base`, returns a `MqttLogin` whose password is a `settings.Secret`, or one closed outcome: no MQTT service (400), no access (403), TLS required (`ssl: true`), unavailable, or unexpected. No outcome holds the body. Apps may call `/services*` without `hassio_api`, but only with a `services:` entry; `mqtt:want` was chosen over `mqtt:need` because the app works without a broker and the Supervisor enforces neither. The login is fetched again before every connect, so a reinstalled Mosquitto with a new password is picked up. Implements R13, R15.
- KTD8. **The switch frees the 0.4.0 entity IDs before the first discovery config, and is written only once Home Assistant shows the sensors.** Preconditions: Core answers, `mqtt` is in `components` of `GET /api/config`, and the MQTT login succeeds. The Supervisor's proxy answers only while Core is `RUNNING` (`supervisor/homeassistant/api.py::check_api_state`), so when Core answers, the MQTT integration has finished setting up. Steps:
  1. connect and log in, publishing nothing yet;
  2. list Core's states and `DELETE` every `sensor.databroker_shield_*` state;
  3. if every delete answered done or not found, run the sweep and publish everything (KTD9), then enter a short verifying phase without REST posts;
  4. when the tick read of `sensor.databroker_shield_work_mailbox` answers 200 within 60 seconds, write the switch row (KTD1);
  5. if it does not, clear every retained message of the app, post the REST states again, stay on REST, write the KTD11 line, and try again after the next cycle;
  6. if any delete in step 2 was refused, stay on REST and mark the switch as waiting.

  While the switch waits, and on the first pass after the app starts or after Core was seen down, the publisher lists Core's states before any REST post. When no `sensor.databroker_shield_*` state is left and the preconditions hold, it runs steps 3 and 4 instead of posting. A Home Assistant restart therefore switches even though the proxy answered 502 in between; a 201 is never a trigger, because it comes from a post that has just occupied the ID again. Freeing the IDs matters: a REST state that occupies an ID at first registration gives `<id>_2` forever. Verifying before the row is written matters too: an MQTT integration that reads another MQTT broker, or has discovery turned off, would otherwise leave the household without sensors and without a way back. The Supervisor 2026.12.4 proxy routes `DELETE /core/api/...` (`supervisor/api/__init__.py::_register_proxy`), so step 6 is the fallback for older Supervisors and proxies that refuse it. Implements R2, R10.
- KTD9. **Leftovers are found twice: a sweep on the MQTT broker at every connect, and Core's state listing after each cycle.** The sweep subscribes to `homeassistant/sensor/databroker_shield/+/config` and to `databroker_shield/sweep`, publishes a random nonce to `databroker_shield/sweep`, and collects retained configs until the nonce returns, with at most 1,000 messages of at most 64 KiB each. Every collected config that is not desired, and its state and attributes topics, get an empty retained payload; then the client unsubscribes and republishes every desired message. Core's listing (the slice-5 `list_states`) runs at start, after Core answers again, and after each cycle in MQTT mode. A person entity ID that is not desired and whose suffix is a valid `ha_key` (12 lowercase hex characters) is a leftover Home Assistant kept while it missed the empty config; any other ID under the prefix, such as one a user renamed or a `_2`, is skipped, so no user-chosen text ever becomes a topic. The app publishes a config for that key with the blank name "Databroker Shield: entfernte Person", then an empty one, so Home Assistant loads and removes it. Implements R6.
- KTD10. **The publisher keeps one thread and gains an MQTT sync beside the REST sync.** `Publisher` keeps its marks, snapshot read, notify and `Seen` logic. The REST part of `_send_states` becomes `RestSync`, unchanged in behaviour. A new `MqttSync` holds the client, what was published, and the connection state. In MQTT mode a pass does this:
  1. check the open connection (KTD6); if it is broken or absent, fetch the login and connect, then sweep and republish, in the same pass;
  2. if dirty, publish the diff;
  3. on a tick, ping when due, and read `sensor.databroker_shield_work_mailbox` from Core. That read feeds `Seen`, so the notify retry after Core answers again keeps working (R12), and a 404 means Home Assistant does not show the sensors, which writes the KTD11 line instead of a re-push.

  `cli._serve` builds the route from the token and the database; without a token nothing changes from slice 5. Implements R5, R7, R11, R12.
- KTD11. **New log lines, fixed and written only on a change, under the existing `_say` topics.** The lines are:
  - `mqtt: no MQTT broker service; sensors go through the Home Assistant API` (before the switch);
  - `mqtt: no MQTT broker service; sensors are unavailable until the MQTT broker is back` (after the switch);
  - `mqtt: Home Assistant did not show the sensors from the MQTT broker; sensors stay on the Home Assistant API` (KTD8 step 5);
  - `mqtt: the MQTT integration is not set up in Home Assistant; sensors go through the Home Assistant API`;
  - `mqtt: switching the sensors to the MQTT broker`;
  - `mqtt: the switch waits for the next Home Assistant restart (old sensors not deleted: <outcome>)`;
  - `mqtt: sensors go through the MQTT broker`;
  - `mqtt: MQTT broker not reachable (<outcome>); sensors are unavailable until it is`;
  - `mqtt: MQTT broker refused the login (code <n>)`;
  - `mqtt: MQTT broker requires TLS, which this version does not support`;
  - `mqtt: Home Assistant does not show the sensors; check the MQTT integration`.

  `<outcome>` is a closed value as in slice-5 KTD10. No line names a person, a data broker, a topic or a host. In German docs and the glossary the server is "MQTT-Broker" written out in full, and code says `mqtt` (`MqttLogin`, `MqttSync`), never `broker`, which in this codebase means a data broker. Implements R14.
- KTD12. **`homeassistant_api: true` stays.** The brief carried this as a directive; checked once against MQTT. The app still needs it for the notify call, the REST fallback, the switch deletes, the `/api/config` read and the leftover listing. Implements R9, R12.
- KTD13. **Packaging.** `config.yaml` gains `services: - mqtt:want` and version 0.5.0; `pyproject.toml` follows. The AppArmor child profile needs no new rule: `network inet stream` covers TCP to `core-mosquitto`, and `inet dgram` covers its name lookup. The packaging contract test requires exactly `["mqtt:want"]` and keeps every forbidden key. The security rating formula does not count `services`; the human check confirms 8. Implements R15.
- KTD14. **The Docker smoke run proves both routes against fakes.** `smoke_fakes.py` imports the fake MQTT broker from `tests/mqtt_fake.py`, as it already imports `tests/imap_fake.py`, and serves it on port 1883 with the network alias `core-mosquitto`. That one fake checks a sentinel login, keeps retained messages, answers SUBSCRIBE with retained delivery and `+` wildcards, delivers the app's own sweep nonce back, acks QoS 1, answers PINGREQ, publishes the will on an abrupt close, and records every packet. The smoke control port can make it drop all connections, refuse logins and dump what it holds. The fake Supervisor answers `/services/mqtt` with sentinel credentials or 400. The fake Core answers `/api/config` with `components` that include `mqtt` or not, and answers a state read for an entity whose retained config names it as `default_entity_id`, as Home Assistant would; a control action turns that off, as for an MQTT integration that reads another MQTT broker. Implements AE1–AE8 in the built image.

### High-Level Technical Design

Sensor route and its transitions (KTD1, KTD8, KTD11):

```mermaid
stateDiagram-v2
  [*] --> Rest: no switch row
  [*] --> Mqtt: switch row present
  Rest --> Rest: no MQTT service, or mqtt missing in components, or MQTT login fails
  Rest --> Switching: at start or after a cycle, all preconditions hold
  Switching --> Verifying: own REST states deleted, sweep done, everything published
  Switching --> Waiting: a delete refused
  Waiting --> Waiting: listing before each REST post still finds own states
  Waiting --> Verifying: listing finds no own state, preconditions hold
  Verifying --> Mqtt: Core shows the work mailbox sensor within 60 s, switch row written
  Verifying --> Rest: not shown, retained messages cleared, REST states posted again
  Mqtt --> Mqtt: MQTT broker down, entities unavailable, retry every tick
```

The pass in MQTT mode (KTD9, KTD10):

```mermaid
sequenceDiagram
  participant P as Publisher pass
  participant S as Supervisor
  participant M as MQTT broker
  participant C as Core
  alt not connected
    P->>S: GET /services/mqtt
    P->>M: CONNECT (will offline, retained)
    P->>M: PUBLISH availability online
    P->>M: SUBSCRIBE own configs + sweep, PUBLISH nonce
    M-->>P: retained configs ... nonce
    P->>M: empty retained for leftovers, UNSUBSCRIBE
    P->>M: PUBLISH every desired config, state, attributes
  end
  opt dirty
    P->>M: PUBLISH diff (QoS 1, retained)
  end
  opt tick
    P->>M: PINGREQ when due
    P->>C: GET state of the work mailbox sensor
  end
  opt after a cycle or Core answers again
    P->>C: GET /api/states (leftovers), notify as in slice 5
  end
```

### Output Structure

New files only; existing files are listed per unit.

```text
databroker_shield/src/databroker_shield/
  mqtt_wire.py        pure MQTT 3.1.1 packet codec
  mqtt_client.py      socket, timeouts, keepalive, closed outcomes
  ha_discovery.py     pure: sensor specs to retained messages, diff, leftovers
databroker_shield/tests/
  mqtt_fake.py        in-process fake MQTT broker for unit tests
  test_mqtt_wire.py
  test_mqtt_client.py
  test_ha_discovery.py
```

### System-Wide Impact

- **0.4.0 users without Mosquitto:** nothing changes; the REST path keeps its slice-5 tests as regression (R9).
- **0.4.0 users with Mosquitto:** their cards keep working, but friendly names gain the device prefix and the entities show unavailable while the app is stopped (KTD4, KTD5). The update is one-way because of migration 7.
- **Panel:** unchanged; it still never talks to Home Assistant, and its `on_change` keeps waking the publisher.
- **Slice 6a:** its U9 adds attributes on `SensorSpec` and both routes carry them; its migration number moves (U6).
- **Backups:** the app's backup gains the switch row; Mosquitto's backup holds retained person names until its next autosave after a delete (KTD2).
- **Trust boundary:** the app gains a second outbound channel and a second secret. The MQTT password stays in memory as a `Secret` and leaves only in CONNECT (R13).

### Assumptions

- Home Assistant processes a retained config followed by an empty one on the same topic in order, so a leftover registry entry is loaded and then removed (KTD9). Not verified against Core; the human step "stop Home Assistant, delete a person" in Definition of Done checks it.
- A user who changes the work mailbox sensor's entity ID gets the visibility line of KTD11 once, although the sensor is shown. Accepted: the entity ID is the one 0.4.0 cards use, and DOCS says to keep it.
- The Mosquitto service's `host` is `core-mosquitto`, resolvable from the app container. The app uses whatever `host` the services API returns.
- Few 0.4.0 installs exist, but the switch keeps their entity IDs because the brief names existing dashboard cards.
- Showing entities as unavailable while the app is stopped is wanted (R8), although the values stay true. It tells the user the app is not running.
- The 30-second tick read of one sensor keeps its slice-5 cost and also serves the visibility check.

### Sequencing

U1, U2 and U5 have no new dependencies and can go first. U3 needs U2. U4 needs U1. U6 needs nothing new. U7 needs U3, U4, U5 and U6. U8 needs U7. U9 needs U8. U10 comes last and documents what U1–U9 built.

---

## Implementation Units

| U-ID | Title | Files touched | Depends on |
|---|---|---|---|
| U1 | One sensor description for both routes | `ha_state.py` | – |
| U2 | MQTT packet codec | `mqtt_wire.py` | – |
| U3 | MQTT client and in-process fake | `mqtt_client.py`, `tests/mqtt_fake.py` | U2 |
| U4 | Discovery messages, diff and leftovers | `ha_discovery.py` | U1 |
| U5 | MQTT login and Core config read | `core_api.py`, `cli.py` | – |
| U6 | Persisted switch | `store.py`, `ha_store.py` | – |
| U7 | Sensor route in the publisher | `ha_publisher.py`, `cli.py` | U3, U4, U5, U6 |
| U8 | App configuration | `config.yaml`, `pyproject.toml`, `tests/test_app_package.py` | U7 |
| U9 | Fake MQTT broker in the Docker smoke run | `scripts/smoke_fakes.py`, `scripts/smoke_core.py`, `scripts/docker_smoke.sh` | U8 |
| U10 | Documentation | `DOCS.md`, `README.md`, `CHANGELOG.md`, `docs/*` | U1–U9 |

All source paths below are under `databroker_shield/`.

### U1. One sensor description for both routes

**Goal:** a pure `SensorSpec` per sensor that both REST bodies and MQTT messages derive from.

**Requirements:** R3, R4; KTD3, KTD4.

**Dependencies:** none.

**Files:**
- `databroker_shield/src/databroker_shield/ha_state.py`
- `databroker_shield/tests/test_ha_state.py`

**Approach:**
1. Add `SensorSpec` (frozen, slots, keyword-only) and `sensor_specs(snapshot)`, ordered by entity ID.
2. The state is a closed type: a count or unknown, so "unknown" is never a free string.
3. Rebuild `desired_states` on top of `sensor_specs`; REST bodies stay byte-identical.

**Execution note:** characterization first: pin today's `desired_states` output for persons, renamed persons and every cycle outcome before refactoring.

**Patterns to follow:** `ha_state.desired_states`, `CycleOutcome`, `clean_name`.

**Test scenarios:**
- The existing `test_ha_state.py` scenarios pass unchanged.
- A snapshot with two persons and a finished scan yields three specs with the 0.4.0 entity IDs, names, icons, units and attributes.
- The work mailbox spec has state unknown and no cycle attributes before the first cycle, and unknown while `scan_finished` is false.
- Only the work mailbox spec carries a state class.
- A name with a line break and 200 characters is cleaned and cut as in slice 5.

**Verification:** both test runners green; `ha_state.py` stays in mutation scope with no survivors.

### U2. MQTT packet codec

**Goal:** pure encoding and decoding of the MQTT 3.1.1 packets the app uses.

**Requirements:** R7, R13; KTD5, KTD6.

**Dependencies:** none.

**Files:**
- `databroker_shield/src/databroker_shield/mqtt_wire.py`
- `databroker_shield/tests/test_mqtt_wire.py`

**Approach:**
1. Encoders take typed values (topic, payload bytes, packet ID 1–65535, a `Secret` password) and return bytes.
2. A decoder reads one packet from a byte reader into a closed set of packet values; anything else is a protocol error value.
3. The CONNECT encoder is the only place that reveals the password.

**Execution note:** test-first against byte strings taken from the MQTT 3.1.1 specification examples.

**Patterns to follow:** `imap_wire.py` (pure wire module beside the socket client).

**Test scenarios:**
- CONNECT with username, password, clean session and a retained will `offline` encodes the flag byte `0xE6` and the fields in specification order.
- PUBLISH QoS 1 retained encodes header `0x33` and the packet ID; an empty payload encodes a zero-length message.
- Remaining length round-trips at 0, 127, 128, 16,383, 16,384 and 2,097,151; five length bytes are a protocol error.
- CONNACK with return codes 0, 4 and 5 decodes to accepted and refused with the code.
- An inbound PUBLISH QoS 0 decodes topic and payload; one above the 64 KiB cap is a protocol error.
- `repr` of any encoded CONNECT holder shows no password.

**Verification:** both runners green; module in mutation scope with no survivors.

### U3. MQTT client and in-process fake

**Goal:** a socket client with timeouts, keepalive and closed outcomes, and an in-process fake MQTT broker for tests.

**Requirements:** R7, R8, R11, R13; KTD5, KTD6.

**Dependencies:** U2.

**Files:**
- `databroker_shield/src/databroker_shield/mqtt_client.py`
- `databroker_shield/tests/mqtt_fake.py` (also used by the smoke run, KTD14, so it records packets and can drop connections and refuse logins)
- `databroker_shield/tests/test_mqtt_client.py`
- `databroker_shield/pyproject.toml` (`mqtt_client.py` into `do_not_mutate`, like `imap_client.py`)

**Approach:**
1. `connect(login, will)` opens the socket with a 10-second timeout, sends CONNECT and reads CONNACK.
2. `publish`, `subscribe_and_collect(filters, nonce, limits)`, `unsubscribe`, `ping_if_due(now)` and `close(offline_payload)` each return a closed outcome.
3. Inbound packets other than the awaited one are skipped while waiting.
4. Any socket error closes the connection and returns unreachable with its class name only.

**Patterns to follow:** `imap_client.py` and `tests/imap_fake.py` (threaded fake server).

**Test scenarios:**
- Against the fake, connect, publish retained and close leave the retained message and `offline` on the availability topic.
- A wrong password gets refused login with code 5; the outcome and its `str` hold no password.
- A fake that never answers CONNACK gets unreachable after the timeout.
- A fake that drops the connection after CONNACK makes the next publish answer unreachable.
- After the fake drops an idle connection, the non-blocking check at the next pass reports it broken with no ping due.
- `ping_if_due` sends PINGREQ only when 60 seconds passed since the last send, on an injected clock.
- `subscribe_and_collect` returns the retained configs present before the nonce and stops at 1,000 messages.
- Abruptly closing the socket makes the fake publish the will `offline`.

**Verification:** both runners green; branch coverage of the module at least 95 %.

### U4. Discovery messages, diff and leftovers

**Goal:** a pure mapping from sensor specs to the desired retained messages, their diff, and the leftover plans.

**Requirements:** R1–R4, R6; KTD2, KTD3, KTD4, KTD9.

**Dependencies:** U1.

**Files:**
- `databroker_shield/src/databroker_shield/ha_discovery.py`
- `databroker_shield/tests/test_ha_discovery.py`

**Approach:**
1. `desired_messages(specs, version)` returns topic to payload bytes for every config, state, attributes topic, in a stable order with configs first.
2. `diff(desired, published)` returns publishes and clears; clears for a person cover config, state and attributes.
3. `sweep_clears(found_config_topics, desired)` returns the clears for undesired configs found on the MQTT broker; only topics under the app's own prefix count.
4. `ghost_removal(ha_key)` returns the blank config, then the empty config.

**Patterns to follow:** `ha_state.diff`, `ha_state.desired_states`.

**Test scenarios:**
- Covers AE1. A person spec yields a config with `unique_id` `databroker_shield_person_<key>`, `default_entity_id` `sensor.databroker_shield_person_<key>`, the device block, origin, availability topic, `unit_of_measurement` `Broker`, no state class and no `object_id`.
- Covers AE8. The work mailbox before the first cycle yields state `None` and attributes `{}`.
- After a cycle whose scan failed and with no finished scan, it yields state `None` and the three attributes; after a finished scan, the number.
- A renamed person changes only that person's config in the diff.
- A removed person yields three clears and nothing else.
- A sweep that found a config for an unknown key and one for a desired key clears only the first.
- No topic contains a name; a person name with `/`, `+` and `#` changes only the config payload.
- Payloads are byte-identical for equal input, so a republish is idempotent.

**Verification:** both runners green; module in mutation scope with no survivors.

### U5. MQTT login and Core config read

**Goal:** read the MQTT login from the Supervisor and Core's components, both as closed outcomes without secrets.

**Requirements:** R9, R13, R15; KTD7, KTD8.

**Dependencies:** none.

**Files:**
- `databroker_shield/src/databroker_shield/core_api.py`
- `databroker_shield/src/databroker_shield/cli.py` (`_Env` gains the Supervisor base, default `http://supervisor`)
- `databroker_shield/tests/test_core_api.py`
- `databroker_shield/tests/test_cli.py`

**Approach:**
1. `mqtt_login()` calls `GET <supervisor>/services/mqtt` and parses `host`, `port`, `ssl`, `username` and `password` from the envelope's `data` (KTD7) into `MqttLogin`.
2. `core_config()` calls `GET /api/config` and returns whether `mqtt` is an exact entry of `components`.
3. Both reuse `CoreApi._call`, its size cap and its outcome mapping.

**Patterns to follow:** `CoreApi.list_states`, `_states_listed`, `settings.Secret`.

**Test scenarios:**
- A 200 envelope `{"result": "ok", "data": {...}}` with a sentinel password yields `MqttLogin` whose `repr` and `str` hide the password.
- A 200 body with the fields at the top level, without the envelope, yields unexpected.
- 400 yields no MQTT service, 403 no access, 502 unavailable, a body with `ssl: true` TLS required.
- A body missing `port` or with a non-string password yields unexpected, and the outcome holds no part of the body.
- `components` with `mqtt` yields set up; with only `sensor.mqtt` it does not.
- The sentinel token and password appear in no outcome, exception chain or log line of any of these calls.

**Verification:** both runners green.

### U6. Persisted switch

**Goal:** migration 7 records the switch to MQTT once and for good.

**Requirements:** R10, R11; KTD1.

**Dependencies:** none.

**Files:**
- `databroker_shield/src/databroker_shield/store.py`
- `databroker_shield/src/databroker_shield/ha_store.py`
- `databroker_shield/tests/test_store.py`
- `databroker_shield/tests/test_ha_store.py`

**Approach:**
1. Migration 7 adds a single-row table (`CHECK (id = 1)`) with `mqtt_since`.
2. `ha_store` gains `sensor_route(conn)` and an idempotent `record_mqtt_switch(conn, now)` that keeps the first time.
3. If slice 6a lands first and takes migration 7, this becomes the next free number.

**Patterns to follow:** migration 6 (`notified_broker`), `ha_store.record_sent`, `store.transaction`.

**Test scenarios:**
- A fresh database and an upgraded 0.4.0 database both read route `Rest`.
- Recording twice keeps the first time.
- A second row is rejected by the CHECK.
- A database at version 7 opened by a build with six migrations stops with the existing "schema too new" error.

**Verification:** both runners green.

### U7. Sensor route in the publisher

**Goal:** the publisher sends sensors by REST or MQTT according to the route, switches once, and keeps notifications as they are.

**Requirements:** R5–R12, R14; KTD1, KTD5, KTD8, KTD9, KTD10, KTD11.

**Dependencies:** U3, U4, U5, U6.

**Files:**
- `databroker_shield/src/databroker_shield/ha_publisher.py`
- `databroker_shield/src/databroker_shield/cli.py`
- `databroker_shield/tests/test_ha_publisher.py`
- `databroker_shield/tests/test_cli.py`

**Approach:**
1. Move the REST part of `_send_states`, `_list_stale`, `_push` and `_remove` behind `RestSync` without changing behaviour.
2. Add `MqttSync` with the pass of KTD10 and the leftover handling of KTD9.
3. The route check of KTD8 runs at start and after each cycle while the route is `Rest`; the switch phase (idle, waiting, verifying with its deadline) is an in-memory closed value on the publisher, not persisted.
4. `PublisherThread.stop` closes the MQTT connection with retained `offline`.
5. `cli._serve` passes the MQTT client factory and the Supervisor base, injected so tests use the fake.

**Execution note:** start with failing publisher tests that pin AE1, AE2 and AE6 with a fake Core and the in-process fake MQTT broker; keep every slice-5 publisher test green untouched as the REST regression.

**Patterns to follow:** `Publisher._pass`, `_saw`, `_say`, `Topic`, `_unrecorded`.

**Test scenarios:**
- Covers AE1. With REST states of two persons and every precondition holding, the first pass deletes both and the work mailbox state and publishes; once the tick read answers 200 the switch is recorded, and no `post_state` follows in any later pass.
- With retained configs already on the fake MQTT broker and the switch row missing (a restored backup), the switch deletes every own REST state, and if the tick read then answers 404 it rolls back and succeeds on the next cycle.
- When the tick read keeps answering 404 for 60 seconds after publishing, the app clears its retained messages, posts the REST states again, writes the KTD8 step 5 line once, records no switch, and tries again after the next cycle.
- Covers AE2. With every delete answering 405, the route stays `Rest`, the waiting line is written once, and REST sync continues. Then the fake Core answers 502 for two ticks and comes back with no states: the first pass after it lists, finds no own state, publishes and records the switch with zero REST posts.
- The first pass after app start with a waiting switch and no own REST states in Core switches without a REST post.
- Covers AE7. With the services API answering 400, passes behave exactly as slice 5 and no connection is attempted.
- With `mqtt` missing from components, the route stays `Rest` and the integration line is written once.
- Covers AE3. A panel delete clears that person's three topics in the next pass.
- A person sensor listed by Core but not desired gets the blank config and then the empty one; the blank config holds no name.
- A listed `sensor.databroker_shield_person_erika` or `sensor.databroker_shield_person_0123456789ab_2` yields no publish.
- Covers AE4. After the fake drops an idle connection, the next pass notices it, reconnects, sweeps and republishes everything in that pass, and writes the "sensors go through the MQTT broker" line once.
- With the route `Mqtt` and the services API answering 400, the pass writes the after-the-switch "no MQTT broker service" line, makes no REST post and retries next tick.
- Covers AE6. With the route `Mqtt`, a 502 on the tick read marks Core down, and the digest goes out on the first tick that reads 200.
- A 404 on the tick read in MQTT mode writes the visibility line and does not re-push.
- A CONNACK with code 5 writes the refused-login line once, and the next tick fetches the login again before reconnecting.
- A services answer with `ssl: true` writes the TLS line once and opens no connection.
- A pass that raises inside `MqttSync` writes `ha: unexpected <Class>` and the thread keeps running.
- Covers AE5. A sentinel MQTT password and token appear in no log line, database file, Core request or published payload in any of the scenarios above.

**Verification:** both runners green; the pass logic of `ha_publisher.py` in mutation scope with no survivors, as in slice 5.

### U8. App configuration

**Goal:** the app may read the MQTT service and is released as 0.5.0.

**Requirements:** R15; KTD13.

**Dependencies:** U7.

**Files:**
- `databroker_shield/config.yaml`
- `databroker_shield/pyproject.toml`
- `databroker_shield/tests/test_app_package.py`

**Approach:**
1. Add `services: - mqtt:want` and bump `version` to 0.5.0 in both files.
2. The contract test requires `services` to be exactly `["mqtt:want"]`, keeps every forbidden key, and keeps the stdlib and no-SMTP checks.

**Execution note:** packaging; the contract test and the Docker smoke run are the proof.

**Test scenarios:**
- The contract test fails with `mqtt:need`, with a second service, and without `services`.
- `config.yaml` and `pyproject.toml` versions match.

**Verification:** the packaging contract test is green under both runners.

### U9. Fake MQTT broker in the Docker smoke run

**Goal:** the built image proves both routes end to end against fakes.

**Requirements:** R1–R14 in the built image; KTD14.

**Dependencies:** U8.

**Files:**
- `databroker_shield/scripts/smoke_fakes.py`
- `databroker_shield/scripts/smoke_core.py`
- `databroker_shield/scripts/docker_smoke.sh`

**Approach:**
1. Extend `smoke_fakes.py` with the fake MQTT broker imported from `tests/mqtt_fake.py`, the `/services/mqtt` envelope and `/api/config`, as KTD14 describes, sharing one process so the fake Core can read the fake broker's retained configs.
2. Give the fakes container the alias `core-mosquitto`.
3. Add `smoke_core.py` modes for each AE, reading the fake broker over the control port.
4. The run starts once in REST mode (service off) to create 0.4.0-style states, then restarts the app with the service on.

**Execution note:** smoke-first; each new mode is a check that exits non-zero on the first violation, like the existing modes.

**Test scenarios:**
- Covers AE1, AE7. REST run first, then the switch: REST states deleted, configs retained with unique IDs and the 0.4.0 entity IDs, no REST post afterwards.
- Covers AE2. With `refuse-delete`, REST stays until the fake Core answers 502 for a while and comes back without states, then MQTT without a REST post.
- With the fake Core set to never show MQTT entities, the switch rolls back within 60 seconds: no retained message of the app is left on the fake MQTT broker, the REST states are back, and the KTD8 step 5 line is in the log.
- Covers AE3. Panel delete clears the person's topics within 15 seconds; a CLI delete while the app is stopped is cleared at start.
- Covers AE4. Dropping the fake broker's connections brings a full republish within 45 seconds; stopping the container leaves `offline` retained.
- Covers AE5. The sentinel MQTT password appears only in the fake broker's record of CONNECT, and nowhere in the app log, `/data`, Core requests or any payload.
- Covers AE6. The 502 window with pending notices sends the digest once after recovery, in MQTT mode.
- Covers AE8. Before the first finished scan the work mailbox state topic holds `None`.

**Verification:** `scripts/docker_smoke.sh` exits 0 and leaves no container, network or image tag other than `local/databroker-shield`.

### U10. Documentation

**Goal:** users can set up the device, and the project's own docs describe the new route.

**Requirements:** R14, R16; KTD11, KTD2 call-out.

**Dependencies:** U1–U9.

**Files:**
- `databroker_shield/DOCS.md`
- `databroker_shield/README.md`
- `databroker_shield/CHANGELOG.md`
- `README.md`
- `docs/installation.md`
- `docs/konzept.md`
- `docs/glossar.md`

**Approach:**
1. DOCS.md, English, no emoji: a section "Sensors as a device" with setup (install Mosquitto, confirm the MQTT integration, restart the app, one Home Assistant restart if the log says the switch waits), adding the device to a dashboard, what changes from 0.4.0 (device prefix in names, entities editable, unavailable while the app is stopped), who can read retained names on the MQTT broker, one instance only, and the new log lines.
2. Rewrite the "When the sensors change" and "Sensors on the dashboard" parts for both routes; the tile card YAML stays valid.
3. CHANGELOG 0.5.0 and the README feature line, English.
4. `docs/konzept.md` (German): the HA-Anbindung row, slice table, the "Geheimnisse" rule for the MQTT password, and close the open point about discovery through HACS.
5. `docs/glossar.md` (German): MQTT-Broker, Sensor-Weg, Discovery, Gerät; the Sensor entry gains the unique ID.
6. `docs/installation.md` (German): the Mosquitto steps and the human checks.

**Test expectation:** none -- documentation; the reviewer checks it against KTD11 and R16.

**Verification:** every log line of KTD11 appears in DOCS.md; no public text contains emoji or household data.

---

## Verification Contract

All commands run from `databroker_shield/` with the pinned Python 3.14, except the smoke run.

| Gate | Command | Applies to | Passes when |
|---|---|---|---|
| Tests (pytest) | `uv run pytest -q` | every unit | all green |
| Tests (stdlib runner) | `uv run python -m unittest discover -s tests` | every unit | all green, same count as pytest |
| Coverage | `uv run coverage run -m pytest && uv run coverage report` | U1–U7 | at least 95 % branch coverage on `src/` |
| Lint and format | `uv run ruff check src tests scripts` and `uv run ruff format --check src tests scripts` | U1–U9 | no findings |
| Duplication | `uv run pylint --disable=all --enable=duplicate-code src` | U1–U7 | 10.00/10 |
| Mutation | `uv run mutmut run` with `ha_state.py`, `ha_discovery.py`, `mqtt_wire.py`, `ha_store.py` and the pass logic of `ha_publisher.py` in scope | U1, U2, U4, U6, U7 | no surviving mutants, or each survivor justified in the commit message |
| Secret leak | the sentinel scenarios of U2, U3, U5, U7 and U9 | those units | token, app password and MQTT password absent from every log, file, request and payload except CONNECT |
| Packaging contract | `tests/test_app_package.py` under both runners | U8 | green |
| Docker smoke | `scripts/docker_smoke.sh` on the dev Mac | U9, re-run after U10 | exits 0 and cleans up |
| In Home Assistant | the user follows `docs/installation.md` | after U10 | the human checks below hold |

---

## Definition of Done

- AE1–AE8 pass in the Docker smoke run and in-process in the units named above.
- Every unit's scenarios pass under both runners, and every automated gate passes.
- Every slice-5 test passes unchanged in REST mode.
- No test or smoke run contacts a real MQTT broker, Home Assistant, GitHub or mail server; every login, token, password, name and address in the repository is invented, with `example.org`-style domains.
- No runtime dependency outside the standard library, no custom integration, no JavaScript.
- One commit per unit in Sequencing order, each with why, what and proof, staged by explicit path, with no AI named as author or co-author. The untracked `*.sh`, `umzug-*.md` and `.impeccable/` stay untouched; nothing is pushed.
- No dead code or leftovers from abandoned attempts in the diff.
- The action log for the run is reported at the end, as ub-mode requires.
- Human steps, done by the user:
  - install the Mosquitto broker app and confirm the discovered MQTT integration;
  - copy the clean tree into `local_apps`, rebuild and start 0.5.0; the Info tab still shows rating 8;
  - see the device "Databroker Shield" with every person sensor and the work mailbox sensor, the 0.4.0 entity IDs, and no `_2` entity; if the log says the switch waits, restart Home Assistant once and check again;
  - add the device to a dashboard with "Add to dashboard"; the existing tile cards still show state, `drafts`, `scan` and `last_cycle`;
  - delete a person on the panel and see the entity and its registry entry disappear;
  - with the app on MQTT, stop Home Assistant, delete a person on the panel, start Home Assistant, wait for the next cycle, and see that person's entity and registry entry gone (checks the KTD9 assumption);
  - stop the app and see the entities unavailable; start it and see them back;
  - restart Home Assistant and see the entities back without a REST post in the app log;
  - trigger a notification and receive it as before.

---

## Open Questions

None blocks implementation; each has a default the plan already follows.

- Q1. Are retained person names on the MQTT broker acceptable, given that every HA login, every app with MQTT access and Mosquitto's backups can read them? Default: yes, names only in config payloads, never in topics, cleared on delete, and DOCS says who can read them.
- Q2. Should there be a way back from MQTT to REST after the switch? Default: no; a follow-up adds a command if a user needs it.
- Q3. Should the device gain diagnostic entities (last cycle, sync, scan)? Default: no; the attributes stay as in 0.4.0, and the entities are a follow-up.
- Q4. Should a person's entity name drop "zutreffende Broker" now that the device name precedes it? Default: keep "<Name>: zutreffende Broker", so the meaning stays explicit.
- Q5. Should the switch also run on a timer while the route is `Rest`, so a newly installed Mosquitto is picked up without an app restart? Default: no; it runs at start and after each cycle, and DOCS says to restart the app.
- Q6. Should the entities show as unavailable while the app is stopped (R8, KTD5), unlike the REST sensors of 0.4.0, which kept their last value? Default: yes, so a stopped app is visible; dropping the availability topic would keep the last values instead.

---

## Appendix

### Sources

- Home Assistant MQTT discovery and sensor docs, core 2026.12.2 source:
  - `default_entity_id` since 2025.10.0; `object_id` removed in 2026.4.0; honoured at first registration (`components/mqtt/entity.py`).
  - A state occupying the ID gives `<id>_2` (`helpers/entity.py::async_generate_entity_id`, `helpers/entity_registry.py::_entity_id_available`).
  - A REST state on a registered but not yet loaded entity makes the platform refuse it (`helpers/entity_platform.py::_entity_id_already_exists`).
  - An empty retained config removes the entity, its registry entry and an empty device (`components/mqtt/entity.py`, `components/mqtt/util.py::async_cleanup_device_registry`).
  - Blocked JSON attributes and the `None` payload for unknown (`components/mqtt/entity.py::MQTT_ATTRIBUTES_BLOCKED`, `components/mqtt/sensor.py`).
  - https://www.home-assistant.io/integrations/mqtt/
- Supervisor 2026.12.4: `/services*` reachable without `hassio_api` (`api/middleware/security.py`), access needs a `services:` entry and answers 400 without a provider (`api/services.py`), `need` is not enforced, the proxy routes `DELETE` and answers only while Core is `RUNNING` (`api/__init__.py::_register_proxy`, `homeassistant/api.py::check_api_state`).
- app-mosquitto 7.1.3: `addons` login over plain 1883, retained persistence in `/data` with a 30-minute autosave, authentication through HA users without ACLs.
- MQTT 3.1.1 (OASIS): keepalive 1.5x rule, will flags, QoS 1 PUBACK.
- Repository: `ha_state.py`, `ha_publisher.py`, `core_api.py`, `store._MIGRATIONS` (six migrations), `scripts/smoke_fakes.py` (`CoreState.delete_status`), `tests/imap_fake.py`, `repository.yaml` URL; slice-5 plan KTD2–KTD13; slice-6a plan U9 and migration 7.

### Risks

| Risk | Mitigation |
|---|---|
| A duplicate `_2` entity from a REST state still in place at first registration | delete first, or wait for a Core restart (KTD8); no REST post after the switch (KTD1) |
| Sensors vanish when the MQTT integration is not set up, reads another MQTT broker or has discovery off | switch only with `mqtt` in components, and write the switch row only after Core shows the sensor; otherwise back to REST (KTD8) |
| A deleted person's name stays in the entity registry | sweep at connect and Core listing after each cycle (KTD9) |
| The LWT flaps entities while a pass blocks | keepalive 120 s against a longest pass under 90 s (KTD6) |
| Names readable by every MQTT login and backup | names only in payloads, cleared on delete, documented (KTD2, Q1) |
| Slice 6a collides on `ha_state.py` and migration 7 | 6a's U9 builds on `SensorSpec`; the migration takes the next free number (U6) |
| A downgrade to 0.4.0 after the update | the existing "schema too new" error stops it, as with every migration |
