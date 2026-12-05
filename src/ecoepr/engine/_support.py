"""Shared helpers for the rules.

Mostly about one problem: an exception has to report `mass_at_risk_kg`, because
R8 ranks on it and an exception that reports zero sorts to the bottom and gets
ignored. But the exceptions that matter most are often the ones where the mass
is unknown - an unresolved SKU has no weight, a SKU with no weight has no
weight. So we estimate, and we say so.

`affected_refs["mass_at_risk_estimated"] = True` marks any figure that came
from an estimate rather than from the SKU's own resolved weight. The UI and the
audit pack must show that distinction; an estimate presented as a measurement
would be exactly the kind of quiet fiction this product exists to remove.
"""

from __future__ import annotations

from decimal import Decimal
from statistics import median
from typing import Iterable, Sequence

import pandas as pd

from ..quantities import ZERO, D, kg


def ref_block(rows: pd.DataFrame, limit: int = 50) -> dict:
    """Drill-down refs for an exception, capped so one bad file cannot
    produce a megabyte of JSON."""
    keys = [str(k) for k in rows["line_key"].tolist()]
    block: dict = {
        "line_count": len(keys),
        "line_keys": keys[:limit],
        "doc_ids": sorted({int(d) for d in rows["doc_id"].tolist() if d is not None}),
        "source_systems": sorted(
            {
                s.value if hasattr(s, "value") else str(s)
                for s in rows["source_system"].tolist()
            }
        ),
    }
    if len(keys) > limit:
        block["line_keys_truncated"] = True
    row_numbers = [r for r in rows["row_number"].tolist() if r is not None]
    if row_numbers:
        block["row_numbers"] = [int(r) for r in row_numbers[:limit]]
    return block


def median_pack_weight(ctx) -> Decimal | None:
    """Median known pack weight across the master, for estimating only.

    Median rather than mean: a single 300 kg industrial pack among portable
    cells would drag a mean badly, and this figure is only ever used to rank
    exceptions.
    """
    weights = [
        m.pack_weight_kg for m in ctx.masters.values() if m.pack_weight_kg is not None
    ]
    if not weights:
        return None
    return kg(median(sorted(weights)))


def estimated_mass(
    ctx,
    rows: pd.DataFrame,
    weight: Decimal | None = None,
) -> tuple[Decimal, bool]:
    """Best available mass for a set of rows, and whether it is an estimate.

    Prefers, in order: a mass already computed by R6, a direct KG quantity, the
    supplied weight times the resolved piece count, and finally the median pack
    weight times the raw quantity.
    """
    total = ZERO
    estimated = False
    fallback = None

    for _, row in rows.iterrows():
        mass = row.get("mass_kg")
        if mass is not None:
            total += D(mass)
            continue
        direct = row.get("direct_mass_kg")
        if direct is not None:
            total += D(direct)
            continue

        pieces = row.get("pieces")
        if pieces is None:
            pieces = _loose_quantity(row.get("quantity_raw"))
            if pieces is not None:
                estimated = True
        if pieces is None:
            continue

        unit_weight = weight if weight is not None else row.get("pack_weight_kg")
        if unit_weight is None:
            if fallback is None:
                fallback = median_pack_weight(ctx)
            unit_weight = fallback
            estimated = True
        if unit_weight is None:
            continue
        total += D(pieces) * D(unit_weight)

    return kg(total), estimated


def _loose_quantity(value: object) -> Decimal | None:
    from ..quantities import try_D

    parsed = try_D(value)
    if parsed is None or parsed <= ZERO:
        return None
    return parsed


def sku_label(ctx, sku_id: object, sku_text: object = None) -> str:
    """How a SKU should be named in a message: master code where known."""
    master = ctx.master(sku_id) if sku_id is not None else None
    if master is not None:
        return master.sku_code
    return str(sku_text) if sku_text is not None else "(unknown SKU)"


def distinct(values: Iterable[object]) -> list:
    """Order-preserving unique, for stable messages and stable tests."""
    seen: list = []
    for value in values:
        if value not in seen:
            seen.append(value)
    return seen


def join_human(items: Sequence[object]) -> str:
    """`[a, b, c]` -> `"a, b and c"`."""
    texts = [str(i) for i in items]
    if not texts:
        return ""
    if len(texts) == 1:
        return texts[0]
    return ", ".join(texts[:-1]) + " and " + texts[-1]
