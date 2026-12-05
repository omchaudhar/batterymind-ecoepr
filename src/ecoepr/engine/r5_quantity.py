"""R5 - quantity reconciliation across sources.

This is the rule the product is named for. Four interviews said the number
itself was the problem, and one described it exactly: "three departments give
three different numbers and somebody has to sit in a room and reconcile them."

For each SKU in the period, sum the piece count from sales, from production and
from the invoice register, then report the spread. The variance is given in
**both** units and kilograms, because a 3% gap means nothing to a compliance
owner until it is 1.4 tonnes.

Severity comes from the configured threshold: at or below it a WARNING, above
it a BLOCKER. The 2% default is the PRD's own guess, to be set with the first
pilot producer - which is why it lives in config and travels with the run.
"""

from __future__ import annotations

from decimal import Decimal

import pandas as pd

from ..enums import Severity, SourceSystem
from ..models import ExceptionRecord
from ..quantities import ZERO, D, dsum, fmt_kg, kg, variance_fraction
from ._support import ref_block, sku_label
from .context import RuleContext
from .frames import require_columns
from .registry import spec
from .result import RuleOutput


def r5_reconcile_quantities(frame: pd.DataFrame, ctx: RuleContext) -> RuleOutput:
    require_columns(frame, "sku_id", "pieces", "in_period", "source_system")

    scope = frame[
        (frame["in_period"] == True)  # noqa: E712
        & frame["sku_id"].notna()
        & frame["pieces"].notna()
    ]
    if scope.empty:
        return RuleOutput(frame=frame, exceptions=[])

    rule = spec("R5_QTY_VARIANCE")
    threshold = ctx.config.qty_variance_threshold
    exceptions: list[ExceptionRecord] = []

    for sku_id, rows in scope.groupby("sku_id", sort=True):
        totals: dict[str, Decimal] = {}
        for system, system_rows in rows.groupby("source_system", sort=True):
            name = system.value if isinstance(system, SourceSystem) else str(system)
            totals[name] = dsum(system_rows["pieces"].tolist())

        # One source alone has nothing to disagree with.
        if len(totals) < 2:
            continue

        high_name, high = max(totals.items(), key=lambda kv: kv[1])
        low_name, low = min(totals.items(), key=lambda kv: kv[1])
        gap_units = high - low
        if gap_units == ZERO:
            continue

        variance = variance_fraction(high, low)
        if variance is None:
            continue

        severity = Severity.WARNING if variance <= threshold else Severity.BLOCKER

        weight = _unit_weight(rows)
        gap_kg = kg(gap_units * weight) if weight is not None else ZERO

        label = sku_label(ctx, sku_id, rows.iloc[0]["sku_text"])
        refs = ref_block(rows)
        refs["sku_id"] = int(sku_id)
        refs["sku_code"] = label
        refs["totals_by_source"] = {k: str(v) for k, v in sorted(totals.items())}
        refs["variance_fraction"] = str(variance)
        refs["variance_units"] = str(gap_units)
        refs["variance_kg"] = str(gap_kg)
        refs["threshold"] = str(threshold)
        if weight is None:
            refs["variance_kg_unavailable"] = True

        pct = (variance * 100).quantize(Decimal("0.01"))
        exceptions.append(
            ExceptionRecord(
                rule_code=rule.code,
                severity=severity,
                message=(
                    f"{label}: {high_name} reports {high} pieces but {low_name} "
                    f"reports {low} - a gap of {gap_units} pieces "
                    f"({fmt_kg(gap_kg)}), {pct}% against a {threshold * 100}% "
                    "threshold."
                ),
                mass_at_risk_kg=gap_kg,
                affected_refs=refs,
                suggested_fix=rule.suggested_fix,
            )
        )

    return RuleOutput(frame=frame, exceptions=exceptions)


def _unit_weight(rows: pd.DataFrame) -> Decimal | None:
    """The resolved pack weight for this SKU, to express the gap in kilograms."""
    for value in rows["pack_weight_kg"].tolist():
        if value is not None:
            return D(value)
    return None
