# -*- coding: utf-8 -*-
"""pcb-art/tests/test_silhouette.py — silhouette.py 自测（退出码 0 = 全过）。

为什么用合成图而不是真实图：这组断言要钉住的是**语义**（背景吃掉、孔洞回填、
最大块筛选、退化不崩、指标自洽），不是"在某张图上看着像"。真实图会随 JPEG
噪声、PIL 版本、缩放改变读数，把语义断言绑死在它上面，第一次换图就会假红/假绿。
真实图的读数在 out/ 的基线报告里单独记，不进这条判据。

运行（退出码即结论）：
  & "C:\\Users\\UserX\\.dsh\\dsh-runtimes\\dsh-primary-runtime\\dependencies\\python\\python.exe" \
      "pcb-art\\tests\\test_silhouette.py"

只依赖 numpy + 同目录的 geo.py，不读任何图片文件。
"""

from __future__ import annotations

import os
import sys

sys.dont_write_bytecode = True   # 不在仓库里留 __pycache__
_TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "tools")
sys.path.insert(0, _TOOLS)

import numpy as np  # noqa: E402

import geo  # noqa: E402
import silhouette as S  # noqa: E402

_N = 0
_FAIL = []


def check(name: str, cond, detail: str = "") -> None:
    """记一条断言；不中断，最后统一给结论（一次跑完能看到全部红点）。"""
    global _N
    _N += 1
    ok = bool(cond)
    if not ok:
        _FAIL.append(name)
    print("%s %-46s %s" % ("ok  " if ok else "FAIL", name, detail))


def white_canvas(H=240, W=240):
    return np.full((H, W, 3), 255, np.uint8)


def square(arr, r0, r1, c0, c1, colour=0):
    arr[r0:r1, c0:c1] = colour
    return arr


def comp_count(mask):
    """掩膜里 8 连通前景块数（用 geo.label，正好也验证它在这个尺度上可用）。"""
    _lab, n = geo.label(np.asarray(mask, np.uint8) > 0, connectivity=8)
    return int(n)


# ---------------------------------------------------------------- 1. 白底方块
def test_solid_block():
    img = square(white_canvas(), 80, 160, 80, 160)          # 80x80 黑方块
    mask = S.subject_mask(img)
    expect = np.zeros((240, 240), np.uint8)
    expect[80:160, 80:160] = 1
    rep = S.compare_body_masks(expect, mask)
    check("1-block-format", mask.shape == (240, 240) and mask.dtype == np.uint8
          and set(np.unique(mask).tolist()) <= {0, 1},
          "shape=%r dtype=%s values=%r" % (mask.shape, mask.dtype,
                                           np.unique(mask).tolist()))
    check("1-block-iou", rep["iou"] > 0.99,
          "iou=%.4f added=%d removed=%d"
          % (rep["iou"], rep["added_px"], rep["removed_px"]))
    check("1-block-corners-zero",
          int(mask[0, 0]) == 0 and int(mask[0, -1]) == 0
          and int(mask[-1, 0]) == 0 and int(mask[-1, -1]) == 0,
          "corners=%d,%d,%d,%d" % (mask[0, 0], mask[0, -1],
                                   mask[-1, 0], mask[-1, -1]))


# ---------------------------------------------------------------- 2. 环内回填
def test_ring_hole_refill():
    img = white_canvas()
    img[60:180, 60:180] = 0            # 黑色方环
    img[80:160, 80:160] = 255          # 环内中空（白）
    mask = S.subject_mask(img)
    check("2-ring-interior-filled",
          int(mask[120, 120]) == 1 and int(mask[65, 65]) == 1,
          "centre=%d ring=%d" % (mask[120, 120], mask[65, 65]))
    check("2-ring-outer-zero", int(mask[59, 120]) == 0 and int(mask[50, 50]) == 0,
          "outside=%d,%d" % (mask[59, 120], mask[50, 50]))
    # 环 + 回填后应等于实心 120x120 方块
    solid = np.zeros((240, 240), np.uint8)
    solid[60:180, 60:180] = 1
    rep = S.compare_body_masks(solid, mask)
    check("2-ring-equals-solid", rep["iou"] > 0.99,
          "iou=%.4f area_ratio=%.4f" % (rep["iou"], rep["area_ratio"]))


# ------------------------------------------------------------ 3. 最大块筛选
def test_keep_largest():
    img = white_canvas()
    square(img, 40, 100, 40, 100)      # 60x60 = 3600 px（最大）
    square(img, 150, 170, 150, 170)    # 20x20 = 400 px（应被丢）
    mask_keep = S.subject_mask(img, keep_largest=True)
    check("3-largest-only", int(mask_keep.sum()) == 3600,
          "kept_px=%d comps=%d" % (int(mask_keep.sum()),
                                   comp_count(mask_keep)))
    check("3-largest-big-kept-small-dropped",
          int(mask_keep[50, 50]) == 1 and int(mask_keep[160, 160]) == 0,
          "big=%d small=%d" % (mask_keep[50, 50], mask_keep[160, 160]))
    mask_all = S.subject_mask(img, keep_largest=False)
    check("3-no-largest-keeps-both", comp_count(mask_all) == 2,
          "comps=%d px=%d" % (comp_count(mask_all), int(mask_all.sum())))


# ------------------------------------------------------- 4. 整幅非白降级不崩
def test_degenerate():
    black = np.zeros((120, 120, 3), np.uint8)
    mask = S.subject_mask(black)
    check("4-all-black-degrades-to-all-one",
          int(mask.sum()) == 120 * 120, "fg_px=%d" % int(mask.sum()))
    white = np.full((120, 120, 3), 255, np.uint8)
    mask_w = S.subject_mask(white)
    check("4-all-white-degrades-to-all-one",
          int(mask_w.sum()) == 120 * 120, "fg_px=%d" % int(mask_w.sum()))


# ---------------------------------------------------------- 5. 指标数自洽
def test_metrics_consistency():
    img = square(white_canvas(), 80, 160, 80, 160)
    mask = S.subject_mask(img)
    met = S.silhouette_metrics(img, mask)
    check("5-metrics-keys",
          set(met.keys()) == {"fg_pct", "bg_like_pct", "mis_fg_pct",
                              "inflate_pp"},
          "keys=%s" % sorted(met.keys()))
    check("5-metrics-types",
          all(isinstance(met[k], float) for k in met),
          "types=%s" % [type(met[k]).__name__ for k in met])
    # 纯白底 + 纯黑块：前景 = 6400/57600 = 11.11%，bg_like = 88.89%
    check("5-metrics-fg-value", abs(met["fg_pct"] - 100.0 * 6400 / 57600) < 0.5,
          "fg_pct=%.3f" % met["fg_pct"])
    check("5-metrics-bg-value", abs(met["bg_like_pct"] - 100.0 * 51200 / 57600) < 0.5,
          "bg_like_pct=%.3f" % met["bg_like_pct"])
    check("5-metrics-self-consistent",
          abs(met["fg_pct"] + met["bg_like_pct"] - 100.0) < 0.5
          and abs(met["mis_fg_pct"]) < 0.5 and abs(met["inflate_pp"]) < 0.5,
          "sum=%.3f mis=%.3f inflate=%.3f"
          % (met["fg_pct"] + met["bg_like_pct"], met["mis_fg_pct"],
             met["inflate_pp"]))
    # 失效模式反向自检：把整幅都当板 -> inflate 必须为正且 mis_fg 接近 100%
    bad = S.silhouette_metrics(img, np.ones((240, 240), np.uint8))
    check("5-metrics-catches-full-frame",
          bad["inflate_pp"] > 10.0 and bad["mis_fg_pct"] > 99.0,
          "inflate=%.2f mis_fg=%.2f" % (bad["inflate_pp"],
                                        bad["mis_fg_pct"]))


# --------------------------------------------------------- 6. close_px 生效
def test_close_px_effective():
    img = white_canvas()
    square(img, 40, 80, 40, 80)        # 左块 40x40
    square(img, 40, 80, 83, 123)       # 右块 40x40，中间 3 px 白缝
    m1 = S.subject_mask(img, close_px=1, keep_largest=False)
    m5 = S.subject_mask(img, close_px=5, keep_largest=False)
    check("6-close-px1-keeps-separate", comp_count(m1) == 2,
          "comps=%d px=%d" % (comp_count(m1), int(m1.sum())))
    check("6-close-px5-bridges-gap", comp_count(m5) == 1,
          "comps=%d px=%d" % (comp_count(m5), int(m5.sum())))


# ---------------------------------------------------- 7. compare_body_masks
def test_compare_masks():
    a = np.zeros((200, 200), np.uint8)
    a[40:100, 40:100] = 1                                  # 60x60 = 3600
    b = np.zeros((200, 200), np.uint8)
    b[50:110, 50:110] = 1                                  # 60x60 = 3600
    rep = S.compare_body_masks(a, b)
    # 交集 50x50=2500，并集 2500+1100+1100=4700
    check("7-compare-iou", abs(rep["iou"] - 2500.0 / 4700.0) < 1e-9,
          "iou=%.6f" % rep["iou"])
    check("7-compare-area-ratio", abs(rep["area_ratio"] - 1.0) < 1e-12,
          "area_ratio=%.6f" % rep["area_ratio"])
    check("7-compare-added-removed",
          rep["added_px"] == 1100 and rep["removed_px"] == 1100,
          "added=%d removed=%d" % (rep["added_px"], rep["removed_px"]))
    same = S.compare_body_masks(a, a)
    check("7-compare-identical",
          same["iou"] == 1.0 and same["area_ratio"] == 1.0
          and same["added_px"] == 0 and same["removed_px"] == 0,
          "iou=%.3f ratio=%.3f" % (same["iou"], same["area_ratio"]))
    both_empty = S.compare_body_masks(np.zeros((8, 8), np.uint8),
                                      np.zeros((8, 8), np.uint8))
    check("7-compare-both-empty", both_empty["iou"] == 1.0
          and both_empty["area_ratio"] == 1.0,
          "iou=%.3f ratio=%.3f" % (both_empty["iou"], both_empty["area_ratio"]))


# ------------------------------------------------------ 8. 色序无关 / 形状
def test_channel_order():
    img = white_canvas()
    square(img, 80, 160, 80, 160)
    rgb = S.subject_mask(img)
    bgr = S.subject_mask(np.ascontiguousarray(img[..., ::-1]))
    check("8-bgr-same-as-rgb", np.array_equal(rgb, bgr),
          "diff_px=%d" % int(np.count_nonzero(rgb != bgr)))
    gray = np.full((240, 240), 255, np.uint8)
    gray[80:160, 80:160] = 0
    mask_gray = S.subject_mask(gray)
    rep = S.compare_body_masks(rgb, mask_gray)
    check("8-gray-input-ok", rep["iou"] > 0.99, "iou=%.4f" % rep["iou"])


def main():
    tests = [
        ("solid-block", test_solid_block),
        ("ring-hole-refill", test_ring_hole_refill),
        ("keep-largest", test_keep_largest),
        ("degenerate", test_degenerate),
        ("metrics", test_metrics_consistency),
        ("close-px", test_close_px_effective),
        ("compare-masks", test_compare_masks),
        ("channel-order", test_channel_order),
    ]
    for name, fn in tests:
        print("-- %s" % name)
        try:
            fn()
        except Exception as exc:  # noqa: BLE001  一条用例炸了要报出来而不是整个退出
            _FAIL.append(name + ":EXC")
            print("FAIL %-46s %s: %s" % (name, type(exc).__name__, exc))
    print("")
    if _FAIL:
        print("TESTS FAIL %d/%d  %s" % (_N - len(_FAIL), _N, _FAIL))
        return 1
    print("TESTS PASS %d/%d" % (_N, _N))
    return 0


if __name__ == "__main__":
    sys.exit(main())
