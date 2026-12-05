# SoH model card

Predicts state of health from a single discharge log, without a capacity test
and without knowing the pack's history.

- **Trained** 2026-12-05 on NASA PCoE Li-ion Battery Aging (Saha & Goebel, 2007)
- **Data** 1155 discharge cycles from 12 cells
  (B0005, B0006, B0007, B0018, Cell1, Cell2, Cell3, Cell4, Cell5, Cell6, Cell7, Cell8), SoH 57.7%
  to 101.8%
- **Model** gradient_boosting, 16 features, standardised
- **Validation** leave-one-cell-out

## How well it works

| | MAE (pp) | RMSE (pp) | R² |
|---|---|---|---|
| Predict the mean (baseline) | 7.89 | 9.49 | -0.040 |
| **This model, held-out cell** | **2.04** | **2.91** | **0.902** |
| Same model, random split | 0.48 | — | — |

Read the last two rows together. The random split is 4.3× more
flattering, because shuffling puts cycle 94 of a cell in training and cycle 95
in test. Those rows are nearly identical, so a model scores well by
recognising the cell rather than by learning degradation. Any SoH result
quoted without saying how it was split should be assumed to be the flattering
number.

Worst case on a held-out cell: **8.91 pp**.

### The transfer test: holding out a whole dataset

Leave-one-cell-out holds out a cell of the *same* chemistry, format and test
rig. A producer's pack shares none of those. Holding out an entire corpus is
the closest a public dataset gets to asking what happens on a battery unlike
anything in training.

| Held out | Trained on | Cycles | MAE (pp) | R² |
|---|---|---|---|---|
| nasa | oxford | 636 | 6.74 | 0.365 |
| oxford | nasa | 519 | 5.78 | -0.082 |

Overall **6.31 pp**, against 2.04 pp cell-wise - **3.1× worse**.

That multiple is the honest size of the extrapolation risk, and it is the
number to quote when someone asks what happens on a pack you have never seen.
It is still optimistic for the Indian e-2W and e-3W case, because both
corpora are laboratory cells on a bench rather than packs in a rickshaw.

### Per held-out cell

| Cell | MAE (pp) | RMSE (pp) | Worst (pp) |
|---|---|---|---|
| nasa/B0005 | 4.33 | 4.46 | 7.65 |
| nasa/B0006 | 4.67 | 5.10 | 8.54 |
| nasa/B0007 | 1.01 | 1.27 | 4.25 |
| nasa/B0018 | 2.86 | 3.18 | 6.13 |
| oxford/Cell1 | 0.29 | 0.39 | 1.28 |
| oxford/Cell2 | 0.57 | 1.03 | 6.31 |
| oxford/Cell3 | 0.29 | 0.36 | 0.93 |
| oxford/Cell4 | 1.00 | 1.24 | 2.75 |
| oxford/Cell5 | 0.39 | 1.34 | 8.91 |
| oxford/Cell6 | 0.58 | 0.76 | 2.11 |
| oxford/Cell7 | 1.20 | 1.40 | 3.01 |
| oxford/Cell8 | 0.28 | 0.38 | 1.23 |


## What is deliberately not a feature

Cycle count. Adding it takes held-out MAE to 2.47 pp, which looks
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
