"""The rule registry.

The PRD requires the rule code to appear in the UI next to every exception, so
a user can look it up. That only works if there is one place holding what each
code means. This is that place: the exceptions list, the resolve queue and the
audit pack all read from here rather than carrying their own copies of the
wording.

Thirteen of the codes below come straight from PRD section 6. The rest are
additions, marked `added=True`. Three are failure modes the PRD's rule text
implies but does not name - a quantity that is not a number, a date that
cannot be read, and a line whose source document was never registered. Each
would otherwise have to be swallowed silently or crash the run, and both of
those are worse than an exception a user can see.

`R4_PORTABLE_OVER_5KG` came from somewhere else: reading the Rules. Rule
3(1)(t) puts a weight in the definition of a portable battery, which makes it
the one category claim checkable against the law itself rather than against a
second source system.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..enums import Severity


@dataclass(frozen=True, slots=True)
class RuleSpec:
    code: str
    rule: str
    severity: Severity | None  # None when the rule decides at runtime
    title: str
    description: str
    suggested_fix: str
    added: bool = False


def _spec(*args, **kwargs) -> RuleSpec:
    return RuleSpec(*args, **kwargs)


RULES: dict[str, RuleSpec] = {
    spec.code: spec
    for spec in (
        # --- R1 SKU resolution -------------------------------------------
        _spec(
            code="R1_UNRESOLVED_SKU",
            rule="R1",
            severity=Severity.BLOCKER,
            title="SKU not recognised",
            description=(
                "The product code written in the source file does not match any "
                "row in the battery master, by exact code, by confirmed alias, or "
                "by normalised spelling. Mass cannot be computed for this line."
            ),
            suggested_fix=(
                "Confirm which master SKU this code refers to. Confirming it "
                "writes an alias, so the same spelling resolves automatically "
                "next quarter."
            ),
        ),
        # --- R2 unit normalisation ---------------------------------------
        _spec(
            code="R2_UNKNOWN_UNIT",
            rule="R2",
            severity=Severity.BLOCKER,
            title="Unit of measure not recognised",
            description=(
                "The line's unit is neither pieces, sets nor kilograms, so the "
                "quantity cannot be converted to a piece count."
            ),
            suggested_fix="Correct the unit in the source file to PCS, SETS or KG.",
        ),
        _spec(
            code="R2_MISSING_SET_SIZE",
            rule="R2",
            severity=Severity.BLOCKER,
            title="Set size unknown",
            description=(
                "The line is quantified in sets, but the battery master does not "
                "record how many pieces are in a set for this SKU."
            ),
            suggested_fix=(
                "Enter pieces per set on the battery master row for this SKU."
            ),
        ),
        _spec(
            code="R2_UNREADABLE_QTY",
            rule="R2",
            severity=Severity.BLOCKER,
            title="Quantity is not a number",
            description=(
                "The quantity cell could not be read as a number, so this line "
                "contributes nothing and its true mass is unknown."
            ),
            suggested_fix="Correct the quantity in the source file.",
            added=True,
        ),
        # --- R3 weight resolution ----------------------------------------
        _spec(
            code="R3_NO_WEIGHT",
            rule="R3",
            severity=Severity.BLOCKER,
            title="No pack weight on the master",
            description=(
                "The battery master has no pack weight for this SKU, so the mass "
                "it placed on the market cannot be computed."
            ),
            suggested_fix=(
                "Weigh one pack and record it, or enter the datasheet weight and "
                "mark the source as DATASHEET."
            ),
        ),
        _spec(
            code="R3_ESTIMATED_WEIGHT",
            rule="R3",
            severity=Severity.WARNING,
            title="Pack weight is an estimate",
            description=(
                "Mass for this SKU rests on an estimated pack weight. The figure "
                "is computable but not defensible under challenge."
            ),
            suggested_fix="Weigh one pack and replace the estimate.",
        ),
        _spec(
            code="R3_STALE_WEIGHT",
            rule="R3",
            severity=Severity.WARNING,
            title="Pack weight not verified recently",
            description=(
                "The pack weight was last verified more than the configured "
                "window before the period end, or was never verified. A weight "
                "carried from a superseded cell-supplier datasheet is the most "
                "common cause of a wrong filing."
            ),
            suggested_fix=(
                "Re-weigh a current production pack and update the verification "
                "date."
            ),
        ),
        # --- R4 category assignment --------------------------------------
        _spec(
            code="R4_NO_CATEGORY",
            rule="R4",
            severity=Severity.BLOCKER,
            title="No BWMR category on the master",
            description=(
                "The battery master does not say which Battery Waste Management "
                "Rules category this SKU falls in, so its mass cannot be placed "
                "in a return line."
            ),
            suggested_fix=(
                "Set the BWMR category to PORTABLE, AUTOMOTIVE, EV or INDUSTRIAL "
                "on the battery master row."
            ),
        ),
        _spec(
            code="R4_PORTABLE_OVER_5KG",
            rule="R4",
            severity=None,  # BLOCKER on a real weight, WARNING on an estimate
            added=True,
            title="Filed as portable, but too heavy to be",
            description=(
                "Rule 3(1)(t) of the Battery Waste Management Rules, 2022 "
                "defines a portable battery as sealed and less than five "
                "kilograms. This SKU is filed as PORTABLE and its pack weighs "
                "five kilograms or more, so either the category or the weight "
                "is wrong. The only one of the four category definitions this "
                "tool can check against the Rules rather than against another "
                "source system."
            ),
            suggested_fix=(
                "Check the pack weight on the battery master against a real "
                "pack. If the weight is right, the SKU is not a portable "
                "battery - recategorise it, most often to INDUSTRIAL."
            ),
        ),
        _spec(
            code="R4_CATEGORY_CONFLICT",
            rule="R4",
            severity=Severity.BLOCKER,
            title="Category differs between sources",
            description=(
                "The same SKU is categorised differently in different source "
                "systems or periods. One of the two figures being filed is wrong."
            ),
            suggested_fix=(
                "Decide the correct category, correct the disagreeing source "
                "system, and re-import."
            ),
        ),
        # --- R5 quantity reconciliation ----------------------------------
        _spec(
            code="R5_QTY_VARIANCE",
            rule="R5",
            severity=None,  # WARNING at or below the threshold, BLOCKER above
            title="Quantities disagree across sources",
            description=(
                "Sales, production and invoice quantities for this SKU do not "
                "agree for the period. Severity depends on the configured "
                "variance threshold."
            ),
            suggested_fix=(
                "Reconcile the disagreeing source systems for this SKU before "
                "filing, or record why the difference is expected."
            ),
        ),
        # --- R7 integrity -------------------------------------------------
        _spec(
            code="R7_DUPLICATE_LINE",
            rule="R7",
            severity=Severity.BLOCKER,
            title="Duplicate line",
            description=(
                "The same invoice number, SKU, quantity and date appear more than "
                "once, which double-counts mass."
            ),
            suggested_fix=(
                "Remove the duplicate from the source file, or confirm the two "
                "lines are genuinely separate and give them distinct invoice "
                "numbers."
            ),
        ),
        _spec(
            code="R7_NONPOSITIVE_QTY",
            rule="R7",
            severity=Severity.WARNING,
            title="Zero or negative quantity",
            description=(
                "A line carries a zero or negative quantity with no matching "
                "credit note."
            ),
            suggested_fix=(
                "Confirm this is a return or correction, and that the matching "
                "credit note is in the source file."
            ),
        ),
        _spec(
            code="R7_OUT_OF_PERIOD",
            rule="R7",
            severity=Severity.INFO,
            title="Line falls outside the run period",
            description=(
                "The line's date is outside the period being reconciled, so it "
                "was excluded from the figure."
            ),
            suggested_fix=(
                "No action needed unless the date itself is wrong in the source "
                "file."
            ),
        ),
        _spec(
            code="R7_ORPHAN_PRODUCTION",
            rule="R7",
            severity=Severity.INFO,
            title="Built but not sold in the period",
            description=(
                "Production records exist for this SKU with no matching sales in "
                "the window. Usually stock in hand, which carries no obligation "
                "until it is placed on the market."
            ),
            suggested_fix=(
                "No action needed if the packs are still in stock. Check that "
                "they were not sold under a different product code."
            ),
        ),
        _spec(
            code="R7_UNREADABLE_DATE",
            rule="R7",
            severity=Severity.BLOCKER,
            title="Date cannot be read",
            description=(
                "The line's date is missing or not a real calendar date, so the "
                "line cannot be placed in a filing period."
            ),
            suggested_fix="Correct the date in the source file.",
            added=True,
        ),
    )
}


def spec(code: str) -> RuleSpec:
    try:
        return RULES[code]
    except KeyError:  # pragma: no cover - a typo in rule code is a bug, not data
        raise KeyError(
            f"unknown rule code {code!r}; add it to engine/registry.py"
        ) from None


def severity_for(code: str, override: Severity | None = None) -> Severity:
    """Registered severity, or the runtime decision for rules that vary."""
    if override is not None:
        return override
    registered = spec(code).severity
    if registered is None:
        raise ValueError(
            f"{code} has a runtime-decided severity; the rule must pass one"
        )
    return registered
