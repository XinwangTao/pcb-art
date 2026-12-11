#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/run_tests.py — 一条命令跑完 pcb-art 的全部测试，退出码就是结论（跨平台版）。

    python tests/run_tests.py
    python tests/run_tests.py --list                 # 只列 suite，不跑
    python tests/run_tests.py --only invariants,geo  # 只跑指定的
    python tests/run_tests.py --include-eval         # 额外跑评估工具（默认不跑，见下）

Windows 上 `pwsh -NoProfile -File tests/run_tests.ps1` 是同一个东西的包装：
它负责**找到 python**，然后交给本文件；测试表只有这一份，不会两边漂移。
CI 的 ubuntu job 直接跑本文件（runner 不一定有 pwsh）。

退出码（这是**结论**，不是异常）：
    0 = 全绿（每个 suite 都跑了且都通过，没有 SKIP）
    1 = 至少一个 suite 失败
    3 = 没有失败，但有 SKIP（缺依赖/缺文件）—— **不算通过**，因为真的没测到
    2 = 环境问题（python 版本太低、repo 结构不对、找不到测试文件），一个 suite 都没跑

为什么没有把 tests/eval_palette.py 放进默认表：
    它是**评估工具**（量分类器阈值能撑多远，输出一张 md），不是断言测试 —— 它的
    退出码含义是「每张图每个模式都跑完了」而不是「某条判据成立」，且默认会写
    `out/corpus/palette-eval.md`（仓库里的产物）。把它塞进每次 run_tests 会让
    「测试」变成「重算一份报告」。要跑就用 `--include-eval`（内部加 `--no-write`，
    保证不写仓库）。

副作用：**零**。没有网络，不写 work\\，不写 out\\gerber。
    * 每个子进程都带 PYTHONDONTWRITEBYTECODE=1，所以也不会生成 __pycache__。
    * 跑之前对 work\\ 与 out\\gerber\\ 做 (size, mtime_ns) 快照，跑完复检。
      默认**只报不改**（这个工作区可能同时有别人在跑全链，把备份盖回去会毁掉
      别人刚算出来的产物）：`--restore` 才会还原，`--strict-side-effects` 才会
      把它升成红项。CI 用 strict（runner 上没有并发写者，那时「测试碰了 work\\」
      必然为真），本地默认宽松。
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
TOOLS = os.path.join(REPO, "tools")

# 需要 numpy / Pillow 的 suite：缺依赖时计 SKIP（不计入通过）
SUITES = [
    # (名字, 相对 repo 的脚本, 断言数提取正则, 依赖)
    ("invariants", "tests/test_invariants.py", r"TESTS PASS (\d+)/", "numpy"),
    ("cache", "tests/test_cache.py", r"TESTS PASS (\d+)/", "numpy"),
    ("palette", "tests/test_palette.py", r"TESTS PASS (\d+)/", "numpy"),
    ("metrics", "tests/test_metrics.py", r"TESTS PASS (\d+)/", "numpy"),
    ("silhouette", "tests/test_silhouette.py", r"TESTS PASS (\d+)/", "numpy"),
    ("smoothbuf", "tests/test_smoothbuf.py", r"TESTS PASS (\d+)/", "numpy"),
    ("specks", "tests/test_specks.py", r"TESTS PASS (\d+)/", "numpy"),
    ("modes", "tests/test_modes.py", r"TESTS PASS (\d+)/", "numpy"),
    ("geo", "tools/test_geo.py", r"TEST_GEO=PASS n=(\d+)", "numpy"),
    ("gerber", "tools/test_gerber.py", r"TEST_GERBER=PASS n=(\d+)", "numpy"),
    # s6 的 edge.* 三门：哨兵/"没量到" 不许读成通过（假绿方向的反面）
    ("s6_edge", "tests/test_s6_edge_sentinel.py", r"TESTS PASS (\d+)/", "numpy"),
]

# 评估工具（不是测试）：opt-in
EVAL_SUITE = ("eval_palette", "tests/eval_palette.py", r"EVAL=PASS (\d+) image", "numpy")

# 副作用哨兵：这两个目录本该只由 run.ps1 写
GUARD_DIRS = ["work", os.path.join("out", "gerber")]

MIN_PY = (3, 9)


# --------------------------------------------------------------------------
class SuiteResult(object):
    def __init__(self, name, path):
        self.name = name
        self.path = path
        self.status = "PENDING"     # PASS / FAIL / SKIP
        self.count = 0              # 断言条数（SKIP 时为 1，表示「一条都没测到」）
        self.seconds = 0.0
        self.exit = None
        self.reason = ""            # SKIP 的原因 / FAIL 的首行错误
        self.output = ""            # 最后若干行，失败时给人看

    @property
    def ok(self):
        return self.status == "PASS"


def _env():
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"   # 不生成 __pycache__（零副作用的一部分）
    return env


def _module_missing(py, mods):
    """→ 缺失的模块名列表（空 = 都在）。"""
    if not mods:
        return []
    code = ("import importlib.util\n"
            "miss=[m for m in %r if importlib.util.find_spec(m) is None]\n"
            "print(','.join(miss))\n" % (mods,))
    p = subprocess.run([py, "-c", code], stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, text=True, env=_env(), timeout=120)
    if p.returncode != 0:
        return list(mods)
    return [m for m in p.stdout.strip().split(",") if m]


def _snapshot(dirs):
    """路径 → (size, mtime_ns)。只记文件，不读内容。"""
    snap = {}
    for d in dirs:
        root = os.path.join(REPO, d)
        if not os.path.isdir(root):
            continue
        for dirpath, _dirnames, filenames in os.walk(root):
            for fn in filenames:
                p = os.path.join(dirpath, fn)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                snap[p] = (st.st_size, st.st_mtime_ns)
    return snap


def _backup(snap, tmp):
    """把哨兵目录整体备到临时目录（只在有变化时用来还原）。"""
    if not snap:
        return None
    dst = os.path.join(tmp, "sentinel-backup")
    for p in snap:
        rel = os.path.relpath(p, REPO)
        target = os.path.join(dst, rel)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        try:
            shutil.copy2(p, target)
        except OSError:
            pass
    return dst


def _restore(snap, backup, changed):
    """把 changed 里的文件按备份还原（新增的删掉，改过的写回）。"""
    restored = []
    for p in changed:
        rel = os.path.relpath(p, REPO)
        if p not in snap:                       # 测试新加的文件
            try:
                os.remove(p)
                restored.append(rel + " (deleted)")
            except OSError:
                pass
            continue
        src = os.path.join(backup, rel) if backup else None
        if src and os.path.isfile(src):
            try:
                shutil.copy2(src, p)
                restored.append(rel + " (restored)")
            except OSError:
                pass
    return restored


def _extract_count(pattern, out):
    import re
    m = re.search(pattern, out)
    if not m:
        return 0
    try:
        return int(m.group(1))
    except (IndexError, ValueError):
        return 0


def _tail(text, n=14):
    lines = [ln for ln in text.replace("\r\n", "\n").split("\n")]
    return "\n".join(lines[-n:])


def run_suite(py, suite, missing_mods, eval_mode=False):
    name, rel, pattern, deps = suite
    r = SuiteResult(name, rel)
    path = os.path.join(REPO, rel)
    if eval_mode:
        args = [py, path, "--no-write"]
    else:
        args = [py, path]
    if not os.path.isfile(path):
        r.status = "SKIP"
        r.count = 1
        r.reason = "缺文件 %s" % rel
        return r
    need = deps.split(",") if deps else []
    lacking = [m for m in need if m in missing_mods]
    if lacking:
        r.status = "SKIP"
        r.count = 1
        r.reason = "缺依赖 %s（pip install numpy pillow）" % ", ".join(lacking)
        return r

    t0 = time.perf_counter()
    try:
        p = subprocess.run(args, cwd=REPO, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True,
                           encoding="utf-8", errors="replace",
                           env=_env(), timeout=900)
        out = p.stdout or ""
        code = p.returncode
    except subprocess.TimeoutExpired:
        out = ""
        code = -1
    r.seconds = time.perf_counter() - t0
    r.exit = code
    r.output = _tail(out)
    r.count = _extract_count(pattern, out)
    if code == 0:
        r.status = "PASS"
        if r.count == 0:
            # 通过但读不到条数：这条判据不能装成有读数
            r.status = "SKIP"
            r.reason = "suite 退出 0 但打印里没有可解析的断言数（%s）" % pattern
            r.count = 1
    else:
        r.status = "FAIL"
        if r.count == 0:
            r.count = 1
        first = ""
        for ln in out.replace("\r\n", "\n").split("\n"):
            s = ln.strip()
            if s and ("FAIL" in s.upper() or "ERROR" in s.upper()
                      or "Traceback" in s):
                first = s
                break
        r.reason = first or ("退出码 %s" % code)
    return r


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="pcb-art 全部测试，一条命令，退出码就是结论")
    ap.add_argument("--list", action="store_true", help="只列 suite")
    ap.add_argument("--only", default="",
                    help="逗号分隔的 suite 名")
    ap.add_argument("--include-eval", action="store_true",
                    help="额外跑 tests/eval_palette.py（评估工具，默认不跑）")
    ap.add_argument("--python", default=None,
                    help="指定解释器（默认 sys.executable）")
    ap.add_argument("--strict-side-effects", action="store_true",
                    help="work\\ / out\\gerber\\ 在测试期间被改 = 红项"
                         "（CI 用；本地共享工作区里有别人在跑全链时会误报）")
    ap.add_argument("--restore", action="store_true",
                    help="检测到 work\\ / out\\gerber\\ 被改就按跑前备份还原"
                         "（会覆盖并发全链的产物，别在别人跑流水线时用）")
    args = ap.parse_args(argv)

    if sys.version_info < MIN_PY:
        print("TESTS NOT-RUN 需要 Python >= %d.%d，当前 %s —— 没测到（这是环境问题，不是通过）"
              % (MIN_PY[0], MIN_PY[1], sys.version.split()[0]))
        return 2
    py = args.python or sys.executable

    suites = list(SUITES)
    if args.include_eval:
        suites.append(EVAL_SUITE)
    selected = [x.strip() for x in args.only.split(",") if x.strip()]
    if selected:
        known = {s[0] for s in suites}
        unknown = [x for x in selected if x not in known]
        if unknown:
            print("TESTS NOT-RUN 未知 suite：%s（可选：%s）"
                  % (", ".join(unknown), ", ".join(sorted(known))))
            return 2
        suites = [s for s in suites if s[0] in selected]

    if args.list:
        for name, rel, _p, deps in suites:
            print("%-12s %-32s deps=%s" % (name, rel, deps or "-"))
        return 0

    # 依赖一次性探测（每个 suite 单独探测太慢，而且答案一样）
    missing = _module_missing(py, ["numpy", "PIL"])

    print("pcb-art tests —— %d 个 suite，python %s"
          % (len(suites), sys.version.split()[0]))
    print("repo   : %s" % REPO)
    print("python : %s" % py)
    if missing:
        print("缺依赖: %s  → 需要它们的 suite 会计 SKIP（不算通过）"
              % ", ".join(missing))
    print("")

    tmp = tempfile.mkdtemp(prefix="pcbart-tests-")
    pre = _snapshot(GUARD_DIRS)
    backup = _backup(pre, tmp)
    results = []
    try:
        for suite in suites:
            r = run_suite(py, suite, missing, eval_mode=(suite[0] == "eval_palette"))
            results.append(r)
            flag = {"PASS": "PASS", "FAIL": "FAIL", "SKIP": "SKIP"}[r.status]
            print("%-4s %-12s %5d 条  %7.2fs  %s"
                  % (flag, r.name, r.count, r.seconds, r.path))
            if r.status != "PASS":
                print("       ↳ %s" % r.reason)
            if r.status == "FAIL" and r.output:
                for ln in r.output.split("\n"):
                    print("       | %s" % ln)
            sys.stdout.flush()
        post = _snapshot(GUARD_DIRS)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise

    # 副作用复检：work\ 与 out\gerber 只该由 run.ps1 写，测试不许碰。
    #
    # 为什么默认只**报**不**改**（--strict-side-effects 才升成红项）：
    # 这个目录是多 Agent 共用的工作区，随时可能有别人在跑全链（run.ps1）——
    # work\ 被写不是「测试有副作用」，是「旁边有个流水线在跑」。这时候把备份
    # 盖回去，会把别人刚算出来的产物毁掉。CI 的 runner 上没有并发写者，
    # 所以 CI 带 --strict-side-effects：在那里，「测试碰了 work\」一定为真。
    changed = sorted(set(pre) ^ set(post) | {p for p in pre
                                             if p in post and pre[p] != post[p]})
    side_effect = None
    if changed:
        names = ", ".join(os.path.relpath(p, REPO) for p in changed[:6])
        more = "" if len(changed) <= 6 else " …共 %d 个" % len(changed)
        restored = _restore(pre, backup, changed) if (args.restore and backup) else []
        side_effect = ("work\\ 或 out\\gerber\\ 在测试期间变了：%s%s"
                       % (names, more))
        if args.restore:
            side_effect += "；已从备份还原 %d/%d" % (len(restored), len(changed))
        else:
            side_effect += ("；未改动它们（可能是**别的进程在跑全链**，"
                            "要还原加 --restore，要判定为失败加 --strict-side-effects）")
    shutil.rmtree(tmp, ignore_errors=True)

    passed = [r for r in results if r.status == "PASS"]
    failed = [r for r in results if r.status == "FAIL"]
    skipped = [r for r in results if r.status == "SKIP"]
    total_asserts = sum(r.count for r in results if r.status == "PASS")
    wall = sum(r.seconds for r in results)

    print("")
    if side_effect:
        label = "[RED ]" if args.strict_side_effects else "[WARN]"
        print("%s side-effects  %s" % (label, side_effect))
    print("汇总  %d 组 / %d 组通过 / %d 组跳过 / %d 组失败  ·  断言 %d 条  ·  累计 %.2fs"
          % (len(results), len(passed), len(skipped), len(failed),
             total_asserts, wall))

    hard_side_effect = side_effect if args.strict_side_effects else None
    if failed or hard_side_effect:
        print("TESTS RED  %d 组 / %d 组通过%s%s"
              % (len(results), len(passed),
                 "  (SKIP %d)" % len(skipped) if skipped else "",
                 "  (side-effects)" if hard_side_effect else ""))
        if failed:
            print("失败：%s" % ", ".join(r.name for r in failed))
        return 1
    if skipped:
        # SKIP 不计入通过：没测到的东西不能报成绿的
        print("TESTS INCOMPLETE  %d 组 / %d 组通过 / %d 组跳过（跳过的不算通过）"
              % (len(results), len(passed), len(skipped)))
        for r in skipped:
            print("  跳过 %-12s %s" % (r.name, r.reason))
        return 3
    print("TESTS GREEN  %d 组 / %d 组通过  ·  断言 %d 条" % (len(results), len(passed),
                                                            total_asserts))
    return 0


if __name__ == "__main__":
    sys.exit(main())
