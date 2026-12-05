"""R8 - ranking. The biggest problem first, and the same order every time."""

from __future__ import annotations

from decimal import Decimal

from ecoepr.engine.r8_rank import r8_rank, summarise
from ecoepr.enums import Severity
from ecoepr.models import ExceptionRecord


def exc(code: str, severity: Severity, mass: str) -> ExceptionRecord:
    return ExceptionRecord(
        rule_code=code,
        severity=severity,
        message=f"{code} message",
        mass_at_risk_kg=Decimal(mass),
    )


def test_blockers_come_before_warnings_before_info():
    ranked = r8_rank(
        [
            exc("R7_OUT_OF_PERIOD", Severity.INFO, "9999"),
            exc("R3_STALE_WEIGHT", Severity.WARNING, "5000"),
            exc("R3_NO_WEIGHT", Severity.BLOCKER, "1"),
        ]
    )
    assert [e.severity for e in ranked] == [
        Severity.BLOCKER,
        Severity.WARNING,
        Severity.INFO,
    ]


def test_a_tiny_blocker_outranks_a_huge_warning():
    """Severity is the first key: a blocker stops the filing, a warning does
    not, however much mass it carries."""
    ranked = r8_rank(
        [
            exc("R3_STALE_WEIGHT", Severity.WARNING, "40000"),
            exc("R2_UNKNOWN_UNIT", Severity.BLOCKER, "12"),
        ]
    )
    assert ranked[0].rule_code == "R2_UNKNOWN_UNIT"


def test_mass_decides_within_a_severity():
    ranked = r8_rank(
        [
            exc("R2_UNKNOWN_UNIT", Severity.BLOCKER, "100"),
            exc("R3_NO_WEIGHT", Severity.BLOCKER, "9000"),
            exc("R1_UNRESOLVED_SKU", Severity.BLOCKER, "500"),
        ]
    )
    assert [e.mass_at_risk_kg for e in ranked] == [
        Decimal("9000"),
        Decimal("500"),
        Decimal("100"),
    ]


def test_the_order_is_never_alphabetical():
    """The PRD is explicit: not the first problem alphabetically."""
    ranked = r8_rank(
        [
            exc("Z_LAST", Severity.BLOCKER, "9000"),
            exc("A_FIRST", Severity.BLOCKER, "1"),
        ]
    )
    assert ranked[0].rule_code == "Z_LAST"


def test_ties_are_broken_deterministically():
    """Two runs of identical input must produce an identical audit pack, so a
    tie cannot be left to whatever order the rules happened to append in."""
    first = r8_rank(
        [
            exc("B_CODE", Severity.BLOCKER, "100"),
            exc("A_CODE", Severity.BLOCKER, "100"),
        ]
    )
    second = r8_rank(
        [
            exc("A_CODE", Severity.BLOCKER, "100"),
            exc("B_CODE", Severity.BLOCKER, "100"),
        ]
    )
    assert [e.rule_code for e in first] == [e.rule_code for e in second]


def test_rank_index_is_stamped_in_order():
    ranked = r8_rank([exc(f"CODE_{i}", Severity.WARNING, str(i)) for i in range(5)])
    assert [e.rank_index for e in ranked] == [0, 1, 2, 3, 4]


def test_ranking_an_empty_list_is_fine():
    assert r8_rank([]) == []


def test_summarise_counts_each_severity():
    counts = summarise(
        [
            exc("A", Severity.BLOCKER, "1"),
            exc("B", Severity.BLOCKER, "1"),
            exc("C", Severity.INFO, "1"),
        ]
    )
    assert counts == {"BLOCKER": 2, "WARNING": 0, "INFO": 1}
