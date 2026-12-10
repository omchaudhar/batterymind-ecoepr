"""Geometry for the figures on the result screens.

Kept out of the templates because it is arithmetic, and arithmetic in a Jinja
expression is arithmetic nobody tests.

Two rules this module exists to enforce:

- **Widths sum to exactly 100.** Rounding each share independently leaves a
  segmented bar 99.9% or 100.1% wide, which shows up as a sliver of track at
  the end or a segment clipped off it. Largest-remainder apportionment puts
  the rounding loss on the segments best able to absorb it.
- **The share shown and the width drawn are different numbers.** `percent` is
  the honest share, for the label. `width` is the layout figure, nudged by at
  most a hundredth so the row adds up. They are never swapped: a label must
  not say 12.35% because a pixel calculation needed 12.34%.

Floats are fine here and only here - this is pixel geometry, never a figure
anyone files. The mass itself stays Decimal all the way to the label.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal

#: Segments narrower than this cannot hold a readable label inside them.
#: They keep their slice of the bar and get their name underneath instead.
#: The default suits short labels - category names are one word. A caller
#: with longer ones passes its own: an SKU code is sixteen characters, and at
#: 7% of a bar it is cut off mid-code, which reads as a different SKU.
LABEL_MIN_PERCENT = Decimal("7")

#: Two decimal places of width is under a pixel on any screen this runs on,
#: and keeps the apportionment arithmetic in integers.
_SCALE = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class Segment:
    """One slice of a part-to-whole bar."""

    label: str
    value: Decimal
    #: True share of the total, for the label.
    percent: Decimal
    #: Layout width. These sum to exactly 100 across a strip.
    width: Decimal
    #: Drawn with a hatch, because the number behind it is not solid.
    uncertain: bool = False
    #: Width below which this segment's label goes underneath the bar.
    label_min: Decimal = LABEL_MIN_PERCENT

    @property
    def labelled_inside(self) -> bool:
        return self.width >= self.label_min


def strip(
    parts: Sequence[tuple[str, Decimal, bool]],
    total: Decimal | None = None,
    label_min: Decimal = LABEL_MIN_PERCENT,
) -> list[Segment]:
    """Lay out a part-to-whole bar from (label, value, uncertain) triples.

    `total` defaults to the sum of the parts. Passing it explicitly matters
    when the parts are a subset and the bar should still be read against the
    whole - the segments then leave the remainder as bare track.
    """
    parts = [(label, value, flag) for label, value, flag in parts if value > 0]
    if not parts:
        return []

    whole = sum((value for _, value, _ in parts), Decimal(0)) if total is None else total
    if whole <= 0:
        return []

    # Floor every width, then hand the remaining hundredths back to whoever
    # lost the most in the flooring. Any other tie-break would be arbitrary,
    # so ties fall to the larger segment, then to document order.
    floors: list[Decimal] = []
    remainders: list[tuple[Decimal, Decimal, int]] = []
    for index, (_, value, _) in enumerate(parts):
        exact = value * 100 / whole
        floor = exact.quantize(_SCALE, rounding=ROUND_DOWN)
        floors.append(floor)
        remainders.append((exact - floor, value, index))

    budget = (Decimal(100) - sum(floors)) / _SCALE
    spare = int(budget.quantize(Decimal(1), rounding=ROUND_DOWN))
    if total is None and spare > 0:
        for _, _, index in sorted(remainders, key=lambda r: (-r[0], -r[1], r[2]))[:spare]:
            floors[index] += _SCALE

    return [
        Segment(
            label=label,
            value=value,
            percent=(value * 100 / whole).quantize(Decimal("0.1")),
            width=floors[index],
            uncertain=flag,
            label_min=label_min,
        )
        for index, (label, value, flag) in enumerate(parts)
    ]


def magnitudes(values: Sequence[Decimal]) -> list[Decimal]:
    """Bar widths for a ranked list, each against the largest in the list.

    Used for exception masses, which must NOT be drawn against the quarter
    total: `total_mass_at_risk` is deliberately not deduplicated, so the same
    kilogram can appear in two exceptions and the shares would sum past 100.
    Scaling to the largest exception claims only what it can support - this
    one is a third of that one.
    """
    if not values:
        return []
    largest = max(values)
    if largest <= 0:
        return [Decimal(0) for _ in values]
    return [
        (value * 100 / largest).quantize(_SCALE) if value > 0 else Decimal(0)
        for value in values
    ]
