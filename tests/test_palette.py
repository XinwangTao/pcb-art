# -*- coding: utf-8 -*-
"""tests/test_palette.py — palette.py 锚点分色 / 两簇门槛的验收入口。

用法:
    python pcb-art/tests/test_palette.py        # exit 0 = 全绿；非 0 = 有断言失败

为什么这个测试必须存在
----------------------
midblue（亮蓝）IoU 掉到 0.37829 的根因不是"蓝不够多"，而是分色层多出一个
**印不出来的色阶**：同色系明暗渐变被 k-means 劈成两个颜色，或者一个颜色的
高光被判给相邻簇。修复由两件事组成 —— 「两簇门槛」和「明暗锚点」—— 而这两件
事都只有在**错的实现必然过不了**的合成图上才测得准，真实图只会告诉你
"IoU 好像高了一点"。

所以本文件全部用纯 numpy 合成图，不读 config、不写 work/、不联网。
每个断言都对应一种具体的写错方式：

  * 纯白 L*>99 / 纯黑 L*<1 / 纯红 L*≈53 且 b*>60：
      Lab 换算写错（漏 sRGB 线性化、RGB/BGR 反了）任何一条都过不了。
      红判 b* 尤其关键 —— 把 RGB 当 BGR 会把红变成蓝，b* 直接变负。
  * 四色图 k=4 必须恢复 4 簇、簇心距真值 <10 L*：
      初始化写坏（例如三个中心落在主色上）就过不了。
  * 同 seed 两次调用 **bytes 逐位相同**（不是 allclose）：
      allclose 会放过"重新抽样但结果接近"，逐位比较不会。
  * 两簇门槛**两侧都测**，而且两个条件各测一次：
      ΔL=10 + 小簇 3%  -> 必须并；
      ΔL=40           -> 不许并；
      ΔL=10 + 小簇 50% -> 不许并（只测前两条时，写成"只看 ΔL 不看占比"的
      实现能全部通过 —— 这就是为什么要加第三条）。
  * 锚点数量 = k × len(ratios)，且 ratio=1.0 的锚点必须等于簇本身：
      乘系数写错、或把锚点顺序搞乱，面积对账照样"通过"，但成品就是深蓝上
      一片细白条纹。
  * 端到端 sum(counts) == H*W 且 shares 加和 = 1：
      锚点分类漏像素（argmin 分块写错）在这里暴露。
"""
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))

import palette as P  # noqa: E402

CASES = []


def case(fn):
    """注册一条用例；返回一句话证据，失败抛 AssertionError（带数字）。"""
    CASES.append(fn)
    return fn


def bits(a):
    """逐位比较用的字节串（allclose 太松，会放过"接近但不同"）。"""
    return np.ascontiguousarray(a).tobytes()


def four_colour_image(w=120, h=120):
    """四个象限四色平涂图 + 真值 label（四色之间 L* 跨度大，不该被两簇门槛并）。"""
    cols = np.array([[10, 10, 10],       # 近黑      L* ~3
                     [30, 60, 140],      # 蓝        L* ~30
                     [200, 170, 70],     # 金        L* ~71
                     [250, 250, 250]],   # 白        L* ~98
                    np.uint8)
    img = np.empty((h, w, 3), np.uint8)
    img[:h // 2, :w // 2] = cols[0]
    img[:h // 2, w // 2:] = cols[1]
    img[h // 2:, :w // 2] = cols[2]
    img[h // 2:, w // 2:] = cols[3]
    gt = np.zeros((h, w), np.int32)
    gt[:h // 2, w // 2:] = 1
    gt[h // 2:, :w // 2] = 2
    gt[h // 2:, w // 2:] = 3
    return img, cols, gt


def bgr_from_L(Ls):
    """构造指定 L* 的中性灰中心（BGR 顺序，和契约字段一致）。"""
    lab = np.array([[float(v), 0.0, 0.0] for v in Ls], np.float32)
    return np.ascontiguousarray(P.lab_to_srgb(lab)[:, ::-1])


# --------------------------------------------------------------------- cases
@case
def rgb_to_lab_anchors():
    lab = P.rgb_to_lab(np.array([[[255, 255, 255], [0, 0, 0], [255, 0, 0]]], np.uint8))
    assert lab.dtype == np.float32 and lab.shape == (1, 3, 3), (lab.dtype, lab.shape)
    white, black, red = lab[0, 0], lab[0, 1], lab[0, 2]
    assert white[0] > 99.0, "white L*=%.3f (want >99)" % white[0]
    assert black[0] < 1.0, "black L*=%.3f (want <1)" % black[0]
    assert 48.0 <= red[0] <= 58.0, "red L*=%.3f (want 53+/-5)" % red[0]
    # 白必须落中性轴；红必须落在 +b*（黄）一侧 —— 这两条能抓住 RGB/BGR 反置
    assert abs(white[1]) < 0.5 and abs(white[2]) < 0.5, "white a/b not neutral: %s" % white
    assert red[2] > 60.0, "red b*=%.2f (want ~67; negative means channels swapped)" % red[2]
    return "white L=%.2f black L=%.2f red L=%.2f b=%.2f" % (white[0], black[0], red[0], red[2])


@case
def kmeans_recovers_four_tones_reproducibly():
    img, _cols, _gt = four_colour_image()
    flat = P.rgb_to_lab(img).reshape(-1, 3)
    c1, l1 = P.kmeans_lab(flat, k=4, seed=0)
    c2, l2 = P.kmeans_lab(flat, k=4, seed=0)
    assert c1.shape == (4, 3) and c1.dtype == np.float32, (c1.shape, c1.dtype)
    assert l1.shape == (flat.shape[0],) and l1.dtype == np.int32, (l1.shape, l1.dtype)
    # 逐位可复现（契约要求，不是"接近"）
    assert bits(c1) == bits(c2), "same seed produced different centres"
    assert bits(l1) == bits(l2), "same seed produced different labels"
    counts = np.bincount(l1, minlength=4)
    assert int((counts > 0).sum()) == 4, "did not recover 4 tones: counts=%s" % counts
    assert int(counts.min()) > int(0.15 * flat.shape[0]), counts
    # 簇按 L* 升序编号（两簇门槛与锚点都按亮->暗读这个顺序）
    assert np.all(np.diff(c1[:, 0]) >= 0.0), "centres not sorted by L*: %s" % c1[:, 0]
    return "counts=%s L=%s" % (counts.tolist(), np.round(c1[:, 0], 1).tolist())


@case
def kmeans_centres_near_true_colours():
    img, cols, _gt = four_colour_image()
    flat = P.rgb_to_lab(img).reshape(-1, 3)
    c, _lab = P.kmeans_lab(flat, k=4, seed=0)
    true_lab = P.rgb_to_lab(cols.reshape(1, 4, 3))[0]
    worst = 0.0
    for t in true_lab:
        d = float(np.sqrt(((c - t) ** 2).sum(1)).min())
        worst = max(worst, d)
    assert worst < 10.0, "worst centre-to-truth distance %.2f L* (want <10)" % worst
    return "worst=%.2f L*" % worst


@case
def merge_gate_merges_gradient_pair():
    # 中间两簇 ΔL*=10，小簇占 30/1000 = 3% -> 同色系渐变，必须并
    c = bgr_from_L([90.0, 50.0, 60.0, 10.0])
    new, mask, mode = P.merge_close_clusters(c, np.array([500, 30, 970, 500]))
    assert mode == "auto(k=4, merged-mid)", "mode=%r" % mode
    assert int(mask.sum()) == 1, "merged_mask=%s (want exactly one)" % mask
    small = int(np.where(mask)[0][0])
    assert small == 1, "absorbed cluster idx=%d (want 1: L*50, the 3%% one)" % small
    assert np.array_equal(new[small], c[2]), "absorbed colour != survivor colour: %s vs %s" % (new[small], c[2])
    # 其余簇不许被动
    assert np.array_equal(new[0], c[0]) and np.array_equal(new[3], c[3])
    return "mode=%s absorbed=%d" % (mode, small)


@case
def merge_gate_keeps_far_pair():
    # 中间两簇 ΔL*=40 -> 两个真颜色，不许并
    c = bgr_from_L([90.0, 60.0, 20.0, 5.0])
    new, mask, mode = P.merge_close_clusters(c, np.array([500, 970, 30, 500]))
    assert mode == "auto(k=4)", "mode=%r (want no merge)" % mode
    assert not mask.any(), "merged_mask=%s (want none)" % mask
    assert np.array_equal(new, c)
    return "mode=%s" % mode


@case
def merge_gate_keeps_big_share_pair():
    # ΔL*=10 很接近，但两簇各占 50% —— 是两块真颜色，占比条件必须拦住。
    # 只测前两条用例时，一个"只看 ΔL 不看占比"的错实现能全过，所以这条不能省。
    c = bgr_from_L([90.0, 50.0, 60.0, 10.0])
    new, mask, mode = P.merge_close_clusters(c, np.array([500, 500, 500, 500]))
    assert mode == "auto(k=4)", "mode=%r (want no merge: share 50%% >= frac 4%%)" % mode
    assert not mask.any(), "merged_mask=%s (want none)" % mask
    assert np.array_equal(new, c)
    return "mode=%s" % mode


@case
def lab_anchors_count_and_identity():
    c = bgr_from_L([90.0, 60.0, 30.0, 5.0])
    a, ac, ar = P.lab_anchors(c, ratios=(0.6, 0.8, 1.0, 1.2))
    assert a.shape == (16, 3) and a.dtype == np.float32, (a.shape, a.dtype)
    assert ac.shape == (16,) and ac.dtype == np.int32, (ac.shape, ac.dtype)
    assert ar.shape == (16,) and ar.dtype == np.float32, (ar.shape, ar.dtype)
    assert [int(v) for v in ac] == [i for i in range(4) for _ in range(4)], ac.tolist()
    assert np.allclose(ar, np.tile(np.array([0.6, 0.8, 1.0, 1.2], np.float32), 4)), ar
    # ratio=1.0 的锚点必须就是该簇自己的 Lab（乘系数/换通道写错会在这里露出来）
    true_lab = P.rgb_to_lab(np.ascontiguousarray(c[:, ::-1]).reshape(1, 4, 3))[0]
    assert np.allclose(a[np.isclose(ar, 1.0)], true_lab, atol=0.5), "ratio=1 anchors != centres"
    return "anchors=%s" % (a.shape,)


@case
def nearest_anchor_class_accuracy():
    img, cols, gt = four_colour_image()
    true_lab = P.rgb_to_lab(cols.reshape(1, 4, 3))[0]
    centers_bgr = np.ascontiguousarray(P.lab_to_srgb(true_lab)[:, ::-1])
    anchors, ac, _ar = P.lab_anchors(centers_bgr, ratios=(0.6, 0.8, 1.0, 1.2))
    cls = P.nearest_anchor_class(P.rgb_to_lab(img), anchors, ac)
    assert cls.dtype == np.int32 and cls.shape == img.shape[:2], (cls.dtype, cls.shape)
    acc = float((cls == gt).mean())
    assert acc > 0.99, "accuracy %.4f (want >0.99)" % acc
    return "acc=%.4f" % acc


@case
def classify_anchored_end_to_end():
    img, _cols, _gt = four_colour_image()
    r1 = P.classify_anchored(img, k=4, seed=0)
    r2 = P.classify_anchored(img, k=4, seed=0)
    H, W = img.shape[:2]
    assert r1["cls"].shape == (H, W) and r1["cls"].dtype == np.int32, (r1["cls"].shape, r1["cls"].dtype)
    assert int(r1["counts"].sum()) == H * W, "sum(counts)=%d != H*W=%d" % (int(r1["counts"].sum()), H * W)
    assert abs(float(r1["shares"].sum()) - 1.0) < 1e-9, "shares sum=%.12f" % float(r1["shares"].sum())
    assert r1["mode"].startswith("auto(k=4"), r1["mode"]
    assert r1["anchors"].shape == (16, 3), r1["anchors"].shape
    assert r1["centers_bgr"].shape == (4, 3) and r1["centers_bgr"].dtype == np.uint8
    # 同一张图跑两次必须逐位相同（验收第 3 条）
    assert bits(r1["cls"]) == bits(r2["cls"]), "cls not bit-identical across runs"
    assert bits(r1["centers_bgr"]) == bits(r2["centers_bgr"]), "centres differ across runs"
    # 四色图不该被两簇门槛误并：4 个颜色都应该有实际面积
    assert int((r1["shares"] > 0.01).sum()) == 4, "shares=%s (want 4 live colours)" % r1["shares"]
    return "mode=%s shares=%s" % (r1["mode"], np.round(r1["shares"], 4).tolist())


# ---------------------------------------------------------------------- main
def main():
    t0 = time.time()
    failed = []
    print("test_palette: %d cases" % len(CASES))
    for fn in CASES:
        try:
            detail = fn()
        except AssertionError as exc:
            failed.append(fn.__name__)
            print("  [FAIL] %-38s %s" % (fn.__name__, exc))
        except Exception as exc:                       # noqa: BLE001
            # 异常也算失败：契约违例（TypeError 等）不是"跳过"
            failed.append(fn.__name__)
            print("  [ERR ] %-38s %r" % (fn.__name__, exc))
        else:
            print("  [ok  ] %-38s %s" % (fn.__name__, detail or ""))
    dt = time.time() - t0
    n = len(CASES)
    if failed:
        print("TESTS FAIL %d/%d failed: %s (%.2fs)"
              % (len(failed), n, ", ".join(failed), dt))
        return 1
    print("TESTS PASS %d/%d (%.2fs)" % (n, n, dt))
    return 0


if __name__ == "__main__":
    sys.exit(main())
