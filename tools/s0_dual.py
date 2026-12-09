# -*- coding: utf-8 -*-
"""S0 - 双面板预处理：裁切 → 去白底 → 分类 → 镜像 → 注册。

## 为什么需要这一阶段

原流水线（s1_classify）是为「深色背景的 EDA 截图」写的：
    s1: bg = v < 46          → BLACK
    s2: nonblack = cls != BLACK → 角色
但这张立绘是**白色背景**，纯白 (255,255,255) 的 v 远大于 46，
会被判成 WHITE（丝印）—— 整个背景变成一大片丝印，板子上什么都没有。

所以必须先做「白底转黑底」：从图像边界开始 flood fill，
把与边界连通的浅色区域涂黑。这样：
  · 背景 → 黑 → 走原流水线的 BLACK 分支
  · 围裙/袜子等**内部**白色 → 不与边界连通 → 保持 WHITE（正确）

## 双面注册

正面(523x599) 与背面(491x599) 宽高不同，必须对齐到同一画布，
否则两面的板框（GKO）无法取并集。

对齐策略：以正面为基准，在水平方向搜偏移，取轮廓 IoU 最大者。
（垂直方向都用顶部对齐：两个视图的呆毛顶端在同一高度。）

## 镜像

Gerber 约定所有层都是「从顶面看」，所以底层图案必须是背视图的 X 镜像，
这样翻面后看到的背面才与立绘一致。

## 输出

  pcb-art/work/dual_top_classmap.npy     uint8 [H,W]
  pcb-art/work/dual_bottom_classmap.npy  uint8 [H,W]  （已镜像+注册）
  pcb-art/work/dual_top_rgb.png          去底后的 RGB（供分类/预览比对）
  pcb-art/work/dual_bottom_rgb.png
  pcb-art/work/dual_meta.json            注册参数与统计
"""
import argparse
import json
import os
import sys

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import geo  # noqa: E402
import s1_classify as s1  # noqa: E402

WORK = os.path.join("pcb-art", "work")


def kill_white_background(rgb, thresh=235):
    """把与图像边界连通的浅色区域涂黑（去白底）。

    只涂「连通到边界」的浅色像素：角色内部的白色（围裙、袜子、眼睛高光）
    被轮廓围住，不与边界连通，因此保留。
    """
    a = np.asarray(rgb)
    whiteish = (a[..., 0] >= thresh) & (a[..., 1] >= thresh) & (a[..., 2] >= thresh)
    if not whiteish.any():
        return rgb, 0, 0

    lab, n = geo.label(whiteish, 8)
    if n == 0:
        return rgb, 0, 0

    # 边界上出现过的标签 = 背景
    border = np.concatenate([
        lab[0, :], lab[-1, :], lab[:, 0], lab[:, -1],
    ])
    bg_ids = np.unique(border[border > 0])
    if bg_ids.size == 0:
        return rgb, 0, int(whiteish.sum())

    bg = np.isin(lab, bg_ids)
    out = a.copy()
    out[bg] = 0
    return Image.fromarray(out), int(bg.sum()), int(whiteish.sum() - bg.sum())


def silhouette_of(rgb):
    """轮廓 = 非纯黑（去底后背景为 0）。"""
    a = np.asarray(rgb)
    return a.max(axis=2) > 12


def place(canvas_w, canvas_h, arr, dx, dy=0, fill=0):
    """把 arr 放到 canvas 的 (dx,dy) 位置，越界裁掉（不回绕）。

    支持 2D 和 3D（H,W,C）两种输入。
    """
    if arr.ndim == 3:
        out = np.full((canvas_h, canvas_w, arr.shape[2]), fill, dtype=arr.dtype)
    else:
        out = np.full((canvas_h, canvas_w), fill, dtype=arr.dtype)
    H, W = arr.shape[:2]
    x0, y0 = max(0, dx), max(0, dy)
    sx0, sy0 = max(0, -dx), max(0, -dy)
    w = min(W - sx0, canvas_w - x0)
    h = min(H - sy0, canvas_h - y0)
    if w > 0 and h > 0:
        out[y0:y0 + h, x0:x0 + w] = arr[sy0:sy0 + h, sx0:sx0 + w]
    return out


def _iou_at(top_sil, bot_sil, dx, W, H):
    """把背面按 dx 平移到公共画布，算与正面的轮廓 IoU。"""
    A = place(W, H, top_sil, 0, 0, fill=False)
    B = place(W, H, bot_sil, dx, 0, fill=False)
    inter = np.count_nonzero(A & B)
    union = np.count_nonzero(A | B)
    return inter / union if union else 0.0


def register(top_sil, bot_sil, search=200, step=8):
    """搜索水平偏移，使背面轮廓与正面轮廓的 IoU 最大。

    起点用「水平中心对齐」（不是 0）：正面 1980 宽、背面 1859 宽，
    中心对齐时 dx=(1980-1859)/2≈60，从这附近开始搜更快更准。
    垂直方向顶部对齐（两个视图呆毛顶端在同一高度）。

    为了快：在 1/4 分辨率上搜索，再回到全分辨率。
    """
    H = max(top_sil.shape[0], bot_sil.shape[0])
    Wt, Wb = top_sil.shape[1], bot_sil.shape[1]
    W = max(Wt, Wb)
    center_dx = (W - Wb) // 2

    f = 4
    # 真正的抽取降采样（[::f,::f]），不是裁剪左上角
    T = np.zeros((H // f + 1, W // f + 1), bool)
    B = np.zeros((H // f + 1, W // f + 1), bool)
    td = top_sil[::f, ::f]
    bd = bot_sil[::f, ::f]
    T[:td.shape[0], :td.shape[1]] = td
    B[:bd.shape[0], :bd.shape[1]] = bd
    Hs, Ws = T.shape

    s = search // f
    st = max(1, step // f)
    c = center_dx // f
    best = (-1.0, c)
    for dx in range(c - s, c + s + 1, st):
        iou = _iou_at(T, B, dx, Ws, Hs)
        if iou > best[0]:
            best = (iou, dx)
    b = best
    for dx in range(b[1] - st, b[1] + st + 1):
        iou = _iou_at(T, B, dx, Ws, Hs)
        if iou > best[0]:
            best = (iou, dx)
    return best[0], best[1] * f


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    args = ap.parse_args()
    cfg = json.load(open(args.config, "r", encoding="utf-8"))

    os.makedirs(WORK, exist_ok=True)
    s_mm = float(cfg["mm_per_px"])
    work = float(cfg["work_px_per_mm"])
    scale = s_mm * work

    im = Image.open(cfg["source"]).convert("RGB")
    print(f"源图 {im.size}   scale={scale:.4f}")

    sides = {}
    for side in ("top", "bottom"):
        sc = cfg["sides"][side]
        c = sc["crop"]
        crop = im.crop((int(c["x0"]), int(c["y0"]), int(c["x1"]), int(c["y1"])))
        tw = int(round(crop.width * scale))
        th = int(round(crop.height * scale))
        up = crop.resize((tw, th), Image.BILINEAR)

        # 白底 → 黑底
        cleaned, n_bg, n_white = kill_white_background(up)
        print(f"\n[{side}] crop={crop.size} -> work {tw}x{th}  "
              f"去白底 {n_bg:,} px (内部保留白 {n_white:,})")

        rgb = np.asarray(cleaned).astype(np.float32)
        cls = s1.classify(rgb)
        # Thresholds are in WORK-RESOLUTION pixels, so they must scale with the
        # upsample factor. Hard-coding 3.2 px silently changed the rule's meaning
        # when the board got bigger (a 4 px highlight became 5.5 px and stopped
        # being demoted, turning hair highlights into white silk: 15.9% -> 22.9%
        # white). 0.845 / 1.585 source-pixel units reproduce 3.2 / 6.0 at the
        # original scale of 3.7856.
        cls, n_hi = s1.demote_thin_highlights(
            cls, rgb, thin_half_px=0.845 * scale, near_px=1.585 * scale)
        print(f"  分类完成，细高光改判亮蓝 {n_hi:,} px")

        # The face came out as beige/white confetti: flat skin classifies as
        # WHITE or SKIN depending on lighting. Flatten the BASE of the face to
        # one tone while keeping blush (-> exposed ENIG gold) and line art
        # (-> copper under mask), so the face keeps its mouth, nose and cheeks
        # instead of turning into a blank oval.
        #
        # near_px: the distance guard stops the collar below the chin (which has
        # no skin colour at all) from being repainted. Measured: 12 px left
        # white patches on the cheeks, 40 px is clean, beyond ~120 px nothing
        # changes further.
        cls, face_rep = s1.unify_face_skin(cls, rgb, near_px=40.0 * scale / 5.2)
        if face_rep["changed_px"]:
            print(f"  脸部：底色统一 {face_rep['base_px']:,} px，"
                  f"保留腮红/嘴 {face_rep['blush_px']:,} px（沉金）、"
                  f"线稿 {face_rep['line_px']:,} px（深色）")

        sil = silhouette_of(cleaned)
        ys, xs = np.where(sil)
        print(f"  轮廓 bbox=({xs.min()},{ys.min()},{xs.max()},{ys.max()})  "
              f"面积 {sil.sum():,}")

        if sc.get("mirror"):
            cls = cls[:, ::-1].copy()
            cleaned = cleaned.transpose(Image.FLIP_LEFT_RIGHT)
            sil = sil[:, ::-1].copy()
            print("  已 X 镜像")

        sides[side] = {"cls": cls, "rgb": cleaned, "sil": sil}

    # 注册：背面相对正面的水平偏移
    iou, dx = register(sides["top"]["sil"], sides["bottom"]["sil"])
    print(f"\n注册: 背面偏移 dx={dx} 轮廓 IoU={iou:.4f}")

    Hc = max(s["sil"].shape[0] for s in sides.values())
    Wc = max(s["sil"].shape[1] for s in sides.values())
    # 背面可能超出画布，加宽
    Wc = max(Wc, abs(dx) + sides["bottom"]["sil"].shape[1])
    print(f"画布 {Wc}x{Hc}")

    meta = {
        "source": cfg["source"],
        "mm_per_px": s_mm,
        "work_px_per_mm": work,
        "upsample_scale": round(scale, 6),
        "canvas": [int(Wc), int(Hc)],
        "registration": {"bottom_dx": int(dx), "silhouette_iou": round(float(iou), 5)},
        "sides": {},
    }

    for side, s in sides.items():
        off = dx if side == "bottom" else 0
        cls_c = place(Wc, Hc, s["cls"], off, 0, fill=s1.BLACK)
        rgb_c = place(Wc, Hc, np.asarray(s["rgb"]), off, 0, fill=0)
        sil_c = place(Wc, Hc, s["sil"], off, 0, fill=False)

        np.save(os.path.join(WORK, f"dual_{side}_s1_classmap.npy"), cls_c)
        Image.fromarray(rgb_c.astype(np.uint8)).save(
            os.path.join(WORK, f"dual_{side}_s1_rgb.png"))

        counts = {s1.CLASS_NAMES[k]: int((cls_c == k).sum())
                  for k in range(len(s1.CLASS_NAMES))}
        meta["sides"][side] = {
            "counts": counts,
            "frac": {k: round(v / float(cls_c.size), 5) for k, v in counts.items()},
            "silhouette_px": int(sil_c.sum()),
            "offset_x": int(off),
        }
        print(f"\n[{side}] 落盘 {cls_c.shape}")
        for k, v in counts.items():
            print(f"    {k:9s} {v:9,d}  {v/cls_c.size*100:6.2f}%")

    # 双面并集（供 s2b 用）
    sil_top = place(Wc, Hc, sides["top"]["sil"], 0, 0, fill=False)
    sil_bot = place(Wc, Hc, sides["bottom"]["sil"], dx, 0, fill=False)
    union = sil_top | sil_bot
    meta["union"] = {
        "silhouette_px": int(union.sum()),
        "top_only_px": int((sil_top & ~sil_bot).sum()),
        "bottom_only_px": int((sil_bot & ~sil_top).sum()),
        "iou": round(float((sil_top & sil_bot).sum() / max(1, union.sum())), 5),
    }
    print(f"\n并集轮廓 {union.sum():,} px  "
          f"(只顶 {meta['union']['top_only_px']:,} / "
          f"只底 {meta['union']['bottom_only_px']:,})")

    json.dump(meta, open(os.path.join(WORK, "dual_meta.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2, sort_keys=True)
    print(f"\nS0=PASS canvas={Wc}x{Hc} reg_dx={dx} iou={iou:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
