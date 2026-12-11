# -*- coding: utf-8 -*-
"""Content-addressed incremental cache for the pcb-art six-stage pipeline.

Why content addressing and not "is the output newer than the input": every
stage here is a deterministic pure function of (its source bytes + the part of
the config it actually reads + the bytes of its upstream artefacts).  Keying
on those bytes instead of on mtimes means

  * a stage that is re-run but produces identical bytes still hits downstream,
  * editing one config value invalidates exactly the stages that read it,
  * editing a stage invalidates that stage and anything importing it,
  * a stale cache can never be silently used: the key *is* the input.

Cache layout (relative to the workspace root, normally D:\\dsh\\ws):

    pcb-art/out/_cache/<stage>/<key[:16]>/
        meta.json                 key, input digest chain, outputs+hashes,
                                   duration, hit counter, replayable stdout
        files/<relative path>     verbatim copy of every output

Hit  -> restore the output bytes, replay the recorded stdout, print
        `CACHE=HIT <stage> key=<16>`, exit 0.  The stage process is NOT started.
Miss -> run the stage exactly as before (same argv, same cwd), snapshot every
        declared output into the cache, print `CACHE=MISS`/`CACHE=STORE`.

Nothing about the cold path changes: the stage is spawned as a subprocess with
the same interpreter and the same arguments run.ps1 used before, so a cold run
is byte-identical to the pre-cache pipeline by construction.

CLI
    python tools/cache.py run --stage s4_emit --root D:\\dsh\\ws \
        --config pcb-art/config.json [--no-cache] -- pcb-art/tools/s4_emit.py --config pcb-art/config.json
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time

CACHE_SCHEMA = 1
CACHE_DIR = os.path.join("pcb-art", "out", "_cache")

# Exit codes worth remembering.  0 = the stage succeeded; 1 = the stage ran to a
# deterministic "this geometry is not manufacturable" conclusion (s6 returns 1
# when a DFM gate is red).  Both are pure functions of the inputs, so replaying
# them is safe and keeps rebuild time flat.  2 is deliberately NOT cached: it
# means "environment problem" (missing file, unreadable layer), i.e. a property
# of this machine right now, not of the inputs -- caching it would freeze a
# transient failure forever.
CACHEABLE_EXITS = (0, 1)

# --------------------------------------------------------------------------
# Stage contract.  `inputs` are the upstream artefacts the stage reads,
# `outputs` everything it writes, `config_keys` the config subset it reads
# (dot path; whole sub-objects are included verbatim so a nested edit still
# invalidates), `code_deps` the source files whose bytes define the function.
# --------------------------------------------------------------------------
GERBER_OUT = [
    "pcb-art/out/gerber/art.gko", "pcb-art/out/gerber/art.gtl",
    "pcb-art/out/gerber/art.gbl", "pcb-art/out/gerber/art.gts",
    "pcb-art/out/gerber/art.gbs", "pcb-art/out/gerber/art.gto",
    "pcb-art/out/gerber/art.gbo", "pcb-art/out/gerber/art.gtp",
    "pcb-art/out/gerber/art.gbp", "pcb-art/out/gerber/art-npth.drl",
]

STAGES = {
    "s1_classify": {
        # 【延迟 import 是这里最容易漏的东西】s1_classify.py 顶层只 import geo，
        # 但它在 main() 里（约 L544）写了 `import modes` 才做自适应分色，
        # 而 modes.py 又 import bgmodel + geo。所以改 modes.py / bgmodel.py
        # 会让 s1 的**输出真的变**，而旧表只列了 geo ⇒ **静默命中陈旧缓存**。
        # 这类洞不报错、不红闸门，只给出上一次的结果 —— 由 tests/repo_check.py
        # 的 R6「code_deps 覆盖率」用 ast 解析真实 import 来钉住。
        "code_deps": ["pcb-art/tools/s1_classify.py", "pcb-art/tools/geo.py",
                      "pcb-art/tools/modes.py", "pcb-art/tools/bgmodel.py"],
        "inputs": [],
        "inputs_from_config": ["source"],
        "config_keys": ["crop", "mm_per_px", "work_px_per_mm", "paletteMode",
                        "palette", "adaptive", "source",
                        # 图类判别 / 细亮蓝降档：s1 读它们，改了必须让 s1 失效
                        "imageMode", "midblueThinDemote", "rules", "lineart"],
        "outputs": ["pcb-art/work/s1_classmap.npy",
                    "pcb-art/work/s1_classmap.png",
                    "pcb-art/work/s1_rgb.png",
                    "pcb-art/work/s1_meta.json"],
    },
    "s2_binary": {
        # 同上，且更隐蔽：s2 的 bgmodel / modes / specks 三个都是函数内延迟 import
        # （约 L352/L353/L399），顶层 grep `^import` 一个都看不到。
        # 【第二次漏，2026-12-10】按图类分派的三个模块同样是**函数内延迟 import**：
        # s2_binary 的接缝写的是 `__import__(_art_modname)`，模块名来自
        # {"lineart": "art_lineart", "flat": "art_flat", "halftone": "art_halftone"}
        # 这个 dict 字面量 —— 既不是 `import X` 也不是 `__import__("字面量")`，
        # 所以 ast 解析 import 闭包（R6）**解析不到**，顶层 grep 也看不到。
        # 不登记 ⇒ 改 art_lineart.py / art_halftone.py 后 s2 静默命中陈旧
        # s2_masks.npz / s2_report.json（图类语义变了、产物还是旧语义）。
        # 所以这里必须**显式列全**，不能指望 R6 兜底。
        # 三个模块都在 2026-12-10 落地（art_flat.py 10:46，art_lineart.py 11:05）。
        "code_deps": ["pcb-art/tools/s2_binary.py", "pcb-art/tools/geo.py",
                      "pcb-art/tools/modes.py", "pcb-art/tools/bgmodel.py",
                      "pcb-art/tools/specks.py",
                      "pcb-art/tools/art_lineart.py",
                      "pcb-art/tools/art_halftone.py",
                      "pcb-art/tools/art_flat.py",
                      # art_tonal.py 是**动态** __import__ 的（不是 ast.Import），
                      # 所以 R6 的 import 闭包看不见它，必须在此显式登记，
                      # 否则改抖动/脊线参数后 s2 会静默命中陈旧缓存。
                      "pcb-art/tools/art_tonal.py",
                      # art_padart.py 同理（padart 图类：沉金焊盘点阵 + 斜线段）。
                      # 它也是靠 s2 的 `_art_modname` 字典字面量动态 import 的，
                      # R6 解析不到 —— 不登记的话，改点径/pitch/斜线参数后 s2 会
                      # 静默命中陈旧 s2_masks.npz（产物一模一样但语义已变）。
                      "pcb-art/tools/art_padart.py"],
        "inputs": ["pcb-art/work/s1_classmap.npy",
                   "pcb-art/work/s1_meta.json"],
        "config_keys": ["work_px_per_mm", "board_margin_mm", "lanyard",
                        "rules", "dfm_px_per_mm",
                        # 剪影/碎片：s2 读它们，改了必须让 s2 失效
                        "imageMode", "specks", "lineart", "bgmodel",
                        # 连续调（art_tonal）参数。漏掉它 → 改 cell_mm/levels
                        # 后 s2 静默命中旧缓存，输出一模一样而**没有任何提示**。
                        # 实测（2026-12-10）：cell_mm 0.32 → 1.20 结果逐字节相同，
                        # 因为 key 里没有 tonal。这类漏项正是 R6 想防的，
                        # 但 R6 只看 import 闭包，看不见 config_keys 的遗漏。
                        "tonal",
                        # padart（焊盘点阵）参数：pitch / 点径 / 斜线段 / 适用性阈值
                        # 全在这个子对象里。漏掉它 = 改点径后静默命中旧缓存。
                        # ⚠ 代价已知且必须记账：**新增一个 config_key 会改变
                        # `cache_key()` 哈希的 subset**，所以本次改动会让所有配置的
                        # s2 缓存条目一次性失效（108 MB 共享缓存里那些 s2 键变成
                        # 不可达）。这不是 bug，是「key == 输入」的必然结果，
                        # 且只发生一次；实测读数见 out/PADART-REPORT.md §缓存。
                        "padart"],
        "outputs": ["pcb-art/work/s2_masks.npz",
                    "pcb-art/work/s2_report.json"],
    },
    "s3_art": {
        # gerber.py 也是 s3 的代码依赖：2026-12-09 起几何不能只靠 PIL 回读判宽
        # （PIL 填充与 gerber.rasterize 差半像素，会把 0.1118 mm 读成 0.050 mm），
        # s3 成品多边形改用与 s6 同一个光栅器复核 `to_mm` 角点 ⇒ s3 import gerber。
        # 漏掉这一行的后果不是报错，是**静默命中陈旧缓存**（改 gerber.py 后 s3 不失效）。
        "code_deps": ["pcb-art/tools/s3_art.py", "pcb-art/tools/geo.py",
                      "pcb-art/tools/gerber.py"],
        "inputs": ["pcb-art/work/s2_masks.npz",
                   "pcb-art/work/s2_report.json"],
        "config_keys": ["work_px_per_mm", "rules"],
        "outputs": ["pcb-art/work/s3_geo.json"],
    },
    "s4_emit": {
        "code_deps": ["pcb-art/tools/s4_emit.py", "pcb-art/tools/gerber.py"],
        "inputs": ["pcb-art/work/s3_geo.json"],
        "config_keys": [],
        "outputs": GERBER_OUT + ["pcb-art/out/Gerber.zip",
                                 "pcb-art/work/s4_emit.json"],
    },
    "s5_preview": {
        # gerber.py 是 s5 的代码依赖：s5 用 `gerber.rasterize` 从 Gerber 回读渲染
        # （见 s5_preview.py 的 `import gerber as gb`），渲染口径变了预览与 IoU 就变了。
        # 独立复核（2026-12-09）指出这里漏了一行：与 s3 那个洞同型，**潜伏型**——
        # 改 gerber.py 后 s5 会静默命中陈旧 preview，不报错、不红闸门。
        #
        # 【geo.py 已从本行移除】原表列了 geo.py，但 s5_preview.py 里**一个 geo 引用都没有**
        # （ast 解析 + 全文 grep 双向确认）。多列一个依赖不会产生陈旧缓存，只会让
        # 「改 geo 后 s5 白重跑一次」—— 但那让依赖表与事实不符，而下一次真漏项就没人信表了。
        # 依赖表的唯一价值是「表 == 事实」；一旦允许它多写，它就退化成猜测。
        "code_deps": ["pcb-art/tools/s5_preview.py", "pcb-art/tools/gerber.py"],
        "inputs": ["pcb-art/work/s3_geo.json",
                   "pcb-art/work/s2_masks.npz",
                   "pcb-art/work/s1_classmap.npy",
                   "pcb-art/work/s1_rgb.png"],
        "config_keys": ["render_px_per_mm", "render_supersample",
                        "render_colors"],
        "outputs": ["pcb-art/out/preview/render_front.png",
                    "pcb-art/out/preview/render_layers.png",
                    "pcb-art/out/preview/compare.png",
                    "pcb-art/out/preview/metrics.json"],
    },
    "s6_dfm": {
        "code_deps": ["pcb-art/tools/s6_dfm.py", "pcb-art/tools/geo.py",
                      "pcb-art/tools/gerber.py"],
        # s6 re-parses the emitted Gerbers, so they are inputs, not outputs.
        "inputs": ["pcb-art/work/s3_geo.json"] + GERBER_OUT,
        "config_keys": ["rules", "dfm_px_per_mm", "lanyard",
                        "board_margin_mm", "work_px_per_mm"],
        "outputs": ["pcb-art/work/s6_dfm.json"],
    },
}


# --------------------------------------------------------------------- utils
def norm(p):
    return p.replace("\\", "/")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)


def dig_of(root, rel):
    """Digest of one input file, or a marker when it does not exist (first run)."""
    p = os.path.join(root, rel)
    if not os.path.isfile(p):
        return "ABSENT"
    return sha256_file(p)


def get_path(cfg, dotted):
    cur = cfg
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return {"present": False}
        cur = cur[part]
    return {"present": True, "value": cur}


def cache_key(spec, root, cfg):
    h = hashlib.sha256()
    h.update(("pcb-art-cache-v%d\n" % CACHE_SCHEMA).encode())
    h.update(b"schema=" + canon({
        "inputs": spec["inputs"],
        "outputs": spec["outputs"],
        "config_keys": spec["config_keys"],
        "code_deps": spec["code_deps"],
    }).encode())
    for rel in spec["code_deps"]:
        h.update(b"\nCODE " + norm(rel).encode() + b"\x00"
                 + dig_of(root, rel).encode())
    subset = {k: get_path(cfg, k) for k in spec["config_keys"]}
    h.update(b"\nCFG " + canon(subset).encode())
    ins = list(spec["inputs"])
    for key in spec.get("inputs_from_config", []):
        ins.append(norm(str(cfg.get(key, ""))))
    for rel in ins:
        h.update(b"\nIN " + norm(rel).encode() + b"\x00"
                 + dig_of(root, rel).encode())
    return h.hexdigest()


def restore(root, stage_dir, meta):
    files = meta["files"]
    restored = 0
    for rec in files:
        src = os.path.join(stage_dir, "files", rec["rel"])
        dst = os.path.join(root, rec["rel"])
        if not os.path.isfile(src):
            return False, "cache file missing: " + rec["rel"]
        if sha256_file(src) != rec["sha256"]:
            return False, "cache file corrupt: " + rec["rel"]
        d = os.path.dirname(dst)
        if d:
            os.makedirs(d, exist_ok=True)
        if os.path.isfile(dst) and sha256_file(dst) == rec["sha256"]:
            restored += 1
            continue
        tmp = dst + ".cachetmp"
        shutil.copyfile(src, tmp)
        os.replace(tmp, dst)
        restored += 1
    return True, "%d file(s) restored" % restored


def store(root, stage_dir, key, outputs, stdout, stderr, code, dur, t_start=None):
    files = []
    stale = []
    for rel in outputs:
        p = os.path.join(root, rel)
        if not os.path.isfile(p):
            continue
        # 只快照**本次运行真的写出**的文件。
        #
        # 为什么必须有这一条（2026-12-10 09:32 实测事故）：s2_binary 在
        # `np.savez(...)` **之前**抛了 `numpy._ArrayMemoryError`，进程退出码是 1。
        # exit=1 在 CACHEABLE_EXITS 里（它的本义是「确定性地判定这批几何不可
        # 制造」），于是 cache.py 把磁盘上**上一次运行留下的** s2_masks.npz /
        # s2_report.json 按新 key 存进了缓存，meta 里 exit=1、stderr 是堆栈。
        # 下一次同 key 命中就会「成功恢复」另一个输入的产物 —— 这是最坏的一类
        # 缓存污染：不报错、不红闸门、结论完全错。
        if t_start is not None and os.path.getmtime(p) < t_start - 1.0:
            stale.append(norm(rel))
            continue
        dst = os.path.join(stage_dir, "files", rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.isfile(dst):
            os.remove(dst)
        shutil.copyfile(p, dst)
        files.append({"rel": norm(rel), "sha256": sha256_file(p),
                      "size": os.path.getsize(p)})
    meta = {
        "schema": CACHE_SCHEMA, "key": key, "stage": os.path.basename(stage_dir),
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "duration_s": round(dur, 3), "hits": 0, "exit": code,
        "stdout": stdout, "stderr": stderr,
        "outputs_declared": len(outputs), "files": files,
        "stale_skipped": stale,
    }
    with open(os.path.join(stage_dir, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2, sort_keys=True)
    return meta


def emit(text, stream=None):
    stream = stream or sys.stdout
    if text:
        stream.write(text)
        stream.flush()


# ----------------------------------------------------------------- pipeline
def run_stage(args):
    spec = STAGES[args.stage]
    root = os.path.abspath(args.root)
    cfg_path = os.path.join(root, args.config)
    cfg = json.load(open(cfg_path, "r", encoding="utf-8"))
    key = cache_key(spec, root, cfg)
    k16 = key[:16]
    stage_dir = os.path.join(root, CACHE_DIR, args.stage, k16)

    if not args.no_cache:
        mp = os.path.join(stage_dir, "meta.json")
        if os.path.isfile(mp):
            try:
                meta = json.load(open(mp, "r", encoding="utf-8"))
            except Exception:  # noqa: BLE001 - unreadable meta == miss
                meta = None
            # 堆栈崩溃的 meta 一律当未命中：它记的是「这台机器当时没扛住」，
            # 不是「这批几何不可制造」。这一条同时会让历史上已被污染的条目
            # （例如 2026-12-10 那次 MemoryError 存进去的）自动失效。
            _crashed = "Traceback (most recent call last)" in (meta.get("stderr") or "") if meta else False
            if (meta and meta.get("key") == key and not _crashed
                    and int(meta.get("exit", -1)) in CACHEABLE_EXITS):
                ok, msg = restore(root, stage_dir, meta)
                if ok:
                    emit(meta.get("stdout", ""))
                    meta["hits"] = int(meta.get("hits", 0)) + 1
                    meta["last_hit_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
                    try:
                        with open(mp, "w", encoding="utf-8") as f:
                            json.dump(meta, f, ensure_ascii=False, indent=2,
                                      sort_keys=True)
                    except Exception:  # noqa: BLE001 - hit counter is advisory
                        pass
                    print("CACHE=HIT %s key=%s %s exit=%d (hits=%d)"
                          % (args.stage, k16, msg, int(meta.get("exit", 0)),
                             meta["hits"]))
                    print("STAGE_TIME=%s sec=%.3f cached=1"
                          % (args.stage, float(meta.get("duration_s", 0.0))))
                    return int(meta.get("exit", 0))

    argv = [sys.executable] + list(args.stage_argv)
    t0 = time.perf_counter()
    t_wall = time.time()
    proc = subprocess.run(argv, cwd=root, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True,
                          encoding="utf-8", errors="replace")
    dur = time.perf_counter() - t0
    emit(proc.stdout)
    emit(proc.stderr, sys.stderr)

    # 退出码 1 是「确定性地判定这批几何不可制造」，那是**结论**；
    # 而程序被未捕获异常打断（堆栈）是**环境问题**，不是结论 —— 必须走 exit 2
    # 且永不入缓存，否则会把「这台机器此刻内存不够」冻成永久结论。
    #
    # 实测事故（2026-12-10 09:32）：s2_binary 在 np.savez 之前抛
    # numpy._ArrayMemoryError（只要 15.4 MiB 也分配失败，当时有 3 个并发全链
    # 在抢内存）。退出码 1 ⇒ 被当成判红结论并入库。见 store() 里 stale 那一段。
    _tb = "Traceback (most recent call last)" in (proc.stderr or "")
    code = 2 if _tb else proc.returncode
    if _tb:
        print("CACHE=SKIP %s key=%s 程序异常退出（堆栈 ≠ 判定结论），"
              "按环境问题记 exit=2，不入缓存" % (args.stage, k16),
              file=sys.stderr)

    if code in CACHEABLE_EXITS and not args.no_cache:
        os.makedirs(stage_dir, exist_ok=True)
        meta = store(root, stage_dir, key, spec["outputs"], proc.stdout,
                     proc.stderr, code, dur, t_start=t_wall)
        _st = meta.get("stale_skipped") or []
        print("CACHE=MISS %s key=%s cold_run=%.3fs stored=%d file(s)%s"
              % (args.stage, k16, dur, len(meta["files"]),
                 ("（跳过 %d 个陈旧产物）" % len(_st)) if _st else ""))
    print("STAGE_TIME=%s sec=%.3f cached=0 exit=%d"
          % (args.stage, dur, code))
    return code


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--stage", required=True, choices=sorted(STAGES))
    r.add_argument("--root", required=True)
    r.add_argument("--config", required=True)
    r.add_argument("--no-cache", action="store_true")
    r.add_argument("stage_argv", nargs=argparse.REMAINDER)
    args = ap.parse_args()
    if args.cmd != "run":
        return 2
    argv = list(args.stage_argv)
    if argv and argv[0] == "--":
        argv = argv[1:]
    if not argv:
        print("cache.py: no stage command after '--'", file=sys.stderr)
        return 2
    args.stage_argv = argv
    return run_stage(args)


if __name__ == "__main__":
    sys.exit(main())
