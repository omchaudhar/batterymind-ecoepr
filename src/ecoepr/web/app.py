"""FastAPI application, bound to localhost only.

Seven screens, per PRD section 7. Two rules run through all of them.

**Nothing leaves the machine.** The server binds to 127.0.0.1, there is no
outbound request anywhere in this package, and every page says so in the
footer - because an interviewee said he would not hand a startup his customer
list and pricing data however nice the dashboard looked, and a claim like that
has to be visible to be believed.

**Every number is one click from its working.** There is no view here that
shows a figure without a link to the rows that produced it, and from a row to
the source document and the exact file hash it came from. A consultant said he
would walk away from a black box; this is the answer to that.
"""

from __future__ import annotations

import datetime as _dt
import os
import shutil
import sqlite3
import tempfile
from decimal import Decimal
from pathlib import Path

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .. import METHOD_VERSION, auditpack, filing_calendar, repo
from ..dates import fy_label, fy_of, parse_period, period_label, quarter_bounds
from ..db import connect, dumps, loads
from ..engine import persist
from ..engine.context import ReconciliationConfig
from ..engine.r1_sku import propose_aliases, r1_resolve_skus
from ..engine.registry import RULES
from ..engine.r7_integrity import r7_dates
from ..engine.result import RuleOutput
from ..engine.run import reconcile
from . import figures
from ..enums import (
    BwmrCategory,
    Chemistry,
    ExceptionStatus,
    RunStatus,
    SourceKind,
    SourceSystem,
    WeightSource,
)
from ..ingest.fixture import load_directory
from ..ingest.loaders import (
    MappingIncomplete,
    build_context,
    build_frame,
    confirm_alias,
    delete_document,
    list_documents,
    load_lines,
    load_master,
    load_production,
    preview_file,
)
from ..ingest.mapping import (
    CANONICAL_FIELDS,
    OPTIONAL,
    REQUIRED,
    can_import_unattended,
    classify,
    save_mapping,
)
from ..health import (
    LogUnreadable,
    ModelUnavailable,
    estimate as estimate_soh,
    load_model,
    read_log,
)
from ..quantities import ZERO

HERE = Path(__file__).parent

#: Where the producer's data lives. One folder, on their machine.
#:
#: Resolved per call rather than at import, so the location can be pointed
#: somewhere else by environment without reloading the module - which is how
#: the tests run against a throwaway folder instead of the real one.
DEFAULT_DATA_DIR = Path.home() / ".ecoepr"


def data_dir() -> Path:
    return Path(os.environ.get("ECOEPR_DATA", DEFAULT_DATA_DIR)).expanduser()


def db_path() -> Path:
    override = os.environ.get("ECOEPR_DB")
    return Path(override).expanduser() if override else data_dir() / "ecoepr.sqlite"


def docs_dir() -> Path:
    return data_dir() / "documents"


def staging_dir() -> Path:
    return data_dir() / "staging"

#: The repo's committed demo quarter, offered on the empty state.
DEMO_DIR = HERE.parents[2] / "fixtures" / "golden_2026Q2"

#: FastAPI 0.165 ships OpenTelemetry instrumentation enabled by default. With
#: no OTel SDK or exporter installed nothing can actually be exported today,
#: and `auto_configure` is off unless FASTAPI_OTEL_AUTO_CONFIGURE is set - but
#: this product's one promise is that nothing leaves the producer's machine,
#: and that promise must not rest on a default or on a dependency staying
#: absent. So every channel is turned off explicitly.
_NO_TELEMETRY = {
    "tracing": False,
    "metrics": False,
    "logs": False,
    "operation_spans": False,
    "auto_configure": False,
}

app = FastAPI(
    title="EcoEPR",
    docs_url=None,
    redoc_url=None,
    telemetry=_NO_TELEMETRY,
)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=str(HERE / "templates"))


# --- Plumbing -------------------------------------------------------------


def db() -> sqlite3.Connection:
    for folder in (data_dir(), docs_dir(), staging_dir()):
        folder.mkdir(parents=True, exist_ok=True)
    return connect(db_path())


def _fmt_kg(value) -> str:
    if value is None:
        return "—"
    return f"{Decimal(str(value)):,.3f}"


def _fmt_qty(value) -> str:
    if value is None:
        return "—"
    number = Decimal(str(value))
    if number == number.to_integral_value():
        return f"{number.to_integral_value():,}"
    return f"{number:,}"


def _fmt_date(value) -> str:
    if value is None:
        return "—"
    if isinstance(value, str):
        return value
    return value.strftime("%d %b %Y")


templates.env.filters["kg"] = _fmt_kg
templates.env.filters["qty"] = _fmt_qty
templates.env.filters["date"] = _fmt_date
templates.env.globals["METHOD_VERSION"] = METHOD_VERSION


def static_stamp() -> str:
    """Cache-busting token for the stylesheet.

    Without it a browser keeps the previous app.css after an update and the
    user sees a half-styled page with no clue why. Derived from the file's
    modification time, so it changes exactly when the file does.
    """
    try:
        return str(int((HERE / "static" / "app.css").stat().st_mtime))
    except OSError:
        return METHOD_VERSION


templates.env.globals["static_stamp"] = static_stamp
templates.env.globals["RULES"] = RULES


#: Which top-level section each page belongs to. Four sections, because the
#: job has three beats - get the data in, fix what is wrong, file it - and the
#: health score serves a different buyer. Everything else is a step inside
#: one of them.
_SECTION_OF: dict[str, str] = {
    "import": "data",
    "master": "data",
    "resolve": "review",
    "exceptions": "review",
    "reconciliation": "quarter",
    "audit": "quarter",
    "calendar": "quarter",
    "health": "health",
}


def render(request: Request, template: str, **context) -> HTMLResponse:
    conn = context.pop("conn", None)
    nav = context.setdefault("nav", "")
    context.setdefault("DATA_DIR", str(data_dir()))
    context["section"] = _SECTION_OF.get(nav, "")

    if conn is not None:
        counts = _chrome_counts(conn)
        context.setdefault("open_blockers", counts["blockers"])
        context.setdefault("queue_size", counts["unresolved"])
        context.setdefault("decisions", counts["decisions"])
        context.setdefault("next_due", counts["next_due"])
        context.setdefault("subnav", _subnav(nav, counts))

    return templates.TemplateResponse(request, template, context)


def _chrome_counts(conn: sqlite3.Connection) -> dict:
    """The few numbers the chrome needs on every page."""
    run = persist.latest_run(conn)
    blockers = run["open_blockers"] if run else 0
    try:
        unresolved = len(_resolve_queue(conn)[0])
    except Exception:
        unresolved = 0  # a half-loaded database must not break the navigation
    open_exceptions = 0
    if run:
        open_exceptions = sum(
            1
            for e in persist.get_exceptions(conn, run["run_id"])
            if e.status is ExceptionStatus.OPEN
        )
    try:
        # Track the quarter being worked on, so the badge is about the job in
        # hand rather than the oldest unfiled period in the database.
        due = filing_calendar.next_due(
            conn,
            financial_year=run["financial_year"] if run else None,
            quarter=run["quarter"] if run else None,
        )
    except Exception:
        due = None
    return {
        "run": run,
        "blockers": blockers,
        "unresolved": unresolved,
        "open_exceptions": open_exceptions,
        "decisions": unresolved + open_exceptions,
        "documents": len(list_documents(conn)),
        "skus": len(repo.list_masters(conn)),
        "next_due": due,
    }


def _subnav(nav: str, counts: dict) -> list[dict]:
    section = _SECTION_OF.get(nav, "")
    run = counts["run"]
    if section == "data":
        return [
            {"href": "/import", "label": "Files", "on": nav == "import",
             "count": counts["documents"]},
            {"href": "/master", "label": "Battery master", "on": nav == "master",
             "count": counts["skus"]},
        ]
    if section == "review":
        return [
            {"href": "/resolve", "label": "Unknown codes", "on": nav == "resolve",
             "count": counts["unresolved"]},
            {"href": "/exceptions", "label": "Exceptions", "on": nav == "exceptions",
             "count": counts["open_exceptions"]},
        ]
    if section == "quarter" and run:
        run_id = run["run_id"]
        return [
            {"href": f"/run/{run_id}", "label": "The figure",
             "on": nav == "reconciliation", "count": 0},
            {"href": f"/run/{run_id}/audit", "label": "Audit pack",
             "on": nav == "audit", "count": 0},
            {"href": "/calendar", "label": "Filing calendar",
             "on": nav == "calendar", "count": 0},
        ]
    return []


def periods_in_data(conn: sqlite3.Connection) -> list[dict]:
    """Quarters the loaded lines actually fall in, busiest first.

    Better than a date picker: the user imports files and the period they
    cover is already known.
    """
    counts: dict[tuple[int, int], int] = {}
    from ..dates import fy_quarter

    for row in conn.execute(
        "SELECT invoice_date FROM sales_line WHERE invoice_date IS NOT NULL"
    ):
        counts[fy_quarter(row["invoice_date"])] = (
            counts.get(fy_quarter(row["invoice_date"]), 0) + 1
        )
    out = [
        {
            "period": period_label(fy, q),
            "financial_year": fy,
            "quarter": q,
            "line_count": n,
            "label": f"Q{q} {fy_label(fy)}",
        }
        for (fy, q), n in counts.items()
    ]
    out.sort(key=lambda p: -p["line_count"])
    return out


def _default_period(conn: sqlite3.Connection) -> str | None:
    run = persist.latest_run(conn)
    if run:
        return period_label(run["financial_year"], run["quarter"])
    periods = periods_in_data(conn)
    return periods[0]["period"] if periods else None


# --- 4. Reconciliation (the home screen) ---------------------------------


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    conn = db()
    run = persist.latest_run(conn)
    if run is None:
        return render(
            request,
            "empty.html",
            conn=conn,
            nav="reconciliation",
            documents=list_documents(conn),
            periods=periods_in_data(conn),
            demo_available=DEMO_DIR.is_dir(),
        )
    return RedirectResponse(f"/run/{run['run_id']}", status_code=303)


@app.get("/run/{run_id}", response_class=HTMLResponse)
def view_run(request: Request, run_id: int):
    conn = db()
    run = persist.get_run(conn, run_id)
    if run is None:
        return render(request, "missing.html", conn=conn, what=f"run {run_id}")

    categories = persist.get_categories(conn, run_id)
    exceptions = persist.get_exceptions(conn, run_id)
    total = sum((c.total_mass_kg for c in categories), ZERO)
    shown = exceptions[:5]
    # Confidence is the only uncertainty that can be totalled honestly: a
    # category is LOW or it is not, and no kilogram sits in two categories.
    soft = sum(
        (c.total_mass_kg for c in categories if c.confidence.value == "LOW"), ZERO
    )
    return render(
        request,
        "reconciliation.html",
        conn=conn,
        nav="reconciliation",
        run=run,
        categories=categories,
        total=total,
        # Largest first: the strip's ramp is sequential, so its steps have to
        # run with the quantity they encode. The rows below stay in category
        # order, which is the order someone checking a filing reads them in.
        composition=figures.strip(
            [
                (c.bwmr_category.value, c.total_mass_kg, c.confidence.value == "LOW")
                for c in sorted(
                    categories, key=lambda c: c.total_mass_kg, reverse=True
                )
            ]
        ),
        soft_mass=soft,
        soft_share=(soft * 100 / total).quantize(Decimal("0.1")) if total else None,
        exception_bars=figures.magnitudes([e.mass_at_risk_kg for e in shown]),
        exceptions=shown,
        blockers=[e for e in exceptions if e.severity.value == "BLOCKER"],
        open_count=sum(1 for e in exceptions if e.status is ExceptionStatus.OPEN),
        runs=persist.list_runs(conn, limit=12),
        periods=periods_in_data(conn),
        health=repo.master_health(conn, as_of=run["period_end"]),
    )


@app.post("/reconcile")
def do_reconcile(period: str = Form(...), threshold: str = Form("0.02")):
    """Run the engine over everything loaded, and keep the result."""
    conn = db()
    try:
        config = ReconciliationConfig(qty_variance_threshold=Decimal(threshold))
    except Exception:
        config = ReconciliationConfig()

    frame = build_frame(conn)
    ctx = build_context(conn, period, config=config)
    documents = list_documents(conn)
    result = reconcile(frame, period, documents=documents, ctx=ctx)
    run_id = persist.save_run(conn, result)
    return RedirectResponse(f"/run/{run_id}", status_code=303)


@app.post("/run/{run_id}/status")
def set_status(run_id: int, status: str = Form(...)):
    conn = db()
    persist.set_run_status(conn, run_id, RunStatus(status))
    return RedirectResponse(f"/run/{run_id}", status_code=303)


@app.get("/run/{run_id}/category/{category}", response_class=HTMLResponse)
def view_category(request: Request, run_id: int, category: str):
    """Drill-down: the figure, then every row and weight behind it."""
    conn = db()
    run = persist.get_run(conn, run_id)
    result = persist.get_category(conn, run_id, category)
    if run is None or result is None:
        return render(
            request, "missing.html", conn=conn, what=f"{category} in run {run_id}"
        )
    derivation = result.derivation or {}
    by_sku = derivation.get("by_sku", [])
    return render(
        request,
        "category.html",
        conn=conn,
        nav="reconciliation",
        run=run,
        result=result,
        sku_strip=figures.strip(
            [
                (row["sku_code"], Decimal(str(row["mass_kg"])),
                 str(row.get("weight_source", "")) != "WEIGHED")
                for row in sorted(
                    by_sku, key=lambda r: Decimal(str(r["mass_kg"])), reverse=True
                )
            ],
            label_min=Decimal("14"),
        ),
        by_sku=by_sku,
        lines=derivation.get("lines", []),
        method=derivation.get("method", ""),
        mass_source=derivation.get("mass_source", ""),
    )


@app.get("/line/{line_key}", response_class=HTMLResponse)
def view_line(request: Request, line_key: str):
    """A single source line, its raw values, and the document it came from."""
    conn = db()
    system, _, ident = line_key.partition(":")
    if not ident.isdigit():
        return render(request, "missing.html", conn=conn, what=line_key)

    if system == SourceSystem.PRODUCTION.value:
        row = conn.execute(
            "SELECT p.*, d.filename, d.sha256, d.kind, d.imported_on "
            "FROM production_record p JOIN source_document d ON d.doc_id = p.doc_id "
            "WHERE p.build_id = ?",
            (int(ident),),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT s.*, d.filename, d.sha256, d.kind, d.imported_on "
            "FROM sales_line s JOIN source_document d ON d.doc_id = s.doc_id "
            "WHERE s.line_id = ?",
            (int(ident),),
        ).fetchone()

    if row is None:
        return render(request, "missing.html", conn=conn, what=line_key)

    return render(
        request,
        "line.html",
        conn=conn,
        nav="reconciliation",
        line_key=line_key,
        row=dict(row),
        raw=loads(row["raw"]) or {},
    )


# --- 5. Exceptions --------------------------------------------------------


@app.get("/exceptions", response_class=HTMLResponse)
def exceptions_latest(request: Request):
    conn = db()
    run = persist.latest_run(conn)
    if run is None:
        return RedirectResponse("/", status_code=303)
    return RedirectResponse(f"/run/{run['run_id']}/exceptions", status_code=303)


@app.get("/run/{run_id}/exceptions", response_class=HTMLResponse)
def view_exceptions(request: Request, run_id: int, show: str = "all"):
    conn = db()
    run = persist.get_run(conn, run_id)
    if run is None:
        return render(request, "missing.html", conn=conn, what=f"run {run_id}")
    exceptions = persist.get_exceptions(conn, run_id)
    if show == "open":
        shown = [e for e in exceptions if e.status is ExceptionStatus.OPEN]
    elif show == "blockers":
        shown = [e for e in exceptions if e.severity.value == "BLOCKER"]
    else:
        shown = exceptions
    return render(
        request,
        "exceptions.html",
        conn=conn,
        nav="exceptions",
        run=run,
        exceptions=shown,
        show=show,
        counts={
            "all": len(exceptions),
            "open": sum(1 for e in exceptions if e.status is ExceptionStatus.OPEN),
            "blockers": sum(1 for e in exceptions if e.severity.value == "BLOCKER"),
        },
    )


@app.post("/exception/{exception_id}/status")
def resolve_exception(
    exception_id: int,
    status: str = Form(...),
    note: str = Form(""),
    run_id: int = Form(...),
):
    conn = db()
    persist.set_exception_status(
        conn, exception_id, ExceptionStatus(status), note.strip() or None
    )
    return RedirectResponse(f"/run/{run_id}/exceptions", status_code=303)


@app.get("/data")
def data_section():
    """The Data section opens on files; the battery master is a sub-tab."""
    return RedirectResponse("/import", status_code=303)


@app.get("/review")
def review_section():
    """Review opens wherever the work is: unknown codes first, since nothing
    downstream is right until a product code resolves."""
    conn = db()
    queue, _ = _resolve_queue(conn)
    if queue:
        return RedirectResponse("/resolve", status_code=303)
    return RedirectResponse("/exceptions", status_code=303)


# --- 1. Import ------------------------------------------------------------


@app.get("/import", response_class=HTMLResponse)
def import_screen(request: Request):
    conn = db()
    return render(
        request,
        "import.html",
        conn=conn,
        nav="import",
        documents=list_documents(conn),
        kinds=[
            SourceKind.SALES_EXPORT,
            SourceKind.INVOICE,
            SourceKind.BUILD_SHEET,
            SourceKind.DATASHEET,
        ],
        demo_available=DEMO_DIR.is_dir(),
    )


@app.post("/import/upload", response_class=HTMLResponse)
async def import_upload(request: Request, files: list[UploadFile] = File(...)):
    """Read whatever was dropped in, and only stop where a human is needed.

    Each file is classified from its own columns and name. Anything certain -
    a battery master, a build sheet, a clearly named sales or invoice export
    whose every required column matched by name - loads straight away.
    Anything ambiguous is held back for one confirmation, because an invoice
    register loaded as a sales export would quietly become the authoritative
    source for the filed figure.
    """
    conn = db()
    staging_dir().mkdir(parents=True, exist_ok=True)

    imported: list[dict] = []
    pending: list[dict] = []
    failed: list[dict] = []

    for upload in files:
        original = upload.filename or "upload.csv"
        suffix = Path(original).suffix or ".csv"
        handle, staged_path = tempfile.mkstemp(dir=staging_dir(), suffix=suffix)
        with os.fdopen(handle, "wb") as out:
            shutil.copyfileobj(upload.file, out)
        staged = Path(staged_path)

        try:
            headers = _headers_of_file(staged)
            classified = classify(headers, original)
            preview = preview_file(conn, staged, classified.kind)
        except ValueError as exc:
            staged.unlink(missing_ok=True)
            failed.append({"name": original, "why": str(exc)})
            continue

        if preview.already_imported:
            staged.unlink(missing_ok=True)
            imported.append({
                "name": original, "kind": classified.kind, "rows": preview.row_count,
                "note": "already loaded - identical bytes, so nothing changed",
            })
            continue

        if can_import_unattended(preview.mapping, classified):
            try:
                _load_staged(conn, staged, classified.kind, preview.mapping.as_dict(),
                             original)
                imported.append({
                    "name": original, "kind": classified.kind,
                    "rows": preview.row_count, "note": classified.reason,
                })
            except (MappingIncomplete, ValueError) as exc:
                failed.append({"name": original, "why": str(exc)})
            finally:
                staged.unlink(missing_ok=True)
        else:
            (staged.with_suffix(staged.suffix + ".meta")).write_text(
                dumps({"original": original, "kind": classified.kind.value,
                       "reason": classified.reason}),
                encoding="utf-8",
            )
            pending.append({"name": original, "staged": staged.name,
                            "kind": classified.kind, "reason": classified.reason})

    if pending:
        return RedirectResponse("/import/confirm", status_code=303)

    return render(
        request, "import.html", conn=conn, nav="import",
        documents=list_documents(conn),
        kinds=[SourceKind.SALES_EXPORT, SourceKind.INVOICE,
               SourceKind.BUILD_SHEET, SourceKind.DATASHEET],
        demo_available=DEMO_DIR.is_dir(),
        imported=imported, failed=failed,
        periods=periods_in_data(conn),
    )


def _headers_of_file(path: Path) -> list[str]:
    from ..ingest.readers import read_tabular

    read = read_tabular(path)
    seen: list[str] = []
    for row in read.rows[:5]:
        for key in row:
            if key != "_row_number" and key not in seen:
                seen.append(key)
    return seen


def _load_staged(conn, staged: Path, kind: SourceKind, mapping: dict,
                 original: str) -> None:
    """Copy the file somewhere permanent, then load it.

    The file is kept because the audit pack cites its hash: a figure whose
    source bytes have been thrown away cannot be defended.
    """
    kept = docs_dir() / f"{kind.value.lower()}_{original}"
    kept.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(staged, kept)

    if kind is SourceKind.DATASHEET:
        load_master(conn, kept)
    elif kind is SourceKind.BUILD_SHEET:
        load_production(conn, kept, mapping=mapping or None, remember=True)
    else:
        system = (SourceSystem.INVOICE if kind is SourceKind.INVOICE
                  else SourceSystem.SALES)
        load_lines(conn, kept, kind, system, mapping=mapping or None, remember=True)
    if mapping:
        save_mapping(conn, kind, mapping)


@app.get("/import/confirm", response_class=HTMLResponse)
def import_confirm(request: Request):
    """Show the oldest file that could not be imported unattended."""
    conn = db()
    metas = sorted(staging_dir().glob("*.meta"), key=lambda p: p.stat().st_mtime)
    if not metas:
        return RedirectResponse("/import", status_code=303)

    meta_path = metas[0]
    meta = loads(meta_path.read_text(encoding="utf-8")) or {}
    staged = meta_path.with_suffix("")
    if not staged.is_file():
        meta_path.unlink(missing_ok=True)
        return RedirectResponse("/import/confirm", status_code=303)

    source_kind = SourceKind(meta.get("kind", "SALES_EXPORT"))
    preview = preview_file(conn, staged, source_kind)
    return render(
        request, "import_mapping.html", conn=conn, nav="import",
        preview=preview, original_name=meta.get("original", staged.name),
        staged=staged.name, required=REQUIRED[source_kind],
        optional=OPTIONAL[source_kind], fields=list(CANONICAL_FIELDS),
        detection_reason=meta.get("reason"),
        kinds=[SourceKind.SALES_EXPORT, SourceKind.INVOICE,
               SourceKind.BUILD_SHEET, SourceKind.DATASHEET],
        remaining=len(metas) - 1,
    )


@app.post("/import/commit")
async def import_commit(request: Request):
    """Load a staged file with the mapping the user confirmed."""
    conn = db()
    form = await request.form()
    staged = staging_dir() / str(form.get("staged", ""))
    source_kind = SourceKind(str(form.get("kind")))
    original = str(form.get("original_name") or staged.name)

    meta_path = staged.with_suffix(staged.suffix + ".meta")
    if not staged.is_file():
        meta_path.unlink(missing_ok=True)
        return RedirectResponse("/import", status_code=303)

    mapping = {
        field: str(value)
        for field in CANONICAL_FIELDS
        if (value := form.get(f"map_{field}"))
    }

    # Keep the file: the audit pack cites its hash, so the bytes must survive.
    kept = docs_dir() / f"{source_kind.value.lower()}_{original}"
    kept.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(staged, kept)

    try:
        if source_kind is SourceKind.DATASHEET:
            load_master(conn, kept)
        elif source_kind is SourceKind.BUILD_SHEET:
            load_production(conn, kept, mapping=mapping, remember=True)
        else:
            system = (
                SourceSystem.INVOICE
                if source_kind is SourceKind.INVOICE
                else SourceSystem.SALES
            )
            load_lines(conn, kept, source_kind, system, mapping=mapping, remember=True)
        if mapping:
            save_mapping(conn, source_kind, mapping)
    except MappingIncomplete as exc:
        return render(
            request, "import.html", conn=conn, nav="import",
            documents=list_documents(conn),
            kinds=[SourceKind.SALES_EXPORT, SourceKind.INVOICE,
                   SourceKind.BUILD_SHEET, SourceKind.DATASHEET],
            demo_available=DEMO_DIR.is_dir(), error=str(exc),
        )
    finally:
        staged.unlink(missing_ok=True)
        meta_path.unlink(missing_ok=True)

    remaining = list(staging_dir().glob("*.meta"))
    return RedirectResponse(
        "/import/confirm" if remaining else "/import", status_code=303
    )


@app.post("/import/demo")
def import_demo():
    """Load the committed demo quarter, so the tool can be seen working."""
    conn = db()
    if DEMO_DIR.is_dir():
        load_directory(conn, DEMO_DIR)
    return RedirectResponse("/import", status_code=303)


@app.post("/import/document/{doc_id}/delete")
def remove_document(doc_id: int):
    conn = db()
    delete_document(conn, doc_id)
    return RedirectResponse("/import", status_code=303)


# --- 2. Battery master ----------------------------------------------------


@app.get("/master", response_class=HTMLResponse)
def master_screen(request: Request, q: str = "", problems: str = ""):
    conn = db()
    return render(
        request,
        "master.html",
        conn=conn,
        nav="master",
        rows=repo.list_masters(conn, query=q or None, problems_only=bool(problems)),
        health=repo.master_health(conn),
        query=q,
        problems=bool(problems),
        chemistries=list(Chemistry),
        categories=list(BwmrCategory),
        weight_sources=list(WeightSource),
        aliases=repo.list_aliases(conn),
    )


@app.post("/master/save")
async def master_save(request: Request):
    conn = db()
    form = await request.form()
    values = {key: str(value) for key, value in form.items()}
    try:
        repo.upsert_master(conn, values)
    except ValueError:
        pass
    return RedirectResponse("/master", status_code=303)


@app.post("/master/{sku_id}/weigh")
def master_weigh(sku_id: int, weight_kg: str = Form(...)):
    """Record a fresh weighing: clears both the estimate and the staleness."""
    conn = db()
    repo.record_weighing(conn, sku_id, weight_kg)
    return RedirectResponse("/master", status_code=303)


@app.post("/master/{sku_id}/delete")
def master_delete(sku_id: int):
    conn = db()
    repo.delete_master(conn, sku_id)
    return RedirectResponse("/master", status_code=303)


@app.post("/alias/{alias_id}/delete")
def alias_delete(alias_id: int):
    conn = db()
    repo.delete_alias(conn, alias_id)
    return RedirectResponse("/master", status_code=303)


# --- 3. Resolve -----------------------------------------------------------


def _resolve_queue(conn: sqlite3.Connection, period: str | None = None):
    """The unresolved-SKU queue, from the same R1 the engine runs."""
    period = period or _default_period(conn)
    if period is None:
        return [], None
    frame = build_frame(conn)
    if frame.empty:
        return [], period
    ctx = build_context(conn, period)
    output = RuleOutput(frame=frame)
    output.extend(r7_dates(output.frame, ctx))
    output.extend(r1_resolve_skus(output.frame, ctx))
    return propose_aliases(output.frame, ctx), period


@app.get("/resolve", response_class=HTMLResponse)
def resolve_screen(request: Request, period: str = ""):
    conn = db()
    queue, used = _resolve_queue(conn, period or None)
    return render(
        request,
        "resolve.html",
        conn=conn,
        nav="resolve",
        queue=queue,
        period=used,
        periods=periods_in_data(conn),
        masters=repo.list_masters(conn),
    )


@app.post("/resolve/confirm")
async def resolve_confirm(request: Request):
    """Confirm an alias. The one place an alias is created."""
    conn = db()
    form = await request.form()
    sku_text = str(form.get("sku_text", ""))
    sku_id = form.get("sku_id")
    if sku_id and sku_text:
        # Confirm for every system the spelling appears in, so one decision
        # clears the whole queue entry rather than a third of it.
        for system in SourceSystem:
            confirm_alias(conn, int(sku_id), sku_text, system)
    return RedirectResponse("/resolve", status_code=303)


# --- 6. Audit pack --------------------------------------------------------


@app.get("/audit", response_class=HTMLResponse)
def audit_latest(request: Request):
    conn = db()
    run = persist.latest_run(conn)
    if run is None:
        return RedirectResponse("/", status_code=303)
    return RedirectResponse(f"/run/{run['run_id']}/audit", status_code=303)


@app.get("/run/{run_id}/audit", response_class=HTMLResponse)
def view_audit(request: Request, run_id: int):
    conn = db()
    try:
        pack = auditpack.build(conn, run_id)
    except ValueError:
        return render(request, "missing.html", conn=conn, what=f"run {run_id}")
    return HTMLResponse(pack.html)


@app.get("/run/{run_id}/audit.zip")
def download_audit(run_id: int):
    conn = db()
    pack = auditpack.build(conn, run_id)
    return Response(
        content=auditpack.zip_bytes(pack),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{pack.basename}.zip"'
        },
    )


# --- 7. Calendar ----------------------------------------------------------


@app.get("/calendar", response_class=HTMLResponse)
def calendar_screen(request: Request):
    conn = db()
    deadlines = filing_calendar.calendar(conn)

    grouped: list[tuple[str, list]] = []
    for deadline in deadlines:
        label = fy_label(deadline.financial_year)
        if not grouped or grouped[-1][0] != label:
            grouped.append((label, []))
        grouped[-1][1].append(deadline)

    # One worked example of each basis string, so the citations appear once
    # rather than on all twelve rows.
    # "Q1 close" is a row label; the citation below is about every quarter.
    basis_labels = {filing_calendar.QUARTER_CLOSE: "Quarter close"}
    bases: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for deadline in filing_calendar.deadlines_for_fy(fy_of(_dt.date.today())):
        if deadline.kind not in seen:
            seen.add(deadline.kind)
            label = basis_labels.get(deadline.kind, deadline.label)
            bases.append((deadline.kind, label, deadline.basis))

    return render(
        request,
        "calendar.html",
        conn=conn,
        nav="calendar",
        deadlines=deadlines,
        grouped=grouped,
        bases=bases,
        today=_dt.date.today(),
    )


# --- Residual health (phase two) -----------------------------------------


@app.get("/health", response_class=HTMLResponse)
def health_screen(request: Request):
    conn = db()
    try:
        model = load_model()
        error = None
    except ModelUnavailable as exc:
        model, error = None, str(exc)
    samples = sorted(p.name for p in _sample_dir().glob("*.csv"))
    return render(
        request, "health.html", conn=conn, nav="health",
        model=model, model_error=error, samples=samples, result=None,
    )


def _sample_dir() -> Path:
    return HERE.parents[2] / "data" / "health" / "samples"


def _render_estimate(request, conn, log, source_name: str):
    model = load_model()
    result = estimate_soh(
        log.voltage_v, log.current_a, log.temperature_c, log.time_s, model
    )
    samples = sorted(p.name for p in _sample_dir().glob("*.csv"))
    return render(
        request, "health.html", conn=conn, nav="health",
        model=model, model_error=None, samples=samples,
        result=result, log=log, source_name=source_name,
        unreadable=(result is None),
    )


@app.post("/health/estimate", response_class=HTMLResponse)
async def health_estimate(request: Request, file: UploadFile = File(...)):
    conn = db()
    staging_dir().mkdir(parents=True, exist_ok=True)
    handle, staged_path = tempfile.mkstemp(dir=staging_dir(), suffix=".csv")
    with os.fdopen(handle, "wb") as out:
        shutil.copyfileobj(file.file, out)
    staged = Path(staged_path)
    try:
        log = read_log(staged)
    except (LogUnreadable, ValueError) as exc:
        samples = sorted(p.name for p in _sample_dir().glob("*.csv"))
        try:
            model = load_model()
        except ModelUnavailable:
            model = None
        return render(
            request, "health.html", conn=conn, nav="health", model=model,
            model_error=None, samples=samples, result=None,
            log_error=str(exc), source_name=file.filename,
        )
    finally:
        staged.unlink(missing_ok=True)
    return _render_estimate(request, conn, log, file.filename or "uploaded log")


@app.post("/health/sample", response_class=HTMLResponse)
def health_sample(request: Request, name: str = Form(...)):
    conn = db()
    path = _sample_dir() / Path(name).name
    if not path.is_file():
        return render(request, "missing.html", conn=conn, what=f"sample {name}")
    return _render_estimate(request, conn, read_log(path), path.name)


# --- Entry point ----------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    import argparse

    import uvicorn

    parser = argparse.ArgumentParser(
        prog="python -m ecoepr.web.app",
        description="Run EcoEPR locally. Binds to 127.0.0.1 only.",
    )
    parser.add_argument("--port", type=int, default=8371)
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Loopback only by default. There is no reason to change this: the "
        "data is the producer's and the application has no authentication.",
    )
    parser.add_argument("--reload", action="store_true")
    args = parser.parse_args(argv)

    data_dir().mkdir(parents=True, exist_ok=True)
    print(f"EcoEPR {METHOD_VERSION}")
    print(f"  data   {data_dir()}")
    print(f"  open   http://{args.host}:{args.port}")
    uvicorn.run(
        "ecoepr.web.app:app" if args.reload else app,
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level="warning",
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
