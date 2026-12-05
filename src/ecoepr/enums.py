"""Controlled vocabularies.

Every enum here is persisted as its `.value` string, so renaming a member is a
schema change, not a refactor.
"""

from __future__ import annotations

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

    Taken as given from the PRD. Confirm against the CPCB Guidance Manual for
    Producers before the audit pack ships (PRD section 12, open question 4).
    """

    PORTABLE = "PORTABLE"
    AUTOMOTIVE = "AUTOMOTIVE"
    EV = "EV"
    INDUSTRIAL = "INDUSTRIAL"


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
