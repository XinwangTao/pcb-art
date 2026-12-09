# -*- coding: utf-8 -*-
"""Geometric invariants for the image->PCB generator.  Pure numpy + PIL.

    python pcb-art/tests/test_invariants.py      # exit 0 = all invariants hold

Each case is written the way it was learned: FIRST build the input that the
wrong implementation would happily accept, then assert the right rule, and
assert that the wrong rule actually FAILS on that input.  A test that cannot
fail is not evidence -- so every case prints the measured numbers on both the
correct and the deliberately-wrong path.

The six invariants:
  1. Taubin smoothing must run BEFORE Douglas-Peucker simplification.
  2. Chaikin corner-cutting, applied after Taubin, loses accuracy.
  3. widen_to_min_width must judge width from the SKELETON-local EDT, not from
     the per-connected-component maximum inscribed radius.
  4. The DFM gauge resolution must be >= the design raster resolution.
  5. Watermark / connected-component decisions must be made at the ORIGINAL
     image resolution and then projected, never on a resampled image.
  6. geo.dilate() with 0 < r < 1 px is a no-op on the integer grid, so any
     convergence loop must either round up or get an explicit ValueError.
"""
import os
import sys

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(os.path.dirname(HERE), "tools")
sys.path.insert(0, TOOLS)

import geo  # noqa: E402

RESULTS = []


def case(fn):
    """Register one invariant; it raises AssertionError with the numbers."""
    RESULTS.append(fn)
    return fn


def thin_s_curve(h=90, w=150, half=2):
    """A 5px-wide S-curve: the kind of 4-6px line work the art has."""
    m = np.zeros((h, w), bool)
    for t in range(0, 130):
        x = 10 + t
        y = 45 + 22 * np.sin(t / 9.0)
        y = int(round(y))
        m[max(0, y - half):y + half + 1, max(0, x - half):x + half + 1] = True
    return m


def rect(x0, y0, x1, y1):
    return np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], np.float64)


# ---------------------------------------------------------------------------
@case
def test_taubin_must_precede_simplify():
    """taubin -> simplify keeps the 5px line; simplify -> taubin shreds it."""
    H, W = 90, 150
    mask = thin_s_curve(H, W)
    polys = geo.contours(mask)
    poly = max(polys, key=lambda p: len(p))
    assert len(poly) > 300, "control input is not dense: %d pts" % len(poly)

    good = geo.simplify_closed(geo.taubin_smooth_closed(poly, 6), 0.5)
    bad = geo.taubin_smooth_closed(geo.simplify_closed(poly, 3.0), 6)
    iou_good = geo.round_trip_iou(mask, geo.refill([good], (H, W)))
    iou_bad = geo.round_trip_iou(mask, geo.refill([bad], (H, W)))
    detail = ("taubin->simplify IoU %.4f (%d pts) vs simplify->taubin IoU %.4f "
              "(%d pts)" % (iou_good, len(good), iou_bad, len(bad)))
    # the wrong order must genuinely collapse -- otherwise this case proves
    # nothing about the pipeline
    assert iou_bad < 0.5, "wrong order did NOT collapse (%s)" % detail
    assert iou_good > 0.9, "correct order lost the line: %s" % detail
    assert iou_bad < 0.6 * iou_good, "orders are not separated: %s" % detail
    return detail


@case
def test_chaikin_after_taubin_loses_accuracy():
    """Chaikin re-cuts corners Taubin already rounded: measurably worse."""
    H, W = 90, 150
    mask = thin_s_curve(H, W)
    poly = max(geo.contours(mask), key=lambda p: len(p))
    no_chaikin = geo.smooth_polygon_closed(poly, 0.5, smooth_iters=6,
                                           chaikin_iters=0)
    chaikin = geo.smooth_polygon_closed(poly, 0.5, smooth_iters=6,
                                        chaikin_iters=1)
    iou_no = geo.round_trip_iou(mask, geo.refill([no_chaikin], (H, W)))
    iou_ch = geo.round_trip_iou(mask, geo.refill([chaikin], (H, W)))
    detail = "chaikin=0 IoU %.4f vs chaikin=1 IoU %.4f" % (iou_no, iou_ch)
    assert iou_ch < iou_no - 0.005, "chaikin did not lose accuracy: " + detail
    return detail


@case
def test_widen_uses_skeleton_local_width():
    """A 2px neck on a 150x120 blob: component max radius says 'wide enough'."""
    H, W = 200, 300
    mask = np.zeros((H, W), bool)
    mask[40:160, 20:170] = True          # big blob
    mask[99:101, 170:230] = True         # 2px-wide neck off its right side

    dt = geo.edt(mask)
    comp_max = float(dt.max())           # the trap: 60 px, from the big blob
    neck_half = float(dt[95:105, 172:228].max())    # truth: 1.0 px
    assert comp_max > 10 * neck_half, "control blob is not big enough"

    widened, stats = geo.widen_to_min_width(mask, 4.0)
    dw = geo.edt(widened)
    new_neck_half = float(dw[95:105, 172:232].max())
    detail = ("component-max half-width %.1f px would say 'nothing to do'; "
              "skeleton-local neck half-width %.1f px -> widened to %.1f px "
              "(+%d px, max_need %.0f)"
              % (comp_max, neck_half, new_neck_half, stats["added_px"],
                 stats["max_need_px"]))
    # the naive rule would skip the neck entirely -- that is the failure the
    # real pipeline measured (bottom copper left at 0.071 mm)
    assert comp_max >= 4.0, "naive rule would not have skipped (%s)" % detail
    assert new_neck_half >= 3.0, "neck was not widened: " + detail
    assert new_neck_half > neck_half + 1.5, "neck barely changed: " + detail
    return detail


@case
def test_measure_gauge_must_match_design_grid():
    """The same 1px (design gauge) neck disappears at half the gauge."""
    A = rect(5, 5, 40, 60)
    B = rect(60, 5, 95, 60)
    neck = rect(40, 30, 60, 31.0)        # 1 px tall at the design raster
    design = geo.refill([A, B, neck], (70, 100))
    _, n_design = geo.label(design, 8)
    half = geo.refill([A / 2.0, B / 2.0, neck / 2.0], (35, 50))
    _, n_half = geo.label(half, 8)
    detail = ("1 px neck at design gauge -> %d component(s); the same mm "
              "geometry at half gauge -> %d component(s)" % (n_design, n_half))
    # the false break at the lower gauge is exactly the pitfall: a 1-2 px neck
    # reads as a disconnection and the DFM gate then either fails or the mesh is
    # silently wrong
    assert n_design == 1, "control is not connected at the design gauge: " + detail
    assert n_half == 2, "lower gauge did not false-break: " + detail
    return detail


@case
def test_connectivity_decided_at_source_resolution():
    """A 1px gap: resolvable at source resolution, closed by a resize round trip."""
    src = np.full((40, 100), 255, np.uint8)
    src[:, 50] = 0                        # 1 px watermark gap in the source
    _, n_src = geo.label(src >= 128, 8)
    im = Image.fromarray(src, "L")
    for _ in range(2):                    # both directions: down and up
        im = im.resize((im.width // 2, im.height // 2), Image.BILINEAR)
    resampled = np.asarray(im.resize((100, 40), Image.BILINEAR))
    _, n_resampled = geo.label(resampled >= 128, 8)

    # correct method: label at source resolution, then project the LABELS
    lab, n_lab = geo.label(src >= 128, 4)
    proj = np.asarray(Image.fromarray(lab.astype(np.int32), "I")
                      .resize((400, 160), Image.NEAREST))
    _, n_proj = geo.label(proj > 0, 8)

    detail = ("source-res %d comps, resample round trip %d comps, "
              "label-at-source-then-project %d comps (gap max after resize %d)"
              % (n_src, n_resampled, n_proj, int(resampled[:, 47:53].max())))
    assert n_src == 2, "source control is not two components: " + detail
    assert n_resampled == 1, "resampling did not close the gap: " + detail
    assert n_proj == n_src, "projection lost a component: " + detail
    return detail


@case
def test_dilate_subpixel_is_noop_and_can_raise():
    """dilate(r<1) never changes a mask: that is why a convergence loop hangs."""
    mask = np.zeros((40, 40), bool)
    mask[10:30, 10:30] = True

    assert np.array_equal(geo.dilate(mask, 0.5), mask), "r=0.5 was not a no-op"
    grew = int(geo.dilate(mask, 1.0).sum()) - int(mask.sum())
    assert grew > 0, "r=1.0 did not grow the mask"

    cur = mask.copy()
    for _ in range(100):
        cur = geo.dilate(cur, 0.4)
    assert np.array_equal(cur, mask), "100 sub-pixel dilates changed the mask"

    raised = None
    try:
        geo.dilate(mask, 0.5, on_subpixel="raise")
    except ValueError as exc:
        raised = str(exc)
    assert raised is not None, "on_subpixel='raise' did not raise"
    detail = ("dilate(0.5) == input (no-op), 100 sub-pixel steps == input, "
              "dilate(1.0) grew %d px, on_subpixel='raise' raised: %s"
              % (grew, raised[:60]))
    return detail


def main():
    failed = 0
    for fn in RESULTS:
        try:
            detail = fn()
            print("PASS %-44s %s" % (fn.__name__, detail or ""))
        except AssertionError as exc:
            failed += 1
            print("FAIL %-44s %s" % (fn.__name__, exc))
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print("FAIL %-44s %s: %s" % (fn.__name__, type(exc).__name__, exc))
    print("")
    if failed:
        print("TESTS FAILED %d/%d" % (failed, len(RESULTS)))
        return 1
    print("TESTS PASS %d/%d invariants held" % (len(RESULTS), len(RESULTS)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
