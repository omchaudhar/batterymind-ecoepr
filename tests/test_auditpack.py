"""The audit pack. MVP acceptance criterion 4.

> The audit pack is self-contained: method, inputs, hashes, derivation,
> exceptions and resolutions.
"""

from __future__ import annotations

import csv
import io
import json
import zipfile
from decimal import Decimal

import make_fixture
import pytest

from ecoepr import auditpack
from ecoepr.db import connect
from ecoepr.engine import persist
from ecoepr.engine.run import reconcile
from ecoepr.enums import ExceptionStatus
from ecoepr.ingest.fixture import load_directory
from ecoepr.ingest.loaders import build_context, build_frame

PERIOD = "2026Q2"


@pytest.fixture
def pack(tmp_path):
    fixture = make_fixture.generate(PERIOD, 5, list(make_fixture.ALL_FAULTS))
    make_fixture.write(fixture, tmp_path / "fx")
    conn = connect(":memory:")
    documents = load_directory(conn, tmp_path / "fx")
    result = reconcile(
        build_frame(conn), PERIOD, documents=documents,
        ctx=build_context(conn, PERIOD),
    )
    run_id = persist.save_run(conn, result)
    # One accepted exception, so resolutions are exercised too.
    first = persist.get_exceptions(conn, run_id)[0]
    persist.set_exception_status(
        conn, first.exception_id, ExceptionStatus.ACCEPTED,
        "Accepted: supplier confirmed the category in writing.",
    )
    return auditpack.build(conn, run_id), conn, run_id


def test_the_pack_states_the_method_and_the_digest(pack):
    built, _, _ = pack
    assert "Method version" in built.html
    assert "Input digest" in built.html
    assert "sum of resolved pieces" in built.html


def test_the_pack_lists_every_input_file_with_its_hash(pack):
    built, conn, _ = pack
    for row in conn.execute("SELECT filename, sha256 FROM source_document"):
        assert row["filename"] in built.html
        assert row["sha256"] in built.html


def test_the_pack_carries_the_full_derivation(pack):
    built, conn, run_id = pack
    total_lines = sum(
        len(c.derivation.get("lines", []))
        for c in persist.get_categories(conn, run_id)
    )
    reader = csv.DictReader(io.StringIO(built.files["derivation.csv"]))
    rows = list(reader)
    assert len(rows) == total_lines
    assert rows[0]["line_key"]
    assert rows[0]["pack_weight_kg"] or rows[0]["mass_kg"]


def test_the_derivation_csv_sums_to_the_figures_csv(pack):
    """The pack's own numbers must agree with each other, or an auditor sorting
    the CSV reaches a different total from the headline."""
    built, _, _ = pack
    by_category: dict[str, Decimal] = {}
    for row in csv.DictReader(io.StringIO(built.files["derivation.csv"])):
        by_category[row["bwmr_category"]] = by_category.get(
            row["bwmr_category"], Decimal(0)
        ) + Decimal(row["mass_kg"])

    for row in csv.DictReader(io.StringIO(built.files["figures.csv"])):
        assert by_category[row["bwmr_category"]] == Decimal(row["total_mass_kg"])


def test_the_pack_shows_exceptions_and_what_was_done_about_them(pack):
    built, _, _ = pack
    assert "Exceptions and resolutions" in built.html
    assert "supplier confirmed the category in writing" in built.html
    assert "ACCEPTED" in built.html


def test_an_accepted_exception_is_called_out_rather_than_buried(pack):
    """A challenge will ask about these first."""
    built, _, _ = pack
    assert "Accepted exceptions" in built.html or "not ready to file" in built.html.lower()


def test_the_pack_explains_how_confidence_was_set(pack):
    built, _, _ = pack
    assert "worst" in built.html
    assert "not an average" in built.html


def test_the_zip_holds_every_file(pack):
    built, _, _ = pack
    data = auditpack.zip_bytes(built)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert set(archive.namelist()) == set(built.files)
        for name in archive.namelist():
            assert archive.read(name), name


def test_the_run_json_is_machine_readable(pack):
    built, _, run_id = pack
    payload = json.loads(built.files["run.json"])
    assert payload["run_id"] == run_id
    assert payload["period"] == PERIOD
    assert len(payload["input_digest"]) == 64
    assert payload["config"]["qty_variance_threshold"] == "0.02"


def test_the_rules_csv_lets_a_reader_look_up_any_code(pack):
    """The PRD requires the rule code to be lookup-able; in a pack that has
    left the building, that means the pack has to carry the lookup."""
    built, _, _ = pack
    from ecoepr.engine.registry import RULES

    codes = {
        row["rule_code"] for row in csv.DictReader(io.StringIO(built.files["rules.csv"]))
    }
    assert codes == set(RULES)


def test_the_pack_needs_no_network_and_no_headless_browser(pack):
    built, _, _ = pack
    assert "<style>" in built.html
    assert "@media print" in built.html
    assert "http://" not in built.html
    assert "<script" not in built.html


def test_writing_the_zip_to_disk(pack, tmp_path):
    built, _, _ = pack
    path = auditpack.write_zip(built, tmp_path / "out")
    assert path.is_file()
    assert path.name.endswith(".zip")
    with zipfile.ZipFile(path) as archive:
        assert "audit_pack.html" in archive.namelist()


def test_building_a_pack_for_a_run_that_does_not_exist_is_an_error():
    conn = connect(":memory:")
    with pytest.raises(ValueError):
        auditpack.build(conn, 999)
