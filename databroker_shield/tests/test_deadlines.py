"""Tests for a letter's deadlines: the legal deadline, the extension, the reminder and its end.

Every expected date was checked against the calendar. A date that falls on a
weekend in an expectation is named as such; every other one is a weekday.
"""

import unittest
from datetime import UTC, datetime, timedelta

from databroker_shield.deadlines import Deadlines, letter_deadlines, no_result_due, reminder_due
from databroker_shield.letters import LawPart
from databroker_shield.upstream import Law


def _part(key: str, days: int) -> LawPart:
    law = Law(
        name=f"{key} request",
        text="I ask you to delete my data.",
        regulator_name=None,
        regulator_route="",
        deadline_days=days,
    )
    return LawPart(key=key, law=law)


def _at(year: int, month: int, day: int, hour: int = 9) -> datetime:
    return datetime(year, month, day, hour, 0, tzinfo=UTC)


# Upstream lists gdpr, uk_gdpr and ccpa with these days; the month rule and the
# fixed 45 days must win over them.
GDPR = _part("gdpr", 30)
UK_GDPR = _part("uk_gdpr", 30)
CCPA = _part("ccpa", 30)
SHORT = _part("test_short", 21)


class MonthRuleTest(unittest.TestCase):
    def test_same_day_next_month(self) -> None:
        # 2027-04-05 is a Monday.
        self.assertEqual(letter_deadlines([GDPR], _at(2027, 3, 5)).deadline, _at(2027, 4, 5))

    def test_uk_gdpr_uses_the_month_rule_not_upstream_days(self) -> None:
        # 30 days would give 14 April.
        self.assertEqual(letter_deadlines([UK_GDPR], _at(2027, 3, 15)).deadline, _at(2027, 4, 15))

    def test_clamped_to_the_end_of_a_shorter_month(self) -> None:
        self.assertEqual(letter_deadlines([GDPR], _at(2027, 8, 31)).deadline, _at(2027, 9, 30))

    def test_leap_year_february(self) -> None:
        # 30 days would give 1 March.
        self.assertEqual(letter_deadlines([GDPR], _at(2028, 1, 31)).deadline, _at(2028, 2, 29))

    def test_december_wraps_into_the_next_year(self) -> None:
        self.assertEqual(letter_deadlines([GDPR], _at(2027, 12, 14)).deadline, _at(2028, 1, 14))

    def test_time_of_day_is_kept(self) -> None:
        start = datetime(2027, 3, 5, 17, 42, 13, tzinfo=UTC)
        self.assertEqual(
            letter_deadlines([GDPR], start).deadline,
            datetime(2027, 4, 5, 17, 42, 13, tzinfo=UTC),
        )


class WeekendTest(unittest.TestCase):
    def test_saturday_moves_to_monday_and_the_reminder_waits_a_day(self) -> None:
        # 2028-09-30 is a Saturday.
        result = letter_deadlines([GDPR], _at(2028, 8, 31))
        self.assertEqual(result.deadline, _at(2028, 10, 2))
        self.assertEqual(result.reminder_at, _at(2028, 10, 3))

    def test_sunday_moves_to_monday(self) -> None:
        # 2026-04-05 is a Sunday.
        self.assertEqual(letter_deadlines([GDPR], _at(2026, 3, 5)).deadline, _at(2026, 4, 6))

    def test_friday_stays(self) -> None:
        # 2027-07-16 is a Friday; the reminder falls on the Saturday.
        result = letter_deadlines([CCPA], _at(2027, 6, 1))
        self.assertEqual(result.deadline, _at(2027, 7, 16))
        self.assertEqual(result.reminder_at, _at(2027, 7, 17))

    def test_extended_deadline_on_a_sunday_moves_to_monday(self) -> None:
        # Start plus three months is Sunday 2028-04-30.
        result = letter_deadlines([GDPR], _at(2028, 1, 31), extension_at=_at(2028, 2, 10))
        self.assertEqual(result.extended, _at(2028, 5, 1))


class CcpaTest(unittest.TestCase):
    def test_forty_five_days_whatever_upstream_lists(self) -> None:
        result = letter_deadlines([CCPA], _at(2027, 6, 1))
        self.assertEqual(result.deadline, _at(2027, 7, 16))
        self.assertIsNone(result.extended)

    def test_extension_adds_forty_five_days(self) -> None:
        result = letter_deadlines([CCPA], _at(2027, 6, 1), extension_at=_at(2027, 7, 1))
        self.assertEqual(result.deadline, _at(2027, 7, 16))
        self.assertEqual(result.extended, _at(2027, 8, 30))
        self.assertEqual(result.reminder_at, _at(2027, 8, 31))


class OtherLawTest(unittest.TestCase):
    def test_unknown_key_uses_upstream_days_and_the_same_again_as_extension(self) -> None:
        result = letter_deadlines([SHORT], _at(2027, 6, 1), extension_at=_at(2027, 6, 2))
        self.assertEqual(result.deadline, _at(2027, 6, 22))
        self.assertEqual(result.extended, _at(2027, 7, 13))


class GdprExtensionTest(unittest.TestCase):
    def test_two_months_counted_from_the_start(self) -> None:
        # Start 31 May: the deadline clamps to 30 June, the extended deadline is
        # 31 August, not 30 August as two months after 30 June would give.
        result = letter_deadlines([GDPR], _at(2027, 5, 31), extension_at=_at(2027, 6, 1))
        self.assertEqual(result.deadline, _at(2027, 6, 30))
        self.assertEqual(result.extended, _at(2027, 8, 31))
        self.assertEqual(result.reminder_at, _at(2027, 9, 1))


class SeveralLawsTest(unittest.TestCase):
    def test_ccpa_later_than_gdpr_in_either_order(self) -> None:
        for laws in ([GDPR, CCPA], [CCPA, GDPR]):
            with self.subTest(laws=[part.key for part in laws]):
                self.assertEqual(letter_deadlines(laws, _at(2027, 6, 1)).deadline, _at(2027, 7, 16))

    def test_gdpr_later_than_a_short_law_in_either_order(self) -> None:
        for laws in ([GDPR, SHORT], [SHORT, GDPR]):
            with self.subTest(laws=[part.key for part in laws]):
                self.assertEqual(letter_deadlines(laws, _at(2027, 6, 1)).deadline, _at(2027, 7, 1))

    def test_extended_deadline_is_the_latest_extended_one(self) -> None:
        # gdpr: 1 September; ccpa: 30 August.
        for laws in ([GDPR, CCPA], [CCPA, GDPR]):
            with self.subTest(laws=[part.key for part in laws]):
                result = letter_deadlines(laws, _at(2027, 6, 1), extension_at=_at(2027, 7, 1))
                self.assertEqual(result.extended, _at(2027, 9, 1))

    def test_no_law_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            letter_deadlines([], _at(2027, 6, 1))


class ExtensionTimingTest(unittest.TestCase):
    START = _at(2027, 6, 1)
    DEADLINE = _at(2027, 7, 16)

    def test_just_before_the_deadline_extends(self) -> None:
        extension = self.DEADLINE - timedelta(seconds=1)
        result = letter_deadlines([CCPA], self.START, extension_at=extension)
        self.assertEqual(result.extended, _at(2027, 8, 30))

    def test_at_or_after_the_deadline_changes_nothing(self) -> None:
        plain = letter_deadlines([CCPA], self.START)
        for extension in (self.DEADLINE, self.DEADLINE + timedelta(days=3)):
            with self.subTest(extension=extension):
                self.assertEqual(
                    letter_deadlines([CCPA], self.START, extension_at=extension), plain
                )

    def test_extension_moves_once_by_a_fixed_amount(self) -> None:
        # Whenever it arrives before the deadline, the extended deadline is the
        # same, so a second extension cannot move it again.
        early = letter_deadlines([CCPA], self.START, extension_at=_at(2027, 6, 2))
        late = letter_deadlines([CCPA], self.START, extension_at=_at(2027, 7, 15))
        self.assertEqual(early, late)

    def test_a_second_extension_after_the_deadline_changes_nothing(self) -> None:
        # A caller that passed the second extension instead of the first would
        # get no extension; the time that counts is the first one.
        plain = letter_deadlines([CCPA], self.START)
        second = letter_deadlines([CCPA], self.START, extension_at=_at(2027, 8, 1))
        self.assertEqual(second, plain)

    def test_compared_with_the_rolled_deadline(self) -> None:
        # The month rule gives Saturday 2028-09-30, rolled to Monday 2 October.
        # An extension on Sunday 1 October still arrives in time.
        result = letter_deadlines([GDPR], _at(2028, 8, 31), extension_at=_at(2028, 10, 1))
        self.assertEqual(result.extended, _at(2028, 11, 30))


class ReminderTest(unittest.TestCase):
    START = _at(2027, 3, 5)  # deadline Monday 2027-04-05

    def test_reminder_one_grace_day_after_the_deadline(self) -> None:
        self.assertEqual(letter_deadlines([GDPR], self.START).reminder_at, _at(2027, 4, 6))

    def test_rebuttal_three_days_before_the_deadline_pushes_the_reminder(self) -> None:
        result = letter_deadlines([GDPR], self.START, rebuttal_at=_at(2027, 4, 2))
        self.assertEqual(result.deadline, _at(2027, 4, 5))
        self.assertEqual(result.reminder_at, _at(2027, 4, 16))

    def test_early_rebuttal_leaves_the_reminder(self) -> None:
        result = letter_deadlines([GDPR], self.START, rebuttal_at=_at(2027, 3, 10))
        self.assertEqual(result.reminder_at, _at(2027, 4, 6))

    def test_ae4_reminder_is_due_before_a_scan_on_2_october(self) -> None:
        result = letter_deadlines([GDPR], _at(2027, 8, 31))
        self.assertEqual(result.reminder_at, _at(2027, 10, 1))
        self.assertLess(result.reminder_at, _at(2027, 10, 2, hour=0))


class NoResultTest(unittest.TestCase):
    def test_fourteen_days_after_the_reminder(self) -> None:
        result = letter_deadlines([GDPR], _at(2027, 3, 5), reminded_at=_at(2027, 4, 6, hour=10))
        self.assertEqual(result.no_result_at, _at(2027, 4, 20, hour=10))

    def test_none_without_a_reminder(self) -> None:
        self.assertIsNone(letter_deadlines([GDPR], _at(2027, 3, 5)).no_result_at)

    def test_reminder_moment_does_not_depend_on_the_reminder_sent(self) -> None:
        # A late reminder (the scan was down) moves only the end, not the due moment.
        result = letter_deadlines([GDPR], _at(2027, 3, 5), reminded_at=_at(2027, 4, 9))
        self.assertEqual(result.reminder_at, _at(2027, 4, 6))
        self.assertEqual(result.no_result_at, _at(2027, 4, 23))


class DueTimesTest(unittest.TestCase):
    """The rules ``letter_deadlines``, the follow-ups and the person's page share."""

    def test_reminder_due_one_grace_day_after_the_deadline_in_force(self) -> None:
        self.assertEqual(reminder_due(_at(2027, 4, 5), None), _at(2027, 4, 6))

    def test_reminder_due_at_least_fourteen_days_after_a_rebuttal(self) -> None:
        self.assertEqual(reminder_due(_at(2027, 4, 5), _at(2027, 4, 2)), _at(2027, 4, 16))
        self.assertEqual(reminder_due(_at(2027, 4, 5), _at(2027, 3, 10)), _at(2027, 4, 6))

    def test_no_result_due_fourteen_days_after_the_reminder(self) -> None:
        self.assertEqual(no_result_due(_at(2027, 4, 6, hour=10)), _at(2027, 4, 20, hour=10))


class ShapeTest(unittest.TestCase):
    def test_result_is_frozen(self) -> None:
        result = letter_deadlines([GDPR], _at(2027, 3, 5))
        self.assertIsInstance(result, Deadlines)
        with self.assertRaises(AttributeError):
            result.deadline = _at(2030, 1, 1)  # type: ignore[misc]


if __name__ == "__main__":
    unittest.main()
