# -*- coding: utf-8 -*-
"""S6 - the DFM gate. Every acceptance criterion, measured on the emitted data.

Design principles, learned the hard way on this board:

  * Measure the FILES, not the plan. Every check re-parses the Gerbers that
    were written and re-rasterises them. s3_geo.json is only cross-referenced.
  * Measure at a higher resolution than the design grid. At 20 px/mm one pixel
    is 0.05 mm, so a 0.127 mm rule cannot be resolved and a 4 px stroke reads
    as 0.10 mm (percentile) or 0.20 mm (ridge) depending on the estimator --
    both artefacts. The gate rasterises at `dfm_px_per_mm` (40) instead.
  * Stroke width per feature = 2 * max(distance-to-edge) inside that feature.
    Taking a low percentile of the distance field measures the anti-aliased rim
    of every stroke, not the stroke.

A gate has THREE states, not two: PASS, FAIL, and DECLARED-ABSENT. The third
one exists because "this board is deliberately not supposed to have feature X"
is a legal design state, and it has to stay distinguishable from both "X is
fine" and "X is missing". A DECLARED-ABSENT gate stays in the denominator (it
is still one of the criteria) but is never counted as passing -- see `counts`
in the emitted document. Nothing is ever silently dropped from the gate table.

Exit codes: 0 every applicable gate passed / 1 a gate failed / 2 could not
measure. Exit 1 and exit 2 are different answers and must not be conflated:
a crash is "unknown", never "failed".
"""
import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import geo  # noqa: E402
import gerber as gb  # noqa: E402

PASS, FAIL = "PASS", "FAIL"
# Third state: the criterion does not apply because nothing was requested.
# It is NOT a pass and it is NOT a fail -- collapsing it into either one is the
# failure mode this state exists to prevent ("a declared absence" and "a
# silent absence" must not look the same downstream).
SKIP = "DECLARED-ABSENT"

# Gates decided so far, at module scope so the __main__ crash guard can still
# write a partial document instead of dying with nothing on disk.
_GATES = []


def per_component_width(mask, px_per_mm):
    """Narrowest feature width, in mm, measured per connected component.

    For each component take its largest interior distance (= half the widest
    point) -- a stroke that is 0.20 mm wide everywhere reports 0.20 mm, while a
    component that is fat at one end and needle-thin at the other reports the
    fat end, so this is paired with the opening test below.

    The implementation lives in geo.narrowest_per_component on purpose: s3_art
    (the optimiser) calls the very same function when it decides that a mask
    opening is wide enough. One gauge, two consumers -- that is what stops the
    optimiser and the auditor from quoting different numbers for one layer.
    """
    return geo.narrowest_per_component(mask, px_per_mm)


def opening_survives(mask, min_mm, px_per_mm):
    """True if no feature is thinner than min_mm anywhere along its length.

    Morphological opening at r = min_mm/2 deletes every structure thinner than
    min_mm. The test is "did any feature disappear", NOT "did the component
    count stay the same": eroding first can split one barbell-shaped component
    into two, which *raises* the count even though nothing was lost. Counting
    how many original components have no surviving overlap is well defined.
    """
    r = min_mm * 0.5 * px_per_mm
    lab0, n0 = geo.label(mask, 8)
    opened = geo.open_(mask, r)
    if n0 == 0:
        return True, {"components": 0, "vanished": 0}
    survivors = np.unique(lab0[opened])
    vanished = int(n0 - np.count_nonzero(survivors[survivors > 0]))
    a0, a1 = int(mask.sum()), int(opened.sum())
    ok = vanished == 0 and a1 >= a0 * 0.985
    return ok, {"components": [int(n0)], "vanished": vanished,
                "area": [a0, a1]}


def gap_survives(mask, min_mm, px_per_mm):
    """True if no two copper features are closer than min_mm.

    A distance-field minimum is the wrong estimator here: every background
    pixel touching copper is 1 px from copper by definition, so `dt.min()`
    always reports ~2 px and flagged 280k pixels on a healthy layer. The
    well-defined test is the mirror of the width test -- closing at r =
    min_mm/2 bridges every two features closer than min_mm, so if the
    component count drops, a sub-minimum gap exists.
    """
    r = min_mm * 0.5 * px_per_mm
    lab0, n0 = geo.label(mask, 8)
    if n0 <= 1:
        return True, {"components": [int(n0), int(n0)], "bridged": 0}
    closed = geo.close(mask, r)
    lab1, n1 = geo.label(closed, 8)
    ok = n1 >= n0
    return ok, {"components": [int(n0), int(n1)], "bridged": int(max(0, n0 - n1))}


def edge_record(name, d_px, px_per_mm, edge_min_mm):
    """One `edge.*` gate record from a distance measured in PIXELS.

    Split out of `edge_clearance` so each of the two ways this criterion used to
    report a pass it never earned can be pinned by its own test:

      * PIXELS COMPARED TO MILLIMETRES. `geo.edt()` returns distances in pixels.
        The rule (`rules.edge_clear_mm`) is in millimetres. The old code compared
        them directly, which loosened the criterion by `px_per_mm` (40x here) and
        printed a pixel count under a "mm" label -- a board with 0.025 mm of
        clearance read as "7.211 mm (>= 0.25), PASS".
      * THE NO-BOUNDARY SENTINEL READ AS A DISTANCE. `geo.edt()` returns
        sqrt(_INF) == 1e9 when the mask has no False pixel at all, i.e. when it
        has no edge to measure against. 1e9 >= 0.25 is always true, so the gate
        PASSed without measuring. Unknown must never read as pass: this is a
        FAIL whose detail says plainly that nothing was measured.
    """
    if geo.edt_is_sentinel(d_px):
        return {"gate": f"edge.{name}", "state": FAIL, "measured": False,
                "value_mm": None,
                "detail": ("board mask has no boundary pixel (GKO covers the whole "
                           "raster): edge clearance NOT measured -- geo.edt() returned "
                           "its 1e9 no-boundary sentinel, not a pass")}
    d = float(d_px) / float(px_per_mm)
    return {"gate": f"edge.{name}",
            "state": PASS if d >= float(edge_min_mm) - 1e-6 else FAIL,
            "measured": True, "value_mm": d,
            "detail": f"min distance to board edge {d:.3f} mm (>= {edge_min_mm})"}


def edge_clearance(gko, layers, px_per_mm, edge_min_mm):
    """`edge_record` for every layer, after making the board edge measurable.

    `geo.edt(mask)` measures the distance to the nearest False pixel. A board
    mask that covers its whole working array has none -- that is exactly what a
    board looks like when `board = dilate(art, board_margin)` is clamped by the
    array border, i.e. art and board both run into the crop -- so edt() returns
    the sentinel and the old gate compared the sentinel to the rule.

    One empty pixel of padding gives the mask the boundary it physically has.
    For artwork touching the milled outline that 1 px IS the true clearance
    (1/px_per_mm mm, 0.025 mm at 40 px/mm), so the padding manufactures no
    tolerance; for a board whose raster already contains background the ring
    lands outside every measured pixel and changes nothing.
    """
    gko = np.asarray(gko, dtype=bool)
    px = float(px_per_mm)
    padded = np.pad(gko, 1, mode="constant", constant_values=False)
    d_px = geo.edt(padded)[1:-1, 1:-1]      # same shape as gko, distances in PIXELS
    out = []
    for name, mask in layers:
        sel = np.asarray(mask, dtype=bool) & gko
        if not sel.any():
            out.append({"gate": f"edge.{name}", "state": PASS, "measured": False,
                        "value_mm": None,
                        "detail": "empty layer, nothing to clear"})
            continue
        out.append(edge_record(name, float(d_px[sel].min()), px, edge_min_mm))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    args = ap.parse_args()
    cfg = json.load(open(args.config, "r", encoding="utf-8"))

    work = os.path.join("pcb-art", "work")
    gdir = os.path.join("pcb-art", "out", "gerber")
    rules = cfg["rules"]
    px = float(cfg.get("dfm_px_per_mm", 40))
    min_feat = float(rules["min_feature_mm"])
    edge_min = float(rules["edge_clear_mm"])
    silk_to_mask = float(rules["silk_to_mask_mm"])
    silk_min = float(rules["silk_min_mm"])
    min_area = float(rules["min_area_mm2"])

    geo_doc = json.load(open(os.path.join(work, "s3_geo.json"), "r", encoding="utf-8"))
    W_MM, H_MM = (float(v) for v in geo_doc["size_mm"])

    gates = []
    facts = {}
    _GATES.clear()

    def gate(name, ok, detail, state=None):
        """Record one criterion. `state` overrides PASS/FAIL (used by SKIP)."""
        rec = {"gate": name, "state": (PASS if ok else FAIL) if state is None else state,
               "detail": detail}
        gates.append(rec)
        _GATES.append(rec)
        return ok

    # ---------- 1. read the fabrication data back off disk ---------------
    files = {"GKO": "art.gko", "GTL": "art.gtl", "GTS": "art.gts", "GTO": "art.gto",
             "GBL": "art.gbl", "GBS": "art.gbs", "GBO": "art.gbo"}
    rasters = {}
    broken = []
    for k, fn in files.items():
        p = os.path.join(gdir, fn)
        if not os.path.exists(p):
            broken.append(f"{fn}: missing")
            continue
        try:
            rasters[k] = gb.rasterize(gb.parse(p), px)
        except Exception as e:  # noqa: BLE001
            broken.append(f"{fn}: {e}")
    if broken:
        print("S6=FAIL unreadable layers " + "; ".join(broken), file=sys.stderr)
        return 2

    gko, gtl, gts, gto, gbl = (rasters[k] for k in ("GKO", "GTL", "GTS", "GTO", "GBL"))

    # ---------- 2. board frame ------------------------------------------
    lab, ncomp = geo.label(gko, 8)
    filled = geo.fill_holes(gko)
    holes_px = int((filled & ~gko).sum())
    ys, xs = np.where(gko)
    bb = (int(xs.min()) / px, int(ys.min()) / px,
          (int(xs.max()) + 1) / px, (int(ys.max()) + 1) / px)

    # ---------- hanging-hole intent: absence is a STATE, not a broken field --
    # `dict.get(k, default)` substitutes the default ONLY when the key is
    # ABSENT. s3_art writes the key with an explicit JSON null when s2 found no
    # ring, so `geo_doc.get("lanyard", {})` returns None -- the default never
    # fires -- and the very next `.get` raised AttributeError. That turned a
    # legal "this artwork has no hanging hole" into a crash, i.e. into *no
    # verdict at all*, which is the one failure shape this project cannot
    # tolerate: unknown must be visible, and must stay distinct from "failed".
    # Normalise the on-disk shapes here; decide the *intent* separately, below.
    lan_cfg = cfg.get("lanyard") or {}
    _geo_lanyard = ("missing" if "lanyard" not in geo_doc
                    else "null" if geo_doc["lanyard"] is None
                    else "present")
    lan = geo_doc["lanyard"] if _geo_lanyard == "present" else {}
    if not isinstance(lan, dict):      # present but not an object: still no crash
        _geo_lanyard, lan = "malformed", {}
    # A board may be DECLARED pendant-less: `lanyard.enabled = false` in the
    # config means the hanging hole was never wanted, so the two ring criteria
    # become not-applicable instead of pass/fail. Deliberately NOT inferred from
    # s2_report.json's own `"enabled": false` -- that is the *measurement* "I
    # found no ring", and promoting a measurement to a declaration would make
    # this gate unfalsifiable (always true), which is exactly the silent-miss
    # failure mode the project forbids.
    lan_declared_absent = not bool(lan_cfg.get("enabled", True))
    cut_dia = float(lan.get("cut_dia_mm", 0.0))
    cut_area_expect = np.pi * (cut_dia / 2.0) ** 2
    cut_area_got = holes_px / (px * px)
    facts["board"] = {
        "size_mm": [round(W_MM, 3), round(H_MM, 3)],
        "material_components": int(ncomp),
        "cutout_px": holes_px,
        "cutout_area_mm2": round(cut_area_got, 3),
        "cutout_expected_mm2": round(float(cut_area_expect), 3),
        "bbox_mm": [round(v, 3) for v in bb],
        "area_mm2": round(float(gko.sum()) / px ** 2, 2),
    }
    # exactly one piece of board material, and exactly one internal cutout --
    # the hanging ring. Anything else means the silhouette is broken apart.
    gate("gko.one_piece", ncomp == 1, f"{ncomp} board piece(s) (must be 1)")
    # Three cases, three different answers -- and the answers must LOOK
    # different in the log, so a declared absence can never be mistaken for a
    # measured pass nor for a silent miss:
    #   a ring is declared in the geometry   -> compare the cutout area (PASS/FAIL)
    #   nothing requested and nothing there  -> DECLARED-ABSENT (not a pass)
    #   nothing there, nothing declared      -> FAIL (silent miss)
    if cut_area_expect > 0:
        _ring_ok = abs(cut_area_got - cut_area_expect) < 0.15 * cut_area_expect
        _ring_state = None                       # PASS/FAIL from the measurement
        _ring_detail = (f"cutout {cut_area_got:.2f} mm^2 vs ring "
                        f"{cut_area_expect:.2f} mm^2")
    elif lan_declared_absent and holes_px == 0:
        _ring_ok, _ring_state = True, SKIP
        _ring_detail = ("0 internal cutout requested (declared: "
                        "lanyard.enabled=false) and 0 px of cutout in GKO: "
                        "not-applicable, NOT a measured pass")
    elif lan_declared_absent:
        _ring_ok, _ring_state = False, FAIL
        _ring_detail = (f"lanyard.enabled=false declares no hanging hole, but "
                        f"GKO has {cut_area_got:.2f} mm^2 of internal cutout: "
                        "declaration and file disagree")
    else:
        _ring_ok, _ring_state = False, FAIL
        _ring_detail = (f"no ring cutout in s3_geo.json (lanyard={_geo_lanyard}) "
                        "and lanyard.enabled is not declared false: a missing "
                        "hole with no declaration is not a declared absence")
    gate("gko.cutout_is_ring", _ring_ok, _ring_detail, state=_ring_state)
    gate("gko.size", W_MM <= 100.0 and H_MM <= 100.0,
         f"{W_MM:.2f} x {H_MM:.2f} mm (fab tier is <=100x100)")
    gate("gko.frame", abs(bb[0]) < 0.06 and abs(bb[1]) < 0.06 and
         abs(bb[2] - W_MM) < 0.06 and abs(bb[3] - H_MM) < 0.06,
         f"bbox {facts['board']['bbox_mm']} vs frame {(0.0, 0.0, round(W_MM, 3), round(H_MM, 3))}")

    # ---------- 3. edge clearance ---------------------------------------
    # Two bugs made these three gates green without measuring anything; both are
    # fixed in edge_clearance()/edge_record() (see their docstrings): the
    # no-boundary sentinel from geo.edt() was compared to the rule and PASSed,
    # and the distance was in PIXELS while the rule is in MILLIMETRES. The
    # record below says which edge this board was measured against, so a reader
    # can tell "the raster had a real edge" from "a 1 px ring had to supply it".
    facts["edge_boundary"] = ("raster" if geo.has_boundary_pixels(gko)
                              else "reconstructed-1px-pad")
    for _rec in edge_clearance(gko, [("copper", gtl), ("maskopen", gts), ("silk", gto)],
                               px, edge_min):
        if _rec["value_mm"] is not None:
            facts[f"edge_{_rec['gate'].split('.', 1)[1]}_mm"] = round(_rec["value_mm"], 4)
        gate(_rec["gate"], _rec["state"] == PASS, _rec["detail"])

    # ---------- 4. minimum feature geometry -----------------------------
    for name, mask, lim in [("copper", gtl, min_feat), ("maskopen", gts, min_feat),
                            ("silk", gto, silk_min)]:
        if not mask.any():
            continue
        w, n = per_component_width(mask, px)
        ok_open, detail = opening_survives(mask, lim, px)
        facts[f"width_{name}_mm"] = round(w, 4)
        facts[f"width_{name}_components"] = n
        gate(f"width.{name}", w >= lim - 1e-6 and ok_open,
             f"narrowest feature {w:.3f} mm over {n} component(s) (>= {lim}); "
             f"opening {detail['components']} comps {detail['area'][0]}->{detail['area'][1]} px")

    # copper-to-copper clearance
    if gtl.any():
        ok_gap, gdetail = gap_survives(gtl, min_feat, px)
        facts["gap_copper"] = gdetail
        gate("gap.copper", ok_gap,
             f"closing at {min_feat/2:.3f} mm: {gdetail['components'][0]} -> "
             f"{gdetail['components'][1]} component(s), {gdetail['bridged']} bridged")

    # silk must not print on an exposed opening
    if gto.any() and gts.any():
        d = float(geo.edt_outside(gts)[gto].min()) / px
        facts["silk_to_mask_mm"] = round(d, 4)
        gate("silk.to_mask", d >= silk_to_mask - 1e-6,
             f"min silk-to-mask-opening {d:.3f} mm (>= {silk_to_mask})")

    # ---------- 5. gold line work integrity -----------------------------
    gold = gts & gtl
    glab, gn = geo.label(gold, 8)
    areas = np.bincount(glab.ravel())[1:] / px ** 2
    frag = areas[areas < min_area]
    facts["gold"] = {
        "components": int(gn),
        "area_mm2": round(float(gold.sum()) / px ** 2, 2),
        "fragments_below_min": int(frag.size),
        "smallest_mm2": round(float(areas.min()), 5) if areas.size else 0.0,
    }
    gate("gold.fragments", frag.size == 0,
         f"{gn} component(s), smallest {facts['gold']['smallest_mm2']} mm^2 "
         f"(min {min_area}), {frag.size} below")
    exposed_bare = int((gts & ~gtl & gko).sum())
    facts["gold_bare_exposed_px"] = exposed_bare
    gate("gold.on_copper", exposed_bare == 0,
         f"{exposed_bare} px of mask opening without copper under it")

    # ---------- 6. hanging ring -----------------------------------------
    # The ring is a real cutout in GKO, not a drill: the drawing shows the
    # middle of the loop as see-through, so the board has to actually be open
    # there. Check the wall, and check the cutout did not eat the gold loop.
    #
    # Wall must be measured RADIALLY. `geo.edt(gko)` is distance to the nearest
    # board edge, and the cutout edge is a board edge, so sampling the distance
    # field next to the cutout returns ~1 px no matter how thick the ring is --
    # that mistake reported a 0.025 mm wall on a 1.2 mm ring.
    if cut_dia > 0:
        cx = float(lan["center_mm"][0]) * px
        cy = (H_MM - float(lan["center_mm"][1])) * px
        r_cut = cut_dia * 0.5 * px
        Hh, Ww = gko.shape
        yy, xx = np.mgrid[0:Hh, 0:Ww]
        disc = ((xx - cx) ** 2 + (yy - cy) ** 2) <= r_cut ** 2

        walls = []
        for k in range(720):
            ang = 2.0 * np.pi * k / 720.0
            dx, dy = np.cos(ang), np.sin(ang)
            rmax = None
            r = int(np.ceil(r_cut)) + 1
            limit = int(2.5 * r_cut) + 4
            while r < limit:
                x = int(round(cx + dx * r))
                y = int(round(cy + dy * r))
                if not (0 <= x < Ww and 0 <= y < Hh):
                    break
                if gko[y, x]:
                    rmax = r
                r += 1
            if rmax is not None and rmax > r_cut:
                walls.append(rmax - r_cut)
        wall = (min(walls) / px) if walls else 0.0
        cut_gold = int((disc & gold).sum())
        facts["lanyard"] = {"center_mm": lan["center_mm"], "cut_dia_mm": cut_dia,
                            "wall_mm": round(wall, 3), "gold_cut_px": cut_gold,
                            "rays_with_material": len(walls)}
        gate("lanyard", cut_gold == 0 and wall >= float(lan_cfg["min_wall_mm"]) - 1e-6
             and len(walls) > 360,
             f"hole {cut_dia}mm wall {wall:.3f}mm (>= {lan_cfg['min_wall_mm']}), "
             f"gold cut {cut_gold}px, {len(walls)}/720 rays with material")
        lan_status = "measured"
    elif lan_declared_absent:
        # Legal state, explicit answer: not-applicable. It must read differently
        # from both a measured pass and a silent miss -- that difference is the
        # whole point of the third state.
        lan_status = "declared-absent"
        gate("lanyard", True,
             "no hanging hole requested (declared: lanyard.enabled=false), so "
             "there is no ring wall to check: not-applicable, NOT a pass",
             state=SKIP)
    else:
        # The hole is absent on disk and nobody declared it unnecessary. That is
        # a red gate, reported as such (before this fix it was an AttributeError
        # -- i.e. no verdict at all).
        lan_status = "absent-undeclared"
        gate("lanyard", False,
             f"hanging-hole ring absent (s3_geo lanyard={_geo_lanyard}) and not "
             "declared unnecessary (lanyard.enabled is not false): a missing "
             "hole with no declaration is not a declared absence")

    # ---------- 7. layer completeness -----------------------------------
    gate("layers.present", all(rasters[k].sum() > 0 for k in ("GKO", "GTL", "GTS", "GTO")),
         "GKO/GTL/GTS/GTO all non-empty")
    gate("backcopper", gbl.sum() > 0, f"GBL solid pour {int(gbl.sum())} px")

    # ---------- 8. tonal dither gradation (declared mode only) -----------
    # 这一门补的是一个**覆盖盲区**：上面 17 门里没有任何一条在量「抖动是否
    # 真的产生了层次」。格够大而档数太少（例如 levels=2，或量化把整块画面压成
    # 一档）时，画面是平的，17 门却全绿 —— 「判据全绿而画面全平」正是本仓库
    # 铁律①要消灭的形态。
    #
    # 为什么只在 `imageMode == "tonal"` 时加这一门：非 tonal 板不该被这条判据
    # 约束，而把它做成常驻的 DECLARED-ABSENT 会让基线分母从 17 变成 18
    # （分母里一旦有 1 个 n/a，汇总行就再也打不出「17/17」）。分母不许因为
    # 「加了一条新检查」而变化 —— 那等于顺手把基线判据放宽一档。
    # 所以：**声明了连续调，这一门才成立；没声明，它根本不在门表里**。
    #
    # 意图读 config（`tonal.cell_mm` / `tonal.levels`，与 `lanyard.enabled` 同
    # 一条口径：意图只能由 config 声明），结论量**已发出的铜**（GTL∩GKO）：
    # 把板按声明的格边长切分、每格算铜占比、量化到 levels 档，数实际出现的
    # 档数。全铜平板只有 1 档；真抖动会让 1/3、2/3、1 这类档同时出现。
    if str(cfg.get("imageMode") or "") == "tonal":
        _tc = cfg.get("tonal") or {}
        _cell_mm = float(_tc.get("cell_mm", 0.32))
        _levels = max(2, int(_tc.get("levels", 4)))
        _cell_px = max(1, int(round(_cell_mm * px)))
        _cop = gtl & gko
        if not _cop.any():
            facts["tonal"] = {"mode": "tonal", "cell_mm": round(_cell_px / px, 4),
                              "levels_declared": int(_levels),
                              "copper_px_on_board": 0}
            gate("tonal.levels", False,
                 "imageMode=tonal declared, but the emitted GTL has 0 px of "
                 "copper on the board: no density gradation to measure")
        else:
            _yy, _xx = np.where(gko | _cop)
            _y0, _y1 = int(_yy.min()), int(_yy.max()) + 1
            _x0, _x1 = int(_xx.min()), int(_xx.max()) + 1
            _c = _cell_px
            _b = gko[_y0:_y1, _x0:_x1].astype(np.float32)
            _k = _cop[_y0:_y1, _x0:_x1].astype(np.float32)
            _h, _w = _b.shape
            _ny, _nx = int(np.ceil(_h / _c)), int(np.ceil(_w / _c))
            _pad = ((0, _ny * _c - _h), (0, _nx * _c - _w))
            _bc = np.pad(_b, _pad).reshape(_ny, _c, _nx, _c).sum(axis=(1, 3))
            _kc = np.pad(_k, _pad).reshape(_ny, _c, _nx, _c).sum(axis=(1, 3))
            _onboard = _bc > 0
            _frac = np.where(_onboard, _kc / np.maximum(_bc, 1.0), 0.0)[_onboard]
            _lvl = np.rint(_frac * (_levels - 1)).astype(int)
            _cnt = np.bincount(_lvl, minlength=_levels)[:_levels]
            _ncell = int(_frac.size)
            _share = [float(_cnt[i]) / max(_ncell, 1) for i in range(_levels)]
            # 「cells 数与板面积匹配」这条算术放在这里，是为了发现「声明格边长
            # 与实际抖动格差一个量级」这种不一致。容差取 0.5×–2×：板内格数
            # 恒为 area/cell² 再加一圈边界格，细长剪影会让边界格偏多，所以
            # 不能按 1.0× 卡死（那会把「剪影细」误判成「层次不对」）。
            _area_mm2 = float(gko.sum()) / px ** 2
            _expect_cells = _area_mm2 / (_cell_mm ** 2) if _cell_mm > 0 else 0.0
            _cell_ok = (0.5 * _expect_cells <= _ncell <= 2.0 * _expect_cells)
            # 一格 = cell_mm²。要求每个「档」覆盖板内格 ≥5%：轮廓混色的碎格
            # （格一半在板外）只会落在相邻档上，占比小，不会被算成一个层次。
            _mat = [i for i in range(_levels) if _share[i] >= 0.05]
            _feas = _cell_px >= 2.0 * min_feat * px
            facts["tonal"] = {
                "mode": "tonal",
                "cell_mm": round(_cell_px / px, 4),
                "cell_px": int(_cell_px),
                "levels_declared": int(_levels),
                "levels_material": int(len(_mat)),
                "level_share": [round(v, 4) for v in _share],
                "cells": int(_ncell),
                "cells_expected": round(float(_expect_cells), 1),
                "area_mm2": round(_area_mm2, 1),
                "cell_two_min_feature_ok": bool(_feas),
                "cell_min_mm": round(2.0 * min_feat, 4),
            }
            gate("tonal.levels", len(_mat) >= 3 and _cell_ok and _feas,
                 f"cell {_cell_px / px:.3f} mm (need >= {2 * min_feat:.3f} for a "
                 f"dot+gap), {len(_mat)}/{_levels} density level(s) each >= 5% of "
                 f"{_ncell} board cell(s) ({_expect_cells:.0f} expected), "
                 f"shares {[round(v, 3) for v in _share]}")

    # ---------- verdict -------------------------------------------------
    # The denominator is the gate table itself -- it is never trimmed. A
    # DECLARED-ABSENT gate stays inside it and is reported as its own count, so
    # "no feature requested" can neither inflate the pass count nor silently
    # shrink the number of criteria the board was held to.
    failed = [g for g in gates if g["state"] == FAIL]
    skipped = [g for g in gates if g["state"] == SKIP]
    passed = [g for g in gates if g["state"] == PASS]
    total = len(gates)
    lanyard_gate = next(g for g in gates if g["gate"] == "lanyard")
    out = {
        "verdict": PASS if not failed else FAIL,
        "exit": 0 if not failed else 1,
        "measured": True,
        "px_per_mm": px,
        "counts": {"total": total, "passed": len(passed),
                   "failed": len(failed), "not_applicable": len(skipped)},
        # Explicit state of the hanging-hole criterion, readable without having
        # to parse the gate table: "measured" | "declared-absent" |
        # "absent-undeclared".
        "lanyard": {
            "status": lan_status,
            "gate_state": lanyard_gate["state"],
            "detail": lanyard_gate["detail"],
            "geo_lanyard": _geo_lanyard,
            "config_enabled": bool(lan_cfg.get("enabled", True)),
            "declared_absent_in_config": lan_declared_absent,
            "measurement": facts.get("lanyard"),
        },
        "gates": gates,
        "facts": facts,
        "size_mm": [round(W_MM, 3), round(H_MM, 3)],
    }
    json.dump(out, open(os.path.join(work, "s6_dfm.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2, sort_keys=True)

    for g in gates:
        mark = {PASS: "ok  ", FAIL: "FAIL", SKIP: "n/a "}[g["state"]]
        print(f"  [{mark}] {g['gate']:18s} {g['detail']}")
    _na = (f", {len(skipped)} not-applicable (declared absent: "
           f"{', '.join(g['gate'] for g in skipped)})") if skipped else ""
    if failed:
        print(f"S6=FAIL {len(failed)}/{total} gates failed "
              f"({len(passed)} passed{_na})")
        return 1
    print(f"S6=PASS {len(passed)}/{total} gates{_na}")
    return 0


def _unmeasured(exc):
    """Write what is known when the gate cannot finish measuring.

    Exit 1 means "a criterion was measured and failed". A crash used to inherit
    that same code while writing no document at all -- so "not measured" looked
    like "measured and found wanting", and nothing downstream could tell the
    difference. Exit 2 is this file's documented "could not measure"; the
    partial gate list is still dumped so the failure says which criteria had
    already been decided before the abort.
    """
    work = os.path.join("pcb-art", "work")
    gates = list(_GATES)
    failed = [g for g in gates if g["state"] == FAIL]
    skipped = [g for g in gates if g["state"] == SKIP]
    doc = {
        "verdict": "UNMEASURED",
        "exit": 2,
        "measured": False,
        "error": f"{type(exc).__name__}: {exc}",
        "counts": {"total": len(gates), "passed": len(gates) - len(failed) - len(skipped),
                   "failed": len(failed), "not_applicable": len(skipped)},
        "gates_decided_before_abort": gates,
        "note": ("PARTIAL gate list: the run aborted before every criterion was "
                 "evaluated, so this is NOT a DFM verdict. Treat as unknown, "
                 "not as pass and not as fail."),
    }
    try:
        json.dump(doc, open(os.path.join(work, "s6_dfm.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=2, sort_keys=True)
    except OSError:
        pass


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException as _exc:  # noqa: BLE001 - a crash must still leave evidence
        import traceback
        traceback.print_exc()
        _unmeasured(_exc)
        print(f"S6=UNMEASURED {type(_exc).__name__}: {_exc}", file=sys.stderr)
        sys.exit(2)
