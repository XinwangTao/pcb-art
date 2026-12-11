# -*- coding: utf-8 -*-
"""连续调（照片级渲染）→ 铜密度 + 结构线。

为什么需要这个模块
==================
`modes.detect_image_mode` 只有四类：fullcolor / lineart / flat / halftone。
**照片级渲染不属于任何一类**，实测（2026-12-10，小黄人 275×468）被判成
``fullcolor`` 且 ``reason = "其余（按五类语义处理）"`` —— 这是一个**非答案**：
它把「没有合适语义」伪装成「已经分类好了」。

后果不是崩溃，是**信息被静默丢弃**：那张图主体明度有 32 个量化层级、
标准差 42.25，而五类语义只问「这个像素是不是黄/蓝/白」，于是整块板输出
**单一金色**（实测 GTL 单色、IoU gold 0.993 但视觉全平）。判据全绿而画面全平，
这正是本仓库三条铁律里「通过 ≠ 对了」的形态。

本模块做的事
============
把**明度**当一等公民，转成 PCB 真实的两种自由度：

1. **铜密度**（有铜/无铜的比例）—— 用有序抖动（ordered dither）实现。
   PCB 上没有灰度，只有「这块地方有多少比例的铜」，视觉上的深浅就是
   铜/基材的面积比。这是半调印刷的同一原理，也是本仓库
   ``halftone_feasibility`` 那条「网点径决定能否制造」的算术要管的东西。
2. **结构线**（沉金）—— 明度的梯度脊线。照片的「转折」都落在梯度大处，
   把它描出来就有了体积感，而不需要假装能复现渐变。

为什么抖动格必须受工艺下限约束（这是本模块最关键的一处，不是审美选择）
----------------------------------------------------------------------
抖动的亮部靠**大铜块**、暗部靠**大空隙**。如果格太小，相邻铜点间距 < 0.127mm
就会被 ``s6`` 的 ``gap.copper`` 判为「亚最小间距」（闭运算把它们桥接）。
所以：

* 格边长 ``cell_px`` ≥ ``min_feature_mm * px_per_mm`` 的 **2 倍**：
  一半给点、一半给缝，缝才 ≥ 下限；
* 点的最小尺度也 ≥ 下限，否则 ``width.copper`` 会判红。

实测（40 px/mm、下限 0.127mm）：``cell_px`` 至少 12 px（0.3 mm），
缝 6 px = 0.15 mm > 0.127 mm。默认取 ``cell_mm = 0.32``。

可制造性判定：格边长不足下限的 2 倍时**不静默跳过**，而是在 evidence 里写
``infeasible`` 并说明需要多大栅格 —— 与本仓库「未知 ≠ 通过」一致。

接口
====
``derive(cls, art, cfg, px_per_mm)``（由 ``s2_binary`` 按图类接缝调用）→ dict：

  ``art``     板内区域（沿用传入的 art；本模块不裁板）
  ``navy``    铜（抖动产生的高密度区）
  ``midblue`` 无铜（抖动产生的低密度区，阻焊直接盖基材）
  ``gold``    结构线（梯度脊线，走沉金）
  ``white``   高光丝印（明度最高的窄区，用于眼睛/反光点）
  ``evidence`` 全部实测读数 + 可制造性裁定（含 ``infeasible`` 与理由）
"""
import os

import numpy as np

__all__ = ["derive"]

# 与 tools/art_flat.py 同一口径：读 s1 落在 pcb-art/work/ 的工作分辨率 RGB
_RGB_CANDIDATES = ("s1_rgb.png", "dual_top_s1_rgb.png", "dual_bottom_s1_rgb.png")

DEFAULTS = {
    "cell_mm": 0.32,        # 抖动格边长；必须 >= 2 * min_feature_mm（见模块 docstring）
    "levels": 4,            # 铜密度档数（含 0 与 1）；档数越多越像渐变，但越小越难造
    "gamma": 1.0,           # 明度 → 密度的伽马；<1 提亮暗部
    "line_quantile": 88.0,  # 梯度脊线的分位阈值（越大线越少）
    "line_min_mm": 0.15,    # 结构线最小宽度，低于此不提（造不出来）
    "highlight_quantile": 99.2,  # 高光丝印分位
    "highlight_min_mm": 0.20,
    # 高光占主体的**上限**。超过它说明「亮区」不是高光而是主体本色，
    # 一律判丝印会把整块板做成白板（实测未设上限时 white 占 35%）
    "highlight_max_share": 0.02,
    # 显式指定工作分辨率 RGB（隔离跑法结束后镜像被删时用）
    "rgb_path": None,
    # 把 evidence 落盘的路径（可选，不设则完全不写文件）。
    #
    # 为什么需要这个口子：`s2_binary` 只把 `{"module","roles"}` 写进
    # `s2_report.json`，本模块返回的 `evidence` 会被**静默丢弃** ——
    # 可制造性裁定（`feasibility.feasible` / `need_cell_mm`）与抖动读数
    # （`dither.cells` / `dither.levels` / `luma.quant_levels`）在磁盘上
    # 没有任何地方可查。那是「信息静默消失」，正是本仓库铁律①/② 要消灭的
    # 形态（不是崩溃、不是判红，而是结论无从核对）。
    # `s2_binary.py` 是禁改文件，所以落盘口开在模块侧，且**显式开启**
    # （默认 None = 行为与历史逐字节相同）。
    "evidence_path": None,
}


def _opts(cfg):
    raw = dict(DEFAULTS)
    raw.update((cfg or {}).get("tonal") or {})
    out = {}
    for k, dflt in DEFAULTS.items():
        v = raw.get(k, dflt)
        if isinstance(dflt, bool):
            out[k] = bool(v)
        elif isinstance(dflt, int) and not isinstance(dflt, bool):
            out[k] = int(v)
        elif isinstance(dflt, float):
            out[k] = float(v)
        else:
            out[k] = v
    out["rgb_path"] = (str(raw["rgb_path"]) if raw.get("rgb_path") else None)
    out["evidence_path"] = (str(raw["evidence_path"])
                            if raw.get("evidence_path") else None)
    return out


def _write_evidence(o, ev):
    """把 evidence 落盘（`tonal.evidence_path` 显式开启时才写）。

    **没有任何判定依赖这个文件**：s6 的 `tonal.levels` 门量的是已发出的
    Gerber（见 tools/s6_dfm.py），这里的 JSON 是给人核对「模块自己声称
    什么」用的第二份读数。写失败只记一条 `evidence_write_error`，不抛，
    因为「多写一份报告失败」不该让整条链停。
    """
    p = (o or {}).get("evidence_path")
    if not p:
        return
    try:
        import json
        d = os.path.dirname(p)
        if d:
            os.makedirs(d, exist_ok=True)
        ev["evidence_path"] = p
        with open(p, "w", encoding="utf-8") as f:
            json.dump(ev, f, ensure_ascii=False, indent=2, sort_keys=True)
    except Exception as exc:  # noqa: BLE001 - 诊断信息不该变成崩溃
        ev["evidence_write_error"] = str(exc)


def _load_rgb(shape, cfg):
    """读工作分辨率 RGB。拿不到返回 (None, meta) —— **不抛**，退回 cls 语义。

    路径口径与 ``s2_binary``/``art_flat`` 一致（都是 ``pcb-art/work/...``）。
    显式 ``cfg["tonal"]["rgb_path"]`` 优先，因为隔离跑法结束后镜像会被删。
    """
    try:
        from PIL import Image
    except Exception:
        return None, {"rgb": "unavailable", "reason": "PIL missing"}

    _rp = ((cfg or {}).get("tonal") or {}).get("rgb_path")
    cands = ([str(_rp)] if _rp else
             [os.path.join("pcb-art", "work", n) for n in _RGB_CANDIDATES])
    for p in cands:
        if not p or not os.path.exists(p):
            continue
        try:
            im = Image.open(p).convert("RGB")
            a = np.asarray(im)
            if a.ndim == 3 and a.shape[:2] == shape:
                return a, {"rgb": "ok", "path": p, "shape": list(a.shape[:2])}
            return None, {"rgb": "shape-mismatch", "path": p,
                          "got": list(a.shape[:2]), "want": list(shape)}
        except Exception as exc:
            return None, {"rgb": "error", "path": p, "reason": str(exc)}
    return None, {"rgb": "not-found", "candidates": cands}


def _luma(rgb):
    a = np.asarray(rgb, dtype=np.float32)
    return 0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]


def _bayer(n):
    """递归构造 n×n 有序抖动矩阵，返回**整数** 0..n²-1（n 必须是 2 的幂）。

    ⚠ 必须是整数递归，最后才归一化。写错过的版本对**已归一化**的 m 再乘 4，
    使 n=16 的值域被压到 0..0.375 —— 阈值整体偏小 ⇒ 抖动几乎全铜
    （实测主体铜占比 94%，而块均值只有 0.66）。这种错不会报错，
    只会让「明暗」看起来完全没被表达，属于最难查的一类。
    """
    if n == 1:
        return np.zeros((1, 1), np.int32)
    m = _bayer(n // 2)
    return np.block([[4 * m + 0, 4 * m + 2],
                     [4 * m + 3, 4 * m + 1]]).astype(np.int32)




def _gradient_ridges(L, mask, cfg_line_min_px):
    """明度梯度 + **非极大值抑制** → 细脊线（1–2 px）。

    为什么必须做 NMS（2026-12-10 实测的 bug）：只按「梯度 > 分位阈值」取，
    然后方形膨胀 3 px，脊线会**连成一片**——实测小黄人图 gold = 3.80 M px
    （占画面 46%）且是**单一连通域**，s2 的 ``enforce_min_width`` 对它跑
    ``geo.skeleton`` 要 38 s 并撑爆内存（真实链路上直接 exit 2）。
    脊线的定义是「沿梯度方向上的局部极大」，不做 NMS 拿到的只是「梯度大的面」。
    """
    try:
        from PIL import Image
        sm = np.asarray(Image.fromarray(np.clip(L, 0, 255).astype(np.uint8))
                        .filter(ImageFilter.GaussianBlur(max(1.0, cfg_line_min_px * 0.6)))
                        ).astype(np.float32)
    except Exception:
        sm = L.astype(np.float32)
    gx = np.zeros_like(sm)
    gy = np.zeros_like(sm)
    gx[:, 1:-1] = sm[:, 2:] - sm[:, :-2]
    gy[1:-1, :] = sm[2:, :] - sm[:-2, :]
    mag = np.hypot(gx, gy)

    # 沿梯度方向的 4 邻域（取最接近方向的一对）比较：只在「比两侧都大」处保留
    keep = np.ones_like(mag, bool)
    ax = np.abs(gx)
    ay = np.abs(gy)
    horiz = ax >= ay                       # 梯度以水平为主 → 沿 x 比
    # 水平方向邻居
    for sh in (1, -1):
        nb = np.roll(mag, sh, axis=1)
        keep &= ~(horiz & (mag <= nb))
    for sh in (1, -1):
        nb = np.roll(mag, sh, axis=0)
        keep &= ~((~horiz) & (mag <= nb))
    # 去掉 roll 在边界造成的假值
    keep[:, 0] = keep[:, -1] = False
    keep[0, :] = keep[-1, :] = False
    return mag, keep


def _dither_density(L, mask, cell_px, levels, gamma):
    """把明度按有序抖动量化成 ``levels`` 档铜密度。

    返回 (copper_mask, density_map, stats)。

    做法：把明度按 ``cell_px`` 分块取块内均值 → 作为该块的「应有明度」→
    用 Bayer 阈值在块内逐像素决定铜/无铜，使块内铜占比 ≈ 明度。
    这样**不会**产生亚格尺度的孤立点：所有结构都以格为最小单位，
    与工艺下限的关系由 ``cell_px`` 保证（见模块 docstring）。

    ⚠ 明度必须先在**主体内做百分位拉伸**（p2..p98 → 0..1）。
    否则一张整体明亮的图（黄角色，主体明度多在 180–220）算出的密度全在
    0.8–0.95，抖动几乎全铜 —— 实测未拉伸时 ``midblue`` 只剩 8 px，
    明暗完全没有被表达。
    """
    H, W = L.shape
    mask = np.asarray(mask, bool)
    Ln = L.astype(np.float32)

    # 主体内百分位拉伸：这一步是「明暗能不能被表达」的关键
    if mask.any():
        p_lo, p_hi = np.percentile(Ln[mask], [2.0, 98.0])
        if p_hi - p_lo < 1e-3:
            p_hi = p_lo + 1.0
        Ln = (Ln - p_lo) / (p_hi - p_lo)
    else:
        Ln = Ln / 255.0
    Ln = np.clip(Ln, 0.0, 1.0)
    if gamma != 1.0:
        Ln = np.power(Ln, gamma)

    ny = int(np.ceil(H / cell_px))
    nx = int(np.ceil(W / cell_px))
    ph, pw = ny * cell_px - H, nx * cell_px - W
    Lp = np.pad(Ln, ((0, ph), (0, pw)), mode="edge")
    blocks = Lp.reshape(ny, cell_px, nx, cell_px).transpose(0, 2, 1, 3)
    Mp = np.pad(mask, ((0, ph), (0, pw)), mode="edge")
    mblocks = Mp.reshape(ny, cell_px, nx, cell_px).transpose(0, 2, 1, 3)
    cnt = mblocks.sum(axis=(2, 3)).astype(np.float32)
    val = np.where(mblocks, blocks, 0.0).sum(axis=(2, 3)).astype(np.float32)
    block_val = np.where(cnt > 0, val / np.maximum(cnt, 1.0), 0.0)

    q = np.clip(np.round(block_val * (levels - 1)) / max(levels - 1, 1), 0.0, 1.0)

    # Bayer 阈值（与块对齐：同一块内用同一个 pattern，块间相位一致）
    n_b = 2 ** int(np.ceil(np.log2(max(cell_px, 2))))
    b = (_bayer(n_b).astype(np.float32) + 0.5) / float(n_b * n_b)   # 归一化到 (0,1)
    thr = np.tile(b, (ny + 1, nx + 1))[:ny * cell_px, :nx * cell_px]
    thr = thr.reshape(ny, cell_px, nx, cell_px).transpose(0, 2, 1, 3)
    want = q[:, :, None, None]                      # (ny,nx,1,1)
    on = thr < want                                 # 阈值 < 目标密度 ⇒ 该像素为铜
    on = on.transpose(0, 2, 1, 3).reshape(ny * cell_px, nx * cell_px)
    on = on[:H, :W] & mask

    dens = np.repeat(np.repeat(q, cell_px, axis=0), cell_px, axis=1)[:H, :W]
    return on, dens, {"cells": [int(nx), int(ny)], "levels": int(levels),
                      "cell_px": int(cell_px)}


def _drop_small(mask, min_px):
    """丢掉面积 < min_px 的连通域（4/8 邻接的 8 邻接标签）。"""
    m = np.asarray(mask, bool)
    if not m.any() or min_px <= 0:
        return m
    H, W = m.shape
    lab = np.zeros((H, W), np.int32)
    cur = 0
    # 迭代式泛洪（不引入 scipy）；连通域很多时按行扫描会慢，所以先用
    # 一个粗糙的「按行游程」近似：对丝印/高光这种小面积掩膜够用。
    from collections import deque
    ys, xs = np.nonzero(m)
    out = np.zeros_like(m)
    seen = np.zeros_like(m)
    for y0, x0 in zip(ys, xs):
        if seen[y0, x0]:
            continue
        cur += 1
        q = deque([(y0, x0)])
        seen[y0, x0] = True
        comp = []
        while q:
            y, x = q.popleft()
            comp.append((y, x))
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    ny, nx = y + dy, x + dx
                    if 0 <= ny < H and 0 <= nx < W and m[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        q.append((ny, nx))
        if len(comp) >= min_px:
            for y, x in comp:
                out[y, x] = True
    return out


def _thicken(mask, px):
    """方形膨胀（不引入 scipy）。px 以像素计，向下取整到 int。"""
    r = int(round(px))
    if r <= 0:
        return mask
    m = np.asarray(mask, bool).copy()
    for _ in range(r):
        p = np.pad(m, 1, mode="constant", constant_values=False)
        m = (p[1:-1, 1:-1] | p[:-2, 1:-1] | p[2:, 1:-1] |
             p[1:-1, :-2] | p[1:-1, 2:] |
             p[:-2, :-2] | p[:-2, 2:] | p[2:, :-2] | p[2:, 2:])
    return m


def derive(cls, art, cfg, px_per_mm):
    """连续调图 → {art, navy, midblue, gold, white, evidence}。"""
    cls = np.asarray(cls)
    art = np.asarray(art, bool)
    if cls.ndim != 2:
        raise ValueError("cls must be 2-D (H,W), got %r" % (cls.shape,))
    H, W = cls.shape
    px_per_mm = float(px_per_mm) if px_per_mm else 40.0

    o = _opts(cfg)
    rules = (cfg or {}).get("rules") or {}
    min_feat_mm = float(rules.get("min_feature_mm", 0.127))

    rgb, rgb_meta = _load_rgb((H, W), cfg)
    ev = {
        "module": "art_tonal",
        "px_per_mm": round(px_per_mm, 4),
        "min_feature_mm": min_feat_mm,
        "rgb": rgb_meta,
    }
    empty = np.zeros((H, W), np.uint8)

    # ---- 可制造性算术：格边长必须容得下「一个点 + 一条缝」---------------
    cell_px = max(2, int(round(o["cell_mm"] * px_per_mm)))
    gap_px = cell_px - int(round(min_feat_mm * px_per_mm))
    need_mm = 2.0 * min_feat_mm
    feasible = (cell_px >= 2.0 * min_feat_mm * px_per_mm) and (gap_px >= min_feat_mm * px_per_mm)
    ev["feasibility"] = {
        "cell_mm": round(cell_px / px_per_mm, 4),
        "cell_px": int(cell_px),
        "gap_px": int(gap_px),
        "need_cell_mm": round(need_mm, 4),
        "feasible": bool(feasible),
        "note": ("格边长 %.3f mm ≥ 2×下限 %.3f mm，点的缝可造"
                 % (cell_px / px_per_mm, need_mm)) if feasible else
                ("格边长 %.3f mm < 2×下限 %.3f mm ⇒ 抖动产生的缝低于工艺下限，"
                 "不采用抖动，退化到单一铜色（并在此声明）"
                 % (cell_px / px_per_mm, need_mm)),
    }

    if rgb is None:
        # 没有 RGB 就没有明度，本模块无法工作 —— 显式退回，不许假装
        ev["fallback"] = "no-rgb: 退回单一铜色"
        _write_evidence(o, ev)
        return {"navy": (art & (cls == 1)).astype(np.uint8) | art.astype(np.uint8) * 0,
                "gold": empty, "white": empty, "midblue": empty, "evidence": ev}

    L = _luma(rgb)
    ev["luma"] = {
        "min": round(float(L[art].min()), 1) if art.any() else None,
        "max": round(float(L[art].max()), 1) if art.any() else None,
        "median": round(float(np.median(L[art])), 1) if art.any() else None,
        "std": round(float(L[art].std()), 2) if art.any() else None,
        "quant_levels": int(len(np.unique((L[art] // 8).astype(int)))) if art.any() else 0,
    }

    if not feasible:
        copper = art.copy()
        _write_evidence(o, ev)
        return {"navy": copper.astype(np.uint8),
                "gold": empty, "white": empty, "midblue": empty, "evidence": ev}

    # ---- 1) 铜密度（有序抖动）------------------------------------------
    copper, dens, dst = _dither_density(L, art, cell_px, o["levels"], o["gamma"])
    ev["dither"] = dst
    ev["copper_share"] = round(float(copper.mean()), 5)
    ev["copper_share_in_art"] = (round(float(copper.sum()) / max(int(art.sum()), 1), 5)
                                 if art.any() else 0.0)
    no_copper = art & ~copper

    # ---- 2) 结构线（NMS 脊线）→ 沉金 --------------------------------
    line_min_px = float(o["line_min_mm"]) * px_per_mm
    mag, keep = _gradient_ridges(L, art, line_min_px)
    if art.any():
        thr = float(np.percentile(mag[art], o["line_quantile"]))
        ridge = keep & (mag >= thr) & art
        # 只加粗到最小线宽的一半，且**限制增幅**：膨胀过头会把线连成面
        grow = max(0, min(int(round(line_min_px / max(px_per_mm, 1e-6) * px_per_mm)) // 2, 2))
        ridge = _thicken(ridge, grow) & art
        share = float(ridge.sum()) / max(int(art.sum()), 1)
        # 保险：脊线占主体超过 12% 说明阈值失效（会把铜挖空），此时收紧阈值
        if share > 0.12:
            thr2 = float(np.percentile(mag[art], 96.0))
            ridge = keep & (mag >= thr2) & art
            ridge = _thicken(ridge, grow) & art
            share = float(ridge.sum()) / max(int(art.sum()), 1)
            ev["lines_threshold_raised_to"] = 96.0
        ev["lines"] = {"quantile": o["line_quantile"], "threshold": round(thr, 2),
                       "px": int(ridge.sum()), "share": round(share, 4),
                       "grow_px": int(grow), "line_min_mm": o["line_min_mm"],
                       "nms": True}
    else:
        ridge = np.zeros_like(art)
        ev["lines"] = {"px": 0, "nms": True}

    # ---- 3) 高光 → 丝印（用**白顶帽**找小而亮的斑点）-----------------
    # 为什么不能用「明度分位阈值」：实测小黄人图 99.2% 的像素是纯白（白底），
    # 把分位提到 99.9 阈值**还是 255**，一片白全被判成丝印（占主体 33.6%）。
    # 高光的定义不是「亮」，而是「比周围都亮的一小块」—— 白顶帽
    # （`L - opening(L, r)`）正是这个定义：大块亮区给出 0，小亮斑给出正值。
    if art.any():
        r_hi = max(1, int(round(o["highlight_min_mm"] * px_per_mm)))
        try:
            from PIL import Image, ImageFilter
            _l8 = Image.fromarray(np.clip(L, 0, 255).astype(np.uint8))
            _opened = _l8.filter(ImageFilter.MinFilter(2 * r_hi + 1)) \
                         .filter(ImageFilter.MaxFilter(2 * r_hi + 1))
            tophat = np.clip(L - np.asarray(_opened).astype(np.float32), 0, None)
        except Exception:
            tophat = np.zeros_like(L)
        pos = tophat[art] > 0
        if pos.any():
            hi_thr = float(np.percentile(tophat[art][pos], 75.0))
        else:
            hi_thr = 1.0
        hi = (tophat >= max(hi_thr, 1.0)) & art
        # 高光必须是**能过 opening** 的连通域：碎点（1–2 px 噪点）在
        # `opening_survives` 里会被磨掉超过 1.5% 面积而判红。
        # 实测：32 个碎点让 width.silk 面积从 7752 掉到 7450（-3.9%）⇒ 红。
        # 所以按连通域**尺寸**过滤，而不只按颜色阈值。
        hi = _drop_small(hi, max(1, int(round(o["highlight_min_mm"] * px_per_mm))) ** 2)
        cap_px = o["highlight_max_share"] * float(art.sum())
        if hi.sum() > cap_px and hi.sum() > 0:
            # 顶帽已把大亮区排除，这里再按「最亮的那部分」收一次
            for q in (90.0, 95.0, 99.0):
                hi_thr = float(np.percentile(tophat[art][tophat[art] > 0], q))
                hi = (tophat >= hi_thr) & art
                if hi.sum() <= cap_px:
                    break
            ev["highlight_raised_to"] = round(hi_thr, 1)
        ev["highlight"] = {"method": "white-tophat", "radius_px": int(r_hi),
                           "threshold": round(hi_thr, 1), "px": int(hi.sum()),
                           "share": round(float(hi.sum()) / max(int(art.sum()), 1), 4),
                           "max_share": o["highlight_max_share"]}
    else:
        hi = np.zeros_like(art)
        ev["highlight"] = {"px": 0, "method": "white-tophat"}

    # 结构线与高光从铜里让出去（丝印/金在铜上会互相抢）
    gold = (ridge & ~hi).astype(np.uint8)
    white = hi.astype(np.uint8)
    copper_f = (copper & ~(gold > 0) & ~(white > 0)).astype(np.uint8)
    mid_f = (no_copper & ~(gold > 0) & ~(white > 0)).astype(np.uint8)

    # ⚠ **不要覆盖 art**。s2 传进来的 art 是它自己算好的主体剪影
    # （fullcolor 走 bgmodel 的边框连通背景、lineart 走 modes.lineart_silhouette），
    # 而 s3 用 art 的 bbox 定板框。这里返回 art 会在 s2 里覆盖掉那个剪影 ——
    # 实测代价：小黄人板框从 674 顶点的剪影退化成 **4 顶点的矩形**，
    # 整块板变成方形（S6 仍然 15/17 全绿，因为方形板本身没有违反任何门）。
    # 所以本模块只**消费** art（用它限定抖动/脊线的作用域），不产出它。
    _write_evidence(o, ev)
    return {"navy": copper_f, "midblue": mid_f,
            "gold": gold, "white": white,
            "evidence": ev}
