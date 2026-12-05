"""Features from one discharge curve.

Every feature here must be computable from a log a BMS already keeps:
timestamped voltage, current and temperature. Nothing requires a laboratory,
a full discharge to cutoff, or knowledge of how old the pack is.

The voltage-window features do most of the work. As a cell ages it spends less
time crossing a given voltage band at a given current, because there is less
charge left to move - so the seconds and the amp-hours between 4.0 V and 3.6 V
fall as capacity falls. They are also the only features comparable *across*
cells in this dataset, since the four NASA cells use different discharge
cutoff voltages (2.7, 2.5, 2.2 and 2.5 V). A "time to cutoff" feature would
silently encode which cell a row came from, and leave-one-cell-out validation
would then be measuring the wrong thing.
"""

from __future__ import annotations

import numpy as np

#: Voltage bands crossed during discharge, in volts, high to low.
WINDOWS: tuple[tuple[float, float], ...] = (
    (4.00, 3.80),
    (3.90, 3.70),
    (3.80, 3.60),
    (4.00, 3.60),
)

FEATURE_NAMES: tuple[str, ...] = (
    "v_start",
    "ir_drop_v",
    "mean_current_a",
    "temp_start_c",
    "temp_max_c",
    "temp_rise_c",
    "t_4p00_3p80_s",
    "ah_4p00_3p80",
    "t_3p90_3p70_s",
    "ah_3p90_3p70",
    "t_3p80_3p60_s",
    "ah_3p80_3p60",
    "t_4p00_3p60_s",
    "ah_4p00_3p60",
    "wh_4p00_3p60",
    "dvdt_4p00_3p60",
)


def _window_slice(voltage: np.ndarray, high: float, low: float) -> slice | None:
    """Indices between first crossing of `high` and first later crossing of `low`."""
    below_high = np.flatnonzero(voltage <= high)
    if below_high.size == 0:
        return None
    start = int(below_high[0])
    below_low = np.flatnonzero(voltage[start:] <= low)
    if below_low.size == 0:
        return None
    end = start + int(below_low[0])
    if end <= start:
        return None
    return slice(start, end + 1)


def extract_features(
    voltage: np.ndarray,
    current: np.ndarray,
    temperature: np.ndarray,
    time_s: np.ndarray,
) -> dict[str, float] | None:
    """Features for one discharge, or None if the curve is unusable.

    Returning None rather than zeros matters: a truncated or noisy cycle that
    never crosses the voltage bands carries no information about capacity, and
    filling it with zeros would teach the model that zero means "healthy".
    """
    voltage = np.asarray(voltage, dtype=float).ravel()
    current = np.abs(np.asarray(current, dtype=float).ravel())
    temperature = np.asarray(temperature, dtype=float).ravel()
    time_s = np.asarray(time_s, dtype=float).ravel()

    n = min(voltage.size, current.size, temperature.size, time_s.size)
    if n < 20:
        return None
    voltage, current, temperature, time_s = (
        voltage[:n], current[:n], temperature[:n], time_s[:n]
    )
    if not np.all(np.isfinite(voltage)) or not np.all(np.isfinite(time_s)):
        return None

    out: dict[str, float] = {}
    out["v_start"] = float(voltage[0])

    # Ohmic drop: the step down when the load is first applied. A rising
    # internal resistance is one of the two things ageing does to a cell.
    loaded = np.flatnonzero(current > 0.5 * np.nanmax(current))
    if loaded.size:
        first = int(loaded[0])
        out["ir_drop_v"] = float(voltage[0] - voltage[first])
    else:
        out["ir_drop_v"] = 0.0

    out["mean_current_a"] = float(np.nanmean(current[current > 0.1])) if np.any(current > 0.1) else 0.0
    out["temp_start_c"] = float(temperature[0])
    out["temp_max_c"] = float(np.nanmax(temperature))
    out["temp_rise_c"] = out["temp_max_c"] - out["temp_start_c"]

    wide = None
    for high, low in WINDOWS:
        key = f"{high:.2f}_{low:.2f}".replace(".", "p")
        window = _window_slice(voltage, high, low)
        if window is None:
            return None  # the curve never crossed this band; unusable
        seconds = float(time_s[window][-1] - time_s[window][0])
        amp_hours = float(np.trapezoid(current[window], time_s[window]) / 3600.0)
        out[f"t_{key}_s"] = seconds
        out[f"ah_{key}"] = amp_hours
        if (high, low) == (4.00, 3.60):
            wide = window
            out[f"wh_{key}"] = float(
                np.trapezoid(current[window] * voltage[window], time_s[window]) / 3600.0
            )
            out[f"dvdt_{key}"] = (
                (float(voltage[window][-1] - voltage[window][0]) / seconds)
                if seconds > 0
                else 0.0
            )

    if wide is None:
        return None
    if any(not np.isfinite(v) for v in out.values()):
        return None
    return {name: out[name] for name in FEATURE_NAMES}


def features_to_vector(features: dict[str, float]) -> np.ndarray:
    return np.array([features[name] for name in FEATURE_NAMES], dtype=float)
