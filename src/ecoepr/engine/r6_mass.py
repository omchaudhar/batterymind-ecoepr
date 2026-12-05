"""R6 - mass computation and confidence.

`total_mass_kg` per category is the number that gets filed. Two properties
matter more than the arithmetic.

**It carries its working.** `derivation` holds every contributing line with the
piece count and the exact weight applied to it. The PRD's design note says
there is no screen in this product that shows a figure without a path to its
derivation; this is where that path comes from. Without it the figure is a
claim, and a consultant interviewee said plainly he would walk away from a
black box.

**Confidence is set by the worst contributing weight, not the average.** One
estimated weight in a category makes that category's figure LOW. Averaging
would let a single bad weight hide behind twenty good ones, which is the
failure the rule exists to surface.
"""

from __future__ import annotations

from decimal import Decimal

import pandas as pd

from ..enums import (
    CONFIDENCE_RANK,
    BwmrCategory,
    Confidence,
    WeightSource,
)
from ..models import CategoryResult
from ..quantities import ZERO, D, dsum, kg
from .context import RuleContext
from .frames import require_columns
from .result import RuleOutput


def r6_compute_mass(frame: pd.DataFrame, ctx: RuleContext) -> RuleOutput:
    """Set `mass_kg` per line. Rows that cannot be computed stay null."""
    require_columns(frame, "pieces", "direct_mass_kg", "pack_weight_kg", "in_period")
    frame = frame.copy()

    masses: list[object] = []
    for _, row in frame.iterrows():
        if row["direct_mass_kg"] is not None:
            masses.append(kg(row["direct_mass_kg"]))
            continue
        pieces, weight = row["pieces"], row["pack_weight_kg"]
        if pieces is None or weight is None:
            masses.append(None)
            continue
        masses.append(kg(D(pieces) * D(weight)))

    frame["mass_kg"] = pd.Series(masses, index=frame.index, dtype=object)
    return RuleOutput(frame=frame, exceptions=[])


def _line_confidence(row) -> Confidence:
    """Confidence contributed by one line's weight evidence."""
    if row["direct_mass_kg"] is not None:
        # Mass read straight off a kilogram line - no pack weight involved.
        return Confidence.HIGH
    source = row["weight_source"]
    if source is WeightSource.ESTIMATED or bool(row["weight_is_stale"]):
        return Confidence.LOW
    if source is WeightSource.DATASHEET:
        return Confidence.MEDIUM
    if source is WeightSource.WEIGHED:
        return Confidence.HIGH
    return Confidence.LOW


def build_category_results(
    frame: pd.DataFrame, ctx: RuleContext
) -> list[CategoryResult]:
    """One result per category present in the period, with its full derivation."""
    scope = frame[
        (frame["in_period"] == True)  # noqa: E712
        & (frame["source_system"] == ctx.config.mass_source)
        & frame["bwmr_category"].notna()
        & frame["mass_kg"].notna()
    ]
    if scope.empty:
        return []

    results: list[CategoryResult] = []
    for category, rows in scope.groupby("bwmr_category", sort=False):
        total = dsum(rows["mass_kg"].tolist())
        units = dsum([p for p in rows["pieces"].tolist() if p is not None])

        worst = Confidence.HIGH
        lines: list[dict] = []
        by_sku: dict[str, dict] = {}

        for _, row in rows.iterrows():
            line_confidence = _line_confidence(row)
            if CONFIDENCE_RANK[line_confidence] > CONFIDENCE_RANK[worst]:
                worst = line_confidence

            master = ctx.master(row["sku_id"])
            sku_code = master.sku_code if master else str(row["sku_text"])
            weight = row["pack_weight_kg"]
            source = row["weight_source"]

            lines.append(
                {
                    "line_key": str(row["line_key"]),
                    "doc_id": int(row["doc_id"]) if row["doc_id"] is not None else None,
                    "row_number": (
                        int(row["row_number"]) if row["row_number"] is not None else None
                    ),
                    "invoice_no": row["invoice_no"],
                    "date": row["line_date"].isoformat() if row["line_date"] else None,
                    "sku_code": sku_code,
                    "sku_text": str(row["sku_text"]),
                    "pieces": str(row["pieces"]) if row["pieces"] is not None else None,
                    "pack_weight_kg": str(weight) if weight is not None else None,
                    "weight_source": source.value if source is not None else "DIRECT_KG",
                    "weight_is_stale": bool(row["weight_is_stale"]),
                    "mass_kg": str(row["mass_kg"]),
                }
            )

            summary = by_sku.setdefault(
                sku_code,
                {
                    "sku_code": sku_code,
                    "pieces": ZERO,
                    "mass_kg": ZERO,
                    "pack_weight_kg": str(weight) if weight is not None else None,
                    "weight_source": (
                        source.value if source is not None else "DIRECT_KG"
                    ),
                    "line_count": 0,
                },
            )
            if row["pieces"] is not None:
                summary["pieces"] += D(row["pieces"])
            summary["mass_kg"] += D(row["mass_kg"])
            summary["line_count"] += 1

        results.append(
            CategoryResult(
                bwmr_category=(
                    category
                    if isinstance(category, BwmrCategory)
                    else BwmrCategory(str(category))
                ),
                total_mass_kg=kg(total),
                unit_count=units,
                confidence=worst,
                derivation={
                    "method": "sum(pieces * resolved pack weight) + direct kg lines",
                    "mass_source": ctx.config.mass_source.value,
                    "line_count": len(lines),
                    "by_sku": [
                        {
                            **summary,
                            "pieces": str(summary["pieces"]),
                            "mass_kg": str(kg(summary["mass_kg"])),
                        }
                        for summary in sorted(
                            by_sku.values(), key=lambda s: s["sku_code"]
                        )
                    ],
                    "lines": lines,
                },
            )
        )

    results.sort(key=lambda r: r.bwmr_category.value)
    return results
