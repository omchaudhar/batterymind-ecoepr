"""Battery master maintenance."""

from __future__ import annotations

import datetime as _dt
from decimal import Decimal

from ecoepr import repo
from ecoepr.db import connect
from ecoepr.enums import Chemistry, WeightSource

TODAY = _dt.date(2026, 9, 30)


def _conn():
    return connect(":memory:")


def test_a_sku_can_be_created_and_updated():
    conn = _conn()
    sku_id = repo.upsert_master(
        conn,
        {"sku_code": "SE-A", "chemistry": "LFP", "bwmr_category": "EV",
         "pack_weight_kg": "11.2", "weight_source": "WEIGHED",
         "weight_verified_on": "2026-08-01"},
    )
    master = repo.get_master(conn, sku_id)
    assert master.sku_code == "SE-A"
    assert master.pack_weight_kg == Decimal("11.2")

    repo.upsert_master(conn, {"sku_id": sku_id, "sku_code": "SE-A",
                              "chemistry": "NMC", "pack_weight_kg": "12"})
    assert repo.get_master(conn, sku_id).chemistry.value == "NMC"


def test_the_same_code_updates_rather_than_duplicating():
    conn = _conn()
    first = repo.upsert_master(conn, {"sku_code": "SE-A", "chemistry": "LFP"})
    second = repo.upsert_master(conn, {"sku_code": "SE-A", "chemistry": "NMC"})
    assert first == second
    assert len(repo.list_masters(conn)) == 1


def test_a_blank_weight_or_category_is_stored_as_nothing():
    """These are the states R3 and R4 report. A zero would hide a blocker."""
    conn = _conn()
    sku_id = repo.upsert_master(
        conn,
        {"sku_code": "SE-A", "chemistry": "LFP", "pack_weight_kg": "",
         "bwmr_category": "", "weight_source": "", "weight_verified_on": ""},
    )
    master = repo.get_master(conn, sku_id)
    assert master.pack_weight_kg is None
    assert master.bwmr_category is None
    assert master.weight_source is None
    assert master.weight_verified_on is None


def test_an_unrecognised_enum_value_is_refused_not_stored():
    conn = _conn()
    sku_id = repo.upsert_master(
        conn, {"sku_code": "SE-A", "chemistry": "UNOBTAINIUM",
               "bwmr_category": "SPACESHIP"}
    )
    master = repo.get_master(conn, sku_id)
    assert master.chemistry.value == "OTHER"
    assert master.bwmr_category is None


def test_recording_a_weighing_clears_both_estimate_and_staleness():
    conn = _conn()
    sku_id = repo.upsert_master(
        conn,
        {"sku_code": "SE-A", "chemistry": "LFP", "bwmr_category": "EV",
         "pack_weight_kg": "10", "weight_source": "ESTIMATED",
         "weight_verified_on": "2022-01-01"},
    )
    repo.record_weighing(conn, sku_id, "11.250")

    master = repo.get_master(conn, sku_id)
    assert master.pack_weight_kg == Decimal("11.250")
    assert master.weight_source is WeightSource.WEIGHED
    assert master.weight_verified_on == _dt.date.today()

    row = [r for r in repo.list_masters(conn) if r.master.sku_id == sku_id][0]
    assert not row.is_stale
    assert row.problem is None


def test_a_row_names_its_single_most_important_problem():
    conn = _conn()
    repo.upsert_master(conn, {"sku_code": "NO-WEIGHT", "chemistry": "LFP",
                              "bwmr_category": "EV"})
    repo.upsert_master(conn, {"sku_code": "NO-CAT", "chemistry": "LFP",
                              "pack_weight_kg": "10", "weight_source": "WEIGHED",
                              "weight_verified_on": "2026-09-01"})
    repo.upsert_master(conn, {"sku_code": "GUESSED", "chemistry": "LFP",
                              "bwmr_category": "EV", "pack_weight_kg": "10",
                              "weight_source": "ESTIMATED",
                              "weight_verified_on": "2026-09-01"})
    rows = {r.master.sku_code: r for r in repo.list_masters(conn, as_of=TODAY)}
    assert rows["NO-WEIGHT"].problem == "no weight"
    assert rows["NO-CAT"].problem == "no category"
    assert rows["GUESSED"].problem == "estimated weight"


def test_a_weight_unverified_for_over_a_year_is_stale():
    conn = _conn()
    repo.upsert_master(conn, {"sku_code": "OLD", "chemistry": "LFP",
                              "bwmr_category": "EV", "pack_weight_kg": "10",
                              "weight_source": "WEIGHED",
                              "weight_verified_on": "2025-01-01"})
    row = repo.list_masters(conn, as_of=TODAY)[0]
    assert row.is_stale
    assert row.problem == "weight not verified recently"


def test_search_and_the_problems_filter():
    conn = _conn()
    repo.upsert_master(conn, {"sku_code": "SE-EV-1", "chemistry": "LFP",
                              "bwmr_category": "EV", "pack_weight_kg": "10",
                              "weight_source": "WEIGHED",
                              "weight_verified_on": "2026-09-01"})
    repo.upsert_master(conn, {"sku_code": "SE-BAD-1", "chemistry": "LFP"})

    assert len(repo.list_masters(conn, query="EV")) == 1
    problems = repo.list_masters(conn, problems_only=True, as_of=TODAY)
    assert [r.master.sku_code for r in problems] == ["SE-BAD-1"]


def test_master_health_counts_each_kind_of_problem():
    conn = _conn()
    repo.upsert_master(conn, {"sku_code": "OK", "chemistry": "LFP",
                              "bwmr_category": "EV", "pack_weight_kg": "10",
                              "weight_source": "WEIGHED",
                              "weight_verified_on": "2026-09-01"})
    repo.upsert_master(conn, {"sku_code": "NOWT", "chemistry": "LFP",
                              "bwmr_category": "EV"})
    health = repo.master_health(conn, as_of=TODAY)
    assert health.total == 2
    assert health.no_weight == 1
    assert health.clean == 1


def test_deleting_a_sku_removes_its_aliases_too():
    from ecoepr.enums import SourceSystem
    from ecoepr.ingest.loaders import confirm_alias

    conn = _conn()
    sku_id = repo.upsert_master(conn, {"sku_code": "SE-A", "chemistry": "LFP"})
    confirm_alias(conn, sku_id, "OLD-CODE", SourceSystem.SALES)
    assert len(repo.list_aliases(conn)) == 1

    repo.delete_master(conn, sku_id)
    assert repo.list_aliases(conn) == []


# --- The portable weight test on the master -------------------------------


def _portable_row(weight):
    from decimal import Decimal

    from ecoepr.enums import BwmrCategory
    from ecoepr.models import BatteryMaster
    from ecoepr.repo import MasterRow

    return MasterRow(
        master=BatteryMaster(
            sku_id=1,
            sku_code="SKU-A",
            chemistry=Chemistry.LCO,
            bwmr_category=BwmrCategory.PORTABLE,
            pack_weight_kg=Decimal(weight),
            weight_source=WeightSource.WEIGHED,
        ),
        is_stale=False,
        alias_count=0,
        line_count=3,
    )


def test_a_portable_sku_over_five_kilograms_needs_attention():
    """Rule 3(1)(t) again, on the screen where a user would fix it rather
    than only in the engine, which never sees a SKU that did not sell."""
    row = _portable_row("5.400")
    assert row.portable_overweight is True
    assert row.needs_attention is True
    assert row.problem == "too heavy to be portable"


def test_a_portable_sku_under_five_kilograms_is_clean():
    row = _portable_row("0.420")
    assert row.portable_overweight is False
    assert row.needs_attention is False
    assert row.problem is None


def test_a_contradiction_with_the_rules_outranks_a_soft_weight_problem():
    """`problem` shows one label. A weight that is merely estimated is a
    reason to go and check; a weight that contradicts the category is a
    return line that is already wrong."""
    from dataclasses import replace

    row = _portable_row("5.400")
    row = replace(
        row, master=replace(row.master, weight_source=WeightSource.ESTIMATED)
    )
    assert row.problem == "too heavy to be portable"
