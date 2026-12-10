"""The seven screens, end to end through the real app.

Each test drives the application the way a compliance owner would: import,
resolve, reconcile, read the figure, drill into it, clear an exception, open
the audit pack. If a screen cannot be reached by following links from the
previous one, that is a bug these tests are meant to catch.
"""

from __future__ import annotations

import io
import zipfile

import pytest
from fastapi.testclient import TestClient

from ecoepr.web import app as web


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ECOEPR_DATA", str(tmp_path / "data"))
    monkeypatch.delenv("ECOEPR_DB", raising=False)
    return TestClient(web.app)


@pytest.fixture
def loaded(client):
    """A client with the demo quarter imported."""
    assert client.post("/import/demo", follow_redirects=True).status_code == 200
    return client


def _run_id(client) -> str:
    """The current run, taken from where the home page lands.

    Scraping the first "/run/" out of the HTML used to work and was brittle:
    it broke the moment a navigation link appeared above the content.
    """
    return client.get("/", follow_redirects=True).url.path.split("/run/")[1].split("/")[0]


@pytest.fixture
def reconciled(loaded):
    """A client with a saved run."""
    page = loaded.get("/import")
    assert "sales_export.csv" in page.text
    response = loaded.post(
        "/reconcile", data={"period": "2026Q2", "threshold": "0.02"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    return loaded


# --- The empty state -----------------------------------------------------


def test_the_empty_state_explains_what_to_bring(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "No figure yet" in page.text
    assert "sales export" in page.text
    assert "build sheet" in page.text


def test_every_screen_is_reachable_before_any_data_exists(client):
    """A half-set-up database must not 500 anything."""
    for path in ("/", "/import", "/master", "/resolve", "/calendar"):
        assert client.get(path).status_code == 200, path
    # These redirect to the empty state rather than erroring.
    for path in ("/exceptions", "/audit"):
        assert client.get(path, follow_redirects=True).status_code == 200, path


def test_local_first_is_stated_on_every_page(client):
    """An interviewee would not hand over his customer list however nice the
    dashboard looked. A claim like that has to be visible to be believed."""
    for path in ("/", "/import", "/master", "/calendar"):
        assert "Nothing leaves this machine" in client.get(path).text, path


# --- 1. Import ------------------------------------------------------------


def test_the_demo_quarter_loads_and_lists_its_documents(loaded):
    page = loaded.get("/import")
    assert "sales_export.csv" in page.text
    assert "invoice_register.csv" in page.text
    assert "build_sheet.xlsx" in page.text


def test_an_unmistakable_file_imports_without_being_asked_anything(client):
    """A battery master carries chemistry and a pack weight. Nothing about it
    is ambiguous, so asking the user what it is would be ceremony."""
    csv = (
        "sku_code,description,chemistry,bwmr_category,pack_weight_kg,"
        "weight_source,weight_verified_on\n"
        "SE-2W-LFP-48V30,e-2W pack,LFP,EV,11.200,WEIGHED,2026-08-01\n"
    )
    page = client.post(
        "/import/upload",
        files={"files": ("product_list.csv", csv, "text/csv")},
        follow_redirects=True,
    )
    assert page.status_code == 200
    assert "without being asked" in page.text or "without asking" in page.text
    assert "DATASHEET" in page.text

    from ecoepr.db import connect
    from ecoepr import repo

    conn = connect(web.db_path())
    assert [r.master.sku_code for r in repo.list_masters(conn)] == ["SE-2W-LFP-48V30"]


def test_several_files_can_be_dropped_in_at_once(client):
    master = (
        "sku_code,chemistry,bwmr_category,pack_weight_kg,weight_source,"
        "weight_verified_on\nSE-A,LFP,EV,10.000,WEIGHED,2026-08-01\n"
    )
    sales = (
        "invoice_no,invoice_date,customer,sku_code,quantity,unit,category,state\n"
        "INV-1,15-08-2026,Acme,SE-A,10,PCS,EV,Maharashtra\n"
    )
    page = client.post(
        "/import/upload",
        files=[
            ("files", ("battery_master.csv", master, "text/csv")),
            ("files", ("sales_export.csv", sales, "text/csv")),
        ],
        follow_redirects=True,
    )
    assert page.status_code == 200
    assert "battery_master.csv" in page.text
    assert "sales_export.csv" in page.text

    from ecoepr.db import connect

    conn = connect(web.db_path())
    assert conn.execute("SELECT COUNT(*) AS n FROM sales_line").fetchone()["n"] == 1


def test_an_ambiguous_file_is_held_back_for_one_decision(client):
    """A sales export and an invoice register look alike, and only one of them
    is the authoritative source for the filed figure."""
    csv = (
        "Voucher No.,Dt,Item Name,Billed Qty,Per,Net Amount\n"
        "SE/1001,15-08-2026,SE-2W-LFP-48V30,40,PCS,360000\n"
    )
    page = client.post(
        "/import/upload",
        files={"files": ("ledger_dump.csv", csv, "text/csv")},
        follow_redirects=True,
    )
    assert page.status_code == 200
    assert "Which column is which?" in page.text
    assert "needs a decision" in page.text
    # Nothing was loaded while it waits.
    from ecoepr.db import connect

    conn = connect(web.db_path())
    assert conn.execute("SELECT COUNT(*) AS n FROM sales_line").fetchone()["n"] == 0


def test_the_mapping_screen_names_the_columns_it_recognised(client):
    csv = (
        "Voucher No.,Dt,Item Name,Billed Qty,Per,Net Amount\n"
        "SE/1001,15-08-2026,SE-2W-LFP-48V30,40,PCS,360000\n"
    )
    page = client.post(
        "/import/upload",
        files={"files": ("ledger_dump.csv", csv, "text/csv")},
        follow_redirects=True,
    )
    assert "item_name" in page.text and "billed_qty" in page.text
    assert "Pick a column for" not in page.text  # all required ones were found


def test_a_file_missing_a_required_column_says_which_one(client):
    csv = "Voucher No.,Party Name\nSE/1001,Shree Mobility\n"
    page = client.post(
        "/import/upload",
        files={"files": ("broken.csv", csv, "text/csv")},
        follow_redirects=True,
    )
    assert "Pick a column for" in page.text
    assert "quantity" in page.text


def test_a_confirmed_mapping_loads_the_file_and_is_remembered(client):
    csv = (
        "Voucher No.,Dt,Item Name,Billed Qty,Per,Net Amount\n"
        "SE/1001,15-08-2026,SE-2W-LFP-48V30,40,PCS,360000\n"
        "SE/1002,16-08-2026,SE-2W-LFP-48V30,10,PCS,90000\n"
    )
    page = client.post(
        "/import/upload",
        files={"files": ("ledger_dump.csv", csv, "text/csv")},
        follow_redirects=True,
    )
    staged = page.text.split('name="staged" value="')[1].split('"')[0]

    committed = client.post(
        "/import/commit",
        data={
            "staged": staged,
            "kind": "SALES_EXPORT",
            "original_name": "ledger_dump.csv",
            "map_sku_text": "item_name",
            "map_date": "dt",
            "map_quantity": "billed_qty",
            "map_unit": "per",
            "map_invoice_no": "voucher_no",
        },
        follow_redirects=True,
    )
    assert committed.status_code == 200

    from ecoepr.db import connect
    from ecoepr.enums import SourceKind
    from ecoepr.ingest.mapping import load_mapping

    conn = connect(web.db_path())
    assert load_mapping(conn, SourceKind.SALES_EXPORT)["sku_text"] == "item_name"
    assert conn.execute("SELECT COUNT(*) AS n FROM sales_line").fetchone()["n"] == 2


def test_identical_bytes_are_not_imported_twice(client):
    master = (
        "sku_code,chemistry,bwmr_category,pack_weight_kg,weight_source,"
        "weight_verified_on\nSE-A,LFP,EV,10.000,WEIGHED,2026-08-01\n"
    )
    for _ in range(2):
        page = client.post(
            "/import/upload",
            files={"files": ("battery_master.csv", master, "text/csv")},
            follow_redirects=True,
        )
    assert "already loaded" in page.text


def test_removing_a_document_removes_its_lines(loaded):
    from ecoepr.db import connect

    conn = connect(web.db_path())
    before = conn.execute("SELECT COUNT(*) AS n FROM sales_line").fetchone()["n"]
    doc_id = conn.execute(
        "SELECT doc_id FROM source_document WHERE kind = 'SALES_EXPORT'"
    ).fetchone()["doc_id"]

    loaded.post(f"/import/document/{doc_id}/delete", follow_redirects=True)

    conn = connect(web.db_path())
    after = conn.execute("SELECT COUNT(*) AS n FROM sales_line").fetchone()["n"]
    assert after < before


# --- 4. Reconciliation ---------------------------------------------------


def test_reconciling_produces_a_figure_per_category(reconciled):
    page = reconciled.get("/", follow_redirects=True)
    assert "Kilograms placed on market" in page.text
    assert "EV" in page.text and "PORTABLE" in page.text
    assert "223,224.500" in page.text  # the all-faults fixture's EV figure


def test_open_blockers_say_the_figure_is_not_ready_to_file(reconciled):
    page = reconciled.get("/", follow_redirects=True)
    assert "Not ready to file" in page.text


def test_a_run_with_open_blockers_cannot_be_marked_final(reconciled):
    page = reconciled.get("/", follow_redirects=True)
    assert "disabled" in page.text.split("Mark this run final")[0][-200:]


# --- 2. Drill-down -------------------------------------------------------


def test_every_figure_links_to_its_working(reconciled):
    """PRD acceptance criterion 2, first half."""
    category = reconciled.get(f"/run/{_run_id(reconciled)}/category/EV")
    assert category.status_code == 200
    assert "How this number was made" in category.text
    assert "By SKU" in category.text
    assert "Every line" in category.text


def test_every_row_links_to_its_source_document(reconciled):
    """PRD acceptance criterion 2, second half."""
    category = reconciled.get(f"/run/{_run_id(reconciled)}/category/EV")
    line_key = category.text.split('href="/line/')[1].split('"')[0]

    line = reconciled.get(f"/line/{line_key}")
    assert line.status_code == 200
    assert "Source document" in line.text
    assert "SHA-256" in line.text
    assert "As written in the file" in line.text


def test_an_unknown_line_is_a_not_found_page_not_a_crash(reconciled):
    assert reconciled.get("/line/SALES:999999").status_code == 200
    assert "Not found" in reconciled.get("/line/SALES:999999").text
    assert "Not found" in reconciled.get("/line/nonsense").text


# --- 5. Exceptions -------------------------------------------------------


def test_exceptions_are_listed_biggest_first(reconciled):
    page = reconciled.get("/exceptions", follow_redirects=True)
    assert page.status_code == 200
    assert "R4_CATEGORY_CONFLICT" in page.text
    # The largest blocker in the all-faults fixture leads the list.
    assert page.text.index("R4_CATEGORY_CONFLICT") < page.text.index("R2_UNKNOWN_UNIT")


def test_an_exception_shows_its_rule_description_and_next_step(reconciled):
    """Asserts the substance, not the labels around it, so a layout change
    does not fail a test about behaviour."""
    page = reconciled.get("/exceptions", follow_redirects=True)
    # The registry's description, shown under Detail.
    assert "superseded cell-supplier datasheet" in page.text  # R3_STALE_WEIGHT
    # And the suggested fix for it.
    assert "Re-weigh a current production pack" in page.text


def test_resolving_an_exception_keeps_the_note(reconciled):
    from ecoepr.db import connect
    from ecoepr.engine import persist

    conn = connect(web.db_path())
    run = persist.latest_run(conn)
    exc = persist.get_exceptions(conn, run["run_id"])[0]

    reconciled.post(
        f"/exception/{exc.exception_id}/status",
        data={
            "status": "RESOLVED",
            "note": "Corrected the build sheet category and re-checked.",
            "run_id": run["run_id"],
        },
        follow_redirects=True,
    )

    conn = connect(web.db_path())
    after = persist.get_exceptions(conn, run["run_id"])[0]
    assert after.status.value == "RESOLVED"
    assert "Corrected the build sheet" in after.resolution_note


def test_the_exception_filters_work(reconciled):
    run_id = _run_id(reconciled)
    for show in ("all", "open", "blockers"):
        assert (
            reconciled.get(f"/run/{run_id}/exceptions?show={show}").status_code == 200
        )


# --- 3. Resolve ----------------------------------------------------------


def test_the_resolve_queue_lists_unknown_codes_commonest_first(loaded):
    page = loaded.get("/resolve")
    assert page.status_code == 200
    assert "SE-2W-LFP-48V-30AH" in page.text
    assert "Confirm — write the alias" in page.text


def test_confirming_an_alias_empties_the_queue_entry(loaded):
    from ecoepr.db import connect

    page = loaded.get("/resolve")
    sku_text = page.text.split('name="sku_text" value="')[1].split('"')[0]
    sku_id = page.text.split('name="sku_id" value="')[1].split('"')[0]

    loaded.post(
        "/resolve/confirm",
        data={"sku_text": sku_text, "sku_id": sku_id},
        follow_redirects=True,
    )

    after = loaded.get("/resolve")
    assert sku_text not in after.text

    conn = connect(web.db_path())
    assert conn.execute(
        "SELECT COUNT(*) AS n FROM sku_alias WHERE alias_text = ?", (sku_text,)
    ).fetchone()["n"] >= 1


def test_resolving_then_reconciling_increases_the_figure(loaded):
    """The alias loop, through the UI: confirm once and the mass joins."""
    from ecoepr.db import connect
    from ecoepr.engine import persist

    loaded.post("/reconcile", data={"period": "2026Q2"}, follow_redirects=True)
    conn = connect(web.db_path())
    before = {
        c.bwmr_category.value: c.total_mass_kg
        for c in persist.get_categories(conn, persist.latest_run(conn)["run_id"])
    }

    page = loaded.get("/resolve")
    sku_text = page.text.split('name="sku_text" value="')[1].split('"')[0]
    sku_id = page.text.split('name="sku_id" value="')[1].split('"')[0]
    loaded.post(
        "/resolve/confirm",
        data={"sku_text": sku_text, "sku_id": sku_id},
        follow_redirects=True,
    )
    loaded.post("/reconcile", data={"period": "2026Q2"}, follow_redirects=True)

    conn = connect(web.db_path())
    after = {
        c.bwmr_category.value: c.total_mass_kg
        for c in persist.get_categories(conn, persist.latest_run(conn)["run_id"])
    }
    assert after["EV"] > before["EV"]


# --- 6. Battery master ---------------------------------------------------


def test_the_master_screen_counts_what_needs_attention(loaded):
    page = loaded.get("/master")
    assert page.status_code == 200
    assert "need attention" in page.text
    assert "most common failure he sees" in page.text


def test_recording_a_weighing_clears_the_problem(loaded):
    from ecoepr.db import connect

    from ecoepr import repo

    conn = connect(web.db_path())
    rows = [r for r in repo.list_masters(conn) if r.master.pack_weight_kg is None]
    assert rows, "the demo fixture should have a SKU with no weight"
    sku_id = rows[0].master.sku_id

    loaded.post(f"/master/{sku_id}/weigh", data={"weight_kg": "16.800"},
                follow_redirects=True)

    conn = connect(web.db_path())
    master = repo.get_master(conn, sku_id)
    assert master.pack_weight_kg is not None
    assert master.weight_source.value == "WEIGHED"
    assert master.weight_verified_on is not None


def test_a_sku_can_be_added_by_hand(loaded):
    loaded.post(
        "/master/save",
        data={
            "sku_code": "SE-NEW-LFP-24V50",
            "description": "New rack module",
            "chemistry": "LFP",
            "bwmr_category": "INDUSTRIAL",
            "pack_weight_kg": "22.5",
            "weight_source": "WEIGHED",
            "weight_verified_on": "2026-09-01",
            "pieces_per_set": "",
        },
        follow_redirects=True,
    )
    assert "SE-NEW-LFP-24V50" in loaded.get("/master").text


def test_a_blank_weight_is_stored_as_nothing_not_zero(loaded):
    """Those are the states R3 and R4 exist to report; a placeholder would
    hide a blocker instead of raising it."""
    from ecoepr.db import connect

    from ecoepr import repo

    loaded.post(
        "/master/save",
        data={"sku_code": "SE-BLANK-1", "chemistry": "LFP", "pack_weight_kg": "",
              "bwmr_category": ""},
        follow_redirects=True,
    )
    conn = connect(web.db_path())
    row = [r for r in repo.list_masters(conn) if r.master.sku_code == "SE-BLANK-1"][0]
    assert row.master.pack_weight_kg is None
    assert row.master.bwmr_category is None


# --- 7. Audit pack -------------------------------------------------------


def test_the_audit_pack_is_self_contained(reconciled):
    """PRD acceptance criterion 4: method, inputs, hashes, derivation,
    exceptions and resolutions."""
    page = reconciled.get("/audit", follow_redirects=True)
    assert page.status_code == 200
    text = page.text
    assert "Method version" in text
    assert "Input digest" in text
    assert "SHA-256" in text
    assert "Derivation" in text
    assert "Exceptions and resolutions" in text
    assert "sales_export.csv" in text


def test_the_audit_zip_carries_the_same_content_as_csvs(reconciled):
    response = reconciled.get(f"/run/{_run_id(reconciled)}/audit.zip")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"

    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        names = set(archive.namelist())
        assert {
            "audit_pack.html", "run.json", "documents.csv", "figures.csv",
            "derivation.csv", "exceptions.csv", "rules.csv",
        } <= names
        derivation = archive.read("derivation.csv").decode()
        assert "bwmr_category,line_key" in derivation
        assert len(derivation.splitlines()) > 100


def test_the_audit_pack_needs_no_headless_browser(reconciled):
    """It is one self-contained HTML file with a print stylesheet, so a pilot
    machine does not need a 300 MB Chromium for one page of output."""
    page = reconciled.get("/audit", follow_redirects=True)
    assert "@media print" in page.text
    assert "<style>" in page.text  # inline, not a linked stylesheet


# --- Calendar ------------------------------------------------------------


def test_the_calendar_cites_the_rule_behind_every_date(client):
    """A date on a compliance screen is a claim about the law. It carries the
    rule it came from, where the user can read it."""
    page = client.get("/calendar")
    assert page.status_code == 200
    assert "Rule 4(7)" in page.text
    assert "S.O. 4669(E)" in page.text
    assert "S.O. 3984(E)" in page.text
    assert "moef.gov.in" in page.text, "the citation links to the gazette itself"


def test_the_calendar_does_not_invent_a_quarterly_return(client):
    """The screen used to show a producer four quarterly returns a year. The
    Rules impose none; Form 4 binds recyclers and refurbishers."""
    page = client.get("/calendar")
    assert "no statutory date" in page.text.lower()
    assert "Q1 close" in page.text and "Q1 return" not in page.text


def test_a_fully_reconciled_year_is_ready_but_not_called_filed(reconciled):
    """`filed` would claim something about the CPCB portal that this tool
    cannot see. It can only say the working is done."""
    from ecoepr.db import connect
    from ecoepr.engine import persist
    from ecoepr.enums import RunStatus

    conn = connect(web.db_path())
    run = persist.latest_run(conn)
    persist.set_run_status(conn, run["run_id"], RunStatus.FINAL)

    page = reconciled.get("/calendar").text
    assert "reconciled" in page
    assert "quarters final" in page


# --- The figures on the result screens -----------------------------------


def _strip_widths(html: str) -> list[float]:
    import re

    block = html.split('<div class="strip">', 1)
    if len(block) == 1:
        return []
    block = block[1].split("</div>", 1)[0]
    return [float(w) for w in re.findall(r'style="width: ([0-9.]+)%"', block)]


def test_the_composition_strip_fills_its_track_exactly(reconciled):
    """A bar that adds up to 99.98% shows a sliver of empty track at the end
    and reads as a rendering fault in a tool whose whole claim is arithmetic."""
    page = reconciled.get(f"/run/{_run_id(reconciled)}")
    widths = _strip_widths(page.text)
    assert widths, "the run page draws no composition strip"
    assert round(sum(widths), 2) == 100.00


def test_the_strip_says_what_the_hatching_means(reconciled):
    """Texture with no key is decoration. The hatch carries the one share
    that can be totalled honestly - mass in low-confidence categories."""
    page = reconciled.get(f"/run/{_run_id(reconciled)}")
    assert "hatched:" in page.text
    assert "low confidence" in page.text


def test_the_page_never_prints_a_share_of_the_quarter_at_risk(reconciled):
    """`total_mass_at_risk` is documented as deliberately not deduplicated -
    one kilogram can be at risk for two independent reasons - so it has no
    denominator. It may happen to fall under the quarter total, as it does in
    this fixture, but nothing guarantees that, and a percentage built on it
    would be a figure the data cannot support. So it is not published at all.
    """
    run_id = _run_id(reconciled)
    page = reconciled.get(f"/run/{run_id}")

    from ecoepr.engine import persist
    from ecoepr.engine.result import total_mass_at_risk

    conn = web.db()
    at_risk = total_mass_at_risk(persist.get_exceptions(conn, int(run_id)))
    assert at_risk > 0, "the fixture raises exceptions that carry mass"
    assert f"{at_risk:,.3f}" not in page.text, "an un-deduplicated sum was published"
    assert "of the quarter is at risk" not in page.text


def test_exception_bars_are_scaled_to_the_largest_exception(reconciled):
    import re

    page = reconciled.get(f"/run/{_run_id(reconciled)}")
    bars = [float(w) for w in re.findall(r'<i style="width: ([0-9.]+)%">', page.text)]
    assert bars, "the ranked exceptions carry no magnitude bars"
    assert max(bars) == 100.0, "the biggest exception fills its track"
    assert bars == sorted(bars, reverse=True), "bars must follow the R8 ranking"


def test_the_drill_down_draws_the_skus_behind_the_number(reconciled):
    page = reconciled.get(f"/run/{_run_id(reconciled)}/category/PORTABLE")
    widths = _strip_widths(page.text)
    assert widths and round(sum(widths), 2) == 100.00
    assert "SE-PT-LCO-7V4" in page.text
