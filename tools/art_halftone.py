# -*- coding: utf-8 -*-
"""半调图（halftone）：图层来源 + 可制造性裁定。

为什么半调图需要单独一个模块
============================
半调图的明暗不是「大面积色块」，是**一堆小于蚀刻下限的网点**。于是它的结论
可以是「这张图**不该**直接做成板」，而这在现有流水线里必须**看得见**：

* 按 s1 的默认语义，网点的暗像素会被判成 ``navy``（深蓝 = 遮罩下的铜），
  于是网点**融进整片铜里**，屏幕上那层「网点」在产物中彻底消失（``04-halftone``
  旧跑：``GTS`` 0 图元，``s6`` 只有 15 门可跑，``work/corpus/04-halftone``）；
* 若把网点当 ``gold``（露铜）交出去，s2 的 ``drop_unprintable`` 会按
  ``rules.min_feature_mm`` 把它们删掉，并把删了多少**写进**
  ``s2_report.json.gold_unprintable`` —— 这正是「这张图做不出来」的量化证据，
  比任何形容词都硬。

所以本模块做两件事，**都不许伪造**：

1. 把「网点 = 露铜」这层语义交出来（``gold`` 掩膜）。网点是这张图里唯一
   可能承载「亮」的元素（铜上开窗 = 沉金），暗色地子继续走 s1 的类语义。
2. 调 ``modes.halftone_feasibility()`` 做**可行性算术**，把读数与结论原样
   带进 ``evidence``，并给出 ``infeasible``。

为什么「不能做」也可能是正确答案
--------------------------------
底板最小线宽 ``rules.min_feature_mm = 0.127 mm``（``config.json``）是物理下限。
网点宽若显著小于它，只有两条路：删掉（明暗没了）或补宽（明暗被改）。两者都不是
「忠实复刻」，所以**正确结论是不做**，而不是「想办法让 fabcheck 变绿」。
本图实测（``pcb-art/work/halftone/probe_*.py``，as-of 2026-12-10）：

* 三把尺读到的网点宽：``modes.halftone_feasibility`` **0.0752 mm**（= 下限的
  59%）、s6 同一套量具 ``geo.narrowest_per_component`` **0.0769 mm**（60.5%）、
  源图半高宽（FWHM）**0.1091 mm**（85.9%）—— **三个都 < 0.127 mm**；
* 网屏栅格（自相关实测）**0.3818 mm**，所以「补宽到 0.127 mm」不会把网点
  连成块：补宽后间隙 **0.2548 mm** = 下限的 **2.0 倍**，覆盖率 8.17% → 11.06%
  （+2.89 pp）。**注意这与「补宽会连成块、明暗全丢」的一般说法不符**，本图的
  渐变在**地子**上、网点是均匀栅格 —— 见 ``out/HALFTONE-VERDICT.md`` §2/§3。

所以结论不是「一定做不了」，而是「**按现在的 60 mm 尺寸做不了；要放大到
1.17×~1.69×（69.8~101.4 mm 长边）才谈得上**」。``halftone_feasibility`` 在
``board_long_mm=60`` 上判 ``impossible``，是因为它用 0.0752 mm 折算 1.69×，
60→**101.4 mm**，刚越过 100 mm 打样档 —— 这条链的余量只有 1.4 mm，换个量具
（0.0769 mm → 1.652× → **99.1 mm**）就落回档内。这个「临界」必须写进裁定书，
不能只报一个 ``impossible`` 就完事。

为什么不可制造时仍然返回掩膜（而不是返回全零 / 抛异常）
------------------------------------------------------
* 返回全零 = 用一个**假的空心板**冒充结论：``GTS`` 空会被 fabcheck 报成
  ``gerber.mask.top.empty``（看起来像「导出漏了层」），而不是「网点做不出来」；
  而且 s6 会把空层对应的门**裁掉**，分母变小、缺陷从结论里消失（铁律②）。
* 抛异常 = s2 的接缝会把错误吞掉并**退回**默认五类语义（``s2_binary.py`` 的
  ``except Exception``），网点又融回铜里，等于什么都没发生。
* 所以给**语义正确的掩膜** + ``infeasible=True`` + 算式：产物完整，fabcheck
  能报它真正看到的东西，删除量留在 ``s2_report.json`` 里，人来裁。

接口
====
``derive(cls, art, cfg, px_per_mm) -> dict``

* 键 ``gold``：``(H,W) uint8 {0,1}`` 的网点掩膜（与 ``halftone_feasibility``
  **同一个暗掩膜**：``gray < 160 且 sat < 0.35``，一把尺量到底）。
* 键 ``evidence``：``halftone_feasibility`` 的全部读数 + 本模块补的算术
  （``dot_pct_of_min`` / ``board_after_scale_mm`` / 量具来源 …）。
* 键 ``infeasible``：``verdict != "ok"``。

不改 s2/s3/s1 的任何文件；所有 I/O 都是只读（唯一读的文件是 s1 自己产出的
``pcb-art/work/s1_rgb.png``，与 s2 已有做法一致）。
"""
import os

import numpy as np

BLACK, NAVY, MIDBLUE, WHITE, GOLD, DEEPBLUE, SKIN = 0, 1, 2, 3, 4, 5, 6

# 暗掩膜的两个阈值：与 modes.halftone_feasibility 逐字相同（同一把尺）。
_DARK_GRAY = 160.0
_DARK_SAT = 0.35

# s1_rgb.png 读不到时，用类图重建一张「代理 RGB」。这只能用于让 derive()
# 不崩，读数要标明来源是 proxy —— 绝不冒充实测。
_PROXY_COLORS = {
    BLACK: (0, 0, 0),
    NAVY: (0, 60, 120),
    MIDBLUE: (0, 84, 164),
    WHITE: (250, 253, 250),
    GOLD: (176, 148, 70),
    DEEPBLUE: (8, 34, 92),
    SKIN: (245, 206, 192),
}


def _gray(rgb):
    a = np.asarray(rgb).astype(np.float32)
    return 0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]


def _sat(rgb):
    a = np.asarray(rgb).astype(np.float32)
    mx = a.max(axis=2)
    mn = a.min(axis=2)
    return np.where(mx > 1.0, (mx - mn) / np.maximum(mx, 1.0), 0.0)


def ink_mask(rgb):
    """网点墨掩膜：暗且低饱和。

    **必须与 ``modes.halftone_feasibility`` 内部那一行逐像素相同**，否则
    「裁定的读数」与「交出去的掩膜」就是两把尺（本仓库铁律⑤）。所以这里
    不调 ``modes``（它不暴露掩膜），而是照抄同一条表达式，并由
    ``out/HALFTONE-VERDICT.md`` §2 的复算命令校验三者一致。
    """
    return ((_gray(rgb) < _DARK_GRAY) & (_sat(rgb) < _DARK_SAT)).astype(np.uint8)


def _load_s1_rgb(shape):
    """读 s1 产出的设计栅格图；形状对不上就当没有（不猜、不缩放）。"""
    path = os.path.join("pcb-art", "work", "s1_rgb.png")
    if not os.path.exists(path):
        return None, None
    try:
        from PIL import Image
        a = np.asarray(Image.open(path).convert("RGB"))
    except Exception:
        return None, None
    if tuple(a.shape[:2]) != tuple(shape):
        return None, None
    return a, path


def _proxy_rgb(cls, cfg):
    """类图 → RGB 代理（只在拿不到 s1_rgb.png 时用；读数会标 proxy）。"""
    colors = dict(_PROXY_COLORS)
    pal = (cfg or {}).get("palette") or {}
    named = {"black": BLACK, "deepblue": DEEPBLUE, "midblue": MIDBLUE,
             "white": WHITE, "gold": GOLD}
    for k, cid in named.items():
        try:
            c = tuple(int(round(float(v))) for v in pal[k][:3])
        except Exception:
            continue
        if len(c) == 3:
            colors[cid] = c
    lut = np.zeros((8, 3), np.uint8)
    for cid, c in colors.items():
        lut[cid] = c
    return lut[np.clip(np.asarray(cls, np.int64), 0, 7)]


def derive(cls, art, cfg, px_per_mm):
    """半调图的图层来源 + 可制造性裁定（供 s2_binary 的按图类接缝调用）。

    返回 ``{'gold', 'evidence', 'infeasible'}``；语义见模块 docstring。
    """
    import modes  # 顶层 import 会让 tools/ 之外调用它的脚本也要改 sys.path

    cls = np.asarray(cls)
    art = np.asarray(art)
    if cls.ndim != 2:
        raise ValueError("cls must be 2-D (H,W) of class ids, got %r"
                         % (cls.shape,))
    H, W = cls.shape
    if art.shape != cls.shape:
        raise ValueError("art shape %r != cls shape %r"
                         % (art.shape, cls.shape))
    px = float(px_per_mm)
    if px <= 0:
        raise ValueError("px_per_mm must be > 0, got %r" % (px_per_mm,))

    cfg = cfg or {}
    rules = cfg.get("rules") or {}
    minf = float(rules.get("min_feature_mm", 0.127))
    fab_max = float((cfg.get("halftone") or {}).get("fab_max_mm", 100.0))

    rgb, rgb_src = _load_s1_rgb((H, W))
    if rgb is None:
        rgb = _proxy_rgb(cls, cfg)
        rgb_src = "classmap-proxy"

    # 长边按设计栅格直接换算：1560 px / 26 px/mm = 60.0 mm，与 s3 的
    # size_mm 一致（旧跑 work/corpus/04-halftone/work/s6_dfm.json）。
    board_long_mm = float(max(H, W)) / px

    fe = modes.halftone_feasibility(rgb, px, minf, fab_max_mm=fab_max,
                                    board_long_mm=board_long_mm)
    verdict = str(fe.get("verdict"))
    dot_mm = float(fe.get("dot_mm") or 0.0)
    scale = float(fe.get("required_scale") or 1.0)

    ink = ink_mask(rgb)
    gold = (ink & art.astype(np.uint8)).astype(np.uint8)

    ev = dict(fe)                      # feasibility 的读数一个不少
    ev.update({
        "gauge": ("modes.halftone_feasibility: dark = gray<160 & sat<0.35; "
                  "dot_mm = 2*sqrt(median(area)/pi)/px_per_mm"),
        "rgb_source": rgb_src,
        "px_per_mm": round(px, 3),
        "board_long_mm": round(board_long_mm, 3),
        "board_after_scale_mm": round(board_long_mm * scale, 3),
        "fab_max_mm": fab_max,
        "dot_pct_of_min": (round(100.0 * dot_mm / minf, 2) if minf else None),
        "ink_components": None,
        "ink_area_mm2": round(float(ink.sum()) / (px * px), 4),
        "gold_area_mm2": round(float(gold.sum()) / (px * px), 4),
        "pitch_is_screen_pitch": False,
        "pitch_note": ("pitch_mm 是**墨掩膜碎块质心**的最近邻距离，不是网屏栅格"
                       "间距（本图自相关实测 0.3818 mm，见 "
                       "pcb-art/work/halftone/probe_pitch.py）。裁定只用 dot_mm。"),
        "infeasible": verdict != "ok",
        "why_still_emit_masks": (
            "返回全零会让 GTS 空被 fabcheck 误报成『导出漏层』并让 s6 裁掉门；"
            "抛异常会被 s2 接缝吞掉退回默认语义（网点融回铜里）。给语义正确的"
            "掩膜，删除量由 s2_report.json.gold_unprintable 记录，结论由人裁。"),
        "declared_verdict": verdict,
    })
    try:
        import geo
        ev["ink_components"] = int(geo.label(ink, 8)[1])
    except Exception:
        pass

    # 拿不到 s1_rgb.png 时读的是「类图代理」。只有一种类的合成输入（例如全 0
    # 类图）会代理成一张纯色图，feasibility 在它上面的读数没有物理意义 ——
    # 必须标出来，否则「dot_mm=43 mm, verdict=ok」会被当成真实结论。
    try:
        n_cls = int(np.unique(cls).size)
    except Exception:
        n_cls = -1
    if rgb_src == "classmap-proxy" and n_cls <= 1:
        ev["input_degenerate"] = True
        ev["evidence_note"] = (
            "cls 只有 %d 种类（合成输入），代理 RGB 上的 feasibility 读数无意义；"
            "真实读数见管线跑（rgb_source=pcb-art/work/s1_rgb.png）" % n_cls)

    infeasible = bool(ev["infeasible"])
    # 结论必须能被人一眼看见：s2_report.json 只存 art_class.roles 的键名，
    # 所以同时打一行可 grep 的日志（run.ps1 的日志会原样捕获）。
    try:
        print("S2=HALFTONE infeasible=%s verdict=%s dot_mm=%.4f min_mm=%.3f "
              "pct=%.1f%% required_scale=%.3f board_long=%.1f->%.1fmm "
              "fab_max=%.0fmm ink_comps=%s rgb=%s"
              % (infeasible, verdict, dot_mm, minf,
                 (100.0 * dot_mm / minf) if minf else 0.0, scale,
                 board_long_mm, board_long_mm * scale, fab_max,
                 ev.get("ink_components"), rgb_src))
        print("S2=HALFTONE reason: %s" % (ev.get("reason"),))
    except Exception:      # 日志失败不许影响流水线
        pass

    return {"gold": gold, "evidence": ev, "infeasible": infeasible}
