# -*- coding: utf-8 -*-
"""padart 图类：沉金焊盘点阵 + 45° 斜线段画细节。

为什么需要这个图类
==================
用户在 ``_pcb/cat/`` 上验证过一条与本流水线**不同**的表达方式：细节不用线条画，
用**焊盘**画。原话是「细节部分要用那种沉金的焊盘来画。可以用那种点和斜线来绘制，
就是来代替那种线条」。原因不是审美，是工艺：

* 走线 < 0.127 mm 做不出来（``rules.min_feature_mm``），而原图的眼睛、嘴、指缝
  细到 1~2 px，全被 ``drop_unprintable`` 丢掉 —— 于是「判据全绿、细节全没」；
* 焊盘的**最小尺寸下限比走线宽松**，且点阵天然能做半调（点径表示明度）；
* 一整排短斜段在视觉上仍然读作「一条线」，但每一段本身都是可制造的焊盘。

``_pcb/cat/`` 的实测基线（那条链用 venv + cv2/shapely，本模块**只许 numpy + PIL**，
所以是重写不是搬代码）：6006 点 / pitch 0.50,0.579 mm / dot 0.2045~0.42 mm /
min_gap 0.1284 mm / corr(填充率,亮度)=0.907；斜线 205 段 / lanes 3 条 /
min_gap 0.1272 mm。

返回契约
========
``derive(cls, art, cfg, px_per_mm) -> dict``（``s2_binary`` 的 ``art_*`` 接缝调用）：

  ``art``      主体掩膜，**原样沿用传入值**；**不适合时返回 None**（见下「退回」）
  ``navy``     有铜盖阻焊 = 点阵的**深色载体**
  ``midblue``  无铜（阻焊直接盖基材）；默认空，见 ``midblue_mode``
  ``gold``     沉金焊盘 = 点阵 + 斜线段（本模块的核心）
  ``white``    丝印高光
  ``evidence`` 全部实测读数（含 ``pads`` 矢量几何与 ``suitability`` 判定）

五条必须知道的实现真相
----------------------
1. **掩膜表达不了「点径 ∝ 亮度」**。``gold`` 只能是 (H,W) 掩膜（接缝只吃掩膜），
   所以点径信息在掩膜里必然退化。处理办法是**两条都记**：掩膜是「点覆盖到的像素」
   （给 s2 做层分配与面积统计），真正的矢量几何（圆心/半径、段的四角）写进
   ``evidence["pads"]``。谁要真几何就用 pads，别从掩膜反推。
2. **不许覆盖 art**。``s2`` 传进来的 art 是它自己算好的剪影（bgmodel 的边框连通
   背景 / lineart 的摘框剪影），s3 用 art 的 bbox 定板框。``art_tonal`` 的注释里
   记过一次实测代价：返回自己的 art 会让板框从 674 顶点剪影退化成 4 顶点矩形，
   而 S6 仍然全绿 —— 又是一次「通过但不对」。所以这里只**消费** art。
3. **深色载体（navy）不是装饰，它保护半调**。``s2`` 的
   ``merge_narrow_gaps(copper, ...)`` 会把 < 0.127 mm 的铜-铜缝**闭合成一块**。
   如果点与点之间是「无铜」，0.13 mm 的点缝会被它桥接、半调整片糊掉。
   让载体本身是铜（navy），点阵变成**阻焊开窗**（gold → GTS），缝就在阻焊层上，
   铜层是连通的 —— 这是本模块最容易被忽略、但决定成败的一处结构选择。
   置换代价见 ``evidence["s2_chain"]``。
4. **点径下限不是审美参数，是三条工艺算术取大**（见 ``ev["dot_floor"]``）：
   ``drop_specks`` 的 ``min_area_mm2=0.05`` ⇒ 直径 ≥ 2√(0.05/π)=0.2523 mm；
   ``enforce_min_width`` 的目标 0.19 mm；``min_size_mm=0.20``。
   低于它的点会被 s2 当碎点删掉或补宽 —— 那就不是我们画的东西了。
5. **不适合就退回，不硬画**。padart 只在「连续调 + 有明暗层次」的图上成立；
   平涂撞色、近白图、纯色图上铺满点阵 = 一片均匀网点，比五类语义更差。
   ``suitability`` 把判据量化并写进 evidence，不满足时 ``derive`` 返回
   ``{"art": None, ...}`` —— s2 的接缝对 ``art is None`` 与缺失的角色键都走
   「退回默认五类语义」，并在 stderr 打一条 WARN（见 ``_reject``）。

图类检测器**不自动判 padart**（与 ``tonal`` 同一条理由）：误判成 fullcolor 只是
信息少一点，误判成 padart 会把一张该用色块的图变成一片点阵。检测器只在
``modes.detect_image_mode`` 的 evidence 里给 ``padart_hint``，由 cfg
``imageMode:"padart"`` 显式启用。

⚠ 接线前提：``s1_classify.py:590`` 与 ``s2_binary.py:356/432/441`` 是
imageMode → art_* 模块的**字面量白名单**。这 4 处已按 lead 授权追加 ``padart``
（见 ``out/PADART-REPORT.md`` §接线），本模块本身不假设自己会被自动发现。
"""
import json
import math
import os
import sys

import numpy as np

__all__ = ["derive"]

# 与 tools/art_tonal.py 同一口径：读 s1 落在 pcb-art/work/ 的工作分辨率 RGB
_RGB_CANDIDATES = ("s1_rgb.png", "dual_top_s1_rgb.png", "dual_bottom_s1_rgb.png")

DEFAULTS = {
    # ---- brief 指定的键（全部有默认值，缺键不许崩）----
    "pitch_mm": 0.55,
    "dot_min_mm": 0.20,
    "dot_max_mm": 0.42,
    "tone_gain": 1.8,
    "normalize": "subject",
    "dash_len_mm": 0.80,
    "dash_w_mm": 0.25,
    "dash_gap_mm": 0.25,
    "angle_deg": 45.0,
    "min_gap_mm": 0.127,
    "min_size_mm": 0.20,
    "max_pads": 7200,
    # ---- 以下为本模块追加（同样全部有默认值）----
    "stagger": True,             # 奇偶行错开半个 pitch（六方最密）
    "normalize_lo_pct": 2.0,     # 主体内百分位拉伸
    "normalize_hi_pct": 98.0,
    "hf_quantile": 90.0,         # 斜线段的作用域：高频分位
    "hf_min": 4.0,               # 高频阈值绝对下限（灰阶差）
    "hf_blur_mm": 0.15,          # 高频判断的模糊半径
    "dash_cov_min": 0.55,        # 一段里线像素占比低于此不画（否则是噪点）
    "max_dashes": 1200,
    "merge_pads": 80,            # EDA 合并：80 个焊盘 → 1 个 Fill 图元
    "eda_layers": 2,             # 双面
    "eda_safe_fills": 180,       # EDA 客户端 240~320 个 Fill 就崩，取 180 留余量
    "midblue_mode": "off",       # off（默认，纯半调）| band（中间调改成无铜）
    "midblue_lo": 0.30,
    "midblue_hi": 0.55,
    "highlight_quantile": 99.0,
    "highlight_min_mm": 0.30,
    "highlight_max_share": 0.02,
    # 丝印（白）做成实块，并让点阵绕开它 —— 见 _silk_reserve() 的 docstring
    "silk_margin_mm": 0.10,      # 在 silk_min/2 之外再多膨胀，抗 s3 的二次开运算
    "silk_min_area_mm2": 0.30,   # 小于此的丝印块直接丢（太碎必然被啃）
    "silk_clear_mm": 0.08,       # 丝印离开阻焊开窗（rules.silk_to_mask_mm）
    "s2_compat": True,           # 按 s2 的 drop_specks/enforce_min_width 反推点径下限
    "s2_min_area_mm2": None,     # None ⇒ 读 rules.min_area_mm2
    "s2_copper_widen_mm": None,  # None ⇒ 读 rules.copper_widen_target_mm
    # ---- 是否适合 padart 的量化判据（阈值为 5 张样本实测后定的）----
    "suit_entropy_min": 2.5,      # 点阵要还原的色调档数（块均值直方图熵，bits）
    "suit_hue_dom_min": 0.80,     # 主色相占比（单色相 ⇒ 一种材料能承载画面）
    "suit_hf_share_min": 0.01,
    "suit_hf_share_max": 0.70,
    "suit_std_min": 15.0,         # 主体明度标准差下限（兜底 sanity）
    "suit_cells_min": 10,         # 可评估的块数下限（没有分母就不判）
    "force": False,               # 诊断用：跳过 suitable 判据（生产不要开）
    "rgb_path": None,            # 显式指定工作分辨率 RGB（隔离跑法结束后镜像被删时用）
    "evidence_path": None,       # 把 evidence 落盘的路径（不设则完全不写文件）
    "evidence_max_bytes": 2000000,
    "pads_sample": 200,
    "quiet": False,              # True 时不往 stderr 打 WARN（自测用）
}


# ---------------------------------------------------------------- 小工具
def _opts(cfg):
    """读 cfg['padart']，逐键套默认 + 类型收口（缺键/None 都不会崩）。"""
    raw = dict(DEFAULTS)
    raw.update((cfg or {}).get("padart") or {})
    out = {}
    for k, dflt in DEFAULTS.items():
        v = raw.get(k, dflt)
        if v is None and dflt is not None:
            v = dflt
        if isinstance(dflt, bool):
            out[k] = bool(v)
        elif isinstance(dflt, int) and not isinstance(dflt, bool):
            out[k] = int(v)
        elif isinstance(dflt, float):
            out[k] = float(v)
        else:
            out[k] = v
    for k in ("normalize", "midblue_mode"):
        out[k] = str(out[k] or DEFAULTS[k])
    out["rgb_path"] = str(out["rgb_path"]) if out["rgb_path"] else None
    out["evidence_path"] = (str(out["evidence_path"])
                            if out["evidence_path"] else None)
    out["s2_min_area_mm2"] = (None if out["s2_min_area_mm2"] is None
                              else float(out["s2_min_area_mm2"]))
    out["s2_copper_widen_mm"] = (None if out["s2_copper_widen_mm"] is None
                                 else float(out["s2_copper_widen_mm"]))
    return out


def _luma(rgb):
    a = np.asarray(rgb, dtype=np.float32)
    return 0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]


def _saturation(rgb):
    a = np.asarray(rgb, dtype=np.float32)
    mx = a.max(axis=2)
    mn = a.min(axis=2)
    return np.where(mx > 1.0, (mx - mn) / np.maximum(mx, 1.0), 0.0)


def _box_blur_u8(L, r_px):
    """半径 r_px 的方框模糊（PIL 的 BoxBlur；没有 PIL 就原样返回）。"""
    r = int(max(0, round(r_px)))
    if r < 1:
        return L.astype(np.float32)
    try:
        from PIL import Image, ImageFilter
        im = Image.fromarray(np.clip(L, 0, 255).astype(np.uint8))
        return np.asarray(im.filter(ImageFilter.BoxBlur(r))).astype(np.float32)
    except Exception:  # noqa: BLE001 - 模糊失败不该让整段失败，只是阈变粗
        return L.astype(np.float32)


def _load_rgb(shape, cfg, o):
    """读工作分辨率 RGB。拿不到返回 (None, meta) —— **不抛**，退回 cls 语义。"""
    try:
        from PIL import Image
    except Exception:
        return None, {"rgb": "unavailable", "reason": "PIL missing"}
    cands = ([o["rgb_path"]] if o["rgb_path"] else
             [os.path.join("pcb-art", "work", n) for n in _RGB_CANDIDATES])
    for p in cands:
        if not p or not os.path.exists(p):
            continue
        try:
            a = np.asarray(Image.open(p).convert("RGB"))
            if a.shape[:2] == shape:
                return a, {"rgb": "ok", "path": p, "shape": list(a.shape[:2])}
            return None, {"rgb": "shape-mismatch", "path": p,
                          "got": list(a.shape[:2]), "want": list(shape)}
        except Exception as exc:  # noqa: BLE001
            return None, {"rgb": "error", "path": p, "reason": str(exc)}
    return None, {"rgb": "not-found", "candidates": cands}


def _tone(L, art, o):
    """明度 → [0,1] 的「该多亮」场（主体内百分位拉伸 + tone_gain）。"""
    Lf = np.asarray(L, np.float32)
    lo, hi = 0.0, 255.0
    if o["normalize"] == "subject" and art.any():
        lo, hi = np.percentile(Lf[art], [o["normalize_lo_pct"],
                                         o["normalize_hi_pct"]])
    elif o["normalize"] == "global":
        lo, hi = np.percentile(Lf, [o["normalize_lo_pct"], o["normalize_hi_pct"]])
    span = float(hi) - float(lo)
    if span < 1e-3:                    # 全平（纯色/纯白）：给 1 灰阶的等效跨度
        span = 1.0
    t = np.clip((Lf - float(lo)) / span, 0.0, 1.0)
    raw = t[art] if art.any() else np.array([0.0], np.float32)
    if abs(o["tone_gain"] - 1.0) > 1e-9:
        t = np.clip(0.5 + (t - 0.5) * o["tone_gain"], 0.0, 1.0)
    t[~art] = 0.0
    post = t[art] if art.any() else np.array([0.0], np.float32)
    st = {"mode": o["normalize"], "lo": round(float(lo), 3),
          "hi": round(float(hi), 3), "span": round(span, 3),
          "tone_gain": o["tone_gain"],
          "mean_before": round(float(raw.mean()), 4),
          "std_before": round(float(raw.std()), 4),
          "mean_after": round(float(post.mean()), 4),
          "std_after": round(float(post.std()), 4),
          "std_ratio": (round(float(post.std() / raw.std()), 3)
                        if float(raw.std()) > 1e-9 else None)}
    return t, st


def _rot(px_x, px_y, ang_deg):
    """像素坐标 → 旋转坐标 (u 沿斜线段方向, v 跨道)。y 向下，与图一致。"""
    a = math.radians(float(ang_deg))
    c, s = math.cos(a), math.sin(a)
    u = px_x * c + px_y * s
    v = -px_x * s + px_y * c
    return u, v


def _unrot(u, v, ang_deg):
    """``_rot`` 的逆（同一 ang 下 x = u·c - v·s, y = u·s + v·c）。"""
    a = math.radians(float(ang_deg))
    c, s = math.cos(a), math.sin(a)
    return u * c - v * s, u * s + v * c


# ---------------------------------------------------------------- 适用性
def _hue_dominance(rgb, art, S):
    """主色相占比：色相按 30° 分 12 桶，取占比最大的那桶（只看彩度 >0.25 的像素）。

    为什么这是判据而不是审美：padart 用**一种材料**（沉金）表达整个画面，
    所以只有当画面的信息集中在单一色相上时，它才承载得住。多色相插画（基准板：
    深蓝 0.536 / 金黄 0.232 / 青 0.155）该走五类语义 —— 每种色相一种材料。
    灰度图没有彩度像素，视为「单色相」（占比记 1.0）。
    """
    a = np.asarray(rgb, dtype=np.float32) / 255.0
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    mx, mn = a.max(axis=2), a.min(axis=2)
    d = np.maximum(mx - mn, 1e-6)
    h = np.zeros_like(mx)
    m = (mx == r)
    h[m] = ((g - b) / d)[m] % 6.0
    m = (mx == g) & (mx != r)
    h[m] = ((b - r) / d)[m] + 2.0
    m = (mx == b) & (mx != r) & (mx != g)
    h[m] = ((r - g) / d)[m] + 4.0
    h = (h * 60.0) % 360.0
    chrom = art & (S > 0.25)
    chrom_share = float(chrom.sum()) / max(int(art.sum()), 1)
    if not chrom.any() or chrom_share < 0.05:
        return 1.0, round(chrom_share, 4)
    cnt = np.bincount((h[chrom] // 30).astype(int) % 12, minlength=12).astype(float)
    return float((cnt / cnt.sum()).max()), round(chrom_share, 4)


def _tone_entropy(L, art, cell_px):
    """块均值直方图的香农熵（bits）：点阵真正需要还原多少档色调。

    为什么不用「明度量化层级」：一张两色平涂图，它**边缘上的抗锯齿**会横跨整个
    明度区间，`unique(L//8)` 能读到 20 多级 —— 实测 03-saturated 就是这样（23 级），
    而它只有两个色（#00c0a0 84% / #200040 11%）。块均值把边缘平均掉，剩下
    「每个点位该有多亮」这一个量，它的直方图才是点阵要复现的东西：
    03-saturated 熵 1.16 bit，渐变猫 4.14 bit（实测，见 PADART-REPORT.md）。
    """
    H, W = L.shape
    ny, nx = H // cell_px, W // cell_px
    if ny < 1 or nx < 1:
        return None, {"cells": 0, "cell_px": int(cell_px),
                      "note": "cell 数 < 1，不判"}
    hh, ww = ny * cell_px, nx * cell_px
    a = art[:hh, :ww].reshape(ny, cell_px, nx, cell_px)
    l = L[:hh, :ww].astype(np.float32).reshape(ny, cell_px, nx, cell_px)
    cov = a.mean(axis=(1, 3))
    mean = (np.where(a > 0, l, 0.0).sum(axis=(1, 3))
            / np.maximum(a.sum(axis=(1, 3)), 1.0))
    sel = cov >= 0.8
    n = int(sel.sum())
    if n < 10:
        return None, {"cells": n, "cell_px": int(cell_px),
                      "note": "主体覆盖 ≥80% 的块少于 10 个，不判（没有分母）"}
    v = mean[sel]
    hist, _ = np.histogram(v, bins=32, range=(0.0, 256.0))
    p = hist / float(hist.sum())
    p = p[p > 0]
    ent = float(-(p * np.log2(p)).sum())
    return round(ent, 3), {"cells": n, "cell_px": int(cell_px),
                           "entropy_bits": round(ent, 3),
                           "top4_bin_share": round(
                               float(np.sort(hist)[::-1][:4].sum()) / hist.sum(), 4),
                           "bins_ge_1pct": int((hist / float(hist.sum())
                                                >= 0.01).sum())}


def _suitability(L, rgb, art, o, hf_share, px):
    """这张图该不该用 padart。返回 (suitable: bool, dict)。

    四条判据，每条都针对一种「硬画会变坏」的情形（阈值见 DEFAULTS，实测标定）：

    * ``tone_entropy ≥ 2.5``：点阵要还原的色调档数。平涂撞色只有 1~1.5 bit
      （03-saturated 实测 1.156），铺满点阵 = 一片均匀网点，比色块更差。
    * ``hue_dominance ≥ 0.80``：画面信息集中在单一色相（渐变猫 0.985）。多色相
      插画（基准板 0.536）用五类语义能给出每种材料，padart 只会把它拍平。
    * ``hf_share ∈ [0.01, 0.70]``：有细节可拆（斜线段的作用域），但不是网点图/噪点图。
    * ``luma_std ≥ 15`` + ``cells ≥ 10``：有明暗跨度、且样本够（没有分母就不判）。

    全都是**可复算的读数**，写在 evidence 的 ``suitability.metrics`` 里。
    """
    if not art.any():
        return False, {"suitable": False, "reason": "no-subject: 主体掩码为空",
                       "metrics": {}}
    Ls = L[art]
    S = _saturation(rgb)
    hue_dom, chrom_share = _hue_dominance(rgb, art, S)
    cell_px = max(4, int(round(o["pitch_mm"] * px)))
    ent, ent_stat = _tone_entropy(L, art, cell_px)
    std = float(Ls.std())
    checks = {
        "tone_entropy": (ent is not None and ent >= o["suit_entropy_min"],
                         ent, "≥ %.2f bit" % o["suit_entropy_min"]),
        "hue_dominance": (hue_dom >= o["suit_hue_dom_min"], round(hue_dom, 4),
                          "≥ %.2f" % o["suit_hue_dom_min"]),
        "hf_share": (o["suit_hf_share_min"] <= hf_share <= o["suit_hf_share_max"],
                     round(float(hf_share), 5),
                     "[%.3f, %.2f]" % (o["suit_hf_share_min"],
                                       o["suit_hf_share_max"])),
        "luma_std": (std >= o["suit_std_min"], round(std, 3),
                     "≥ %.1f" % o["suit_std_min"]),
        "cells": (int(ent_stat.get("cells", 0)) >= o["suit_cells_min"],
                  int(ent_stat.get("cells", 0)), "≥ %d" % o["suit_cells_min"]),
    }
    fails = [k for k, v in checks.items() if not v[0]]
    ok = not fails
    ev = {"suitable": bool(ok),
          "metrics": {k: v[1] for k, v in checks.items()},
          "criteria": {k: v[2] for k, v in checks.items()},
          "failed": fails,
          "chromatic_share": chrom_share,
          "tone_entropy_stat": ent_stat,
          "rule": ("连续调（熵够高）+ 单一色相 + 有细节可拆 + 有明暗跨度"
                   " ⇒ 才用沉金焊盘点阵表达；否则走五类语义"),
          "calibration": ("阈值由 4 张样本实测标定（渐变猫 / 03-saturated / "
                          "基准板 source.jpg / 纯白 64×64），不是通用常数；"
                          "换题材请先看 metrics 再调 suit_* 键"),
          "note": "判定是**建议性门**：由 cfg imageMode='padart' 显式启用；force=True 可跳过（仅诊断）"}
    if not ok:
        ev["reason"] = "不满足 " + "、".join(
            "%s=%s（要求 %s）" % (k, checks[k][1], checks[k][2]) for k in fails)
    return ok, ev


def _reject(o, ev, why):
    """不适合 → 返回 art=None，让 s2 退回默认五类语义（并在 stderr 明说）。"""
    ev["fallback"] = "unsuitable: " + why
    ev["ok_gap"] = None       # 没有样本 ≠ 通过（AGENTS.md 铁律②）
    ev["ok_size"] = None
    ev["ok_gap_reason"] = "pads=0：没有可测的焊盘对，不判通过也不判失败"
    ev["ok_size_reason"] = "pads=0：没有可测的焊盘"
    if not o["quiet"]:
        print("S2=WARN padart: %s；退回默认五类语义（不硬画点阵）" % why,
              file=sys.stderr)
    _write_evidence(o, ev)
    return {"art": None, "evidence": ev}


# ---------------------------------------------------------------- 斜线段
def _dashes(line_mask, o, px):
    """把线状细节拆成 45° 短段。返回 (list of dict, stats)。

    做法是**按道（lane）切**，不是逐条跟踪线：把像素投影到旋转坐标 (u,v)，
    ``v`` 按 ``dash_w+dash_gap`` 分道，每道里沿 ``u`` 以 ``dash_len+dash_gap``
    为步长放候选段，段内「线像素占比 ≥ dash_cov_min」才落地。

    为什么不用「先跟踪线再打断」：numpy 里没有骨架级线跟踪（cv2 不许用），
    而按道切天然满足两个方向的最小间隙都是**布局算出来的**（道间 = dash_gap、
    段间 = dash_gap），不是事后量出来再补的。
    """
    H, W = line_mask.shape
    ys, xs = np.nonzero(line_mask)
    stat = {"lanes_available": 0, "lanes_used": 0, "candidates": 0,
            "n_dashes": 0, "dash_capped": False, "coverage": 0.0,
            "line_px": int(len(ys))}
    if len(ys) == 0:
        return [], stat

    len_px = max(2.0, o["dash_len_mm"] * px)
    w_px = max(2.0, o["dash_w_mm"] * px)
    gap_px = max(0.5, o["dash_gap_mm"] * px)
    lane_pitch = w_px + gap_px           # 道距 = 段宽 + 道间空隙
    stride = len_px + gap_px

    u, v = _rot(xs.astype(np.float32), ys.astype(np.float32), o["angle_deg"])
    lane = np.floor(v / lane_pitch).astype(np.int32)
    lanes = np.unique(lane)
    stat["lanes_available"] = int(lanes.size)

    area_px = len_px * w_px
    cand = []          # (lane, u0, coverage, v_center)
    for ln in lanes:
        sel = lane == ln
        if not sel.any():
            continue
        us = np.sort(u[sel])
        u_lo, u_hi = float(us[0]), float(us[-1])
        v_c = (float(ln) + 0.5) * lane_pitch
        # 奇偶道错开半个步长：否则所有道的段横向对齐，读起来像栅栏
        u0 = u_lo - stride + (int(ln) % 2) * 0.5 * stride
        while u0 < u_hi:
            i0 = int(np.searchsorted(us, u0, "left"))
            i1 = int(np.searchsorted(us, u0 + len_px, "right"))
            cov = (i1 - i0) / area_px
            if cov >= o["dash_cov_min"]:
                cand.append((int(ln), float(u0), float(cov), float(v_c)))
            u0 += stride
    stat["candidates"] = len(cand)
    if not cand:
        return [], stat

    if len(cand) > o["max_dashes"]:
        # 超限：留覆盖最好的那些（不是随便丢前面的）
        cand.sort(key=lambda c: (-c[2], c[0], c[1]))
        cand = cand[:o["max_dashes"]]
        stat["dash_capped"] = True
    cand.sort(key=lambda c: (c[0], c[1]))

    out = []
    for ln, u0, cov, v_c in cand:
        x_c, y_c = _unrot(u0 + len_px * 0.5, v_c, o["angle_deg"])
        if not (0 <= x_c < W and 0 <= y_c < H):
            continue
        out.append({"t": "d", "x": float(x_c), "y": float(y_c),
                    "ang": float(o["angle_deg"]), "len": len_px, "w": w_px,
                    "_cov": round(cov, 4), "_lane": ln})
    stat["lanes_used"] = int(len(set(d["_lane"] for d in out)))
    stat["n_dashes"] = len(out)
    stat["coverage"] = (round(float(np.mean([d["_cov"] for d in out])), 4)
                        if out else 0.0)
    stat.update({"len_px": round(len_px, 2), "w_px": round(w_px, 2),
                 "gap_px": round(gap_px, 2),
                 "lane_pitch_px": round(lane_pitch, 2),
                 "stride_px": round(stride, 2)})
    return out, stat


# ---------------------------------------------------------------- 点阵规划
def _grid_centers(art, pitch_px, stagger):
    """规则点阵的候选圆心（像素整数坐标）。奇偶行错开半个 pitch。"""
    H, W = art.shape
    ny = int(math.floor(H / pitch_px))
    nx = int(math.floor(W / pitch_px))
    if ny < 1 or nx < 1:
        return np.zeros(0, np.int32), np.zeros(0, np.int32)
    rows = np.arange(ny)
    cy = np.clip(np.floor((rows + 0.5) * pitch_px).astype(np.int32), 0, H - 1)
    even_x = np.clip(np.floor((np.arange(nx) + 0.5) * pitch_px).astype(np.int32),
                     0, W - 1)
    odd_x = np.clip(np.floor((np.arange(nx) + 1.0) * pitch_px).astype(np.int32),
                    0, W - 1)
    out_y, out_x = [], []
    for i in range(ny):
        xx = odd_x if (stagger and (i % 2)) else even_x
        keep = art[cy[i], xx]
        if not keep.any():
            continue
        out_y.append(np.full(int(keep.sum()), int(cy[i]), np.int32))
        out_x.append(xx[keep].astype(np.int32))
    if not out_y:
        return np.zeros(0, np.int32), np.zeros(0, np.int32)
    return np.concatenate(out_y), np.concatenate(out_x)


def _fills(pads, merge, layers):
    """EDA 图元数：每 merge 个焊盘合并成 1 个 Fill，双层再加倍。"""
    n = int(max(0, pads))
    return int(math.ceil(n / float(max(1, merge))) * max(1, layers))


# ---------------------------------------------------------------- 落地/度量
def _stamp_disc(mask, cy, cx, r):
    H, W = mask.shape
    y0 = max(0, int(math.floor(cy - r)))
    y1 = min(H, int(math.ceil(cy + r)) + 1)
    x0 = max(0, int(math.floor(cx - r)))
    x1 = min(W, int(math.ceil(cx + r)) + 1)
    if y1 <= y0 or x1 <= x0:
        return 0
    yy = np.arange(y0, y1, dtype=np.float32)[:, None] - cy
    xx = np.arange(x0, x1, dtype=np.float32)[None, :] - cx
    m = (yy * yy + xx * xx) <= r * r
    mask[y0:y1, x0:x1] |= m
    return int(m.sum())


def _stamp_rect(mask, cy, cx, hl, hw, ang_deg):
    """旋转矩形（中心 (cx,cy)、半长 hl、半宽 hw、方向 ang）→ 掩膜。

    bbox 用解析半宽：|hl·c| + |hw·s|（x 向）、|hl·s| + |hw·c|（y 向）。
    像素判定用与 ``_rot`` 完全相同的旋转式，所以掩膜与 ``pads`` 里的
    矢量几何是**同一套坐标**（不然量出来的间隙是假的）。
    """
    H, W = mask.shape
    a = math.radians(float(ang_deg))
    c, s = math.cos(a), math.sin(a)
    ex = abs(hl * c) + abs(hw * s)
    ey = abs(hl * s) + abs(hw * c)
    y0 = max(0, int(math.floor(cy - ey)))
    y1 = min(H, int(math.ceil(cy + ey)) + 1)
    x0 = max(0, int(math.floor(cx - ex)))
    x1 = min(W, int(math.ceil(cx + ex)) + 1)
    if y1 <= y0 or x1 <= x0:
        return 0
    yy = np.arange(y0, y1, dtype=np.float32)[:, None] - cy
    xx = np.arange(x0, x1, dtype=np.float32)[None, :] - cx
    uu = xx * c + yy * s
    vv = -xx * s + yy * c
    m = (np.abs(uu) <= hl) & (np.abs(vv) <= hw)
    mask[y0:y1, x0:x1] |= m
    return int(m.sum())


def _gap_dot_rect(du, dv, r, ru, rv, rhl, rhw):
    """点 → 旋转矩形的最小间隙（旋转坐标里矩形轴对齐，距离可精确算）。"""
    dx = abs(du - ru) - rhl
    dy = abs(dv - rv) - rhw
    outside = math.hypot(max(dx, 0.0), max(dy, 0.0))
    inside = min(max(dx, dy), 0.0)     # 点落在矩形内时是负的「深入量」
    return outside + inside - r


def _audit(dots_uv, dots_r, dash_uv, dash_hlw):
    """精确测量所有焊盘对的最小间隙（px）。返回 (min_gap_px, stats)。

    三种组合在**旋转坐标**里算，都是解析精确值（不是像素近似）：
      dot-dot  : 圆心距 - r1 - r2
      dot-rect : 点到轴对齐矩形的距离 - r
      rect-rect: max(|Δu|-(l1+l2)/2, |Δv|-(w1+w2)/2)  ← 轴对齐矩形分离轴，精确
    """
    du, dv = dots_uv
    ru, rv = dash_uv
    rhl, rhw = dash_hlw
    nd, nr = int(len(dots_r)), int(len(ru))
    if nd + nr < 2:
        return None, {"pairs_checked": 0, "bad_pairs": 0, "bad": [],
                      "note": "少于 2 个焊盘：没有样本 ≠ 通过"}
    min_gap = None
    pairs = 0
    bad = []

    def _upd(g):
        nonlocal min_gap
        min_gap = g if min_gap is None else min(min_gap, g)

    # dot-dot：分桶后只查 3×3 邻桶（不做 N×N 全距矩阵）
    if nd >= 2:
        cell = max(float(np.mean(dots_r)) * 2.0 + 1.0, 8.0)
        keys = np.floor(np.stack([du, dv], 1) / cell).astype(np.int64)
        buckets = {}
        for i in range(nd):
            buckets.setdefault((int(keys[i, 0]), int(keys[i, 1])), []).append(i)
        for i in range(nd):
            kx, ky = int(keys[i, 0]), int(keys[i, 1])
            for ox in (-1, 0, 1):
                for oy in (-1, 0, 1):
                    for j in buckets.get((kx + ox, ky + oy), ()):
                        if j <= i:
                            continue
                        pairs += 1
                        g = (math.hypot(du[i] - du[j], dv[i] - dv[j])
                             - dots_r[i] - dots_r[j])
                        _upd(g)
                        if g < 0.0 and len(bad) < 4000:
                            bad.append({"kind": "dot-dot", "i": int(i),
                                        "j": int(j), "gap_px": round(g, 3)})

    # dot-rect
    if nr and nd:
        rmax = float(np.max(dots_r))
        for k in range(nr):
            m = ((np.abs(du - ru[k]) <= rhl[k] + rmax + 2.0) &
                 (np.abs(dv - rv[k]) <= rhw[k] + rmax + 2.0))
            for i in np.flatnonzero(m):
                pairs += 1
                g = _gap_dot_rect(float(du[i]), float(dv[i]), float(dots_r[i]),
                                  float(ru[k]), float(rv[k]),
                                  float(rhl[k]), float(rhw[k]))
                _upd(g)
                if g < 0.0 and len(bad) < 4000:
                    bad.append({"kind": "dot-dash", "i": int(i), "k": int(k),
                                "gap_px": round(g, 3)})

    # rect-rect（解析分离轴；n_dash 上限 1200 ⇒ 最坏 0.72 M 对，向量化足够快）
    if nr >= 2:
        for a_i in range(nr):
            dd = np.maximum(np.abs(ru - ru[a_i]) - (rhl + rhl[a_i]),
                            np.abs(rv - rv[a_i]) - (rhw + rhw[a_i]))
            dd = dd[np.arange(nr) > a_i]
            pairs += int(dd.size)
            if dd.size:
                g = float(dd.min())
                _upd(g)
                if g < 0.0 and len(bad) < 4000:
                    bad.append({"kind": "dash-dash", "a": int(a_i),
                                "gap_px": round(g, 3)})
    return min_gap, {"pairs_checked": int(pairs), "bad_pairs": len(bad),
                     "bad": bad}


# ---------------------------------------------------------------- 主入口
def derive(cls, art, cfg, px_per_mm):
    """沉金焊盘点阵 + 斜线段画细节（``s2_binary`` 的 art_* 接缝入口）。"""
    cls = np.asarray(cls)
    if cls.ndim != 2:
        raise ValueError("cls must be 2-D (H,W), got %r" % (cls.shape,))
    art_in = np.asarray(art).astype(bool)
    if art_in.shape != cls.shape:
        raise ValueError("art %r and cls %r disagree on shape"
                         % (art_in.shape, cls.shape))
    H, W = cls.shape
    px = float(px_per_mm) if px_per_mm else 40.0
    if px <= 0:
        px = 40.0
    o = _opts(cfg)
    rules = (cfg or {}).get("rules") or {}
    min_feat = float(rules.get("min_feature_mm", 0.127))
    # 工艺下限是**地板**：config 把它写小也不许松（brief 硬约束）
    min_gap = max(float(o["min_gap_mm"]), min_feat)
    min_size = max(float(o["min_size_mm"]), min_feat)
    area_mm2 = float(art_in.sum()) / (px * px)
    W_mm, H_mm = W / px, H / px

    empty_u8 = np.zeros((H, W), np.uint8)
    ev = {
        "module": "art_padart", "px_per_mm": round(px, 4),
        "shape": [int(H), int(W)], "board_mm": [round(W_mm, 3), round(H_mm, 3)],
        "subject_area_mm2": round(area_mm2, 3),
        "subject_share": round(float(art_in.mean()), 5),
        "min_feature_mm": min_feat, "min_gap_mm": float(min_gap),
        "min_size_mm": float(min_size),
        # brief 要求的键先占位（退化路径也必须齐，值是 None 而不是缺键）
        "n_pads": 0, "pitch_mm": None, "dot_min_mm": None, "dot_max_mm": None,
        "corr": None, "min_gap_actual": None, "min_size_actual": None,
        "ok_gap": None, "ok_size": None, "capped": False,
        "eda_fills": 0, "pads_budget": 0,
        "gap_measure": "geometric (emitted pad geometry, exact in rotated frame)",
        "cls_used": False,
    }

    rgb, rgb_meta = _load_rgb((H, W), cfg, o)
    ev["rgb"] = rgb_meta

    # ---- 退化情形：没有主体 / 没有 RGB --------------------------------
    if not art_in.any() or rgb is None:
        why = ("no-subject: 主体掩膜为空（整幅都是背景/纯色底）"
               if not art_in.any() else "no-rgb: 拿不到工作分辨率 RGB")
        ev["suitability"] = {"suitable": False, "reason": why}
        ev["fallback"] = why
        ev["ok_gap_reason"] = "pads=0：没有可测的焊盘对，不判通过也不判失败"
        ev["ok_size_reason"] = "pads=0：没有可测的焊盘"
        if rgb is None and art_in.any():
            navy = art_in.astype(np.uint8)
            ev["fallback_roles"] = {"navy": int(navy.sum()), "gold": 0}
            ev["cls_used"] = True
            ev["art_returned"] = "art (未覆盖)"
            _write_evidence(o, ev)
            return {"art": art_in.astype(np.uint8), "navy": navy,
                    "midblue": empty_u8, "gold": empty_u8, "white": empty_u8,
                    "evidence": ev}
        ev["art_returned"] = None
        _write_evidence(o, ev)
        return {"art": None, "evidence": ev}

    # ---- 明度 / 色调 / 高频 -------------------------------------------
    L = _luma(rgb)
    ev["luma"] = {
        "min": round(float(L[art_in].min()), 1),
        "max": round(float(L[art_in].max()), 1),
        "mean": round(float(L[art_in].mean()), 1),
        "std": round(float(L[art_in].std()), 2),
        "median": round(float(np.median(L[art_in])), 1),
        "quant_levels": int(len(np.unique((L[art_in] // 8).astype(int)))),
    }
    blur_px = max(1.0, o["hf_blur_mm"] * px)
    hf = np.abs(L - _box_blur_u8(L, blur_px))
    hf_thr = max(float(np.percentile(hf[art_in], o["hf_quantile"])),
                 float(o["hf_min"]))
    line = (hf >= hf_thr) & art_in
    hf_share = float(line.sum()) / max(int(art_in.sum()), 1)
    ev["line_detail"] = {"hf_quantile": o["hf_quantile"],
                         "hf_thr": round(hf_thr, 3),
                         "hf_blur_px": round(blur_px, 2),
                         "line_px": int(line.sum()),
                         "line_share_in_subject": round(hf_share, 5)}

    # ---- 适用性：不适合就不画 -----------------------------------------
    suitable, suit_ev = _suitability(L, rgb, art_in, o, hf_share, px)
    ev["suitability"] = suit_ev
    if not suitable and not o["force"]:
        ev["art_returned"] = None
        return _reject(o, ev, suit_ev.get("reason", "unsuitable"))
    if not suitable and o["force"]:
        ev["suitability_forced"] = True
        ev["suitability"]["note"] += "；本次被 force=True 强制放行（诊断用）"

    t, tone_stat = _tone(L, art_in, o)
    ev["tone"] = tone_stat

    # ---- 三条工艺算术决定点径下限（不许拍脑袋）------------------------
    min_area_mm2 = (float(o["s2_min_area_mm2"])
                    if o["s2_min_area_mm2"] is not None
                    else float(rules.get("min_area_mm2", 0.05)))
    widen_mm = (float(o["s2_copper_widen_mm"])
                if o["s2_copper_widen_mm"] is not None
                else float(rules.get("copper_widen_target_mm",
                                     rules.get("target_copper_mm", 0.19))))
    speck_dia_mm = 2.0 * math.sqrt(min_area_mm2 / math.pi)
    floors = {"min_size_mm": min_size, "min_feature_mm": min_feat,
              "s2_widen_target_mm": widen_mm, "s2_speck_min_dia_mm": speck_dia_mm}
    dia_floor_mm = (max(floors.values()) if o["s2_compat"]
                    else max(min_size, min_feat))
    ev["dot_floor"] = {
        "inputs": {k: round(v, 5) for k, v in floors.items()},
        "dot_min_mm_requested": o["dot_min_mm"],
        "dia_floor_mm": round(dia_floor_mm, 5),
        "raised": bool(dia_floor_mm > o["dot_min_mm"] + 1e-9),
        "reason": ("点径下限取三条工艺算术的最大值：drop_specks 面积 %.3f mm² "
                   "⇒ 直径 ≥ %.4f mm；enforce_min_width 目标 %.3f mm；"
                   "min_size %.3f mm" % (min_area_mm2, speck_dia_mm, widen_mm,
                                         min_size)),
    }

    dashes, dash_stat = _dashes(line, o, px)
    ev["dashes"] = dash_stat

    # ---- 丝印保留区：先算，随后让点阵/斜线绕开它 ----------------------
    reserve, reserve_stat = _silk_reserve(L, art_in, o, rules, px)
    ev["highlight"] = reserve_stat
    # 禁入区 = 保留区外扩「阻焊开窗间隙 + 半个最大点径」，保证 s3 的
    # `white & ~dilate(gts, s2m)` 剪不到它。
    block = np.zeros((H, W), bool)
    if reserve.any():
        try:
            import geo  # noqa: E402
            block = geo.dilate(reserve,
                               (float(o["silk_clear_mm"])
                                + float(o["dot_max_mm"]) * 0.5 + 1.0 / px) * px)
        except Exception:  # noqa: BLE001
            block = reserve.copy()
            ev["highlight"]["block_dilate"] = "unavailable"
    ev["highlight"]["reserve_px"] = int(reserve.sum())
    ev["highlight"]["block_px"] = int(block.sum())
    if dashes and block.any():
        keep = []
        for d in dashes:
            hl, hw = d["len"] * 0.5, d["w"] * 0.5
            hit = False
            for f in (-1.0, 0.0, 1.0):
                a = math.radians(d["ang"])
                cx = d["x"] + f * hl * math.cos(a)
                cy = d["y"] + f * hl * math.sin(a)
                ix = int(min(W - 1, max(0, round(cx))))
                iy = int(min(H - 1, max(0, round(cy))))
                if block[iy, ix] or reserve[iy, ix]:
                    hit = True
                    break
            if not hit:
                keep.append(d)
        ev["dashes"]["dropped_beside_silk"] = int(len(dashes) - len(keep))
        dashes = keep
        ev["dashes"]["n_dashes"] = len(dashes)
    n_dash = len(dashes)

    # ---- 焊盘预算（按板面积自动算，不是死数字）------------------------
    pads_limit = min(int(o["max_pads"]),
                     int(o["eda_safe_fills"] // max(1, o["eda_layers"]))
                     * int(o["merge_pads"]))
    ev["pads_limit"] = int(pads_limit)
    pitch = max(0.2, float(o["pitch_mm"]))
    pitch_req = pitch
    capped = False
    plan = []
    n_dash = len(dashes)
    for _it in range(16):
        pitch_px = pitch * px
        pads_budget = min(int(o["max_pads"]),
                          int(math.floor(area_mm2 / (pitch * pitch * 0.9))))
        n_grid = int(len(_grid_centers(art_in, pitch_px, o["stagger"])[0]))
        fills = _fills(pads_budget, o["merge_pads"], o["eda_layers"])
        plan.append({"pitch_mm": round(pitch, 4), "pads_budget": int(pads_budget),
                     "n_grid": int(n_grid), "eda_fills": int(fills)})
        if (n_grid + n_dash <= pads_budget) and fills <= o["eda_safe_fills"]:
            break
        pitch = round(pitch * 1.06, 6)
        capped = True
    ev["pitch_plan"] = plan[-6:]
    ev["pitch_mm"] = round(pitch, 4)
    ev["pitch_requested_mm"] = round(pitch_req, 4)
    ev["pads_budget"] = int(plan[-1]["pads_budget"])
    ev["capped"] = bool(capped)
    ev["cap_reason"] = (None if not capped else
                        "焊盘数/EDA 图元超预算：pitch %.3f → %.3f mm（%d 轮），"
                        "主体 %.1f mm²、预算 %d 个焊盘"
                        % (pitch_req, pitch, len(plan), area_mm2,
                           int(plan[-1]["pads_budget"])))
    if n_dash >= pads_limit:
        # 斜线段自己就把预算吃满：收掉一部分（留覆盖最好的）
        dashes = sorted(dashes, key=lambda d: (-d["_cov"], d["y"], d["x"]))
        dashes = sorted(dashes[:int(pads_limit * 0.5)], key=lambda d: (d["y"], d["x"]))
        n_dash = len(dashes)
        ev["dashes"]["n_dashes"] = n_dash
        ev["dashes"]["dash_capped"] = True

    # ---- 生成点阵（半径受「点径下限」与「pitch-最小间隙」双向夹）------
    pitch_px = pitch * px
    gap_px_req = min_gap * px
    r_max = min(o["dot_max_mm"] * px * 0.5, (pitch_px - gap_px_req) * 0.5)
    r_floor = dia_floor_mm * px * 0.5
    if r_max <= r_floor:
        # 物理上放不下：把 pitch 抬到刚好能放下（并记账）
        need_pitch_mm = (dia_floor_mm + min_gap) * 1.001
        pitch = round(max(pitch, need_pitch_mm), 6)
        pitch_px = pitch * px
        r_max = min(o["dot_max_mm"] * px * 0.5, (pitch_px - gap_px_req) * 0.5)
        capped = True
        ev["capped"] = True
        ev["pitch_mm"] = round(pitch, 4)
        ev["size_forced_pitch_mm"] = round(need_pitch_mm, 4)
        ev["cap_reason"] = ((ev.get("cap_reason") or "") +
                            ("；点径下限 %.3f mm + 最小间隙 %.3f mm 放不进原 pitch，"
                             "pitch 抬到 %.3f mm" % (dia_floor_mm, min_gap, pitch))
                            ).strip("；")
    r_span = max(0.0, r_max - r_floor)

    gy, gx = _grid_centers(art_in, pitch_px, o["stagger"])
    if len(gy) > pads_limit:
        keep = np.linspace(0, len(gy) - 1, pads_limit).astype(np.int64)
        gy, gx = gy[keep], gx[keep]
        capped = True
        ev["capped"] = True
        ev["cap_reason"] = ((ev.get("cap_reason") or "") +
                            "；点阵实际 %d 个 > 预算 %d，已均匀抽稀"
                            % (len(gy), pads_limit)).strip("；")

    tv = t[gy, gx].astype(np.float32)
    r_px = r_floor + tv * r_span

    # 丝印保留区禁入：点阵不吃掉丝印（否则 s3 会把丝印剪成碎片）
    if block.any() and len(r_px):
        keep = ~block[gy, gx]
        ev["dots_dropped_beside_silk"] = int(len(keep) - int(keep.sum()))
        gy, gx, r_px, tv = gy[keep], gx[keep], r_px[keep], tv[keep]

    # 点与斜线段的最小间隙：先把落在段附近的点**整颗去掉**（不是缩小）
    dash_uv = (np.zeros(0, np.float32), np.zeros(0, np.float32))
    dash_hlw = (np.zeros(0, np.float32), np.zeros(0, np.float32))
    # ⚠ du_g/dv_g 必须**在这里先定义**：下面 `if dashes:` 只在有斜线段时才赋值，
    # 而「完全没有线状细节」的图（例如平滑渐变）dashes 是空的 —— 那时后面的间隙
    # 审计会引用到未定义的局部变量。这是 self-test 里的合成满幅渐变抓到的真 bug
    # （UnboundLocalError），不是理论瑕疵：**任何没有细节的图都会崩在这行**。
    du_g, dv_g = (_rot(gx.astype(np.float32), gy.astype(np.float32),
                       o["angle_deg"]) if len(r_px)
                  else (np.zeros(0, np.float32), np.zeros(0, np.float32)))
    if dashes:
        ru, rv = _rot(np.array([d["x"] for d in dashes], np.float32),
                      np.array([d["y"] for d in dashes], np.float32),
                      o["angle_deg"])
        rhl = np.array([d["len"] * 0.5 for d in dashes], np.float32)
        rhw = np.array([d["w"] * 0.5 for d in dashes], np.float32)
        dash_uv, dash_hlw = (ru, rv), (rhl, rhw)
        du_g, dv_g = _rot(gx.astype(np.float32), gy.astype(np.float32),
                          o["angle_deg"])
        keep = np.ones(len(r_px), bool)
        pad_r = float(np.max(r_px)) + gap_px_req + 1.0
        for k in range(len(ru)):
            m = ((np.abs(du_g - ru[k]) <= rhl[k] + pad_r) &
                 (np.abs(dv_g - rv[k]) <= rhw[k] + pad_r))
            if not m.any():
                continue
            for i in np.flatnonzero(m):
                if _gap_dot_rect(float(du_g[i]), float(dv_g[i]),
                                 float(r_px[i]), float(ru[k]), float(rv[k]),
                                 float(rhl[k]), float(rhw[k])) < gap_px_req:
                    keep[i] = False
        ev["dots_dropped_beside_dashes"] = int(len(keep) - int(keep.sum()))
        gy, gx, r_px, tv = gy[keep], gx[keep], r_px[keep], tv[keep]
        du_g, dv_g = (_rot(gx.astype(np.float32), gy.astype(np.float32),
                           o["angle_deg"]) if len(r_px)
                      else (np.zeros(0, np.float32), np.zeros(0, np.float32)))

    # ---- 间隙审计（精确几何），违规就丢掉更小的那颗 -------------------
    audit_passes = 0
    gap_drops = 0
    while True:
        audit_passes += 1
        _g, astat = _audit((du_g, dv_g), r_px, dash_uv, dash_hlw)
        if astat["bad_pairs"] == 0 or audit_passes >= 4:
            break
        drop = set()
        for b in astat["bad"]:
            if b["kind"] == "dot-dot":
                i, j = b["i"], b["j"]
                drop.add(i if r_px[i] <= r_px[j] else j)
            elif b["kind"] == "dot-dash":
                drop.add(b["i"])
        if not drop:
            break                      # 只有 dash-dash 违规：不再动点
        keep = np.ones(len(r_px), bool)
        keep[list(drop)] = False
        gy, gx, r_px, tv = gy[keep], gx[keep], r_px[keep], tv[keep]
        gap_drops += len(drop)
        du_g, dv_g = (_rot(gx.astype(np.float32), gy.astype(np.float32),
                           o["angle_deg"]) if len(r_px)
                      else (np.zeros(0, np.float32), np.zeros(0, np.float32)))
    gmin_px, astat = _audit((du_g, dv_g), r_px, dash_uv, dash_hlw)
    ev["gap_audit"] = {"passes": int(audit_passes),
                       "pairs_checked": int(astat["pairs_checked"]),
                       "bad_pairs": int(astat["bad_pairs"]),
                       "dropped_for_gap": int(gap_drops)}

    # ---- 落地成掩膜 ----------------------------------------------------
    gold = np.zeros((H, W), bool)
    for i in range(len(r_px)):
        _stamp_disc(gold, float(gy[i]), float(gx[i]), float(r_px[i]))
    for d in dashes:
        _stamp_rect(gold, float(d["y"]), float(d["x"]),
                    d["len"] * 0.5, d["w"] * 0.5, d["ang"])
    gold &= art_in

    midblue = np.zeros((H, W), bool)
    if o["midblue_mode"] == "band" and gold.any():
        band = art_in & (t >= o["midblue_lo"]) & (t <= o["midblue_hi"])
        # 开窗必须坐在铜上（s3 的 gts &= cotton 会把裸基材上的开窗剪掉），
        # 所以无铜区要从金点周围让出一条最小间隙。
        grow_mm = min_gap * 0.5 + float(rules.get("mask_expand_mm", 0.03))
        try:
            import geo  # noqa: E402
            forbid = geo.dilate(gold, grow_mm * px)
        except Exception:  # noqa: BLE001 - 没 geo 就少让一圈，并记账
            forbid = gold
            ev["midblue_dilate"] = "unavailable"
        midblue = band & ~forbid
    navy = art_in & ~gold & ~midblue

    # ---- 丝印 = 保留区（点阵已让位，这里再与 gold 求一次不重叠）--------
    white = reserve & art_in & ~gold
    if int(white.sum()) != int(reserve.sum()):
        ev["highlight"]["silk_clipped_by_gold_px"] = int(reserve.sum()
                                                         - white.sum())
    ev["highlight"]["white_px"] = int(white.sum())
    ev["highlight"]["white_comps"] = int(_label_count(white))

    # ---- 读数：填充率 vs 明度（半调是否线性还原）-----------------------
    cell_px = max(4, int(round(pitch_px * 4.0)))
    # 密度可达区间：单点覆盖率 πr²/pitch²（这张板上 r 只能落在 [r_floor, r_max]）
    _lo = (math.pi * (float(np.min(r_px)) ** 2) / (pitch_px * pitch_px)
           if len(r_px) else None)
    _hi = (math.pi * (float(np.max(r_px)) ** 2) / (pitch_px * pitch_px)
           if len(r_px) else None)
    corr, corr_stat = _fill_luma_corr(gold, L, art_in, cell_px, exclude=reserve,
                                      fill_lo=_lo, fill_hi=_hi)
    ev["corr"] = corr
    ev["corr_stat"] = corr_stat
    ev["density_levels_nonzero"] = (corr_stat or {}).get("levels_nonzero")
    ev["density_levels_achievable"] = (corr_stat or {}).get("levels_achievable")

    # ---- 尺寸 / 间隙 / 预算的最终裁定 ---------------------------------
    all_r = [float(v) for v in r_px]
    all_w = [float(d["w"]) for d in dashes]
    cands_size = [v * 2.0 / px for v in all_r] + [v / px for v in all_w]
    min_size_actual_mm = min(cands_size) if cands_size else None
    # float() 收口：numpy.float32 会一路漏进 evidence 的 JSON（第一轮就是它
    # 让 json.dump 写到一半抛 TypeError，见 _write_evidence 的 docstring）。
    min_gap_actual_mm = (None if gmin_px is None else float(gmin_px) / px)
    n_pads = int(len(r_px)) + int(len(dashes))
    ev.update({
        "n_pads": n_pads, "n_dots": int(len(r_px)), "n_dashes": int(len(dashes)),
        "pitch_mm": round(pitch, 4),
        "dot_min_mm": round(min(all_r) * 2.0 / px, 4) if all_r else None,
        "dot_max_mm": round(max(all_r) * 2.0 / px, 4) if all_r else None,
        "dot_min_mm_requested": o["dot_min_mm"],
        "dot_max_mm_requested": o["dot_max_mm"],
        "min_gap_actual": (None if min_gap_actual_mm is None
                           else round(min_gap_actual_mm, 5)),
        "min_size_actual": (None if min_size_actual_mm is None
                            else round(min_size_actual_mm, 5)),
        "ok_gap": (None if min_gap_actual_mm is None
                   else bool(min_gap_actual_mm >= min_gap - 1e-9)),
        "ok_size": (None if min_size_actual_mm is None
                    else bool(min_size_actual_mm >= min_size - 1e-9)),
        "eda_fills": int(_fills(ev["pads_budget"], o["merge_pads"],
                                o["eda_layers"])),
        "eda_fills_n_pads": int(_fills(n_pads, o["merge_pads"],
                                       o["eda_layers"])),
        "eda_safe_fills": int(o["eda_safe_fills"]),
        "roles": {"navy_px": int(navy.sum()), "midblue_px": int(midblue.sum()),
                  "gold_px": int(gold.sum()), "white_px": int(white.sum())},
        "shares": {"navy": round(float(navy.sum()) / max(int(art_in.sum()), 1), 5),
                   "midblue": round(float(midblue.sum())
                                    / max(int(art_in.sum()), 1), 5),
                   "gold": round(float(gold.sum()) / max(int(art_in.sum()), 1), 5),
                   "white": round(float(white.sum())
                                  / max(int(art_in.sum()), 1), 5)},
        "midblue_mode": o["midblue_mode"],
        "art_returned": "art (未覆盖)",
    })
    if not midblue.any():
        ev["midblue_note"] = ("midblue 为空：本图类的中间调由**点径**表达，不需要"
                             "无铜区。这是设计结论不是缺项（midblue_mode='band'"
                             " 可切换）。")
    # 点阵在掩膜里必然退化：给出「掩膜 vs 矢量」的差异记账
    vec_area_mm2 = (float(np.sum(np.pi * np.square(r_px)))
                    + sum(math.pi * 0.25 * d["len"] * d["w"] for d in dashes)
                    ) / (px * px)
    ev["mask_vs_vector"] = {
        "gold_mask_area_mm2": round(float(gold.sum()) / (px * px), 3),
        "sum_pad_area_mm2": round(vec_area_mm2, 3),
        "mask_over_sum": (round(float(gold.sum()) / (px * px) / vec_area_mm2, 4)
                          if vec_area_mm2 > 0 else None),
        "note": "掩膜只表示点覆盖到的像素；点径差异见 pads 矢量几何",
    }
    ev["pads_frame"] = "art mm, y up, origin bottom-left (CONTRACT.md)"
    ev["pads"] = _pads_payload(gy, gx, r_px, dashes, px, H_mm, o, ev)
    _write_evidence(o, ev)
    return {"art": art_in.astype(np.uint8),
            "navy": navy.astype(np.uint8),
            "midblue": midblue.astype(np.uint8),
            "gold": gold.astype(np.uint8),
            "white": white.astype(np.uint8),
            "evidence": ev}


# ---------------------------------------------------------------- 读数工具
def _label_count(mask):
    """连通域数（拿不到 geo 就返回 -1，不抛）。"""
    try:
        import geo  # noqa: E402
        return int(geo.label(np.asarray(mask, bool), 8)[1])
    except Exception:  # noqa: BLE001
        return -1


def _drop_small(mask, min_px):
    """丢掉面积 < min_px 的连通域（用 geo.label，O(N)）。"""
    m = np.asarray(mask, bool)
    if not m.any() or min_px <= 1:
        return m
    try:
        import geo  # noqa: E402
        lab, n = geo.label(m, 8)
        if n == 0:
            return m
        areas = np.bincount(lab.ravel())
        keep = areas >= int(min_px)
        keep[0] = False
        return keep[lab]
    except Exception:  # noqa: BLE001
        return m


def _fill_luma_corr(gold, L, art, cell_px, exclude=None, fill_lo=None,
                    fill_hi=None):
    """半调线性度：格子里「金覆盖率」与「平均明度」的皮尔逊相关。

    这是本模块最该看的一个数：半调的意义是**用面积表示明度**。如果 corr 很低，
    点阵就只是装饰，不是明度表达。

    ⚠ 两件必须分开的事（这里踩过一次归因错误）：
      * ``exclude``（丝印保留区）减少的是**样本数**（359/373），**不是 corr 的值**；
      * ``corr`` 真正的上限由**密度可达区间**决定：单点覆盖率
        ``π r² / pitch²``，而 ``r`` 被工艺地板夹住 ⇒ 直方图在 [0,1] 上只占中间几档。
        所以这里同时返回 ``density_hist_achievable``（按几何可达区间
        ``[fill_lo, fill_hi]`` 归一）与 ``levels_achievable``（该区间里非零档数），
        并把这个区间一并记账。**用 [0,1] 的 5 档直方图去要求"5 档全非零"是不合理的
        —— 0.55 mm pitch + 0.2523~0.42 mm 点径在几何上就到不了 0 和 1。**
    """
    H, W = gold.shape
    ny, nx = H // cell_px, W // cell_px
    if ny < 2 or nx < 2:
        return None, {"note": "图太小，cl 数 < 2×2，不判相关"}
    hh, ww = ny * cell_px, nx * cell_px
    g = gold[:hh, :ww].astype(np.float32).reshape(ny, cell_px, nx, cell_px)
    a = art[:hh, :ww].astype(np.float32).reshape(ny, cell_px, nx, cell_px)
    l = L[:hh, :ww].astype(np.float32).reshape(ny, cell_px, nx, cell_px)
    frac = g.sum(axis=(1, 3)) / float(cell_px * cell_px)
    cov = a.mean(axis=(1, 3))
    lum = (np.where(a > 0, l, 0.0).sum(axis=(1, 3))
           / np.maximum(a.sum(axis=(1, 3)), 1.0))
    sel = cov >= 0.5
    n_cells = int(sel.sum())
    n_excl = 0
    if exclude is not None:
        e = np.asarray(exclude, bool)[:hh, :ww].reshape(
            ny, cell_px, nx, cell_px).mean(axis=(1, 3))
        ex = e >= 0.30
        n_excl = int((sel & ex).sum())
        sel = sel & ~ex
    if int(sel.sum()) < 3:
        return None, {"cells": int(sel.sum()),
                      "note": "主体覆盖 ≥50% 的格子少于 3 个，不判相关"}
    x = frac[sel].ravel()
    y = lum[sel].ravel()
    stat = {"cells": int(sel.sum()), "cells_total": n_cells,
            "cells_excluded_silk": n_excl, "cell_px": int(cell_px),
            "fill_min_observed": round(float(x.min()), 4),
            "fill_max_observed": round(float(x.max()), 4),
            "mean_fill": round(float(x.mean()), 4),
            "mean_luma": round(float(y.mean()), 2)}
    hist, _ = np.histogram(x, bins=5, range=(0.0, 1.0))
    stat["density_hist"] = [int(v) for v in hist]
    stat["levels_nonzero"] = int((hist > 0).sum())
    # 几何可达区间：单点覆盖率 π r² / pitch²（r 取实际最小/最大点半径）
    if fill_lo is not None and fill_hi is not None and fill_hi - fill_lo > 1e-6:
        stat["fill_lo_geom"] = round(float(fill_lo), 4)
        stat["fill_hi_geom"] = round(float(fill_hi), 4)
        ha, _ = np.histogram(np.clip(x, fill_lo, fill_hi), bins=5,
                             range=(float(fill_lo), float(fill_hi)))
        stat["density_hist_achievable"] = [int(v) for v in ha]
        stat["levels_achievable"] = int((ha > 0).sum())
        stat["density_note"] = (
            "density_hist 按 [0,1] 分档；density_hist_achievable 按几何可达区间"
            " [%.4f, %.4f] 分档 —— 点径被工艺地板夹住时，[0,1] 上必然有空档，"
            "那不是 bug" % (float(fill_lo), float(fill_hi)))
    if float(x.std()) < 1e-9 or float(y.std()) < 1e-9:
        stat["note"] = "方差为 0（全平图），相关无定义"
        return None, stat
    stat["corr"] = round(float(np.corrcoef(x, y)[0, 1]), 4)
    return stat["corr"], stat


def _pads_payload(gy, gx, r_px, dashes, px, H_mm, o, ev):
    """焊盘的矢量几何（mm，y 向上）。超 size 预算就退化成摘要并记账。"""
    pads = []
    for i in range(len(r_px)):
        pads.append({"t": "c",
                     "x": round(float(gx[i]) / px, 4),
                     "y": round(H_mm - float(gy[i]) / px, 4),
                     "r": round(float(r_px[i]) / px, 4),
                     "n": 20})
    for d in dashes:
        pads.append({"t": "d",
                     "x": round(float(d["x"]) / px, 4),
                     "y": round(H_mm - float(d["y"]) / px, 4),
                     "len": round(d["len"] / px, 4),
                     "w": round(d["w"] / px, 4),
                     "ang": round(float(d["ang"]), 2)})
    payload = {"n": len(pads), "items": pads}
    blob = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(blob.encode("utf-8")) <= int(o["evidence_max_bytes"]):
        return payload
    # 太大 → 摘要（直方图 + 抽样），并**显式记账**（不许悄悄丢）
    n = len(pads)
    take = int(o["pads_sample"])
    idx = list(range(0, n, max(1, n // max(1, take))))[:take]
    ev["pads_truncated"] = True
    ev["pads_note"] = ("pads 序列化后 %.2f MB > %.2f MB，改为摘要：直方图 + 抽样 %d 个"
                       % (len(blob.encode("utf-8")) / 1e6,
                          o["evidence_max_bytes"] / 1e6, len(idx)))
    rad = np.asarray([p["r"] for p in pads if p["t"] == "c"], float)
    hist = (np.histogram(rad, bins=6,
                         range=(float(rad.min()), float(rad.max())))[0]
            .astype(int).tolist() if rad.size else [])
    return {"n": n, "truncated": True, "sample": [pads[i] for i in idx],
            "radius_hist": hist,
            "radius_range": ([round(float(rad.min()), 4), round(float(rad.max()), 4)]
                             if rad.size else None)}


def _silk_reserve(L, art, o, rules, px):
    """丝印（高光/眼白）**保留区**：算出实块，并让点阵与斜线**绕开**它。

    为什么必须「绕开」而不只是「算出来」—— 这是本模块第二处结构性选择：

    ``s3_art`` 对丝印做的是 ``silk = white & ~dilate(gts, s2m)``（丝印必须离开
    阻焊开窗 ≥ 0.08 mm），而 padart 的 GTS 就是**整片点阵**。所以只要丝印压在
    点阵上，s3 就会把它剪成一地碎片。实测（2026-12-11，第一轮全链）：
    white 原始 18 443 px，到 GTO 只剩 1 035 px / 7 个连通域，s6 的
    ``width.silk`` 判红 —— 但红的原因不是宽度（0.212 ≥ 0.15），而是
    ``opening 1035->979 px`` 的**保持率 94.6% < 98.5%**：工艺上它会被啃掉。

    修法只有一条是诚实的：**把丝印做成实块，并让点阵给它让位**（不是放宽阈值）。
    于是这里做两件事：
      1. 用白顶帽取「比周围亮」的区域（眼睛/反光/亮毛），膨胀到
         ``silk_min/2 + silk_margin_mm``，丢掉 < ``silk_min_area_mm2`` 的碎块；
      2. 返回的掩膜同时作为**点阵的禁入区**（调用侧 expand 一个间隙后挡住点/斜线）。

    实块化的判据用 s6 的同一把尺自证（``geo.narrowest_per_component`` +
    open 保持率 ≥ 98.5%），不满足就再膨胀 0.5 px 重试，最多 4 轮；仍不满足就
    记 ``silk_unverified`` 并（宁少不假）退回到更小的实块。
    """
    stat = {"method": "white-tophat + solid reserve（点阵绕开）"}
    if not art.any():
        return np.zeros_like(art), dict(stat, px=0, note="no subject")
    try:
        from PIL import Image, ImageFilter
        import geo  # noqa: E402
        r_hi = max(1, int(round(o["highlight_min_mm"] * px)))
        im = Image.fromarray(np.clip(L, 0, 255).astype(np.uint8))
        opened = (im.filter(ImageFilter.MinFilter(2 * r_hi + 1))
                    .filter(ImageFilter.MaxFilter(2 * r_hi + 1)))
        tophat = np.clip(L - np.asarray(opened).astype(np.float32), 0, None)
        pos = tophat[art] > 0
        thr = (float(np.percentile(tophat[art][pos], o["highlight_quantile"]))
               if pos.any() else 1.0)
        raw = (tophat >= max(thr, 1.0)) & art
        cap = o["highlight_max_share"] * float(max(int(art.sum()), 1))
        if raw.sum() > cap > 0 and pos.any():
            for q in (99.5, 99.9):
                thr = float(np.percentile(tophat[art][pos], q))
                raw = (tophat >= max(thr, 1.0)) & art
                if raw.sum() <= cap:
                    break
        stat.update({"tophat_threshold": round(float(thr), 2),
                     "tophat_radius_px": int(r_hi), "raw_px": int(raw.sum())})
    except Exception as exc:  # noqa: BLE001 - 丝印失败不该让整块板失败
        return np.zeros_like(art), dict(stat, px=0, error=str(exc))
    if not raw.any():
        return np.zeros_like(art), dict(stat, px=0, note="tophat 无正响应")

    import geo  # noqa: E402
    silk_min = float(rules.get("silk_min_mm", 0.15))
    min_area_px = max(1.0, float(o["silk_min_area_mm2"]) * px * px)
    base_r = (silk_min * 0.5 + float(o["silk_margin_mm"])) * px
    best, best_st = None, None
    for k in range(5):
        r = base_r + 0.5 * k
        m = geo.dilate(raw, r) & art if r > 0 else raw & art
        m = _drop_small(m, int(min_area_px))
        if not m.any():
            continue
        w, n = geo.narrowest_per_component(m, px)
        op = geo.open_(m, silk_min * 0.5 * px)
        lab0, n0 = geo.label(m, 8)
        surv = np.unique(lab0[op])
        vanished = int(n0 - np.count_nonzero(surv[surv > 0]))
        a0, a1 = int(m.sum()), int(op.sum())
        keep = a1 / max(a0, 1)
        ok = (vanished == 0 and keep >= 0.985 and float(w) >= silk_min - 1e-6)
        st = {"dilate_px": round(r, 2), "px": a0, "comps": int(n),
              "min_width_mm": round(float(w), 4),
              "open_keep": round(keep, 4), "vanished": vanished,
              "passes_s6_width_gate": bool(ok)}
        if best is None or (ok and not best_st.get("passes_s6_width_gate")):
            best, best_st = m, st
        if ok:
            break
    if best is None:
        return np.zeros_like(art), dict(stat, px=0, note="膨胀后无实块")
    best_st.update({k: v for k, v in stat.items() if k not in best_st})
    best_st["px"] = int(best.sum())
    best_st["comps"] = int(geo.label(best, 8)[1])
    best_st["silk_min_mm"] = silk_min
    _stats = np.bincount(geo.label(best, 8)[0].ravel())[1:]
    best_st["min_comp_px"] = int(_stats.min()) if _stats.size else 0
    best_st["avg_px"] = int(round(float(_stats.mean()))) if _stats.size else 0
    return best, best_st


def _write_evidence(o, ev):
    """把 evidence 落盘（``padart.evidence_path`` 显式开启时才写）。

    ⚠ **先序列化成字符串，再原子写**。这不是洁癖，是实测事故：
    `json.dump(obj, f)` 是**流式**写，遇到不能序列化的值（numpy 标量
    `np.float32` 就是）会在写到一半时抛 ``TypeError`` —— 文件于是停在半截。
    **半截 JSON 比没有 JSON 更坏**：下游 parse 会失败，或者更糟，读到残值。
    本模块第一版就是这样：`s2_padart_evidence.json` 只剩 1 136 B，
    而 s2 日志一切正常（异常被 `except` 吞了）—— 「静默出错」的典型形态。

    所以三道收口：
      1. ``_jsonable()`` 把 numpy 标量/数组递归转成原生类型（根治）；
      2. 序列化在内存里做完，失败时**写一份只有错误的合法 JSON**（可诊断）；
      3. ``os.replace`` 原子替换（不会留下半截文件）。
    """
    p = (o or {}).get("evidence_path")
    if not p:
        return
    try:
        d = os.path.dirname(p)
        if d:
            os.makedirs(d, exist_ok=True)
        blob = json.dumps(_jsonable(ev), ensure_ascii=False, indent=2,
                          sort_keys=True, allow_nan=False)
    except Exception as exc:  # noqa: BLE001 - 诊断信息不该变成崩溃，但必须可见
        ev["evidence_write_error"] = "%s: %s" % (type(exc).__name__, exc)
        blob = json.dumps({"error": "evidence not serialisable",
                           "detail": str(exc),
                           "keys": sorted(str(k) for k in ev)}, ensure_ascii=False,
                          indent=2)
    tmp = p + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(blob)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except Exception as exc:  # noqa: BLE001
        ev["evidence_write_error"] = "%s: %s" % (type(exc).__name__, exc)
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass


def _jsonable(v):
    """递归转成 JSON 原生类型（numpy 标量 → Python 标量，数组 → list）。"""
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, np.generic):
        return v.item()
    if isinstance(v, np.ndarray):
        return _jsonable(v.tolist())
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    return str(v)


# ==========================================================================
# 四图 self-test（`python pcb-art/tools/art_padart.py --selftest`）
#
# 为什么自带而不是塞进 tests/：这个自测要**真实图片**（4 张、含一张合成的退化图），
# 而 tests/ 的既有约定是「不依赖真实图片」（test_modes.py 的文件头写得明明白白）。
# 所以真实图自测放在模块自身的 CLI 里，tests/ 只放纯合成夹具。
#
# 它测的是「能不能适应别的图」，不是「这张猫好不好看」：四张图各给一条
# suitable 判定，且 **不适合时必须 art=None**（退回五类语义），不许硬画。
# ==========================================================================
SELFTEST_SPECS = (
    # name            path                                    crop                 board_long  px/mm  expect
    ("cat-src", "_pcb/cat/src.jpg", None, 80.0, 40.0, True),
    ("03-saturated", "pcb-art/tests/corpus/03-saturated.png", None, 60.0, 40.0, False),
    ("01-baseline", "pcb-art/source.jpg", (60, 38, 994, 1082), 80.0, 20.0, False),
    ("white-64", None, None, 20.0, 40.0, False),     # None ⇒ 合成纯白 64×64
)

REQUIRED_EVIDENCE_KEYS = ("n_pads", "pitch_mm", "dot_min_mm", "dot_max_mm",
                          "corr", "min_gap_actual", "min_size_actual",
                          "ok_gap", "ok_size", "capped", "eda_fills",
                          "pads_budget", "suitability")

RENDER = {  # 与 config.json 的 render_colors 同色（预览用，不参与任何判定）
    "navy": (3, 39, 96),
    "midblue": (7, 86, 158),
    "gold": (167, 154, 91),
    "white": (252, 253, 249),
    "bg": (0, 0, 0),
}


def _stub_cls(L, art):
    """自测用的**替身** cls —— 只证明接口不吃 cls；真实链路里由 s1 产出。"""
    c = np.digitize(L, [40.0, 110.0, 180.0]).astype(np.uint8)
    c[~art] = 0
    return c


def _load_case(spec, out_dir, preview):
    """读图 → 工作分辨率 RGB + 主体 art（复刻 s2 的剪影分派）。"""
    from PIL import Image
    name, path, crop, board_long_mm, px = spec[:5]
    if path is None:
        h = w = 64
        rgb0 = np.full((h, w, 3), 255, np.uint8)
    else:
        if not os.path.exists(path):
            raise RuntimeError("missing input: " + path)
        rgb0 = np.asarray(Image.open(path).convert("RGB"))
        if crop:
            x0, y0, x1, y1 = crop
            rgb0 = rgb0[y0:y1, x0:x1]
    h0, w0 = rgb0.shape[:2]
    mm_per_px = float(board_long_mm) / float(max(h0, w0))
    tw, th = int(round(w0 * mm_per_px * px)), int(round(h0 * mm_per_px * px))
    rgb = (np.asarray(Image.fromarray(rgb0).resize((tw, th), Image.BILINEAR))
           if (tw, th) != (w0, h0) else rgb0)
    # 主体：复刻 s2 的判据（满幅 → 整帧；否则边框连通背景的补集）
    art = np.ones(rgb.shape[:2], bool)
    meta = {"mode": "frame-default"}
    try:
        import bgmodel  # noqa: E402
        bg = bgmodel.border_connected_background(rgb)
        bev = bgmodel.background_evidence(rgb, bg)
        if bev["is_full_bleed"]:
            art = np.ones(rgb.shape[:2], bool)     # 满幅 = 没有可分辨的板形
            meta = {"mode": "full-bleed-frame", "bg_share": bev["bg_share"]}
        else:
            art = bgmodel.subject_from_bg(bg) != 0
            meta = {"mode": "bgmodel", "bg_share": bev["bg_share"],
                    "full_bleed": bev["is_full_bleed"]}
    except Exception as exc:  # noqa: BLE001
        meta = {"mode": "frame-fallback", "error": str(exc)}
    cfg = {
        "rules": {"min_feature_mm": 0.127, "min_area_mm2": 0.05,
                  "mask_expand_mm": 0.03, "silk_min_mm": 0.15,
                  "copper_widen_target_mm": 0.127, "target_copper_mm": 0.19},
        "padart": {"quiet": True},
        "render_colors": {},
    }
    # derive() 从 cfg["padart"]["rgb_path"] 读工作分辨率 RGB（公开旋钮）。
    # 自测不能借用 pcb-art/work/s1_rgb.png（那是别的 config 的形状，会判
    # shape-mismatch 并退化成 no-rgb），所以把本图的缩放结果落一份再指过去。
    wdir = os.path.join("pcb-art", "work", "padart")
    os.makedirs(wdir, exist_ok=True)
    rp = os.path.join(wdir, "_selftest_%s.png" % name)
    Image.fromarray(rgb).save(rp)
    cfg["padart"]["rgb_path"] = rp
    return rgb, art, cfg, {"name": name, "path": path, "crop": crop,
                           "board_long_mm": board_long_mm, "px_per_mm": px,
                           "shape": [int(th), int(tw)], "subject": meta,
                           "rgb_path": rp}


def _preview(out_dir, name, H, W, masks, zoom=1):
    """把四层画成 PNG（只为人眼看点阵对不对，不参与判定）。"""
    from PIL import Image
    img = np.zeros((masks["art"].shape[0], masks["art"].shape[1], 3), np.uint8)
    img[:, :] = RENDER["bg"]
    img[masks["art"]] = RENDER["midblue"]
    img[masks["navy"]] = RENDER["navy"]
    img[masks["gold"]] = RENDER["gold"]
    img[masks["white"]] = RENDER["white"]
    im = Image.fromarray(img)
    if zoom > 1:
        im = im.resize((im.width * zoom // 2, im.height * zoom // 2),
                       Image.NEAREST)
    p = os.path.join(out_dir, "selftest-%s.png" % name)
    os.makedirs(out_dir, exist_ok=True)
    im.save(p)
    return p


def _selftest(out_dir=None, preview=True):
    """四图自测。返回 0/1（退出码即判据）。"""
    out_dir = out_dir or os.path.join("pcb-art", "out", "padart")
    results = []
    fails = []

    def check(name, ok, detail=""):
        results.append((name, bool(ok), detail))
        print(("ok   " if ok else "FAIL ") + name + (("  " + detail) if detail else ""))
        if not ok:
            fails.append(name)

    print("=" * 78)
    print("art_padart self-test —— 四图适应性（不是为这张猫调参）")
    print("=" * 78)
    for spec in SELFTEST_SPECS:
        name, _p, _c, _bl, px, expect_suitable = spec
        print("-" * 78)
        try:
            rgb, art, cfg, meta = _load_case(spec, out_dir, preview)
        except Exception as exc:  # noqa: BLE001
            check("%s-load" % name, False, "%s: %s" % (type(exc).__name__, exc))
            continue
        L = _luma(rgb)
        cls = _stub_cls(L, art)
        H, W = cls.shape
        try:
            out = derive(cls, art, cfg, px)
        except Exception as exc:  # noqa: BLE001 - 崩了就是失败，不许静默跳过
            check("%s-no-crash" % name, False,
                  "%s: %s" % (type(exc).__name__, exc))
            continue
        ev = out["evidence"]
        check("%s-no-crash" % name, True, "shape=%dx%d px=%.0f" % (H, W, px))
        missing = [k for k in REQUIRED_EVIDENCE_KEYS if k not in ev]
        check("%s-evidence-keys" % name, not missing,
              "缺键 %r" % (missing,) if missing else "13/13 键齐")
        suit = ev.get("suitability") or {}
        check("%s-suitable-verdict" % name, bool(suit.get("suitable")) == expect_suitable,
              "suitable=%r 期望 %r；metrics=%r"
              % (suit.get("suitable"), expect_suitable, suit.get("metrics")))
        # 检测器的 padart_hint 与 derive 的 suitable 必须同结论（两个实现、同一含义）
        try:
            import modes as _M
            _m, _ev2 = _M.detect_image_mode(rgb)
            _h = (_ev2.get("padart_hint") or {})
            check("%s-hint-agrees-gate" % name,
                  bool(_h.get("suggest")) == bool(suit.get("suitable")),
                  "hint=%r gate=%r（mode=%s）"
                  % (_h.get("suggest"), suit.get("suitable"), _m))
        except Exception as exc:  # noqa: BLE001
            check("%s-hint-agrees-gate" % name, False,
                  "%s: %s" % (type(exc).__name__, exc))
        if not expect_suitable:
            check("%s-reject-returns-none" % name, out.get("art") is None,
                  "art=%r（必须 None 才能退回五类语义）"
                  % ("None" if out.get("art") is None else "array"))
            check("%s-reject-reason" % name, bool(suit.get("reason") or ev.get("fallback")),
                  str(suit.get("reason") or ev.get("fallback"))[:110])
            print("     evidence: fallback=%r  ok_gap=%r ok_size=%r"
                  % (ev.get("fallback"), ev.get("ok_gap"), ev.get("ok_size")))
            continue
        # 适合的那张：硬判据全查
        print("     n_pads=%d (dots=%d dash=%d) pitch=%.3fmm dot=[%.4f,%.4f]mm "
              "corr=%s" % (ev["n_pads"], ev.get("n_dots"), ev.get("n_dashes"),
                           ev["pitch_mm"], ev["dot_min_mm"] or -1,
                           ev["dot_max_mm"] or -1, ev["corr"]))
        print("     min_gap=%.5fmm(=%r) min_size=%.5fmm(=%r) capped=%r "
              "eda_fills=%d/%d pads_budget=%d"
              % (ev["min_gap_actual"] or -1, ev["ok_gap"],
                 ev["min_size_actual"] or -1, ev["ok_size"], ev["capped"],
                 ev["eda_fills"], ev["eda_safe_fills"], ev["pads_budget"]))
        print("     gap_audit=%r  drops(beside dash/gap)=%r/%r"
              % (ev["gap_audit"], ev.get("dots_dropped_beside_dashes"),
                 ev["gap_audit"]["dropped_for_gap"]))
        check("%s-ok-gap" % name, ev["ok_gap"] is True,
              "min_gap_actual=%r >= %.3f" % (ev["min_gap_actual"], ev["min_gap_mm"]))
        check("%s-ok-size" % name, ev["ok_size"] is True,
              "min_size_actual=%r >= %.3f" % (ev["min_size_actual"], ev["min_size_mm"]))
        check("%s-no-violation-after-audit" % name,
              ev["gap_audit"]["bad_pairs"] == 0,
              "bad_pairs=%d" % ev["gap_audit"]["bad_pairs"])
        check("%s-n_pads>0" % name, ev["n_pads"] > 0, "n_pads=%d" % ev["n_pads"])
        check("%s-corr-number" % name, isinstance(ev["corr"], float),
              "corr=%r" % (ev["corr"],))
        # 密度分档：`density_hist` 按 [0,1] 分档，几何上不可能铺满（点径被工艺地板
        # 夹住），所以判据用**几何可达区间**归一后的档数。这条必须能失败：
        # 下面 `-degenerate-dots-collapse-corr` 用「点径退化成常数」做反证。
        lv = ev.get("density_levels_achievable")
        check("%s-density-levels" % name, (lv or 0) >= 4,
              "非零档 %r/5（可达区间 %r~%r，要求 ≥4）；[0,1] 直方图 %r"
              % (lv, (ev.get("corr_stat") or {}).get("fill_lo_geom"),
                 (ev.get("corr_stat") or {}).get("fill_hi_geom"),
                 (ev.get("corr_stat") or {}).get("density_hist")))
        try:
            cfg_d = json.loads(json.dumps(cfg))
            cfg_d["padart"]["dot_max_mm"] = 0.19   # < 地板 ⇒ 点径退化成常数
            out_d = derive(cls, art, cfg_d, px)
            ev_d = out_d["evidence"]
            cd = ev_d.get("corr")
            lvd = ev_d.get("density_levels_achievable")
            check("%s-degenerate-dots-collapse-corr" % name,
                  (cd is None or abs(float(cd)) < 0.6) and (lvd or 0) <= 2,
                  "点径常数化后 corr=%r（要求 <0.6 或 None）、非零档 %r（要求 ≤2）"
                  % (cd, lvd))
        except Exception as exc:  # noqa: BLE001
            check("%s-degenerate-dots-collapse-corr" % name, False,
                  "%s: %s" % (type(exc).__name__, exc))
        check("%s-eda-budget" % name,
              ev["eda_fills"] <= ev["eda_safe_fills"]
              and ev["eda_fills_n_pads"] <= ev["eda_safe_fills"],
              "eda_fills=%d eda_fills_n_pads=%d safe=%d"
              % (ev["eda_fills"], ev["eda_fills_n_pads"], ev["eda_safe_fills"]))
        check("%s-pads-vector" % name,
              int((ev.get("pads") or {}).get("n", 0)) == ev["n_pads"],
              "pads.n=%r n_pads=%d" % ((ev.get("pads") or {}).get("n"),
                                       ev["n_pads"]))
        if preview:
            p = _preview(out_dir, name, H, W, out)
            print("     preview: %s" % p)
        # 同一张图跑第二次必须逐位相同（确定性）
        out2 = derive(cls, art, cfg, px)
        same = all(np.array_equal(out[k], out2[k])
                   for k in ("navy", "midblue", "gold", "white"))
        check("%s-deterministic" % name, same, "两次跑四层逐位相同=%r" % same)

    # ---- 预算算术：板面积 → pads_budget → pitch ------------------------
    # 这一段是「换一张大板/小板能不能自适应」的**算术演示**（force=True，
    # 只证明预算机制会动作，不代表那张图适合 padart）。
    print("-" * 78)
    print("诊断（force=True，不代表可用）：板面积 → pads_budget → pitch")
    try:
        spec = SELFTEST_SPECS[1]
        rgb, art, cfg, meta = _load_case(spec, out_dir, False)
        cfg2 = json.loads(json.dumps(cfg))
        cfg2["padart"]["force"] = True
        cls = _stub_cls(_luma(rgb), art)
        out = derive(cls, art, cfg2, spec[4])
        ev = out["evidence"]
        print("     03：主体 %.1f mm² / 预算 %d 个 / pitch %.3f（请求 %.3f）/ capped=%r"
              % (ev["subject_area_mm2"], ev["pads_budget"], ev["pitch_mm"],
                 ev.get("pitch_requested_mm"), ev["capped"]))
        print("         n_pads=%d corr=%r eda_fills=%d/%d"
              % (ev["n_pads"], ev["corr"], ev["eda_fills"], ev["eda_safe_fills"]))
        check("force-03-budget-respected",
              ev["n_pads"] <= ev["pads_budget"]
              and ev["eda_fills_n_pads"] <= ev["eda_safe_fills"],
              "n_pads=%d <= budget=%d, fills=%d <= %d"
              % (ev["n_pads"], ev["pads_budget"], ev["eda_fills_n_pads"],
                 ev["eda_safe_fills"]))
        # 主体只占全帧约 1/7 ⇒ 不需要加大 pitch；这不是缺陷，是「按面积算」的结果。
        print("         说明：03 的主体只占 %.1f%% 全帧，所以预算够用、不必抬 pitch；"
              "真正需要抬 pitch 的是下面那张铺满整板的合成图。"
              % (100.0 * float(art.mean())))
    except Exception as exc:  # noqa: BLE001
        check("force-03-no-crash", False, "%s: %s" % (type(exc).__name__, exc))

    try:
        # 合成满幅渐变：60×60 mm 铺满整板（px=40 → 2400×2400）。0.55 mm pitch 要
        # 3600/0.3025 ≈ 11900 个点，远超 7200 上限 ⇒ **必须**靠加大 pitch 装下。
        side = int(round(60.0 * 40.0))
        yy = np.linspace(0.0, 255.0, side, dtype=np.float32)[:, None]
        xx = np.linspace(-40.0, 40.0, side, dtype=np.float32)[None, :]
        Lf = np.clip(yy + xx, 0, 255)
        rgb = np.dstack([Lf, Lf, Lf]).astype(np.uint8)
        art = np.ones((side, side), bool)
        wdir = os.path.join("pcb-art", "work", "padart")
        os.makedirs(wdir, exist_ok=True)
        syn = os.path.join(wdir, "_selftest_synthetic.png")
        from PIL import Image as _Im
        _Im.fromarray(rgb).save(syn)
        cfg3 = {"rules": {"min_feature_mm": 0.127, "min_area_mm2": 0.05,
                          "mask_expand_mm": 0.03, "silk_min_mm": 0.15},
                "padart": {"quiet": True, "force": True, "rgb_path": syn}}
        out = derive(np.zeros((side, side), np.uint8), art, cfg3, 40.0)
        ev = out["evidence"]
        print("     合成满幅 60×60mm：主体 %.1f mm² / 预算 %d / pitch %.3f（请求 %.3f）"
              " n_pads=%d capped=%r"
              % (ev["subject_area_mm2"], ev["pads_budget"], ev["pitch_mm"],
                 ev.get("pitch_requested_mm"), ev["n_pads"], ev["capped"]))
        check("synthetic-full-bleed-capped", ev["capped"] is True,
              "60×60mm 满幅必须抬 pitch 才装得进 %d 个焊盘（capped=%r）"
              % (ev["pads_budget"], ev["capped"]))
        check("synthetic-full-bleed-budget",
              ev["n_pads"] <= ev["pads_budget"]
              and ev["eda_fills_n_pads"] <= ev["eda_safe_fills"],
              "n_pads=%d <= %d, fills=%d <= %d"
              % (ev["n_pads"], ev["pads_budget"], ev["eda_fills_n_pads"],
                 ev["eda_safe_fills"]))
    except Exception as exc:  # noqa: BLE001
        check("synthetic-full-bleed-no-crash", False,
              "%s: %s" % (type(exc).__name__, exc))

    print("-" * 78)
    n_ok = sum(1 for _n, ok, _d in results if ok)
    n_all = len(results)
    if not fails:
        print("SELFTEST PASS %d/%d" % (n_ok, n_all))
        return 0
    print("SELFTEST FAIL %d/%d（失败 %d 条）" % (n_ok, n_all, len(fails)))
    for n in fails:
        print("  FAILED " + n)
    return 1


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or "--selftest" not in argv:
        print(__doc__)
        print("用法：python pcb-art/tools/art_padart.py --selftest "
              "[--no-preview] [--out-dir pcb-art/out/padart]")
        return 2 if not argv else 0
    out_dir = None
    if "--out-dir" in argv:
        i = argv.index("--out-dir")
        if i + 1 < len(argv):
            out_dir = argv[i + 1]
    return _selftest(out_dir=out_dir, preview="--no-preview" not in argv)


if __name__ == "__main__":
    sys.exit(main())
