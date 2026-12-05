"""Reading a discharge log the way a BMS or a bench tester writes one.

Same principle as the EPR importer: accept the column names people actually
use, say what was recognised, and refuse rather than guess when a required
channel is missing.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

import numpy as np

CHANNELS: dict[str, tuple[str, ...]] = {
    "time_s": (
        "time_s", "time", "t", "seconds", "elapsed", "elapsed_s", "timestamp",
        "test_time", "step_time",
    ),
    "voltage_v": (
        "voltage_v", "voltage", "v", "voltage_measured", "cell_voltage",
        "pack_voltage", "volt", "vbat",
    ),
    "current_a": (
        "current_a", "current", "i", "current_measured", "amps", "amp",
        "pack_current", "ibat",
    ),
    "temperature_c": (
        "temperature_c", "temperature", "temp", "temperature_measured",
        "cell_temp", "pack_temp", "t_cell", "degc",
    ),
}

REQUIRED = ("time_s", "voltage_v", "current_a")


class LogUnreadable(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class DischargeLog:
    time_s: np.ndarray
    voltage_v: np.ndarray
    current_a: np.ndarray
    temperature_c: np.ndarray
    columns: dict[str, str]
    rows: int
    temperature_assumed: bool = False

    @property
    def duration_s(self) -> float:
        return float(self.time_s[-1] - self.time_s[0]) if self.time_s.size else 0.0

    @property
    def voltage_span(self) -> tuple[float, float]:
        return float(np.nanmax(self.voltage_v)), float(np.nanmin(self.voltage_v))


def _normalise(header: object) -> str:
    text = str(header or "").strip().lower()
    for char in " .-/()[]":
        text = text.replace(char, "_")
    while "__" in text:
        text = text.replace("__", "_")
    return text.strip("_")


def read_log(path: str | Path) -> DischargeLog:
    path = Path(path)
    with open(path, newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        raw_headers = [h for h in (reader.fieldnames or []) if h]
        rows = list(reader)

    if not rows:
        raise LogUnreadable("the file has no rows")

    lookup = {_normalise(h): h for h in raw_headers}
    chosen: dict[str, str] = {}
    for channel, names in CHANNELS.items():
        for name in names:
            if name in lookup:
                chosen[channel] = lookup[name]
                break

    missing = [c for c in REQUIRED if c not in chosen]
    if missing:
        raise LogUnreadable(
            "no column found for " + ", ".join(missing)
            + ". Columns in this file: " + ", ".join(raw_headers[:12])
        )

    def column(channel: str) -> np.ndarray:
        header = chosen[channel]
        values = []
        for row in rows:
            text = (row.get(header) or "").strip().replace(",", "")
            try:
                values.append(float(text))
            except ValueError:
                values.append(np.nan)
        return np.asarray(values, dtype=float)

    temperature_assumed = "temperature_c" not in chosen
    temperature = (
        np.full(len(rows), 25.0) if temperature_assumed else column("temperature_c")
    )

    return DischargeLog(
        time_s=column("time_s"),
        voltage_v=column("voltage_v"),
        current_a=column("current_a"),
        temperature_c=temperature,
        columns={k: v for k, v in chosen.items()},
        rows=len(rows),
        temperature_assumed=temperature_assumed,
    )
