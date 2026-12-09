# -*- coding: utf-8 -*-
"""tests/eval_palette.py — how far do the hand-set palette thresholds stretch?

This is a *stage-1-only* evaluation: it never runs s2..s6, never writes into
work/, and takes a few seconds to a minute.  For every corpus image it
classifies twice —

  legacy        the production path, s1_classify.classify() with its hand-set
                cuts (v>132, v>70, hue windows) fitted to one illustration
  adaptive_lab  s1_classify.classify_adaptive_lab(), which measures the tone
                palette in CIE-Lab instead of assuming one

— and reports the numbers that tell whether the classification still describes
the picture:

  fg%            pixels whose class != BLACK.  BLACK means "outside the board",
                 so fg% is the board silhouette share of the frame.
  state%         per-state pixel shares (black/navy/midblue/deepblue/white/
                 gold/skin), dtype/ids exactly as s1 emits them.
  bg_like%       share of the frame that belongs to the *background tone*.
                 The background tone is measured, not assumed: the modal
                 palette cluster among the outermost 3% frame ("border ring").
  mis_fg%        of those background-like pixels, the share classified as
                 foreground (class != BLACK).  This is the misclassification
                 proxy: "called artwork even though its brightness/hue is
                 indistinguishable from the background".
  inflate pp     fg% - (100 - bg_like%), i.e. how many percentage points the
                 silhouette is inflated by background claimed as art.
  tones          number of palette clusters with >= 0.5% share (how many
                 tones the picture really has, measured by palette.py).
  blue_tones     of those, clusters on the blue side of the b* axis
                 (b* < -6, share >= 0.5%) — how many blue tones really exist.
  blue_tiers     distinct blue classes actually emitted (NAVY/MIDBLUE/
                 DEEPBLUE, each >= 0.5%).  legacy can never exceed 3; the gap
                 to blue_tones says how much tonal richness the classifier
                 collapsed.

Usage:
  python tests/eval_palette.py                     # all corpus configs
  python tests/eval_palette.py --min-case          # defect repro, 01 only
  python tests/eval_palette.py --out <md path> [--only 01-source]
  python tests/eval_palette.py --modes legacy,adaptive_lab

Output: a table to stdout and `out/corpus/palette-eval.md` (unless --out).
Exit code 0 = every selected image/mode ran to completion (a thrown exception
is a failure, it is not swallowed).
"""
import argparse
import datetime
import glob
import json
import os
import sys
import time

import numpy as np
from PIL import Image

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WS = os.path.dirname(REPO)               # D:\dsh\ws : workspace root of the CLI
sys.path.insert(0, os.path.join(REPO, "tools"))
import palette        # noqa: E402  (evaluation-only dependency)
import s1_classify as s1  # noqa: E402

CORPUS = os.path.join(REPO, "tests", "corpus")
DEFAULT_OUT = os.path.join(REPO, "out", "corpus", "palette-eval.md")
BLUE_IDS = (s1.NAVY, s1.MIDBLUE, s1.DEEPBLUE)
BLUE_B = -6.0          # b* below this = blue family (same axis palette.py uses)
MIN_SHARE = 0.005      # 0.5%: a tone below this is noise, not a tone


# ------------------------------------------------------------------ inputs
def resolve_src(rel):
    if os.path.isabs(rel):
        return rel
    for base in (WS, REPO, os.getcwd()):
        p = os.path.join(base, rel)
        if os.path.exists(p):
            return p
    return rel


def corpus_configs(only=None):
    paths = sorted(glob.glob(os.path.join(REPO, "config-corpus-*.json")))
    if only:
        keys = [k.strip() for k in only.split(",") if k.strip()]
        paths = [p for p in paths
                 if any(k in os.path.basename(p) for k in keys)]
    return paths


def load_image(cfg):
    """Replay s1's own crop -> bilinear upsample so the evaluation sees the
    exact pixels the classifier sees."""
    c = cfg["crop"]
    src = resolve_src(cfg["source"])
    if not os.path.exists(src):
        raise FileNotFoundError("missing source %s" % src)
    raster = float(cfg["work_px_per_mm"])
    scale = float(cfg["mm_per_px"]) * raster
    cw = int(c["x1"] - c["x0"])
    ch = int(c["y1"] - c["y0"])
    tw = int(round(cw * scale))
    th = int(round(ch * scale))
    im = Image.open(src).convert("RGB")
    crop = im.crop((int(c["x0"]), int(c["y0"]), int(c["x1"]), int(c["y1"])))
    arr = np.asarray(crop.resize((tw, th), Image.BILINEAR))
    return arr.astype(np.float32), np.ascontiguousarray(arr), {
        "src": src, "shape": (th, tw), "scale": scale,
        "raster": raster,
        "mm": (round(tw / raster, 2), round(th / raster, 2)),
    }


# -------------------------------------------------------------------- run
def run_mode(rgb, mode, cfg):
    t0 = time.time()
    info = None
    if mode == "legacy":
        cls = s1.classify(rgb)
    elif mode == "adaptive_lab":
        cls, info = s1.classify_adaptive_lab(rgb, cfg.get("adaptive") or {})
    else:
        raise ValueError("unknown mode %r" % (mode,))
    cls, n_hi = s1.demote_thin_highlights(cls, rgb)
    return cls, info, time.time() - t0, n_hi


def border_ring(H, W, frac=0.03):
    bw = max(4, int(round(min(H, W) * frac)))
    ring = np.zeros((H, W), bool)
    ring[:bw, :] = True
    ring[-bw:, :] = True
    ring[:, :bw] = True
    ring[:, -bw:] = True
    return ring


def metrics(rgb8, cls, pal):
    """All the numbers in one place; definitions are in the module docstring."""
    H, W = cls.shape
    tot = float(cls.size)
    shares = {s1.CLASS_NAMES[k]: float((cls == k).sum()) / tot
              for k in range(len(s1.CLASS_NAMES))}
    fg = float(shares_foreground(cls))

    lab = palette.srgb_to_lab(np.ascontiguousarray(rgb8[..., :3]))
    labels = palette.assign_labels(rgb8, pal, lab=lab)
    ring = border_ring(H, W)
    ring_counts = np.bincount(labels[ring].ravel(), minlength=pal["k"])
    bg_id = int(ring_counts.argmax())
    bg_like = labels == bg_id
    bg_share = float(bg_like.mean())
    mis_px = int(((cls != s1.BLACK) & bg_like).sum())
    mis_of_bg = mis_px / float(max(int(bg_like.sum()), 1))
    inflate = 100.0 * (fg - (1.0 - bg_share))

    tones = [c for c in pal["clusters"] if c["share"] >= MIN_SHARE]
    blue_tones = [c for c in tones if c["lab"][2] < BLUE_B]
    blue_tiers = sum(1 for k in BLUE_IDS if shares[s1.CLASS_NAMES[k]] >= MIN_SHARE)
    return {
        "shares": shares, "fg": fg, "bg_share": bg_share,
        "mis_of_bg": mis_of_bg, "mis_px": mis_px,
        "inflate_pp": inflate,
        "tones": len(tones), "blue_tones": len(blue_tones),
        "blue_tiers": blue_tiers, "gap": len(blue_tones) - blue_tiers,
        "bg_hex": pal["clusters"][bg_id]["hex_rgb"],
        "bg_lab": pal["clusters"][bg_id]["lab"],
    }


def shares_foreground(cls):
    return float((cls != s1.BLACK).sum()) / float(cls.size)


# ------------------------------------------------- defect: minimal case
def _pre_fix_map(centers, opt=None):
    """Verbatim copy of s1_classify._map_clusters BEFORE the warm-rule fix
    (2026-12-09): warm required a* > warm_a.  Kept ONLY so the defect stays
    reproducible after the fix; nothing ships through this function."""
    opt = dict(opt or {})
    centers = np.asarray(centers, np.float32)
    n = centers.shape[0]
    L, A, B = centers[:, 0], centers[:, 1], centers[:, 2]
    chroma = np.sqrt(A * A + B * B)
    labels = np.full(n, s1.WHITE, np.uint8)
    dark_L = float(opt.get("dark_L", 36.0))
    neutral_chroma = float(opt.get("neutral_chroma", 14.0))
    blue_b = float(opt.get("blue_b", -6.0))
    warm_a = float(opt.get("warm_a", 6.0))
    warm_b = float(opt.get("warm_b", 8.0))
    gold_chroma = float(opt.get("gold_chroma", 20.0))
    skin_L = float(opt.get("skin_L", 55.0))
    bg = (L < dark_L) & (chroma < neutral_chroma)
    labels[bg] = s1.BLACK
    blue = (~bg) & (B < blue_b)
    blue_idx = np.where(blue)[0][np.argsort(-L[blue])]
    if blue_idx.size == 1:
        labels[blue_idx[0]] = s1.NAVY
    elif blue_idx.size >= 2:
        labels[blue_idx[0]] = s1.MIDBLUE
        labels[blue_idx[1]] = s1.NAVY
        for ci in blue_idx[2:]:
            labels[ci] = s1.DEEPBLUE
    rest = (~bg) & (~blue)
    warm = rest & (A > warm_a) & (B > warm_b)          # <-- the defect
    labels[warm & (chroma >= gold_chroma)] = s1.GOLD
    pale = warm & (chroma < gold_chroma)
    labels[pale & (L >= skin_L)] = s1.SKIN
    labels[pale & (L < skin_L)] = s1.GOLD
    labels[rest & ~warm] = s1.WHITE
    return labels


def min_case(cfg_path, out_lines=None, emit_stdout=True):
    """Reproduce, in one command, the defect the evaluation found:

      legacy gold 10.2%  ->  adaptive_lab gold 0.0%

    It runs the real adaptive path, then applies the pre-fix rule and the
    shipped rule to the SAME cluster centres, so the difference is provably
    the rule and not a re-clustering artefact.  Exit 0.
    """
    cfg = json.load(open(cfg_path, "r", encoding="utf-8"))
    rgb, rgb8, meta = load_image(cfg)
    opt = cfg.get("adaptive") or {}
    lines = []

    def emit(s=""):
        lines.append(s)
        if emit_stdout:
            print(s)

    emit("[min-case] image      %s  work %dx%d" % (os.path.basename(cfg["source"]),
                                                   meta["shape"][1], meta["shape"][0]))
    emit("[min-case] as-of      %s" % datetime.datetime.now().astimezone().isoformat(timespec="seconds"))
    emit("[min-case] s1         %s" % os.path.basename(os.path.abspath(s1.__file__)))

    # 1) legacy gold, for the reference number
    leg = s1.classify(rgb)
    leg, _ = s1.demote_thin_highlights(leg, rgb)
    gold_legacy = float((leg == s1.GOLD).sum()) / float(leg.size)

    # 2) adaptive clusters + exact per-cluster pixel shares
    cls, info = s1.classify_adaptive_lab(rgb, opt)
    centers = np.asarray(info["centers_lab"], np.float32)
    lab = palette.srgb_to_lab(np.ascontiguousarray(rgb8[..., :3]))
    flat = lab.reshape(-1, 3)
    idx = s1._assign_lab(flat, centers)
    counts = np.bincount(idx, minlength=centers.shape[0]).astype(np.float64)
    share = counts / counts.sum()
    old_map = _pre_fix_map(centers, opt)
    new_map = s1._map_clusters(centers, opt)
    gold_old = float(share[old_map == s1.GOLD].sum())
    gold_new = float(share[new_map == s1.GOLD].sum())

    emit("[min-case] legacy gold share      = %.4f" % gold_legacy)
    emit("[min-case] adaptive gold, pre-fix = %.4f   (rule: a* > warm_a)" % gold_old)
    emit("[min-case] adaptive gold, shipped = %.4f   (rule: b* > warm_b & (a* > warm_a | chroma >= gold_chroma))"
         % gold_new)
    emit("[min-case] adaptive k=%d  inertia_curve=%s" % (info["k"], info["inertia_curve"]))
    emit("[min-case] clusters (L* a* b* chroma share -> pre-fix / shipped):")
    order = np.argsort(-share)
    for ci in order:
        L, A, B = centers[ci]
        ch = float(np.hypot(A, B))
        emit("  c%-2d L=%6.2f a=%6.2f b=%6.2f ch=%5.1f share=%6.2f%%  %-9s / %-9s"
             % (ci, L, A, B, ch, 100.0 * share[ci],
                s1.CLASS_NAMES[int(old_map[ci])], s1.CLASS_NAMES[int(new_map[ci])]))
    if out_lines is not None:
        out_lines.extend(lines)
    return {"gold_legacy": gold_legacy, "gold_old": gold_old,
            "gold_new": gold_new, "lines": lines, "k": int(info["k"]),
            "raster": meta["raster"], "shape": meta["shape"],
            "src": cfg["source"]}


# -------------------------------------------------------------------- md
def write_md(path, sections):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(sections) + "\n")
    os.replace(tmp, path)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--only", default=None,
                    help="comma-separated substrings of config-corpus-*.json")
    ap.add_argument("--modes", default="legacy,adaptive_lab")
    ap.add_argument("--min-case", action="store_true",
                    help="only reproduce the gold-loss defect on 01-source")
    ap.add_argument("--min-config",
                    default=os.path.join(REPO, "config.json"),
                    help="config used by --min-case (default: the production"
                         " config.json, so the repro runs at the shipped raster)")
    ap.add_argument("--no-write", action="store_true")
    args = ap.parse_args(argv)
    modes = [m.strip() for m in args.modes.split(",") if m.strip()]
    paths = corpus_configs(args.only)
    if not paths:
        print("FATAL no config-corpus-*.json matched", file=sys.stderr)
        return 2

    if args.min_case:
        res = min_case(args.min_config)
        ok = res["gold_legacy"] > 0.02 and res["gold_new"] > 0.02
        print("MIN_CASE=%s (legacy gold > 2%% and shipped adaptive gold > 2%%)"
              % ("PASS" if ok else "FAIL"))
        return 0 if ok else 1

    cmd = "%s %s" % (os.path.basename(sys.executable),
                     " ".join([os.path.basename(__file__)] + sys.argv[1:]))
    asof = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    rows = []
    errors = []
    min_lines = []

    for cfg_path in paths:
        name = os.path.basename(cfg_path).replace("config-corpus-", "").replace(".json", "")
        cfg = json.load(open(cfg_path, "r", encoding="utf-8"))
        try:
            rgb, rgb8, meta = load_image(cfg)
            pal = palette.quantize_palette(rgb8, max_k=8)
        except Exception as exc:                      # noqa: BLE001
            errors.append("%s: input/palette failed: %r" % (name, exc))
            print("ERROR %s: %r" % (name, exc))
            continue
        for mode in modes:
            try:
                cls, info, dt, n_hi = run_mode(rgb, mode, cfg)
                m = metrics(rgb8, cls, pal)
            except Exception as exc:                  # noqa: BLE001
                errors.append("%s/%s: %r" % (name, mode, exc))
                print("ERROR %s/%s: %r" % (name, mode, exc))
                continue
            rows.append({"name": name, "mode": mode, "shape": meta["shape"],
                         "raster": meta["raster"], "mm": meta["mm"],
                         "sec": dt, "n_hi": n_hi, "info": info, **m})

    hdr = ["image", "mode", "work_px", "mm", "fg%", "black%", "navy%", "midblue%",
           "deepblue%", "white%", "gold%", "skin%", "bg_like%", "mis_fg%",
           "inflate pp", "tones", "blue_tones", "blue_tiers", "gap", "sec"]

    def row_cells(r):
        sh = r["shares"]
        return [r["name"], r["mode"], "%dx%d" % (r["shape"][1], r["shape"][0]),
                "%.1fx%.1f" % r["mm"],
                "%.2f" % (100 * r["fg"]), "%.2f" % (100 * sh["black"]),
                "%.2f" % (100 * sh["navy"]), "%.2f" % (100 * sh["midblue"]),
                "%.2f" % (100 * sh["deepblue"]), "%.2f" % (100 * sh["white"]),
                "%.2f" % (100 * sh["gold"]), "%.2f" % (100 * sh["skin"]),
                "%.2f" % (100 * r["bg_share"]), "%.2f" % (100 * r["mis_of_bg"]),
                "%+.2f" % r["inflate_pp"], str(r["tones"]),
                str(r["blue_tones"]), str(r["blue_tiers"]), "%+d" % r["gap"],
                "%.1f" % r["sec"]]

    tbl = ["| " + " | ".join(hdr) + " |",
           "|" + "|".join(["---"] * len(hdr)) + "|"]
    for r in rows:
        tbl.append("| " + " | ".join(row_cells(r)) + " |")
    print("\n" + "\n".join(tbl) + "\n")

    # the minimal defect repro is part of the report, so run it (quietly on
    # stdout; its lines go into the markdown section below).
    min_res, min_lines = None, []
    try:
        min_res = min_case(args.min_config, emit_stdout=False)
        min_lines = min_res["lines"]
    except Exception as exc:                      # noqa: BLE001
        errors.append("min-case: %r" % (exc,))

    # ---- markdown
    sec = []
    sec.append("# palette generalization — legacy vs adaptive_lab (s1 only)")
    sec.append("")
    sec.append("- as-of: `%s` (Asia/Shanghai)" % asof)
    sec.append("- command: `python tests/eval_palette.py`  (this file: `tests/eval_palette.py`)")
    sec.append("- python: `%s`" % sys.executable)
    sec.append("- corpus: `tests/corpus/` (4 images; 01 = byte copy of `source.jpg`,"
               " 02/03/04 synthetic, reproduced by `tests/corpus/make_corpus.py`)")
    sec.append("- configs: `config-corpus-*.json`, design raster **26 px/mm**"
               " (24–30 window), all other geometry/rules inherited from `config.json`")
    sec.append("- scope: **s1 classification only**. s2..s6 are not run; nothing is"
               " written to `work/`.")
    sec.append("")
    sec.append("## How to read the numbers")
    sec.append("")
    sec.append("| metric | definition |")
    sec.append("|---|---|")
    sec.append("| fg% | pixels with class != BLACK; BLACK means \"outside the board\","
               " so this is the board silhouette share of the frame |")
    sec.append("| state% | per-state pixel share, ids exactly as `s1_classify` emits"
               " (0 black, 1 navy, 2 midblue, 3 white, 4 gold, 5 deepblue, 6 skin) |")
    sec.append("| bg_like% | share of pixels belonging to the **background tone**,"
               " measured as the modal `palette.py` cluster among the outer 3% border ring"
               " (never assumed to be \"dark\") |")
    sec.append("| mis_fg% | of the background-like pixels, the share classified as"
               " foreground — the misclassification proxy from the brief"
               " (\"called art although its brightness/hue matches the background\") |")
    sec.append("| inflate pp | fg% − (100 − bg_like%): how many percentage points of"
               " silhouette are invented out of background |")
    sec.append("| tones | palette clusters with share ≥ 0.5% (real tone count of the"
               " picture, CIE-Lab k-means in `tools/palette.py`) |")
    sec.append("| blue_tones / blue_tiers | blue-side clusters (b* < −6) with share"
               " ≥ 0.5% vs distinct blue states actually emitted"
               " (navy/midblue/deepblue, each ≥ 0.5%); **gap** = blue_tones − blue_tiers |")
    sec.append("")
    sec.append("## Table (one row per image per mode)")
    sec.append("")
    sec.extend(tbl)
    sec.append("")
    if errors:
        sec.append("## Errors")
        sec.append("")
        for e in errors:
            sec.append("- `%s`" % e)
        sec.append("")
    sec.append("## Defect found: the ENIG gold layer disappears on the baseline image")
    sec.append("")
    sec.append("Pre-fix reading (`s1_classify.py` sha256 `25485cd5cb79e18d10af155c1761f633f3c734ad7ef04bab0c2a10013a894c1a`,"
               " pre-fix evaluation as-of `2026-12-09T14:51:38+08:00`, archived at"
               " `out/_probe/palette/eval-before-fix.md`):")
    sec.append("")
    sec.append("```")
    sec.append("01-source  legacy      gold = 10.22%   (the ENIG line work the board is built around)")
    sec.append("01-source  adaptive    gold =  0.00%   (deepblue = 0.00% as well)")
    sec.append("```")
    sec.append("")
    sec.append("The adaptive implementation clustered the gold line work correctly —"
               " measured cluster centre `L* 63.8, a* −3.5, b* +36.9` (chroma 37.1, ~10% of"
               " the image) — but then mapped that whole cluster to WHITE because its warm"
               " predicate was `a* > warm_a (6.0)`.  **Materially:** the amber ENIG trace"
               " layer, the one layer that makes the board read as gold line work,"
               " vanished, even though the measurement was right.")
    sec.append("")
    sec.append("Physical criterion (why the old predicate is wrong, not just unlucky):"
               " gold is a **yellow** colour, so it lives on the +b* axis; in CIE-Lab"
               " its a* sits near the neutral axis and can be slightly negative once the"
               " gold is optically mixed with the dark blue it is drawn over (the"
               " illustration's gold is an olive-amber, not a pure orange).  A warmer-"
               "than-neutral test on a* is therefore the wrong half of the Lab plane:"
               " the rule must be driven by the **yellow chroma** —"
               " `b* > warm_b and (a* > warm_a or chroma >= gold_chroma)` — where the"
               " chroma clause is what admits the olive/amber gold, and the a* clause keeps"
               " saturated warm hues after the same path.")
    sec.append("")
    sec.append("Reproduce (one command, exit 0):")
    sec.append("")
    sec.append("```")
    sec.append("python tests/eval_palette.py --min-case")
    sec.append("```")
    sec.append("")
    sec.append("`--min-case` runs the real adaptive path, then applies **both** the pre-fix"
               " rule and the shipped rule to the *same* cluster centres, so the"
               " difference is provably the rule and not a re-clustering artefact:")
    sec.append("")
    if min_lines:
        sec.append("```")
        sec.extend(min_lines)
        sec.append("```")
    else:
        sec.append("_run with `--min-case` to fill in this section._")
    sec.append("")
    if min_res:
        corpus_gold = None
        for r in rows:
            if r["name"] == "01-source" and r["mode"] == "adaptive_lab":
                corpus_gold = r["shares"]["gold"]
        sec.append("")
        sec.append("After the fix, on the production config (`%s`, work raster %.0f px/mm,"
                   " adaptive k=%d):" % (os.path.basename(min_res["src"]),
                                         min_res["raster"], min_res["k"]))
        sec.append("")
        sec.append("```")
        sec.append("gold  legacy = %.4f    adaptive (pre-fix rule) = %.4f    adaptive (shipped rule) = %.4f"
                   % (min_res["gold_legacy"], min_res["gold_old"], min_res["gold_new"]))
        sec.append("```")
        sec.append("")
        if corpus_gold is not None:
            sec.append("The table's `01-source` row is the same image at the **corpus raster"
                       " 26 px/mm**, where the inertia elbow picks k=4 (fewer samples -> fewer"
                       " tones survive), so there the gold cluster also carries pale warm"
                       " highlight: gold = %.2f%%.  At the shipped 40 px/mm the k=6 clustering"
                       " separates it: gold = %.2f%%.  The defect itself is raster-"
                       "independent — the pre-fix rule returned gold = 0.00%% at both."
                       % (100.0 * corpus_gold, 100.0 * min_res["gold_new"]))
            sec.append("")
        sec.append("Residual limitation, measured and NOT hidden: adaptive_lab still decides"
                   " \"outside the board\" from darkness (`L* < dark_L and chroma < neutral_chroma`)."
                   " On 02-lineart (white background) and 03-saturated / 04-halftone (no flat"
                   " background at all) every mode reports fg ~94–100% and `mis_fg%` ~100% — the"
                   " silhouette is inflated by the background (`inflate pp` column). That is a"
                   " background-model defect, separate from the palette one fixed here; it is"
                   " left visible in the table rather than papered over.")
        sec.append("")
        sec.append("Also measured, also not fixed: at k=6 the baseline's blue family is"
                   " collapsed to two clusters, so adaptive emits no DEEPBLUE (legacy: 1.81%);"
                   " and on 04-halftone the picture really has 8 blue tones while any 3-tier"
                   " classifier emits at most 3 (gap +5).")
    sec.append("")
    if not args.no_write:
        write_md(args.out, sec)
        print("wrote %s" % args.out)

    if errors:
        print("EVAL=FAIL %d error(s)" % len(errors), file=sys.stderr)
        return 1
    print("EVAL=PASS %d image x %d mode(s)" % (len(paths), len(modes)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
