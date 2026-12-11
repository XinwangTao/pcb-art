# -*- coding: utf-8 -*-
"""线描图（line art）的图层语义：黑线是**要印出来的墨**，不是背景。

## 为什么需要这个模块

`s1_classify.classify()` 把暗像素判成 ``BLACK``，而 ``s2_binary.body_mask()``
把 ``cls != BLACK`` 当主体 —— 这个前提只对「满幅彩色插画」成立。线描图（白底 +
黑描边 + 少量实心黑）语义是**反的**：黑线恰恰是要印出来的东西。按旧语义它被当
背景整批丢掉，于是 GTL/GTS 都是 0 图元，`fabcheck` 报
``gerber.copper.empty`` / ``gerber.copper.thin`` / ``gerber.mask.top.empty``（实测：
`pcb-art/out/corpus/02-lineart`，GTL d01=0 / GTS d01=0 / 总铜图元 4）。

本模块由 `s2_binary` 的图类接缝调用（``cfg["imageMode"] == "auto"`` 且
``s1_meta.json.image_mode == "lineart"`` 时），**唯一接口是 `derive()`**。

## 语义映射（本模块的核心决策，附理由与读数）

1. **黑墨是"要印出来的东西"，但它在成品上分两路**（Lead 决议 2026-12-10）：
   **大面积实心墨 → ``gold``（露铜沉金）；细线墨 → ``white``（白色丝印）**。
   理由：参考实现 ``_tmp/pcb-art-board/scripts/make_lineart.py`` 的原话就是「黑线 →
   白丝印」；而艺术板的丝印是**画面的一部分**，不是位号。全部黑线都做铜会让 GTO
   恒空（fabcheck 的 ``gerber.silk.top.empty`` 是阻断），而全部做丝印会让 GTL/GTS
   恒空。这个分工在艺术板上是真实做法：金色块 + 白色线描。
   ``gold`` 还派生 GTS（``s3_art``: ``gts = dilate(gold) & erode(copper, inset)``），
   所以铜一侧仍非空（实测本图：solid 75.54 mm² / 1 个连通域）。
2. **阈值全部来自实测分布，不拍数**：骨架局部宽度（``geo.skeleton`` 处 ``2*EDT``）
   的**对数档直方图谷底**作「实心/线条」分界。本图实测（26 px/mm，11,613 个骨架
   像素）：线条 ≤0.60 mm 占 96.9%，``[0.60,0.90)`` 只有 12 px = 0.1% ＝谷底，
   实心发帽 ≥2.20 mm 占 2.5% ⇒ 阈值 ≈0.74 mm（``evidence.solid_threshold_derivation``
   里逐档打印）。
3. **细线去丝印还是留铜，按 s3 的丝印存活下限决定**：``s3_art`` 对丝印做了
   ``open_(silk, (silk_min_mm*0.5 + 0.5/px) * px)`` ＝半径 2.45 px @26 px/mm，
   等于把全宽 <0.188 mm 的笔画整条删掉（实测：微笑弧 0.172 mm 就是被这一步删的）。
   所以阈值取 ``2*(silk_min_mm/2 + 0.5/px)``：中位宽度 ≥ 它的线进 ``white``，
   不够的**留在铜里并记进 evidence**（本图：8 条 0.0769 mm 横线 + 1 条 0.172 mm
   微笑弧，共 3,725 px）—— 留在铜里的如果仍细于 ``min_feature_mm``，会被
   ``drop_unprintable`` 删掉并在 s2 报告里留读数。两条路都不许"悄悄消失"。
4. **白底（框内）不是丝印**：它是阻焊底色。``white`` 里放的只有第 3 条那批细线，
   绝不是 ``art & (cls == WHITE)``（旧语义下 GTO 有 1,339 个图元 = 整张纸都成丝印）。
5. **``art`` = 整张纸（外框内的封闭区域），不是人物剪影**。`modes.lineart_silhouette`
   给出的剪影是"填洞后的最大连通域"，本图头与身体之间有 50 源像素（≈71 工作像素）
   断口，closing 连不上 ⇒ 只留下其中一半（实测 art share 4.62%）。而 ``s6_dfm`` 的
   ``gko.frame`` 要求板框 bbox == 画面 frame，剪影做板会把图切掉且该门判红。所以
   这里用「非墨最大连通域 + 填洞」重建纸张区域（实测 art = 97.45% 画面 / bbox
   从 (9,9) 起 = 外框内缘），``board = dilate(art, board_margin_mm)`` 仍是整张 49.08
   × 60 mm 的板，与基线一致。
6. 外框本身**不算墨**：它贴在画面边上、在 ``art`` 之外（是纸张裁切线，不是画面内容）。
7. **``ink`` 的分账必须闭合**：``gold + white == ink & art``，残差记
   ``evidence.ink_accounting_residual_px``（必须为 0）。

## 为什么 s5 的 ``gold``/``white`` IoU 是 0.0（别读成"优化失败"）

``s5_preview`` 的 IoU 是拿**五类分色**（``cls``）比的：``gold`` 类只统计
``cls == GOLD`` 的像素。线描图里源图根本没有"金色"像素（``s1_meta.json``:
``gold 0 px``），而本模块的墨是从 ``BLACK``/灰线上**重新指派**成 gold/white 的，
不经过 ``cls == GOLD`` ⇒ 这两个 IoU 必然 0.0，它量的是"分色对不对"，不是"成品像不像"。
反映真实相似度的口径要绕开五类：拿 **ink 掩膜**（工作分辨率 RGB 阈值）与
**GTL/GTO 的 Gerber 回读光栅**做 IoU —— 脚本 `pcb-art/out/lineart/_checks/iou_check.py`，
读数落在 `pcb-art/work/lineart/iou_check.json`（实测：ink vs GTL∪GTO **0.8626**、
plan_gold vs GTL **0.9189**、plan_silk vs GTO **0.7497**、墨被成品覆盖 **95.79%**）。

## 工艺收敛不在这里做

`drop_unprintable` / `enforce_min_width` / `drop_specks` / `merge_narrow_gaps`
都在 `s2_binary` 之后跑，本模块**只给语义正确的掩膜**。`evidence` 里给出「按
`rules.min_feature_mm` 预计会被删掉多少连通域 / 多少像素 / 那些连通域多宽」，让工艺
风险在 s2 的 stdout 与 `s2_report.json` 里可见（`s2_binary` 目前把返回值里除 ``art``
之外的键当作角色名记进 ``rep["art_class"]["roles"]``，所以 ``evidence`` 也会出现在那个
列表里；这是 s2 的记账口径，本模块不改它）。

**墨的判据用工作分辨率 RGB，不只用 ``cls == BLACK``**：``s1_classify.classify()`` 把
「中性且 v>110」判成 WHITE，本图躯干内部 8 条**中灰横线（实测灰 ≈150）**因此在 cls 里
是白底。工作分辨率实测：该区间 ink（灰 <160 且饱和 <0.35）占 2.71%，而 ``cls==BLACK``
只占 0.36% —— 只用 cls 会丢 87% 的横线像素，**而且这种丢失在 s2 的读数里看不见**（铁律②）。
加上 RGB 之后这些细线会进 gold，再被 ``drop_unprintable`` 按工艺下限删掉 —— 于是
「为什么成品上没有横线」变成 s2 报告里一条有宽度的读数（0.05~0.08 mm < 0.127 mm），
而不是一片沉默。

⚠ 已知依赖缺口：``cache.py`` 里 ``s2_binary`` 的 ``inputs`` 只登记了
``s1_classmap.npy`` + ``s1_meta.json``，**没有** ``s1_rgb.png``。两者由 s1 同一次产出
（同一个 cache key），实际不会单独变化；但这是本模块引入的一条未登记输入。``cache.py``
不在本任务的写范围，所以这里显式记下，别让下一个人以为依赖表 == 事实。

## 配置（全部键都有默认值，缺键不崩）

``cfg["lineart"]``:
  ``gap_px``               (int, 45)   仅作记录/下游 s2 剪影用，本模块不重新闭合
  ``keep_frame``           (bool, False) True ⇒ 连贴边外框一起进 gold
  ``fill_sheet``           (bool, True)  False ⇒ art 不填洞（调试用，会把板挖空）
  ``solid_min_area_mm2``   (float, 0.0) >0 ⇒ 面积 ≥ 该值的墨块改归 ``navy``
  ``min_sheet_share``      (float, 0.05) 纸张区域太小 ⇒ 退回 s2 传进来的 art
  ``ink_from_rgb``         (bool, True)  False ⇒ 只用 ``cls==BLACK``（放弃灰笔画）
  ``ink_gray_max``         (float, 160) 与 ``modes.lineart_silhouette`` 的 ink 阈值同口径
  ``ink_sat_max``          (float, 0.35)
  ``split_ink``            (bool, True)  False ⇒ 全部墨进 gold、white 留空（旧行为）
  ``solid_threshold_mm``   ("auto"/mm)   实心块 / 线条的分界；auto = 骨架宽度直方图谷底
  ``silk_min_width_mm``    ("auto"/mm)   细线进丝印的门槛；auto = s3 开运算的存活下限
"""

import numpy as np

# 类别 id 与 s1_classify 的常量一致；这里**不 import s1_classify**：s2_binary 是
# 以 __main__ 跑的，本模块又是它动态 import 的，跨模块 import 会把 s1 再执行一遍。
BLACK, NAVY, MIDBLUE, WHITE, GOLD, DEEPBLUE, SKIN = 0, 1, 2, 3, 4, 5, 6

_DEFAULTS = {
    "gap_px": 45,
    "keep_frame": False,
    "fill_sheet": True,
    "solid_min_area_mm2": 0.0,
    "solid_role": "gold",
    "min_sheet_share": 0.05,
    # 墨的判据与 modes.lineart_silhouette 的 ink 阈值一致（灰 <160 且饱和 <0.35）。
    # 为什么不能只用 cls==BLACK：本图躯干内部有 8 条 **中灰横线**（实测灰 ≈150），
    # s1 的 legacy 规则把「中性且 v>110」判成 WHITE，所以它们在 cls 里是白底 ——
    # 只用 cls 会把 87% 的横线像素（工作分辨率实测：ink 2.71% 的区间里 cls==BLACK
    # 只占 0.36%）当背景丢掉，而且这种丢失在 s2 的读数里**完全不可见**（铁律②）。
    "ink_from_rgb": True,
    "ink_gray_max": 160.0,
    "ink_sat_max": 0.35,
    # 墨在「铜 / 丝印」之间怎么分（见 docstring §"墨分两路"）：
    #   ``solid_threshold_mm``  = "auto" ⇒ 从骨架局部宽度分布的最大间隙自动取
    #   ``silk_min_width_mm``   = "auto" ⇒ 取 s3 开运算的实际存活下限
    #                             （2*(silk_min_mm/2 + 0.5/px)，默认 0.188 mm@26px/mm）
    "solid_threshold_mm": "auto",
    "silk_min_width_mm": "auto",
    "split_ink": True,
}

# s1_classify 写出的工作分辨率 RGB（s2 自己也读这个文件）；dual 跑法带前缀。
_RGB_CANDIDATES = ("s1_rgb.png", "dual_top_s1_rgb.png", "dual_bottom_s1_rgb.png")


def _as_bool(v, d):
    if isinstance(v, bool):
        return v
    if v is None:
        return d
    if isinstance(v, (int, float)):
        return bool(v)
    s = str(v).strip().lower()
    if s in ("1", "true", "yes", "on"):
        return True
    if s in ("0", "false", "no", "off", ""):
        return False
    return d


def _as_float(v, d):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return float(d)
    return f if np.isfinite(f) else float(d)


def _read_cfg(cfg):
    """读 ``cfg["lineart"]``；任何缺键/坏值都回落到默认值（不许崩）。"""
    raw = (cfg or {}).get("lineart")
    if not isinstance(raw, dict):
        raw = {}
    o = dict(_DEFAULTS)
    o["gap_px"] = int(max(0, _as_float(raw.get("gap_px"), _DEFAULTS["gap_px"])))
    o["keep_frame"] = _as_bool(raw.get("keep_frame"), _DEFAULTS["keep_frame"])
    o["fill_sheet"] = _as_bool(raw.get("fill_sheet"), _DEFAULTS["fill_sheet"])
    o["solid_min_area_mm2"] = max(
        0.0, _as_float(raw.get("solid_min_area_mm2"),
                      _DEFAULTS["solid_min_area_mm2"]))
    role = str(raw.get("solid_role", _DEFAULTS["solid_role"]) or "").strip().lower()
    o["solid_role"] = role if role in ("gold", "navy") else "gold"
    o["min_sheet_share"] = max(
        0.0, min(0.95, _as_float(raw.get("min_sheet_share"),
                                 _DEFAULTS["min_sheet_share"])))
    o["ink_from_rgb"] = _as_bool(raw.get("ink_from_rgb"),
                                 _DEFAULTS["ink_from_rgb"])
    o["ink_gray_max"] = _as_float(raw.get("ink_gray_max"),
                                  _DEFAULTS["ink_gray_max"])
    o["ink_sat_max"] = max(0.0, min(1.0, _as_float(
        raw.get("ink_sat_max"), _DEFAULTS["ink_sat_max"])))
    o["split_ink"] = _as_bool(raw.get("split_ink"), _DEFAULTS["split_ink"])
    _st = raw.get("solid_threshold_mm", _DEFAULTS["solid_threshold_mm"])
    if isinstance(_st, str) and _st.strip().lower() in ("auto", ""):
        o["solid_threshold_mm"] = "auto"
    else:
        _v = _as_float(_st, 0.0)
        o["solid_threshold_mm"] = _v if _v > 0 else "auto"
    _sm = raw.get("silk_min_width_mm", _DEFAULTS["silk_min_width_mm"])
    if isinstance(_sm, str) and _sm.strip().lower() in ("auto", ""):
        o["silk_min_width_mm"] = "auto"
    else:
        _v = _as_float(_sm, 0.0)
        o["silk_min_width_mm"] = _v if _v > 0 else "auto"
    return o


def _load_work_rgb(shape):
    """读 s1 落在 ``pcb-art/work/`` 的工作分辨率 RGB；拿不到就返回 None。

    路径口径与 ``s2_binary`` 完全一致（它自己也是 ``os.path.join("pcb-art","work",...)``
    + ``s1_rgb.png`` / ``dual_{side}_s1_rgb.png``），所以 cwd 必须是运行根。
    **已知依赖缺口**：``cache.py`` 里 s2 的 ``inputs`` 只登记了 classmap + meta，没有
    这张 PNG。两者由 s1 同一次产出（同 key），实际不会单独变；但严格说这是本模块
    引入的一条未登记输入 —— cache.py 不在本任务写范围，故显式记在这里与 evidence。
    """
    import os
    try:
        from PIL import Image
    except ImportError:                      # 极简环境：退回 cls 语义，不崩
        return None
    want = tuple(int(v) for v in shape[:2])
    for name in _RGB_CANDIDATES:
        p = os.path.join("pcb-art", "work", name)
        if not os.path.exists(p):
            continue
        try:
            a = np.asarray(Image.open(p).convert("RGB"))
        except Exception:
            continue
        if tuple(a.shape[:2]) == want:
            return a
    return None


def _ink_from_rgb(rgb, gray_max, sat_max):
    """``modes._gray`` / ``modes._saturation`` 的同口径实现（就地不 import 它）。"""
    a = np.asarray(rgb).astype(np.float32)
    g = 0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]
    mx = a.max(axis=2)
    mn = a.min(axis=2)
    sat = np.where(mx > 1.0, (mx - mn) / np.maximum(mx, 1.0), 0.0)
    return (g < float(gray_max)) & (sat < float(sat_max))


def _largest_component(mask):
    """最大连通域（8 连通）；空掩膜回全 0。只依赖 numpy，不引 scipy。"""
    # geo 是仓库自带的最小形态学实现（s2_binary 已经在用），不引入新依赖。
    import geo
    m = np.ascontiguousarray((mask != 0).astype(np.uint8))
    if not m.any():
        return np.zeros_like(m)
    lab, n = geo.label(m, 8)
    if n <= 1:
        return m
    sizes = np.bincount(lab.ravel())
    sizes[0] = 0
    return (lab == int(sizes.argmax())).astype(np.uint8)


def _predicted_drops(mask, min_mm, px):
    """按 ``s2_binary.drop_unprintable`` 的判据预估会删掉多少（只读，不改 mask）。

    判据照抄：每个连通域取 ``2 * max(EDT) / px``（最宽处全宽），小于 ``min_mm``
    的整块删除。这里**不 import s2_binary**：它是 __main__，再 import 会二次执行。
    """
    import geo
    m = (mask != 0).astype(np.uint8)
    if not m.any() or px <= 0:
        return {"components": 0, "dropped": 0, "dropped_px": 0,
                "min_width_mm": 0.0}
    lab, n = geo.label(m, 8)
    dt = geo.edt(m)
    widest = np.zeros(n + 1, np.float64)
    np.maximum.at(widest, lab.ravel(), dt.ravel())
    w = 2.0 * widest / float(px)
    areas = np.bincount(lab.ravel())
    areas[0] = 0
    thin = np.zeros(n + 1, bool)
    thin[1:] = w[1:] < float(min_mm)
    dw = w[1:][thin[1:]]
    return {"components": int(n),
            "dropped": int(thin.sum()),
            "dropped_px": int(areas[thin].sum()),
            "dropped_width_mm_median": (round(float(np.median(dw)), 4)
                                        if dw.size else 0.0),
            "dropped_width_mm_max": (round(float(dw.max()), 4)
                                     if dw.size else 0.0),
            "min_width_mm": round(float(w[1:].min()), 4) if n else 0.0}


def _silk_survival_mm(cfg, px):
    """丝印在本流水线里**真正能存活**的最小全宽（mm）。

    `s3_art` 对丝印做了 ``open_(silk, (silk_min_mm*0.5 + 0.5/px) * px)`` —— 半径
    2.45 px @26 px/mm，等于把全宽 < 2*(0.075+0.0192)=0.188 mm 的笔画整条删掉
    （实测：微笑弧 0.172 mm 就是被这一步删的）。所以「留给丝印」的线必须
    ≥ 这个数，否则它既不在铜里、也不在丝印里，**而且没有任何报告会提到它**
    （铁律②）。这里就用 s3 自己的公式算出这个下限。
    """
    rules = (cfg or {}).get("rules") or {}
    silk_min = _as_float(rules.get("silk_min_mm"), 0.15)
    px = max(float(px), 1e-6)
    return max(silk_min, 2.0 * (silk_min * 0.5 + 0.5 / px))


_WIDTH_BINS = [0.05, 0.10, 0.15, 0.20, 0.30, 0.40, 0.60, 0.90,
               1.40, 2.20, 4.00, 8.00]


def _auto_solid_threshold_mm(widths_mm, silk_floor_mm=0.0):
    """从骨架局部宽度直方图的**谷底**取「实心块 / 线条」阈值（不拍数）。

    为什么不用「最大间隙」：像素量化把宽度切成 1/px 的台阶（26 px/mm ⇒ 0.0385 mm），
    实心块 medial axis 上的宽度是连续渐变的，相邻唯一值之间的差几乎都一样大 ⇒
    最大间隙会落在实心块内部（实测拍出 0.8077 mm，理由是 0.7692→0.8462 这个 0.077
    的假间隙）。改成看**样本数**：按对数档数骨架像素，取「非细线区间里样本最少的档」，
    它的几何中点就是分界。

    本图实测（26 px/mm，11613 个骨架像素）：线条 ≤0.60 mm 占 96.9%（11251 px），
    [0.60,0.90) 只有 12 px（0.1%）＝谷底，实心发帽 ≥2.20 mm 占 2.5%（292 px）。
    """
    w = np.asarray(widths_mm, np.float64)
    w = w[(w > 0) & (w < _WIDTH_BINS[-1])]
    if w.size < 8:
        return 1.0, {"method": "fallback: too few skeleton widths"}
    h, _ = np.histogram(w, bins=_WIDTH_BINS)
    best = None
    for i in range(len(h)):
        lo, hi = _WIDTH_BINS[i], _WIDTH_BINS[i + 1]
        mid = float(np.sqrt(lo * hi))
        if mid < max(0.25, float(silk_floor_mm) * 1.2):
            continue          # 只在线条之上找谷底，别把丝印存活下限当成实心块阈值
        if best is None or h[i] < h[best]:
            best = i
    if best is None:
        return 1.0, {"method": "fallback: no usable bin"}
    lo, hi = _WIDTH_BINS[best], _WIDTH_BINS[best + 1]
    thr = float(np.sqrt(lo * hi))
    return thr, {
        "method": "valley of skeleton local-width histogram (min count bin)",
        "histogram_mm": {f"{_WIDTH_BINS[i]:.2f}-{_WIDTH_BINS[i+1]:.2f}": int(h[i])
                         for i in range(len(h))},
        "valley_bin_mm": [lo, hi], "valley_px": int(h[best]),
        "skeleton_px": int(h.sum()),
        "line_share_below_mm": round(
            float(h[_WIDTH_BINS.index(lo) - 1:best].sum())
            / float(h.sum()), 4) if best > 0 else None}


def _split_ink(ink_art, cfg, px, o, ev):
    """把墨分成「实心块 → gold」与「细线 → white(silk)」两路。

    返回 ``(gold, white)``；两条都 ⊆ ink_art 且互不相交。
    """
    import geo
    half_mm = geo.edt(ink_art) / px                    # 每像素的局部半宽
    sk = geo.skeleton(ink_art) > 0
    widths = 2.0 * half_mm[sk]
    if widths.size:
        ev["skel_width_mm"] = {
            "p5": round(float(np.percentile(widths, 5)), 4),
            "p25": round(float(np.percentile(widths, 25)), 4),
            "p50": round(float(np.percentile(widths, 50)), 4),
            "p75": round(float(np.percentile(widths, 75)), 4),
            "p90": round(float(np.percentile(widths, 90)), 4),
            "p95": round(float(np.percentile(widths, 95)), 4),
            "p99": round(float(np.percentile(widths, 99)), 4),
            "max": round(float(widths.max()), 4),
        }

    # 丝印存活下限要先算：决定「细线"去哪里」，也决定谷底搜索的下界
    silk_thr = o["silk_min_width_mm"]
    if silk_thr == "auto":
        silk_thr = _silk_survival_mm(cfg, px)
    ev["silk_min_width_mm"] = round(float(silk_thr), 4)

    thr = o["solid_threshold_mm"]
    if thr == "auto":
        thr, thr_ev = _auto_solid_threshold_mm(widths, silk_floor_mm=silk_thr)
    else:
        thr_ev = {"method": "config"}
    ev["solid_threshold_mm"] = round(float(thr), 4)
    ev["solid_threshold_derivation"] = thr_ev

    r_px = float(thr) * 0.5 * px
    solid = geo.dilate(geo.open_(ink_art, r_px), r_px) & (ink_art != 0)
    solid = np.ascontiguousarray(solid.astype(np.uint8))
    thin = np.ascontiguousarray((ink_art & ~solid).astype(np.uint8))

    white = np.zeros_like(ink_art)
    kept_in_gold = []
    silk_comps = 0
    lab, n = geo.label(thin, 8)
    if n:
        full = 2.0 * half_mm
        for cid in range(1, int(n) + 1):
            m = (lab == cid)
            s = m & sk
            ww = full[s] if s.any() else full[m]
            if not ww.size:
                continue
            wmed = float(np.median(ww))
            if wmed >= silk_thr:
                white |= m
                silk_comps += 1
            else:
                kept_in_gold.append({"area_px": int(m.sum()),
                                     "width_mm": round(wmed, 4)})
    white = np.ascontiguousarray(white.astype(np.uint8))
    thin_gold = np.ascontiguousarray(
        (thin & ~white).astype(np.uint8))
    gold = np.ascontiguousarray(((solid != 0) | (thin_gold != 0)).astype(np.uint8))

    ev["ink_split"] = {
        "solid_mm2": round(float(solid.sum()) / (px * px), 3),
        "solid_components": int(geo.label(solid, 8)[1]) if solid.any() else 0,
        "thin_components": int(n),
        "silk_components": int(silk_comps),
        "silk_mm2": round(float(white.sum()) / (px * px), 3),
        # 按丝印存活下限留在铜里的线：必须可见，否则就是「悄悄消失」
        "kept_in_copper_because_thin": len(kept_in_gold),
        "kept_in_copper_widths_mm": sorted(
            {k["width_mm"] for k in kept_in_gold}),
        "kept_in_copper_px": int(sum(k["area_px"] for k in kept_in_gold)),
    }
    return gold, white


def derive(cls, art, cfg, px_per_mm):
    """线描图的图层来源。**这是本模块唯一的对外接口**（由 s2_binary 调用）。

    参数
      cls          (H,W) uint8 类别图：0=black 1=navy 2=midblue 3=white
                   4=gold 5=deepblue 6=skin
      art          (H,W) uint8 主体掩膜（s2 已用 ``modes.lineart_silhouette`` 算过
                   一份"人物剪影"；本模块按上面第 4 条理由通常**覆盖**它）
      cfg          整个 config dict（读 ``cfg["lineart"]``，缺键用默认值）
      px_per_mm    设计栅格（px/mm），用于把像素换成 mm 并给出可判读的证据

    返回 dict（值为 (H,W) uint8 {0,1}；没给的键走 s2 原有语义）
      ``art``      纸张 / 板内区域（覆盖 s2 的剪影）
      ``gold``     黑墨 = 露铜沉金（含实心块，除非 ``solid_min_area_mm2``>0）
      ``navy``     ``solid_min_area_mm2`` > 0 时，面积达标的大墨块
      ``white``    显式全 0：线描图没有独立丝印信息，不许硬造
      ``evidence`` 判据数值（同时打印一行，因为 s2 只把非 art 键记进 roles）
    """
    cls = np.asarray(cls)
    h, w = cls.shape[:2]
    px = float(px_per_mm) if px_per_mm else 0.0
    o = _read_cfg(cfg)
    ev = {"px_per_mm": round(px, 4), "shape": [int(h), int(w)],
          "cfg": {k: v for k, v in o.items()}, "reason": "ok"}

    zeros = np.zeros((h, w), np.uint8)
    # 墨：优先用工作分辨率 RGB 的线描阈值（灰 <160 且低饱和），拿不到才退回 cls==BLACK。
    # 只用 cls 会漏掉「中性偏灰」的笔画（本图躯干内部 8 条灰横线），而且漏得**看不见**。
    ink_cls = (cls == BLACK)
    ink = ink_cls
    ev["ink_source"] = "class"
    ev["ink_cls_black_px"] = int(ink_cls.sum())
    if o["ink_from_rgb"]:
        rgb = _load_work_rgb((h, w))
        if rgb is not None:
            ink_rgb = _ink_from_rgb(rgb, o["ink_gray_max"], o["ink_sat_max"])
            if ink_rgb.any():
                ink = ink_rgb
                ev["ink_source"] = "rgb"
                ev["ink_gray_max"] = o["ink_gray_max"]
                ev["ink_sat_max"] = o["ink_sat_max"]
                ev["ink_rgb_px"] = int(ink_rgb.sum())
                # cls==BLACK 之外的墨（灰笔画）：这就是「只看 cls 会丢多少」的读数
                ev["ink_not_in_cls_black_px"] = int((ink_rgb & ~ink_cls).sum())
            else:
                ev["reason"] = "rgb ink empty; fell back to class"
        else:
            ev["reason"] = "work rgb unavailable; fell back to class"
    ev["ink_share"] = round(float(ink.mean()), 5)
    ev["ink_px"] = int(ink.sum())
    if not ink.any() or px <= 0:
        ev["reason"] = "no ink or no px_per_mm" if ink.any() else "no ink"
        print(f"ART_LINEART=WARN {ev['reason']}; layers stay empty")
        return {"art": None, "gold": None, "white": None, "evidence": ev}

    # ---- art：外框内的封闭区域（= 整张纸）-------------------------------
    # ~ink 的最大连通域就是"框内"，但它是环形的（每条笔画都是它的洞）；
    # 不填洞的话 gold = ink & art = 空 —— 墨全在洞的边缘上。
    sheet = _largest_component(~ink)
    ev["sheet_share"] = round(float(sheet.mean()), 5)
    if o["fill_sheet"]:
        import geo
        art_out = np.ascontiguousarray(geo.fill_holes(sheet).astype(np.uint8))
    else:
        art_out = sheet
    ev["art_share"] = round(float(art_out.mean()), 5)

    fallback = False
    if float(art_out.mean()) < o["min_sheet_share"] and art is not None:
        # 纸张区域异常小（例如外框断了、最大连通域选错）⇒ 退回 s2 传来的 art，
        # 并把这个决定写进证据，不静默。
        art_prev = np.asarray(art).astype(np.uint8)
        if art_prev.shape == art_out.shape and art_prev.any():
            art_out = np.ascontiguousarray((art_prev != 0).astype(np.uint8))
            fallback = True
            ev["reason"] = "sheet too small; fell back to s2 art"
        else:
            ev["reason"] = "sheet too small and s2 art unusable; keeping sheet"
        ev["art_share"] = round(float(art_out.mean()), 5)
    ev["art_fallback_to_s2"] = bool(fallback)

    ys, xs = np.nonzero(art_out)
    ev["art_bbox_px"] = ([int(xs.min()), int(ys.min()),
                          int(xs.max()), int(ys.max())] if xs.size else [0, 0, 0, 0])
    ev["art_area_mm2"] = round(float(art_out.sum()) / (px * px), 3)

    # ---- ink 分两路：实心块 → gold，细线 → white(丝印) -------------------
    # 为什么线描图的黑线**同时**该出现在铜与丝印里（参考仓库 make_lineart.py
    # 的原话就是「黑线 → 白丝印」）：艺术板的丝印是画面的一部分，不是位号。
    # 完整黑线都做铜会让 GTO 恒空（fabcheck 的 gerber.silk.top.empty 是阻断），
    # 而「大面积实心 → 露铜沉金 / 细线 → 白色丝印」在艺术板上是真实做法。
    ink_art = np.ascontiguousarray((ink & (art_out != 0)).astype(np.uint8))
    white = zeros
    gold = ink_art
    if o["keep_frame"]:
        gold = np.ascontiguousarray(ink.astype(np.uint8))
        ink_art = gold
        ev["frame_kept"] = True
    if o["split_ink"] and ink_art.any() and px > 0:
        gold, white = _split_ink(ink_art, cfg, px, o, ev)
        # ink 分两路之后，两路合起来才是「全部墨」：任何一路都不许悄悄变小
        _lost = int(ink_art.sum()) - int(gold.sum()) - int(white.sum())
        ev["ink_accounting_residual_px"] = _lost
        if _lost != 0:
            ev["reason"] = "ink split lost %d px (should be 0)" % _lost
    ev["gold_px"] = int(gold.sum())
    ev["gold_share"] = round(float(gold.mean()), 5)
    ev["gold_area_mm2"] = round(float(gold.sum()) / (px * px), 3)
    ev["white_px"] = int(white.sum())
    ev["white_area_mm2"] = round(float(white.sum()) / (px * px), 3)

    navy = None
    if o["solid_min_area_mm2"] > 0.0 and gold.any():
        import geo
        lab, n = geo.label(gold, 8)
        if n:
            areas_px = np.bincount(lab.ravel())
            min_px = o["solid_min_area_mm2"] * px * px
            big = areas_px >= min_px
            big[0] = False
            solid = big[lab]
            navy = np.ascontiguousarray((solid).astype(np.uint8))
            gold = np.ascontiguousarray((gold & ~solid).astype(np.uint8))
            ev["solid_split"] = {
                "solid_min_area_mm2": o["solid_min_area_mm2"],
                "solid_role": o["solid_role"],
                "solid_components": int(sum(
                    1 for cid in range(1, int(n) + 1) if big[cid])),
                "solid_mm2": round(float(navy.sum()) / (px * px), 3),
                "line_mm2": round(float(gold.sum()) / (px * px), 3),
            }
            if o["solid_role"] == "gold":
                # 只记录、不改归属：gold 收回大块，保持"同一种墨"的语义
                gold = np.ascontiguousarray(
                    (gold | navy).astype(np.uint8))
                navy = None

    # ---- 工艺风险预估（只报告，不做收敛）--------------------------------
    rules = (cfg or {}).get("rules") or {}
    min_feat = _as_float(rules.get("min_feature_mm"), 0.127)
    ev["min_feature_mm"] = min_feat
    ev["pred_drop_gold"] = _predicted_drops(gold, min_feat, px)
    _silk_min = _as_float(rules.get("silk_min_mm"), 0.15)
    ev["silk_min_rule_mm"] = _silk_min
    ev["pred_drop_white"] = _predicted_drops(white, _silk_min, px)

    print("ART_LINEART=OK " + " ".join([
        f"ink_src={ev['ink_source']}",
        f"ink={int(ink_art.sum())}px",
        f"gray_not_cls={ev.get('ink_not_in_cls_black_px', 0)}px",
        f"art={ev['art_share']:.4f}", f"art_mm2={ev['art_area_mm2']}",
        f"solid_thr={ev.get('solid_threshold_mm')}mm"
        f"({(ev.get('solid_threshold_derivation') or {}).get('valley_bin_mm')})",
        f"gold_mm2={ev['gold_area_mm2']}",
        f"white_mm2={ev['white_area_mm2']}",
        f"silk_thr={ev.get('silk_min_width_mm')}mm",
        f"silk_comps={(ev.get('ink_split') or {}).get('silk_components', 0)}",
        f"kept_in_cu={(ev.get('ink_split') or {}).get('kept_in_copper_because_thin', 0)}"
        f"{(ev.get('ink_split') or {}).get('kept_in_copper_widths_mm') or ''}",
        f"pred_drop_gold={ev['pred_drop_gold']['dropped']}/"
        f"{ev['pred_drop_gold']['components']}comp "
        f"{ev['pred_drop_gold']['dropped_px']}px",
        f"min_feature={min_feat}mm",
        f"residual_px={ev.get('ink_accounting_residual_px', 'n/a')}",
        f"frame_kept={bool(ev.get('frame_kept', False))}",
        f"fallback={ev['art_fallback_to_s2']}",
    ]))

    out = {"art": art_out, "gold": gold, "white": white, "evidence": ev}
    if navy is not None and navy.any():
        out["navy"] = navy
    return out
