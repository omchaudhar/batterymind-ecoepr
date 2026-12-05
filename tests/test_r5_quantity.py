"""R5 - quantity reconciliation across sales, production and the invoice register."""

from __future__ import annotations

from decimal import Decimal

import builders as b

from ecoepr.engine.context import ReconciliationConfig
from ecoepr.enums import Severity, SourceSystem


def _three_sources(sales: str, production: str, invoice: str) -> list[dict]:
    return [
        b.line(source_system=SourceSystem.SALES, quantity_raw=sales),
        b.line(source_system=SourceSystem.PRODUCTION, quantity_raw=production),
        b.line(source_system=SourceSystem.INVOICE, quantity_raw=invoice),
    ]


def test_three_sources_agreeing_raise_nothing():
    ctx = b.context([b.master(1, "SKU-A")])
    output = b.through("r5", _three_sources("100", "100", "100"), ctx)
    assert output.exceptions == []


def test_a_three_percent_gap_blocks_at_the_two_percent_default():
    ctx = b.context([b.master(1, "SKU-A", weight="58.000")])
    output = b.through("r5", _three_sources("100", "103", "100"), ctx)
    exc = b.only(output, "R5_QTY_VARIANCE")
    assert exc.severity is Severity.BLOCKER


def test_a_one_percent_gap_only_warns():
    ctx = b.context([b.master(1, "SKU-A")])
    output = b.through("r5", _three_sources("100", "101", "100"), ctx)
    assert b.only(output, "R5_QTY_VARIANCE").severity is Severity.WARNING


def test_a_gap_exactly_on_the_threshold_warns_rather_than_blocks():
    ctx = b.context([b.master(1, "SKU-A")])
    output = b.through("r5", _three_sources("100", "102", "100"), ctx)
    assert b.only(output, "R5_QTY_VARIANCE").severity is Severity.WARNING


def test_raising_the_threshold_downgrades_the_severity_without_moving_the_figure():
    """PRD section 12: the 2% is a guess to be set with the first pilot."""
    rows = _three_sources("100", "103", "100")
    strict = b.through("r5", rows, b.context([b.master(1, "SKU-A")]))
    loose = b.through(
        "r5",
        rows,
        b.context(
            [b.master(1, "SKU-A")],
            config=ReconciliationConfig(qty_variance_threshold=Decimal("0.05")),
        ),
    )
    assert b.only(strict, "R5_QTY_VARIANCE").severity is Severity.BLOCKER
    assert b.only(loose, "R5_QTY_VARIANCE").severity is Severity.WARNING


def test_the_gap_is_reported_in_both_units_and_kilograms():
    """A 3% gap means nothing to a compliance owner until it is a tonnage."""
    ctx = b.context([b.master(1, "SKU-A", weight="58.000")])
    output = b.through("r5", _three_sources("100", "112", "100"), ctx)
    exc = b.only(output, "R5_QTY_VARIANCE")
    assert exc.affected_refs["variance_units"] == "12"
    assert exc.affected_refs["variance_kg"] == "696.000"
    assert exc.mass_at_risk_kg == Decimal("696.000")
    assert "12 pieces" in exc.message and "696.000 kg" in exc.message


def test_the_message_names_which_source_is_high_and_which_is_low():
    ctx = b.context([b.master(1, "SKU-A")])
    output = b.through("r5", _three_sources("100", "110", "100"), ctx)
    message = b.only(output, "R5_QTY_VARIANCE").message
    assert "PRODUCTION reports 110" in message
    assert "reports 100" in message


def test_one_source_alone_has_nothing_to_disagree_with():
    ctx = b.context([b.master(1, "SKU-A")])
    output = b.through("r5", [b.line(quantity_raw="100")], ctx)
    assert output.exceptions == []


def test_out_of_period_lines_are_excluded_from_the_comparison():
    ctx = b.context([b.master(1, "SKU-A")])
    rows = _three_sources("100", "100", "100")
    rows.append(
        b.line(source_system=SourceSystem.SALES, quantity_raw="500", date_raw="2026-01-15")
    )
    output = b.through("r5", rows, ctx)
    assert "R5_QTY_VARIANCE" not in b.codes(output)


def test_unresolved_lines_are_excluded_from_the_comparison():
    ctx = b.context([b.master(1, "SKU-A")])
    rows = _three_sources("100", "100", "100")
    rows.append(b.line(sku_text="MYSTERY", quantity_raw="500"))
    output = b.through("r5", rows, ctx)
    assert "R5_QTY_VARIANCE" not in b.codes(output)


def test_a_gap_with_no_known_weight_still_reports_the_unit_gap():
    ctx = b.context([b.master(1, "SKU-A", weight=None)])
    output = b.through("r5", _three_sources("100", "110", "100"), ctx)
    exc = b.only(output, "R5_QTY_VARIANCE")
    assert exc.affected_refs["variance_units"] == "10"
    assert exc.affected_refs["variance_kg_unavailable"] is True
