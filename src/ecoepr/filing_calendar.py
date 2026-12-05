"""Filing dates with a countdown. Screen 7.

**Read this before trusting a date on that screen.**

The deadlines here are *derived placeholders*, not law. We have not confirmed
them against the Battery Waste Management Rules or a CPCB notice, so every
`Deadline` carries `verified = False` and the `basis` string that produced it,
and the screen says so where the user can see it.

This follows a lesson from the earlier implementation of this product, which
seeded regulatory figures and labelled them "SEED VALUE, unverified" - and was
right to. A compliance tool that shows a confident wrong date is worse than
one that shows no date, because the user stops checking. When the real dates
are confirmed, set `verified = True` and cite the notice in `basis`; nothing
else needs to change.
"""

from __future__ import annotations

import datetime as _dt
import sqlite3
from dataclasses import dataclass

from .dates import fy_bounds, fy_label, period_label, quarter_bounds
from .enums import RunStatus

QUARTERLY_RETURN = "QUARTERLY_RETURN"
ANNUAL_RETURN = "ANNUAL_RETURN"

#: Days after a quarter ends by which the quarterly return is assumed due.
#: UNVERIFIED - see the module docstring.
QUARTERLY_DAYS_AFTER_END = 30

#: Month and day the annual return is assumed due, after the FY ends.
#: UNVERIFIED - see the module docstring.
ANNUAL_DUE_MONTH_DAY = (6, 30)

FILED = "filed"
OVERDUE = "overdue"
IMMINENT = "imminent"
UPCOMING = "upcoming"

#: Within this many days, a deadline is shown as imminent rather than upcoming.
IMMINENT_DAYS = 14


@dataclass(frozen=True, slots=True)
class Deadline:
    label: str
    kind: str
    financial_year: int
    quarter: int | None
    period_start: _dt.date
    period_end: _dt.date
    due_on: _dt.date
    basis: str
    verified: bool = False
    run_id: int | None = None
    run_status: RunStatus | None = None
    days_left: int = 0
    status: str = UPCOMING

    @property
    def period(self) -> str:
        if self.quarter is None:
            return fy_label(self.financial_year)
        return period_label(self.financial_year, self.quarter)


def deadlines_for_fy(financial_year: int) -> list[Deadline]:
    """The four quarterly returns and the annual return, unverified."""
    out: list[Deadline] = []
    for quarter in (1, 2, 3, 4):
        start, end = quarter_bounds(financial_year, quarter)
        out.append(
            Deadline(
                label=f"Q{quarter} return",
                kind=QUARTERLY_RETURN,
                financial_year=financial_year,
                quarter=quarter,
                period_start=start,
                period_end=end,
                due_on=end + _dt.timedelta(days=QUARTERLY_DAYS_AFTER_END),
                basis=(
                    f"quarter end + {QUARTERLY_DAYS_AFTER_END} days "
                    "(assumed, not confirmed against CPCB)"
                ),
            )
        )

    fy_start, fy_end = fy_bounds(financial_year)
    month, day = ANNUAL_DUE_MONTH_DAY
    out.append(
        Deadline(
            label="Annual return",
            kind=ANNUAL_RETURN,
            financial_year=financial_year,
            quarter=None,
            period_start=fy_start,
            period_end=fy_end,
            due_on=_dt.date(financial_year + 1, month, day),
            basis=(
                f"{day:02d}/{month:02d} after the financial year ends "
                "(assumed, not confirmed against CPCB)"
            ),
        )
    )
    return out


def _runs_by_period(conn: sqlite3.Connection) -> dict[tuple[int, int], sqlite3.Row]:
    """Newest run per period, preferring one already marked FINAL."""
    found: dict[tuple[int, int], sqlite3.Row] = {}
    for row in conn.execute(
        "SELECT run_id, financial_year, quarter, status FROM reconciliation_run "
        "ORDER BY run_id ASC"
    ):
        key = (int(row["financial_year"]), int(row["quarter"]))
        current = found.get(key)
        if (
            current is None
            or row["status"] == RunStatus.FINAL.value
            or current["status"] != RunStatus.FINAL.value
        ):
            found[key] = row
    return found


def calendar(
    conn: sqlite3.Connection,
    financial_years: list[int] | None = None,
    as_of: _dt.date | None = None,
) -> list[Deadline]:
    """Deadlines with a status and a countdown, soonest first."""
    as_of = as_of or _dt.date.today()
    from .dates import fy_of

    if not financial_years:
        current = fy_of(as_of)
        financial_years = [current - 1, current, current + 1]

    runs = _runs_by_period(conn)
    out: list[Deadline] = []

    for financial_year in financial_years:
        for deadline in deadlines_for_fy(financial_year):
            run = (
                runs.get((deadline.financial_year, deadline.quarter))
                if deadline.quarter is not None
                else None
            )
            run_status = RunStatus(run["status"]) if run is not None else None
            days_left = (deadline.due_on - as_of).days

            if run_status is RunStatus.FINAL:
                status = FILED
            elif days_left < 0:
                status = OVERDUE
            elif days_left <= IMMINENT_DAYS:
                status = IMMINENT
            else:
                status = UPCOMING

            out.append(
                Deadline(
                    label=deadline.label,
                    kind=deadline.kind,
                    financial_year=deadline.financial_year,
                    quarter=deadline.quarter,
                    period_start=deadline.period_start,
                    period_end=deadline.period_end,
                    due_on=deadline.due_on,
                    basis=deadline.basis,
                    verified=deadline.verified,
                    run_id=int(run["run_id"]) if run is not None else None,
                    run_status=run_status,
                    days_left=days_left,
                    status=status,
                )
            )

    out.sort(key=lambda d: d.due_on)
    return out


def next_due(
    conn: sqlite3.Connection,
    as_of: _dt.date | None = None,
    financial_year: int | None = None,
    quarter: int | None = None,
) -> Deadline | None:
    """The deadline worth putting in front of the user.

    Not simply the oldest unfiled one. A fresh install has every past quarter
    unfiled, so that rule surfaces a 2025 deadline nobody is working on and
    the badge becomes noise the user learns to ignore.

    So: the deadline for the period being worked on, if there is one, and
    otherwise the soonest that has not yet gone by. A long-past deadline is
    only shown when nothing else applies.
    """
    deadlines = calendar(conn, as_of=as_of)
    if not deadlines:
        return None

    if financial_year is not None and quarter is not None:
        for deadline in deadlines:
            if (
                deadline.financial_year == financial_year
                and deadline.quarter == quarter
            ):
                return deadline

    unfiled = [d for d in deadlines if d.status != FILED]
    if not unfiled:
        return None
    ahead = [d for d in unfiled if d.days_left >= 0]
    return ahead[0] if ahead else unfiled[-1]
