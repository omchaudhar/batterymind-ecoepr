"""Loading files into SQLite, and SQLite into the engine's frame.

Header synonyms are resolved once, here, by `_field`. The `raw` column stores
the row under canonical keys with values **exactly as written** - so the rules
read what the file said, while the typed columns beside it hold only the values
that parsed. Phase 2 replaces this fixed synonym list with real column mapping.
"""

from __future__ import annotations

import datetime as _dt
import sqlite3
from decimal import Decimal
from pathlib import Path
from typing import Iterable, Mapping

import pandas as pd

from ..dates import parse_period, quarter_bounds, try_parse_date
from ..db import dumps, loads
from ..enums import (
    BwmrCategory,
    Chemistry,
    SourceKind,
    SourceSystem,
    WeightSource,
)
from ..engine.context import ReconciliationConfig, RuleContext
from ..engine.frames import new_line_frame
from ..models import BatteryMaster, SkuAlias, SourceDocument
from ..quantities import try_D
from .readers import FileRead, read_tabular

#: Canonical field -> accepted header spellings, first match wins.
_SYNONYMS: dict[str, tuple[str, ...]] = {
    "sku_text": ("sku_code", "sku", "product_code", "item_code", "material_code"),
    "invoice_no": ("invoice_no", "invoice_number", "bill_no", "document_no"),
    "date": ("invoice_date", "build_date", "date", "posting_date", "doc_date"),
    "customer": ("customer", "customer_name", "buyer", "party"),
    "quantity": ("quantity", "qty", "quantity_built", "units", "pieces"),
    "unit": ("unit", "uom", "unit_of_measure"),
    "category": ("category", "bwmr_category", "battery_category"),
    "state": ("state", "ship_to_state", "place_of_supply"),
    "value_inr": ("value_inr", "value", "amount", "taxable_value"),
    "weighed_total_kg": ("weighed_total_kg", "weighed_kg", "actual_weight_kg"),
}


def _field(row: Mapping[str, object], name: str) -> object:
    for key in _SYNONYMS[name]:
        if key in row and row[key] is not None:
            return row[key]
    return None


def _text(value: object) -> str | None:
    """Verbatim string form, for the `raw` block."""
    if value is None:
        return None
    if isinstance(value, _dt.datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, _dt.date):
        return value.isoformat()
    return str(value).strip() or None


# --- Documents -------------------------------------------------------------


def register_document(
    conn: sqlite3.Connection, read: FileRead, kind: SourceKind
) -> SourceDocument:
    """Insert a source document, or return the one already holding these bytes.

    Re-importing an identical file is idempotent: the same content hash under
    the same kind is the same document, and loading it twice would double-count
    every line in it.
    """
    existing = conn.execute(
        "SELECT doc_id, filename, imported_on, row_count FROM source_document "
        "WHERE sha256 = ? AND kind = ?",
        (read.sha256, kind.value),
    ).fetchone()
    if existing is not None:
        return SourceDocument(
            doc_id=int(existing["doc_id"]),
            kind=kind,
            filename=existing["filename"],
            sha256=read.sha256,
            imported_on=existing["imported_on"],
            row_count=int(existing["row_count"]),
        )

    imported_on = _dt.datetime.now()
    cursor = conn.execute(
        "INSERT INTO source_document (kind, filename, sha256, imported_on, row_count) "
        "VALUES (?, ?, ?, ?, ?)",
        (kind.value, read.filename, read.sha256, imported_on, read.row_count),
    )
    return SourceDocument(
        doc_id=int(cursor.lastrowid),
        kind=kind,
        filename=read.filename,
        sha256=read.sha256,
        imported_on=imported_on,
        row_count=read.row_count,
    )


# --- Battery master --------------------------------------------------------


def load_master(conn: sqlite3.Connection, path: str | Path) -> int:
    """Seed the battery master from the producer's existing product list.

    Phase 2 gives this a CRUD screen. For phase 1 the master arrives as a file,
    which is also how a real producer has it: a spreadsheet.
    """
    read = read_tabular(path)
    inserted = 0
    for row in read.rows:
        sku_code = _text(_field(row, "sku_text"))
        if not sku_code:
            continue
        conn.execute(
            """
            INSERT INTO battery_master (
                sku_code, description, chemistry, bwmr_category,
                nominal_capacity_kwh, pack_weight_kg, weight_source,
                weight_verified_on, pieces_per_set, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(sku_code) DO UPDATE SET
                description = excluded.description,
                chemistry = excluded.chemistry,
                bwmr_category = excluded.bwmr_category,
                nominal_capacity_kwh = excluded.nominal_capacity_kwh,
                pack_weight_kg = excluded.pack_weight_kg,
                weight_source = excluded.weight_source,
                weight_verified_on = excluded.weight_verified_on,
                pieces_per_set = excluded.pieces_per_set,
                notes = excluded.notes
            """,
            (
                sku_code,
                _text(row.get("description")),
                _enum_text(row.get("chemistry"), Chemistry, Chemistry.OTHER),
                _enum_text(_field(row, "category"), BwmrCategory, None),
                try_D(row.get("nominal_capacity_kwh")),
                try_D(row.get("pack_weight_kg")),
                _enum_text(row.get("weight_source"), WeightSource, None),
                try_parse_date(row.get("weight_verified_on")),
                try_D(row.get("pieces_per_set")),
                _text(row.get("notes")),
            ),
        )
        inserted += 1
    return inserted


def _enum_text(value: object, enum_cls, default):
    text = _text(value)
    if text is None:
        return default.value if default is not None else None
    try:
        return enum_cls(text.upper().replace(" ", "_")).value
    except ValueError:
        return default.value if default is not None else None


# --- Lines -----------------------------------------------------------------


def load_lines(
    conn: sqlite3.Connection,
    path: str | Path,
    kind: SourceKind,
    source_system: SourceSystem,
) -> SourceDocument:
    """Load a sales export or an invoice register into `sales_line`."""
    read = read_tabular(path)
    document = register_document(conn, read, kind)

    for row in read.rows:
        raw = {
            "invoice_no": _text(_field(row, "invoice_no")),
            "date": _text(_field(row, "date")),
            "customer": _text(_field(row, "customer")),
            "sku_text": _text(_field(row, "sku_text")),
            "quantity": _text(_field(row, "quantity")),
            "unit": _text(_field(row, "unit")),
            "category": _text(_field(row, "category")),
            "state": _text(_field(row, "state")),
            "value_inr": _text(_field(row, "value_inr")),
        }
        conn.execute(
            """
            INSERT INTO sales_line (
                doc_id, source_system, row_number, invoice_no, invoice_date,
                customer, sku_text, quantity, unit, category_text, state,
                value_inr, raw
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                document.doc_id,
                source_system.value,
                int(row.get("_row_number") or 0),
                raw["invoice_no"],
                try_parse_date(raw["date"]),
                raw["customer"],
                raw["sku_text"] or "",
                try_D(raw["quantity"]),
                raw["unit"],
                raw["category"],
                raw["state"],
                try_D(raw["value_inr"]),
                dumps(raw),
            ),
        )
    return document


def load_production(conn: sqlite3.Connection, path: str | Path) -> SourceDocument:
    read = read_tabular(path)
    document = register_document(conn, read, SourceKind.BUILD_SHEET)

    for row in read.rows:
        raw = {
            "date": _text(_field(row, "date")),
            "sku_text": _text(_field(row, "sku_text")),
            "quantity": _text(_field(row, "quantity")),
            "unit": _text(_field(row, "unit")),
            "category": _text(_field(row, "category")),
            "weighed_total_kg": _text(_field(row, "weighed_total_kg")),
        }
        conn.execute(
            """
            INSERT INTO production_record (
                doc_id, row_number, build_date, sku_text, quantity_built,
                unit, category_text, weighed_total_kg, raw
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                document.doc_id,
                int(row.get("_row_number") or 0),
                try_parse_date(raw["date"]),
                raw["sku_text"] or "",
                try_D(raw["quantity"]),
                raw["unit"],
                raw["category"],
                try_D(raw["weighed_total_kg"]),
                dumps(raw),
            ),
        )
    return document


# --- Database to frame -----------------------------------------------------


def build_frame(conn: sqlite3.Connection) -> pd.DataFrame:
    """Union sales, invoice and production lines into the engine's frame."""
    records: list[dict] = []

    for row in conn.execute(
        "SELECT line_id, doc_id, source_system, row_number, raw FROM sales_line "
        "ORDER BY line_id"
    ):
        raw = loads(row["raw"]) or {}
        system = SourceSystem(row["source_system"])
        records.append(
            {
                "line_key": f"{system.value}:{row['line_id']}",
                "source_system": system,
                "doc_id": int(row["doc_id"]),
                "row_number": int(row["row_number"]),
                "invoice_no": raw.get("invoice_no"),
                "customer": raw.get("customer"),
                "sku_text": raw.get("sku_text") or "",
                "quantity_raw": raw.get("quantity"),
                "unit_raw": raw.get("unit"),
                "date_raw": raw.get("date"),
                "category_raw": raw.get("category"),
                "state": raw.get("state"),
                "value_inr": raw.get("value_inr"),
                "weighed_total_kg": None,
            }
        )

    for row in conn.execute(
        "SELECT build_id, doc_id, row_number, raw FROM production_record "
        "ORDER BY build_id"
    ):
        raw = loads(row["raw"]) or {}
        records.append(
            {
                "line_key": f"PRODUCTION:{row['build_id']}",
                "source_system": SourceSystem.PRODUCTION,
                "doc_id": int(row["doc_id"]),
                "row_number": int(row["row_number"]),
                "invoice_no": None,
                "customer": None,
                "sku_text": raw.get("sku_text") or "",
                "quantity_raw": raw.get("quantity"),
                "unit_raw": raw.get("unit"),
                "date_raw": raw.get("date"),
                "category_raw": raw.get("category"),
                "state": None,
                "value_inr": None,
                "weighed_total_kg": try_D(raw.get("weighed_total_kg")),
            }
        )

    return new_line_frame(records)


def load_masters(conn: sqlite3.Connection) -> dict[int, BatteryMaster]:
    masters: dict[int, BatteryMaster] = {}
    for row in conn.execute("SELECT * FROM battery_master ORDER BY sku_id"):
        masters[int(row["sku_id"])] = BatteryMaster(
            sku_id=int(row["sku_id"]),
            sku_code=row["sku_code"],
            description=row["description"],
            chemistry=Chemistry(row["chemistry"]),
            bwmr_category=(
                BwmrCategory(row["bwmr_category"]) if row["bwmr_category"] else None
            ),
            nominal_capacity_kwh=_as_decimal(row["nominal_capacity_kwh"]),
            pack_weight_kg=_as_decimal(row["pack_weight_kg"]),
            weight_source=(
                WeightSource(row["weight_source"]) if row["weight_source"] else None
            ),
            weight_verified_on=row["weight_verified_on"],
            pieces_per_set=_as_decimal(row["pieces_per_set"]),
            notes=row["notes"],
        )
    return masters


def load_aliases(conn: sqlite3.Connection) -> list[SkuAlias]:
    return [
        SkuAlias(
            alias_id=int(row["alias_id"]),
            sku_id=int(row["sku_id"]),
            alias_text=row["alias_text"],
            source_system=SourceSystem(row["source_system"]),
            confirmed_by=row["confirmed_by"],
            confirmed_on=row["confirmed_on"],
        )
        for row in conn.execute("SELECT * FROM sku_alias ORDER BY alias_id")
    ]


def _as_decimal(value: object) -> Decimal | None:
    if value is None:
        return None
    return value if isinstance(value, Decimal) else try_D(value)


def build_context(
    conn: sqlite3.Connection,
    period: str | tuple[int, int],
    config: ReconciliationConfig | None = None,
) -> RuleContext:
    financial_year, quarter = (
        parse_period(period) if isinstance(period, str) else period
    )
    period_start, period_end = quarter_bounds(financial_year, quarter)
    return RuleContext(
        period_start=period_start,
        period_end=period_end,
        masters=load_masters(conn),
        aliases=load_aliases(conn),
        config=config or ReconciliationConfig(),
    )


def confirm_alias(
    conn: sqlite3.Connection,
    sku_id: int,
    alias_text: str,
    source_system: SourceSystem,
    confirmed_by: str = "user",
) -> None:
    """Write a confirmed alias, so the same spelling resolves next quarter.

    This is the write the resolve queue performs on confirmation - the one
    place an alias may be created. R1 never calls it.
    """
    conn.execute(
        "INSERT OR REPLACE INTO sku_alias "
        "(sku_id, alias_text, source_system, confirmed_by, confirmed_on) "
        "VALUES (?, ?, ?, ?, ?)",
        (sku_id, alias_text, source_system.value, confirmed_by, _dt.date.today()),
    )
