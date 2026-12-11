# -*- coding: utf-8 -*-
"""palette.py — CIE-Lab adaptive palette quantiser for the pcb-art classifier.

Why this module exists
----------------------
``tools/s1_classify.py`` decides layer classes with hand-fitted thresholds
(``v > 132`` / ``v > 70`` / hue windows) that were measured on ONE
illustration.  Those numbers describe that picture, not pictures in general.
This module is the *measuring instrument* for that claim: it converts sRGB to
CIE-Lab (perceptually uniform, so "how different do these two tones look" is a
distance), clusters the picture in that space with a DETERMINISTIC k-means,
and reports how many tones the picture actually contains and where the cuts
between them fall on the L axis.

Nothing here is fitted to a particular artwork: the only decisions are
geometry (k-means in Lab), an elbow criterion, and the sign of the Lab axes.

Pure numpy (+ PIL only in the CLI image loader).  No scipy, no sklearn, no
OpenCV.  k-means++ draws from a fresh ``np.random.default_rng(seed)``, never
from global state, so two runs with the same seed are byte-identical (a fresh
Generator is reproducible across processes; global/shared RNG state is not).

API — measuring instrument (v1, still exported, unchanged)
---------------------------------------------------------
srgb_to_lab(rgb_uint8)                      -> float32 [..., 3] CIELAB (D65)
kmeans_lab(samples, k=4, seed=0, iters=24)  -> (centers [k,3] by L asc, labels int32)
quantize_palette(rgb_uint8, max_k=6)        -> {clusters, boundaries, ...}
classify(rgb_uint8, palette, config=None)   -> uint8 [H,W] s1 class ids

API — anchored classification (v2, the port of the reference pipeline)
----------------------------------------------------------------------
rgb_to_lab(rgb_uint8)                        -> float32 [H,W,3] CIE-Lab (D65)
merge_close_clusters(centers_bgr, counts)    -> (centers, merged_mask, mode)
lab_anchors(centers_bgr, ratios)             -> (anchors_lab, anchor_cluster,
                                                anchor_ratio)
nearest_anchor_class(rgb_lab, anchors, ac)   -> int32 [H,W] cluster ids
classify_anchored(rgb_uint8, k=4, ...,
                  config=None)               -> {'cls', 'centers_bgr',
                                                 'class', 'cluster_class', ...}

Class ids match ``s1_classify`` exactly (dtype uint8, same numbering):
  0 BLACK (background) | 1 NAVY | 2 MIDBLUE | 3 WHITE | 4 GOLD
  5 DEEPBLUE | 6 SKIN

Why v2 exists — the midblue defect
----------------------------------
The v1 instrument says *how many* tones a picture has; it still assigns every
pixel to one of those centroids.  That silently fails on real artwork because a
single ink colour that fades through shadow and highlight is not ONE point in
Lab but a short segment.  On the baseline board the blue family was cut into
tiers by two hand-set brightness constants in ``s1_classify`` (``BLUE_DEEP_V`` /
``BLUE_MID_V``); when the blue area went from 2 tones to 3, midblue IoU fell to
0.378 (see ``docs/IMAGE2PCB.md`` §5.2).  The reference pipeline (and this
library) replaces the cut with a measurement:

  * k-means(k=4) in Lab measures the picture's main colours;
  * the **two-cluster gate** merges the two middle clusters (by L*, i.e. the
    bright->dark ordering's 2nd and 3rd) when they differ by less than 18 L*
    AND the smaller one holds < 4% of the pixels.  Such a pair is one ink's
    light/dark gradient, not two inks: keeping it splits a single colour into a
    tone the process cannot print, and every extra split steals area from the
    tier that matters;
  * every surviving main colour is expanded into brightness anchors
    (x0.6/0.8/1.0/1.2) and each pixel is labelled by its NEAREST ANCHOR, so a
    shadowed or highlighted pixel of a colour still comes back as that colour
    instead of jumping to the neighbouring cluster.

Why 4 anchor stops and not 3: measured in the reference pipeline, 3 stops
(0.72/1.0/1.18) merged the pale highlight patches inside dark hair into the
dark tone and they disappeared while area accounting still "passed"; 4 stops
(0.6/0.8/1.0/1.2) is the minimum that keeps both the shadow and the specular
side.  Reference: ``_tmp/pcb-art-board/scripts/make_geometry.py``
``build_palette`` / ``anchors`` (line 61-121).

Channel order: the reference worked in OpenCV BGR, so the contract keeps the
header ``centers_bgr`` and the value is stored in BGR (B first) to be truthful
to that name; ``classify_anchored`` also returns ``centers_rgb`` for callers
(the art pipeline itself is RGB end to end).  Ratio scaling multiplies all
three channels by the same number, so it is insensitive to the order.

CLI
---
  python tools/palette.py --selftest
  python tools/palette.py --image <path> [--max-k 8]
"""
import argparse
import hashlib
import json
import os
import sys

import numpy as np

BLACK, NAVY, MIDBLUE, WHITE, GOLD, DEEPBLUE, SKIN = 0, 1, 2, 3, 4, 5, 6
CLASS_NAMES = ["black", "navy", "midblue", "white", "gold", "deepblue", "skin"]

# Default decision geometry.  These are *Lab* geometry, not image brightness
# thresholds: dark_L / neutral_chroma say "background is dark and colourless",
# blue_b says "b* is the blue-yellow axis", and so on.  They are overridable
# through the ``config`` dict so a caller can measure a different picture
# without editing code.
LAB_RULE_DEFAULTS = {
    "dark_L": 36.0,          # L* below this can be background
    "neutral_chroma": 14.0,  # ... but only if it is near the neutral axis
    "blue_b": -6.0,          # b* below this = blue family
    "warm_b": 8.0,           # b* above this = warm family (yellow axis)
    "warm_a": 6.0,           # a* above this = warm even with low b*
    "gold_chroma": 20.0,     # saturated warm = exposed ENIG
    "skin_L": 55.0,          # pale bright warm = bare laminate
    "white_L": 60.0,
}


# ---------------------------------------------------------------- colour
def _is_uint8(a):
    return isinstance(a, np.ndarray) and a.dtype == np.uint8


def srgb_to_lab(rgb_uint8):
    """sRGB uint8 [...,3] -> CIELAB (D65) float32 [...,3].

    Standard analytic conversion:
      sRGB' -> linear (piecewise, 0.04045 break) -> XYZ (sRGB D65 matrix,
      normalised by Xn/Yn/Zn) -> f(t) (6/29 break) -> L*a*b*.
    Anchors (asserted by --selftest): white L=100, black L=0,
    pure red a*=80.09 b*=67.20, tolerance +/-0.5.
    """
    a = np.asarray(rgb_uint8)
    if a.dtype != np.uint8:
        raise TypeError("srgb_to_lab expects uint8, got %s" % a.dtype)
    if a.shape[-1] != 3:
        raise ValueError("last axis must be RGB, got shape %s" % (a.shape,))
    srgb = a.astype(np.float32) / np.float32(255.0)
    lin = np.where(srgb <= np.float32(0.04045),
                   srgb / np.float32(12.92),
                   ((srgb + np.float32(0.055)) / np.float32(1.055)) ** np.float32(2.4))
    m = np.array([[0.4124564, 0.3575761, 0.1804375],
                  [0.2126729, 0.7151522, 0.0721750],
                  [0.0193339, 0.1191920, 0.9503041]], np.float32)
    xyz = lin @ m.T
    white = np.array([0.95047, 1.0, 1.08883], np.float32)
    xyz = np.maximum(xyz, 0.0) / white
    d = np.float32(6.0 / 29.0)
    f = np.where(xyz > d ** 3, np.cbrt(xyz), xyz / (3.0 * d * d) + np.float32(4.0 / 29.0))
    L = np.float32(116.0) * f[..., 1] - np.float32(16.0)
    aa = np.float32(500.0) * (f[..., 0] - f[..., 1])
    bb = np.float32(200.0) * (f[..., 1] - f[..., 2])
    return np.stack([L, aa, bb], axis=-1).astype(np.float32)


def lab_to_srgb(lab):
    """CIELAB (D65) [...,3] -> sRGB uint8 [...,3] (inverse of srgb_to_lab)."""
    lab = np.asarray(lab, np.float32)
    L, a, b = lab[..., 0], lab[..., 1], lab[..., 2]
    fy = (L + np.float32(16.0)) / np.float32(116.0)
    fx = fy + a / np.float32(500.0)
    fz = fy - b / np.float32(200.0)
    d = np.float32(6.0 / 29.0)

    def finv(t):
        t3 = t ** 3
        return np.where(t3 > d ** 3, t3, (t - np.float32(4.0 / 29.0)) / (3.0 * d * d))

    xyz = np.stack([finv(fx) * np.float32(0.95047),
                    finv(fy),
                    finv(fz) * np.float32(1.08883)], axis=-1)
    minv = np.array([[3.2404542, -1.5371385, -0.4985314],
                     [-0.9692660, 1.8760108, 0.0415560],
                     [0.0556434, -0.2040259, 1.0572252]], np.float32)
    lin = np.maximum(xyz @ minv.T, 0.0)
    srgb = np.where(lin <= np.float32(0.0031308),
                    lin * np.float32(12.92),
                    np.float32(1.055) * np.power(lin, np.float32(1.0 / 2.4))
                    - np.float32(0.055))
    return np.clip(srgb * np.float32(255.0) + np.float32(0.5), 0, 255).astype(np.uint8)


# --------------------------------------------------------------- k-means
def _assign(pixels, centers, chunk=1_000_000):
    """Nearest centre index (squared Euclidean in Lab), chunked for memory."""
    out = np.empty(pixels.shape[0], np.int64)
    for i0 in range(0, pixels.shape[0], chunk):
        blk = pixels[i0:i0 + chunk].astype(np.float32)
        d2 = ((blk[:, None, :] - centers[None, :, :]) ** 2).sum(2)
        out[i0:i0 + chunk] = d2.argmin(1)
    return out


# Largest sample count used to FIT the centres.  Iterating Lloyd over a
# multi-million-pixel raster is wasted work (the centres barely move), and the
# reference implementation also fits on min(80000, N).  The subsample is a fixed
# stride, not a random draw, so the fitted set is a function of the input alone;
# the returned labels are still computed for ALL N points.
KMEANS_MAX_SAMPLES = 80000


def _kmeanspp_init(px, k, rng):
    """k-means++ seeding (D^2 weighted), drawn only from the passed Generator.

    Why k-means++ instead of the L*-quantile seeding this module used to have:
    quantile bands are blind to chroma, so two bands could land on the same
    dominant tone (measured: 55%-magenta corpus image at k=5 converged to a
    *worse* inertia than k=4 and the elbow reported 4 tones instead of 5), and
    it needed a farthest-point repair to recover.  k-means++ spreads the seeds
    by construction.  Reproducibility is preserved because every draw comes
    from ``np.random.default_rng(seed)`` created per call -- a fresh Generator
    gives the same stream in any process (module-global RNG would not).
    """
    n = px.shape[0]
    centers = np.empty((k, 3), np.float32)
    centers[0] = px[int(rng.integers(n))]
    d2 = ((px - centers[0]) ** 2).sum(1).astype(np.float64)
    for i in range(1, k):
        tot = float(d2.sum())
        if not np.isfinite(tot) or tot <= 0.0:
            # fewer distinct tones than k: seed anywhere, the empty-cluster
            # repair in _lloyd() will move it.
            centers[i] = px[int(rng.integers(n))]
        else:
            j = int(np.searchsorted(np.cumsum(d2), rng.random() * tot, side="right"))
            centers[i] = px[min(j, n - 1)]
        d2 = np.minimum(d2, ((px - centers[i]) ** 2).sum(1).astype(np.float64))
    return centers


def _lloyd(px, centers, iters):
    """Lloyd iterations.  Returns (centers, labels [N] int64, inertia float).

    Empty clusters are re-seeded onto the point farthest from every current
    centre (deterministic): left alone they keep a duplicated centre, which
    inflates apparent tone count with two ids that mean the same colour -- the
    exact failure the two-cluster gate exists to undo.
    """
    k = centers.shape[0]
    labels = _assign(px, centers)
    for _ in range(int(iters)):
        new = centers.copy()
        empty = []
        for i in range(k):
            m = labels == i
            if m.any():
                new[i] = px[m].mean(0)
            else:
                empty.append(i)
        if empty:
            d2 = ((px - new) ** 2).sum(2).min(1)
            for i in empty:
                j = int(np.argmax(d2))
                new[i] = px[j]
                d2[j] = -1.0
        if np.allclose(new, centers, atol=1e-4):
            centers = new
            break
        centers = new
        labels = _assign(px, centers)
    labels = _assign(px, centers)
    inertia = float(((px - centers[labels]) ** 2).sum())
    return centers, labels, inertia


def kmeans_lab(samples, k=4, seed=0, iters=24, n_init=4):
    """Deterministic Lloyd k-means on Lab pixels (self-written k-means++ init).

    samples: float-ish [N,3] in CIE-Lab; k: cluster count; seed: RNG seed;
    iters: Lloyd iterations per restart; n_init: restarts (best inertia wins).

    Returns (centers float32 [k,3] sorted by L* ascending, labels int32 [N]).
    Sorting by L* is deliberate: the two-cluster gate and the anchor expansion
    both read the palette in bright->dark order, and it makes cluster ids a
    function of the measured tones instead of of the initialisation order.

    Contract details worth knowing:
      * N may be millions: centres are FITTED on a fixed stride subsample of
        min(KMEANS_MAX_SAMPLES, N) points, but ``labels`` cover all N.
      * Same ``seed`` -> byte-identical centres and labels (fresh Generator per
        call, no module-global RNG state).
    """
    raw = np.asarray(samples)
    if raw.ndim != 2 or raw.shape[1] != 3:
        raise ValueError("samples must be [N,3], got %s" % (raw.shape,))
    px = np.ascontiguousarray(raw, np.float32)
    n = px.shape[0]
    k = int(k)
    if k < 1:
        raise ValueError("k must be >= 1")
    if k > n:
        raise ValueError("k=%d > N=%d samples" % (k, n))

    stride = max(1, n // KMEANS_MAX_SAMPLES)
    fit = np.ascontiguousarray(px[::stride]) if stride > 1 else px
    rng = np.random.default_rng(int(seed))
    best = None
    for _ in range(max(1, int(n_init))):
        centers = _kmeanspp_init(fit, k, rng)
        c, _lab_fit, inertia = _lloyd(fit, centers, iters)
        if best is None or inertia < best[1]:
            best = (c, inertia)
    centers = best[0]

    # stable order: sort centres by L* so cluster ids never depend on which
    # seed a tone happened to start from.
    order = np.argsort(centers[:, 0], kind="stable")
    centers = np.ascontiguousarray(centers[order], dtype=np.float32)
    labels = _assign(px, centers).astype(np.int32)
    return centers, labels


def _samples_for_fit(flat, max_samples=120000):
    """Deterministic stride subsample for fitting; keeps the whole image for
    the final assignment so counts/shares are exact."""
    n = flat.shape[0]
    stride = max(1, n // int(max_samples))
    return np.ascontiguousarray(flat[::stride]), stride


def _choose_k(samples, max_k, min_k=2, elbow=0.12):
    """How many tones does the picture actually have?  Elbow on inertia,
    with a zero floor for synthetic (flat colour) images."""
    min_k = max(2, int(min_k))
    max_k = max(min_k, int(max_k))
    curve, fits = {}, {}
    base = None
    for k in range(min_k, max_k + 1):
        centers, labels = kmeans_lab(samples, k)
        inertia = float(((samples - centers[labels]) ** 2).sum())
        curve[k] = round(inertia, 3)
        fits[k] = centers
        if base is None:
            base = inertia
        if inertia <= max(1e-9, 1e-3 * base):
            return k, fits[k], curve
        ks = sorted(curve)
        if len(ks) >= 2:
            prev, nxt = curve[ks[-2]], curve[ks[-1]]
            if prev > 0.0 and (prev - nxt) / prev < elbow:
                return ks[-2], fits[ks[-2]], curve
    return max_k, fits[max_k], curve


# ------------------------------------------------------------ quantization
def quantize_palette(rgb_uint8, max_k=6):
    """Measure the palette of an image.

    rgb_uint8: uint8 [H,W,3] (or [H,W,4], alpha ignored).
    max_k:     upper bound on tone count.

    Returns {
      "clusters": [{"lab": [L,a,b], "count": int, "share": float,
                    "hex_rgb": "#rrggbb", "rgb": [r,g,b]}, ...] sorted by L*,
      "boundaries": [L*, ...],   # k-1 cuts between adjacent L* bands: the
                                 # midpoint between consecutive cluster L* means
      "k": int, "inertia_curve": {k: inertia}, "samples": int, "stride": int
    }
    """
    if not _is_uint8(rgb_uint8):
        raise TypeError("quantize_palette expects a uint8 image")
    arr = np.asarray(rgb_uint8)
    if arr.ndim != 3 or arr.shape[2] < 3:
        raise ValueError("expected [H,W,3|4] uint8, got %s" % (arr.shape,))
    rgb = np.ascontiguousarray(arr[..., :3])
    lab = srgb_to_lab(rgb)
    flat = lab.reshape(-1, 3)
    samples, stride = _samples_for_fit(flat)
    k, centers, curve = _choose_k(samples, max_k)
    labels = _assign(flat, centers)
    counts = np.bincount(labels, minlength=centers.shape[0])

    clusters = []
    l_means = []
    for i in range(centers.shape[0]):
        if counts[i] == 0:
            continue
        c = centers[i]
        rgb8 = lab_to_srgb(c)
        clusters.append({
            "lab": [round(float(c[0]), 2), round(float(c[1]), 2), round(float(c[2]), 2)],
            "count": int(counts[i]),
            "share": round(float(counts[i]) / float(flat.shape[0]), 6),
            "rgb": [int(v) for v in rgb8],
            "hex_rgb": "#%02x%02x%02x" % (int(rgb8[0]), int(rgb8[1]), int(rgb8[2])),
        })
        l_means.append(float(c[0]))
    clusters.sort(key=lambda cl: cl["lab"][0])
    l_means.sort()
    boundaries = [round(0.5 * (l_means[i] + l_means[i + 1]), 3)
                  for i in range(len(l_means) - 1)]
    return {
        "clusters": clusters,
        "boundaries": boundaries,
        "k": len(clusters),
        "inertia_curve": curve,
        "samples": int(samples.shape[0]),
        "stride": int(stride),
    }


# --------------------------------------------------------------- classes
def map_clusters(centers, config=None):
    """Attach a PCB layer meaning to Lab cluster centres.

    Pure Lab geometry -- no pixel thresholds, no image statistics:
      * dark + near-neutral          -> BLACK    (outside the board)
      * b* strongly negative         -> blue family (copper under soldermask),
                                        tiered by L*: brightest = MIDBLUE
                                        (least copper), then NAVY, darkest
                                        -> DEEPBLUE
      * b* positive (yellow axis)    -> warm family: saturated = GOLD (ENIG
                                        opening), pale + bright = SKIN (bare
                                        laminate)
      * everything else              -> WHITE    (silk)

    Warm is detected on the *yellow* axis b* with a chroma floor, NOT on
    a* > 0: measured on the baseline artwork the real gold line-work clusters
    at a* ~= -3.5 with b* ~= +35 (an olive-yellow), so an "a* > 0" test throws
    the entire ENIG layer away.

    ⚠ ``gold_chroma`` is an ABSOLUTE chroma floor, and that makes it blind to
    PALE warm inks: a cream at L* 92 / b* +9.4 has chroma 9.4, so at the
    default 20 BOTH warm disjuncts fail (a* ~= 0 < ``warm_a``, chroma 9.4 <
    20) and the cream lands in WHITE (silk) instead of GOLD (ENIG opening).
    Measured on ``examples/whale-lion``: cream #F2E7D2 -> white 0.0% gold.
    The floor is a config value for exactly this reason; the measured safe
    band is (6.79, 9.42) -- the largest chroma of a genuinely neutral cluster
    on the baseline artwork (grey L* 42.28 / chroma 6.79) up to the cream's
    9.42 -- so 8.0 separates them without touching anything else. Verified
    idempotent on the baseline: ``gold_chroma=8.0`` changes gold/white by
    +0.0000 / +0.0000 there (``_reports/artpcb/work/probe_baseline_regress.py``).
    """
    opt = dict(LAB_RULE_DEFAULTS)
    opt.update({k: v for k, v in (config or {}).items() if k in opt})
    centers = np.asarray(centers, np.float32)
    n = centers.shape[0]
    L, A, B = centers[:, 0], centers[:, 1], centers[:, 2]
    chroma = np.sqrt(A * A + B * B)
    labels = np.full(n, WHITE, np.uint8)

    dark_L = float(opt["dark_L"])
    neutral_chroma = float(opt["neutral_chroma"])
    blue_b = float(opt["blue_b"])
    warm_b = float(opt["warm_b"])
    warm_a = float(opt["warm_a"])
    gold_chroma = float(opt["gold_chroma"])
    skin_L = float(opt["skin_L"])

    bg = (L < dark_L) & (chroma < neutral_chroma)
    labels[bg] = BLACK

    blue = (~bg) & (B < blue_b)
    blue_idx = np.where(blue)[0][np.argsort(-L[blue], kind="stable")]
    if blue_idx.size == 1:
        labels[blue_idx[0]] = NAVY
    elif blue_idx.size >= 2:
        labels[blue_idx[0]] = MIDBLUE
        labels[blue_idx[1]] = NAVY
        for ci in blue_idx[2:]:
            labels[ci] = DEEPBLUE

    rest = (~bg) & (~blue)
    warm = rest & (B > warm_b) & ((A > warm_a) | (chroma >= gold_chroma))
    labels[warm & (chroma >= gold_chroma)] = GOLD
    pale = warm & (chroma < gold_chroma)
    labels[pale & (L >= skin_L)] = SKIN
    labels[pale & (L < skin_L)] = GOLD

    # bright neutral (and mid neutral) = silk; grey is NEVER mapped to BLACK,
    # because BLACK means "outside the board" and a grey patch turned into a
    # hole would saw the silhouette apart.
    labels[rest & ~warm] = WHITE
    return labels


def assign_labels(rgb_uint8, palette, lab=None, chunk=1_000_000):
    """Cluster id per pixel for an already-measured palette.

    rgb_uint8: uint8 [H,W,3]; palette: dict from quantize_palette(); lab:
    optional precomputed srgb_to_lab(rgb) to avoid a second conversion.
    Returns int64 [H,W].
    """
    arr = np.asarray(rgb_uint8)
    centers = np.array([c["lab"] for c in palette["clusters"]], np.float32)
    if centers.size == 0:
        raise ValueError("palette has no clusters")
    if lab is None:
        lab = srgb_to_lab(np.ascontiguousarray(arr[..., :3]))
    flat = np.ascontiguousarray(lab.reshape(-1, 3))
    return _assign(flat, centers, chunk=chunk).reshape(arr.shape[:2])


def classify(rgb_uint8, palette, config=None):
    """Classify an image against an already-measured palette.

    rgb_uint8: uint8 [H,W,3].  palette: the dict returned by
    quantize_palette() (only "clusters" is read).  config: optional Lab-rule
    overrides for map_clusters().

    Returns uint8 [H,W] with the same ids/dtype as s1_classify.
    """
    if not _is_uint8(rgb_uint8):
        raise TypeError("classify expects a uint8 image")
    arr = np.asarray(rgb_uint8)
    centers = np.array([c["lab"] for c in palette["clusters"]], np.float32)
    if centers.size == 0:
        raise ValueError("palette has no clusters")
    labels = map_clusters(centers, config)
    lab = srgb_to_lab(np.ascontiguousarray(arr[..., :3]))
    flat = lab.reshape(-1, 3)
    idx = _assign(flat, centers)
    return labels[idx].reshape(arr.shape[:2]).astype(np.uint8)


# ------------------------------------------------- anchored classification
def rgb_to_lab(rgb):
    """(H,W,3) uint8 RGB -> (H,W,3) float32 CIE-Lab (D65).

    Not a re-derivation: it calls :func:`srgb_to_lab`, so the matrix, the
    0.04045 linearisation break and the 6/29 f(t) break are the SAME constants
    ``s1_classify.rgb_to_lab`` uses (that one takes float32 0..255 because its
    input comes straight from ``np.asarray(PIL image)``, also RGB -- NOT BGR).

    Why not ``import`` s1_classify's version instead: s1_classify does
    ``import geo`` at module level, so a pure colour library would inherit the
    EDA geometry module's import state (it is under active rewrite -- importing
    a colour helper must not fail because a geometry file is mid-edit).  The
    two paths cannot drift because they share the same formulas/constants.

    Dtype is strict on purpose: silently accepting float 0..255 here is how
    half-converted images get classified as near-black.
    """
    arr = np.asarray(rgb)
    if arr.dtype != np.uint8:
        raise TypeError("rgb_to_lab expects uint8 RGB, got %s" % arr.dtype)
    if arr.ndim != 3 or arr.shape[2] != 3:
        raise ValueError("expected [H,W,3] RGB, got %s" % (arr.shape,))
    return srgb_to_lab(arr)


def _centers_bgr_to_lab(centers_bgr):
    """(k,3) BGR centres -> (k,3) float32 Lab (channels reversed, then Lab)."""
    c = np.asarray(centers_bgr, np.float64)
    rgb = np.clip(np.rint(c[:, ::-1]), 0, 255).astype(np.uint8)
    return srgb_to_lab(rgb.reshape(1, -1, 3))[0]


def merge_close_clusters(centers_bgr, counts, dl=18.0, frac=0.04):
    """两簇门槛：把「同色系明暗渐变」误劈出来的第二个颜色并回去。

    只按参考实现的口径看**亮→暗排序后的第 2、3 簇**（第 92-103 行）：
      |L*(c2) - L*(c3)| < dl  且  较小的簇占比 < frac
    -> 这是同一个墨色的暗部/高光，不是两个墨色。保留它会在成品上多出一个
    印不出来的色阶，并且从真正需要的那一档偷走面积（基准图上蓝区从 2 档
    改 3 档、midblue IoU 0.4995 -> 0.37829 就是这么来的）。

    ⚠ 单位坑：参考实现用的是 **OpenCV 的 Lab（L 0..255）**，它那里的「亮度差
    18」≈ CIE L* 的 7.06。本库全链路是 CIE-Lab（L 0..100），所以 ``dl`` 也按
    CIE L* 计；要逐位复刻参考实现的行为请传 ``dl=7.1``。

    counts: 每簇像素数（合并判定用 k-means 的原始计数，不用锚点分类后的计数，
            因为合并决定的是「调色板里有几个颜色」，越早越稳定）。
    Returns (centers_bgr_new, merged_mask bool [k], mode_str)；被吸收簇的
    中心被改写成幸存簇的中心，merged_mask[被吸收簇] = True（幸存簇保持 False
    —— 它仍是这个颜色的本体）。``mode_str``: 'auto(k=n)' 或
    'auto(k=n, merged-mid)'（k=4 时即契约里的那两个字面量）。
    """
    c = np.asarray(centers_bgr)
    if c.ndim != 2 or c.shape[1] != 3:
        raise ValueError("centers_bgr must be [k,3], got %s" % (c.shape,))
    cnt = np.asarray(counts, np.float64).reshape(-1)
    k = c.shape[0]
    if cnt.shape[0] != k:
        raise ValueError("counts must have k=%d entries, got %d" % (k, cnt.shape[0]))
    out = c.copy()
    merged = np.zeros(k, bool)
    mode = "auto(k=%d)" % k
    if k < 4:
        # 「中间两簇」存在的前提是至少 4 簇；k=2/3 时没有中间档可并。
        return out, merged, mode

    L = _centers_bgr_to_lab(c)[:, 0]
    order = np.argsort(-L, kind="stable")      # 亮 -> 暗
    mid_a, mid_b = int(order[1]), int(order[2])
    tot = float(cnt[mid_a] + cnt[mid_b])
    share = min(float(cnt[mid_a]), float(cnt[mid_b])) / max(1.0, tot)
    if abs(float(L[mid_a]) - float(L[mid_b])) < float(dl) and share < float(frac):
        big = mid_a if cnt[mid_a] >= cnt[mid_b] else mid_b
        small = mid_b if big == mid_a else mid_a
        out[small] = out[big]
        merged[small] = True
        mode = "auto(k=%d, merged-mid)" % k
    return out, merged, mode


def lab_anchors(centers_bgr, ratios=(0.6, 0.8, 1.0, 1.2)):
    """每个主色 × 每个明暗系数生成一个锚点（吸收源图阴影与高光）。

    锚点 = ``clip(center * ratio, 0, 255)``（截断，不做四舍五入：与参考实现
    ``np.clip(base*f,0,255).astype(np.uint8)`` 一致）再转 CIE-Lab。
    乘系数对所有通道同时生效，因此 BGR/RGB 顺序不影响锚点值。

    为什么需要这一步：单个墨色在 Lab 里是一条短线段而不是一个点。只给中心点，
    深发里的浅蓝高光会被判成白（丝印）或相邻蓝色档 —— 视觉上就是"深蓝上
    一堆细白条纹"。4 档（0.6/0.8/1.0/1.2）是参考实现实测的下限：3 档
    （0.72/1.0/1.18）会把高光并回深色、整片消失而且面积对账还显示通过。

    Returns (anchors_lab float32 [k*R,3], anchor_cluster int32 [k*R],
             anchor_ratio float32 [k*R])，按「簇主序、ratio 次序」排列。
    """
    c = np.asarray(centers_bgr)
    if c.ndim != 2 or c.shape[1] != 3:
        raise ValueError("centers_bgr must be [k,3], got %s" % (c.shape,))
    r = np.asarray(list(ratios), np.float32).reshape(-1)
    if r.size == 0:
        raise ValueError("ratios must not be empty")
    k = c.shape[0]
    scaled = np.clip(c[:, None, :].astype(np.float32) * r[None, :, None], 0.0, 255.0)
    flat_bgr = scaled.reshape(-1, 3).astype(np.uint8)          # 截断，同参考实现
    flat_rgb = np.ascontiguousarray(flat_bgr[:, ::-1])
    anchors = srgb_to_lab(flat_rgb.reshape(1, -1, 3))[0].astype(np.float32)
    anchor_cluster = np.repeat(np.arange(k, dtype=np.int32), r.size)
    anchor_ratio = np.tile(r, k).astype(np.float32)
    return anchors, anchor_cluster, anchor_ratio


def nearest_anchor_class(rgb_lab, anchors_lab, anchor_cluster, chunk=131072):
    """(H,W,3) Lab -> (H,W) int32 簇编号：取最近锚点（Lab 欧氏距离平方）所属簇。

    分块计算：整图一次广播会生成 N x M x 3 的临时数组（2.25M px × 16 锚点
    ≈ 430MB，直接 OOM 边缘）。chunk 行块把峰值压到 chunk*M*3*4 字节
    （默认 ~25MB）。
    """
    lab = np.asarray(rgb_lab, np.float32)
    if lab.ndim != 3 or lab.shape[2] != 3:
        raise ValueError("rgb_lab must be [H,W,3], got %s" % (lab.shape,))
    A = np.ascontiguousarray(anchors_lab, np.float32)
    ac = np.asarray(anchor_cluster).reshape(-1).astype(np.int32)
    if A.ndim != 2 or A.shape[1] != 3:
        raise ValueError("anchors_lab must be [M,3], got %s" % (A.shape,))
    if ac.shape[0] != A.shape[0]:
        raise ValueError("anchor_cluster (%d) != anchors (%d)"
                         % (ac.shape[0], A.shape[0]))
    H, W = lab.shape[:2]
    flat = np.ascontiguousarray(lab.reshape(-1, 3))
    out = np.empty(flat.shape[0], np.int32)
    step = max(1, int(chunk))
    for i0 in range(0, flat.shape[0], step):
        blk = flat[i0:i0 + step]
        d2 = ((blk[:, None, :] - A[None, :, :]) ** 2).sum(2)
        out[i0:i0 + step] = ac[d2.argmin(1)]
    return out.reshape(H, W)


def classify_anchored(rgb, k=4, ratios=(0.6, 0.8, 1.0, 1.2), dl=18.0,
                      frac=0.04, seed=0, config=None):
    """端到端：uint8 RGB [H,W,3] -> 锚点分色的簇图（端口自参考实现）。

    流程（每一步都能单独调用，便于接线时定位问题）：
      rgb_to_lab -> kmeans_lab -> 两簇门槛 -> lab_anchors -> nearest_anchor_class
      -> map_clusters（语义，用 ``config``）

    返回 dict（契约字段）一次给全：
      'cls'          (H,W) int32   每个像素的**簇编号**
      'centers_bgr'  (k,3) uint8   主色（BGR 顺序；合并后两簇共享同一色）
      'counts'       (k,)  int     锚点分类后的每簇像素数，sum == H*W
      'mode'         str           'auto(k=4)' / 'auto(k=4, merged-mid)'
      'anchors'      (M,3) float32 锚点 Lab
      'shares'       (k,)  float   counts / H*W，加起来 = 1
    另有便利字段（契约之外，只增不改）：
      'centers_rgb'  (k,3) uint8   同一组主色的 RGB 顺序（本流水线用这个）
      'centers_lab'  (k,3) float32 k-means 中心（Lab）
      'anchor_cluster' (M,) int32 / 'anchor_ratio' (M,) float32  锚点归属
      'cluster_class' (k,) uint8   每簇的 PCB 类别（map_clusters 的结果）
      'class'        (H,W) uint8   每像素的**类编号**（s1 那套 0..6）
      'class_shares' (7,) float    每类占比，和 = 1

    ``config`` 原样透传给 :func:`map_clusters`（Lab 判据覆盖）。**为什么这个
    参数必须存在**：``gold_chroma`` 这类判据是**绝对**色度门槛，浅暖色（奶油）
    只有靠它才能进 GOLD；本函数此前不接受任何覆盖，于是「配置给对了也分不对」
    —— 调用方根本没有入口，只能自己再实现一遍 map_clusters。实测（
    ``examples/whale-lion``，奶油 #F2E7D2 = L*91.86 / a*-0.06 / b*+9.42，
    chroma 9.42）：默认 ``gold_chroma=20`` 下 gold 一个像素都没有，
    ``config={'gold_chroma': 8.0}`` 后 gold 23.86%。s1_classify 里那份
    ``_map_clusters`` 是**刻意**不 import 本模块的（理由见 :func:`rgb_to_lab`
    的注释：不继承 geo 的 import 状态），所以两份默认值各自维护，改这里不改
    流水线，反之亦然。

    合并语义：被吸收簇不再是独立颜色 —— 它的锚点与幸存簇完全重合，argmin
    取首个，所以它拿到的可能是 0 像素、share=0。这是「并回」的正确结果，不是
    bug（参考实现里 gold 与 lblue 共用同一锚点，效果相同）。``cluster_class``
    按同一语义给：先对**未合并**的 k-means 中心分类，再把合并映射套上去，于是
    被吸收簇继承幸存簇的类别（"它就是这个颜色"）。
    """
    arr = np.asarray(rgb)
    if arr.dtype != np.uint8:
        raise TypeError("classify_anchored expects uint8 RGB, got %s" % arr.dtype)
    if arr.ndim != 3 or arr.shape[2] < 3:
        raise ValueError("expected [H,W,3|4] uint8, got %s" % (arr.shape,))
    img = np.ascontiguousarray(arr[..., :3])
    H, W = img.shape[:2]

    # 分块转 Lab：整图一次转要同时存在 srgb/lin/xyz/f 四份 float32 中间量
    # （2.25M px 峰值 ~250MB）；按 256 行分块把峰值压到 1/8 以下。
    lab = np.empty((H, W, 3), np.float32)
    for y0 in range(0, H, 256):
        lab[y0:y0 + 256] = srgb_to_lab(img[y0:y0 + 256])

    centers_lab, labels = kmeans_lab(lab.reshape(-1, 3), k=k, seed=seed)
    # 合并判定用 k-means 的原始计数：它衡量的是「调色板里有几个颜色」，
    # 锚点分类之后的计数已经混入了阴影归边，判门槛会漂。
    counts_kmeans = np.bincount(labels, minlength=centers_lab.shape[0])
    centers_bgr = np.ascontiguousarray(lab_to_srgb(centers_lab)[:, ::-1])
    centers_bgr_new, merged, mode = merge_close_clusters(
        centers_bgr, counts_kmeans, dl=dl, frac=frac)

    anchors, anchor_cluster, anchor_ratio = lab_anchors(centers_bgr_new, ratios)
    cls = nearest_anchor_class(lab, anchors, anchor_cluster)
    counts = np.bincount(cls.reshape(-1), minlength=centers_lab.shape[0]).astype(np.int64)
    shares = counts.astype(np.float64) / float(cls.size)

    # 语义：先对未合并中心分类，再让被吸收簇继承幸存簇的类别。用 centers_lab
    # （k-means 精确中心）而不是 centers_bgr_new 反算，避免 uint8 往返的舍入
    # 把恰好压在阈值上的簇判歪；合并只改写 center，不改「它是什么颜色」。
    cluster_class = map_clusters(centers_lab, config)
    for _i in np.flatnonzero(merged):
        _cand = np.flatnonzero(~merged & np.all(centers_bgr_new == centers_bgr_new[_i],
                                               axis=1))
        if _cand.size:
            cluster_class[_i] = cluster_class[int(_cand[0])]
    class_ids = cluster_class[cls].astype(np.uint8)
    return {
        "cls": cls,
        "centers_bgr": centers_bgr_new.astype(np.uint8),
        "counts": counts,
        "mode": mode,
        "anchors": anchors,
        "shares": shares,
        "centers_rgb": np.ascontiguousarray(centers_bgr_new[:, ::-1]).astype(np.uint8),
        "centers_lab": centers_lab,
        "anchor_cluster": anchor_cluster,
        "anchor_ratio": anchor_ratio,
        "cluster_class": cluster_class.astype(np.uint8),
        "class": class_ids,
        "class_shares": (np.bincount(class_ids.reshape(-1),
                                     minlength=len(CLASS_NAMES)).astype(np.float64)
                         / float(class_ids.size)),
    }


# --------------------------------------------------------------- selftest
def _synth_four_colours(w=128, h=128):
    """Four well-separated flat colours, one quadrant each."""
    cols = np.array([[10, 10, 10],       # near black   L* ~ 3
                     [30, 60, 140],      # blue         L* ~ 30
                     [200, 170, 70],     # gold         L* ~ 71
                     [250, 250, 250]],   # white        L* ~ 98
                    np.uint8)
    img = np.zeros((h, w, 3), np.uint8)
    img[:h // 2, :w // 2] = cols[0]
    img[:h // 2, w // 2:] = cols[1]
    img[h // 2:, :w // 2] = cols[2]
    img[h // 2:, w // 2:] = cols[3]
    return img


def _sha(arr):
    return hashlib.sha256(np.ascontiguousarray(arr).tobytes()).hexdigest()[:16]


def _synth_five_colours(w=200, h=200):
    """Five flat colours with a SKEWED area share (60% magenta, 10% each of
    four others) -- the case that makes a plain L-quantile init put three
    centres on the same dominant tone and report too few tones."""
    cols = np.array([[0, 208, 180],    # teal
                     [255, 94, 0],     # orange
                     [255, 214, 0],    # yellow
                     [32, 16, 80],     # purple
                     [255, 0, 128]],   # magenta (dominant)
                    np.uint8)
    img = np.empty((h, w, 3), np.uint8)
    img[:, :] = cols[4]
    for i in range(4):
        img[:, int(w * (i * 0.10)):int(w * ((i + 1) * 0.10))] = cols[i]
    return img


def _synth_pale_warm(w=160, h=160):
    """深蓝满幅底 + 奶油 + 中灰：复现「浅暖色进不了 GOLD」的那张图的骨架。

    三色取自实测的簇心（``_reports/artpcb/work/probe_repro.py``）：

      深蓝底   (37, 54, 88)     L*22.6  b*-22.8  chroma 23.3  -> DEEPBLUE
      中灰     (155, 162, 173)  L*66.2  b* -6.7  chroma  6.7  -> WHITE（不许变金）
      奶油     (242, 232, 216)  L*91.9  b* +9.4  chroma  9.4  -> 该是 GOLD

    奶油是关键：它 a*≈0 且 chroma 只有 9.4，所以默认 ``gold_chroma=20`` 下两个
    warm 子句都不成立，落进 WHITE（丝印）—— 这就是「配置给对了也分不对」。
    """
    img = np.empty((h, w, 3), np.uint8)
    img[:, :] = (37, 54, 88)
    img[h // 3:2 * h // 3, :] = (155, 162, 173)
    img[2 * h // 3:, :] = (242, 232, 216)
    return img


def selftest(verbose=True):
    fails = []
    names = []

    def check(name, ok, detail=""):
        names.append(name)
        if ok:
            if verbose:
                print("  [ok  ] %s %s" % (name, detail))
        else:
            fails.append(name)
            print("  [FAIL] %s %s" % (name, detail))

    # (c) sRGB -> Lab anchors, before anything else (a wrong Lab makes every
    # later number meaningless).
    anchors = [((255, 255, 255), (100.0, 0.0, 0.0)),
               ((0, 0, 0), (0.0, 0.0, 0.0)),
               ((255, 0, 0), (53.24, 80.09, 67.20))]
    for rgb, want in anchors:
        lab = srgb_to_lab(np.array([[rgb]], np.uint8))[0, 0]
        ok = all(abs(float(lab[i]) - want[i]) <= 0.5 for i in range(3))
        check("lab_anchor %s" % (rgb,), ok,
              "got L=%.3f a=%.3f b=%.3f want %s" % (lab[0], lab[1], lab[2], want))

    # round-trip through the inverse conversion (hex_rgb must mean something)
    probe = np.array([[[12, 200, 90], [240, 240, 230], [90, 40, 160]]], np.uint8)
    back = lab_to_srgb(srgb_to_lab(probe))
    err = int(np.abs(back.astype(np.int32) - probe.astype(np.int32)).max())
    check("lab_roundtrip", err <= 1, "max channel error %d" % err)

    # (a) determinism: same input twice -> byte-identical
    img = _synth_four_colours()
    p1 = quantize_palette(img, max_k=6)
    p2 = quantize_palette(img, max_k=6)
    j1 = json.dumps(p1, sort_keys=True, ensure_ascii=False)
    j2 = json.dumps(p2, sort_keys=True, ensure_ascii=False)
    check("determinism_quantize", j1 == j2,
          "sha=%s" % hashlib.sha256(j1.encode()).hexdigest()[:12])
    labs = srgb_to_lab(img).reshape(-1, 3)
    c1, l1 = kmeans_lab(labs, 4)
    c2, l2 = kmeans_lab(labs, 4)
    check("determinism_kmeans",
          _sha(c1) == _sha(c2) and _sha(l1) == _sha(l2),
          "centers sha=%s" % _sha(c1))

    # (b) a pure 4-colour image must yield exactly 4 clusters and the L* cuts
    # must fall in the EMPTY bands between them (not inside a cluster).
    check("four_colours_k", p1["k"] == 4, "k=%d clusters=%s"
          % (p1["k"], [c["hex_rgb"] for c in p1["clusters"]]))
    shares = [c["share"] for c in p1["clusters"]]
    check("four_colours_shares", all(abs(s - 0.25) < 0.02 for s in shares),
          "shares=%s" % [round(s, 4) for s in shares])
    L = np.sort(srgb_to_lab(img)[..., 0].ravel())
    gaps_ok = True
    for b in p1["boundaries"]:
        lo = np.searchsorted(L, b - 3.0, side="right")
        hi = np.searchsorted(L, b + 3.0, side="left")
        near = int(hi - lo)
        if near != 0:
            gaps_ok = False
    check("four_colours_boundaries_between_clusters", gaps_ok,
          "boundaries=%s" % p1["boundaries"])
    cls = classify(img, p1)
    used = sorted(set(int(v) for v in np.unique(cls)))
    check("four_colours_classes", used == [BLACK, NAVY, WHITE, GOLD],
          "classes=%s names=%s" % (used, [CLASS_NAMES[u] for u in used]))

    # (b2) skewed five-colour image: the L-quantile init must not collapse two
    # centres onto the dominant tone (that would report too few tones).
    p5 = quantize_palette(_synth_five_colours(), max_k=6)
    shares5 = [c["share"] for c in p5["clusters"]]
    check("five_colours_k", p5["k"] == 5,
          "k=%d hexes=%s" % (p5["k"], [c["hex_rgb"] for c in p5["clusters"]]))
    check("five_colours_shares",
          len(shares5) == 5 and abs(max(shares5) - 0.60) < 0.02
          and all(abs(s - 0.10) < 0.02 for s in shares5 if s < 0.30),
          "shares=%s" % [round(s, 3) for s in shares5])

    # ---- v2 anchored path --------------------------------------------------
    def _bgr_from_L(Ls):
        """Grey centres with chosen L* values -> BGR uint8 centres."""
        lab = np.array([[float(v), 0.0, 0.0] for v in Ls], np.float32)
        return np.ascontiguousarray(lab_to_srgb(lab)[:, ::-1])

    # two-cluster gate: middle pair ΔL*=10, small one 3% -> MUST merge
    c_merge = _bgr_from_L([90.0, 50.0, 60.0, 10.0])
    c_new, m_mask, m_mode = merge_close_clusters(
        c_merge, np.array([500, 30, 970, 500]))
    check("merge_gate_merges_close_pair",
          m_mode == "auto(k=4, merged-mid)" and bool(m_mask.any())
          and bool(m_mask.sum() == 1) and np.array_equal(c_new[1], c_merge[2]),
          "mode=%s mask=%s" % (m_mode, m_mask.tolist()))

    # middle pair ΔL*=40 -> MUST NOT merge
    c_far = _bgr_from_L([90.0, 60.0, 20.0, 5.0])
    c_new2, m_mask2, m_mode2 = merge_close_clusters(
        c_far, np.array([500, 970, 30, 500]))
    check("merge_gate_keeps_far_pair",
          m_mode2 == "auto(k=4)" and not m_mask2.any(),
          "mode=%s mask=%s" % (m_mode2, m_mask2.tolist()))

    anch, anch_c, anch_r = lab_anchors(c_far, ratios=(0.6, 0.8, 1.0, 1.2))
    check("anchors_count",
          anch.shape == (16, 3) and anch_c.shape == (16,) and anch_r.shape == (16,)
          and set(int(v) for v in np.unique(anch_c)) == {0, 1, 2, 3},
          "anchors=%s clusters=%s" % (anch.shape, np.unique(anch_c).tolist()))

    img4 = _synth_four_colours()
    r4a = classify_anchored(img4, k=4, seed=0)
    r4b = classify_anchored(img4, k=4, seed=0)
    check("classify_anchored_end_to_end",
          int(r4a["counts"].sum()) == img4.shape[0] * img4.shape[1]
          and abs(float(r4a["shares"].sum()) - 1.0) < 1e-9
          and _sha(r4a["cls"]) == _sha(r4b["cls"])
          and r4a["cls"].dtype == np.int32,
          "mode=%s counts=%s sum=%.6f" % (r4a["mode"], r4a["counts"].tolist(),
                                          float(r4a["shares"].sum())))

    # ---- 浅暖色（奶油）必须能进 GOLD，而且只许靠 config 进 ----------------
    # 反证结构：同一张图、同一组簇心，只改 gold_chroma。
    #   默认 20  -> 奶油 chroma 9.4 < 20 且 a*≈0 < 6  => WHITE，gold 占比 0
    #   覆盖 8.0 -> chroma 9.4 >= 8                     => GOLD
    # 中间灰 chroma 6.7 在两种设置下都必须是 WHITE（8.0 不许把灰吃成金）。
    imgw = _synth_pale_warm()
    sw_default = classify_anchored(imgw, k=3, seed=0)
    gold_default = float(sw_default["class_shares"][GOLD])
    check("pale_warm_default_lands_in_white",
          gold_default == 0.0
          and float(sw_default["class_shares"][WHITE]) > 0.3,
          "gold=%.4f white=%.4f cluster_class=%s"
          % (gold_default, float(sw_default["class_shares"][WHITE]),
             [CLASS_NAMES[int(v)] for v in sw_default["cluster_class"]]))

    sw_cfg = classify_anchored(imgw, k=3, seed=0, config={"gold_chroma": 8.0})
    gold_cfg = float(sw_cfg["class_shares"][GOLD])
    check("pale_warm_config_override_reaches_gold",
          abs(gold_cfg - 1.0 / 3.0) < 0.02,
          "gold=%.4f (want ~0.333) cluster_class=%s"
          % (gold_cfg, [CLASS_NAMES[int(v)] for v in sw_cfg["cluster_class"]]))

    # 覆盖只许改「真正暖的浅色」：中性灰两端都必须是 WHITE，而那张图里的
    # 微蓝灰（155,162,173 = b*-6.7，落在 blue_b 一侧）两端都必须是同一个类
    # ——「降 gold_chroma 顺手把灰吃成金」与「顺手把蓝灰改成别的」都是回归。
    neutral = np.empty((90, 90, 3), np.uint8)
    neutral[:, :] = (163, 163, 163)          # a*=b*=0, L*66
    n_default = classify_anchored(neutral, k=1, seed=0)
    n_cfg = classify_anchored(neutral, k=1, seed=0, config={"gold_chroma": 8.0})
    bluegrey = np.empty((90, 90, 3), np.uint8)
    bluegrey[:, :] = (155, 162, 173)
    bg_default = classify_anchored(bluegrey, k=1, seed=0)
    bg_cfg = classify_anchored(bluegrey, k=1, seed=0,
                               config={"gold_chroma": 8.0})
    check("override_only_moves_the_pale_warm",
          int(n_default["class"].mean()) == WHITE
          and int(n_cfg["class"].mean()) == WHITE
          and _sha(bg_default["class"]) == _sha(bg_cfg["class"]),
          "neutral default=%d cfg8=%d (want WHITE=%d); bluegrey %s vs %s"
          % (int(n_default["class"].mean()), int(n_cfg["class"].mean()), WHITE,
             CLASS_NAMES[int(bg_default["class"][0, 0])],
             CLASS_NAMES[int(bg_cfg["class"][0, 0])]))

    # 类编号字段的契约：dtype uint8、形状、占比和为 1、且与 cls 一致。
    check("class_fields_contract",
          r4a["class"].shape == img4.shape[:2]
          and r4a["class"].dtype == np.uint8
          and r4a["cluster_class"].shape == (4,)
          and abs(float(r4a["class_shares"].sum()) - 1.0) < 1e-9
          and np.array_equal(r4a["class"],
                             r4a["cluster_class"][r4a["cls"]]),
          "class=%s shares_sum=%.9f"
          % (r4a["class"].shape, float(r4a["class_shares"].sum())))

    total = len(names)
    print("SELFTEST=%s (%d checks, %d failed)"
          % ("PASS" if not fails else "FAIL", total, len(fails)))
    return 0 if not fails else 1


# ------------------------------------------------------------------- CLI
def _load_rgb(path):
    from PIL import Image  # only needed for the CLI
    return np.asarray(Image.open(path).convert("RGB"))


def main(argv=None):
    ap = argparse.ArgumentParser(description="CIE-Lab palette quantiser")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--image", default=None)
    ap.add_argument("--max-k", type=int, default=6)
    args = ap.parse_args(argv)
    if args.selftest:
        print("palette.py selftest")
        return selftest()
    if not args.image:
        ap.error("need --selftest or --image")
    img = _load_rgb(args.image)
    pal = quantize_palette(img, max_k=args.max_k)
    print("image %s  %dx%d" % (os.path.basename(args.image), img.shape[1], img.shape[0]))
    print("k=%d samples=%d stride=%d curve=%s"
          % (pal["k"], pal["samples"], pal["stride"], pal["inertia_curve"]))
    print("%-9s %6s  %-7s  %s" % ("hex", "share", "L*", "Lab"))
    for c in pal["clusters"]:
        print("%-9s %6.2f%%  L=%5.1f  [%6.1f %6.1f %6.1f]"
              % (c["hex_rgb"], 100.0 * c["share"], c["lab"][0],
                 c["lab"][0], c["lab"][1], c["lab"][2]))
    print("boundaries L*:", pal["boundaries"])
    cls = classify(img, pal)
    tot = float(cls.size)
    print("classify:", {CLASS_NAMES[k]: round(float((cls == k).sum()) / tot, 4)
                        for k in range(len(CLASS_NAMES))})
    return 0


if __name__ == "__main__":
    sys.exit(main())
