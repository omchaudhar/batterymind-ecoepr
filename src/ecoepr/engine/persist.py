"""Saving a run, and loading one back.

The only module in `engine/` that touches the database, deliberately kept
apart from the rules so they stay pure.

One thing here is more than plumbing. A re-run creates new `exception` rows,
so without a stable identity every "resolved, and here is why" note a user
wrote would vanish the moment they fixed one file and re-imported. Nobody
would write a second note after losing the first. So each exception carries a
`fingerprint` - a hash of its rule code plus whatever identifies the thing it
is about - and a new run copies the status and note forward from the most
recent earlier run that had the same fingerprint.
"""

from __future__ import annotations

import hashlib
import sqlite3
from decimal import Decimal

from ..db import dumps, loads
from ..enums import (
    BwmrCategory,
    Confidence,
    ExceptionStatus,
    RunStatus,
    Severity,
)
from ..models import CategoryResult, ExceptionRecord, ReconciliationRun

#: Keys in `affected_refs` that identify what an exception is about, in the
#: order they are tried. Line keys are the last resort because they change
#: when a file is re-exported with different row ordering.
_IDENTITY_KEYS = (
    "sku_id",
    "sku_code",
    "sku_text",
    "invoice_no",
    "unit_raw",
)


def fingerprint(exc: ExceptionRecord) -> str:
    """Stable identity for an exception across runs."""
    parts = [exc.rule_code]
    refs = exc.affected_refs or {}
    for key in _IDENTITY_KEYS:
        value = refs.get(key)
        if value is not None:
            parts.append(f"{key}={value}")
    if len(parts) == 1:
        # Nothing identifying: fall back to the lines themselves, sorted so
        # row order in the source file does not change the identity.
        keys = refs.get("line_keys") or []
        parts.append("lines=" + ",".join(sorted(str(k) for k in keys)))
    digest = hashlib.sha256("|".join(parts).encode()).hexdigest()
    return digest[:32]


def save_run(conn: sqlite3.Connection, result) -> int:
    """Persist a `ReconciliationResult` and return its run id."""
    run = result.run
    cursor = conn.execute(
        """
        INSERT INTO reconciliation_run (
            period_start, period_end, financial_year, quarter, created_at,
            input_doc_ids, input_digest, config, status, method_version
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run.period_start,
            run.period_end,
            run.financial_year,
            run.quarter,
            run.created_at,
            dumps(run.input_doc_ids),
            run.input_digest,
            dumps(run.config),
            run.status.value,
            run.method_version,
        ),
    )
    run_id = int(cursor.lastrowid)

    for category in result.categories:
        conn.execute(
            """
            INSERT INTO category_result (
                run_id, bwmr_category, total_mass_kg, unit_count, confidence,
                derivation
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                category.bwmr_category.value,
                category.total_mass_kg,
                category.unit_count,
                category.confidence.value,
                dumps(category.derivation),
            ),
        )

    carried = _previous_resolutions(conn, run_id)
    for exc in result.exceptions:
        mark = fingerprint(exc)
        status, note = carried.get(mark, (ExceptionStatus.OPEN, None))
        conn.execute(
            """
            INSERT INTO exception (
                run_id, rule_code, severity, mass_at_risk_kg, affected_refs,
                message, suggested_fix, status, resolution_note, fingerprint,
                rank_index
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                exc.rule_code,
                exc.severity.value,
                exc.mass_at_risk_kg,
                dumps(exc.affected_refs),
                exc.message,
                exc.suggested_fix,
                status.value,
                note,
                mark,
                exc.rank_index,
            ),
        )
    return run_id


def _previous_resolutions(
    conn: sqlite3.Connection, new_run_id: int
) -> dict[str, tuple[ExceptionStatus, str | None]]:
    """Fingerprint -> (status, note) from the most recent earlier run.

    Only non-OPEN statuses are carried: an exception the user never looked at
    should arrive OPEN again, not inherit a stale silence.
    """
    row = conn.execute(
        "SELECT run_id FROM reconciliation_run WHERE run_id < ? "
        "ORDER BY run_id DESC LIMIT 1",
        (new_run_id,),
    ).fetchone()
    if row is None:
        return {}

    carried: dict[str, tuple[ExceptionStatus, str | None]] = {}
    for exc in conn.execute(
        "SELECT fingerprint, status, resolution_note FROM exception "
        "WHERE run_id = ? AND status != 'OPEN' AND fingerprint IS NOT NULL",
        (int(row["run_id"]),),
    ):
        carried[exc["fingerprint"]] = (
            ExceptionStatus(exc["status"]),
            exc["resolution_note"],
        )
    return carried


# --- Reading back ---------------------------------------------------------


def list_runs(conn: sqlite3.Connection, limit: int = 50) -> list[dict]:
    """Runs, newest first, with a count of what each one found."""
    rows = conn.execute(
        """
        SELECT r.*,
               (SELECT COUNT(*) FROM exception e
                 WHERE e.run_id = r.run_id AND e.severity = 'BLOCKER'
                   AND e.status = 'OPEN') AS open_blockers,
               (SELECT COUNT(*) FROM exception e WHERE e.run_id = r.run_id)
                 AS exception_count,
               (SELECT COALESCE(SUM(total_mass_kg), 0) FROM category_result c
                 WHERE c.run_id = r.run_id) AS total_mass_kg
        FROM reconciliation_run r
        ORDER BY r.run_id DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [_run_summary(row) for row in rows]


def _run_summary(row: sqlite3.Row) -> dict:
    return {
        "run_id": int(row["run_id"]),
        "period_start": row["period_start"],
        "period_end": row["period_end"],
        "financial_year": int(row["financial_year"]),
        "quarter": int(row["quarter"]),
        "created_at": row["created_at"],
        "input_doc_ids": loads(row["input_doc_ids"]) or [],
        "input_digest": row["input_digest"],
        "config": loads(row["config"]) or {},
        "status": RunStatus(row["status"]),
        "method_version": row["method_version"],
        "open_blockers": int(row["open_blockers"] or 0),
        "exception_count": int(row["exception_count"] or 0),
        "total_mass_kg": Decimal(str(row["total_mass_kg"] or 0)),
    }


def get_run(conn: sqlite3.Connection, run_id: int) -> dict | None:
    row = conn.execute(
        """
        SELECT r.*,
               (SELECT COUNT(*) FROM exception e
                 WHERE e.run_id = r.run_id AND e.severity = 'BLOCKER'
                   AND e.status = 'OPEN') AS open_blockers,
               (SELECT COUNT(*) FROM exception e WHERE e.run_id = r.run_id)
                 AS exception_count,
               (SELECT COALESCE(SUM(total_mass_kg), 0) FROM category_result c
                 WHERE c.run_id = r.run_id) AS total_mass_kg
        FROM reconciliation_run r WHERE r.run_id = ?
        """,
        (run_id,),
    ).fetchone()
    return _run_summary(row) if row else None


def latest_run(conn: sqlite3.Connection) -> dict | None:
    runs = list_runs(conn, limit=1)
    return runs[0] if runs else None


def get_categories(conn: sqlite3.Connection, run_id: int) -> list[CategoryResult]:
    return [
        CategoryResult(
            bwmr_category=BwmrCategory(row["bwmr_category"]),
            total_mass_kg=row["total_mass_kg"],
            unit_count=row["unit_count"],
            confidence=Confidence(row["confidence"]),
            derivation=loads(row["derivation"]) or {},
        )
        for row in conn.execute(
            "SELECT * FROM category_result WHERE run_id = ? ORDER BY bwmr_category",
            (run_id,),
        )
    ]


def get_category(
    conn: sqlite3.Connection, run_id: int, category: str
) -> CategoryResult | None:
    for result in get_categories(conn, run_id):
        if result.bwmr_category.value == category:
            return result
    return None


def get_exceptions(
    conn: sqlite3.Connection,
    run_id: int,
    status: str | None = None,
) -> list[ExceptionRecord]:
    """Exceptions in R8 order, as persisted."""
    sql = "SELECT * FROM exception WHERE run_id = ?"
    params: list = [run_id]
    if status:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY rank_index"

    return [
        ExceptionRecord(
            exception_id=int(row["exception_id"]),
            rule_code=row["rule_code"],
            severity=Severity(row["severity"]),
            mass_at_risk_kg=row["mass_at_risk_kg"],
            affected_refs=loads(row["affected_refs"]) or {},
            message=row["message"],
            suggested_fix=row["suggested_fix"],
            status=ExceptionStatus(row["status"]),
            resolution_note=row["resolution_note"],
            rank_index=int(row["rank_index"]),
        )
        for row in conn.execute(sql, params)
    ]


def set_exception_status(
    conn: sqlite3.Connection,
    exception_id: int,
    status: ExceptionStatus,
    note: str | None = None,
) -> None:
    """Resolve or accept an exception, with the note the user wrote.

    Accepting is not the same as resolving: accepted means "this is real and
    we are filing anyway, for this reason". The audit pack shows both, because
    an accepted blocker is exactly what a challenge will ask about.
    """
    conn.execute(
        "UPDATE exception SET status = ?, resolution_note = ? WHERE exception_id = ?",
        (status.value, note, exception_id),
    )


def set_run_status(
    conn: sqlite3.Connection, run_id: int, status: RunStatus
) -> None:
    conn.execute(
        "UPDATE reconciliation_run SET status = ? WHERE run_id = ?",
        (status.value, run_id),
    )
