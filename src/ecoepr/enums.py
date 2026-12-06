"""Controlled vocabularies.

Every enum here is persisted as its `.value` string, so renaming a member is a
schema change, not a refactor.
"""

from __future__ import annotations

from decimal import Decimal
from enum import Enum


class StrEnum(str, Enum):
    """String-valued enum that round-trips through SQLite as plain text."""

    def __str__(self) -> str:  # pragma: no cover - convenience only
        return self.value


class Chemistry(StrEnum):
    LFP = "LFP"
    NMC = "NMC"
    NCA = "NCA"
    LCO = "LCO"
    LTO = "LTO"
    LEAD_ACID = "LEAD_ACID"
    OTHER = "OTHER"


class BwmrCategory(StrEnum):
    """The four categories the Battery Waste Management Rules file against.

    Verified 2026-12-06 against rule 3(1) of the Battery Waste Management
    Rules, 2022, quoted here so a reader can check the mapping without
    leaving the code. None of the amendments through S.O. 958(E) of
    24 February 2025 touch these four clauses.

    - PORTABLE, rule 3(1)(t) - "Battery that is sealed, less than five
      kilograms, not made for industrial purposes, electric vehicle or to be
      used as an Automotive Battery".
    - AUTOMOTIVE, rule 3(1)(b) - "any Battery used only for automotive
      starter, lighting or ignition power".
    - EV, rule 3(1)(j), "Electric vehicle battery" - "any Battery
      specifically designed to provide traction to hybrid and electric
      vehicles for road transport".
    - INDUSTRIAL, rule 3(1)(r) - "any Battery designed for industrial uses,
      excluding Portable battery, Electric vehicle battery and Automotive
      battery. These may include sealed Battery (excluding potable battery);
      unsealed Battery (excluding automotive Battery) and energy storage
      system Battery".

    Note what PORTABLE gives us that the others do not: a weight test. A
    sealed pack of five kilograms or more is not a portable battery, and the
    battery master already records pack weight, so that is checkable. The
    engine does not check it yet.

    Source: S.O. 3984(E) of 22 August 2022, gazette text at
    https://thc.nic.in/Central%20Governmental%20Rules/Battery%20Waste%20Management%20Rules,%202022.pdf
    """

    PORTABLE = "PORTABLE"
    AUTOMOTIVE = "AUTOMOTIVE"
    EV = "EV"
    INDUSTRIAL = "INDUSTRIAL"


#: Rule 3(1)(t): a portable battery is "less than five kilograms", so five
#: kilograms exactly is already not portable. It lives here rather than in the
#: rule that enforces it because the battery master screen tests the same
#: thing, and two copies of a number from the Rules is one copy too many.
#: Deliberately not configurable: this is the definition, not our policy.
PORTABLE_MAX_KG = Decimal("5")


class WeightSource(StrEnum):
    WEIGHED = "WEIGHED"
    DATASHEET = "DATASHEET"
    ESTIMATED = "ESTIMATED"


class Unit(StrEnum):
    PCS = "PCS"
    SETS = "SETS"
    KG = "KG"


class SourceKind(StrEnum):
    SALES_EXPORT = "SALES_EXPORT"
    BUILD_SHEET = "BUILD_SHEET"
    INVOICE = "INVOICE"
    DATASHEET = "DATASHEET"
    OTHER = "OTHER"


class SourceSystem(StrEnum):
    SALES = "SALES"
    PRODUCTION = "PRODUCTION"
    INVOICE = "INVOICE"


class Severity(StrEnum):
    BLOCKER = "BLOCKER"
    WARNING = "WARNING"
    INFO = "INFO"


class Confidence(StrEnum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class RunStatus(StrEnum):
    DRAFT = "DRAFT"
    FINAL = "FINAL"


class ExceptionStatus(StrEnum):
    OPEN = "OPEN"
    RESOLVED = "RESOLVED"
    ACCEPTED = "ACCEPTED"


# --- Orderings -------------------------------------------------------------

#: R8 ranks blockers above warnings above info. Lower sorts first.
SEVERITY_ORDER: dict[Severity, int] = {
    Severity.BLOCKER: 0,
    Severity.WARNING: 1,
    Severity.INFO: 2,
}

#: R3 weight precedence: a weighed pack beats a datasheet, which beats a guess.
WEIGHT_SOURCE_PRECEDENCE: dict[WeightSource, int] = {
    WeightSource.WEIGHED: 0,
    WeightSource.DATASHEET: 1,
    WeightSource.ESTIMATED: 2,
}

#: R6 confidence. Worst contributing weight wins, so higher sorts worse.
CONFIDENCE_RANK: dict[Confidence, int] = {
    Confidence.HIGH: 0,
    Confidence.MEDIUM: 1,
    Confidence.LOW: 2,
}
