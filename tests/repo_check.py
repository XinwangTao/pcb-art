#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/repo_check.py — 「这个仓库能不能被别人干净 clone 并跑起来」的闸门.

它不是测试套件（那是 tests/run_tests.ps1 / tests/run_tests.py），而是**仓库自身**
的守卫：测试全绿但仓库里躺着 40 MB 的 .npy、一个 6 MB 的 compare.png、或者
tools/cache.py 的 code_deps 漏了一个 import，别人 clone 下来仍然会踩坑。

判据（每一条都有反证，见 `--selftest`）：

  R1 large-files      将被跟踪的文件里，单文件 > 5 MiB 就红。
                      依据：GitHub 单文件 100 MiB 是硬限（超了直接拒绝推送），
                      而 5 MiB 是 clone 体验的分界线 —— 超过它就不是「源码仓库」，
                      是「用 git 传文件」。红了只有两条路：该进 .gitignore
                      （可重算的中间产物 / 一次性证据），或者该拆（真资产分卷、
                      降分辨率、换二进制格式）。1–5 MiB 的文件列成观察项。

  R2 junk-paths       __pycache__/ *.pyc work/ out/_cache/ out/_probe/
                      out/_bak-*/ config.json.bak-* .git/ 一旦出现在**待跟踪清单**
                      里就红。判据来自 .gitignore 的实际效果：有 git 时问 git
                      （`ls-files --cached --others --exclude-standard`，这正是
                      `git add .` 会加进去的集合），没 git 时用一个内置的
                      .gitignore 模拟器走目录。所以「文件在磁盘上」不算红，
                      「会被提交」才算红。

  R3 secrets          文本文件里出现 GitHub token / OpenAI key / AWS AKID /
                      私钥块 / 口令字面赋值就红。示例行（docs、tests 里那种
                      `token = "…"` 文档）用行内 `EXAMPLE-OK` 豁免，报告里数出来。

  R4 required-files   README.md、LICENSE、run.ps1、tools/s1..s6（六段）、
                      tests/run_tests.ps1、config.json、source.jpg，缺一个就红。

  R5 corpus           tests/corpus/ 下 4 张语料图 + make_corpus.py；且
                      01-source.jpg 与根 source.jpg 的 sha256 必须相同
                      （它是逐字节副本，不是另一张图）。顺带查图片magic。

  R6 code-deps        tools/cache.py 的 STAGES[*].code_deps 是否覆盖每个 stage
                      主脚本的**实际 import 闭包**（ast 解析、含传递依赖）。
                      漏一项的后果不是报错，是**静默命中陈旧缓存**：改了这个文件
                      但缓存的 key 没变，于是拿旧产物当新结论。s3 漏 gerber.py、
                      s5 漏 gerber.py 都真发生过（见 cache.py 里的注释）。
                      这是本闸门最有价值的一条。

用法：
  python tests/repo_check.py                 # 查当前仓库
  python tests/repo_check.py --repo <path>   # 查指定目录
  python tests/repo_check.py --selftest      # 造坏样本，证明每条检查真的会红

退出码（这是**结论**，不是异常）：
  0 = 全绿；1 = 有红项；2 = 环境问题（python 太老、仓库目录不存在、闸门自己崩了）。

纯标准库。不联网、不写仓库、只读。
"""
import argparse
import ast
import hashlib
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import traceback

# --------------------------------------------------------------------------
# 判据常量
# --------------------------------------------------------------------------
LARGE_FILE_LIMIT = 5 * 1024 * 1024          # 5 MiB —— clone 体验阈值
LARGE_FILE_NOTE = 1 * 1024 * 1024           # 1 MiB —— 观察项
SCAN_LIMIT = 8 * 1024 * 1024                # 超过这个尺寸的文本文件不进去扫（R1 已经红）

STAGE_SCRIPTS = [
    "tools/s1_classify.py",
    "tools/s2_binary.py",
    "tools/s3_art.py",
    "tools/s4_emit.py",
    "tools/s5_preview.py",
    "tools/s6_dfm.py",
]
REQUIRED_FILES = (
    ["README.md", "LICENSE", "run.ps1", "tests/run_tests.ps1",
     "config.json", "source.jpg"]
    + STAGE_SCRIPTS
)

CORPUS_DIR = "tests/corpus"
CORPUS_IMAGES = ["01-source.jpg", "02-lineart.png",
                 "03-saturated.png", "04-halftone.png"]
CORPUS_EXTRA = ["make_corpus.py"]

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPG_MAGIC = b"\xff\xd8\xff"

# 本闸门所在这棵树（tests/ 的父目录）。用绝对路径，不依赖 cwd ——
# --selftest 要拿真仓库的 run.ps1 当样本，靠 cwd 猜会拿到别的树。
REAL_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# --------------------------------------------------------------------------
# 结果收集
# --------------------------------------------------------------------------
class Check(object):
    """一条判据的结果：有红项 = 红，没有 = 绿。"""

    def __init__(self, cid, title):
        self.cid = cid
        self.title = title
        self.reds = []          # 红项（字符串，逐条进报告）
        self.notes = []         # 读数/证据（绿的时候也要有，才不是空口 PASS）

    def red(self, msg):
        self.reds.append(msg)

    def note(self, msg):
        self.notes.append(msg)

    @property
    def ok(self):
        return not self.reds


# --------------------------------------------------------------------------
# 待跟踪清单：优先问 git，没 git 就用内置的 .gitignore 模拟器
# --------------------------------------------------------------------------
def _git(args, cwd):
    """只读地跑 git；不存在 / 不是仓库 / 超时都返回非 0，绝不写。"""
    try:
        p = subprocess.run(["git"] + args, cwd=cwd, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=60)
        return p.returncode, p.stdout, p.stderr
    except (OSError, subprocess.SubprocessError):
        return 127, b"", b""


def _glob_to_regex(pat):
    """gitignore 的 glob → 正则。支持 * ? ** [...]（含 [!...]）。"""
    out = []
    i = 0
    n = len(pat)
    while i < n:
        c = pat[i]
        if c == "*":
            if i + 1 < n and pat[i + 1] == "*":
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        elif c == "[":
            j = i + 1
            if j < n and pat[j] in "!^":
                j += 1
            if j < n and pat[j] == "]":
                j += 1
            while j < n and pat[j] != "]":
                j += 1
            if j >= n:                      # 没有闭合的 [，当普通字符
                out.append(re.escape(c))
            else:
                body = pat[i + 1:j]
                if body.startswith("!"):
                    body = "^" + body[1:]
                out.append("[" + body.replace("\\", "\\\\") + "]")
                i = j
        else:
            out.append(re.escape(c))
        i += 1
    return re.compile("".join(out))


class IgnoreRule(object):
    """一行 .gitignore。anchored / dir_only / negated 是 git 的三个语义位。"""

    __slots__ = ("anchored", "dir_only", "negated", "pattern", "rx")

    def __init__(self, pattern, anchored, dir_only, negated):
        self.pattern = pattern
        self.anchored = anchored
        self.dir_only = dir_only
        self.negated = negated
        self.rx = _glob_to_regex(pattern)

    def _path_matches(self, rel):
        """rel 这条路径（文件或目录）本身是否命中。"""
        if self.anchored:
            return self.rx.fullmatch(rel) is not None
        return self.rx.fullmatch(rel.rsplit("/", 1)[-1]) is not None

    def matches(self, rel):
        """文件 rel 是否被本规则忽略（含「父目录命中 → 内容全忽略」）。"""
        parts = rel.split("/")
        # 父目录链：一个目录被忽略，它下面的东西就都被忽略
        for i in range(1, len(parts)):
            if self._path_matches("/".join(parts[:i])):
                return True
        if self.dir_only:
            return False                    # 只匹配目录的规则不能命中文件本身
        return self._path_matches(rel)


def parse_gitignore_line(raw):
    """一行 → IgnoreRule / None。只实现这个仓库用得到的子集，够用且可验证。"""
    line = raw.rstrip("\r\n")
    if not line.strip() or line.lstrip().startswith("#"):
        return None
    # 行尾未转义的空格在 git 里会被吃掉；这里简化：只在转义时保留
    line = line.rstrip()
    if not line:
        return None
    negated = False
    if line.startswith("!"):
        negated = True
        line = line[1:]
    elif line.startswith("\\!"):
        line = line[1:]
    if not line:
        return None
    dir_only = line.endswith("/")
    if dir_only:
        line = line.rstrip("/")
    anchored = line.startswith("/")
    if anchored:
        line = line.lstrip("/")
    if not line:
        return None
    if "/" in line:                        # 中间带斜杠 → 相对 .gitignore 所在目录锚定
        anchored = True
    return IgnoreRule(line, anchored, dir_only, negated)


def load_ignore_rules(repo):
    rules = []
    path = os.path.join(repo, ".gitignore")
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for raw in f:
                r = parse_gitignore_line(raw)
                if r is not None:
                    rules.append(r)
    return rules


def is_ignored(rel, rules):
    """后出现的规则覆盖先出现的（git 语义：last match wins）。"""
    ignored = False
    for r in rules:
        if r.matches(rel):
            ignored = not r.negated
    return ignored


def walk_candidates(repo):
    """遍历整个仓库，套 .gitignore 模拟；返回 [(rel, is_dir)] 里的文件 rel 列表。"""
    rules = load_ignore_rules(repo)
    out = []
    for dirpath, dirnames, filenames in os.walk(repo):
        rel_dir = os.path.relpath(dirpath, repo)
        rel_dir = "" if rel_dir == "." else rel_dir.replace("\\", "/")
        # .git 永远不参与（版本库元数据不是内容）
        dirnames[:] = sorted(d for d in dirnames
                             if d != ".git"
                             and not is_ignored((rel_dir + "/" + d).lstrip("/"), rules))
        for fn in sorted(filenames):
            rel = (rel_dir + "/" + fn).lstrip("/")
            if not is_ignored(rel, rules):
                out.append(rel)
    return out


def candidate_files(repo):
    """→ (files, method, notes)。files 是 posix rel 路径，已排序。"""
    notes = []
    method = None
    files = []
    rc, out, _ = _git(["rev-parse", "--is-inside-work-tree"], repo)
    toplevel = None
    if rc == 0 and out.strip() == b"true":
        rc2, out2, _ = _git(["rev-parse", "--show-toplevel"], repo)
        if rc2 == 0:
            toplevel = out2.decode("utf-8", "replace").strip()
    if toplevel:
        rc3, out3, err3 = _git(
            ["ls-files", "-z", "--cached", "--others", "--exclude-standard"], repo)
        if rc3 == 0:
            entries = [e for e in out3.decode("utf-8", "replace").split("\0") if e]
            repo_real = os.path.realpath(repo)
            top_real = os.path.realpath(toplevel)
            prefix = None
            if repo_real != top_real:
                rel = os.path.relpath(repo_real, top_real).replace("\\", "/")
                if rel.startswith(".."):
                    notes.append("注意：%s 不在 git 顶层 %s 之内，改用目录遍历"
                                 % (repo, toplevel))
                    toplevel = None
                else:
                    prefix = rel + "/"
            if toplevel:
                for e in entries:
                    e = e.replace("\\", "/")
                    if prefix is None:
                        files.append(e)
                    elif e.startswith(prefix):
                        files.append(e[len(prefix):])
                method = ("git ls-files --cached --others --exclude-standard "
                          "（= `git add .` 会加进去的集合，.gitignore 由 git 判定）")
                notes.append("git 顶层：%s" % toplevel)
    if method is None:
        files = walk_candidates(repo)
        method = ("目录遍历 + 内置 .gitignore 模拟器"
                  "（git 不可用或不是工作树；语义按本文件 parse_gitignore_line）")
        notes.append("模拟器只支持本仓库 .gitignore 用到的子集："
                     "anchored / dir-only / negation / * ? ** [...]")
    return sorted(set(files)), method, notes


# --------------------------------------------------------------------------
# R1 大文件
# --------------------------------------------------------------------------
def check_large_files(repo, files, c):
    biggest = (0, None)
    for rel in files:
        p = os.path.join(repo, rel)
        try:
            size = os.path.getsize(p)
        except OSError:
            continue
        if size > biggest[0]:
            biggest = (size, rel)
        if size > LARGE_FILE_LIMIT:
            c.red("%s  %.2f MiB > %.0f MiB —— 该进 .gitignore（可重算的中间产物/"
                  "一次性证据）还是该拆（真资产：分卷 / 降分辨率 / 换二进制格式）？"
                  % (rel, size / 1048576.0, LARGE_FILE_LIMIT / 1048576.0))
        elif size >= LARGE_FILE_NOTE:
            c.note("观察项 %s  %.2f MiB（1–5 MiB，不入红但值得问一句「它必须有吗」）"
                   % (rel, size / 1048576.0))
    if biggest[1] is None:
        c.red("待跟踪清单是空的：仓库里没有任何文件？")
    else:
        c.note("最大待跟踪文件 %.2f MiB（%s）；阈值 %.0f MiB；GitHub 硬限 100 MiB"
               % (biggest[0] / 1048576.0, biggest[1],
                  LARGE_FILE_LIMIT / 1048576.0))


# --------------------------------------------------------------------------
# R2 不该入库的路径
# --------------------------------------------------------------------------
# (id, 人话, 判定函数(rel posix))
JUNK_RULES = [
    ("pycache", "__pycache__/ 编译缓存",
     lambda r: "__pycache__" in r.split("/")),
    ("pyc", "*.pyc / *.pyo 字节码",
     lambda r: r.endswith(".pyc") or r.endswith(".pyo")),
    ("work", "work/ 六段中间产物（可重算，最大一份 53 MB）",
     lambda r: r == "work" or r.startswith("work/")),
    ("cache", "out/_cache/ 内容寻址缓存（换机器必 miss）",
     lambda r: r.startswith("out/_cache/")),
    ("probe", "out/_probe/ 探针与一次性分析",
     lambda r: r.startswith("out/_probe/")),
    ("bak-dir", "out/_bak-*/ 旧版备份目录",
     lambda r: re.match(r"^out/_bak-[^/]+/", r) is not None),
    ("cfg-bak", "config.json.bak-* 历史调参备份",
     lambda r: r.rsplit("/", 1)[-1].startswith("config.json.bak-")),
    ("dot-git", ".git/ 版本库元数据",
     lambda r: ".git" in r.split("/")),
]


def check_junk_paths(files, c):
    hits = {}
    for rel in files:
        for jid, desc, fn in JUNK_RULES:
            if fn(rel):
                hits.setdefault((jid, desc), []).append(rel)
                break
    for (jid, desc), paths in sorted(hits.items()):
        shown = paths[:8]
        more = "" if len(paths) <= 8 else " …共 %d 个" % len(paths)
        c.red("%s —— %s 会被提交：%s%s"
              % (jid, desc, ", ".join(shown), more))
    if not hits:
        c.note("待跟踪清单里没有 __pycache__/*.pyc/work/out/_cache/out/_probe/"
               "out/_bak-*/config.json.bak-*/.git（.gitignore 正在生效）")


# --------------------------------------------------------------------------
# R3 密钥扫描
# --------------------------------------------------------------------------
# 模式本身用字符串拼接写，避免这个文件自己命中自己（否则闸门一跑就先红自己）。
SECRET_PATTERNS = [
    ("github-pat", "GitHub 经典 PAT",
     re.compile("gh" "p_" r"[A-Za-z0-9]{20,}")),
    ("github-fine", "GitHub fine-grained PAT",
     re.compile("github_" "pat_" r"[A-Za-z0-9_]{20,}")),
    ("openai-key", "sk- 开头的 API key",
     re.compile(r"\bsk" "-[A-Za-z0-9]{16,}")),
    ("aws-akid", "AWS Access Key ID",
     re.compile(r"\bAK" r"IA[0-9A-Z]{16}\b")),
    ("private-key", "PEM 私钥块",
     re.compile(r"-----BEGIN [A-Z0-9 ]*" "PRIVATE KEY-----")),
    ("password-assign", "口令字面赋值（password 后跟等号）",
     re.compile(r"(?i)\bpass" r"word\s*=")),
]
EXAMPLE_MARK = "EXAMPLE-OK"


def _looks_binary(path):
    try:
        with open(path, "rb") as f:
            head = f.read(8192)
    except OSError:
        return True
    return b"\0" in head


def _mask(s, keep=4):
    s = s.strip()
    if len(s) <= keep:
        return "*" * len(s)
    return s[:keep] + "…" + "*" * min(8, max(1, len(s) - keep))


def check_secrets(repo, files, c):
    scanned = 0
    exempt = 0
    skipped_binary = 0
    skipped_big = 0
    hits = []
    for rel in files:
        p = os.path.join(repo, rel)
        try:
            if os.path.getsize(p) > SCAN_LIMIT:
                skipped_big += 1
                continue
        except OSError:
            continue
        if _looks_binary(p):
            skipped_binary += 1
            continue
        scanned += 1
        try:
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                for lineno, line in enumerate(f, 1):
                    for pid, desc, rx in SECRET_PATTERNS:
                        m = rx.search(line)
                        if not m:
                            continue
                        if EXAMPLE_MARK in line:
                            exempt += 1
                            continue
                        hits.append("%s:%d  [%s %s]  %s"
                                    % (rel, lineno, pid, desc,
                                       _mask(line.strip(), 24)))
                        break
        except OSError:
            continue
    for h in hits[:40]:
        c.red(h)
    if len(hits) > 40:
        c.red("…还有 %d 处未列出" % (len(hits) - 40))
    if not hits:
        c.note("扫了 %d 个文本文件（跳过 %d 个二进制、%d 个 >%.0f MiB），"
               "0 处命中；EXAMPLE-OK 豁免 %d 行"
               % (scanned, skipped_binary, skipped_big,
                  SCAN_LIMIT / 1048576.0, exempt))
    else:
        c.note("EXAMPLE-OK 豁免 %d 行；命中 %d 处" % (exempt, len(hits)))


# --------------------------------------------------------------------------
# R4 必需文件
# --------------------------------------------------------------------------
def check_required_files(repo, c):
    missing = [rel for rel in REQUIRED_FILES
               if not os.path.isfile(os.path.join(repo, rel))]
    for rel in missing:
        extra = ""
        if rel == "README.md":
            extra = "（clone 下来第一眼看到的东西）"
        elif rel == "LICENSE":
            extra = "（没有许可证 = 法律上不可用）"
        elif rel == "source.jpg":
            extra = "（全仓库唯一的输入；没有它六段都跑不了）"
        elif rel.startswith("tools/s"):
            extra = "（六段流水线的一段）"
        c.red("缺 %s%s" % (rel, extra))
    if not missing:
        c.note("%d 个必需文件齐全（README/LICENSE/run.ps1/六段/"
               "run_tests.ps1/config.json/source.jpg）" % len(REQUIRED_FILES))


# --------------------------------------------------------------------------
# R5 语料完整性
# --------------------------------------------------------------------------
def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _magic_ok(path, want):
    try:
        with open(path, "rb") as f:
            return f.read(len(want)) == want
    except OSError:
        return False


def check_corpus(repo, c):
    cdir = os.path.join(repo, CORPUS_DIR)
    if not os.path.isdir(cdir):
        c.red("缺目录 %s（语料是分类器唯一的「第二张图」证据）" % CORPUS_DIR)
        return
    for name in CORPUS_IMAGES:
        p = os.path.join(cdir, name)
        if not os.path.isfile(p):
            c.red("缺 %s/%s" % (CORPUS_DIR, name))
        elif os.path.getsize(p) < 1024:
            c.red("%s/%s 只有 %d 字节，语料是坏的"
                  % (CORPUS_DIR, name, os.path.getsize(p)))
    for name in CORPUS_EXTRA:
        if not os.path.isfile(os.path.join(cdir, name)):
            c.red("缺 %s/%s（语料无法重新生成）" % (CORPUS_DIR, name))
    for name in CORPUS_IMAGES:
        p = os.path.join(cdir, name)
        if not os.path.isfile(p):
            continue
        want = PNG_MAGIC if name.endswith(".png") else JPG_MAGIC
        if not _magic_ok(p, want):
            c.red("%s/%s 的 magic 不是 %s —— 扩展名和内容对不上"
                  % (CORPUS_DIR, name, "PNG" if name.endswith(".png") else "JPEG"))
    a = os.path.join(repo, "source.jpg")
    b = os.path.join(cdir, "01-source.jpg")
    if os.path.isfile(a) and os.path.isfile(b):
        ha, hb = _sha256(a), _sha256(b)
        if ha != hb:
            c.red("01-source.jpg 不是 source.jpg 的逐字节副本："
                  "sha256 %s vs %s（差 %d 字节）—— 副本漂移会让「同一输入」这句承诺失效"
                  % (ha[:16], hb[:16],
                     os.path.getsize(a) - os.path.getsize(b)))
        else:
            c.note("01-source.jpg == source.jpg（sha256 %s…，%d 字节）"
                   % (ha[:16], os.path.getsize(a)))
    if not c.reds:
        c.note("语料齐全：%d 张图 + make_corpus.py" % len(CORPUS_IMAGES))


# --------------------------------------------------------------------------
# R6 code_deps 覆盖率（本闸门最有价值的一条）
# --------------------------------------------------------------------------
def _tool_modules(repo):
    """tools/*.py → {模块名: 绝对路径}。"""
    tools = os.path.join(repo, "tools")
    out = {}
    if not os.path.isdir(tools):
        return out
    for fn in sorted(os.listdir(tools)):
        if fn.endswith(".py"):
            out[fn[:-3]] = os.path.join(tools, fn)
    return out


def _local_imports(path, local_names):
    """ast 解析一个模块，返回它 import 的**本地** tools 模块名集合。"""
    with open(path, "rb") as f:
        src = f.read()
    tree = ast.parse(src, filename=path)
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in local_names:
                    found.add(root)
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                continue                    # 相对导入不指向 tools 顶层
            if not node.module:
                continue
            root = node.module.split(".")[0]
            if root in local_names:
                found.add(root)
    return found


def _load_stages(repo, c):
    """导入 tools/cache.py 拿 STAGES。只 import 一次，模块级无副作用。"""
    path = os.path.join(repo, "tools", "cache.py")
    if not os.path.isfile(path):
        c.red("缺 tools/cache.py：没有 stage 契约，缓存无法判定")
        return None
    try:
        spec = importlib.util.spec_from_file_location("_repo_check_cache_probe", path)
        if spec is None or spec.loader is None:
            c.red("tools/cache.py 无法作为模块加载（spec 为空）")
            return None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    except Exception as exc:                # noqa: BLE001 - 闸门不能因为被检对象崩掉就静默
        c.red("tools/cache.py 无法导入（%s: %s）—— 缓存契约读不到，"
              "这条检查等于没跑" % (type(exc).__name__, exc))
        return None
    stages = getattr(mod, "STAGES", None)
    if not isinstance(stages, dict) or not stages:
        c.red("tools/cache.py 里没有 STAGES 字典")
        return None
    return stages


def _resolve_in_repo(repo, rel):
    """code_deps 里的路径是相对**工作区根**（cache.py 的 --root）写的，例如
    'pcb-art/tools/geo.py'。仓库被 clone 成别的目录名时前缀也要跟着换，所以
    先按原样试，再去掉「仓库目录名/」和契约前缀「pcb-art/」试。

    返回 (绝对路径或 None, 归一化后的仓库内 posix 路径或 None)。
    """
    norm = rel.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.lstrip("/")
    tries = [norm]
    repo_name = os.path.basename(os.path.normpath(repo))
    if repo_name and norm.startswith(repo_name + "/"):
        tries.append(norm[len(repo_name) + 1:])
    if norm.startswith("pcb-art/"):
        tries.append(norm[len("pcb-art/"):])
    for sub in tries:
        p = os.path.join(repo, sub.replace("/", os.sep))
        if os.path.isfile(p):
            return p, sub
    return None, None


def check_code_deps(repo, c):
    stages = _load_stages(repo, c)
    if stages is None:
        return
    local = _tool_modules(repo)
    local_names = set(local)
    normalized = []
    imports_of = {}
    for name, path in local.items():
        try:
            imports_of[name] = _local_imports(path, local_names)
        except (SyntaxError, OSError) as exc:
            imports_of[name] = set()
            # 主脚本解析失败是致命的（它就是要被缓存的东西），其它模块降级为红
            c.red("tools/%s.py 解析失败（%s）—— 无法确认它的依赖"
                  % (name, exc))
    covered_stages = 0
    for stage in sorted(stages):
        spec = stages[stage] or {}
        deps = spec.get("code_deps")
        if not isinstance(deps, list) or not deps:
            c.red("%s: code_deps 缺失或为空 —— 改任何工具都不会让这个 stage 失效"
                  % stage)
            continue
        dep_mods = set()
        bad_path = False
        for rel in deps:
            path, sub = _resolve_in_repo(repo, rel)
            if path is None:
                c.red("%s: code_deps 指向不存在的文件 %s（digest 会永久是 ABSENT，"
                      "改这个文件永远不失效）" % (stage, rel))
                bad_path = True
                continue
            if sub != rel.replace("\\", "/"):
                normalized.append("%s → %s" % (rel, sub))
            if sub.startswith("tools/") and sub.endswith(".py"):
                dep_mods.add(sub[len("tools/"):-3])
        main_mod = stage if stage in local else None
        if main_mod is None:
            c.red("%s: 找不到主脚本 tools/%s.py —— stage 名字和文件名对不上"
                  % (stage, stage))
            continue
        # 传递闭包：s1 -> modes -> bgmodel 这种间接依赖也要算进来
        parent = {main_mod: None}
        frontier = [main_mod]
        while frontier:
            nxt = []
            for m in frontier:
                for d in sorted(imports_of.get(m, ())):
                    if d not in parent:
                        parent[d] = m
                        nxt.append(d)
            frontier = nxt

        def chain(mod):
            out = []
            cur = mod
            while cur is not None:
                out.append(cur)
                cur = parent[cur]
            return " → ".join(reversed(out))

        missing = []
        for mod in sorted(parent):
            if mod == main_mod:
                continue
            if mod not in dep_mods:
                missing.append("%s.py（%s）" % (mod, chain(mod)))
        if missing:
            c.red("%s: code_deps 漏了 %s —— 改这些文件时该 stage 会**静默命中陈旧缓存**"
                  % (stage, "; ".join(missing)))
        extra = sorted(dep_mods - set(parent))
        if extra:
            c.note("%s: code_deps 多列了 %s（只是多失效几次，不产生陈旧缓存）"
                   % (stage, ", ".join(x + ".py" for x in extra)))
        if not missing and not bad_path:
            covered_stages += 1
            c.note("%s: 覆盖 %d 个模块（%s）"
                   % (stage, len(parent),
                      ", ".join(x + ".py" for x in sorted(parent))))
    if covered_stages == len(stages):
        c.note("%d/%d 个 stage 的 code_deps 覆盖了各自的 import 闭包"
               % (covered_stages, len(stages)))
    if normalized:
        c.note("code_deps 路径按 cache.py 的 --root 约定写成 %s，已归一化到仓库根：%s"
               % (normalized[0].split(" → ")[0].rsplit("/", 2)[0] + "/…"
                  if "/" in normalized[0].split(" → ")[0] else "?",
                  ", ".join(sorted(set(normalized)))))


def check_portability(repo, c):
    """R7 可移植性：这个仓库能不能**换个目录名**就跑起来。

    为什么需要（2026-12-09 干净 clone 实测）：`tools/*.py` 与 `tools/cache.py`
    的 STAGES 把路径前缀写死成 `pcb-art/...`，`run.ps1` 于是假定
    「我的父目录下有一个叫 pcb-art 的子目录」。
    把仓库 clone 成 `my-art/` 再跑第一条命令，得到的是：
        can't open file '...\\pcb-art\\tools\\cache.py': [Errno 2] No such file or directory
        STOPPED at s1_classify (exit 2)
    也就是说**README 的快速开始对任何改了目录名的 clone 都不成立** ——
    而 `git clone <url> my-art` 是最普通的用法之一。
    修法是 run.ps1 在目录名不符时补一个 junction，让「仓库叫什么」与
    「代码里写死的前缀」解耦。这条闸门钉住那个兜底逻辑不许被删掉。

    判据（静态，不启动解释器、不跑流水线）：
      1. run.ps1 必须检测 `$artName -ne "pcb-art"`；
      2. 必须真的建 junction（New-Item -ItemType Junction）；
      3. 必须把 `$root` 指向那个临时根（否则前缀还是解析不到）；
      4. 清理必须用 `Directory::Delete(..., $false)` 而不是递归删除 ——
         对 junction 做 Remove-Item -Recurse 会删进目标里（= 跑一次把仓库删了）。
    """
    p = os.path.join(repo, "run.ps1")
    if not os.path.isfile(p):
        c.red("run.ps1 不存在 —— R7 无从判定")
        return
    src = open(p, encoding="utf-8", errors="replace").read()

    if 'pcb-art' not in src:
        c.red("run.ps1 里找不到 'pcb-art' 前缀 —— 本闸门假定它存在，先修闸门")
        return

    probes = [
        ('$artName -ne "pcb-art"',
         '没有「目录名不是 pcb-art」的检测：`git clone <url> my-art` 之后第一条命令就会失败'),
        ('New-Item -ItemType Junction',
         '没有建 junction 的兜底：换名的 clone 无法解析写死的 pcb-art\\ 前缀'),
        ('$root = $linkRoot',
         '建了 junction 但没把 $root 指过去：前缀仍解析不到'),
        ('[System.IO.Directory]::Delete($link, $false)',
         '清理没用 Directory::Delete(link, recursive:false)：对 junction 做递归删除会删进目标目录'),
    ]
    bad = [msg for needle, msg in probes if needle not in src]
    if bad:
        for msg in bad:
            c.red("run.ps1 可移植性兜底不完整：" + msg)
        return

    # 兜底逻辑必须在「用到 $root 之前」出现，否则等于没生效。
    i_guard = src.index('$artName -ne "pcb-art"')
    i_first_use = min([src.index(x) for x in ('Set-Location $root',)
                       if x in src] or [len(src)])
    if i_guard > i_first_use:
        c.red("可移植性兜底出现在 Set-Location $root 之后：那时候路径已经解析过了")
        return

    c.note("run.ps1 在目录名不是 'pcb-art' 时建 junction 兜底，并用 "
           "Directory::Delete(recursive:false) 清理")


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------
def run_checks(repo, only=None):
    files, method, notes = candidate_files(repo)
    checks = []
    order = [
        ("R1", "large-files", lambda c: check_large_files(repo, files, c)),
        ("R2", "junk-paths", lambda c: check_junk_paths(files, c)),
        ("R3", "secrets", lambda c: check_secrets(repo, files, c)),
        ("R4", "required-files", lambda c: check_required_files(repo, c)),
        ("R5", "corpus", lambda c: check_corpus(repo, c)),
        ("R6", "code-deps", lambda c: check_code_deps(repo, c)),
        ("R7", "portability", lambda c: check_portability(repo, c)),
    ]
    for cid, title, fn in order:
        if only and cid not in only:
            continue
        c = Check(cid, title)
        try:
            fn(c)
        except Exception as exc:            # noqa: BLE001 - 单条检查崩了要如实报红
            c.red("这条检查自己崩了：%s: %s（视为红，不是跳过）"
                  % (type(exc).__name__, exc))
        checks.append(c)
    return checks, files, method, notes


def report(repo, checks, files, method, notes):
    print("repo_check —— 仓库自检闸门（这个仓库能不能被别人干净 clone 并跑起来）")
    print("repo   : %s" % repo)
    print("method : %s" % method)
    print("files  : %d 个待跟踪文件" % len(files))
    for n in notes:
        print("note   : %s" % n)
    print("")
    for c in checks:
        flag = "OK " if c.ok else "RED"
        print("[%s] %s %-16s %s" % (flag, c.cid, c.title,
                                    "绿" if c.ok else "%d 项红" % len(c.reds)))
        for n in c.notes:
            print("        · %s" % n)
        for r in c.reds:
            print("        ✗ %s" % r)
        print("")
    passed = sum(1 for c in checks if c.ok)
    failed = [c.cid for c in checks if not c.ok]
    if failed:
        print("REPO_CHECK RED checks=%d/%d failed=%s"
              % (passed, len(checks), ",".join(failed)))
        return 1
    print("REPO_CHECK GREEN checks=%d/%d" % (passed, len(checks)))
    return 0


# --------------------------------------------------------------------------
# --selftest：造坏样本，证明每条检查真的会红（否则闸门就是绿色装饰）
# --------------------------------------------------------------------------
CLEAN_GITIGNORE = """\
__pycache__/
*.py[cod]
/work/
out/_cache/
out/_probe/
out/_bak-*/
out/corpus/*/work/
out/preview/compare.png
config.json.bak-*
*.bak-*
.DS_Store
"""


def _w(root, rel, data):
    path = os.path.join(root, rel.replace("/", os.sep))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    mode = "wb" if isinstance(data, bytes) else "w"
    kwargs = {} if isinstance(data, bytes) else {"encoding": "utf-8", "newline": "\n"}
    with open(path, mode, **kwargs) as f:
        f.write(data)
    return path


def _fake_cache_py(drop=None, extra=None):
    """干净样本用的 cache.py：六个 stage，code_deps 全都覆盖 import 闭包。"""
    drop = drop or {}
    extra = extra or {}

    def deps(stage, base):
        out = [d for d in base if stage not in drop or d not in drop[stage]]
        out += list(extra.get(stage, []))
        return "[" + ", ".join('"pcb-art/tools/%s"' % d for d in out) + "]"

    rows = [
        ("s1_classify", ["s1_classify.py", "geo.py", "modes.py", "bgmodel.py"]),
        ("s2_binary", ["s2_binary.py", "geo.py", "specks.py"]),
        ("s3_art", ["s3_art.py", "geo.py", "gerber.py"]),
        ("s4_emit", ["s4_emit.py", "gerber.py"]),
        ("s5_preview", ["s5_preview.py", "gerber.py"]),
        ("s6_dfm", ["s6_dfm.py", "geo.py", "gerber.py"]),
    ]
    body = ",\n".join('    "%s": {"code_deps": %s}' % (s, deps(s, d))
                      for s, d in rows)
    return "# -*- coding: utf-8 -*-\nSTAGES = {\n%s,\n}\n" % body


def build_clean_repo(root):
    _w(root, ".gitignore", CLEAN_GITIGNORE)
    _w(root, "README.md", "# demo\n\n干净的最小仓库。\n")
    _w(root, "LICENSE", "MIT License\n")
    # run.ps1 用**真仓库里那份**（而不是 "# noop"）：
    # R7 检查的是可移植性兜底，样本里塞一个假的 run.ps1 会让
    # 「干净样本不该红」这条正向对照失去意义 —— 它只会测试 fixture 本身。
    # 读不到真 run.ps1 就明确报 ENV，不要静默退化成假样本。
    real_run = os.path.join(REAL_REPO, "run.ps1")
    if os.path.isfile(real_run):
        src = open(real_run, "rb").read()
        _w(root, "run.ps1", src)
    else:
        _w(root, "run.ps1", "# noop\n")
    _w(root, "config.json", '{"source": "source.jpg"}\n')
    jpg = JPG_MAGIC + b"\xe0\x00\x10JFIF" + b"0" * 2048
    _w(root, "source.jpg", jpg)
    _w(root, "tools/geo.py", "def f():\n    return 1\n")
    _w(root, "tools/gerber.py", "def g():\n    return 2\n")
    _w(root, "tools/bgmodel.py", "import geo\n")
    _w(root, "tools/modes.py", "import bgmodel\nimport geo\n")
    _w(root, "tools/specks.py", "import geo\n")
    _w(root, "tools/s1_classify.py", "import geo\nimport modes\n")
    _w(root, "tools/s2_binary.py", "import geo\nimport specks\n")
    _w(root, "tools/s3_art.py", "import geo\nimport gerber\n")
    _w(root, "tools/s4_emit.py", "import gerber\n")
    _w(root, "tools/s5_preview.py", "import gerber\n")
    _w(root, "tools/s6_dfm.py", "import geo\nimport gerber\n")
    _w(root, "tools/cache.py", _fake_cache_py())
    _w(root, "tests/run_tests.ps1", "# noop\n")
    _w(root, "tests/corpus/01-source.jpg", jpg)
    _w(root, "tests/corpus/02-lineart.png", PNG_MAGIC + b"\0" * 2048)
    _w(root, "tests/corpus/03-saturated.png", PNG_MAGIC + b"\0" * 2048)
    _w(root, "tests/corpus/04-halftone.png", PNG_MAGIC + b"\0" * 2048)
    _w(root, "tests/corpus/make_corpus.py", "# regenerator\n")
    return root


def _copy_repo(src, dst):
    shutil.copytree(src, dst)
    return dst


class _Fail(Exception):
    pass


def _expect(cond, msg):
    if not cond:
        raise _Fail(msg)


def _reds_for(repo, cid):
    checks, _, _, _ = run_checks(repo, only=[cid])
    return checks[0]


def selftest():
    tmp = tempfile.mkdtemp(prefix="repo_check-selftest-")
    cases = []          # (name, fn)
    results = []

    def case(name):
        def deco(fn):
            cases.append((name, fn))
            return fn
        return deco

    @case("base: 干净样本 6 条全绿（证明闸门不是只会红）")
    def _c0():
        root = build_clean_repo(os.path.join(tmp, "base"))
        checks, files, method, _ = run_checks(root)
        reds = {c.cid: c.reds for c in checks if not c.ok}
        _expect(not reds, "干净样本不该有红项，实际 %r" % (reds,))
        _expect(len(files) > 10, "候选文件太少：%d" % len(files))
        return "6 条检查全绿，%d 个候选文件，method=%s" % (len(files), method)

    @case("R1: 6 MiB 文件必须红")
    def _c1():
        root = _copy_repo(os.path.join(tmp, "base"), os.path.join(tmp, "r1-large"))
        _w(root, "blob.bin", b"\0" * (5 * 1024 * 1024 + 1))
        c = _reds_for(root, "R1")
        _expect(not c.ok, "6 MiB 文件没有报红")
        _expect(any("blob.bin" in r for r in c.reds), "红项里没有点名 blob.bin：%r" % c.reds)
        return "R1 红：%s" % c.reds[0]

    @case("R2: .gitignore 覆盖时绿 / 不覆盖时每个模式都红")
    def _c2():
        base = os.path.join(tmp, "base")
        # 覆盖齐全时：文件确实在磁盘上，但不会被提交 → 绿
        ok = _copy_repo(base, os.path.join(tmp, "r2-ok"))
        _w(ok, "work/s1_classmap.npy", b"x" * 64)
        _w(ok, "out/_cache/s1/ab/meta.json", b"{}")
        _w(ok, "tools/__pycache__/geo.cpython-312.pyc", b"x")
        c = _reds_for(ok, "R2")
        _expect(c.ok, "被 .gitignore 覆盖的垃圾不该红：%r" % (c.reds,))
        # 去掉 .gitignore 的相关规则后：同样的文件必须逐个点名
        bad = _copy_repo(base, os.path.join(tmp, "r2-bad"))
        _w(bad, ".gitignore", "# 一个都没覆盖\n.DS_Store\n")      # 所有垃圾都该红
        junk = ["work/s1_classmap.npy", "out/_cache/s1/ab/meta.json",
                "out/_probe/zoom.png", "out/_bak-49mm/old.gbr",
                "config.json.bak-1234", "tools/__pycache__/geo.cpython-312.pyc",
                "tools/stale.pyc"]
        for rel in junk:
            _w(bad, rel, b"x" * 64)
        c = _reds_for(bad, "R2")
        ids = [r.split(" ")[0] for r in c.reds]
        _expect(not c.ok, "没覆盖的垃圾没报红")
        for want in ("work", "cache", "probe", "bak-dir", "cfg-bak", "pycache", "pyc"):
            _expect(want in ids, "模式 %s 没有出现在红项里：%r" % (want, ids))
        # 内置模式表本身不能是空壳：直接测判定函数
        for rel, want in [(".git/config", "dot-git"), ("a/b/__pycache__/c.pyc", "pycache"),
                          ("work/x.npy", "work"), ("out/_cache/x/y", "cache"),
                          ("out/_probe/z.png", "probe"), ("out/_bak-9/a", "bak-dir"),
                          ("config.json.bak-1", "cfg-bak")]:
            got = [jid for jid, _d, fn in JUNK_RULES if fn(rel)]
            _expect(want in got, "%s 应命中 %s，实际 %r" % (rel, want, got))
        for rel in ("tools/geo.py", "out/preview/render_front.png", "config.json",
                    "tests/corpus/01-source.jpg"):
            got = [jid for jid, _d, fn in JUNK_RULES if fn(rel)]
            _expect(not got, "正常文件 %s 被误判成 %r" % (rel, got))
        return "覆盖时绿；不覆盖时 %d 个模式全部点名" % len(c.reds)

    @case("R3: 真 token 红 / EXAMPLE-OK 豁免 / 正常文件不误报")
    def _c3():
        root = _copy_repo(os.path.join(tmp, "base"), os.path.join(tmp, "r3"))
        token = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
        _w(root, "docs/leak.md",
           "token: %s\n" % token)
        _w(root, "tests/sample-ok.md",
           "token: %s   # EXAMPLE-OK 这是文档示例\n" % token)
        c = _reds_for(root, "R3")
        _expect(not c.ok, "真 token 没有报红")
        _expect(any("docs/leak.md" in r for r in c.reds), "红项没点名 docs/leak.md：%r" % c.reds)
        _expect(not any("sample-ok.md" in r for r in c.reds),
                "EXAMPLE-OK 行不该进红项：%r" % c.reds)
        _expect(any("豁免 1 行" in n for n in c.notes), "豁免计数不对：%r" % c.notes)
        # 私钥块 / AKID / 口令赋值 也要能红
        bad = _copy_repo(os.path.join(tmp, "base"), os.path.join(tmp, "r3b"))
        _w(bad, "docs/key.md",
           "-----BEGIN " + "RSA " + "PRIVATE KEY-----\nMIIE\n"
           "AK" "IA" "IOSFODNN7EXAMPLE\n"
           "pass" "word = hunter2\n")
        c = _reds_for(bad, "R3")
        _expect(len(c.reds) >= 3, "三条模式没有全红：%r" % (c.reds,))
        return "红 %d 处，EXAMPLE-OK 豁免 1 行" % len(c.reds)

    @case("R4: 缺 LICENSE 必须红")
    def _c4():
        root = _copy_repo(os.path.join(tmp, "base"), os.path.join(tmp, "r4"))
        os.remove(os.path.join(root, "LICENSE"))
        os.remove(os.path.join(root, "README.md"))
        c = _reds_for(root, "R4")
        _expect(not c.ok, "缺文件没报红")
        _expect(any("LICENSE" in r for r in c.reds), "没点名 LICENSE：%r" % c.reds)
        _expect(any("README.md" in r for r in c.reds), "没点名 README.md：%r" % c.reds)
        _expect(any("tools/s6_dfm.py" in r for r in c.reds) is False,
                "不该误报 s6_dfm.py")
        return "R4 红：%s" % ", ".join(c.reds[:2])

    @case("R5: 副本漂移 / 缺图 / magic 错都必须红")
    def _c5():
        root = _copy_repo(os.path.join(tmp, "base"), os.path.join(tmp, "r5-drift"))
        _w(root, "tests/corpus/01-source.jpg", JPG_MAGIC + b"\xe0drifted" + b"1" * 2048)
        c = _reds_for(root, "R5")
        _expect(not c.ok, "01-source.jpg 漂移没报红")
        _expect(any("sha256" in r for r in c.reds), "红项没给出 sha256 对照：%r" % c.reds)
        miss = _copy_repo(os.path.join(tmp, "base"), os.path.join(tmp, "r5-missing"))
        os.remove(os.path.join(miss, "tests/corpus/04-halftone.png"))
        c = _reds_for(miss, "R5")
        _expect(any("04-halftone.png" in r for r in c.reds), "缺图没点名：%r" % c.reds)
        magic = _copy_repo(os.path.join(tmp, "base"), os.path.join(tmp, "r5-magic"))
        _w(magic, "tests/corpus/02-lineart.png", b"not a png at all" * 100)
        c = _reds_for(magic, "R5")
        _expect(any("magic" in r for r in c.reds), "magic 错没报红：%r" % c.reds)
        return "漂移/缺图/magic 三种坏样本都红了"

    @case("R6: code_deps 漏 import（含传递依赖）必须红")
    def _c6():
        # (a) 直接漏：s4_emit 新 import 了 geo，但 code_deps 没跟着改
        root = _copy_repo(os.path.join(tmp, "base"), os.path.join(tmp, "r6-direct"))
        _w(root, "tools/s4_emit.py", "import gerber\nimport geo\n")
        c = _reds_for(root, "R6")
        _expect(not c.ok, "s4_emit 漏 geo.py 没报红")
        _expect(any("s4_emit" in r and "geo.py" in r for r in c.reds),
                "没点名 s4_emit → geo.py：%r" % c.reds)
        # (b) 传递漏：s1 的 import 闭包 s1→modes→bgmodel，code_deps 少 modes.py
        trans = _copy_repo(os.path.join(tmp, "base"), os.path.join(tmp, "r6-trans"))
        _w(trans, "tools/cache.py",
           _fake_cache_py(drop={"s1_classify": ["modes.py"]}))
        c = _reds_for(trans, "R6")
        _expect(not c.ok, "s1 漏 modes.py 没报红")
        _expect(any("modes.py" in r for r in c.reds), "没点名 modes.py：%r" % c.reds)
        _expect(any("s1_classify → modes" in r for r in c.reds),
                "没给出传递链 s1_classify → modes：%r" % c.reds)
        # (c) code_deps 指向不存在的文件
        ghost = _copy_repo(os.path.join(tmp, "base"), os.path.join(tmp, "r6-ghost"))
        _w(ghost, "tools/cache.py",
           _fake_cache_py(extra={"s3_art": ["nowhere.py"]}))
        c = _reds_for(ghost, "R6")
        _expect(any("nowhere.py" in r for r in c.reds), "幽灵 code_dep 没报红：%r" % c.reds)
        return "直接漏 / 传递漏 / 幽灵文件三种都红了"

    @case("R6: 干净样本的 code_deps 覆盖是绿的（正向对照）")
    def _c7():
        root = _copy_repo(os.path.join(tmp, "base"), os.path.join(tmp, "r6-ok"))
        c = _reds_for(root, "R6")
        _expect(c.ok, "干净样本的 code_deps 不该红：%r" % (c.reds,))
        _expect(any("6/6 个 stage" in n for n in c.notes),
                "没有 6/6 覆盖读数：%r" % c.notes)
        return "6/6 stage 覆盖 import 闭包"

    @case("R7: run.ps1 少了换名兜底必须红（3 种残缺 + 正向对照）")
    def _c7r7():
        ok_src = open(os.path.join(tmp, "base", "run.ps1"), encoding="utf-8",
                      errors="replace").read()
        _expect('$artName -ne "pcb-art"' in ok_src,
                "干净样本里没有换名兜底 —— 那 R7 正向对照无意义")
        # (a) 整块兜底删掉：干净的原始形态
        no_guard = _copy_repo(os.path.join(tmp, "base"), os.path.join(tmp, "r7-none"))
        _w(no_guard, "run.ps1",
           "$art = $PSScriptRoot\n$root = Split-Path -Parent $PSScriptRoot\n"
           "Set-Location $root\nexit 0\n")
        c = _reds_for(no_guard, "R7")
        _expect(not c.ok, "没有换名兜底却没报红")
        _expect(any("junction" in r or "pj" in r or "pcb-art" in r for r in c.reds),
                "没点名兜底缺失：%r" % c.reds)
        # (b) 建了 junction 但没把 $root 指过去 —— 「看起来修了其实没生效」
        half = _copy_repo(os.path.join(tmp, "base"), os.path.join(tmp, "r7-half"))
        src = ok_src.replace("$root = $linkRoot", "$root = $root")
        _w(half, "run.ps1", src)
        c = _reds_for(half, "R7")
        _expect(not c.ok, "$root 没指向 junction 却没报红")
        _expect(any("$root" in r for r in c.reds), "没点名 $root：%r" % c.reds)
        # (c) 清理用递归删除 —— 会删进目标目录（跑一次等于删仓库）
        dangerous = _copy_repo(os.path.join(tmp, "base"), os.path.join(tmp, "r7-del"))
        src = ok_src.replace(
            "[System.IO.Directory]::Delete($link, $false)",
            "Remove-Item $link -Recurse -Force")
        _w(dangerous, "run.ps1", src)
        c = _reds_for(dangerous, "R7")
        _expect(not c.ok, "对 junction 用递归删除却没报红")
        _expect(any("recursive" in r or "Directory::Delete" in r for r in c.reds),
                "没点名递归删除的危险：%r" % c.reds)
        return "无兜底 / $root 没指过去 / 递归删 junction 三种都红了"

    @case("R7: 干净样本的可移植性兜底是绿的（正向对照）")
    def _c7ok():
        root = _copy_repo(os.path.join(tmp, "base"), os.path.join(tmp, "r7-ok"))
        c = _reds_for(root, "R7")
        _expect(c.ok, "干净样本的 run.ps1 不该红：%r" % (c.reds,))
        _expect(any("junction" in n for n in c.notes), "没有 junction 读数：%r" % c.notes)
        return "目录名不是 pcb-art 时有 junction 兜底且清理安全"

    @case("git 模式：git init 之后仍然 6 条全绿（走真 .gitignore 判定）")
    def _c8():
        if shutil.which("git") is None:
            return "SKIP：这台机器没有 git"
        root = _copy_repo(os.path.join(tmp, "base"), os.path.join(tmp, "r8-git"))
        _w(root, "work/s1_classmap.npy", b"x" * 64)          # 被 .gitignore 覆盖
        p = subprocess.run(["git", "init", "-q"], cwd=root,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        _expect(p.returncode == 0, "git init 失败：%r" % (p.stderr,))
        checks, files, method, _ = run_checks(root)
        reds = {c.cid: c.reds for c in checks if not c.ok}
        _expect(not reds, "git 模式下干净样本不该红：%r" % (reds,))
        _expect(method.startswith("git ls-files"), "没走 git 模式：%s" % method)
        return "method=%s，%d 个候选（work/ 已被 git 忽略）" % (method[:40], len(files))

    print("repo_check --selftest —— 每条检查都要能被反证成红")
    print("")
    for name, fn in cases:
        try:
            detail = fn()
            ok = True
        except _Fail as exc:
            detail = "FAIL: %s" % exc
            ok = False
        except Exception as exc:            # noqa: BLE001 - 自测自己崩了也要记成失败
            detail = "FAIL: %s: %s\n%s" % (type(exc).__name__, exc,
                                           traceback.format_exc(limit=3))
            ok = False
        results.append(ok)
        print("[%s] %s" % ("PASS" if ok else "FAIL", name))
        print("       %s" % detail)
    passed = sum(1 for x in results if x)
    print("")
    if passed == len(results):
        print("SELFTEST OK %d/%d 条反证成立" % (passed, len(results)))
        shutil.rmtree(tmp, ignore_errors=True)
        return 0
    print("SELFTEST FAIL %d/%d 条反证成立（临时目录保留：%s）"
          % (passed, len(results), tmp))
    return 1


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(
        description="仓库自检闸门：这个仓库能不能被别人干净 clone 并跑起来")
    ap.add_argument("--repo", default=None,
                    help="仓库根（默认：本文件所在目录的父目录）")
    ap.add_argument("--selftest", action="store_true",
                    help="造坏样本，证明每条检查真的会红")
    ap.add_argument("--only", default="",
                    help="只跑指定检查，逗号分隔，例如 R1,R6")
    args = ap.parse_args(argv)

    if sys.version_info < (3, 9):
        print("repo_check: 需要 Python >= 3.9，当前 %s —— 没测到（这是环境问题，不是通过）"
              % sys.version.split()[0], file=sys.stderr)
        return 2
    repo = args.repo or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    repo = os.path.abspath(repo)
    if not os.path.isdir(repo):
        print("repo_check: 仓库目录不存在：%s —— 没测到" % repo, file=sys.stderr)
        return 2

    try:
        if args.selftest:
            return selftest()
        only = [x.strip() for x in args.only.split(",") if x.strip()] or None
        checks, files, method, notes = run_checks(repo, only=only)
        return report(repo, checks, files, method, notes)
    except Exception:                        # noqa: BLE001 - 闸门自己崩了 = 环境问题
        print("repo_check: 闸门自身异常，结论不可信 —— 这是环境问题（exit 2）",
              file=sys.stderr)
        traceback.print_exc()
        return 2


if __name__ == "__main__":
    sys.exit(main())
