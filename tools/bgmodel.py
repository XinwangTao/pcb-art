# -*- coding: utf-8 -*-
"""背景模型：不再假设「背景是白的」。

为什么需要这个文件
==================
本流水线原来的背景模型是写死的 ``min(RGB) > 232`` 再从四角 floodFill
（见 s2_binary.body_mask 与参考实现 make_geometry.subject_mask）。它只对
「白底插画」成立。四张语料图里有三张不成立，实测读数写在
``out/CORPUS-REPORT.md`` §6：

* ``02-lineart``：白底 + 一圈贴边黑色细框。框是闭合环，四角 floodFill 只能
  标到框外那条窄边，框内全部算主体 → ``inflate +87.5 pp``（整幅当板）
* ``03-saturated``：满幅洋红/橙/黄撞色，压根没有白色 → 判不出任何背景 →
  ``fg 100% / inflate +55.6 pp``
* ``04-halftone``：整幅网点渐晕，没有主体轮廓 → ``inflate +17.3 pp``

参考仓库 ``_tmp/pcb-art-board/scripts/make_lineart.py`` 给的做法不是「换个
阈值」，而是**按图类换一套语义**（线描图不能用最大连通域取主体，否则丢线）。
这个文件只负责其中「背景是什么」这一半：

1. ``border_connected_background`` —— 把「白」放宽成「与画面边框同色的连通区域」。
   这是 near-white floodFill 的严格泛化：白底图上的结果与旧模型几乎一致
   （tests 里有 IoU > 0.95 的不变量），而满幅撞色图能把背景吃掉。
2. ``subject_from_bg`` —— 取反 + 清理 + 孔洞回填。
3. ``background_evidence`` —— 输出可复算的读数（含 is_full_bleed），
   让「这图没有板形」成为一个**被量出来的结论**，而不是悄悄当主体。

为什么用「种子色 + 连通」而不是队列式渐变生长
----------------------------------------------
队列 BFS（邻接像素颜色差 <= tol）会把 04 那种渐晕一路吸进来 —— 逐像素只差
几个色阶，但走 500 px 就到了纯白。那不是「背景的边界」，那是没有边界。
所以这里用两段式：先按**边界种子色**判同色像素，再只保留与边框连通的部分。
它对渐变是保守的（宁可少算背景），这正确：少算背景会多留主体，是可见的错；
多算背景会把主体吃掉，是不可见的错。
"""
from collections import deque

import numpy as np

import geo

__all__ = ["border_tones", "border_connected_background", "subject_from_bg",
           "background_evidence"]


def _border_ring_mask(shape, frac=0.03):
    """边框环（宽 = frac * 短边）的布尔掩膜。"""
    h, w = shape[:2]
    band = max(1, int(round(float(frac) * min(h, w))))
    m = np.zeros((h, w), bool)
    m[:band, :] = True
    m[-band:, :] = True
    m[:, :band] = True
    m[:, -band:] = True
    return m


def border_tones(rgb, frac=0.03, max_tones=6, quant=16):
    """边框环上的主色调（量化到 quant 级后按出现次数降序），最多 max_tones 个。

    返回 ``[(r, g, b), ...]`` 与占比 ``[float, ...]``。
    **不下「背景是哪一个」的结论** —— 满幅撞色图的边框本来就可能是好几种色，
    这里只报事实，判断留给调用方。
    """
    ring = _border_ring_mask(rgb.shape, frac)
    px = rgb[ring].reshape(-1, 3)
    if px.size == 0:
        return [], []
    q = (px.astype(np.int32) // int(quant)) * int(quant)
    keys, inv, counts = np.unique(q, axis=0, return_inverse=True,
                                  return_counts=True)
    order = np.argsort(-counts)[:max_tones]
    total = float(len(px))
    # ⚠ 返回的必须是**该桶内真实像素的均值**，不是桶原点。用桶原点会让
    # (255,255,255) 的白底与桶原点 (240,240,240) 差 26，超过 tol=18 而被判
    # 成「不是背景」——02-lineart 上一版就因此算出 bg=0.024（白底完全没识别）。
    tones = []
    for i in order:
        sel = inv == i
        mean = px[sel].mean(axis=0)
        tones.append((int(round(mean[0])), int(round(mean[1])),
                      int(round(mean[2]))))
    shares = [float(counts[i]) / total for i in order]
    return tones, shares


def border_connected_background(rgb, color_tol=18.0, border_frac=0.03,
                                quant=16, max_tones=6):
    """返回背景掩膜 ``{0,1}``：与边框同色、且与边框连通的那部分。

    ``color_tol`` 是 RGB 欧氏距离的容差（0..441）。默认 18 的含义：JPEG 抖动
    与抗锯齿造成的同色漂移通常在 10 以内，而两种不同颜料之间的距离远大于
    30（洋红 (230,0,120) 到橙 (255,140,0) 约 190），所以 18 既能吃掉噪声，
    也跨不过色块边界。
    """
    h, w = rgb.shape[:2]
    a = rgb.astype(np.int32)
    tones, _shares = border_tones(rgb, border_frac, max_tones=max_tones,
                                 quant=quant)
    if not tones:
        return np.zeros((h, w), np.uint8)
    # 1) 与任一「边框主色」足够近的像素 —— 这是候选背景，不含连通性
    near = np.zeros((h, w), bool)
    tol2 = float(color_tol) ** 2
    for r, g, b in tones:
        d2 = ((a[..., 0] - r) ** 2 + (a[..., 1] - g) ** 2 + (a[..., 2] - b) ** 2)
        near |= d2 <= tol2
    # 2) 只保留从边框出发能走到的部分（4 邻接）。
    #    ⚠ 不要写成 Python deque BFS：基准板是 3536×3952 = 14.2M 像素，
    #    逐像素出队的 BFS 要跑好几分钟（实测被上一版拖死过一次）。
    #    「与边框连通」等价于「在 near 的连通域里、且该域含边框种子像素」，
    #    用 geo.label 一次标完即可，C 速度。
    seed = near & _border_ring_mask(rgb.shape, border_frac)
    if not seed.any():
        return np.zeros((h, w), np.uint8)
    lab, n = geo.label(near, 8)
    if n == 0:
        return np.zeros((h, w), np.uint8)
    seed_ids = np.unique(lab[seed])
    seed_ids = seed_ids[seed_ids > 0]
    if seed_ids.size == 0:
        return np.zeros((h, w), np.uint8)
    keep = np.zeros(max(int(lab.max()), 1) + 1, bool)
    keep[seed_ids] = True
    return keep[lab].astype(np.uint8)


def subject_from_bg(bg_mask, close_px=3.0, keep_largest=True, min_area_px=0):
    """背景取反 → 主体。做三件事：闭合小缺口、只留最大连通域、回填内部孔洞。

    孔洞回填是必须的：线描图/眼睛/耳环这类「主体内的封闭背景」如果不回填，
    出来就是板上的真孔，而且 s6 的 gko.one_piece 门会因为多件而红。
    """
    subj = (np.asarray(bg_mask) == 0).astype(np.uint8)
    if min_area_px and subj.sum() < min_area_px:
        return np.zeros_like(subj)
    if close_px and close_px > 0:
        subj = geo.close(subj, float(close_px))
    if keep_largest:
        lab, n = geo.label(subj, 8)
        if n > 1:
            sizes = np.bincount(lab.ravel())
            sizes[0] = 0
            subj = (lab == int(sizes.argmax())).astype(np.uint8)
    return geo.fill_holes(subj).astype(np.uint8)


def background_evidence(rgb, bg_mask, border_frac=0.03):
    """背景的可复算读数。``is_full_bleed`` 是这张图「有没有板形」的判据。"""
    bg = np.asarray(bg_mask) != 0
    h, w = rgb.shape[:2]
    tones, shares = border_tones(rgb, border_frac)
    ring = _border_ring_mask(rgb.shape, border_frac)
    rgb_min = rgb.min(axis=2)
    return {
        "border_tones": [list(t) for t in tones],
        "border_share": [round(s, 4) for s in shares],
        "bg_share": round(float(bg.mean()), 5),
        "bg_border_share": round(float(bg[ring].mean()), 5),
        "is_white_bg": bool(float((rgb_min > 232).mean()) > 0.5),
        # 背景占满 >85% 且边框环几乎全是背景 = 没有可分辨的板形
        "is_full_bleed": bool(bg.mean() > 0.85 and bg[ring].mean() > 0.97),
        "border_tones_n": len(tones),
    }


if __name__ == "__main__":  # 手工体检：python tools/bgmodel.py <图> [...]
    import sys

    from PIL import Image

    for path in sys.argv[1:]:
        arr = np.asarray(Image.open(path).convert("RGB"))
        m = border_connected_background(arr)
        subj = subject_from_bg(m)
        print(path, "fg=%.4f" % float(subj.mean()),
              background_evidence(arr, m))
