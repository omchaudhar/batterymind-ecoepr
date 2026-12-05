"""R1 - SKU resolution.

Exact code, then confirmed alias, then normalised spelling, then fuzzy.

The important line in the PRD: *a fuzzy match is never applied silently.* Two
separate interviewees volunteered the same physical pack sold under two product
codes as a real and recurring problem, which is exactly the situation where a
confident-looking automatic match quietly moves mass between categories. So
fuzzy matching here only ever produces a **proposal**, attached to a BLOCKER,
for a human to confirm. Confirmation writes an alias, and the spelling resolves
by itself next quarter.

An ambiguous normalised match - two master SKUs whose codes normalise to the
same string - is also left unresolved rather than resolved to the first hit.
"""

from __future__ import annotations

import pandas as pd
from rapidfuzz import fuzz, process

from ..enums import Severity, SourceSystem
from ..models import ExceptionRecord
from ._support import estimated_mass, ref_block
from .context import RuleContext, normalise_sku
from .frames import require_columns
from .registry import spec
from .result import RuleOutput

EXACT = "EXACT"
ALIAS = "ALIAS"
ALIAS_OTHER_SYSTEM = "ALIAS_OTHER_SYSTEM"
NORMALISED = "NORMALISED"
UNRESOLVED = "UNRESOLVED"

#: Resolution methods that produced a usable sku_id.
RESOLVED_METHODS = frozenset({EXACT, ALIAS, ALIAS_OTHER_SYSTEM, NORMALISED})


def resolve_one(
    sku_text: object, source_system: object, ctx: RuleContext
) -> tuple[int | None, str]:
    """Resolve a single raw product code. Deterministic, no fuzzy."""
    raw = str(sku_text).strip() if sku_text is not None else ""
    if not raw:
        return None, UNRESOLVED

    master = ctx.by_code.get(raw)
    if master is not None:
        return master.sku_id, EXACT

    key = normalise_sku(raw)
    system = (
        source_system.value
        if isinstance(source_system, SourceSystem)
        else str(source_system)
    )

    sku_id = ctx.alias_index.get((key, system))
    if sku_id is not None:
        return int(sku_id), ALIAS

    sku_id = ctx.alias_any.get(key)
    if sku_id is not None:
        return int(sku_id), ALIAS_OTHER_SYSTEM

    candidates = ctx.by_norm.get(key) or []
    if len(candidates) == 1:
        return candidates[0].sku_id, NORMALISED
    # Two masters normalising to the same string is a master-data problem.
    # Picking one would be a guess dressed as a resolution.
    return None, UNRESOLVED


def propose_candidates(sku_text: str, ctx: RuleContext) -> list[dict]:
    """Ranked fuzzy candidates for an unresolved code. Proposals only."""
    choices: dict[str, int] = {}
    for master in ctx.masters.values():
        choices.setdefault(normalise_sku(master.sku_code), master.sku_id)
    for alias in ctx.aliases:
        choices.setdefault(normalise_sku(alias.alias_text), alias.sku_id)
    if not choices:
        return []

    key = normalise_sku(sku_text)
    if not key:
        return []

    hits = process.extract(
        key,
        list(choices.keys()),
        scorer=fuzz.token_set_ratio,
        limit=max(ctx.config.fuzzy_candidates, 1),
    )
    proposals: list[dict] = []
    for matched_key, score, _ in hits:
        if score < ctx.config.fuzzy_threshold:
            continue
        sku_id = choices[matched_key]
        master = ctx.master(sku_id)
        proposals.append(
            {
                "sku_id": sku_id,
                "sku_code": master.sku_code if master else None,
                "description": master.description if master else None,
                "score": int(score),
            }
        )
    return proposals


def r1_resolve_skus(frame: pd.DataFrame, ctx: RuleContext) -> RuleOutput:
    require_columns(frame, "sku_text", "source_system", "in_period")
    frame = frame.copy()

    resolved: list[int | None] = []
    methods: list[str] = []
    for _, row in frame.iterrows():
        sku_id, method = resolve_one(row["sku_text"], row["source_system"], ctx)
        resolved.append(sku_id)
        methods.append(method)
    frame["sku_id"] = pd.Series(resolved, index=frame.index, dtype=object)
    frame["resolution_method"] = pd.Series(methods, index=frame.index, dtype=object)

    exceptions = _unresolved_exceptions(frame, ctx)
    return RuleOutput(frame=frame, exceptions=exceptions)


def _unresolved_exceptions(
    frame: pd.DataFrame, ctx: RuleContext
) -> list[ExceptionRecord]:
    """One exception per distinct unwritten spelling, not per line.

    A 400-line export with one unknown product code is one decision for the
    user, not 400. The refs carry every affected line so nothing is lost.
    """
    unresolved = frame[frame["resolution_method"] == UNRESOLVED]
    if unresolved.empty:
        return []

    rule = spec("R1_UNRESOLVED_SKU")
    exceptions: list[ExceptionRecord] = []

    for sku_text, rows in unresolved.groupby("sku_text", sort=True, dropna=False):
        in_period = rows[rows["in_period"] == True]  # noqa: E712
        risk_rows = in_period[in_period["source_system"] == ctx.config.mass_source]
        if risk_rows.empty:
            risk_rows = in_period if not in_period.empty else rows

        mass, estimated = estimated_mass(ctx, risk_rows)
        candidates = propose_candidates(str(sku_text), ctx)

        refs = ref_block(rows)
        refs["sku_text"] = str(sku_text)
        refs["candidates"] = candidates
        if estimated:
            # The code is unknown, so its weight is unknown. This figure exists
            # to rank the exception, not to be filed.
            refs["mass_at_risk_estimated"] = True

        if candidates:
            best = candidates[0]
            fix = (
                f"Closest master SKU is {best['sku_code']} "
                f"(similarity {best['score']}). Confirm or reject it; "
                "confirming writes an alias so this spelling resolves next time."
            )
        else:
            fix = rule.suggested_fix

        exceptions.append(
            ExceptionRecord(
                rule_code=rule.code,
                severity=Severity.BLOCKER,
                message=(
                    f'Product code "{sku_text}" on {refs["line_count"]} line(s) '
                    "does not match the battery master."
                ),
                mass_at_risk_kg=mass,
                affected_refs=refs,
                suggested_fix=fix,
            )
        )
    return exceptions


def propose_aliases(frame: pd.DataFrame, ctx: RuleContext) -> list[dict]:
    """The resolve queue, for the phase-3 UI.

    Exposed here so the queue and the engine cannot drift apart: both read the
    same resolution order and the same candidate ranking.
    """
    unresolved = frame[frame["resolution_method"] == UNRESOLVED]
    queue: list[dict] = []
    for sku_text, rows in unresolved.groupby("sku_text", sort=True, dropna=False):
        systems = sorted(
            {
                s.value if isinstance(s, SourceSystem) else str(s)
                for s in rows["source_system"].tolist()
            }
        )
        queue.append(
            {
                "sku_text": str(sku_text),
                "line_count": int(len(rows)),
                "source_systems": systems,
                "candidates": propose_candidates(str(sku_text), ctx),
            }
        )
    queue.sort(key=lambda item: (-item["line_count"], item["sku_text"]))
    return queue
