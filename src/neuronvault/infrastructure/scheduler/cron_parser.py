"""
NeuronVault — Cron Expression Parser
======================================
Stdlib-only cron expression parser for the AgentScheduler.

Supports the standard 5-field cron format:
    minute  hour  day-of-month  month  day-of-week
    0-59    0-23  1-31          1-12   0-6 (0=Sunday)

Field syntax:
    *           — any value
    N           — exact value
    N,M,P       — list of values
    N-M         — range (inclusive)
    */N         — step (every N units)
    N-M/S       — range with step

Examples:
    "0 9 * * 0"       — every Sunday at 09:00
    "30 18 * * 1-5"   — weekdays at 18:30
    "0 0 1 * *"       — first of every month at midnight
    "*/15 * * * *"    — every 15 minutes
    "0 */6 * * *"     — every 6 hours

Limitations (by design — keeps code simple and dependency-free):
    - No @ shortcuts (@daily, @weekly) — UI uses friendly labels instead
    - No seconds field
    - No L, W, # special characters
    - UTC only (no local timezone arithmetic)
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


_FIELD_RANGES = {
    "minute": (0, 59),
    "hour":   (0, 23),
    "dom":    (1, 31),
    "month":  (1, 12),
    "dow":    (0, 6),
}

_FIELD_ORDER = ["minute", "hour", "dom", "month", "dow"]


def _parse_field(expr: str, min_val: int, max_val: int) -> set[int]:
    """Parse a single cron field expression into a set of matching integers."""
    values: set[int] = set()
    for part in expr.split(","):
        part = part.strip()
        if part == "*":
            values.update(range(min_val, max_val + 1))
        elif "/" in part:
            base, step_str = part.split("/", 1)
            step = int(step_str)
            if step < 1:
                raise ValueError(f"Step must be >= 1, got {step}")
            if base == "*":
                start, end = min_val, max_val
            elif "-" in base:
                a, b = base.split("-", 1)
                start, end = int(a), int(b)
            else:
                start, end = int(base), max_val
            values.update(range(start, end + 1, step))
        elif "-" in part:
            a, b = part.split("-", 1)
            values.update(range(int(a), int(b) + 1))
        else:
            values.add(int(part))

    # Clamp to valid range
    out = {v for v in values if min_val <= v <= max_val}
    if not out:
        raise ValueError(
            f"Cron field {expr!r} produced no values in range [{min_val}, {max_val}]"
        )
    return out


@dataclass(frozen=True)
class CronExpression:
    """A parsed, immutable cron expression.

    Usage:
        cron = CronExpression.parse("0 9 * * 0")
        cron.matches(datetime.now(timezone.utc))  # → bool
        cron.next_occurrence(datetime.now(timezone.utc))  # → datetime
    """

    minutes: frozenset[int]
    hours:   frozenset[int]
    doms:    frozenset[int]   # days of month
    months:  frozenset[int]
    dows:    frozenset[int]   # days of week (0=Sunday)
    raw: str

    @classmethod
    def parse(cls, expression: str) -> "CronExpression":
        """Parse a 5-field cron expression string."""
        expression = expression.strip()
        fields = re.split(r"\s+", expression)
        if len(fields) != 5:
            raise ValueError(
                f"Cron expression must have exactly 5 fields, got {len(fields)}: {expression!r}"
            )
        minute_f, hour_f, dom_f, month_f, dow_f = fields
        return cls(
            minutes=frozenset(_parse_field(minute_f, 0, 59)),
            hours=frozenset(_parse_field(hour_f, 0, 23)),
            doms=frozenset(_parse_field(dom_f, 1, 31)),
            months=frozenset(_parse_field(month_f, 1, 12)),
            dows=frozenset(_parse_field(dow_f, 0, 6)),
            raw=expression,
        )

    def matches(self, dt: datetime) -> bool:
        """Return True if dt (UTC) matches this cron expression.

        Uses Python's weekday() convention mapped to cron's 0=Sunday.
        """
        # Normalise to UTC, truncate seconds
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        # Python weekday(): 0=Monday … 6=Sunday
        # Cron dow:         0=Sunday … 6=Saturday
        py_wd = dt.weekday()  # 0=Mon..6=Sun
        cron_dow = (py_wd + 1) % 7  # 0=Sun..6=Sat

        return (
            dt.minute in self.minutes
            and dt.hour in self.hours
            and dt.day in self.doms
            and dt.month in self.months
            and cron_dow in self.dows
        )

    def next_occurrence(self, after: datetime) -> datetime:
        """Return the next datetime (UTC) when this expression fires.

        Searches minute-by-minute forward from `after + 1 minute`.
        Caps search at 366 days to prevent infinite loops on impossible expressions.
        """
        if after.tzinfo is None:
            after = after.replace(tzinfo=timezone.utc)

        candidate = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
        limit = after + timedelta(days=366)

        while candidate <= limit:
            if self.matches(candidate):
                return candidate
            candidate += timedelta(minutes=1)

        raise ValueError(
            f"No occurrence found within 366 days for expression: {self.raw!r}"
        )

    def __str__(self) -> str:
        return self.raw


def validate_cron(expression: str) -> tuple[bool, str]:
    """Validate a cron expression. Returns (valid, error_message)."""
    try:
        CronExpression.parse(expression)
        return True, ""
    except (ValueError, IndexError) as e:
        return False, str(e)
