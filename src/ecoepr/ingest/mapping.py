"""Working out which column in a producer's export is which.

The fixture has tidy headers. A real Tally or ERP export has
`Voucher No.`, `Item Name`, `Billed Qty`, `Dt`, and six columns nobody needs.

So: propose a mapping, let the user correct it, and **remember it**. The
column names in a given producer's export do not change between quarters, so
asking once is the difference between an import that takes twenty minutes and
one that takes a click. One interviewee was explicit that a tool making his
staff re-key the same invoice number twice "will die in a month".

Nothing here guesses silently. Every proposed match carries how it was made
and how confident it is, and a required field that was only matched fuzzily is
surfaced for confirmation rather than used.
"""

from __future__ import annotations

import datetime as _dt
import sqlite3
from dataclasses import dataclass

from rapidfuzz import fuzz, process

from ..enums import SourceKind

#: Canonical field -> header spellings we recognise outright.
CANONICAL_FIELDS: dict[str, tuple[str, ...]] = {
    "sku_text": (
        "sku_code", "sku", "product_code", "item_code", "material_code",
        "item_name", "product", "item", "part_no", "part_number",
        "stock_item", "description_of_goods",
    ),
    "invoice_no": (
        "invoice_no", "invoice_number", "bill_no", "document_no", "voucher_no",
        "voucher_number", "inv_no", "bill_number", "doc_no",
    ),
    "date": (
        "invoice_date", "build_date", "date", "posting_date", "doc_date",
        "voucher_date", "bill_date", "dt", "transaction_date",
    ),
    "customer": (
        "customer", "customer_name", "buyer", "party", "party_name",
        "party_ledger", "ship_to", "consignee",
    ),
    "quantity": (
        "quantity", "qty", "quantity_built", "units", "pieces", "billed_qty",
        "actual_qty", "qty_nos", "no_of_units",
    ),
    "unit": ("unit", "uom", "unit_of_measure", "units_of_measure", "per"),
    "category": (
        "category", "bwmr_category", "battery_category", "product_category",
        "type", "battery_type",
    ),
    "state": ("state", "ship_to_state", "place_of_supply", "destination_state"),
    "value_inr": (
        "value_inr", "value", "amount", "taxable_value", "net_amount",
        "gross_amount", "total",
    ),
    "weighed_total_kg": (
        "weighed_total_kg", "weighed_kg", "actual_weight_kg", "weighed_weight",
        "net_weight_kg",
    ),
}

#: Fields a source kind cannot be loaded without.
REQUIRED: dict[SourceKind, tuple[str, ...]] = {
    SourceKind.SALES_EXPORT: ("sku_text", "date", "quantity"),
    SourceKind.INVOICE: ("sku_text", "date", "quantity"),
    SourceKind.BUILD_SHEET: ("sku_text", "date", "quantity"),
    SourceKind.DATASHEET: ("sku_text",),
    SourceKind.OTHER: ("sku_text",),
}

#: Fields that are useful but optional, per kind, for the import screen.
OPTIONAL: dict[SourceKind, tuple[str, ...]] = {
    SourceKind.SALES_EXPORT: (
        "invoice_no", "unit", "customer", "category", "state", "value_inr",
    ),
    SourceKind.INVOICE: ("invoice_no", "unit", "customer", "value_inr"),
    SourceKind.BUILD_SHEET: ("unit", "category", "weighed_total_kg"),
    SourceKind.DATASHEET: (),
    SourceKind.OTHER: (),
}

EXACT = "EXACT"
FUZZY = "FUZZY"
SAVED = "SAVED"

#: rapidfuzz score at or above which a header is worth proposing. Set high:
#: a wrong column mapping moves every figure, so a miss the user fixes is far
#: cheaper than a plausible wrong guess.
FUZZY_THRESHOLD = 82


@dataclass(frozen=True, slots=True)
class FieldMatch:
    field: str
    header: str
    method: str
    score: int = 100

    @property
    def needs_confirmation(self) -> bool:
        """A fuzzy guess is a question, not an answer."""
        return self.method == FUZZY


@dataclass(slots=True)
class Mapping:
    kind: SourceKind
    headers: tuple[str, ...]
    matched: dict[str, FieldMatch]

    def header_for(self, field: str) -> str | None:
        match = self.matched.get(field)
        return match.header if match else None

    @property
    def missing_required(self) -> list[str]:
        return [f for f in REQUIRED[self.kind] if f not in self.matched]

    @property
    def needs_confirmation(self) -> list[FieldMatch]:
        return [m for m in self.matched.values() if m.needs_confirmation]

    @property
    def unmapped_headers(self) -> list[str]:
        used = {m.header for m in self.matched.values()}
        return [h for h in self.headers if h and h not in used]

    @property
    def is_loadable(self) -> bool:
        return not self.missing_required

    def as_dict(self) -> dict[str, str]:
        return {field: m.header for field, m in sorted(self.matched.items())}


def normalise_header(header: object) -> str:
    text = str(header or "").strip().lower()
    for char in " .-/\\()[]":
        text = text.replace(char, "_")
    while "__" in text:
        text = text.replace("__", "_")
    return text.strip("_")


def detect(
    headers: list[str],
    kind: SourceKind,
    saved: dict[str, str] | None = None,
) -> Mapping:
    """Propose a mapping for these headers.

    A saved mapping wins outright - the user already confirmed it. Then exact
    synonym matches, then fuzzy, and a header is used for one field only.
    """
    present = [h for h in headers if h and h != "_row_number"]
    normalised = {normalise_header(h): h for h in present}
    matched: dict[str, FieldMatch] = {}
    taken: set[str] = set()

    if saved:
        for field, header in saved.items():
            if header in present and field in CANONICAL_FIELDS:
                matched[field] = FieldMatch(field, header, SAVED)
                taken.add(header)

    wanted = list(REQUIRED[kind]) + list(OPTIONAL[kind])

    for field in wanted:
        if field in matched:
            continue
        for synonym in CANONICAL_FIELDS[field]:
            header = normalised.get(synonym)
            if header and header not in taken:
                matched[field] = FieldMatch(field, header, EXACT)
                taken.add(header)
                break

    # Fuzzy, only for what is still missing, and only over headers not used.
    for field in wanted:
        if field in matched:
            continue
        candidates = [
            key for key, header in normalised.items() if header not in taken
        ]
        if not candidates:
            continue
        best: tuple[int, str] | None = None
        for synonym in CANONICAL_FIELDS[field]:
            hit = process.extractOne(
                synonym, candidates, scorer=fuzz.token_set_ratio
            )
            if hit and (best is None or hit[1] > best[0]):
                best = (int(hit[1]), hit[0])
        if best and best[0] >= FUZZY_THRESHOLD:
            header = normalised[best[1]]
            matched[field] = FieldMatch(field, header, FUZZY, best[0])
            taken.add(header)

    return Mapping(kind=kind, headers=tuple(present), matched=matched)


def resolve_row(row: dict, mapping: Mapping) -> dict:
    """Pull a row's canonical fields out using the mapping."""
    resolved: dict[str, object] = {}
    for field in CANONICAL_FIELDS:
        header = mapping.header_for(field)
        resolved[field] = row.get(header) if header else None
    resolved["_row_number"] = row.get("_row_number")
    return resolved


# --- Remembering ----------------------------------------------------------


def save_mapping(
    conn: sqlite3.Connection, kind: SourceKind, mapping: dict[str, str]
) -> None:
    """Store a confirmed mapping for this source kind."""
    today = _dt.date.today()
    for field, header in mapping.items():
        if field not in CANONICAL_FIELDS or not header:
            continue
        conn.execute(
            "INSERT INTO column_mapping (kind, canonical_field, header, confirmed_on) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(kind, canonical_field) DO UPDATE SET "
            "header = excluded.header, confirmed_on = excluded.confirmed_on",
            (kind.value, field, header, today),
        )


def load_mapping(conn: sqlite3.Connection, kind: SourceKind) -> dict[str, str]:
    return {
        row["canonical_field"]: row["header"]
        for row in conn.execute(
            "SELECT canonical_field, header FROM column_mapping WHERE kind = ?",
            (kind.value,),
        )
    }


def forget_mapping(conn: sqlite3.Connection, kind: SourceKind) -> None:
    conn.execute("DELETE FROM column_mapping WHERE kind = ?", (kind.value,))
