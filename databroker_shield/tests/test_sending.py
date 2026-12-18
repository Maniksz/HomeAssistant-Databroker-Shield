"""Tests for whether a request may go out, and whether the daily budget lets a mail go now."""

import unittest
from datetime import UTC, datetime, timedelta

from databroker_shield.people import (
    Email,
    HaUser,
    IdentityStatus,
    Person,
    PersonRegion,
    Phone,
    StoredIdentity,
)
from databroker_shield.requests import LetterState, RequestStatus, StoredLetter, StoredRequest
from databroker_shield.sending import (
    Budget,
    Context,
    Held,
    Hold,
    Ledger,
    MailKind,
    Sendable,
    SentMail,
    budget,
    days_for,
    sendable,
)
from databroker_shield.sync import StoredRecord
from databroker_shield.upstream import RecordKind

NOW = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)
DAYS = timedelta(days=1)
SECONDS = timedelta(seconds=1)
EU = PersonRegion(code="eu", listed=True, first_buildout=True)
CALIFORNIA = PersonRegion(code="california", listed=True, first_buildout=True)
WORK_MAILBOX = "shield@example.net"
ERIKA = "erika@example.com"
MAX = "max@example.com"
OWNER = HaUser(id="user-a")


def _active(fields: dict, *, removed: bool = False) -> StoredRecord:
    return StoredRecord(fields=fields, removed=removed)


def _broker(email: str | None, *, removed: bool = False) -> StoredRecord:
    fields = {"name": "Broker", "email": email, "source": None, "same_as": None, "only": []}
    return _active(fields | {"business": False}, removed=removed)


RECORDS = {
    (RecordKind.PLACE, "eu"): _active({"label": "EU", "law": "gdpr", "first_buildout": True}),
    (RecordKind.PLACE, "california"): _active(
        {"label": "California", "law": "ccpa", "first_buildout": True}
    ),
    (RecordKind.LAW, "gdpr"): _active({"name": "GDPR request"}),
    (RecordKind.LAW, "ccpa"): _active({"name": "CCPA request"}),
    (RecordKind.BROKER, "b"): _broker("privacy@example.org"),
    (RecordKind.BROKER, "b-other"): _broker("other@example.org"),
}


def _identity(
    address: str, *, confirmed: bool = True, status: IdentityStatus = IdentityStatus.CURRENT
) -> StoredIdentity:
    verified_at = "2026-12-01T09:00:00+00:00" if confirmed else None
    return StoredIdentity(
        id=1, value=Email(address=address), status=status, verified_at=verified_at
    )


def _person(
    *,
    name: str = "Erika Muster",
    owner: HaUser | None = OWNER,
    identities: tuple[StoredIdentity, ...] = (_identity(ERIKA),),
    regions: tuple[PersonRegion, ...] = (EU,),
) -> Person:
    return Person(id=1, display_name=name, owner=owner, identities=identities, regions=regions)


def _request(broker_key: str = "b", law: str = "gdpr") -> StoredRequest:
    return StoredRequest(
        id=10,
        broker_key=broker_key,
        law=law,
        status=RequestStatus.DRAFT,
        round=1,
        previous_id=None,
    )


def _letter(
    age: timedelta, state: LetterState = LetterState.SENT, broker_key: str = "b"
) -> StoredLetter:
    return StoredLetter(broker_key=broker_key, state=state, created_at=NOW - age)


def _check(
    request: StoredRequest | None = None,
    *,
    person: Person | None = None,
    records: dict = RECORDS,
    letters: tuple[StoredLetter, ...] = (),
    person_addresses: frozenset[str] = frozenset({ERIKA, MAX}),
    work_mailbox: str | None = WORK_MAILBOX,
    now: datetime = NOW,
) -> Sendable | Held:
    request = request or _request()
    context = Context(
        person=person or _person(),
        person_addresses=person_addresses,
        work_mailbox=work_mailbox,
        records=records,
        letters=letters,
        now=now,
    )
    return sendable([request], context)[request]


class SendableTest(unittest.TestCase):
    def test_a_request_that_passes_every_rule_is_sendable_to_the_resolved_address(self) -> None:
        self.assertEqual(_check(), Sendable(recipient="privacy@example.org"))

    def test_every_request_given_gets_its_own_answer(self) -> None:
        gdpr = _request("b", "gdpr")
        ccpa = _request("b-other", "ccpa")
        context = Context(
            person=_person(),
            person_addresses=frozenset({ERIKA}),
            work_mailbox=WORK_MAILBOX,
            records=RECORDS,
            letters=(),
            now=NOW,
        )

        self.assertEqual(
            sendable([gdpr, ccpa], context),
            {gdpr: Sendable(recipient="privacy@example.org"), ccpa: Held(Hold.NO_LONGER_APPLIES)},
        )

    def test_a_person_without_an_owner_is_held(self) -> None:
        self.assertEqual(_check(person=_person(owner=None)), Held(Hold.NO_OWNER))

    def test_a_person_without_a_confirmed_current_address_is_held(self) -> None:
        """Covers R10: a confirmed former address does not count."""
        cases = {
            "unconfirmed current": (_identity(ERIKA, confirmed=False),),
            "confirmed former only": (
                _identity(ERIKA, confirmed=False),
                _identity("old@example.com", status=IdentityStatus.FORMER),
            ),
            "no address": (),
            "confirmed phone only": (
                StoredIdentity(
                    id=2,
                    value=Phone(number="+491701234567"),
                    status=IdentityStatus.CURRENT,
                    verified_at="2026-12-01T09:00:00+00:00",
                ),
            ),
        }
        for case, identities in cases.items():
            with self.subTest(case):
                self.assertEqual(
                    _check(person=_person(identities=identities)), Held(Hold.NO_CONFIRMED_ADDRESS)
                )

    def test_a_name_a_letter_cannot_carry_is_held(self) -> None:
        for name in ("Erika (call +49 170 1234567)", "x@example.org"):
            with self.subTest(name):
                self.assertEqual(_check(person=_person(name=name)), Held(Hold.NAME_NOT_USABLE))

    def test_a_request_whose_law_no_longer_applies_is_held(self) -> None:
        removed = RECORDS | {(RecordKind.BROKER, "b"): _broker("privacy@example.org", removed=True)}
        cases = {
            "person no longer in eu": {"person": _person(regions=(CALIFORNIA,))},
            "person without regions": {"person": _person(regions=())},
            "broker removed upstream": {"records": removed},
            "broker unknown": {"request": _request("b-gone")},
            "law the broker does not get from this person": {"request": _request("b", "ccpa")},
        }
        for case, arguments in cases.items():
            with self.subTest(case):
                self.assertEqual(_check(**arguments), Held(Hold.NO_LONGER_APPLIES))

    def test_a_broker_without_a_usable_mail_address_is_held(self) -> None:
        cases = {
            "form only": _broker(None),
            "two addresses": _broker("a@example.org, b@example.org"),
            "the work mailbox": _broker(WORK_MAILBOX),
            "another person's address": _broker(MAX),
        }
        for case, broker in cases.items():
            with self.subTest(case):
                records = RECORDS | {(RecordKind.BROKER, "b"): broker}
                self.assertEqual(_check(records=records), Held(Hold.NO_MAIL_CONTACT))

    def test_without_smtp_settings_only_person_addresses_are_excluded(self) -> None:
        self.assertEqual(_check(work_mailbox=None), Sendable(recipient="privacy@example.org"))

    def test_a_broker_mailed_100_days_ago_is_held_until_the_interval_ends(self) -> None:
        letters = (_letter(100 * DAYS),)

        self.assertEqual(_check(letters=letters), Held(Hold.INTERVAL, until=NOW + 83 * DAYS))

    def test_the_latest_letter_sets_the_end_of_the_interval(self) -> None:
        newer, older = _letter(50 * DAYS), _letter(100 * DAYS)
        for letters in ((newer, older), (older, newer)):
            with self.subTest(letters):
                self.assertEqual(
                    _check(letters=letters), Held(Hold.INTERVAL, until=NOW + 133 * DAYS)
                )

    def test_the_interval_ends_183_days_after_the_letter(self) -> None:
        cases = {
            "one second before": (183 * DAYS - SECONDS, Held(Hold.INTERVAL, until=NOW + SECONDS)),
            "exactly 183 days": (183 * DAYS, Sendable(recipient="privacy@example.org")),
        }
        for case, (age, result) in cases.items():
            with self.subTest(case):
                self.assertEqual(_check(letters=(_letter(age),)), result)

    def test_a_letter_that_may_have_gone_out_holds_and_others_do_not(self) -> None:
        """Covers Q11: unknown holds like sent; refused and superseded never left."""
        holding = {LetterState.SENDING, LetterState.SENT, LetterState.UNKNOWN}
        for state in LetterState:
            with self.subTest(state):
                result = _check(letters=(_letter(100 * DAYS, state),))
                self.assertEqual(isinstance(result, Held), state in holding)

    def test_a_letter_to_another_broker_does_not_hold(self) -> None:
        """The letters are the person's, so another person's never reach this check."""
        letters = (_letter(10 * DAYS, broker_key="b-other"),)

        self.assertEqual(_check(letters=letters), Sendable(recipient="privacy@example.org"))

    def test_the_first_failing_rule_in_r10s_order_is_the_reason(self) -> None:
        bad_name = "Erika 2"
        unconfirmed = (_identity(ERIKA, confirmed=False),)
        form_only = RECORDS | {(RecordKind.BROKER, "b"): _broker(None)}
        letters = (_letter(10 * DAYS),)
        cases = [
            (Hold.NO_OWNER, {"owner": None, "identities": unconfirmed, "name": bad_name}, {}),
            (Hold.NO_CONFIRMED_ADDRESS, {"identities": unconfirmed, "name": bad_name}, {}),
            (Hold.NAME_NOT_USABLE, {"name": bad_name, "regions": ()}, {}),
            (Hold.NO_LONGER_APPLIES, {"regions": ()}, {"records": form_only}),
            (Hold.NO_MAIL_CONTACT, {}, {"records": form_only, "letters": letters}),
        ]
        for reason, person, arguments in cases:
            with self.subTest(reason):
                self.assertEqual(_check(person=_person(**person), **arguments).reason, reason)

    def test_only_an_interval_hold_carries_an_end(self) -> None:
        for reason, until in ((Hold.INTERVAL, None), (Hold.NO_OWNER, NOW)):
            with (
                self.subTest(reason),
                self.assertRaisesRegex(ValueError, "^an interval hold, and only that, has an end$"),
            ):
                Held(reason, until=until)


LIMIT = 100


def _ledger(
    *sent: tuple[MailKind, timedelta], limit: int = LIMIT, pause_until: datetime | None = None
) -> Ledger:
    mails = tuple(SentMail(kind=kind, sent_at=NOW - age) for kind, age in sent)
    return Ledger(daily_limit=limit, sent=mails, pause_until=pause_until)


def _many(kind: MailKind, count: int) -> list[tuple[MailKind, timedelta]]:
    """``count`` mails spread over the last 24 hours, the newest 10 minutes ago."""
    return [(kind, timedelta(minutes=10 + minute)) for minute in range(count)]


CODE = MailKind.CODE
LETTER = MailKind.LETTER
HOUR = timedelta(hours=1)


class BudgetTest(unittest.TestCase):
    """KTD7: a rolling 24 hours, a reserve for codes, spacing and pauses."""

    def test_95_letters_at_a_limit_of_100_leave_room_for_codes_only(self) -> None:
        self.assertEqual(budget(_ledger(*_many(LETTER, 95)), NOW), Budget(code=True, letter=False))
        self.assertEqual(budget(_ledger(*_many(LETTER, 94)), NOW), Budget(code=True, letter=True))

    def test_a_limit_of_3_lets_one_code_and_two_letters_out(self) -> None:
        steps = [
            ((), Budget(code=True, letter=True)),
            (((CODE, 3 * HOUR),), Budget(code=True, letter=True)),
            (((CODE, 3 * HOUR), (LETTER, 2 * HOUR)), Budget(code=True, letter=True)),
            (
                ((CODE, 3 * HOUR), (LETTER, 2 * HOUR), (LETTER, HOUR)),
                Budget(code=False, letter=False),
            ),
        ]
        for sent, allowed in steps:
            with self.subTest(len(sent)):
                self.assertEqual(budget(_ledger(*sent, limit=3), NOW), allowed)

    def test_codes_may_use_the_whole_limit_and_letters_must_fit_under_it(self) -> None:
        """At a limit of 10 the reserve is 5; codes alone can fill the day."""
        nine_codes = _many(CODE, 9)

        self.assertEqual(
            budget(_ledger(*nine_codes, limit=10), NOW), Budget(code=True, letter=True)
        )
        self.assertEqual(
            budget(_ledger(*nine_codes, (LETTER, HOUR), limit=10), NOW),
            Budget(code=False, letter=False),
        )
        self.assertEqual(
            budget(_ledger(*_many(LETTER, 5), limit=10), NOW), Budget(code=True, letter=False)
        )

    def test_a_limit_of_1_has_no_reserve(self) -> None:
        self.assertEqual(budget(_ledger(limit=1), NOW), Budget(code=True, letter=True))
        self.assertEqual(
            budget(_ledger((LETTER, HOUR), limit=1), NOW), Budget(code=False, letter=False)
        )

    def test_codes_stop_at_20_a_day(self) -> None:
        cases = {19: True, 20: False, 21: False}
        for count, allowed in cases.items():
            with self.subTest(count):
                self.assertEqual(budget(_ledger(*_many(CODE, count)), NOW).code, allowed)

    def test_the_day_is_the_last_24_hours(self) -> None:
        older = [(CODE, 25 * HOUR), (LETTER, 25 * HOUR)]
        cases = {
            "24 hours ago no longer counts": (24 * HOUR, True),
            "a second less still counts": (24 * HOUR - SECONDS, False),
        }
        for case, (age, allowed) in cases.items():
            with self.subTest(case):
                ledger = _ledger(*older, (LETTER, age), (LETTER, HOUR), limit=3)
                self.assertEqual(budget(ledger, NOW).letter, allowed)

    def test_nothing_goes_within_60_seconds_of_the_last_send(self) -> None:
        cases = {59: Budget(code=False, letter=False), 60: Budget(code=True, letter=True)}
        for seconds, allowed in cases.items():
            with self.subTest(seconds):
                ledger = _ledger((CODE, seconds * SECONDS), (LETTER, HOUR))
                self.assertEqual(budget(ledger, NOW), allowed)

    def test_nothing_goes_inside_an_active_pause(self) -> None:
        cases = {
            "pause ahead": (NOW + SECONDS, Budget(code=False, letter=False)),
            "pause ending now": (NOW, Budget(code=True, letter=True)),
            "no pause": (None, Budget(code=True, letter=True)),
        }
        for case, (until, allowed) in cases.items():
            with self.subTest(case):
                self.assertEqual(budget(_ledger(pause_until=until), NOW), allowed)


class EstimateTest(unittest.TestCase):
    def test_days_count_the_letters_a_day_leaves_after_the_code_reserve(self) -> None:
        cases = {
            (807, 100): 9,
            (95, 100): 1,
            (96, 100): 2,
            (0, 100): 0,
            (1, 100): 1,
            (5, 3): 3,
            (4, 3): 2,
            (5, 10): 1,
            (6, 10): 2,
            (3, 1): 3,
        }
        for (letters, limit), days in cases.items():
            with self.subTest(letters=letters, limit=limit):
                self.assertEqual(days_for(letters, limit), days)
