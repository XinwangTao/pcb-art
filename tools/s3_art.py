# -*- coding: utf-8 -*-
"""S3 - raster masks -> vector polygons in millimetres.

Everything on this board is a filled area (G36/G37 region), because the art is
area work: the gold line work is a thin *region*, not an aperture stroke. That
keeps one code path for all layers and preserves the drawn line width exactly
instead of inheriting whatever aperture quantisation a stroke would impose.

Nesting parity matters: Gerber has no even-odd rule across separate G36 blocks,
so a hole must be emitted as an explicit LPC (clear) region. Ring depth is
computed by point-in-polygon against every other ring; even depth = dark
(outline of solid), odd depth = clear (hole).

Outputs:
  pcb-art/work/s3_geo.json
"""
import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import geo  # noqa: E402
import gerber as gb  # noqa: E402


def shoelace(p):
    x, y = p[:, 0], p[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def point_in_rings(pt, rings):
    """Even-odd containment of pt against a list of rings. Vectorised per ring."""
    inside = False
    x, y = pt
    for r in rings:
        x0, y0 = r[:, 0], r[:, 1]
        x1, y1 = np.roll(x0, -1), np.roll(y0, -1)
        cond = ((y0 > y) != (y1 > y))
        with np.errstate(divide="ignore", invalid="ignore"):
            xint = (x1 - x0) * (y - y0) / (y1 - y0) + x0
        if np.any(cond & (x < xint)):
            inside = not inside
    return inside


def rings_with_polarity(mask, tol_px, smooth_iters=0):
    """Trace every boundary of `mask`, smooth, simplify, and return its rings.

    Polarity comes straight from the traced winding, but the winding must be
    read in the SAME coordinate system the polygons are emitted in -- and
    `to_mm` flips y (image origin top-left, board origin bottom-left). A y-flip
    reverses orientation, so a ring that is CCW in image space is CW in board
    space. Getting this backwards inverts the whole layer: the board outline is
    emitted as a clear region and every mask reads inside-out.

    So: after the flip, positive shoelace area == hole (clear), negative ==
    material (dark). Verified against GKO, where the outer silhouette must come
    out dark and the hanging-ring cutout clear.
    """
    raw = geo.contours(mask)
    rings = []
    for r in raw:
        if len(r) < 4:
            continue
        # 裂缝跟踪的输出是逐像素台阶：100% 的边是纯水平/垂直，100% 的转角是 90°。
        # 只做 DP 简化删不掉它（容差 0.4px < 台阶振幅 0.5px），
        # 必须先用 Taubin 在稠密折线上平滑，再简化 —— 顺序反了会把细线磨断。
        s = geo.smooth_polygon_closed(r, tol_px, smooth_iters)
        if len(s) >= 4:
            rings.append(s)
    return rings


def fill_small_holes(mask, max_area_px):
    """Fill only the pinholes in `mask`, leaving real internal features alone.

    The white classification is noisy at the boundary between silk and the gold
    hatching drawn on top of it, which punches hundreds of pinholes through the
    apron, the bonnet and the face. Filling every hole (`fill_holes`) would also
    erase the deliberate line work inside those areas -- the whale on the apron,
    for instance. So fill by size: pinholes yes, drawing no.
    """
    holes = geo.fill_holes(mask) & ~mask
    if not holes.any():
        return mask
    lab, n = geo.label(holes, 8)
    if n == 0:
        return mask
    areas = np.bincount(lab.ravel())
    small = areas <= max_area_px
    small[0] = False
    return mask | small[lab]


def smooth_mask(mask, r_px):
    """Open-then-close: removes ragged pixel edges without moving the outline."""
    if r_px <= 0:
        return mask
    return geo.close(geo.open_(mask, r_px), r_px)


def edge_distance_mm(board, px):
    """Distance, in millimetres, from every board pixel to the milled outline.

    Same gauge as `s6_dfm.edge_clearance`: one empty pixel of padding gives a
    full-frame board mask the boundary it physically has, instead of letting
    `geo.edt()` return its no-boundary sentinel (which must never be read as a
    distance -- that is the bug the gate was just fixed for).
    """
    padded = np.pad(np.asarray(board, dtype=bool), 1, mode="constant",
                    constant_values=False)
    return geo.edt(padded)[1:-1, 1:-1].astype(np.float32) / np.float32(px)


def min_edge_mm(dist_mm, mask, board):
    """Smallest edge clearance of `mask` in mm, or None when nothing measurable."""
    sel = np.asarray(mask, dtype=bool) & np.asarray(board, dtype=bool)
    if not sel.any():
        return None
    d = float(dist_mm[sel].min())
    if d >= 1e8:                 # geo.edt() sentinel: NOT a measurement
        return None
    return d


def clip_to_edge(mask, allowed, px, rule_mm):
    """Stop a layer at `allowed` and ACCOUNT for everything removed.

    `allowed` is `erode(board, rule + safety)`. The fab rule is measured from
    the milled outline, while the emitted layers are traced, Taubin-smoothed and
    Douglas-Peucker-simplified, each of which can push a boundary back outwards
    by up to `simplify_tol`. Raster insets alone therefore cannot guarantee the
    rule -- an explicit clip on the FINAL mask can, and does it where the loss
    is visible: every clipped pixel is booked as mm^2, as the number of separate
    pieces removed, and as how many connected components lost material (fully /
    partially). Nothing about this step is allowed to be silent.
    """
    m = np.asarray(mask, dtype=bool)
    out = m & allowed
    cut = m & ~out
    rec = {"rule_mm": round(float(rule_mm), 4),
           "clipped_px": int(cut.sum()),
           "clipped_mm2": round(float(cut.sum()) / (px * px), 4),
           "area_before_mm2": round(float(m.sum()) / (px * px), 4),
           "area_after_mm2": round(float(out.sum()) / (px * px), 4),
           "pieces": 0, "components_removed": 0, "components_trimmed": 0}
    if not cut.any():
        return out, rec
    rec["pieces"] = int(geo.label(cut, 8)[1])
    lab, n = geo.label(m, 8)
    tot = np.bincount(lab.ravel(), minlength=n + 1)
    kept = np.bincount(lab[out].ravel(), minlength=n + 1)
    rec["components_removed"] = int(sum(1 for i in range(1, n + 1)
                                        if tot[i] > 0 and kept[i] == 0))
    rec["components_trimmed"] = int(sum(1 for i in range(1, n + 1)
                                        if 0 < kept[i] < tot[i]))
    return out, rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    # 双面板：与 s2 相同的 --side 语义
    ap.add_argument("--side", default=None, choices=[None, "top", "bottom"])
    args = ap.parse_args()
    cfg = json.load(open(args.config, "r", encoding="utf-8"))
    pfx = f"dual_{args.side}_" if args.side else ""

    work = os.path.join("pcb-art", "work")
    px = float(cfg["work_px_per_mm"])
    rules = cfg["rules"]
    tol_px = float(rules["simplify_tol_mm"]) * px
    # Taubin 平滑迭代数：0 = 关闭（回到旧的纯 DP 行为，用于 A/B 对比）
    smooth_iters = int(rules.get("trace_smooth_iters", 0))
    mexp = float(rules["mask_expand_mm"]) * px
    # Clearance is specified in real millimetres; the raster can only honour it
    # to within half a pixel, and polygon simplification on BOTH the silk and
    # the opening can eat up to `simplify_tol` per side. Budget for all three,
    # otherwise the measured clearance lands short of the spec (0.09 mm measured
    # against a 0.10 mm requirement was exactly this arithmetic).
    # NOTE: the widening applied to `cotton` below also pushes GTS outwards,
    # so the silk clearance budget has to include it. It is added after the
    # widening loop runs (see `_cu_grow_total`), because it is only known then.
    s2m_base = (float(rules["silk_to_mask_mm"]) + 0.5 / px
                + float(rules["simplify_tol_mm"])) * px
    s2m = s2m_base
    sedge = float(rules["silk_to_edge_mm"]) * px
    min_area_mm2 = float(rules["min_area_mm2"])
    # GTS is inset from the copper boundary only by HALF A PIXEL.
    #
    # An earlier version charged the full simplification tolerance here, but
    # that is not what this margin is for any more: containment against the
    # FINISHED copper outline is now guaranteed by the two-pass clip below
    # (rasterise GTL's simplified polygons, clip GTS into them, re-trace), so
    # the raster inset only has to cover pixel quantisation. Charging extra
    # shaved 0.0375 mm off BOTH sides of every opening, which took the bottom
    # soldermask from 0.10 mm to 0.09 mm -- below the 0.127 mm fab minimum --
    # for a clearance that is already enforced exactly where it matters.
    inset = 0.5 / px

    z = np.load(os.path.join(work, pfx + "s2_masks.npz"))
    board, gold, cotton = z["board"], z["gold"], z["copper"]

    # ---- edge clearance is a fab rule, enforced on the FINISHED masks ----
    # `s2` builds the outline as `dilate(art, board_margin_mm)`, so copper was
    # supposed to sit 0.5 mm inside it by construction. It did not: the art
    # bleeds off the raster on both shipped boards, the dilation was clamped by
    # the array border, and every layer is intersected with `board` -- so on the
    # crop edge the outline IS the artwork and copper measured 0.025 mm from the
    # milled edge against a 0.25 mm rule. S2 now gives the dilation room (it
    # pads the canvas). This is the second, independent guarantee: whatever the
    # upstream geometry does, the layers that ship are stopped inside the
    # outline explicitly, and the loss is booked.
    edge_mm = float(rules["edge_clear_mm"])
    # Budget = the rule + DP/Taubin drift on both the layer and the GKO trace
    # (tol_px) + half a pixel of raster quantisation each side. Measuring short
    # of the spec "by exactly this arithmetic" has already happened twice here.
    edge_px = edge_mm * px + tol_px + 1.0
    _edge_ok = geo.erode(board, edge_px)
    _edge_dist = edge_distance_mm(board, px)
    _edge_rec = {}

    def _clamp(name, mask):
        _before = min_edge_mm(_edge_dist, mask, board)
        out, rec = clip_to_edge(mask, _edge_ok, px,
                                edge_mm + (tol_px + 1.0) / px)
        _after = min_edge_mm(_edge_dist, out, board)
        rec["min_edge_before_mm"] = None if _before is None else round(_before, 4)
        rec["min_edge_after_mm"] = None if _after is None else round(_after, 4)
        _edge_rec[name] = rec
        print(f"  edge clamp {name}: min {rec['min_edge_before_mm']} -> "
              f"{rec['min_edge_after_mm']} mm (rule {edge_mm}); clipped "
              f"{rec['clipped_mm2']} mm^2 = {rec['clipped_px']} px in "
              f"{rec['pieces']} piece(s), {rec['components_removed']} comp(s) "
              f"removed, {rec['components_trimmed']} trimmed")
        return out

    # ---- enforce the fab minimum width on ALL copper ------------------
    # s2 only widens `gold`; the navy/deepblue fill never gets the same
    # treatment, so hair-thin strokes reached the Gerber at 0.071 mm (p10
    # full width) -- well under the 0.127 mm the process can etch. GTS is
    # derived from copper (gts & erode(cotton, inset)), so the opening
    # inherited the same defect and came out at 0.050 mm.
    # Only ever add copper, exactly like s2.enforce_min_width: eroding to
    # find the thin parts shatters 4 px line work into shards.
    # Widening target is separate from the fab minimum: the fab limit gates
    # the result, while this decides how hard we push. Less push = less shape
    # distortion, as long as the result still clears the fab limit.
    _widen_mm = float(rules.get("copper_widen_target_mm",
                                rules["min_feature_mm"]))
    # The copper must be WIDER than the soldermask opening it carries: GTS is
    # derived as `erode(copper, inset)`, so an opening of the fab minimum needs
    # copper of min + 2*inset under it or the opening gets clipped below spec.
    # Measured: opening 0.100 mm sat on copper 0.1414 mm while 0.177 mm was
    # needed. Copper median is 0.35 mm, so only thin necks are affected.
    _widen_mm = max(_widen_mm, float(rules["min_feature_mm"])
                    + 2.0 * float(rules["simplify_tol_mm"]))
    _cu_target = _widen_mm * 0.5 * px
    _cu_grow_total = 0.0
    _cu_added = 0
    _cu_thin_n = 0
    _cu_n = 0
    if cotton.any():
        # Narrowness must be measured as LOCAL WIDTH along the skeleton.
        #
        # Two earlier attempts failed, both for instructive reasons:
        #  * a global percentile over foreground EDT always reads ~1 px, because
        #    the thinnest 1% of foreground pixels are boundary pixels and EDT
        #    there is pure pixel quantisation. That never converged and fattened
        #    EVERYTHING by 4.62 px = 0.1155 mm on every run (~91% of the minimum
        #    feature) -- the actual cause of the lost detail.
        #  * a per-component maximum inscribed radius then missed thin NECKS: a
        #    10 mm blob pinched to 0.07 mm still has max(EDT) = 200 px, so it
        #    was judged "wide enough" and the neck reached the Gerber, leaving
        #    bottom copper at 0.071 mm and its mask opening at 0.112 mm.
        # widen_to_min_width grows only the sub-minimum parts, by their own
        # shortfall, so wide copper keeps its shape and necks are repaired.
        _cu_n = int(geo.label(cotton, 8)[1])
        cotton, _cu_stat = geo.widen_to_min_width(cotton, _cu_target)
        _cu_added = int(_cu_stat["added_px"])
        _cu_grow_total = float(_cu_stat["max_need_px"])
        _cu_thin_n = int(_cu_stat["buckets"])
        cotton = cotton & board
        # The opening inherits this widening, so the silk must stand further back
        # by the same amount or the fab clearance is violated.
        s2m = s2m_base + _cu_grow_total
        print(f"  copper: {_cu_n} components, widening buckets "
              f"{_cu_stat['buckets']}, max grow {_cu_grow_total:.0f} px, "
              f"+{_cu_added:,} px; silk budget {s2m_base:.2f} -> {s2m:.2f} px")

    white = z["white"]
    # The widen step only ever adds copper, and `widen_to_min_width` grows
    # towards the neighbourhood -- so it can creep towards the milled outline.
    # Clip here, before GTS/GTO are derived from it, and then again on each
    # finished layer below (they are all built from this one).
    cotton = _clamp("GTL", cotton)
    rep = json.load(open(os.path.join(work, pfx + "s2_report.json"), "r", encoding="utf-8"))
    # s2 padded the canvas by `board_margin_mm` + 2 px so the outline is not
    # clamped by the array border; the masks above are on that padded canvas,
    # while `origin_px` must name a pixel of the DESIGN frame (s5 maps mm back
    # to the classmap through it). Pre-pad runs have no key: default to 0.
    _pad_px = int(rep.get("board_pad_px", 0) or 0)

    # ---- derived layers ------------------------------------------------
    gts = geo.dilate(gold, mexp)                     # soldermask opening = gold + 0.05
    gts &= cotton                                    # ...but only where copper is:
                                                     # an opening over bare laminate would
                                                     # expose beige FR-4 instead of gold
    gts &= geo.erode(cotton, inset * px)             # and inset from the copper edge so
                                                     # the two layers cannot drift apart
                                                     # under independent simplification
    # NOTE: do NOT morphologically open the opening here. An earlier version
    # ran open_ at 3.04 px, which deletes every opening narrower than 0.152 mm
    # -- i.e. above the 0.127 mm fab minimum -- and the widen step below then
    # tried to grow what was left, so the two fought each other and detail was
    # destroyed in the process. Widen only; deletion is what loses the drawing.
    _min_mm = float(rules["min_feature_mm"])
    _cotton_inset = geo.erode(cotton, inset * px)   # inset is mm; geo takes px
    # Widen the opening up to the fab minimum, judged with the SAME gauge the
    # DFM gate audits with: geo.narrowest_per_component (narrowest connected
    # component), never a percentile over the layer's foreground EDT.
    #
    # The p50 rule that used to live here is exactly the bug being fixed: a
    # median over foreground EDT is dominated by the big copper areas, so it
    # reported ~0.30 mm on a layer the gate measured at 0.112 mm, and the loop
    # stopped while the gate was still red. A low percentile is no better --
    # for a two-valued mask the thinnest 1% of foreground is always boundary
    # pixel quantisation (~1 px) regardless of the real width.
    for _it in range(6):
        if not gts.any():
            break
        _w_min, _w_n = geo.narrowest_per_component(gts, px)
        if _w_min is None or _w_min >= _min_mm:
            break
        _w_all, _lab, _n = geo.component_widths(gts, px)
        _thin = np.isin(_lab, np.flatnonzero(_w_all < _min_mm) + 1)
        _need_half = (_min_mm - _w_min) * 0.5 * px
        # geo.dilate() is integer morphology: 0 < r < 1 px is a NO-OP on the
        # grid, so an unrounded request left this loop "satisfied" without
        # having grown anything (see tests/test_invariants.py). Always round
        # up and print what was asked for vs what was applied.
        _need_px = max(1.0, float(np.ceil(_need_half)))
        print(f"  GTS raster narrowest {_w_min:.3f} mm < {_min_mm:.3f} mm "
              f"({int((_w_all < _min_mm).sum())}/{_n} comps); need "
              f"{_need_half:.2f} px -> round up {_need_px:.0f} px")
        # Grow only the sub-minimum components, then re-apply the clearance
        # margin: GTL and GTS are polygon-simplified independently, so an
        # opening touching the copper boundary ends up over bare laminate once
        # the two rings drift apart (measured: 19 px, 17 spots). Dilating the
        # whole layer would fatten every opening by the same amount.
        _nxt = (gts | geo.dilate(_thin, _need_px)) & _cotton_inset
        if np.array_equal(_nxt, gts):
            print("  GTS raster widen clipped by copper: no progress, stop")
            break
        gts = _nxt
    if gts.any():
        _final, _n_fin = geo.narrowest_per_component(gts, px)
        _final = 0.0 if _final is None else _final
        print(f"  GTS raster narrowest width {_final:.3f} mm over {_n_fin} "
              f"comp(s) ({'ok' if _final >= _min_mm else 'STILL THIN'}, "
              f"min {_min_mm})")
    # The opening's own widen loop can only grow, so re-apply the edge rule to
    # the finished mask rather than trusting the copper clip it was built from.
    gts = _clamp("GTS", gts)
    # Silk: the white areas, cleaned up before any clearance is applied.
    white_s = fill_small_holes(white, float(rules["min_area_mm2"]) * px * px)
    white_s = smooth_mask(white_s, 0.04 * px)
    silk = white_s & ~geo.dilate(gts, s2m)           # silk must clear the opening
    silk &= geo.erode(board, sedge)                  # and clear the board edge
    silk = geo.open_(silk, (float(rules["silk_min_mm"]) * 0.5 + 0.5 / px) * px)
    # re-assert the clearance: the opening above can move the silk edge, and the
    # clearance is a fab rule, not a suggestion
    silk &= ~geo.dilate(gts, s2m)

    gbl = geo.erode(board, 0.30 * px)                # solid back copper, 0.3 mm inset
    gbl &= ~geo.dilate(gts, 0.2 * px)                # keep the hanging hole clear

    # Silk's own edge rule (`silk_to_edge_mm`) is 0.2 mm, which is LOOSER than
    # the fab's 0.25 mm `edge_clear_mm` that the gate audits it against -- so
    # relying on the design rule above would leave GTO red. The clamp applies
    # the fab rule; the trim it costs is reported like every other one.
    silk = _clamp("GTO", silk)
    gbl = _clamp("GBL", gbl)
    edge_stats = {"rule_mm": edge_mm,
                  "enforced_mm": round(edge_px / px, 4),
                  "layers": _edge_rec}
    del _edge_dist

    # ---- board frame in mm ---------------------------------------------
    ys, xs = np.where(board)
    bx0, bx1 = int(xs.min()), int(xs.max())
    by0, by1 = int(ys.min()), int(ys.max())
    W_MM = (bx1 + 1 - bx0) / px
    H_MM = (by1 + 1 - by0) / px

    def to_mm(pts):
        p = np.empty_like(pts, dtype=np.float64)
        p[:, 0] = (pts[:, 0] - bx0) / px
        p[:, 1] = H_MM - (pts[:, 1] - by0) / px
        return p

    layers = {}
    stats = {}
    # Taubin 平滑在急转角处会留下 1~2px 宽的楔形尖刺，栅格化成铜后
    # 最细处 0.05~0.10mm，低于 fab 的 0.127mm 最小线宽（实测 top 499 处）。
    # 闭运算只填凹处、不改整体粗细，正好磨掉这种尖刺而不伤正常线宽。
    spike_r = float(rules["min_feature_mm"]) * 0.42 * px
    # 只对需要精细边缘的层做：板框/背铜铺地本来就宽，不需要也不能动。
    DESPIKE = {"GTL", "GTS", "GTO", "GBS", "GBO"}
    for name, mask in [("GKO", board), ("GTL", cotton), ("GTS", gts),
                       ("GTO", silk), ("GBL", gbl)]:
        if name in DESPIKE:
            before_px = int(mask.sum())
            mask = geo.close(mask, spike_r)
            rep_txt = f" despike={before_px}->{int(mask.sum())}px"
        else:
            rep_txt = ""
        rings = rings_with_polarity(mask, tol_px, smooth_iters)
        polys = []
        dropped_small = 0
        for r in rings:
            mm = to_mm(r)
            if len(mm) < 4:
                continue
            a = shoelace(mm)
            if abs(a) < 1e-6:
                continue
            polar = "D" if a < 0 else "C"
            # Drop islands too small to make. A 0.02 mm^2 fleck of copper lifts
            # off in the tank and fails the min-area gate. Clear rings get the
            # same treatment: a tiny pinhole is a copper *gap* below the fab
            # minimum, so filling it (by dropping the clear ring) is the fix,
            # whereas keeping it would short the two sides of the copper.
            if abs(a) < min_area_mm2:
                dropped_small += 1
                continue
            polys.append({
                "pts": [[round(float(x), 5), round(float(y), 5)] for x, y in mm],
                # y was flipped by to_mm, so the signs are inverted relative to
                # what geo.contours reports in image space
                "polarity": polar,
                "area": round(a, 5),
            })
        layers[name] = polys
        stats[name] = {
            "despiked": bool(rep_txt),
            "_mask": mask,   # 仅供后处理，写 JSON 前删除
            "rings": len(polys),
            "vertices": int(sum(len(p["pts"]) for p in polys)),
            "dark": sum(1 for p in polys if p["polarity"] == "D"),
            "clear": sum(1 for p in polys if p["polarity"] == "C"),
            "dropped_small": dropped_small,
            "area_mm2": round(sum(abs(p["area"]) for p in polys if p["polarity"] == "D")
                              - sum(abs(p["area"]) for p in polys if p["polarity"] == "C"), 3),
        }

    # ---- enforce GTS subset-of GTL on the FINAL polygons ----------------
    # Raster insetting cannot bound polygon simplification drift: Taubin and
    # Douglas-Peucker each push the boundary outwards, so 19 px of soldermask
    # opening ended up over bare laminate across 17 spots. Re-establish the
    # containment against the finished copper outline instead.
    if layers.get("GTL") and layers.get("GTS"):
        _H, _W = board.shape
        # Rasterise with the DFM gate's OWN rasteriser, in the same pixel frame
        # as to_mm.  s6 audits the emitted Gerbers with gerber.rasterize(), whose
        # scanlines sample pixel CENTRES; geo.contours()/to_mm() work on pixel
        # CORNERS. PIL's polygon fill sits between the two, so every opening
        # came back 1 px thinner per side than the Gerber really is (s6 read
        # 0.112 mm where the PIL raster said 0.050 mm) -- the loop was chasing
        # a phantom. The origin offset below puts gerber.rasterize's centres
        # exactly on to_mm's corners, so this in-memory raster is the same mask
        # s6 will compute from art.gts (verified on this board: IoU 0.99999,
        # 7 px of difference).
        _Hb = int(round(H_MM * px))         # art.gts raster height (board frame)
        _gx = -bx0 / px                     # mm x of image col bx0.5 is 0.5/px
        _gy = (by0 + _Hb - _H) / px         # gb row y = oy + (H - 0.5 - row)/px

        def _rasterise(_polys):
            # Gerber LPD/LPC is sequential: a later polygon paints over an
            # earlier one. Clear rings MUST be drawn (as holes) -- skipping
            # them fills copper cut-outs and makes the mask opening spill into
            # them (measured: violation 19 px -> 141 px). `_order` is what makes
            # gerber.rasterize replay the list sequentially instead of taking
            # the even-odd union of all dark rings.
            _doc = {
                "size_mm": [W_MM, H_MM],
                "regions": [{"poly": _p["pts"], "polarity": _p["polarity"],
                             "_order": _i} for _i, _p in enumerate(_polys)],
            }
            return gb.rasterize(_doc, px, origin_mm=(_gx, _gy),
                                shape=(_H, _W))

        _hat = _rasterise(layers["GTL"])
        _gts_poly = _rasterise(layers["GTS"])
        _viol = int((_gts_poly & ~_hat).sum())
        # Re-tracing reintroduces up to `tol` of outward drift, so the clip
        # outline is inset by that plus half a pixel of raster quantisation.
        # Keep this margin TIGHT: it is subtracted from both sides of every
        # opening, so a 2 px margin took a 0.15 mm ring down to 0.10 mm and put
        # the bottom soldermask below the fab minimum. 1.0 px covers DP drift
        # (0.5) + quantisation (0.5); containment is then verified on the
        # finished polygons below rather than assumed.
        _hat_safe = geo.erode(_hat, tol_px + 0.5)

        def _retrace(_src):
            _rings = rings_with_polarity(_src, tol_px, smooth_iters)
            _out = []
            _drop = 0
            for _r in _rings:
                _mm = to_mm(_r)
                if len(_mm) < 4:
                    continue
                _a = shoelace(_mm)
                if abs(_a) < 1e-6:
                    continue
                if abs(_a) < min_area_mm2:
                    _drop += 1
                    continue
                _out.append({
                    "pts": [[round(float(x), 5), round(float(y), 5)]
                            for x, y in _mm],
                    "polarity": "D" if _a < 0 else "C",
                    "area": round(_a, 5),
                })
            return _out, _drop

        _polys2, _dropped2 = _retrace(_gts_poly & _hat_safe)
        # Close the loop the gates actually check. s3 used to measure the width
        # of the RASTER before simplified polygons existed, so a thin ring could
        # report 0.141 mm here and still reach the Gerber at 0.112 mm: DP
        # simplification of a 2-ring, 37-vertex opening is destructive. Measure
        # the finished polygons instead and feed the shortfall back in, while
        # also verifying the containment the gate checks (opening over copper).
        _margin = tol_px + 0.5
        # s3 rasterises with gerber.rasterize() in to_mm's frame now, i.e. the
        # exact same rasteriser and sampling s6 uses, so the old "PIL vs Gerber
        # disagree by ~1 px" allowance is no longer needed to explain a gap.
        # Keep one pixel of margin anyway: the in-memory polygons and the
        # written Gerber differ by coordinate rounding (7 px on this board).
        _hat_check = geo.erode(_hat, 1.0)
        # Clip losses are paid twice per opening (both edges), so aim a little
        # above the fab minimum: targeting it exactly left bottom.gbs at
        # 0.112 mm against a 0.127 mm requirement.
        _aim = _min_mm * 1.06
        _prev_w = -1.0
        for _round in range(8):
            _ras = _rasterise(_polys2)
            if not _ras.any():
                break
            # SAME gauge as s6_dfm's width.maskopen gate: narrowest connected
            # component. The median-of-EDT reading that used to live here
            # reported 0.292 mm for a layer the gate measured at 0.112 mm, which
            # is why this loop declared victory while the gate stayed red.
            _w_mm, _w_n = geo.narrowest_per_component(_ras, px)
            _w_mm = 0.0 if _w_mm is None else _w_mm
            _over = int((_ras & ~_hat_check).sum())
            _wide_ok = _w_mm >= _aim
            if _wide_ok and _over == 0:
                break
            if not _wide_ok:
                if _w_mm <= _prev_w + 1e-6:
                    print(f"  GTS width stalled at {_w_mm:.3f} mm: clipped by "
                          f"copper containment, cannot reach {_aim:.3f} mm")
                    break
                _prev_w = _w_mm
                _w_all, _lab, _n = geo.component_widths(_ras, px)
                _thin = np.isin(_lab, np.flatnonzero(_w_all < _aim) + 1)
                _need_half = (_aim - _w_mm) * 0.5 * px
                # geo.dilate uses integer morphology, so a radius below 1 px is
                # a no-op -- asking for 0.5 px stalled this loop at 0.112 mm
                # forever. Round the request up to a full pixel and log both
                # numbers, so a silent no-op cannot happen again.
                _need_px = max(1.0, float(np.ceil(_need_half)))
                print(f"  GTS narrowest {_w_mm:.3f} mm < aim {_aim:.3f} mm "
                      f"({int((_w_all < _aim).sum())}/{_n} comps); need "
                      f"{_need_half:.2f} px -> round up {_need_px:.0f} px")
                # Grow ONLY the sub-aim components. A whole-layer dilate by
                # 1.5 px would fatten all 121 openings and gold IoU is measured
                # against the source artwork (floor 0.82), so the failure is
                # repaired where it is, not smeared over the layer.
                _polys2, _dropped2 = _retrace(
                    (_ras | geo.dilate(_thin, _need_px)) & _hat_safe)
            else:
                # Width is fine but the re-trace drifted outside the copper:
                # tighten the margin rather than accept bare laminate.
                _margin += 0.5
                _polys2, _dropped2 = _retrace(_ras & geo.erode(_hat, _margin))
        layers["GTS"] = _polys2
        _ras_fin = _rasterise(_polys2)
        _w_fin, _n_fin = (geo.narrowest_per_component(_ras_fin, px)
                          if _ras_fin.any() else (0.0, 0))
        _w_fin = 0.0 if _w_fin is None else _w_fin
        stats["GTS"].update({
            "rings": len(_polys2),
            "vertices": int(sum(len(p["pts"]) for p in _polys2)),
            "dark": sum(1 for p in _polys2 if p["polarity"] == "D"),
            "clear": sum(1 for p in _polys2 if p["polarity"] == "C"),
            "dropped_small": _dropped2,
            "area_mm2": round(
                sum(abs(p["area"]) for p in _polys2 if p["polarity"] == "D")
                - sum(abs(p["area"]) for p in _polys2 if p["polarity"] == "C"), 3),
            "clip_to_copper_px": _viol,
            "final_width_mm": round(_w_fin, 4),
        })
        print(f"  GTS clipped to finished GTL outline: removed {_viol} px; "
              f"narrowest width over {_n_fin} comp(s) {_w_fin:.3f} mm "
              f"({'ok' if _w_fin >= _min_mm else 'STILL THIN'}, "
              f"min {_min_mm})")

    for _k in list(stats):
        stats[_k].pop("_mask", None)

    # empty layers still have to exist as valid files
    layers["GBS"] = []
    layers["GBO"] = []
    stats["GBS"] = stats["GBO"] = {"rings": 0, "vertices": 0, "dark": 0, "clear": 0}

    # ---- hanging ring ------------------------------------------------
    # The ring's see-through middle is a cutout in GKO (S2 already punched it
    # out of the board mask), so it travels with the profile layer as a clear
    # region -- there is no drill hole to emit on this board.
    lan = rep.get("lanyard")
    if lan and not lan.get("enabled", True):
        lan = None
    holes = []

    doc = {
        "size_mm": [round(W_MM, 5), round(H_MM, 5)],
        # s2 pads the canvas so `board = dilate(art, board_margin_mm)` is not
        # clamped by the array border (that clamp is what put copper 1 px from
        # the milled edge). Two frames therefore exist:
        #   origin_px        - DESIGN frame (un-padded). This is what a design
        #                      pixel index means, so s5_preview maps millimetres
        #                      back through it to the classmap. Subtract the pad.
        #   origin_px_masks  - the padded canvas the s2_msks.npz layers live on.
        "origin_px": [bx0 - _pad_px, by0 - _pad_px],
        "origin_px_masks": [bx0, by0],
        "board_pad_px": int(_pad_px),
        "px_per_mm": px,
        "layers": layers,
        "holes": holes,
        # The fab edge rule, what was actually enforced after the safety margin,
        # and — per layer — the trim it cost. Kept in the geometry document so a
        # reader can tell "nothing had to be clipped" from "a strip was cut off".
        "edge_clearance": edge_stats,
        "lanyard": None if lan is None else {
            "center_mm": [round((lan["cx"] + 0.5 - bx0) / px, 4),
                          round(H_MM - (lan["cy"] + 0.5 - by0) / px, 4)],
            "cut_dia_mm": lan["cut_dia_mm"],
            "wall_mm": lan["wall_mm"],
        },
        "stats": stats,
    }
    json.dump(doc, open(os.path.join(work, pfx + "s3_geo.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1, sort_keys=True)

    print(f"S3=PASS size={W_MM:.3f}x{H_MM:.3f}mm "
          f"smooth={smooth_iters} tol_px={tol_px:.3f} " +
          " ".join(f"{k}={v['rings']}r/{v['vertices']}v" for k, v in stats.items())
          + " edge(mm)=" +
          ",".join(f"{k}:{v['min_edge_after_mm']}" for k, v in _edge_rec.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
