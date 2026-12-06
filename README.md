# EcoEPR

Defensible EPR reconciliation for Indian battery producers. Local-first: nothing
in this package opens a network socket, and the database is a single SQLite file
in a folder you choose.

**The job:** produce one defensible kilograms-placed-on-market figure per
battery category per quarter, where every part of that figure traces to the
document it came from, and where anything that would cause a portal rejection
surfaces before filing.

See [PRD.md](PRD.md) for the product requirements and the customer evidence
behind each decision.

## Status

**Phase 0 and Phase 1 complete.** The synthetic producer generator, the SQLite
schema, the rules R1–R8 and the test harness are done and green. There is no
API and no UI yet.

| Phase | What | State |
|---|---|---|
| 0 | Fixture generator, schema, harness | done |
| 1 | Rules R1–R8, headless engine | done |
| 2 | Real ingest, battery master CRUD, alias persistence | partial — readers, hashing and alias writes exist; no column mapping or CRUD |
| 3 | The seven screens | not started |
| 4 | Audit pack and filing calendar | not started |
| 5 | Tally adapter | not started (needs one real export first) |
| — | Residual health score, trained on real data | done — see the model card |

Phase 1 is done when "running the engine on the fixture reproduces the known
mass per category and finds every injected fault, with no false blockers." Both
halves are asserted in `tests/test_engine_acceptance.py`.

## The site

`docs/` is a static page about the product, published by GitHub Pages at
<https://omchaudhar.github.io/batterymind-ecoepr/>. It carries the real
screenshots, the validated numbers, and `docs/sample-data/` — a 46-line
quarter with six faults injected, small enough to read and enough to make six
distinct rules fire.

## Quick start

```bash
uv sync
```

```bash
uv run pytest
```

Run the application. It binds to 127.0.0.1 and opens nothing else:

```bash
uv run python -m ecoepr.web.app
```

Then open http://127.0.0.1:8371 and use **Load the demo quarter** to see it
working before importing anything real. Data lives in `~/.ecoepr` unless
`ECOEPR_DATA` says otherwise.

Generate a quarter and reconcile it headless:

```bash
uv run python tools/make_fixture.py --quarter 2026Q2 --seed 42 --faults all --out /tmp/fx
```

```bash
uv run python -m ecoepr.engine.run --input /tmp/fx --period 2026Q2
```

A clean quarter, which must come out with zero exceptions and HIGH confidence:

```bash
uv run python tools/make_fixture.py --quarter 2026Q2 --seed 42 --faults none --out /tmp/clean && uv run python -m ecoepr.engine.run --input /tmp/clean --period 2026Q2
```

`fixtures/golden_2026Q2/` holds one committed generated quarter with every
fault enabled, including its `ground_truth.json`.

## The seven screens

| Screen | Path | What it is for |
|---|---|---|
| Import | `/import` | Drop a file, confirm which column is which, see the content hash. The mapping is remembered per source kind. |
| Battery master | `/master` | SKU to chemistry, category and weight, with the problems counted. "Weighed" is one click because it clears both an estimate and a stale date. |
| Resolve | `/resolve` | Unknown product codes, commonest first, keyboard-driven. Confirming writes an alias. |
| Reconciliation | `/` | The figure per category with its confidence. Every tile links to its working. |
| Exceptions | `/run/{id}/exceptions` | Ranked by severity then mass at risk. Resolve or accept, with a note that survives a re-import. |
| Audit pack | `/run/{id}/audit` | Self-contained HTML, plus a `.zip` of CSVs. |
| Calendar | `/calendar` | Both producer returns (30 June) with their rule citations, and the four quarter closes, which carry no legal date. |
| Health score | `/health` | SoH for a used pack from one discharge log, with its error band and the model's limits. |

## The health score

A real model, trained on real data from two unalike corpora, validated two
ways.

| Dataset | Cells | Chemistry | Ambient | Cycles |
|---|---|---|---|---|
| NASA PCoE (Saha & Goebel, 2007) | 4 | LCO 18650 cylindrical, 2.0 Ah | 24 °C | 636 |
| Oxford Degradation 1 (Birkl, 2017) | 8 | LCO/NMC pouch, 740 mAh | 40 °C | 519 |

Checksums and licences in `data/health/SOURCE.md`.

| Validation | What it asks | MAE | R² |
|---|---|---|---|
| Predict the mean | the floor any model must beat | 7.89 pp | — |
| Random split | the flattering number | 0.48 pp | — |
| Leave-one-**cell**-out | an unseen cell, chemistry already known | 2.04 pp | 0.902 |
| **Leave-one-dataset-out** | **a battery unlike any in training** | **6.31 pp** | **0.351** |

**The last row is the one that matters** and the one the UI quotes, because a
producer's returned pack is a chemistry the model has never seen. Broken out:

- trained on Oxford, predicting NASA — 6.74 pp, R² 0.37
- trained on NASA, predicting Oxford — 5.78 pp, **R² −0.08: no better than
  guessing the average**

That second line is why the second dataset was worth the trouble. The
NASA-only model shipped earlier reported 3.08 pp and looked fine; measured
against a different chemistry it carries no signal at all. A single-corpus
SoH model cannot tell you it has this problem.

### Two things this measurement changed

**Model selection.** Ridge wins leave-one-cell-out (1.65 pp) and then misses
by ~100 pp on an unseen chemistry — a linear fit extrapolates without bound,
and the two corpora sit on a 3× different capacity scale. Trees saturate at
their leaf values and degrade gracefully instead. Selection is therefore made
on the transfer test, because deployment is always the held-out-dataset case.

**Features.** Absolute amp-hours and seconds scale with cell size, so
scale-free shape ratios were added. They improved cell-wise R² from 0.877 to
0.902 but barely moved transfer — worth having, not a solution.

### Deliberate constraints

- **No capacity test.** Every feature comes from one ordinary discharge log.
- **No cycle count.** A pack back from an e-rickshaw fleet has no known
  history; including cycle index scored *worse* (2.47 pp).

### Where it should not be trusted

Both corpora are laboratory cells on a bench. Indian e-2W and e-3W packs are a
third case again, in a rickshaw rather than a thermal chamber, so expect worse
than 6.31 pp. `data/health/MODEL_CARD.md` has the full card.

Rebuild and retrain:

```bash
uv run --group ml python tools/prepare_health_dataset.py --nasa <dir> --oxford <file.mat> --out data/health/cycles.csv
```

```bash
uv run --group ml python tools/train_health_model.py
```

The application never imports scikit-learn: training exports a JSON model and
the app does inference in pure numpy, so the model is a file a person can
open.

## The rules

Each rule is a pure function in its own module, returning a frame plus the
exceptions it found. No rule performs I/O. The pipeline order is asserted by
`require_columns` in each rule:

```
r7_dates → R1 → R2 → R3 → R4 → R5 → R6 → r7_integrity → R8
```

| Rule | Concern | Codes |
|---|---|---|
| R1 | SKU resolution: exact → alias → normalised → fuzzy | `R1_UNRESOLVED_SKU` |
| R2 | Unit normalisation to pieces, with a KG bypass | `R2_UNKNOWN_UNIT`, `R2_MISSING_SET_SIZE`, `R2_UNREADABLE_QTY` |
| R3 | Weight resolution by source precedence | `R3_NO_WEIGHT`, `R3_ESTIMATED_WEIGHT`, `R3_STALE_WEIGHT` |
| R4 | BWMR category assignment | `R4_NO_CATEGORY`, `R4_CATEGORY_CONFLICT` |
| R5 | Quantity reconciliation across three sources | `R5_QTY_VARIANCE` |
| R6 | Mass computation and confidence | — |
| R7 | Integrity: dates, duplicates, orphans | `R7_DUPLICATE_LINE`, `R7_NONPOSITIVE_QTY`, `R7_OUT_OF_PERIOD`, `R7_ORPHAN_PRODUCTION`, `R7_UNREADABLE_DATE` |
| R8 | Ranking: severity, then mass at risk | — |

Every code is registered once in `src/ecoepr/engine/registry.py` with its
severity, description and suggested fix, because the PRD requires the code to
be lookup-able from the UI. Three codes there are marked `added=True` — they are
not in the PRD, and cover failures its rule text implies but does not name.

## Decisions worth knowing before you change anything

**Mass is `Decimal`, never `float`.** A 2% variance threshold on a tonnage
figure must not be decided by binary float noise, and a producer who cannot
reproduce last quarter's number to the gram has no audit trail. See
`src/ecoepr/quantities.py`.

**Fuzzy matches are proposed, never applied.** R1 resolves deterministically or
blocks with ranked candidates. Only user confirmation writes a `SkuAlias`. Two
interviewees independently named the same pack sold under two product codes as a
recurring problem, which is exactly where a confident automatic match moves mass
between categories unnoticed.

**Staleness is measured against the period end, not today.** Re-running an old
quarter must reproduce the exceptions it had at filing time, or the audit trail
is worthless.

**Thresholds are config and travel with the run.** The 2% in R5 is the PRD's own
guess, to be set with the first pilot producer. It lives in
`ReconciliationConfig` and is stored on `ReconciliationRun`, so changing it
cannot make last quarter's filing irreproducible.

**Confidence is the worst contributing weight, not an average.** One estimated
weight makes its category LOW. Averaging is how a single stale datasheet
disappears into a category and gets filed.

**Rows are annotated, never dropped.** A line R1 could not resolve stays in the
frame with a null `sku_id` so later rules can still count the mass it puts at
risk. Dropping bad rows would make the headline figure look cleaner and be
wrong.

**Duplicates are sought within a source, never across sources.** The same
invoice line in the sales export and the invoice register is the cross-check R5
depends on, not a duplicate.

**Telemetry is disabled by hand.** FastAPI 0.165 ships OpenTelemetry
instrumentation on by default. No exporter is installed and `auto_configure` is
off, so nothing can leave today — but this product's one promise must not rest
on a default or on a dependency staying absent, so every channel is switched
off explicitly in `web/app.py` and `tests/test_local_first.py` fails if that
changes.

**A resolution survives a re-import.** Each exception carries a fingerprint of
its rule code plus whatever identifies the thing it is about, so fixing one
file and re-importing does not wipe the notes a user wrote. Nobody writes a
second note after losing the first.

**The calendar's dates are verified, and verifying them found a bug.** Until
2026-12-06 the screen showed a producer four quarterly returns a year, each due
thirty days after the quarter ended. No such obligation exists. A producer owes
two returns, both annual, both on 30 June: Form 1(C) under rule 4(7) (as
substituted by S.O. 4669(E) of 25 October 2023) and Form 3 under rule 4(11).
The Form 4 quarterly return binds recyclers and refurbishers, not producers.
Quarters remain on the screen as the producer's own close, with no due date and
a line saying so. Every date now carries its rule where the user can read it.

## Layout

```
src/ecoepr/
  quantities.py   Decimal helpers, unit conversion, the KG bypass
  dates.py        strict parsing; Indian FY and quarter arithmetic
  enums.py        controlled vocabularies and the three orderings
  models.py       dataclasses mirroring the tables
  schema.sql      SQLite DDL
  db.py           connection, migration, Decimal/date adapters
  ingest/         all I/O: readers (with sha256), column mapping, loaders
  engine/         the rules, the registry, the orchestrator, persistence
  repo.py         battery master and alias maintenance
  filing_calendar.py  statutory deadlines, cited, with a countdown
  auditpack.py    self-contained HTML + zip, no headless browser
  web/            FastAPI app, templates, one stylesheet
tools/
  make_fixture.py synthetic producer generator
tests/
  builders.py              unit-test builders for one rule at a time
  conftest.py              full-path harness: files → SQLite → engine
  test_engine_acceptance.py the PRD's phase-1 done criteria
```

## What data this repo contains

**None that is real.** Everything the engine has ever been run against is
synthetic, generated by `tools/make_fixture.py`. No dataset was downloaded, no
URL in the PRD was fetched, and the package makes no network call.

| Thing | Where it came from | Safe to quote? |
|---|---|---|
| SKUs, pack weights, capacities | Invented, chosen to be plausible | **No** |
| Product mix / sales volumes | Invented. Shaped only by "e-2W and e-3W dominate"; Vahan and EVreporter were *not* fetched | **No** |
| Customers, invoice numbers, states | Invented | **No** |
| The 4 BWMR categories | Verified against rule 3(1)(b)(j)(r)(t) of the Rules | Yes, quoted in `enums.py` |
| Chemistry list | Copied from the PRD text | Not yet verified |
| Filing deadlines | Verified: rule 4(7), rule 4(11), Form 3 heading | Yes, cited on the calendar screen |
| The 2% R5 threshold | The PRD's own stated guess | No, it is config pending a pilot |
| **Health-score training data** | **Real** — NASA PCoE, see above | Yes, with its limits stated |

So the engine is proven correct *against a fixture whose answer is known by
construction*. That is the right thing to prove at this stage, and it is a
different claim from "proven correct against real producer data", which
nothing here supports.

## The fixture generator

`ground_truth.json` is computed **by construction**, not by running the engine:
as each sales line is emitted the generator already knows whether it will
contribute mass, how much, and on what weight evidence. A ground truth derived
from the engine would only prove the engine agrees with itself. The confidence
calculation is deliberately reimplemented in the generator rather than imported,
for the same reason.

Seven faults come from the PRD; nine more exist so that every registered rule
code can be triggered, which
`test_every_registered_rule_code_is_exercised` enforces. Each fault records the
`collateral` codes it legitimately also causes, so a test can enable one fault
and assert no *unrelated* blocker fires.

```bash
uv run python tools/make_fixture.py --faults prd --quarter 2026Q2 --seed 1 --out /tmp/prd-only
```

`--faults` takes `all`, `prd`, `none`, or a comma-separated list.

## Not in this repo, on purpose

Submitting to the CPCB portal (no public API, and the credentials are the
producer's), custody tracking, residual health scoring, a material marketplace,
a mobile app, multi-tenant SaaS, billing, and anything requiring a dealer or
collector to take an action.

## Open questions

Carried from PRD section 12, none of them blocking this phase:

- **Price.** ₹20,000/producer/year, break-even near 7 producers. A proposal,
  not validated: nobody named a figure across sixteen interviews. Biggest gap.
- **Variance threshold.** The 2% default is a guess; set it with the first pilot.
- **Tally export shape.** Needs one real export before the adapter is written.
- ~~**The portable weight test.**~~ **Done 2026-12-06**, as
  `R4_PORTABLE_OVER_5KG`. Rule 3(1)(t) defines a portable battery as sealed
  and under five kilograms, so a SKU filed as PORTABLE whose pack weighs five
  kilograms or more contradicts the Rules outright. BLOCKER on a weighed or
  datasheet weight, WARNING on one this tool estimated — blocking a return on
  our own guess would be the tool asserting what it does not know. The battery
  master screen flags the same SKUs before a quarter is even reconciled.
- **The rest of Form 1(C).** The form also wants brand name and dry weight of
  battery materials. This tool produces the type, the number and the weight.
- **A real producer.** Acceptance criterion 6 cannot be ticked from inside the
  repo.
