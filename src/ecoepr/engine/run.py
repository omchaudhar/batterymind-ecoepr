"""The orchestrator: R1 through R8, in order, with nothing in between.

Rule order is not arbitrary and is asserted by `require_columns` in each rule:

    r7_dates -> R1 -> R2 -> R3 -> R4 -> R5 -> R6 -> r7_integrity -> R8

Dates come first because nothing can be assigned to a filing period until they
are read. The rest follows the dependency chain - a piece count needs a
resolved SKU, a weight needs a piece count, a mass needs a weight - and the
remaining integrity checks come last because duplicates and orphans can only be
judged once quantities are resolved.

`input_digest` is a sha256 over the input documents' own content hashes plus
the config and the method version. Two runs with the same digest must produce
the same figure; `test_determinism` holds us to it.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
from dataclasses import dataclass, field

import pandas as pd

from .. import METHOD_VERSION
from ..dates import parse_period, period_label, quarter_bounds
from ..db import dumps
from ..enums import RunStatus, Severity
from ..models import CategoryResult, ExceptionRecord, ReconciliationRun, SourceDocument
from .context import ReconciliationConfig, RuleContext
from .r1_sku import r1_resolve_skus
from .r2_units import r2_normalise_units
from .r3_weight import r3_resolve_weights
from .r4_category import r4_assign_categories
from .r5_quantity import r5_reconcile_quantities
from .r6_mass import build_category_results, r6_compute_mass
from .r7_integrity import r7_dates, r7_integrity
from .r8_rank import r8_rank, summarise
from .result import RuleOutput


@dataclass(slots=True)
class ReconciliationResult:
    run: ReconciliationRun
    categories: list[CategoryResult]
    exceptions: list[ExceptionRecord]
    frame: pd.DataFrame = field(repr=False)

    @property
    def blockers(self) -> list[ExceptionRecord]:
        return [e for e in self.exceptions if e.severity is Severity.BLOCKER]

    @property
    def codes(self) -> set[str]:
        return {e.rule_code for e in self.exceptions}

    def mass_by_category(self) -> dict[str, object]:
        return {c.bwmr_category.value: c.total_mass_kg for c in self.categories}

    def summary(self) -> dict:
        return {
            "period": period_label(self.run.financial_year, self.run.quarter),
            "method_version": self.run.method_version,
            "input_digest": self.run.input_digest,
            "categories": {
                c.bwmr_category.value: {
                    "total_mass_kg": str(c.total_mass_kg),
                    "unit_count": str(c.unit_count),
                    "confidence": c.confidence.value,
                }
                for c in self.categories
            },
            "exceptions": summarise(self.exceptions),
        }


def input_digest(
    documents: list[SourceDocument],
    config: ReconciliationConfig,
    method_version: str = METHOD_VERSION,
) -> str:
    """Content hash of everything that can change the answer."""
    digest = hashlib.sha256()
    digest.update(method_version.encode())
    digest.update(dumps(config.as_dict()).encode())
    for sha in sorted(doc.sha256 for doc in documents):
        digest.update(sha.encode())
    return digest.hexdigest()


def reconcile(
    frame: pd.DataFrame,
    period: str | tuple[int, int],
    documents: list[SourceDocument] | None = None,
    config: ReconciliationConfig | None = None,
    masters: dict | None = None,
    aliases: list | None = None,
    ctx: RuleContext | None = None,
    status: RunStatus = RunStatus.DRAFT,
    now: _dt.datetime | None = None,
) -> ReconciliationResult:
    """Run the engine over a frame. No I/O; pass a context or its parts."""
    financial_year, quarter = (
        parse_period(period) if isinstance(period, str) else period
    )
    period_start, period_end = quarter_bounds(financial_year, quarter)

    if ctx is None:
        ctx = RuleContext(
            period_start=period_start,
            period_end=period_end,
            masters=masters or {},
            aliases=aliases or [],
            config=config or ReconciliationConfig(),
        )

    documents = documents or []

    output = RuleOutput(frame=frame)
    output.extend(r7_dates(output.frame, ctx))
    output.extend(r1_resolve_skus(output.frame, ctx))
    output.extend(r2_normalise_units(output.frame, ctx))
    output.extend(r3_resolve_weights(output.frame, ctx))
    output.extend(r4_assign_categories(output.frame, ctx))
    output.extend(r5_reconcile_quantities(output.frame, ctx))
    output.extend(r6_compute_mass(output.frame, ctx))
    output.extend(r7_integrity(output.frame, ctx))

    categories = build_category_results(output.frame, ctx)
    exceptions = r8_rank(output.exceptions)

    run = ReconciliationRun(
        run_id=None,
        period_start=period_start,
        period_end=period_end,
        financial_year=financial_year,
        quarter=quarter,
        created_at=now or _dt.datetime.now(),
        input_doc_ids=[d.doc_id for d in documents if d.doc_id is not None],
        input_digest=input_digest(documents, ctx.config),
        config=ctx.config.as_dict(),
        status=status,
        method_version=METHOD_VERSION,
    )

    return ReconciliationResult(
        run=run, categories=categories, exceptions=exceptions, frame=output.frame
    )


# --- CLI -------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    """Run the engine over a fixture or import directory and print the figure."""
    import argparse
    import json
    from pathlib import Path

    from ..db import connect
    from ..ingest.fixture import load_directory
    from ..ingest.loaders import build_context, build_frame

    parser = argparse.ArgumentParser(
        prog="python -m ecoepr.engine.run",
        description="Reconcile a quarter headless and print the result.",
    )
    parser.add_argument("--input", required=True, help="directory of source files")
    parser.add_argument("--period", required=True, help="e.g. 2026Q2")
    parser.add_argument("--db", default=":memory:", help="SQLite file (default in-memory)")
    parser.add_argument(
        "--json", action="store_true", help="print the summary as JSON only"
    )
    args = parser.parse_args(argv)

    conn = connect(args.db)
    documents = load_directory(conn, Path(args.input))
    frame = build_frame(conn)
    ctx = build_context(conn, args.period)
    result = reconcile(frame, args.period, documents=documents, ctx=ctx)

    if args.json:
        print(json.dumps(result.summary(), indent=2))
        return 0

    print(f"Period      {period_label(result.run.financial_year, result.run.quarter)}")
    print(f"Method      {result.run.method_version}")
    print(f"Digest      {result.run.input_digest[:16]}...")
    print(f"Documents   {len(documents)}")
    print()
    print("Kilograms placed on market")
    if not result.categories:
        print("  (nothing computable)")
    for category in result.categories:
        print(
            f"  {category.bwmr_category.value:<11} "
            f"{category.total_mass_kg:>14,.3f} kg  "
            f"{category.unit_count:>8} units  "
            f"{category.confidence.value}"
        )
    print()
    counts = summarise(result.exceptions)
    print(
        f"Exceptions  {counts['BLOCKER']} blocker, "
        f"{counts['WARNING']} warning, {counts['INFO']} info"
    )
    for exc in result.exceptions[:20]:
        print(
            f"  [{exc.severity.value:<7}] {exc.rule_code:<22} "
            f"{exc.mass_at_risk_kg:>12,.3f} kg  {exc.message}"
        )
    if len(result.exceptions) > 20:
        print(f"  ... and {len(result.exceptions) - 20} more")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
