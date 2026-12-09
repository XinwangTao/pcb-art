"""pcb-art/tools/test_geo.py — geo.py 自测（退出码 0 = 全过）。

覆盖 CONTRACT.md「模块 1：geo.py」的 7 条自测要求 + 性能要求，另加若干边界用例。
输出保持 ASCII，最后一行打印 TEST_GEO=PASS n=NN（NN = 断言条数）。

运行：
  & "C:\\Users\\UserX\\.dsh\\dsh-runtimes\\dsh-primary-runtime\\dependencies\\python\\python.exe" \
      "pcb-art\\tools\\test_geo.py"
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time

import numpy as np

sys.dont_write_bytecode = True   # 不在仓库里留 __pycache__（交付只允许两个文件）
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import geo  # noqa: E402

_N = 0


def ok(cond, msg: str) -> None:
    """记一条断言；失败立即抛 AssertionError（退出码非 0）。"""
    global _N
    _N += 1
    if not cond:
        raise AssertionError("FAIL: " + msg)


# ---------------------------------------------------------------- 暴力参考实现

def brute_edt(mask) -> np.ndarray:
    """O(N^2) 参考：逐 seed 取平方距离最小值，再开方。"""
    m = np.asarray(mask, dtype=bool)
    rr, cc = np.indices(m.shape)
    D = np.full(m.shape, np.inf, dtype=np.float64)
    for r, c in np.argwhere(~m):
        D = np.minimum(D, (rr - r) ** 2 + (cc - c) ** 2)
    if not np.isfinite(D).any():
        return np.full(m.shape, np.inf)
    return np.sqrt(D)


def brute_edt_outside(mask) -> np.ndarray:
    m = np.asarray(mask, dtype=bool)
    rr, cc = np.indices(m.shape)
    D = np.full(m.shape, np.inf, dtype=np.float64)
    for r, c in np.argwhere(m):
        D = np.minimum(D, (rr - r) ** 2 + (cc - c) ** 2)
    if not np.isfinite(D).any():
        return np.full(m.shape, np.inf)
    return np.sqrt(D)


def _disk_offsets(r: float):
    R = int(np.ceil(r))
    return [(dr, dc) for dr in range(-R, R + 1) for dc in range(-R, R + 1)
            if dr * dr + dc * dc <= r * r + 1e-12]


def brute_dilate(mask, r: float) -> np.ndarray:
    """圆盘膨胀的暴力参考：图外不参与（与 EDT 阈值语义一致）。"""
    m = np.asarray(mask, dtype=bool)
    out = np.zeros(m.shape, dtype=bool)
    for dr, dc in _disk_offsets(r):
        src = _shift_in_bounds(m, dr, dc)
        out |= src
    return out


def brute_erode(mask, r: float) -> np.ndarray:
    """圆盘腐蚀的暴力参考：图外不参与（= 圆盘完全落在图内 mask 上）。"""
    m = np.asarray(mask, dtype=bool)
    out = np.ones(m.shape, dtype=bool)
    for dr, dc in _disk_offsets(r):
        src, valid = _shift_in_bounds(m, dr, dc, want_valid=True)
        out &= (src | ~valid)
    return out


def _shift_in_bounds(m, dr, dc, want_valid=False):
    H, W = m.shape
    src = np.zeros((H, W), dtype=bool)
    valid = np.zeros((H, W), dtype=bool)
    r0, r1 = max(0, -dr), min(H, H - dr)
    c0, c1 = max(0, -dc), min(W, W - dc)
    src[r0:r1, c0:c1] = m[r0 + dr:r1 + dr, c0 + dc:c1 + dc]
    valid[r0:r1, c0:c1] = True
    if want_valid:
        return src, valid
    return src


def euler8(mask) -> float:
    """8 连通前景的欧拉数（2x2 窗口计数：E = (n1 - n3 - 2 nD) / 4）。"""
    m = np.asarray(mask, dtype=np.int8)
    a = np.zeros((m.shape[0] + 2, m.shape[1] + 2), dtype=np.int8)
    a[1:-1, 1:-1] = m
    c = [a[:-1, :-1], a[:-1, 1:], a[1:, :-1], a[1:, 1:]]
    cnt = c[0] + c[1] + c[2] + c[3]
    n1 = int(np.count_nonzero(cnt == 1))
    n3 = int(np.count_nonzero(cnt == 3))
    nD = int(np.count_nonzero((c[0] & c[3] & ~c[1] & ~c[2]) |
                              (c[1] & c[2] & ~c[0] & ~c[3])))
    e = (n1 - n3 - 2 * nD) / 4.0
    ok(abs(e - round(e)) < 1e-9, "euler 公式应给出整数")
    return e


def shoelace(p: np.ndarray) -> float:
    x = p[:, 0]
    y = p[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


# ---------------------------------------------------------------- 测试 1: EDT

def test_edt():
    for seed in range(5):
        rng = np.random.default_rng(seed)          # 固定种子 → 确定性
        m = rng.random((64, 64)) > 0.55
        ref = brute_edt(m)
        got = geo.edt(m)
        ok(got.shape == m.shape and got.dtype == np.float32, "edt shape/dtype")
        err = float(np.max(np.abs(got.astype(np.float64) - ref)))
        ok(err < 1e-5, "edt 与暴力解逐像素比对 max_err=%.3e (seed=%d)" % (err, seed))
        ok(float(np.max(np.abs(got[~m]))) == 0.0, "edt 在 mask 外必须为 0")
        # 参考实现也用真值校验一遍语义：mask 内 = 到最近 False 的距离
        ref2 = brute_edt_outside(~m)
        ok(float(np.max(np.abs(ref - ref2))) == 0.0, "edt 语义自洽")

    # 空格 / 全满的边界行为
    z = geo.edt(np.zeros((8, 8), dtype=bool))
    ok(float(np.max(z)) == 0.0, "全 False 的 edt 全 0")
    ok(np.all(np.isfinite(geo.edt(np.ones((8, 8), dtype=bool)))), "全 True 的 edt 不应为 nan/inf")

    for seed in range(2):
        rng = np.random.default_rng(100 + seed)
        m = rng.random((40, 40)) > 0.6
        ref = brute_edt_outside(m)
        err = float(np.max(np.abs(geo.edt_outside(m).astype(np.float64) - ref)))
        ok(err < 1e-5, "edt_outside 与暴力解误差 %.3e" % err)
        ok(float(np.max(np.abs(geo.edt_outside(m)[m]))) == 0.0, "edt_outside 在 mask 内为 0")


# ---------------------------------------------------------------- 测试 2: 形态学

def test_morphology():
    rng = np.random.default_rng(7)
    shapes = [rng.random((48, 48)) > 0.5,
              np.ones((40, 40), dtype=bool),
              np.zeros((33, 47), dtype=bool)]
    yy, xx = np.indices((45, 45))
    shapes.append((yy - 22) ** 2 + (xx - 22) ** 2 <= 150)   # 圆盘，贴不到边
    shapes.append((yy - 2) ** 2 + (xx - 2) ** 2 <= 120)     # 贴边的圆盘
    for si, m in enumerate(shapes):
        for r in (0, 0.5, 1, 2.5, 4):
            d = geo.dilate(m, r)
            e = geo.erode(m, r)
            ok(d.shape == m.shape and d.dtype == np.bool_, "dilate shape/dtype")
            ok(np.array_equal(d, brute_dilate(m, r)),
               "dilate 与暴力圆盘卷积一致 shape#%d r=%s" % (si, r))
            ok(np.array_equal(e, brute_erode(m, r)),
               "erode 与暴力圆盘卷积一致 shape#%d r=%s" % (si, r))
            ok(np.array_equal(geo.dilate(m, 0), m), "dilate r=0 原样返回")
            ok(np.array_equal(geo.erode(m, 0), m), "erode r=0 原样返回")
    # 对偶性：erode(m, r) == ~dilate(~m, r)（同一"图外不参与"约定下成立）
    m = shapes[0]
    for r in (1.0, 2.5):
        ok(np.array_equal(geo.erode(m, r), ~geo.dilate(~m, r)), "腐蚀/膨胀对偶性 r=%s" % r)
        # 开闭运算：开 <= 原图 <= 闭
        op = geo.open_(m, r)
        cl = geo.close(m, r)
        ok(np.all(op <= m) or np.count_nonzero(op & ~m) == 0, "开运算应为子集")
        ok(np.all(m <= cl) or np.count_nonzero(m & ~cl) == 0, "闭运算应为超集")


# ---------------------------------------------------------------- 测试 3: 填洞

def test_fill_holes():
    # 甜甜圈 -> 实心
    yy, xx = np.indices((50, 50))
    disk = (yy - 25) ** 2 + (xx - 25) ** 2 <= 225
    ring = disk & ~((yy - 25) ** 2 + (xx - 25) ** 2 <= 64)
    ok(np.array_equal(geo.fill_holes(ring), disk), "fill_holes: 甜甜圈填成实心")

    # 两洞：贴边缺口保留，内部洞填掉
    m = np.ones((20, 20), dtype=bool)
    m[7:13, 0:3] = False        # 与左边界连通的缺口
    m[13:16, 13:16] = False     # 内部洞
    fh = geo.fill_holes(m)
    ok(not fh[9, 0], "fill_holes: 贴边洞不填")
    ok(not fh[12, 2], "fill_holes: 贴边缺口整块保留")
    ok(bool(fh[14, 14]) and bool(fh[13, 13]) and bool(fh[15, 15]), "fill_holes: 内部洞填满")
    ok(int(np.count_nonzero(fh)) == int(np.count_nonzero(m)) + 9, "fill_holes: 只多填了 3x3 内部洞")
    ok(np.array_equal(geo.fill_holes(np.ones((9, 9), dtype=bool)), np.ones((9, 9), dtype=bool)),
       "fill_holes: 全 True 原样")
    ok(np.array_equal(geo.fill_holes(np.zeros((9, 9), dtype=bool)), np.zeros((9, 9), dtype=bool)),
       "fill_holes: 全 False 原样")


# ---------------------------------------------------------------- 测试 4: 连通域

def test_label():
    m = np.zeros((6, 6), dtype=bool)
    m[0, 0] = True
    m[1, 1] = True          # 与 (0,0) 对角接触
    m[3, 3] = True
    m[5, 5] = True
    lab8, n8 = geo.label(m, 8)
    lab4, n4 = geo.label(m, 4)
    ok(n8 == 3, "label: 8 连通域数 = 3（对角算连通），实际 %d" % n8)
    ok(n4 == 4, "label: 4 连通域数 = 4（对角断开），实际 %d" % n4)
    for lab, n in ((lab8, n8), (lab4, n4)):
        ok(lab.shape == m.shape and lab.dtype == np.int32, "label labels 形状/dtype")
        vals = sorted(set(int(v) for v in np.unique(lab)))
        ok(vals == list(range(0, n + 1)), "label: 标签 0..n 连续编号，实际 %s" % vals)
        ok(np.all(lab[m] > 0) and np.all(lab[~m] == 0), "label: 前景必非 0、背景必 0")

    # 大一点的图案：两个方块 + 一个孤立点
    m2 = np.zeros((20, 20), dtype=bool)
    m2[2:6, 2:6] = True
    m2[2:6, 10:14] = True
    m2[15, 15] = True
    _, n2_8 = geo.label(m2, 8)
    _, n2_4 = geo.label(m2, 4)
    ok(n2_8 == 3 and n2_4 == 3, "label: 分离方块域数")
    # 空图
    _, n0 = geo.label(np.zeros((5, 5), dtype=bool), 8)
    ok(n0 == 0, "label: 空 mask 域数 0")


# ---------------------------------------------------------------- 测试 5: 骨架

def test_skeleton():
    ok(np.array_equal(geo.skeleton(np.ones((13, 17), dtype=bool)), np.ones((13, 17), dtype=bool)),
       "skeleton: 全 True 原样返回")
    ok(np.array_equal(geo.skeleton(np.zeros((13, 17), dtype=bool)), np.zeros((13, 17), dtype=bool)),
       "skeleton: 全 False 原样返回")

    yy, xx = np.indices((40, 40))
    disk = (yy - 20) ** 2 + (xx - 20) ** 2 <= 100          # 实心圆盘
    sk = geo.skeleton(disk)
    ok(sk.dtype == np.bool_ and sk.shape == disk.shape, "skeleton shape/dtype")
    ok(geo.label(sk, 8)[1] == 1, "skeleton: 圆盘骨架连通域数 1，实际 %d" % geo.label(sk, 8)[1])
    ok(euler8(sk) == 1.0, "skeleton: 圆盘骨架欧拉数 1")
    ok(int(np.count_nonzero(sk)) <= int(np.count_nonzero(disk) // 2), "skeleton: 确实细化（像素减少）")
    # 1px 宽骨架自证：没有任何 2x2 全 True 块
    ok(not _has_2x2_block(sk), "skeleton: 输出不含 2x2 实心块（1px 宽）")

    donut = disk & ~((yy - 20) ** 2 + (xx - 20) ** 2 <= 9)
    sk2 = geo.skeleton(donut)
    ok(euler8(sk2) == 0.0, "skeleton: 甜甜圈骨架欧拉数 0，实际 %s" % euler8(sk2))
    ok(geo.label(sk2, 8)[1] == 1, "skeleton: 甜甜圈骨架连通域数 1，实际 %d" % geo.label(sk2, 8)[1])

    # 细线不能被吃掉
    line = np.zeros((30, 30), dtype=bool)
    line[15, 3:27] = True
    ok(np.array_equal(geo.skeleton(line), line), "skeleton: 1px 横线保持不变")
    diag = np.zeros((30, 30), dtype=bool)
    for i in range(3, 26):
        diag[i, i] = True
    ok(np.array_equal(geo.skeleton(diag), diag), "skeleton: 1px 对角斜线保持不变")
    # 细线上长出一根枝：主线两端仍连通
    ok(geo.label(geo.skeleton(line), 8)[1] == 1, "skeleton: 细线不断")


def _has_2x2_block(m) -> bool:
    a = np.asarray(m, dtype=np.int8)
    b = a[:-1, :-1] + a[:-1, 1:] + a[1:, :-1] + a[1:, 1:]
    return bool(np.any(b == 4))


# ---------------------------------------------------------------- 测试 6/7: 轮廓

def _patterns():
    """8 个固定图案：圆盘 / 甜甜圈 / 同心双环 / 1px 网格 / 角接触块 /
    含单像素洞 / 含 1px 宽线 / 全 True。"""
    pats = []
    yy, xx = np.indices((60, 60))
    d2 = (yy - 30) ** 2 + (xx - 30) ** 2
    pats.append(("disk", d2 <= 100))
    pats.append(("donut", (d2 > 64) & (d2 <= 225)))
    pats.append(("double_ring", ((d2 > 64) & (d2 <= 100)) | ((d2 > 225) & (d2 <= 289))))

    grid = np.zeros((40, 40), dtype=bool)
    grid[::5, :] = True
    grid[:, ::5] = True
    pats.append(("grid_1px", grid))

    corner = np.zeros((40, 40), dtype=bool)
    corner[4:10, 4:10] = True
    corner[10:16, 10:16] = True     # 两块仅在角点接触
    pats.append(("corner_contact", corner))

    ph = np.zeros((30, 30), dtype=bool)
    ph[5:20, 5:20] = True
    ph[12, 12] = False              # 单像素洞
    pats.append(("pixel_hole", ph))

    plus = np.zeros((30, 30), dtype=bool)
    plus[14, 2:28] = True           # 1px 宽横线
    plus[2:28, 14] = True           # 1px 宽竖线
    pats.append(("line_1px", plus))

    pats.append(("all_true", np.ones((20, 23), dtype=bool)))

    # 额外压力图案（不是契约要求的 8 个，但能覆盖对角背景/锯齿边界）
    diag_bg = np.ones((20, 20), dtype=bool)
    diag_bg[8, 8] = False
    diag_bg[9, 9] = False           # 对角背景（bowtie 洞）
    pats.append(("diag_bg", diag_bg))

    serr = np.zeros((30, 30), dtype=bool)
    serr[5:25, 5:25] = True
    for k in range(5, 25, 4):
        serr[k, 5:25] = False       # 梳齿状缺口
    pats.append(("comb", serr))
    return pats


def test_contours_refill():
    pats = _patterns()
    for name, m in pats:
        polys = geo.contours(m)
        ok(isinstance(polys, list) and len(polys) >= 1, "contours(%s) 返回非空 list" % name)
        for p in polys:
            ok(isinstance(p, np.ndarray) and p.dtype == np.float64 and p.ndim == 2 and p.shape[1] == 2,
               "contours(%s) 输出 (N,2) float64" % name)
            ok(np.allclose(p, np.round(p)), "contours(%s) 坐标是整数格点" % name)
            ok(p.shape[0] >= 4, "contours(%s) 环至少 4 点" % name)
            ok(not np.array_equal(p[0], p[-1]), "contours(%s) 首尾不重复" % name)
        rf = geo.refill(polys, m.shape)
        iou = geo.round_trip_iou(rf, m)
        ok(iou >= 0.999, "contours+refill(%s) IoU=%.6f >= 0.999" % (name, iou))

    # 定向（测试 7）：外环 positive，洞 negative
    poles = {name: geo.contours(m) for name, m in pats}
    signs = [shoelace(p) for p in poles["donut"]]
    ok(sum(1 for s in signs if s > 0) == 1 and sum(1 for s in signs if s < 0) == 1,
       "donut: 1 个外环(>0) + 1 个洞(<0)，实际 %s" % [round(s, 3) for s in signs])
    ring_signs = [shoelace(p) for p in poles["double_ring"]]
    ok(sum(1 for s in ring_signs if s > 0) == 2 and sum(1 for s in ring_signs if s < 0) == 2,
       "double_ring: 2 外环 + 2 洞")
    outer = [s for s in ring_signs if s > 0]
    ok(all(len(geo.simplify_closed(p, 0.5)) >= 4 for p in poles["double_ring"]),
       "simplify_closed 输出点数 >= 4")

    # 单像素 / 空 mask 边界
    one = np.zeros((5, 5), dtype=bool)
    one[2, 2] = True
    p1 = geo.contours(one)
    ok(len(p1) == 1 and p1[0].shape[0] == 4, "单像素 -> 1 个 4 点外环")
    ok(abs(shoelace(p1[0]) - 1.0) < 1e-12, "单像素外环面积 +1（CCW）")
    ok(geo.contours(np.zeros((5, 5), dtype=bool)) == [], "空 mask -> 无轮廓")
    ok(np.array_equal(geo.refill([], (5, 5)), np.zeros((5, 5), dtype=bool)), "refill([]) -> 全 False")

    # 面积守恒：所有环的代数面积之和 == 前景像素数（奇偶规则/定向自证）
    for name in ("donut", "double_ring", "corner_contact", "pixel_hole", "diag_bg", "comb"):
        m = dict(pats)[name]
        area = sum(shoelace(p) for p in geo.contours(m))
        ok(abs(area - float(np.count_nonzero(m))) < 1e-9,
           "%s: 环代数面积 == 前景像素数（%.1f vs %d）" % (name, area, np.count_nonzero(m)))


def test_simplify():
    sq = np.array([[0, 0], [4, 0], [4, 4], [0, 4]], dtype=np.float64)
    ok(np.array_equal(geo.simplify_closed(sq, 0.5), sq), "simplify: 正方形原样")
    closed = np.vstack([sq, sq[:1]])
    ok(geo.simplify_closed(closed, 0.5).shape[0] == 4, "simplify: 首尾重复点被去掉")
    ok(geo.simplify_closed(sq, 0.0).shape[0] >= 4, "simplify: 点数 >= 4")

    # 圆上的稠密采样：tol 大时点数下降但保留 >= 4；小 tol 时几何仍准
    t = np.linspace(0.0, 2.0 * np.pi, 200, endpoint=False)
    circle = np.stack([20.0 + 10.0 * np.cos(t), 20.0 + 10.0 * np.sin(t)], axis=1)
    simp = geo.simplify_closed(circle, 1.0)
    ok(4 <= simp.shape[0] < 200, "simplify: 圆环点数下降 (%d)" % simp.shape[0])
    ok(abs(shoelace(simp) - shoelace(circle)) / abs(shoelace(circle)) < 0.10,
       "simplify: tol=1 时面积误差 < 10%")
    # 起点不影响结果形状（种子用最远点对）
    rolled = np.roll(circle, 37, axis=0)
    ok(abs(shoelace(geo.simplify_closed(rolled, 1.0)) - shoelace(simp)) < 1e-6,
       "simplify: 起点选择不影响结果面积")
    # 退化输入不崩
    ok(geo.simplify_closed(np.zeros((3, 2)), 1.0).shape[0] >= 1, "simplify: 3 点输入不崩")


# ---------------------------------------------------------------- 其他接口

def test_misc():
    # as_mask
    ok(np.array_equal(geo.as_mask([[0, 1], [2, 0]]), np.array([[False, True], [True, False]])),
       "as_mask: list 转 bool")
    ok(np.array_equal(geo.as_mask(np.array([[0.0, 0.5]])),
                      np.array([[False, True]])), "as_mask: 浮点非零为 True")
    b = np.array([[True, False]])
    out = geo.as_mask(b)
    out[0, 0] = False
    ok(bool(b[0, 0]), "as_mask: bool 输入返回副本（不改原数组）")
    try:
        from PIL import Image
        img = Image.fromarray(np.array([[0, 255], [255, 0]], dtype=np.uint8))
        ok(np.array_equal(geo.as_mask(img), np.array([[False, True], [True, False]])),
           "as_mask: PIL.Image 转 bool")
    except ImportError:  # 契约环境有 Pillow，这里只做保护
        pass

    # load_cfg
    fd, path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    try:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"mm_per_px": 0.1, "layers": [1, 2]}, fh)
        cfg = geo.load_cfg(path)
        ok(isinstance(cfg, dict) and cfg["mm_per_px"] == 0.1 and cfg["layers"] == [1, 2],
           "load_cfg: 读回 dict")
    finally:
        os.unlink(path)   # 临时文件不留

    # round_trip_iou
    a = np.zeros((5, 5), dtype=bool)
    a[1:3, 1:3] = True
    ok(geo.round_trip_iou(a, a.copy()) == 1.0, "round_trip_iou: 相同 mask = 1")
    ok(geo.round_trip_iou(a, ~a) == 0.0, "round_trip_iou: 互补 mask = 0")
    ok(geo.round_trip_iou(np.zeros((3, 3), dtype=bool), np.zeros((3, 3), dtype=bool)) == 1.0,
       "round_trip_iou: 双空定义 1.0")
    b2 = a.copy()
    b2[2, 2] = True
    expected = np.count_nonzero(a & b2) / np.count_nonzero(a | b2)
    ok(abs(geo.round_trip_iou(a, b2) - expected) < 1e-12, "round_trip_iou: 与手算一致")


# ---------------------------------------------------------------- 性能

def test_perf():
    big = np.ones((2000, 2000), dtype=bool)
    t0 = time.perf_counter()
    geo.edt(big)
    dt_edt = time.perf_counter() - t0
    ok(dt_edt < 8.0, "性能: edt 2000x2000 全 True 用时 %.2fs < 8s" % dt_edt)

    t0 = time.perf_counter()
    geo.skeleton(big)
    dt_sk = time.perf_counter() - t0
    ok(dt_sk < 25.0, "性能: skeleton 2000x2000 全 True 用时 %.2fs < 25s" % dt_sk)
    return dt_edt, dt_sk


# ---------------------------------------------------------------- 入口

def main() -> int:
    t_start = time.perf_counter()
    test_edt()
    print("[1/8] edt              OK")
    test_morphology()
    print("[2/8] dilate/erode     OK")
    test_fill_holes()
    print("[3/8] fill_holes       OK")
    test_label()
    print("[4/8] label            OK")
    test_skeleton()
    print("[5/8] skeleton         OK")
    test_contours_refill()
    print("[6/8] contours/refill  OK")
    test_simplify()
    print("[7/8] simplify_closed  OK")
    test_misc()
    print("[8/8] misc             OK")
    dt_edt, dt_sk = test_perf()
    print("[perf] edt 2000^2 %.2fs | skeleton 2000^2 %.3fs" % (dt_edt, dt_sk))
    print("elapsed %.2fs" % (time.perf_counter() - t_start))
    print("TEST_GEO=PASS n=%d" % _N)
    return 0


if __name__ == "__main__":
    sys.exit(main())
