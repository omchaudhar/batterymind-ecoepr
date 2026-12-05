"""R7 - dates, duplicates, non-positive quantities, orphans."""

from __future__ import annotations

from decimal import Decimal

import builders as b

from ecoepr.enums import Severity, SourceSystem


# --- Dates ---------------------------------------------------------------


def test_a_good_date_inside_the_period_raises_nothing():
    ctx = b.context([b.master(1, "SKU-A")])
    output = b.through("r7_dates", [b.line(date_raw="2026-08-15")], ctx)
    assert output.exceptions == []
    assert output.frame["in_period"].tolist() == [True]


def test_an_impossible_date_blocks():
    ctx = b.context([b.master(1, "SKU-A")])
    output = b.through("r7_dates", [b.line(date_raw="31-06-2026")], ctx)
    exc = b.only(output, "R7_UNREADABLE_DATE")
    assert exc.severity is Severity.BLOCKER
    assert output.frame["line_date"].tolist() == [None]


def test_a_missing_date_blocks():
    ctx = b.context([b.master(1, "SKU-A")])
    output = b.through("r7_dates", [b.line(date_raw=None)], ctx)
    assert "R7_UNREADABLE_DATE" in b.codes(output)


def test_out_of_period_lines_are_reported_with_the_mass_they_exclude():
    """Raised after R6, so the INFO says how much was left out rather than
    '0 kg', which nobody reads."""
    ctx = b.context([b.master(1, "SKU-A", weight="10.000")])
    rows = [
        b.line(quantity_raw="10"),
        b.line(quantity_raw="7", date_raw="2026-06-30"),  # the day before Q2
    ]
    output = b.through("r7", rows, ctx)
    exc = b.only(output, "R7_OUT_OF_PERIOD")
    assert exc.severity is Severity.INFO
    assert exc.mass_at_risk_kg == Decimal("70.000")
    assert exc.affected_refs["period"] == ["2026-07-01", "2026-09-30"]


def test_the_period_boundaries_are_inclusive():
    ctx = b.context([b.master(1, "SKU-A")])
    rows = [b.line(date_raw="2026-07-01"), b.line(date_raw="2026-09-30")]
    output = b.through("r7_dates", rows, ctx)
    assert output.frame["in_period"].tolist() == [True, True]


# --- Duplicates ----------------------------------------------------------


def test_the_same_line_twice_in_one_source_blocks():
    ctx = b.context([b.master(1, "SKU-A", weight="10.000")])
    rows = [
        b.line(invoice_no="INV-7", quantity_raw="20"),
        b.line(invoice_no="INV-7", quantity_raw="20"),
    ]
    output = b.through("r7", rows, ctx)
    exc = b.only(output, "R7_DUPLICATE_LINE")
    assert exc.severity is Severity.BLOCKER
    assert exc.affected_refs["occurrences"] == 2
    # Only the second occurrence is the double count.
    assert exc.mass_at_risk_kg == Decimal("200.000")
    assert len(exc.affected_refs["duplicate_line_keys"]) == 1


def test_the_same_invoice_line_in_sales_and_the_register_is_not_a_duplicate():
    """It is the cross-check R5 depends on. Deduplicating across sources would
    silently delete the evidence."""
    ctx = b.context([b.master(1, "SKU-A")])
    rows = [
        b.line(source_system=SourceSystem.SALES, invoice_no="INV-7", quantity_raw="20"),
        b.line(source_system=SourceSystem.INVOICE, invoice_no="INV-7", quantity_raw="20"),
    ]
    output = b.through("r7", rows, ctx)
    assert "R7_DUPLICATE_LINE" not in b.codes(output)


def test_differing_quantities_on_one_invoice_are_not_duplicates():
    ctx = b.context([b.master(1, "SKU-A")])
    rows = [
        b.line(invoice_no="INV-7", quantity_raw="20"),
        b.line(invoice_no="INV-7", quantity_raw="21"),
    ]
    output = b.through("r7", rows, ctx)
    assert "R7_DUPLICATE_LINE" not in b.codes(output)


def test_lines_without_an_invoice_number_are_not_checked_for_duplicates():
    ctx = b.context([b.master(1, "SKU-A")])
    rows = [b.line(invoice_no=None, quantity_raw="20") for _ in range(2)]
    output = b.through("r7", rows, ctx)
    assert "R7_DUPLICATE_LINE" not in b.codes(output)


# --- Non-positive quantities --------------------------------------------


def test_a_zero_quantity_warns():
    ctx = b.context([b.master(1, "SKU-A")])
    output = b.through("r7", [b.line(quantity_raw="0")], ctx)
    exc = b.only(output, "R7_NONPOSITIVE_QTY")
    assert exc.severity is Severity.WARNING
    assert exc.affected_refs["offsetting_lines_found"] is False


def test_a_negative_quantity_with_an_offsetting_line_says_so():
    ctx = b.context([b.master(1, "SKU-A")])
    rows = [
        b.line(invoice_no="INV-9", quantity_raw="20"),
        b.line(invoice_no="INV-9", quantity_raw="-20"),
    ]
    output = b.through("r7", rows, ctx)
    exc = b.only(output, "R7_NONPOSITIVE_QTY")
    assert exc.affected_refs["offsetting_lines_found"] is True
    assert "an offsetting positive line was found" in exc.message


def test_the_credit_note_source_is_declared_as_not_ingested():
    """Honesty about what was not checked. Proper credit-note matching needs a
    credit-note source, which the MVP does not ingest."""
    ctx = b.context([b.master(1, "SKU-A")])
    output = b.through("r7", [b.line(quantity_raw="0")], ctx)
    exc = b.only(output, "R7_NONPOSITIVE_QTY")
    assert exc.affected_refs["credit_note_source_ingested"] is False


# --- Orphan production --------------------------------------------------


def test_built_but_not_sold_is_information_not_a_problem():
    ctx = b.context([b.master(1, "SKU-A", weight="10.000")])
    rows = [b.line(source_system=SourceSystem.PRODUCTION, quantity_raw="60")]
    output = b.through("r7", rows, ctx)
    exc = b.only(output, "R7_ORPHAN_PRODUCTION")
    assert exc.severity is Severity.INFO
    assert exc.affected_refs["pieces_built"] == "60"
    assert exc.mass_at_risk_kg == Decimal("600.000")


def test_production_matched_by_any_sales_is_not_an_orphan():
    ctx = b.context([b.master(1, "SKU-A")])
    rows = [
        b.line(source_system=SourceSystem.PRODUCTION, quantity_raw="60"),
        b.line(source_system=SourceSystem.SALES, quantity_raw="1"),
    ]
    output = b.through("r7", rows, ctx)
    assert "R7_ORPHAN_PRODUCTION" not in b.codes(output)
