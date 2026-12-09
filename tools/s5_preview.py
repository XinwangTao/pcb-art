# -*- coding: utf-8 -*-
"""S5 - composite preview.

Two halves:
  * `compose()` is pure: layer rasters in -> RGB image out. It models how the
    physical stack actually reads under light, not how the Gerber data looks.
  * `main()` reads the emitted Gerbers back off disk (never the in-memory
    geometry) and renders them, so the preview is evidence about the *files*
    that would be uploaded to the fab, not about our own data structures.

Physical model used for the composite:
    outside GKO            -> bare table (background)
    GKO inside             -> blue soldermask over bare FR-4  (lighter blue)
    GKO inside & GTL       -> blue soldermask over copper      (deeper blue)
    GTS (mask opening)     -> exposed copper: ENIG gold
    GTS & ~GTL             -> exposed laminate (beige) - a defect, flagged
    GTO                    -> white silkscreen printed on top

Usage:
  python s5_preview.py --config pcb-art/config.json
"""
import argparse
import json
import os
import sys

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gerber as gb  # noqa: E402

CLASS_NAMES = ["black", "navy", "midblue", "white", "gold"]
BLACK, NAVY, MIDBLUE, WHITE, GOLD = 0, 1, 2, 3, 4


def compose(layers, size_mm, px_per_mm, holes=(), colors=None):
    """layers: dict with bool arrays 'gko','gtl','gts','gto','gbl','gbs','gbo'.

    Returns (rgb uint8 [H,W,3], facts dict). Every array must already share the
    same raster shape; only gko is required.
    """
    c = colors or {}
    bg = np.array(c.get("background", [24, 24, 24]), np.uint8)
    blue = np.array(c.get("soldermask_blue", [27, 77, 140]), np.uint8)
    blue_cu = np.array(c.get("soldermask_blue_over_copper", [16, 52, 104]), np.uint8)
    gold = np.array(c.get("copper_gold", [201, 169, 97]), np.uint8)
    silk = np.array(c.get("silk_white", [250, 253, 250]), np.uint8)
    # third blue tone: the deepest copper-under-mask shade. Restores the
    # source artwork's tonal layering (k-means found 4 blue levels there;
    # the Gerber only models "copper / no copper", so the extra tone is a
    # preview-only device -- see patch notes).
    deep = np.array(c.get("soldermask_blue_deep", [2, 24, 62]), np.uint8)
    skinc = np.array(c.get("soldermask_skin", [245, 206, 192]), np.uint8)
    bare = np.array([196, 186, 150], np.uint8)   # exposed laminate, should never show

    gko = layers["gko"]
    shape = gko.shape
    rgb = np.empty(shape + (3,), np.uint8)
    rgb[:] = bg

    rgb[gko] = blue
    gtl = layers.get("gtl")
    if gtl is not None:
        rgb[gko & gtl] = blue_cu
    deepm = layers.get("deep")
    if deepm is not None:
        rgb[gko & gtl & deepm] = deep
    skinm = layers.get("skin")
    if skinm is not None:
        # Bare soldermask over laminate reads warm, not white: tinting skin
        # white would erase the face (the original artwork's skin is warm
        # beige). Painted before gold and silk so their line work still sits
        # on top, exactly as in the drawing.
        rgb[gko & skinm] = skinc
    gts = layers.get("gts")
    if gts is not None:
        openmask = gko & gts
        rgb[openmask] = bare
        if gtl is not None:
            rgb[openmask & gtl] = gold
    gto = layers.get("gto")
    if gto is not None:
        rgb[gto] = silk
    gbl = layers.get("gbl")
    if gbl is not None:
        # bottom copper is only visible through a bottom mask opening; it does
        # not change the front view. Recorded so the caller can assert it.
        pass

    facts = {
        "shape": [int(shape[0]), int(shape[1])],
        "px_per_mm": float(px_per_mm),
        "mm_size": [round(size_mm[0], 4), round(size_mm[1], 4)],
        "px": {
            k: int(v.sum()) for k, v in layers.items() if v is not None
        },
        "bare_exposed_px": int((gko & gts & ~gtl).sum()) if (gts is not None and gtl is not None) else 0,
        "holes": [{"xy_mm": [round(float(x), 4), round(float(y), 4)],
                   "dia_mm": round(float(d), 4)} for x, y, d in holes],
    }
    return rgb, facts


def box_downsample(rgb: np.ndarray, factor: int) -> np.ndarray:
    """盒式下采样：每 factor×factor 个像素取平均，做超采样抗锯齿。

    输入 shape (H*f, W*f, 3)，输出 (H, W, 3)。H/W 不整除时裁掉边缘多余行。
    """
    f = int(factor)
    if f <= 1:
        return rgb
    H, W = rgb.shape[0] // f * f, rgb.shape[1] // f * f
    crop = rgb[:H, :W].astype(np.float32)
    out = crop.reshape(H // f, f, W // f, f, 3).mean(axis=(1, 3))
    return np.clip(np.round(out), 0, 255).astype(np.uint8)


def _iou(a, b):
    inter = int((a & b).sum())
    uni = int((a | b).sum())
    return (inter / uni) if uni else 1.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    args = ap.parse_args()
    cfg = json.load(open(args.config, "r", encoding="utf-8"))

    work = os.path.join("pcb-art", "work")
    gdir = os.path.join("pcb-art", "out", "gerber")
    odir = os.path.join("pcb-art", "out", "preview")
    os.makedirs(odir, exist_ok=True)

    lay = json.load(open(os.path.join(work, "s3_geo.json"), "r", encoding="utf-8"))
    size_mm = tuple(lay["size_mm"])
    px = float(cfg["render_px_per_mm"])

    files = {
        "gko": "art.gko", "gtl": "art.gtl", "gts": "art.gts", "gto": "art.gto",
        "gbl": "art.gbl", "gbs": "art.gbs", "gbo": "art.gbo",
    }
    # Supersampling: rasterise at ss× resolution, then box-filter down.
    # The Gerbers are still read back off disk (evidence chain unchanged);
    # only the sampling density goes up, which gives the preview the same
    # soft edge transitions the source artwork has. See patch notes.
    ss = int(cfg.get("render_supersample", 1) or 1)
    ss = max(1, min(ss, 4))
    rpx = px * ss
    # Fix the authoritative render size first (rasterize gko at 1x). Then demand
    # exactly ss*H0 x ss*W0 from the supersampled pass -- letting rasterize()
    # derive its own shape at 2x gives 5759 instead of 5760 (float rounding),
    # and the 1px drift breaks every later array concat.
    _doc0 = gb.parse(os.path.join(gdir, files["gko"]))
    H0, W0 = gb.rasterize(_doc0, px, shape=None).shape
    layers = {}
    for k, fn in files.items():
        p = os.path.join(gdir, fn)
        if not os.path.exists(p):
            print(f"S5=FATAL missing {p}", file=sys.stderr)
            return 2
        doc = gb.parse(p)
        layers[k] = gb.rasterize(doc, rpx, shape=(H0 * ss, W0 * ss))

    # ---- deepest blue tone (preview-only, mapped design-side -> render grid)
    npz_p = os.path.join(work, "s2_masks.npz")
    if os.path.exists(npz_p):
        try:
            z = np.load(npz_p)
            if "deepblue" in z.files and lay.get("origin_px"):
                db = z["deepblue"]
                H, W = layers["gko"].shape
                pxw = float(lay["px_per_mm"])
                ox, oy = lay["origin_px"]
                yy2, xx2 = np.mgrid[0:H, 0:W]
                dx2 = np.clip(np.round(ox + (xx2 / rpx) * pxw).astype(np.int32),
                              0, db.shape[1] - 1)
                dy2 = np.clip(np.round(oy + (yy2 / rpx) * pxw).astype(np.int32),
                              0, db.shape[0] - 1)
                layers["deep"] = db[dy2, dx2]
        except Exception as exc:
            print(f"S5=WARN deepblue layer skipped: {str(exc)[:80]}", file=sys.stderr)

    drl = os.path.join(gdir, "art-npth.drl")
    holes = []
    if os.path.exists(drl):
        holes = [(h["xy"][0], h["xy"][1], h["dia_mm"]) for h in gb.parse_excellon(drl)]
        if holes:
            hlayer = np.zeros_like(layers["gko"])
            yy, xx = np.mgrid[0:hlayer.shape[0], 0:hlayer.shape[1]]
            for (x, y, d) in holes:
                cx = x * rpx
                cy = (size_mm[1] - y) * rpx
                r = d * 0.5 * rpx
                hlayer |= ((xx - cx) ** 2 + (yy - cy) ** 2) <= r * r
            layers["holes"] = hlayer

    rgb, facts = compose(layers, size_mm, px, holes, cfg.get("render_colors"))

    # holes are physical voids: punch them out of the render as well
    if "holes" in layers:
        rgb[layers["holes"]] = np.array(cfg.get("render_colors", {}).get("background", [24, 24, 24]), np.uint8)

    if ss > 1:
        rgb = box_downsample(rgb, ss)[:H0, :W0]
        # Every layer must come back down to the render resolution, otherwise
        # shapes disagree downstream (IoU slicing, side-by-side concat).
        for _k in list(layers.keys()):
            _m = layers[_k]
            if _m is None:
                continue
            _m = _m[:H0 * ss, :W0 * ss]
            layers[_k] = (_m.reshape(H0, ss, W0, ss).mean(axis=(1, 3)) > 0.5)
    Image.fromarray(rgb).save(os.path.join(odir, "render_front.png"))

    # ---- 6-panel layer stack -------------------------------------------
    tiles = []
    for k in ["gko", "gtl", "gts", "gto", "gbl", "gbs"]:
        m = layers[k]
        t = np.zeros(m.shape + (3,), np.uint8)
        t[m] = [235, 180, 60] if k in ("gtl", "gts") else [200, 200, 210]
        t[~m] = [18, 18, 18]
        tiles.append(t)
    grid = np.concatenate([np.concatenate(tiles[0:3], axis=1),
                           np.concatenate(tiles[3:6], axis=1)], axis=0)
    Image.fromarray(grid).save(os.path.join(odir, "render_layers.png"))

    # ---- agreement with the source artwork ------------------------------
    # The classmap lives on the *design* grid; the render lives on the *render*
    # grid, and the board is the art dilated by a margin. Comparing them by
    # stretching the classmap across the render (the obvious approach) bakes in
    # a scale error and an offset, and reports a misleadingly low IoU. Instead
    # map through millimetres: the Gerbers record which design pixel is the
    # board origin (`origin_px`) and the design resolution.
    metrics = {"facts": facts}
    cls_path = os.path.join(work, "s1_classmap.npy")
    if os.path.exists(cls_path):
        cls = np.load(cls_path)
        H, W = layers["gko"].shape
        pxw = float(lay["px_per_mm"])
        ox, oy = lay["origin_px"]

        yy, xx = np.mgrid[0:H, 0:W]
        # render pixel -> mm (y up) -> design pixel
        x_mm = xx / px
        y_mm = H_MM_R = lay["size_mm"][1] - yy / px
        dx = np.clip(np.round(ox + x_mm * pxw).astype(np.int32), 0, cls.shape[1] - 1)
        dy = np.clip(np.round(oy + (lay["size_mm"][1] - y_mm) * pxw).astype(np.int32),
                     0, cls.shape[0] - 1)
        src = cls[dy, dx]

        src_board = src != BLACK
        src_gold = src == GOLD
        src_white = src == WHITE
        src_navy = src == NAVY
        src_mid = src == MIDBLUE

        r_board = layers["gko"]
        r_gold = layers["gko"] & layers["gts"] & layers["gtl"]
        r_white = layers["gto"]
        r_navy = layers["gko"] & layers["gtl"] & ~r_gold & ~r_white
        r_mid = (layers["gko"] & ~layers["gtl"] & ~r_white
                 & ~(layers["gts"])) 

        metrics["iou"] = {
            "board": round(_iou(src_board, r_board), 5),
            "gold": round(_iou(src_gold, r_gold), 5),
            "white": round(_iou(src_white, r_white), 5),
            "navy": round(_iou(src_navy, r_navy), 5),
            "midblue": round(_iou(src_mid, r_mid), 5),
        }
        metrics["iou_scope"] = "gold/white/navy/midblue are measured inside the board only"
        metrics["source_coverage"] = {
            "gold_px": int(src_gold.sum()), "white_px": int(src_white.sum()),
        }

        # side-by-side at a viewable size
        src_rgb = np.asarray(
            Image.open(os.path.join("pcb-art", "work", "s1_rgb.png")).convert("RGB").resize((W, H), Image.LANCZOS)
        )
        sep = np.full((H, 8, 3), 255, np.uint8)
        side = np.concatenate([src_rgb, sep, rgb], axis=1)
        Image.fromarray(side).save(os.path.join(odir, "compare.png"))

    json.dump(metrics, open(os.path.join(odir, "metrics.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2, sort_keys=True)

    print(f"S5=PASS iou={metrics.get('iou')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
