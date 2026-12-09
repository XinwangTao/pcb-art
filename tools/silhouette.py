# -*- coding: utf-8 -*-
"""pcb-art/tools/silhouette.py — 白底主体检测 + 剪影量化指标（纯 numpy）。

为什么单独一个模块：这条流水线最危险的失效模式不是「颜色分错」，而是**剪影 /
背景模型把整幅画面当成板**（out/CORPUS-REPORT.md §6/§7：lineart fg 94.29% /
mis_fg 100% / inflate +87.5pp）。修它需要两件东西分开：一个能吃掉背景的主体
掩膜，和一把能当场量出「掩膜比背景之外的东西大了几个百分点」的尺子。本模块只
做这两件事——尺寸、颜色、板框都不碰，方便在 s2 前后任意 A/B。

与参考实现（_tmp/pcb-art-board/scripts/make_geometry.py:124 subject_mask）的差别，
每条都有实测理由，不是偏好：

  1) 背景不只认「近白」。参考实现只从四角 floodFill 近白像素，遇到深底图会一个
     背景像素都认不出、subj 直接等于整幅——本仓库 source.jpg（黑底角色插画 +
     EDA 界面截图）就是这种情况。这里先用边框环的最频色调定背景色：环是白的
     就走近白阈值（与参考等价），环是别的颜色才退化成「与环色调距离 <= 容差」。
  2) 参考的「背景 3×3 膨胀后取反」会把主体每边**无条件**削掉 1 px。合成方块上
     60x60 的 IoU 从 1.0 掉到 0.94，板框永远偏小一圈，细笔画上是纯损失。这里
     只把「本身就像背景色的边缘杂色（JPEG 光晕）」膨胀进背景，主体深色边缘不动。
  3) 分不出主体时（全黑 / 全白这类没有背景-主体反差的图）降级返回**整幅主体**，
     不抛 SystemExit：空板框会以更远、更难查的方式炸；而整幅主体恰好会被
     silhouette_metrics 的 mis_fg_pct / inflate_pp 当场抓出来报警。
  4) 边界连通判据用「边框环」而不是「最外 1 px」。tests/corpus/02-lineart.png
     四边压了 6 px 黑框，白场与最外 1 px 根本不连通，按最外像素判会把整幅都当
     主体（实测 fg 100%，和要修的病一模一样）；改用与 tests/eval_palette.py
     border_ring() 同口径的环带后，框内的白场才算背景。

口径说明（重要）：silhouette_metrics 的四个键与 tests/eval_palette.py 的
metrics() 同名同义（fg_pct / bg_like_pct / mis_fg_pct / inflate_pp）。差别只在
「背景色调」的判定方式：eval_palette 用 k-means 调色板 + 最近簇标签（需要
s1/palette 全套依赖），本模块是纯 numpy 单文件工具，用 4 bit/通道 量化箱的最频
箱均值 + RGB 欧氏容差（BG_TONE_TOL=40）近似。该近似在纯色图上与 eval 完全一致
（白底：容差 40 等价于 min 通道 > 232），在连续色调图上只差几个百分点——所以
跨模块比较 inflate_pp 时看量级与符号，不要把两套读数混着当同一把尺子。

色序：所有判据只用通道 min 或三通道对称的欧氏距离，RGB / BGR 混着传结果不变。

只依赖 numpy + 标准库，同目录的 geo.py 复用连通域 / 填洞 / 圆盘形态学。
"""

from __future__ import annotations

import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import geo  # noqa: E402

# 边框环宽度占比：与 tests/eval_palette.py:border_ring 同口径（不能各写一套）。
BORDER_FRAC = 0.03
# 判定「近白底色」的容差：环色调 min 通道 >= near_white_min - 8 时走白底分支。
# 8 是给 JPEG 白底（会在 250 上下抖）留的余量；纯黑/纯色底不会误入白底分支。
WHITE_SNAP = 8
# 非白底时「与背景色调距离 <= BG_TONE_TOL」算背景。
# 40 是校准值：256-232=24 的每通道差，三通道同时偏移时欧氏距离约 41.6，
# 即 tol=40 在白底上与 near_white_min=232 几乎等价（差 1 个亮度级）。
BG_TONE_TOL = 40.0
# 光晕（JPEG 振铃 / 抗锯齿过渡带）的宽松容差：比背景色更远但仍是背景颜料的
# 边缘像素。只作用在与外部背景 8 邻接的 1 px 上，主体自身边缘不动。
HALO_GAP = 32          # 白底：min 通道 > near_white_min - 32
HALO_SCALE = 1.35      # 非白底：距离 <= BG_TONE_TOL * 1.35


# --------------------------------------------------------------- 基础工具

def border_ring(H: int, W: int, frac: float = BORDER_FRAC) -> np.ndarray:
    """边框环带（宽 max(4, round(min(H,W)*frac))），bool[H,W]。

    与 tests/eval_palette.py:border_ring 完全同口径——背景色调的取样子域必须
    一致，否则同一张图在两个模块里会得出不同的"背景"。
    """
    bw = max(4, int(round(min(int(H), int(W)) * float(frac))))
    ring = np.zeros((H, W), dtype=bool)
    ring[:bw, :] = True
    ring[-bw:, :] = True
    ring[:, :bw] = True
    ring[:, -bw:] = True
    return ring


def _as_rgb(rgb) -> np.ndarray:
    """统一成 int32 (H,W,3)；兼容 PIL.Image / 灰度 / RGBA。不改变色序。"""
    arr = np.asarray(rgb)
    if arr.ndim == 2:
        arr = np.repeat(arr[..., None], 3, axis=2)
    if arr.ndim != 3 or arr.shape[2] < 3:
        raise ValueError("rgb 必须是 (H,W,3) 或灰度图，得到的形状 %r"
                         % (tuple(arr.shape),))
    if arr.shape[0] == 0 or arr.shape[1] == 0:
        raise ValueError("空图不能做主体检测")
    return np.ascontiguousarray(arr[..., :3]).astype(np.int32)


def _tone_and_dist(img: np.ndarray, ring: np.ndarray):
    """边框环最频色调 + 全帧到该色调的 RGB 欧氏距离。

    最频色调用 4 bit/通道 量化箱（4096 箱）的众数箱，取该箱在环内像素的均值
    作代表色：直接取"环内众数单个颜色"会被 JPEG 噪声打散到几千个近似色上，
    一个箱子都聚不起来；取箱均值既稳又不用 k-means。
    """
    q = img >> 4
    keys = (q[..., 0] << 8) | (q[..., 1] << 4) | q[..., 2]
    counts = np.bincount(keys[ring].ravel(), minlength=4096)
    mode = int(counts.argmax())
    sel = ring & (keys == mode)
    tone = (img[sel].mean(axis=0) if bool(sel.any())
            else img[ring].mean(axis=0)).astype(np.float32)
    diff = img.astype(np.float32) - tone
    dist = np.sqrt(np.einsum("...c,...c->...", diff, diff))
    return tone, dist


def _dilate_sq(mask: np.ndarray, r: int) -> np.ndarray:
    """方形结构元膨胀，边长 2r+1。

    可分离（先行后列）在方形结构元下是**精确**等价的（矩形 SE 的 Minkowski
    和可分解），比整窗滑窗省 (2r+1)² 倍内存；r 只取 0/1/2，没有性能压力，
    但这样写不会因为 close_px 被人调大就爆内存。
    """
    r = int(r)
    if r <= 0:
        return np.asarray(mask, bool).copy()
    m = np.asarray(mask, bool)
    rows = m.copy()
    for k in range(1, r + 1):
        rows[k:, :] |= m[:-k, :]
        rows[:-k, :] |= m[k:, :]
    out = rows.copy()
    for k in range(1, r + 1):
        out[:, k:] |= rows[:, :-k]
        out[:, :-k] |= rows[:, k:]
    return out


def _erode_sq(mask: np.ndarray, r: int) -> np.ndarray:
    """方形结构元腐蚀 = 背景膨胀后取反。"""
    return ~_dilate_sq(~np.asarray(mask, bool), r)


def _close_sq(mask: np.ndarray, k: int) -> np.ndarray:
    """方形闭运算，窗口边长 k（k<=1 原样返回）。

    k 与参考实现的 MORPH_CLOSE 核尺寸同一语义：k=5 -> 5x5（r=2）。
    偶数 k 向下取半（k=4 -> 3x3），因为整数格点上没有偶数边长的中心对称窗；
    调用方传的是 5，不受影响。
    """
    k = int(k)
    if k <= 1:
        return np.asarray(mask, bool).copy()
    r = k // 2
    return _erode_sq(_dilate_sq(mask, r), r)


def _border_connected(mask: np.ndarray, ring: np.ndarray,
                      connectivity: int = 4) -> np.ndarray:
    """与边框环带相连的 mask 连通域（外部背景/画布）。

    用环带而不是最外 1 px：02-lineart 的 6 px 黑框把白场完全包住，最外 1 px
    上没有任何背景像素，按它判会让整幅都变成主体（实测 fg 100%）。
    连通性取 4：外部背景从对角漏过去没有物理意义，8 连通会让细网纹、
    棋盘格背景整片漏成外部，把主体也带走。
    """
    lab, n = geo.label(mask, connectivity=connectivity)
    if n == 0:
        return np.zeros(mask.shape, dtype=bool)
    ids = np.unique(lab[ring])
    ids = ids[ids != 0]
    if ids.size == 0:
        return np.zeros(mask.shape, dtype=bool)
    return np.isin(lab, ids)


# --------------------------------------------------------------- 主体掩膜

def subject_mask(rgb, near_white_min: int = 232, close_px: int = 5,
                 keep_largest: bool = True) -> np.ndarray:
    """白底主体检测：返回 (H,W) uint8 {0,1}，1 = 主体/前景，0 = 背景。

    rgb 可以是 (H,W,3) uint8 的 RGB 或 BGR（判据与色序无关），也可以是 PIL.Image。

    流程（对应参考实现 subject_mask 的 6 步，但背景模型更稳）：
      1. 边框环最频色调定背景色 -> near_white（白底，同参考）或 oppose 距离阈值；
      2. 与边框环带 4 连通的外部背景（参考的四角 floodFill 的不漏判版本）；
      3. 背景色光晕像素 +1 px 并入外部背景（参考的 3x3 膨胀，但只吃背景色像素）；
      4. 取反得主体；分不出主体时降级为整幅（见模块 docstring 第 3 条）；
      5. keep_largest=True 时只留 8 连通的最大块（丢水印 / 孤立杂点）；
      6. close_px 方形闭运算 + 被主体包围的孔洞回填（环内空白并回主体）。

    close_px 真的起作用：它是闭运算窗口边长（5 -> 5x5），用于把主体上
    <= close_px-1 px 的裂缝/缝隙合上；<=1 表示不做闭运算。
    """
    img = _as_rgb(rgb)
    H, W = img.shape[:2]
    nw = float(near_white_min)
    ring = border_ring(H, W, BORDER_FRAC)
    tone, dist = _tone_and_dist(img, ring)
    white_bg = float(tone.min()) >= (nw - WHITE_SNAP)

    if white_bg:
        # 白底：照参考实现用近白阈值（min 通道），见模块 docstring 第 1 条。
        chan_min = img.min(axis=2)
        core = chan_min > nw
        halo = chan_min > (nw - HALO_GAP)
    else:
        # 非白底：与边框色调的距离阈值；否则深底图的背景一个像素都认不出。
        core = dist <= BG_TONE_TOL
        halo = dist <= BG_TONE_TOL * HALO_SCALE

    ext = _border_connected(core, ring, connectivity=4)
    # 光晕只取"贴着外部背景的 1 px"：JPEG 振铃在外侧，主体深色边缘不受影响。
    ext = ext | (halo & ~ext & _dilate_sq(ext, 1))
    subj = ~ext

    if not bool(subj.any()):
        # 全黑 / 全白这种没有反差的图：降级整幅主体，交给 metrics 报警。
        subj = np.ones((H, W), dtype=bool)

    if keep_largest:
        lab, n = geo.label(subj, connectivity=8)
        if n > 1:
            sizes = np.bincount(lab.ravel())
            sizes[0] = 0
            subj = lab == int(sizes.argmax())

    subj = _close_sq(subj, close_px)
    subj = geo.fill_holes(subj)
    return subj.astype(np.uint8)


# --------------------------------------------------------------- 量化指标

def silhouette_metrics(rgb, mask, near_white_min: int = 232,
                       border_frac: float = BORDER_FRAC) -> dict:
    """剪影/背景模型的自检读数，键与 tests/eval_palette.py:metrics() 对齐。

    fg_pct      = 100 * mask 均值（= 主体占全帧比例）
    bg_like_pct = 100 * 背景色调像素占全帧比例（全帧距离判定，不做连通性筛选，
                  与 eval 的 labels == bg_id 同义）
    mis_fg_pct  = 100 * bg_like 像素里被 mask 判成前景的比例（背景误判率）
    inflate_pp  = fg_pct - (100 - bg_like_pct)，"比背景之外多占了多少百分点"

    用法：正 inflate + 高 mis_fg = 把整幅当板了（要修的失效模式）；
    负 inflate = 掩膜比主体还小（丢主体），也报警。

    near_white_min 在 metrics 里不参与计算，只为与 subject_mask 参数对齐保留：
    bg_like 只按「与边框环最频色调的距离」判，掺进近白阈值会让白底图和非白底
    图的两组读数不可比。
    """
    img = _as_rgb(rgb)
    m = geo.as_mask(mask)
    if m.shape != img.shape[:2]:
        raise ValueError("mask 形状 %r 与 rgb 的 %r 不一致"
                         % (tuple(m.shape), tuple(img.shape[:2])))
    H, W = m.shape
    ring = border_ring(H, W, border_frac)
    _tone, dist = _tone_and_dist(img, ring)
    bg_like = dist <= BG_TONE_TOL

    fg_pct = 100.0 * float(m.mean())
    bg_like_pct = 100.0 * float(bg_like.mean())
    n_bg = int(bg_like.sum())
    mis_fg_pct = (100.0 * float((m & bg_like).sum()) / float(n_bg)
                  if n_bg > 0 else 0.0)
    return {
        "fg_pct": fg_pct,
        "bg_like_pct": bg_like_pct,
        "mis_fg_pct": mis_fg_pct,
        "inflate_pp": fg_pct - (100.0 - bg_like_pct),
    }


# --------------------------------------------------------------- A/B 对比

def compare_body_masks(mask_ref, mask_new) -> dict:
    """两套主体掩膜对比：{'iou','area_ratio','added_px','removed_px'}。

    area_ratio = new 面积 / ref 面积（ref 为空时：两者都空记 1.0，否则 inf）。
    iou 与 geo.round_trip_iou 同语义（两者都空记 1.0），这里自己算是因为
    added/removed 也要一起返回、一次遍历完。
    """
    a = geo.as_mask(mask_ref)
    b = geo.as_mask(mask_new)
    if a.shape != b.shape:
        raise ValueError("两个掩膜形状不一致：%r vs %r"
                         % (tuple(a.shape), tuple(b.shape)))
    inter = int((a & b).sum())
    union = int((a | b).sum())
    iou = 1.0 if union == 0 else float(inter) / float(union)
    na = int(a.sum())
    nb = int(b.sum())
    if na > 0:
        area_ratio = float(nb) / float(na)
    else:
        area_ratio = 1.0 if nb == 0 else float("inf")
    return {
        "iou": iou,
        "area_ratio": area_ratio,
        "added_px": int((b & ~a).sum()),
        "removed_px": int((a & ~b).sum()),
    }
