"""pcb-art/tools/geo.py — 栅格几何基础库（冻结接口 v1，见 CONTRACT.md）。

只依赖 numpy（2.3.5）。所有算法按精确实现，不做近似降级：
  * edt / edt_outside : Felzenszwalb & Huttenlocher 可分离平方距离变换（批量下包络）
  * dilate / erode    : 用精确 EDT 阈值实现圆盘结构元
  * label             : 行程编码 + 并查集，O(N)
  * fill_holes        : 背景 8 连通 label，只填不触边界的背景域
  * skeleton          : Zhang-Suen 两子迭代 + 256 项邻域 LUT（8 邻域只有 2^8 种状态）
  * contours          : 裂缝跟踪（每个前景像素是有向边界段的发射者），外环 CCW / 洞 CW
  * simplify_closed   : 闭合 Douglas-Peucker，双扫最远点对做固定种子
  * refill            : 偶奇规则扫描线 + 像素中心采样，多轮廓一起填

坐标约定：像素坐标 (col, row) == (x, y)，y 向下；多边形 (N,2) float64，列 (x, y)。
外环 shoelace 面积 > 0，洞 < 0。
"""

from __future__ import annotations

import json

import numpy as np

# EDT 的"无穷"哨兵：大而有限，避免 inf - inf 产生 nan。
# 最大真实平方距离 << 1e18（2000x2000 全图约 8e6），所以不会误伤。
_INF = 1e18


# --------------------------------------------------------------------- 基础

def load_cfg(path: str) -> dict:
    """读 json 配置，返回 dict。"""
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    return data


def as_mask(arr) -> np.ndarray:
    """把各式输入统一成 bool[H,W]。支持 PIL.Image / list / ndarray。"""
    if hasattr(arr, "convert"):  # PIL.Image
        tmp = np.asarray(arr.convert("L"))
    else:
        tmp = np.asarray(arr)
    if tmp.dtype == np.bool_:
        return tmp.copy()
    if tmp.ndim == 3:
        if tmp.shape[-1] in (3, 4):
            tmp = tmp[..., :3].any(axis=-1)
        else:
            tmp = tmp[..., 0]
    return tmp != 0


# ----------------------------------------------------------------- EDT 核心

def _dt1d_batch(f: np.ndarray) -> np.ndarray:
    """批量 1D 平方距离变换（下包络法）。

    f: (R, n) float64，f[r, q] 是第 r 行上采样点 q 的初值（平方坐标意义）。
    返回 D: (R, n)，D[r, x] = min_q ( f[r, q] + (x - q)^2 )。

    对 R 行同时维护 v[]/z[]：q 从 1 走到 n-1，每步用 numpy 对整批行求
    抛物线与当前包络的交点，凡需弹栈的行一起弹（k 向量化），不做 python 三重循环。
    """
    R, n = f.shape
    if n <= 1:
        return f.copy()
    if R == 0:
        return np.zeros_like(f)

    v = np.zeros((R, n), dtype=np.int64)      # 包络候选点下标
    # 交点（段边界）。整体先填 _INF：当前包络尾段之后的位置必须保持 _INF，
    # 否则评估阶段会把未初始化/过期数据当成段边界。
    z = np.full((R, n + 1), _INF, dtype=np.float64)
    z[:, 0] = -_INF
    k = np.zeros(R, dtype=np.int64)
    rows = np.arange(R)

    for q in range(1, n):
        fq = f[:, q] + float(q * q)
        s = np.empty(R, dtype=np.float64)
        while True:
            vk = v[rows, k]
            fvk = f[rows, vk] + (vk.astype(np.float64) ** 2)
            np.divide(fq - fvk, 2.0 * (q - vk), out=s)
            pop = s <= z[rows, k]
            if not pop.any():
                break
            # 只让需要弹的行弹栈；其余行下一轮算出同样的 s（无副作用）
            k[pop] -= 1
        k += 1
        v[rows, k] = q
        z[rows, k] = s
        z[rows, k + 1] = _INF

    xs = np.arange(n, dtype=np.float64)
    # 评估：每个 x 落在第几段。段边界 z[r, 0..m] 单调递增，
    # 逐行 searchsorted（行数 ≤ chunk，numpy 向量化不必退化成 python 三重循环）。
    D = np.empty_like(f)
    seg_count = k + 1                     # 每行有效段数 (R,)
    for r in range(R):
        mseg = int(seg_count[r])
        zr = z[r, :mseg + 1]
        vr = v[r, :mseg]
        if mseg <= 1:
            vv = np.full(n, int(vr[0]), dtype=np.int64)
        else:
            idx = np.searchsorted(zr, xs, side="right") - 1
            np.clip(idx, 0, mseg - 1, out=idx)
            vv = vr[idx]
        D[r] = (xs - vv.astype(np.float64)) ** 2 + f[r, vv]
    return D


def _dist_sq_to_seeds(seeds: np.ndarray, chunk: int = 512) -> np.ndarray:
    """返回每个像素到最近 seed 像素的平方欧氏距离（float64）。

    两趟可分离：先按行做 1D 变换，再按列做。按行分块以控制内存峰值。

    ⚠ 内存纪律（2026-12-10 实测 OOM 事故）：这个函数曾经同时持有
    `f` / `mid` / `gt` / `res` 四个**全图 float64** 中间量。基准板是
    3952×3536 = 13.97 M px，每份 111.8 MB，四份 ≈ 447 MB，再加上 `np.ascontiguousarray`
    的转置拷贝与 `res.T` 的返回视图，峰值能摸到 700 MB+。当时有三个全链在并发跑，
    s2 连 15.4 MiB 都分配失败直接崩掉。改法：
      * 第一趟的行结果**原地写进 `f`**（`_dt1d_batch` 的输出形状与 `f[r0:r1]` 相同），
        不再需要独立的 `mid`；
      * 第二趟直接对 `f.T` 的**切片**做 1D 变换，结果原地写回 `f.T` 的同一片，
        不再需要 `gt` 与 `res` 两份全图；
      * 返回时**不转置**，让调用方拿到 (W,H) 后再 `.T`（视图，零拷贝）；
        本函数保持「返回 (H,W)」的既有契约，用的是 `f.T` 的转置视图。
    改后同时活着的大数组从 4 份降到 1 份（`f`），峰值从 ~700 MB 降到 ~150 MB。
    输出与旧实现逐位相同（`test_geo.py` 520 条断言全绿是判据）。

    `chunk` 的单位是「一次处理多少行/列」，取 512 是这条流水线的历史值。
    """
    m = np.asarray(seeds, dtype=bool)
    H, W = m.shape
    if H == 0 or W == 0:
        return np.zeros((H, W), dtype=np.float64)
    f = np.where(m, 0.0, _INF)          # 唯一一份全图 float64
    # 第一趟：按行做 1D 变换，原地覆盖 f
    for r0 in range(0, H, chunk):
        r1 = min(r0 + chunk, H)
        f[r0:r1] = _dt1d_batch(f[r0:r1])
    # 第二趟：按列。f.T 是 (W,H) 的视图，按行切它就是按「原图的列」切，
    # 原地写回不会与正在读的 f 冲突（切的是不同列段）。
    ft = f.T
    for c0 in range(0, W, chunk):
        c1 = min(c0 + chunk, W)
        ft[c0:c1] = _dt1d_batch(ft[c0:c1])
    return ft.T                          # (H,W) 视图，零拷贝


def edt(mask) -> np.ndarray:
    """精确欧氏距离变换：mask 内 = 到最近 False 像素的距离；mask 外 = 0。

    边界情形：mask 全 True 时不存在 False 像素，用有限哨兵表示"无穷远"
    （内部值为 sqrt(_INF) == 1e9，而不是 nan/inf，避免污染下游算术）。
    """
    m = as_mask(mask)
    D = _dist_sq_to_seeds(~m)
    np.maximum(D, 0.0, out=D)
    return np.sqrt(D).astype(np.float32)


def edt_outside(mask) -> np.ndarray:
    """mask 外 = 到最近 True 像素的距离；mask 内 = 0。

    mask 全 False 时无 True 像素，返回哨兵 sqrt(_INF) == 1e9（理由同 edt）。
    """
    m = as_mask(mask)
    D = _dist_sq_to_seeds(m)
    np.maximum(D, 0.0, out=D)
    return np.sqrt(D).astype(np.float32)


# --------------------------------------------------- EDT 哨兵：不是距离，是"没量到"
# `edt()` 的哨兵（sqrt(_INF) == 1e9）表示**没有边界像素可比**，它不是距离，
# 也不该参与任何阈值比较：`1e9 >= 0.25` 恒真。任何把哨兵当读数用的地方都会
# 变成"恒通过的假绿"，而这正是本仓库铁律①（未知 ≠ 通过）要消灭的形态。
# 下面两个判据把那个恒真变成显式的"没量到"，供 s6_dfm 的 `edge.*` 先用再比。
EDT_SENTINEL = float(np.sqrt(_INF))


def has_boundary_pixels(mask) -> bool:
    """`mask` 里是否至少有一个 False 像素 —— 即 `edt(mask)` 有没有真边界可量。

    全 True 的掩膜没有 False 像素，`edt()` 对它返回哨兵 1e9 而不是距离。
    调用方要拿 EDT 当量具之前先问这一句，别事后去比对 1e9 那个魔数。
    """
    return bool((~as_mask(mask)).any())


def edt_is_sentinel(d) -> bool:
    """标量距离 `d` 是否就是 `edt()`/`edt_outside()` 的"没有边界像素"哨兵。

    只接受标量（0-d 或 python 数）；传数组会抛 TypeError 而不是静默取某个元素 ——
    "这段读数到底是哪一段"必须由调用方自己说清楚。

    阈值取哨兵的一半：真实距离不可能接近 5e8 px（2000×2000 全图对角线也只有
    ~2800 px），所以不会误伤正常读数。
    """
    return float(d) >= EDT_SENTINEL * 0.5


# ------------------------------------------------------------- 形态学（圆盘）

def widen_to_min_width(mask, target_half_px, max_bucket=6):
    """Grow only the sub-minimum parts of `mask` until the local width reaches
    2 * target_half_px. Never erodes, so nothing can break.

    Local width is read from the distance transform ON THE SKELETON, the only
    place EDT equals the true inscribed radius. A plain percentile over
    foreground EDT always reads ~1 px (boundary quantisation), and a per
    connected-component maximum misses thin necks inside large blobs -- v1
    fattened the whole artwork by 0.1155 mm on every run, v2 did nothing on
    necks and left bottom copper at 0.071 mm.

    Returns (widened_mask, stats).
    """
    if not mask.any():
        return mask, {"added_px": 0, "max_need_px": 0.0, "buckets": 0}
    d = edt(mask)
    sk = skeleton(mask)
    if not sk.any():
        return mask, {"added_px": 0, "max_need_px": 0.0, "buckets": 0}
    need = np.zeros(d.shape, dtype=np.float64)
    need[sk] = np.clip(float(target_half_px) - d[sk], 0.0, None)
    if not (need > 0).any():
        return mask, {"added_px": 0, "max_need_px": 0.0, "buckets": 0}

    # Max-propagate the requirement outward so pixels near a thin neck learn
    # that neck's shortfall (a binary dilation would lose the magnitude).
    reach = int(np.ceil(float(target_half_px))) + 1
    for _ in range(reach):
        need = np.maximum(need, dilate(need, 1.0))

    buckets = sorted({int(np.ceil(v)) for v in need[need > 0]})[:max_bucket]
    out = mask.copy()
    before = int(out.sum())
    for r in buckets:
        if r <= 0:
            continue
        sel = need >= float(r)
        if sel.any():
            out = out | dilate(mask & sel, float(r))
    return out, {
        "added_px": int(out.sum()) - before,
        "max_need_px": float(max(buckets)) if buckets else 0.0,
        "buckets": len(buckets),
    }


# ------------------------------------------------- 宽度量具（s3 与 s6 共用）
#
# 本项目踩过的坑：同一类量具被用了两次，两次口径不同，于是「优化侧」和
# 「审计侧」各说各话 —— s3_art 用「全层前景 EDT 的中位数」判断开窗宽度，
# 被大块铜区主导，自报 0.292 mm 合格；s6_dfm 从 Gerber 回读后用「每个连通域
# 的最宽处再取全局 min」，实测 0.112 mm 判红。优化侧停在自己的尺子认为够宽的
# 那一刻，审计侧却一直红着。
#
# 修复原则：量具只有一份实现，优化侧和审计侧都调用它。下面两个函数就是那唯一
# 的一份：s6_dfm.per_component_width（审计）和 s3_art 的补宽收敛判据（优化）。


def component_widths(mask, px_per_mm):
    """逐连通域的宽度（mm）：2 * 组内 max(EDT) / px_per_mm。

    返回 (widths float64[n], labels int32[H,W], n)；空掩膜返回
    (zeros(0), labels, 0)。widths[i] 对应 label i+1。

    注意这是「每个连通域最宽处」，对「大块铜里夹一条细颈」是盲的（细颈被
    组内的最大值掩盖）。它不是用来找细颈的 —— 找细颈用 widen_to_min_width
    的骨架局部 EDT。它在这里的职责只有一个：和 DFM 审计读同一个数。
    """
    lab, n = label(mask, 8)
    if n == 0:
        return np.zeros(0, dtype=np.float64), lab, 0
    dt = edt(mask)
    flat_lab = lab.ravel()
    flat_dt = dt.ravel()
    sel = flat_lab > 0
    maxdt = np.zeros(n + 1, dtype=np.float64)
    np.maximum.at(maxdt, flat_lab[sel], flat_dt[sel])
    return 2.0 * maxdt[1:] / float(px_per_mm), lab, n


def narrowest_per_component(mask, px_per_mm):
    """全层最窄特征宽度（mm）：每个连通域取组内 max(EDT)，再取全局 min。

    这是 s6_dfm `width.*` 那道门的量具，也是 s3_art 补宽收敛的量具 —— 两侧
    调用同一份实现，所以不可能再出现「优化侧认为够宽、审计侧判红」。

    返回 (width_mm, n_components)；空掩膜返回 (None, 0)。
    """
    widths, _lab, n = component_widths(mask, px_per_mm)
    if n == 0:
        return None, 0
    return float(widths.min()), int(n)


def dilate(mask, r_px: float, on_subpixel: str = "noop") -> np.ndarray:
    """圆盘膨胀：到最近 True 像素的距离 <= r_px。r_px=0 原样返回。

    边界约定：图外不算前景源（与 edt_outside 的语义一致）。

    **0 < r_px < 1 是空操作**：整数格点上非种子像素的最近距离平方 >= 1，
    sq <= r*r 只留下种子本身。所以收敛循环里对 <1 px 的增量调用 dilate 永远
    不会改变掩膜 —— 循环不收敛就会卡死，收敛判据也永远不会满足。这是本项目
    踩过的坑（见 tests/test_invariants.py::test_dilate_subpixel_is_noop_and_can_raise）。

    on_subpixel="noop"（默认，保留历史行为）时静默返回原掩膜；
    on_subpixel="raise" 时显式抛 ValueError —— 新代码、以及任何"想用膨胀逼近
    亚像素增量"的地方必须用后者，逼调用方把增量向上取整到整数像素。
    """
    m = as_mask(mask)
    r = float(r_px)
    if on_subpixel not in ("noop", "raise"):
        raise ValueError("on_subpixel must be 'noop' or 'raise', got %r"
                         % (on_subpixel,))
    if r <= 0.0:
        return m.copy()
    if 0.0 < r < 1.0 and on_subpixel == "raise":
        raise ValueError(
            "dilate() with 0 < r_px=%.4f < 1 is a no-op on an integer grid; "
            "round the request up to >= 1 px instead of silently doing nothing"
            % (r,))
    sq = _dist_sq_to_seeds(m)
    return sq <= r * r


def erode(mask, r_px: float) -> np.ndarray:
    """圆盘腐蚀：到最近 False 像素的距离 > r_px（即半径 r 的圆盘完全落在 mask 内）。

    边界约定：图外不参与判据（等价于"圆盘只要求落在图内的 mask 上"），
    与 edt 的阈值定义自洽，也满足 erode(m,r) == ~dilate(~m,r)。
    注：r_px=0.5 时（整数格点距离）等价于原样返回，这是圆盘度量下的正确行为。
    """
    m = as_mask(mask)
    r = float(r_px)
    if r <= 0.0:
        return m.copy()
    sq = _dist_sq_to_seeds(~m)
    return sq > r * r


def open_(mask, r_px) -> np.ndarray:
    """形态学开运算：先 erode 后 dilate。"""
    return dilate(erode(mask, r_px), r_px)


def close(mask, r_px) -> np.ndarray:
    """形态学闭运算：先 dilate 后 erode。"""
    return erode(dilate(mask, r_px), r_px)


# ------------------------------------------------------- 连通域（行程 + 并查集）

def label(mask, connectivity: int = 8):
    """连通域标记，labels 从 1 连续编号、0 为背景，返回 (labels int32, n)。

    行程编码（每行 run）+ 并查集，O(N)。8 连通时相邻行 run 的 overlap 判据放宽 1 px。
    """
    m = as_mask(mask)
    H, W = m.shape
    if H == 0 or W == 0 or not m.any():
        return np.zeros((H, W), dtype=np.int32), 0

    # 每行行程：padded 后在 0/1 跳变处取 run 起止（end 为开区间）
    pad = np.zeros((H, W + 2), dtype=np.int8)
    pad[:, 1:-1] = m
    d = np.diff(pad, axis=1)
    st = np.argwhere(d == 1)
    en = np.argwhere(d == -1)
    rows = st[:, 0].astype(np.int64)
    a = st[:, 1].astype(np.int64)          # run 起点列
    b = en[:, 1].astype(np.int64)          # run 终点列（开区间）
    nr = int(rows.size)

    parent = list(range(nr))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    conn8 = int(connectivity) != 4
    urows, roff = np.unique(rows, return_index=True)
    roff = np.append(roff, nr)

    for i in range(1, urows.size):
        if urows[i - 1] != urows[i] - 1:
            continue  # 上一行没有前景，跳过
        cs, ce = int(roff[i]), int(roff[i + 1])
        ps, pe = int(roff[i - 1]), int(roff[i])
        pb = b[ps:pe]
        pa = a[ps:pe]
        if conn8:
            # 条件：prev_start <= cur_end 且 prev_end >= cur_start
            lo = np.searchsorted(pb, a[cs:ce], side="left")    # prev_end >= cur_start
            hi = np.searchsorted(pa, b[cs:ce], side="right")   # prev_start <= cur_end
        else:
            # 条件：prev_start < cur_end 且 prev_end > cur_start
            lo = np.searchsorted(pb, a[cs:ce], side="right")
            hi = np.searchsorted(pa, b[cs:ce], side="left")
        for j in range(cs, ce):
            jj = j - cs
            for t in range(ps + int(lo[jj]), ps + int(hi[jj])):
                ra = find(j)
                rb = find(t)
                if ra != rb:
                    # 固定用较小 run 下标做根，保证编号与输入顺序无关、可复现
                    if ra < rb:
                        parent[rb] = ra
                    else:
                        parent[ra] = rb

    roots = np.fromiter((find(i) for i in range(nr)), dtype=np.int64, count=nr)
    uniq, first = np.unique(roots, return_index=True)
    order = np.argsort(first, kind="stable")
    sorted_roots = uniq[order]                    # 按首次出现（行优先）排序
    lab_of_root = np.zeros(nr, dtype=np.int32)
    lab_of_root[sorted_roots] = np.arange(1, sorted_roots.size + 1, dtype=np.int32)
    run_label = lab_of_root[roots]
    n = int(sorted_roots.size)

    # 把 run 标签铺回像素（向量化，避免逐 run python 切片）
    lengths = (b - a).astype(np.int64)
    total = int(lengths.sum())
    run_of = np.repeat(np.arange(nr, dtype=np.int64), lengths)
    start_off = np.repeat(np.cumsum(lengths) - lengths, lengths)
    offs = np.arange(total, dtype=np.int64) - start_off
    cols = a[run_of] + offs
    rr = rows[run_of]
    flat = np.zeros(H * W, dtype=np.int32)
    flat[rr * W + cols] = run_label[run_of]
    return flat.reshape(H, W), n


def fill_holes(mask) -> np.ndarray:
    """填洞：对背景做 8 连通 label，只保留触及图像边界的背景域为 False。"""
    m = as_mask(mask)
    if not m.any() or m.all():
        return m.copy()
    lab, n = label(~m, 8)
    if n == 0:
        return m.copy()
    border = np.unique(np.concatenate([lab[0, :], lab[-1, :], lab[:, 0], lab[:, -1]]))
    border = border[border != 0]
    external = np.isin(lab, border) if border.size else np.zeros_like(lab, dtype=bool)
    holes = (lab > 0) & (~external)
    return m | holes


# ------------------------------------------------------------- 细化（Zhang-Suen）

def _zs_luts():
    """预计算两套 256 项邻域删除表（8 邻域共 2^8 = 256 种状态，不是 4096）。

    位序：bit7..bit0 对应 p2(上), p3(右上), p4(右), p5(右下),
                     p6(下), p7(左下), p8(左), p9(左上)。
    """
    lut1 = np.zeros(256, dtype=np.int8)
    lut2 = np.zeros(256, dtype=np.int8)
    for code in range(256):
        p = [(code >> (7 - i)) & 1 for i in range(8)]
        p2, p3, p4, p5, p6, p7, p8, p9 = p
        B = p2 + p3 + p4 + p5 + p6 + p7 + p8 + p9
        if B < 2 or B > 6:
            continue
        seq = p + [p[0]]
        A = 0
        for i in range(8):
            if seq[i] == 0 and seq[i + 1] == 1:
                A += 1
        if A != 1:
            continue
        if (p2 * p4 * p6) == 0 and (p4 * p6 * p8) == 0:
            lut1[code] = 1
        if (p2 * p4 * p8) == 0 and (p2 * p6 * p8) == 0:
            lut2[code] = 1
    return lut1, lut2


_ZS1, _ZS2 = _zs_luts()


def skeleton(mask) -> np.ndarray:
    """Zhang-Suen 细化：1px 宽骨架，不改连通性与欧拉数。

    全 True / 全 False 原样返回（契约要求）；其余只在 bbox+1 的窗口上迭代。
    """
    m = as_mask(mask)
    H, W = m.shape
    if H == 0 or W == 0 or not m.any() or m.all():
        return m.copy()

    rr = np.flatnonzero(m.any(axis=1))
    cc = np.flatnonzero(m.any(axis=0))
    r0 = max(int(rr[0]) - 1, 0)
    r1 = min(int(rr[-1]) + 2, H)
    c0 = max(int(cc[0]) - 1, 0)
    c1 = min(int(cc[-1]) + 2, W)
    sub = m[r0:r1, c0:c1]

    p = np.zeros((sub.shape[0] + 2, sub.shape[1] + 2), dtype=np.int16)
    p[1:-1, 1:-1] = sub

    # 保护孤立的小连通块（<= 4 px，典型如 2x2 方块）：Zhang-Suen 的两个子迭代
    # 会同时判它们"可删"从而整块抹掉，破坏"不改连通性与欧拉数"。
    # 这些块与其他块 8 不相连，保护它们不影响其余部分的细化。
    small_lab, nsmall = label(sub, 8)
    protect = np.zeros(p.shape, dtype=bool)
    if nsmall:
        sizes = np.bincount(small_lab.ravel())
        tiny = np.flatnonzero((sizes <= 4) & (np.arange(sizes.size) > 0))
        if tiny.size:
            keep = np.isin(small_lab, tiny)
            protect[1:-1, 1:-1] = keep

    while True:
        changed = False
        for lut in (_ZS1, _ZS2):
            # 邻域位序必须与 LUT 一致：n2=上, n3=右上, n4=右, n5=右下,
            #                            n6=下, n7=左下, n8=左, n9=左上
            n2 = p[:-2, 1:-1]
            n3 = p[:-2, 2:]
            n4 = p[1:-1, 2:]
            n5 = p[2:, 2:]
            n6 = p[2:, 1:-1]
            n7 = p[2:, :-2]
            n8 = p[1:-1, :-2]
            n9 = p[:-2, :-2]
            idx = (n2 << 7) | (n3 << 6) | (n4 << 5) | (n5 << 4) | \
                  (n6 << 3) | (n7 << 2) | (n8 << 1) | n9
            core = p[1:-1, 1:-1]
            kill = (lut[idx] & core) & (~protect[1:-1, 1:-1])
            if kill.any():
                core -= kill
                changed = True
        if not changed:
            break

    out = np.zeros((H, W), dtype=bool)
    out[r0:r1, c0:c1] = p[1:-1, 1:-1].astype(bool)
    return out


# ---------------------------------------------------------------- 轮廓（裂缝跟踪）

def contours(mask) -> list:
    """裂缝跟踪提取闭合轮廓。

    每个前景像素是一个"方块"：它的每条与背景相邻的边发射一段**有向**边界段，
    方向固定使前景始终在行进方向右侧（y 向下坐标系）。因此：
      * 外环 shoelace 面积 > 0（CCW），洞 < 0（CW）；
      * 每条裂缝恰好被一个像素认领一次，洞与环天然不重不漏；
      * 折线首尾不重复同一点（闭合由调用方隐含）。
    对角接触（pinch vertex）处用"优先沿同一像素继续走"的规则拆环，保证外环总是简单环。
    """
    m = as_mask(mask)
    H, W = m.shape
    if H == 0 or W == 0 or not m.any():
        return []

    f = np.zeros((H + 2, W + 2), dtype=bool)
    f[1:-1, 1:-1] = m
    flat = m.ravel()
    rr = np.repeat(np.arange(H, dtype=np.int64), W)
    cc = np.tile(np.arange(W, dtype=np.int64), H)

    up = (~f[0:-2, 1:-1]).ravel() & flat
    dn = (~f[2:, 1:-1]).ravel() & flat
    lf = (~f[1:-1, 0:-2]).ravel() & flat
    rt = (~f[1:-1, 2:]).ravel() & flat

    # 边类型顺序固定 top/right/bottom/left，保证输出与输入顺序完全确定
    parts = []
    for t, sel in enumerate((up, rt, dn, lf)):
        idp = np.flatnonzero(sel)
        if idp.size == 0:
            continue
        r = rr[idp]
        c = cc[idp]
        if t == 0:      # 上边：左 -> 右
            x0, y0, x1, y1 = c, r, c + 1, r
        elif t == 1:    # 右边：上 -> 下
            x0, y0, x1, y1 = c + 1, r, c + 1, r + 1
        elif t == 2:    # 下边：右 -> 左
            x0, y0, x1, y1 = c + 1, r + 1, c, r + 1
        else:           # 左边：下 -> 上
            x0, y0, x1, y1 = c, r + 1, c, r
        key = (r * W + c) * 4 + t
        parts.append(np.stack([x0, y0, x1, y1, key, r * W + c], axis=1))
    E = np.concatenate(parts, axis=0)
    E = E[np.argsort(E[:, 4], kind="stable")]

    ex0 = E[:, 0].astype(np.int64).tolist()
    ey0 = E[:, 1].astype(np.int64).tolist()
    ex1 = E[:, 2].astype(np.int64).tolist()
    ey1 = E[:, 3].astype(np.int64).tolist()
    owner = E[:, 5].astype(np.int64).tolist()
    nE = len(ex0)

    start_map = {}
    for i in range(nE):
        key = ey0[i] * (W + 1) + ex0[i]
        lst = start_map.get(key)
        if lst is None:
            start_map[key] = [i]
        else:
            lst.append(i)

    used = bytearray(nE)
    polys = []
    for s in range(nE):
        if used[s]:
            continue
        sx, sy = ex0[s], ey0[s]
        cur = s
        pts = []
        for _ in range(nE + 1):
            used[cur] = 1
            x0, y0, x1, y1 = ex0[cur], ey0[cur], ex1[cur], ey1[cur]
            pts.append((x0, y0))
            if x1 == sx and y1 == sy:
                break
            cands = [e for e in start_map.get(y1 * (W + 1) + x1, ()) if not used[e]]
            if not cands:
                break  # 防御：理论上每个顶点入度 == 出度，不会走到这里
            if len(cands) == 1:
                cur = cands[0]
            else:
                # pinch vertex：优先"沿同一像素方块继续"，这样外环不会被并成非简单环
                own = owner[cur]
                pick = None
                for e in cands:
                    if owner[e] == own:
                        pick = e
                        break
                if pick is None:
                    # 退路：射线配对 {上,左} / {下,右}（保持前景在右侧的非交叉拆分）
                    dx = x1 - x0
                    dy = y1 - y0
                    rx, ry = -dx, -dy           # 来源射线
                    if ry == -1 and rx == 0:
                        want = (-1, 0)          # 上 -> 左
                    elif ry == 1 and rx == 0:
                        want = (1, 0)           # 下 -> 右
                    elif rx == -1 and ry == 0:
                        want = (0, -1)          # 左 -> 上
                    else:
                        want = (0, 1)           # 右 -> 下
                    for e in cands:
                        if ex1[e] - ex0[e] == want[0] and ey1[e] - ey0[e] == want[1]:
                            pick = e
                            break
                cur = pick if pick is not None else cands[0]
        if len(pts) >= 3:
            polys.append(np.asarray(pts, dtype=np.float64))
    return polys


# ------------------------------------------------------------- 闭合折线化简

def _dp_chain(pts: np.ndarray, tol: float) -> np.ndarray:
    """开折线 Douglas-Peucker，返回保留点下标（含首尾），迭代栈实现。"""
    n = pts.shape[0]
    if n <= 2:
        return np.arange(n, dtype=np.int64)
    keep = np.zeros(n, dtype=bool)
    keep[0] = True
    keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        i, j = stack.pop()
        if j <= i + 1:
            continue
        px, py = pts[i]
        vx = pts[j][0] - px
        vy = pts[j][1] - py
        seg = pts[i + 1:j]
        L = float(np.hypot(vx, vy))
        if L < 1e-12:
            d = np.hypot(seg[:, 0] - px, seg[:, 1] - py)
        else:
            d = np.abs(vx * (seg[:, 1] - py) - vy * (seg[:, 0] - px)) / L
        m = int(np.argmax(d))
        if d[m] > tol:
            k = i + 1 + m
            keep[k] = True
            stack.append((i, k))
            stack.append((k, j))
    return np.flatnonzero(keep)


def simplify_closed(pts, tol: float) -> np.ndarray:
    """闭合折线 Douglas-Peucker 化简，返回 (M,2) float64，M >= 4。

    种子用**最远点对**（双扫近似直径），而不是任取 index 0——否则闭合折线会因
    起点选择而退化。tol 单位是格点像素。
    """
    p = np.asarray(pts, dtype=np.float64)
    if p.ndim != 2 or p.shape[1] != 2:
        raise ValueError("pts 必须是 (N,2) 数组")
    if p.shape[0] > 1 and np.array_equal(p[0], p[-1]):
        p = p[:-1].copy()
    n = p.shape[0]
    if n <= 4:
        return p.copy()

    # 双扫最远点对
    d0 = np.hypot(p[:, 0] - p[0, 0], p[:, 1] - p[0, 1])
    i = int(np.argmax(d0))
    d1 = np.hypot(p[:, 0] - p[i, 0], p[:, 1] - p[i, 1])
    j = int(np.argmax(d1))
    if i == j:
        j = (i + n // 2) % n
    if i > j:
        i, j = j, i
    if i == j:
        return p.copy()

    tol = max(float(tol), 0.0)
    out_idx = None
    for scale in (1.0, 1.0 / 4, 1.0 / 16, 1.0 / 64, 1.0 / 256, 1.0 / 1024, 1.0 / 4096):
        idx1 = _dp_chain(p[i:j + 1], tol * scale)
        o1 = [i + int(x) for x in idx1]
        chain2 = np.vstack([p[j:], p[:i + 1]])
        idx2 = _dp_chain(chain2, tol * scale)
        o2 = [int((j + int(x)) % n) for x in idx2]
        cand = o1[:-1] + o2[:-1]   # 去掉两条链各自的末点（j 与 i），避免首尾重复
        out_idx = cand
        if len(cand) >= 4:
            break
    if out_idx is None or len(out_idx) < 4:
        # 退化到极点（例如全部共线）：保住原始点数，契约要求 >= 4
        return p.copy()
    return p[np.asarray(out_idx, dtype=np.int64)].copy()


# --------------------------------------------------------------- 偶奇规则回填

def refill(polys, shape) -> np.ndarray:
    """把轮廓（多轮廓一起）按偶奇规则光栅化回 mask。

    扫描线走像素中心（y = row + 0.5），所以格点裂缝边界上的像素不会出现
    "中心正好落在边界上"的退化；跨所有轮廓按 even-odd 规则配对填充。
    边界像素由"中心是否在内部"自然决定，无需额外补层。
    """
    H, W = int(shape[0]), int(shape[1])
    out = np.zeros((H, W), dtype=bool)
    if H == 0 or W == 0 or not polys:
        return out

    x0s, y0s, x1s, y1s = [], [], [], []
    for poly in polys:
        p = np.asarray(poly, dtype=np.float64)
        if p.ndim != 2 or p.shape[1] != 2 or p.shape[0] < 3:
            continue
        if np.array_equal(p[0], p[-1]):
            p = p[:-1]
        if p.shape[0] < 3:
            continue
        q = np.roll(p, -1, axis=0)
        x0s.append(p[:, 0]); y0s.append(p[:, 1])
        x1s.append(q[:, 0]); y1s.append(q[:, 1])
    if not x0s:
        return out
    X0 = np.concatenate(x0s); Y0 = np.concatenate(y0s)
    X1 = np.concatenate(x1s); Y1 = np.concatenate(y1s)
    ylo = np.minimum(Y0, Y1)
    yhi = np.maximum(Y0, Y1)
    dy = Y1 - Y0
    dx = X1 - X0
    nz = dy != 0.0

    for r in range(H):
        y = r + 0.5
        sel = (ylo <= y) & (y < yhi) & nz
        if not sel.any():
            continue
        t = (y - Y0[sel]) / dy[sel]
        xs = X0[sel] + t * dx[sel]
        xs.sort()
        nc = xs.size - (xs.size % 2)   # 奇偶规则：成对使用
        for k in range(0, nc, 2):
            xl = float(xs[k])
            xr = float(xs[k + 1])
            a = int(np.floor(xl - 0.5)) + 1   # 最小 c 满足 c + 0.5 > xl
            bb = int(np.floor(xr - 0.5)) + 1  # 最小 c 满足 c + 0.5 > xr（开区间）
            if a < 0:
                a = 0
            if bb > W:
                bb = W
            if bb > a:
                out[r, a:bb] = True
    return out


# ------------------------------------------------------- 闭合折线平滑（去台阶）

def _laplace_step(p: np.ndarray, factor: float) -> np.ndarray:
    """对闭合折线做一步 Laplacian 位移：p += factor * (邻点均值 - p)。"""
    nbr = 0.5 * (np.roll(p, 1, axis=0) + np.roll(p, -1, axis=0))
    return p + factor * (nbr - p)


def taubin_smooth_closed(pts, iterations: int = 8,
                        lam: float = 0.50, mu: float = -0.53) -> np.ndarray:
    """Taubin λ-μ 平滑：去高频锯齿但基本不收缩。

    普通 Laplacian（只有 λ 步）是曲率流，反复迭代会让凸特征持续收缩 ——
    对 4px 宽的金线是致命的（越磨越细直到断）。Taubin 每轮交替正负两步，
    净效果近似保持体积/面积，因此可以放心多迭代几轮把台阶磨掉。

    参数经验值：lam=0.50, mu=-0.53 时收敛最快且不振荡。
    迭代 8~16 轮能压掉 1 格（0.025mm）级别的台阶。

    边界：点数 < 4 或 iterations <= 0 时原样返回（不复制语义破坏）。
    """
    p = np.asarray(pts, dtype=np.float64)
    n = p.shape[0]
    if n < 4 or iterations <= 0:
        return p.copy()
    p = p.copy()
    for _ in range(int(iterations)):
        p = _laplace_step(p, lam)
        p = _laplace_step(p, mu)
    return p


def chaikin_closed(pts, iterations: int = 1) -> np.ndarray:
    """Chaikin 切角：每个点用 1/4-3/4 两点替换，收敛到二次 B 样条。

    用于把 Taubin 之后残余的硬转角变成圆弧。**会让点数翻倍**，
    所以调用方应在最后再做一次 simplify 收点数。

    菱形/直角会被切成圆角；这正是不想再看到 90° 尖角的效果。
    """
    p = np.asarray(pts, dtype=np.float64)
    if p.shape[0] < 3 or iterations <= 0:
        return p.copy()
    for _ in range(int(iterations)):
        nxt = np.roll(p, -1, axis=0)
        q = 0.75 * p + 0.25 * nxt
        r = 0.25 * p + 0.75 * nxt
        out = np.empty((2 * p.shape[0], 2), dtype=np.float64)
        out[0::2] = q
        out[1::2] = r
        p = out
    return p


def smooth_polygon_closed(pts, tol: float, smooth_iters: int = 6,
                          chaikin_iters: int = 0) -> np.ndarray:
    """把逐像素台阶折线变成平滑闭合折线（一步到位）。

    **流水线顺序：taubin(smooth_iters) → simplify(tol) → [chaikin → simplify]**

    顺序不能反。Taubin 的每步位移 ∝ 邻点间距：
      · 先平滑：裂缝跟踪输出是稠密的（每 1px 一点），位移只有零点几像素，
        形状保得住，同时 1px 振幅的台阶被压掉 → 实测 IoU 0.9997
      · 先简化：4~6 个点的多边形上做平滑，每点位移巨大，
        4px 宽的金线会被直接磨断 → 实测 IoU 0.001

    chaikin_iters 默认 0：Taubin 已把 90° 转角从 100% 压到 ~1%，
    再切角反而损失精度（IoU 0.9997 → 0.9478）。仅在需要更圆润时开启。

    参数经验值（40px/mm 真实掩膜实测）：
      tol=0.5px, smooth_iters=6 → 顶点 7%、轴对齐 1%、IoU 0.9997
      tol=0.8px, smooth_iters=6 → 顶点 4.5%、轴对齐 1.6%、IoU 0.9990

    tol 单位为格点像素。
    """
    p = np.asarray(pts, dtype=np.float64)
    if p.shape[0] < 4:
        return p.copy()
    # ① 先在稠密折线上平滑（去台阶，保形）
    p = taubin_smooth_closed(p, smooth_iters)
    # ② 再简化（去冗余共线点，降顶点数）
    p = simplify_closed(p, tol)
    if len(p) < 4:
        # 契约要求 >= 4 点；退化时退回原始追踪结果，避免下游拿到非法多边形
        return np.asarray(pts, dtype=np.float64).copy()
    # ③ 可选：圆角（默认关闭）
    if chaikin_iters > 0:
        p = chaikin_closed(p, chaikin_iters)
        p = simplify_closed(p, max(tol * 0.35, 1e-6))
        if len(p) < 4:
            return np.asarray(pts, dtype=np.float64).copy()
    return p


def round_trip_iou(mask_a, mask_b) -> float:
    """两 mask 的 IoU；两者都空时定义为 1.0。"""
    a = as_mask(mask_a)
    b = as_mask(mask_b)
    inter = int(np.count_nonzero(a & b))
    uni = int(np.count_nonzero(a | b))
    if uni == 0:
        return 1.0
    return inter / float(uni)


# --------------------------------------- 圆盘结构元 / 绕向（缓冲往返圆滑的基础件）
#
# 为什么还要一套 disc_*：既有的 dilate/erode/open_/close 已经是圆盘度量实现，
# 但它们是"算子"而非"可量测的构件"——缓冲往返（buffer(r).buffer(-r) 的等价物）
# 要求开、闭各自独立可调用、可量测，还要一个真正的结构元做面积自证。这里补三块：
#   disc_mask    圆盘 SE 本体（半径可以是浮点）
#   disc_*       与 edt/edt_outside 同一距离语义下的膨胀/腐蚀/开/闭
#   winding_*    绕向判定与复原
#
# 绕向为什么要专门一组函数：缓冲往返是「栅格填充 → 重取轮廓」，重取轮廓时
# 外环方向永远固定（CCW），跟输入环原来的绕向无关。不还原的话，孔的绕向会
# 反转，下游 keyhole 单路径按 shoelace 面积会把孔加成实心 —— 这是会毁板的坑。
#
# 注意 disc_dilate/disc_erode 与既有 dilate/erode 数值等价（同一距离场、同一
# 阈值），别把它们当成"另一套更准的实现"：这里只是把圆盘 SE 显式化，方便
# 单元测试逐个量测，并给 smoothbuf.buffer_round_trip 一个不依赖方形 SE 的出口。


def disc_mask(r_px):
    """半径 r_px 的圆盘结构元（bool 2D，边长 2*ceil(r)+1，圆心在正中）。

    用 <= r 判定，与 disc_dilate/disc_erode 的 EDT 阈值同一口径，所以 r_px 可以
    是浮点。r_px=0 返回 1x1 全 True（半径 0 的圆盘只覆盖自己）。

    为什么不用方形 SE：方形 SE 会把圆角啃成直角。缓冲往返本来就是要磨掉
    "台阶/毛刺"，用方形 SE 只是把台阶换成直角，换汤不换药。
    """
    r = float(r_px)
    if not np.isfinite(r):
        raise ValueError("r_px 必须是有限数，got %r" % (r_px,))
    if r < 0.0:
        raise ValueError("r_px 必须 >= 0，got %r" % (r_px,))
    R = int(np.ceil(r))
    off = np.arange(-R, R + 1, dtype=np.float64)
    yy, xx = np.meshgrid(off, off, indexing="ij")
    return (yy * yy + xx * xx) <= r * r


def disc_dilate(mask, r_px):
    """圆盘膨胀：到最近 True 像素的距离 <= r_px 的像素并入。

    复用 edt_outside()，不重写距离变换。r_px<=0 原样返回；空 mask 直接短路
    （edt_outside 全空时给 1e9 哨兵，阈值判据自然为空，但省一次 EDT）。

    与既有 dilate 一样：整数格点上 0 < r_px < 1 是恒等（非种子像素的最近距离
    平方 >= 1），这里不抛错、不假装做了事 —— 亚像素增量由调用方按"上采样到
    亚像素栅格"处理，R 折算到内部格距后再交给本函数。
    """
    m = as_mask(mask)
    r = float(r_px)
    if r <= 0.0:
        return m.copy()
    if not m.any():
        return m.copy()
    return edt_outside(m).astype(np.float64) <= r


def disc_erode(mask, r_px):
    """圆盘腐蚀：到最近 False 像素的距离 > r_px（半径 r 的圆盘完全落到 mask 内）。

    复用 edt()，不重写距离变换。r_px<=0 原样返回；全 True 的 mask 没有 False
    像素、edt 给有限哨兵 1e9，所以腐蚀不动（与既有 erode 一致，也不会因
    inf-nan 把整块抹掉）。
    """
    m = as_mask(mask)
    r = float(r_px)
    if r <= 0.0:
        return m.copy()
    if m.all():
        return m.copy()
    return edt(m).astype(np.float64) > r


def disc_open(mask, r_px):
    """圆盘开运算 = disc_dilate(disc_erode(mask, r), r)。

    去掉凸出的、比 r 窄的毛刺/尖刺；结果是原 mask 的**子集**。不用方形 SE。
    """
    return disc_dilate(disc_erode(mask, r_px), r_px)


def disc_close(mask, r_px):
    """圆盘闭运算 = disc_erode(disc_dilate(mask, r), r)。

    补掉窄于 2r 的裂缝/凹口；结果是原 mask 的**超集**。缓冲往返里"先闭后开"
    就是先补凹口、再去毛刺（等价于 buffer(r).buffer(-r) 的收边效果）。
    """
    return disc_erode(disc_dilate(mask, r_px), r_px)


def winding_sign(pts):
    """闭合环带符号面积（shoelace/2）的符号：+1 一种绕向、-1 另一种、0 退化。

    geo 的坐标约定下外环 >0、洞 <0；本函数只回答符号，不假设是哪种。
    """
    p = np.asarray(pts, dtype=np.float64)
    if p.ndim != 2 or p.shape[1] != 2:
        raise ValueError("pts 必须是 (N,2) 数组，got shape %r" % (p.shape,))
    if p.shape[0] > 1 and np.array_equal(p[0], p[-1]):
        p = p[:-1]
    if p.shape[0] < 3:
        return 0
    x = p[:, 0]
    y = p[:, 1]
    area2 = float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))
    if area2 > 0.0:
        return 1
    if area2 < 0.0:
        return -1
    return 0


def winding_restore(pts, ref_sign):
    """把闭合环的绕向恢复成 ref_sign；同号或退化时原样（返回副本）返回。

    为什么必须做：缓冲往返用「栅格填充 → 重取轮廓」实现，重取的轮廓外环
    方向永远固定，跟输入无关。孔的绕向一旦被反转，shoelace 面积就把孔算成
    实心 —— 参考仓库明确踩过这个坑。
    """
    p = np.asarray(pts, dtype=np.float64).copy()
    ref = 0
    if ref_sign is not None:
        rs = float(ref_sign)
        ref = 1 if rs > 0.0 else (-1 if rs < 0.0 else 0)
    cur = winding_sign(p)
    if cur != 0 and ref != 0 and cur != ref:
        return p[::-1].copy()
    return p
