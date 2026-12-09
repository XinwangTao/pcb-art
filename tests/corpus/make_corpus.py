# -*- coding: utf-8 -*-
"""Build the 4-image palette corpus for the pcb-art classifier.

Why a corpus: ``s1_classify.classify()`` carries hand-fitted brightness cuts
(``v > 132`` etc.) that were measured on ONE illustration.  A second image is
the only way to see whether those cuts describe the picture or describe the
accident.  This script makes three synthetic styles that are *structurally*
different from the baseline (line art / saturated flat colour / continuous
halftone), plus a byte-copy of the baseline itself as the reference.

All three synthetic images are deterministic: fixed seed, no wall clock, no
network, no PIL version-dependent randomness beyond the fixed drawing calls.
Re-running this script overwrites them byte-for-byte.

Usage:
  python tests/corpus/make_corpus.py            # (re)generate all four
  python tests/corpus/make_corpus.py --list     # only print what is there

Outputs (this directory):
  01-source.jpg     byte-copy of ../../source.jpg            (baseline)
  02-lineart.png    900x1100, white + thin black line art, 3 flat colours
  03-saturated.png  1000x1000, 5 flat saturated colours, bold geometry
  04-halftone.png   1100x900, continuous radial tone + halftone dots + noise
"""
import argparse
import hashlib
import os
import shutil
import sys

import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))          # D:\dsh\ws\pcb-art
SOURCE = os.path.join(REPO, "source.jpg")


# --------------------------------------------------------------- line art
def make_lineart(w=900, h=1100):
    """Big white field, thin black lines, few colours (the opposite of the
    baseline, which is mostly dark blue with thick painted regions)."""
    im = Image.new("RGB", (w, h), (255, 255, 255))
    d = ImageDraw.Draw(im)
    black = (16, 16, 16)
    grey = (150, 150, 150)

    # outer frame: thick black border so the crop always contains background
    d.rectangle([0, 0, w - 1, h - 1], outline=black, width=6)

    # head
    cx, cy, r = w // 2, 250, 120
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=black, width=4)
    # flat black hair cap (a real filled region, not just line work)
    d.chord([cx - r, cy - r, cx + r, cy + r + 20], 180, 360, fill=black)
    # eyes + mouth, thin
    d.ellipse([cx - 52, cy - 28, cx - 20, cy + 4], outline=black, width=3)
    d.ellipse([cx + 20, cy - 28, cx + 52, cy + 4], outline=black, width=3)
    d.arc([cx - 40, cy + 20, cx + 40, cy + 78], 20, 160, fill=black, width=3)

    # body outline
    d.polygon([(cx - 150, 900), (cx - 95, 420), (cx + 95, 420),
               (cx + 150, 900)], outline=black, width=4)
    # collar + arms
    d.line([(cx - 95, 470), (cx - 210, 700)], fill=black, width=4)
    d.line([(cx + 95, 470), (cx + 210, 700)], fill=black, width=4)
    d.ellipse([cx - 235, 690, cx - 185, 740], outline=black, width=4)
    d.ellipse([cx + 185, 690, cx + 235, 740], outline=black, width=4)

    # sparse grey hatching: the only third colour, thin
    for i in range(8):
        y = 520 + i * 40
        d.line([(cx - 80, y), (cx + 80, y)], fill=grey, width=2)
    return im


# ------------------------------------------------------------ saturated
def make_saturated(w=1000, h=1000):
    """Five flat, highly saturated colours in bold geometric shapes -- no
    gradients, no antialiasing subtleties.  A palette quantiser should find
    exactly five clusters here."""
    cols = [(255, 0, 128),    # magenta background
            (0, 208, 180),    # teal body
            (255, 214, 0),    # yellow accents
            (255, 94, 0),     # orange accents
            (32, 16, 80)]     # deep purple outline
    im = Image.new("RGB", (w, h), cols[0])
    d = ImageDraw.Draw(im)

    # background wedges, two more flat colours
    d.polygon([(0, 0), (w // 2, 0), (0, h // 2)], fill=cols[3])
    d.polygon([(w, h), (w // 2, h), (w, h // 2)], fill=cols[2])

    # geometric character: pentagon head, triangle body, circle hands
    cx, cy = w // 2, 330
    r = 160
    pts = [(cx + r * np.cos(np.deg2rad(90 + i * 72)),
            cy + r * np.sin(np.deg2rad(90 + i * 72))) for i in range(5)]
    d.polygon(pts, fill=cols[1], outline=cols[4], width=10)
    d.polygon([(cx - 210, 900), (cx - 120, 520), (cx + 120, 520),
               (cx + 210, 900)], fill=cols[1], outline=cols[4], width=10)
    d.ellipse([cx - 300, 640, cx - 220, 720], fill=cols[2], outline=cols[4], width=8)
    d.ellipse([cx + 220, 640, cx + 300, 720], fill=cols[2], outline=cols[4], width=8)
    # eye bar + mouth bar, two flat colours
    d.rectangle([cx - 90, cy - 30, cx + 90, cy + 10], fill=cols[4])
    d.rectangle([cx - 70, cy + 60, cx + 70, cy + 90], fill=cols[3])
    return im


# ------------------------------------------------------------- halftone
def make_halftone(w=1100, h=900, seed=20261209):
    """Continuous radial tone, halftone dot screen and additive noise: the
    pathological case for hard thresholds, because every pixel is a slightly
    different colour and there is no flat region to cluster on."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    # radial tone: bright core, deep blue edge
    dx = (xx - w * 0.42) / (w * 0.62)
    dy = (yy - h * 0.45) / (h * 0.70)
    t = np.clip(np.sqrt(dx * dx + dy * dy), 0.0, 1.0)      # 0 centre .. 1 edge
    deep = np.array([18.0, 52.0, 150.0], np.float32)
    pale = np.array([224.0, 238.0, 255.0], np.float32)
    tone = pale[None, None, :] * (1.0 - t[..., None]) + deep[None, None, :] * t[..., None]

    # halftone screen: 7 px cells, dot radius follows the tone brightness
    cell = 7.0
    fx = (xx % cell) - cell / 2.0
    fy = (yy % cell) - cell / 2.0
    dist = np.sqrt(fx * fx + fy * fy)
    lum = tone.mean(2) / 255.0
    radius = cell * 0.48 * np.clip(1.0 - lum, 0.0, 1.0)
    dot = np.clip(1.0 - (dist - radius) / 1.2, 0.0, 1.0)   # soft dot edge
    ink = np.array([10.0, 20.0, 60.0], np.float32)
    tone = tone * (1.0 - dot[..., None]) + ink[None, None, :] * dot[..., None]

    # additive gaussian noise so the image is not banded
    tone += rng.normal(0.0, 5.0, tone.shape).astype(np.float32)
    arr = np.clip(tone, 0, 255).astype(np.uint8)
    return Image.fromarray(arr, "RGB")


# ------------------------------------------------------------------ main
def dominant_colors(im, n=6):
    """Top-n flat colours of an image, as (RGB, share) -- PIL median cut."""
    q = im.convert("RGB").quantize(colors=n, method=Image.MEDIANCUT)
    pal = np.array(q.getpalette()[: n * 3], np.int32).reshape(-1, 3)
    idx = np.asarray(q, np.uint8).ravel()
    cnt = np.bincount(idx, minlength=n)
    order = np.argsort(-cnt)
    tot = float(idx.size)
    return [(tuple(int(v) for v in pal[i]), round(float(cnt[i]) / tot, 4))
            for i in order if cnt[i] > 0]


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build():
    jobs = [
        ("02-lineart.png", make_lineart),
        ("03-saturated.png", make_saturated),
        ("04-halftone.png", make_halftone),
    ]
    # 01 is not synthetic: it is the baseline illustration, copied verbatim.
    src_out = os.path.join(HERE, "01-source.jpg")
    if not os.path.exists(SOURCE):
        print("FATAL missing baseline %s" % SOURCE, file=sys.stderr)
        return 2
    shutil.copyfile(SOURCE, src_out)
    if sha256(SOURCE) != sha256(src_out):
        print("FATAL copy of source.jpg is not byte-identical", file=sys.stderr)
        return 2

    rows = [("01-source.jpg", Image.open(src_out).convert("RGB"))]
    for name, fn in jobs:
        im = fn()
        im.save(os.path.join(HERE, name))
        rows.append((name, Image.open(os.path.join(HERE, name)).convert("RGB")))

    print("corpus dir: %s" % HERE)
    print("%-16s %-11s %-9s %s" % ("file", "size", "mode", "dominant colours (share)"))
    for name, im in rows:
        dom = dominant_colors(im)
        doms = " ".join("#%02x%02x%02x %.1f%%" % (c[0], c[1], c[2], 100.0 * s)
                        for c, s in dom)
        print("%-16s %-11s %-9s %s" % (name, "%dx%d" % im.size, im.mode, doms))
    print("\n01-source.jpg sha256 = %s" % sha256(src_out))
    print("MAKE_CORPUS=PASS 4 images")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()
    if args.list:
        for name in ("01-source.jpg", "02-lineart.png", "03-saturated.png",
                     "04-halftone.png"):
            p = os.path.join(HERE, name)
            print("%-16s %s" % (name, "present" if os.path.exists(p) else "MISSING"))
        return 0
    return build()


if __name__ == "__main__":
    sys.exit(main())
