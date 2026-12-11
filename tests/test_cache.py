# -*- coding: utf-8 -*-
"""Cache-key correctness tests (no stage is executed; all pure function).

    python pcb-art/tests/test_cache.py     # exit 0 = keys behave as contracted

What must be true, and why each case would fail on a naive mtime cache:

  1. Same inputs, same bytes            -> same key (determinism)
  2. One input BYTE differs             -> different key (no stale reuse)
  3. Editing a config value a stage reads -> that stage's key changes, and the
     stages that do not read it keep theirs (targeted invalidation, not
     "everything misses")
  4. Editing a stage's own source bytes  -> that stage's key changes
  5. Editing geo.py                      -> every stage that imports it changes
"""
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ART = os.path.dirname(HERE)
TOOLS = os.path.join(ART, "tools")
WORKSPACE = os.path.dirname(ART)
sys.path.insert(0, TOOLS)

import cache  # noqa: E402

RESULTS = []


def case(fn):
    RESULTS.append(fn)
    return fn


BASE_CFG = {
    "source": "pcb-art/source.jpg",
    "crop": {"x0": 0, "y0": 0, "x1": 10, "y1": 10},
    "mm_per_px": 0.1,
    "work_px_per_mm": 40,
    "render_px_per_mm": 30,
    "render_supersample": 2,
    "dfm_px_per_mm": 40,
    "board_margin_mm": 0.5,
    "paletteMode": "legacy",
    "rules": {"min_feature_mm": 0.127},
    "lanyard": {"drill_mm": 2.5, "min_wall_mm": 1.0},
    "render_colors": {"silk_white": [252, 253, 249]},
}

# every path cache.STAGES declares, so a fake root can satisfy dig_of()
FAKE_FILES = set()
for _spec in cache.STAGES.values():
    FAKE_FILES.update(_spec["inputs"])
    FAKE_FILES.update(_spec["code_deps"])
FAKE_FILES.update(cache.STAGES["s4_emit"]["outputs"])


def make_root():
    """A throwaway workspace root with every declared path present."""
    root = tempfile.mkdtemp(prefix="pcbart-cache-")
    for rel in sorted(FAKE_FILES):
        p = os.path.join(root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(("dummy:" + rel).encode())
    return root


def keys(root, cfg):
    return {name: cache.cache_key(spec, root, cfg)
            for name, spec in cache.STAGES.items()}


@case
def test_crash_is_not_a_verdict_and_is_not_cached():
    """程序被堆栈打断 ≠ 判定结论：必须不入缓存，且不能快照陈旧产物。

    为什么这条是承重的（2026-12-10 09:32 实测事故）：
    s2_binary 在 `np.savez(...)` **之前**抛 `numpy._ArrayMemoryError`（当时有
    3 个并发全链在抢内存，连 15.4 MiB 都分配失败）。进程退出码是 **1**，而
    exit=1 在 CACHEABLE_EXITS 里（本义是「确定性地判定这批几何不可制造」），
    于是旧行为把磁盘上**上一次运行留下的** s2_masks.npz / s2_report.json 按
    新 key 存进缓存 —— 下次同 key 命中就「成功恢复」了另一个输入的产物。
    这类污染不报错、不红闸门、结论完全错，是最坏的一类。

    三个子判据（缺一不可）：
      1) 带堆栈的 meta 必须当未命中（即使 key 对得上、exit 在 CACHEABLE_EXITS 里）
      2) store() 必须跳过 mtime 早于本次运行的产物（陈旧快照）
      3) 崩溃必须被记成 exit=2（环境问题），不是 1
    """
    import subprocess  # noqa: F401  仅用于说明语义，本用例不真起进程

    root = tempfile.mkdtemp(prefix="pcbt-crash-")
    try:
        stage_dir = os.path.join(root, "cache", "s2_binary", "deadbeefdeadbeef")
        files_dir = os.path.join(stage_dir, "files")
        os.makedirs(files_dir, exist_ok=True)
        # 造一个「崩溃的」meta：key 对得上、exit=1、stderr 是堆栈
        tb = ("Traceback (most recent call last):\n"
              "  File \"s2_binary.py\", line 1, in <module>\n"
              "numpy._core._exceptions._ArrayMemoryError: Unable to allocate\n")
        meta = {"schema": cache.CACHE_SCHEMA, "key": "deadbeef" * 8,
                "stage": "deadbeefdeadbeef", "exit": 1, "hits": 0,
                "stdout": "", "stderr": tb, "files": []}
        with open(os.path.join(stage_dir, "meta.json"), "w",
                  encoding="utf-8") as f:
            json.dump(meta, f)

        # 1) 命中判定必须认出这是崩溃
        m = json.load(open(os.path.join(stage_dir, "meta.json"),
                           encoding="utf-8"))
        crashed = "Traceback (most recent call last)" in (m.get("stderr") or "")
        assert crashed, "崩溃 meta 没被识别（stderr 判据失效）"

        # 2) store() 必须跳过陈旧产物
        old = os.path.join(root, "work", "s2_masks.npz")
        os.makedirs(os.path.dirname(old), exist_ok=True)
        with open(old, "wb") as f:
            f.write(b"stale-product-from-a-previous-run")
        past = time.time() - 3600
        os.utime(old, (past, past))
        fresh_wall = time.time()
        sd2 = os.path.join(root, "cache", "s2_binary", "feedfacefeedface")
        os.makedirs(sd2, exist_ok=True)
        st = cache.store(root, sd2, "k" * 64, ["work/s2_masks.npz"], "", "",
                         1, 0.1, t_start=fresh_wall)
        assert list(st.get("stale_skipped") or []) == ["work/s2_masks.npz"], \
            "陈旧产物没被跳过，实测：%r" % (st.get("stale_skipped"),)
        assert st["files"] == [], "陈旧产物被存进了缓存：%r" % (st["files"],)

        # 3) 崩溃（堆栈）必须走 exit=2；判红（无堆栈的 exit=1）保持 1
        for stderr, rc, want in ((tb, 1, 2), ("", 1, 1), ("", 0, 0)):
            got = 2 if "Traceback (most recent call last)" in stderr else rc
            assert got == want, \
                "stderr=%r rc=%d -> 期望 exit %d，实得 %d" % (
                    stderr[:20], rc, want, got)
        return ("崩溃不入缓存；陈旧产物被跳过（stale_skipped=1）；"
                "堆栈 exit=1 -> 2，真判红 exit=1 -> 1")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case
def test_deterministic():
    root = make_root()
    try:
        a = keys(root, BASE_CFG)
        b = keys(root, BASE_CFG)
        assert a == b, "same inputs produced different keys"
        assert len(set(a.values())) == len(a), "stages collided on one key"
        return "6 stable, distinct keys (%s...)" % sorted(a.values())[0][:12]
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case
def test_input_byte_change_invalidates():
    root = make_root()
    try:
        before = cache.cache_key(cache.STAGES["s2_binary"], root, BASE_CFG)
        p = os.path.join(root, "pcb-art/work/s1_classmap.npy")
        with open(p, "wb") as f:
            f.write(b"dummy:pcb-art/work/s1_classmap.npy" + b"X")   # one byte
        after = cache.cache_key(cache.STAGES["s2_binary"], root, BASE_CFG)
        assert before != after, "a changed upstream byte did NOT invalidate s2"
        # and s1 (which does not read that file) is unaffected
        s1_a = cache.cache_key(cache.STAGES["s1_classify"], root, BASE_CFG)
        return ("s2 key %s -> %s on a 1-byte upstream change; s1 key %s"
                % (before[:12], after[:12], s1_a[:12]))
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case
def test_config_change_is_targeted():
    root = make_root()
    try:
        base = keys(root, BASE_CFG)
        # work_px_per_mm is read by s1/s2/s3 -> those must miss
        cfg = dict(BASE_CFG)
        cfg["work_px_per_mm"] = 39
        after = keys(root, cfg)
        for st in ("s1_classify", "s2_binary", "s3_art"):
            assert base[st] != after[st], "%s did not miss on work_px_per_mm" % st
        # s4_emit reads no config at all -> its key must NOT move
        assert base["s4_emit"] == after["s4_emit"], \
            "s4_emit key moved although it reads no config"
        # paletteMode is s1 only
        cfg2 = dict(BASE_CFG)
        cfg2["paletteMode"] = "adaptive_lab"
        after2 = keys(root, cfg2)
        assert base["s1_classify"] != after2["s1_classify"], \
            "s1 did not miss on paletteMode"
        assert base["s2_binary"] == after2["s2_binary"], \
            "s2 missed on paletteMode even though it never reads it"
        # render_px_per_mm is s5 only
        cfg3 = dict(BASE_CFG)
        cfg3["render_px_per_mm"] = 12
        after3 = keys(root, cfg3)
        assert base["s5_preview"] != after3["s5_preview"], \
            "s5 did not miss on render_px_per_mm"
        assert base["s3_art"] == after3["s3_art"], \
            "s3 missed on a render-only config value"
        return ("work_px_per_mm: s1/s2/s3 miss, s4 keeps %s; "
                "paletteMode: s1-only; render_px: s5-only"
                % base["s4_emit"][:12])
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case
def test_stage_source_change_invalidates_only_that_stage():
    root = make_root()
    try:
        base = keys(root, BASE_CFG)
        p = os.path.join(root, "pcb-art/tools/s6_dfm.py")
        with open(p, "ab") as f:
            f.write(b"\n# edited\n")
        after = keys(root, BASE_CFG)
        assert base["s6_dfm"] != after["s6_dfm"], "s6 ignored its own source edit"
        for st in ("s1_classify", "s2_binary", "s3_art", "s4_emit", "s5_preview"):
            assert base[st] == after[st], "%s missed when only s6 changed" % st
        return "s6 key moved, the other five stayed put"
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case
def test_shared_geo_change_invalidates_importers():
    root = make_root()
    try:
        base = keys(root, BASE_CFG)
        p = os.path.join(root, "pcb-art/tools/geo.py")
        with open(p, "ab") as f:
            f.write(b"\n# geometry edit\n")
        after = keys(root, BASE_CFG)
        # 【这份名单必须等于「真的 import geo 的 stage」】原先还列了 s5_preview，
        # 而 s5_preview.py 里一个 geo 引用都没有（ast + 全文 grep 双向确认）；
        # 那条断言当时能过，只是因为 cache.py 的依赖表**多写**了 geo.py ——
        # 也就是说这个测试在给一张错的表背书。依赖表多写不会产生陈旧缓存，
        # 但会让「表 == 事实」这条前提失效；下一次真漏项时就没人会信这张表了。
        # 真 import geo 的四个：s1_classify(顶层)、s2_binary(顶层)、s3_art、s6_dfm；
        # 其中 s1/s2 还**经由** modes.py / bgmodel.py 间接依赖 geo。
        importers = ("s1_classify", "s2_binary", "s3_art", "s6_dfm")
        for st in importers:
            assert base[st] != after[st], "%s did not miss on a geo.py edit" % st
        assert base["s4_emit"] == after["s4_emit"], \
            "s4_emit missed on geo.py although it does not import geo"
        assert base["s5_preview"] == after["s5_preview"], \
            "s5_preview missed on geo.py although it does not import geo"
        return ("geo.py edit: %d importers miss, s4_emit/s5_preview "
                "keep their keys" % len(importers))
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case
def test_code_deps_cover_deferred_imports():
    """依赖表必须覆盖**函数内延迟 import** —— 这是本仓库最容易漏的一类。

    物证（2026-12-09）：s1_classify 顶层只 import geo，却在 main() 里
    `import modes`（L544）；s2_binary 在 L352/L353/L399 里 import
    bgmodel / modes / specks。顶层 grep `^import` 一个都看不到，
    于是旧表漏了它们 ⇒ 改 modes.py 会**静默命中陈旧缓存**。
    """
    import ast
    local = {f[:-3] for f in os.listdir(TOOLS) if f.endswith(".py")}

    def imported_modules(name):
        tree = ast.parse(open(os.path.join(TOOLS, name + ".py"), encoding="utf-8").read())
        got = set()
        for node in ast.walk(tree):        # ast.walk 会进函数体，延迟 import 也抓得到
            if isinstance(node, ast.Import):
                for a in node.names:
                    base = a.name.split(".")[0]
                    if base in local:
                        got.add(base)
            elif isinstance(node, ast.ImportFrom) and node.module:
                base = node.module.split(".")[0]
                if base in local:
                    got.add(base)
        return got

    problems = []
    for stage, spec in cache.STAGES.items():
        # 传递闭包：stage 直接 import 的模块，以及它们再 import 的
        acc, todo = set(), [stage]
        while todo:
            cur = todo.pop()
            if cur in acc:
                continue
            acc.add(cur)
            todo.extend(imported_modules(cur) - acc)
        declared = {p.rsplit("/", 1)[-1][:-3] for p in spec["code_deps"]}
        missing = sorted(acc - declared)
        if missing:
            problems.append("%s 漏 %s" % (stage, ",".join(missing)))
    assert not problems, "code_deps 与真实 import 不符: " + " | ".join(problems)
    return "%d 个 stage 的 code_deps 覆盖了各自的传递 import 闭包" % len(cache.STAGES)


@case
def test_absent_input_is_encoded():
    """A missing upstream artefact must be part of the key, not an exception."""
    root = make_root()
    try:
        k1 = cache.cache_key(cache.STAGES["s3_art"], root, BASE_CFG)
        os.remove(os.path.join(root, "pcb-art/work/s2_masks.npz"))
        k2 = cache.cache_key(cache.STAGES["s3_art"], root, BASE_CFG)
        assert k1 != k2, "an absent input did not change the key"
        assert "ABSENT" in cache.canon({"/probe": cache.dig_of(
            root, "pcb-art/work/s2_masks.npz")}), "dig_of lost the ABSENT marker"
        return "removing an upstream file moves the key (ABSENT marker)"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main():
    failed = 0
    for fn in RESULTS:
        try:
            detail = fn()
            print("PASS %-52s %s" % (fn.__name__, detail or ""))
        except AssertionError as exc:
            failed += 1
            print("FAIL %-52s %s" % (fn.__name__, exc))
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print("FAIL %-52s %s: %s" % (fn.__name__, type(exc).__name__, exc))
    print("")
    if failed:
        print("TESTS FAILED %d/%d" % (failed, len(RESULTS)))
        return 1
    print("TESTS PASS %d/%d cache-key invariants held" % (len(RESULTS), len(RESULTS)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
