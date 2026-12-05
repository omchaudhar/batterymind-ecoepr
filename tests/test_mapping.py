"""Column mapping: recognising a real export's headers without guessing."""

from __future__ import annotations

import pytest

from ecoepr.db import connect
from ecoepr.enums import SourceKind
from ecoepr.ingest.mapping import (
    EXACT,
    FUZZY,
    SAVED,
    detect,
    forget_mapping,
    load_mapping,
    normalise_header,
    resolve_row,
    save_mapping,
)

TALLY = ["Voucher No.", "Dt", "Item Name", "Billed Qty", "Per", "Party Name"]


def test_real_world_header_spellings_are_recognised_by_name():
    mapping = detect(TALLY, SourceKind.SALES_EXPORT)
    assert mapping.is_loadable
    assert mapping.header_for("sku_text") == "Item Name"
    assert mapping.header_for("quantity") == "Billed Qty"
    assert mapping.header_for("date") == "Dt"
    assert mapping.header_for("invoice_no") == "Voucher No."
    assert all(m.method == EXACT for m in mapping.matched.values())


@pytest.mark.parametrize(
    "written,expected",
    [
        ("Voucher No.", "voucher_no"),
        ("  Billed Qty ", "billed_qty"),
        ("Gross Weight (kg)", "gross_weight_kg"),
        ("SKU/Code", "sku_code"),
    ],
)
def test_header_normalisation(written, expected):
    assert normalise_header(written) == expected


def test_a_missing_required_column_makes_the_file_unloadable():
    mapping = detect(["Voucher No.", "Party Name"], SourceKind.SALES_EXPORT)
    assert not mapping.is_loadable
    assert set(mapping.missing_required) == {"sku_text", "date", "quantity"}


def test_a_fuzzy_match_is_flagged_for_confirmation_not_used_quietly():
    """A wrong column moves every figure, so similarity is a question."""
    mapping = detect(
        ["Invoice Dt", "Itm Nam", "Qnty Billd"], SourceKind.SALES_EXPORT
    )
    fuzzy = [m for m in mapping.matched.values() if m.method == FUZZY]
    assert fuzzy
    assert all(m.needs_confirmation for m in fuzzy)
    assert all(0 < m.score <= 100 for m in fuzzy)


def test_a_header_is_never_used_for_two_fields():
    mapping = detect(["qty"], SourceKind.BUILD_SHEET)
    used = [m.header for m in mapping.matched.values()]
    assert len(used) == len(set(used))


def test_unmapped_headers_are_reported_so_the_user_can_see_what_was_ignored():
    mapping = detect(TALLY + ["GST Rate", "HSN"], SourceKind.SALES_EXPORT)
    assert "GST Rate" in mapping.unmapped_headers
    assert "HSN" in mapping.unmapped_headers


def test_a_saved_mapping_wins_over_detection():
    """The user already confirmed it; do not re-guess next quarter."""
    saved = {"sku_text": "Party Name"}  # deliberately odd, to prove it is used
    mapping = detect(TALLY, SourceKind.SALES_EXPORT, saved=saved)
    assert mapping.header_for("sku_text") == "Party Name"
    assert mapping.matched["sku_text"].method == SAVED


def test_a_mapping_round_trips_through_the_database():
    conn = connect(":memory:")
    save_mapping(conn, SourceKind.SALES_EXPORT, {"sku_text": "Item Name"})
    assert load_mapping(conn, SourceKind.SALES_EXPORT) == {"sku_text": "Item Name"}

    save_mapping(conn, SourceKind.SALES_EXPORT, {"sku_text": "Material"})
    assert load_mapping(conn, SourceKind.SALES_EXPORT)["sku_text"] == "Material"

    forget_mapping(conn, SourceKind.SALES_EXPORT)
    assert load_mapping(conn, SourceKind.SALES_EXPORT) == {}


def test_mappings_are_kept_separately_per_source_kind():
    conn = connect(":memory:")
    save_mapping(conn, SourceKind.SALES_EXPORT, {"quantity": "Billed Qty"})
    save_mapping(conn, SourceKind.BUILD_SHEET, {"quantity": "Produced Nos"})
    assert load_mapping(conn, SourceKind.SALES_EXPORT)["quantity"] == "Billed Qty"
    assert load_mapping(conn, SourceKind.BUILD_SHEET)["quantity"] == "Produced Nos"


def test_resolve_row_pulls_canonical_fields_out():
    mapping = detect(TALLY, SourceKind.SALES_EXPORT)
    row = {
        "Item Name": "SE-2W-LFP-48V30",
        "Billed Qty": "40",
        "Dt": "15-08-2026",
        "Per": "PCS",
        "_row_number": 7,
    }
    resolved = resolve_row(row, mapping)
    assert resolved["sku_text"] == "SE-2W-LFP-48V30"
    assert resolved["quantity"] == "40"
    assert resolved["date"] == "15-08-2026"
    assert resolved["_row_number"] == 7
    assert resolved["state"] is None  # absent, not invented
