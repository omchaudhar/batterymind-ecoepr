"""R1 - SKU resolution, and the promise that fuzzy is never silent."""

from __future__ import annotations

from decimal import Decimal

import builders as b
import pytest

from ecoepr.engine.r1_sku import (
    ALIAS,
    ALIAS_OTHER_SYSTEM,
    EXACT,
    NORMALISED,
    UNRESOLVED,
    propose_aliases,
    propose_candidates,
    resolve_one,
)
from ecoepr.enums import Severity, SourceSystem


def test_exact_code_resolves():
    ctx = b.context([b.master(1, "SE-2W-LFP-48V30")])
    assert resolve_one("SE-2W-LFP-48V30", SourceSystem.SALES, ctx) == (1, EXACT)


def test_confirmed_alias_resolves():
    ctx = b.context(
        [b.master(1, "SE-2W-LFP-48V30")],
        [b.alias(1, "OLD-48V-PACK", SourceSystem.SALES)],
    )
    assert resolve_one("OLD-48V-PACK", SourceSystem.SALES, ctx) == (1, ALIAS)


def test_an_alias_confirmed_in_another_system_is_weaker_but_still_used():
    ctx = b.context(
        [b.master(1, "SE-2W-LFP-48V30")],
        [b.alias(1, "OLD-48V-PACK", SourceSystem.PRODUCTION)],
    )
    assert resolve_one("OLD-48V-PACK", SourceSystem.SALES, ctx) == (
        1,
        ALIAS_OTHER_SYSTEM,
    )


@pytest.mark.parametrize(
    "written",
    ["se-2w-lfp-48v30", "SE 2W LFP 48V30", "se2w/lfp/48v30", "SE_2W_LFP_48V30"],
)
def test_punctuation_and_case_resolve_silently(written):
    """A deterministic transform, so applying it needs no human."""
    ctx = b.context([b.master(1, "SE-2W-LFP-48V30")])
    assert resolve_one(written, SourceSystem.SALES, ctx) == (1, NORMALISED)


def test_surrounding_whitespace_is_still_an_exact_match():
    ctx = b.context([b.master(1, "SE-2W-LFP-48V30")])
    assert resolve_one("  SE-2W-LFP-48V30  ", SourceSystem.SALES, ctx) == (1, EXACT)


def test_an_extra_suffix_does_not_resolve():
    """`...48V-30AH` normalises differently from `...48V30`, so it must not
    be matched - this is the real two-product-codes case from the interviews."""
    ctx = b.context([b.master(1, "SE-2W-LFP-48V30")])
    assert resolve_one("SE-2W-LFP-48V-30AH", SourceSystem.SALES, ctx) == (
        None,
        UNRESOLVED,
    )


def test_an_ambiguous_normalised_match_is_refused_not_guessed():
    """Two masters normalising to the same string is a master-data problem.

    Picking the first would be a guess wearing a resolution's clothes.
    """
    ctx = b.context([b.master(1, "SKU-A"), b.master(2, "SKUA")])
    assert resolve_one("sku a", SourceSystem.SALES, ctx) == (None, UNRESOLVED)


def test_blank_sku_is_unresolved():
    ctx = b.context([b.master(1, "SKU-A")])
    assert resolve_one("", SourceSystem.SALES, ctx) == (None, UNRESOLVED)
    assert resolve_one(None, SourceSystem.SALES, ctx) == (None, UNRESOLVED)


# --- Fuzzy is proposed, never applied ------------------------------------


def test_a_close_code_blocks_and_proposes_rather_than_resolving():
    ctx = b.context([b.master(1, "SE-2W-LFP-48V30")])
    output = b.through("r1", [b.line(sku_text="SE-2W-LFP-48V-30AH")], ctx)

    assert output.frame["sku_id"].tolist() == [None]
    exc = b.only(output, "R1_UNRESOLVED_SKU")
    assert exc.severity is Severity.BLOCKER
    candidates = exc.affected_refs["candidates"]
    assert candidates and candidates[0]["sku_code"] == "SE-2W-LFP-48V30"
    assert "Confirm or reject" in exc.suggested_fix


def test_a_distant_code_proposes_nothing():
    ctx = b.context([b.master(1, "SE-2W-LFP-48V30")])
    assert propose_candidates("COMPLETELY-DIFFERENT-THING", ctx) == []


def test_candidates_are_capped_by_config():
    from ecoepr.engine.context import ReconciliationConfig

    masters = [b.master(i, f"SE-2W-LFP-48V3{i}") for i in range(1, 6)]
    ctx = b.context(
        masters, config=ReconciliationConfig(fuzzy_threshold=50, fuzzy_candidates=2)
    )
    assert len(propose_candidates("SE-2W-LFP-48V39X", ctx)) <= 2


def test_one_exception_per_spelling_not_per_line():
    """A 400-line export with one unknown code is one decision, not 400."""
    ctx = b.context([b.master(1, "SKU-A")])
    rows = [b.line(sku_text="MYSTERY-1") for _ in range(12)]
    rows += [b.line(sku_text="MYSTERY-2") for _ in range(3)]
    output = b.through("r1", rows, ctx)

    found = [e for e in output.exceptions if e.rule_code == "R1_UNRESOLVED_SKU"]
    assert len(found) == 2
    by_text = {e.affected_refs["sku_text"]: e for e in found}
    assert by_text["MYSTERY-1"].affected_refs["line_count"] == 12
    assert by_text["MYSTERY-2"].affected_refs["line_count"] == 3


def test_unresolved_mass_at_risk_is_flagged_as_an_estimate():
    """An unknown code has no weight, so its mass can only be guessed - and
    the guess has to be labelled, or it reads as a measurement."""
    ctx = b.context([b.master(1, "SKU-A", weight="10.000")])
    output = b.through("r1", [b.line(sku_text="MYSTERY", quantity_raw="5")], ctx)
    exc = b.only(output, "R1_UNRESOLVED_SKU")
    assert exc.affected_refs["mass_at_risk_estimated"] is True
    assert exc.mass_at_risk_kg == Decimal("50.000")  # 5 x median known weight


def test_resolve_queue_puts_the_commonest_spelling_first():
    ctx = b.context([b.master(1, "SKU-A")])
    rows = [b.line(sku_text="RARE")] + [b.line(sku_text="COMMON") for _ in range(5)]
    output = b.through("r1", rows, ctx)
    queue = propose_aliases(output.frame, ctx)
    assert [item["sku_text"] for item in queue] == ["COMMON", "RARE"]
    assert queue[0]["line_count"] == 5


def test_resolved_lines_raise_nothing():
    ctx = b.context([b.master(1, "SKU-A")])
    output = b.through("r1", [b.line(sku_text="SKU-A")], ctx)
    assert output.exceptions == []
    assert output.frame["sku_id"].tolist() == [1]
