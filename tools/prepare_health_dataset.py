#!/usr/bin/env python3
"""Turn public battery ageing datasets into one tidy per-cycle CSV.

Two corpora, deliberately unalike, so the model can be asked the question that
matters: does it transfer to a battery it has not seen?

**NASA PCoE** (Saha & Goebel, 2007) - LCO 18650 cylindrical cells, 2.0 Ah
rated, bench-cycled at 24 C. NASA's own distribution URL now returns 403, so
the .mat files came from a public GitHub mirror; their MATLAB headers carry
the original 2008 creation dates and their checksums are recorded.

**Oxford Battery Degradation Dataset 1** (Birkl, 2017; Howey Research Group) -
Kokam SLPB533459H4 LCO/NMC pouch cells, 740 mAh rated, in a thermal chamber at
40 C, aged with an Artemis urban drive cycle. Open Database Licence.

Different chemistry, different format, nearly half the capacity, and a 16 C
hotter test. That is the point: holding one corpus out measures the
extrapolation risk that leave-one-cell-out cannot see.

Run:
    uv run --group ml python tools/prepare_health_dataset.py \
        --nasa <dir of .mat files> \
        --oxford <Oxford_Battery_Degradation_Dataset_1.mat> \
        --out data/health/cycles.csv
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ecoepr.health.features import FEATURE_NAMES, extract_features  # noqa: E402


@dataclass
class Row:
    dataset: str
    cell: str
    chemistry: str
    discharge_index: int
    ambient_c: float
    capacity_ah: float
    soh: float
    features: dict = field(default_factory=dict)


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


# --- NASA -----------------------------------------------------------------

NASA_RATED_AH = 2.0
NASA_CHEMISTRY = "LCO 18650 cylindrical"


def read_nasa(path: Path) -> list[Row]:
    from scipy.io import loadmat

    name = path.stem
    mat = loadmat(str(path), simplify_cells=True)
    if name not in mat:
        raise ValueError(f"{path.name} has no struct named {name}")

    rows: list[Row] = []
    index = 0
    for cycle in mat[name]["cycle"]:
        if cycle.get("type") != "discharge":
            continue
        index += 1
        data = cycle["data"]
        capacity = np.atleast_1d(data.get("Capacity", [np.nan])).astype(float)
        if capacity.size == 0 or not np.isfinite(capacity.flat[0]):
            continue
        features = extract_features(
            data["Voltage_measured"], data["Current_measured"],
            data["Temperature_measured"], data["Time"],
        )
        if features is None:
            continue
        ah = float(capacity.flat[0])
        rows.append(Row(
            dataset="nasa", cell=name, chemistry=NASA_CHEMISTRY,
            discharge_index=index,
            ambient_c=float(cycle.get("ambient_temperature", 24.0)),
            capacity_ah=ah, soh=ah / NASA_RATED_AH, features=features,
        ))
    return rows


# --- Oxford ---------------------------------------------------------------

OXFORD_RATED_AH = 0.740
OXFORD_CHEMISTRY = "LCO/NMC pouch"
OXFORD_AMBIENT_C = 40.0


def read_oxford(path: Path) -> list[Row]:
    """Each cell holds characterisation cycles every 100 drive cycles.

    The file records charge (q, mAh) rather than current, so current is
    recovered as dq/dt. That is the honest reconstruction: the 1C discharge is
    nominally 740 mA, but differentiating the recorded charge follows whatever
    the cell actually did rather than assuming the setpoint was held.
    """
    from scipy.io import loadmat

    mat = loadmat(str(path), simplify_cells=True)
    rows: list[Row] = []

    for cell in sorted(k for k in mat if not k.startswith("__")):
        points = mat[cell]
        if not isinstance(points, dict):
            continue
        for index, key in enumerate(sorted(points), start=1):
            block = points[key]
            if not isinstance(block, dict) or "C1dc" not in block:
                continue
            dc = block["C1dc"]
            try:
                t = np.asarray(dc["t"], dtype=float).ravel()
                v = np.asarray(dc["v"], dtype=float).ravel()
                q = np.asarray(dc["q"], dtype=float).ravel()
                temp = np.asarray(dc["T"], dtype=float).ravel()
            except (KeyError, TypeError, ValueError):
                continue
            if t.size < 20 or t.size != v.size:
                continue

            t = _oxford_seconds(t)
            # mAh per second -> amps.
            current = np.abs(np.gradient(q, t, edge_order=1)) * 3.6
            current = np.nan_to_num(current, nan=0.0, posinf=0.0, neginf=0.0)

            capacity_mah = float(np.nanmax(q) - np.nanmin(q))
            if not np.isfinite(capacity_mah) or capacity_mah <= 0:
                continue

            features = extract_features(v, current, temp, t)
            if features is None:
                continue

            ah = capacity_mah / 1000.0
            rows.append(Row(
                dataset="oxford", cell=cell, chemistry=OXFORD_CHEMISTRY,
                discharge_index=index, ambient_c=OXFORD_AMBIENT_C,
                capacity_ah=ah, soh=ah / OXFORD_RATED_AH, features=features,
            ))
    return rows


def _oxford_seconds(t: np.ndarray) -> np.ndarray:
    """Elapsed seconds from the Oxford time channel.

    The README calls this column seconds. It is not: the values are MATLAB
    datenums, days since year zero, so a cycle reads as 735954.8172 ->
    735954.8590. Taken at face value a one-hour discharge becomes 0.04
    "seconds", every rate is out by 86400, and the model trains on nonsense
    that still looks plausible in a table.

    Detected rather than assumed, so a future file that really is in seconds
    still works.
    """
    t = t - t[0]
    span = float(t[-1] - t[0]) if t.size else 0.0
    looks_like_days = 0 < span < 10  # a discharge is never under ten seconds
    return t * 86400.0 if looks_like_days else t


# --- Writing --------------------------------------------------------------

COLUMNS = [
    "dataset", "cell", "chemistry", "discharge_index", "ambient_c",
    "capacity_ah", "soh", *FEATURE_NAMES,
]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nasa", help="directory of NASA .mat files")
    parser.add_argument("--oxford", help="Oxford_Battery_Degradation_Dataset_1.mat")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    rows: list[Row] = []
    provenance: list[dict] = []

    if args.nasa:
        for path in sorted(Path(args.nasa).glob("*.mat")):
            found = read_nasa(path)
            rows.extend(found)
            provenance.append({"dataset": "nasa", "file": path.name,
                               "sha256": _sha(path), "cycles": len(found)})
            soh = [r.soh for r in found]
            print(f"  nasa   {path.stem}: {len(found):>4} cycles, "
                  f"SoH {max(soh) * 100:.1f}% -> {min(soh) * 100:.1f}%")

    if args.oxford:
        path = Path(args.oxford)
        found = read_oxford(path)
        rows.extend(found)
        provenance.append({"dataset": "oxford", "file": path.name,
                           "sha256": _sha(path), "cycles": len(found)})
        by_cell: dict[str, list[float]] = {}
        for row in found:
            by_cell.setdefault(row.cell, []).append(row.soh)
        for cell, soh in sorted(by_cell.items()):
            print(f"  oxford {cell}: {len(soh):>4} cycles, "
                  f"SoH {max(soh) * 100:.1f}% -> {min(soh) * 100:.1f}%")

    if not rows:
        raise SystemExit("nothing to write - pass --nasa and/or --oxford")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({
                "dataset": row.dataset, "cell": row.cell,
                "chemistry": row.chemistry,
                "discharge_index": row.discharge_index,
                "ambient_c": row.ambient_c, "capacity_ah": row.capacity_ah,
                "soh": row.soh, **row.features,
            })

    datasets = sorted({r.dataset for r in rows})
    print(f"\n  {len(rows)} rows from {len(datasets)} dataset(s) -> {out}")
    _write_source(out.with_name("SOURCE.md"), provenance, rows)
    return 0


def _write_source(path: Path, provenance: list[dict], rows: list[Row]) -> None:
    by_dataset: dict[str, list[Row]] = {}
    for row in rows:
        by_dataset.setdefault(row.dataset, []).append(row)

    summary = ""
    for name, group in sorted(by_dataset.items()):
        soh = [r.soh for r in group]
        summary += (
            f"| {name} | {group[0].chemistry} | {len({r.cell for r in group})} "
            f"| {len(group)} | {group[0].ambient_c:.0f} C | "
            f"{min(soh) * 100:.0f}–{max(soh) * 100:.0f}% |\n"
        )

    path.write_text(
        "# Where this training data came from\n\n"
        "| Dataset | Cells | Count | Cycles | Ambient | SoH range |\n|---|---|---|---|---|---|\n"
        + summary
        + "\n## NASA PCoE Li-ion Battery Aging\n\n"
        "B. Saha and K. Goebel (2007), NASA Ames Prognostics Center of\n"
        "Excellence. 18650 cells rated 2.0 Ah, cycled to failure at 24 C.\n"
        "NASA's own distribution URL returns 403, so the `.mat` files came\n"
        "from a public GitHub mirror; their MATLAB headers carry the original\n"
        "2008 creation dates.\n\n"
        "## Oxford Battery Degradation Dataset 1\n\n"
        "C. R. Birkl (2017), Howey Research Group, University of Oxford.\n"
        "DOI via Oxford Research Archive. 8 Kokam SLPB533459H4 pouch cells,\n"
        "740 mAh rated, thermal chamber at 40 C, aged on an Artemis urban\n"
        "drive cycle with characterisation every 100 cycles. Made available\n"
        "under the Open Database Licence (ODbL 1.0).\n\n"
        "Cite: Christoph R. Birkl, \"Diagnosis and Prognosis of Degradation in\n"
        "Lithium-Ion Batteries\", PhD thesis, Department of Engineering\n"
        "Science, University of Oxford, 2017.\n\n"
        "## Checksums\n\n| File | SHA-256 | Cycles kept |\n|---|---|---|\n"
        + "".join(f"| {p['file']} | `{p['sha256'][:32]}…` | {p['cycles']} |\n"
                 for p in provenance)
        + "\n**Neither corpus contains Indian e-2W or e-3W packs.** See the\n"
        "model card for what that means for the numbers.\n",
        encoding="utf-8",
    )
    print(f"  provenance -> {path}")


if __name__ == "__main__":
    raise SystemExit(main())
