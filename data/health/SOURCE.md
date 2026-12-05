# Source of `nasa_cycles.csv`

NASA Ames Prognostics Center of Excellence, Li-ion Battery Aging
dataset (B. Saha and K. Goebel, 2007). 18650 cells rated 2.0 Ah,
charged and discharged to failure at 24 C ambient.

NASA's own distribution URL returns 403, so the `.mat` files were
taken from a public GitHub mirror. Their MATLAB headers carry the
original 2008 creation dates, and their checksums are below so the
exact bytes used can be re-identified.

| File | SHA-256 | Usable discharge cycles |
|---|---|---|
| B0005.mat | `0eae4585baf3f200c09fe24c5ab884f1…` | 168 |
| B0006.mat | `fa818ab4db5db8ab21e910b6dd6c3e20…` | 168 |
| B0007.mat | `d022afa086efaf54ab5b63f05220f5be…` | 168 |
| B0018.mat | `d1e6c923a43ea1c9666b3a90bbb52175…` | 132 |

Rows written: 636

**These are laboratory 18650 cells, not Indian e-2W or e-3W packs.**
See the model card for what that means for the numbers.
