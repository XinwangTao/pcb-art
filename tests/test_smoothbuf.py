"""pcb-art/tests/test_smoothbuf.py — 圆盘形态学 / 绕向 / 缓冲往返自测（退出码 0 = 全过）。

覆盖（前 7 条是工单要求的核心断言，8/9 是回归与契约）：
 1. disc_mask 面积 ~ pi*r^2（浮点半径）
 2. disc_open 去掉单像素毛刺，但不显著缩小 20px 圆盘（半径损失 <= 1.5px）
 3. disc_close 填掉窄于 2r 的裂缝
 4. disc_open 结果 ⊆ 原 mask、disc_close 结果 ⊇ 原 mask（且与既有 dilate/erode 等价）
 5. winding_sign / winding_restore：CCW + ref=-1 -> CW
 6. buffer_round_trip 对锯齿台阶圆：顶点数、90° 台阶数都下降，round-trip IoU >= 0.98
 7. 直边不丢（参考仓库 5~7mm 坑）：max_dev / bbox_delta 每边 <= 0.5mm
 8. geo.py 既有自测仍绿（子进程真跑 tools/test_geo.py，退出码即判据）
 9. 失败原样返回契约 + smooth_rings 跳小环 + solve_buffer_radius 读数齐全

运行：
  & "C:\\Users\\UserX\\.dsh\\dsh-runtimes\\dsh-primary-runtime\\dependencies\\python\\python.exe" \
      "pcb-art\\tests\\test_smoothbuf.py"
"""

from __future__ import annotations

import os
import subprocess
import sys
import time

import numpy as np

sys.dont_write_bytecode = True   # 不在仓库里留 __pycache__

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.join(os.path.dirname(_HERE), "tools")
sys.path.insert(0, _TOOLS)

import geo        # noqa: E402
import smoothbuf as sb   # noqa: E402

_N = 0


def ok(cond, msg: str) -> None:
    """记一条断言；失败立即抛 AssertionError（退出码非 0）。"""
    global _N
    _N += 1
    if not cond:
        raise AssertionError("FAIL: " + msg)


# ---------------------------------------------------------------- 测试小工具

def disk_mask(H, W, cy, cx, r):
    yy, xx = np.indices((H, W))
    return (yy - cy) ** 2 + (xx - cx) ** 2 <= r * r


def shoelace2(p):
    x = p[:, 0]
    y = p[:, 1]
    return float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def largest_ring(mask):
    polys = geo.contours(mask)
    ok(len(polys) >= 1, "contours 应至少给出一条环")
    return max(polys, key=lambda p: abs(shoelace2(p)))


def quarter_turns(pts):
    """数 90° 转角（台阶的量化指标）：裂缝跟踪的台阶轮廓几乎每个拐点都是 90°。"""
    v1 = pts - np.roll(pts, 1, axis=0)
    v2 = np.roll(pts, -1, axis=0) - pts
    n1 = np.hypot(v1[:, 0], v1[:, 1])
    n2 = np.hypot(v2[:, 0], v2[:, 1])
    valid = (n1 > 1e-12) & (n2 > 1e-12)
    if not valid.any():
        return 0
    cos = (v1[valid] * v2[valid]).sum(axis=1) / (n1[valid] * n2[valid])
    ang = np.degrees(np.arccos(np.clip(cos, -1.0, 1.0)))
    return int(np.count_nonzero(np.abs(ang - 90.0) <= 10.0))


# ---------------------------------------------------------------- 测试 1: SE

def test_disc_mask():
    # r=1 时离散圆盘只有"十字"5 格（分母太小，面积口径本身无意义），
    # 工单要求的面积自证从 r=2 起；r=1 只查形状/对称。
    for r in (1.0, 2.0, 3.0, 4.5):
        m = geo.disc_mask(r)
        R = int(np.ceil(r))
        ok(m.dtype == np.bool_ and m.ndim == 2, "disc_mask dtype/ndim r=%s" % r)
        ok(m.shape == (2 * R + 1, 2 * R + 1), "disc_mask 边长=2*ceil(r)+1 r=%s" % r)
        area = int(m.sum())
        expect = np.pi * r * r
        if r >= 2.0:
            ok(abs(area - expect) / expect <= 0.10,
               "disc_mask(r=%s) 面积 %d 应 ~ pi r^2=%.2f (+-10%%)"
               % (r, area, expect))
        ok(bool(m[R, R]), "disc_mask 圆心必在盘内 r=%s" % r)
        ok(np.array_equal(m, m[::-1, :]) and np.array_equal(m, m[:, ::-1]),
           "disc_mask 应上下/左右对称 r=%s" % r)
        # 圆盘外应当没有点：任何一个 > r 的偏移都不能在 SE 里
        far = R
        if (far * far + far * far) > r * r:
            ok(not bool(m[0, 0]), "disc_mask 角点(距离>r)不应在盘内 r=%s" % r)
    ok(int(geo.disc_mask(0.0).sum()) == 1, "disc_mask(0) 应为 1x1 全 True")
    raised = False
    try:
        geo.disc_mask(-1.0)
    except ValueError:
        raised = True
    ok(raised, "disc_mask(负半径) 应抛 ValueError")


# ---------------------------------------------------------------- 测试 2: open

def test_disc_open():
    disk = disk_mask(64, 64, 32, 32, 20)
    base_r = float(geo.edt(disk).max())
    opened = geo.disc_open(disk, 2.0)
    ok(np.all(disk[opened]), "disc_open 结果应是原 mask 的子集")
    ok(int(opened.sum()) >= 0.95 * int(disk.sum()),
       "disc_open 不该显著缩小实心圆盘 (%d -> %d)" % (disk.sum(), opened.sum()))
    loss = base_r - float(geo.edt(opened).max())
    ok(loss <= 1.5, "20px 圆盘开运算半径损失 %.2f px 应 <= 1.5px" % loss)

    # 单像素宽凸刺：1px 宽 6px 高的尖刺，半径 2 的开运算必须吃掉它
    spiked = disk.copy()
    spiked[6:12, 32] = True          # 圆盘上边界在第 12 行，6..11 是伸出去的那根刺
    ok(bool(spiked[8, 32]) and not bool(disk[8, 32]), "控制组：刺确实在圆盘外")
    cleared = geo.disc_open(spiked, 2.0)
    ok(not bool(cleared[6:11, 32].any()), "disc_open(2) 应吃掉 1px 宽尖刺")
    ok(bool(cleared[12, 32]), "disc_open 不应把刺根部的圆盘一起吃掉")


# ---------------------------------------------------------------- 测试 3: close

def test_disc_close():
    disk = disk_mask(64, 64, 32, 32, 22)
    crack = disk.copy()
    crack[20:45, 31:33] = False          # 2px 宽裂缝（< 2r = 4px）
    closed = geo.disc_close(crack, 2.0)
    ok(np.all(closed[crack]), "disc_close 结果应是原 mask 的超集")
    ok(not bool(crack[32, 31]) and not bool(crack[32, 32]), "控制组：裂缝本来是空的")
    ok(bool(closed[32, 31]) and bool(closed[32, 32]), "disc_close(2) 应填掉 2px 宽裂缝")
    ok(int(closed[20:45, 31:33].sum()) == int(25 * 2),
       "裂缝应整条填满，实际 %d/50" % int(closed[20:45, 31:33].sum()))


# ---------------------------------------------------------------- 测试 4: 性质

def test_open_close_properties():
    rng = np.random.default_rng(7)
    for seed_mask in (rng.random((48, 48)) > 0.55,
                      rng.random((41, 53)) > 0.30):
        for r in (1.0, 2.0, 2.5):
            op = geo.disc_open(seed_mask, r)
            cl = geo.disc_close(seed_mask, r)
            ok(np.count_nonzero(op & ~seed_mask) == 0,
               "disc_open(r=%s) 必须是子集" % r)
            ok(np.count_nonzero(seed_mask & ~cl) == 0,
               "disc_close(r=%s) 必须是超集" % r)
            # 与既有 dilate/erode 同距离场、同阈值 → 数值应完全一致
            ok(np.array_equal(geo.disc_dilate(seed_mask, r), geo.dilate(seed_mask, r)),
               "disc_dilate 应与既有 dilate 等价 r=%s" % r)
            ok(np.array_equal(geo.disc_erode(seed_mask, r), geo.erode(seed_mask, r)),
               "disc_erode 应与既有 erode 等价 r=%s" % r)
    # 空/全满边界不崩、语义正确
    z = np.zeros((9, 9), dtype=bool)
    one = np.ones((9, 9), dtype=bool)
    ok(not geo.disc_dilate(z, 2.0).any(), "空 mask 膨胀仍空")
    ok(geo.disc_erode(one, 2.0).all(), "全 True 腐蚀仍全 True（无 False 像素）")
    ok(np.array_equal(geo.disc_open(z, 2.0), z), "空 mask 开运算仍空")


# ---------------------------------------------------------------- 测试 5: 绕向

def test_winding():
    ccw = np.array([[0.0, 0.0], [4.0, 0.0], [4.0, 3.0], [0.0, 3.0]])
    ok(geo.winding_sign(ccw) == 1, "CCW 正方形 winding_sign 应为 +1")
    ok(geo.winding_sign(ccw[::-1].copy()) == -1, "CW 正方形 winding_sign 应为 -1")

    flipped = geo.winding_restore(ccw, -1)
    ok(geo.winding_sign(flipped) == -1, "ref=-1 时 CCW 环应被翻成 CW")
    ok(np.array_equal(flipped, ccw[::-1]), "翻转应等价于反序")
    same = geo.winding_restore(ccw, 1)
    ok(np.array_equal(same, ccw), "同号时原样返回")
    ok(same is not ccw, "返回副本（不改调用方数组）")

    # 退化环（共线）符号为 0，不翻转
    deg = np.array([[0.0, 0.0], [1.0, 0.0], [2.0, 0.0]])
    ok(geo.winding_sign(deg) == 0, "共线环 winding_sign 应为 0")
    ok(np.array_equal(geo.winding_restore(deg, -1), deg), "退化环不翻转")

    # 真实甜甜圈的洞环（geo.contours 约定洞为 CW）：ref=+1 时应翻成 CCW
    donut = disk_mask(60, 60, 30, 30, 15) & ~disk_mask(60, 60, 30, 30, 7)
    holes = [p for p in geo.contours(donut) if shoelace2(p) < 0]
    ok(len(holes) == 1, "甜甜圈应有恰好 1 条洞环")
    ok(geo.winding_sign(geo.winding_restore(holes[0], 1)) == 1,
       "洞环 ref=+1 时应恢复成 CCW")


# ---------------------------------------------------------------- 测试 6: 锯齿圆

def test_sawtooth_circle():
    ppm = 40.0
    H = W = 56
    disk = disk_mask(H, W, 27, 27, 20)      # 整数栅格画的圆：轮廓是纯台阶
    ring_px = largest_ring(disk)
    ring_mm = ring_px / ppm
    n_before = ring_px.shape[0]
    step_before = quarter_turns(ring_px)
    ok(n_before > 150, "控制组：台阶圆轮廓应很稠密，实际 %d 点" % n_before)
    ok(step_before > 40, "控制组：台阶圆应有大量 90° 拐点，实际 %d" % step_before)

    out = sb.buffer_round_trip(ring_mm, 0.05, 0.02)
    ok(isinstance(out, np.ndarray) and out.dtype == np.float64, "输出 float64 ndarray")
    ok(out.ndim == 2 and out.shape[1] == 2, "输出 (M,2)")
    ok(not np.array_equal(out[0], out[-1]), "输出首尾不重复")
    ok(out.shape[0] >= 4, "输出至少 4 点")
    ok(geo.winding_sign(out) == geo.winding_sign(ring_mm), "绕向必须与输入一致")

    n_after = out.shape[0]
    step_after = quarter_turns(out)
    detail = "顶点 %d -> %d, 90°台阶 %d -> %d" % (n_before, n_after,
                                                  step_before, step_after)
    ok(n_after < 0.5 * n_before, "顶点数应明显下降（%s）" % detail)
    ok(step_after <= max(4, int(0.15 * step_before)),
       "90° 台阶数应明显下降（%s）" % detail)

    # 栅格回读保真：把结果按原分辨率光栅化，与原始整数圆比 IoU
    back = geo.refill([out * ppm], (H, W))
    iou = geo.round_trip_iou(back, disk)
    ok(iou >= 0.98, "削齿后 round-trip IoU=%.4f 应 >= 0.98（%s）" % (iou, detail))
    print("      [sawtooth] %s, IoU=%.4f" % (detail, iou))


# ---------------------------------------------------------------- 测试 7: 直边

def test_straight_edge_preserved():
    """参考仓库踩过的 5~7mm 坑：平滑把长直边整条吃掉 -> 板框内缩。"""
    ppm = 40.0
    H, W = 160, 1060
    rect = np.zeros((H, W), dtype=bool)
    rect[30:130, 20:1020] = True             # 1000 x 100 px = 25 x 2.5 mm
    ring_px = largest_ring(rect)
    ring_mm = ring_px / ppm
    ok(ring_px.shape[0] > 1000, "控制组：矩形轮廓应稠密，实际 %d 点" % ring_px.shape[0])

    out = sb.buffer_round_trip(ring_mm, 0.05, 0.02)
    ep = sb.edge_preservation(ring_mm, out)
    detail = ("max_dev=%.4fmm p95=%.4fmm bbox_delta=(%.4f, %.4f)mm"
              % (ep["max_dev_mm"], ep["p95_dev_mm"],
                 ep["bbox_delta_mm"][0], ep["bbox_delta_mm"][1]))
    ok(ep["max_dev_mm"] <= 0.5, "直边偏离 max_dev 应 <= 0.5mm（%s）" % detail)
    ok(ep["p95_dev_mm"] <= 0.5, "直边偏离 p95 应 <= 0.5mm（%s）" % detail)
    ok(abs(ep["bbox_delta_mm"][0]) <= 0.5 and abs(ep["bbox_delta_mm"][1]) <= 0.5,
       "bbox 尺寸变化每边应 <= 0.5mm（%s）" % detail)

    # 长边仍是直的：上边沿若干点必须共线（不能被平滑啃成一条弧/整体内缩）
    span_x = float(ring_mm[:, 0].max() - ring_mm[:, 0].min())
    top = ring_mm[:, 1].min() + 0.05
    on_top = out[out[:, 1] <= top]
    ok(on_top.shape[0] >= 2, "输出上边应至少保留 2 个顶点（%s）" % detail)
    spread = float(on_top[:, 1].max() - on_top[:, 1].min())
    ok(spread <= 0.05, "上边直边的 y 抖动应 <= 0.05mm，实际 %.4f" % spread)
    ok(span_x > 20.0, "控制组：矩形的长边应 > 20mm，实际 %.2fmm" % span_x)
    print("      [straight] %s" % detail)

    # 分辨率上限的诚实行为：1000mm 长的 4 点矩形 + r=0.12mm，内部栅格表达不了
    # 这个 r（< 1.5px），必须原样返回而不是用一个比 r 还粗的栅格去啃边。
    big = np.array([[0.0, 0.0], [1000.0, 0.0],
                    [1000.0, 100.0], [0.0, 100.0]], dtype=np.float64)
    big_out = sb.buffer_round_trip(big, 0.12, 0.05)
    ok(big_out.shape == big.shape and np.array_equal(big_out, big),
       "栅格表达不了 r 时必须原样返回（不能硬啃 1000mm 长边）")


# ------------------------------------------------------- 测试 8: 既有 geo 自测

def test_existing_geo_suite():
    path = os.path.join(_TOOLS, "test_geo.py")
    proc = subprocess.run([sys.executable, path], capture_output=True, text=True,
                          cwd=os.path.dirname(_TOOLS))
    head = (proc.stdout or "").strip().splitlines()[-2:]
    ok(proc.returncode == 0,
       "geo 既有自测应 exit 0，实际 %d；尾部：%s" % (proc.returncode, head))
    ok("TEST_GEO=PASS" in (proc.stdout or ""), "geo 既有自测应打印 TEST_GEO=PASS")


# --------------------------------------------------- 测试 9: 契约与批量工具

def test_contract_and_helpers():
    # 失败时原样返回、绝不抛异常
    nan_ring = np.array([[0.0, 0.0], [1.0, 0.0], [np.nan, 1.0]])
    got = sb.buffer_round_trip(nan_ring, 0.05, 0.02)
    ok(got.shape == nan_ring.shape, "NaN 环应原样返回（shape 不变）")

    tiny = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]])
    tri = sb.buffer_round_trip(tiny, 0.05, 0.02)   # 3 点环：不崩即可
    ok(isinstance(tri, np.ndarray) and tri.shape[1] == 2, "3 点环不崩")

    ring = np.array([[0.0, 0.0], [4.0, 0.0], [4.0, 3.0], [0.0, 3.0]])
    closed_dup = np.vstack([ring, ring[:1]])
    ok(np.array_equal(sb.buffer_round_trip(ring, 0.0, 0.02), ring),
       "r=0 应原样返回")
    ok(np.array_equal(sb.buffer_round_trip(ring, -1.0, 0.02), ring),
       "r<0 应原样返回")
    out_dup = sb.buffer_round_trip(closed_dup, 0.05, 0.02)
    ok(not np.array_equal(out_dup[0], out_dup[-1]), "首尾重复点应被去掉")

    # smooth_rings：等长返回，小环（< min_pts）原样跳过
    big = largest_ring(disk_mask(56, 56, 27, 27, 20)) / 40.0
    small = np.array([[0.0, 0.0], [0.1, 0.0], [0.1, 0.1], [0.0, 0.1]],
                     dtype=np.float64)
    batch = sb.smooth_rings([small, big], 0.05, 0.02, min_pts=8)
    ok(len(batch) == 2, "smooth_rings 应等长返回")
    ok(np.array_equal(batch[0], small), "点数 < min_pts 的小环应原样保留")
    ok(batch[1].shape[0] >= 4, "大环仍应是合法多边形")

    # solve_buffer_radius：读数字典齐全、r 落在候选集里、IoU 满足门槛
    ppm = 40.0
    mask = disk_mask(96, 96, 48, 48, 30)
    cands = [0.02, 0.04, 0.06, 0.08, 0.10, 0.12]
    best_r, readings = sb.solve_buffer_radius(mask, ppm, 0.02,
                                              r_candidates=cands, min_iou=0.98)
    for key in ("r_mm", "iou", "edge_loss_mm", "n_rings"):
        ok(key in readings, "solve_buffer_radius 读数应含 %r" % key)
    ok(best_r in cands, "best_r=%.4f 应来自候选集" % best_r)
    ok(0.0 <= readings["iou"] <= 1.0, "iou 应在 [0,1]，实际 %.4f" % readings["iou"])
    ok(readings["iou"] >= 0.98, "合格候选应满足 min_iou，实际 %.4f" % readings["iou"])
    ok(readings["n_rings"] >= 1, "至少有 1 条环")
    ok(len(readings["candidates"]) == len(cands), "候选明细应齐全")
    print("      [solve] best_r=%.2fmm iou=%.4f edge_loss=%.4fmm n_rings=%d"
          % (best_r, readings["iou"], readings["edge_loss_mm"],
             readings["n_rings"]))


# -------------------------------------------------------------------- 入口

def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001  老 Python/重定向环境不折腾
        pass
    t0 = time.perf_counter()
    try:
        test_disc_mask();          print("[1/9] disc_mask          OK")
        test_disc_open();          print("[2/9] disc_open          OK")
        test_disc_close();         print("[3/9] disc_close         OK")
        test_open_close_properties(); print("[4/9] 开闭性质/等价性    OK")
        test_winding();            print("[5/9] winding_*          OK")
        test_sawtooth_circle();    print("[6/9] 锯齿圆圆滑        OK")
        test_straight_edge_preserved(); print("[7/9] 直边不丢          OK")
        test_existing_geo_suite(); print("[8/9] geo 既有自测       OK")
        test_contract_and_helpers(); print("[9/9] 契约/批量工具      OK")
    except AssertionError as exc:
        print(str(exc))
        print("TESTS FAIL")
        return 1
    print("elapsed %.2fs" % (time.perf_counter() - t0))
    print("TESTS PASS %d/%d" % (_N, _N))
    return 0


if __name__ == "__main__":
    sys.exit(main())
