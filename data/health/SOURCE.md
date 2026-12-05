# Where this training data came from

| Dataset | Cells | Count | Cycles | Ambient | SoH range |
|---|---|---|---|---|---|
| nasa | LCO 18650 cylindrical | 4 | 636 | 24 C | 58–102% |
| oxford | LCO/NMC pouch | 8 | 519 | 40 C | 62–100% |

## NASA PCoE Li-ion Battery Aging

B. Saha and K. Goebel (2007), NASA Ames Prognostics Center of
Excellence. 18650 cells rated 2.0 Ah, cycled to failure at 24 C.
NASA's own distribution URL returns 403, so the `.mat` files came
from a public GitHub mirror; their MATLAB headers carry the original
2008 creation dates.

## Oxford Battery Degradation Dataset 1

C. R. Birkl (2017), Howey Research Group, University of Oxford.
DOI via Oxford Research Archive. 8 Kokam SLPB533459H4 pouch cells,
740 mAh rated, thermal chamber at 40 C, aged on an Artemis urban
drive cycle with characterisation every 100 cycles. Made available
under the Open Database Licence (ODbL 1.0).

Cite: Christoph R. Birkl, "Diagnosis and Prognosis of Degradation in
Lithium-Ion Batteries", PhD thesis, Department of Engineering
Science, University of Oxford, 2017.

## Checksums

| File | SHA-256 | Cycles kept |
|---|---|---|
| B0005.mat | `0eae4585baf3f200c09fe24c5ab884f1…` | 168 |
| B0006.mat | `fa818ab4db5db8ab21e910b6dd6c3e20…` | 168 |
| B0007.mat | `d022afa086efaf54ab5b63f05220f5be…` | 168 |
| B0018.mat | `d1e6c923a43ea1c9666b3a90bbb52175…` | 132 |
| Oxford_Battery_Degradation_Dataset_1.mat | `a8f0b928f4ea77d7ba98b97194b78cc7…` | 519 |

**Neither corpus contains Indian e-2W or e-3W packs.** See the
model card for what that means for the numbers.
