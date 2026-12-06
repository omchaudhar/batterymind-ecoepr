#!/usr/bin/env python3
"""Synthetic producer generator - PRD phase 0.

There is no public dataset of Indian pack makers' invoices, and there should
not be. So we generate one, for a fictional producer, with faults we injected
on purpose and therefore know the right answer to.

The generator's real output is `ground_truth.json`. It is computed **by
construction**, not by running the engine: as each sales line is emitted the
generator already knows whether that line will contribute mass, how much, and
on what weight evidence. A ground truth derived from the engine would only
prove the engine agrees with itself.

Faults
------
The seven faults named in the PRD, each independently toggleable:

    alias, stale_weight, no_weight, category_conflict, qty_variance,
    duplicate_lines, sets_units

Ten more are included so that every rule code in the registry can be
exercised - they are not from the PRD and are listed separately:

    datasheet_weight, estimated_weight, no_category, portable_overweight,
    unknown_unit, unreadable_qty, unreadable_date, out_of_period,
    nonpositive_qty, orphan_production

Each fault records any `collateral` codes it legitimately also triggers. A
duplicated line, for instance, is duplicated in the sales export, the invoice
register and the build sheet together, so the three sources still agree and
R5 stays quiet - faults are kept orthogonal on purpose, so a test can enable
exactly one and know what to expect.

Offline and deterministic: no network call, and the same seed gives the same
bytes.

Where the numbers come from - read this before quoting any of them
------------------------------------------------------------------
**No real dataset was used.** Every SKU, weight, share and volume below is
invented. The PRD lists real sources (Vahan, EVreporter, JMK) for grounding
the product mix; they have *not* been fetched or derived from. The share
weights encode only the general fact that e-2W and e-3W dominate Indian EV
battery volumes, which is a plausible shape, not a measured one.

That is fine for what this fixture is for - proving the engine computes and
catches what it should, against an answer known by construction. It is not
fine for anything else. These figures must not be quoted as market data, used
in a pitch, or treated as representative of a real producer's book.

To ground it properly, pull the Vahan or EVreporter splits and replace the
`share` values in CATALOGUE, citing the release you used.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import io
import json
import random
import re
import sys
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ecoepr.dates import (  # noqa: E402
    months_between,
    parse_period,
    period_label,
    quarter_bounds,
)
from ecoepr.enums import BwmrCategory, Chemistry, Confidence, WeightSource  # noqa: E402
from ecoepr.quantities import ZERO, kg  # noqa: E402

PRODUCER = "Samarth Energy Systems Private Limited"
PRODUCER_STATE = "Maharashtra"


@dataclass(frozen=True)
class SkuSpec:
    code: str
    description: str
    chemistry: Chemistry
    category: BwmrCategory
    capacity_kwh: Decimal
    weight_kg: Decimal
    #: Relative share of sales lines. e-2W and e-3W dominate: see module docstring.
    share: int
    #: Typical order size, as (low, high) pieces per line.
    order_size: tuple[int, int]


CATALOGUE: tuple[SkuSpec, ...] = (
    SkuSpec("SE-2W-LFP-48V30", "e-2W swappable pack, 48V 30Ah", Chemistry.LFP,
            BwmrCategory.EV, Decimal("1.44"), Decimal("11.200"), 30, (20, 120)),
    SkuSpec("SE-2W-NMC-60V26", "e-2W fixed pack, 60V 26Ah", Chemistry.NMC,
            BwmrCategory.EV, Decimal("1.56"), Decimal("9.800"), 22, (15, 90)),
    SkuSpec("SE-3W-LFP-51V100", "e-3W pack, 51.2V 100Ah", Chemistry.LFP,
            BwmrCategory.EV, Decimal("5.12"), Decimal("42.500"), 16, (4, 30)),
    SkuSpec("SE-3W-LFP-60V120", "e-3W pack, 60V 120Ah", Chemistry.LFP,
            BwmrCategory.EV, Decimal("7.20"), Decimal("58.000"), 8, (2, 18)),
    SkuSpec("SE-PT-LCO-7V4", "handheld tool pack, 7.4V 4Ah", Chemistry.LCO,
            BwmrCategory.PORTABLE, Decimal("0.030"), Decimal("0.420"), 9, (100, 600)),
    SkuSpec("SE-PT-NMC-11V2", "portable device pack, 11.1V 2.6Ah", Chemistry.NMC,
            BwmrCategory.PORTABLE, Decimal("0.029"), Decimal("0.630"), 6, (80, 400)),
    SkuSpec("SE-AU-LA-12V65", "starter battery, 12V 65Ah", Chemistry.LEAD_ACID,
            BwmrCategory.AUTOMOTIVE, Decimal("0.780"), Decimal("16.800"), 5, (10, 60)),
    # Every category needs at least one SKU that no fault touches, or a single
    # fault erases a whole return line and the fixture stops testing anything
    # about that category.
    SkuSpec("SE-AU-LFP-12V100", "auxiliary LFP starter, 12V 100Ah", Chemistry.LFP,
            BwmrCategory.AUTOMOTIVE, Decimal("1.28"), Decimal("12.500"), 4, (8, 40)),
    SkuSpec("SE-IN-LFP-48V200", "telecom ESS rack, 48V 200Ah", Chemistry.LFP,
            BwmrCategory.INDUSTRIAL, Decimal("9.60"), Decimal("96.000"), 3, (1, 8)),
    SkuSpec("SE-IN-LFP-96V400", "C&I storage pack, 96V 400Ah", Chemistry.LFP,
            BwmrCategory.INDUSTRIAL, Decimal("38.40"), Decimal("310.000"), 2, (1, 4)),
    SkuSpec("SE-IN-LFP-24V100", "UPS rack module, 24V 100Ah", Chemistry.LFP,
            BwmrCategory.INDUSTRIAL, Decimal("2.40"), Decimal("26.000"), 4, (2, 14)),
)

CUSTOMERS = (
    "Shree Mobility Pvt Ltd", "Yantra EV Retail", "Deccan Auto Spares",
    "Nandi Rickshaw Works", "Kaveri Power Solutions", "Pragati Tools & Hardware",
    "Vindhya Telecom Infra", "Surya Energy Traders", "Chetak Motors Dealership",
    "Ashwa Logistics LLP",
)

STATES = ("Maharashtra", "Delhi", "Uttar Pradesh", "Karnataka", "Gujarat",
          "Tamil Nadu", "Rajasthan", "West Bengal")

FAULTS_PRD = (
    "alias",
    "stale_weight",
    "no_weight",
    "category_conflict",
    "qty_variance",
    "duplicate_lines",
    "sets_units",
)

FAULTS_EXTRA = (
    "datasheet_weight",
    "estimated_weight",
    "no_category",
    "portable_overweight",
    "unknown_unit",
    "unreadable_qty",
    "unreadable_date",
    "out_of_period",
    "nonpositive_qty",
    "orphan_production",
)

ALL_FAULTS = FAULTS_PRD + FAULTS_EXTRA

#: Which rule codes each fault must cause, and which it may also cause.
FAULT_EXPECTATIONS: dict[str, dict] = {
    "alias": {"codes": {"R1_UNRESOLVED_SKU": "BLOCKER"},
              "collateral": ["R5_QTY_VARIANCE", "R7_ORPHAN_PRODUCTION"]},
    "stale_weight": {"codes": {"R3_STALE_WEIGHT": "WARNING"}, "collateral": []},
    "no_weight": {"codes": {"R3_NO_WEIGHT": "BLOCKER"}, "collateral": []},
    "category_conflict": {"codes": {"R4_CATEGORY_CONFLICT": "BLOCKER"}, "collateral": []},
    "qty_variance": {"codes": {"R5_QTY_VARIANCE": "BLOCKER"}, "collateral": []},
    "duplicate_lines": {"codes": {"R7_DUPLICATE_LINE": "BLOCKER"}, "collateral": []},
    "sets_units": {"codes": {"R2_MISSING_SET_SIZE": "BLOCKER"},
                   "collateral": ["R5_QTY_VARIANCE", "R7_ORPHAN_PRODUCTION"]},
    "datasheet_weight": {"codes": {}, "collateral": []},
    "estimated_weight": {"codes": {"R3_ESTIMATED_WEIGHT": "WARNING"}, "collateral": []},
    "no_category": {"codes": {"R4_NO_CATEGORY": "BLOCKER"}, "collateral": []},
    "portable_overweight": {"codes": {"R4_PORTABLE_OVER_5KG": "BLOCKER"},
                            "collateral": []},
    "unknown_unit": {"codes": {"R2_UNKNOWN_UNIT": "BLOCKER"},
                     "collateral": ["R5_QTY_VARIANCE"]},
    "unreadable_qty": {"codes": {"R2_UNREADABLE_QTY": "BLOCKER"},
                       "collateral": ["R5_QTY_VARIANCE"]},
    "unreadable_date": {"codes": {"R7_UNREADABLE_DATE": "BLOCKER"},
                        "collateral": ["R5_QTY_VARIANCE"]},
    "out_of_period": {"codes": {"R7_OUT_OF_PERIOD": "INFO"},
                      "collateral": ["R5_QTY_VARIANCE"]},
    "nonpositive_qty": {"codes": {"R7_NONPOSITIVE_QTY": "WARNING"}, "collateral": []},
    "orphan_production": {"codes": {"R7_ORPHAN_PRODUCTION": "INFO"}, "collateral": []},
}

ORPHAN_SKU = SkuSpec(
    "SE-2W-LFP-48V24", "e-2W swappable pack, 48V 24Ah (new model, unsold)",
    Chemistry.LFP, BwmrCategory.EV, Decimal("1.15"), Decimal("9.400"), 0, (10, 40),
)


@dataclass
class MasterRow:
    spec: SkuSpec
    weight_kg: Decimal | None
    weight_source: WeightSource | None
    weight_verified_on: _dt.date | None
    category: BwmrCategory | None
    pieces_per_set: int | None = None

    @property
    def is_stale(self) -> bool:
        return self.weight_verified_on is None


@dataclass
class Emitted:
    """A sales line, plus what the generator knows it will do to the figure."""

    row: dict
    sku_code: str
    contributes: bool
    pieces: Decimal
    mass_kg: Decimal
    category: BwmrCategory | None
    confidence: Confidence


@dataclass
class Fixture:
    period: str
    period_start: _dt.date
    period_end: _dt.date
    seed: int
    faults: list[str]
    master: list[MasterRow]
    sales: list[dict]
    invoices: list[dict]
    builds: list[dict]
    ground_truth: dict = field(default_factory=dict)


def _confidence_for(
    row: MasterRow, as_of: _dt.date, stale_months: int = 12
) -> Confidence:
    """Mirror of the engine's `_line_confidence`, computed independently.

    Deliberately a separate implementation rather than an import: if the
    ground truth called the engine's own function, a wrong rule and a wrong
    expectation would agree and the test would pass.
    """
    if row.weight_kg is None:
        return Confidence.LOW
    if row.weight_source is WeightSource.ESTIMATED:
        return Confidence.LOW
    if row.weight_verified_on is None:
        return Confidence.LOW
    if months_between(row.weight_verified_on, as_of) > stale_months:
        return Confidence.LOW
    if row.weight_source is WeightSource.DATASHEET:
        return Confidence.MEDIUM
    return Confidence.HIGH


def generate(
    period: str, seed: int, faults: list[str], line_count: int = 520
) -> Fixture:
    financial_year, quarter = parse_period(period)
    start, end = quarter_bounds(financial_year, quarter)
    rng = random.Random(seed)
    enabled = set(faults)

    # --- Battery master, clean then faulted ----------------------------
    # Clean means every weight actually weighed, and verified inside the
    # staleness window, so a clean quarter comes out HIGH confidence.
    verified_on = end - _dt.timedelta(days=90)
    master: dict[str, MasterRow] = {
        spec.code: MasterRow(
            spec=spec,
            weight_kg=spec.weight_kg,
            weight_source=WeightSource.WEIGHED,
            weight_verified_on=verified_on,
            category=spec.category,
        )
        for spec in CATALOGUE
    }

    specs = {spec.code: spec for spec in CATALOGUE}
    # SKUs whose weight evidence a fault has touched. Production weighings are
    # withheld for these, or R3 would prefer the weighing and the fault would
    # heal itself.
    weight_faulted: set[str] = set()

    stale_sku = "SE-3W-LFP-51V100"
    if "stale_weight" in enabled:
        master[stale_sku].weight_verified_on = end - _dt.timedelta(days=560)
        master[stale_sku].weight_kg = Decimal("41.300")  # superseded cell supplier
        weight_faulted.add(stale_sku)

    datasheet_sku = "SE-2W-NMC-60V26"
    if "datasheet_weight" in enabled:
        master[datasheet_sku].weight_source = WeightSource.DATASHEET
        weight_faulted.add(datasheet_sku)

    estimated_sku = "SE-PT-NMC-11V2"
    if "estimated_weight" in enabled:
        master[estimated_sku].weight_source = WeightSource.ESTIMATED
        weight_faulted.add(estimated_sku)

    no_weight_sku = "SE-AU-LA-12V65"
    if "no_weight" in enabled:
        master[no_weight_sku].weight_kg = None
        master[no_weight_sku].weight_source = None
        master[no_weight_sku].weight_verified_on = None
        weight_faulted.add(no_weight_sku)

    no_category_sku = "SE-IN-LFP-48V200"
    if "no_category" in enabled:
        master[no_category_sku].category = None

    # A decimal slip in the master: someone recording a 540 g handheld pack
    # types 5.400. The weight is still marked WEIGHED and verified, so nothing
    # about the weight itself looks wrong - the only thing that catches it is
    # that 5.4 kg contradicts the SKU's own PORTABLE category under rule
    # 3(1)(t). The mass it produces is wrong by an order of magnitude and
    # lands in the portable bucket, which carries its own Schedule II target.
    portable_overweight_sku = "SE-PT-LCO-7V4"
    if "portable_overweight" in enabled:
        master[portable_overweight_sku].weight_kg = Decimal("5.400")
        weight_faulted.add(portable_overweight_sku)

    sets_ok_sku = "SE-PT-LCO-7V4"
    sets_bad_sku = "SE-IN-LFP-96V400"
    if "sets_units" in enabled:
        master[sets_ok_sku].pieces_per_set = 4  # convertible
        # sets_bad_sku deliberately keeps pieces_per_set unset.

    if "orphan_production" in enabled:
        master[ORPHAN_SKU.code] = MasterRow(
            spec=ORPHAN_SKU,
            weight_kg=ORPHAN_SKU.weight_kg,
            weight_source=WeightSource.WEIGHED,
            weight_verified_on=verified_on,
            category=ORPHAN_SKU.category,
        )
        specs[ORPHAN_SKU.code] = ORPHAN_SKU

    # --- Sales lines ---------------------------------------------------
    alias_sku = "SE-2W-LFP-48V30"
    #: Punctuation-only variant: R1 resolves this silently by normalisation.
    alias_resolvable = "se 2w/lfp/48v30"
    #: Extra suffix: normalises differently, so it must stay unresolved and be
    #: proposed to a human rather than matched.
    alias_unresolvable = "SE-2W-LFP-48V-30AH"

    weighted: list[SkuSpec] = []
    for spec in CATALOGUE:
        weighted.extend([spec] * spec.share)

    emitted: list[Emitted] = []
    invoice_counter = 4100
    days = (end - start).days

    for index in range(line_count):
        spec = rng.choice(weighted)
        row_master = master[spec.code]
        invoice_counter += 1
        invoice_no = f"SE/{financial_year % 100:02d}-{(financial_year + 1) % 100:02d}/{invoice_counter}"
        date = start + _dt.timedelta(days=rng.randint(0, days))
        pieces = Decimal(rng.randint(*spec.order_size))

        sku_written = spec.code
        unit = "PCS"
        quantity_written: object = str(pieces)
        date_written = date.strftime("%d-%m-%Y" if index % 3 else "%Y-%m-%d")
        contributes = True
        effective_pieces = pieces

        if "alias" in enabled and spec.code == alias_sku:
            # A fifth of this pack's lines carry a different product code, which
            # two interviewees named as a real and recurring problem.
            draw = rng.random()
            if draw < 0.12:
                sku_written = alias_resolvable
            elif draw < 0.22:
                sku_written = alias_unresolvable
                contributes = False

        if "sets_units" in enabled and sku_written == spec.code:
            if spec.code == sets_ok_sku and rng.random() < 0.25:
                unit = "SETS"
                sets = max(1, int(pieces) // 4)
                quantity_written = str(sets)
                effective_pieces = Decimal(sets * 4)
            elif spec.code == sets_bad_sku and rng.random() < 0.5:
                unit = "SETS"
                quantity_written = str(max(1, int(pieces)))
                contributes = False

        weight = row_master.weight_kg
        category = row_master.category
        if weight is None or category is None:
            contributes = False

        mass = kg(effective_pieces * weight) if (contributes and weight) else ZERO

        emitted.append(
            Emitted(
                row={
                    "invoice_no": invoice_no,
                    "invoice_date": date_written,
                    "customer": rng.choice(CUSTOMERS),
                    "sku_code": sku_written,
                    "quantity": quantity_written,
                    "unit": unit,
                    "category": (
                        row_master.category.value if row_master.category else ""
                    ),
                    "state": rng.choice(STATES),
                    "value_inr": str(int(effective_pieces) * rng.randint(900, 48000)),
                },
                sku_code=spec.code,
                contributes=contributes,
                pieces=effective_pieces if contributes else ZERO,
                mass_kg=mass,
                category=category if contributes else None,
                confidence=_confidence_for(row_master, end),
            )
        )

    # --- Single-line faults -------------------------------------------
    def _plain_line(spec: SkuSpec, **overrides) -> dict:
        nonlocal invoice_counter
        invoice_counter += 1
        row = {
            "invoice_no": f"SE/{financial_year % 100:02d}-{(financial_year + 1) % 100:02d}/{invoice_counter}",
            "invoice_date": (start + _dt.timedelta(days=rng.randint(0, days))).strftime("%d-%m-%Y"),
            "customer": rng.choice(CUSTOMERS),
            "sku_code": spec.code,
            "quantity": "12",
            "unit": "PCS",
            "category": spec.category.value,
            "state": rng.choice(STATES),
            "value_inr": "180000",
        }
        row.update(overrides)
        return row

    probe = specs["SE-2W-NMC-60V26"]

    if "unknown_unit" in enabled:
        emitted.append(Emitted(_plain_line(probe, unit="CARTONS"), probe.code,
                               False, ZERO, ZERO, None,
                               _confidence_for(master[probe.code], end)))

    if "unreadable_qty" in enabled:
        emitted.append(Emitted(_plain_line(probe, quantity="twelve"), probe.code,
                               False, ZERO, ZERO, None,
                               _confidence_for(master[probe.code], end)))

    if "unreadable_date" in enabled:
        # 31 June does not exist. A permissive parser rolls it into July and
        # moves the mass into the next quarter without telling anybody.
        bad_date = f"31-06-{end.year}"
        emitted.append(Emitted(_plain_line(probe, invoice_date=bad_date), probe.code,
                               False, ZERO, ZERO, None,
                               _confidence_for(master[probe.code], end)))

    if "out_of_period" in enabled:
        before = start - _dt.timedelta(days=9)
        emitted.append(Emitted(
            _plain_line(probe, invoice_date=before.strftime("%d-%m-%Y")),
            probe.code, False, ZERO, ZERO, None,
            _confidence_for(master[probe.code], end)))

    if "nonpositive_qty" in enabled:
        # Zero rather than negative, so the fault does not also shift totals.
        emitted.append(Emitted(_plain_line(probe, quantity="0"), probe.code,
                               True, ZERO, ZERO, probe.category,
                               _confidence_for(master[probe.code], end)))

    sales_rows = [item.row for item in emitted]

    # --- Invoice register: the cross-check ----------------------------
    invoices = [dict(row) for row in sales_rows]
    for row in invoices:
        row.pop("category", None)  # the register does not carry a category
        row.pop("state", None)

    # --- Duplicates ----------------------------------------------------
    duplicated_pieces: dict[str, Decimal] = {}
    if "duplicate_lines" in enabled:
        candidates = [
            item for item in emitted
            if item.contributes and item.sku_code == "SE-2W-LFP-48V30"
            and item.row["unit"] == "PCS"
        ]
        for item in candidates[:2]:
            sales_rows.append(dict(item.row))
            invoices.append({
                k: v for k, v in item.row.items() if k not in ("category", "state")
            })
            duplicated_pieces[item.sku_code] = (
                duplicated_pieces.get(item.sku_code, ZERO) + item.pieces
            )
            # The duplicate is counted: R6 sums what the file says, and the
            # BLOCKER tells the user it double-counts. Resolving the exception,
            # not silently dropping the row, is what fixes the figure.
            emitted.append(
                Emitted(dict(item.row), item.sku_code, True, item.pieces,
                        item.mass_kg, item.category, item.confidence)
            )

    # --- Production ----------------------------------------------------
    sold_pieces: dict[str, Decimal] = {}
    for item in emitted:
        if item.pieces > ZERO:
            sold_pieces[item.sku_code] = sold_pieces.get(item.sku_code, ZERO) + item.pieces

    variance_sku = "SE-3W-LFP-60V120"
    builds: list[dict] = []
    build_date = start + _dt.timedelta(days=5)

    for code, pieces in sorted(sold_pieces.items()):
        spec = specs[code]
        row_master = master[code]
        built = pieces
        if "qty_variance" in enabled and code == variance_sku:
            # 3%, above the 2% default threshold, so a BLOCKER.
            built = (pieces * Decimal("1.03")).to_integral_value()

        row = {
            "build_date": (build_date + _dt.timedelta(days=rng.randint(0, max(days - 6, 1)))).strftime("%Y-%m-%d"),
            "sku_code": code,
            "quantity_built": str(built),
            "unit": "PCS",
            "category": row_master.category.value if row_master.category else "",
            "weighed_total_kg": "",
        }
        if (
            code not in weight_faulted
            and row_master.weight_kg is not None
            and rng.random() < 0.5
        ):
            # Genuinely weighed on the shop floor. Equal to the master weight
            # here, so R3's precedence path is exercised without moving the
            # answer; the override itself is unit-tested in test_r3_weight.py.
            row["weighed_total_kg"] = str(kg(built * row_master.weight_kg))
        builds.append(row)

    if "category_conflict" in enabled:
        # The build sheet says INDUSTRIAL where sales and the master say EV.
        for row in builds:
            if row["sku_code"] == "SE-3W-LFP-51V100":
                row["category"] = BwmrCategory.INDUSTRIAL.value

    if "orphan_production" in enabled:
        builds.append({
            "build_date": (start + _dt.timedelta(days=40)).strftime("%Y-%m-%d"),
            "sku_code": ORPHAN_SKU.code,
            "quantity_built": "60",
            "unit": "PCS",
            "category": ORPHAN_SKU.category.value,
            "weighed_total_kg": "",
        })

    # --- Ground truth, by construction --------------------------------
    categories: dict[str, dict] = {}
    for item in emitted:
        if not item.contributes or item.category is None or item.mass_kg == ZERO:
            if not (item.contributes and item.category is not None):
                continue
        bucket = categories.setdefault(
            item.category.value,
            {"total_mass_kg": ZERO, "unit_count": ZERO, "confidence": Confidence.HIGH},
        )
        bucket["total_mass_kg"] += item.mass_kg
        bucket["unit_count"] += item.pieces
        if _worse(item.confidence, bucket["confidence"]):
            bucket["confidence"] = item.confidence

    ground_truth = {
        "producer": PRODUCER,
        "period": period_label(financial_year, quarter),
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "seed": seed,
        "faults_enabled": sorted(enabled),
        "mass_source": "SALES",
        "categories": {
            name: {
                "total_mass_kg": str(kg(bucket["total_mass_kg"])),
                "unit_count": str(bucket["unit_count"]),
                "confidence": bucket["confidence"].value,
            }
            for name, bucket in sorted(categories.items())
        },
        "expected": {
            fault: FAULT_EXPECTATIONS[fault]
            for fault in sorted(enabled)
            if FAULT_EXPECTATIONS[fault]["codes"]
        },
        "notes": [
            "Ground truth is computed by construction, never by running the engine.",
            "Duplicated lines are counted in the figure; the BLOCKER reports them.",
            "A clean fixture must produce zero BLOCKERs and HIGH confidence.",
        ],
    }

    return Fixture(
        period=period_label(financial_year, quarter),
        period_start=start,
        period_end=end,
        seed=seed,
        faults=sorted(enabled),
        master=list(master.values()),
        sales=sales_rows,
        invoices=invoices,
        builds=builds,
        ground_truth=ground_truth,
    )


def _worse(candidate: Confidence, current: Confidence) -> bool:
    rank = {Confidence.HIGH: 0, Confidence.MEDIUM: 1, Confidence.LOW: 2}
    return rank[candidate] > rank[current]


# --- Writing ---------------------------------------------------------------

MASTER_HEADERS = (
    "sku_code", "description", "chemistry", "bwmr_category",
    "nominal_capacity_kwh", "pack_weight_kg", "weight_source",
    "weight_verified_on", "pieces_per_set", "notes",
)
SALES_HEADERS = (
    "invoice_no", "invoice_date", "customer", "sku_code", "quantity", "unit",
    "category", "state", "value_inr",
)
INVOICE_HEADERS = (
    "invoice_no", "invoice_date", "customer", "sku_code", "quantity", "unit",
    "value_inr",
)
BUILD_HEADERS = (
    "build_date", "sku_code", "quantity_built", "unit", "category",
    "weighed_total_kg",
)


def write(fixture: Fixture, out_dir: str | Path) -> Path:
    import csv

    from openpyxl import Workbook

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    with open(out / "battery_master.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(MASTER_HEADERS))
        writer.writeheader()
        for row in sorted(fixture.master, key=lambda r: r.spec.code):
            writer.writerow({
                "sku_code": row.spec.code,
                "description": row.spec.description,
                "chemistry": row.spec.chemistry.value,
                "bwmr_category": row.category.value if row.category else "",
                "nominal_capacity_kwh": str(row.spec.capacity_kwh),
                "pack_weight_kg": str(row.weight_kg) if row.weight_kg is not None else "",
                "weight_source": row.weight_source.value if row.weight_source else "",
                "weight_verified_on": (
                    row.weight_verified_on.isoformat() if row.weight_verified_on else ""
                ),
                "pieces_per_set": row.pieces_per_set or "",
                "notes": "",
            })

    _write_csv(out / "sales_export.csv", SALES_HEADERS, fixture.sales)
    _write_csv(out / "invoice_register.csv", INVOICE_HEADERS, fixture.invoices)

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Build sheet"
    sheet.append(list(BUILD_HEADERS))
    for row in fixture.builds:
        sheet.append([row.get(header, "") for header in BUILD_HEADERS])

    # An XLSX is a zip, and openpyxl stamps it with the current time - both in
    # docProps/core.xml and in each zip member's header. That makes the bytes
    # differ between two runs of the same seed, which breaks the content hash
    # the audit trail depends on and made the determinism test pass only when
    # both runs happened to land in the same second. Pin every timestamp to the
    # period being generated, so the same seed really does give the same bytes.
    stamp = _dt.datetime.combine(fixture.period_start, _dt.time(9, 0))
    workbook.properties.creator = "EcoEPR fixture generator"
    workbook.properties.lastModifiedBy = "EcoEPR fixture generator"
    workbook.properties.created = stamp
    workbook.properties.modified = stamp

    xlsx_path = out / "build_sheet.xlsx"
    workbook.save(xlsx_path)
    _normalise_zip_times(xlsx_path, stamp)

    (out / "ground_truth.json").write_text(
        json.dumps(fixture.ground_truth, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return out


def _normalise_zip_times(path: Path, stamp: _dt.datetime) -> None:
    """Rewrite an XLSX so every zip member carries the same fixed timestamp.

    Zip member headers hold a local date_time, which openpyxl fills from the
    clock. Rewriting them is the only way to make the file byte-reproducible.
    """
    import zipfile

    raw = path.read_bytes()
    members: list[tuple[zipfile.ZipInfo, bytes]] = []
    with zipfile.ZipFile(io.BytesIO(raw)) as source:
        for info in source.infolist():
            members.append((info, source.read(info.filename)))

    fixed = (stamp.year, stamp.month, stamp.day, stamp.hour, stamp.minute, stamp.second)
    iso = stamp.strftime("%Y-%m-%dT%H:%M:%SZ")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as target:
        for info, content in members:
            if info.filename == "docProps/core.xml":
                # openpyxl rewrites dcterms:modified from the clock at save
                # time, ignoring what was set on workbook.properties.
                text = content.decode("utf-8")
                for tag in ("created", "modified"):
                    text = re.sub(
                        rf"(<dcterms:{tag}[^>]*>)[^<]*(</dcterms:{tag}>)",
                        rf"\g<1>{iso}\g<2>",
                        text,
                    )
                content = text.encode("utf-8")
            replacement = zipfile.ZipInfo(info.filename, date_time=fixed)
            replacement.compress_type = info.compress_type
            replacement.external_attr = info.external_attr
            target.writestr(replacement, content)


def _write_csv(path: Path, headers: tuple[str, ...], rows: list[dict]) -> None:
    import csv

    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(headers), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def parse_faults(text: str) -> list[str]:
    text = text.strip().lower()
    if text in ("none", ""):
        return []
    if text == "all":
        return list(ALL_FAULTS)
    if text == "prd":
        return list(FAULTS_PRD)
    chosen = [part.strip() for part in text.split(",") if part.strip()]
    unknown = [c for c in chosen if c not in ALL_FAULTS]
    if unknown:
        raise SystemExit(
            f"unknown fault(s): {', '.join(unknown)}\n"
            f"available: {', '.join(ALL_FAULTS)}"
        )
    return chosen


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="make_fixture.py",
        description="Generate a synthetic producer quarter with known faults.",
    )
    parser.add_argument("--quarter", default="2026Q2", help="e.g. 2026Q2 (FY2026-27 Q2)")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--faults",
        default="all",
        help="all | prd | none | comma-separated list. Available: "
        + ", ".join(ALL_FAULTS),
    )
    parser.add_argument("--out", required=True, help="output directory")
    parser.add_argument(
        "--lines", type=int, default=520,
        help="sales lines to emit; a small set is easier to read in a demo",
    )
    args = parser.parse_args(argv)

    fixture = generate(
        args.quarter, args.seed, parse_faults(args.faults), line_count=args.lines
    )
    out = write(fixture, args.out)

    print(f"{PRODUCER}")
    print(f"  period     {fixture.period} "
          f"({fixture.period_start} to {fixture.period_end})")
    print(f"  seed       {fixture.seed}")
    print(f"  faults     {', '.join(fixture.faults) or 'none'}")
    print(f"  sales      {len(fixture.sales)} lines")
    print(f"  invoices   {len(fixture.invoices)} lines")
    print(f"  builds     {len(fixture.builds)} lines")
    print(f"  written to {out}")
    for name, values in fixture.ground_truth["categories"].items():
        print(f"    {name:<11} {values['total_mass_kg']:>14} kg  "
              f"{values['unit_count']:>8} units  {values['confidence']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
