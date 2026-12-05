"""R7 - integrity checks.

Split across two moments in the pipeline, because dates must be readable before
anything can be assigned to a period, while duplicates and orphans can only be
judged once SKUs and quantities are resolved:

* `r7_dates` runs first - it parses dates and marks period membership.
* `r7_integrity` runs last - duplicates, non-positive quantities, orphans.

One subtlety in the duplicate check: duplicates are only looked for **within**
a source system. The same invoice line appearing in both the sales export and
the invoice register is not a duplicate - it is the cross-check R5 depends on.
Deduplicating across sources would silently delete the evidence.
"""

from __future__ import annotations

import pandas as pd

from ..dates import try_parse_date
from ..enums import Severity, SourceSystem
from ..models import ExceptionRecord
from ..quantities import ZERO, dsum, fmt_kg, try_D
from ._support import estimated_mass, ref_block, sku_label
from .context import RuleContext
from .frames import require_columns
from .registry import spec
from .result import RuleOutput


def r7_dates(frame: pd.DataFrame, ctx: RuleContext) -> RuleOutput:
    """Parse dates strictly and mark which lines fall inside the period."""
    require_columns(frame, "date_raw")
    frame = frame.copy()

    parsed: list[object] = []
    in_period: list[object] = []
    for value in frame["date_raw"]:
        date = try_parse_date(value)
        parsed.append(date)
        in_period.append(
            date is not None and ctx.period_start <= date <= ctx.period_end
        )

    frame["line_date"] = pd.Series(parsed, index=frame.index, dtype=object)
    frame["in_period"] = pd.Series(in_period, index=frame.index, dtype=object)

    exceptions: list[ExceptionRecord] = []

    unreadable = frame[frame["line_date"].isna()]
    if not unreadable.empty:
        rule = spec("R7_UNREADABLE_DATE")
        refs = ref_block(unreadable)
        refs["values"] = sorted(
            {
                "(blank)" if v is None or str(v).strip() == "" else str(v)
                for v in unreadable["date_raw"].tolist()
            }
        )[:20]
        exceptions.append(
            ExceptionRecord(
                rule_code=rule.code,
                severity=Severity.BLOCKER,
                message=(
                    f"{refs['line_count']} line(s) have a date that is missing or "
                    "not a real calendar date, so they cannot be placed in a "
                    "filing period."
                ),
                affected_refs=refs,
                suggested_fix=rule.suggested_fix,
            )
        )

    # R7_OUT_OF_PERIOD is raised later, in r7_integrity: the mass those lines
    # represent is only known once R6 has run, and an INFO exception reporting
    # "0 kg excluded" tells the user nothing worth reading.
    return RuleOutput(frame=frame, exceptions=exceptions)


def r7_integrity(frame: pd.DataFrame, ctx: RuleContext) -> RuleOutput:
    require_columns(frame, "sku_id", "pieces", "mass_kg", "in_period")
    exceptions = (
        _duplicates(frame, ctx)
        + _nonpositive(frame, ctx)
        + _orphans(frame, ctx)
        + _out_of_period(frame, ctx)
    )
    return RuleOutput(frame=frame, exceptions=exceptions)


def _out_of_period(frame: pd.DataFrame, ctx: RuleContext) -> list[ExceptionRecord]:
    """Lines with a good date that falls outside the window."""
    outside = frame[
        frame["line_date"].notna()
        & (frame["in_period"] == False)  # noqa: E712
        & (frame["source_system"] == ctx.config.mass_source)
    ]
    if outside.empty:
        return []

    rule = spec("R7_OUT_OF_PERIOD")
    dates = sorted(d for d in outside["line_date"].tolist())
    mass, estimated = estimated_mass(ctx, outside)
    refs = ref_block(outside)
    refs["period"] = [ctx.period_start.isoformat(), ctx.period_end.isoformat()]
    refs["earliest"] = dates[0].isoformat()
    refs["latest"] = dates[-1].isoformat()
    if estimated:
        refs["mass_at_risk_estimated"] = True
    return [
        ExceptionRecord(
            rule_code=rule.code,
            severity=Severity.INFO,
            message=(
                f"{refs['line_count']} sold line(s) dated between "
                f"{dates[0].isoformat()} and {dates[-1].isoformat()} fall "
                f"outside {ctx.period_start.isoformat()} to "
                f"{ctx.period_end.isoformat()}, excluding {fmt_kg(mass)}."
            ),
            mass_at_risk_kg=mass,
            affected_refs=refs,
            suggested_fix=rule.suggested_fix,
        )
    ]


def _duplicates(frame: pd.DataFrame, ctx: RuleContext) -> list[ExceptionRecord]:
    """Same invoice number, SKU, quantity and date, twice, in one source."""
    scope = frame[
        (frame["in_period"] == True)  # noqa: E712
        & frame["invoice_no"].notna()
    ]
    if scope.empty:
        return []

    rule = spec("R7_DUPLICATE_LINE")
    exceptions: list[ExceptionRecord] = []

    keyed = scope.assign(
        _dup_key=[
            (
                row["source_system"].value
                if isinstance(row["source_system"], SourceSystem)
                else str(row["source_system"]),
                str(row["invoice_no"]).strip(),
                str(row["sku_id"]) if row["sku_id"] is not None else str(row["sku_text"]),
                str(try_D(row["quantity_raw"]) or row["quantity_raw"]),
                row["line_date"].isoformat() if row["line_date"] else "",
            )
            for _, row in scope.iterrows()
        ]
    )

    for key, rows in keyed.groupby("_dup_key", sort=True):
        if len(rows) < 2:
            continue
        extra = rows.iloc[1:]  # the first occurrence is the legitimate one
        mass, estimated = estimated_mass(ctx, extra)
        label = sku_label(ctx, rows.iloc[0]["sku_id"], rows.iloc[0]["sku_text"])
        refs = ref_block(rows)
        refs["invoice_no"] = key[1]
        refs["sku_code"] = label
        refs["occurrences"] = int(len(rows))
        refs["duplicate_line_keys"] = [str(k) for k in extra["line_key"].tolist()]
        if estimated:
            refs["mass_at_risk_estimated"] = True
        exceptions.append(
            ExceptionRecord(
                rule_code=rule.code,
                severity=Severity.BLOCKER,
                message=(
                    f"Invoice {key[1]} line for {label} appears "
                    f"{len(rows)} times in {key[0]}, double-counting "
                    f"{fmt_kg(mass)}."
                ),
                mass_at_risk_kg=mass,
                affected_refs=refs,
                suggested_fix=rule.suggested_fix,
            )
        )
    return exceptions


def _nonpositive(frame: pd.DataFrame, ctx: RuleContext) -> list[ExceptionRecord]:
    """Zero or negative quantities with no offsetting line.

    Proper credit-note matching needs a credit-note source, which the MVP does
    not ingest. Until it does, this reports whether an offsetting positive line
    for the same invoice and SKU exists, and says so in the refs rather than
    pretending to have checked a credit note.
    """
    scope = frame[frame["in_period"] == True]  # noqa: E712
    if scope.empty:
        return []

    flagged = []
    for index, row in scope.iterrows():
        quantity = try_D(row["quantity_raw"])
        if quantity is not None and quantity <= ZERO:
            flagged.append(index)
    if not flagged:
        return []

    rows = scope.loc[flagged]
    rule = spec("R7_NONPOSITIVE_QTY")
    exceptions: list[ExceptionRecord] = []

    for sku_key, group in rows.groupby(
        rows["sku_id"].where(rows["sku_id"].notna(), rows["sku_text"]), sort=True
    ):
        label = sku_label(ctx, group.iloc[0]["sku_id"], group.iloc[0]["sku_text"])
        offsets = _offsetting(scope, group)
        refs = ref_block(group)
        refs["sku_code"] = label
        refs["quantities"] = [str(q) for q in group["quantity_raw"].tolist()]
        refs["offsetting_lines_found"] = offsets
        refs["credit_note_source_ingested"] = False
        exceptions.append(
            ExceptionRecord(
                rule_code=rule.code,
                severity=Severity.WARNING,
                message=(
                    f"{label} has {refs['line_count']} line(s) with a zero or "
                    "negative quantity"
                    + (
                        "; an offsetting positive line was found."
                        if offsets
                        else " and no offsetting positive line was found."
                    )
                ),
                affected_refs=refs,
                suggested_fix=rule.suggested_fix,
            )
        )
    return exceptions


def _offsetting(scope: pd.DataFrame, group: pd.DataFrame) -> bool:
    invoices = {
        str(v).strip() for v in group["invoice_no"].tolist() if v is not None
    }
    if not invoices:
        return False
    sku_ids = {v for v in group["sku_id"].tolist() if v is not None}
    candidates = scope[
        scope["invoice_no"].notna()
        & scope["invoice_no"].astype(str).str.strip().isin(invoices)
        & scope["sku_id"].isin(sku_ids)
    ]
    for _, row in candidates.iterrows():
        quantity = try_D(row["quantity_raw"])
        if quantity is not None and quantity > ZERO:
            return True
    return False


def _orphans(frame: pd.DataFrame, ctx: RuleContext) -> list[ExceptionRecord]:
    """Built in the period, never sold in it. Usually stock in hand."""
    scope = frame[
        (frame["in_period"] == True)  # noqa: E712
        & frame["sku_id"].notna()
        & frame["pieces"].notna()
    ]
    if scope.empty:
        return []

    built: dict[int, object] = {}
    sold: dict[int, object] = {}
    for sku_id, rows in scope.groupby("sku_id", sort=True):
        production = rows[rows["source_system"] == SourceSystem.PRODUCTION]
        sales = rows[rows["source_system"] == ctx.config.mass_source]
        if not production.empty:
            built[int(sku_id)] = dsum(production["pieces"].tolist())
        if not sales.empty:
            sold[int(sku_id)] = dsum(sales["pieces"].tolist())

    rule = spec("R7_ORPHAN_PRODUCTION")
    exceptions: list[ExceptionRecord] = []
    for sku_id, pieces in built.items():
        if pieces <= ZERO or sold.get(sku_id, ZERO) > ZERO:
            continue
        rows = scope[
            (scope["sku_id"] == sku_id)
            & (scope["source_system"] == SourceSystem.PRODUCTION)
        ]
        label = sku_label(ctx, sku_id, rows.iloc[0]["sku_text"])
        mass, estimated = estimated_mass(ctx, rows)
        refs = ref_block(rows)
        refs["sku_id"] = int(sku_id)
        refs["sku_code"] = label
        refs["pieces_built"] = str(pieces)
        if estimated:
            refs["mass_at_risk_estimated"] = True
        exceptions.append(
            ExceptionRecord(
                rule_code=rule.code,
                severity=Severity.INFO,
                message=(
                    f"{label}: {pieces} pieces built in the period with no "
                    "matching sales."
                ),
                mass_at_risk_kg=mass,
                affected_refs=refs,
                suggested_fix=rule.suggested_fix,
            )
        )
    return exceptions
