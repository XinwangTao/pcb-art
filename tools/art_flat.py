# -*- coding: utf-8 -*-
"""满幅平涂撞色图的图层来源（art_flat）。

为什么需要这个文件
==================
本流水线原来的图层语义是「``art & (cls == 某类)``」，它有一个隐含前提：**背景是白的**。
``03-saturated`` 上没有白底 —— 整帧是平涂撞色。实测（本机 2026-12-10，1000×1000 源图）：

    n=556618 55.66%  mean=(255,  0,128)   洋红
    n=152710 15.27%  mean=(  0,208,180)   青绿（主体）
    n=130122 13.01%  mean=(255, 94,  0)   橙
    n=126364 12.64%  mean=(255,214,  0)   黄
    n= 34186  3.42%  mean=( 32, 16, 80)   深蓝（描边）

只有 5 个平涂色 + 抗锯齿过渡。旧的 near-white 背景模型在这张图上判不出任何背景
（``fg 100%``），于是整幅画面成了板 —— ``inflate +55.6 pp``
（``out/CORPUS-REPORT.md`` §6、§7）。本模块把「每个平涂色映射到哪个制造层」
显式写出来，并把判据数值全部回传，让结论可复算、可反驳。

## 这张图到底是不是「满幅设计」——用 bgmodel 的读数回答，不用形容词

``bgmodel.background_evidence()``（本模块原样调用，不改口径）实测：

    bg_share        = 0.80208    三块亮色（洋红/橙/黄）与边框连通
    bg_border_share = 1.0        边框环 100% 是这三色
    is_white_bg     = False      近白像素（min(RGB)>232）占比 < 50%
    is_full_bleed   = False      （门槛是 bg_share>0.85 且 bg_border_share>0.97）

所以有两个**都不能成立**的现成结论：

* 「背景模型失效」不成立 —— 边框 100% 同色、三块亮色构成一个连通的背景域，
  模型把 19.8% 的青绿+深蓝主体干净地切出来了；
* 「is_full_bleed=True」也不成立 —— 80.2% < 85% 的门槛。

真实的第三条：**这是一张平涂彩色海报（flat-color poster），所谓「背景」本身就是三种
颜料（洋红 51.5% / 橙 24.3% / 黄 24.2% 的边框环占比），不是「没有内容的地方」。**
对平涂图，「背景」不是可丢弃的概念 —— 每个平涂色都是一层制造层。因此板框 = 画面框
（``frame_art=True``）。这条是**设计决定**，不是剪影测量：

    board IoU vs 画面框 = 1.0  ← 定义上必然，**不是**「剪影很准」的证据

反证（同一份代码算出来的，见 evidence 的 ``alt_subject_*``）：若改用
``bgmodel.subject_from_bg`` 的剪影当板（19.8%），那么洋红/橙/黄三层会被 ``& art``
整块切掉 —— ``gold_px_kept=0``、``white_px_kept=0``，等于**静默丢掉 80.2% 的画面**
（2885.7 mm² / 3600 mm² 板面）。所以本模块不采用它，但把它的读数一并回传。

``inflate_pp`` 在这张图上怎么解释：它是「剪影模型把多少背景当成了主体」
（``tests/eval_palette.py::metrics``：``100*(fg - (1-bg_share))``，``bg_share`` 取
**单个主导边框色** = 洋红 0.5566）。本模块 art ≡ 画面框 ⇒ fg ≡ 1.0 ⇒
``inflate_pp = 100*(1.0-0.4434) = +55.66 pp``。**这个数在 art=frame 的定义下恒等于
100*bg_share，与剪影质量无关，是无意义的指标**；换成 subject 剪影则是
``100*(0.1980-0.4434) = -24.54 pp``。两个读数都进 evidence，别只引一个。

## 语义映射（阈值 + 每个阈值命中的 px 都在 evidence 里）

色相带（度，左闭右开）经 ``s1_classify.hue_deg`` 同口径的 HSV 计算，再按下面的规则落到
制造层。规则只认「色相 + 明度 + 饱和度」，三个阈值都可被 ``cfg["flat"]`` 覆盖：

| 色相带 | 本图命中的平涂色 | 制造层 | 为什么 |
|---|---|---|---|
| 320–360 / 0–10 | 洋红 (h=329.9) | ``midblue`` 无铜纯阻焊 | 满幅背景 = 板面本身；不产铜也不产丝印 |
| 10–40 | 橙 (h=22.1) | ``gold`` 露铜沉金 | 暖色块做成开窗金属 |
| 40–100 | 黄 (h=50.4) | ``white`` 丝印 | 亮黄做成丝印（本图唯一能当丝印的层） |
| 140–225 | 青绿 (h=171.9) | ``navy`` 阻焊下铜 | 主体 = 铜 |
| 225–320 | 深蓝 (h=255.0, v=80) | ``deepblue`` 厚铜 | v ≤ ``value_dark`` 的最深一档 |

**混合像素（抗锯齿/JPEG 抖动）不属于任何平涂色**：到最近平涂色心的 RGB 欧氏距离
> ``tone_tol``（默认 42）就记 ``midblue``（无铜纯阻焊）。这是有物理含义的：两种油墨
之间本来就必须有一条既不产铜也不产丝印的阻焊带，否则 s6 的
``silk.to_mask``（≥0.08 mm）与 ``gap.copper`` 必红。旧实现是「靠 s1 的阈值把过渡像素
判成别的类」碰巧留下的缝（实测 0.103 mm），本模块把它显式化，并在
evidence 里给出让出的像素数。

## 丝印必须离开窗 —— 为什么要主动让
平涂撞色图的每个色块都直接贴邻。丝印（黄）与铜（青绿/深蓝）之间若不留间距，
``silk.to_mask`` 量到 0 mm 就判红。所以按
``rules.silk_to_mask_mm + rules.mask_expand_mm`` 在**丝印一侧**让出该间距
（26 px/mm 下 = 3 px = 0.115 mm），让出的像素记 ``midblue``，**不许并回铜**
（并回去就把间距吃掉了）。间距由 config 的 ``rules`` 决定，本模块不写死数字。

## 已知依赖缺口（登记给下一个人）
1. 本模块要读 ``pcb-art/work/s1_rgb.png``（工作分辨率 RGB），而 ``cache.py`` 里
   ``s2_binary`` 的 ``inputs`` 只登记了 classmap + meta。两者由 s1 同一次产出（同 key），
   实际不会单独变；但严格说这是一条未登记输入。``cache.py`` 不在本模块写范围。
2. ``s2_binary`` 的 ``art_class`` 只记 ``{module, roles}``（键名），**不记 evidence 内容**。
   所以判据数值走两条路：``stdout`` 的 ``ART_FLAT=OK`` 行 + 本模块可被单独调起复算。
   （要落成文件只能改 ``s2_binary.py``，那不在任何人的写范围里。）
"""

import numpy as np

# 类别 id 与 s1_classify 的常量一致；这里**不 import s1_classify**：
# s2_binary 是以 __main__ 跑的，本模块又是它动态 import 的，跨模块 import 会把
# s1 再执行一遍（art_lineart.py 的同一条理由）。
BLACK, NAVY, MIDBLUE, WHITE, GOLD, DEEPBLUE, SKIN = 0, 1, 2, 3, 4, 5, 6

_ROLES = ("navy", "midblue", "deepblue", "white", "gold", "skin")

# s1_classify 写出的工作分辨率 RGB（s2 自己也读这个文件）；dual 跑法带前缀。
_RGB_CANDIDATES = ("s1_rgb.png", "dual_top_s1_rgb.png", "dual_bottom_s1_rgb.png")

_DEFAULTS = {
    # --- 平涂色的测量（量化 + 占比门槛，与 bgmodel.border_tones 同口径）---
    "quant": 16,
    "max_tones": 6,
    "min_tone_share": 0.01,
    # --- 像素归属：到最近平涂色心的 RGB 欧氏距离上限（超过 = 混合像素）---
    "tone_tol": 42.0,
    # --- 色相带 [lo, hi, role]，左闭右开；默认按本图 5 个实测主色排布 ---
    "hue_bands": [
        [320.0, 360.0, "midblue"],   # 洋红（满幅背景）
        [0.0, 10.0, "midblue"],      # 红
        [10.0, 40.0, "gold"],        # 橙
        [40.0, 100.0, "white"],      # 黄
        [100.0, 140.0, "navy"],      # 绿
        [140.0, 225.0, "navy"],      # 青绿（主体）
        [225.0, 320.0, "deepblue"],  # 蓝（深蓝描边）
    ],
    "value_dark": 110.0,     # v <= 该值且 s >= sat_min ⇒ 深色（描边）→ deepblue
    "value_bright": 200.0,   # 低饱和时：v >= 该值 ⇒ 丝印白，否则无铜阻焊
    "sat_min": 0.30,         # s < 该值算「无彩」（中性）
    # --- 板框：平涂海报 ⇒ 板框 = 画面框（见模块 docstring 的实测理由）---
    "frame_art": True,
    "separator_role": "midblue",   # 混合像素/让出的间距归这一层（无铜纯阻焊）
    # --- 丝印离开窗：None ⇒ 读 rules.silk_to_mask_mm + rules.mask_expand_mm ---
    "silk_gap_mm": None,
    # --- 背景模型（bgmodel 的口径，只用于出读数）---
    "bg_color_tol": 18.0,
    # --- 显式指定工作分辨率 RGB（默认 None ⇒ 走 pcb-art/work/ 的既有口径）---
    # 为什么需要：``_load_rgb`` 找的是 cwd 下的 ``pcb-art/work/s1_rgb.png``。隔离跑法
    # 结束后镜像被删，产物落在 ``work/<语料>/``，此时要复算 evidence 就得显式指路，
    # 否则会退回 ``cfg["source"]`` 的最近邻重采样版本（数字会与流水线那次不同）。
    "rgb_path": None,
}


# --------------------------------------------------------------------------
# 配置
# --------------------------------------------------------------------------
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
    """读 ``cfg["flat"]``；**任何缺键/坏值都回落到默认值**（缺键不许崩）。"""
    raw = (cfg or {}).get("flat")
    if not isinstance(raw, dict):
        raw = {}
    o = dict(_DEFAULTS)

    o["quant"] = int(max(2, _as_float(raw.get("quant"), _DEFAULTS["quant"])))
    o["max_tones"] = int(max(1, _as_float(raw.get("max_tones"),
                                          _DEFAULTS["max_tones"])))
    o["min_tone_share"] = max(0.0, _as_float(raw.get("min_tone_share"),
                                             _DEFAULTS["min_tone_share"]))
    o["tone_tol"] = max(1.0, _as_float(raw.get("tone_tol"),
                                       _DEFAULTS["tone_tol"]))
    o["value_dark"] = _as_float(raw.get("value_dark"), _DEFAULTS["value_dark"])
    o["value_bright"] = _as_float(raw.get("value_bright"),
                                  _DEFAULTS["value_bright"])
    o["sat_min"] = max(0.0, min(1.0, _as_float(raw.get("sat_min"),
                                                _DEFAULTS["sat_min"])))
    o["frame_art"] = _as_bool(raw.get("frame_art"), _DEFAULTS["frame_art"])
    sep = str(raw.get("separator_role", _DEFAULTS["separator_role"]) or "").lower()
    o["separator_role"] = sep if sep in _ROLES else "midblue"
    gap = raw.get("silk_gap_mm")
    o["silk_gap_mm"] = (None if gap is None
                        else max(0.0, _as_float(gap, 0.0)))
    o["bg_color_tol"] = _as_float(raw.get("bg_color_tol"),
                                  _DEFAULTS["bg_color_tol"])
    _rp = raw.get("rgb_path")
    o["rgb_path"] = (str(_rp) if _rp else None)

    bands = raw.get("hue_bands")
    if not isinstance(bands, list) or not bands:
        bands = _DEFAULTS["hue_bands"]
    clean = []
    for b in bands:
        try:
            lo, hi, role = float(b[0]), float(b[1]), str(b[2]).lower()
        except (TypeError, ValueError, IndexError):
            continue
        if role in _ROLES and hi > lo:
            clean.append((lo, hi, role))
    o["hue_bands"] = clean or list(_DEFAULTS["hue_bands"])
    return o


# --------------------------------------------------------------------------
# RGB 读取（工作分辨率）与 HSV
# --------------------------------------------------------------------------
def _load_rgb(shape, cfg):
    """读 s1 落在 ``pcb-art/work/`` 的工作分辨率 RGB。

    返回 ``(rgb, meta)``；拿不到返回 ``(None, meta)``（**不抛**，退回 cls 语义）。
    路径口径与 ``s2_binary`` 完全一致（它也是 ``os.path.join("pcb-art","work",...)``），
    所以 cwd 必须是运行根（run.ps1 的镜像根）。

    尺寸不一致时**不缩放**（双线性插值会把两色之间的发丝缝填平，AGENTS.md 第 7 条
    不变量就是这个坑），只在 ``cfg["source"]`` 可读时按最近邻重采样并记
    ``resized_from``，让单独调起本模块时也能拿到真实读数。
    """
    import os
    try:
        from PIL import Image
    except ImportError:                      # 极简环境：退回 cls 语义，不崩
        return None, {"rgb": "unavailable", "reason": "PIL missing"}
    want = tuple(int(v) for v in shape[:2])
    cands = []
    _rp = ((cfg or {}).get("flat") or {}).get("rgb_path")
    if _rp:
        cands.append(str(_rp))
    cands.extend(os.path.join("pcb-art", "work", n) for n in _RGB_CANDIDATES)
    for p in cands:
        if not os.path.exists(p):
            continue
        try:
            a = np.asarray(Image.open(p).convert("RGB"))
        except Exception as exc:            # 坏文件不崩，换下一个
            return None, {"rgb": "unreadable", "path": p, "reason": str(exc)}
        if tuple(a.shape[:2]) == want:
            return a, {"rgb": "work", "path": p, "resized_from": None}

    src = (cfg or {}).get("source")
    if src:
        try:
            a = np.asarray(Image.open(str(src)).convert("RGB"))
        except Exception as exc:
            return None, {"rgb": "unavailable", "path": str(src),
                          "reason": str(exc)}
        h, w = want
        ys = np.clip((np.arange(h) * (a.shape[0] / float(h))).astype(np.int32),
                     0, a.shape[0] - 1)
        xs = np.clip((np.arange(w) * (a.shape[1] / float(w))).astype(np.int32),
                     0, a.shape[1] - 1)
        return np.ascontiguousarray(a[ys][:, xs]), {
            "rgb": "config-source", "path": str(src),
            "resized_from": [int(a.shape[0]), int(a.shape[1])]}
    return None, {"rgb": "unavailable", "reason": "no work rgb and no cfg source"}


def _hsv(rgb):
    """``s1_classify.hue_deg`` 的同口径实现：h 度、s/v 0..1、0..255。"""
    a = np.asarray(rgb).astype(np.float32)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    mx = a.max(2)
    mn = a.min(2)
    d = np.maximum(mx - mn, 1e-6)
    h = np.zeros_like(mx)
    isr = (mx == r)
    h[isr] = ((g - b) / d)[isr] % 6.0
    isg = (mx == g) & ~isr
    h[isg] = ((b - r) / d)[isg] + 2.0
    isb = ~isr & ~isg
    h[isb] = ((r - g) / d)[isb] + 4.0
    h *= 60.0
    s = np.where(mx > 1.0, (mx - mn) / np.maximum(mx, 1.0), 0.0)
    return h, s, mx


# --------------------------------------------------------------------------
# 平涂色测量 + 语义映射
# --------------------------------------------------------------------------
def _tones(rgb, o):
    """量化取主色（与 ``bgmodel.border_tones`` 同口径：桶内取真实均值）。

    ⚠ 取桶内均值而不是桶原点：桶原点会让 (255,255,255) 与 (240,240,240) 差 26，
    超过 tol 就被判成「不是同一个色」。这个坑在 bgmodel 里已经踩过一次。
    """
    px = np.asarray(rgb).reshape(-1, 3)
    if px.size == 0:
        return []
    q = (px.astype(np.int32) // int(o["quant"])) * int(o["quant"])
    keys, inv, counts = np.unique(q, axis=0, return_inverse=True,
                                  return_counts=True)
    total = float(px.shape[0])
    order = np.argsort(-counts)[: int(o["max_tones"])]
    out = []
    for i in order:
        sel = inv == i
        mean = px[sel].mean(axis=0)
        out.append({"rgb": [int(round(mean[0])), int(round(mean[1])),
                            int(round(mean[2]))],
                    "share": float(counts[i]) / total,
                    "px": int(counts[i])})
    # 占比过小的桶并回最近的大桶（噪点/压缩鬼影），避免造出没有面积的「层」
    kept = [t for t in out if t["share"] >= o["min_tone_share"]]
    if not kept:
        kept = out[:1]
    merged = 0
    for t in out:
        if t in kept:
            continue
        c = np.asarray(t["rgb"], np.float64)
        j = int(np.argmin([np.sum((c - np.asarray(k["rgb"], np.float64)) ** 2)
                           for k in kept]))
        kept[j]["px"] += t["px"]
        kept[j]["share"] += t["share"]
        merged += 1
    for t in kept:
        h, s, v = _hsv(np.asarray(t["rgb"], np.uint8)[None, None, :])
        t["h"] = round(float(h[0, 0]), 2)
        t["s"] = round(float(s[0, 0]), 4)
        t["v"] = round(float(v[0, 0]), 2)
    kept.sort(key=lambda t: -t["px"])
    return kept, merged


def _band_of(h, s, v, o):
    """单个平涂色（h/s/v）→ 制造层。阈值全部来自 cfg（见模块 docstring 的表）。"""
    if s < o["sat_min"]:                       # 中性/低饱和：按明度分
        return "white" if v >= o["value_bright"] else o["separator_role"]
    for lo, hi, role in o["hue_bands"]:
        if lo <= h < hi:
            # 蓝色系再按明度分档（深蓝描边 = 厚铜；亮蓝 = 无铜）
            if role in ("navy", "deepblue") and v <= o["value_dark"]:
                return "deepblue"
            return role
    return o["separator_role"]                 # 色相落在所有带之外 ⇒ 无铜阻焊


# --------------------------------------------------------------------------
# 唯一的对外接口
# --------------------------------------------------------------------------
def derive(cls, art, cfg, px_per_mm):
    """满幅平涂撞色图的图层来源。**这是本模块唯一的对外接口**（s2_binary 调）。

    参数
      cls          (H,W) uint8 类别图：0=black 1=navy 2=midblue 3=white
                   4=gold 5=deepblue 6=skin。本模块**不用它做分色**（s1 的
                   五类语义在这张图上把洋红和青绿都判成 WHITE 70.0%：色相阈值
                   是对深蓝底插画拟合的），只在 RGB 读不到时兜底。
      art          (H,W) uint8 主体掩膜（s2 已用 bgmodel 算过）。``frame_art=True``
                   时**被覆盖成整幅**（理由见模块 docstring：平涂海报的「背景」
                   本身就是三种颜料，丢弃它等于静默删掉 80.2% 的画面）。
      cfg          整个 config dict。读 ``cfg["flat"]``（全部键有默认值），
                   丝印间距另读 ``cfg["rules"]``（不许改阈值，只许读）。
      px_per_mm    设计栅格（px/mm），用于把像素换成 mm。

    返回 dict
      ``art`` / ``navy`` / ``midblue`` / ``deepblue`` / ``white`` / ``gold``
                    (H,W) uint8 {0,1}；没给的键走 s2 原有语义
      ``evidence``  判据数值（背景读数 / 每个色相的映射与命中的 px / 每层 px 与 mm² /
                    两种 art 口径下的 inflate_pp / 丝印让出的间距）
    """
    cls = np.asarray(cls)
    h, w = cls.shape[:2]
    px = float(px_per_mm) if px_per_mm else 0.0
    o = _read_cfg(cfg)
    rules = (cfg or {}).get("rules") or {}

    zeros = np.zeros((h, w), np.uint8)
    ev = {
        "px_per_mm": round(px, 4),
        "shape": [int(h), int(w)],
        "cfg": {k: (v if not isinstance(v, list) else [list(b) for b in v])
                for k, v in o.items()},
        "reason": "ok",
    }

    rgb, rgb_meta = _load_rgb((h, w), cfg)
    ev["rgb_source"] = rgb_meta
    if rgb is None:
        # 没有工作分辨率 RGB ⇒ 退回 cls 语义（旧的「art & (cls==X)」），并**显式记账**：
        # 退化的结论必须可见，不许看起来像「量过了」。
        ev["reason"] = "work rgb unavailable; falling back to cls semantics"
        ev["bg_share"] = None
        ev["bg_border_share"] = None
        ev["is_full_bleed"] = None
        ev["bg_evidence_unavailable"] = rgb_meta.get("reason", "unknown")
        out = {"art": (np.ones((h, w), np.uint8) if o["frame_art"] else None),
               "evidence": ev}
        for r in _ROLES:
            out[r] = None
        print("ART_FLAT=WARN no work rgb (%s); layers fall back to cls"
              % ev["bg_evidence_unavailable"])
        return out

    # ---- 1) 平涂色测量 + 每个色相带的命中 px --------------------------------
    tones, merged = _tones(rgb, o)
    ev["tones_merged"] = int(merged)
    ev["tones"] = [{"rgb": t["rgb"], "hex": "#%02X%02X%02X" % tuple(t["rgb"]),
                    "h": t["h"], "s": t["s"], "v": t["v"],
                    "share": round(t["share"], 5), "px": int(t["px"]),
                    "role": _band_of(t["h"], t["s"], t["v"], o)}
                   for t in tones]

    # 按色相带汇总命中 px（这就是「每个阈值命中了多少 px」）
    band_px = {}
    for t in ev["tones"]:
        key = "%s(h=%s,v=%s)" % (t["role"], t["h"], t["v"])
        band_px[key] = band_px.get(key, 0) + t["px"]
    ev["band_hits_px"] = band_px
    ev["band_hits_share"] = {k: round(v / float(h * w), 5)
                             for k, v in band_px.items()}

    # ---- 2) 逐像素归到最近的平涂色心；超 tol 的混合像素 → separator ----------
    flat = np.asarray(rgb).reshape(-1, 3).astype(np.float32)
    centers = np.asarray([t["rgb"] for t in ev["tones"]], np.float32)
    best_d = np.full(flat.shape[0], np.inf, np.float32)
    best_i = np.zeros(flat.shape[0], np.int32)
    for i in range(centers.shape[0]):
        d2 = ((flat - centers[i]) ** 2).sum(1)
        upd = d2 < best_d
        best_d[upd] = d2[upd]
        best_i[upd] = i
    best_d = np.sqrt(best_d)
    tol = float(o["tone_tol"])
    ambiguous = best_d > tol
    role_of_tone = [t["role"] for t in ev["tones"]]
    role_idx = np.array([_ROLES.index(r) for r in role_of_tone], np.int8)
    pix_role = np.full(flat.shape[0], _ROLES.index(o["separator_role"]), np.int8)
    ok = ~ambiguous
    pix_role[ok] = role_idx[best_i[ok]]
    pix_role = pix_role.reshape(h, w)
    ev["ambiguous_px"] = int(ambiguous.sum())
    ev["ambiguous_share"] = round(float(ambiguous.mean()), 5)
    ev["tone_tol"] = tol

    masks = {r: (pix_role == _ROLES.index(r)) for r in _ROLES}

    # ---- 3) 丝印必须离开窗：在丝印一侧让出 rules 的间距 ----------------------
    # 平涂撞色图的色块直接贴邻 ⇒ 丝印与铜之间没有间距 ⇒ s6 的 silk.to_mask
    # （≥0.08 mm）必红。让出的像素记 separator（无铜纯阻焊），**不许并回铜**。
    gap_mm = o["silk_gap_mm"]
    if gap_mm is None:
        gap_mm = (_as_float(rules.get("silk_to_mask_mm"), 0.08)
                  + _as_float(rules.get("mask_expand_mm"), 0.03))
    gap_px = int(np.ceil(max(0.0, float(gap_mm)) * px)) if px > 0 else 0
    ev["silk_gap_mm"] = round(float(gap_mm), 4)
    ev["silk_gap_px"] = gap_px
    ev["silk_let_px"] = 0
    if gap_px > 0 and masks["white"].any():
        import geo
        # 铜（含沉金）膨胀 gap_px 后与丝印相交的部分，从丝印里让出去
        copper_any = masks["navy"] | masks["deepblue"] | masks["gold"]
        if copper_any.any():
            near = geo.dilate(copper_any.astype(np.uint8),
                              float(gap_px)).astype(bool)
            let = masks["white"] & near
            ev["silk_let_px"] = int(let.sum())
            masks["white"] = masks["white"] & ~near
            masks[o["separator_role"]] = (masks[o["separator_role"]] | let)
    ev["silk_let_share"] = round(float(ev["silk_let_px"]) / float(h * w), 5)

    # ---- 4) 背景读数（bgmodel 原样口径）-------------------------------------
    subject = None
    try:
        import bgmodel
        bg = bgmodel.border_connected_background(rgb,
                                                 color_tol=float(o["bg_color_tol"]))
        bev = bgmodel.background_evidence(rgb, bg)
        subject = bgmodel.subject_from_bg(bg)
        ev["bg"] = bev
        ev["bg_share"] = bev["bg_share"]
        ev["bg_border_share"] = bev["bg_border_share"]
        ev["is_white_bg"] = bev["is_white_bg"]
        ev["is_full_bleed"] = bev["is_full_bleed"]
        ev["border_tones"] = bev["border_tones"]
        ev["border_share"] = bev["border_share"]
        # 单个主导边框色（tests/eval_palette.py::metrics 的 bg_share 口径）
        dom = np.asarray(bev["border_tones"][0], np.float32)
        dom_share = float((np.sqrt(((rgb.astype(np.float32) - dom) ** 2)
                                   .sum(2)) <= float(o["bg_color_tol"])).mean())
        ev["bg_share_single_tone"] = round(dom_share, 5)
        ev["bg_dominant_tone"] = [int(v) for v in bev["border_tones"][0]]
        ev["subject_share"] = round(float(subject.mean()), 5)
    except Exception as exc:               # 背景模型失败不许把流水线带崩
        ev["bg"] = None
        ev["bg_share"] = None
        ev["bg_error"] = str(exc)
        print("ART_FLAT=WARN bgmodel failed (%s); bg evidence unavailable"
              % exc, file=__import__("sys").stderr)

    # ---- 5) 板框：平涂海报 ⇒ 画面框 -----------------------------------------
    # 这是设计决定，**不是**剪影测量：board IoU vs 画面框 = 1.0 定义上必然。
    if o["frame_art"]:
        art_out = np.ones((h, w), np.uint8)
        ev["board_is_frame"] = True
        ev["board_iou_vs_frame"] = 1.0
    else:
        art_out = (np.asarray(art) != 0).astype(np.uint8)
        ev["board_is_frame"] = False
        ev["board_iou_vs_frame"] = round(float(art_out.mean()), 5)

    # ---- 6) 两种 art 口径下的 inflate_pp（都回传，别只引一个）---------------
    if ev.get("bg_share_single_tone") is not None:
        bgs = float(ev["bg_share_single_tone"])
        ev["inflate_pp_frame"] = round(
            100.0 * (float(art_out.mean()) - (1.0 - bgs)), 2)
        subj_share = float(ev.get("subject_share") or 0.0)
        ev["inflate_pp_subject"] = round(
            100.0 * (subj_share - (1.0 - bgs)), 2)
        ev["inflate_pp_note"] = (
            "art≡画面框时 inflate_pp ≡ 100*bg_share_single_tone，与剪影质量无关"
            "（本图 +%.2f pp）；换 subject 剪影是 %.2f pp。两个都不是「剪影准不准」，"
            "是「背景算不算颜料」这个口径差。" %
            (ev["inflate_pp_frame"], ev["inflate_pp_subject"]))

    # ---- 7) 反证：若改用 subject 剪影当板，各层会被切掉多少 ------------------
    if subject is not None and o["frame_art"]:
        subj = (subject != 0)
        ev["alt_subject_share"] = round(float(subj.mean()), 5)
        ev["alt_subject_clip"] = {
            r: int((masks[r] & ~subj).sum()) for r in _ROLES if masks[r].any()}
        ev["alt_subject_kept"] = {
            r: int((masks[r] & subj).sum()) for r in _ROLES if masks[r].any()}
        ev["alt_subject_note"] = (
            "把 bgmodel.subject_from_bg 的剪影当板（%.4f）会把 gold/white 等层整块"
            "切掉（kept 见 alt_subject_kept），等于静默丢掉大部分画面，故不采用"
            % float(subj.mean()))

    # ---- 8) 每层 px / mm²（分母写出来：/ (h*w) 与 / px²）--------------------
    tot = float(h * w)
    ev["roles"] = {}
    for r in _ROLES:
        if not masks[r].any():
            continue
        ev["roles"][r] = {
            "px": int(masks[r].sum()),
            "share": round(float(masks[r].mean()), 5),
            "mm2": (round(float(masks[r].sum()) / (px * px), 3) if px > 0 else None),
        }
    ev["roles_total_px"] = int(sum(v["px"] for v in ev["roles"].values()))

    out = {"art": art_out, "evidence": ev}
    for r in _ROLES:
        out[r] = (np.ascontiguousarray(masks[r].astype(np.uint8))
                  if masks[r].any() else None)

    # s2 只把非 art 键的**名字**记进 roles（不记内容）⇒ 判据数值必须自己打一行。
    _r = ev.get("roles", {})
    print("ART_FLAT=OK tones=%d bg_share=%s bg_border_share=%s "
          "full_bleed=%s board_is_frame=%s inflate_pp(frame/subject)=%s/%s "
          "silk_let=%dpx(%smm) roles=%s ambig=%dpx" % (
              len(ev.get("tones") or []),
              ev.get("bg_share"), ev.get("bg_border_share"),
              ev.get("is_full_bleed"), ev.get("board_is_frame"),
              ev.get("inflate_pp_frame"), ev.get("inflate_pp_subject"),
              ev.get("silk_let_px", 0), ev.get("silk_gap_mm"),
              ",".join("%s:%.4f" % (k, v["share"]) for k, v in _r.items()),
              ev.get("ambiguous_px", 0)))
    return out


if __name__ == "__main__":   # 手工体检：python tools/art_flat.py <图> [...]
    import sys

    from PIL import Image

    for path in sys.argv[1:]:
        arr = np.asarray(Image.open(path).convert("RGB"))
        r = derive(np.zeros(arr.shape[:2], np.uint8), None,
                   {"source": path, "flat": {}}, 26.0)
        e = r.get("evidence") or {}
        print(path, "bg_share=%s is_full_bleed=%s" % (e.get("bg_share"),
                                                      e.get("is_full_bleed")))
        for k, v in (e.get("roles") or {}).items():
            print("   %-9s share=%.4f px=%d" % (k, v["share"], v["px"]))
