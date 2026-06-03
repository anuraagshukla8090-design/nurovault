"""
Unit tests for the cron parser.

Tests cover all field types:
    - exact values
    - wildcards
    - ranges
    - lists
    - step expressions
    - next_occurrence calculation
    - invalid expression validation
"""

import pytest
from datetime import datetime, timezone

from neuronvault.infrastructure.scheduler.cron_parser import (
    CronExpression,
    validate_cron,
)


def utc(year, month, day, hour=0, minute=0):
    return datetime(year, month, day, hour, minute, 0, tzinfo=timezone.utc)


class TestCronFieldParsing:
    def test_wildcard(self):
        cron = CronExpression.parse("* * * * *")
        assert 0 in cron.minutes
        assert 59 in cron.minutes
        assert 0 in cron.hours
        assert 23 in cron.hours

    def test_exact_value(self):
        cron = CronExpression.parse("30 9 * * *")
        assert cron.minutes == frozenset({30})
        assert cron.hours == frozenset({9})

    def test_range(self):
        cron = CronExpression.parse("0 9-17 * * *")
        assert cron.hours == frozenset(range(9, 18))

    def test_list(self):
        cron = CronExpression.parse("0,30 * * * *")
        assert cron.minutes == frozenset({0, 30})

    def test_step_from_wildcard(self):
        cron = CronExpression.parse("*/15 * * * *")
        assert cron.minutes == frozenset({0, 15, 30, 45})

    def test_step_from_range(self):
        cron = CronExpression.parse("0-30/10 * * * *")
        assert cron.minutes == frozenset({0, 10, 20, 30})

    def test_weekday_range(self):
        cron = CronExpression.parse("0 18 * * 1-5")  # weekdays 6pm
        assert cron.dows == frozenset({1, 2, 3, 4, 5})

    def test_sunday_zero(self):
        cron = CronExpression.parse("0 9 * * 0")
        assert cron.dows == frozenset({0})


class TestCronMatches:
    def test_every_minute_matches_any(self):
        cron = CronExpression.parse("* * * * *")
        assert cron.matches(utc(2025, 1, 1, 10, 30))

    def test_specific_minute_and_hour(self):
        cron = CronExpression.parse("30 9 * * *")
        assert cron.matches(utc(2025, 6, 15, 9, 30))
        assert not cron.matches(utc(2025, 6, 15, 9, 31))
        assert not cron.matches(utc(2025, 6, 15, 10, 30))

    def test_sunday_match(self):
        # 2025-01-05 is a Sunday
        cron = CronExpression.parse("0 9 * * 0")
        assert cron.matches(utc(2025, 1, 5, 9, 0))
        # 2025-01-06 is a Monday
        assert not cron.matches(utc(2025, 1, 6, 9, 0))

    def test_first_of_month(self):
        cron = CronExpression.parse("0 0 1 * *")
        assert cron.matches(utc(2025, 3, 1, 0, 0))
        assert not cron.matches(utc(2025, 3, 2, 0, 0))

    def test_every_15_minutes(self):
        cron = CronExpression.parse("*/15 * * * *")
        assert cron.matches(utc(2025, 6, 1, 12, 0))
        assert cron.matches(utc(2025, 6, 1, 12, 15))
        assert cron.matches(utc(2025, 6, 1, 12, 30))
        assert cron.matches(utc(2025, 6, 1, 12, 45))
        assert not cron.matches(utc(2025, 6, 1, 12, 1))


class TestCronNextOccurrence:
    def test_next_occurrence_cron_daily(self):
        cron = CronExpression.parse("0 9 * * *")
        # At 10am, next should be tomorrow at 9am
        after = utc(2025, 6, 1, 10, 0)
        nxt = cron.next_occurrence(after)
        assert nxt.hour == 9
        assert nxt.minute == 0
        assert nxt.day == 2  # next day

    def test_next_occurrence_same_day(self):
        cron = CronExpression.parse("0 9 * * *")
        after = utc(2025, 6, 1, 8, 0)
        nxt = cron.next_occurrence(after)
        assert nxt.day == 1
        assert nxt.hour == 9

    def test_next_occurrence_sunday(self):
        cron = CronExpression.parse("0 9 * * 0")
        # Start on Monday 2025-01-06
        after = utc(2025, 1, 6, 0, 0)
        nxt = cron.next_occurrence(after)
        # Should be Sunday 2025-01-12
        assert nxt.weekday() == 6  # Python: 6=Sunday
        assert nxt.hour == 9

    def test_next_occurrence_advances_from_exact_minute(self):
        cron = CronExpression.parse("0 9 * * *")
        # If we ARE at 09:00, next should be next day's 09:00
        after = utc(2025, 6, 1, 9, 0)
        nxt = cron.next_occurrence(after)
        assert nxt.day == 2


class TestValidateCron:
    def test_valid_expressions(self):
        for expr in ["* * * * *", "0 9 * * 0", "*/15 * * * *", "0 0 1 * *", "30 18 * * 1-5"]:
            valid, err = validate_cron(expr)
            assert valid, f"Expected valid for {expr!r}, got error: {err}"

    def test_wrong_field_count(self):
        valid, err = validate_cron("* * * *")
        assert not valid
        assert "5 fields" in err

    def test_step_zero_invalid(self):
        valid, err = validate_cron("*/0 * * * *")
        assert not valid

    def test_raw_attribute_preserved(self):
        cron = CronExpression.parse("0 9 * * 0")
        assert cron.raw == "0 9 * * 0"
        assert str(cron) == "0 9 * * 0"
