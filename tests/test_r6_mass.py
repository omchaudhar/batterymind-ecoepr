"""R6 - the figure, its confidence, and its working."""

from __future__ import annotations

import datetime as _dt
from decimal import Decimal

import builders as b

from ecoepr.engine.r6_mass import build_category_results
from ecoepr.enums import BwmrCategory, Confidence, SourceSystem, WeightSource


def _results(rows, ctx):
    output = b.through("r6", rows, ctx)
    return output, build_category_results(output.frame, ctx)


def test_mass_is_pieces_times_the_resolved_weight():
    ctx = b.context([b.master(1, "SKU-A", weight="11.200")])
    _, results = _results([b.line(quantity_raw="25")], ctx)
    assert len(results) == 1
    assert results[0].total_mass_kg == Decimal("280.000")
    assert results[0].unit_count == Decimal(25)


def test_direct_kilogram_lines_are_added_without_a_weight():
    ctx = b.context([b.master(1, "SKU-A", weight="11.200")])
    rows = [
        b.line(quantity_raw="10", unit_raw="PCS"),
        b.line(quantity_raw="55.500", unit_raw="KG"),
    ]
    _, results = _results(rows, ctx)
    assert results[0].total_mass_kg == Decimal("167.500")  # 112.000 + 55.500
    assert results[0].unit_count == Decimal(10)  # the KG line has no piece count


def test_categories_are_reported_separately():
    ctx = b.context(
        [
            b.master(1, "SKU-A", category=BwmrCategory.EV, weight="10.000"),
            b.master(2, "SKU-B", category=BwmrCategory.PORTABLE, weight="0.500"),
        ]
    )
    rows = [
        b.line(sku_text="SKU-A", quantity_raw="10"),
        b.line(sku_text="SKU-B", quantity_raw="100"),
    ]
    _, results = _results(rows, ctx)
    masses = {r.bwmr_category.value: r.total_mass_kg for r in results}
    assert masses == {"EV": Decimal("100.000"), "PORTABLE": Decimal("50.000")}


def test_only_the_authoritative_source_contributes_to_the_figure():
    """Kilograms placed on market means sold, not built. Production is a
    cross-check (R5) and an orphan check (R7), never an addend."""
    ctx = b.context([b.master(1, "SKU-A", weight="10.000")])
    rows = [
        b.line(source_system=SourceSystem.SALES, quantity_raw="10"),
        b.line(source_system=SourceSystem.PRODUCTION, quantity_raw="10"),
        b.line(source_system=SourceSystem.INVOICE, quantity_raw="10"),
    ]
    _, results = _results(rows, ctx)
    assert results[0].total_mass_kg == Decimal("100.000")


def test_out_of_period_lines_do_not_reach_the_figure():
    ctx = b.context([b.master(1, "SKU-A", weight="10.000")])
    rows = [
        b.line(quantity_raw="10"),
        b.line(quantity_raw="99", date_raw="2026-01-15"),
    ]
    _, results = _results(rows, ctx)
    assert results[0].total_mass_kg == Decimal("100.000")


# --- Confidence ----------------------------------------------------------


def test_all_weighed_is_high_confidence():
    ctx = b.context([b.master(1, "SKU-A", weight_source=WeightSource.WEIGHED)])
    _, results = _results([b.line()], ctx)
    assert results[0].confidence is Confidence.HIGH


def test_any_datasheet_weight_drops_the_category_to_medium():
    ctx = b.context(
        [
            b.master(1, "SKU-A", weight="10.000", weight_source=WeightSource.WEIGHED),
            b.master(2, "SKU-B", weight="10.000", weight_source=WeightSource.DATASHEET),
        ]
    )
    rows = [b.line(sku_text="SKU-A"), b.line(sku_text="SKU-B")]
    _, results = _results(rows, ctx)
    assert results[0].confidence is Confidence.MEDIUM


def test_one_bad_weight_cannot_hide_behind_twenty_good_ones():
    """Worst contributing weight, not an average. Averaging is how a single
    stale datasheet disappears into a category and gets filed."""
    ctx = b.context(
        [
            b.master(1, "SKU-A", weight="10.000", weight_source=WeightSource.WEIGHED),
            b.master(2, "SKU-B", weight="10.000", weight_source=WeightSource.ESTIMATED),
        ]
    )
    rows = [b.line(sku_text="SKU-A") for _ in range(20)]
    rows.append(b.line(sku_text="SKU-B", quantity_raw="1"))
    _, results = _results(rows, ctx)
    assert results[0].confidence is Confidence.LOW


def test_a_stale_weight_drops_confidence_even_when_nominally_weighed():
    stale = b.PERIOD_END - _dt.timedelta(days=600)
    ctx = b.context([b.master(1, "SKU-A", weight="10.000", verified_on=stale)])
    _, results = _results([b.line()], ctx)
    assert results[0].confidence is Confidence.LOW


def test_a_direct_kilogram_line_is_high_confidence():
    """Mass read off a scale needs no pack weight to be trusted."""
    ctx = b.context([b.master(1, "SKU-A", weight=None)])
    _, results = _results([b.line(quantity_raw="55.5", unit_raw="KG")], ctx)
    assert results[0].confidence is Confidence.HIGH


# --- Derivation ----------------------------------------------------------


def test_the_derivation_holds_every_contributing_line():
    ctx = b.context([b.master(1, "SKU-A", weight="10.000")])
    rows = [b.line(quantity_raw="3"), b.line(quantity_raw="4")]
    _, results = _results(rows, ctx)
    derivation = results[0].derivation
    assert derivation["line_count"] == 2
    assert len(derivation["lines"]) == 2
    assert sum(Decimal(line["mass_kg"]) for line in derivation["lines"]) == Decimal("70.000")


def test_every_derivation_line_can_be_traced_to_its_document_and_row():
    ctx = b.context([b.master(1, "SKU-A", weight="10.000")])
    _, results = _results([b.line()], ctx)
    line = results[0].derivation["lines"][0]
    assert line["doc_id"] == 1
    assert line["row_number"] == 2
    assert line["line_key"]
    assert line["pack_weight_kg"] == "10.000"
    assert line["weight_source"] == "WEIGHED"


def test_the_derivation_records_the_method_and_the_source():
    ctx = b.context([b.master(1, "SKU-A")])
    _, results = _results([b.line()], ctx)
    assert results[0].derivation["mass_source"] == "SALES"
    assert "pack weight" in results[0].derivation["method"]


def test_the_derivation_summarises_by_sku():
    ctx = b.context([b.master(1, "SKU-A", weight="10.000")])
    rows = [b.line(quantity_raw="3"), b.line(quantity_raw="4")]
    _, results = _results(rows, ctx)
    by_sku = results[0].derivation["by_sku"]
    assert len(by_sku) == 1
    assert by_sku[0]["sku_code"] == "SKU-A"
    assert by_sku[0]["pieces"] == "7"
    assert by_sku[0]["mass_kg"] == "70.000"
    assert by_sku[0]["line_count"] == 2


def test_lines_that_cannot_be_computed_contribute_nothing():
    ctx = b.context([b.master(1, "SKU-A", weight=None)])
    output, results = _results([b.line()], ctx)
    assert output.frame["mass_kg"].tolist() == [None]
    assert results == []
