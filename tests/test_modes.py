# -*- coding: utf-8 -*-
"""图类判别 / 背景模型 / 线描剪影 / 半调可行性的契约测试。

跑法（退出码即判据）：

    & $py pcb-art\\tests\\test_modes.py

设计原则（照 AGENTS.md §「量具要能失败」）：每条用例先构造「错实现会照单全收」
的输入，再断言正确规则 —— 只在好样本上跑一遍不算验证。

⚠ 本文件**不依赖真实图片**。语料图是二进制固件，塞进仓库会让 diff 变噪声；
真实图的读数在 ``out/MODES-EVIDENCE.md`` 里（由 ``--evidence`` 生成）。

为什么这些用例重要（一句话）：``bgmodel``/``modes`` 是「near-white 白底假设」
的替代品，而那条假设在 3/4 张语料图上让整幅画面变成板（inflate 最高 +87.5 pp）。
"""
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "tools"))

import bgmodel  # noqa: E402
import geo  # noqa: E402
import modes  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(("ok   " if ok else "FAIL ") + name + (("  " + detail) if detail else ""))
    return ok


def canvas(h, w, rgb):
    a = np.empty((h, w, 3), np.uint8)
    a[:, :] = rgb
    return a


# --------------------------------------------------------------------------
# 1. 线描图 + 贴边细框（02-lineart 的最小复现）
# --------------------------------------------------------------------------
def test_lineart_frame_stripped():
    """白底 + 一圈距边 6px 的黑色细框 + 框内一个实心黑方块。

    这是 02-lineart 的最小结构。旧模型（near-white + 四角 floodFill）会把
    「框内」全部算成主体 —— 因为框是闭合环，四角只能标到框外那条窄边。
    正确行为：摘掉框（frame_stripped=True）、剪影只覆盖框内的图形。
    """
    h, w = 240, 240
    a = canvas(h, w, (255, 255, 255))
    a[6:9, 6:w - 6] = 0          # 上边
    a[h - 9:h - 6, 6:w - 6] = 0  # 下边
    a[6:h - 6, 6:9] = 0          # 左边
    a[6:h - 6, w - 9:w - 6] = 0  # 右边
    a[100:140, 100:140] = 0      # 框内一个实心方块

    mode, ev = modes.detect_image_mode(a)
    check("1-lineart-mode-detected", mode == "lineart", f"mode={mode}")
    # gap_px 必须显式给小值：默认 45 是给 900×1100 的语料调的（线宽 4~6 px），
    # 在 240×240 的合成图上 45 px 闭运算会把整幅连成一块 —— 那是**尺子没对齐**，
    # 不是算法错（AGENTS.md §4-4「量具分辨率 ≥ 设计栅格」的同一个错误）。
    sil, ink, lev = modes.lineart_silhouette(a, gap_px=5)
    check("1-frame-stripped", lev["frame_stripped"] is True,
          f"frame_area_px={lev.get('frame_area_px')} fill={lev.get('frame_fill')}")
    # 摘框后剪影必须远小于整幅（旧模型在这里会给 ~100%）
    check("1-silhouette-not-whole-frame", float(sil.mean()) < 0.60,
          f"silhouette_share={float(sil.mean()):.4f}（整幅=1.0 是失败态）")
    # 摘掉的必须是框，不是方块：方块中心仍在剪影里
    check("1-square-kept", bool(sil[120, 120] == 1), f"sil[120,120]={int(sil[120,120])}")


def test_lineart_without_frame_keeps_all_ink():
    """白底 + 细笔迹、没有框时，不许乱摘（防止「只要贴边就删」的过度拟合）。"""
    h, w = 200, 200
    a = canvas(h, w, (255, 255, 255))
    a[80:120, 40:160] = 0        # 一条粗笔迹
    a[40:60, 100:104] = 0        # 一条细笔迹
    _sil, ink, lev = modes.lineart_silhouette(a, gap_px=3)
    check("2-no-frame-no-strip", lev["frame_stripped"] is False,
          f"frame_stripped={lev['frame_stripped']}")
    check("2-ink-retained", float(ink.mean()) > 0.01,
          f"ink_share={float(ink.mean()):.4f}")


# --------------------------------------------------------------------------
# 2. 满幅撞色（03-saturated 的最小复现）
# --------------------------------------------------------------------------
def test_full_bleed_background_eaten():
    """满幅洋红 + 中心青绿方块 → 背景模型必须吃掉洋红、留下方块。

    旧模型 near-white 在这儿算出 bg_share=0（压根没有白色），于是整幅都是主体。
    """
    h, w = 160, 160
    a = canvas(h, w, (230, 0, 120))
    a[60:100, 60:100] = (0, 200, 180)
    bg = bgmodel.border_connected_background(a)
    subj = bgmodel.subject_from_bg(bg)
    check("3-magenta-bg-eaten", float(bg.mean()) > 0.50,
          f"bg_share={float(bg.mean()):.4f}")
    check("3-square-is-foreground", bool(subj[80, 80] == 1),
          f"subj[80,80]={int(subj[80,80])}")
    check("3-corner-is-background", bool(subj[2, 2] == 0),
          f"subj[2,2]={int(subj[2,2])}")
    mode, _ev = modes.detect_image_mode(a)
    check("3-flat-mode", mode == "flat", f"mode={mode}")


def test_background_generalises_white_case():
    """物理性质：白底黑块图上，新模型与 near-white floodFill 的 IoU 必须 > 0.95。

    这是「泛化没破坏原场景」的证据 —— 新模型是旧模型的严格泛化，不是替换。
    """
    h, w = 200, 200
    a = canvas(h, w, (255, 255, 255))
    a[50:150, 50:150] = (10, 10, 10)
    bg = bgmodel.border_connected_background(a)
    # 旧口径：near-white + 四角 floodFill 的等价物（这里四角都是白，直接全白）
    legacy = (a.min(axis=2) > 232)
    iou = float((bg & legacy).sum() / max(1, (bg | legacy).sum()))
    check("4-iou-vs-near-white", iou > 0.95, f"IoU={iou:.4f}")


# --------------------------------------------------------------------------
# 3. 半调（04-halftone 的最小复现）+ 可行性算术
# --------------------------------------------------------------------------
def _dot_grid(h, w, pitch, radius, bg_rgb=(20, 40, 120), fg_rgb=(0, 0, 0)):
    a = canvas(h, w, bg_rgb)
    yy, xx = np.mgrid[0:h, 0:w]
    for cy in range(pitch, h, pitch):
        for cx in range(pitch, w, pitch):
            a[(yy - cy) ** 2 + (xx - cx) ** 2 <= radius * radius] = fg_rgb
    return a


def test_halftone_detected():
    a = _dot_grid(220, 220, 6, 1.2)
    mode, ev = modes.detect_image_mode(a)
    check("5-halftone-mode", mode == "halftone",
          f"mode={mode} hf={ev['hf_energy']} peaks={ev['hist_peaks']}")


def test_halftone_feasibility_needs_scale():
    """dot_px≈2.5、26 px/mm → dot_mm≈0.097 < 0.127，必须判 needs_scale 且给出倍数。

    ⚠ 期望值不能写死成「2 px 直径」：栅格化的半径 1 圆盘面积是 5 px²（不是 π），
    所以 dot_px = 2·sqrt(5/π) = 2.52。这条用例断言的是**算术自洽**，不是某个魔数。
    """
    a = _dot_grid(300, 300, 12, 1.0)
    r = modes.halftone_feasibility(a, px_per_mm=26.0, min_feature_mm=0.127,
                                  board_long_mm=60.0)
    check("6-dot-px-plausible", 1.5 <= r["dot_px"] <= 3.5,
          f"dot_px={r['dot_px']}（栅格化圆盘直径）")
    check("6-dot-mm-is-dot-px-over-ppm",
          abs(r["dot_mm"] - r["dot_px"] / 26.0) < 1e-4,
          f"dot_mm={r['dot_mm']} vs dot_px/ppm={r['dot_px'] / 26.0:.5f}")
    check("6-needs-scale-or-impossible",
          r["verdict"] in ("needs_scale", "impossible"),
          f"verdict={r['verdict']}（dot_mm {r['dot_mm']} < 0.127 必须判不可直接做）")
    check("6-required-scale-numeric", abs(r["required_scale"] - 0.127 / r["dot_mm"]) < 0.05,
          f"required_scale={r['required_scale']}")
    check("6-reason-has-number", any(c.isdigit() for c in r["reason"]),
          "reason 必须带数字（本仓库规矩：不许给没有数字支撑的判断）")


def test_halftone_feasibility_ok():
    """dot_px≈10、26 px/mm → dot_mm≈0.385 >= 0.127 → ok。"""
    a = _dot_grid(300, 300, 30, 5.0)
    r = modes.halftone_feasibility(a, px_per_mm=26.0, min_feature_mm=0.127)
    check("7-large-dots-ok", r["verdict"] == "ok",
          f"dot_mm={r['dot_mm']} verdict={r['verdict']}")


# --------------------------------------------------------------------------
# 4. 全彩（基准板）不能被误判
# --------------------------------------------------------------------------
def test_illustration_not_misclassified():
    """深色底 + 金线 + 蓝面 + 白高光（像素级近似基准板的色相构成）。

    断言的是**承重性质**，不是某个标签：插画既不是 lineart（不需要「摘框 + 连断口」
    那套语义），也不是 halftone（不该去跑网点可行性算术）。flat 与 fullcolor 都走
    bgmodel 剪影，两者都安全 —— 把它们当成必须区分是过度拟合。
    """
    h, w = 300, 300
    a = canvas(h, w, (12, 20, 40))          # 深蓝底
    a[40:120, 40:260] = (0, 84, 164)        # 蓝面
    a[130:140, 40:260] = (176, 148, 70)     # 金线
    a[150:200, 60:120] = (250, 253, 250)    # 白丝印
    mode, ev = modes.detect_image_mode(a)
    check("8-not-lineart-not-halftone", mode in ("fullcolor", "flat"),
          f"mode={mode} white={ev['white_share']} top6={ev['top6_share']}")
    # 剪影必须只覆盖画面中的图形，不许把深色底算成板
    bg = bgmodel.border_connected_background(a)
    subj = bgmodel.subject_from_bg(bg)
    check("8-silhouette-not-whole-frame", float(subj.mean()) < 0.75,
          f"subject_share={float(subj.mean()):.4f}（整幅=1.0 是失败态）")
    check("8-artwork-is-foreground", bool(subj[80, 150] == 1),
          f"subj[80,150]={int(subj[80,150])}")


# --------------------------------------------------------------------------
# 5. 降采样不改变判别结论（性能修复的正确性）
# --------------------------------------------------------------------------
def test_detection_downscale_invariant():
    """同一张图在降采样 k=1/2/4 下判别结论必须相同。

    性能修复把全分辨率 171 s 降到 <2 s（``max_side``），但**降采样会换尺子**：
    stroke_px 与 hf_energy 是按像素计的量，必须回乘 k。这条用例钉住回乘是对的。
    """
    a = _dot_grid(400, 400, 10, 1.5)
    m1, _ = modes.detect_image_mode(a, max_side=None)   # 不降采样
    m2, _ = modes.detect_image_mode(a, max_side=200)    # 降 2 倍
    m4, _ = modes.detect_image_mode(a, max_side=100)    # 降 4 倍
    check("9-downscale-invariant", m1 == m2 == m4,
          f"k=1:{m1} k=2:{m2} k=4:{m4}")


def test_detection_is_fast():
    """1200×1200 必须 < 5 s（全分辨率 edt 是 O(N) 但常数大，降采样后应远低于此）。"""
    a = _dot_grid(1200, 1200, 12, 1.5)
    t0 = time.time()
    modes.detect_image_mode(a)
    dt = time.time() - t0
    check("10-detection-fast", dt < 5.0, f"elapsed={dt:.2f}s")


# --------------------------------------------------------------------------
# 6. 孔洞回填（否则 s6 的 gko.one_piece 会因为多件判红）
# --------------------------------------------------------------------------
def test_subject_fills_holes():
    """主体内的封闭背景必须回填成主体 —— 否则板上有真孔、且板被切成多件。"""
    a = canvas(200, 200, (255, 255, 255))
    a[50:150, 50:150] = (0, 0, 0)
    a[90:110, 90:110] = (255, 255, 255)     # 主体中间挖个白洞
    bg = bgmodel.border_connected_background(a)
    subj = bgmodel.subject_from_bg(bg)
    check("11-hole-filled", bool(subj[100, 100] == 1),
          f"subj[100,100]={int(subj[100,100])}（洞没回填 ⇒ 板会被切成多件）")
    lab, n = geo.label(subj, 8)
    check("11-single-piece", int(n) == 1, f"components={int(n)}")


def main():
    print("=" * 68)
    print("test_modes.py — 图类判别 / 背景模型 / 线描剪影 / 半调可行性")
    print("=" * 68)
    tests = [
        test_lineart_frame_stripped,
        test_lineart_without_frame_keeps_all_ink,
        test_full_bleed_background_eaten,
        test_background_generalises_white_case,
        test_halftone_detected,
        test_halftone_feasibility_needs_scale,
        test_halftone_feasibility_ok,
        test_illustration_not_misclassified,
        test_detection_downscale_invariant,
        test_detection_is_fast,
        test_subject_fills_holes,
    ]
    for t in tests:
        try:
            t()
        except Exception as exc:  # 崩了也算失败，不许静默跳过
            check(t.__name__ + "-RAISED", False, f"{type(exc).__name__}: {exc}")
    n_ok = sum(1 for _n, ok, _d in RESULTS if ok)
    n_all = len(RESULTS)
    print("-" * 68)
    if n_ok == n_all:
        print(f"TESTS PASS {n_ok}/{n_all}")
        return 0
    print(f"TESTS FAIL {n_all - n_ok}/{n_all} failed")
    for n, ok, d in RESULTS:
        if not ok:
            print(f"  FAILED {n}  {d}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
