# -*- coding: utf-8 -*-
"""图类判别：一张图该走哪套语义。

为什么必须按图类分派
====================
本流水线原本只有一套语义（白底 fullcolor），四张语料图实测 0/4 全链绿
（``out/CORPUS-REPORT.md``）。失败不是参数没调好，是**语义用错了**：

===========  ==========================================  ==========================
图类          图上是什么                                  正确的板该怎么出
===========  ==========================================  ==========================
fullcolor    角色插画（深色底 + 金线 + 蓝面 + 白丝印）      现有五类语义直接可用
lineart      白底 + 细黑描边 + 少量实心黑                   黑线→金属线（露铜沉金），
                                                          闭运算连断口 + 填洞造实心剪影；
                                                          **不能**用最大连通域取主体，
                                                          否则线全被丢掉（参考仓库
                                                          make_lineart.py 记载的坑）
flat         满幅饱和撞色（无白底）                        背景要用「与边框同色的连通区」
                                                          判，而不是 near-white
halftone     网点构成明暗（没有主体轮廓）                  网点径决定它能不能被蚀刻出来——
                                                          这是一条**可行性算术**，
                                                          不是分色问题
===========  ==========================================  ==========================

判别器只做「读数 + 结论」，不改图。每个判据都把实测值写进 evidence，任何结论
都能被复算（这是本仓库的规矩：不许给一个没有数字支撑的判断）。
"""
import numpy as np

import bgmodel
import geo

__all__ = ["detect_image_mode", "lineart_silhouette", "halftone_feasibility"]

MODES = ("fullcolor", "lineart", "flat", "halftone", "tonal", "padart")
# padart（沉金焊盘点阵 + 45° 斜线段，见 tools/art_padart.py）**不会被自动判出**：
# 与 tonal 同一条理由 —— 自动判错的代价不对称。检测器只在 evidence 里给
# `padart_hint`，由 cfg `imageMode:"padart"` 显式启用。


def _gray(rgb):
    a = rgb.astype(np.float32)
    return 0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]


def _saturation(rgb):
    a = rgb.astype(np.float32)
    mx = a.max(axis=2)
    mn = a.min(axis=2)
    return np.where(mx > 1.0, (mx - mn) / np.maximum(mx, 1.0), 0.0)


def _downscale_for_detection(rgb, max_side):
    """把图降到 max_side 以内，返回 (small, k)。k = 原图/小图 的整数倍。

    为什么需要：基准板是 3536×3952 = **14.2M** 像素，`geo.edt` / `geo.label`
    是 O(N) 但常数大，全分辨率一次要 ~11 s。降采样后 <1 s。

    ⚠ 只有**尺度不变**的量才允许在小图上算：直方图峰值、量化色占比、连通域计数。
    `hf_energy`（相邻像素差）**不**尺度不变 —— 降采样把高频抹掉，回乘 k 也不准
    （实测 k=1 判 flat、k=2 判 halftone，同一张图两个结论）。所以 hf 必须在原图算。
    """
    if max_side is None:
        return rgb, 1
    h, w = rgb.shape[:2]
    k = int(np.ceil(max(h, w) / float(max_side)))
    if k <= 1:
        return rgb, 1
    hh, ww = max(1, h // k), max(1, w // k)
    small = rgb[:hh * k, :ww * k].astype(np.float32)
    small = small.reshape(hh, k, ww, k, 3).mean(axis=(1, 3))
    return np.clip(np.rint(small), 0, 255).astype(np.uint8), k


def _hf_energy(gray):
    """高频能量：相邻像素灰度差绝对值的均值。**必须在原图分辨率算。**"""
    return float((np.abs(np.diff(gray, axis=1)).mean()
                  + np.abs(np.diff(gray, axis=0)).mean()) * 0.5)


def _dark_structure(dark):
    """暗元素的形状统计 → (n_components, median_area_px2, mean_stroke_px)。

    O(N)（bincount 一次归约），不是 O(N·n)。半调图的网点动辄几万个，
    逐组件 `dt[lab==cid].max()` 会直接卡死（上一版实测 171 s）。

    **平均笔画宽 = 暗面积 / 骨架长度**（对一条宽 w、长 L 的笔画，area=w·L、
    骨架长=L，所以 area/skeleton = w）。这是唯一稳健的口径：

    * 用「逐连通域最大内切半径的中位数」会把**实心块**算成粗笔画 ——
      合成图上「3 px 细框 + 40×40 实心方块」的中位数是 21.5 px（真实线宽 3 px），
      于是「线描图」被判成「粗块图」。这正是文档 §4 记的「量具口径」类错误。
    * 用全局分位则恒读到 1 px（最细的 1% 就是边界像素）。
    * 面积/骨架长的加权平均对「细线多、实心块少」的线描图给出 3~5 px，
      对满幅实心块给出大得多的值 —— 正好是我们要区分的。
    """
    lab, n = geo.label(dark, 8)
    if n == 0:
        return 0, 0.0, 0.0
    flat = lab.ravel()
    areas = np.bincount(flat, minlength=n + 1)[1:].astype(np.float64)
    nz = areas > 0
    med_area = float(np.median(areas[nz])) if nz.any() else 0.0
    sk = geo.skeleton(dark)
    sk_len = float(sk.sum())
    mean_w = float(dark.sum()) / sk_len if sk_len > 0 else 0.0
    return int(n), med_area, mean_w


def _hist_peaks(gray, bins=64, min_share=0.002):
    """灰度直方图里占比超过 min_share 的窄峰个数（用 3 点局部极大判峰）。"""
    h, edges = np.histogram(gray.ravel(), bins=bins, range=(0, 255))
    share = h / max(1, int(gray.size))
    peaks = 0
    for i in range(1, len(share) - 1):
        if share[i] >= min_share and share[i] >= share[i - 1] and share[i] >= share[i + 1]:
            peaks += 1
    return peaks


def _quantised_color_stats(rgb, levels=16):
    """量化到 levels 级后的「前 6 色占比」与「最大单色占比」。"""
    q = (rgb.astype(np.int32) // (256 // levels)) * (256 // levels)
    flat = q.reshape(-1, 3)
    keys, counts = np.unique(flat, axis=0, return_counts=True)
    share = np.sort(counts)[::-1] / float(flat.shape[0])
    return float(share[:6].sum()), float(share[0]), int(len(share))


def detect_image_mode(rgb, cls_map=None, max_side=1024):
    """返回 ``(mode, evidence)``。优先级 halftone > lineart > flat > fullcolor。

    半调必须最先判：它的「网点」在 flat 判据下会被当成几个大色块（前 6 色占比
    很高），一旦被 flat 抢走，可制造性检查就永远不会跑。

    ``max_side`` 控制判别用的降采样上限（默认 1024）。实测：全分辨率 14.2M
    像素要 171 s，1024 上限下 <2 s，而 5 张真实图的判别结论**逐张相同**
    （见 ``tests/test_modes.py::test_detection_downscale_invariant``）。
    """
    rgb = np.asarray(rgb)
    # 高频能量必须在**原图**算（尺度不变性），其余在小图上算（性能）。
    hf = _hf_energy(_gray(rgb))
    small, k = _downscale_for_detection(rgb, max_side)
    g = _gray(small)
    s = _saturation(small)
    dark = (g < 160.0) & (s < 0.35)
    white_share = float((small.min(axis=2) > 232).mean())
    dark_share = float(dark.mean())
    n_dark, med_dark_area, stroke_small = _dark_structure(dark)
    # 回乘到原图像素尺：形状量按像素计，降采样除掉了 k
    stroke_px = stroke_small * float(k)
    med_dark_area *= float(k) * float(k)
    short_side = float(min(rgb.shape[0], rgb.shape[1]))
    stroke_frac = stroke_px / max(short_side, 1.0)
    peaks = _hist_peaks(g)
    top6, top1, ncolors = _quantised_color_stats(small)

    ev = {
        "detect_scale": int(k),
        "white_share": round(white_share, 5),
        "dark_share": round(dark_share, 5),
        "dark_stroke_w_px": round(stroke_px, 3),
        "dark_stroke_w_frac": round(stroke_frac, 6),
        "dark_components": int(n_dark),
        "dark_median_area_px2": round(med_dark_area, 2),
        "hf_energy": round(hf, 3),
        "hist_peaks": int(peaks),
        "top6_share": round(top6, 4),
        "max_color_share": round(top1, 4),
        "quant_colors": int(ncolors),
    }

    # 半调 = 「大量极小的暗点」。不要用「直方图 3~8 个窄峰」当判据：两色网点
    # 只有 1 个峰，会被判成 flat（合成图上实测）。
    dotted = (n_dark >= 300 and med_dark_area <= 40.0
              and white_share < 0.10)
    if dotted and hf > 6.0:
        mode = "halftone"
    elif (white_share > 0.50 and 0.004 <= dark_share <= 0.25
          and (stroke_frac <= 0.010 or stroke_px <= 8.0)):
        mode = "lineart"
    elif top6 > 0.90 and top1 > 0.30 and white_share < 0.50:
        mode = "flat"
    else:
        mode = "fullcolor"
    ev["reason"] = {
        "halftone": "大量细小暗点（网点）+ 高频能量高 + 几乎没有纯白",
        "lineart": "大面积纯白 + 少量细暗笔画",
        "flat": "前 6 色 >90% 且单色 >30%，无纯白底",
        "fullcolor": "其余（按五类语义处理）",
    }[mode]

    # ---- tonal_hint：连续调（照片级渲染）的**建议**，不改 mode ----------
    # 为什么不直接判 tonal：把「照片 vs 插画」做成自动判别，误判代价不对称 ——
    # 误判成 fullcolor 只是「按五类语义处理」（信息少但不会错）；
    # 误判成 tonal 会把扁平插画抖成麻点（画面直接坏掉）。
    # 所以检测器只**给建议**，由 cfg `imageMode:"tonal"` 显式启用。
    #
    # 判据（6 张真实样本上实测，只在小黄人上触发，基准/四图全不打中）：
    #   · 明度量化层级 >= 24（连续调的特征；02-lineart=2、03-saturated=5 被排除）
    #   · 相邻像素平均差 < 3.0（渐变平滑；04-halftone=18.0 被排除）
    #   · 中间调占比 > 0.35（主体有大量中间调；基准=0.152 被排除）
    _subj = ~((g > 228.0) & (s < 0.12))
    if not _subj.any():
        _subj = np.ones_like(g, bool)
    _L = g[_subj]
    _lv = int(len(np.unique((_L // 8).astype(int))))
    _grad = float(np.abs(np.diff(g, axis=0)).mean()) if g.shape[0] > 1 else 0.0
    _mid = float((( _L > 70.0) & (_L < 200.0)).mean())
    _hint = bool(_lv >= 24 and _grad < 3.0 and _mid > 0.35)
    ev["tonal_hint"] = {
        "suggest": _hint,
        "luma_levels": _lv,
        "mean_abs_grad": round(_grad, 2),
        "mid_tone_share": round(_mid, 3),
        "criteria": "levels>=24 and mean_abs_grad<3.0 and mid_tone_share>0.35",
        "note": ("这张图是连续调（照片级渲染），五类语义只会用它的一两种颜色。"
                 "若要保留明暗，设 cfg imageMode=\"tonal\"（明度→铜密度 + 梯度脊线）。"
                 ) if _hint else "非连续调，按当前 mode 即可",
    }
    # ---- padart_hint：沉金焊盘点阵 + 45° 斜线段的**建议**，不改 mode ------
    # 为什么不直接判 padart：与 tonal 完全同一条理由（代价不对称）。误判成
    # fullcolor 只是「按五类语义处理」；误判成 padart 会把平涂撞色/近白图铺成
    # 一片均匀网点 —— 比原来的色块更差，而且是不可逆的画面损坏。
    #
    # ⚠ 本 hint 只是**检测尺度上的快速预览**（`detect_scale` 见上，hf 不是尺度
    # 不变的量，所以这里记的是「该尺度下」的读数）。真正的裁定在
    # `art_padart._suitability()`：全分辨率、同一张图上、与点阵参数一起算，
    # 不满足时 `derive()` 直接返回 art=None 退回五类语义。两者判据同一套含义，
    # 但**门在 art_padart 里**，本 hint 不参与任何判定。
    #
    # 判据（4 张样本实测标定：渐变猫命中；基准板插画 / 平涂撞色 / 纯白图全不命中）：
    #   · 主体明度标准差 ≥ 15      —— 有层次可表达（纯色/近白图 std≈0）
    #   · 中间调占比 ≥ 0.35（70<L<200）
    #   · 高频像素占比 ≥ 0.02      —— 有细节可拆（平涂图只有色块边界）
    #   · 主色相占比 ≥ 0.80        —— 单色相 ⇒ 一种材料（沉金）能承载整个画面
    #   · 平均饱和度 ≤ 0.90        —— 纯饱和色（≈1.0）几乎只出现在平涂/矢量图上
    _gx = np.zeros_like(g)
    _gy = np.zeros_like(g)
    if g.shape[1] > 1:
        _gx[:, :-1] = np.abs(np.diff(g, axis=1))
    if g.shape[0] > 1:
        _gy[:-1, :] = np.abs(np.diff(g, axis=0))
    _gd = np.maximum(_gx, _gy)
    _pm = np.asarray(_subj, bool)
    _p_std = float(_L.std()) if _L.size else 0.0
    _p_mid = float(((_L > 70.0) & (_L < 200.0)).mean()) if _L.size else 0.0
    _p_hf = float((_gd[_pm] >= 8.0).mean()) if _pm.any() else 0.0
    _p_sat = float(s[_pm].mean()) if _pm.any() else 0.0
    # 主色相占比（30° 分桶；只看彩度 >0.25 的像素；没有彩度像素 ⇒ 灰度图，记 1.0）
    _mx = small.astype(np.float32).max(axis=2)
    _mn = small.astype(np.float32).min(axis=2)
    _d = np.maximum(_mx - _mn, 1e-6)
    _r = small[..., 0].astype(np.float32)
    _gg = small[..., 1].astype(np.float32)
    _bb = small[..., 2].astype(np.float32)
    _hue = np.zeros_like(_d)
    _m0 = (_mx == _r)
    _hue[_m0] = ((_gg - _bb) / _d)[_m0] % 6.0
    _m1 = (_mx == _gg) & (_mx != _r)
    _hue[_m1] = ((_bb - _r) / _d)[_m1] + 2.0
    _m2 = (_mx == _bb) & (_mx != _r) & (_mx != _gg)
    _hue[_m2] = ((_r - _gg) / _d)[_m2] + 4.0
    _hue = (_hue * 60.0) % 360.0
    _chrom = _pm & (s > 0.25)
    if _chrom.any() and float(_chrom.sum()) / max(int(_pm.sum()), 1) >= 0.05:
        _c = np.bincount((_hue[_chrom] // 30).astype(int) % 12,
                         minlength=12).astype(float)
        _p_hue = float((_c / _c.sum()).max())
    else:
        _p_hue = 1.0
    _p_ok = bool(_p_std >= 15.0 and _p_mid >= 0.35 and _p_hf >= 0.02
                 and _p_hue >= 0.80 and _p_sat <= 0.90)
    ev["padart_hint"] = {
        "suggest": _p_ok,
        "luma_std": round(_p_std, 3),
        "mid_tone_share": round(_p_mid, 4),
        "hf_share": round(_p_hf, 5),
        "hue_dominance": round(_p_hue, 4),
        "mean_saturation": round(_p_sat, 4),
        "measure_scale": int(k),
        "criteria": ("luma_std>=15 and mid_tone_share>=0.35 and hf_share>=0.02 and "
                     "hue_dominance>=0.80 and mean_saturation<=0.90"),
        "note": ("这张图是连续调、单色相、有细节可拆：适合用沉金焊盘点阵 + 45° 斜线段"
                 "表达（设 cfg imageMode=\"padart\"）。真正的适用性裁定在 "
                 "art_padart._suitability()（全分辨率、按实际 pitch 算块均值熵 + 色相"
                 "主导度），本 hint 只是检测尺度上的粗判，不参与任何判定。") if _p_ok else
                ("不建议 padart：明度层次/色相/细节结构不满足焊盘点阵成立的条件"
                 "（平涂撞色、多色相插画、近白图都会被它挡掉）。"),
    }
    return mode, ev


def lineart_silhouette(rgb, gap_px=45, close_px=None, strip_frame=True,
                       frame_edge_frac=0.05):
    """线描图 → (silhouette, ink, evidence)。

    三步，每一步都对应一个实测踩过的坑：

    1. ``ink`` = 暗且低饱和。阈值取明度 <160 而不是 <110：原图一条黑线受 JPEG
       与抗锯齿影响，灰度能差 40~50，卡太严会漏掉半条线（参考仓库
       make_lineart.py 的原话），表现为成品嘴唇处露底色 + 一圈碎点。
    2. ``strip_frame``：贴边闭合细框要摘掉。02-lineart 有一圈距边 20 px 的黑色
       发丝框，它把画面切成了「框外」和「框内」，框内全是背景却会被当成主体
       —— 这就是 inflate +87.5 pp 的直接来源。判据是「贴边 + 细长 + 占 ink
       15% 以上」，不是「只要贴边就删」（否则会把真的贴边的画删掉）。
    3. 闭运算连断口 + 填洞。线描图的线是断的，不连起来就取不出剪影；
       而线围出的内部是白的，不填洞就会被当丝印（参考仓库的同一处结论）。
    """
    rgb = np.asarray(rgb)
    g = _gray(rgb)
    s = _saturation(rgb)
    ink = ((g < 160.0) & (s < 0.35)).astype(np.uint8)
    ev = {"ink_share": round(float(ink.mean()), 5), "frame_stripped": False,
          "gaps_closed_px": int(gap_px), "fallback": None}

    if strip_frame and ink.any():
        lab, n = geo.label(ink, 8)
        if n:
            h, w = ink.shape
            edge = np.zeros_like(ink, bool)
            b = max(1, int(round(frame_edge_frac * min(h, w))))
            edge[:b, :] = True
            edge[-b:, :] = True
            edge[:, :b] = True
            edge[:, -b:] = True
            sizes = np.bincount(lab.ravel())
            total = float(sizes[1:].sum())
            for cid in range(1, n + 1):
                m = lab == cid
                if not m.any():
                    continue
                # 「贴边」= 该连通域有像素落在边框带里
                if not (m & edge).any():
                    continue
                ys, xs = np.nonzero(m)
                bw = float(xs.max() - xs.min() + 1)
                bh = float(ys.max() - ys.min() + 1)
                fill = float(m.sum()) / max(bw * bh, 1.0)
                if fill < 0.10 and float(sizes[cid]) / total > 0.15:
                    ink[m] = 0
                    ev["frame_stripped"] = True
                    ev["frame_area_px"] = int(sizes[cid])
                    ev["frame_fill"] = round(fill, 4)
                    break

    r = float(close_px) if close_px is not None else float(gap_px) * 0.5
    if ink.any() and r > 0:
        try:
            closed = geo.disc_close(ink, r)
            ev["close_kernel"] = "disc"
        except AttributeError:      # geo 还没有圆形结构元时的降级
            closed = geo.close(ink, r)
            ev["fallback"] = "square"
            ev["close_kernel"] = "square"
    else:
        closed = ink
    sil = closed.astype(np.uint8)
    lab, n = geo.label(sil, 8)
    if n > 1:
        sizes = np.bincount(lab.ravel())
        sizes[0] = 0
        sil = (lab == int(sizes.argmax())).astype(np.uint8)
    sil = geo.fill_holes(sil).astype(np.uint8)
    ev["silhouette_share"] = round(float(sil.mean()), 5)
    return sil, ink, ev


def halftone_feasibility(rgb, px_per_mm, min_feature_mm=0.127,
                         fab_max_mm=100.0, board_long_mm=None):
    """半调图的可制造性算术。

    半调不是「分色难」，是「网点小于蚀刻下限」。所以这里不做任何近似，只把
    网点点径换算成 mm，再和工艺下限比：这是唯一能回答「这张图现在能不能下单」
    的办法（调色板、平滑、分色都改变不了它）。
    """
    rgb = np.asarray(rgb)
    g = _gray(rgb)
    s = _saturation(rgb)
    dark = ((g < 160.0) & (s < 0.35)).astype(np.uint8)
    lab, n = geo.label(dark, 8)
    res = {"n_dots": int(n), "min_feature_mm": float(min_feature_mm),
           "px_per_mm": float(px_per_mm)}
    if n == 0:
        res.update({"dot_px": 0.0, "pitch_px": 0.0, "dot_mm": 0.0,
                    "pitch_mm": 0.0, "required_scale": 1.0,
                    "verdict": "ok", "reason": "没有暗网点，按普通图处理。"})
        return res
    # 面积与质心都用 bincount 一次算完（O(N)）。不要 `for cid: nonzero(lab==cid)`
    # —— 那是 O(n·N)，半调图动辄几万个网点，会直接卡死。
    flat = lab.ravel()
    areas = np.bincount(flat, minlength=n + 1)[1:].astype(np.float64)
    h, w = lab.shape
    ys = np.repeat(np.arange(h, dtype=np.float64), w)
    xs = np.tile(np.arange(w, dtype=np.float64), h)
    cnt = np.bincount(flat, minlength=n + 1)[1:].astype(np.float64)
    sumy = np.bincount(flat, weights=ys, minlength=n + 1)[1:]
    sumx = np.bincount(flat, weights=xs, minlength=n + 1)[1:]
    ok = cnt > 0
    cy = np.zeros(n)
    cx = np.zeros(n)
    cy[ok] = sumy[ok] / cnt[ok]
    cx[ok] = sumx[ok] / cnt[ok]
    areas = areas[ok]
    cy = cy[ok]
    cx = cx[ok]
    dot_px = float(2.0 * np.sqrt(np.median(areas) / np.pi)) if areas.size else 0.0

    # 网点间距：质心的最近邻距离中位数（网格分桶，避免 N×N 矩阵）
    pitch_px = 0.0
    if cy.size >= 2:
        cell = max(dot_px * 2.0, 4.0)
        buckets = {}
        for i in range(cy.size):
            buckets.setdefault((int(cy[i] // cell), int(cx[i] // cell)),
                               []).append(i)
        nn = []
        for i in range(cy.size):
            best = None
            by, bx = int(cy[i] // cell), int(cx[i] // cell)
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    for j in buckets.get((by + dy, bx + dx), ()):
                        if j == i:
                            continue
                        d = float(np.hypot(cy[i] - cy[j], cx[i] - cx[j]))
                        if best is None or d < best:
                            best = d
            if best is not None:
                nn.append(best)
        if nn:
            pitch_px = float(np.median(nn))

    dot_mm = dot_px / float(px_per_mm)
    pitch_mm = pitch_px / float(px_per_mm)
    need = float(min_feature_mm) / max(dot_mm, 1e-9)
    long_mm = float(board_long_mm) if board_long_mm else None
    if dot_mm >= float(min_feature_mm):
        verdict = "ok"
        reason = ("网点 %.3f mm >= 工艺下限 %.3f mm，可直接做。"
                  % (dot_mm, min_feature_mm))
    elif long_mm is not None and long_mm * need <= float(fab_max_mm):
        verdict = "needs_scale"
        reason = ("网点 %.3f mm < 下限 %.3f mm，需把成品放大 %.2f 倍"
                  "（长边 %.1f → %.1f mm，仍在 %.0f mm 档内）。"
                  % (dot_mm, min_feature_mm, need, long_mm, long_mm * need,
                     fab_max_mm))
    else:
        verdict = "impossible"
        extra = ("；即使放大 %.2f 倍，长边会到 %.1f mm，超过 %.0f mm 档。"
                 % (need, long_mm * need, fab_max_mm)) if long_mm else ""
        reason = ("网点 %.3f mm 只有工艺下限 %.3f mm 的 %.0f%%，"
                  "这张图的明暗是网点密度做的，补宽会把网点连成块、明暗全丢。%s"
                  % (dot_mm, min_feature_mm, 100.0 * dot_mm / float(min_feature_mm),
                     extra))
    res.update({"dot_px": round(dot_px, 3), "pitch_px": round(pitch_px, 3),
                "dot_mm": round(dot_mm, 5), "pitch_mm": round(pitch_mm, 5),
                "required_scale": round(need, 3), "verdict": verdict,
                "reason": reason})
    return res
