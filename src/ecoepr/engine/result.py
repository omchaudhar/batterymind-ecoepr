"""What a rule returns."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

import pandas as pd

from ..enums import Severity
from ..models import ExceptionRecord


@dataclass(slots=True)
class RuleOutput:
    """A frame with the rule's columns added, plus what the rule found wrong.

    Rules annotate rather than filter. A row that R1 could not resolve stays in
    the frame with `sku_id` null, so later rules can still count it and report
    the mass it puts at risk. Dropping bad rows would make the headline figure
    look cleaner and be wrong.
    """

    frame: pd.DataFrame
    exceptions: list[ExceptionRecord] = field(default_factory=list)

    def extend(self, other: "RuleOutput") -> "RuleOutput":
        self.frame = other.frame
        self.exceptions.extend(other.exceptions)
        return self


def blockers(exceptions: list[ExceptionRecord]) -> list[ExceptionRecord]:
    return [e for e in exceptions if e.severity is Severity.BLOCKER]


def total_mass_at_risk(exceptions: list[ExceptionRecord]) -> Decimal:
    """Sum of mass at risk across exceptions.

    Deliberately not deduplicated: the same kilogram can be at risk for two
    independent reasons, and hiding one of them to make the total tidy would
    understate the problem.
    """
    total = Decimal(0)
    for exc in exceptions:
        total += exc.mass_at_risk_kg
    return total
