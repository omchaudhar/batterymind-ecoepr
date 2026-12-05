"""Small builders for unit-testing one rule at a time.

The acceptance tests go through files and SQLite. These let a rule be probed
with three lines and one master, which is how you pin down a boundary.
"""

from __future__ import annotations

import datetime as _dt
import itertools
from decimal import Decimal

import pandas as pd

from ecoepr.dates import quarter_bounds
from ecoepr.engine.context import ReconciliationConfig, RuleContext
from ecoepr.engine.frames import new_line_frame
from ecoepr.engine.r1_sku import r1_resolve_skus
from ecoepr.engine.r2_units import r2_normalise_units
from ecoepr.engine.r3_weight import r3_resolve_weights
from ecoepr.engine.r4_category import r4_assign_categories
from ecoepr.engine.r5_quantity import r5_reconcile_quantities
from ecoepr.engine.r6_mass import r6_compute_mass
from ecoepr.engine.r7_integrity import r7_dates, r7_integrity
from ecoepr.engine.result import RuleOutput
from ecoepr.enums import (
    BwmrCategory,
    Chemistry,
    SourceSystem,
    WeightSource,
)
from ecoepr.models import BatteryMaster, SkuAlias

PERIOD = (2026, 2)  # FY2026-27 Q2: 1 July to 30 September 2026
PERIOD_START, PERIOD_END = quarter_bounds(*PERIOD)

_counter = itertools.count(1)

#: Sentinel for `master(verified_on=NEVER)` - a weight that was never verified,
#: which is not the same as the builder's default of recently verified.
NEVER = object()

#: The ordered pipeline, so a test can stop wherever it likes.
PIPELINE = (
    ("r7_dates", r7_dates),
    ("r1", r1_resolve_skus),
    ("r2", r2_normalise_units),
    ("r3", r3_resolve_weights),
    ("r4", r4_assign_categories),
    ("r5", r5_reconcile_quantities),
    ("r6", r6_compute_mass),
    ("r7", r7_integrity),
)


def master(
    sku_id: int = 1,
    sku_code: str = "SKU-A",
    *,
    chemistry: Chemistry = Chemistry.LFP,
    category: BwmrCategory | None = BwmrCategory.EV,
    weight: str | Decimal | None = "10.000",
    weight_source: WeightSource | None = WeightSource.WEIGHED,
    verified_on: _dt.date | None = None,
    pieces_per_set: str | Decimal | None = None,
    description: str | None = None,
) -> BatteryMaster:
    # `verified_on=NEVER` means the master genuinely has no verification date,
    # as distinct from the default of "recently verified".
    if verified_on is NEVER:
        verified_on = None
    elif verified_on is None and weight is not None:
        verified_on = PERIOD_END - _dt.timedelta(days=30)
    return BatteryMaster(
        sku_id=sku_id,
        sku_code=sku_code,
        description=description or sku_code,
        chemistry=chemistry,
        bwmr_category=category,
        pack_weight_kg=None if weight is None else Decimal(str(weight)),
        weight_source=weight_source if weight is not None else None,
        weight_verified_on=verified_on if weight is not None else None,
        pieces_per_set=None if pieces_per_set is None else Decimal(str(pieces_per_set)),
    )


def alias(
    sku_id: int,
    alias_text: str,
    source_system: SourceSystem = SourceSystem.SALES,
) -> SkuAlias:
    return SkuAlias(
        alias_id=next(_counter),
        sku_id=sku_id,
        alias_text=alias_text,
        source_system=source_system,
        confirmed_by="test",
        confirmed_on=PERIOD_START,
    )


def context(
    masters=(),
    aliases=(),
    config: ReconciliationConfig | None = None,
    period=PERIOD,
) -> RuleContext:
    start, end = quarter_bounds(*period)
    return RuleContext(
        period_start=start,
        period_end=end,
        masters={m.sku_id: m for m in masters},
        aliases=list(aliases),
        config=config or ReconciliationConfig(),
    )


def line(**overrides) -> dict:
    """One source line, with workable defaults."""
    system = overrides.pop("source_system", SourceSystem.SALES)
    if isinstance(system, str):
        system = SourceSystem(system)
    record = {
        "line_key": overrides.pop("line_key", f"{system.value}:{next(_counter)}"),
        "source_system": system,
        "doc_id": 1,
        "row_number": 2,
        "invoice_no": "INV-1",
        "customer": "Acme Mobility",
        "sku_text": "SKU-A",
        "quantity_raw": "10",
        "unit_raw": "PCS",
        "date_raw": "2026-08-15",
        "category_raw": None,
        "state": "Maharashtra",
        "value_inr": None,
        "weighed_total_kg": None,
    }
    record.update(overrides)
    return record


def frame(*records: dict) -> pd.DataFrame:
    return new_line_frame(records)


def through(stop: str, records, ctx: RuleContext) -> RuleOutput:
    """Run the pipeline up to and including `stop`, and return its output.

    `through("r3", rows, ctx)` gives a frame with dates, SKUs, pieces and
    weights resolved, and the exceptions everything up to R3 produced.
    """
    data = records if isinstance(records, pd.DataFrame) else frame(*records)
    output = RuleOutput(frame=data)
    for name, rule in PIPELINE:
        output.extend(rule(output.frame, ctx))
        if name == stop:
            return output
    raise ValueError(f"unknown pipeline stage {stop!r}")


def codes(output: RuleOutput) -> list[str]:
    return sorted(exc.rule_code for exc in output.exceptions)


def only(output: RuleOutput, code: str):
    found = [exc for exc in output.exceptions if exc.rule_code == code]
    assert len(found) == 1, f"expected exactly one {code}, got {codes(output)}"
    return found[0]
