#!/usr/bin/env python3
"""Self-test for pcb-art/tools/gerber.py.  Exit code 0 means every check passed.

The expected masks are computed by independent reference code below (analytic
scanline fill / point-to-segment distance); nothing from the writer's internal
state is reused.  Run with:

    python pcb-art/tools/test_gerber.py
"""

import math
import os
import re
import sys
import tempfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from gerber import Gerber, parse, rasterize, save_excellon, parse_excellon  # noqa: E402

CHECKS = []


def check(name, condition, detail=""):
    ok = bool(condition)
    CHECKS.append((name, ok))
    if not ok:
        print("FAIL %s%s" % (name, (" :: " + detail) if detail else ""))
    return ok


# ---------------------------------------------------------------------------
# independent reference geometry (no gerber internals)
# ---------------------------------------------------------------------------

def _row_range(ymin, ymax, ytop, s, height):
    r0 = int(math.floor((ytop - ymax) / s))
    r1 = int(math.ceil((ytop - ymin) / s))
    if r1 < 0 or r0 > height - 1:
        return None
    return max(r0, 0), min(r1, height - 1)


def _col_range(xmin, xmax, s, width):
    c0 = int(math.floor(xmin / s - 0.5))
    c1 = int(math.ceil(xmax / s - 0.5))
    if c1 < 0 or c0 > width - 1:
        return None
    return max(c0, 0), min(c1, width - 1)


def ref_poly_fill(out, poly, ppm):
    """Even-odd scanline fill of one polygon, sampled at pixel centres."""
    height, width = out.shape
    s = 1.0 / ppm
    ytop = height * s
    pts = np.asarray(poly, dtype=np.float64)
    if pts.shape[0] < 3:
        return
    x0 = pts[:, 0]
    y0 = pts[:, 1]
    x1 = np.roll(x0, -1)
    y1 = np.roll(y0, -1)
    rows = _row_range(float(min(y0.min(), y1.min())),
                      float(max(y0.max(), y1.max())), ytop, s, height)
    if rows is None:
        return
    for row in range(rows[0], rows[1] + 1):
        y = ytop - (row + 0.5) * s
        crossings = []
        for index in range(pts.shape[0]):
            a0 = float(y0[index])
            a1 = float(y1[index])
            if a0 == a1:
                continue
            if (a0 <= y < a1) or (a1 <= y < a0):
                t = (y - a0) / (a1 - a0)
                crossings.append(float(x0[index]) + t * (float(x1[index]) - float(x0[index])))
        crossings.sort()
        for index in range(0, len(crossings) - 1, 2):
            start = max(int(math.ceil(crossings[index] / s - 0.5)), 0)
            end = min(int(math.ceil(crossings[index + 1] / s - 0.5)), width)
            if end > start:
                out[row, start:end] = True


def ref_stroke_fill(out, path, width_mm, ppm):
    """Round-capped capsule coverage: distance to segment <= width / 2."""
    height, width = out.shape
    s = 1.0 / ppm
    ytop = height * s
    radius = 0.5 * float(width_mm)
    pts = np.asarray(path, dtype=np.float64).reshape(-1, 2)
    if pts.shape[0] == 0 or radius <= 0.0:
        return
    if pts.shape[0] == 1:
        segments = [(pts[0, 0], pts[0, 1], pts[0, 0], pts[0, 1])]
    else:
        segments = [(pts[i, 0], pts[i, 1], pts[i + 1, 0], pts[i + 1, 1])
                    for i in range(pts.shape[0] - 1)]
    for x0, y0, x1, y1 in segments:
        cols = _col_range(min(x0, x1) - radius, max(x0, x1) + radius, s, width)
        rows = _row_range(min(y0, y1) - radius, max(y0, y1) + radius, ytop, s, height)
        if cols is None or rows is None:
            continue
        xs = (np.arange(cols[0], cols[1] + 1) + 0.5) * s
        ys = ytop - (np.arange(rows[0], rows[1] + 1) + 0.5) * s
        grid_x, grid_y = np.meshgrid(xs, ys)
        dx = x1 - x0
        dy = y1 - y0
        length2 = dx * dx + dy * dy
        if length2 <= 0.0:
            dist2 = (grid_x - x0) ** 2 + (grid_y - y0) ** 2
        else:
            t = ((grid_x - x0) * dx + (grid_y - y0) * dy) / length2
            np.clip(t, 0.0, 1.0, out=t)
            dist2 = (grid_x - (x0 + t * dx)) ** 2 + (grid_y - (y0 + t * dy)) ** 2
        out[rows[0]:rows[1] + 1, cols[0]:cols[1] + 1] |= (
            dist2 <= radius * radius * (1.0 + 1e-9) + 1e-12)


def ref_bbox(regions, strokes, flashes):
    xs = []
    ys = []
    for poly in regions:
        pts = np.asarray(poly, dtype=np.float64)
        xs += [float(pts[:, 0].min()), float(pts[:, 0].max())]
        ys += [float(pts[:, 1].min()), float(pts[:, 1].max())]
    for path, width_mm in strokes:
        pts = np.asarray(path, dtype=np.float64)
        radius = 0.5 * float(width_mm)
        xs += [float(pts[:, 0].min()) - radius, float(pts[:, 0].max()) + radius]
        ys += [float(pts[:, 1].min()) - radius, float(pts[:, 1].max()) + radius]
    for (x, y), dia in flashes:
        radius = 0.5 * float(dia)
        xs += [x - radius, x + radius]
        ys += [y - radius, y + radius]
    return min(xs), max(xs), min(ys), max(ys)


def mm_to_px(x_mm, y_mm, ppm, height):
    return int(round(height - 0.5 - y_mm * ppm)), int(round(x_mm * ppm - 0.5))


def read_text(path):
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()


def main():
    w_mm, h_mm, ppm = 100.0, 80.0, 50.0
    shape = (int(round(h_mm * ppm)), int(round(w_mm * ppm)))   # (4000, 5000)

    outer = np.array([(10, 10), (90, 10), (90, 70), (10, 70)], dtype=np.float64)
    outer_closed = np.vstack([outer, outer[0]])                 # writer must strip
    hole_center = (50.0, 40.0)
    hole_radius = 6.0
    angles = np.linspace(0.0, 2.0 * math.pi, 64, endpoint=False)
    hole_poly = np.stack([hole_center[0] + hole_radius * np.cos(angles),
                          hole_center[1] + hole_radius * np.sin(angles)], axis=1)
    path_015 = np.array([(12, 15), (40, 15), (60, 35)], dtype=np.float64)   # 45 deg leg
    path_025 = np.array([(12, 60), (12, 32), (52, 32)], dtype=np.float64)
    path_040 = np.array([(15, 76), (85, 76)], dtype=np.float64)
    flash_xy = (94.0, 20.0)
    flash_dia = 1.2

    with tempfile.TemporaryDirectory() as tmp:
        # ---- 1. round trip: write -> parse -> rasterize vs independent mask --
        gtl = os.path.join(tmp, "art.gtl")
        gerber = Gerber((w_mm, h_mm), "Copper,L1,Top")
        gerber.region(outer_closed)
        gerber.region(hole_poly, polarity="C")
        gerber.stroke(path_015, 0.15)
        gerber.stroke(path_025, 0.25)
        gerber.stroke(path_040, 0.40)
        gerber.flash(flash_xy, flash_dia)
        gerber.save(gtl)
        text = read_text(gtl)

        doc = parse(gtl)
        mask = rasterize(doc, ppm, shape=shape)

        expected = np.zeros(shape, dtype=bool)
        ref_poly_fill(expected, outer, ppm)
        ref_stroke_fill(expected, path_015, 0.15, ppm)
        ref_stroke_fill(expected, path_025, 0.25, ppm)
        ref_stroke_fill(expected, path_040, 0.40, ppm)
        ref_stroke_fill(expected, np.array([flash_xy], dtype=np.float64), flash_dia, ppm)
        hole_mask = np.zeros(shape, dtype=bool)
        ref_poly_fill(hole_mask, hole_poly, ppm)
        expected &= ~hole_mask

        intersection = int(np.count_nonzero(mask & expected))
        union = int(np.count_nonzero(mask | expected))
        iou = intersection / float(union) if union else 0.0
        check("roundtrip_iou_ge_0.995", iou >= 0.995, "iou=%.6f" % iou)
        print("METRIC roundtrip_iou=%.6f union_px=%d" % (iou, union))

        # ---- 2. bbox of parse() matches the constructed geometry -------------
        bx0, bx1, by0, by1 = ref_bbox(
            [outer, hole_poly],
            [(path_015, 0.15), (path_025, 0.25), (path_040, 0.40)],
            [(flash_xy, flash_dia)])
        check("bbox_xmin", abs(doc["xmin"] - bx0) < 1e-5, "%r vs %r" % (doc["xmin"], bx0))
        check("bbox_xmax", abs(doc["xmax"] - bx1) < 1e-5, "%r vs %r" % (doc["xmax"], bx1))
        check("bbox_ymin", abs(doc["ymin"] - by0) < 1e-5, "%r vs %r" % (doc["ymin"], by0))
        check("bbox_ymax", abs(doc["ymax"] - by1) < 1e-5, "%r vs %r" % (doc["ymax"], by1))
        check("file_function", doc["file_function"] == "Copper,L1,Top",
              repr(doc["file_function"]))

        # ---- 3. parsed structure: apertures, regions, flashes ----------------
        codes = sorted(doc["apertures"])
        check("aperture_codes_from_10", codes == [10, 11, 12, 13], str(codes))
        dias = [round(doc["apertures"][code], 9) for code in codes]
        check("aperture_diameters", dias == [0.15, 0.25, 0.40, 1.2], str(dias))
        check("region_count", len(doc["regions"]) == 2, str(len(doc["regions"])))
        polarities = sorted(entry["polarity"] for entry in doc["regions"])
        check("region_polarities", polarities == ["C", "D"], str(polarities))
        vertex_counts = sorted(entry["poly"].shape[0] for entry in doc["regions"])
        check("region_vertex_counts", vertex_counts == [4, 64], str(vertex_counts))
        check("stroke_count", len(doc["strokes"]) == 4, str(len(doc["strokes"])))
        widths = sorted(round(entry["width_mm"], 9) for entry in doc["strokes"])
        check("stroke_widths", widths == [0.15, 0.25, 0.40, 1.2], str(widths))
        flash_strokes = [entry for entry in doc["strokes"] if entry["path"].shape[0] == 1]
        check("flash_single_vertex",
              len(flash_strokes) == 1 and abs(flash_strokes[0]["width_mm"] - 1.2) < 1e-9)

        # ---- 4. %LPC*% really clears a hole ----------------------------------
        row, col = mm_to_px(hole_center[0], hole_center[1], ppm, shape[0])
        check("lpc_hole_center_false", not mask[row, col])
        row, col = mm_to_px(hole_center[0] + hole_radius + 1.5, hole_center[1], ppm, shape[0])
        check("lpc_hole_ring_true", mask[row, col])
        row, col = mm_to_px(hole_center[0], hole_center[1] + hole_radius + 1.5, ppm, shape[0])
        check("lpc_hole_ring_true_2", mask[row, col])
        first_g36 = text.index("G36*")
        lpc_at = text.index("%LPC*%")
        check("lpc_after_first_region", lpc_at > first_g36)
        check("lpc_before_cleared_region", text.find("G36*", lpc_at) > lpc_at)
        check("lpd_restored_after_clear", text.rindex("%LPD*%") > text.rindex("G37*"))
        check("header_lpd_present", text.count("%LPD*%") >= 2)

        # ---- 5. region is explicitly closed ----------------------------------
        # The test region is a 4-vertex rectangle: D02 start + 3 D01 edges +
        # 1 closing D01 back to the start. The closing segment is redundant for
        # a spec-conforming reader (G37 closes the contour) but it is what makes
        # tools that measure closure as "last D01 vs D02 start" accept the
        # outline -- pcb-auto's fabcheck does exactly that, and reported every
        # region of this board as an open outline before it was added.
        region_one = text[first_g36:text.index("G37*", first_g36)]
        check("region_one_move_op", region_one.count("D02*") == 1)
        check("region_one_draw_ops", region_one.count("D01*") == 4,
              str(region_one.count("D01*")))
        move_pt = re.findall(r"X(-?\d+)Y(-?\d+)D02\*", region_one)
        draw_pts = re.findall(r"X(-?\d+)Y(-?\d+)D01\*", region_one)
        check("region_one_closes_on_start", len(move_pt) == 1 and len(draw_pts) == 4
              and draw_pts[-1] == move_pt[0],
              str(move_pt) + " -> " + str(draw_pts))

        # ---- 6. 45 degree stroke has no rasterisation breaks ------------------
        diag_path = os.path.join(tmp, "diag.gtl")
        diag = Gerber((100.0, 100.0), "Copper,L1,Top")
        diag.stroke(np.array([(10.0, 10.0), (90.0, 90.0)], dtype=np.float64), 0.2)
        diag.save(diag_path)
        diag_mask = rasterize(parse(diag_path), 50.0, shape=(5000, 5000))
        breaks = 0
        for sample in range(200):
            t = sample / 199.0
            row, col = mm_to_px(10.0 + 80.0 * t, 10.0 + 80.0 * t, 50.0, 5000)
            if not (0 <= row < 5000 and 0 <= col < 5000 and diag_mask[row, col]):
                breaks += 1
        check("diag_45_no_breaks", breaks == 0, "breaks=%d" % breaks)
        check("diag_45_nonempty", int(np.count_nonzero(diag_mask)) > 0)
        print("METRIC diag45_sample_breaks=%d of 200" % breaks)

        # ---- 7. empty layer --------------------------------------------------
        empty_path = os.path.join(tmp, "empty.gtl")
        Gerber((100.0, 80.0), "Profile,NP").save(empty_path)
        empty_text = read_text(empty_path)
        check("empty_has_fs", "%FSLAX46Y46*%" in empty_text)
        check("empty_has_mm", "%MOMM*%" in empty_text)
        check("empty_has_m02", empty_text.rstrip().endswith("M02*"))
        empty_doc = parse(empty_path)
        check("empty_parse_no_geometry",
              not empty_doc["strokes"] and not empty_doc["regions"])
        check("empty_size_roundtrip",
              abs(empty_doc["size_mm"][0] - 100.0) < 1e-9
              and abs(empty_doc["size_mm"][1] - 80.0) < 1e-9,
              str(empty_doc["size_mm"]))
        empty_mask = rasterize(empty_doc, 10.0)
        check("empty_raster_all_false",
              empty_mask.shape == (800, 1000) and not empty_mask.any(),
              str(empty_mask.shape))

        # ---- 8. y-up art -> y-down image orientation -------------------------
        orient_path = os.path.join(tmp, "orient.gtl")
        orient = Gerber((10.0, 8.0), "Copper,L1,Top")
        orient.region(np.array([(0, 0), (4, 0), (4, 4), (0, 4)], dtype=np.float64))
        orient.save(orient_path)
        orient_mask = rasterize(parse(orient_path), 10.0, shape=(80, 100))
        check("orient_bottom_left_true", bool(orient_mask[79, 39]))
        check("orient_top_left_false", not bool(orient_mask[0, 0]))
        check("orient_bottom_right_false", not bool(orient_mask[79, 99]))
        check("orient_top_right_false", not bool(orient_mask[0, 99]))
        check("orient_pixel_count", int(orient_mask.sum()) == 1600,
              str(int(orient_mask.sum())))

        # ---- 9. default shape comes from the declared board size -------------
        full_path = os.path.join(tmp, "full.gtl")
        full = Gerber((10.0, 8.0), "Copper,L1,Top")
        full.region(np.array([(0, 0), (10, 0), (10, 8), (0, 8)], dtype=np.float64))
        full.save(full_path)
        full_doc = parse(full_path)
        check("declared_size_roundtrip",
              abs(full_doc["size_mm"][0] - 10.0) < 1e-9
              and abs(full_doc["size_mm"][1] - 8.0) < 1e-9,
              str(full_doc["size_mm"]))
        full_mask = rasterize(full_doc, 10.0)
        check("default_shape_from_size_mm", full_mask.shape == (80, 100),
              str(full_mask.shape))
        check("default_shape_all_true", bool(full_mask.all()))

        # ---- 9a. board size (not bbox) is what several layers align on -------
        check("roundtrip_board_size",
              abs(doc["size_mm"][0] - w_mm) < 1e-9
              and abs(doc["size_mm"][1] - h_mm) < 1e-9, str(doc["size_mm"]))
        board_mask = rasterize(doc, ppm)
        check("board_canvas_shape", board_mask.shape == shape, str(board_mask.shape))
        check("board_canvas_same_as_explicit",
              int(np.count_nonzero(board_mask)) == int(np.count_nonzero(mask)))

        # ---- 9b. origin_mm shifts the sampling window consistently -----------
        bbox_h = int(math.ceil((doc["ymax"] - doc["ymin"]) * ppm))
        bbox_w = int(math.ceil((doc["xmax"] - doc["xmin"]) * ppm))
        bbox_mask = rasterize(doc, ppm, origin_mm=(doc["xmin"], doc["ymin"]),
                              shape=(bbox_h, bbox_w))
        check("origin_mm_bbox_window",
              bbox_mask.shape == (bbox_h, bbox_w), str(bbox_mask.shape))
        check("origin_mm_shift_consistent",
              int(np.count_nonzero(bbox_mask)) == int(np.count_nonzero(mask)),
              "%d vs %d" % (int(np.count_nonzero(bbox_mask)),
                            int(np.count_nonzero(mask))))
        print("METRIC origin_window=%r same_pixels=%s"
              % (bbox_mask.shape,
                 int(np.count_nonzero(bbox_mask)) == int(np.count_nonzero(mask))))

        # ---- 9d. hand-built doc: even-odd across separate dark contours ------
        outer_ring = np.array([(0, 0), (20, 0), (20, 20), (0, 20)], dtype=np.float64)
        inner_ring = np.array([(5, 5), (15, 5), (15, 15), (5, 15)], dtype=np.float64)
        manual_doc = {
            "size_mm": (20.0, 20.0),
            "regions": [{"poly": outer_ring, "polarity": "D"},
                        {"poly": inner_ring, "polarity": "D"}],
            "strokes": [],
        }
        manual_mask = rasterize(manual_doc, 10.0)
        row, col = mm_to_px(10.0, 10.0, 10.0, manual_mask.shape[0])
        check("manual_evenodd_hole", not bool(manual_mask[row, col]))
        row, col = mm_to_px(10.0, 2.0, 10.0, manual_mask.shape[0])
        check("manual_evenodd_ring", bool(manual_mask[row, col]))

        # ---- 9c. file_function=None is a legal header ------------------------
        nocheck_path = os.path.join(tmp, "nofunc.gtl")
        Gerber((10.0, 10.0)).save(nocheck_path)
        nocheck_text = read_text(nocheck_path)
        check("no_file_function_line", "%TF.FileFunction" not in nocheck_text)
        check("no_file_function_parse",
              parse(nocheck_path)["file_function"] == "")

        # ---- 9e. nested rings replay in file order (s3/s4 pipeline shape) ----
        nested_path = os.path.join(tmp, "nested.gtl")
        nested = Gerber((30.0, 30.0), "Copper,L1,Top")
        nested.region(np.array([(0, 0), (30, 0), (30, 30), (0, 30)], float))
        nested.region(np.array([(5, 5), (25, 5), (25, 25), (5, 25)], float),
                      polarity="C")
        nested.region(np.array([(10, 10), (20, 10), (20, 20), (10, 20)], float))
        nested.save(nested_path)
        nested_mask = rasterize(parse(nested_path), 10.0)
        check("nested_outer_dark", bool(nested_mask[mm_to_px(2, 2, 10.0, 300)[0],
                                                      mm_to_px(2, 2, 10.0, 300)[1]]))
        check("nested_clear_ring",
              not bool(nested_mask[mm_to_px(7, 7, 10.0, 300)[0],
                                   mm_to_px(7, 7, 10.0, 300)[1]]))
        check("nested_island_dark", bool(nested_mask[mm_to_px(15, 15, 10.0, 300)[0],
                                                       mm_to_px(15, 15, 10.0, 300)[1]]))

        # ---- 9f. several layers share one canvas (s5_preview / s6_dfm) --------
        layer_shapes = []
        for index, function in enumerate(("Profile,NP", "Copper,L1,Top",
                                          "Soldermask,Top", "Legend,Top")):
            layer_path = os.path.join(tmp, "layer%d.gtl" % index)
            layer = Gerber((w_mm, h_mm), function)
            layer.region(np.array([(float(index), 1.0), (50.0, 1.0),
                                   (50.0, 20.0), (float(index), 20.0)], float))
            layer.save(layer_path)
            layer_shapes.append(rasterize(parse(layer_path), 24.0).shape)
        check("pipeline_layer_alignment", len(set(layer_shapes)) == 1,
              str(layer_shapes))
        check("pipeline_canvas_is_board", layer_shapes[0] == (1920, 2400),
              str(layer_shapes[0]))

        # ---- 10. identical line widths share one D code ----------------------
        reuse_path = os.path.join(tmp, "reuse.gtl")
        reuse = Gerber((10.0, 10.0), "Copper,L1,Top")
        reuse.stroke(np.array([(1, 1), (5, 1)], dtype=np.float64), 0.25)
        reuse.stroke(np.array([(1, 5), (5, 5)], dtype=np.float64), 0.25)
        reuse.save(reuse_path)
        reuse_text = read_text(reuse_path)
        check("reuse_d10_defined", "%ADD10C,0.250000*%" in reuse_text)
        check("reuse_no_d11", "%ADD11C" not in reuse_text)
        check("reuse_parse_one_aperture",
              len(parse(reuse_path)["apertures"]) == 1)

        # ---- 11. required header tokens and no date/time ---------------------
        check("text_has_fs", "%FSLAX46Y46*%" in text)
        check("text_has_mm", "%MOMM*%" in text)
        check("text_has_m02", text.rstrip().endswith("M02*"))
        check("text_has_g36_g37", "G36*" in text and "G37*" in text)
        check("text_has_file_function", "%TF.FileFunction,Copper,L1,Top*%" in text)
        check("text_no_date", re.search(r"\b(19|20)\d{2}[-/]\d{1,2}[-/]\d{1,2}\b", text) is None)
        check("text_no_time", re.search(r"\b\d{2}:\d{2}(:\d{2})?\b", text) is None)
        check("text_no_creation_date", "CreationDate" not in text)

        # ---- 12. byte-for-byte determinism ----------------------------------
        gtl_again = os.path.join(tmp, "art_again.gtl")
        gerber.save(gtl_again)
        with open(gtl, "rb") as handle:
            bytes_a = handle.read()
        with open(gtl_again, "rb") as handle:
            bytes_b = handle.read()
        check("deterministic_bytes", bytes_a == bytes_b)

        # ---- 13. parse tolerates CRLF, blank space, G04, unused apertures ----
        tolerant_text = text.replace(
            "%LPD*%\nG01*",
            "%LPD*%\n%ADD99C,0.500000*%\n%TF.SomeAttr,ignored,1*%\nG01*", 1)
        tolerant_text = tolerant_text.replace(
            "G01*", "G01*\nG04 pcb-art tolerant comment with spaces*", 1)
        tolerant_text = tolerant_text.replace("G36*", "   G36*   ")
        tolerant_text = tolerant_text.replace("\n", "\r\n")
        tolerant_path = os.path.join(tmp, "tolerant.gtl")
        with open(tolerant_path, "w", encoding="utf-8", newline="") as handle:
            handle.write(tolerant_text)
        tolerant_doc = parse(tolerant_path)
        check("tolerant_stroke_count",
              len(tolerant_doc["strokes"]) == len(doc["strokes"]))
        check("tolerant_region_count",
              len(tolerant_doc["regions"]) == len(doc["regions"]))
        check("tolerant_bbox_same",
              abs(tolerant_doc["xmin"] - doc["xmin"]) < 1e-6
              and abs(tolerant_doc["ymax"] - doc["ymax"]) < 1e-6)
        # The unused %ADD99% is a legal definition: it must be tolerated (and
        # may be listed in the aperture table) without affecting the artwork.
        check("tolerant_unused_aperture_parsed",
              99 in tolerant_doc["apertures"]
              and abs(tolerant_doc["apertures"][99] - 0.5) < 1e-9,
              str(sorted(tolerant_doc["apertures"])))

        # ---- 13b. parse a KiCad-flavoured file (TA/TO attributes, G54) -------
        kicad_src = "\n".join([
            "G04 #@! TF.FileFunction,Copper,L1,Top*",
            "%TF.GenerationSoftware,KiCad,Pcbnew,7.0.0*%",
            "%TF.FileFunction,Copper,L1,Top*%",
            "%TF.FilePolarity,Positive*%",
            "%FSLAX46Y46*%",
            "%MOMM*%",
            "G01*",
            "%LPD*%",
            "%TA.AperFunction,Conductor*%",
            "%ADD10C,0.200000*%",
            "G54D10*",
            "X1000000Y2000000D02*",
            "X1100000Y2000000D01*",
            "%TO.N,GND*%",
            "%TA.AperFunction,SMDPad,CuDef*%",
            "%ADD11C,0.500000*%",
            "D11*",
            "X2000000Y3000000D03*",
            "G36*",
            "X0Y0D02*",
            "X1000000Y0D01*",
            "X1000000Y1000000D01*",
            "G37*",
            "M02*",
            "",
        ])
        kicad_path = os.path.join(tmp, "kicad.gtl")
        with open(kicad_path, "w", encoding="utf-8", newline="") as handle:
            handle.write(kicad_src)
        kicad_doc = parse(kicad_path)
        check("kicad_file_function",
              kicad_doc["file_function"] == "Copper,L1,Top")
        check("kicad_object_counts",
              len(kicad_doc["strokes"]) == 2 and len(kicad_doc["regions"]) == 1,
              "%d/%d" % (len(kicad_doc["strokes"]), len(kicad_doc["regions"])))
        check("kicad_apertures", sorted(kicad_doc["apertures"]) == [10, 11])
        check("kicad_no_size_marker_falls_back_to_bbox",
              abs(kicad_doc["size_mm"][0] - 2.25) < 1e-9
              and abs(kicad_doc["size_mm"][1] - 3.25) < 1e-9,
              str(kicad_doc["size_mm"]))
        check("kicad_g54_select_works",
              abs(kicad_doc["strokes"][0]["width_mm"] - 0.2) < 1e-12)
        check("kicad_bbox",
              abs(kicad_doc["xmin"]) < 1e-9 and abs(kicad_doc["xmax"] - 2.25) < 1e-9
              and abs(kicad_doc["ymin"]) < 1e-9 and abs(kicad_doc["ymax"] - 3.25) < 1e-9,
              "%r %r %r %r" % (kicad_doc["xmin"], kicad_doc["xmax"],
                               kicad_doc["ymin"], kicad_doc["ymax"]))
        kicad_mask = rasterize(kicad_doc, 100.0, shape=(350, 250))
        check("kicad_rasterizes", int(np.count_nonzero(kicad_mask)) > 0)

        # ---- 14. Excellon round trip ----------------------------------------
        drill = os.path.join(tmp, "npth.drl")
        holes = [
            {"xy": (12.345678, 67.890123), "dia_mm": 2.5},
            {"xy": (30.0, 10.0), "dia_mm": 0.8},
            {"xy": (88.123456, 5.5), "dia_mm": 3.2},
            {"xy": (5.5, 5.5), "dia_mm": 2.5},
        ]
        save_excellon(drill, holes, (w_mm, h_mm))
        drill_text = read_text(drill)
        check("excellon_has_m48", drill_text.startswith("M48"))
        check("excellon_npth_attribute",
              "; #@! TF.FileFunction,NonPlated,1,2,NPTH" in drill_text)
        check("excellon_header",
              "FMAT,2" in drill_text and "METRIC,TZ" in drill_text
              and "G90" in drill_text and "G05" in drill_text)
        check("excellon_has_percent", "\n%\n" in drill_text)
        check("excellon_ends_m30", drill_text.rstrip().endswith("M30"))
        check("excellon_three_tools",
              "T1C2.500" in drill_text and "T2C0.800" in drill_text
              and "T3C3.200" in drill_text)
        check("excellon_decimal_style",
              "X30.000Y10.000" in drill_text
              and "X12.345678Y67.890123" in drill_text)
        parsed_holes = parse_excellon(drill)
        check("excellon_hole_count", len(parsed_holes) == 4, str(len(parsed_holes)))
        worst = 0.0
        same_order = True
        for original, back in zip(holes, parsed_holes):
            dx = abs(original["xy"][0] - back["xy"][0])
            dy = abs(original["xy"][1] - back["xy"][1])
            dd = abs(original["dia_mm"] - back["dia_mm"])
            worst = max(worst, dx, dy, dd)
            if abs(original["xy"][0] - back["xy"][0]) >= 1e-5:
                same_order = False
        check("excellon_roundtrip_1e-5", worst < 1e-5, "worst=%.2e" % worst)
        check("excellon_order_preserved", same_order)
        print("METRIC excellon_worst_err=%.2e mm" % worst)
        empty_drill = os.path.join(tmp, "empty.drl")
        save_excellon(empty_drill, [], (w_mm, h_mm))
        check("excellon_empty_parse", parse_excellon(empty_drill) == [])

    failures = [name for name, ok in CHECKS if not ok]
    total = len(CHECKS)
    if failures:
        print("TEST_GERBER=FAIL n=%d fails=%d" % (total, len(failures)))
        return 1
    print("TEST_GERBER=PASS n=%d" % total)
    return 0


if __name__ == "__main__":
    sys.exit(main())
