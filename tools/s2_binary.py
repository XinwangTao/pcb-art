# -*- coding: utf-8 -*-
"""S2 - turn the colour classmap into clean boolean masks.

Responsibilities (all measured, nothing assumed):
  1. Drop everything that is not the character. The screenshot has a Douyin
     watermark burned in below the art; its glyphs are separate 8-connected
     components from the body, so a largest-component filter removes them
     without touching the character (the lanyard ring is connected to the
     ahoge, so it survives).
  2. Enforce the fab's minimum feature width on every layer that will be
     copper, by morphological opening with r = min_feature/2.
  3. Build the board outline: silhouette dilated by `board_margin_mm`, holes
     filled (a board with internal cut-outs needs fragile bridges; JLC also
     charges for them).
  4. Locate the lanyard hole: the enclosed background blob inside the ring at
     the top of the ahoge, then pick a drill that leaves a wall >= min_wall.

Outputs:
  pcb-art/work/s2_masks.npz     art/board/navy/midblue/white/gold/lanyard
  pcb-art/work/s2_report.json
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


def body_mask(cls, scale):
    """Keep only the character, dropping the burned-in Douyin watermark.

    Connectivity MUST be decided at the SOURCE resolution, not at the design
    grid. The verdict "the watermark glyph and the character's shoe are separate
    objects" is true in the screenshot, where a hairline of background separates
    them, and false after upsampling to 40 px/mm -- bilinear interpolation fills
    that hairline in, the two merge into one component, and the glyph then rides
    along into the copper and the board outline. So: label small, filter there,
    project the keep-mask back up.
    """
    H, W = cls.shape
    h_src = int(round(H / scale))
    w_src = int(round(W / scale))
    # nearest-neighbour decimation back to the captured resolution
    idx_y = np.clip((np.arange(h_src) * scale + scale * 0.5).astype(np.int32), 0, H - 1)
    idx_x = np.clip((np.arange(w_src) * scale + scale * 0.5).astype(np.int32), 0, W - 1)
    small = cls[idx_y][:, idx_x]

    nonblack = small != BLACK
    lab, n = geo.label(nonblack, connectivity=8)
    sizes = np.bincount(lab.ravel())
    sizes[0] = 0
    body_id = int(sizes.argmax())
    body = lab == body_id
    ys, xs = np.where(body)
    y_lo, y_hi = int(ys.min()), int(ys.max())
    x_lo, x_hi = int(xs.min()), int(xs.max())

    keep_ids = [body_id]
    dropped = []
    wm_top = y_hi - int(0.035 * (y_hi - y_lo))
    for cid in range(1, n + 1):
        if cid == body_id:
            continue
        m = lab == cid
        a = int(m.sum())
        if a < 12:                       # source-resolution: glyph specks are small
            continue
        cy = np.where(m)[0]
        if cy.min() < wm_top and a >= 60:
            keep_ids.append(cid)
        else:
            dropped.append({"area_px": a, "y_min": int(cy.min()), "y_max": int(cy.max())})

    keep_small = np.isin(lab, keep_ids)
    # project back up
    keep = keep_small[idx_y][:, idx_x] if False else None
    up_y = np.clip((np.arange(H) / scale).astype(np.int32), 0, h_src - 1)
    up_x = np.clip((np.arange(W) / scale).astype(np.int32), 0, w_src - 1)
    keep = keep_small[up_y][:, up_x]

    out = (cls != BLACK) & keep
    rep = {
        "components_total": int(n),
        "body_area_px": int(body.sum()),
        "kept_extra_components": len(keep_ids) - 1,
        "dropped_components": len(dropped),
        "dropped_area_px": int(sum(d["area_px"] for d in dropped)),
        "art_bbox_px": [x_lo, y_lo, x_hi, y_hi],
        "labelled_at": "source_resolution",
        "source_shape": [int(h_src), int(w_src)],
    }
    return out, rep


def enforce_min_width(mask, min_mm, px_per_mm, min_px_area=0):
    """Guarantee every copper feature is >= min_mm wide -- without eroding.

    The obvious implementation (morphological opening at r = min_mm/2) is
    destructive here: the gold line work is ~4 px wide, so eroding by 2 px
    deletes or fragments it before the re-dilation can put it back. Measured on
    this artwork, opening at 0.20 mm turned 40 clean strokes into ~1800 shards.

    Instead we only ever *add* copper. A p1 half-width is meaningless for a
    two-valued mask (the thinnest 1% of foreground is always boundary pixel
    quantisation, ~1.0 px, whatever the real stroke width), so local skeleton
    width is used: only the sub-minimum parts move, wide copper keeps its shape.
    """
    before = int(mask.sum())
    target_half = min_mm * 0.5 * px_per_mm
    if before == 0:
        return mask, {"halfwidth_p1_px": 0.0, "grow_px": 0.0,
                      "area_before": 0, "area_after": 0, "area_delta": 0,
                      "buckets": 0}
    # A p1 half-width is meaningless for a two-valued mask: the thinnest 1% of
    # foreground is always boundary pixel quantisation (~1.0 px) regardless of
    # the real stroke width, so `grow` never reflected the actual shortfall.
    # Widen by local skeleton width instead -- only the sub-minimum parts move.
    out, st = geo.widen_to_min_width(mask, target_half)
    # Sparse layers (bottom gold is 3 components / 715 px) are almost entirely
    # sub-minimum, and the skeleton-based widening is conservative there: the
    # shortfall measured on the raster keeps coming back ~1 px thin after
    # re-tracing. Verify the result and, if it is still under spec, widen the
    # remainder unconditionally -- for a tiny layer the shape cost is far
    # smaller than shipping an opening that cannot etch.
    if out.any():
        _w = 2.0 * float(np.percentile(geo.edt(out)[out], 50)) / px_per_mm
        _guard = 0
        while _w < min_mm and _guard < 4:
            out = geo.dilate(out, 1.0)
            _w = 2.0 * float(np.percentile(geo.edt(out)[out], 50)) / px_per_mm
            _guard += 1
        if _guard:
            st = dict(st, fallback_passes=_guard, width_mm=round(_w, 4))
    after = int(out.sum())
    return out, {
        "halfwidth_p1_px": None,
        "target_halfwidth_px": round(target_half, 3),
        "grow_px": round(float(st["max_need_px"]), 3),
        "area_before": before,
        "area_after": after,
        "area_delta": after - before,
        "buckets": int(st["buckets"]),
        "fallback_passes": int(st.get("fallback_passes", 0)),
        "width_mm": st.get("width_mm"),
    }


def find_lanyard(art, cfg, px_per_mm):
    """Locate the hanging ring at the top of the ahoge.

    The drawing shows the ring as a thin gold loop with a see-through middle.
    Reproducing that faithfully means the board must have a real hole there,
    not a filled disc. But the drawn wall is only ~0.45 mm of FR-4, which would
    snap off. So we keep the drawn outer radius and cut the interior back until
    the remaining ring wall is `min_wall_mm` -- the hole stays a genuine
    hole (7 mm class instead of 7.8 mm) and the loop survives handling.

    Returns dict with centre (px), inner/outer radius (mm) and cut radius (mm).
    """
    holes = geo.fill_holes(art) & ~art          # enclosed background only
    lab, n = geo.label(holes, connectivity=8)
    best = None
    for cid in range(1, n + 1):
        m = lab == cid
        a = int(m.sum())
        if a < 50:
            continue
        ys, xs = np.where(m)
        w = xs.max() - xs.min() + 1
        h = ys.max() - ys.min() + 1
        if h == 0 or w == 0:
            continue
        fill = a / float(w * h)                 # ~0.785 for a disc
        dia_mm = 2.0 * np.sqrt(a / np.pi) / px_per_mm
        if not (1.2 <= dia_mm <= 12.0):
            continue
        if abs(w - h) > 0.30 * max(w, h) or fill < 0.70:
            continue
        cand = {
            "cy": float(ys.mean()), "cx": float(xs.mean()),
            "w_px": int(w), "h_px": int(h), "fill": round(float(fill), 3),
            "inner_dia_mm": round(float(dia_mm), 3),
        }
        if best is None or cand["cy"] < best["cy"]:
            best = cand
    if best is None:
        return None

    # outer radius: march rays outwards and take the median last-art distance
    cx, cy = best["cx"], best["cy"]
    H, W = art.shape
    reach = int(2.2 * np.sqrt(max(1, (best["w_px"] ** 2 + best["h_px"] ** 2)) / 4.0)) + 8
    outer = []
    for k in range(96):
        ang = 2.0 * np.pi * k / 96.0
        dx, dy = np.cos(ang), np.sin(ang)
        last = None
        for r in range(0, reach):
            x = int(round(cx + dx * r))
            y = int(round(cy + dy * r))
            if not (0 <= x < W and 0 <= y < H):
                break
            if art[y, x]:
                last = r
        if last is not None:
            outer.append(last)
    if not outer:
        return None
    # The ring is not a perfect circle: its outer radius varies by ~0.4 mm
    # around the loop. The wall is set by the *thinnest* direction, so take a
    # low percentile of the rays rather than the median -- using the median
    # produced a 0.83 mm wall where the design claimed 1.2 mm.
    ro_px = float(np.percentile(outer, 2))
    ro_mm = ro_px / px_per_mm
    ri_mm = best["inner_dia_mm"] / 2.0
    if ro_mm <= ri_mm:
        ro_mm = ri_mm + 0.45

    min_wall = float(cfg["lanyard"]["min_wall_mm"])
    # The board outline is the art dilated by `board_margin_mm`, so the ring's
    # physical outer radius is ro + margin. Cut back from THAT until the
    # surviving wall equals min_wall. Never cut wider than the drawn hole.
    margin_mm = float(cfg["board_margin_mm"])
    ro_dil = ro_mm + margin_mm
    # `ro_mm` is a low percentile of the loop's outer radius, and the gate then
    # takes the MINIMUM wall over 720 rays -- so budget one extra raster step to
    # make sure the thinnest direction still clears the spec.
    rc_mm = min(ri_mm, ro_dil - min_wall - 3.0 / px_per_mm)
    rc_mm = float(np.floor(rc_mm * 20.0) / 20.0)      # 0.05 mm tooling grid
    if rc_mm * 2.0 < 1.0:
        return None
    best.update({
        "outer_dia_mm": round(ro_dil * 2.0, 3),
        "cut_dia_mm": round(rc_mm * 2.0, 3),
        "wall_mm": round(ro_dil - rc_mm, 3),
        "wall_as_drawn_mm": round(ro_mm - ri_mm, 3),
        "hole_vs_drawn_mm": round(rc_mm - ri_mm, 3),
    })
    return best


def merge_narrow_gaps(mask, min_gap_mm, px_per_mm, slack_mm, cap_steps=10):
    """Merge copper features that sit closer than the fab minimum.

    Two strokes 0.1 mm apart will etch unpredictably (open or shorted), so the
    only safe resolutions are "merge them" or "redraw the art". Merging is a
    closing operation, but a fixed radius is a bad trade: too small and the
    violations survive, too large and every thin blue line in the drawing fills
    in, which reads as blobby gold.

    So start at the smallest radius that could possibly work and escalate by
    half a pixel until a *verification* closing at exactly the spec radius no
    longer merges anything. That lands on the minimum damage that still passes
    the gate, instead of a number picked by eye.
    """
    r_verify = (min_gap_mm * 0.5 + slack_mm) * px_per_mm
    lab, n0 = geo.label(mask, 8)
    if n0 <= 1:
        return mask, {"r_mm": 0.0, "steps": 0, "merges": 0}

    best = mask
    used_mm = 0.0
    steps = 0
    for k in range(cap_steps + 1):
        r_px = (min_gap_mm * 0.5 + 1.0 / px_per_mm + k * 0.5 / px_per_mm) * px_per_mm
        cand = geo.close(mask, r_px)
        _, n1 = geo.label(cand, 8)
        _, n_check = geo.label(geo.close(cand, r_verify), 8)
        if n_check >= n1:
            best = cand
            used_mm = r_px / px_per_mm
            steps = k
            break
        best = cand
        used_mm = r_px / px_per_mm
        steps = k
    return best, {"r_mm": round(used_mm, 4), "steps": steps,
                  "merges": int(n0 - geo.label(best, 8)[1])}


def drop_unprintable(mask, min_mm, px_per_mm):
    """Remove strokes that are thinner than the fab can etch.

    The alternative -- growing them to the minimum -- doubles the weight of the
    drawing's fine shading lines and turns delicate hatching into blobs, which
    costs far more likeness than the lost detail is worth. A stroke that cannot
    be etched at its drawn width is simply not reproducible on this process, so
    it is dropped and reported instead of being silently fattened.
    """
    lab, n = geo.label(mask, 8)
    if n == 0:
        return mask, {"components": 0, "dropped": 0}
    dt = geo.edt(mask)
    maxdt = np.zeros(n + 1, np.float64)
    flat_lab = lab.ravel()
    flat_dt = dt.ravel()
    sel = flat_lab > 0
    np.maximum.at(maxdt, flat_lab[sel], flat_dt[sel])
    widest_mm = 2.0 * maxdt / px_per_mm
    keep = widest_mm >= min_mm
    keep[0] = False
    dropped = int(n - max(0, int(keep.sum())))
    return keep[lab], {"components": int(n), "dropped": dropped,
                       "min_mm": float(min_mm)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    # 双面板：--side top|bottom 时所有 I/O 加前缀 dual_{side}_。
    # 不传则保持单面行为（已交付的板子可逐字节复现）。
    ap.add_argument("--side", default=None, choices=[None, "top", "bottom"])
    args = ap.parse_args()
    cfg = json.load(open(args.config, "r", encoding="utf-8"))
    pfx = f"dual_{args.side}_" if args.side else ""

    work = os.path.join("pcb-art", "work")
    px = float(cfg["work_px_per_mm"])
    rules = cfg["rules"]
    min_feat = float(rules["min_feature_mm"])

    cls = np.load(os.path.join(work, pfx + "s1_classmap.npy"))
    H, W = cls.shape
    rep = {"shape": [int(H), int(W)], "px_per_mm": px}
    if args.side:
        rep["side"] = args.side

    # 双面时的 upsample_scale 记在 dual_meta.json 里（s0 产出）
    meta_name = "dual_meta.json" if args.side else "s1_meta.json"
    meta = json.load(open(os.path.join(work, meta_name), "r", encoding="utf-8"))
    scale = float(meta["upsample_scale"])

    # ---- 图类感知的剪影（白底 floodFill 只对 fullcolor 成立）------------
    # 实测（out/CORPUS-REPORT.md §6）：02-lineart 的白底版边框闭合环让四角
    # floodFill 只标到框外窄边，框内全部算主体 -> inflate +87.5pp；03-saturated
    # 背景是满幅饱和撞色，near-white 判不出任何背景 -> inflate +55.6pp。
    # 所以剪影必须按图类分派，而不是假设背景是白的。默认 off 保持历史行为。
    img_mode = meta.get("image_mode")
    ink = np.zeros_like(cls, dtype=np.uint8)
    # 走新剪影路径的条件：auto（由 s1 判类决定）**或** 显式指定了某个图类。
    # 为什么 tonal 也要走：tonal 的 art 就是「要印的那块画面」，而旧 body_mask
    # 的 near-white 背景模型对照片级渲染判不出背景（白底 + 高光都会被当主体），
    # 实测代价是板框从剪影退化成整幅矩形（GKO 674 顶点 → 4 顶点），
    # 而 S6 仍然全绿 —— 又是一次「通过但不对」。
    _im_mode = str(cfg.get("imageMode", "off") or "off")
    if (_im_mode == "auto" and img_mode is not None) or \
            (_im_mode in ("tonal", "padart") and img_mode is not None):
        rgb = np.asarray(Image.open(os.path.join(work, pfx + "s1_rgb.png"))
                         .convert("RGB"))
        try:
            import bgmodel  # noqa: E402
            import modes  # noqa: E402
            if img_mode == "lineart":
                sil, ink, lrep = modes.lineart_silhouette(
                    rgb, gap_px=int((cfg.get("lineart") or {}).get("gap_px", 45)))
                art = sil.astype(np.uint8)
                body_rep = dict(lrep)
                body_rep["mode"] = "lineart"
            else:
                bg = bgmodel.border_connected_background(
                    rgb, color_tol=float((cfg.get("bgmodel") or {})
                                         .get("color_tol", 18.0)))
                bev = bgmodel.background_evidence(rgb, bg)
                subj = bgmodel.subject_from_bg(bg)
                if bev["is_full_bleed"]:
                    # 满幅背景 = 图上没有可分辨的板形。用旧模型兜底，
                    # 但把结论写进报告，不让它伪装成「有板形」。
                    art, body_rep = body_mask(cls, scale)
                    body_rep["full_bleed_fallback"] = True
                    print("S2=WARN full-bleed artwork: no silhouetted subject; "
                          "board outline falls back to the artwork frame",
                          file=sys.stderr)
                else:
                    art = (subj != 0) & (cls != BLACK)
                    art = art.astype(np.uint8)
                    body_rep = {"mode": "bgmodel", "bg_share": bev["bg_share"],
                                "border_tones": bev["border_tones"],
                                "full_bleed_fallback": False}
                body_rep["evidence"] = bev
        except Exception as exc:  # 剪影新路径失败必须能退回旧行为
            print(f"S2=WARN image-mode silhouette failed ({exc}); "
                  f"falling back to the legacy white-background model",
                  file=sys.stderr)
            art, body_rep = body_mask(cls, scale)
            body_rep["mode"] = "legacy-fallback"
    else:
        art, body_rep = body_mask(cls, scale)
    rep["body"] = body_rep

    # ---- 碎片：并回邻色，而不是直接删 --------------------------------
    # 实测基准板 s2 直接删掉 silk 1,254 片、gold 18 片，蕾丝/睫毛/白挑染这类
    # 成簇细节整批消失。specks.merge_specks 按 mm² 阈值 + 细长豁免 + 聚集度
    # 判细节层，把小块并回邻域主导色而不是留洞。默认 off。
    speck_cfg = cfg.get("specks") or {}
    speck_policy = str(speck_cfg.get("policy", "off") or "off")
    if speck_policy != "off":
        try:
            import specks  # noqa: E402
            cls, speck_stats = specks.merge_specks(
                cls, art, 1.0 / px, policy=speck_policy,
                min_area_mm2=float(speck_cfg.get("min_area_mm2", 0.02)),
                keep_diag_mm=float(speck_cfg.get("keep_diag_mm", 1.0)))
            rep["speck_merge"] = speck_stats
            print(f"  specks: policy={speck_policy} "
                  f"replaced={speck_stats.get('replaced')} "
                  f"detail_layers={speck_stats.get('detail_layers')} "
                  f"holes_created={speck_stats.get('holes_created')}")
        except Exception as exc:
            print(f"S2=WARN speck merge skipped ({exc})", file=sys.stderr)

    # ---- 按图类分派「图层怎么来」（可选模块；缺省 = 现有五类语义）----------
    # 接缝就在这里：每个图类一个模块，模块自己决定 art 与各角色掩膜，
    # **不改本文件**，所以三个图类可以并行开发、互不冲突。
    # 缺模块 / 模块报错 → 退回现有的「art & (cls == X)」语义，流水线不断。
    #
    # 为什么需要：「黑线 = 背景」这个前提只对 fullcolor 插画成立。线描图里
    # 黑线恰恰是**要印出来的东西**（露铜沉金），按现有语义它会被当背景丢掉，
    # 于是 GTL 0 图元（fabcheck 报 gerber.copper.empty）。
    _art_override = None
    _art_modname = None
    # 与上面的剪影分派同一条判据：auto（由 s1 判类）**或** 显式指定 tonal。
    _im2 = str(cfg.get("imageMode", "off") or "off")
    if (_im2 in ("auto", "tonal", "padart")) and img_mode:
        _art_modname = {"lineart": "art_lineart", "flat": "art_flat",
                        "halftone": "art_halftone",
                        # tonal = 连续调/照片级渲染：明度→铜密度（有序抖动）+ 梯度脊线。
                        # **只能显式指定**（cfg imageMode="tonal"），检测器不会自动判它。
                        # 理由：把「照片 vs 插画」做成自动判别会在 6 张样本上就误伤基准板，
                        # 而误判 fullcolor 只是「按五类语义处理」（信息少了但不会错），
                        # 误判 tonal 会把插画抖成麻点（画面坏了）。所以宁可让检测器
                        # 只在 evidence 里给 tonal_hint，由人/配置决定。
                        "tonal": "art_tonal",
                        # padart = 沉金焊盘点阵 + 45° 斜线段（tools/art_padart.py）。
                        # 同样**只能显式指定**，检测器只给 padart_hint；而且它自己
                        # 还会再判一次适用性，不满足时返回 art=None 退回五类语义。
                        "padart": "art_padart"}.get(img_mode)
        if _art_modname:
            try:
                _art_mod = __import__(_art_modname)
                _art_override = _art_mod.derive(cls, art, cfg, px)
                if _art_override.get("art") is not None:
                    art = _art_override["art"].astype(np.uint8)
                rep["art_class"] = {
                    "module": _art_modname,
                    "roles": sorted(k for k in _art_override if k != "art"),
                }
                print(f"  art class module={_art_modname} roles="
                      + ",".join(sorted(k for k in _art_override if k != "art")))
            except ImportError:
                _art_modname = None
                print(f"S2=WARN no art module for mode={img_mode}; "
                      f"using default five-class semantics", file=sys.stderr)
            except Exception as exc:
                _art_override = None
                print(f"S2=WARN art module {_art_modname} failed ({exc}); "
                      f"using default five-class semantics", file=sys.stderr)

    def _role(name, default):
        """图类模块给了该角色就用它（并与 art 相交），否则用默认语义。

        ⚠ 返回**必须**是 bool（2026-12-11 实测事故，见 AGENTS.md「已知的坑」第 8 条）。
        旧写法 `_art_override[name].astype(np.uint8) & art` 只把 **art_* 接缝那一条
        分支**统一成 uint8：art_* 模块契约返回 uint8，而五类默认语义返回 bool，于是
        同一个函数的两条分支产出的 dtype 不一致 —— 而 `enforce_min_width` 里
        `geo.edt(out)[out]` 对 uint8 数组做的是**整型花式索引**（结果形状 (H,W,W)）
        而不是布尔掩膜（正确形状 1-D）。基准板尺寸下那等于要 184 GiB，直接崩；
        小板侥幸分配成功，于是 `copper_width.width_mm` 变成 4.36 / 7.23 / 2.46 mm
        这种物理上不可能的读数（铜宽不可能 > 0.5 mm），还驱动后面
        `while _w < min_mm` 的补宽循环（mascot 铜面积 +52%）。判据全绿、读数有值、
        值是垃圾 —— 正是铁律①要消灭的形态。

        默认分支同样要 cast：本图的 `art` 来自 bgmodel 剪影路径，是 uint8
        （`art = art.astype(np.uint8)`），所以 `art & (cls == X)` 也是 uint8。
        两条分支都统一成 bool，这里就是唯一的 dtype 收口点。
        """
        if _art_override is not None and _art_override.get(name) is not None:
            m = _art_override[name]
        else:
            m = default
        return np.asarray(m).astype(bool) & np.asarray(art, bool)

    navy = _role("navy", art & (cls == NAVY))
    midblue = _role("midblue", art & (cls == MIDBLUE))
    # DEEPBLUE: the darkest blue tone in the source (k-means centre v≈45).
    # Gerber-wise it is just copper like NAVY, so it joins `copper_raw`;
    # it is ALSO carried out separately so the preview renderer can show it
    # one shade darker and restore the source's tonal layering.
    deepblue = _role("deepblue", art & (cls == DEEPBLUE))
    # SKIN adds no fabrication layer: bare soldermask is the absence of copper
    # AND the absence of silk, which is exactly what "not in any other mask"
    # already encodes. It is carried out only so the preview can tint it.
    skin = _role("skin", art & (cls == SKIN))
    white = _role("white", art & (cls == WHITE))
    gold = _role("gold", art & (cls == GOLD))

    # Gold line work and navy fill are both copper. Fine strokes that the
    # process cannot etch are dropped first, so the surviving gold keeps its
    # drawn weight instead of every hairline being inflated to the minimum.
    gold, drop_rep = drop_unprintable(gold, float(rules["min_feature_mm"]), px)
    rep["gold_unprintable"] = drop_rep

    target = float(rules["target_copper_mm"])
    gold, g_rep = enforce_min_width(gold, target, px)
    rep["gold_width"] = g_rep

    copper_raw = navy | deepblue | gold
    copper, c_rep = enforce_min_width(copper_raw, target, px)
    rep["copper_width"] = c_rep

    # silk: white regions, but never allowed to sit on a mask opening
    white, w_rep = enforce_min_width(white, float(rules["silk_min_mm"]), px)
    rep["silk_width"] = w_rep

    # Drop flecks that no fab can reproduce. This runs on the *silk* and
    # *gold* masks only: it removes specks, never reconnects anything.
    min_area_px = float(rules["min_area_mm2"]) * px * px

    def drop_specks(mask, min_px):
        lab, n = geo.label(mask, 8)
        if n == 0:
            return mask, 0
        areas = np.bincount(lab.ravel())
        keep = areas >= min_px
        keep[0] = False
        dropped = int(n - max(0, int(keep.sum())))
        return keep[lab], dropped

    gold, g_drop = drop_specks(gold, min_area_px)
    copper = copper & (geo.fill_holes(art) | art)   # keep copper on the character
    white, w_drop = drop_specks(white, min_area_px)
    rep["specks_dropped"] = {"gold": g_drop, "silk": w_drop,
                             "min_area_mm2": float(rules["min_area_mm2"])}

    # Copper-to-copper gaps: two strokes closer than the fab minimum will short
    # at the fab (and read as one blob on the board). Closing at half the
    # minimum gap fills any channel narrower than that without growing the
    # copper's outer boundary, so the silhouette is preserved.
    #
    # This MUST be the last step on `copper`. Running it before the `& art` and
    # `& fill_holes(art)` trims let those intersections re-split the very
    # features the close had just bridged -- the symptom was exactly one
    # surviving sub-0.127 mm gap no matter how large the closing radius got.
    copper &= art
    # slack: the gate rasterises at 40 px/mm, and a disc of radius r bridges a
    # gap of up to 2r *plus* raster rounding. Asking for exactly the spec width
    # means asking for 6 micron precision on a 25 micron grid, so budget two
    # gate pixels. Without this, gaps that measure 0.13 mm geometrically still
    # bridge in the gate.
    copper, gap_rep = merge_narrow_gaps(
        copper, float(rules["min_feature_mm"]), px,
        slack_mm=2.0 / float(cfg.get("dfm_px_per_mm", 40)))
    rep["gap_merge"] = gap_rep

    # ---- lanyard ring: a real through-cutout, not a drilled disc --------
    # The dafeiyu art has a closed hair loop that makes a genuine keychain
    # hole. A character without such a loop has no hole -- that is a design
    # outcome, not an environment failure, so degrade instead of aborting.
    lan_cfg = cfg.get("lanyard") or {}
    lan = find_lanyard(art, cfg, px) if lan_cfg.get("enabled", True) else None
    rep["lanyard"] = lan

    # ---- board outline -------------------------------------------------
    # `board = dilate(art, margin)` is CLAMPED BY THE RASTER FRAME, and this
    # artwork bleeds off the frame: the baseline (`source.jpg`) is cut on three
    # sides (art bbox 133..3951 / 0..3535 on a 3952x3536 grid) and the whale
    # board is a full-bleed crop (art fills all four borders). Everywhere the
    # art reaches the border the dilation has nowhere to go, so the claimed
    # `board_margin_mm = 0.5` collapses to ZERO exactly there -- and because
    # every layer downstream is intersected with `board` (`cotton & board`,
    # `silk &= erode(board, ...)`), copper on the crop edge ends up 1 px =
    # 0.025 mm from the milled outline while the config still says 0.5 mm.
    # That is the whole `edge.*` violation on both shipped boards; the vector
    # overhang (GTL outside GKO by 0.016 mm^2) is the same fact seen as polygons.
    #
    # Give the dilation somewhere to go: pad the canvas by the margin first. The
    # pad is background, so the outline is the same geometric shape it always
    # claimed to be, it just is not truncated by the array border any more.
    # +2 px of slack so the finished outline never touches the array border --
    # a mask without a False pixel is exactly what makes `geo.edt()` return its
    # no-boundary sentinel, i.e. unmeasurable (see s6_dfm.edge_clearance).
    margin_px = float(cfg["board_margin_mm"]) * px
    pad_px = int(np.ceil(margin_px)) + 2

    def _pad(m):
        return np.pad(np.asarray(m, dtype=bool), pad_px, mode="constant",
                      constant_values=False)

    art = _pad(art)
    navy, midblue = _pad(navy), _pad(midblue)
    white, gold, copper = _pad(white), _pad(gold), _pad(copper)
    # `deepblue` / `skin` stay in the DESIGN frame on purpose: they are preview
    # tints, and s5_preview indexes them by `origin_px` together with the
    # classmap (s5_preview.py:171-180). `origin_px` names a design pixel, and
    # that frame is the un-padded one, so padding these two would displace the
    # tint by `board_pad_px` while the likeness metric stayed correct on the
    # classmap. Nothing fabricates with them, and a wrong-shape bitwise op
    # fails loudly instead of quietly. s3_geo.json records both frames
    # (`origin_px` = design, `origin_px_masks` = these arrays).
    if lan is not None:
        # the ring centre travels with the canvas; everything downstream
        # (the cutout, s3's millimetre frame) is computed from these pixels
        lan["cx"] += pad_px
        lan["cy"] += pad_px
    rep["board_pad_px"] = pad_px
    board = geo.dilate(art, margin_px)
    board = geo.fill_holes(board)
    cut = np.zeros_like(board)

    if lan is None:
        print("S2=WARN no lanyard ring found; board will have no keychain hole",
              file=sys.stderr)
        rep["lanyard"] = {"enabled": False,
                          "reason": "artwork has no enclosed ring-shaped hole"}
    else:
        # punch the hanging hole back out. radius is derived from the *dilated*
        # outer wall so the surviving ring is exactly min_wall wide.
        rc_px = (lan["cut_dia_mm"] / 2.0) * px
        yy, xx = np.mgrid[0:board.shape[0], 0:board.shape[1]]
        cut = ((xx - lan["cx"]) ** 2 + (yy - lan["cy"]) ** 2) <= rc_px ** 2
        cut &= board
        board &= ~cut
        rep["lanyard"]["cut_area_mm2"] = round(float(cut.sum()) / (px * px), 3)
    rep["board"] = {
        "margin_mm": float(cfg["board_margin_mm"]),
        "area_mm2": round(float(board.sum()) / (px * px), 3),
    }

    # the ring must stay attached: cutting must not sever the board
    blab, bn = geo.label(board, 8)
    bsz = np.bincount(blab.ravel())
    bsz[0] = 0
    rep["board"]["components"] = int(bn)
    islands = int((bsz[1:] > 0).sum()) - 1
    if islands != 0:
        # A detached piece of board falls out of the stencil at assembly time,
        # so the board must be one connected shape. Rather than aborting, keep
        # the largest piece and clip the artwork to it -- then report exactly
        # what was dropped so the loss is never silent.
        main_id = int(bsz.argmax())
        keep = blab == main_id
        dropped_px = int(board.sum()) - int(keep.sum())
        board = keep
        art = art & board
        navy = navy & board
        midblue = midblue & board
        deepblue = deepblue & board
        skin = skin & board
        white = white & board
        gold = gold & board
        copper = copper & board
        rep["board"]["salvaged_islands"] = int(islands)
        rep["board"]["salvaged_px"] = dropped_px
        rep["board"]["salvaged_mm2"] = round(dropped_px / (px * px), 4)
        print(f"S2=WARN dropped {islands} detached board island(s) "
              f"({dropped_px:,} px = {dropped_px / (px * px):.3f} mm^2) "
              f"to keep the board a single piece", file=sys.stderr)
        blab, bn = geo.label(board, 8)
        bsz = np.bincount(blab.ravel())
        bsz[0] = 0
        rep["board"]["components"] = int(bn)
    rep["board"]["islands"] = int((bsz[1:] > 0).sum()) - 1

    # 【dtype 必须统一成 bool】s2 的 mask 有两个来源：legacy 五类语义产 bool，
    # 而图类分派路径（`_role()` 里的 `.astype(np.uint8)`）产 uint8。
    # 混着写进 npz，s3 的 `cotton & board` 就会抛
    #   _UFuncOutputCastingError: Cannot cast ufunc 'bitwise_and' output
    #   from dtype('uint8') to dtype('bool')
    # —— 实测 2026-12-10 在 02-lineart 的 s3 上必崩。这不是「某条路径特有」的问题，
    # 是**两种表示混用**的问题；在任何位运算之前统一，比在每个调用点加 astype 更可靠
    # （后者漏一处就又是崩溃，而崩溃会借用退出码 1 冒充「不合格」）。
    np.savez_compressed(
        os.path.join(work, pfx + "s2_masks.npz"),
        art=np.asarray(art, dtype=bool), board=np.asarray(board, dtype=bool),
        navy=np.asarray(navy, dtype=bool), midblue=np.asarray(midblue, dtype=bool),
        deepblue=np.asarray(deepblue, dtype=bool),
        skin=np.asarray(skin, dtype=bool),
        white=np.asarray(white, dtype=bool), gold=np.asarray(gold, dtype=bool),
        copper=np.asarray(copper, dtype=bool),
        lanyard_cut=np.asarray(cut, dtype=bool),
    )
    json.dump(rep, open(os.path.join(work, pfx + "s2_report.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2, sort_keys=True)

    _ring = ("none" if lan is None else
             f"ring={lan['outer_dia_mm']}mm hole={lan['cut_dia_mm']}mm "
             f"wall={lan['wall_mm']}mm (drawn {lan['wall_as_drawn_mm']}mm)")
    # 【形状不一致不能靠 .get 掩盖】body_rep 有两个来源：
    #   · body_mask()  → 有 dropped_components（旧语义，按连通域丢弃）
    #   · bgmodel/lineart 路径 → **没有**这个概念（新语义，剪影由背景模型决定）
    # 旧代码直接 body_rep['dropped_components'] 取键 ⇒ 新路径必 KeyError 崩溃。
    # 实测 2026-12-10：02-lineart 在 s2 崩在 L605，退出码 1，
    # 而**崩溃借用了「判定为红」的退出码**，于是「没测到」看起来像「不合格」——
    # 正是本仓库三条铁律的第一条要治的病。所以这里改成显式区分：
    # 旧语义打印真实数字；新语义打印 'n/a'，**绝不伪造一个 0**（0 是「测到 0 个」）。
    _dropped = body_rep.get("dropped_components")
    _dropped_s = "n/a" if _dropped is None else str(_dropped)
    print(f"S2=PASS dropped_cc={_dropped_s} "
          f"copper_grow={c_rep['grow_px']}px "
          f"specks={rep['specks_dropped']} {_ring}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
