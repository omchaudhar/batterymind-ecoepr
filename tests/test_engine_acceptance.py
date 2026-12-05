"""The PRD's phase-1 done criteria, as tests.

> Done when: running the engine on the fixture reproduces the known mass per
> category and finds every injected fault, with no false blockers.

Both halves are asserted. "No false blockers" is the one people skip, and it is
the one that decides whether anybody trusts the exception list: a tool that
cries wolf on a clean quarter gets ignored on a dirty one.
"""

from __future__ import annotations

from decimal import Decimal

import make_fixture
import pytest

from ecoepr.engine.context import ReconciliationConfig
from ecoepr.engine.registry import RULES
from ecoepr.enums import SEVERITY_ORDER, Severity


# --- 1. The clean quarter --------------------------------------------------


def test_clean_fixture_matches_ground_truth_exactly(clean):
    # Decimal equality, not approx: a filing figure that is nearly right is
    # wrong, and the whole point of carrying Decimal is that this can be
    # asserted exactly.
    assert clean.actual_mass() == clean.expected_mass()
    assert clean.actual_units() == clean.expected_units()


def test_clean_fixture_is_high_confidence(clean):
    assert clean.actual_confidence() == clean.expected_confidence()
    assert set(clean.actual_confidence().values()) == {"HIGH"}


def test_clean_fixture_raises_no_blockers(clean):
    assert clean.result.blockers == []


def test_clean_fixture_raises_nothing_at_all(clean):
    # Not required by the PRD, which only forbids false blockers. But a clean
    # quarter that still produces warnings would mean the warning rules fire on
    # correct data, and the user would learn to ignore them.
    assert clean.result.exceptions == []


def test_clean_fixture_covers_every_category(clean):
    assert set(clean.actual_mass()) == {"EV", "PORTABLE", "AUTOMOTIVE", "INDUSTRIAL"}


# --- 2. Each fault, on its own --------------------------------------------


@pytest.mark.parametrize("fault", make_fixture.FAULTS_PRD)
def test_each_prd_fault_is_caught(scenario, fault):
    _assert_fault_caught(scenario([fault]), fault)


@pytest.mark.parametrize("fault", make_fixture.FAULTS_EXTRA)
def test_each_extra_fault_is_caught(scenario, fault):
    _assert_fault_caught(scenario([fault]), fault)


def _assert_fault_caught(scene, fault: str) -> None:
    expectation = make_fixture.FAULT_EXPECTATIONS[fault]
    expected_codes = expectation["codes"]
    allowed = set(expected_codes) | set(expectation["collateral"])

    for code, severity in expected_codes.items():
        found = scene.by_code(code)
        assert found, (
            f"fault {fault!r} did not raise {code}; "
            f"got {sorted(scene.codes()) or 'nothing'}"
        )
        assert {exc.severity.value for exc in found} == {severity}, (
            f"{code} fired at the wrong severity for fault {fault!r}"
        )

    # No false blockers: a single injected fault must not set off unrelated
    # blocking rules.
    unexpected = {
        exc.rule_code
        for exc in scene.result.blockers
        if exc.rule_code not in allowed
    }
    assert not unexpected, (
        f"fault {fault!r} raised unexpected blocker(s) {sorted(unexpected)}"
    )

    # The figure still has to be the one the generator computed by construction.
    assert scene.actual_mass() == scene.expected_mass()
    assert scene.actual_confidence() == scene.expected_confidence()


def test_datasheet_weight_lowers_confidence_without_an_exception(scenario):
    """The one fault that is not an error: better evidence would be nice."""
    scene = scenario(["datasheet_weight"])
    assert scene.result.blockers == []
    assert scene.actual_confidence()["EV"] == "MEDIUM"
    assert scene.actual_confidence() == scene.expected_confidence()


# --- 3. Every fault at once -----------------------------------------------


def test_all_faults_together_match_ground_truth(all_faults):
    assert all_faults.actual_mass() == all_faults.expected_mass()
    assert all_faults.actual_units() == all_faults.expected_units()
    assert all_faults.actual_confidence() == all_faults.expected_confidence()


def test_all_faults_raise_every_expected_code(all_faults):
    for fault, expectation in all_faults.ground_truth["expected"].items():
        for code in expectation["codes"]:
            assert code in all_faults.codes(), f"{fault} -> {code} missing"


def test_every_registered_rule_code_is_exercised(all_faults):
    """The fixture must be able to trigger every code the registry defines.

    A code with no way to produce it is either dead or untested, and both are
    worth knowing about before a producer relies on the list.
    """
    missing = set(RULES) - all_faults.codes()
    assert not missing, f"no fault produces {sorted(missing)}"


# --- 4. Ranking -----------------------------------------------------------


def test_exceptions_are_ranked_by_severity_then_mass(all_faults):
    keys = [
        (SEVERITY_ORDER[exc.severity], -exc.mass_at_risk_kg)
        for exc in all_faults.result.exceptions
    ]
    assert keys == sorted(keys), "R8 ordering is not severity then mass descending"


def test_rank_index_is_persisted_in_order(all_faults):
    assert [exc.rank_index for exc in all_faults.result.exceptions] == list(
        range(len(all_faults.result.exceptions))
    )


def test_biggest_blocker_comes_first(all_faults):
    first = all_faults.result.exceptions[0]
    assert first.severity is Severity.BLOCKER
    assert first.mass_at_risk_kg == max(
        exc.mass_at_risk_kg for exc in all_faults.result.blockers
    )


# --- 5. Reproducibility ---------------------------------------------------


def test_same_seed_gives_the_same_digest_and_figure(tmp_path):
    from conftest import build_scenario

    first = build_scenario(tmp_path / "a", ["alias", "stale_weight"], seed=99)
    second = build_scenario(tmp_path / "b", ["alias", "stale_weight"], seed=99)

    assert first.result.run.input_digest == second.result.run.input_digest
    assert first.actual_mass() == second.actual_mass()
    assert [e.rule_code for e in first.result.exceptions] == [
        e.rule_code for e in second.result.exceptions
    ]
    assert [e.message for e in first.result.exceptions] == [
        e.message for e in second.result.exceptions
    ]


def test_different_faults_give_a_different_digest(tmp_path):
    """The digest covers config and method, not the files' contents alone.

    Different source bytes must produce a different digest, or an audit trail
    cannot distinguish two runs.
    """
    from conftest import build_scenario

    clean = build_scenario(tmp_path / "clean", [], seed=5)
    dirty = build_scenario(tmp_path / "dirty", ["no_weight"], seed=5)
    assert clean.result.run.input_digest != dirty.result.run.input_digest


def test_config_changes_the_digest(tmp_path):
    from conftest import build_scenario

    default = build_scenario(tmp_path / "d", ["qty_variance"], seed=5)
    loosened = build_scenario(
        tmp_path / "l",
        ["qty_variance"],
        seed=5,
        config=ReconciliationConfig(qty_variance_threshold=Decimal("0.05")),
    )
    assert default.result.run.input_digest != loosened.result.run.input_digest


# --- 6. The threshold is config, not a literal ---------------------------


def test_variance_threshold_decides_severity(tmp_path):
    """PRD section 12 records the 2% as a guess to be set with the first pilot.

    A 3% variance must block at the 2% default and only warn once the
    threshold is raised above it - without touching rule code.
    """
    from conftest import build_scenario

    strict = build_scenario(tmp_path / "strict", ["qty_variance"], seed=5)
    assert [e.severity for e in strict.by_code("R5_QTY_VARIANCE")] == [Severity.BLOCKER]

    loose = build_scenario(
        tmp_path / "loose",
        ["qty_variance"],
        seed=5,
        config=ReconciliationConfig(qty_variance_threshold=Decimal("0.05")),
    )
    assert [e.severity for e in loose.by_code("R5_QTY_VARIANCE")] == [Severity.WARNING]
    # The figure itself must not move when a threshold moves.
    assert loose.actual_mass() == strict.actual_mass()


# --- 7. The audit trail --------------------------------------------------


def test_every_figure_has_a_derivation(all_faults):
    """PRD acceptance criterion 2: one click from the rows that produced it."""
    for category in all_faults.result.categories:
        derivation = category.derivation
        assert derivation["lines"], f"{category.bwmr_category} has no derivation"
        assert derivation["line_count"] == len(derivation["lines"])
        for line in derivation["lines"]:
            # Enough to find the source document and the row inside it.
            assert line["line_key"]
            assert line["doc_id"] is not None
            assert line["row_number"] is not None
            assert line["mass_kg"] is not None


def test_derivation_sums_to_the_figure(all_faults):
    for category in all_faults.result.categories:
        total = sum(
            (Decimal(line["mass_kg"]) for line in category.derivation["lines"]),
            Decimal(0),
        )
        assert total == category.total_mass_kg


def test_run_records_the_documents_and_method(all_faults):
    run = all_faults.result.run
    # Battery master, sales export, invoice register, build sheet. The master
    # counts: it supplies every pack weight, so a run that did not cite it
    # would leave the most consequential input off its own audit trail.
    assert len(run.input_doc_ids) == 4
    assert run.method_version
    assert len(run.input_digest) == 64
    assert run.config["qty_variance_threshold"] == "0.02"


def test_every_exception_names_a_registered_rule(all_faults):
    for exc in all_faults.result.exceptions:
        assert exc.rule_code in RULES
        assert exc.message
        assert exc.suggested_fix, f"{exc.rule_code} offers the user no next step"


def test_blocking_exceptions_point_at_specific_lines(all_faults):
    for exc in all_faults.result.blockers:
        refs = exc.affected_refs
        assert refs.get("line_keys") or refs.get("duplicate_line_keys"), (
            f"{exc.rule_code} gives the user nothing to open"
        )


def test_the_fixture_itself_is_byte_reproducible(tmp_path):
    """The generator claims the same seed gives the same bytes, and the audit
    trail rests on a file's content hash - so this has to be true, not nearly
    true. An XLSX is a zip full of timestamps, which made it quietly false
    until the timestamps were pinned.
    """
    import hashlib
    import time

    import make_fixture

    first = tmp_path / "one"
    second = tmp_path / "two"
    make_fixture.write(make_fixture.generate("2026Q2", 123, ["alias"]), first)
    time.sleep(1.1)  # straddle a second boundary, where this used to break
    make_fixture.write(make_fixture.generate("2026Q2", 123, ["alias"]), second)

    for name in (
        "battery_master.csv",
        "sales_export.csv",
        "invoice_register.csv",
        "build_sheet.xlsx",
        "ground_truth.json",
    ):
        digest_a = hashlib.sha256((first / name).read_bytes()).hexdigest()
        digest_b = hashlib.sha256((second / name).read_bytes()).hexdigest()
        assert digest_a == digest_b, f"{name} is not byte-reproducible"
