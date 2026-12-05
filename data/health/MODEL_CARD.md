# SoH model card

Predicts state of health from a single discharge log, without a capacity test
and without knowing the pack's history.

- **Trained** 2026-12-05 on NASA PCoE Li-ion Battery Aging (Saha & Goebel, 2007)
- **Data** 636 discharge cycles from 4 cells
  (B0005, B0006, B0007, B0018), SoH 57.7%
  to 101.8%
- **Model** gradient_boosting, 16 features, standardised
- **Validation** leave-one-cell-out

## How well it works

| | MAE (pp) | RMSE (pp) | R² |
|---|---|---|---|
| Predict the mean (baseline) | 8.68 | 10.09 | -0.031 |
| **This model, held-out cell** | **3.08** | **3.59** | **0.870** |
| Same model, random split | 0.52 | — | — |

Read the last two rows together. The random split is 5.9× more
flattering, because shuffling puts cycle 94 of a cell in training and cycle 95
in test. Those rows are nearly identical, so a model scores well by
recognising the cell rather than by learning degradation. Any SoH result
quoted without saying how it was split should be assumed to be the flattering
number.

Worst case on a held-out cell: **8.72 pp**.

### Per held-out cell

| Cell | MAE (pp) | RMSE (pp) | Worst (pp) |
|---|---|---|---|
| B0005 | 4.18 | 4.26 | 6.39 |
| B0006 | 4.39 | 4.79 | 8.72 |
| B0007 | 0.91 | 1.07 | 2.21 |
| B0018 | 2.76 | 2.88 | 4.78 |


## What is deliberately not a feature

Cycle count. Adding it takes held-out MAE to 3.22 pp, which looks
better and is useless: a pack returned from an e-rickshaw fleet does not
arrive with its cycle history, and a model that leans on age cannot grade one.
Every feature used is computable from one ordinary discharge log.

## Where this model should not be trusted

1. **These are laboratory LCO 18650 cells at 24 C**, cycled on a
   bench with a constant load. The target segment is Indian e-2W and e-3W
   packs: different chemistry (mostly LFP and NMC), different format,
   different duty cycle, wide ambient swings. **The model is being asked to
   extrapolate, and the error on real packs will be larger than the table
   above.** How much larger is unknown, because no such dataset is public.
2. Four cells is a small number. Leave-one-cell-out over four cells gives a
   realistic shape but a wide confidence interval on the error itself.
3. Below about 55% SoH there is almost no training data, so estimates in that
   range rest on extrapolation.
4. The grade bands (A/B/C/D) are a **product decision, not a standard.** No
   regulation or test method sets them.

The honest summary: this is a working, properly validated demonstration that
field-measurable discharge features carry real SoH signal. It is not yet a
model anyone should sort real Indian packs with. Closing that gap needs packs
from the target segment, which is a data-collection problem rather than a
modelling one.
