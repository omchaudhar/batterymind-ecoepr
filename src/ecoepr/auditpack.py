"""The audit pack. Screen 6, and MVP acceptance criterion 4.

> The audit pack is self-contained: method, inputs, hashes, derivation,
> exceptions and resolutions.

Self-contained is the whole requirement. A consultant interviewee wants
traceable figures, a documented method and resolved exceptions; a pack that
references data it does not carry is useless the moment the source files move.

**No headless browser.** The earlier implementation of this product rendered
its PDF with Playwright, which means shipping a ~300 MB Chromium onto a
producer's pilot machine for one page of output. Instead we emit one
self-contained HTML file with inline CSS and a print stylesheet; the browser's
own Print to PDF makes the PDF, on a machine that already has a browser. The
zip beside it carries the same content as CSVs, which is what an auditor will
actually want to sort and filter.
"""

from __future__ import annotations

import csv
import datetime as _dt
import io
import json
import sqlite3
import zipfile
from dataclasses import dataclass
from decimal import Decimal
from html import escape
from pathlib import Path

from . import METHOD_VERSION
from .dates import period_label
from .engine.persist import get_categories, get_exceptions, get_run
from .engine.registry import RULES
from .enums import ExceptionStatus, Severity
from .quantities import ZERO, kg


@dataclass(frozen=True, slots=True)
class AuditPack:
    run_id: int
    html: str
    files: dict[str, str]
    generated_at: _dt.datetime

    @property
    def basename(self) -> str:
        return f"ecoepr_audit_run{self.run_id}"


def _documents(conn: sqlite3.Connection, doc_ids: list[int]) -> list[dict]:
    if not doc_ids:
        return []
    marks = ",".join("?" for _ in doc_ids)
    return [
        {
            "doc_id": int(row["doc_id"]),
            "kind": row["kind"],
            "filename": row["filename"],
            "sha256": row["sha256"],
            "imported_on": str(row["imported_on"]),
            "row_count": int(row["row_count"]),
        }
        for row in conn.execute(
            f"SELECT * FROM source_document WHERE doc_id IN ({marks}) ORDER BY doc_id",
            doc_ids,
        )
    ]


def build(conn: sqlite3.Connection, run_id: int) -> AuditPack:
    run = get_run(conn, run_id)
    if run is None:
        raise ValueError(f"no run {run_id}")

    categories = get_categories(conn, run_id)
    exceptions = get_exceptions(conn, run_id)
    documents = _documents(conn, run["input_doc_ids"])
    generated_at = _dt.datetime.now()

    files = {
        "run.json": json.dumps(
            {
                "run_id": run_id,
                "period": period_label(run["financial_year"], run["quarter"]),
                "period_start": str(run["period_start"]),
                "period_end": str(run["period_end"]),
                "created_at": str(run["created_at"]),
                "status": run["status"].value,
                "method_version": run["method_version"],
                "input_digest": run["input_digest"],
                "config": run["config"],
                "generated_at": generated_at.isoformat(),
                "engine_version": METHOD_VERSION,
            },
            indent=2,
        ),
        "documents.csv": _csv(
            ("doc_id", "kind", "filename", "sha256", "imported_on", "row_count"),
            documents,
        ),
        "figures.csv": _csv(
            ("bwmr_category", "total_mass_kg", "unit_count", "confidence"),
            [
                {
                    "bwmr_category": c.bwmr_category.value,
                    "total_mass_kg": str(c.total_mass_kg),
                    "unit_count": str(c.unit_count),
                    "confidence": c.confidence.value,
                }
                for c in categories
            ],
        ),
        "derivation.csv": _csv(
            (
                "bwmr_category", "line_key", "doc_id", "row_number", "invoice_no",
                "date", "sku_code", "sku_text", "pieces", "pack_weight_kg",
                "weight_source", "weight_is_stale", "mass_kg",
            ),
            [
                {"bwmr_category": c.bwmr_category.value, **line}
                for c in categories
                for line in c.derivation.get("lines", [])
            ],
        ),
        "exceptions.csv": _csv(
            (
                "rank", "rule_code", "severity", "status", "mass_at_risk_kg",
                "message", "suggested_fix", "resolution_note",
            ),
            [
                {
                    "rank": e.rank_index + 1,
                    "rule_code": e.rule_code,
                    "severity": e.severity.value,
                    "status": e.status.value,
                    "mass_at_risk_kg": str(e.mass_at_risk_kg),
                    "message": e.message,
                    "suggested_fix": e.suggested_fix or "",
                    "resolution_note": e.resolution_note or "",
                }
                for e in exceptions
            ],
        ),
        "rules.csv": _csv(
            ("rule_code", "rule", "severity", "title", "description", "suggested_fix"),
            [
                {
                    "rule_code": spec.code,
                    "rule": spec.rule,
                    "severity": spec.severity.value if spec.severity else "runtime",
                    "title": spec.title,
                    "description": spec.description,
                    "suggested_fix": spec.suggested_fix,
                }
                for spec in RULES.values()
            ],
        ),
    }

    html = _render(run, categories, exceptions, documents, generated_at)
    files["audit_pack.html"] = html
    return AuditPack(
        run_id=run_id, html=html, files=files, generated_at=generated_at
    )


def write_zip(pack: AuditPack, out_dir: str | Path) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{pack.basename}.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in sorted(pack.files.items()):
            archive.writestr(name, content)
    return path


def zip_bytes(pack: AuditPack) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in sorted(pack.files.items()):
            archive.writestr(name, content)
    return buffer.getvalue()


def _csv(headers: tuple[str, ...], rows: list[dict]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer, fieldnames=list(headers), extrasaction="ignore", lineterminator="\n"
    )
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return buffer.getvalue()


# --- Rendering ------------------------------------------------------------

_STYLE = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
body { font: 14px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto,
       Helvetica, Arial, sans-serif; color: #1a1a1a; background: #fff;
       margin: 0; padding: 40px; max-width: 1000px; }
h1 { font-size: 24px; margin: 0 0 4px; letter-spacing: -0.01em; }
h2 { font-size: 16px; margin: 36px 0 10px; padding-bottom: 6px;
     border-bottom: 1px solid #e3e3e0; letter-spacing: -0.005em; }
h3 { font-size: 14px; margin: 22px 0 8px; }
p, li { margin: 6px 0; }
.sub { color: #6b6b6b; font-size: 13px; margin: 0 0 20px; }
table { border-collapse: collapse; width: 100%; margin: 10px 0 18px;
        font-variant-numeric: tabular-nums; }
th, td { text-align: left; padding: 6px 10px; border-bottom: 1px solid #ececea;
         vertical-align: top; }
th { font-size: 11px; text-transform: uppercase; letter-spacing: 0.04em;
     color: #6b6b6b; font-weight: 600; border-bottom: 1px solid #d8d8d4; }
td.num, th.num { text-align: right; }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
        font-size: 12px; }
.meta { display: grid; grid-template-columns: 180px 1fr; gap: 2px 16px;
        font-size: 13px; }
.meta dt { color: #6b6b6b; }
.meta dd { margin: 0; }
.tag { display: inline-block; padding: 1px 7px; border-radius: 3px;
       font-size: 11px; font-weight: 600; letter-spacing: 0.02em; }
.BLOCKER { background: #fdecec; color: #8c1c13; }
.WARNING { background: #fdf4e3; color: #7a4e00; }
.INFO    { background: #eef1f6; color: #3c4858; }
.HIGH    { background: #e8f3ec; color: #1d5c33; }
.MEDIUM  { background: #fdf4e3; color: #7a4e00; }
.LOW     { background: #fdecec; color: #8c1c13; }
.RESOLVED { background: #e8f3ec; color: #1d5c33; }
.ACCEPTED { background: #fdf4e3; color: #7a4e00; }
.OPEN     { background: #eef1f6; color: #3c4858; }
.note { background: #f7f7f5; border-left: 3px solid #c9c9c4; padding: 10px 14px;
        margin: 14px 0; font-size: 13px; }
.note strong { color: #8c1c13; }
details { margin: 6px 0 14px; }
summary { cursor: pointer; font-size: 13px; color: #3c4858; }
footer { margin-top: 44px; padding-top: 12px; border-top: 1px solid #e3e3e0;
         color: #6b6b6b; font-size: 12px; }
@media print {
  body { padding: 0; max-width: none; font-size: 11px; }
  h2 { page-break-after: avoid; }
  table { page-break-inside: auto; }
  tr { page-break-inside: avoid; }
  details { display: block; }
  details > summary { display: none; }
  .no-print { display: none; }
}
"""


def _render(run, categories, exceptions, documents, generated_at) -> str:
    period = period_label(run["financial_year"], run["quarter"])
    total = sum((c.total_mass_kg for c in categories), ZERO)

    rows = "".join(
        f"<tr><td>{escape(c.bwmr_category.value)}</td>"
        f"<td class='num'>{c.total_mass_kg:,.3f}</td>"
        f"<td class='num'>{c.unit_count}</td>"
        f"<td><span class='tag {c.confidence.value}'>{c.confidence.value}</span></td>"
        f"<td class='num'>{len(c.derivation.get('lines', []))}</td></tr>"
        for c in categories
    ) or "<tr><td colspan='5'>Nothing computable for this period.</td></tr>"

    doc_rows = "".join(
        f"<tr><td>{escape(d['filename'])}</td><td>{escape(d['kind'])}</td>"
        f"<td class='num'>{d['row_count']}</td>"
        f"<td class='mono'>{escape(d['sha256'])}</td></tr>"
        for d in documents
    ) or "<tr><td colspan='4'>No documents recorded.</td></tr>"

    open_blockers = [
        e
        for e in exceptions
        if e.severity is Severity.BLOCKER and e.status is ExceptionStatus.OPEN
    ]
    accepted = [e for e in exceptions if e.status is ExceptionStatus.ACCEPTED]

    banner = ""
    if open_blockers:
        banner = (
            "<div class='note'><strong>This figure is not ready to file.</strong> "
            f"{len(open_blockers)} blocking exception(s) are still open; each one "
            "is listed below with the mass it puts at risk.</div>"
        )
    elif accepted:
        banner = (
            "<div class='note'><strong>Accepted exceptions.</strong> "
            f"{len(accepted)} exception(s) were accepted rather than fixed. Each "
            "carries the reason given, and a challenge will ask about these "
            "first.</div>"
        )

    exc_rows = "".join(
        "<tr>"
        f"<td class='num'>{e.rank_index + 1}</td>"
        f"<td class='mono'>{escape(e.rule_code)}</td>"
        f"<td><span class='tag {e.severity.value}'>{e.severity.value}</span></td>"
        f"<td><span class='tag {e.status.value}'>{e.status.value}</span></td>"
        f"<td class='num'>{e.mass_at_risk_kg:,.3f}</td>"
        f"<td>{escape(e.message)}"
        + (
            f"<br><em>Resolution: {escape(e.resolution_note)}</em>"
            if e.resolution_note
            else ""
        )
        + "</td></tr>"
        for e in exceptions
    ) or "<tr><td colspan='6'>No exceptions were raised.</td></tr>"

    derivations = "".join(
        f"<details open><summary>{escape(c.bwmr_category.value)} - "
        f"{len(c.derivation.get('lines', []))} line(s) totalling "
        f"{c.total_mass_kg:,.3f} kg</summary>"
        "<table><thead><tr><th>Line</th><th>Doc</th><th class='num'>Row</th>"
        "<th>Invoice</th><th>Date</th><th>SKU</th><th class='num'>Pieces</th>"
        "<th class='num'>Pack kg</th><th>Weight basis</th>"
        "<th class='num'>Mass kg</th></tr></thead><tbody>"
        + "".join(
            "<tr>"
            f"<td class='mono'>{escape(str(line.get('line_key', '')))}</td>"
            f"<td class='num'>{line.get('doc_id') or ''}</td>"
            f"<td class='num'>{line.get('row_number') or ''}</td>"
            f"<td>{escape(str(line.get('invoice_no') or ''))}</td>"
            f"<td>{escape(str(line.get('date') or ''))}</td>"
            f"<td>{escape(str(line.get('sku_code') or ''))}</td>"
            f"<td class='num'>{escape(str(line.get('pieces') or ''))}</td>"
            f"<td class='num'>{escape(str(line.get('pack_weight_kg') or ''))}</td>"
            f"<td>{escape(str(line.get('weight_source') or ''))}"
            + (" (stale)" if line.get("weight_is_stale") else "")
            + "</td>"
            f"<td class='num'>{escape(str(line.get('mass_kg') or ''))}</td></tr>"
            for line in c.derivation.get("lines", [])
        )
        + "</tbody></table></details>"
        for c in categories
    )

    config_rows = "".join(
        f"<dt>{escape(k)}</dt><dd class='mono'>{escape(str(v))}</dd>"
        for k, v in sorted((run["config"] or {}).items())
    )

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>EcoEPR audit pack - {escape(period)} - run {run['run_id']}</title>
<style>{_STYLE}</style></head><body>
<h1>EcoEPR audit pack</h1>
<p class="sub">{escape(period)} &middot; run {run['run_id']} &middot;
generated {generated_at.strftime('%d %B %Y, %H:%M')}</p>

{banner}

<h2>What was filed</h2>
<table><thead><tr><th>BWMR category</th><th class="num">Mass placed on market (kg)</th>
<th class="num">Units</th><th>Confidence</th><th class="num">Lines</th></tr></thead>
<tbody>{rows}</tbody>
<tfoot><tr><th>Total</th><th class="num">{total:,.3f}</th><th></th><th></th><th></th></tr></tfoot>
</table>

<h2>Method</h2>
<dl class="meta">
<dt>Period</dt><dd>{run['period_start']} to {run['period_end']}</dd>
<dt>Run status</dt><dd>{run['status'].value}</dd>
<dt>Method version</dt><dd class="mono">{escape(run['method_version'])}</dd>
<dt>Input digest</dt><dd class="mono">{escape(run['input_digest'])}</dd>
<dt>Reconciled at</dt><dd>{run['created_at']}</dd>
{config_rows}
</dl>
<p>Mass per category is the sum of resolved pieces times the resolved pack
weight, plus any line quantified directly in kilograms. Confidence is set by
the <em>worst</em> contributing weight in the category, not an average, so a
single estimated or unverified weight marks the whole category.</p>

<h2>Inputs</h2>
<p>Every figure above derives from these files and no others. The hash is of
the whole file as imported, so the bytes behind this pack can be proved.</p>
<table><thead><tr><th>File</th><th>Kind</th><th class="num">Rows</th>
<th>SHA-256</th></tr></thead><tbody>{doc_rows}</tbody></table>

<h2>Exceptions and resolutions</h2>
<table><thead><tr><th class="num">#</th><th>Rule</th><th>Severity</th>
<th>Status</th><th class="num">Mass at risk (kg)</th><th>Finding</th></tr></thead>
<tbody>{exc_rows}</tbody></table>

<h2>Derivation</h2>
<p>Every line that contributed to a figure above, with the piece count and the
exact pack weight applied to it.</p>
{derivations}

<footer>Produced by EcoEPR {escape(METHOD_VERSION)} on the producer's own
machine. Figures are reproducible from the input digest and method version
recorded above. Filing dates shown elsewhere in this application are derived
placeholders and have not been confirmed against CPCB.</footer>
</body></html>"""
