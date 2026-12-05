"""The frame contract the rules agree on.

Sales lines, invoice lines and production records are carried in **one** frame,
discriminated by `source_system`. R5 exists to compare those three against each
other, so keeping them in separate frames would mean every rule after R4 had to
be written twice.

Every column is `object` dtype on purpose. A `float64` column would silently
convert the Decimals that `quantities.py` goes to some trouble to preserve.
"""

from __future__ import annotations

from typing import Iterable, Mapping

import pandas as pd

#: Written by the loader, read by the rules.
INPUT_COLUMNS: tuple[str, ...] = (
    "line_key",  # stable ref for drill-down, e.g. "SALES:1041"
    "source_system",  # SourceSystem
    "doc_id",
    "row_number",  # line in the original file
    "invoice_no",
    "customer",
    "sku_text",  # raw product code, exactly as written
    "quantity_raw",
    "unit_raw",
    "date_raw",
    "category_raw",  # category as the source system declares it, if it does
    "state",
    "value_inr",
    "weighed_total_kg",  # production only, when the line was actually weighed
)

#: Written by the rules, in pipeline order.
DERIVED_COLUMNS: tuple[str, ...] = (
    "line_date",  # r7_dates
    "in_period",  # r7_dates
    "sku_id",  # R1
    "resolution_method",  # R1: EXACT | ALIAS | ALIAS_OTHER_SYSTEM | NORMALISED | UNRESOLVED
    "pieces",  # R2
    "direct_mass_kg",  # R2, for KG lines only
    "pack_weight_kg",  # R3
    "weight_source",  # R3
    "weight_is_stale",  # R3
    "bwmr_category",  # R4
    "mass_kg",  # R6
)

ALL_COLUMNS: tuple[str, ...] = INPUT_COLUMNS + DERIVED_COLUMNS


def new_line_frame(records: Iterable[Mapping[str, object]] = ()) -> pd.DataFrame:
    """Build a frame holding the full contract, with absent values as None."""
    rows = [dict(r) for r in records]
    frame = pd.DataFrame(rows, columns=list(ALL_COLUMNS))
    for column in ALL_COLUMNS:
        frame[column] = frame[column].astype(object)
    frame = frame.where(pd.notna(frame), None)
    return frame.reset_index(drop=True)


def require_columns(frame: pd.DataFrame, *columns: str) -> None:
    """Guard a rule's inputs, so a pipeline ordering mistake fails loudly."""
    missing = [c for c in columns if c not in frame.columns]
    if missing:
        raise KeyError(
            f"frame is missing {missing}; check the rule order in engine.run"
        )


def in_scope(frame: pd.DataFrame, source_system=None) -> pd.DataFrame:
    """Rows inside the run period, optionally from one source system.

    Out-of-period rows stay in the frame (R7 reports them as INFO) but must not
    reach the figure, so every rule that computes or compares uses this.
    """
    mask = frame["in_period"] == True  # noqa: E712 - object dtype, not a bool dtype
    if source_system is not None:
        mask &= frame["source_system"] == source_system
    return frame[mask]
