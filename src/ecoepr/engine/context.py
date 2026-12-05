"""Everything a rule is allowed to know.

A rule gets a frame and a `RuleContext`. If a rule needs something that is not
on the context, the loader is extended - the rule does not reach for a
database.
"""

from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass, field
from decimal import Decimal

from ..enums import BwmrCategory, SourceSystem
from ..models import BatteryMaster, SkuAlias

_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def normalise_sku(text: str) -> str:
    """R1's normalised form: case-folded, punctuation stripped, spaces collapsed.

    `LFP-48V/100Ah ` and `lfp 48v 100ah` both normalise to `lfp48v100ah`. This
    is a deterministic transform, not a guess, so a match on it is applied
    silently - unlike a fuzzy match, which is only ever proposed.
    """
    return _NON_ALNUM.sub("", str(text).strip().casefold())


@dataclass(frozen=True, slots=True)
class ReconciliationConfig:
    """Thresholds in force for a run.

    Stored on the run, because the PRD records the 2% in R5 as a guess to be
    set with the first pilot producer. A threshold that lives in config and
    travels with the run can be changed without making last quarter's filing
    irreproducible; a literal buried in a rule cannot.
    """

    #: R5. At or below this, a quantity variance is a WARNING; above it, a BLOCKER.
    qty_variance_threshold: Decimal = Decimal("0.02")

    #: R1. rapidfuzz token_set_ratio score, 0-100, at or above which a
    #: candidate is worth proposing to a human. Never auto-applied.
    fuzzy_threshold: int = 88

    #: R1. How many candidates to put in front of the user per unresolved SKU.
    fuzzy_candidates: int = 3

    #: R3. A verified weight older than this, measured to the period end, is stale.
    stale_weight_months: int = 12

    #: R6. Which source system is authoritative for kilograms placed on market.
    #: Sales, not production: the obligation attaches to what was placed on the
    #: market, and production is a cross-check (R5) plus an orphan check (R7).
    mass_source: SourceSystem = SourceSystem.SALES

    def as_dict(self) -> dict:
        return {
            "qty_variance_threshold": str(self.qty_variance_threshold),
            "fuzzy_threshold": self.fuzzy_threshold,
            "fuzzy_candidates": self.fuzzy_candidates,
            "stale_weight_months": self.stale_weight_months,
            "mass_source": self.mass_source.value,
        }


@dataclass(slots=True)
class RuleContext:
    """Masters, aliases, period and config - resolved once, read many times."""

    period_start: _dt.date
    period_end: _dt.date
    masters: dict[int, BatteryMaster] = field(default_factory=dict)
    aliases: list[SkuAlias] = field(default_factory=list)
    config: ReconciliationConfig = field(default_factory=ReconciliationConfig)

    # Lookups, built in __post_init__.
    by_code: dict[str, BatteryMaster] = field(default_factory=dict, repr=False)
    by_norm: dict[str, list[BatteryMaster]] = field(default_factory=dict, repr=False)
    alias_index: dict[tuple[str, str], int] = field(default_factory=dict, repr=False)
    alias_any: dict[str, int] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        self.rebuild_indexes()

    def rebuild_indexes(self) -> None:
        self.by_code = {m.sku_code: m for m in self.masters.values()}
        self.by_norm = {}
        for master in self.masters.values():
            self.by_norm.setdefault(normalise_sku(master.sku_code), []).append(master)
        self.alias_index = {}
        self.alias_any = {}
        for alias in self.aliases:
            key = normalise_sku(alias.alias_text)
            self.alias_index[(key, alias.source_system.value)] = alias.sku_id
            # An alias confirmed in one source system is evidence for the same
            # spelling in another, but a weaker form of it: consulted only
            # after the system-specific index misses.
            self.alias_any.setdefault(key, alias.sku_id)

    @property
    def as_of(self) -> _dt.date:
        """The date staleness is measured against: the period end, not today.

        Using today's date would mean re-running last year's quarter produced
        different exceptions than it did at filing time, which would destroy
        the audit trail the whole product exists to provide.
        """
        return self.period_end

    def master(self, sku_id: int | None) -> BatteryMaster | None:
        if sku_id is None:
            return None
        return self.masters.get(int(sku_id))

    def category_of(self, sku_id: int | None) -> BwmrCategory | None:
        master = self.master(sku_id)
        return master.bwmr_category if master else None
