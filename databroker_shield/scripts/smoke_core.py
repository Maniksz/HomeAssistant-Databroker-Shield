"""Checks against the fake Home Assistant Core of the Docker smoke run.

Runs in a sidecar container from the app image, with ``scripts/`` mounted
read-only, and reads what the fake Core (``smoke_fakes.py``) holds and saw over
its control port. Standard library only; the expected texts are the plan's
(KTD3, KTD6, KTD10), not the app's own constants.

Modes:
  notify    the first cycle's one notification and the work mailbox sensor (AE4)
  restart   Core loses its states; every sensor is back within 45 seconds (AE3)
  entity    print the entity ID of a person's sensor
  mark      print the number of requests recorded so far
  down      Core answers 502 for a number of seconds
  recovery  after the 502 window: start cleanup and a full re-push (AE2, AE3)
  final     every recorded request: paths, token, secrets and notifications (AE4, AE6)
  pending   the first cycle's notice waits out a 502 window, which it then ends,
            and goes out once Core answers again (AE5)
  once      after the app stopped, that notice is still the only notify call (AE5)
  refuse-delete  every state delete answers a status, as a proxy without DELETE
  blanked   a person's sensor Core would not delete was posted once without the name

Prints one ``ok`` line per check; the first violation prints ``FAIL`` and exits 1.
The sentinels come in ``SMOKE_TOKEN`` and ``SMOKE_SENTINEL``. Also imported by
``smoke_ingress.py``, whose panel steps wait on the fake through ``Control``.
"""

import argparse
import dataclasses
import http.client
import itertools
import json
import os
import re
import sys
import time
from collections.abc import Callable

CORE_PATH = "/core/api"
OWN_PREFIX = "sensor.databroker_shield_"
PERSON_PREFIX = "sensor.databroker_shield_person_"
WORK_MAILBOX = "sensor.databroker_shield_work_mailbox"
NOTIFY_ENTITY = "notify.smoke_phone"
NOTIFY_PATH = f"{CORE_PATH}/services/notify/send_message"
STATE_PATH = re.compile(rf"{CORE_PATH}/states(/[a-z0-9_]+\.[a-z0-9_]+)?")
TITLE = "Databroker Shield"
RESTART_SECONDS = 45
RECOVERY_SECONDS = 60
"""R7: every sensor is back within one minute of Core answering again."""
TICK_SECONDS = 30
"""The publisher's longest wait between two passes; a pass woken earlier is not a tick."""
PENDING_SECONDS = 45
"""After the 502 window ends, the next tick sends the pending notice."""
WOKEN_SECONDS = 15
"""After the cycle's status block, its pass reaches the fake within this time."""


class Failure(Exception):
    pass


def check(condition: bool, message: str) -> None:
    if not condition:
        raise Failure(message)


def ok(message: str) -> None:
    print(f"ok   {message}", flush=True)


@dataclasses.dataclass(frozen=True)
class Dump:
    """The fake's recorded requests, oldest first, and its states."""

    requests: list[dict]
    states: dict[str, dict]
    down_until: float

    def own_states(self) -> dict[str, dict]:
        return {key: value for key, value in self.states.items() if key.startswith(OWN_PREFIX)}

    def person(self, name: str) -> dict | None:
        """The sensor of the person called ``name``, by its display name (KTD3)."""
        shown = f"{name}: zutreffende Broker"
        found = [
            state
            for key, state in self.states.items()
            if key.startswith(PERSON_PREFIX) and state["attributes"]["friendly_name"] == shown
        ]
        check(len(found) <= 1, f"{len(found)} sensors for {name}")
        return found[0] if found else None

    def person_names(self) -> set[str]:
        return {
            state["attributes"]["friendly_name"].removesuffix(": zutreffende Broker")
            for key, state in self.states.items()
            if key.startswith(PERSON_PREFIX)
        }

    def since(self, mark: int) -> list[dict]:
        return self.requests[mark:]

    def notify_requests(self) -> list[dict]:
        """Every read of the notify entity and every notify call."""
        entity = f"{CORE_PATH}/states/{NOTIFY_ENTITY}"
        return [
            request
            for request in self.requests
            if (request["method"], request["path"]) in (("GET", entity), ("POST", NOTIFY_PATH))
        ]

    def notify_calls(self, mark: int = 0) -> list[dict]:
        return [
            request
            for request in self.since(mark)
            if (request["method"], request["path"]) == ("POST", NOTIFY_PATH)
        ]


class Control:
    """The fake Core's control port."""

    def __init__(self, address: str) -> None:
        host, port = address.rsplit(":", 1)
        self.host = host
        self.port = int(port)

    def dump(self) -> Dump:
        answer = json.loads(self._call("GET", "/dump"))
        return Dump(answer["requests"], answer["states"], answer["down_until"])

    def clear(self) -> None:
        self._call("POST", "/clear")

    def down(self, seconds: int) -> None:
        self._call("POST", f"/down?seconds={seconds}")

    def refuse_delete(self, status: int) -> None:
        self._call("POST", f"/delete-status?status={status}")

    def wait(self, ready: Callable[[Dump], bool], seconds: float, what: str) -> Dump:
        """The first dump for which ``ready`` holds; fails after ``seconds``."""
        deadline = time.monotonic() + seconds
        while True:
            dump = self.dump()
            if ready(dump):
                return dump
            check(time.monotonic() < deadline, f"not within {seconds:g} s: {what}")
            time.sleep(0.2)

    def _call(self, method: str, path: str) -> bytes:
        connection = http.client.HTTPConnection(self.host, self.port, timeout=10)
        try:
            connection.request(method, path)
            response = connection.getresponse()
            body = response.read()
        finally:
            connection.close()
        check(response.status == 200, f"control {path} answered {response.status}")
        return body


def notify(control: Control, message: str, brokers: int) -> None:
    """The first cycle sends one digest and shows the mailbox's brokers on its sensor."""
    dump = control.wait(lambda dump: dump.notify_calls(), 15, "a notify call")
    calls = dump.notify_calls()
    check(len(calls) == 1, f"{len(calls)} notify calls after the first cycle")
    body = json.loads(calls[0]["body"])
    expected = {"entity_id": NOTIFY_ENTITY, "title": TITLE, "message": message}
    check(body == expected, f"notify body is {body}")
    index = dump.requests.index(calls[0])
    check(
        any(
            (request["method"], request["path"]) == ("GET", f"{CORE_PATH}/states/{NOTIFY_ENTITY}")
            for request in dump.requests[:index]
        ),
        "no read of the notify entity before the notify call",
    )
    ok(f"AE4: one notify call to {NOTIFY_ENTITY} after reading it: {message!r}")
    mailbox = dump.states.get(WORK_MAILBOX)
    check(mailbox is not None, "no work mailbox sensor")
    attributes = mailbox["attributes"]
    check(mailbox["state"] == str(brokers), f"work mailbox sensor shows {mailbox['state']}")
    check(
        (attributes["sync"], attributes["scan"]) == ("ok", "done"),
        f"work mailbox outcome {attributes['sync']}/{attributes['scan']}",
    )
    check("last_cycle" in attributes, "work mailbox sensor has no last_cycle")
    ok(f"the work mailbox sensor shows {brokers} broker(s), sync ok, scan done")


def restart(control: Control) -> None:
    """Core restarts and loses every state; the publisher brings all of them back."""
    before = control.dump().own_states()
    check(WORK_MAILBOX in before, "no work mailbox sensor before the restart")
    check(any(key.startswith(PERSON_PREFIX) for key in before), "no person sensor to lose")
    control.clear()
    started = time.monotonic()
    control.wait(lambda dump: dump.own_states() == before, RESTART_SECONDS, "every sensor back")
    back = time.monotonic() - started
    ok(f"AE3: after Core lost its states, all {len(before)} sensors are back after {back:.0f} s")


def entity(control: Control, name: str) -> None:
    sensor = control.dump().person(name)
    check(sensor is not None, f"no sensor for {name}")
    print(sensor["entity_id"], flush=True)


def recovery(control: Control, mark: int, gone: str) -> None:
    """The outage after ``mark`` ended; the stale sensor went and every sensor was re-sent."""
    dump = control.dump()
    requests = dump.since(mark)
    down = [index for index, request in enumerate(requests) if request["status"] == 502]
    check(len(down) >= 2, f"Core answered 502 {len(down)} times during the outage")
    ok(f"Core answered 502 {len(down)} times during the outage")
    after = requests[down[-1] + 1 :]
    deletes = [
        request
        for request in after
        if (request["method"], request["path"], request["status"])
        == ("DELETE", f"{CORE_PATH}/states/{gone}", 200)
    ]
    check(len(deletes) == 1 and gone not in dump.states, f"{gone} was not deleted once")
    ok(f"AE2: the sensor of the person deleted while the app was stopped is gone ({gone})")
    sent = {
        request["path"].removeprefix(f"{CORE_PATH}/states/"): request["at"]
        for request in after
        if request["method"] == "POST" and request["status"] in (200, 201)
    }
    own = dump.own_states()
    check(own and own.keys() <= sent.keys(), f"not re-sent: {sorted(own.keys() - sent.keys())}")
    latest = max(sent[key] for key in own) - dump.down_until
    check(latest <= RECOVERY_SECONDS, f"the last sensor came {latest:.0f} s after the outage")
    ok(f"AE3: all {len(own)} sensors re-sent {latest:.0f} s after Core answered again")


def blanked(control: Control, mark: int, entity: str, name: str) -> None:
    """Core refused the delete; the sensor was posted once as unavailable, without the name."""
    dump = control.dump()
    path = f"{CORE_PATH}/states/{entity}"
    requests = [request for request in dump.since(mark) if request["path"] == path]
    deletes = [request["status"] for request in requests if request["method"] == "DELETE"]
    check(deletes and set(deletes) == {405}, f"deletes of {entity} answered {deletes}")
    posts = [request for request in requests if request["method"] == "POST"]
    check(len(posts) == 1, f"{len(posts)} posts of {entity} after the delete was refused")
    expected = {
        "entity_id": entity,
        "state": "unavailable",
        "attributes": {"friendly_name": "Databroker Shield: entfernte Person"},
    }
    check(dump.states.get(entity) == expected, f"{entity} holds {dump.states.get(entity)}")
    check(dump.person(name) is None, "a sensor still shows the deleted person's name")
    ok(f"RR1: DELETE answered 405, so {entity} was posted once as unavailable without the name")


def woken_in_outage(dump: Dump) -> bool:
    """A pass woken by the cycle met the outage: two 502 answers less than a tick apart.

    Each pass makes one call while Core answers 502, the start pass included, and a
    tick comes a full tick after the pass before it; only the pass the cycle woke
    can come sooner.
    """
    down = [request["at"] for request in dump.requests if request["status"] == 502]
    return any(later - earlier < TICK_SECONDS - 1 for earlier, later in itertools.pairwise(down))


def check_waiting(dump: Dump) -> None:
    """The cycle's pass met the 502 window and nothing about the notice reached Core."""
    check(woken_in_outage(dump), "the pass after the cycle did not meet the 502 window")
    asked = [f"{request['method']} {request['path']}" for request in dump.notify_requests()]
    check(not asked, f"notify requests during the 502 window: {asked}")


def check_sent_once(dump: Dump, message: str) -> None:
    """One notify call, accepted after the window ended and after a read of the entity."""
    during = [request for request in dump.requests if request["at"] < dump.down_until]
    check(during, "no request during the 502 window")
    check(all(request["status"] == 502 for request in during), "Core answered in the window")
    check(
        all(request["at"] > dump.down_until for request in dump.notify_requests()),
        "a notify request during the 502 window",
    )
    calls = dump.notify_calls()
    check(len(calls) == 1, f"{len(calls)} notify calls")
    call = calls[0]
    check(call["status"] == 200, f"Core answered the notify call with {call['status']}")
    body = json.loads(call["body"])
    expected = {"entity_id": NOTIFY_ENTITY, "title": TITLE, "message": message}
    check(body == expected, f"notify body is {body}")
    read = [request for request in dump.notify_requests() if request["method"] == "GET"]
    check(
        any(request["status"] == 200 and request["at"] < call["at"] for request in read),
        "no read of the notify entity before the notify call",
    )


def pending(control: Control, message: str) -> None:
    """The notice waits out the open 502 window; ending it lets the next tick send it."""
    dump = control.wait(woken_in_outage, WOKEN_SECONDS, "the cycle's pass meeting the 502")
    check_waiting(dump)
    ok("AE5: the cycle that found the broker ended while Core answered 502; no notify request")
    control.down(0)
    dump = control.wait(lambda dump: dump.notify_calls(), PENDING_SECONDS, "a notify call")
    check_sent_once(dump, message)
    after = dump.notify_calls()[0]["at"] - dump.down_until
    ok(f"AE5: one notify call {after:.0f} s after Core answered again: {message!r}")


def once(control: Control, message: str) -> None:
    check_sent_once(control.dump(), message)
    ok("AE5: after the app stopped, still one notify call, sent after the 502 window")


def final(control: Control, token: str, secrets: list[str], absent: list[str], mark: int) -> None:
    """Every request went to an allowed path with the token only in its Authorization header."""
    dump = control.dump()
    check(dump.requests, "the fake recorded no request")
    for request in dump.requests:
        where = f"{request['method']} {request['path']}"
        path_ok = request["path"] == NOTIFY_PATH or STATE_PATH.fullmatch(request["path"])
        check(path_ok, f"request to another Core path: {where}")
        check(request["status"] != 401, f"the fake refused the token: {where}")
        headers = request["headers"]
        auth = [value for name, value in headers if name.lower() == "authorization"]
        check(auth == [f"Bearer {token}"], f"Authorization is not the bearer token: {where}")
        others = [value for name, value in headers if name.lower() != "authorization"]
        for text in (request["path"], request["body"], *others):
            check(token not in text, f"the token outside the Authorization header: {where}")
            for secret in secrets:
                check(secret not in text, f"a sentinel in {where}")
        for value in absent:
            check(value not in request["body"], f"{value!r} in the body of {where}")
    ok(f"AE6: {len(dump.requests)} requests to allowed paths; the token only in Authorization")
    ok(f"no sentinel and none of {len(absent)} private values in any request")
    calls = dump.notify_calls()
    check(len(calls) == 1, f"{len(calls)} notify calls in all")
    check(not dump.notify_calls(mark), "a notify call after the second start")
    ok("AE4: one notify call in all, none after the second start")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--control", required=True, help="host:port of the fake's control")
    modes = parser.add_subparsers(dest="mode", required=True)
    notify_parser = modes.add_parser("notify")
    notify_parser.add_argument("--message", required=True)
    notify_parser.add_argument("--brokers", type=int, required=True)
    modes.add_parser("restart")
    modes.add_parser("entity").add_argument("--name", required=True)
    modes.add_parser("mark")
    modes.add_parser("down").add_argument("--seconds", type=int, required=True)
    recovery_parser = modes.add_parser("recovery")
    recovery_parser.add_argument("--since", type=int, required=True)
    recovery_parser.add_argument("--gone", required=True)
    final_parser = modes.add_parser("final")
    final_parser.add_argument("--since", type=int, required=True)
    final_parser.add_argument("--absent", action="append", default=[])
    modes.add_parser("refuse-delete").add_argument("--status", type=int, required=True)
    blanked_parser = modes.add_parser("blanked")
    blanked_parser.add_argument("--since", type=int, required=True)
    blanked_parser.add_argument("--entity", required=True)
    blanked_parser.add_argument("--name", required=True)
    modes.add_parser("pending").add_argument("--message", required=True)
    modes.add_parser("once").add_argument("--message", required=True)
    args = parser.parse_args()
    control = Control(args.control)
    modes_run: dict[str, Callable[[], object]] = {
        "notify": lambda: notify(control, args.message, args.brokers),
        "restart": lambda: restart(control),
        "entity": lambda: entity(control, args.name),
        "mark": lambda: print(len(control.dump().requests), flush=True),
        "down": lambda: control.down(args.seconds),
        "recovery": lambda: recovery(control, args.since, args.gone),
        "refuse-delete": lambda: control.refuse_delete(args.status),
        "blanked": lambda: blanked(control, args.since, args.entity, args.name),
        "final": lambda: final(
            control,
            os.environ["SMOKE_TOKEN"],
            [os.environ["SMOKE_SENTINEL"]],
            args.absent,
            args.since,
        ),
        "pending": lambda: pending(control, args.message),
        "once": lambda: once(control, args.message),
    }
    try:
        modes_run[args.mode]()
    except Failure as failure:
        print(f"FAIL {failure}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
