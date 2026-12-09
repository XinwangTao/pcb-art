# -*- coding: utf-8 -*-
"""metrics.py 的契约测试（全部构造假产物目录，不依赖真实跑流水线）。

    python pcb-art/tests/test_metrics.py     # exit 0 = 读数口径与对比语义符合契约

为什么值得单独测一遍"读数聚合"：这个模块是优化闭环里唯一的读数入口，它的 bug 不会
让流水线红，只会让优化方向错。最危险的一条是面积加权亏损的口径（层占比取值、
board 用非 black 占比、loss = 1 - IoU）—— 口径写错时数字看起来仍然合理，所以必须用
手算值钉死。

覆盖的契约：
  1. 完整假产物 → iou / dfm / specks / 面积加权亏损全部填对，missing 为空
  2. 缺 s6_dfm.json → 不抛异常，dfm.verdict 为 None，missing 里点名
  3. compare()：某层 IoU 掉 0.02 → 进 regressions，verdict 不是 better/unchanged
  4. compare()：全部持平 → verdict == 'unchanged'
  5. write_report()：md 非空、含表头与数据行
  6. 面积加权亏损：手工构造 iou + 已知占比 → total 等于手算值（防口径漂移）
  7. main()：目录不存在 2 / 核心读数缺失 1 / 完整 0
  8. dfm.failed_gates 只收 state == FAIL 的门
  9. collect() 只读：产物文件的 mtime 与内容哈希前后不变
"""
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import traceback
from contextlib import redirect_stderr, redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
ART = os.path.dirname(HERE)
TOOLS = os.path.join(ART, "tools")
sys.path.insert(0, TOOLS)

import metrics  # noqa: E402

RESULTS = []


def case(fn):
    RESULTS.append(fn)
    return fn


# 假产物常量（键名与真实 s2/s6/s1 产物逐字一致——口径事故最容易从这里开始）
IOU = {"board": 0.9481, "gold": 0.89449, "white": 0.77336,
       "navy": 0.80457, "midblue": 0.37829}
FRAC = {"black": 0.40711, "gold": 0.10222, "white": 0.179,
        "navy": 0.21944, "midblue": 0.07247, "deepblue": 0.01809,
        "skin": 0.00166}
SPECKS = {"gold": 18, "silk": 1254, "min_area_mm2": 0.05}
DFM_PASS = {
    "verdict": "PASS",
    "counts": {"passed": 17, "failed": 0, "not_applicable": 0, "total": 17},
    "gates": [{"gate": "g%02d" % i, "state": "PASS", "detail": "ok"}
              for i in range(17)],
}


def _dump(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def make_run(tmp, name="run", iou=None, frac=None, dfm=None, specks=None,
             drop=(), gerber=True):
    """造一次运行的 out/work 目录；drop 里点名要故意缺失的产物。"""
    base = os.path.join(tmp, name)
    out = os.path.join(base, "out")
    work = os.path.join(base, "work")
    os.makedirs(out, exist_ok=True)
    os.makedirs(work, exist_ok=True)
    if "preview" not in drop:
        _dump(os.path.join(out, "preview", "metrics.json"),
              {"iou": dict(iou or IOU),
               "iou_scope": "gold/white/navy/midblue are measured inside the board only"})
    if gerber:
        gdir = os.path.join(out, "gerber")
        os.makedirs(gdir, exist_ok=True)
        for fn in ("art.gko", "art.gtl"):
            with open(os.path.join(gdir, fn), "w", encoding="utf-8") as f:
                f.write("G04 dummy*\n")
    if "s1_meta" not in drop:
        _dump(os.path.join(work, "s1_meta.json"),
              {"frac": dict(frac or FRAC),
               "counts": {"black": 1000, "gold": 250, "white": 300,
                          "navy": 400, "midblue": 200}})
    if "s2_report" not in drop:
        _dump(os.path.join(work, "s2_report.json"),
              {"specks_dropped": dict(specks or SPECKS), "board": {}})
    if "s6_dfm" not in drop:
        _dump(os.path.join(work, "s6_dfm.json"), dfm or DFM_PASS)
    return out, work


def _snapshot(root):
    """目录里每个文件的 (相对路径, 大小, mtime, sha256)，用来证伪"只读"。"""
    snap = {}
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in sorted(filenames):
            p = os.path.join(dirpath, fn)
            with open(p, "rb") as f:
                digest = hashlib.sha256(f.read()).hexdigest()
            st = os.stat(p)
            snap[os.path.relpath(p, root)] = (st.st_size, st.st_mtime_ns, digest)
    return snap


# ------------------------------------------------------------------- 用例 1
@case
def test_complete_run(tmp):
    out, work = make_run(tmp)
    rec = metrics.collect(out, work, "baseline", fabcheck_exit=0,
                          fabcheck_json={"blockers": []})

    assert rec["label"] == "baseline"
    # 时间戳格式必须是 YYYY-MM-DDTHH:MM:SS±HH:MM（上海时区）
    assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$",
                    rec["collected_at"]), rec["collected_at"]
    for layer, want in IOU.items():
        assert abs(rec["iou"][layer] - want) < 1e-12, (layer, rec["iou"][layer])
    assert rec["dfm"]["verdict"] == "PASS"
    assert rec["dfm"]["passed"] == 17
    assert rec["dfm"]["failed"] == 0
    assert rec["dfm"]["total"] == 17
    assert rec["dfm"]["failed_gates"] == []
    assert rec["specks"]["dropped_gold"] == 18
    assert rec["specks"]["dropped_silk"] == 1254
    assert rec["fabcheck"] == {"exit": 0, "verdict": "PASS", "blockers": 0}
    # 面积加权亏损：五层齐全，total 必须是手算量级（口径见 docs/IMAGE2PCB.md §5.2）
    assert abs(rec["iou_weighted_loss"]["total"] - 0.170065) < 1e-5, \
        rec["iou_weighted_loss"]["total"]
    for key in ("preview_metrics", "s2_report", "s6_dfm", "gerber_dir"):
        assert rec["sources"][key], (key, rec["sources"])
    assert rec["missing"] == [], rec["missing"]


# ------------------------------------------------------------------- 用例 2
@case
def test_missing_s6_no_throw(tmp):
    out, work = make_run(tmp, drop=("s6_dfm",))
    rec = metrics.collect(out, work, "candidate", fabcheck_exit=1)
    assert rec["dfm"]["verdict"] is None, rec["dfm"]
    assert rec["dfm"]["passed"] is None, rec["dfm"]
    assert rec["dfm"]["failed_gates"] == []
    assert "s6_dfm" in rec["missing"], rec["missing"]
    assert "dfm.verdict" in rec["missing"], rec["missing"]
    # 其它来源照常可读：缺失被隔离在缺失项上，不污染其它读数
    assert abs(rec["iou"]["board"] - IOU["board"]) < 1e-12
    assert rec["iou_weighted_loss"]["total"] is not None
    assert rec["fabcheck"] == {"exit": 1, "verdict": "FAIL", "blockers": None}


# ------------------------------------------------------------------- 用例 3
@case
def test_compare_regression(tmp):
    out_b, work_b = make_run(tmp, "base")
    iou_c = dict(IOU)
    iou_c["gold"] = IOU["gold"] - 0.02          # gold 掉 0.02，超过 0.01 容差
    out_c, work_c = make_run(tmp, "cand", iou=iou_c)
    base = metrics.collect(out_b, work_b, "base")
    cand = metrics.collect(out_c, work_c, "cand")
    cmp = metrics.compare(base, cand)

    metrics_hit = [r["metric"] for r in cmp["regressions"]]
    assert "iou.gold" in metrics_hit, cmp["regressions"]
    gold = [r for r in cmp["regressions"] if r["metric"] == "iou.gold"][0]
    assert abs(gold["delta"] + 0.02) < 1e-6, gold
    assert abs(gold["tolerance"] - 0.01) < 1e-12, gold
    assert abs(cmp["iou_delta"]["gold"] + 0.02) < 1e-6, cmp["iou_delta"]
    assert cmp["verdict"] in ("worse", "mixed"), cmp["verdict"]
    assert cmp["verdict"] != "unchanged"


# ------------------------------------------------------------------- 用例 4
@case
def test_compare_unchanged(tmp):
    out_b, work_b = make_run(tmp, "base")
    out_c, work_c = make_run(tmp, "cand")       # 完全相同的一份
    base = metrics.collect(out_b, work_b, "base")
    cand = metrics.collect(out_c, work_c, "cand")
    cmp = metrics.compare(base, cand)
    assert cmp["verdict"] == "unchanged", (cmp["verdict"], cmp["notes"])
    assert cmp["regressions"] == [], cmp["regressions"]
    assert cmp["improvements"] == [], cmp["improvements"]
    for layer in metrics.LAYERS:
        assert cmp["iou_delta"][layer] == 0.0, (layer, cmp["iou_delta"][layer])
    assert cmp["dfm_delta"]["passed"] == 0, cmp["dfm_delta"]


# ------------------------------------------------------------------- 用例 5
@case
def test_write_report(tmp):
    out_b, work_b = make_run(tmp, "base")
    iou_c = dict(IOU)
    iou_c["midblue"] = IOU["midblue"] + 0.02
    out_c, work_c = make_run(tmp, "cand", iou=iou_c)
    base = metrics.collect(out_b, work_b, "base")
    cand = metrics.collect(out_c, work_c, "cand")
    path = os.path.join(tmp, "report.md")
    metrics.write_report([(base, cand, "midblue +0.02")], path)

    assert os.path.isfile(path)
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    assert text.strip(), "报告为空"
    assert "| layer | baseline IoU | candidate IoU | Δ | 是否在容差内 |" in text, text
    assert "## midblue +0.02" in text, text
    assert "| gold |" in text and "| midblue |" in text, text
    assert "结论：better" in text, text
    # 只采基线时也要能出表（候选列写 —），不许编数字、不许崩
    path2 = os.path.join(tmp, "report-baseline-only.md")
    metrics.write_report([(base, None, "base-only")], path2)
    with open(path2, "r", encoding="utf-8") as f:
        text2 = f.read()
    assert "—（只采了基线）" in text2, text2


# ------------------------------------------------------------------- 用例 6
@case
def test_weighted_loss_hand_computed(tmp):
    """手算：area_share = {board:1-0.2=0.8, gold:.1, white:.2, navy:.3, midblue:.2}
    loss = {board:.5, gold:.2, white:.1, navy:.4, midblue:.6}
    total = .8*.5 + .1*.2 + .2*.1 + .3*.4 + .2*.6 = 0.68
    """
    iou = {"board": 0.5, "gold": 0.8, "white": 0.9, "navy": 0.6, "midblue": 0.4}
    frac = {"black": 0.2, "gold": 0.1, "white": 0.2, "navy": 0.3, "midblue": 0.2}
    wl = metrics.iou_weighted_loss(iou, frac)
    assert abs(wl["area_share"]["board"] - 0.8) < 1e-12, wl["area_share"]
    assert abs(wl["loss"]["gold"] - 0.2) < 1e-12, wl["loss"]
    assert abs(wl["total"] - 0.68) < 1e-12, wl["total"]
    # 同一口径必须能从 collect() 的产物路径跑出来（不是只在纯函数里对）
    out, work = make_run(tmp, iou=iou, frac=frac)
    rec = metrics.collect(out, work, "hand")
    assert abs(rec["iou_weighted_loss"]["total"] - 0.68) < 1e-12, rec["iou_weighted_loss"]
    # 缺 iou 或缺占比 → total 为 None（半份合计比错数字更糟）
    partial = metrics.iou_weighted_loss({"board": 0.5}, frac)
    assert partial["total"] is None, partial


# ------------------------------------------------------------------- 用例 7
@case
def test_main_exit_codes(tmp):
    full_out, full_work = make_run(tmp, "full")

    # 2 = 参数/路径错（stderr 里会有说明，测试里吞掉以免污染 PASS 输出）
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        assert metrics.main(["--baseline", os.path.join(tmp, "nope")]) == 2
        assert metrics.main(["--baseline", full_out, "--candidate",
                             os.path.join(tmp, "nope2")]) == 2
        assert metrics.main(["--baseline", full_out, "--tol-board", "-0.1"]) == 2

    # 1 = 核心读数缺失到无法比较（这里缺 s6_dfm.json）
    bad_out, bad_work = make_run(tmp, "bad", drop=("s6_dfm",))
    out_json = os.path.join(tmp, "bad.json")
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        code = metrics.main(["--baseline", bad_out, "--work-baseline", bad_work,
                             "--out", out_json])
    assert code == 1, code
    with open(out_json, "r", encoding="utf-8") as f:
        payload = json.load(f)
    assert payload["dfm"]["verdict"] is None
    assert "s6_dfm" in payload["missing"], payload["missing"]

    # 0 = 完整（只剩基线也算采集成功：0 不代表改好了，只代表读数拿全了）
    good_json = os.path.join(tmp, "metrics.json")
    good_md = os.path.join(tmp, "metrics.md")
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        code = metrics.main(["--baseline", full_out, "--work-baseline", full_work,
                             "--fabcheck-baseline", "0",
                             "--out", good_json, "--md", good_md])
    assert code == 0, code
    with open(good_json, "r", encoding="utf-8") as f:
        payload = json.load(f)
    assert abs(payload["iou"]["board"] - IOU["board"]) < 1e-12
    assert payload["dfm"]["verdict"] == "PASS"
    assert payload["dfm"]["passed"] == 17
    assert os.path.isfile(good_md) and os.path.getsize(good_md) > 0

    # 0 = 基线 + 候选（成对采集时 JSON 里有 compare 一节）
    pair_json = os.path.join(tmp, "pair.json")
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        code = metrics.main(["--baseline", full_out, "--work-baseline", full_work,
                             "--candidate", full_out, "--work-candidate", full_work,
                             "--out", pair_json])
    assert code == 0, code
    with open(pair_json, "r", encoding="utf-8") as f:
        pair = json.load(f)
    assert set(("baseline", "candidate", "compare")) <= set(pair), pair.keys()
    assert pair["compare"]["verdict"] == "unchanged", pair["compare"]


# ------------------------------------------------------------------- 用例 8
@case
def test_failed_gates_only_fail(tmp):
    dfm = {
        "verdict": "FAIL",
        "counts": {"passed": 16, "failed": 1, "not_applicable": 1, "total": 18},
        "gates": [
            {"gate": "width.maskopen", "state": "FAIL", "detail": "0.112 < 0.127"},
            {"gate": "gko.size", "state": "PASS", "detail": "ok"},
            {"gate": "lanyard", "state": "NOT_APPLICABLE", "detail": "n/a"},
        ],
    }
    out, work = make_run(tmp, dfm=dfm)
    rec = metrics.collect(out, work, "red")
    assert rec["dfm"]["verdict"] == "FAIL"
    assert rec["dfm"]["failed"] == 1
    assert len(rec["dfm"]["failed_gates"]) == 1, rec["dfm"]["failed_gates"]
    assert rec["dfm"]["failed_gates"][0]["gate"] == "width.maskopen"
    assert "0.112" in rec["dfm"]["failed_gates"][0]["detail"]
    # 门红但读数齐全 → 仍是采集成功（退出码 0 表示"读数拿全了"，不代表板子合格）
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        assert metrics.main(["--baseline", out, "--work-baseline", work]) == 0


# ------------------------------------------------------------------- 用例 9
@case
def test_collect_is_read_only(tmp):
    out, work = make_run(tmp)
    before = _snapshot(tmp)
    metrics.collect(out, work, "ro", fabcheck_exit=0)
    metrics.collect(out, work, "ro")
    after = _snapshot(tmp)
    assert before == after, "collect() 改动了产物目录"


# -------------------------------------------------------------------- runner
def main():
    passed = 0
    for fn in RESULTS:
        tmp = tempfile.mkdtemp(prefix="pcbart-metrics-")
        try:
            fn(tmp)
            passed += 1
            print("ok   %s" % fn.__name__)
        except Exception:  # noqa: BLE001 - 测试失败要继续跑完，好一次看全
            print("FAIL %s" % fn.__name__)
            traceback.print_exc()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    total = len(RESULTS)
    if passed == total:
        print("TESTS PASS %d/%d" % (passed, total))
        return 0
    print("TESTS FAIL %d/%d" % (passed, total))
    return 1


if __name__ == "__main__":
    sys.exit(main())

