"""Battery master and alias maintenance.

Screen 2 in the PRD. The master is where a producer's weight provenance lives,
and a consultant named stale product-level weight as the single most common
failure he sees - so `master_health` exists to put that count in front of the
user before they file, not after.
"""

from __future__ import annotations

import datetime as _dt
import sqlite3
from dataclasses import dataclass
from decimal import Decimal

from .dates import months_between
from .enums import (
    PORTABLE_MAX_KG,
    BwmrCategory,
    Chemistry,
    SourceSystem,
    WeightSource,
)
from .models import BatteryMaster, SkuAlias
from .quantities import try_D

STALE_MONTHS = 12


@dataclass(frozen=True, slots=True)
class MasterRow:
    """A master row with the judgements the UI needs to mark it up."""

    master: BatteryMaster
    is_stale: bool
    alias_count: int
    line_count: int

    @property
    def portable_overweight(self) -> bool:
        """Filed as PORTABLE but too heavy for rule 3(1)(t) to allow it.

        The engine raises R4_PORTABLE_OVER_5KG for the same thing, but only
        for SKUs that sold in the period. This flag is on the master screen so
        the error is visible, and fixable, before the quarter is reconciled.
        """
        weight = self.master.pack_weight_kg
        return (
            self.master.bwmr_category is BwmrCategory.PORTABLE
            and weight is not None
            and weight >= PORTABLE_MAX_KG
        )

    @property
    def needs_attention(self) -> bool:
        return (
            self.master.pack_weight_kg is None
            or self.master.bwmr_category is None
            or self.master.weight_source is WeightSource.ESTIMATED
            or self.is_stale
            or self.portable_overweight
        )

    @property
    def problem(self) -> str | None:
        if self.master.pack_weight_kg is None:
            return "no weight"
        if self.master.bwmr_category is None:
            return "no category"
        # Before the softer weight problems: a contradiction with the Rules
        # outranks a weight that is merely old or estimated.
        if self.portable_overweight:
            return "too heavy to be portable"
        if self.master.weight_source is WeightSource.ESTIMATED:
            return "estimated weight"
        if self.is_stale:
            return "weight not verified recently"
        return None


def _row_to_master(row: sqlite3.Row) -> BatteryMaster:
    return BatteryMaster(
        sku_id=int(row["sku_id"]),
        sku_code=row["sku_code"],
        description=row["description"],
        chemistry=Chemistry(row["chemistry"]),
        bwmr_category=(
            BwmrCategory(row["bwmr_category"]) if row["bwmr_category"] else None
        ),
        nominal_capacity_kwh=row["nominal_capacity_kwh"],
        pack_weight_kg=row["pack_weight_kg"],
        weight_source=(
            WeightSource(row["weight_source"]) if row["weight_source"] else None
        ),
        weight_verified_on=row["weight_verified_on"],
        pieces_per_set=row["pieces_per_set"],
        notes=row["notes"],
    )


def list_masters(
    conn: sqlite3.Connection,
    query: str | None = None,
    as_of: _dt.date | None = None,
    problems_only: bool = False,
) -> list[MasterRow]:
    as_of = as_of or _dt.date.today()
    sql = """
        SELECT m.*,
               (SELECT COUNT(*) FROM sku_alias a WHERE a.sku_id = m.sku_id)
                 AS alias_count,
               (SELECT COUNT(*) FROM sales_line s WHERE s.sku_text = m.sku_code)
                 AS line_count
        FROM battery_master m
    """
    params: list = []
    if query:
        sql += " WHERE m.sku_code LIKE ? OR m.description LIKE ?"
        params += [f"%{query}%", f"%{query}%"]
    sql += " ORDER BY m.sku_code"

    rows = []
    for row in conn.execute(sql, params):
        master = _row_to_master(row)
        stale = master.pack_weight_kg is not None and (
            master.weight_verified_on is None
            or months_between(master.weight_verified_on, as_of) > STALE_MONTHS
        )
        entry = MasterRow(
            master=master,
            is_stale=stale,
            alias_count=int(row["alias_count"] or 0),
            line_count=int(row["line_count"] or 0),
        )
        if problems_only and not entry.needs_attention:
            continue
        rows.append(entry)
    return rows


def get_master(conn: sqlite3.Connection, sku_id: int) -> BatteryMaster | None:
    row = conn.execute(
        "SELECT * FROM battery_master WHERE sku_id = ?", (sku_id,)
    ).fetchone()
    return _row_to_master(row) if row else None


def upsert_master(conn: sqlite3.Connection, values: dict) -> int:
    """Create or update a master row from form values.

    A blank weight, category or verification date is stored as NULL rather
        than a zero or a guess: those are the states R3 and R4 exist to report,
    and writing a placeholder would hide a blocker instead of raising it.
    """
    sku_code = (values.get("sku_code") or "").strip()
    if not sku_code:
        raise ValueError("sku_code is required")

    payload = (
        sku_code,
        (values.get("description") or "").strip() or None,
        _enum(values.get("chemistry"), Chemistry) or Chemistry.OTHER.value,
        _enum(values.get("bwmr_category"), BwmrCategory),
        try_D(values.get("nominal_capacity_kwh")),
        try_D(values.get("pack_weight_kg")),
        _enum(values.get("weight_source"), WeightSource),
        _date(values.get("weight_verified_on")),
        try_D(values.get("pieces_per_set")),
        (values.get("notes") or "").strip() or None,
    )

    sku_id = values.get("sku_id")
    if sku_id:
        conn.execute(
            """
            UPDATE battery_master SET
                sku_code = ?, description = ?, chemistry = ?, bwmr_category = ?,
                nominal_capacity_kwh = ?, pack_weight_kg = ?, weight_source = ?,
                weight_verified_on = ?, pieces_per_set = ?, notes = ?
            WHERE sku_id = ?
            """,
            payload + (int(sku_id),),
        )
        return int(sku_id)

    cursor = conn.execute(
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
        payload,
    )
    if cursor.lastrowid:
        return int(cursor.lastrowid)
    row = conn.execute(
        "SELECT sku_id FROM battery_master WHERE sku_code = ?", (sku_code,)
    ).fetchone()
    return int(row["sku_id"])


def record_weighing(
    conn: sqlite3.Connection,
    sku_id: int,
    weight_kg: str | Decimal,
    on: _dt.date | None = None,
) -> None:
    """The one-click action behind "we just weighed one".

    Sets the weight, marks it WEIGHED and stamps today - which is what clears
    both `R3_ESTIMATED_WEIGHT` and `R3_STALE_WEIGHT` in one move.
    """
    conn.execute(
        "UPDATE battery_master SET pack_weight_kg = ?, weight_source = ?, "
        "weight_verified_on = ? WHERE sku_id = ?",
        (try_D(weight_kg), WeightSource.WEIGHED.value, on or _dt.date.today(), sku_id),
    )


def delete_master(conn: sqlite3.Connection, sku_id: int) -> None:
    conn.execute("DELETE FROM battery_master WHERE sku_id = ?", (sku_id,))


def _enum(value: object, enum_cls) -> str | None:
    text = (str(value).strip() if value is not None else "").upper().replace(" ", "_")
    if not text:
        return None
    try:
        return enum_cls(text).value
    except ValueError:
        return None


def _date(value: object) -> _dt.date | None:
    from .dates import try_parse_date

    return try_parse_date(value)


# --- Aliases --------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AliasRow:
    alias: SkuAlias
    sku_code: str


def list_aliases(conn: sqlite3.Connection) -> list[AliasRow]:
    return [
        AliasRow(
            alias=SkuAlias(
                alias_id=int(row["alias_id"]),
                sku_id=int(row["sku_id"]),
                alias_text=row["alias_text"],
                source_system=SourceSystem(row["source_system"]),
                confirmed_by=row["confirmed_by"],
                confirmed_on=row["confirmed_on"],
            ),
            sku_code=row["sku_code"],
        )
        for row in conn.execute(
            "SELECT a.*, m.sku_code FROM sku_alias a "
            "JOIN battery_master m ON m.sku_id = a.sku_id "
            "ORDER BY a.alias_id DESC"
        )
    ]


def delete_alias(conn: sqlite3.Connection, alias_id: int) -> None:
    conn.execute("DELETE FROM sku_alias WHERE alias_id = ?", (alias_id,))


# --- Health ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MasterHealth:
    total: int
    no_weight: int
    no_category: int
    estimated: int
    stale: int
    portable_overweight: int = 0

    @property
    def clean(self) -> int:
        return self.total - self.problem_count

    @property
    def problem_count(self) -> int:
        return (
            self.no_weight
            + self.no_category
            + self.estimated
            + self.stale
            + self.portable_overweight
        )


def master_health(
    conn: sqlite3.Connection, as_of: _dt.date | None = None
) -> MasterHealth:
    rows = list_masters(conn, as_of=as_of)
    return MasterHealth(
        total=len(rows),
        no_weight=sum(1 for r in rows if r.master.pack_weight_kg is None),
        no_category=sum(1 for r in rows if r.master.bwmr_category is None),
        estimated=sum(
            1 for r in rows if r.master.weight_source is WeightSource.ESTIMATED
        ),
        stale=sum(1 for r in rows if r.is_stale),
        portable_overweight=sum(1 for r in rows if r.portable_overweight),
    )
