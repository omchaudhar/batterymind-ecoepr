"""R2 - unit normalisation.

Everything becomes pieces, except kilogram lines, which carry mass directly and
must bypass weight resolution altogether. Giving a KG line a synthetic piece
count so the pipeline looks uniform would hand it to R3, which would multiply
it by a pack weight and invent mass.

One deliberate silence: when a SETS line belongs to a SKU that R1 could not
resolve, `R2_MISSING_SET_SIZE` is not raised. The set size is unknowable until
the SKU is known, and R1 has already blocked on it. Two blockers for one root
cause makes the exception list longer and the decision no clearer.
"""

from __future__ import annotations

import pandas as pd

from ..enums import Severity, Unit
from ..models import ExceptionRecord
from ..quantities import ZERO, parse_unit, to_pieces, try_D
from ._support import estimated_mass, ref_block, sku_label
from .context import RuleContext
from .frames import require_columns
from .registry import spec
from .result import RuleOutput
from .r1_sku import UNRESOLVED


def r2_normalise_units(frame: pd.DataFrame, ctx: RuleContext) -> RuleOutput:
    require_columns(frame, "quantity_raw", "unit_raw", "sku_id", "resolution_method")
    frame = frame.copy()

    pieces: list[object] = []
    direct: list[object] = []
    codes: list[object] = []

    for _, row in frame.iterrows():
        quantity = try_D(row["quantity_raw"])
        if quantity is None:
            pieces.append(None)
            direct.append(None)
            codes.append("R2_UNREADABLE_QTY")
            continue

        unit = parse_unit(row["unit_raw"])
        if unit is None:
            pieces.append(None)
            direct.append(None)
            codes.append("R2_UNKNOWN_UNIT")
            continue

        master = ctx.master(row["sku_id"])
        pieces_per_set = master.pieces_per_set if master is not None else None
        converted, direct_mass, error = to_pieces(quantity, unit, pieces_per_set)

        if error == "R2_MISSING_SET_SIZE" and row["resolution_method"] == UNRESOLVED:
            error = None  # R1 already blocks this line; see module docstring.

        pieces.append(converted)
        direct.append(direct_mass)
        codes.append(error)

    frame["pieces"] = pd.Series(pieces, index=frame.index, dtype=object)
    frame["direct_mass_kg"] = pd.Series(direct, index=frame.index, dtype=object)
    frame["_r2_code"] = pd.Series(codes, index=frame.index, dtype=object)

    exceptions = _exceptions(frame, ctx)
    frame = frame.drop(columns=["_r2_code"])
    return RuleOutput(frame=frame, exceptions=exceptions)


def _exceptions(frame: pd.DataFrame, ctx: RuleContext) -> list[ExceptionRecord]:
    exceptions: list[ExceptionRecord] = []
    failed = frame[frame["_r2_code"].notna()]
    if failed.empty:
        return exceptions

    # Group by the thing the user has to go and fix: the unit string for an
    # unrecognised unit, the SKU for a missing set size or a bad quantity.
    group_key = {
        "R2_UNKNOWN_UNIT": "unit_raw",
        "R2_MISSING_SET_SIZE": "sku_text",
        "R2_UNREADABLE_QTY": "sku_text",
    }

    for code, rows_for_code in failed.groupby("_r2_code", sort=True):
        rule = spec(str(code))
        key = group_key[str(code)]
        for value, rows in rows_for_code.groupby(key, sort=True, dropna=False):
            mass, estimated = estimated_mass(ctx, rows)
            refs = ref_block(rows)
            refs[key] = None if value is None else str(value)
            if estimated:
                refs["mass_at_risk_estimated"] = True

            if code == "R2_UNKNOWN_UNIT":
                message = (
                    f'Unit "{value}" on {refs["line_count"]} line(s) is not '
                    "pieces, sets or kilograms."
                )
            elif code == "R2_MISSING_SET_SIZE":
                label = sku_label(ctx, rows.iloc[0]["sku_id"], value)
                message = (
                    f"{label} is sold in sets on {refs['line_count']} line(s), "
                    "but the battery master does not record pieces per set."
                )
            else:
                message = (
                    f'Quantity on {refs["line_count"]} line(s) for "{value}" '
                    "could not be read as a number."
                )

            exceptions.append(
                ExceptionRecord(
                    rule_code=rule.code,
                    severity=Severity.BLOCKER,
                    message=message,
                    mass_at_risk_kg=mass,
                    affected_refs=refs,
                    suggested_fix=rule.suggested_fix,
                )
            )
    return exceptions
