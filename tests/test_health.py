"""The state-of-health model: its features, its export and its honesty."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
import pytest

from ecoepr.health import (
    FEATURE_NAMES,
    LogUnreadable,
    estimate,
    extract_features,
    grade,
    load_model,
    read_log,
)
from ecoepr.health.model import DEFAULT_MODEL_PATH, GRADE_BANDS

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "data" / "health" / "samples"

#: True SoH of the bundled samples, from data/health/samples/TRUE_VALUES.md.
TRUE_SOH = {
    "pack_healthy.csv": 92.8,
    "pack_midlife.csv": 81.1,
    "pack_aged.csv": 59.5,
}


@pytest.fixture(scope="module")
def model():
    return load_model()


def _synthetic_discharge(capacity_scale: float = 1.0, n: int = 300):
    """A smooth 4.2 V -> 2.7 V discharge whose duration scales with capacity."""
    duration = 3000.0 * capacity_scale
    t = np.linspace(0.0, duration, n)
    v = 4.2 - 1.5 * (t / duration) ** 0.8
    i = np.full(n, -2.0)
    temp = 24.0 + 8.0 * (t / duration)
    return v, i, temp, t


# --- Features -------------------------------------------------------------


def test_features_are_extracted_and_named_exactly(model):
    v, i, temp, t = _synthetic_discharge()
    features = extract_features(v, i, temp, t)
    assert features is not None
    assert tuple(features) == FEATURE_NAMES
    assert all(np.isfinite(x) for x in features.values())


def test_a_curve_that_never_crosses_the_bands_is_refused_not_zero_filled():
    """Zeros would teach the model that zero means healthy."""
    t = np.linspace(0, 600, 100)
    v = np.full(100, 4.05)  # a shallow top-up, never reaching 3.6 V
    assert extract_features(v, np.full(100, -2.0), np.full(100, 25.0), t) is None


def test_a_truncated_log_is_refused():
    t = np.linspace(0, 10, 5)
    assert extract_features(np.linspace(4.2, 3.0, 5), np.full(5, -2.0),
                            np.full(5, 25.0), t) is None


def test_window_features_shrink_as_capacity_shrinks():
    """The physical claim the model rests on: less charge left means less
    time and fewer amp-hours crossing a fixed voltage band."""
    healthy = extract_features(*_synthetic_discharge(1.0))
    aged = extract_features(*_synthetic_discharge(0.6))
    assert aged["t_3p80_3p60_s"] < healthy["t_3p80_3p60_s"]
    assert aged["ah_3p80_3p60"] < healthy["ah_3p80_3p60"]


def test_features_never_include_cycle_count():
    """A returned pack does not arrive with its history, so a model that
    leans on age cannot grade one."""
    assert not any("cycle" in name or "index" in name for name in FEATURE_NAMES)


# --- The exported model ---------------------------------------------------


def test_the_model_file_is_present_and_loads(model):
    assert DEFAULT_MODEL_PATH.is_file()
    assert model.kind in ("linear", "gradient_boosting")
    assert model.feature_names == FEATURE_NAMES


def test_the_tree_walk_terminates(model):
    """Regression. scikit-learn marks a leaf with feature == -2
    (TREE_UNDEFINED) and children == -1 (TREE_LEAF). Testing the feature
    against -1 never stops, and prediction spins forever on the first leaf.
    """
    if model.kind != "gradient_boosting":
        pytest.skip("only trees can spin")
    v, i, temp, t = _synthetic_discharge()
    features = extract_features(v, i, temp, t)
    value = model.predict(features)  # must return, not hang
    assert np.isfinite(value)

    for tree in model.trees:
        leaves = [n for n, left in enumerate(tree["left"]) if left == -1]
        assert leaves, "a tree with no leaf would never terminate"
        for leaf in leaves:
            assert tree["feature"][leaf] == -2  # the value that caused the bug


def test_the_model_carries_its_own_honest_metrics(model):
    assert model.mae is not None and 0 < model.mae < 15
    metrics = model.metrics
    assert metrics["loco_r2"] > 0.5
    # The leave-one-cell-out error must be worse than the random split, or
    # the split is not doing what it claims.
    assert metrics["loco_mae_pp"] > metrics["random_split_mae_pp"]
    # And it must beat predicting the mean, or the model is not worth having.
    assert metrics["loco_mae_pp"] < metrics["baseline_mae_pp"]


def test_transfer_to_an_unseen_chemistry_is_measured_and_worse(model):
    """The number that matters. Holding out a cell of a chemistry already in
    training flatters the model; holding out a whole corpus does not."""
    assert model.mae_new_chemistry is not None
    assert model.mae_same_chemistry is not None
    assert model.mae_new_chemistry > model.mae_same_chemistry
    assert model.metrics["lodo_per_dataset"]


def test_the_band_shown_to_a_user_is_the_transfer_error(model):
    """A producer's returned pack is the held-out-dataset case. Quoting the
    cell-wise error would claim three times more certainty than earned."""
    assert model.mae == pytest.approx(model.mae_new_chemistry)
    assert model.mae > model.mae_same_chemistry


def test_a_linear_model_would_not_have_survived_the_transfer_test(model):
    """Recorded because it nearly shipped. Ridge wins leave-one-cell-out and
    then misses by ~100 pp on an unseen chemistry: it extrapolates without
    bound, and the two corpora sit on a 3x different capacity scale. Trees
    saturate at their leaf values instead."""
    assert model.kind == "gradient_boosting"
    assert model.metadata.get("selected_on") == "leave-one-dataset-out"


def test_the_model_records_what_it_was_trained_on(model):
    training = model.metadata["training"]
    assert "18650" in training["chemistry"]
    assert model.metadata["validation"] == "leave-one-cell-out"
    assert len(model.metadata["cells"]) >= 3


def test_feature_importance_is_led_by_the_voltage_window_features(model):
    top = [name for name, _ in model.importance()[:3]]
    assert any(name.startswith(("ah_", "t_")) for name in top)


# --- Grades ---------------------------------------------------------------


@pytest.mark.parametrize(
    "soh,expected",
    [(0.95, "A"), (0.80, "A"), (0.79, "B"), (0.70, "B"), (0.65, "C"),
     (0.59, "D"), (0.0, "D")],
)
def test_grade_bands(soh, expected):
    assert grade(soh)[0] == expected


def test_grade_bands_are_data_not_logic():
    """They are a product decision, so they must be editable without touching
    a function."""
    assert len(GRADE_BANDS) == 4
    assert [b[0] for b in GRADE_BANDS] == ["A", "B", "C", "D"]


# --- End to end on real cycles -------------------------------------------


def _read_sample(name: str):
    rows = list(csv.DictReader(open(SAMPLES / name, encoding="utf-8")))
    return {
        key: np.array([float(r[key]) for r in rows])
        for key in ("time_s", "voltage_v", "current_a", "temperature_c")
    }


@pytest.mark.parametrize("name", sorted(TRUE_SOH))
def test_the_bundled_samples_score_close_to_their_true_value(name, model):
    """These cycles were in training, so this checks the pipeline end to end,
    not the model's generalisation. The honest number is the held-out MAE."""
    cols = _read_sample(name)
    result = estimate(cols["voltage_v"], cols["current_a"],
                      cols["temperature_c"], cols["time_s"], model)
    assert result is not None
    assert abs(result.soh_pct - TRUE_SOH[name]) < 2.0


def test_an_estimate_reports_an_interval_not_just_a_number(model):
    cols = _read_sample("pack_midlife.csv")
    result = estimate(cols["voltage_v"], cols["current_a"],
                      cols["temperature_c"], cols["time_s"], model)
    low, high = result.interval_pp
    assert low < result.soh_pct < high
    assert abs((high - low) / 2 - model.mae) < 1e-9


def test_an_estimate_states_what_it_was_trained_on(model):
    cols = _read_sample("pack_aged.csv")
    result = estimate(cols["voltage_v"], cols["current_a"],
                      cols["temperature_c"], cols["time_s"], model)
    assert any("extrapolation" in note for note in result.notes)


def test_a_shallow_discharge_returns_nothing_rather_than_a_guess(model):
    t = np.linspace(0, 600, 120)
    v = np.linspace(4.15, 3.95, 120)
    assert estimate(v, np.full(120, -2.0), np.full(120, 25.0), t, model) is None


# --- Reading a log --------------------------------------------------------


def test_a_log_is_read_with_its_own_column_names(tmp_path):
    path = tmp_path / "bms.csv"
    path.write_text(
        "Test_Time,Voltage_measured,Current_measured,Cell_Temp\n"
        + "".join(f"{i},{4.2 - i * 0.004},-2.0,25.0\n" for i in range(200)),
        encoding="utf-8",
    )
    log = read_log(path)
    assert log.rows == 200
    assert log.columns["voltage_v"] == "Voltage_measured"
    assert log.columns["temperature_c"] == "Cell_Temp"
    assert not log.temperature_assumed


def test_a_log_without_temperature_says_so_rather_than_failing(tmp_path):
    path = tmp_path / "bms.csv"
    path.write_text(
        "time,voltage,current\n"
        + "".join(f"{i},{4.2 - i * 0.004},-2.0\n" for i in range(200)),
        encoding="utf-8",
    )
    log = read_log(path)
    assert log.temperature_assumed
    assert np.allclose(log.temperature_c, 25.0)


def test_a_log_missing_voltage_is_refused_with_the_columns_it_did_see(tmp_path):
    path = tmp_path / "bad.csv"
    path.write_text("time,amps\n1,2\n", encoding="utf-8")
    with pytest.raises(LogUnreadable, match="voltage_v"):
        read_log(path)


# --- The model card -------------------------------------------------------


def test_the_model_card_exists_and_states_where_not_to_trust_it():
    card = (ROOT / "data" / "health" / "MODEL_CARD.md").read_text(encoding="utf-8")
    assert "leave-one-cell-out" in card
    assert "Where this model should not be trusted" in card
    assert "e-2W" in card and "extrapolate" in card
    assert "not a standard" in card


def test_the_dataset_records_its_provenance():
    source = (ROOT / "data" / "health" / "SOURCE.md").read_text(encoding="utf-8")
    assert "NASA" in source
    assert "Oxford" in source
    assert "SHA-256" in source
    assert "Neither corpus contains Indian e-2W" in source


def test_the_training_data_is_committed_and_readable():
    rows = list(csv.DictReader(
        open(ROOT / "data" / "health" / "cycles.csv", encoding="utf-8")
    ))
    assert len(rows) > 1000
    assert len({r["cell"] for r in rows}) >= 10
    assert all(0.3 < float(r["soh"]) < 1.2 for r in rows)


def test_the_corpus_spans_more_than_one_chemistry():
    """One chemistry cannot measure transfer, and transfer is the thing the
    product depends on."""
    rows = list(csv.DictReader(
        open(ROOT / "data" / "health" / "cycles.csv", encoding="utf-8")
    ))
    assert len({r["dataset"] for r in rows}) >= 2
    assert len({r["chemistry"] for r in rows}) >= 2
    assert len({r["ambient_c"] for r in rows}) >= 2


def test_the_model_file_is_small_enough_to_ship():
    """It travels with the application, so it has to stay a file not a blob."""
    assert DEFAULT_MODEL_PATH.stat().st_size < 1_000_000
    json.loads(DEFAULT_MODEL_PATH.read_text(encoding="utf-8"))
