"""Strict date parsing and Indian financial-year arithmetic.

Two things here are worth more than they look.

**Strict parsing.** A permissive parser that rolls `2026-06-31` forward into
July moves mass between filing quarters without telling anybody. Every format
below is parsed with `datetime.strptime`, which rejects impossible calendar
dates, and anything unrecognised raises rather than guessing.

**Day-first.** Indian source systems write `05-04-2026` meaning 5 April. We
read three-part dates day-first and never month-first. The two readings differ
by a quarter boundary for a third of the year, so this is not a preference.

The financial-year helpers are ported from the test cases of the earlier
TypeScript implementation of this product, which had 21 cases on this file
alone. FY is identified by its starting calendar year: 2026 means FY 2026-27,
beginning 1 April 2026.
"""

from __future__ import annotations

import calendar
import datetime as _dt
import re
from zoneinfo import ZoneInfo

#: Indian compliance periods are reckoned in local time, not UTC.
IST = ZoneInfo("Asia/Kolkata")

FY_START_MONTH = 4

#: Accepted written formats, in the order they are tried. Day-first beats
#: month-first; ISO is tried first because it is unambiguous.
_DATE_FORMATS: tuple[str, ...] = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%d-%m-%Y",
    "%d/%m/%Y",
    "%d.%m.%Y",
    "%d-%b-%Y",
    "%d-%B-%Y",
    "%d %b %Y",
    "%d %B %Y",
)

_PERIOD_RE = re.compile(r"^(?:FY)?\s*(\d{4})\s*[-/ ]?\s*Q([1-4])$", re.IGNORECASE)


class DateError(ValueError):
    """Raised when a date cannot be read, or is not a real calendar date."""


def parse_date_strict(value: object) -> _dt.date:
    """Read a date from a document, or raise.

    Accepts `date`, `datetime` (timezone-aware ones are converted to IST
    first), and the written formats in `_DATE_FORMATS`. Rejects impossible
    dates such as `2026-06-31` and `2025-02-29` instead of rolling them
    forward.
    """
    if isinstance(value, _dt.datetime):
        if value.tzinfo is not None:
            value = value.astimezone(IST)
        return value.date()
    if isinstance(value, _dt.date):
        return value
    # pandas Timestamp and numpy datetime64 both expose to_pydatetime().
    to_py = getattr(value, "to_pydatetime", None)
    if callable(to_py):
        return parse_date_strict(to_py())

    if value is None:
        raise DateError("missing date")
    text = str(value).strip()
    if not text:
        raise DateError("missing date")
    # Drop a trailing time component, which Excel exports often carry.
    text = re.sub(r"[T ]\d{1,2}:\d{2}(:\d{2})?(\.\d+)?$", "", text).strip()

    for fmt in _DATE_FORMATS:
        try:
            return _dt.datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise DateError(f"unreadable date: {value!r}")


def try_parse_date(value: object) -> _dt.date | None:
    """Parsed date, or None. For tolerant paths that report their own errors."""
    try:
        return parse_date_strict(value)
    except DateError:
        return None


# --- Financial year and quarter -------------------------------------------


def fy_of(d: _dt.date) -> int:
    """Financial year containing `d`, named by its starting calendar year.

    1 April 2026 and 31 March 2027 both fall in FY 2026.
    """
    return d.year if d.month >= FY_START_MONTH else d.year - 1


def fy_label(fy: int) -> str:
    """`2026` -> `"FY2026-27"`."""
    return f"FY{fy}-{(fy + 1) % 100:02d}"


def quarter_of(d: _dt.date) -> int:
    """Indian financial quarter: Q1 is April to June."""
    return ((d.month - FY_START_MONTH) % 12) // 3 + 1


def fy_quarter(d: _dt.date) -> tuple[int, int]:
    return fy_of(d), quarter_of(d)


def quarter_bounds(fy: int, quarter: int) -> tuple[_dt.date, _dt.date]:
    """Inclusive first and last day of a financial quarter."""
    if quarter not in (1, 2, 3, 4):
        raise ValueError(f"quarter must be 1-4, got {quarter!r}")
    start_month_index = FY_START_MONTH - 1 + (quarter - 1) * 3
    start_year = fy + start_month_index // 12
    start_month = start_month_index % 12 + 1
    end_month_index = start_month_index + 2
    end_year = fy + end_month_index // 12
    end_month = end_month_index % 12 + 1
    last_day = calendar.monthrange(end_year, end_month)[1]
    return _dt.date(start_year, start_month, 1), _dt.date(end_year, end_month, last_day)


def fy_bounds(fy: int) -> tuple[_dt.date, _dt.date]:
    return _dt.date(fy, FY_START_MONTH, 1), _dt.date(fy + 1, FY_START_MONTH - 1, 31)


def parse_period(text: str) -> tuple[int, int]:
    """`"2026Q2"`, `"FY2026-Q2"` -> `(2026, 2)`."""
    match = _PERIOD_RE.match(str(text).strip())
    if not match:
        raise DateError(f"unreadable period: {text!r} (expected e.g. 2026Q2)")
    return int(match.group(1)), int(match.group(2))


def period_label(fy: int, quarter: int) -> str:
    return f"{fy}Q{quarter}"


def months_between(earlier: _dt.date, later: _dt.date) -> int:
    """Whole months elapsed, as a person would count them.

    Used by R3 to decide whether a verified weight has gone stale. An
    anniversary counts as a full month, a day short does not.
    """
    months = (later.year - earlier.year) * 12 + (later.month - earlier.month)
    if later.day < earlier.day:
        months -= 1
    return months
