"""R4 - category assignment and cross-source conflict."""

from __future__ import annotations

import builders as b
import pytest

from ecoepr.engine.r4_category import parse_category
from ecoepr.enums import BwmrCategory, Severity, SourceSystem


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
