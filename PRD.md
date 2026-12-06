# EcoEPR MVP — Product Requirements

**Product:** EcoEPR, the first BatteryMind product
**Owner:** Om Chaudhari · BatteryMind (Aryan Shah, Om Chaudhari, Fenny Shah)
**Status:** Draft for build · 2 December 2026
**Intended use:** hand this file to Claude Code as `PRD.md` at the repo root and build against it phase by phase.

---

## 1. Why this product

Indian battery producers carry an Extended Producer Responsibility obligation under the Battery Waste Management Rules. The obligation stays with the producer even after a recycler is paid. Producers meet it by filing a return declaring how many kilograms of battery they placed on the market, by category, and by surrendering EPR certificates against a recovery target.

Across sixteen customer interviews, the binding constraint was not the portal. It was that **the number being filed is not defensible.**

> "Three departments give three different numbers and somebody has to sit in a room and reconcile them." — compliance contact, industrial pack maker

> "Product-level weight data. If the weight is wrong, every downstream calculation is wrong." — EPR consultant, on the most common failure he sees

> "The portal cross-checks your entries. If the weight on the invoice does not match the weight on the manifest, the Generate Certificate button does not activate." — registered recycler

Three further interviews said directly that any product requiring dealers or scrap collectors to scan and upload will fail, because those parties earn nothing from the scan. **The MVP therefore stays inside the producer's own office and asks no third party to change behaviour.**

## 2. Who it is for

**Primary user — compliance owner at a small-to-mid lithium pack maker.** Often one person coordinating with an external consultant. Has Tally or similar, a production build sheet, and a spreadsheet. Not technical. Measured on the return going out correctly and on time.

**Secondary user — the external EPR consultant.** Works across several clients. Wants a filing calendar, a document repository and an audit trail. Explicitly does not want a black-box obligation calculator.

**Not a user in the MVP:** dealers, scrap aggregators, recyclers, OEM warranty teams.

## 3. The job to be done

> Produce one defensible kilograms-placed-on-market figure per battery category per quarter, where every part of that figure can be traced to the document it came from, and where anything that would cause a portal rejection is surfaced before filing.

## 4. Scope

### In scope
- Ingest sales, production and invoice records from files the producer already keeps
- Maintain a battery master mapping SKU to chemistry, category and weight
- Normalise SKU aliases, units and categories across systems
- Reconcile quantities across sources and compute mass by category
- Detect and rank exceptions that would block certificate generation
- Produce an audit pack and a filing calendar
- Run locally on the producer's own machine, with no data leaving it by default

### Explicitly out of scope for the MVP
- Submitting anything to the CPCB portal. There is no public API, and credentials are the producer's.
- Custody tracking, consignment handover, recycler confirmation — this is the next product.
- Residual health scoring — phase two, different buyer.
- Material marketplace.
- Mobile app, multi-tenant SaaS, billing.
- Any feature that requires a dealer or collector to take an action.

### A constraint that is a feature
One interviewee said he would not give a startup his customer list and pricing data because the dashboard looked nice. **Local-first is a requirement, not an optimisation.** The MVP runs as a desktop-local application against a local database. No telemetry, no cloud sync. Make this visible in the UI.

## 5. Data model

```
BatteryMaster
  sku_id              PK
  sku_code            text        as written in the source system
  description         text
  chemistry           enum        LFP | NMC | NCA | LCO | LTO | LEAD_ACID | OTHER
  bwmr_category       enum        PORTABLE | AUTOMOTIVE | EV | INDUSTRIAL
  nominal_capacity_kwh  numeric   nullable
  pack_weight_kg      numeric
  weight_source       enum        WEIGHED | DATASHEET | ESTIMATED
  weight_verified_on  date        nullable
  notes               text

SkuAlias
  alias_id            PK
  sku_id              FK -> BatteryMaster
  alias_text          text        the other spelling or product code
  source_system       enum        SALES | PRODUCTION | INVOICE
  confirmed_by        text
  confirmed_on        date

SourceDocument
  doc_id              PK
  kind                enum        SALES_EXPORT | BUILD_SHEET | INVOICE | DATASHEET | OTHER
  filename            text
  sha256              text        content hash, for the audit trail
  imported_on         timestamp
  row_count           int

SalesLine
  line_id             PK
  doc_id              FK -> SourceDocument
  invoice_no          text
  invoice_date        date
  customer            text
  sku_text            text        raw, as written
  sku_id              FK nullable resolved
  quantity            numeric
  unit                enum        PCS | SETS | KG
  state               text
  value_inr           numeric     nullable

ProductionRecord
  build_id            PK
  doc_id              FK -> SourceDocument
  build_date          date
  sku_text            text
  sku_id              FK nullable
  quantity_built      numeric
  weighed_total_kg    numeric     nullable, when the line was actually weighed

ReconciliationRun
  run_id              PK
  period_start        date
  period_end          date
  created_at          timestamp
  input_doc_ids       json        the exact SourceDocuments used
  status              enum        DRAFT | FINAL
  method_version      text        so an old run stays reproducible

CategoryResult
  run_id              FK
  bwmr_category       enum
  total_mass_kg       numeric
  unit_count          numeric
  confidence          enum        HIGH | MEDIUM | LOW
  derivation          json        the rows and weights that produced it

Exception
  exception_id        PK
  run_id              FK
  rule_code           text
  severity            enum        BLOCKER | WARNING | INFO
  mass_at_risk_kg     numeric
  affected_refs       json
  message             text
  suggested_fix       text
  status              enum        OPEN | RESOLVED | ACCEPTED
  resolution_note     text
```

## 6. Reconciliation rules

This section is the product. Implement each rule as a named, individually testable function that returns results plus exceptions. The rule code must appear in the UI next to every exception, so a user can look it up.

### R1 — SKU resolution
Match `sku_text` to a `BatteryMaster` row via exact match, then alias table, then normalised match (case-fold, strip punctuation and whitespace, collapse spaces), then fuzzy match above a similarity threshold.
A fuzzy match is **never** applied silently. It is proposed to the user, and on confirmation it is written to `SkuAlias` so the same spelling resolves automatically next time.
*Exception `R1_UNRESOLVED_SKU`, severity BLOCKER.* The same physical pack sold under two product codes was volunteered by two separate interviewees as a real and recurring problem.

### R2 — Unit normalisation
Convert every quantity to pieces. `SETS` requires a pieces-per-set on the master. `KG` lines bypass weight resolution and contribute mass directly.
*Exception `R2_UNKNOWN_UNIT`, BLOCKER. `R2_MISSING_SET_SIZE`, BLOCKER.*

### R3 — Weight resolution
For each SKU, pick the pack weight by source precedence: `WEIGHED` > `DATASHEET` > `ESTIMATED`.
*Exception `R3_ESTIMATED_WEIGHT`, WARNING — flag mass at risk.*
*Exception `R3_STALE_WEIGHT`, WARNING — `weight_verified_on` older than 12 months, or null.*
*Exception `R3_NO_WEIGHT`, BLOCKER.*
A consultant named stale product-level weight as the single most common failure he sees, so this rule must be loud rather than polite.

### R4 — Category assignment
Resolve each SKU to a BWMR category from the master.
*Exception `R4_NO_CATEGORY`, BLOCKER.*
*Exception `R4_CATEGORY_CONFLICT`, BLOCKER — the same SKU carries different categories across source systems or across periods.*

### R5 — Quantity reconciliation
For each SKU and period, compare sales quantity, production quantity and invoice quantity.
*Exception `R5_QTY_VARIANCE`, WARNING below a configurable threshold (default 2%), BLOCKER above it.* Report the variance in both units and kilograms.

### R6 — Mass computation
`total_mass_kg` per category = Σ (resolved pieces × resolved pack weight), plus direct-mass lines from R2.
Confidence is `HIGH` when every contributing weight is `WEIGHED`, `MEDIUM` when any is `DATASHEET`, `LOW` when any is `ESTIMATED` or stale.

### R7 — Integrity checks
*`R7_DUPLICATE_LINE`* — same invoice number, SKU, quantity and date appearing more than once. BLOCKER.
*`R7_NONPOSITIVE_QTY`* — zero or negative quantity without a matching credit note. WARNING.
*`R7_OUT_OF_PERIOD`* — invoice date falls outside the run period. INFO.
*`R7_ORPHAN_PRODUCTION`* — built but never sold within the window. INFO.

### R8 — Exception ranking
Order the exception list by `mass_at_risk_kg` descending, BLOCKERs above WARNINGs. The user must see the biggest problem first, not the first problem alphabetically.

## 7. Screens

1. **Import** — drag files in, pick the source kind, see rows parsed and the content hash. Show plainly that files stay on this machine.
2. **Battery master** — a table of SKUs with chemistry, category, weight, weight source and verification date. Inline edit. Rows with estimated or stale weights are visually marked.
3. **Resolve** — the queue of unresolved SKUs and proposed alias matches, one decision per row, keyboard-driven. This is where the human work actually happens, so make it fast.
4. **Reconciliation** — the number, per category, with confidence. Click any figure to drill down to the contributing rows and from a row to its source document.
5. **Exceptions** — the ranked list, with rule code, mass at risk, suggested fix, and resolve or accept with a note.
6. **Audit pack** — generate a PDF plus a zip: the figures, the method version, input document hashes, the full derivation, and every exception with its resolution.
7. **Calendar** — filing dates with a countdown, and which run is attached to each.

Design note: one interviewee said he would walk away if the compliance logic were a black box. **Every number on screen must be one click from its working.** There is no screen in this product that shows a figure without a path to its derivation.

## 8. Architecture

- **Language:** Python 3.11+
- **Core:** pandas for the reconciliation engine, pure functions per rule, no I/O inside rule code
- **Storage:** SQLite, single file, in a user-chosen folder
- **API:** FastAPI, bound to localhost only
- **UI:** React served from the same process, or server-rendered templates if that gets to working software faster
- **Ingest adapters:** CSV and XLSX first; a Tally export adapter second
- **Packaging:** a single command to run, and a one-file build for the pilot machine
- **Testing:** pytest, with a fixture producer whose correct answer is known

Rule code must be importable and runnable headless, so the engine can be tested without the UI.

## 9. Build phases

**Phase 0 — Fixture and harness.** Synthetic producer generator (section 10), SQLite schema, test harness. *Done when:* a synthetic quarter can be generated with injected faults and the expected answer known.

**Phase 1 — Engine.** Rules R1 to R8, headless. *Done when:* running the engine on the fixture reproduces the known mass per category and finds every injected fault, with no false blockers.

**Phase 2 — Ingest and master.** CSV/XLSX import with hashing, battery master CRUD, alias persistence. *Done when:* a real messy export imports and the resolve queue is workable.

**Phase 3 — UI.** The seven screens, with drill-down everywhere. *Done when:* a non-technical user reaches a final number from raw files without help.

**Phase 4 — Audit pack and calendar.** *Done when:* the pack is complete enough that the consultant interviewee's stated requirements are met — traceable figures, documented method, resolved exceptions.

**Phase 5 — Tally adapter.** *Done when:* a Tally export maps without manual column mapping.

## 10. Data

### 10.1 Synthetic data — the main input for the MVP

There is no public dataset of Indian pack makers' invoices, and there should not be. Build a generator.

`tools/make_fixture.py` emits three files for a chosen quarter — a sales export, a build sheet and an invoice register — for a fictional pack maker, plus a ground-truth answer file.

It must inject the faults the interviews actually described, each independently toggleable:
- the same pack under two or three different product codes
- a weight carried from a superseded cell supplier datasheet
- a SKU with no weight at all
- a category that differs between the sales system and the build sheet
- a 3% quantity variance between production and sales
- duplicated invoice lines
- quantities in sets where the rest are pieces

Ground the volumes and the product mix in real registration data so the fixture is plausible rather than arbitrary — see 10.3.

### 10.2 Regulatory reference data — real, public, needed

The CPCB EPR Battery portal publishes rules and guidance as open PDFs. These define the categories, the targets, and the portal's own field structure, which is what the rejection rules must mirror.

- [EPR Battery portal](https://eprbattery.cpcb.gov.in/) — Battery Waste Management Rules 2022 with the 2023, 2024 and 2025 amendments; the SOP for EPR certificate generation and EPR targets
- [Guidance Manual for Producers](https://eprbattery.cpcb.gov.in/upload/adminDoc/GuidanceManuals/Guidance%20Manual%20Producers.pdf) — read this before writing R4 and R7; it describes the fields the producer actually submits
- [Guidance Manual for Recyclers](https://eprbattery.cpcb.gov.in/upload/adminDoc/GuidanceManuals/Guidance%20Manual%20Recyclers.pdf) — relevant to the custody product, not this one
- [CPCB list of all EPR portals](https://cpcb.gov.in/all-epr-portals-of-cpcb/)
- [Haryana SPCB SOP for battery waste](https://hspcb.org.in/uploads/pages/sops_for_battery_waste_67a996041a445.pdf) — a state-level SOP, useful for the procedural detail

**Known limitation:** the portal exposes no public CSV, API or registry download. Producer and recycler accounts sit behind login. There are "Registration Issued" and "National Dashboard" links whose contents I could not confirm — worth one manual look, since a public registry would be useful for the custody product later.

### 10.3 Volume and mix data — real, public, for grounding the fixture

- [Vahan vehicle registrations, India](https://ckan.transport-data.org/dataset/vahan-vehicle-registrations-india) — CKAN dataset, registrations by category
- [Dataful EV registration datasets](https://dataful.in/datasets/21576/) — Vahan-derived, structured
- [EVreporter monthly EV sales trend](https://evreporter.com/indias-electric-vehicle-sales-trend-may-2026/) — monthly e-2W and e-3W splits
- [JMK Research EV penetration](https://jmkresearch.com/indias-ev-penetration-reached-8-5-in-fy2025-26/) — annual context
- [Down To Earth e-rickshaw analysis](https://www.downtoearth.org.in/energy/india-on-e-wheels-e-rickshaws-powering-electric-mobility-growth-in-several-states-finds-dte-analysis) — state-level e-3W distribution, useful for the Maharashtra and Delhi-NCR focus

### 10.4 Battery health datasets — phase two only, not needed for this MVP

Listed so they are not re-researched later.

- [Real-world dataset, 300 mass-produced EV battery packs](https://ieee-dataport.org/documents/real-world-battery-dataset-comprising-operational-data-battery-packs-300-mass-produced) — the dataset behind Liu et al. 2025, *Nature Communications* 16, [10.1038/s41467-025-56485-7](https://www.nature.com/nature-index/article/10.1038/s41467-025-56485-7)
- [Oxford Battery Degradation Dataset 1](https://intelligent-earth.ox.ac.uk/node/4512301)
- [EV Lithium-Ion Battery State of Health, Mendeley](https://data.mendeley.com/datasets/7ctkcfnsdw/1) and [the temperature variant](https://data.mendeley.com/datasets/sxtrrxkbmm)
- [Battery degradation datasets, two chemistries, Mendeley](https://data.mendeley.com/datasets/v8k6bsr6tf/1)
- [Overview of publicly available degradation datasets](https://arxiv.org/pdf/2403.13694) — survey, start here when phase two begins
- [Li-ion battery data and where to find it](https://www.pure.ed.ac.uk/ws/files/206117798/Batteries_Li_ion_battery_data_and_where_to_find_it_final_draft_.pdf)

**Important caveat:** none of these cover Indian low-speed e-2W and e-3W packs, which is the target segment, and most assume connected-vehicle telemetry those packs do not produce. The health score cannot be validated on public data alone. Treat that as an open problem, not a solved one.

## 11. Acceptance criteria for the MVP as a whole

1. A producer's three messy exports go in and one figure per category comes out.
2. Every figure is one click from the rows and weights that produced it, and each row is one click from its source document.
3. Every injected fault in the fixture is caught, with no false blockers.
4. The audit pack is self-contained: method, inputs, hashes, derivation, exceptions and resolutions.
5. Nothing leaves the machine. Demonstrable with the network off.
6. A non-technical compliance owner completes a quarter unaided in under an hour.

## 12. Open questions

- **Price.** The working figure is **₹20,000 per producer per year** for the
  platform subscription, with a transaction-based fee on custody proposed for
  phase two. Break-even on that number is about 7 paying producers. This
  supersedes an earlier ₹1.2 lakh per year plus ₹3 per kg assumption, which
  came from our own Year-1 cost plan rather than from the market; the two
  figures were in circulation at once and disagreed by roughly six times, so
  the Wege Prize Phase 02 figure is now the single source.
  **Still the biggest gap.** Across sixteen interviews nobody named a price
  and two declined to discuss it, so ₹20,000 is a proposal, not a validated
  willingness to pay. Set against the ₹50K–2L producers are estimated to
  spend on EPR consultancy each year, it is deliberately well under what the
  work currently costs them. Test it with the first pilot. It does not block
  the build.
- **Variance threshold.** The 2% default in R5 is a guess. Set it with the first pilot producer.
- **Tally export shape.** Needs one real export before the adapter can be written properly.
- **Portal field mapping.** ~~Confirm against the Producers guidance manual
  that the categories in R4 match the submission form exactly.~~ **Closed
  2026-12-06.** The four categories match rule 3(1), clauses (b) automotive,
  (j) electric vehicle, (r) industrial and (t) portable, unamended through
  S.O. 958(E) of 24 February 2025. The portal's own producer manual takes
  sales data per quarter in **kilograms**, by battery type drawn from
  Schedule II, which is what the engine produces.
- **Filing dates.** **Closed 2026-12-06, and we had them wrong.** The build
  assumed a quarterly producer return due 30 days after each quarter. There is
  none. A producer files Form 1(C) — "return regarding Battery placed in
  market", carrying the type, total number and weight — on or before 30 June
  each year for the preceding financial year (rule 4(7), as substituted by
  S.O. 4669(E) of 25 October 2023), and Form 3, the annual return, by 30 June
  of the following financial year (rule 4(11)). Form 4 quarterly returns bind
  recyclers (rule 9(3)) and refurbishers (rule 8(3)), not producers.
  Quarterly reconciliation stays as the working rhythm; it is not a deadline.
- **The portable weight test.** ~~Rule 3(1)(t) makes "less than five
  kilograms" part of the definition of a portable battery.~~ **Closed
  2026-12-06:** implemented as `R4_PORTABLE_OVER_5KG`, with severity decided
  at runtime by the quality of the weight evidence. The fixture grew a
  seventeenth fault to exercise it — a 540 g handheld pack recorded as
  5.400 kg, which inflates the portable return line by 96 tonnes and is
  invisible to every other rule, because nothing about the weight itself
  looks wrong.

## 13. Interview evidence behind each major decision

| Decision | Evidence |
|---|---|
| Reconciliation before custody | Four interviews named the number as the problem; three said dealers and collectors will not scan |
| Read from existing books, never re-key | "If it is another portal where my staff types the same invoice number twice, it will die in a month" |
| Weight provenance is a first-class field | "Product-level weight data… if the weight is wrong, every downstream calculation is wrong" |
| Mismatch detection before filing | "If the weight on the invoice does not match the weight on the manifest… the Generate Certificate button does not activate" |
| Local-first, no cloud by default | "I am not giving a startup my customer list and my pricing data because the dashboard looks nice" |
| No black-box calculation | "What I do not need is a black-box EPR obligation calculator that gives a number without showing its assumptions" |
| Speed over thoroughness in the UI | "If registering one incoming lot takes twenty minutes, my team will go back to WhatsApp and a notebook" |

---

## Implementation notes — departures from this document

Recorded here so the gap between the spec and the code is explicit. See
`README.md` for the reasoning behind each.

1. **`BatteryMaster.pieces_per_set` added.** R2 must raise
   `R2_MISSING_SET_SIZE`, which is unimplementable with nowhere to hold a
   confirmed set size.
2. **`pack_weight_kg`, `bwmr_category` and `weight_source` are nullable.**
   `R3_NO_WEIGHT` and `R4_NO_CATEGORY` are BLOCKERs, so the state they report
   has to be representable.
3. **`SalesLine` holds both the sales export and the invoice register**,
   discriminated by a `source_system` column, because R5 reconciles them
   against each other and they have the same line-level shape.
4. **`SalesLine.raw` and `ProductionRecord.raw` added** — the original row as
   JSON. A typed column cannot store `31-06-2026`, and a database that cannot
   store it cannot report it either.
5. **`ReconciliationRun.input_digest` and `.config` added.** The digest makes
   reproducibility testable; storing the config means the R5 threshold can be
   changed with a pilot producer without making past filings irreproducible.
6. **Three rule codes added** beyond section 6: `R2_UNREADABLE_QTY`,
   `R7_UNREADABLE_DATE`, and the `R5_QTY_VARIANCE` runtime severity. They are
   marked `added=True` in the registry.
7. **R3 precedence also considers production weighings.** Section 6 gives a
   precedence order but the master carries only one weight; a build-sheet line
   that was actually put on a scale is the `WEIGHED` candidate that order is
   for.
8. **Staleness is evaluated as of the period end**, not the current date, so
   re-running a past quarter reproduces its exceptions.
9. **The fixture also emits `battery_master.csv`.** Section 10.1 names three
   files; the master has to come from somewhere until phase 2 gives it a CRUD
   screen, and a spreadsheet is how producers actually hold it.
