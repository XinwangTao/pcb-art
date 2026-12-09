# palette generalization — legacy vs adaptive_lab (s1 only)

- as-of: `2026-12-09T15:33:16+08:00` (Asia/Shanghai)
- command: `python tests/eval_palette.py`  (this file: `tests/eval_palette.py`)
- python: `C:\Users\UserX\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe`
- corpus: `tests/corpus/` (4 images; 01 = byte copy of `source.jpg`, 02/03/04 synthetic, reproduced by `tests/corpus/make_corpus.py`)
- configs: `config-corpus-*.json`, design raster **26 px/mm** (24–30 window), all other geometry/rules inherited from `config.json`
- scope: **s1 classification only**. s2..s6 are not run; nothing is written to `work/`.

## How to read the numbers

| metric | definition |
|---|---|
| fg% | pixels with class != BLACK; BLACK means "outside the board", so this is the board silhouette share of the frame |
| state% | per-state pixel share, ids exactly as `s1_classify` emits (0 black, 1 navy, 2 midblue, 3 white, 4 gold, 5 deepblue, 6 skin) |
| bg_like% | share of pixels belonging to the **background tone**, measured as the modal `palette.py` cluster among the outer 3% border ring (never assumed to be "dark") |
| mis_fg% | of the background-like pixels, the share classified as foreground — the misclassification proxy from the brief ("called art although its brightness/hue matches the background") |
| inflate pp | fg% − (100 − bg_like%): how many percentage points of silhouette are invented out of background |
| tones | palette clusters with share ≥ 0.5% (real tone count of the picture, CIE-Lab k-means in `tools/palette.py`) |
| blue_tones / blue_tiers | blue-side clusters (b* < −6) with share ≥ 0.5% vs distinct blue states actually emitted (navy/midblue/deepblue, each ≥ 0.5%); **gap** = blue_tones − blue_tiers |

## Table (one row per image per mode)

| image | mode | work_px | mm | fg% | black% | navy% | midblue% | deepblue% | white% | gold% | skin% | bg_like% | mis_fg% | inflate pp | tones | blue_tones | blue_tiers | gap | sec |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 01-source | legacy | 2298x2569 | 88.4x98.8 | 59.29 | 40.71 | 21.94 | 8.57 | 1.81 | 16.58 | 10.22 | 0.17 | 40.02 | 0.05 | -0.69 | 8 | 3 | 3 | +0 | 5.2 |
| 01-source | adaptive_lab | 2298x2569 | 88.4x98.8 | 56.81 | 43.19 | 26.58 | 0.18 | 0.00 | 14.19 | 15.85 | 0.00 | 40.02 | 0.00 | -3.17 | 8 | 3 | 1 | +2 | 6.8 |
| 02-lineart | legacy | 1276x1560 | 49.1x60.0 | 94.29 | 5.71 | 0.00 | 0.00 | 0.00 | 94.29 | 0.00 | 0.00 | 93.25 | 100.00 | +87.54 | 3 | 0 | 0 | +0 | 0.2 |
| 02-lineart | adaptive_lab | 1276x1560 | 49.1x60.0 | 94.20 | 5.80 | 0.00 | 0.00 | 0.00 | 94.20 | 0.00 | 0.00 | 93.25 | 100.00 | +87.46 | 3 | 0 | 0 | +0 | 0.8 |
| 03-saturated | legacy | 1560x1560 | 60.0x60.0 | 100.00 | 0.00 | 3.26 | 1.10 | 0.00 | 70.00 | 25.64 | 0.00 | 55.64 | 100.00 | +55.63 | 5 | 1 | 2 | -1 | 3.4 |
| 03-saturated | adaptive_lab | 1560x1560 | 60.0x60.0 | 100.00 | 0.00 | 3.35 | 1.24 | 0.00 | 69.76 | 25.65 | 0.00 | 55.64 | 100.00 | +55.64 | 5 | 1 | 2 | -1 | 3.4 |
| 04-halftone | legacy | 1560x1276 | 60.0x49.1 | 100.00 | 0.00 | 20.07 | 64.50 | 12.77 | 2.66 | 0.00 | 0.00 | 17.30 | 99.99 | +17.30 | 8 | 8 | 3 | +5 | 1.0 |
| 04-halftone | adaptive_lab | 1560x1276 | 60.0x49.1 | 100.00 | 0.00 | 30.29 | 20.29 | 49.43 | 0.00 | 0.00 | 0.00 | 17.30 | 100.00 | +17.30 | 8 | 8 | 3 | +5 | 1.2 |

## Defect found: the ENIG gold layer disappears on the baseline image

Pre-fix reading (`s1_classify.py` sha256 `25485cd5cb79e18d10af155c1761f633f3c734ad7ef04bab0c2a10013a894c1a`, pre-fix evaluation as-of `2026-12-09T14:51:38+08:00`, archived at `out/_probe/palette/eval-before-fix.md`):

```
01-source  legacy      gold = 10.22%   (the ENIG line work the board is built around)
01-source  adaptive    gold =  0.00%   (deepblue = 0.00% as well)
```

The adaptive implementation clustered the gold line work correctly — measured cluster centre `L* 63.8, a* −3.5, b* +36.9` (chroma 37.1, ~10% of the image) — but then mapped that whole cluster to WHITE because its warm predicate was `a* > warm_a (6.0)`.  **Materially:** the amber ENIG trace layer, the one layer that makes the board read as gold line work, vanished, even though the measurement was right.

Physical criterion (why the old predicate is wrong, not just unlucky): gold is a **yellow** colour, so it lives on the +b* axis; in CIE-Lab its a* sits near the neutral axis and can be slightly negative once the gold is optically mixed with the dark blue it is drawn over (the illustration's gold is an olive-amber, not a pure orange).  A warmer-than-neutral test on a* is therefore the wrong half of the Lab plane: the rule must be driven by the **yellow chroma** — `b* > warm_b and (a* > warm_a or chroma >= gold_chroma)` — where the chroma clause is what admits the olive/amber gold, and the a* clause keeps saturated warm hues after the same path.

Reproduce (one command, exit 0):

```
python tests/eval_palette.py --min-case
```

`--min-case` runs the real adaptive path, then applies **both** the pre-fix rule and the shipped rule to the *same* cluster centres, so the difference is provably the rule and not a re-clustering artefact:

```
[min-case] image      source.jpg  work 3536x3952
[min-case] as-of      2026-12-09T15:33:55+08:00
[min-case] s1         s1_classify.py
[min-case] legacy gold share      = 0.1022
[min-case] adaptive gold, pre-fix = 0.0000   (rule: a* > warm_a)
[min-case] adaptive gold, shipped = 0.1202   (rule: b* > warm_b & (a* > warm_a | chroma >= gold_chroma))
[min-case] adaptive k=6  inertia_curve={4: 29445428.0, 5: 10414872.0, 6: 8111805.5, 7: 7175499.0}
[min-case] clusters (L* a* b* chroma share -> pre-fix / shipped):
  c0  L=  0.80 a= -0.10 b= -0.18 ch=  0.2 share= 41.36%  black     / black    
  c5  L= 17.21 a= 11.30 b=-34.76 ch= 36.6 share= 21.38%  navy      / navy     
  c1  L= 98.10 a= -1.19 b=  2.70 ch=  3.0 share= 14.35%  white     / white    
  c4  L= 63.64 a= -4.20 b= 31.80 ch= 32.1 share= 12.02%  white     / gold     
  c3  L= 42.28 a= -6.47 b=  2.05 ch=  6.8 share=  6.34%  white     / white    
  c2  L= 36.71 a=  8.40 b=-45.98 ch= 46.7 share=  4.55%  midblue   / midblue  
```


After the fix, on the production config (`source.jpg`, work raster 40 px/mm, adaptive k=6):

```
gold  legacy = 0.1022    adaptive (pre-fix rule) = 0.0000    adaptive (shipped rule) = 0.1202
```

The table's `01-source` row is the same image at the **corpus raster 26 px/mm**, where the inertia elbow picks k=4 (fewer samples -> fewer tones survive), so there the gold cluster also carries pale warm highlight: gold = 15.85%.  At the shipped 40 px/mm the k=6 clustering separates it: gold = 12.02%.  The defect itself is raster-independent — the pre-fix rule returned gold = 0.00% at both.

Residual limitation, measured and NOT hidden: adaptive_lab still decides "outside the board" from darkness (`L* < dark_L and chroma < neutral_chroma`). On 02-lineart (white background) and 03-saturated / 04-halftone (no flat background at all) every mode reports fg ~94–100% and `mis_fg%` ~100% — the silhouette is inflated by the background (`inflate pp` column). That is a background-model defect, separate from the palette one fixed here; it is left visible in the table rather than papered over.

Also measured, also not fixed: at k=6 the baseline's blue family is collapsed to two clusters, so adaptive emits no DEEPBLUE (legacy: 1.81%); and on 04-halftone the picture really has 8 blue tones while any 3-tier classifier emits at most 3 (gap +5).

