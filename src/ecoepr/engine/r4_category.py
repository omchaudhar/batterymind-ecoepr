"""R4 - BWMR category assignment.

The battery master is the single authority on which category a SKU belongs to,
and `bwmr_category` on the frame always comes from there. But source systems
also declare a category of their own, and when the sales system and the build
sheet disagree about the same SKU, one of the two figures being filed is wrong.
That is `R4_CATEGORY_CONFLICT`, and it is a BLOCKER even though the master
gives us a usable answer - because the master might be the one that is wrong,
and nothing here can tell which.
"""

from __future__ import annotations

import pandas as pd

from ..enums import BwmrCategory, Severity, SourceSystem
from ..models import ExceptionRecord
from ._support import distinct, estimated_mass, join_human, ref_block, sku_label
from .context import RuleContext
from .frames import require_columns
from .registry import spec
from .result import RuleOutput

#: Spellings seen in real exports, mapped to the four filing categories.
_CATEGORY_ALIASES: dict[str, BwmrCategory] = {
    "PORTABLE": BwmrCategory.PORTABLE,
    "PORTABLE BATTERY": BwmrCategory.PORTABLE,
    "CONSUMER": BwmrCategory.PORTABLE,
    "AUTOMOTIVE": BwmrCategory.AUTOMOTIVE,
    "AUTO": BwmrCategory.AUTOMOTIVE,
    "SLI": BwmrCategory.AUTOMOTIVE,
    "EV": BwmrCategory.EV,
    "EV BATTERY": BwmrCategory.EV,
    "ELECTRIC VEHICLE": BwmrCategory.EV,
    "TRACTION": BwmrCategory.EV,
    "INDUSTRIAL": BwmrCategory.INDUSTRIAL,
    "ESS": BwmrCategory.INDUSTRIAL,
    "STATIONARY": BwmrCategory.INDUSTRIAL,
}


def parse_category(value: object) -> BwmrCategory | None:
    """Read a declared category, or None if it is absent or unrecognised.

    Unrecognised is treated as absent rather than as a conflict: a source
    system writing something this function has never seen is a mapping gap,
    not evidence about the category.
    """
    if isinstance(value, BwmrCategory):
        return value
    if value is None:
        return None
    text = str(value).strip().upper().replace("_", " ")
    if not text:
        return None
    return _CATEGORY_ALIASES.get(text)


def r4_assign_categories(frame: pd.DataFrame, ctx: RuleContext) -> RuleOutput:
    require_columns(frame, "sku_id", "category_raw", "in_period")
    frame = frame.copy()

    frame["bwmr_category"] = pd.Series(
        [ctx.category_of(sku_id) for sku_id in frame["sku_id"]],
        index=frame.index,
        dtype=object,
    )
    frame["_declared_category"] = pd.Series(
        [parse_category(value) for value in frame["category_raw"]],
        index=frame.index,
        dtype=object,
    )

    exceptions = _missing(frame, ctx) + _conflicts(frame, ctx)
    frame = frame.drop(columns=["_declared_category"])
    return RuleOutput(frame=frame, exceptions=exceptions)


def _scope(frame: pd.DataFrame, ctx: RuleContext) -> pd.DataFrame:
    return frame[
        (frame["in_period"] == True)  # noqa: E712
        & (frame["source_system"] == ctx.config.mass_source)
        & frame["sku_id"].notna()
    ]


def _missing(frame: pd.DataFrame, ctx: RuleContext) -> list[ExceptionRecord]:
    scope = _scope(frame, ctx)
    scope = scope[scope["bwmr_category"].isna()]
    if scope.empty:
        return []

    rule = spec("R4_NO_CATEGORY")
    exceptions: list[ExceptionRecord] = []
    for sku_id, rows in scope.groupby("sku_id", sort=True):
        mass, estimated = estimated_mass(ctx, rows)
        label = sku_label(ctx, sku_id, rows.iloc[0]["sku_text"])
        refs = ref_block(rows)
        refs["sku_id"] = int(sku_id)
        refs["sku_code"] = label
        if estimated:
            refs["mass_at_risk_estimated"] = True
        exceptions.append(
            ExceptionRecord(
                rule_code=rule.code,
                severity=Severity.BLOCKER,
                message=(
                    f"{label} has no BWMR category on the battery master, so "
                    "its mass cannot be placed in a return line."
                ),
                mass_at_risk_kg=mass,
                affected_refs=refs,
                suggested_fix=rule.suggested_fix,
            )
        )
    return exceptions


def _conflicts(frame: pd.DataFrame, ctx: RuleContext) -> list[ExceptionRecord]:
    """Disagreement between source systems, or between a source and the master."""
    rows_with_sku = frame[frame["sku_id"].notna()]
    if rows_with_sku.empty:
        return []

    rule = spec("R4_CATEGORY_CONFLICT")
    exceptions: list[ExceptionRecord] = []

    for sku_id, rows in rows_with_sku.groupby("sku_id", sort=True):
        declared = rows[rows["_declared_category"].notna()]
        if declared.empty:
            continue

        by_system: dict[str, set[str]] = {}
        for _, row in declared.iterrows():
            system = row["source_system"]
            name = system.value if isinstance(system, SourceSystem) else str(system)
            by_system.setdefault(name, set()).add(row["_declared_category"].value)

        seen = {value for values in by_system.values() for value in values}
        master_category = ctx.category_of(sku_id)
        if master_category is not None:
            seen.add(master_category.value)
        if len(seen) < 2:
            continue

        label = sku_label(ctx, sku_id, rows.iloc[0]["sku_text"])
        mass, estimated = estimated_mass(ctx, _scope(rows, ctx))
        refs = ref_block(declared)
        refs["sku_id"] = int(sku_id)
        refs["sku_code"] = label
        refs["declared_by_source"] = {k: sorted(v) for k, v in sorted(by_system.items())}
        refs["master_category"] = master_category.value if master_category else None
        if estimated:
            refs["mass_at_risk_estimated"] = True

        parts = [
            f"{system} says {join_human(sorted(values))}"
            for system, values in sorted(by_system.items())
        ]
        if master_category is not None:
            parts.append(f"the battery master says {master_category.value}")

        exceptions.append(
            ExceptionRecord(
                rule_code=rule.code,
                severity=Severity.BLOCKER,
                message=f"{label} is categorised inconsistently: " + "; ".join(parts) + ".",
                mass_at_risk_kg=mass,
                affected_refs=refs,
                suggested_fix=rule.suggested_fix,
            )
        )
    return exceptions
