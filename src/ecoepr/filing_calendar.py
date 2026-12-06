"""Filing dates with a countdown. Screen 7.

**These dates are now verified against the Rules.** Until 2026-12-06 they were
derived placeholders, and one of them was inventing an obligation that does not
exist: the screen showed a producer four quarterly returns a year, each due
thirty days after the quarter ended. There is no such thing.

What the Battery Waste Management Rules, 2022 actually require of a *producer*:

- **Form 1(C)**, rule 4(7) as substituted by S.O. 4669(E) of 25 October 2023 -
  "The Producer shall furnish a return regarding the Battery manufactured or
  assembled or imported in the preceding financial year in Form 1(C) to the
  Central Pollution Control Board on or before the 30th June of every year."
  The same amendment retitled Form 1(C) to "return regarding Battery placed in
  market" and made Sl. No. 6 read "Type of Battery placed in the market,
  including the Battery put to self-use, with brand name and the total number
  and weight of the Battery, as well as dry weight of Battery". That is the
  filing this product computes.
- **Form 3**, rule 4(11), and the heading of Form 3 as substituted by the same
  amendment - "Annual returns to be submitted by Producer by 30th day of June
  of the following financial year". Waste battery collected and recycled or
  refurbished, plus pre-consumer waste battery under rule 4(2).

Both are annual. Both fall on 30 June. A producer files no quarterly return.

Quarterly returns exist in the Rules, in Form 4, but they bind *recyclers*
(rule 9(3)) and *refurbishers* (rule 8(3)), and even for them the date is "by
the end of the month succeeding the end of the quarter" - which is 31 days
after three of the four Indian financial quarters, not thirty.

Quarters stay on this screen because reconciling four times a year is the right
working rhythm and the CPCB portal itself takes sales data per quarter. They
are marked as the producer's own close, carry no due date, and say so.

The principal rules are S.O. 3984(E), MoEFCC, New Delhi, 22 August 2022.
Sources read, both on government domains:
- Gazette text of the principal rules:
  https://thc.nic.in/Central%20Governmental%20Rules/Battery%20Waste%20Management%20Rules,%202022.pdf
- S.O. 4669(E), Battery Waste Management (Amendment) Rules, 2023, MoEFCC:
  https://moef.gov.in/uploads/pdf-uploads/pdf_6765683bdda891.04112319.pdf

CPCB publishes the principal rules at
cpcb.gov.in/uploads/hwmd/Battery-WasteManagementRules-2022.pdf, but that path
now serves the redesigned site's shell rather than the PDF.

Amendments through S.O. 958(E) of 24 February 2025 were read: none of them
touch rule 4(7), rule 4(11) or the 30 June date. If that changes, change
`STATUTORY_DUE_MONTH_DAY` and the `basis` strings here; nothing else depends
on them.
"""

from __future__ import annotations

import datetime as _dt
import sqlite3
from dataclasses import dataclass

from .dates import fy_bounds, fy_label, period_label, quarter_bounds
from .enums import RunStatus

FORM_1C = "FORM_1C"
FORM_3 = "FORM_3"
QUARTER_CLOSE = "QUARTER_CLOSE"

#: Month and day both producer returns fall due, after the financial year ends.
#: Rule 4(7) and the heading of Form 3. See the module docstring.
STATUTORY_DUE_MONTH_DAY = (6, 30)

_FORM_1C_BASIS = (
    "Rule 4(7) of the Battery Waste Management Rules, 2022, as substituted by "
    "S.O. 4669(E) dated 25 October 2023: a return on the Battery manufactured, "
    "assembled or imported in the preceding financial year, in Form 1(C), on "
    "or before the 30th June of every year."
)
_FORM_3_BASIS = (
    "Rule 4(11) of the Battery Waste Management Rules, 2022, and the heading "
    "of Form 3 as substituted by S.O. 4669(E): annual returns to be submitted "
    "by the Producer by the 30th day of June of the following financial year."
)
_QUARTER_BASIS = (
    "No statutory date. The Rules put no quarterly return on a producer - the "
    "Form 4 quarterly return binds recyclers (rule 9(3)) and refurbishers "
    "(rule 8(3)), not you. This is your own close, rolling up into the annual "
    "return."
)

#: Statuses for a statutory deadline.
READY = "ready"
OVERDUE = "overdue"
IMMINENT = "imminent"
UPCOMING = "upcoming"

#: Statuses for a quarter close, which is reconciled or it is not.
RECONCILED = "reconciled"
PENDING = "pending"

#: Within this many days, a deadline is shown as imminent rather than upcoming.
IMMINENT_DAYS = 14

QUARTERS = (1, 2, 3, 4)


@dataclass(frozen=True, slots=True)
class Deadline:
    label: str
    kind: str
    financial_year: int
    quarter: int | None
    period_start: _dt.date
    period_end: _dt.date
    #: None for a quarter close, which has no date in law.
    due_on: _dt.date | None
    basis: str
    #: True where `due_on` comes from the Rules rather than from us.
    statutory: bool
    verified: bool = False
    run_id: int | None = None
    run_status: RunStatus | None = None
    #: Quarters of this financial year whose run is marked final, of four.
    quarters_final: int = 0
    days_left: int | None = None
    status: str = UPCOMING

    @property
    def period(self) -> str:
        if self.quarter is None:
            return fy_label(self.financial_year)
        return period_label(self.financial_year, self.quarter)


def statutory_deadlines_for_fy(financial_year: int) -> list[Deadline]:
    """The two producer returns, both due 30 June after the year ends."""
    fy_start, fy_end = fy_bounds(financial_year)
    month, day = STATUTORY_DUE_MONTH_DAY
    due = _dt.date(financial_year + 1, month, day)
    return [
        Deadline(
            label="Form 1(C) — battery placed on market",
            kind=FORM_1C,
            financial_year=financial_year,
            quarter=None,
            period_start=fy_start,
            period_end=fy_end,
            due_on=due,
            basis=_FORM_1C_BASIS,
            statutory=True,
            verified=True,
        ),
        Deadline(
            label="Form 3 — annual return",
            kind=FORM_3,
            financial_year=financial_year,
            quarter=None,
            period_start=fy_start,
            period_end=fy_end,
            due_on=due,
            basis=_FORM_3_BASIS,
            statutory=True,
            verified=True,
        ),
    ]


def quarter_closes_for_fy(financial_year: int) -> list[Deadline]:
    """The four quarters to reconcile. Our rhythm, not a legal date."""
    out: list[Deadline] = []
    for quarter in QUARTERS:
        start, end = quarter_bounds(financial_year, quarter)
        out.append(
            Deadline(
                label=f"Q{quarter} close",
                kind=QUARTER_CLOSE,
                financial_year=financial_year,
                quarter=quarter,
                period_start=start,
                period_end=end,
                due_on=None,
                basis=_QUARTER_BASIS,
                statutory=False,
                verified=True,
                status=PENDING,
            )
        )
    return out


def deadlines_for_fy(financial_year: int) -> list[Deadline]:
    """Everything this screen shows for one financial year."""
    return quarter_closes_for_fy(financial_year) + statutory_deadlines_for_fy(
        financial_year
    )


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
    """Quarter closes and statutory deadlines, oldest period first."""
    as_of = as_of or _dt.date.today()
    from .dates import fy_of

    if not financial_years:
        current = fy_of(as_of)
        financial_years = [current - 1, current, current + 1]

    runs = _runs_by_period(conn)
    out: list[Deadline] = []

    for financial_year in financial_years:
        final_count = sum(
            1
            for quarter in QUARTERS
            if (run := runs.get((financial_year, quarter))) is not None
            and run["status"] == RunStatus.FINAL.value
        )

        for entry in deadlines_for_fy(financial_year):
            if entry.statutory:
                assert entry.due_on is not None
                days_left = (entry.due_on - as_of).days
                if final_count == len(QUARTERS):
                    status = READY
                elif days_left < 0:
                    status = OVERDUE
                elif days_left <= IMMINENT_DAYS:
                    status = IMMINENT
                else:
                    status = UPCOMING
                out.append(
                    _with(
                        entry,
                        quarters_final=final_count,
                        days_left=days_left,
                        status=status,
                    )
                )
                continue

            run = runs.get((entry.financial_year, entry.quarter))
            run_status = RunStatus(run["status"]) if run is not None else None
            out.append(
                _with(
                    entry,
                    run_id=int(run["run_id"]) if run is not None else None,
                    run_status=run_status,
                    quarters_final=final_count,
                    status=(
                        RECONCILED if run_status is RunStatus.FINAL else PENDING
                    ),
                )
            )

    out.sort(key=lambda d: (d.period_end, d.statutory, d.kind))
    return out


def _with(entry: Deadline, **changes) -> Deadline:
    from dataclasses import replace

    return replace(entry, **changes)


def next_due(
    conn: sqlite3.Connection,
    as_of: _dt.date | None = None,
    financial_year: int | None = None,
    quarter: int | None = None,
) -> Deadline | None:
    """The deadline worth putting in front of the user.

    Only a statutory one: a quarter close is work, not a date, and a countdown
    to a date we invented was the whole problem here.

    Not simply the oldest unmet deadline either. A fresh install has every past
    year unfiled, so that rule surfaces a 2025 date nobody is working on and the
    badge becomes noise the user learns to ignore. So: the deadline for the year
    being worked on, if there is one, and otherwise the soonest not yet passed.
    """
    deadlines = [d for d in calendar(conn, as_of=as_of) if d.statutory]
    if not deadlines:
        return None

    # Both returns fall on the same day; Form 1(C) is the one this tool feeds.
    if financial_year is not None:
        for deadline in deadlines:
            if deadline.financial_year == financial_year and deadline.kind == FORM_1C:
                return deadline

    outstanding = [d for d in deadlines if d.status != READY and d.kind == FORM_1C]
    if not outstanding:
        return None
    ahead = [d for d in outstanding if (d.days_left or 0) >= 0]
    return ahead[0] if ahead else outstanding[-1]
