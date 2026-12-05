"""Inference, in pure numpy, from an exported model file.

The application never imports scikit-learn. Training happens offline and
exports a JSON file holding the standardisation, the fitted parameters, the
feature names and - importantly - the honest metrics and the conditions the
model was fitted under. The app loads that and does the arithmetic itself.

Three reasons, in order of how much they matter:

1. **The model has to be inspectable.** A consultant interviewee said he would
   walk away from a black box. A JSON file a person can open and read, with
   per-feature coefficients and the error on held-out cells printed beside the
   prediction, is the same promise the EPR engine makes about its figures.
2. A pilot machine does not need a 100 MB scientific stack to multiply sixteen
   numbers by sixteen coefficients.
3. The model file is versioned and hashed like any other input, so a grade
   given last quarter can be reproduced.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .features import FEATURE_NAMES, extract_features, features_to_vector

DEFAULT_MODEL_PATH = Path(__file__).parent / "soh_model.json"

#: Second-life grade bands. **A product decision, not a validated standard.**
#: No regulation or test method sets these; they are a starting point to be
#: agreed with the first buyer of graded packs, which is why they live here as
#: data rather than inside a function.
GRADE_BANDS: tuple[tuple[str, float, str], ...] = (
    ("A", 0.80, "Second-life ready: stationary storage without derating"),
    ("B", 0.70, "Second-life with derating: lower C-rate applications"),
    ("C", 0.60, "Limited reuse: backup or low-duty applications only"),
    ("D", 0.00, "Recycle: below useful second-life capacity"),
)


class ModelUnavailable(RuntimeError):
    """Raised when no trained model file is present."""


@dataclass(frozen=True, slots=True)
class HealthModel:
    kind: str
    feature_names: tuple[str, ...]
    mean: np.ndarray
    scale: np.ndarray
    coefficients: np.ndarray | None = None
    intercept: float = 0.0
    trees: list = field(default_factory=list)
    learning_rate: float = 0.1
    base_score: float = 0.0
    metadata: dict = field(default_factory=dict)

    @property
    def metrics(self) -> dict:
        return self.metadata.get("metrics", {})

    @property
    def mae(self) -> float | None:
        """The error band to show a user, in SoH percentage points.

        The transfer figure where there is one, not the cell-wise figure.
        Someone grading a returned Indian pack is in the held-out-dataset
        case, not the held-out-cell case: their battery is a chemistry and
        format the model never saw. Quoting the cell-wise error to them -
        2 points instead of 6 - would be telling them the model is three
        times more certain than it has any right to be.
        """
        value = self.metrics.get("lodo_mae_pp") or self.metrics.get("loco_mae_pp")
        return float(value) if value is not None else None

    @property
    def mae_same_chemistry(self) -> float | None:
        """Error on an unseen cell of a chemistry the model was trained on."""
        value = self.metrics.get("loco_mae_pp")
        return float(value) if value is not None else None

    @property
    def mae_new_chemistry(self) -> float | None:
        """Error on an entire corpus held out: a battery unlike any in training."""
        value = self.metrics.get("lodo_mae_pp")
        return float(value) if value is not None else None

    def predict(self, features: dict[str, float]) -> float:
        vector = features_to_vector(features)
        scaled = (vector - self.mean) / self.scale

        if self.kind == "linear":
            assert self.coefficients is not None
            value = float(np.dot(self.coefficients, scaled) + self.intercept)
        elif self.kind == "gradient_boosting":
            value = self.base_score
            for tree in self.trees:
                value += self.learning_rate * _tree_predict(tree, scaled)
        else:  # pragma: no cover - guarded at load
            raise ValueError(f"unknown model kind {self.kind!r}")

        # SoH outside a sane range is a sign the input is unlike anything the
        # model saw. Clamp, and let `estimate` flag it as out of range.
        return value

    def importance(self) -> list[tuple[str, float]]:
        """Per-feature weight, for the 'show your working' panel."""
        if self.kind != "linear" or self.coefficients is None:
            ranked = self.metadata.get("feature_importance") or {}
            return sorted(ranked.items(), key=lambda kv: -abs(kv[1]))
        pairs = zip(self.feature_names, self.coefficients.tolist())
        return sorted(pairs, key=lambda kv: -abs(kv[1]))


def _tree_predict(tree: dict, x: np.ndarray) -> float:
    """Walk one decision tree.

    A leaf is identified by its *children*, not by its feature index.
    scikit-learn writes TREE_UNDEFINED (-2) into `feature` at a leaf and
    TREE_LEAF (-1) into both child arrays; testing `feature != -1` therefore
    never stops, and the walk spins forever on the first leaf it reaches.
    """
    node = 0
    threshold = tree["threshold"]
    feature = tree["feature"]
    left = tree["left"]
    right = tree["right"]
    value = tree["value"]
    while left[node] != -1:  # -1 is TREE_LEAF
        node = left[node] if x[feature[node]] <= threshold[node] else right[node]
    return float(value[node])


def load_model(path: str | Path | None = None) -> HealthModel:
    path = Path(path) if path else DEFAULT_MODEL_PATH
    if not path.is_file():
        raise ModelUnavailable(
            f"no trained model at {path}. Run:\n"
            "  uv run --group ml python tools/train_health_model.py"
        )
    payload = json.loads(path.read_text(encoding="utf-8"))
    names = tuple(payload["feature_names"])
    if names != FEATURE_NAMES:
        raise ValueError(
            "the model was trained on different features than this code "
            f"extracts:\n  model: {names}\n  code:  {FEATURE_NAMES}"
        )
    return HealthModel(
        kind=payload["kind"],
        feature_names=names,
        mean=np.array(payload["mean"], dtype=float),
        scale=np.array(payload["scale"], dtype=float),
        coefficients=(
            np.array(payload["coefficients"], dtype=float)
            if payload.get("coefficients") is not None
            else None
        ),
        intercept=float(payload.get("intercept", 0.0)),
        trees=payload.get("trees", []),
        learning_rate=float(payload.get("learning_rate", 0.1)),
        base_score=float(payload.get("base_score", 0.0)),
        metadata=payload.get("metadata", {}),
    )


def grade(soh: float) -> tuple[str, str]:
    """Second-life grade band for an SoH fraction."""
    for letter, floor, meaning in GRADE_BANDS:
        if soh >= floor:
            return letter, meaning
    return GRADE_BANDS[-1][0], GRADE_BANDS[-1][2]


@dataclass(frozen=True, slots=True)
class Estimate:
    soh: float
    grade: str
    grade_meaning: str
    mae_pp: float | None
    features: dict[str, float]
    in_range: bool
    notes: list[str] = field(default_factory=list)

    @property
    def soh_pct(self) -> float:
        return self.soh * 100.0

    @property
    def interval_pp(self) -> tuple[float, float] | None:
        """SoH plus or minus the held-out error, in percentage points.

        Shown instead of a bare number. A single figure invites a buyer to
        treat 78.4% as meaningfully different from 79.1% when the model's own
        error on cells it never saw is larger than that gap.
        """
        if self.mae_pp is None:
            return None
        return (self.soh_pct - self.mae_pp, self.soh_pct + self.mae_pp)


def estimate(
    voltage, current, temperature, time_s, model: HealthModel | None = None
) -> Estimate | None:
    """SoH for one discharge log, with its uncertainty and grade."""
    model = model or load_model()
    features = extract_features(voltage, current, temperature, time_s)
    if features is None:
        return None

    raw = model.predict(features)
    notes: list[str] = []
    in_range = 0.0 <= raw <= 1.2
    if not in_range:
        notes.append(
            "The estimate fell outside a plausible range, which usually means "
            "this discharge is unlike anything the model was trained on."
        )
    soh = float(min(max(raw, 0.0), 1.2))

    training = model.metadata.get("training", {})
    if training.get("chemistry"):
        notes.append(
            f"Trained on {training['chemistry']} cells at "
            f"{training.get('ambient_c', '?')} C. A pack of a different "
            "chemistry, format or duty cycle is extrapolation."
        )

    letter, meaning = grade(soh)
    return Estimate(
        soh=soh,
        grade=letter,
        grade_meaning=meaning,
        mae_pp=model.mae,
        features=features,
        in_range=in_range,
        notes=notes,
    )
