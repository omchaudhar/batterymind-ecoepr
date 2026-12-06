"""The filing calendar, and the law it now actually cites.

These tests were rewritten on 2026-12-06. The old ones asserted that a
producer owes four quarterly returns a year, each thirty days after the
quarter ends. That obligation does not exist. The tests passed because they
tested the code against itself; verifying against the Rules is what caught it.
See the module docstring in `ecoepr.filing_calendar` for the citations.
"""

from __future__ import annotations

import datetime as _dt

from ecoepr import filing_calendar as cal
from ecoepr.db import connect
from ecoepr.enums import RunStatus


def _final_run(conn, financial_year: int, quarter: int) -> None:
    start, end = {
        1: ("-04-01", "-06-30"),
        2: ("-07-01", "-09-30"),
        3: ("-10-01", "-12-31"),
        4: ("-01-01", "-03-31"),
    }[quarter]
    year = financial_year + (1 if quarter == 4 else 0)
    conn.execute(
        "INSERT INTO reconciliation_run (period_start, period_end,"
        " financial_year, quarter, created_at, input_doc_ids, input_digest,"
        " config, status, method_version) VALUES (?,?,?,?,"
        " '2027-01-01 10:00','[]','abc','{}','FINAL','1.0.0')",
        (f"{financial_year}{start}", f"{year}{end}", financial_year, quarter),
    )


# --- What the Rules say --------------------------------------------------


def test_a_producer_owes_two_returns_a_year_and_no_quarterly_one():
    """Rule 4(7) for Form 1(C) and rule 4(11) for Form 3. The Form 4
    quarterly return binds recyclers and refurbishers, not producers."""
    statutory = cal.statutory_deadlines_for_fy(2026)
    assert [d.kind for d in statutory] == [cal.FORM_1C, cal.FORM_3]
    assert all(d.statutory for d in statutory)


def test_both_returns_fall_on_thirty_june_after_the_year_ends():
    for deadline in cal.statutory_deadlines_for_fy(2026):
        assert deadline.period_start == _dt.date(2026, 4, 1)
        assert deadline.period_end == _dt.date(2027, 3, 31)
        assert deadline.due_on == _dt.date(2027, 6, 30)


def test_every_statutory_date_is_verified_and_cites_its_rule():
    """The opposite of the old test, which asserted every date was an
    unverified guess. A date on a compliance screen now carries its rule."""
    for deadline in cal.statutory_deadlines_for_fy(2026):
        assert deadline.verified is True
        assert "Battery Waste Management Rules, 2022" in deadline.basis
        assert "30th June" in deadline.basis or "30th day of June" in deadline.basis


def test_a_quarter_close_is_ours_and_says_so():
    closes = cal.quarter_closes_for_fy(2026)
    assert len(closes) == 4
    for close in closes:
        assert close.kind == cal.QUARTER_CLOSE
        assert close.statutory is False
        assert close.due_on is None, "we must not invent a date for our own close"
        assert "No statutory date" in close.basis


def test_quarters_still_span_the_indian_financial_year():
    closes = {d.quarter: d for d in cal.quarter_closes_for_fy(2026)}
    assert closes[1].period_start == _dt.date(2026, 4, 1)
    assert closes[1].period_end == _dt.date(2026, 6, 30)
    assert closes[4].period_end == _dt.date(2027, 3, 31)


# --- Status --------------------------------------------------------------


def test_a_passed_deadline_with_work_outstanding_is_overdue():
    conn = connect(":memory:")
    entries = [
        d
        for d in cal.calendar(conn, [2026], as_of=_dt.date(2027, 8, 1))
        if d.statutory
    ]
    assert entries and all(d.status == cal.OVERDUE for d in entries)
    assert all(d.days_left is not None and d.days_left < 0 for d in entries)


def test_a_deadline_inside_two_weeks_is_imminent():
    conn = connect(":memory:")
    entries = [
        d
        for d in cal.calendar(conn, [2026], as_of=_dt.date(2027, 6, 20))
        if d.statutory
    ]
    assert all(d.status == cal.IMMINENT for d in entries)
    assert all(0 <= (d.days_left or 0) <= cal.IMMINENT_DAYS for d in entries)


def test_a_distant_deadline_is_merely_upcoming():
    conn = connect(":memory:")
    entries = [
        d
        for d in cal.calendar(conn, [2026], as_of=_dt.date(2026, 7, 5))
        if d.statutory
    ]
    assert all(d.status == cal.UPCOMING for d in entries)


def test_a_year_is_ready_only_when_all_four_quarters_are_final():
    conn = connect(":memory:")
    for quarter in (1, 2, 3):
        _final_run(conn, 2026, quarter)
    statutory = [
        d
        for d in cal.calendar(conn, [2026], as_of=_dt.date(2027, 6, 1))
        if d.statutory
    ]
    assert all(d.quarters_final == 3 for d in statutory)
    assert all(d.status != cal.READY for d in statutory)

    _final_run(conn, 2026, 4)
    statutory = [
        d
        for d in cal.calendar(conn, [2026], as_of=_dt.date(2027, 6, 1))
        if d.statutory
    ]
    assert all(d.quarters_final == 4 for d in statutory)
    assert all(d.status == cal.READY for d in statutory)


def test_ready_does_not_claim_anything_was_filed():
    """The tool cannot see the CPCB portal. `READY` is about our own runs, and
    the word must not be 'filed' - that would be a claim we cannot support."""
    assert cal.READY == "ready"
    assert not hasattr(cal, "FILED")


def test_a_quarter_close_is_reconciled_once_its_run_is_final():
    conn = connect(":memory:")
    conn.execute(
        "INSERT INTO reconciliation_run (period_start, period_end, financial_year,"
        " quarter, created_at, input_doc_ids, input_digest, config, status,"
        " method_version) VALUES ('2026-07-01','2026-09-30',2026,2,"
        " '2026-10-01 10:00','[]','abc','{}','DRAFT','1.0.0')"
    )
    entries = {d.period: d for d in cal.calendar(conn, [2026]) if not d.statutory}
    assert entries["2026Q2"].status == cal.PENDING
    assert entries["2026Q2"].run_status is RunStatus.DRAFT

    conn.execute("UPDATE reconciliation_run SET status = 'FINAL'")
    entries = {d.period: d for d in cal.calendar(conn, [2026]) if not d.statutory}
    assert entries["2026Q2"].status == cal.RECONCILED


def test_the_calendar_runs_in_period_order_with_the_year_end_last():
    conn = connect(":memory:")
    deadlines = cal.calendar(conn, [2026], as_of=_dt.date(2026, 1, 1))
    assert [d.period_end for d in deadlines] == sorted(d.period_end for d in deadlines)
    assert deadlines[-1].statutory, "the annual returns close out the year"


# --- The badge in the chrome ---------------------------------------------


def test_next_due_never_points_at_a_quarter_close():
    """A countdown to a date we invented was the whole bug. The badge may
    only count down to something the Rules actually impose."""
    conn = connect(":memory:")
    due = cal.next_due(conn, as_of=_dt.date(2026, 10, 25))
    assert due is not None
    assert due.statutory is True
    assert due.due_on is not None


def test_next_due_follows_the_year_being_worked_on():
    """A fresh install has every past year outstanding. Surfacing the oldest
    puts a 2025 date in front of someone working on 2026, and a badge that is
    always wrong is a badge people stop reading."""
    conn = connect(":memory:")
    due = cal.next_due(conn, as_of=_dt.date(2026, 10, 25), financial_year=2026)
    assert due is not None
    assert due.financial_year == 2026
    assert due.kind == cal.FORM_1C


def test_next_due_names_the_return_this_tool_actually_feeds():
    """Both returns fall on the same day, so the badge has to pick one. Form
    1(C) is the one carrying kilograms placed on the market."""
    conn = connect(":memory:")
    due = cal.next_due(conn, as_of=_dt.date(2026, 10, 25))
    assert due is not None and due.kind == cal.FORM_1C


def test_next_due_falls_back_to_the_soonest_still_ahead():
    conn = connect(":memory:")
    due = cal.next_due(conn, as_of=_dt.date(2026, 10, 25))
    assert due is not None
    assert (due.days_left or 0) >= 0, "a long-past year is not what to show"
