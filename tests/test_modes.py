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
import json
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
    """规则网点阵列。**向量化**：早期版本用 python 双循环逐点画圆，1200×1200 的
    夹具本身就要 700+ 秒 —— 那会把「测试 12 秒」变成「测试 13 分钟」，而它测的
    东西一点没变。夹具慢和被测代码慢是两件事，别混。
    """
    a = canvas(h, w, bg_rgb)
    yy, xx = np.mgrid[0:h, 0:w]
    # 每个像素到最近格点的距离（平移到格点中心）
    dy = (yy - pitch // 2) % pitch - pitch // 2
    dx = (xx - pitch // 2) % pitch - pitch // 2
    a[dy * dy + dx * dx <= radius * radius] = fg_rgb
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
    """主体内的封闭背景必须回填成主体 —— 否则板上有真孔、且板被切成多件。

    ⚠ 这条用例曾经是**假量具**（独立复核 P2 发现）：原来的 fixture 用
    ``border_connected_background`` 生成 bg_mask，而它**不会**把「不与边框连通的
    内部白洞」标成背景（这是对的：那个洞在语义上是主体内部）。于是
    ``subj = (bg == 0)`` 天生就在洞里是 1，``fill_holes`` 成了 no-op ——
    把 ``fill_holes`` 整行删掉，测试仍然绿。

    正确的 fixture 必须**直接构造**带内部背景区的 bg_mask（模拟「上游把主体内部
    判成了背景」这个真实情形），再断言 subject_from_bg 把它回填。
    独立复核已验证：删掉 fill_holes 时 subj[100,100] 会变成 0（0 vs 1 的差别）。
    """
    h, w = 200, 200
    bg = np.ones((h, w), np.uint8)          # 整幅先是背景
    bg[50:150, 50:150] = 0                  # 中间一大块主体
    bg[90:110, 90:110] = 1                  # 主体内部有一块「被误判成背景」的洞
    subj = bgmodel.subject_from_bg(bg)
    check("11-hole-filled", bool(subj[100, 100] == 1),
          f"subj[100,100]={int(subj[100,100])}"
          f"（洞没回填 ⇒ 板会被切成多件；删掉 geo.fill_holes 这条必须变红）")
    lab, n = geo.label(subj, 8)
    check("11-single-piece", int(n) == 1, f"components={int(n)}")


def test_subject_fills_holes_via_connected_bg():
    """端到端版：真实链路（bgmodel → subject_from_bg）在生产输入上的行为。

    与上一条分工明确：上一条钉 `subject_from_bg` 的**契约**（内部背景必须回填），
    这一条钉**整条链**在「白底 + 黑框 + 框内图形」上的结果。两条一起才能覆盖
    「函数对 / 链路对」两件事。
    """
    h, w = 200, 200
    a = canvas(h, w, (255, 255, 255))
    a[40:160, 40:160] = (0, 0, 0)           # 实心块（内部若有白洞，链路必须填掉）
    a[95:105, 95:105] = (255, 255, 255)     # 主体中间的白洞（不与边框连通）
    bg = bgmodel.border_connected_background(a)
    subj = bgmodel.subject_from_bg(bg)
    check("12-chain-hole-filled", bool(subj[100, 100] == 1),
          f"subj[100,100]={int(subj[100,100])}")
    check("12-chain-not-whole-frame", float(subj.mean()) < 0.75,
          f"subject_share={float(subj.mean()):.4f}")


def test_padart_is_explicit_only():
    """padart 只能由 cfg 显式启用：检测器**永不**返回它，但必须给 ``padart_hint``。

    为什么这条值得钉（与 tonal 同一条理由的落地）：``padart``（沉金焊盘点阵 +
    45° 斜线段，``tools/art_padart.py``）会自动给画面「铺点」。自动判错的代价
    不对称 —— 误判成 fullcolor 只是信息少一点；误判成 padart 会把平涂/撞色图
    铺成一片均匀网点，画面直接坏掉。所以：

      1. ``MODES`` 必须含 ``"padart"``（否则 cfg 的 imageMode 校验/文档与实现脱节）；
      2. ``detect_image_mode`` 的返回值**永远**不是 ``"padart"``；
      3. 每张图的 evidence 里必须有 ``padart_hint``，且带可复算的读数
         （``luma_std`` / ``mid_tone_share`` / ``hf_share`` / ``hue_dominance``）。

    反证：把检测器改成能返回 ``"padart"``，第 2 条立刻变红。
    """
    check("13-padart-in-modes", "padart" in modes.MODES, "MODES=%r" % (modes.MODES,))
    h = w = 160
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    grad = np.dstack([yy, yy * 0.85 + 20.0, yy * 0.4]).clip(0, 255).astype(np.uint8)
    flat = canvas(h, w, (230, 0, 120))
    flat[40:120, 40:120] = (0, 200, 180)
    white = canvas(h, w, (255, 255, 255))
    for name, img in (("gradient", grad), ("flat", flat), ("white", white)):
        mode, ev = modes.detect_image_mode(img)
        check("13-%s-not-padart" % name, mode != "padart", "mode=%s" % mode)
        hint = ev.get("padart_hint") or {}
        need = ("luma_std", "mid_tone_share", "hf_share", "hue_dominance")
        check("13-%s-hint-present" % name,
              ("suggest" in hint) and all(k in hint for k in need),
              "hint keys=%r" % (sorted(hint),))


def test_padart_rejects_unsuitable_images():
    """padart 的「不适合就退回」必须真能退回（不只是文档里写着）。

    这是**负样本断言**（happy path 之外的那一半）：``art_padart.derive()`` 在
    不满足适用性判据时必须返回 ``{"art": None, ...}``，而 ``s2_binary`` 的接缝对
    ``art is None`` 与角色键缺失都走默认五类语义（`s2_binary.py:485-489`）。

    两条输入：
      * 纯白 96×96 —— 没有明暗（std=0、熵=0），任何点阵都只会在白底上铺一层点；
      * 两色平涂 96×96 —— 撞色（色相 >1 种）且色调只有 2 档，点阵会变成均匀网点。

    反证：把 ``force`` 打开后同一张图必须**不再**返回 None（说明拦截确实由
    suitable 判据提供，而不是因为别的原因恰好返回 None）。
    """
    import art_padart
    cfg = {"rules": {"min_feature_mm": 0.127, "min_area_mm2": 0.05,
                     "mask_expand_mm": 0.03, "silk_min_mm": 0.15},
           "padart": {"quiet": True}}
    h = w = 96
    white = canvas(h, w, (255, 255, 255))
    flat = canvas(h, w, (230, 0, 120))
    flat[24:72, 24:72] = (0, 200, 180)
    for name, img in (("white", white), ("flat", flat)):
        art = np.ones((h, w), bool)          # 主体=整幅（满幅图的最坏情形）
        # 用真实图当 RGB 来源：把图落到 work/ 下再指过去（derive 从 cfg 读路径）
        import os
        from PIL import Image
        d = os.path.join("pcb-art", "work", "padart")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, "_testmodes_%s.png" % name)
        Image.fromarray(img).save(p)
        c = json.loads(json.dumps(cfg))
        c["padart"]["rgb_path"] = p
        out = art_padart.derive(np.zeros((h, w), np.uint8), art, c, 40.0)
        ev = out.get("evidence") or {}
        suit = ev.get("suitability") or {}
        check("14-padart-%s-suitable-false" % name, suit.get("suitable") is False,
              "suitable=%r metrics=%r" % (suit.get("suitable"),
                                          suit.get("metrics")))
        check("14-padart-%s-returns-none" % name, out.get("art") is None,
              "art=%r（必须 None 才能退回五类语义）"
              % ("None" if out.get("art") is None else "array"))
        check("14-padart-%s-reason-present" % name,
              bool(suit.get("reason") or ev.get("fallback")),
              str(suit.get("reason") or ev.get("fallback"))[:100])
        # 反证：force=True 时同图必须不再返回 None
        c2 = json.loads(json.dumps(c))
        c2["padart"]["force"] = True
        out2 = art_padart.derive(np.zeros((h, w), np.uint8), art, c2, 40.0)
        check("14-padart-%s-force-not-none" % name, out2.get("art") is not None,
              "force=True 时必须真的画（说明上面的 None 是判据给的，不是别的原因）")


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
        test_subject_fills_holes_via_connected_bg,
        test_padart_is_explicit_only,
        test_padart_rejects_unsuitable_images,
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
