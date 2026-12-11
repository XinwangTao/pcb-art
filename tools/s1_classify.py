# -*- coding: utf-8 -*-
"""S1 — crop the art out of the EDA screenshot and classify it into 5 layer classes.

Why rules instead of nearest-palette: a nearest-RGB classifier maps the olive
eye-shadow / hair shading onto "gold" (they are close in RGB), which would print
broad gold blobs where the reference has thin gold line work. Measured on this
image: hue-restricted warm pixels are 10.3% and their EDT is thin (median 2 px),
i.e. genuine line work; the RGB-nearest classifier reported 13.7% "gold".

Classes:
  0 BLACK   background -> outside the board
  1 NAVY    deep blue   -> copper under soldermask  (dark blue)
  2 MIDBLUE bright blue -> no copper, soldermask only (lighter blue)
  3 WHITE              -> silkscreen
  4 GOLD               -> copper + soldermask opening (ENIG gold line work)

Usage:
  python s1_classify.py --config pcb-art/config.json [--stats]
Outputs (relative to workspace root):
  pcb-art/work/s1_classmap.npy       uint8 [H,W]
  pcb-art/work/s1_classmap.png       false-colour preview
  pcb-art/work/s1_rgb.png            the cropped, upsampled RGB actually classified
  pcb-art/work/s1_meta.json
"""
import argparse
import json
import os
import sys

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import geo  # noqa: E402

BLACK, NAVY, MIDBLUE, WHITE, GOLD, DEEPBLUE, SKIN = 0, 1, 2, 3, 4, 5, 6
CLASS_NAMES = ["black", "navy", "midblue", "white", "gold", "deepblue",
               "skin"]
SHOW = np.array([
    [0, 0, 0],        # black
    [16, 44, 110],    # navy
    [0, 110, 205],    # midblue
    [248, 250, 248],  # white
    [205, 168, 78],   # gold
    [6, 22, 62],      # deepblue  (deepest copper under mask)
    [246, 208, 196],  # skin      (bare soldermask, warm)
], np.uint8)

# 蓝色系的亮度分档（k-means 实测的 4 个中心，合并成 3 档）
#   (4,40,92)   v≈45  -> DEEPBLUE  厚铜
#   (47,85,108) v≈80  -> NAVY      铜（含中间过渡）
#   (7,87,163)  v≈86  -> NAVY      （同上，靠 hue/sat 区分而非只靠亮度）
#   (127,157,167) v≈150 -> MIDBLUE 无铜/高光
BLUE_DEEP_V = 70.0    # <= 这个亮度算最深一档
BLUE_MID_V = 132.0    # > 这个亮度算亮蓝（盖 FR-4）


def hue_deg(a):
    """RGB float32 [H,W,3] -> hue in degrees, saturation, value."""
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    mx = a.max(2)
    mn = a.min(2)
    d = np.maximum(mx - mn, 1e-6)
    h = np.zeros_like(mx)
    isr = (mx == r)
    h[isr] = ((g - b) / d)[isr] % 6.0
    isg = (mx == g) & ~isr
    h[isg] = ((b - r) / d)[isg] + 2.0
    isb = ~isr & ~isg
    h[isb] = ((r - g) / d)[isb] + 4.0
    h *= 60.0
    s = np.where(mx > 1.0, (mx - mn) / np.maximum(mx, 1.0), 0.0)
    return h, s, mx


def classify(a):
    """a: float32 [H,W,3] in 0..255 -> uint8 [H,W] class ids."""
    h, s, v = hue_deg(a)
    out = np.full(a.shape[:2], WHITE, np.uint8)

    # 1) background: very dark and not saturated
    bg = v < 46
    # 2) blue family: hue near 220 deg
    blueish = (h > 185) & (h < 265) & (s > 0.30) & (v > 40)
    # 3) warm line work: hue 18..72 deg
    warm = (h > 18) & (h < 72) & (s > 0.26) & (v > 72)
    # 4) white / near-neutral bright
    neutral = (s <= 0.30) & (v > 110)
    # 5) skin: warm red-orange, bright, and only WEAKLY saturated. Gold line
    # work sits in the same hue neighbourhood but is far more saturated
    # (measured: gold S median 0.55 vs skin 0.12), so the saturation cap is
    # what separates them -- and SKIN must be applied after GOLD.
    # The hue band WRAPS through 0 deg: sampled skin reads h=4.9 (240,184,179)
    # which a plain `h > 5` test rejects, so cover both sides of red.
    # Saturation cap 0.32 (not 0.48): ENIG gold line work on this artwork sits
    # around S 0.33-0.40, and a looser cap stole it into SKIN, which then left
    # the soldermask openings (derived from gold) below the 0.127 mm fab
    # minimum. Skin is much flatter than metal; keep the split tight.
    SKIN_S = (0.08, 0.32)
    SKIN_V = 150.0
    skin = (((h < 40.0) | (h > 335.0))
            & (s > SKIN_S[0]) & (s < SKIN_S[1]) & (v > SKIN_V))

    out[:] = WHITE
    out[bg] = BLACK
    out[blueish & ~bg] = NAVY
    # The blue family carries FOUR distinct tones in the source (k-means on
    # 3.89M blue pixels: centres at v≈45 / 80 / 86 / 150, and the k=4 elbow
    # still drops inertia 39% over k=3). Collapsing them to two tones is what
    # made the earlier render read flat. Split into three:
    #   DEEPBLUE  deepest  -> thick copper under mask
    #   NAVY      main body-> copper under mask
    #   MIDBLUE   bright   -> no copper, mask straight on FR-4
    blue_core = blueish & ~bg
    out[blue_core & (v <= BLUE_DEEP_V)] = DEEPBLUE
    out[blue_core & (v > BLUE_MID_V)] = MIDBLUE
    out[neutral & ~bg & ~blueish & ~warm] = WHITE
    out[warm & ~bg] = GOLD
    # Skin last, and explicitly after GOLD: a face rendered as white silk loses
    # the face entirely, and skin in the copper/ENIG layers would tint cheeks
    # gold. It maps to bare soldermask, so no fabrication layer changes.
    out[skin & ~bg] = SKIN

    # Anything left that is dark-ish grey (anti-aliased edges between blue and black)
    leftover = (v < 80) & (s <= 0.30) & ~bg
    out[leftover] = BLACK
    return out


def unify_face_skin(out, rgb, near_px=40.0, eye_min_px=3000):
    """Clean the face WITHOUT deleting its features.

    The illustration's face is one continuous non-blue region, but its colours
    classify inconsistently: flat skin lands in WHITE or SKIN depending on
    lighting, so the rendered face was beige/white confetti. An earlier attempt
    pointed every non-blue pixel at SKIN, which also erased the blush, the mouth
    and the nose -- the face turned into a blank oval.

    So split the face into three kinds, each with a REAL PCB meaning (these are
    all fabricable, not just recolouring):

      base  -> mask opening + no copper  = bare FR-4 laminate   (beige)
      blush -> mask opening + copper     = exposed ENIG gold    (warm gold)
      line  -> copper under blue mask    = dark navy            (line art)

    Returns (out, report).
    """
    rep = {"face_px": 0, "base_px": 0, "blush_px": 0, "line_px": 0,
           "changed_px": 0}
    skin = out == SKIN
    if not skin.any():
        return out, rep
    blue = (out == NAVY) | (out == MIDBLUE) | (out == DEEPBLUE)
    cand = ~blue & (out != BLACK)
    if not cand.any():
        return out, rep

    lab, n = geo.label(cand, 8)
    if n == 0:
        return out, rep
    skin_cnt = np.bincount(lab[skin], minlength=n + 1)
    skin_cnt[0] = 0
    if skin_cnt.max() < 5000:
        return out, rep
    face_id = int(skin_cnt.argmax())
    face = lab == face_id
    face_fill = geo.fill_holes(face)
    rep["face_px"] = int(face.sum())

    # Protect the eyes (and their highlights) and anything else large and blue.
    blab, bn = geo.label(blue, 8)
    bsz = np.bincount(blab.ravel(), minlength=bn + 1)
    bsz[0] = 0
    protect = np.zeros(face.shape, bool)
    for bid in np.where(bsz >= float(eye_min_px))[0]:
        m = blab == bid
        if (m & face_fill).any():
            protect |= geo.fill_holes(m)
    protect |= out == BLACK

    F = face_fill & ~protect
    # Distance guard: never touch an area with no skin anywhere near it, or the
    # collar below the chin gets painted too.
    #
    # The guard must NOT be a fixed radius from the original skin mask: a large
    # white patch on a lit cheek sits further than that from any skin-classified
    # pixel, so 36,377 px of face white escaped the clean-up and stayed as
    # confetti. Instead, grow the skin evidence THROUGH the face -- anything
    # reachable from skin without leaving the face belongs to the face.
    near = geo.dilate(skin, float(near_px))
    face_skin = near & face_fill
    for _ in range(4):
        nxt = geo.dilate(face_skin, float(near_px)) & face_fill
        if int(nxt.sum()) == int(face_skin.sum()):
            break
        face_skin = nxt
    F &= (near | face_skin)
    if not F.any():
        return out, rep

    R, G, B = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    hh, ss, vv = hue_deg(rgb)
    # Blush / mouth: distinctly pink. Red leads green AND blue is close to
    # green -- that second clause is what separates skin red from ENIG gold,
    # whose blue sits far below its green.
    Rm = np.maximum(R, 1.0)
    pink = ((R - G) / Rm > 0.18) & (np.abs(B - G) < 30.0) & (R > 140.0)
    # Line art: dark, and not the blue of the eyes (those are protected).
    line = (vv < 150.0) & ~((hh > 185.0) & (hh < 265.0) & (ss > 0.30))

    blush_m = F & pink
    line_m = F & line & ~pink
    base_m = F & ~pink & ~line

    # Keep only blush blobs that the face actually surrounds. Measured: the two
    # cheeks and the mouth have 83-93% skin in their 12 px ring, while stray
    # pink at the brow/hair edge has 8-18%. Without this, patches of skin
    # shading got promoted to ENIG gold outside the face.
    if blush_m.any():
        bl, bcnt = geo.label(blush_m, 8)
        keep = np.zeros(blush_m.shape, bool)
        bsz = np.bincount(bl.ravel(), minlength=bcnt + 1)
        bsz[0] = 0
        for bid in range(1, bcnt + 1):
            if bsz[bid] < 200:
                continue
            m = bl == bid
            ring = geo.dilate(m, 12.0) & ~m
            if not ring.any():
                continue
            share = float((ring & skin).sum()) / float(ring.sum())
            if share >= 0.45:
                keep |= m
        blush_m = keep
        base_m = F & ~blush_m & ~line_m

    rep["blush_px"] = int(blush_m.sum())
    rep["line_px"] = int(line_m.sum())
    rep["base_px"] = int(base_m.sum())
    rep["changed_px"] = int(F.sum())

    out = out.copy()
    # Base becomes SKIN (bare laminate); features keep their own classes.
    out[base_m] = SKIN
    out[blush_m] = GOLD
    out[line_m] = NAVY
    return out, rep


def demote_thin_highlights(out, rgb, thin_half_px=3.2, near_px=6.0):
    """蓝色区域内的细白高光 → MIDBLUE。

    原图头发/衣料上的柔和高光又亮又低饱和，会落进 WHITE 类，
    渲染出来就是深蓝上的一堆细白条纹（视觉上像"撕裂"）。
    真正的高光在 PCB 上应表现为"阻焊下无铜/浅铜"的更亮蓝色，
    所以改判 MIDBLUE —— 既消噪，又补上原画的浅蓝色阶。
    """
    white = out == WHITE
    if not white.any():
        return out, 0
    blueish = (out == NAVY) | (out == DEEPBLUE) | (out == MIDBLUE)
    if not blueish.any():
        return out, 0
    # 白色连通体的半宽：用距离变换的局部最大值近似
    dt = geo.edt(white)
    thin = dt < float(thin_half_px)
    near_blue = geo.dilate(blueish, float(near_px))
    # NB: dt is 0 everywhere OUTSIDE white, so 	hin alone is true for the
    # whole image -- the white term is mandatory here.
    sel = white & thin & near_blue
    n = int(sel.sum())
    if n:
        out = out.copy()
        out[sel] = MIDBLUE
    return out, n


def demote_thin_midblue(out, px_per_mm, min_feature_mm, mode="component"):
    """MIDBLUE 里「窄于工艺下限」的亮蓝条带 → NAVY。

    为什么必须做这一步（这是 midblue IoU 只有 0.378 的根因，不是平滑不够）：
    BLUE_MID_V=132 这条亮度线切出来的 MIDBLUE，一大半是「navy 与 white 之间的
    抗锯齿过渡带」——1~2 px 宽的亮蓝细边，撒在每一根线条的两侧。它是**分类器的
    产物，不是图上的形状**。而 PCB 上 midblue 的物理含义是「该处无铜、阻焊直接盖
    在基材上」，那是一个有面积的区域，不可能只有 1 px 宽（工艺下限 0.127 mm；
    40 px/mm 下就是 5 px）。于是 s3 的补宽/收边必然把这些细边吃掉，s5 再把两者
    一比，IoU 自然只有 0.378。

    ``mode`` 两档（按实测选，不按偏好选）：

    * ``"pixel"`` —— 逐像素距离变换半宽 < min_feature/2 就降档。保守，只动细边。
      实测：midblue 0.37829 → 0.41872，navy 0.80457 → 0.85144。
    * ``"component"`` —— **按连通域整块**判断：一个 MIDBLUE 连通域的**最窄处**
      （`geo.component_widths` 的逐域 max(EDT)，与 s6 的 width 门同一把尺）
      小于工艺下限，就整块降档。理由：一个「平均很宽但某处只有 1 px」的连通域
      在 s3 补宽/收边后必然碎裂成互不相连的碎片，s5 逐像素比必然大面积错配；
      而它作为「无铜区」在物理上是**一整块基材**，要么成立要么不成立。

    ⚠ 用的是 `geo.component_widths`（s6 审计侧同一份量具），不是自己另写一个
    「最细 1% 分位」—— 本项目已经因为「优化侧与审计侧两把尺」判红过一次
    （AGENTS.md §「量具」第 5 条，s3 自报 0.2915 mm vs s6 实测 0.1118 mm）。
    """
    mid = out == MIDBLUE
    if not mid.any():
        return out, 0
    min_w_mm = float(min_feature_mm)
    if min_w_mm <= 0 or px_per_mm <= 0:
        return out, 0
    if mode == "component":
        widths, labels, n = geo.component_widths(mid, float(px_per_mm))
        if n == 0:
            return out, 0
        # widths[i] 对应 label i+1；找宽度达标的域，其余整块降档
        ok = np.zeros(n + 1, bool)
        ok[1:] = widths >= min_w_mm
        sel = (labels > 0) & ~ok[labels]
        n_sel = int(sel.sum())
        if not n_sel:
            return out, 0
        out = out.copy()
        out[sel] = NAVY
        return out, n_sel
    # pixel 档（默认）
    half_px = 0.5 * min_w_mm * float(px_per_mm)
    if half_px <= 0:
        return out, 0
    # edt 在 MIDBLUE 之外恒为 0，所以必须与 mid 相与，否则整幅图都会被选中
    thin = mid & (geo.edt(mid) < half_px)
    n = int(thin.sum())
    if not n:
        return out, 0
    out = out.copy()
    out[thin] = NAVY
    return out, n


# ------------------------------------------------ paletteMode="adaptive_lab"
# The thresholds above were fitted to ONE illustration (v>132 / v>70 / hue
# windows).  The moment the input changes, they stop being a description of the
# picture and start being a claim about it.  adaptive_lab replaces the hand-set
# cuts with a measurement: cluster the pixels in CIE-Lab (perceptually uniform,
# so "how different do these two blues look" is a distance, not a guess), let
# the elbow of the inertia curve decide how many tones the picture actually
# has, then attach PCB meanings to the clusters by LAB GEOMETRY (b* blue axis =
# copper under mask, warm chroma = ENIG opening, high L + low chroma = silk).
# No hard-coded brightness cuts survive on this path.
#
# Not on this path: unify_face_skin().  That heuristic is specific to the
# baseline character (it needs one large skin blob plus protected blue eyes) and
# simply never fires on a picture that has no skin; keeping it out of the
# adaptive path is what makes the mode reproducible on arbitrary input.

def rgb_to_lab(a):
    """sRGB float32 [H,W,3] in 0..255 -> CIE-Lab (D65) float32 [H,W,3]."""
    srgb = a.astype(np.float32) / 255.0
    lin = np.where(srgb <= 0.04045, srgb / 12.92,
                   ((srgb + 0.055) / 1.055) ** 2.4)
    m = np.array([[0.4124564, 0.3575761, 0.1804375],
                  [0.2126729, 0.7151522, 0.0721750],
                  [0.0193339, 0.1191920, 0.9503041]], np.float32)
    xyz = np.maximum(lin @ m.T, 0.0) / np.array([0.95047, 1.0, 1.08883],
                                                np.float32)
    d = 6.0 / 29.0
    f = np.where(xyz > d ** 3, np.cbrt(xyz),
                 xyz / (3.0 * d * d) + 4.0 / 29.0)
    L = 116.0 * f[..., 1] - 16.0
    aa = 500.0 * (f[..., 0] - f[..., 1])
    bb = 200.0 * (f[..., 1] - f[..., 2])
    return np.stack([L, aa, bb], axis=-1).astype(np.float32)


def _assign_lab(seg, centers):
    """Nearest centre index for a [N,3] Lab block (chunked to bound memory)."""
    out = np.empty(seg.shape[0], np.int32)
    step = 1_000_000
    for i0 in range(0, seg.shape[0], step):
        blk = seg[i0:i0 + step]
        d2 = ((blk[:, None, :] - centers[None, :, :]) ** 2).sum(2)
        out[i0:i0 + step] = d2.argmin(1)
    return out


def _kmeans_lab(samples, k, rng, iters=24):
    """Deterministic Lloyd k-means (k-means++ seeding from a seeded RNG)."""
    n = samples.shape[0]
    centers = np.empty((k, 3), np.float32)
    centers[0] = samples[0]
    d2 = ((samples - centers[0]) ** 2).sum(1)
    for i in range(1, k):
        tot = float(d2.sum())
        if tot <= 0.0:
            centers[i] = samples[int(rng.integers(n))]
        else:
            centers[i] = samples[int(rng.choice(n, p=d2 / tot))]
        d2 = np.minimum(d2, ((samples - centers[i]) ** 2).sum(1))
    for _ in range(iters):
        lab = _assign_lab(samples, centers)
        new = centers.copy()
        for i in range(k):
            m = lab == i
            if m.any():
                new[i] = samples[m].mean(0)
        done = np.allclose(new, centers, atol=1e-3)
        centers = new
        if done:
            break
    lab = _assign_lab(samples, centers)
    inertia = float(((samples - centers[lab]) ** 2).sum())
    return centers, inertia


def _auto_k(samples, opt, rng):
    """How many tones does this picture actually have? Elbow on inertia."""
    k_min = max(2, int(opt.get("k_min", 4)))
    k_max = max(k_min + 1, int(opt.get("k_max", 8)))
    elbow = float(opt.get("elbow", 0.22))
    curve = {}
    centers = {}
    for k in range(k_min, k_max + 1):
        c, inertia = _kmeans_lab(samples, k, rng)
        curve[k] = round(inertia, 3)
        centers[k] = c
        if len(curve) >= 2:
            ks = sorted(curve)
            prev, nxt = curve[ks[-2]], curve[ks[-1]]
            if prev > 0 and (prev - nxt) / prev < elbow:
                return ks[-2], centers[ks[-2]], curve
    k_best = max(curve)
    return k_best, centers[k_best], curve


def _map_clusters(centers, opt):
    """Attach a PCB layer meaning to each Lab cluster centre."""
    n = centers.shape[0]
    L = centers[:, 0]
    A = centers[:, 1]
    B = centers[:, 2]
    chroma = np.sqrt(A * A + B * B)
    labels = np.full(n, WHITE, np.uint8)

    dark_L = float(opt.get("dark_L", 36.0))
    neutral_chroma = float(opt.get("neutral_chroma", 14.0))
    blue_b = float(opt.get("blue_b", -6.0))
    warm_a = float(opt.get("warm_a", 6.0))
    warm_b = float(opt.get("warm_b", 8.0))
    gold_chroma = float(opt.get("gold_chroma", 20.0))
    skin_L = float(opt.get("skin_L", 55.0))
    white_L = float(opt.get("white_L", 60.0))

    # background = dark AND achromatic -> outside the board
    bg = (L < dark_L) & (chroma < neutral_chroma)
    labels[bg] = BLACK

    # blue family -> copper under soldermask.  b* is the blue-yellow axis:
    # strongly negative b* is blue, and the LIGHTEST blue has the least copper
    # under it, so sort the blue clusters by L and climb the tiers.
    blue = (~bg) & (B < blue_b)
    blue_idx = np.where(blue)[0][np.argsort(-L[blue])]
    if blue_idx.size == 1:
        labels[blue_idx[0]] = NAVY
    elif blue_idx.size >= 2:
        labels[blue_idx[0]] = MIDBLUE
        labels[blue_idx[1]] = NAVY
        for ci in blue_idx[2:]:
            labels[ci] = DEEPBLUE

    # warm family: a* and b* both positive.  Saturated warm = exposed ENIG;
    # pale bright warm = bare laminate (skin on the baseline board).
    rest = (~bg) & (~blue)
    # 金是"黄色"：它的色度长在 +b* 轴上，a* 反而靠近中性轴（在这张基准图上实测
    # 金线簇中心 L*63.8 / a*-3.5 / b*+36.9，是压在深蓝上的橄榄琥珀金）。只用
    # a* > warm_a 判定"暖色"，会把整簇 ENIG 金线判成 WHITE（legacy gold 10.2%
    # -> adaptive gold 0.0%，整层金线消失）。所以用黄色色度主导判定，a* 子句只
    # 留给更偏红的高饱和暖色。
    warm = rest & (B > warm_b) & ((A > warm_a) | (chroma >= gold_chroma))
    labels[warm & (chroma >= gold_chroma)] = GOLD
    pale = warm & (chroma < gold_chroma)
    labels[pale & (L >= skin_L)] = SKIN
    labels[pale & (L < skin_L)] = GOLD

    # whatever is left: bright neutral = silk, mid neutral = silk as well.
    # Grey is NEVER mapped to BLACK: BLACK means "outside the board", and a
    # mid-grey region turned into a hole would saw the silhouette apart.
    other = (~bg) & (~blue) & (~warm)
    labels[other & (L >= white_L)] = WHITE
    labels[other & (L < white_L)] = WHITE
    return labels


def classify_adaptive_lab(a, opt=None):
    """a: float32 [H,W,3] 0..255 -> (uint8 class ids, info dict)."""
    opt = dict(opt or {})
    H, W = a.shape[:2]
    chunk = max(64, int(opt.get("chunk_rows", 256)))
    lab = np.empty((H, W, 3), np.float32)
    for y0 in range(0, H, chunk):
        lab[y0:y0 + chunk] = rgb_to_lab(a[y0:y0 + chunk])
    flat = lab.reshape(-1, 3)

    max_samples = max(1000, int(opt.get("max_samples", 120000)))
    stride = max(1, flat.shape[0] // max_samples)
    samples = np.ascontiguousarray(flat[::stride])
    rng = np.random.default_rng(int(opt.get("seed", 7)))
    k, centers, curve = _auto_k(samples, opt, rng)
    labels = _map_clusters(centers, opt)
    out = np.empty(flat.shape[0], np.uint8)
    out[:] = labels[_assign_lab(flat, centers)]
    info = {
        "k": int(k), "inertia_curve": curve,
        "centers_lab": [[round(float(v), 2) for v in row] for row in centers],
        "cluster_class": [CLASS_NAMES[int(v)] for v in labels],
        "samples": int(samples.shape[0]), "stride": int(stride),
    }
    return out.reshape(H, W), info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--stats", action="store_true")
    args = ap.parse_args()

    cfg = json.load(open(args.config, "r", encoding="utf-8"))
    c = cfg["crop"]
    src = cfg["source"]
    if not os.path.exists(src):
        print(f"S1=FATAL missing source {src}", file=sys.stderr)
        return 2

    s_mm = float(cfg["mm_per_px"])
    work = float(cfg["work_px_per_mm"])
    # px per source pixel at the working resolution
    scale = s_mm * work
    cw = int(c["x1"] - c["x0"])
    ch = int(c["y1"] - c["y0"])
    tw = int(round(cw * scale))
    th = int(round(ch * scale))

    im = Image.open(src).convert("RGB")
    crop = im.crop((int(c["x0"]), int(c["y0"]), int(c["x1"]), int(c["y1"])))
    up = crop.resize((tw, th), Image.BILINEAR)

    rgb = np.asarray(up).astype(np.float32)
    mode = str(cfg.get("paletteMode", "legacy") or "legacy")
    adapt_info = None
    if mode == "legacy":
        cls = classify(rgb)
    elif mode == "adaptive_lab":
        cls, adapt_info = classify_adaptive_lab(rgb, cfg.get("adaptive") or {})
        print(f"S1 paletteMode=adaptive_lab k={adapt_info['k']} "
              f"clusters={adapt_info['cluster_class']}")
    else:
        print(f"S1=FATAL unknown paletteMode '{mode}'; "
              f"expected 'legacy' or 'adaptive_lab'", file=sys.stderr)
        return 2
    cls, n_hi = demote_thin_highlights(cls, rgb)

    # midblue 的下一页：把「窄于工艺下限」的亮蓝条带降回 navy。
    # 默认关闭（关掉时 meta 与产物保持历史逐字节一致）；config 里
    # "midblueThinDemote": true 才启用。见 demote_thin_midblue 的 docstring。
    n_mb_thin = 0
    _mb_opt = cfg.get("midblueThinDemote")
    if _mb_opt:
        _mb_mode = "component" if _mb_opt is True else str(_mb_opt)
        if _mb_mode not in ("pixel", "component"):
            _mb_mode = "component"
        cls, n_mb_thin = demote_thin_midblue(
            cls, work, float(cfg["rules"]["min_feature_mm"]), mode=_mb_mode)
        print(f"  midblue thin demote [{_mb_mode}]: {n_mb_thin:,} px -> navy")

    # 图类判别：fullcolor / lineart / flat / halftone / tonal。
    # s2/s3 靠这个记录决定用哪套剪影与分色语义（白底 floodFill 只对 fullcolor 成立）。
    # 默认 off，保持历史行为；"imageMode": "auto" 才写 meta。
    #
    # "tonal"（连续调/照片级渲染）**只能显式指定**，检测器不自动判它：
    # 误判成 fullcolor 只是信息少一点，误判成 tonal 会把扁平插画抖成麻点。
    # 检测器仍会给 ev["tonal_hint"] 作为建议，由人决定是否切过来。
    img_mode, mode_ev = None, None
    _im = str(cfg.get("imageMode", "off") or "off")
    if _im == "auto":
        try:
            import modes  # noqa: E402  (同目录，延迟 import 避免基线依赖)
            img_mode, mode_ev = modes.detect_image_mode(
                np.clip(rgb, 0, 255).astype(np.uint8))
            print(f"S1 image_mode={img_mode} evidence="
                  + json.dumps(mode_ev, ensure_ascii=False, sort_keys=True))
        except Exception as exc:  # 图类判别失败不该让整条链停
            img_mode = None
            print(f"S1=WARN image mode detection failed: {exc}", file=sys.stderr)
    elif _im in ("tonal", "padart"):
        # 显式指定：仍然算一遍证据（对应的 *_hint 会被记录），但**结论**用指定值。
        # padart（沉金焊盘点阵 + 45° 斜线段，tools/art_padart.py）与 tonal 同一条
        # 理由必须显式启用：误判成 fullcolor 只是信息少一点，误判成 padart 会把
        # 平涂/撞色图铺成一片均匀网点。检测器只在 evidence 里给 padart_hint。
        img_mode = _im
        _hint_key = "tonal_hint" if _im == "tonal" else "padart_hint"
        try:
            import modes  # noqa: E402
            _det, mode_ev = modes.detect_image_mode(
                np.clip(rgb, 0, 255).astype(np.uint8))
            mode_ev["specified_by"] = "cfg imageMode=" + _im
            mode_ev["detector_said"] = _det
            _hint = (mode_ev.get(_hint_key) or {}).get("suggest")
            if not _hint:
                print("S1=WARN imageMode=%s 是显式指定的，但检测器的 %s "
                      "建议为 False（这张图可能不适合这套语义）" % (_im, _hint_key),
                      file=sys.stderr)
        except Exception as exc:
            mode_ev = {"specified_by": "cfg imageMode=" + _im,
                       "detector_error": str(exc)}
        print("S1 image_mode=%s evidence=" % _im
              + json.dumps(mode_ev, ensure_ascii=False, sort_keys=True))

    os.makedirs("pcb-art/work", exist_ok=True)
    np.save("pcb-art/work/s1_classmap.npy", cls)
    Image.fromarray(SHOW[cls]).save("pcb-art/work/s1_classmap.png")
    up.save("pcb-art/work/s1_rgb.png")

    counts = {CLASS_NAMES[k]: int((cls == k).sum()) for k in range(len(CLASS_NAMES))}
    frac = {k: round(v / float(cls.size), 5) for k, v in counts.items()}
    meta = {
        "source": src, "crop": c,
        "mm_per_px": s_mm, "work_px_per_mm": work,
        "upsample_scale": round(scale, 6),
        "shape": [int(th), int(tw)],
        "mm_size": [round(tw / work, 4), round(th / work, 4)],
        "counts": counts, "frac": frac,
        "thin_highlight_to_midblue_px": int(n_hi),
    }
    # Legacy path keeps the historical meta.json byte-for-byte: adding a key
    # there would change the file the cache keys on for no gain.  Only the
    # adaptive path records what it decided.
    if mode != "legacy":
        meta["palette_mode"] = mode
        meta["adaptive"] = adapt_info
    if n_mb_thin:
        meta["thin_midblue_to_navy_px"] = int(n_mb_thin)
    if img_mode is not None:
        meta["image_mode"] = img_mode
        meta["image_mode_evidence"] = mode_ev
    json.dump(meta, open("pcb-art/work/s1_meta.json", "w", encoding="utf-8"),
              ensure_ascii=False, indent=2, sort_keys=True)

    if args.stats:
        print("S1 shape", th, "x", tw, " mm", meta["mm_size"])
        for k in CLASS_NAMES:
            print(f"  {k:8s} {counts[k]:9d}  {frac[k]*100:6.2f}%")
        print(f"  (细白高光改判亮蓝: {n_hi:,} px)")
    print(f"S1=PASS shape={th}x{tw} mm={meta['mm_size'][0]}x{meta['mm_size'][1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
