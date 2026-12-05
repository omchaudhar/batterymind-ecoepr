"""Loading files into SQLite, and SQLite into the engine's frame.

Which column is which is decided by `mapping.py`, not here, and the chosen
mapping is remembered per source kind so a producer is asked once rather than
every quarter.

The `raw` column stores each row under canonical keys with values **exactly as
written**, so the rules read what the file said. The typed columns beside it
hold only the values that parsed - a typed DATE column cannot hold
`31-06-2026`, and a database that cannot store it cannot report it either.
"""

from __future__ import annotations

import datetime as _dt
import sqlite3
from dataclasses import dataclass, field as _field
from decimal import Decimal
from pathlib import Path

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
from .mapping import Mapping, detect, load_mapping, resolve_row, save_mapping
from .readers import FileRead, read_tabular

#: Master columns are its own concern, not the line-source mapping's.
_MASTER_SYNONYMS: dict[str, tuple[str, ...]] = {
    "sku_code": ("sku_code", "sku", "product_code", "item_code"),
    "description": ("description", "name", "product_name"),
    "chemistry": ("chemistry", "cell_chemistry"),
    "bwmr_category": ("bwmr_category", "category", "battery_category"),
    "nominal_capacity_kwh": ("nominal_capacity_kwh", "capacity_kwh", "kwh"),
    "pack_weight_kg": ("pack_weight_kg", "weight_kg", "pack_weight"),
    "weight_source": ("weight_source", "weight_basis"),
    "weight_verified_on": ("weight_verified_on", "verified_on", "weighed_on"),
    "pieces_per_set": ("pieces_per_set", "set_size", "pcs_per_set"),
    "notes": ("notes", "remarks", "comment"),
}


def _master_field(row: dict, name: str) -> object:
    for key in _MASTER_SYNONYMS[name]:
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
    text = str(value).strip()
    return text or None


# --- Preview, for the import screen --------------------------------------


@dataclass(slots=True)
class FilePreview:
    """What the import screen shows before anything is written.

    Nothing is inserted to produce this: the user sees the content hash, the
    proposed mapping and the first rows, and confirms before the file lands.
    """

    path: Path
    kind: SourceKind
    sha256: str
    row_count: int
    mapping: Mapping
    sample: list[dict] = _field(default_factory=list)
    already_imported: bool = False

    @property
    def filename(self) -> str:
        return self.path.name


def preview_file(
    conn: sqlite3.Connection,
    path: str | Path,
    kind: SourceKind,
    sample_rows: int = 8,
) -> FilePreview:
    read = read_tabular(path)
    headers = _headers_of(read)
    mapping = detect(headers, kind, load_mapping(conn, kind))
    seen = conn.execute(
        "SELECT 1 FROM source_document WHERE sha256 = ? AND kind = ?",
        (read.sha256, kind.value),
    ).fetchone()
    return FilePreview(
        path=Path(path),
        kind=kind,
        sha256=read.sha256,
        row_count=read.row_count,
        mapping=mapping,
        sample=read.rows[:sample_rows],
        already_imported=seen is not None,
    )


def _headers_of(read: FileRead) -> list[str]:
    if not read.rows:
        return []
    headers: list[str] = []
    for row in read.rows[:5]:  # a ragged CSV can omit keys on a short row
        for key in row:
            if key != "_row_number" and key not in headers:
                headers.append(key)
    return headers


class MappingIncomplete(ValueError):
    """Raised when a file cannot be loaded because a required column is unmapped."""

    def __init__(self, mapping: Mapping) -> None:
        self.mapping = mapping
        super().__init__(
            "cannot load "
            + mapping.kind.value
            + ": no column mapped for "
            + ", ".join(mapping.missing_required)
        )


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


def list_documents(conn: sqlite3.Connection) -> list[SourceDocument]:
    return [
        SourceDocument(
            doc_id=int(row["doc_id"]),
            kind=SourceKind(row["kind"]),
            filename=row["filename"],
            sha256=row["sha256"],
            imported_on=row["imported_on"],
            row_count=int(row["row_count"]),
        )
        for row in conn.execute(
            "SELECT * FROM source_document ORDER BY doc_id DESC"
        )
    ]


def delete_document(conn: sqlite3.Connection, doc_id: int) -> None:
    """Remove a document and its lines. Cascades, so the figure moves."""
    conn.execute("DELETE FROM source_document WHERE doc_id = ?", (doc_id,))


# --- Battery master --------------------------------------------------------


def load_master(conn: sqlite3.Connection, path: str | Path) -> SourceDocument:
    """Seed or update the battery master from a product list.

    The file is registered as a source document like any other. The master is
    where every pack weight comes from, so "which file told us this SKU weighs
    11.2 kg" is exactly the question an audit will ask - and without a
    registered document with a content hash there is no answer.
    """
    read = read_tabular(path)
    document = register_document(conn, read, SourceKind.DATASHEET)
    count = 0
    for row in read.rows:
        sku_code = _text(_master_field(row, "sku_code"))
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
                _text(_master_field(row, "description")),
                _enum_text(_master_field(row, "chemistry"), Chemistry, Chemistry.OTHER),
                _enum_text(_master_field(row, "bwmr_category"), BwmrCategory, None),
                try_D(_master_field(row, "nominal_capacity_kwh")),
                try_D(_master_field(row, "pack_weight_kg")),
                _enum_text(_master_field(row, "weight_source"), WeightSource, None),
                try_parse_date(_master_field(row, "weight_verified_on")),
                try_D(_master_field(row, "pieces_per_set")),
                _text(_master_field(row, "notes")),
            ),
        )
        count += 1
    return document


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
    mapping: Mapping | dict[str, str] | None = None,
    remember: bool = False,
) -> SourceDocument:
    """Load a sales export or an invoice register into `sales_line`."""
    read = read_tabular(path)
    resolved = _resolve_mapping(conn, read, kind, mapping)
    if not resolved.is_loadable:
        raise MappingIncomplete(resolved)
    if remember:
        save_mapping(conn, kind, resolved.as_dict())

    document = register_document(conn, read, kind)

    for source_row in read.rows:
        row = resolve_row(source_row, resolved)
        raw = {
            "invoice_no": _text(row["invoice_no"]),
            "date": _text(row["date"]),
            "customer": _text(row["customer"]),
            "sku_text": _text(row["sku_text"]),
            "quantity": _text(row["quantity"]),
            "unit": _text(row["unit"]) or _assumed_unit(resolved),
            "category": _text(row["category"]),
            "state": _text(row["state"]),
            "value_inr": _text(row["value_inr"]),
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


def load_production(
    conn: sqlite3.Connection,
    path: str | Path,
    mapping: Mapping | dict[str, str] | None = None,
    remember: bool = False,
) -> SourceDocument:
    read = read_tabular(path)
    resolved = _resolve_mapping(conn, read, SourceKind.BUILD_SHEET, mapping)
    if not resolved.is_loadable:
        raise MappingIncomplete(resolved)
    if remember:
        save_mapping(conn, SourceKind.BUILD_SHEET, resolved.as_dict())

    document = register_document(conn, read, SourceKind.BUILD_SHEET)

    for source_row in read.rows:
        row = resolve_row(source_row, resolved)
        raw = {
            "date": _text(row["date"]),
            "sku_text": _text(row["sku_text"]),
            "quantity": _text(row["quantity"]),
            "unit": _text(row["unit"]) or _assumed_unit(resolved),
            "category": _text(row["category"]),
            "weighed_total_kg": _text(row["weighed_total_kg"]),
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


def _resolve_mapping(
    conn: sqlite3.Connection,
    read: FileRead,
    kind: SourceKind,
    mapping: Mapping | dict[str, str] | None,
) -> Mapping:
    headers = _headers_of(read)
    if isinstance(mapping, Mapping):
        return mapping
    return detect(headers, kind, mapping or load_mapping(conn, kind))


def _assumed_unit(mapping: Mapping) -> str | None:
    """When a file has no unit column at all, pieces is the assumption.

    Returning None instead would make every line fail R2_UNKNOWN_UNIT, which
    is not what a file without a unit column means. The import screen states
    this assumption, so it is visible rather than buried here.
    """
    return None if mapping.header_for("unit") else "PCS"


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
