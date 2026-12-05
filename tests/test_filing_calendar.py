"""The filing calendar, and the honesty about its dates."""

from __future__ import annotations

import datetime as _dt

from ecoepr import filing_calendar as cal
from ecoepr.db import connect
from ecoepr.enums import RunStatus


def test_every_deadline_declares_itself_unverified():
    """We have not confirmed these against the Rules or a CPCB notice. A
    compliance tool showing a confident wrong date is worse than one showing
    none, because the user stops checking."""
    for deadline in cal.deadlines_for_fy(2026):
        assert deadline.verified is False
        assert "not confirmed against CPCB" in deadline.basis


def test_a_financial_year_has_four_quarterly_returns_and_an_annual_one():
    deadlines = cal.deadlines_for_fy(2026)
    assert len(deadlines) == 5
    assert sum(1 for d in deadlines if d.kind == cal.QUARTERLY_RETURN) == 4
    assert sum(1 for d in deadlines if d.kind == cal.ANNUAL_RETURN) == 1


def test_quarterly_deadlines_follow_their_quarter():
    deadlines = {d.quarter: d for d in cal.deadlines_for_fy(2026) if d.quarter}
    assert deadlines[1].period_start == _dt.date(2026, 4, 1)
    assert deadlines[1].period_end == _dt.date(2026, 6, 30)
    assert deadlines[1].due_on == _dt.date(2026, 7, 30)
    # Q4 spans the calendar year boundary.
    assert deadlines[4].period_end == _dt.date(2027, 3, 31)


def test_the_annual_return_falls_after_the_financial_year_ends():
    annual = [d for d in cal.deadlines_for_fy(2026) if d.quarter is None][0]
    assert annual.period_end == _dt.date(2027, 3, 31)
    assert annual.due_on == _dt.date(2027, 6, 30)


def test_a_past_deadline_with_no_run_is_overdue():
    conn = connect(":memory:")
    entries = {d.period: d for d in cal.calendar(conn, [2026], as_of=_dt.date(2026, 12, 1))}
    assert entries["2026Q1"].status == cal.OVERDUE
    assert entries["2026Q1"].days_left < 0


def test_a_deadline_inside_two_weeks_is_imminent():
    conn = connect(":memory:")
    entries = {
        d.period: d
        for d in cal.calendar(conn, [2026], as_of=_dt.date(2026, 10, 25))
    }
    assert entries["2026Q2"].status == cal.IMMINENT  # due 30 October
    assert 0 <= entries["2026Q2"].days_left <= cal.IMMINENT_DAYS


def test_a_distant_deadline_is_merely_upcoming():
    conn = connect(":memory:")
    entries = {
        d.period: d
        for d in cal.calendar(conn, [2026], as_of=_dt.date(2026, 7, 5))
    }
    assert entries["2026Q2"].status == cal.UPCOMING


def test_a_period_counts_as_filed_only_once_its_run_is_final():
    conn = connect(":memory:")
    conn.execute(
        "INSERT INTO reconciliation_run (period_start, period_end, financial_year,"
        " quarter, created_at, input_doc_ids, input_digest, config, status,"
        " method_version) VALUES ('2026-07-01','2026-09-30',2026,2,"
        " '2026-10-01 10:00','[]','abc','{}','DRAFT','1.0.0')"
    )
    entries = {d.period: d for d in cal.calendar(conn, [2026], as_of=_dt.date(2026, 10, 25))}
    assert entries["2026Q2"].status != cal.FILED
    assert entries["2026Q2"].run_status is RunStatus.DRAFT

    conn.execute("UPDATE reconciliation_run SET status = 'FINAL'")
    entries = {d.period: d for d in cal.calendar(conn, [2026], as_of=_dt.date(2026, 10, 25))}
    assert entries["2026Q2"].status == cal.FILED
    assert entries["2026Q2"].days_left is not None


def test_the_calendar_is_sorted_by_due_date():
    conn = connect(":memory:")
    deadlines = cal.calendar(conn, [2025, 2026], as_of=_dt.date(2026, 1, 1))
    assert [d.due_on for d in deadlines] == sorted(d.due_on for d in deadlines)


def test_next_due_skips_what_is_already_filed():
    conn = connect(":memory:")
    first = cal.next_due(conn, as_of=_dt.date(2026, 10, 25))
    assert first is not None
    assert first.status != cal.FILED


def test_next_due_follows_the_quarter_being_worked_on():
    """A fresh install has every past quarter unfiled. Surfacing the oldest
    one puts a 2025 deadline in front of someone filing 2026Q2, and a badge
    that is always wrong is a badge people stop reading."""
    conn = connect(":memory:")
    due = cal.next_due(
        conn, as_of=_dt.date(2026, 10, 25), financial_year=2026, quarter=2
    )
    assert due is not None
    assert due.period == "2026Q2"


def test_next_due_falls_back_to_the_soonest_still_ahead():
    conn = connect(":memory:")
    due = cal.next_due(conn, as_of=_dt.date(2026, 10, 25))
    assert due is not None
    assert due.days_left >= 0, "an overdue 2025 period is not what to show"
