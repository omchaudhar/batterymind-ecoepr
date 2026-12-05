"""R3 - weight resolution, precedence and staleness.

The consultant interviewee's "single most common failure" lives here, so these
are the tests that matter most in the engine.
"""

from __future__ import annotations

import datetime as _dt
from decimal import Decimal

import builders as b
import pytest

from ecoepr.engine.context import ReconciliationConfig
from ecoepr.enums import Severity, SourceSystem, WeightSource


def test_the_master_weight_is_used_and_raises_nothing_when_weighed_and_fresh():
    ctx = b.context([b.master(1, "SKU-A", weight="11.200")])
    output = b.through("r3", [b.line()], ctx)
    assert output.frame["pack_weight_kg"].tolist() == [Decimal("11.200")]
    assert output.frame["weight_source"].tolist() == [WeightSource.WEIGHED]
    assert output.exceptions == []


def test_no_weight_blocks():
    ctx = b.context([b.master(1, "SKU-A", weight=None)])
    output = b.through("r3", [b.line(quantity_raw="10")], ctx)
    exc = b.only(output, "R3_NO_WEIGHT")
    assert exc.severity is Severity.BLOCKER
    assert output.frame["pack_weight_kg"].tolist() == [None]


def test_an_estimated_weight_warns_and_reports_the_mass_resting_on_it():
    ctx = b.context(
        [b.master(1, "SKU-A", weight="10.000", weight_source=WeightSource.ESTIMATED)]
    )
    output = b.through("r3", [b.line(quantity_raw="40")], ctx)
    exc = b.only(output, "R3_ESTIMATED_WEIGHT")
    assert exc.severity is Severity.WARNING
    assert exc.mass_at_risk_kg == Decimal("400.000")
    assert "400.000 kg of the filing rests on it" in exc.message


def test_a_never_verified_weight_is_stale():
    ctx = b.context([b.master(1, "SKU-A", weight="10.000", verified_on=b.NEVER)])
    output = b.through("r3", [b.line(quantity_raw="10")], ctx)
    exc = b.only(output, "R3_STALE_WEIGHT")
    assert exc.severity is Severity.WARNING
    assert "has never been verified" in exc.message


@pytest.mark.parametrize(
    "days_before_period_end,stale",
    [
        (30, False),
        (364, False),
        (365, False),  # exactly 12 months is still inside the window
        (400, True),
        (560, True),
    ],
)
def test_the_staleness_boundary(days_before_period_end, stale):
    verified = b.PERIOD_END - _dt.timedelta(days=days_before_period_end)
    ctx = b.context([b.master(1, "SKU-A", weight="10.000", verified_on=verified)])
    output = b.through("r3", [b.line()], ctx)
    codes = b.codes(output)
    assert ("R3_STALE_WEIGHT" in codes) is stale


def test_staleness_is_measured_against_the_period_end_not_today():
    """Re-running an old quarter must reproduce the exceptions it had then.

    A weight verified shortly before a long-past period end was fresh at
    filing time, and must still read as fresh when the quarter is re-run.
    """
    old_period = (2022, 1)
    start, end = b.quarter_bounds(*old_period)
    ctx = b.context(
        [b.master(1, "SKU-A", weight="10.000", verified_on=end - _dt.timedelta(days=60))],
        period=old_period,
    )
    rows = [b.line(date_raw=(start + _dt.timedelta(days=10)).isoformat())]
    output = b.through("r3", rows, ctx)
    assert "R3_STALE_WEIGHT" not in b.codes(output)


def test_the_staleness_window_is_configurable():
    verified = b.PERIOD_END - _dt.timedelta(days=200)
    ctx = b.context(
        [b.master(1, "SKU-A", weight="10.000", verified_on=verified)],
        config=ReconciliationConfig(stale_weight_months=3),
    )
    output = b.through("r3", [b.line()], ctx)
    assert "R3_STALE_WEIGHT" in b.codes(output)


# --- Precedence ----------------------------------------------------------


def test_a_shop_floor_weighing_beats_a_datasheet_weight():
    """A producer who actually weighs packs gets the benefit without having to
    edit master data - WEIGHED outranks DATASHEET."""
    ctx = b.context(
        [b.master(1, "SKU-A", weight="10.000", weight_source=WeightSource.DATASHEET)]
    )
    rows = [
        b.line(quantity_raw="10"),
        b.line(
            source_system=SourceSystem.PRODUCTION,
            quantity_raw="10",
            weighed_total_kg=Decimal("112.000"),  # 11.2 kg per pack, actually weighed
        ),
    ]
    output = b.through("r3", rows, ctx)
    sales_row = output.frame.iloc[0]
    assert sales_row["pack_weight_kg"] == Decimal("11.200")
    assert sales_row["weight_source"] is WeightSource.WEIGHED
    # And the datasheet warning no longer applies, because it is not in use.
    assert "R3_STALE_WEIGHT" not in b.codes(output)


def test_a_weighing_overrides_a_stale_master_weight():
    stale = b.PERIOD_END - _dt.timedelta(days=600)
    ctx = b.context([b.master(1, "SKU-A", weight="41.300", verified_on=stale)])
    rows = [
        b.line(quantity_raw="10"),
        b.line(
            source_system=SourceSystem.PRODUCTION,
            quantity_raw="10",
            weighed_total_kg=Decimal("425.000"),
        ),
    ]
    output = b.through("r3", rows, ctx)
    assert output.frame.iloc[0]["pack_weight_kg"] == Decimal("42.500")
    assert b.codes(output) == []


def test_a_weighing_without_a_piece_count_says_nothing_about_one_pack():
    ctx = b.context(
        [b.master(1, "SKU-A", weight="10.000", weight_source=WeightSource.DATASHEET)]
    )
    rows = [
        b.line(quantity_raw="10"),
        b.line(
            source_system=SourceSystem.PRODUCTION,
            quantity_raw="bad",
            weighed_total_kg=Decimal("112.000"),
        ),
    ]
    output = b.through("r3", rows, ctx)
    assert output.frame.iloc[0]["pack_weight_kg"] == Decimal("10.000")


def test_weight_problems_on_production_lines_are_not_reported_twice():
    """The underlying fault is one master-data row, not two lines."""
    ctx = b.context(
        [b.master(1, "SKU-A", weight="10.000", weight_source=WeightSource.ESTIMATED)]
    )
    rows = [
        b.line(quantity_raw="10"),
        b.line(source_system=SourceSystem.PRODUCTION, quantity_raw="10"),
    ]
    output = b.through("r3", rows, ctx)
    assert b.codes(output).count("R3_ESTIMATED_WEIGHT") == 1
