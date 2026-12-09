"""pcb-art/tools/smoothbuf.py — 缓冲往返圆滑（shapely buffer(r).buffer(-r) 的 numpy 等价）。

为什么需要它：`geo.contours()` 的裂缝跟踪输出是逐像素台阶，直接简化成矢量后
边缘还是"楼梯"。参考实现（`_tmp/pcb-art-board/scripts/make_geometry.py` 的
`polys()+round_ring()`）用 shapely 的 `buffer(r).buffer(-r)` 把小于 r 的凹口/
毛刺磨掉，矢量边缘就不再像台阶。本项目硬约束是只许 numpy + PIL（无 scipy /
cv2 / shapely），所以这里用「亚像素栅格上的圆盘闭 → 圆盘开」近似同一件事：

    上采样到亚像素栅格 → disc_close(r) 补凹口 → disc_open(r) 去毛刺
    → 重取轮廓 → 先 Taubin 平滑（去重采样残留的 1px 台阶）→ 再简化
    → 绕向复原

三个会出事的点，都在这一个文件里钉死：

 1. **绕向必须复原**。重取轮廓的外环方向永远固定，跟输入环无关。孔的绕向
    被反转后，shoelace 面积会把孔加成实心 —— 直接毁板。走
    `geo.winding_restore(ref_sign)`。
 2. **顺序不能反**：平滑必须在稠密轮廓上做，简化之后再平滑会把被压成两个
    角点的长直边朝邻边平均。参考仓库 4 pass 吃掉 5~7mm 底边 → 板框内缩、
    铜层露到框外、DRC 报 Board Outline to Fill。这里 Taubin 在前、
    Douglas-Peucker 在后（`geo.smooth_polygon_closed` 就是这个顺序）。
 3. **栅格分辨率表达不了 r 时不许硬来**。若 r 折算到内部栅格上不足 1.5px，
    再"做一遍"只会引入比 r 更大的量化误差 —— 直接原样返回（宁可不做，也
    不能为了看起来做了而用一个比 r 更粗的栅格去啃边）。

只用 numpy + 标准库；纯函数，不读配置、不写文件。任何失败都原样返回输入环，
绝不抛异常中断流水线。
"""

from __future__ import annotations

import os
import sys

import numpy as np

# 本文件与 geo.py 同级、不在包里；直接 import geo 需要 tools/ 在 sys.path 上。
# 流水线各段都是 `sys.path.insert(0, dirname(__file__)); import geo` 的写法，
# 这里保持同一约定，避免调用方必须先做 sys.path 体操。
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import geo  # noqa: E402

# ------------------------------------------------------------------ 内部分辨率
#
# 参考实现是「原图 resize(up=4) → 模糊 → 阈值」得到亚像素轮廓；这里没有原图，
# 只能从环本身估出"输入格距"（裂缝跟踪的相邻点大多正好差 1 个输入像素），
# 再按 up=4 细化。同时兜底用 R 来定尺度：R 是这条管线唯一确定的物理长度，
# 圆盘半径在内部栅格上取 ~2.5px 时，形态学量纲与 buffer(r) 对得上。

_UP = 4.0              # 相对输入栅格的上采样倍数（参考实现 resize(up=4)）
_R_TARGET_PX = 2.5     # 圆盘半径在内部栅格上的目标像素数
_R_MIN_PX = 1.5        # 低于这个值就没法用栅格表达 r：直接原样返回
_MAX_DIM = 2048        # 内部栅格单边上限（EDT 的逐行循环成本）
_MAX_PX = 6_000_000    # 内部栅格总像素上限（内存/时间）
_SMOOTH_ITERS = 6      # Taubin 去台阶迭代数（geo 实测 6 轮把台阶压到 ~1%）
_TOL_PX_MIN = 0.35     # 简化容差折算后的下限（内部像素）
_TOL_PX_MAX = 1.5      # 上限：再大就会啃掉真实几何（5~7mm 坑的量级）
_MAX_AREA_ERR = 0.35   # 面积自证阈值：超过 35% 认为这一趟不能要，原样返回


# ---------------------------------------------------------------------- 小工具

def _shoelace2(pts: np.ndarray) -> float:
    """闭合环的有向面积 * 2（不取绝对值：符号就是绕向）。"""
    x = pts[:, 0]
    y = pts[:, 1]
    return float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def _as_ring(ring_mm):
    """校验并规整成 (N,2) float64 副本；非法输入返回 None。

    规则：至少 3 点、全是有限数、首尾若重复则去掉末点（内部一律按"闭合由
    首尾隐含"处理，和 geo.contours 的约定一致）。
    """
    try:
        p = np.asarray(ring_mm, dtype=np.float64)
    except (TypeError, ValueError):
        return None
    if p.ndim != 2 or p.shape[1] != 2 or p.shape[0] < 3:
        return None
    if not np.all(np.isfinite(p)):
        return None
    if np.array_equal(p[0], p[-1]):
        p = p[:-1].copy()
    if p.shape[0] < 3:
        return None
    return np.ascontiguousarray(p, dtype=np.float64)


def _infer_cell_mm(ring: np.ndarray) -> float:
    """从相邻点间距估"输入栅格"的格距（mm）。

    稠密裂缝跟踪轮廓的相邻点大多正好差 1 个输入像素，中位边长就是 mm/px。
    用它 / up 作内部格距，才不会把 1 个输入像素的台阶重新量化成肉眼可见的
    台阶（这就是"亚像素"的来源：内部栅格比输入栅格细 4 倍）。
    环本身已经是简化过的（点稀疏）时会估出更大的值，此时下面的 r/2.5 兜底
    会接管，不会因此变粗。
    """
    d = np.hypot(ring[:, 0] - np.roll(ring[:, 0], -1),
                 ring[:, 1] - np.roll(ring[:, 1], -1))
    d = d[d > 1e-12]
    if d.size == 0:
        return 0.0
    return float(np.median(d))


def _plan_grid(ring: np.ndarray, r_mm: float):
    """规划内部栅格：返回 (h, x0, y0, W, H, r_px)；无法表达 r 时返回 None。

    h 先取 min(输入格距/up, r/2.5)（取更细的那个），再按单边/总像素上限
    向上粗化。粗化到 r 不足 1.5px 就放弃 —— 见模块 docstring 第 3 条。
    """
    lo = ring.min(axis=0)
    hi = ring.max(axis=0)
    span = hi - lo
    extent = float(max(span[0], span[1]))
    if not np.isfinite(extent) or extent <= 0.0:
        return None

    base = _infer_cell_mm(ring)
    h = r_mm / _R_TARGET_PX
    if base > 0.0:
        h = min(h, base / _UP)
    if not np.isfinite(h) or h <= 0.0:
        return None

    # 分辨率下限（格距越大，栅格越粗）：单边上限 + 总像素上限一起约束。
    box = (span[0] + 4.0 * r_mm) * (span[1] + 4.0 * r_mm)
    h_floor = max(extent / float(_MAX_DIM),
                  float(np.sqrt(max(box, 1e-12) / float(_MAX_PX))))

    grid = None
    for _ in range(12):
        hh = max(h, h_floor)
        r_px = r_mm / hh
        if r_px < _R_MIN_PX:
            return None
        pad = int(np.ceil(r_px)) + 2          # 环离栅格边至少 r+2px，开闭不吃边
        W = int(np.ceil((span[0] + 2.0 * pad * hh) / hh)) + 1
        H = int(np.ceil((span[1] + 2.0 * pad * hh) / hh)) + 1
        if W >= 8 and H >= 8 and W * H <= _MAX_PX and max(W, H) <= _MAX_DIM:
            grid = (hh, lo[0] - pad * hh, lo[1] - pad * hh, W, H, r_px)
            break
        h_floor *= 1.4
    return grid


def _rasterize(ring: np.ndarray, h: float, x0: float, y0: float,
               W: int, H: int) -> np.ndarray:
    """把 mm 环光栅化到内部栅格（偶奇规则，复用 geo.refill 的像素中心扫描线）。"""
    g = np.empty_like(ring)
    g[:, 0] = (ring[:, 0] - x0) / h
    g[:, 1] = (ring[:, 1] - y0) / h
    return geo.refill([g], (H, W))


def _dev_to_polyline(pts: np.ndarray, ring: np.ndarray, chunk: int = 1024) -> np.ndarray:
    """pts 每个顶点到闭合折线 ring 的最短距离（点到线段，不是点到点）。

    分块算，内存 O(chunk^2)，不随环规模爆炸。点到点量最近距离会被 1px 台阶
    噪声抬高，量不出"直边被整体啃掉"这类系统性位移，所以必须线段级。
    """
    A = ring
    AB = np.roll(ring, -1, axis=0) - A
    L2 = np.maximum(np.einsum("ij,ij->i", AB, AB), 1e-30)
    M = ring.shape[0]
    out = np.empty(pts.shape[0], dtype=np.float64)
    for i0 in range(0, pts.shape[0], chunk):
        P = pts[i0:i0 + chunk]
        best = np.full(P.shape[0], np.inf, dtype=np.float64)
        for j0 in range(0, M, chunk):
            a = A[j0:j0 + chunk]
            ab = AB[j0:j0 + chunk]
            l2 = L2[j0:j0 + chunk]
            d = P[:, None, :] - a[None, :, :]
            t = np.einsum("ijk,jk->ij", d, ab) / l2[None, :]
            np.clip(t, 0.0, 1.0, out=t)
            dx = d[:, :, 0] - t * ab[None, :, 0]
            dy = d[:, :, 1] - t * ab[None, :, 1]
            dist = np.sqrt(dx * dx + dy * dy)
            np.minimum(best, dist.min(axis=1), out=best)
        out[i0:i0 + chunk] = best
    return out


# ----------------------------------------------------------------------- 主函数

def buffer_round_trip(ring_mm, r_mm, tol_mm):
    """单个闭合环的「缓冲往返」等价实现：磨掉小于 r 的台阶/凹口/毛刺。

    参数
    ----
    ring_mm : (N,2) float64，mm 坐标闭合环（首尾可重复、可不同）。
    r_mm    : 缓冲半径（mm），本管线典型 0.02~0.12。
    tol_mm  : 简化容差（mm），折算成内部像素后夹在 [0.35, 1.5]px。

    返回
    ----
    (M,2) float64 mm，首尾不重复，绕向与输入一致。
    失败（非法输入 / 栅格表达不了 r / 环比 2r 还细被吃掉 / 自交栅格化对不上 /
    面积变化 >35%）一律**原样返回** ring_mm，绝不抛异常。

    内部流程（顺序本身就是契约）：
      亚像素栅格化 → disc_close(r) 补凹口 → disc_open(r) 去毛刺 →
      重取轮廓（取面积最大那条）→ winding_restore → Taubin 平滑（先）→
      DP 简化（后）
    """
    ring = _as_ring(ring_mm)
    if ring is None:
        # 失败要"原样返回"：尽力给一个 float64 副本，连 dtype 都别换掉语义
        try:
            return np.array(ring_mm, dtype=np.float64, copy=True)
        except (TypeError, ValueError):
            return ring_mm
    r = float(r_mm)
    tol = float(tol_mm)
    if not np.isfinite(r) or not np.isfinite(tol) or r <= 0.0 or tol <= 0.0:
        return ring.copy()

    plan = _plan_grid(ring, r)
    if plan is None:
        return ring.copy()
    h, x0, y0, W, H, r_px = plan

    mask = _rasterize(ring, h, x0, y0, W, H)
    n_px = int(mask.sum())
    if n_px == 0 or n_px >= mask.size:
        return ring.copy()
    area_mm2 = abs(_shoelace2(ring)) * 0.5
    if area_mm2 > 0.0:
        got = n_px * h * h
        if abs(got - area_mm2) > _MAX_AREA_ERR * area_mm2:
            # 自交环/keyhole 单路径：偶奇填充和 shoelace 对不上，硬做只会毁拓扑
            return ring.copy()

    # 缓冲往返本体：先闭后开（补凹口 → 去毛刺）。不用方形 SE。
    sm = geo.disc_close(mask, r_px)
    sm = geo.disc_open(sm, r_px)
    if not sm.any() or int(sm.sum()) < 0.25 * n_px:
        # 环比 2r 还细：开运算会整条吃掉它，此时"不圆滑"比"圆滑没了"好
        return ring.copy()

    polys = geo.contours(sm)
    if not polys:
        return ring.copy()
    best = max(polys, key=lambda p: abs(_shoelace2(p)))

    out = np.empty_like(best)
    out[:, 0] = best[:, 0] * h + x0
    out[:, 1] = best[:, 1] * h + y0
    # 绕向复原：重取轮廓的外环方向与输入无关，孔不还原就会被加成实心。
    out = geo.winding_restore(out, geo.winding_sign(ring))

    # 先平滑稠密轮廓、再简化（顺序反了会啃长直边，见 docstring 第 2 条）。
    # 容差必须是 mm：这里的点已经是 mm 坐标，内部像素容差要乘回格距。
    tol_eff = float(np.clip(tol, _TOL_PX_MIN * h, _TOL_PX_MAX * h))
    out = geo.smooth_polygon_closed(out, tol_eff, smooth_iters=_SMOOTH_ITERS)
    out = _as_ring(out)
    if out is None or out.shape[0] < 4:
        return ring.copy()

    new_area = abs(_shoelace2(out)) * 0.5
    if area_mm2 > 0.0 and abs(new_area - area_mm2) > _MAX_AREA_ERR * area_mm2:
        return ring.copy()
    return geo.winding_restore(out, geo.winding_sign(ring))


def smooth_rings(rings_mm, r_mm, tol_mm, min_pts: int = 8):
    """批量版 buffer_round_trip：跳过点数 < min_pts 的小环。

    为什么跳过小环：缓冲往返在环内做"闭 → 开"，半径 r 的圆盘会把周长只有
    几个 r 的小环整个磨掉（开运算擦掉 < 2r 的细部）。小环（典型是丝印点、
    细线端头）宁可保持原样 —— 它们本来就是"点"，不需要去台阶。
    返回与输入等长的 list，未处理的元素是原环的副本。
    """
    out = []
    for ring in rings_mm:
        try:
            n = len(ring)
        except TypeError:
            n = 0
        if n < int(min_pts):
            out.append(np.array(ring, dtype=np.float64, copy=True)
                       if n else ring)
            continue
        out.append(buffer_round_trip(ring, r_mm, tol_mm))
    return out


def edge_preservation(ring_a_mm, ring_b_mm):
    """量化「直边有没有被吃掉」。

    返回 {'max_dev_mm', 'p95_dev_mm', 'bbox_delta_mm': (dx, dy)}：
      * max/p95：ring_a 的每个顶点到 ring_b **折线段**的最短距离（不是点到点；
        点到点会被 1px 台阶噪声抬高，量不出系统性位移）。
      * bbox_delta：两者 bbox 尺寸之差（尺寸差为负 = 被啃小了）。参考仓库的
        5~7mm 坑就是这条直接量出来的：底边被平滑吃掉后 bbox 高度骤减。

    这是量具不是判据：本项目曾因为"优化侧和审计侧各用一把尺子"互相打架，
    所以量测口径只留这一份。
    """
    a = _as_ring(ring_a_mm)
    b = _as_ring(ring_b_mm)
    if a is None:
        return {"max_dev_mm": float("inf"), "p95_dev_mm": float("inf"),
                "bbox_delta_mm": (float("nan"), float("nan"))}
    if b is None:
        return {"max_dev_mm": float("inf"), "p95_dev_mm": float("inf"),
                "bbox_delta_mm": (float("nan"), float("nan"))}
    dev = _dev_to_polyline(a, b)
    la = a.max(axis=0) - a.min(axis=0)
    lb = b.max(axis=0) - b.min(axis=0)
    return {
        "max_dev_mm": float(np.max(dev)) if dev.size else 0.0,
        "p95_dev_mm": float(np.percentile(dev, 95)) if dev.size else 0.0,
        "bbox_delta_mm": (float(lb[0] - la[0]), float(lb[1] - la[1])),
    }


def solve_buffer_radius(mask, px_per_mm, tol_mm, r_candidates=None,
                        min_iou: float = 0.98):
    """用 round-trip IoU 反解最优 r：在保真约束下取最大的圆滑半径。

    做法：mask 的轮廓换成 mm 环 → 对每个候选 r 做 buffer_round_trip →
    按 px_per_mm 栅格回读 → 与输入 mask 比 IoU，并量 bbox 直边损失。
    选择规则：先筛 IoU >= min_iou；在合格的里取直边损失最小；再并列则取
    更大的 r（圆滑更足）——"最大可信圆滑"比"最小改动"更符合这一段的用途。
    一个都不合格就退回 IoU 最高的那个（并如实把读数带出去）。

    参数
    ----
    mask        : bool[H,W] 像素空间掩膜
    px_per_mm   : 输入栅格分辨率
    tol_mm      : 简化容差（mm）
    r_candidates: 候选 r（mm）列表，默认 0.02~0.12 六档
    min_iou     : 保真门槛

    返回 (best_r_mm, readings)；readings 含
    {'r_mm','iou','edge_loss_mm','n_rings'}（另附 'candidates' 明细便于审计）。
    """
    m = geo.as_mask(mask)
    ppm = float(px_per_mm)
    if not np.isfinite(ppm) or ppm <= 0.0:
        raise ValueError("px_per_mm 必须是正有限数，got %r" % (px_per_mm,))
    cands = ([0.02, 0.04, 0.06, 0.08, 0.10, 0.12]
             if r_candidates is None else [float(v) for v in r_candidates])
    if not cands:
        raise ValueError("r_candidates 不能为空")

    # 环只取一次：轮廓是像素坐标，这里同时留一份 mm 版
    rings_px = geo.contours(m)
    rings_mm = [np.asarray(p, dtype=np.float64) / ppm for p in rings_px]

    rows = []
    for r in cands:
        if r <= 0.0:
            continue
        smoothed = []
        losses = []
        for ring in rings_mm:
            s = buffer_round_trip(ring, r, tol_mm)
            smoothed.append(s)
            if ring.shape[0] >= 8:
                ep = edge_preservation(ring, s)
                if np.isfinite(ep["max_dev_mm"]):
                    losses.append(max(abs(ep["bbox_delta_mm"][0]),
                                      abs(ep["bbox_delta_mm"][1])))
        back = [s * ppm for s in smoothed]
        iou = geo.round_trip_iou(geo.refill(back, m.shape), m)
        rows.append({
            "r_mm": r,
            "iou": float(iou),
            "edge_loss_mm": float(max(losses)) if losses else 0.0,
            "n_rings": len(smoothed),
        })
    if not rows:
        return 0.0, {"r_mm": 0.0, "iou": 0.0, "edge_loss_mm": 0.0,
                     "n_rings": 0, "candidates": []}

    good = [x for x in rows if x["iou"] >= float(min_iou)]
    if good:
        # 直边损失最小 → 并列取更大的 r（圆滑更足）→ 再并列取 IoU 更高
        good.sort(key=lambda x: (round(x["edge_loss_mm"], 9), -x["r_mm"],
                                 -x["iou"]))
        best = good[0]
    else:
        best = max(rows, key=lambda x: (x["iou"], x["r_mm"]))
    readings = dict(best)
    readings["candidates"] = rows
    return float(best["r_mm"]), readings
