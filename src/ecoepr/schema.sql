-- EcoEPR schema. SQLite, single file, local to the producer's machine.
--
-- Two deliberate departures from the PRD data model, both forced by the rules:
--
--   1. `battery_master.pack_weight_kg`, `.bwmr_category` and `.weight_source`
--      are NULLable. R3_NO_WEIGHT and R4_NO_CATEGORY are BLOCKER exceptions,
--      so a master row with a missing weight or category has to be
--      representable - that is the exact state the rule exists to catch.
--
--   2. `battery_master.pieces_per_set` is added. R2 must convert SETS to
--      pieces and raise R2_MISSING_SET_SIZE when it cannot; without somewhere
--      to hold a confirmed set size, that rule can only ever fail.
--
-- One modelling choice: the sales export and the invoice register have the
-- same line-level shape (invoice no, date, sku, quantity), and R5 reconciles
-- them against each other, so both live in `sales_line`, discriminated by
-- `source_system`. Production is a genuinely different shape and keeps its own
-- table.
--
-- Monetary and mass columns are declared NUMERIC and carried as Decimal in
-- Python. See quantities.py for why floats are not used.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS battery_master (
    sku_id               INTEGER PRIMARY KEY,
    sku_code             TEXT    NOT NULL UNIQUE,
    description          TEXT,
    chemistry            TEXT    NOT NULL
        CHECK (chemistry IN ('LFP','NMC','NCA','LCO','LTO','LEAD_ACID','OTHER')),
    bwmr_category        TEXT
        CHECK (bwmr_category IS NULL OR
               bwmr_category IN ('PORTABLE','AUTOMOTIVE','EV','INDUSTRIAL')),
    nominal_capacity_kwh NUMERIC,
    pack_weight_kg       NUMERIC CHECK (pack_weight_kg IS NULL OR pack_weight_kg > 0),
    weight_source        TEXT
        CHECK (weight_source IS NULL OR
               weight_source IN ('WEIGHED','DATASHEET','ESTIMATED')),
    weight_verified_on   DATE,
    pieces_per_set       NUMERIC CHECK (pieces_per_set IS NULL OR pieces_per_set > 0),
    notes                TEXT
);

CREATE TABLE IF NOT EXISTS sku_alias (
    alias_id      INTEGER PRIMARY KEY,
    sku_id        INTEGER NOT NULL REFERENCES battery_master(sku_id) ON DELETE CASCADE,
    alias_text    TEXT    NOT NULL,
    source_system TEXT    NOT NULL CHECK (source_system IN ('SALES','PRODUCTION','INVOICE')),
    confirmed_by  TEXT,
    confirmed_on  DATE,
    UNIQUE (alias_text, source_system)
);

CREATE INDEX IF NOT EXISTS idx_sku_alias_sku ON sku_alias(sku_id);

CREATE TABLE IF NOT EXISTS source_document (
    doc_id      INTEGER PRIMARY KEY,
    kind        TEXT    NOT NULL
        CHECK (kind IN ('SALES_EXPORT','BUILD_SHEET','INVOICE','DATASHEET','OTHER')),
    filename    TEXT    NOT NULL,
    -- Whole-file content hash. The audit pack cites this, so a producer can
    -- prove which bytes produced a filed figure.
    sha256      TEXT    NOT NULL,
    imported_on TIMESTAMP NOT NULL,
    row_count   INTEGER NOT NULL,
    UNIQUE (sha256, kind)
);

CREATE TABLE IF NOT EXISTS sales_line (
    line_id       INTEGER PRIMARY KEY,
    doc_id        INTEGER NOT NULL REFERENCES source_document(doc_id) ON DELETE CASCADE,
    source_system TEXT    NOT NULL CHECK (source_system IN ('SALES','INVOICE')),
    row_number    INTEGER NOT NULL,          -- line in the original file, for drill-down
    invoice_no    TEXT,
    invoice_date  DATE,
    customer      TEXT,
    sku_text      TEXT    NOT NULL,          -- raw, exactly as written
    sku_id        INTEGER REFERENCES battery_master(sku_id),
    quantity      NUMERIC,
    unit          TEXT,                      -- raw; R2 parses and validates
    category_text TEXT,                      -- category as THIS source declares it
    state         TEXT,
    value_inr     NUMERIC,
    -- The original row as written, as JSON. The typed columns above are a
    -- convenience for querying and are NULL when a value was unparseable;
    -- this column is the authority, and it is what the rules read. A database
    -- that silently cannot store "31-06-2026" cannot report it either, and
    -- R7_UNREADABLE_DATE exists precisely to report it.
    raw           TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sales_line_doc ON sales_line(doc_id);
CREATE INDEX IF NOT EXISTS idx_sales_line_date ON sales_line(invoice_date);

CREATE TABLE IF NOT EXISTS production_record (
    build_id        INTEGER PRIMARY KEY,
    doc_id          INTEGER NOT NULL REFERENCES source_document(doc_id) ON DELETE CASCADE,
    row_number      INTEGER NOT NULL,
    build_date      DATE,
    sku_text        TEXT    NOT NULL,
    sku_id          INTEGER REFERENCES battery_master(sku_id),
    quantity_built  NUMERIC,
    unit            TEXT,
    category_text   TEXT,
    -- Set only when the line was actually put on a scale. When present this is
    -- the best mass evidence in the building, and R3 prefers it over the
    -- master's datasheet figure.
    weighed_total_kg NUMERIC,
    raw             TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_production_doc ON production_record(doc_id);

CREATE TABLE IF NOT EXISTS reconciliation_run (
    run_id         INTEGER PRIMARY KEY,
    period_start   DATE    NOT NULL,
    period_end     DATE    NOT NULL,
    financial_year INTEGER NOT NULL,
    quarter        INTEGER NOT NULL CHECK (quarter BETWEEN 1 AND 4),
    created_at     TIMESTAMP NOT NULL,
    input_doc_ids  TEXT    NOT NULL,         -- JSON array, the exact documents used
    -- sha256 over the sorted input document hashes and the config. Two runs
    -- with the same digest and method_version must give the same answer.
    input_digest   TEXT    NOT NULL,
    config         TEXT    NOT NULL,         -- JSON, thresholds in force for this run
    status         TEXT    NOT NULL CHECK (status IN ('DRAFT','FINAL')),
    method_version TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS category_result (
    run_id        INTEGER NOT NULL REFERENCES reconciliation_run(run_id) ON DELETE CASCADE,
    bwmr_category TEXT    NOT NULL
        CHECK (bwmr_category IN ('PORTABLE','AUTOMOTIVE','EV','INDUSTRIAL')),
    total_mass_kg NUMERIC NOT NULL,
    unit_count    NUMERIC NOT NULL,
    confidence    TEXT    NOT NULL CHECK (confidence IN ('HIGH','MEDIUM','LOW')),
    -- Every row and weight that produced total_mass_kg. This is what makes
    -- "one click from its working" possible; without it the number is a claim.
    derivation    TEXT    NOT NULL,          -- JSON
    PRIMARY KEY (run_id, bwmr_category)
);

CREATE TABLE IF NOT EXISTS exception (
    exception_id    INTEGER PRIMARY KEY,
    run_id          INTEGER NOT NULL REFERENCES reconciliation_run(run_id) ON DELETE CASCADE,
    rule_code       TEXT    NOT NULL,
    severity        TEXT    NOT NULL CHECK (severity IN ('BLOCKER','WARNING','INFO')),
    mass_at_risk_kg NUMERIC NOT NULL DEFAULT 0,
    affected_refs   TEXT    NOT NULL,        -- JSON
    message         TEXT    NOT NULL,
    suggested_fix   TEXT,
    status          TEXT    NOT NULL DEFAULT 'OPEN'
        CHECK (status IN ('OPEN','RESOLVED','ACCEPTED')),
    resolution_note TEXT,
    -- Stable identity across runs, so a resolution survives a re-import.
    fingerprint     TEXT,
    -- R8 ordering, persisted so the list a user saw is the list the audit pack
    -- shows.
    rank_index      INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_exception_run ON exception(run_id, rank_index);

-- Phase 2: a confirmed header mapping, remembered per source kind.
-- A producer's export has the column names its ERP happens to use, and they
-- do not change between quarters. Asking once and remembering is the whole
-- difference between "import took twenty minutes" and "import took one
-- click" - and an interviewee said a tool that makes his staff re-key will
-- die in a month.
CREATE TABLE IF NOT EXISTS column_mapping (
    mapping_id      INTEGER PRIMARY KEY,
    kind            TEXT    NOT NULL,
    canonical_field TEXT    NOT NULL,
    header          TEXT    NOT NULL,
    confirmed_on    DATE,
    UNIQUE (kind, canonical_field)
);

-- Added in phase 2: lets a resolution survive a re-import.
-- A re-run creates new exception rows, so without a stable identity every
-- "resolved, here is why" note a user wrote would be lost the moment they
-- fixed one file and imported again. The fingerprint is a hash of the rule
-- code plus whatever identifies the thing it is about (SKU, invoice, unit),
-- so persist.py can copy the status and note forward.
CREATE INDEX IF NOT EXISTS idx_exception_fingerprint ON exception(fingerprint);
