#!/usr/bin/env python3
"""Export a few discharge logs in the shape a BMS would hand you.

These are real cycles from the NASA cells, written out as the four columns a
pack's own log actually carries - time, voltage, current, temperature - with
the capacity column removed. That removal is the point: the samples let the
health screen be demonstrated without handing it the answer.
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

RATED_AH = 2.0
#: (cell, discharge index, filename) - picked to span healthy to end of life.
PICKS = (
    ("B0005", 1, "pack_healthy.csv"),
    ("B0007", 80, "pack_midlife.csv"),
    ("B0006", 160, "pack_aged.csv"),
)


def main(argv: list[str] | None = None) -> int:
    from scipy.io import loadmat

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    index: list[dict] = []

    for cell, wanted, filename in PICKS:
        mat = loadmat(str(Path(args.raw) / f"{cell}.mat"), simplify_cells=True)
        discharges = [c for c in mat[cell]["cycle"] if c["type"] == "discharge"]
        cycle = discharges[min(wanted, len(discharges)) - 1]
        data = cycle["data"]
        true_soh = float(np.atleast_1d(data["Capacity"]).flat[0]) / RATED_AH

        rows = zip(
            np.asarray(data["Time"]).ravel(),
            np.asarray(data["Voltage_measured"]).ravel(),
            np.asarray(data["Current_measured"]).ravel(),
            np.asarray(data["Temperature_measured"]).ravel(),
        )
        with open(out / filename, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(["time_s", "voltage_v", "current_a", "temperature_c"])
            for t, v, i, temp in rows:
                writer.writerow([f"{t:.3f}", f"{v:.6f}", f"{i:.6f}", f"{temp:.4f}"])

        index.append({"file": filename, "cell": cell, "true_soh_pct": round(true_soh * 100, 2)})
        print(f"  {filename:<20} {cell} cycle {wanted:>3}  true SoH {true_soh * 100:.1f}%")

    (out / "TRUE_VALUES.md").write_text(
        "# What these samples really are\n\n"
        "Real discharge cycles from the NASA PCoE cells, with the capacity\n"
        "column stripped so the health screen has to work it out. The true\n"
        "values are recorded here so a demo can be checked rather than\n"
        "admired.\n\n| File | Cell | True SoH |\n|---|---|---|\n"
        + "".join(
            f"| `{r['file']}` | {r['cell']} | {r['true_soh_pct']}% |\n" for r in index
        ),
        encoding="utf-8",
    )
    print(f"\n  -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
