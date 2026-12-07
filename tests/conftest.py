"""Test harness: generate a quarter, load it, run the engine, compare.

Every scenario goes through the real path - files on disk, content hashed,
SQLite loaded, frame built - rather than hand-built frames. A rule that works
on a frame the test constructed but not on one the loader produced is not
working.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import make_fixture  # noqa: E402

from ecoepr.db import connect  # noqa: E402
from ecoepr.engine.context import ReconciliationConfig  # noqa: E402
from ecoepr.engine.run import ReconciliationResult, reconcile  # noqa: E402
from ecoepr.ingest.fixture import load_directory  # noqa: E402
from ecoepr.ingest.loaders import build_context, build_frame  # noqa: E402

PERIOD = "2026Q2"
SEED = 7


@dataclass
class Scenario:
    directory: Path
    ground_truth: dict
    result: ReconciliationResult

    def codes(self) -> set[str]:
        return {exc.rule_code for exc in self.result.exceptions}

    def by_code(self, code: str):
        return [exc for exc in self.result.exceptions if exc.rule_code == code]

    def expected_mass(self) -> dict[str, Decimal]:
        return {
            name: Decimal(values["total_mass_kg"])
            for name, values in self.ground_truth["categories"].items()
        }

    def actual_mass(self) -> dict[str, Decimal]:
        return {
            c.bwmr_category.value: c.total_mass_kg for c in self.result.categories
        }

    def expected_confidence(self) -> dict[str, str]:
        return {
            name: values["confidence"]
            for name, values in self.ground_truth["categories"].items()
        }

    def actual_confidence(self) -> dict[str, str]:
        return {
            c.bwmr_category.value: c.confidence.value for c in self.result.categories
        }

    def expected_units(self) -> dict[str, Decimal]:
        return {
            name: Decimal(values["unit_count"])
            for name, values in self.ground_truth["categories"].items()
        }

    def actual_units(self) -> dict[str, Decimal]:
        return {c.bwmr_category.value: c.unit_count for c in self.result.categories}


def build_scenario(
    directory: Path,
    faults: list[str],
    seed: int = SEED,
    period: str = PERIOD,
    config: ReconciliationConfig | None = None,
) -> Scenario:
    fixture = make_fixture.generate(period, seed, list(faults))
    make_fixture.write(fixture, directory)

    conn = connect(":memory:")
    try:
        documents = load_directory(conn, directory)
        frame = build_frame(conn)
        ctx = build_context(conn, period, config=config)
        result = reconcile(frame, period, documents=documents, ctx=ctx)
    finally:
        conn.close()

    ground_truth = json.loads(
        (directory / "ground_truth.json").read_text(encoding="utf-8")
    )
    return Scenario(directory=directory, ground_truth=ground_truth, result=result)


@pytest.fixture
def scenario(tmp_path):
    """Factory: `scenario(["alias"])` gives a loaded, reconciled quarter."""

    def _build(faults=(), **kwargs):
        target = tmp_path / ("fx_" + ("_".join(faults) or "clean"))[:60]
        return build_scenario(target, list(faults), **kwargs)

    return _build


@pytest.fixture(scope="session")
def clean(tmp_path_factory):
    """A fault-free quarter, built once for the whole session."""
    return build_scenario(tmp_path_factory.mktemp("clean"), [])


@pytest.fixture(scope="session")
def all_faults(tmp_path_factory):
    """Every fault at once, built once for the whole session."""
    return build_scenario(
        tmp_path_factory.mktemp("all"), list(make_fixture.ALL_FAULTS)
    )


#: How many tests this run collected, and whether the run was the whole suite.
#: `tests/test_docs.py` uses these to hold the test count printed on the
#: published pages to reality. A number on a page arguing for rigour is worth
#: exactly as much as the thing that checks it, which until now was nothing.
COLLECTED = pytest.StashKey[int]()
WHOLE_SUITE = pytest.StashKey[bool]()


def pytest_collection_modifyitems(session, config, items) -> None:
    config.stash[COLLECTED] = len(items)
    # A partial run (one file, -k, -m) collects fewer, and must not be read as
    # the suite shrinking.
    selected_whole_dir = [Path(arg).resolve() for arg in config.args] == [
        (ROOT / "tests").resolve()
    ]
    config.stash[WHOLE_SUITE] = bool(
        selected_whole_dir
        and not config.option.keyword
        and not config.option.markexpr
        and not getattr(config.option, "lf", False)
        and not getattr(config.option, "failedfirst", False)
    )
