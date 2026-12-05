"""Dataclasses mirroring the tables in schema.sql.

Plain dataclasses rather than an ORM: the rules are pure functions over these,
and an ORM session inside rule code would be exactly the I/O the architecture
forbids.
"""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field
from decimal import Decimal

from .enums import (
    BwmrCategory,
    Chemistry,
    Confidence,
    ExceptionStatus,
    RunStatus,
    Severity,
    SourceKind,
    SourceSystem,
    WeightSource,
)


@dataclass(frozen=True, slots=True)
class BatteryMaster:
    sku_id: int
    sku_code: str
    chemistry: Chemistry
    description: str | None = None
    bwmr_category: BwmrCategory | None = None
    nominal_capacity_kwh: Decimal | None = None
    pack_weight_kg: Decimal | None = None
    weight_source: WeightSource | None = None
    weight_verified_on: _dt.date | None = None
    pieces_per_set: Decimal | None = None
    notes: str | None = None


@dataclass(frozen=True, slots=True)
class SkuAlias:
    alias_id: int | None
    sku_id: int
    alias_text: str
    source_system: SourceSystem
    confirmed_by: str | None = None
    confirmed_on: _dt.date | None = None


@dataclass(frozen=True, slots=True)
class SourceDocument:
    doc_id: int | None
    kind: SourceKind
    filename: str
    sha256: str
    imported_on: _dt.datetime
    row_count: int


@dataclass(frozen=True, slots=True)
class ReconciliationRun:
    run_id: int | None
    period_start: _dt.date
    period_end: _dt.date
    financial_year: int
    quarter: int
    created_at: _dt.datetime
    input_doc_ids: list[int]
    input_digest: str
    config: dict
    status: RunStatus
    method_version: str


@dataclass(frozen=True, slots=True)
class CategoryResult:
    bwmr_category: BwmrCategory
    total_mass_kg: Decimal
    unit_count: Decimal
    confidence: Confidence
    derivation: dict = field(default_factory=dict)


@dataclass(slots=True)
class ExceptionRecord:
    """One thing wrong, with the mass it puts at risk.

    `mass_at_risk_kg` is not decoration: R8 ranks on it, so an exception that
    cannot say how much mass it endangers will sort to the bottom and be
    ignored. Rules should always compute it, even approximately, rather than
    leave it zero.
    """

    rule_code: str
    severity: Severity
    message: str
    mass_at_risk_kg: Decimal = Decimal(0)
    affected_refs: dict = field(default_factory=dict)
    suggested_fix: str | None = None
    status: ExceptionStatus = ExceptionStatus.OPEN
    resolution_note: str | None = None
    rank_index: int = 0
    exception_id: int | None = None
