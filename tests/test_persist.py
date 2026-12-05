"""Saving a run, and the resolution that has to survive a re-import."""

from __future__ import annotations

import make_fixture

from ecoepr.db import connect
from ecoepr.engine import persist
from ecoepr.engine.run import reconcile
from ecoepr.enums import ExceptionStatus, RunStatus, Severity
from ecoepr.ingest.fixture import load_directory
from ecoepr.ingest.loaders import build_context, build_frame

PERIOD = "2026Q2"


def _run(conn):
    return reconcile(
        build_frame(conn),
        PERIOD,
        documents=[],
        ctx=build_context(conn, PERIOD),
    )


def _loaded(tmp_path, faults=("no_weight", "stale_weight")):
    fixture = make_fixture.generate(PERIOD, 3, list(faults))
    make_fixture.write(fixture, tmp_path / "fx")
    conn = connect(":memory:")
    load_directory(conn, tmp_path / "fx")
    return conn


def test_a_run_round_trips(tmp_path):
    conn = _loaded(tmp_path)
    result = _run(conn)
    run_id = persist.save_run(conn, result)

    saved = persist.get_run(conn, run_id)
    assert saved["method_version"] == result.run.method_version
    assert saved["input_digest"] == result.run.input_digest
    assert saved["status"] is RunStatus.DRAFT

    categories = persist.get_categories(conn, run_id)
    assert {c.bwmr_category for c in categories} == {
        c.bwmr_category for c in result.categories
    }
    assert [c.total_mass_kg for c in categories] == [
        c.total_mass_kg for c in result.categories
    ]


def test_exceptions_keep_their_r8_order(tmp_path):
    conn = _loaded(tmp_path)
    run_id = persist.save_run(conn, _run(conn))
    saved = persist.get_exceptions(conn, run_id)
    assert [e.rank_index for e in saved] == list(range(len(saved)))
    severities = [e.severity for e in saved]
    assert severities == sorted(
        severities, key=lambda s: {Severity.BLOCKER: 0, Severity.WARNING: 1, Severity.INFO: 2}[s]
    )


def test_derivation_survives_the_round_trip(tmp_path):
    conn = _loaded(tmp_path)
    run_id = persist.save_run(conn, _run(conn))
    for category in persist.get_categories(conn, run_id):
        assert category.derivation["lines"]
        assert category.derivation["line_count"] == len(category.derivation["lines"])


def test_resolving_an_exception_is_recorded(tmp_path):
    conn = _loaded(tmp_path)
    run_id = persist.save_run(conn, _run(conn))
    first = persist.get_exceptions(conn, run_id)[0]

    persist.set_exception_status(
        conn, first.exception_id, ExceptionStatus.ACCEPTED, "Filing anyway, see note."
    )
    again = persist.get_exceptions(conn, run_id)[0]
    assert again.status is ExceptionStatus.ACCEPTED
    assert again.resolution_note == "Filing anyway, see note."


def test_a_resolution_survives_a_re_run(tmp_path):
    """Without this, fixing one file and re-importing would wipe every note a
    user had written, and nobody writes a second note after losing the first.
    """
    conn = _loaded(tmp_path)
    first_run = persist.save_run(conn, _run(conn))
    target = next(
        e for e in persist.get_exceptions(conn, first_run)
        if e.rule_code == "R3_STALE_WEIGHT"
    )
    persist.set_exception_status(
        conn, target.exception_id, ExceptionStatus.ACCEPTED, "Re-weigh scheduled."
    )

    second_run = persist.save_run(conn, _run(conn))
    carried = next(
        e for e in persist.get_exceptions(conn, second_run)
        if e.rule_code == "R3_STALE_WEIGHT"
    )
    assert carried.exception_id != target.exception_id
    assert carried.status is ExceptionStatus.ACCEPTED
    assert carried.resolution_note == "Re-weigh scheduled."


def test_an_untouched_exception_arrives_open_again(tmp_path):
    """Only a decision is carried forward, never a stale silence."""
    conn = _loaded(tmp_path)
    persist.save_run(conn, _run(conn))
    second = persist.save_run(conn, _run(conn))
    assert all(
        e.status is ExceptionStatus.OPEN for e in persist.get_exceptions(conn, second)
    )


def test_the_fingerprint_identifies_the_thing_not_the_row_order(tmp_path):
    conn = _loaded(tmp_path)
    run_a = persist.save_run(conn, _run(conn))
    run_b = persist.save_run(conn, _run(conn))

    def marks(run_id):
        return {
            row["rule_code"]: row["fingerprint"]
            for row in conn.execute(
                "SELECT rule_code, fingerprint FROM exception WHERE run_id = ?",
                (run_id,),
            )
        }

    assert marks(run_a) == marks(run_b)


def test_runs_are_listed_newest_first_with_their_blocker_count(tmp_path):
    conn = _loaded(tmp_path)
    first = persist.save_run(conn, _run(conn))
    second = persist.save_run(conn, _run(conn))

    runs = persist.list_runs(conn)
    assert [r["run_id"] for r in runs] == [second, first]
    assert runs[0]["open_blockers"] >= 1
    assert runs[0]["total_mass_kg"] > 0
    assert persist.latest_run(conn)["run_id"] == second


def test_a_run_can_be_marked_final(tmp_path):
    conn = _loaded(tmp_path)
    run_id = persist.save_run(conn, _run(conn))
    persist.set_run_status(conn, run_id, RunStatus.FINAL)
    assert persist.get_run(conn, run_id)["status"] is RunStatus.FINAL
