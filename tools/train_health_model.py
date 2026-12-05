#!/usr/bin/env python3
"""Train the state-of-health model and export it for the application.

**Validation is leave-one-cell-out.** Train on three cells, predict the
fourth, rotate. This is the only protocol that answers the question the
product actually asks - "what will this say about a pack it has never seen?"

A random train/test split would put cycle 94 of B0005 in training and cycle 95
in test. Those two rows are nearly identical, so the model scores brilliantly
by memorising the cell rather than learning degradation. The script reports
that inflated number too, next to the honest one, because the gap between them
is the single most useful thing on the page.

Run:
    uv run --group ml python tools/train_health_model.py
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ecoepr.health.features import FEATURE_NAMES  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CSV = ROOT / "data" / "health" / "cycles.csv"
DEFAULT_OUT = ROOT / "src" / "ecoepr" / "health" / "soh_model.json"
DEFAULT_CARD = ROOT / "data" / "health" / "MODEL_CARD.md"


def metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict:
    error = y_pred - y_true
    ss_res = float(np.sum(error**2))
    ss_tot = float(np.sum((y_true - y_true.mean()) ** 2))
    return {
        "mae_pp": float(np.mean(np.abs(error)) * 100),
        "rmse_pp": float(np.sqrt(np.mean(error**2)) * 100),
        "max_error_pp": float(np.max(np.abs(error)) * 100),
        "r2": float(1 - ss_res / ss_tot) if ss_tot > 0 else float("nan"),
    }


def build(kind: str):
    from sklearn.ensemble import GradientBoostingRegressor
    from sklearn.linear_model import RidgeCV
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    if kind == "linear":
        model = RidgeCV(alphas=np.logspace(-3, 3, 25))
    else:
        model = GradientBoostingRegressor(
            n_estimators=200, learning_rate=0.05, max_depth=3,
            subsample=0.9, random_state=0,
        )
    return Pipeline([("scale", StandardScaler()), ("model", model)])


def leave_one_cell_out(frame: pd.DataFrame, columns: list[str], kind: str) -> dict:
    from sklearn.model_selection import LeaveOneGroupOut

    X = frame[columns].to_numpy(float)
    y = frame["soh"].to_numpy(float)
    # Qualify the cell id with its dataset, so two cells that happen to share
    # a name in different corpora are not treated as one group.
    groups = (frame["dataset"] + "/" + frame["cell"]).to_numpy()

    predictions = np.zeros_like(y)
    per_cell: dict[str, dict] = {}
    for train_idx, test_idx in LeaveOneGroupOut().split(X, y, groups):
        pipe = build(kind)
        pipe.fit(X[train_idx], y[train_idx])
        predictions[test_idx] = pipe.predict(X[test_idx])
        held = str(groups[test_idx][0])
        per_cell[held] = metrics(y[test_idx], predictions[test_idx])
    overall = metrics(y, predictions)
    overall["per_cell"] = per_cell
    return overall


def leave_one_dataset_out(frame: pd.DataFrame, columns: list[str], kind: str) -> dict | None:
    """Train on every dataset but one, predict the one held out.

    This is the question the product actually faces. Leave-one-cell-out holds
    out a cell of the *same* chemistry, format and test rig; a producer's pack
    shares none of those. Holding out a whole dataset is the closest a public
    corpus gets to asking "what happens on a battery unlike the ones we
    trained on", and the gap between this number and the cell-wise one is the
    honest size of the extrapolation risk.
    """
    from sklearn.model_selection import LeaveOneGroupOut

    if frame["dataset"].nunique() < 2:
        return None

    X = frame[columns].to_numpy(float)
    y = frame["soh"].to_numpy(float)
    groups = frame["dataset"].to_numpy()

    predictions = np.zeros_like(y)
    per_dataset: dict[str, dict] = {}
    for train_idx, test_idx in LeaveOneGroupOut().split(X, y, groups):
        pipe = build(kind)
        pipe.fit(X[train_idx], y[train_idx])
        predictions[test_idx] = pipe.predict(X[test_idx])
        held = str(groups[test_idx][0])
        stats = metrics(y[test_idx], predictions[test_idx])
        stats["n"] = int(len(test_idx))
        stats["trained_on"] = sorted(set(groups[train_idx].tolist()))
        per_dataset[held] = stats
    overall = metrics(y, predictions)
    overall["per_dataset"] = per_dataset
    return overall


def random_split(frame: pd.DataFrame, columns: list[str], kind: str) -> dict:
    """The flattering number, computed only so it can be shown as flattering."""
    from sklearn.model_selection import KFold, cross_val_predict

    X = frame[columns].to_numpy(float)
    y = frame["soh"].to_numpy(float)
    predicted = cross_val_predict(
        build(kind), X, y, cv=KFold(5, shuffle=True, random_state=0)
    )
    return metrics(y, predicted)


def baseline(frame: pd.DataFrame) -> dict:
    """Predict the training mean. Any model must beat this to be worth having."""
    from sklearn.model_selection import LeaveOneGroupOut

    y = frame["soh"].to_numpy(float)
    groups = (frame["dataset"] + "/" + frame["cell"]).to_numpy()
    predictions = np.zeros_like(y)
    for train_idx, test_idx in LeaveOneGroupOut().split(y.reshape(-1, 1), y, groups):
        predictions[test_idx] = y[train_idx].mean()
    return metrics(y, predictions)


def export(pipe, columns: list[str], kind: str, metadata: dict) -> dict:
    scaler = pipe.named_steps["scale"]
    model = pipe.named_steps["model"]
    payload = {
        "kind": kind,
        "feature_names": list(columns),
        "mean": scaler.mean_.tolist(),
        "scale": scaler.scale_.tolist(),
        "metadata": metadata,
    }
    if kind == "linear":
        payload["coefficients"] = model.coef_.tolist()
        payload["intercept"] = float(model.intercept_)
    else:
        payload["learning_rate"] = float(model.learning_rate)
        payload["base_score"] = float(model.init_.constant_.ravel()[0])
        payload["trees"] = [
            {
                "feature": est.tree_.feature.tolist(),
                "threshold": [round(t, 8) for t in est.tree_.threshold.tolist()],
                "left": est.tree_.children_left.tolist(),
                "right": est.tree_.children_right.tolist(),
                "value": [round(v, 10) for v in est.tree_.value.ravel().tolist()],
            }
            for est in model.estimators_.ravel()
        ]
        payload["metadata"]["feature_importance"] = dict(
            zip(columns, model.feature_importances_.round(5).tolist())
        )
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", default=str(DEFAULT_CSV))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--card", default=str(DEFAULT_CARD))
    args = parser.parse_args(argv)

    frame = pd.read_csv(args.csv)
    columns = list(FEATURE_NAMES)
    print(f"{len(frame)} cycles from {frame['cell'].nunique()} cells, "
          f"{len(columns)} features\n")

    base = baseline(frame)
    print(f"  baseline (predict the mean)   MAE {base['mae_pp']:.2f} pp")

    results = {}
    for kind in ("linear", "gradient_boosting"):
        loco = leave_one_cell_out(frame, columns, kind)
        rand = random_split(frame, columns, kind)
        results[kind] = {"loco": loco, "random": rand}
        print(
            f"  {kind:<18} leave-one-cell-out MAE {loco['mae_pp']:.2f} pp  "
            f"RMSE {loco['rmse_pp']:.2f}  R2 {loco['r2']:.3f}"
            f"   | random-split MAE {rand['mae_pp']:.2f} pp (inflated)"
        )

    # With cycle index, to show what a feature you will not have in the field
    # would buy - and why it is left out.
    with_age = leave_one_cell_out(
        frame, columns + ["discharge_index"], "gradient_boosting"
    )
    print(f"  (+cycle index)     leave-one-cell-out MAE {with_age['mae_pp']:.2f} pp"
          "   <- not used: a returned pack has no known history")

    # Choose on the transfer test where there is one, not on leave-one-cell-out.
    #
    # Selecting on cell-wise error picks the model that fails worst in the
    # field: on this corpus the ridge model wins cell-wise (1.94 pp) and then
    # misses by 199 pp on a chemistry it never saw, because a linear fit
    # extrapolates without bound and the two corpora sit on a 3x different
    # capacity scale. Trees saturate at their leaf values and degrade
    # gracefully instead. Deployment is always the held-out-dataset case, so
    # that is what selection must optimise.
    lodo_by_kind = {
        kind: leave_one_dataset_out(frame, columns, kind) for kind in results
    }
    if any(v is not None for v in lodo_by_kind.values()):
        chosen = min(results, key=lambda k: lodo_by_kind[k]["mae_pp"])
        selection = "leave-one-dataset-out"
    else:
        chosen = min(results, key=lambda k: results[k]["loco"]["mae_pp"])
        selection = "leave-one-cell-out"

    for kind, value in sorted(lodo_by_kind.items()):
        if value:
            print(f"  {kind:<18} leave-one-DATASET-out MAE {value['mae_pp']:>7.2f} pp"
                  f"  R2 {value['r2']:>9.3f}")

    lodo = lodo_by_kind.get(chosen)
    if lodo:
        print("\n  leave-one-DATASET-out (the honest transfer test):")
        for name, stats in sorted(lodo["per_dataset"].items()):
            print(f"    held out {name:<10} MAE {stats['mae_pp']:>6.2f} pp  "
                  f"R2 {stats['r2']:>7.3f}   (n={stats['n']}, "
                  f"trained on {', '.join(stats['trained_on'])})")
        print(f"    overall                MAE {lodo['mae_pp']:.2f} pp")

    print(f"\n  chosen: {chosen}  (selected on {selection})")

    metadata = {
        "trained_on": _dt.date.today().isoformat(),
        "dataset": "NASA PCoE Li-ion Battery Aging (Saha & Goebel, 2007)",
        "rows": int(len(frame)),
        "cells": sorted(frame["cell"].unique().tolist()),
        "datasets": sorted(frame["dataset"].unique().tolist()),
        "validation": "leave-one-cell-out",
        "selected_on": selection,
        "training": {
            "chemistry": " + ".join(sorted(frame["chemistry"].unique().tolist())),
            "ambient_c": float(frame["ambient_c"].median()),
            "ambient_range_c": [
                float(frame["ambient_c"].min()), float(frame["ambient_c"].max())
            ],
            "soh_range_pct": [
                round(frame["soh"].min() * 100, 1),
                round(frame["soh"].max() * 100, 1),
            ],
        },
        "metrics": {
            "loco_mae_pp": results[chosen]["loco"]["mae_pp"],
            "loco_rmse_pp": results[chosen]["loco"]["rmse_pp"],
            "loco_r2": results[chosen]["loco"]["r2"],
            "loco_max_error_pp": results[chosen]["loco"]["max_error_pp"],
            "per_cell": results[chosen]["loco"]["per_cell"],
            "random_split_mae_pp": results[chosen]["random"]["mae_pp"],
            "baseline_mae_pp": base["mae_pp"],
            "with_cycle_index_mae_pp": with_age["mae_pp"],
            "lodo_mae_pp": lodo["mae_pp"] if lodo else None,
            "lodo_r2": lodo["r2"] if lodo else None,
            "lodo_per_dataset": lodo["per_dataset"] if lodo else None,
        },
    }

    pipe = build(chosen)
    pipe.fit(frame[columns].to_numpy(float), frame["soh"].to_numpy(float))
    payload = export(pipe, columns, chosen, metadata)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
    print(f"  model -> {out}  ({out.stat().st_size / 1024:.0f} KB)")

    _write_card(Path(args.card), chosen, metadata, results, base, with_age, lodo)
    print(f"  card  -> {args.card}")
    return 0


def _write_card(path: Path, chosen, metadata, results, base, with_age, lodo=None) -> None:
    m = metadata["metrics"]

    if lodo:
        per_dataset = "".join(
            f"| {name} | {vals['trained_on'][0] if len(vals['trained_on']) == 1 else ', '.join(vals['trained_on'])} "
            f"| {vals['n']} | {vals['mae_pp']:.2f} | {vals['r2']:.3f} |\n"
            for name, vals in sorted(lodo["per_dataset"].items())
        )
        ratio = lodo["mae_pp"] / max(m["loco_mae_pp"], 1e-9)
        lodo_section = f"""### The transfer test: holding out a whole dataset

Leave-one-cell-out holds out a cell of the *same* chemistry, format and test
rig. A producer's pack shares none of those. Holding out an entire corpus is
the closest a public dataset gets to asking what happens on a battery unlike
anything in training.

| Held out | Trained on | Cycles | MAE (pp) | R² |
|---|---|---|---|---|
{per_dataset}
Overall **{lodo['mae_pp']:.2f} pp**, against {m['loco_mae_pp']:.2f} pp cell-wise - **{ratio:.1f}× worse**.

That multiple is the honest size of the extrapolation risk, and it is the
number to quote when someone asks what happens on a pack you have never seen.
It is still optimistic for the Indian e-2W and e-3W case, because both
corpora are laboratory cells on a bench rather than packs in a rickshaw."""
    else:
        lodo_section = (
            "### The transfer test\n\nOnly one dataset is present, so "
            "leave-one-dataset-out could not be run. Until a second corpus of "
            "a different chemistry is added, nothing here measures what "
            "happens on a battery unlike the ones trained on."
        )

    per_cell = "".join(
        f"| {cell} | {vals['mae_pp']:.2f} | {vals['rmse_pp']:.2f} | "
        f"{vals['max_error_pp']:.2f} |\n"
        for cell, vals in sorted(m["per_cell"].items())
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"""# SoH model card

Predicts state of health from a single discharge log, without a capacity test
and without knowing the pack's history.

- **Trained** {metadata['trained_on']} on {metadata['dataset']}
- **Data** {metadata['rows']} discharge cycles from {len(metadata['cells'])} cells
  ({', '.join(metadata['cells'])}), SoH {metadata['training']['soh_range_pct'][0]}%
  to {metadata['training']['soh_range_pct'][1]}%
- **Model** {chosen}, 16 features, standardised
- **Validation** leave-one-cell-out

## How well it works

| | MAE (pp) | RMSE (pp) | R² |
|---|---|---|---|
| Predict the mean (baseline) | {base['mae_pp']:.2f} | {base['rmse_pp']:.2f} | {base['r2']:.3f} |
| **This model, held-out cell** | **{m['loco_mae_pp']:.2f}** | **{m['loco_rmse_pp']:.2f}** | **{m['loco_r2']:.3f}** |
| Same model, random split | {m['random_split_mae_pp']:.2f} | — | — |

Read the last two rows together. The random split is {m['loco_mae_pp'] / max(m['random_split_mae_pp'], 1e-9):.1f}× more
flattering, because shuffling puts cycle 94 of a cell in training and cycle 95
in test. Those rows are nearly identical, so a model scores well by
recognising the cell rather than by learning degradation. Any SoH result
quoted without saying how it was split should be assumed to be the flattering
number.

Worst case on a held-out cell: **{m['loco_max_error_pp']:.2f} pp**.

{lodo_section}

### Per held-out cell

| Cell | MAE (pp) | RMSE (pp) | Worst (pp) |
|---|---|---|---|
{per_cell}

## What is deliberately not a feature

Cycle count. Adding it takes held-out MAE to {m['with_cycle_index_mae_pp']:.2f} pp, which looks
better and is useless: a pack returned from an e-rickshaw fleet does not
arrive with its cycle history, and a model that leans on age cannot grade one.
Every feature used is computable from one ordinary discharge log.

## Where this model should not be trusted

1. **These are laboratory LCO 18650 cells at {metadata['training']['ambient_c']:.0f} C**, cycled on a
   bench with a constant load. The target segment is Indian e-2W and e-3W
   packs: different chemistry (mostly LFP and NMC), different format,
   different duty cycle, wide ambient swings. **The model is being asked to
   extrapolate, and the error on real packs will be larger than the table
   above.** How much larger is unknown, because no such dataset is public.
2. Four cells is a small number. Leave-one-cell-out over four cells gives a
   realistic shape but a wide confidence interval on the error itself.
3. Below about 55% SoH there is almost no training data, so estimates in that
   range rest on extrapolation.
4. The grade bands (A/B/C/D) are a **product decision, not a standard.** No
   regulation or test method sets them.

The honest summary: this is a working, properly validated demonstration that
field-measurable discharge features carry real SoH signal. It is not yet a
model anyone should sort real Indian packs with. Closing that gap needs packs
from the target segment, which is a data-collection problem rather than a
modelling one.
""",
        encoding="utf-8",
    )


if __name__ == "__main__":
    raise SystemExit(main())
