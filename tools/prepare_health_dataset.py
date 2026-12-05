#!/usr/bin/env python3
"""Turn NASA PCoE .mat files into one tidy per-cycle CSV.

Source: the NASA Ames Prognostics Center of Excellence Li-ion Battery Aging
dataset (Saha & Goebel, 2007). 18650 cells, rated 2.0 Ah, cycled to failure at
24 C. NASA's own S3 link now returns 403, so the files were taken from a
GitHub mirror and their checksums are recorded in the output, along with the
MATLAB creation date of 2008 that identifies them as the original files.

Run:
    uv run --group ml python tools/prepare_health_dataset.py \
        --raw <dir of .mat files> --out data/health/nasa_cycles.csv
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ecoepr.health.features import FEATURE_NAMES, extract_features  # noqa: E402

#: Datasheet capacity of the cells in this dataset. SoH is measured against
#: the rating, not against each cell's own first cycle - a cell that leaves
#: the factory at 93% should read 93%, not 100%.
RATED_AH = 2.0


def cells_from(path: Path):
    from scipy.io import loadmat

    name = path.stem
    mat = loadmat(str(path), simplify_cells=True)
    if name not in mat:
        raise ValueError(f"{path.name} has no struct named {name}")
    return mat[name]["cycle"]


def rows_for(path: Path) -> list[dict]:
    name = path.stem
    rows: list[dict] = []
    discharge_index = 0

    for cycle in cells_from(path):
        if cycle.get("type") != "discharge":
            continue
        discharge_index += 1
        data = cycle["data"]
        capacity = np.atleast_1d(data.get("Capacity", [np.nan])).astype(float)
        if capacity.size == 0 or not np.isfinite(capacity.flat[0]):
            continue

        features = extract_features(
            data["Voltage_measured"],
            data["Current_measured"],
            data["Temperature_measured"],
            data["Time"],
        )
        if features is None:
            continue

        rows.append(
            {
                "cell": name,
                "discharge_index": discharge_index,
                "ambient_c": float(cycle.get("ambient_temperature", float("nan"))),
                "capacity_ah": float(capacity.flat[0]),
                "soh": float(capacity.flat[0]) / RATED_AH,
                **features,
            }
        )
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", required=True, help="directory holding the .mat files")
    parser.add_argument("--out", required=True, help="CSV to write")
    args = parser.parse_args(argv)

    raw = Path(args.raw)
    files = sorted(raw.glob("*.mat"))
    if not files:
        raise SystemExit(f"no .mat files in {raw}")

    all_rows: list[dict] = []
    provenance: list[dict] = []
    for path in files:
        rows = rows_for(path)
        all_rows.extend(rows)
        provenance.append(
            {
                "file": path.name,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "cycles_kept": len(rows),
            }
        )
        soh = [r["soh"] for r in rows]
        print(
            f"  {path.stem}: {len(rows):>4} usable discharge cycles, "
            f"SoH {max(soh) * 100:.1f}% -> {min(soh) * 100:.1f}%"
        )

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    columns = [
        "cell", "discharge_index", "ambient_c", "capacity_ah", "soh", *FEATURE_NAMES
    ]
    with open(out, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        for row in all_rows:
            writer.writerow({k: row[k] for k in columns})

    manifest = out.with_name("SOURCE.md")
    manifest.write_text(
        "# Source of `"
        + out.name
        + "`\n\n"
        "NASA Ames Prognostics Center of Excellence, Li-ion Battery Aging\n"
        "dataset (B. Saha and K. Goebel, 2007). 18650 cells rated 2.0 Ah,\n"
        "charged and discharged to failure at 24 C ambient.\n\n"
        "NASA's own distribution URL returns 403, so the `.mat` files were\n"
        "taken from a public GitHub mirror. Their MATLAB headers carry the\n"
        "original 2008 creation dates, and their checksums are below so the\n"
        "exact bytes used can be re-identified.\n\n"
        "| File | SHA-256 | Usable discharge cycles |\n|---|---|---|\n"
        + "".join(
            f"| {p['file']} | `{p['sha256'][:32]}…` | {p['cycles_kept']} |\n"
            for p in provenance
        )
        + f"\nRows written: {len(all_rows)}\n"
        "\n**These are laboratory 18650 cells, not Indian e-2W or e-3W packs.**\n"
        "See the model card for what that means for the numbers.\n",
        encoding="utf-8",
    )

    print(f"\n  {len(all_rows)} rows -> {out}")
    print(f"  provenance -> {manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
