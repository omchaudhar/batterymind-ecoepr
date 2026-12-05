"""Decimal arithmetic for quantities and mass.

Mass is money here: a 2% variance threshold on a tonnage figure must not be
decided by binary float noise, and a producer who cannot reproduce last
quarter's number to the gram has no audit trail. So every quantity and every
kilogram in this package is a `decimal.Decimal`, and `float` is treated as a
lossy input format to be converted at the boundary and never computed with.

The prior TypeScript implementation of this product reached the same
conclusion by a different route and moved its whole domain to integer grams.
We keep the PRD's kilogram field names and use Decimal instead.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Iterable

from .enums import Unit

#: Kilograms are carried to three decimal places, i.e. to the gram.
KG_PLACES = Decimal("0.001")

#: Piece counts are whole things, but SETS expansion can produce fractions in
#: bad data, so we keep the type open and quantize only for display.
QTY_PLACES = Decimal("0.0001")

ZERO = Decimal(0)


class QuantityError(ValueError):
    """Raised when a value cannot be read as a number at all."""


def D(value: object) -> Decimal:
    """Coerce to Decimal without going through binary float.

    Floats are converted via `repr` so that 0.1 becomes Decimal("0.1") rather
    than the 55-bit binary expansion. Blank and None are rejected loudly - a
    missing quantity is a data problem for a rule to report, not a silent zero.
    """
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):  # bool is an int subclass; never meant as a number here
        raise QuantityError(f"refusing to read boolean {value!r} as a number")
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(repr(value))
    if value is None:
        raise QuantityError("missing number")
    text = str(value).strip()
    if not text:
        raise QuantityError("missing number")
    # Indian exports frequently carry thousands separators and stray currency.
    text = text.replace(",", "").replace("₹", "").strip()
    try:
        return Decimal(text)
    except InvalidOperation as exc:
        raise QuantityError(f"not a number: {value!r}") from exc


def try_D(value: object) -> Decimal | None:
    """Decimal, or None when the value is unreadable. For tolerant parsing."""
    try:
        return D(value)
    except QuantityError:
        return None


def kg(value: object) -> Decimal:
    """Coerce to Decimal and quantize to the gram."""
    return D(value).quantize(KG_PLACES, rounding=ROUND_HALF_UP)


def dsum(values: Iterable[object]) -> Decimal:
    """Sum an iterable as Decimal, starting from an exact zero.

    Used instead of `Series.sum()` so pandas never sees an opportunity to
    promote an object column of Decimals to float64.
    """
    total = ZERO
    for v in values:
        if v is None:
            continue
        total += D(v)
    return total


def variance_fraction(a: Decimal, b: Decimal) -> Decimal | None:
    """Relative gap between two quantities, against the larger magnitude.

    Returns None when both sides are zero, where "variance" has no meaning.
    Measuring against the larger side keeps the figure symmetric: 100 vs 103
    and 103 vs 100 both read as the same variance.
    """
    base = max(abs(a), abs(b))
    if base == ZERO:
        return None
    return (abs(a - b) / base).quantize(Decimal("0.000001"))


def to_pieces(
    quantity: Decimal,
    unit: Unit,
    pieces_per_set: Decimal | None,
) -> tuple[Decimal | None, Decimal | None, str | None]:
    """R2 unit normalisation, as a pure function.

    Returns `(pieces, direct_mass_kg, error_code)`.

    `KG` lines carry mass directly and must bypass weight resolution entirely -
    they are returned as `direct_mass_kg` with no piece count, rather than being
    given a synthetic piece count that R3 would then multiply by a pack weight.
    """
    if unit is Unit.PCS:
        return quantity, None, None
    if unit is Unit.SETS:
        if pieces_per_set is None or pieces_per_set <= ZERO:
            return None, None, "R2_MISSING_SET_SIZE"
        return quantity * pieces_per_set, None, None
    if unit is Unit.KG:
        return None, kg(quantity), None
    return None, None, "R2_UNKNOWN_UNIT"


def parse_unit(value: object) -> Unit | None:
    """Read a unit of measure from whatever the source system wrote.

    Returns None for anything unrecognised, which R2 reports as
    `R2_UNKNOWN_UNIT` rather than guessing.
    """
    if isinstance(value, Unit):
        return value
    if value is None:
        return None
    text = str(value).strip().upper().rstrip(".")
    if not text:
        return None
    aliases = {
        "PCS": Unit.PCS,
        "PC": Unit.PCS,
        "PIECE": Unit.PCS,
        "PIECES": Unit.PCS,
        "NOS": Unit.PCS,
        "NO": Unit.PCS,
        "UNIT": Unit.PCS,
        "UNITS": Unit.PCS,
        "EA": Unit.PCS,
        "SET": Unit.SETS,
        "SETS": Unit.SETS,
        "KG": Unit.KG,
        "KGS": Unit.KG,
        "KILOGRAM": Unit.KG,
        "KILOGRAMS": Unit.KG,
    }
    return aliases.get(text)


def fmt_kg(value: Decimal | None) -> str:
    """Three decimal places, for messages and reports."""
    if value is None:
        return "-"
    return f"{kg(value):,.3f} kg"
