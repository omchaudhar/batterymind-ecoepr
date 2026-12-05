"""Strict parsing and Indian financial-year arithmetic.

The FY and quarter cases are ported from the earlier TypeScript implementation
of this product, which carried 21 test cases on this one concern. They are the
boundaries that actually bite: 31 March, 1 April, and the Q4 that spans a
calendar year.
"""

from __future__ import annotations

import datetime as _dt

import pytest

from ecoepr.dates import (
    DateError,
    fy_bounds,
    fy_label,
    fy_of,
    fy_quarter,
    months_between,
    parse_date_strict,
    parse_period,
    period_label,
    quarter_bounds,
    quarter_of,
    try_parse_date,
)

D = _dt.date


# --- Strict parsing -------------------------------------------------------


@pytest.mark.parametrize(
    "text,expected",
    [
        ("2026-08-15", D(2026, 8, 15)),
        ("2026/08/15", D(2026, 8, 15)),
        ("15-08-2026", D(2026, 8, 15)),
        ("15/08/2026", D(2026, 8, 15)),
        ("15.08.2026", D(2026, 8, 15)),
        ("15-Aug-2026", D(2026, 8, 15)),
        ("15-August-2026", D(2026, 8, 15)),
        ("15 Aug 2026", D(2026, 8, 15)),
        ("  2026-08-15  ", D(2026, 8, 15)),
        ("2026-08-15 00:00:00", D(2026, 8, 15)),
        ("2026-08-15T09:30", D(2026, 8, 15)),
    ],
)
def test_accepted_formats(text, expected):
    assert parse_date_strict(text) == expected


def test_three_part_dates_are_read_day_first():
    """`05-04-2026` is 5 April in every Indian source system we have seen.

    Reading it month-first would move the line from Q1 to Q4 of the previous
    financial year - a whole filing period, silently.
    """
    assert parse_date_strict("05-04-2026") == D(2026, 4, 5)
    assert fy_quarter(parse_date_strict("05-04-2026")) == (2026, 1)


@pytest.mark.parametrize(
    "text",
    [
        "31-06-2026",  # June has 30 days
        "2026-06-31",
        "29-02-2025",  # 2025 is not a leap year
        "2026-13-01",
        "not a date",
        "",
        "   ",
        "15-08-26",  # two-digit year is ambiguous; refuse rather than guess
    ],
)
def test_rejected_values(text):
    with pytest.raises(DateError):
        parse_date_strict(text)


def test_impossible_date_is_not_rolled_forward():
    # The failure this rule exists to prevent: a permissive parser turns
    # 31 June into 1 July and moves the mass into the next quarter.
    with pytest.raises(DateError):
        parse_date_strict("31-06-2026")
    assert try_parse_date("31-06-2026") is None


def test_leap_day_is_accepted_in_a_leap_year():
    assert parse_date_strict("29-02-2024") == D(2024, 2, 29)


def test_none_and_missing_are_rejected():
    with pytest.raises(DateError):
        parse_date_strict(None)


def test_date_and_datetime_pass_through():
    assert parse_date_strict(D(2026, 8, 15)) == D(2026, 8, 15)
    assert parse_date_strict(_dt.datetime(2026, 8, 15, 23, 59)) == D(2026, 8, 15)


def test_aware_datetime_is_converted_to_india_first():
    """23:30 UTC on 31 March is already 1 April in India - a different FY."""
    utc = _dt.datetime(2026, 3, 31, 23, 30, tzinfo=_dt.timezone.utc)
    assert parse_date_strict(utc) == D(2026, 4, 1)
    assert fy_of(parse_date_strict(utc)) == 2026


# --- Financial year -------------------------------------------------------


@pytest.mark.parametrize(
    "date,fy",
    [
        (D(2026, 4, 1), 2026),
        (D(2026, 3, 31), 2025),
        (D(2026, 12, 31), 2026),
        (D(2027, 1, 1), 2026),
        (D(2027, 3, 31), 2026),
        (D(2027, 4, 1), 2027),
    ],
)
def test_fy_of(date, fy):
    assert fy_of(date) == fy


def test_fy_label():
    assert fy_label(2026) == "FY2026-27"
    assert fy_label(2099) == "FY2099-00"


def test_fy_bounds():
    assert fy_bounds(2026) == (D(2026, 4, 1), D(2027, 3, 31))


@pytest.mark.parametrize(
    "date,quarter",
    [
        (D(2026, 4, 1), 1),
        (D(2026, 6, 30), 1),
        (D(2026, 7, 1), 2),
        (D(2026, 9, 30), 2),
        (D(2026, 10, 1), 3),
        (D(2026, 12, 31), 3),
        (D(2027, 1, 1), 4),
        (D(2027, 3, 31), 4),
    ],
)
def test_quarter_of(date, quarter):
    assert quarter_of(date) == quarter


@pytest.mark.parametrize(
    "fy,quarter,start,end",
    [
        (2026, 1, D(2026, 4, 1), D(2026, 6, 30)),
        (2026, 2, D(2026, 7, 1), D(2026, 9, 30)),
        (2026, 3, D(2026, 10, 1), D(2026, 12, 31)),
        (2026, 4, D(2027, 1, 1), D(2027, 3, 31)),
    ],
)
def test_quarter_bounds(fy, quarter, start, end):
    assert quarter_bounds(fy, quarter) == (start, end)


def test_q4_spans_the_calendar_year_boundary():
    start, end = quarter_bounds(2026, 4)
    assert start.year == 2027 and end.year == 2027
    assert fy_of(start) == fy_of(end) == 2026


def test_february_quarter_end_handles_leap_years():
    # Q4 ends 31 March regardless, but the month-length lookup must not assume.
    assert quarter_bounds(2023, 4)[1] == D(2024, 3, 31)


def test_quarter_bounds_rejects_a_bad_quarter():
    with pytest.raises(ValueError):
        quarter_bounds(2026, 5)


# --- Periods --------------------------------------------------------------


@pytest.mark.parametrize(
    "text,expected",
    [
        ("2026Q2", (2026, 2)),
        ("FY2026Q2", (2026, 2)),
        ("FY2026-Q2", (2026, 2)),
        ("2026 Q4", (2026, 4)),
        ("2026q1", (2026, 1)),
    ],
)
def test_parse_period(text, expected):
    assert parse_period(text) == expected


@pytest.mark.parametrize("text", ["2026Q5", "Q2", "2026", "2026Q0", "rubbish"])
def test_parse_period_rejects_nonsense(text):
    with pytest.raises(DateError):
        parse_period(text)


def test_period_label_round_trips():
    assert parse_period(period_label(2026, 3)) == (2026, 3)


# --- Staleness ------------------------------------------------------------


@pytest.mark.parametrize(
    "earlier,later,months",
    [
        (D(2025, 9, 30), D(2026, 9, 30), 12),
        (D(2025, 9, 30), D(2026, 9, 29), 11),  # a day short is not a full month
        (D(2025, 9, 30), D(2026, 10, 1), 12),
        (D(2026, 1, 31), D(2026, 2, 28), 0),
        (D(2026, 8, 15), D(2026, 8, 15), 0),
    ],
)
def test_months_between(earlier, later, months):
    assert months_between(earlier, later) == months


def test_a_weight_verified_exactly_twelve_months_out_is_not_yet_stale():
    """The boundary R3 sits on: `> stale_weight_months`, not `>=`."""
    assert months_between(D(2025, 9, 30), D(2026, 9, 30)) == 12
