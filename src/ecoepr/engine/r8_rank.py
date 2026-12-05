"""R8 - exception ranking.

"The user must see the biggest problem first, not the first problem
alphabetically." Blockers above warnings above info, then mass at risk
descending.

The tail of the sort key is `(rule_code, message)`, which is not cosmetic: two
exceptions with the same severity and the same mass at risk must come out in
the same order on every run, or the audit pack changes between identical runs
and the reproducibility claim is dead.
"""

from __future__ import annotations

from ..enums import SEVERITY_ORDER, Severity
from ..models import ExceptionRecord


def sort_key(exc: ExceptionRecord) -> tuple:
    return (
        SEVERITY_ORDER[exc.severity],
        -exc.mass_at_risk_kg,
        exc.rule_code,
        exc.message,
    )


def r8_rank(exceptions: list[ExceptionRecord]) -> list[ExceptionRecord]:
    """Order the list and stamp `rank_index`, so the order is persisted."""
    ordered = sorted(exceptions, key=sort_key)
    for index, exc in enumerate(ordered):
        exc.rank_index = index
    return ordered


def summarise(exceptions: list[ExceptionRecord]) -> dict[str, int]:
    counts = {severity.value: 0 for severity in Severity}
    for exc in exceptions:
        counts[exc.severity.value] += 1
    return counts
