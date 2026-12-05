"""Reading files, hashing them, and the alias loop that closes R1."""

from __future__ import annotations

import csv
from decimal import Decimal

import make_fixture
import pytest

from ecoepr.db import connect
from ecoepr.engine.run import reconcile
from ecoepr.enums import SourceKind, SourceSystem
from ecoepr.ingest.fixture import FixtureError, load_directory
from ecoepr.ingest.loaders import (
    build_context,
    build_frame,
    confirm_alias,
    load_lines,
)
from ecoepr.ingest.readers import file_sha256, read_tabular

PERIOD = "2026Q2"


def _sales_csv(path, rows, headers=("invoice_no", "invoice_date", "sku_code", "quantity", "unit")):
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(headers))
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path


# --- Hashing -------------------------------------------------------------


def test_the_hash_is_of_the_whole_file_and_changes_with_content(tmp_path):
    """`SourceDocument.sha256` is what the audit pack cites, so a producer can
    prove which exact bytes produced a filed figure."""
    first = _sales_csv(tmp_path / "a.csv", [{"invoice_no": "1", "quantity": "10"}])
    same = _sales_csv(tmp_path / "b.csv", [{"invoice_no": "1", "quantity": "10"}])
    different = _sales_csv(tmp_path / "c.csv", [{"invoice_no": "1", "quantity": "11"}])

    assert file_sha256(first) == file_sha256(same)
    assert file_sha256(first) != file_sha256(different)
    assert len(file_sha256(first)) == 64


def test_reimporting_identical_bytes_does_not_double_count(tmp_path):
    path = _sales_csv(
        tmp_path / "sales.csv",
        [{"invoice_no": "1", "invoice_date": "2026-08-15", "sku_code": "SKU-A",
          "quantity": "10", "unit": "PCS"}],
    )
    conn = connect(":memory:")
    first = load_lines(conn, path, SourceKind.SALES_EXPORT, SourceSystem.SALES)
    second = load_lines(conn, path, SourceKind.SALES_EXPORT, SourceSystem.SALES)
    assert first.doc_id == second.doc_id
    documents = conn.execute("SELECT COUNT(*) AS n FROM source_document").fetchone()
    assert documents["n"] == 1


# --- Reading -------------------------------------------------------------


def test_an_excel_byte_order_mark_does_not_eat_the_first_header(tmp_path):
    path = tmp_path / "bom.csv"
    path.write_text(
        "﻿invoice_no,quantity\nINV-1,10\n", encoding="utf-8"
    )
    read = read_tabular(path)
    assert read.rows[0]["invoice_no"] == "INV-1"


def test_headers_are_normalised_but_values_are_not(tmp_path):
    path = tmp_path / "head.csv"
    path.write_text("  Invoice No ,  QTY \n INV-1 , 10 \n", encoding="utf-8")
    read = read_tabular(path)
    assert read.rows[0]["invoice_no"] == "INV-1"
    assert read.rows[0]["qty"] == "10"


def test_row_numbers_are_the_ones_the_user_sees_in_excel(tmp_path):
    path = _sales_csv(
        tmp_path / "s.csv",
        [{"invoice_no": str(i), "quantity": "1"} for i in range(3)],
    )
    read = read_tabular(path)
    assert [row["_row_number"] for row in read.rows] == [2, 3, 4]


def test_xlsx_is_read_and_trailing_blank_rows_ignored(tmp_path):
    from openpyxl import Workbook

    path = tmp_path / "build_sheet.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["build_date", "sku_code", "quantity_built", "unit"])
    sheet.append(["2026-08-15", "SKU-A", 10, "PCS"])
    sheet.append([None, None, None, None])
    workbook.save(path)

    read = read_tabular(path)
    assert read.row_count == 1
    assert read.rows[0]["sku_code"] == "SKU-A"


def test_an_unsupported_file_type_is_refused(tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("hello", encoding="utf-8")
    with pytest.raises(ValueError, match="unsupported file type"):
        read_tabular(path)


def test_a_directory_with_nothing_recognisable_is_refused(tmp_path):
    (tmp_path / "random.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    conn = connect(":memory:")
    with pytest.raises(FixtureError):
        load_directory(conn, tmp_path)


# --- Raw preservation ----------------------------------------------------


def test_an_unparseable_date_survives_into_the_frame(tmp_path):
    """The typed column cannot hold `31-06-2026`, so the raw block must - or
    R7_UNREADABLE_DATE has nothing to report and the line vanishes."""
    path = _sales_csv(
        tmp_path / "sales.csv",
        [{"invoice_no": "INV-1", "invoice_date": "31-06-2026", "sku_code": "SKU-A",
          "quantity": "10", "unit": "PCS"}],
    )
    conn = connect(":memory:")
    load_lines(conn, path, SourceKind.SALES_EXPORT, SourceSystem.SALES)

    stored = conn.execute("SELECT invoice_date, raw FROM sales_line").fetchone()
    assert stored["invoice_date"] is None  # typed column declined it
    frame = build_frame(conn)
    assert frame.iloc[0]["date_raw"] == "31-06-2026"  # raw block kept it


def test_an_unparseable_quantity_survives_into_the_frame(tmp_path):
    path = _sales_csv(
        tmp_path / "sales.csv",
        [{"invoice_no": "INV-1", "invoice_date": "2026-08-15", "sku_code": "SKU-A",
          "quantity": "twelve", "unit": "PCS"}],
    )
    conn = connect(":memory:")
    load_lines(conn, path, SourceKind.SALES_EXPORT, SourceSystem.SALES)
    frame = build_frame(conn)
    assert frame.iloc[0]["quantity_raw"] == "twelve"


def test_decimals_round_trip_through_sqlite_without_becoming_floats(tmp_path):
    from ecoepr.ingest.loaders import load_master

    path = tmp_path / "battery_master.csv"
    path.write_text(
        "sku_code,chemistry,bwmr_category,pack_weight_kg,weight_source\n"
        "SKU-A,LFP,EV,11.205,WEIGHED\n",
        encoding="utf-8",
    )
    conn = connect(":memory:")
    load_master(conn, path)
    ctx = build_context(conn, PERIOD)
    weight = ctx.masters[1].pack_weight_kg
    assert isinstance(weight, Decimal)
    assert weight == Decimal("11.205")


# --- The alias loop ------------------------------------------------------


def test_confirming_an_alias_resolves_it_on_the_next_run(tmp_path):
    """R1's whole promise: confirm once, and the spelling resolves by itself
    next quarter. This is the loop that turns a blocker into a non-event.
    """
    directory = tmp_path / "fx"
    fixture = make_fixture.generate(PERIOD, 11, ["alias"])
    make_fixture.write(fixture, directory)

    conn = connect(":memory:")
    documents = load_directory(conn, directory)

    def run():
        return reconcile(
            build_frame(conn),
            PERIOD,
            documents=documents,
            ctx=build_context(conn, PERIOD),
        )

    before = run()
    unresolved = [e for e in before.exceptions if e.rule_code == "R1_UNRESOLVED_SKU"]
    assert unresolved, "the alias fault should leave an unresolved code"

    exception = unresolved[0]
    spelling = exception.affected_refs["sku_text"]
    candidate = exception.affected_refs["candidates"][0]

    # What the resolve queue does on confirmation, for both systems the
    # spelling appears in.
    for system in (SourceSystem.SALES, SourceSystem.INVOICE):
        confirm_alias(conn, candidate["sku_id"], spelling, system)

    after = run()
    assert "R1_UNRESOLVED_SKU" not in {e.rule_code for e in after.exceptions}
    # The mass those lines represent now reaches the figure.
    assert after.mass_by_category()["EV"] > before.mass_by_category()["EV"]
    assert (
        after.mass_by_category()["EV"] - before.mass_by_category()["EV"]
        == exception.mass_at_risk_kg
    ) or exception.affected_refs.get("mass_at_risk_estimated")
