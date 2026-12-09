# -*- coding: utf-8 -*-
"""图生板流水线的读数聚合器 / 改前改后对比器。

为什么需要这个文件
==================
「这张图做出来的板子到底改好了没有」这个问题的答案，散在五处、口径各写一遍：

  * ``out/preview/metrics.json``   s5 的逐层 IoU（键名 board/gold/white/navy/midblue）
  * ``work/s2_report.json``        s2 的碎片删除数（specks_dropped.gold / .silk）
  * ``work/s6_dfm.json``           s6 的 17 门逐条结论与 counts
  * ``out/gerber/``                层文件本身（存在性）
  * ``work/s1_meta.json``          层占比（面积加权亏损的分母，见 docs/IMAGE2PCB.md §5.2）
  * 外部 ``node pcb-auto/scripts/fabcheck.js <dir>`` 的退出码 0=可下单 / 1=阻断

分散采集的代价已经付过一次：项目文档 §5.1 记录过「优化侧自报 0.292 mm、审计侧实测
0.112 mm」的口径事故 —— 同一个量在两处各算一遍，最后没人分得清哪份可信。

所以本模块的核心约束是：**读数口径只有一份实现**。它只读上游产物、只做聚合，不重算
IoU、不重数 DFM 门、不改任何产物文件。任何"我这个脚本自己再算一遍"的写法都会被这里
的单一实现取代，否则又会多出一个口径。

面积加权亏损的口径（照抄 docs/IMAGE2PCB.md §5.2，不自行发明）
==============================================================
    亏损 = 1 - IoU
    面积加权亏损 = 亏损 × 该层像素占比

占比取 ``work/s1_meta.json`` 的 ``frac``：
  * board 取「非 black 占比」（板框层覆盖整块非黑区；文档 §5.2 表里 board 的 59.29%
    就是 1 - frac.black），
  * gold / white / navy / midblue 各取自己的 frac，
  * black 本身不计入（它是背景，不是一层）。

因此五层占比之和 > 1 是正常的：板框层与四个色层在图上重叠，每一项是"该层自己的面积
占整幅图的比例"，不是互斥分区。文档 §5.2 的表格数字（board 0.0308 / white 0.0406 /
navy 0.0460 / gold 0.0181 / midblue 0.0451）就是按这个口径算出来的。

退出码（与仓库其余工具一致：0/1/2，1 是结论为否，不是崩溃）
============================================================
  0 = 采集成功（**不代表改好了**，只代表读数拿全了）
  1 = 有「无法比较」的核心读数缺失（preview IoU / s6 DFM 任一缺失）
  2 = 参数错（目录不存在、--tol-* 为负等）

CLI
    python pcb-art/tools/metrics.py --baseline pcb-art/out --work-baseline pcb-art/work \
        [--candidate <out>] [--work-candidate <work>] \
        [--fabcheck-baseline N] [--fabcheck-candidate N] \
        [--tol-board 0.01 ...] [--out _tmp/metrics-baseline.json] [--md _tmp/metrics.md]
"""
import argparse
import datetime
import json
import os
import sys

# ------------------------------------------------------------------ 口径常量
# 层级顺序就是报告里的行序：板框层在最上（它覆盖最大面积），然后按色层。
LAYERS = ("board", "gold", "white", "navy", "midblue")
COLOR_LAYERS = LAYERS[1:]

# 任一层 IoU 掉超过 0.01 记为 regression（文档与 brief 同一口径）。
DEFAULT_TOLERANCE = {"board": 0.01, "gold": 0.01, "white": 0.01,
                     "navy": 0.01, "midblue": 0.01}
# 模块级当前容差：CLI 的 --tol-* 会覆盖它，compare() 只读这里，保证"容差也只有一份"。
TOLERANCE = dict(DEFAULT_TOLERANCE)

# "缺失到无法比较"的读数：preview 的逐层 IoU 与 s6 的 DFM 结论是任何优化比较的前提。
CRITICAL_SOURCES = ("preview_metrics", "s6_dfm")
CRITICAL_PREFIXES = ("iou.", "dfm.")


# ------------------------------------------------------------------ 小工具
def _now_iso():
    """Asia/Shanghai 时区的 `YYYY-MM-DDTHH:MM:SS+08:00`（astimezone() 取本机时区）。"""
    s = datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")
    if len(s) >= 5 and s[-5] in "+-":
        s = s[:-2] + ":" + s[-2:]
    return s


def _norm(p):
    """路径统一成正斜杠，报告跨平台可读（只影响展示，不影响打开）。"""
    return p.replace("\\", "/")


def _num(v):
    """收敛成 float；非数值（含 bool / None / 字符串）一律 None —— 宁可报缺失也不猜。"""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v)


def _int(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return int(v)


def _load_json(path):
    """只读加载；文件不存在/不可读/坏 JSON 一律返回 None，绝不抛异常。

    聚合器的价值在于"把能读的读出来、把读不到的标出来"，一个坏文件不该让整次采集
    崩掉。
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001 - 缺失/坏文件都是"读数缺失"，不是异常
        return None


def _dedupe(items):
    seen, out = set(), []
    for it in items:
        if it not in seen:
            seen.add(it)
            out.append(it)
    return out


def set_tolerance(tol=None):
    """重置/覆盖容差。tol=None 恢复默认；只接受 LAYERS 里的键。"""
    TOLERANCE.clear()
    TOLERANCE.update(DEFAULT_TOLERANCE)
    if tol:
        for k, v in tol.items():
            if k in TOLERANCE and v is not None:
                TOLERANCE[k] = float(v)
    return dict(TOLERANCE)


# ------------------------------------------------- 面积加权亏损（唯一实现）
def iou_weighted_loss(iou, frac):
    """按 docs/IMAGE2PCB.md §5.2 的口径算面积加权亏损。

    iou:  {'board':float, 'gold':..., 'white':..., 'navy':..., 'midblue':...}
    frac: s1_meta.json 的 `frac`，需含 black/gold/white/navy/midblue

    返回 {'area_share': {层: 占比}, 'loss': {层: 1-IoU}, 'total': float|None}
    任何一项读数缺失时该项为 None；total 只在五项都齐时才给（半份合计比分错更糟）。
    """
    area_share = {}
    loss = {}
    black = _num((frac or {}).get("black"))
    # board：板框层覆盖整块非黑区域，占比 = 1 - black。文档 §5.2 的 59.29% 即此。
    area_share["board"] = None if black is None else 1.0 - black
    for layer in COLOR_LAYERS:
        area_share[layer] = _num((frac or {}).get(layer))
    for layer in LAYERS:
        v = _num((iou or {}).get(layer))
        loss[layer] = None if v is None else 1.0 - v
    total = None
    if all(loss[l] is not None and area_share[l] is not None for l in LAYERS):
        total = sum(loss[l] * area_share[l] for l in LAYERS)
    return {"area_share": area_share, "loss": loss, "total": total}


# ---------------------------------------------------------------- 单次采集
def collect(outdir, workdir, label, fabcheck_exit=None, fabcheck_json=None):
    """从一次运行的产物里采集全部读数，返回 dict（键名固定，见模块 docstring）。

    只读：不改任何产物；缺失的文件在 `missing` 里如实标出，绝不抛异常。
    `fabcheck_json` 允许传 dict（已加载）或 path（字符串）。
    """
    out = os.path.abspath(outdir) if outdir else ""
    work = os.path.abspath(workdir) if workdir else ""
    missing = []
    sources = {
        "preview_metrics": None,
        "s2_report": None,
        "s6_dfm": None,
        "gerber_dir": None,
        # 额外键（brief 的四键之外）：面积加权亏损的占比来源，不记下来就无法复核口径。
        "s1_meta": None,
    }

    # ---- 1) s5 逐层 IoU
    pm_path = os.path.join(out, "preview", "metrics.json") if out else ""
    pm = _load_json(pm_path) if pm_path else None
    if pm_path and os.path.isfile(pm_path):
        sources["preview_metrics"] = _norm(pm_path)
    iou = {layer: None for layer in LAYERS}
    if isinstance(pm, dict):
        raw = pm.get("iou") if isinstance(pm.get("iou"), dict) else {}
        for layer in LAYERS:
            iou[layer] = _num(raw.get(layer))
    else:
        missing.append("preview_metrics")
    for layer in LAYERS:
        if iou[layer] is None:
            missing.append("iou." + layer)

    # ---- 2) gerber 层文件目录（只判存在，不解析内容 —— 解析是 s6 的活）
    gdir = os.path.join(out, "gerber") if out else ""
    if gdir and os.path.isdir(gdir):
        sources["gerber_dir"] = _norm(gdir)
    else:
        missing.append("gerber_dir")

    # ---- 3) s2 碎片统计
    s2_path = os.path.join(work, "s2_report.json") if work else ""
    s2 = _load_json(s2_path) if s2_path else None
    if s2_path and os.path.isfile(s2_path):
        sources["s2_report"] = _norm(s2_path)
    specks = {"dropped_gold": None, "dropped_silk": None}
    if isinstance(s2, dict) and isinstance(s2.get("specks_dropped"), dict):
        sp = s2["specks_dropped"]
        specks["dropped_gold"] = _int(sp.get("gold"))
        specks["dropped_silk"] = _int(sp.get("silk"))
    else:
        missing.append("s2_report")
    if specks["dropped_gold"] is None:
        missing.append("specks.dropped_gold")
    if specks["dropped_silk"] is None:
        missing.append("specks.dropped_silk")

    # ---- 4) s6 DFM（17 门）
    s6_path = os.path.join(work, "s6_dfm.json") if work else ""
    s6 = _load_json(s6_path) if s6_path else None
    if s6_path and os.path.isfile(s6_path):
        sources["s6_dfm"] = _norm(s6_path)
    dfm = {"verdict": None, "passed": None, "failed": None, "total": None,
           "failed_gates": []}
    if isinstance(s6, dict):
        verdict = s6.get("verdict")
        dfm["verdict"] = verdict if isinstance(verdict, str) else None
        counts = s6.get("counts") if isinstance(s6.get("counts"), dict) else {}
        dfm["passed"] = _int(counts.get("passed"))
        dfm["failed"] = _int(counts.get("failed"))
        dfm["total"] = _int(counts.get("total"))
        gates = s6.get("gates") if isinstance(s6.get("gates"), list) else []
        # 只有 state == FAIL 的才是"红门"；N/A 不算失败（s6 的 counts 也是这么分的）。
        dfm["failed_gates"] = [
            {"gate": g.get("gate"), "detail": g.get("detail")}
            for g in gates
            if isinstance(g, dict) and g.get("state") == "FAIL"
        ]
    else:
        missing.append("s6_dfm")
    if dfm["verdict"] is None:
        missing.append("dfm.verdict")
    for k in ("passed", "failed", "total"):
        if dfm[k] is None:
            missing.append("dfm." + k)

    # ---- 5) s1 层占比 → 面积加权亏损
    s1_path = os.path.join(work, "s1_meta.json") if work else ""
    s1 = _load_json(s1_path) if s1_path else None
    if s1_path and os.path.isfile(s1_path):
        sources["s1_meta"] = _norm(s1_path)
    frac = s1.get("frac") if isinstance(s1, dict) and isinstance(s1.get("frac"), dict) else {}
    if not frac and isinstance(s1, dict) and isinstance(s1.get("counts"), dict):
        # 兜底：s1_meta 只给 counts 时按 counts 归一（口径与 s1 自己的 frac 一致）。
        counts = {k: _num(v) for k, v in s1["counts"].items()}
        tot = sum(v for v in counts.values() if v is not None)
        if tot > 0:
            frac = {k: v / tot for k, v in counts.items() if v is not None}
    if not frac:
        missing.append("s1_meta")
    wl = iou_weighted_loss(iou, frac)
    if any(wl["area_share"][l] is None for l in LAYERS):
        missing.append("iou_weighted_loss.area_share")
    if wl["total"] is None:
        missing.append("iou_weighted_loss.total")

    # ---- 6) 外部 fabcheck（可选输入；没给就不算缺失，给了却读不出才算）
    fabcheck = {"exit": None, "verdict": None, "blockers": None}
    exit_code = _int(fabcheck_exit)
    payload = None
    if isinstance(fabcheck_json, str):
        payload = _load_json(fabcheck_json)
        if payload is None and fabcheck_json:
            missing.append("fabcheck.blockers")  # 显式给了路径却读不出：如实标缺失
    elif isinstance(fabcheck_json, dict):
        payload = fabcheck_json
    fabcheck["exit"] = exit_code
    # 退出码本身就是 fabcheck 的结论契约（0=可下单 / 1=阻断）；payload 只补充 blockers。
    if exit_code == 0:
        fabcheck["verdict"] = "PASS"
    elif exit_code == 1:
        fabcheck["verdict"] = "FAIL"
    elif isinstance(payload, dict) and isinstance(payload.get("verdict"), str):
        fabcheck["verdict"] = payload["verdict"]
    fabcheck["blockers"] = _blockers(payload)

    return {
        "label": str(label) if label is not None else "",
        "collected_at": _now_iso(),
        "sources": sources,
        "iou": iou,
        "iou_weighted_loss": wl,
        "dfm": dfm,
        "specks": specks,
        "fabcheck": fabcheck,
        "missing": _dedupe(missing),
    }


def _blockers(payload):
    """从 fabcheck 的 JSON 里数阻断项；结构未知时返回 None，不猜。"""
    if not isinstance(payload, dict):
        return None
    b = payload.get("blockers")
    if isinstance(b, bool):
        return None
    if isinstance(b, int):
        return b
    if isinstance(b, (list, tuple)):
        return len(b)
    for key in ("errors", "failures", "problems"):
        v = payload.get(key)
        if isinstance(v, (list, tuple)):
            return len(v)
    return None


# ---------------------------------------------------------------- 改前 vs 改后
def _layer_val(rec, key, layer):
    d = rec.get(key) if isinstance(rec, dict) else None
    if not isinstance(d, dict):
        return None
    return _num(d.get(layer))


def _rec_int(rec, group, key):
    d = rec.get(group) if isinstance(rec, dict) else None
    if not isinstance(d, dict):
        return None
    return _int(d.get(key))


def compare(baseline, candidate):
    """两份 collect() 结果对比。

    容差读模块级 TOLERANCE（CLI --tol-* 通过 set_tolerance() 写入），这样容差也只有
    一份。读数缺失时**不宣称 unchanged**：无法判定就返回 'mixed' 并在 notes 里说明，
    避免"没数据 = 没变化"的假绿。
    """
    notes = []
    incomplete = False   # 有读数缺失：此时不许宣称 unchanged
    iou_delta = {}
    regressions = []
    improvements = []

    for layer in LAYERS:
        before = _layer_val(baseline, "iou", layer)
        after = _layer_val(candidate, "iou", layer)
        tol = float(TOLERANCE.get(layer, DEFAULT_TOLERANCE[layer]))
        if before is None or after is None:
            iou_delta[layer] = None
            incomplete = True
            notes.append("iou.%s 缺读数（baseline/candidate 至少一侧为空），不参与比较"
                         % layer)
            continue
        delta = round(after - before, 6)
        iou_delta[layer] = delta
        item = {"metric": "iou." + layer, "before": before, "after": after,
                "delta": delta, "tolerance": tol}
        if delta < -tol:
            regressions.append(item)
        elif delta > tol:
            improvements.append(item)

    dfm_delta = {}
    for k in ("passed", "failed", "total"):
        before = _rec_int(baseline, "dfm", k)
        after = _rec_int(candidate, "dfm", k)
        dfm_delta[k] = None if (before is None or after is None) else after - before
    # DFM 通过数下降是硬回归（容差 0）：门从绿变红比 IoU 掉 0.01 更该打断优化。
    if dfm_delta.get("passed") is not None and dfm_delta["passed"] < 0:
        regressions.append({
            "metric": "dfm.passed",
            "before": _rec_int(baseline, "dfm", "passed"),
            "after": _rec_int(candidate, "dfm", "passed"),
            "delta": dfm_delta["passed"], "tolerance": 0,
        })
    elif dfm_delta.get("passed") is not None and dfm_delta["passed"] > 0:
        improvements.append({
            "metric": "dfm.passed",
            "before": _rec_int(baseline, "dfm", "passed"),
            "after": _rec_int(candidate, "dfm", "passed"),
            "delta": dfm_delta["passed"], "tolerance": 0,
        })
    if dfm_delta.get("passed") is None:
        incomplete = True
        notes.append("dfm 通过数缺读数，DFM 侧不参与比较")

    before_wl = (baseline.get("iou_weighted_loss") or {}).get("total")
    after_wl = (candidate.get("iou_weighted_loss") or {}).get("total")
    if before_wl is not None and after_wl is not None:
        # 加权亏损"越小越好"。它不是 IoU 语义，所以不进 improvements 列表，只在
        # notes 里给出方向，供报告正文引用（这是信息，不是缺失，不触发 incomplete）。
        notes.append("面积加权亏损 %.6f -> %.6f（Δ %+.6f，越小越好）"
                     % (before_wl, after_wl, after_wl - before_wl))

    if regressions and improvements:
        verdict = "mixed"
    elif regressions:
        verdict = "worse"
    elif improvements:
        verdict = "better"
    else:
        verdict = "unchanged"
    if incomplete and verdict == "unchanged":
        verdict = "mixed"  # 读数不全时不宣称"没变"（没数据 ≠ 没变化）

    return {
        "iou_delta": iou_delta,
        "dfm_delta": dfm_delta,
        "regressions": regressions,
        "improvements": improvements,
        "verdict": verdict,
        "notes": notes,
    }


# ------------------------------------------------------------------ 报告落盘
def _fmt(v, spec="%0.5f"):
    return "—" if v is None else (spec % v)


def write_report(pairs, path):
    """把若干组 (baseline, candidate, label) 写成 markdown 对比表。

    表格列固定为：layer | baseline IoU | candidate IoU | Δ | 是否在容差内。
    candidate 为 None 时（只采了基线）后三列写 "—"，不编数字。
    """
    lines = [
        "# pcb-art 读数对比（baseline → candidate）",
        "",
        "生成时间：%s" % _now_iso(),
        "容差（任一层 IoU 掉超过才记为 regression）：%s"
        % " / ".join("%s %g" % (l, TOLERANCE[l]) for l in LAYERS),
        "",
    ]
    for pair in pairs:
        if len(pair) == 2:
            baseline, candidate = pair
            label = (baseline or {}).get("label", "?")
        else:
            baseline, candidate, label = pair
        baseline = baseline or {}
        cmp = compare(baseline, candidate) if isinstance(candidate, dict) else None
        lines.append("## %s" % label)
        lines.append("")
        lines.append("| layer | baseline IoU | candidate IoU | Δ | 是否在容差内 |")
        lines.append("|---|---|---|---|---|")
        for layer in LAYERS:
            b = _layer_val(baseline, "iou", layer)
            c = _layer_val(candidate, "iou", layer) if isinstance(candidate, dict) else None
            tol = float(TOLERANCE.get(layer, DEFAULT_TOLERANCE[layer]))
            if b is not None and c is not None:
                delta = c - b
                if delta < -tol:
                    flag = "否（变差）"
                elif delta > tol:
                    flag = "否（变好）"
                else:
                    flag = "是"
                d_txt = "%+0.5f" % delta
            else:
                flag = "—"
                d_txt = "—"
            lines.append("| %s | %s | %s | %s | %s |"
                         % (layer, _fmt(b), _fmt(c), d_txt, flag))
        # 表格之后的汇总行：DFM / 加权亏损 / 结论。都从同一份 collect 读数里来。
        lines.append("")
        bdfm = (baseline.get("dfm") or {})
        cdfm = ((candidate or {}).get("dfm") or {})
        lines.append("- DFM：%s %s/%s → %s %s/%s"
                     % (bdfm.get("verdict") or "—",
                        _fmt(bdfm.get("passed"), "%d"),
                        _fmt(bdfm.get("total"), "%d"),
                        cdfm.get("verdict") or "—",
                        _fmt(cdfm.get("passed"), "%d"),
                        _fmt(cdfm.get("total"), "%d")))
        bwl = ((baseline.get("iou_weighted_loss") or {}).get("total"))
        cwl = (((candidate or {}).get("iou_weighted_loss") or {}).get("total"))
        lines.append("- 面积加权亏损：%s → %s"
                     % (_fmt(bwl, "%.5f"), _fmt(cwl, "%.5f")))
        lines.append("- 结论：%s" % (cmp["verdict"] if cmp else "—（只采了基线）"))
        if cmp and cmp.get("notes"):
            for note in cmp["notes"]:
                lines.append("  - %s" % note)
        lines.append("")
    text = "\n".join(lines) + "\n"
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return _norm(os.path.abspath(path))


# ------------------------------------------------------------------------ CLI
def _sibling_work(outdir):
    """未显式给 workdir 时的兜底：取 outdir 的兄弟目录 work/（run.ps1 的默认布局）。

    只做存在性判断，不猜内容；不存在就返回空串（= 该次运行没有 work 产物），由
    `missing` 如实标出，而不是随手编一个目录名。
    """
    if not outdir:
        return ""
    cand = os.path.join(os.path.dirname(os.path.abspath(outdir)), "work")
    return cand if os.path.isdir(cand) else ""


def _critical_missing(record):
    """哪些缺失让"这次运行无法参与比较"（preview IoU / s6 DFM）。"""
    out = []
    for m in record.get("missing", []):
        if m in CRITICAL_SOURCES or m.startswith(CRITICAL_PREFIXES):
            out.append(m)
    return out


def _summary(record):
    iou = record.get("iou") or {}
    dfm = record.get("dfm") or {}
    wl = record.get("iou_weighted_loss") or {}
    return ("METRICS label=%s iou.board=%s dfm=%s %s/%s loss=%s missing=%d"
            % (record.get("label") or "-",
               _fmt(iou.get("board")),
               dfm.get("verdict") or "-",
               _fmt(dfm.get("passed"), "%d"),
               _fmt(dfm.get("total"), "%d"),
               _fmt(wl.get("total"), "%.5f"),
               len(record.get("missing") or [])))


def main(argv=None):
    """CLI 入口。退出码 0/1/2 见模块 docstring（1 是结论为否，不是崩溃）。"""
    ap = argparse.ArgumentParser(
        prog="metrics.py",
        description="聚合 pcb-art 六段流水线的读数，输出 JSON 与改前改后对比表")
    ap.add_argument("--baseline", required=True, help="基线运行 outdir（含 preview/）")
    ap.add_argument("--candidate", help="候选运行 outdir；不给则只采集基线")
    ap.add_argument("--work-baseline", help="基线运行 workdir（含 s1/s2/s6 产物）")
    ap.add_argument("--work-candidate", help="候选运行 workdir")
    ap.add_argument("--fabcheck-baseline", type=int, help="基线 fabcheck 退出码 0/1")
    ap.add_argument("--fabcheck-candidate", type=int, help="候选 fabcheck 退出码 0/1")
    ap.add_argument("--out", help="JSON 落盘路径（父目录不存在会创建）")
    ap.add_argument("--md", help="markdown 对比表落盘路径")
    ap.add_argument("--label", help="基线标签（默认取目录名）")
    for layer in LAYERS:
        ap.add_argument("--tol-" + layer, type=float,
                        help="%s 层 IoU 容差（默认 %g）"
                             % (layer, DEFAULT_TOLERANCE[layer]))
    args = ap.parse_args(argv)

    # ---- 参数校验：路径不存在 / 容差为负 → 2（调用方用错，不是"结论为否"）
    for name, path in (("--baseline", args.baseline),
                       ("--candidate", args.candidate),
                       ("--work-baseline", args.work_baseline),
                       ("--work-candidate", args.work_candidate)):
        if path and not os.path.isdir(path):
            print("metrics.py: %s 不是目录或不存在：%s" % (name, path), file=sys.stderr)
            return 2
    if not os.path.isdir(args.baseline):
        print("metrics.py: --baseline 必须是已存在的目录：%s" % args.baseline,
              file=sys.stderr)
        return 2
    tolerance = {}
    for layer in LAYERS:
        v = getattr(args, "tol_" + layer)
        if v is not None:
            if v < 0:
                print("metrics.py: --tol-%s 不能为负：%g" % (layer, v), file=sys.stderr)
                return 2
            tolerance[layer] = v
    set_tolerance(tolerance)

    label_b = args.label or os.path.basename(os.path.normpath(args.baseline))
    work_b = args.work_baseline or _sibling_work(args.baseline)
    baseline = collect(args.baseline, work_b, label_b,
                       fabcheck_exit=args.fabcheck_baseline)

    candidate = None
    if args.candidate:
        label_c = os.path.basename(os.path.normpath(args.candidate))
        work_c = args.work_candidate or _sibling_work(args.candidate)
        candidate = collect(args.candidate, work_c, label_c,
                            fabcheck_exit=args.fabcheck_candidate)

    cmp = compare(baseline, candidate) if candidate else None

    # ---- 先落盘再给退出码：读数不全时也把已经采到的写出去（对应退出码 1 的语义）
    if args.out:
        payload = baseline if candidate is None else {
            "baseline": baseline, "candidate": candidate, "compare": cmp}
        parent = os.path.dirname(os.path.abspath(args.out))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.write("\n")
        print("OUT=%s" % _norm(os.path.abspath(args.out)))
    if args.md:
        pairs = [(baseline, candidate, label_b)]
        path = write_report(pairs, args.md)
        print("MD=%s" % path)

    print(_summary(baseline))
    if candidate is not None:
        print(_summary(candidate))
        print("COMPARE verdict=%s regressions=%d improvements=%d"
              % (cmp["verdict"], len(cmp["regressions"]),
                 len(cmp["improvements"])))

    # ---- 退出码：核心读数缺失到无法比较 → 1（结论为否），否则 0
    bad = _critical_missing(baseline)
    if candidate is not None:
        bad += _critical_missing(candidate)
    if bad:
        print("METRICS_INCOMPLETE critical=%s"
              % ",".join(_dedupe(bad)), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
