"""R2 - unit normalisation, including the KG bypass."""

from __future__ import annotations

from decimal import Decimal

import builders as b

from ecoepr.enums import Severity


def test_pieces_are_carried_through():
    ctx = b.context([b.master(1, "SKU-A")])
    output = b.through("r2", [b.line(quantity_raw="25", unit_raw="PCS")], ctx)
    assert output.frame["pieces"].tolist() == [Decimal(25)]
    assert output.frame["direct_mass_kg"].tolist() == [None]
    assert output.exceptions == []


def test_sets_are_expanded_using_the_master():
    ctx = b.context([b.master(1, "SKU-A", pieces_per_set="4")])
    output = b.through("r2", [b.line(quantity_raw="3", unit_raw="SETS")], ctx)
    assert output.frame["pieces"].tolist() == [Decimal(12)]
    assert output.exceptions == []


def test_sets_without_a_set_size_blocks():
    ctx = b.context([b.master(1, "SKU-A", pieces_per_set=None)])
    output = b.through("r2", [b.line(quantity_raw="3", unit_raw="SETS")], ctx)
    exc = b.only(output, "R2_MISSING_SET_SIZE")
    assert exc.severity is Severity.BLOCKER
    assert output.frame["pieces"].tolist() == [None]


def test_a_missing_set_size_is_not_reported_when_the_sku_is_unknown():
    """R1 already blocks the line. Two blockers for one root cause makes the
    list longer without making the decision clearer."""
    ctx = b.context([b.master(1, "SKU-A", pieces_per_set="4")])
    output = b.through(
        "r2", [b.line(sku_text="MYSTERY", quantity_raw="3", unit_raw="SETS")], ctx
    )
    assert b.codes(output) == ["R1_UNRESOLVED_SKU"]


def test_an_unknown_unit_blocks_and_names_the_unit():
    ctx = b.context([b.master(1, "SKU-A")])
    output = b.through("r2", [b.line(unit_raw="CARTONS")], ctx)
    exc = b.only(output, "R2_UNKNOWN_UNIT")
    assert exc.severity is Severity.BLOCKER
    assert exc.affected_refs["unit_raw"] == "CARTONS"
    assert "CARTONS" in exc.message


def test_an_unreadable_quantity_blocks():
    ctx = b.context([b.master(1, "SKU-A")])
    output = b.through("r2", [b.line(quantity_raw="twelve")], ctx)
    exc = b.only(output, "R2_UNREADABLE_QTY")
    assert exc.severity is Severity.BLOCKER


def test_kg_lines_bypass_weight_resolution_entirely():
    """A KG line must never be multiplied by a pack weight."""
    ctx = b.context([b.master(1, "SKU-A", weight="10.000")])
    output = b.through("r6", [b.line(quantity_raw="250.5", unit_raw="KG")], ctx)
    row = output.frame.iloc[0]
    assert row["pieces"] is None
    assert row["direct_mass_kg"] == Decimal("250.500")
    assert row["pack_weight_kg"] is None  # R3 declined to touch it
    assert row["mass_kg"] == Decimal("250.500")  # not 2505.000


def test_unknown_units_are_grouped_by_the_unit_the_user_must_fix():
    ctx = b.context([b.master(1, "SKU-A")])
    rows = [b.line(unit_raw="CARTONS") for _ in range(3)]
    rows += [b.line(unit_raw="DRUMS")]
    output = b.through("r2", rows, ctx)
    found = [e for e in output.exceptions if e.rule_code == "R2_UNKNOWN_UNIT"]
    assert len(found) == 2
    assert {e.affected_refs["unit_raw"] for e in found} == {"CARTONS", "DRUMS"}


def test_thousands_separators_in_quantities_are_read():
    ctx = b.context([b.master(1, "SKU-A")])
    output = b.through("r2", [b.line(quantity_raw="1,250")], ctx)
    assert output.frame["pieces"].tolist() == [Decimal(1250)]
