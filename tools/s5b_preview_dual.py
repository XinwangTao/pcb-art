# -*- coding: utf-8 -*-
"""S5B - 双面板预览渲染（正反两面）。

## 渲染语义

顶层：直接渲染 GKO + GTL + GTS + GTO。
底层：Gerber 文件是「从顶面看」，所以直接渲染 GBL/GBS/GBO 得到的是
      **翻面后看到的镜像**。为了让人看到「翻过来是什么样」，
      渲染完再 X 翻转回来。

## 超采样

沿用 s5 的 `render_supersample`：以 ss 倍分辨率栅格化再盒式降采样。
只影响预览观感，不动 Gerber。

输出：
  pcb-art/out/preview/dual_top.png        顶层（正面）
  pcb-art/out/preview/dual_bottom.png     底层（翻面后看到的背面）
  pcb-art/out/preview/dual_bottom_gerber.png  底层按 Gerber 原样（镜像）
  pcb-art/out/preview/dual_compare.png    与原图并排
  pcb-art/out/preview/dual_metrics.json   IoU
"""
import argparse
import json
import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gerber as gb  # noqa: E402
import s5_preview as s5  # noqa: E402

WORK = os.path.join("pcb-art", "work")
GDIR = os.path.join("pcb-art", "out", "gerber")
ODIR = os.path.join("pcb-art", "out", "preview")

CLASS_NAMES = ["black", "navy", "midblue", "white", "gold", "deepblue",
               "skin"]
BLACK, NAVY, MIDBLUE, WHITE, GOLD, DEEPBLUE, SKIN = 0, 1, 2, 3, 4, 5, 6


def load_layers(px, H0, W0, names):
    out = {}
    for k, fn in names.items():
        p = os.path.join(GDIR, fn)
        if not os.path.exists(p):
            raise FileNotFoundError(p)
        out[k] = gb.rasterize(gb.parse(p), px, shape=(H0, W0))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    args = ap.parse_args()
    cfg = json.load(open(args.config, "r", encoding="utf-8"))
    os.makedirs(ODIR, exist_ok=True)

    px = float(cfg["render_px_per_mm"])
    ss = max(1, min(int(cfg.get("render_supersample", 1) or 1), 4))
    rpx = px * ss

    # 权威尺寸：用 GKO 在 1x 下栅格化
    doc_gko = gb.parse(os.path.join(GDIR, "art.gko"))
    H0, W0 = gb.rasterize(doc_gko, px, shape=None).shape
    size_mm = tuple(json.load(open(os.path.join(WORK, "dual_top_s3_geo.json"),
                                  "r", encoding="utf-8"))["size_mm"])
    print(f"render {W0}x{H0}  ss={ss}  size_mm={size_mm}")

    SIDES = {
        "top": {"gko": "art.gko", "gtl": "art.gtl", "gts": "art.gts", "gto": "art.gto"},
        "bottom": {"gko": "art.gko", "gtl": "art.gbl", "gts": "art.gbs", "gto": "art.gbo"},
    }

    # deepblue 层（设计侧，用于多一档蓝）
    z = np.load(os.path.join(WORK, "dual_top_s2_masks.npz"))
    zb = np.load(os.path.join(WORK, "dual_bottom_s2_masks.npz"))
    lay = json.load(open(os.path.join(WORK, "dual_top_s3_geo.json"), "r", encoding="utf-8"))
    pxw = float(lay["px_per_mm"])
    ox, oy = lay["origin_px"]

    results = {}
    for side, names in SIDES.items():
        L = load_layers(rpx, H0 * ss, W0 * ss, names)

        # deepblue 从设计侧映射过来
        db = (z if side == "top" else zb)["deepblue"]
        yy, xx = np.mgrid[0:H0 * ss, 0:W0 * ss]
        dx = np.clip(np.round(ox + (xx / rpx) * pxw).astype(np.int32),
                     0, db.shape[1] - 1)
        dy = np.clip(np.round(oy + (yy / rpx) * pxw).astype(np.int32),
                     0, db.shape[0] - 1)
        L["deep"] = db[dy, dx]

        # skin 同样从设计侧映射（不进制造层，只用于上色）
        sk = (z if side == "top" else zb)["skin"]
        L["skin"] = sk[dy, dx]

        rgb, facts = s5.compose(L, size_mm, px, (), cfg.get("render_colors"))
        if ss > 1:
            rgb = s5.box_downsample(rgb, ss)[:H0, :W0]

        img_gerber = Image.fromarray(rgb)
        img_gerber.save(os.path.join(ODIR, f"dual_{side}_gerber.png"))

        # 人眼视角：底层要 X 翻转
        img_view = img_gerber.transpose(Image.FLIP_LEFT_RIGHT) if side == "bottom" \
            else img_gerber
        img_view.save(os.path.join(ODIR, f"dual_{side}.png"))

        results[side] = {"img": img_view, "gerber": img_gerber, "facts": facts}
        print(f"[{side}] 渲染完成  "
              + " ".join(f"{k}={int(v.sum()):,}" for k, v in L.items()
                        if k not in ("deep", "skin")))

    # ---- 与原图对比 IoU ----
    metrics = {}
    for side in ("top", "bottom"):
        cls = np.load(os.path.join(WORK, f"dual_{side}_s1_classmap.npy"))
        # IoU 必须在 Gerber 坐标空间比较：classmap 已是镜像后的底视图
        rgb = np.asarray(results[side]["gerber"])
        H, W = rgb.shape[:2]
        xx = np.clip(np.round(ox + (np.arange(W) / px) * pxw).astype(np.int32),
                     0, cls.shape[1] - 1)
        yy = np.clip(np.round(oy + (np.arange(H) / px) * pxw).astype(np.int32),
                     0, cls.shape[0] - 1)
        src = cls[yy][:, xx]

        r = rgb.astype(np.int16)
        gold_c = np.array(cfg["render_colors"]["copper_gold"], np.int16)
        silk_c = np.array(cfg["render_colors"]["silk_white"], np.int16)
        dark_c = np.array(cfg["render_colors"]["soldermask_blue_over_copper"], np.int16)
        light_c = np.array(cfg["render_colors"]["soldermask_blue"], np.int16)

        def close_to(c, tol=30):
            return (np.abs(r - c).max(axis=2) <= tol)

        r_gold = close_to(gold_c)
        r_silk = close_to(silk_c)
        r_dark = close_to(dark_c)
        r_light = close_to(light_c)

        def iou(a, b):
            u = (a | b).sum()
            return float((a & b).sum() / u) if u else 1.0

        metrics[side] = {
            "board": round(iou(src != BLACK, rgb.max(axis=2) > 12), 5),
            "gold": round(iou(src == GOLD, r_gold), 5),
            "white": round(iou(src == WHITE, r_silk), 5),
            "navy": round(iou(src == NAVY, r_dark), 5),
            "midblue": round(iou(src == MIDBLUE, r_light), 5),
        }
        print(f"[{side}] IoU {metrics[side]}")

    json.dump(metrics, open(os.path.join(ODIR, "dual_metrics.json"), "w",
                             encoding="utf-8"), ensure_ascii=False, indent=2,
              sort_keys=True)

    # ---- 并排对比图 ----
    def font(sz):
        for p in ('C:/Windows/Fonts/msyhbd.ttc', 'C:/Windows/Fonts/msyh.ttc'):
            try:
                return ImageFont.truetype(p, sz)
            except Exception:
                continue
        return ImageFont.load_default()

    tiles = []
    for side in ("top", "bottom"):
        src_img = Image.open(os.path.join(WORK, f"dual_{side}_s1_rgb.png")).convert("RGB")
        ren_img = results[side]["img"]
        th = 620
        s1 = src_img.resize((int(src_img.width * th / src_img.height), th), Image.LANCZOS)
        s2 = ren_img.resize((int(ren_img.width * th / ren_img.height), th), Image.LANCZOS)
        tiles.append((side, s1, s2))

    pad, lh = 16, 46
    tw = sum(t[1].width + t[2].width + pad * 2 for t in tiles) + pad * (len(tiles) - 1)
    combo = Image.new("RGB", (tw + pad * 2, 620 + lh + pad * 2), (18, 18, 18))
    d = ImageDraw.Draw(combo)
    x = pad
    for side, s1, s2 in tiles:
        combo.paste(s1, (x, lh + pad))
        combo.paste(s2, (x + s1.width + pad, lh + pad))
        d.text((x + 4, 12), f"{side} 原图", fill=(200, 200, 200), font=font(20))
        d.text((x + s1.width + pad + 4, 12), f"{side} 渲染",
               fill=(140, 255, 180), font=font(20))
        x += s1.width + s2.width + pad * 3
    combo.thumbnail((1900, 1900), Image.LANCZOS)
    combo.save(os.path.join(ODIR, "dual_compare.png"))
    print(f"\n-> {os.path.join(ODIR, 'dual_compare.png')} {combo.size}")

    print(f"S5B=PASS top={metrics['top']} bottom={metrics['bottom']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
