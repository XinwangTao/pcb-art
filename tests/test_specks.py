# -*- coding: utf-8 -*-
"""`specks.py` 的行为断言：碎片并回邻色 / 细长豁免 / 聚集度细节层。纯 numpy。

    python pcb-art/tests/test_specks.py      # exit 0 = 全部通过

写法同 `test_invariants.py`：先造出「错实现会照单全收」的输入，再断言正确规则，
并把实测数字打出来。凡是能证明「旧行为确实坏」的地方（直接删除会造洞、
去掉细长豁免就会被清掉），就在同一个用例里把坏路径也跑一遍——测不出失败的
断言不算证据。

九个用例：
  1. 单个孤立小点 → 被并成邻色，主体内不出现类别 0
  2. 细长条 → 不被碰；并在高分辨率下证明「是细长豁免救的」（关掉豁免就清掉）
  3. 成簇小点 → 判细节层、整层豁免、一块都不改
  4. policy='keep' → 任何输入都不改
  5. policy='off' → 成簇的也照清（证明 policy 真的生效）
  6. holes_created == 0（所有用例 × 所有 policy），且旧「直接删」路径确实造洞
  7. 分辨率不变性：同一张按 mm 生成的图案，2 倍分辨率下物理判定一致（±1）
  8. 四周没有任何非背景邻色的孤立小块 → 保持原样（不许硬换成 0）
  9. 聚集度计算 N=5000 不走 N×N 矩阵，秒级跑完（性能回归）
"""
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(os.path.dirname(HERE), "tools")
sys.path.insert(0, TOOLS)

import specks as K  # noqa: E402

RESULTS = []


def case(fn):
    """注册一个用例；函数返回一行实测数字，assert 失败即 FAIL。"""
    RESULTS.append(fn)
    return fn


# --------------------------------------------------------------------- 工具

def subj_of(cls):
    """主体掩膜：非背景即主体（与流水线 s2 的口径一致）。"""
    return (cls != 0).astype(np.uint8)


def field(h=120, w=120, val=1):
    return np.full((h, w), val, np.uint8)


def cluster_dots(h=120, w=120, n=10, x=30, step=3, role=2):
    """在类别 1 的大色块里放 n 个 1px 的 role 小点，相邻 3px（< 1mm@10px/mm）。

    间距 3px：既不会 8 连通成一条（那会变成细长条走豁免），又都落在彼此
    1mm 半径内，构成「成簇细节」。
    """
    cls = field(h, w)
    ys = [20 + step * i for i in range(n)]
    for y in ys:
        cls[y, x] = role
    return cls


# ------------------------------------------------------------------ 用例实现

@case
def test_single_isolated_speck_merged():
    """1px 小点（0.01mm² < 0.02mm²，四周是类别 1）→ 并成 1，不是删成 0。"""
    cls = field(60, 60)
    cls[30, 30] = 2
    subj = subj_of(cls)

    out, st = K.merge_specks(cls, subj, 0.1)

    assert st["replaced"] == 1, "孤立小点没被并回: %r" % (st,)
    assert st["per_role"][2] == 1, "per_role 没记到 2 号层: %r" % (st,)
    assert out[30, 30] == 1, "替换色不是邻色 1，而是 %d" % out[30, 30]
    assert st["holes_created"] == 0, "并回造了洞: %r" % (st,)
    assert not ((out == 0) & (subj == 1)).any(), "subj 内出现类别 0"
    return ("1 px 小点 -> 类别 %d, replaced=%d, holes_created=%d"
            % (out[30, 30], st["replaced"], st["holes_created"]))


@case
def test_slender_bar_exempt():
    """细长条不被碰；并证明高分辨率下的豁免是 diag 门在起作用。"""
    # (a) 任务书里的字面用例：1px 宽、50px 长，bbox 对角 5.0mm > 1mm。
    cls = field(120, 120)
    cls[60, 20:70] = 2                 # 10px/mm 下对角 = hypot(50,1)*0.1
    subj = subj_of(cls)
    out, st = K.merge_specks(cls, subj, 0.1)
    assert st["replaced"] == 0, "细长条被清了: %r" % (st,)
    assert np.array_equal(out, cls), "细长条被改动了"

    # (b) 真正被 diag 门保护的情形：100px/mm 下 1px×120px 的条
    #     面积 0.012mm² < 0.02mm²（本来该进清理池），但对角 1.2mm >= 1mm。
    cls2 = field(200, 200)
    cls2[100, 40:160] = 2
    subj2 = subj_of(cls2)
    out2, st2 = K.merge_specks(cls2, subj2, 0.01)
    assert st2["skipped_by_diag"] == 1, \
        "细长豁免没触发: %r" % (st2,)
    assert st2["replaced"] == 0 and np.array_equal(out2, cls2), \
        "diag 豁免的条还是被改了: %r" % (st2,)

    # 关掉 diag 门（keep_diag_mm 给无穷大）：同一根条必须被清掉，
    # 否则上面那条断言证明不了任何东西。
    out3, st3 = K.merge_specks(cls2, subj2, 0.01, keep_diag_mm=1e9)
    assert st3["replaced"] == 1, "关掉 diag 门后条居然没被清: %r" % (st3,)
    assert int((out3 != cls2).sum()) == 120, "关掉 diag 门后改动像素数不对"

    return ("1x50px@0.1mm/px 不动(对角 5.0mm)；1x120px@0.01mm/px "
            "skipped_by_diag=%d；关掉门后 replaced=%d changed_px=%d"
            % (st2["skipped_by_diag"], st3["replaced"],
               int((out3 != cls2).sum())))


@case
def test_cluster_is_detail_layer():
    """10 个同类小点在 1mm 内互相靠近 → 判细节层、整层豁免、一块都不改。"""
    cls = cluster_dots()
    subj = subj_of(cls)

    flags = K.speck_detail_flags(cls, subj, 0.1)
    assert flags[2] is True, "成簇的 2 号层没被判细节层: %r" % (flags,)
    assert flags[1] is False, "大色块 1 号层不该是细节层: %r" % (flags,)

    out, st = K.merge_specks(cls, subj, 0.1)
    assert st["replaced"] == 0, "细节层被清了: %r" % (st,)
    assert st["detail_layers"] == [2], "detail_layers 不对: %r" % (st,)
    assert np.array_equal(out, cls), "细节层有像素被改"
    # 两条独立路径（公共 API vs merge 内部）必须给同一答案。
    assert st["detail_layers"] == sorted(r for r, v in flags.items() if v), \
        "speck_detail_flags 与 merge_specks 的判定不一致"
    return ("flags=%r, detail_layers=%r, replaced=%d（10 个点一个没动）"
            % (flags, st["detail_layers"], st["replaced"]))


@case
def test_policy_keep_is_noop():
    """policy='keep' → 连成簇带孤立点的混乱输入也一个像素都不改。"""
    cls = cluster_dots()
    cls[80, 80] = 3                    # 额外一个离群的 3 号孤立点
    subj = subj_of(cls)

    out, st = K.merge_specks(cls, subj, 0.1, policy="keep")
    assert np.array_equal(out, cls), "policy='keep' 居然改了像素"
    assert st["replaced"] == 0, "policy='keep' 的 replaced 不是 0: %r" % (st,)
    assert st["holes_created"] == 0, "policy='keep' 造了洞: %r" % (st,)
    return "keep: replaced=%d, changed_px=%d" % (
        st["replaced"], int((out != cls).sum()))


@case
def test_policy_off_cleans_detail_layer():
    """policy='off' → 同一份成簇输入（auto 会豁免）也必须被清，证明 policy 生效。"""
    cls = cluster_dots()
    subj = subj_of(cls)

    out_auto, st_auto = K.merge_specks(cls, subj, 0.1, policy="auto")
    out_off, st_off = K.merge_specks(cls, subj, 0.1, policy="off")

    n_dots = int((cls == 2).sum())
    assert st_auto["replaced"] == 0, "auto 没豁免成簇细节: %r" % (st_auto,)
    assert st_off["replaced"] == n_dots, \
        "off 没把成簇的 %d 个点清掉: %r" % (n_dots, st_off)
    assert st_off["per_role"][2] == n_dots, "off 的 per_role 不对: %r" % (st_off,)
    assert not (out_off == 2).any(), "off 之后还有 2 号像素"
    assert st_off["holes_created"] == 0, "off 造了洞: %r" % (st_off,)
    return ("auto replaced=%d vs off replaced=%d（%d 个成簇点）"
            % (st_auto["replaced"], st_off["replaced"], n_dots))


@case
def test_holes_created_zero_everywhere():
    """所有用例 × 所有 policy：主体内不许出现类别 0；旧「直接删」确实造洞。"""
    inputs = []

    c1 = field(60, 60)
    c1[30, 30] = 2
    inputs.append(("单点", c1, 0.1))

    c2 = field(120, 120)
    c2[60, 20:70] = 2
    inputs.append(("细长条", c2, 0.1))

    inputs.append(("成簇点", cluster_dots(), 0.1))

    c4 = field(200, 200)
    c4[100, 40:160] = 2
    inputs.append(("高分辨率细长条", c4, 0.01))

    n_checked = 0
    naive_holes = 0
    for name, cls, scale in inputs:
        subj = subj_of(cls)
        for policy in ("auto", "off", "keep"):
            out, st = K.merge_specks(cls, subj, scale, policy=policy)
            n_checked += 1
            assert st["holes_created"] == 0, \
                "%s/%s 造了 %d 个洞: %r" % (name, policy,
                                            st["holes_created"], st)
            leaked = int(((out == 0) & (subj == 1)).sum())
            assert leaked == 0, "%s/%s 在 subj 内留下 %d 个类别 0" % (
                name, policy, leaked)

            # 旧做法（直接删）的基线：把被并回的像素写成 0
            drop = cls.copy()
            changed = out != cls
            drop[changed] = 0
            cmp_drop = K.compare_with_drop(cls, drop, subj)
            assert cmp_drop["holes_created"] >= 0
            if changed.any():
                naive_holes += cmp_drop["holes_created"]
                assert cmp_drop["holes_created"] > 0, \
                    "%s/%s: 直接删居然没造洞，本用例失去意义" % (name, policy)
                cmp_merge = K.compare_with_drop(cls, out, subj)
                assert cmp_merge["holes_created"] == 0
                assert cmp_merge["detail_pixels_kept"] == int(changed.sum())

    assert naive_holes > 0, "没有任何用例能暴露「直接删造洞」"
    return ("%d 组 (输入 x policy) 全部 holes_created=0, subj 内无类别 0；"
            "旧「直接删」共造洞 %d px" % (n_checked, naive_holes))


def _mm_dots(scale):
    """按 mm 生成的图案：14mm 见方的类别 1 底板 + 6 个 0.1mm 见方的类别 2 点。

    点间距 >= 4mm（远超 1mm 同伴半径）→ 不是细节层，应当被并回。
    整张图用物理量定义，所以 2 倍分辨率下只是像素数翻倍，物理判定必须一致。
    """
    px_per_mm = 1.0 / scale
    H = W = int(round(14.0 * px_per_mm))
    cls = np.ones((H, W), np.uint8)
    side = max(1, int(round(0.1 * px_per_mm)))
    for xm, ym in ((2.0, 2.0), (2.0, 10.0), (10.0, 2.0),
                   (10.0, 10.0), (6.0, 6.0), (13.5, 13.5)):
        y0 = int(round(ym * px_per_mm))
        x0 = int(round(xm * px_per_mm))
        cls[y0:y0 + side, x0:x0 + side] = 2
    return cls


@case
def test_resolution_invariance():
    """同一张按 mm 生成的图案，10px/mm 与 20px/mm 下物理判定一致（±1 块）。"""
    res = {}
    for scale in (0.1, 0.05):
        cls = _mm_dots(scale)
        subj = subj_of(cls)
        out, st = K.merge_specks(cls, subj, scale)
        assert st["detail_layers"] == [], \
            "scale=%.2f 时不该判出细节层: %r" % (scale, st)
        assert st["holes_created"] == 0
        assert not (out == 2).any(), "scale=%.2f 还有没并回的点" % scale
        res[scale] = (st["replaced"], st["per_role"].get(2, 0),
                      int((cls == 2).sum()))

    n_lo, n_hi = res[0.1][0], res[0.05][0]
    assert abs(n_lo - n_hi) <= 1, \
        "分辨率不变性破了：10px/mm replaced=%d, 20px/mm replaced=%d" % (
            n_lo, n_hi)
    assert n_lo >= 5 and n_hi >= 5, "两个分辨率都没清到点: %r" % (res,)
    return ("10px/mm: %r  20px/mm: %r（replaced 差 %d，允许 ±1）"
            % (res[0.1], res[0.05], abs(n_lo - n_hi)))


@case
def test_isolated_speck_without_neighbour_kept():
    """四周没有任何非背景邻色的小块 → 保持原样，绝不硬换成类别 0。"""
    cls = np.zeros((30, 30), np.uint8)
    cls[15, 15] = 2
    subj = np.zeros((30, 30), np.uint8)
    subj[15, 15] = 1                   # 主体只有这一个小点

    out, st = K.merge_specks(cls, subj, 0.1)
    assert out[15, 15] == 2, "无邻色时被改了：%d" % out[15, 15]
    assert st["replaced"] == 0, "无邻色也计了 replaced: %r" % (st,)
    assert st["holes_created"] == 0, "无邻色时被换成了 0: %r" % (st,)
    return "孤立无邻色块保持类别 2, replaced=0, holes_created=0"


@case
def test_buddy_count_scales_to_5000():
    """N=5000 个成簇小点：同伴计数与清理都必须秒级，不能走 N×N 矩阵。"""
    H = W = 143
    dots = [(r, c) for r in range(1, H, 2) for c in range(1, W, 2)][:5000]
    cls = field(H, W)
    for r, c in dots:
        cls[r, c] = 2
    subj = subj_of(cls)
    assert len(dots) == 5000

    t0 = time.time()
    flags = K.speck_detail_flags(cls, subj, 0.1)
    t_flags = time.time() - t0
    assert flags[2] is True, "5000 个 0.2mm 间距的点没被判细节层: %r" % (flags,)

    t0 = time.time()
    out, st = K.merge_specks(cls, subj, 0.1)
    t_auto = time.time() - t0
    assert st["replaced"] == 0, "细节层被清了: %r" % (st,)

    t0 = time.time()
    out2, st2 = K.merge_specks(cls, subj, 0.1, policy="off")
    t_off = time.time() - t0
    assert st2["replaced"] == 5000, \
        "off 没清满 5000 个点: %r" % (st2,)
    assert st2["holes_created"] == 0

    # 最坏情况：同伴半径远大于点间距（scale 很小），5000 个点全落进同一格
    px = np.random.RandomState(0).rand(5000) * 140.0
    py = np.random.RandomState(1).rand(5000) * 140.0
    t0 = time.time()
    cnt = K._buddy_counts(px, py, 5000.0)
    t_dense = time.time() - t0
    assert cnt.min() == 4999, "全同格时同伴数不对: %d" % cnt.min()

    for label, dt in (("flags", t_flags), ("auto", t_auto), ("off", t_off),
                      ("dense-buddy", t_dense)):
        assert dt < 5.0, "N=5000 的 %s 用了 %.2fs，超过 5s 上限" % (label, dt)
    return ("N=5000: flags %.2fs, auto %.2fs, off %.2fs, 同格最坏 %.2fs "
            "(off replaced=%d)" % (t_flags, t_auto, t_off, t_dense,
                                   st2["replaced"]))


# -------------------------------------------------------------------- 入口

def main():
    failed = 0
    for fn in RESULTS:
        try:
            detail = fn()
            print("PASS %-42s %s" % (fn.__name__, detail or ""))
        except AssertionError as exc:
            failed += 1
            print("FAIL %-42s %s" % (fn.__name__, exc))
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print("FAIL %-42s %s: %s" % (fn.__name__, type(exc).__name__, exc))
    print("")
    if failed:
        print("TESTS FAIL %d/%d" % (failed, len(RESULTS)))
        return 1
    print("TESTS PASS %d/%d" % (len(RESULTS), len(RESULTS)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
