# -*- coding: utf-8 -*-
"""`s6_dfm` 的 `edge.*` 三门：**"没量到" 不许读成 "通过"**。

    python pcb-art/tests/test_s6_edge_sentinel.py     # exit 0 = 全部通过

背景（真 bug，已实测）：`tools/s6_dfm.py` 的 edge 段曾在两种情况下判 PASS，
两种都是"没量到"被当成"通过"（安全方向错的假绿，比判红危险）：

  A. **哨兵当读数**。`geo.edt(gko)` 量的是"到最近 False 像素的距离"；当
     `gko` 覆盖整个工作数组（一张全出血裁切：`board = dilate(art, margin)`
     被数组边界裁掉，板与画同宽）时**一个 False 像素都没有**，`geo.edt` 返回
     它文档写明的哨兵 `sqrt(_INF) == 1e9`。旧代码把这个 1e9 直接跟
     `rules.edge_clear_mm = 0.25` 比，`1e9 >= 0.25` 恒真 ⇒ 必然 PASS。
  B. **像素当毫米**。`geo.edt` 返回的是**像素**，规则是**毫米**；旧代码没除
     `px_per_mm` 就比，等于把判据放宽 `px_per_mm` 倍（本板 40×）。日志里那句
     `1000000000.000 mm` 就是像素数被贴上了 mm 单位。

复现实测（`_reports/artpcb/work/pcbart2-out`，40 px/mm）：整幅 gko 全 True、
False 像素 0 个，三门都读 `1e9` 判 PASS；把板贴到带留边的画布上重算真值 =
`0.0250 mm`（规则 0.25）⇒ **铜与丝印沿整条铣切边相切，真值是严重违规**。

写法同 `test_invariants.py`：先构造"错实现会照单全收"的输入，再断言正确规则，
**并且断言错的那条规则在该输入上确实会通过** —— 测不出失败的断言不算证据。
其中两个用例是反证：把修复回退（去掉 pad / 去掉哨兵判据）会让它们变红。
"""
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(os.path.dirname(HERE), "tools")
sys.path.insert(0, TOOLS)

import geo  # noqa: E402
import s6_dfm  # noqa: E402

# 板用的设计栅格：与真实 pcbart 板一致（config.json: dfm_px_per_mm=40）
PX = 40.0
RULE = 0.25          # rules.edge_clear_mm
ONE_PX_MM = 1.0 / PX  # 0.025 mm

RESULTS = []


def case(fn):
    """注册一个用例；函数返回一行实测数字，assert 失败即 FAIL。"""
    RESULTS.append(fn)
    return fn


def ring(h, w, inset=0):
    """`h × w` 矩形里离边界恰好 `inset` 像素的那一圈（8 邻域意义上的一圈）。"""
    yy, xx = np.mgrid[0:h, 0:w]
    d = np.minimum(np.minimum(yy, h - 1 - yy), np.minimum(xx, w - 1 - xx))
    return d == inset


def board(h=60, w=60, inset=8):
    """带真背景的板：矩形贴在更大的画布中央，四周都是 False。"""
    m = np.zeros((h, w), dtype=bool)
    m[inset:h - inset, inset:w - inset] = True
    return m


# ------------------------------------------------------------------- 用例实现

@case
def test_sentinel_is_not_a_distance():
    """哨兵判据本身：全 True 掩膜算"没边界"，有一个 False 就算"有边界"。"""
    full = np.ones((40, 40), dtype=bool)
    d_full = geo.edt(full)
    assert geo.has_boundary_pixels(full) is False, "全 True 掩膜被当成有边界像素"
    assert geo.edt_is_sentinel(float(d_full.max())), \
        "全 True 掩膜的 edt 最大值 %r 没被认成哨兵" % float(d_full.max())
    assert float(d_full.max()) == geo.EDT_SENTINEL, \
        "哨兵值应等于 sqrt(_INF)=%r，实得 %r" % (geo.EDT_SENTINEL, float(d_full.max()))

    one_bg = full.copy()
    one_bg[0, 0] = False
    d_one = geo.edt(one_bg)
    assert geo.has_boundary_pixels(one_bg) is True, "有一个 False 却判成没边界"
    assert not geo.edt_is_sentinel(float(d_one.max())), \
        "有边界像素时 edt 最大值 %r 被误判成哨兵" % float(d_one.max())
    # 一个 False 就在角上：最远的板像素在 (39,39)，距离 = sqrt(39²+39²) px
    expect = float(np.hypot(39, 39))
    assert abs(float(d_one.max()) - expect) < 1e-3, \
        "距角上单点最远距离应 %.4f px，实得 %.4f" % (expect, float(d_one.max()))
    return "sentinel=%r  1-false-max=%.3fpx(expect %.3f)" % (
        geo.EDT_SENTINEL, float(d_one.max()), expect)


@case
def test_degenerate_board_is_not_a_pass():
    """全出血板的退化输入：旧算式 PASS，新闸门必须 FAIL 且真量到 0.025 mm。

    这是复现 `pcbart2-out` 的那个输入形状：gko 覆盖整幅、无一个 False 像素。
    """
    gko = np.ones((60, 60), dtype=bool)
    copper = gko.copy()          # 铜铺满整板 == 铜沿整条铣切边
    assert not geo.has_boundary_pixels(gko)

    # --- 旧算式（照单全收的错实现）：两个版本都会 PASS ---------------
    d_naive_px = float(geo.edt(gko)[copper & gko].min())
    assert geo.edt_is_sentinel(d_naive_px), "这个输入本该触发哨兵，实得 %r" % d_naive_px
    assert d_naive_px >= RULE - 1e-6, "旧式「像素直接比毫米」竟然不算通过？"
    assert d_naive_px / PX >= RULE - 1e-6, "就算除了 px，哨兵仍然 >= 规则 —— 所以哨兵判据必须独立存在"

    # --- 修后的量具 -------------------------------------------------
    recs = s6_dfm.edge_clearance(gko, [("copper", copper)], PX, RULE)
    assert len(recs) == 1
    rec = recs[0]
    assert rec["state"] == s6_dfm.FAIL, \
        "退化输入（gko 覆盖整幅）被判成 %s —— 这正是假绿" % rec["state"]
    assert rec["measured"] is True, "贴了 1 px 留边之后应当真的量到了"
    assert rec["value_mm"] is not None
    assert abs(rec["value_mm"] - ONE_PX_MM) < 1e-9, \
        "板贴 1 px 留边后最外一环应读 %.4f mm，实得 %.4f" % (ONE_PX_MM, rec["value_mm"])
    # 反证：去掉 pad（不贴留边）就不会量到这个有限读数 —— 见下一个用例
    return "old=%r(PASS) new=%s %.4f mm (rule %.2f)" % (
        d_naive_px, rec["state"], rec["value_mm"], RULE)


@case
def test_padded_reading_matches_analytic():
    """正常输入 + 解析解：留边 k 像素的铜，读数必须正好 (k+1)/px mm。"""
    got = []
    for k in (0, 8, 9, 12):
        gko = np.ones((60, 60), dtype=bool)
        cop = ring(60, 60, k)
        rec = s6_dfm.edge_clearance(gko, [("copper", cop)], PX, RULE)[0]
        expect = (k + 1) / PX
        assert rec["value_mm"] is not None
        assert abs(rec["value_mm"] - expect) < 1e-9, \
            "留边 %d px 应读 %.4f mm（=(k+1)/px），实得 %.4f" % (k, expect, rec["value_mm"])
        # 判据边界也必须对上解析解：0.25 mm 恰好过，0.225 必须红
        want = expect >= RULE - 1e-6
        assert (rec["state"] == s6_dfm.PASS) == want, \
            "留边 %d px（%.4f mm）判成 %s，按规则应是 %s" % (
                k, expect, rec["state"], "PASS" if want else "FAIL")
        got.append("k%d:%.4f/%s" % (k, rec["value_mm"], rec["state"]))
    return " ".join(got)


@case
def test_normal_board_with_background_unchanged():
    """板本来就带背景（非退化）：有边界源，读数与解析解一致，pad 不改变任何东西。"""
    gko = board(80, 80, inset=10)          # 板占据 [10:70)，四周背景
    assert geo.has_boundary_pixels(gko) is True
    cop = np.zeros_like(gko)
    cop[10 + 8:70 - 8, 10 + 8:70 - 8] = gko[10 + 8:70 - 8, 10 + 8:70 - 8]  # 内缩 8 px
    rec = s6_dfm.edge_clearance(gko, [("copper", cop)], PX, RULE)[0]
    expect = 9 / PX                        # 内缩 8 px ⇒ 到板外第一行背景 9 px
    assert abs(rec["value_mm"] - expect) < 1e-9
    assert rec["state"] == s6_dfm.FAIL     # 0.225 mm < 0.25
    # 解析解本来就该红；证明判据不是恒真
    return "%.4f mm (expect %.4f) %s" % (rec["value_mm"], expect, rec["state"])


@case
def test_sentinel_guard_fails_explicitly():
    """哨兵到达闸门时必须是 FAIL 且写明"没量到"，绝不能被当距离消化掉。

    反证：如果只删掉哨兵判据、保留 /px 换算，`1e9/40 = 2.5e7 mm >= 0.25`
    仍然 PASS —— 所以这一条判据不能靠换算兜底。
    """
    rec = s6_dfm.edge_record("copper", geo.EDT_SENTINEL, PX, RULE)
    assert rec["state"] == s6_dfm.FAIL, "哨兵被判成 %s" % rec["state"]
    assert rec["measured"] is False
    assert rec["value_mm"] is None, "没量到的读数不该冒出一个 value_mm=%r" % rec["value_mm"]
    low = rec["detail"].lower()
    assert ("not measured" in low or "not  a pass" in low
            or "not a pass" in low), "措辞没写清「没量到」：%r" % rec["detail"]
    assert "sentinel" in low, "措辞没点明哨兵来源：%r" % rec["detail"]

    # 反证：换算之后仍然过 —— 哨兵法不能由 /px 兜底
    assert (geo.EDT_SENTINEL / PX) >= RULE - 1e-6

    # 有真读数时行为不变：288.44 px / 40 = 7.211 mm ⇒ PASS
    good = s6_dfm.edge_record("copper", 288.44, PX, RULE)
    assert good["measured"] is True and good["state"] == s6_dfm.PASS
    assert abs(good["value_mm"] - 288.44 / PX) < 1e-9
    assert "mm" in good["detail"]
    return "sentinel->FAIL(%s)  real=%.4fmm PASS" % (rec["state"], good["value_mm"])


@case
def test_every_layer_gets_its_own_record():
    """铜/开窗/丝印各一条、各量各的，不会因为一层合格就替别的层签字。"""
    gko = np.ones((60, 60), dtype=bool)
    layers = [("copper", ring(60, 60, 0)),      # 贴边 → 0.025 FAIL
              ("maskopen", ring(60, 60, 29)),   # 板心（最大留边只有 29）→ 0.750 PASS
              ("silk", ring(60, 60, 4))]        # 5 px → 0.125 FAIL
    recs = s6_dfm.edge_clearance(gko, layers, PX, RULE)
    assert [r["gate"] for r in recs] == ["edge.copper", "edge.maskopen", "edge.silk"]
    states = [r["state"] for r in recs]
    assert states == [s6_dfm.FAIL, s6_dfm.PASS, s6_dfm.FAIL], "逐层状态 %r" % states
    vals = [round(r["value_mm"], 4) for r in recs]
    assert vals == [0.025, 0.750, 0.125], "逐层读数 %r" % vals
    return " ".join("%s=%s/%.3f" % (r["gate"], r["state"], r["value_mm"]) for r in recs)


@case
def test_empty_layer_still_says_nothing_to_clear():
    """空层维持既有语义（PASS + 说明），这次改动不顺手改另一条口径。"""
    gko = np.ones((40, 40), dtype=bool)
    rec = s6_dfm.edge_clearance(gko, [("copper", np.zeros((40, 40), dtype=bool))],
                                PX, RULE)[0]
    assert rec["state"] == s6_dfm.PASS
    assert rec["measured"] is False and rec["value_mm"] is None
    assert "empty layer" in rec["detail"]
    return rec["detail"]


# -------------------------------------------------------------------- 入口

def main():
    failed = 0
    for fn in RESULTS:
        try:
            detail = fn()
            print("PASS %-46s %s" % (fn.__name__, detail or ""))
        except AssertionError as exc:
            failed += 1
            print("FAIL %-46s %s" % (fn.__name__, exc))
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print("FAIL %-46s %s: %s" % (fn.__name__, type(exc).__name__, exc))
    print("")
    if failed:
        print("TESTS FAIL %d/%d" % (failed, len(RESULTS)))
        return 1
    print("TESTS PASS %d/%d" % (len(RESULTS), len(RESULTS)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
