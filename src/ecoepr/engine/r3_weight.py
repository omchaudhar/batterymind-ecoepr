"""R3 - weight resolution, by source precedence.

An EPR consultant named stale product-level weight as the single most common
failure he sees: a weight carried from a superseded cell-supplier datasheet,
multiplied across a quarter of sales. The PRD therefore says this rule must be
loud rather than polite, which here means three things.

1. **Precedence is real, not notional.** `WEIGHED` beats `DATASHEET` beats
   `ESTIMATED`. Where the production file actually put a line on a scale,
   that weighing is better evidence than the master's datasheet figure, and it
   wins - so a producer who weighs packs gets the benefit without editing
   master data.

2. **Staleness is measured against the period end, not today**, so re-running
   an old quarter reproduces the exceptions it had at filing time.

3. **Every weight warning carries mass at risk.** A warning that says only
   "this weight is old" ranks nowhere and gets scrolled past. One that says
   "this weight is old and 41 tonnes of your filing rests on it" does not.
"""

from __future__ import annotations

from decimal import Decimal

import pandas as pd

from ..dates import months_between
from ..enums import Severity, SourceSystem, WeightSource, WEIGHT_SOURCE_PRECEDENCE
from ..models import ExceptionRecord
from ..quantities import ZERO, D, dsum, fmt_kg, kg
from ._support import estimated_mass, ref_block, sku_label
from .context import RuleContext
from .frames import require_columns
from .registry import spec
from .result import RuleOutput


def weighed_unit_weights(frame: pd.DataFrame) -> dict[int, Decimal]:
    """Per-SKU unit weight implied by production lines that were weighed.

    Only in-period production rows with both a weighed total and a piece count
    count; a weighing with no piece count says nothing about one pack.
    """
    rows = frame[
        (frame["source_system"] == SourceSystem.PRODUCTION)
        & (frame["in_period"] == True)  # noqa: E712
        & frame["weighed_total_kg"].notna()
        & frame["sku_id"].notna()
        & frame["pieces"].notna()
    ]
    totals: dict[int, list[tuple[Decimal, Decimal]]] = {}
    for _, row in rows.iterrows():
        pieces = D(row["pieces"])
        if pieces <= ZERO:
            continue
        totals.setdefault(int(row["sku_id"]), []).append(
            (D(row["weighed_total_kg"]), pieces)
        )

    resolved: dict[int, Decimal] = {}
    for sku_id, pairs in totals.items():
        mass = dsum(m for m, _ in pairs)
        pieces = dsum(p for _, p in pairs)
        if pieces > ZERO:
            resolved[sku_id] = kg(mass / pieces)
    return resolved


def r3_resolve_weights(frame: pd.DataFrame, ctx: RuleContext) -> RuleOutput:
    require_columns(frame, "sku_id", "pieces", "direct_mass_kg", "in_period")
    frame = frame.copy()

    weighed = weighed_unit_weights(frame)

    weights: list[object] = []
    sources: list[object] = []
    stale_flags: list[object] = []

    for _, row in frame.iterrows():
        # KG lines carry their own mass; R3 has nothing to say about them.
        if row["direct_mass_kg"] is not None:
            weights.append(None)
            sources.append(None)
            stale_flags.append(False)
            continue

        master = ctx.master(row["sku_id"])
        if master is None:
            weights.append(None)
            sources.append(None)
            stale_flags.append(False)
            continue

        candidates: list[tuple[int, Decimal, WeightSource, bool]] = []
        if master.pack_weight_kg is not None:
            source = master.weight_source or WeightSource.ESTIMATED
            stale = _is_stale(master.weight_verified_on, ctx)
            candidates.append(
                (WEIGHT_SOURCE_PRECEDENCE[source], master.pack_weight_kg, source, stale)
            )
        observed = weighed.get(int(row["sku_id"]) if row["sku_id"] is not None else -1)
        if observed is not None:
            # Weighed this period, so by definition not stale.
            candidates.append(
                (
                    WEIGHT_SOURCE_PRECEDENCE[WeightSource.WEIGHED],
                    observed,
                    WeightSource.WEIGHED,
                    False,
                )
            )

        if not candidates:
            weights.append(None)
            sources.append(None)
            stale_flags.append(False)
            continue

        # Precedence first, then freshness. Two candidates can both be WEIGHED -
        # a master weight recorded two years ago and a pack put on a scale this
        # quarter - and the stale one must not win the tie.
        candidates.sort(key=lambda c: (c[0], c[3]))
        _, weight, source, stale = candidates[0]
        weights.append(kg(weight))
        sources.append(source)
        stale_flags.append(stale)

    frame["pack_weight_kg"] = pd.Series(weights, index=frame.index, dtype=object)
    frame["weight_source"] = pd.Series(sources, index=frame.index, dtype=object)
    frame["weight_is_stale"] = pd.Series(stale_flags, index=frame.index, dtype=object)

    return RuleOutput(frame=frame, exceptions=_exceptions(frame, ctx))


def _is_stale(verified_on, ctx: RuleContext) -> bool:
    """Never verified counts as stale; so does verified too long ago."""
    if verified_on is None:
        return True
    return months_between(verified_on, ctx.as_of) > ctx.config.stale_weight_months


def _exceptions(frame: pd.DataFrame, ctx: RuleContext) -> list[ExceptionRecord]:
    """One exception per SKU per problem, carrying that SKU's mass at risk."""
    exceptions: list[ExceptionRecord] = []

    # Only the authoritative source's in-period lines put mass at risk; a
    # weight problem on a production cross-check line is the same underlying
    # master-data fault and would otherwise be reported twice.
    scope = frame[
        (frame["in_period"] == True)  # noqa: E712
        & (frame["source_system"] == ctx.config.mass_source)
        & frame["sku_id"].notna()
        & frame["direct_mass_kg"].isna()
    ]
    if scope.empty:
        return exceptions

    for sku_id, rows in scope.groupby("sku_id", sort=True):
        master = ctx.master(sku_id)
        label = sku_label(ctx, sku_id, rows.iloc[0]["sku_text"])
        weight = rows.iloc[0]["pack_weight_kg"]
        source = rows.iloc[0]["weight_source"]
        stale = bool(rows.iloc[0]["weight_is_stale"])

        if weight is None:
            mass, _ = estimated_mass(ctx, rows)
            rule = spec("R3_NO_WEIGHT")
            refs = ref_block(rows)
            refs["sku_id"] = int(sku_id)
            refs["sku_code"] = label
            refs["mass_at_risk_estimated"] = True
            exceptions.append(
                ExceptionRecord(
                    rule_code=rule.code,
                    severity=Severity.BLOCKER,
                    message=(
                        f"{label} has no pack weight on the battery master, so "
                        f"the mass of {refs['line_count']} sold line(s) cannot "
                        "be computed."
                    ),
                    mass_at_risk_kg=mass,
                    affected_refs=refs,
                    suggested_fix=rule.suggested_fix,
                )
            )
            continue

        mass, _ = estimated_mass(ctx, rows, weight=D(weight))

        if source is WeightSource.ESTIMATED:
            rule = spec("R3_ESTIMATED_WEIGHT")
            refs = ref_block(rows)
            refs["sku_id"] = int(sku_id)
            refs["sku_code"] = label
            refs["pack_weight_kg"] = str(weight)
            refs["weight_source"] = WeightSource.ESTIMATED.value
            exceptions.append(
                ExceptionRecord(
                    rule_code=rule.code,
                    severity=Severity.WARNING,
                    message=(
                        f"{label} uses an estimated pack weight of "
                        f"{fmt_kg(D(weight))}; {fmt_kg(mass)} of the filing "
                        "rests on it."
                    ),
                    mass_at_risk_kg=mass,
                    affected_refs=refs,
                    suggested_fix=rule.suggested_fix,
                )
            )

        if stale:
            rule = spec("R3_STALE_WEIGHT")
            verified = master.weight_verified_on if master else None
            age = (
                months_between(verified, ctx.as_of) if verified is not None else None
            )
            refs = ref_block(rows)
            refs["sku_id"] = int(sku_id)
            refs["sku_code"] = label
            refs["pack_weight_kg"] = str(weight)
            refs["weight_verified_on"] = verified.isoformat() if verified else None
            refs["age_months"] = age
            refs["as_of"] = ctx.as_of.isoformat()
            when = (
                "has never been verified"
                if verified is None
                else f"was last verified {age} months before the period end"
            )
            exceptions.append(
                ExceptionRecord(
                    rule_code=rule.code,
                    severity=Severity.WARNING,
                    message=(
                        f"{label}'s pack weight of {fmt_kg(D(weight))} {when}; "
                        f"{fmt_kg(mass)} of the filing rests on it."
                    ),
                    mass_at_risk_kg=mass,
                    affected_refs=refs,
                    suggested_fix=rule.suggested_fix,
                )
            )

    return exceptions
