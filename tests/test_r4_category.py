"""R4 - category assignment and cross-source conflict."""

from __future__ import annotations

import builders as b
import pytest

from ecoepr.engine.r4_category import parse_category
from ecoepr.enums import BwmrCategory, Severity, SourceSystem, WeightSource


def test_the_category_comes_from_the_master():
    ctx = b.context([b.master(1, "SKU-A", category=BwmrCategory.INDUSTRIAL)])
    output = b.through("r4", [b.line()], ctx)
    assert output.frame["bwmr_category"].tolist() == [BwmrCategory.INDUSTRIAL]
    assert output.exceptions == []


def test_no_category_on_the_master_blocks():
    ctx = b.context([b.master(1, "SKU-A", category=None)])
    output = b.through("r4", [b.line()], ctx)
    exc = b.only(output, "R4_NO_CATEGORY")
    assert exc.severity is Severity.BLOCKER
    assert exc.affected_refs["sku_code"] == "SKU-A"


@pytest.mark.parametrize(
    "text,expected",
    [
        ("EV", BwmrCategory.EV),
        ("ev", BwmrCategory.EV),
        ("Electric Vehicle", BwmrCategory.EV),
        ("TRACTION", BwmrCategory.EV),
        ("portable battery", BwmrCategory.PORTABLE),
        ("SLI", BwmrCategory.AUTOMOTIVE),
        ("ESS", BwmrCategory.INDUSTRIAL),
        ("INDUSTRIAL", BwmrCategory.INDUSTRIAL),
    ],
)
def test_declared_category_spellings(text, expected):
    assert parse_category(text) is expected


@pytest.mark.parametrize("text", ["", None, "   ", "WHO KNOWS", "misc"])
def test_an_unrecognised_declared_category_is_absent_not_conflicting(text):
    """A source writing something we have never seen is a mapping gap, not
    evidence about the category - treating it as a conflict would block a
    filing over a spelling."""
    assert parse_category(text) is None


def test_sources_disagreeing_with_each_other_blocks():
    ctx = b.context([b.master(1, "SKU-A", category=BwmrCategory.EV)])
    rows = [
        b.line(category_raw="EV"),
        b.line(source_system=SourceSystem.PRODUCTION, category_raw="INDUSTRIAL"),
    ]
    output = b.through("r4", rows, ctx)
    exc = b.only(output, "R4_CATEGORY_CONFLICT")
    assert exc.severity is Severity.BLOCKER
    assert exc.affected_refs["declared_by_source"] == {
        "PRODUCTION": ["INDUSTRIAL"],
        "SALES": ["EV"],
    }
    assert "PRODUCTION says INDUSTRIAL" in exc.message


def test_a_source_disagreeing_with_the_master_blocks():
    """The master gives a usable answer, but it might be the wrong one, and
    nothing here can tell which - so it blocks rather than quietly winning."""
    ctx = b.context([b.master(1, "SKU-A", category=BwmrCategory.EV)])
    output = b.through("r4", [b.line(category_raw="PORTABLE")], ctx)
    exc = b.only(output, "R4_CATEGORY_CONFLICT")
    assert exc.affected_refs["master_category"] == "EV"
    # The figure still uses the master, so the mass is still attributed.
    assert output.frame["bwmr_category"].tolist() == [BwmrCategory.EV]


def test_agreement_across_sources_raises_nothing():
    ctx = b.context([b.master(1, "SKU-A", category=BwmrCategory.EV)])
    rows = [
        b.line(category_raw="EV"),
        b.line(source_system=SourceSystem.PRODUCTION, category_raw="Electric Vehicle"),
        b.line(source_system=SourceSystem.INVOICE, category_raw=None),
    ]
    output = b.through("r4", rows, ctx)
    assert output.exceptions == []


def test_an_unknown_sku_is_not_a_category_conflict():
    ctx = b.context([b.master(1, "SKU-A", category=BwmrCategory.EV)])
    output = b.through("r4", [b.line(sku_text="MYSTERY", category_raw="EV")], ctx)
    assert b.codes(output) == ["R1_UNRESOLVED_SKU"]


# --- R4_PORTABLE_OVER_5KG -------------------------------------------------
#
# Rule 3(1)(t) of the Battery Waste Management Rules, 2022 defines a portable
# battery as sealed and "less than five kilograms". The weight is part of the
# definition, so this is the one category claim checkable against the law
# itself rather than against a second source system.


def _portable(weight, source=WeightSource.WEIGHED):
    return b.context(
        [
            b.master(
                1,
                "SKU-A",
                category=BwmrCategory.PORTABLE,
                weight=weight,
                weight_source=source,
            )
        ]
    )


def test_a_portable_pack_over_five_kilograms_blocks():
    output = b.through("r4", [b.line()], _portable("5.400"))
    exc = b.only(output, "R4_PORTABLE_OVER_5KG")
    assert exc.severity is Severity.BLOCKER
    assert exc.affected_refs["sku_code"] == "SKU-A"
    assert exc.affected_refs["pack_weight_kg"] == ["5.400"]
    assert "3(1)(t)" in exc.message


def test_five_kilograms_exactly_is_not_portable():
    """The Rules say "less than five kilograms". Five is not less than five,
    and a boundary read the other way would quietly pass the one case most
    likely to be a rounded entry."""
    output = b.through("r4", [b.line()], _portable("5.000"))
    assert "R4_PORTABLE_OVER_5KG" in b.codes(output)


def test_just_under_five_kilograms_is_fine():
    output = b.through("r4", [b.line()], _portable("4.999"))
    assert b.codes(output) == []


def test_a_heavy_pack_in_another_category_is_not_this_rule():
    """Only PORTABLE carries a weight in its definition. An industrial rack
    at 96 kg is exactly what the Rules expect."""
    ctx = b.context(
        [b.master(1, "SKU-A", category=BwmrCategory.INDUSTRIAL, weight="96.000")]
    )
    assert "R4_PORTABLE_OVER_5KG" not in b.codes(b.through("r4", [b.line()], ctx))


def test_an_estimated_weight_warns_rather_than_blocks():
    """The exception is an accusation and the evidence has to carry it.
    Blocking a producer's return on a weight this tool guessed would be the
    tool asserting something it does not know."""
    ctx = _portable("8.000", source=WeightSource.ESTIMATED)
    output = b.through("r4", [b.line()], ctx)
    exc = b.only(output, "R4_PORTABLE_OVER_5KG")
    assert exc.severity is Severity.WARNING
    assert "only an estimate" in exc.message
    assert "warning and not a blocker" in exc.message


def test_a_datasheet_weight_still_blocks():
    """A manufacturer's own figure is evidence, even if nobody weighed it."""
    ctx = _portable("8.000", source=WeightSource.DATASHEET)
    exc = b.only(b.through("r4", [b.line()], ctx), "R4_PORTABLE_OVER_5KG")
    assert exc.severity is Severity.BLOCKER


def test_a_sku_with_no_weight_at_all_raises_only_the_weight_rule():
    """R3 already says the weight is missing. Guessing a category error on
    top of a known gap would be two exceptions for one problem."""
    ctx = b.context(
        [
            b.master(
                1, "SKU-A", category=BwmrCategory.PORTABLE,
                weight=None, weight_source=None,
            )
        ]
    )
    assert "R4_PORTABLE_OVER_5KG" not in b.codes(b.through("r4", [b.line()], ctx))


def test_one_exception_per_sku_however_many_lines():
    """R3 resolves a single weight per SKU, so the SKU is the unit of this
    judgement. Raising it per line would bury the resolve queue under three
    hundred copies of one master-data error."""
    ctx = _portable("5.400")
    rows = [b.line(), b.line(), b.line(source_system=SourceSystem.PRODUCTION)]
    exc = b.only(b.through("r4", rows, ctx), "R4_PORTABLE_OVER_5KG")
    assert exc.affected_refs["pack_weight_kg"] == ["5.400"]
    assert exc.affected_refs["line_count"] >= 2


def test_the_threshold_is_the_rules_not_a_setting():
    """A configurable threshold here would invite someone to widen it, and
    the number is not ours to move."""
    from decimal import Decimal

    from ecoepr.engine.r4_category import PORTABLE_MAX_KG
    from ecoepr.engine.context import ReconciliationConfig

    assert PORTABLE_MAX_KG == Decimal("5")
    assert not any("portable" in f for f in ReconciliationConfig().as_dict())
